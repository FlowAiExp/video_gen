"""Security primitives: Fernet API-key encryption, PBKDF2 password hashing, signed tokens, media signatures & rate limiting."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import deque
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

SESSION_COOKIE_NAME = "flowai_session"

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_WEAK_PASSWORDS = {
    "12345678",
    "123456789",
    "1234567890",
    "password",
    "password1",
    "password123",
    "qwerty123",
    "admin123",
    "admin1234",
    "flowai123",
    "flowai1234",
    "abc12345",
    "iloveyou1",
}

# Thread-safe in-memory rate-limit fallback when Redis is unavailable
_RL_LOCK = threading.Lock()
_RL_BUCKETS: dict[str, deque[float]] = {}
_REDIS_CLIENT = None
_REDIS_CHECKED_AT = 0.0


def _fernet() -> Fernet:
    """NEVER change this derivation without re-encrypting model_tools secrets."""
    secret = get_settings().APP_SECRET_KEY.encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def _jwt_signing_key() -> bytes:
    """Domain-separated HMAC signing key for session tokens."""
    secret = get_settings().APP_SECRET_KEY.encode("utf-8")
    return hashlib.sha256(secret + b"::flowai-jwt-v2").digest()


def _media_signing_key() -> bytes:
    """Domain-separated HMAC signing key for short-lived internal/signed media URLs."""
    secret = get_settings().APP_SECRET_KEY.encode("utf-8")
    return hashlib.sha256(secret + b"::flowai-media-sig-v1").digest()


def encrypt_secret(plaintext: str) -> str:
    value = (plaintext or "").strip()
    if not value:
        return ""
    if value.startswith("enc::"):
        return value
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return f"enc::{token}"


def decrypt_secret(ciphertext: str) -> str:
    value = (ciphertext or "").strip()
    if not value:
        return ""
    if not value.startswith("enc::"):
        return value
    try:
        return _fernet().decrypt(value[5:].encode("ascii")).decode("utf-8")
    except InvalidToken:
        return ""


def mask_secret(plaintext: str) -> str:
    val = decrypt_secret(plaintext)
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}****{val[-4:]}"


def validate_email(email: str) -> bool:
    val = (email or "").strip().lower()
    return bool(val and len(val) <= 160 and _EMAIL_RE.match(val))


def validate_password_strength(password: str) -> str | None:
    """Return human-readable Chinese error message if password is weak, else None."""
    if not isinstance(password, str):
        return "密码格式无效"
    if len(password) < 8:
        return "密码长度至少需要 8 位字符"
    if len(password) > 128:
        return "密码长度不能超过 128 位字符"
    if password.lower() in _WEAK_PASSWORDS:
        return "该密码过于常见，请设置更复杂的密码（包含字母与数字）"
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_letter and has_digit):
        return "密码必须同时包含字母和数字"
    return None


def generate_strong_password(length: int = 16) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%&*"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(max(12, length)))
        if (
            any(c.isupper() for c in pwd)
            and any(c.islower() for c in pwd)
            and any(c.isdigit() for c in pwd)
            and any(c in "!@#$%&*" for c in pwd)
        ):
            return pwd


def sanitize_text(val: str, max_len: int = 200) -> str:
    cleaned = "".join(ch for ch in (val or "").strip() if ch >= " " or ch in "\n\t")
    return cleaned[:max_len]


_INTERNAL_LEAK_RE = re.compile(
    r"gemini|seedance|seedream|doubao|deepseek|gpt-image|openai|magi|yingyue|影跃|haomao|好猫|"
    r"volces|aliyun|dashscope|cosyvoice|remotion|ffmpeg|rembg|psycopg|sqlalchemy|deadlock|"
    r"postgresql|postgres|redis|celery|tos_key|bucket|relay|quota|¥|http\s*[45]\d\d|"
    r"task_id=cm|cmx[a-z0-9]{10,}|/data/|/app/|/opt/|traceback|exception|line\s+\d+:|update\s+tasks",
    re.I,
)


def sanitize_user_error(raw: str | None) -> str:
    """Convert raw internal pipeline/SQL/vendor errors into safe, friendly user messages."""
    if not raw:
        return ""
    text = str(raw).strip()
    low = text.lower()
    if "too_many_images" in low or "最多支持" in text:
        return "上传参考图片数量超出单次处理上限，请精简至 1–3 张清晰主图后重试"
    if "超时" in text or "timed out" in low or "timeout" in low or "仍在运行" in text:
        return "云端渲染队列当前较繁忙，请稍候点击「重试」自动续接进度（不重复消耗额度）"
    if "取消" in text or "cancel" in low:
        return "任务已取消"
    if "配额" in text or "余额不足" in text or "点数" in text:
        if "remain quota" in low or "token quota" in low or "¥" in text:
            return "云端计算资源临时繁忙，请稍后重试或联系客服协助处理"
        return text[:180]
    if "内容审核" in text or "安全审核" in text or "sensitive" in low or "policy" in low or "safety" in low:
        return "素材或文案触发内容安全审核，请调整商品图或表述后重试"
    if _INTERNAL_LEAK_RE.search(text):
        return "云端渲染服务临时波动，请稍后一键重试（不会重复扣费）"
    # Keep short harmless Chinese user errors, cap length
    return sanitize_text(text, 160)


_PUB_PAREN_MODEL_RE = re.compile(
    r"\s*[\(（][^\)）]*(?:yy-v-[a-z0-9_-]*|seedance|seedream|remotion|ffmpeg|doubao|gemini|deepseek|"
    r"magi-?2|cosyvoice|yingyue|影跃|haomao|好猫|gpt-?image|nano\s*banana|ark-doubao)[^\)）]*[\)）]",
    re.I,
)
_PUB_TRAIL_MODEL_RE = re.compile(
    r"\s*[·|｜/-]\s*(?:yy-v-[a-z0-9_-]+|seedance[\s\d._-]*|seedream[\s\d._-]*|doubao-[a-z0-9._-]+|magi-?2)\s*$",
    re.I,
)
_PUB_INLINE_MODEL_RE = re.compile(
    r"(?:好猫\s*)?(?:ark-)?(?:doubao-)?(?:seedance|seedream)[a-z0-9._-]*|"
    r"yy-v-[a-z0-9_-]+|remotion\s*\d*|ffmpeg|cosyvoice|yingyue|影跃|haomao|好猫|"
    r"gpt-?image[\s\d._-]*|nano\s*banana|deepseek|gemini[\s\d._-]*|magi-?2",
    re.I,
)


def clean_public_text(raw: str | None) -> str:
    """Scrub internal model IDs, vendor names, and engine tags from user-facing display strings."""
    if not raw:
        return ""
    s = str(raw)
    s = _PUB_PAREN_MODEL_RE.sub("", s)
    s = _PUB_TRAIL_MODEL_RE.sub("", s)
    s = re.sub(r"_native_(?:seedance|magi|yy-v)[^.\s]*", "_video", s, flags=re.I)
    if _PUB_INLINE_MODEL_RE.search(s):
        s = _PUB_INLINE_MODEL_RE.sub("智能引擎", s)
        s = re.sub(r"(?:智能引擎\s*){2,}", "智能引擎", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ·|-")
    return s


def clean_public_tags(tags: list[str] | None) -> list[str]:
    out: list[str] = []
    for t in (tags or []):
        ts = str(t or "").strip()
        if not ts or _PUB_INLINE_MODEL_RE.search(ts):
            continue
        out.append(ts)
    return out


def safe_download_filename(name: str, ext: str = ".mp4") -> str:
    """Sanitize Content-Disposition download filename to prevent header injection."""
    base = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "video")).strip(" ._")
    if not base:
        base = "flowai_video"
    base = base[:80]
    if not base.lower().endswith(ext.lower()):
        base += ext
    return base


def hash_password(password: str, salt: str | None = None, iterations: int = 200_000) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    if iterations == 120_000:
        return f"pbkdf2_sha256${salt}${dk.hex()}"
    return f"pbkdf2_sha256_i{iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt, expected = stored_hash.split("$", 2)
        if scheme == "pbkdf2_sha256":
            iterations = 120_000
        elif scheme.startswith("pbkdf2_sha256_i"):
            iterations = int(scheme.split("pbkdf2_sha256_i", 1)[1])
            if iterations < 10_000 or iterations > 2_000_000:
                return False
        else:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), expected)
    except Exception:
        return False


def create_access_token(payload: dict[str, Any], ttl_seconds: int = 86400 * 7) -> str:
    now = int(time.time())
    body = {
        **payload,
        "iat": now,
        "exp": now + int(ttl_seconds),
        "jti": secrets.token_hex(8),
    }
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_jwt_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_access_token(token: str) -> dict[str, Any] | None:
    try:
        parts = (token or "").strip().split(".", 1)
        if len(parts) != 2:
            return None
        b64, sig = parts
        expected = hmac.new(_jwt_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        pad = "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if int(data.get("exp") or 0) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def sign_media_token(kind: str, resource_id: str, ttl_seconds: int = 7200) -> str:
    """Create a short-lived HMAC signature for internal renderer or signed media downloads."""
    exp = int(time.time()) + int(ttl_seconds)
    msg = f"{kind}:{resource_id}:{exp}".encode("utf-8")
    sig = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"


def verify_media_token(token: str | None, kind: str, resource_id: str) -> bool:
    if not token or "." not in token:
        return False
    try:
        exp_str, sig = token.strip().split(".", 1)
        exp = int(exp_str)
        if exp < int(time.time()):
            return False
        msg = f"{kind}:{resource_id}:{exp}".encode("utf-8")
        expected = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False


def _get_redis():
    global _REDIS_CLIENT, _REDIS_CHECKED_AT
    now = time.monotonic()
    if _REDIS_CLIENT is not None:
        return _REDIS_CLIENT
    if now - _REDIS_CHECKED_AT < 30:
        return None
    _REDIS_CHECKED_AT = now
    try:
        import redis

        client = redis.from_url(get_settings().REDIS_URL, socket_connect_timeout=1.5, socket_timeout=1.5)
        client.ping()
        _REDIS_CLIENT = client
        return client
    except Exception:
        return None


def check_rate_limit(scope: str, identifier: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
    """Fixed/sliding window rate limiter backed by Redis with safe in-memory fallback.
    Returns (allowed, retry_after_seconds).
    """
    key_raw = f"rl:{scope}:{hashlib.sha256(identifier.encode('utf-8')).hexdigest()[:24]}"
    r = _get_redis()
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.incr(key_raw)
            pipe.ttl(key_raw)
            count, ttl = pipe.execute()
            if int(count) == 1 or int(ttl) < 0:
                r.expire(key_raw, window_seconds)
                ttl = window_seconds
            if int(count) > max_requests:
                return False, max(1, int(ttl))
            return True, 0
        except Exception:
            pass

    now = time.monotonic()
    with _RL_LOCK:
        q = _RL_BUCKETS.setdefault(key_raw, deque())
        cutoff = now - window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - q[0])))
            return False, retry_after
        q.append(now)
        # Prevent unbounded memory growth
        if len(_RL_BUCKETS) > 10_000:
            stale = [k for k, v in _RL_BUCKETS.items() if not v or v[-1] <= cutoff]
            for k in stale[:2000]:
                _RL_BUCKETS.pop(k, None)
        return True, 0
