"""Enterprise Cloud Object Storage (Volcengine TOS / Aliyun OSS / Tencent COS / Local Read-Through Cache)
+ SSRF-safe remote media URL ingestion + media metadata & video poster extraction."""
from __future__ import annotations

import base64
import email.utils
import hashlib
import hmac
import html as html_lib
import io
import ipaddress
import json
import logging
import mimetypes
import re
import socket
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageCms, ImageOps
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret, mask_secret

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
ALLOWED_VIDEO_MIMES = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
}
ALLOWED_AUDIO_MIMES = {
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
}


def sniff_mime(data: bytes, filename: str = "", declared: str | None = None) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand == b"qt  ":
            return "video/quicktime"
        if brand in {b"M4A ", b"M4B "}:
            return "audio/mp4"
        return "video/mp4"
    if data.startswith(b"\x1aE\xdf\xa3"):
        return "video/webm"
    guessed, _ = mimetypes.guess_type(filename)
    return (declared or guessed or "application/octet-stream").split(";")[0].strip().lower()


def classify_media_mime(mime: str) -> tuple[str, str] | None:
    if mime in ALLOWED_IMAGE_MIMES:
        return "image", ALLOWED_IMAGE_MIMES[mime]
    if mime in ALLOWED_VIDEO_MIMES:
        return "video", ALLOWED_VIDEO_MIMES[mime]
    if mime in ALLOWED_AUDIO_MIMES:
        return "audio", ALLOWED_AUDIO_MIMES[mime]
    return None


def inspect_media_metadata(local_path: Path, kind: str) -> dict[str, int]:
    """Extract width, height, and duration_ms cleanly for images, videos, and audio."""
    meta = {"width": 0, "height": 0, "duration_ms": 0}
    try:
        if kind == "image":
            with Image.open(local_path) as im:
                im = ImageOps.exif_transpose(im)
                meta["width"], meta["height"] = im.size
        elif kind in {"video", "audio"}:
            cmd = [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(local_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if proc.returncode == 0:
                info = json.loads(proc.stdout or "{}")
                dur_s = float((info.get("format") or {}).get("duration") or 0)
                meta["duration_ms"] = max(0, int(round(dur_s * 1000)))
                for st in info.get("streams") or []:
                    if st.get("codec_type") == "video":
                        meta["width"] = int(st.get("width") or 0)
                        meta["height"] = int(st.get("height") or 0)
                        break
    except Exception as exc:
        logger.debug("inspect_media_metadata skipped for %s: %s", local_path, exc)
    return meta


def extract_video_poster_bytes(video_path: Path) -> bytes | None:
    """Extract a crisp JPEG thumbnail from a video via FFmpeg (best-effort)."""
    try:
        with tempfile.TemporaryDirectory(prefix="fg_poster_") as tmp:
            out_jpg = Path(tmp) / "poster.jpg"
            for ss in ("0.5", "0"):
                cmd = [
                    "ffmpeg", "-y", "-ss", ss, "-i", str(video_path),
                    "-frames:v", "1", "-q:v", "3",
                    "-vf", "scale='min(720,iw)':-2",
                    str(out_jpg),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
                if proc.returncode == 0 and out_jpg.is_file() and out_jpg.stat().st_size > 200:
                    return out_jpg.read_bytes()
    except Exception as exc:
        logger.debug("extract_video_poster_bytes skipped for %s: %s", video_path, exc)
    return None


def _is_clean_jpeg_stream(data: bytes) -> bool:
    """Validate a JFIF JPEG (baseline or progressive) with zero trailing bytes after EOI and no APP1..15/COM."""
    n = len(data)
    if n < 4 or data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return False
    i = 2
    while i + 1 < n:
        if data[i] != 0xFF:
            return False
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return False
        marker = data[i]
        i += 1
        if marker == 0xD9:
            return i == n
        if marker in {0x00, 0x01} or 0xD0 <= marker <= 0xD7:
            continue
        # Reject APP1..APP15 (EXIF/XMP/ICC/Photoshop/Adobe/C2PA) and COM comments
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            return False
        if i + 2 > n:
            return False
        seg_len = int.from_bytes(data[i : i + 2], "big")
        if seg_len < 2 or i + seg_len > n:
            return False
        i += seg_len
        if marker == 0xDA:  # Start of Scan (SOS)
            # Skip entropy-coded data up to the first real marker. A progressive JPEG has
            # several scans, so this must fall back to the outer loop instead of assuming
            # the next marker is EOI (that assumption rejected every progressive file).
            while True:
                j = data.find(b"\xff", i)
                if j < 0 or j + 1 >= n:
                    return False
                nxt = data[j + 1]
                if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:  # byte stuffing / restart marker
                    i = j + 2
                    continue
                if nxt == 0xFF:
                    i = j + 1
                    continue
                i = j  # let the outer loop parse this marker
                break
            continue
    return False


def _has_clean_container_bytes(data: bytes, img: Image.Image) -> bool:
    """Reject trailing bytes (e.g. WeChat 24-byte trailer after JPEG EOI) and hidden metadata chunks."""
    fmt = img.format
    if fmt == "JPEG":
        if img.info.get("comment") or img.info.get("xmp"):
            return False
        applist = getattr(img, "applist", None) or []
        if any(marker != "APP0" for marker, _ in applist):
            return False
        return _is_clean_jpeg_stream(data)
    if fmt == "PNG":
        if not (data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")):
            return False
        allowed_info = {"srgb", "gamma", "dpi", "chromaticity", "transparency"}
        return all(k in allowed_info for k in img.info)
    if fmt == "WEBP":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return False
        riff_len = int.from_bytes(data[4:8], "little")
        if len(data) not in {8 + riff_len, 8 + riff_len + (riff_len % 2)}:
            return False
        return not (img.info.get("exif") or img.info.get("icc_profile") or img.info.get("xmp"))
    return False


def _reference_max_edge() -> int:
    """0 disables downscaling; only set this if the video provider rejects large references."""
    try:
        from app.core.config import get_settings

        return int(get_settings().YINGYUE_REFERENCE_MAX_EDGE or 0)
    except Exception:  # noqa: BLE001 - cleaning must never fail because config is unavailable
        return 0


PASSTHROUGH_IMAGE_MODES = {"RGB", "RGBA", "L"}
PASSTHROUGH_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def clean_image_for_yy(
    data: bytes,
    quality: int = 95,
    max_edge: int = 0,
    min_edge: int = 512,
) -> tuple[bytes, str, str]:
    """Normalize an image for the video model and report why it had to be touched.

    Returns ``(bytes, mime, reason)`` where ``reason`` is an empty string when the input
    was already acceptable and the original bytes are returned untouched. Otherwise it is
    a ``+``-joined token list such as ``"exif+container"``, so callers can record why a
    given asset was rewritten instead of leaving that to guesswork.

    Resolution is preserved by default: host and location references are 4K on purpose,
    and shrinking them to 2048 was silently throwing that away. Pass `max_edge` (or set
    YINGYUE_REFERENCE_MAX_EDGE) only if the provider starts rejecting large references.

    Only real defects trigger a re-encode. Progressive and grayscale JPEG are standard
    encodings, not defects, so they pass through untouched.
    """
    img = Image.open(io.BytesIO(data))
    img.load()
    reasons: list[str] = []
    if img.getexif():
        reasons.append("exif")
    if img.info.get("icc_profile"):
        reasons.append("icc")
    if img.info.get("xmp"):
        reasons.append("xmp")
    if not _has_clean_container_bytes(data, img):
        reasons.append("container")
    if bool(max_edge) and max(img.size) > max_edge:
        reasons.append("oversized")
    if min(img.size) < min_edge:
        reasons.append("undersized")
    if img.format not in PASSTHROUGH_IMAGE_FORMATS:
        reasons.append("format")
    if img.mode not in PASSTHROUGH_IMAGE_MODES:
        reasons.append("mode")
    if not reasons:
        mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[img.format]
        return data, mime, ""

    img = ImageOps.exif_transpose(img)
    profile = img.info.get("icc_profile")
    if profile:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            desc = (ImageCms.getProfileDescription(src) or "").lower()
            if "srgb" not in desc:
                img = ImageCms.profileToProfile(img, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
        except Exception:
            pass
    if img.mode in {"RGBA", "LA", "P"}:
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    # Recheck against the post-transpose size: exif_transpose can swap width and height.
    if bool(max_edge) and max(img.size) > max_edge:
        r = max_edge / max(img.size)
        img = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))), Image.Resampling.LANCZOS)
    elif min(img.size) < min_edge:
        r = min_edge / min(img.size)
        img = img.resize((round(img.width * r), round(img.height * r)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), "image/jpeg", "+".join(reasons)


# ==============================================================================
# SSRF-Safe Remote Media URL Fetcher (Hardened vs Aliyun Metadata 100.64/10 & DNS Rebinding)
# ==============================================================================
_BLOCKED_IP_NETS = (
    ipaddress.ip_network("100.64.0.0/10"),     # CGNAT / Aliyun ECS Metadata (100.100.100.200) & internal VPC
    ipaddress.ip_network("169.254.0.0/16"),    # AWS / GCP / Azure / link-local metadata
    ipaddress.ip_network("127.0.0.0/8"),       # Loopback
    ipaddress.ip_network("10.0.0.0/8"),        # RFC1918
    ipaddress.ip_network("172.16.0.0/12"),     # RFC1918 / Docker bridge
    ipaddress.ip_network("192.168.0.0/16"),    # RFC1918
    ipaddress.ip_network("0.0.0.0/8"),         # Unspecified
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _assert_public_ip(ip_str: str) -> None:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or any(ip in net for net in _BLOCKED_IP_NETS)
    ):
        raise ValueError("安全策略拦截：禁止抓取内网、云主机元数据或保留 IP 地址")


def _validate_public_url(url: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("仅支持 http:// 或 https:// 链接")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if (
        not host
        or host in {"localhost", "metadata.google.internal", "metadata", "instance-data"}
        or host.endswith((".internal", ".local", ".localhost", ".lan", ".home.arpa"))
    ):
        raise ValueError("不允许访问内网或本机地址")
    # Block direct numeric IP check before DNS as well
    try:
        _assert_public_ip(host)
    except ValueError as exc:
        if "安全策略拦截" in str(exc):
            raise
        # Not an IP literal -> require public domain with a dot (blocks Docker bare service names like api/redis/postgres)
        if "." not in host:
            raise ValueError("不允许访问内网服务主机名")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析链接域名：{host}") from exc
    if not infos:
        raise ValueError(f"无法解析链接域名：{host}")
    for info in infos:
        _assert_public_ip(info[4][0])
    return parsed


def _filename_from_url_and_headers(url: str, headers: httpx.Headers, fallback_ext: str) -> str:
    cd = headers.get("content-disposition") or ""
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, flags=re.IGNORECASE)
    if m:
        name = urllib.parse.unquote(m.group(1)).strip()
        if name:
            return name[:200]
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path or "")
    base = Path(path).name.strip()
    if base and "." in base and len(base) <= 180:
        return base
    return f"url_import{fallback_ext}"


def _extract_og_media_url(page_url: str, html_text: str) -> str | None:
    patterns = [
        r'<meta[^>]+property=["\']og:video(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:video(?::secure_url|:url)?["\']',
        r'<meta[^>]+property=["\']og:image(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url|:url)?["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html_text, flags=re.IGNORECASE)
        if m:
            raw = html_lib.unescape(m.group(1).strip())
            if raw:
                return urllib.parse.urljoin(page_url, raw)
    return None


def fetch_remote_media(url: str, *, max_bytes: int = 100 * 1024 * 1024, timeout: float = 45.0, _depth: int = 0) -> dict[str, Any]:
    """
    Safely download an external image, video, or audio URL with full SSRF checks on every hop,
    strict streaming size cap, OpenGraph fallback for webpage URLs, and magic-byte MIME validation.
    """
    current_url = (url or "").strip()
    if not current_url:
        raise ValueError("链接不能为空")
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "image/*,video/*,audio/*,application/octet-stream;q=0.9,text/html;q=0.5,*/*;q=0.3",
    }

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for _hop in range(6):
            _validate_public_url(current_url)
            with client.stream("GET", current_url, headers=headers) as resp:
                # Re-verify actual connected peer IP to defeat DNS rebinding (TOCTOU)
                try:
                    net_stream = resp.extensions.get("network_stream")
                    peer = net_stream.get_extra_info("server_addr") if net_stream else None
                    if peer and isinstance(peer, tuple) and peer[0]:
                        _assert_public_ip(str(peer[0]))
                except ValueError:
                    raise
                except Exception:
                    pass
                if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                    current_url = urllib.parse.urljoin(current_url, resp.headers["location"].strip())
                    continue
                if resp.status_code >= 400:
                    raise ValueError(f"远端链接返回 HTTP {resp.status_code}，请确认链接可公开访问")

                declared_ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                cl = resp.headers.get("content-length")
                if cl and cl.isdigit() and int(cl) > max_bytes:
                    raise ValueError(f"远端文件体积超出上限（最大 {max_bytes // (1024 * 1024)} MB）")

                buf = bytearray()
                limit = 300_000 if "html" in declared_ct else max_bytes
                for chunk in resp.iter_bytes(chunk_size=65536):
                    buf.extend(chunk)
                    if len(buf) > limit:
                        if "html" in declared_ct:
                            break
                        raise ValueError(f"远端文件体积超出上限（最大 {max_bytes // (1024 * 1024)} MB）")

                raw = bytes(buf)
                if not raw:
                    raise ValueError("远端链接返回空内容")

                # If caller pasted a webpage URL (e.g. product detail page), try extracting og:video / og:image once
                if ("html" in declared_ct or raw[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))) and _depth == 0:
                    og_url = _extract_og_media_url(current_url, raw.decode("utf-8", errors="ignore"))
                    if og_url:
                        return fetch_remote_media(og_url, max_bytes=max_bytes, timeout=timeout, _depth=1)
                    raise ValueError("该链接指向的是网页而非图片/视频直链，且未检测到可提取的媒体标签，请复制图片或视频直链")

                fname_hint = _filename_from_url_and_headers(current_url, resp.headers, "")
                mime = sniff_mime(raw, fname_hint, declared_ct)
                classified = classify_media_mime(mime)
                if not classified:
                    raise ValueError(f"不支持的媒体类型：{mime}（仅支持 JPG/PNG/WEBP 图片、MP4/MOV/WEBM 视频及 MP3/WAV/M4A 音频）")
                kind, ext = classified
                filename = _filename_from_url_and_headers(current_url, resp.headers, ext)
                if not Path(filename).suffix:
                    filename = f"{filename}{ext}"
                return {
                    "data": raw,
                    "kind": kind,
                    "mime": mime,
                    "ext": ext,
                    "filename": filename[:200],
                    "final_url": current_url,
                }
        raise ValueError("链接重定向次数过多（超过 5 次）")


# ==============================================================================
# Local Hot Media Cache
# ==============================================================================
class LocalMediaStore:
    def __init__(self, base_dir: Path | None = None):
        self.base_dir = Path(base_dir) if base_dir else get_settings().media_path
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, rel_path: str, data: bytes) -> Path:
        clean_rel = rel_path.lstrip("/")
        dest = (self.base_dir / clean_rel).resolve()
        if self.base_dir.resolve() not in dest.parents and dest != self.base_dir.resolve():
            raise ValueError("Invalid media path")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest

    def read_bytes(self, file_path: str) -> bytes:
        return Path(file_path).read_bytes()


# ==============================================================================
# Cloud Object Storage Providers: Volcengine TOS, Aliyun OSS, Tencent COS (S3 v4)
# ==============================================================================
class VolcTosClient:
    """Pure-Python Volcengine TOS4-HMAC-SHA256 client (primary cloud storage + YY reference uploads)."""

    def __init__(
        self,
        ak: str | None = None,
        sk: str | None = None,
        bucket: str | None = None,
        region: str | None = None,
        endpoint: str | None = None,
        public_read: bool | None = None,
    ):
        s = get_settings()
        self.ak = (ak if ak is not None else s.TOS_ACCESS_KEY_ID).strip()
        self.sk = (sk if sk is not None else s.TOS_SECRET_ACCESS_KEY).strip()
        self.bucket = (bucket if bucket is not None else s.TOS_BUCKET).strip()
        self.region = (region if region is not None else s.TOS_REGION).strip() or "cn-beijing"
        self.endpoint = (endpoint if endpoint is not None else s.TOS_ENDPOINT).strip().rstrip("/") or "https://tos-cn-beijing.volces.com"
        self.public_read = s.TOS_PUBLIC_READ if public_read is None else bool(public_read)

    @property
    def configured(self) -> bool:
        return bool(self.ak and self.sk and self.bucket)

    @staticmethod
    def _rfc3986(val: str) -> str:
        return urllib.parse.quote(val, safe="")

    def _canonical_uri(self, key: str) -> str:
        return "/" + "/".join(self._rfc3986(p) for p in key.split("/"))

    def _signing_key(self, date_stamp: str) -> bytes:
        def _d(seed: bytes, v: str) -> bytes:
            return hmac.new(seed, v.encode("utf-8"), hashlib.sha256).digest()

        return _d(_d(_d(_d(self.sk.encode("utf-8"), date_stamp), self.region), "tos"), "request")

    def _host(self) -> str:
        return f"{self.bucket}.{self.endpoint.replace('https://', '').replace('http://', '').rstrip('/')}"

    def presign_get_url(self, key: str, expires: int = 86400) -> str:
        host = self._host()
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = amz_date[:8]
        canonical_query = "&".join(
            f"{k}={self._rfc3986(v)}"
            for k, v in (
                ("X-Tos-Algorithm", "TOS4-HMAC-SHA256"),
                ("X-Tos-Credential", f"{self.ak}/{date_stamp}/{self.region}/tos/request"),
                ("X-Tos-Date", amz_date),
                ("X-Tos-Expires", str(expires)),
                ("X-Tos-SignedHeaders", "host"),
            )
        )
        canonical_request = f"GET\n{self._canonical_uri(key)}\n{canonical_query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
        sts = (
            f"TOS4-HMAC-SHA256\n{amz_date}\n{date_stamp}/{self.region}/tos/request\n"
            f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
        )
        sig = hmac.new(self._signing_key(date_stamp), sts.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"https://{host}{self._canonical_uri(key)}?{canonical_query}&X-Tos-Signature={sig}"

    def _signed_request(self, method: str, key: str, body: bytes | None, media_type: str | None, timeout: int = 180) -> Any:
        host = self._host()
        now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now[:8]
        payload_hash = hashlib.sha256(body if body is not None else b"").hexdigest()
        signed = ["host", "x-tos-content-sha256", "x-tos-date"]
        hvals = {"host": host, "x-tos-content-sha256": payload_hash, "x-tos-date": now}
        canon_h = "".join(f"{k}:{hvals[k]}\n" for k in signed)
        canon_req = f"{method}\n{self._canonical_uri(key)}\n\n{canon_h}\n{';'.join(signed)}\n{payload_hash}"
        sts = (
            f"TOS4-HMAC-SHA256\n{now}\n{date_stamp}/{self.region}/tos/request\n"
            f"{hashlib.sha256(canon_req.encode('utf-8')).hexdigest()}"
        )
        sig = hmac.new(self._signing_key(date_stamp), sts.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = {
            "x-tos-date": now,
            "x-tos-content-sha256": payload_hash,
            "Authorization": (
                f"TOS4-HMAC-SHA256 Credential={self.ak}/{date_stamp}/{self.region}/tos/request, "
                f"SignedHeaders={';'.join(signed)}, Signature={sig}"
            ),
        }
        if media_type:
            headers["Content-Type"] = media_type
        req = urllib.request.Request(f"https://{host}{self._canonical_uri(key)}", data=body, headers=headers, method=method)
        return urllib.request.urlopen(req, timeout=timeout)

    def head_meta(self, key: str) -> dict[str, Any] | None:
        try:
            with self._signed_request("HEAD", key, None, None, timeout=20) as resp:
                return {
                    "bytes": int(resp.headers.get("Content-Length") or 0),
                    "content_type": resp.headers.get("Content-Type") or "",
                }
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def put_bytes(self, key: str, data: bytes, media_type: str) -> str:
        meta = self.head_meta(key)
        if not meta or meta["bytes"] != len(data):
            with self._signed_request("PUT", key, data, media_type, timeout=180):
                pass
        return self.object_url(key)

    def get_bytes(self, key: str) -> bytes:
        with self._signed_request("GET", key, None, None, timeout=180) as resp:
            return resp.read()

    def public_direct_url(self, key: str) -> str:
        return f"https://{self._host()}{self._canonical_uri(key)}"

    def is_object_publicly_readable(self, key: str) -> bool:
        """Check whether the clean direct URL responds HTTP 200 to HEAD (required by Yingyue AI)."""
        try:
            r = httpx.head(self.public_direct_url(key), timeout=8.0, follow_redirects=True)
            return r.status_code == 200
        except Exception:
            return False

    def object_url(self, key: str, *, prefer_public_direct: bool = False) -> str:
        if self.public_read:
            return self.public_direct_url(key)
        if prefer_public_direct and self.is_object_publicly_readable(key):
            return self.public_direct_url(key)
        return self.presign_get_url(key, expires=7200)

    def test_connection(self) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "provider": "tos", "error": "Volcengine TOS 凭证未完整配置"}
        self.head_meta("video-gen/_health_probe_nonexistent")
        return {"ok": True, "provider": "tos", "bucket": self.bucket, "region": self.region, "endpoint": self.endpoint}

    def ensure_uploaded_url(
        self,
        local_path: Path | None,
        kind: str = "image",
        existing_tos_key: str | None = None,
        clean_metadata: bool = True,
        prefer_public_direct: bool = False,
    ) -> tuple[str, str]:
        """Upload file to TOS if absent (content-addressed by sha256) and return (https_url, tos_key)."""
        if not self.configured:
            raise RuntimeError("Volcengine TOS credentials are not configured")
        if (local_path is None or not Path(local_path).is_file()) and existing_tos_key:
            meta = self.head_meta(existing_tos_key)
            if meta:
                if kind == "image" and clean_metadata:
                    raw = self.get_bytes(existing_tos_key)
                    cleaned, cleaned_mime, _ = clean_image_for_yy(raw, max_edge=_reference_max_edge())
                    if cleaned is not raw:
                        digest = hashlib.sha256(cleaned).hexdigest()
                        ext = ALLOWED_IMAGE_MIMES.get(cleaned_mime, ".jpg")
                        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(existing_tos_key).stem) or "ref"
                        clean_key = f"video-gen/assets/{digest}/{safe_stem}{ext}"
                        self.put_bytes(clean_key, cleaned, cleaned_mime)
                        return self.object_url(clean_key, prefer_public_direct=prefer_public_direct), clean_key
                return self.object_url(existing_tos_key, prefer_public_direct=prefer_public_direct), existing_tos_key
            raise FileNotFoundError(f"Neither local file nor TOS object found for key={existing_tos_key}")
        assert local_path is not None
        data = Path(local_path).read_bytes()
        mime = sniff_mime(data, local_path.name)
        if kind == "image" and clean_metadata:
            cleaned, cleaned_mime, _ = clean_image_for_yy(data, max_edge=_reference_max_edge())
            if cleaned is not data:
                data = cleaned
                mime = cleaned_mime
                existing_tos_key = None
        if mime == "audio/x-wav":
            mime = "audio/wav"

        digest = hashlib.sha256(data).hexdigest()
        if existing_tos_key:
            meta = self.head_meta(existing_tos_key)
            if meta and meta["bytes"] == len(data):
                return self.object_url(existing_tos_key, prefer_public_direct=prefer_public_direct), existing_tos_key

        ext_map = {**ALLOWED_IMAGE_MIMES, **ALLOWED_VIDEO_MIMES, **ALLOWED_AUDIO_MIMES}
        ext = ext_map.get(mime, local_path.suffix.lower() or ".bin")
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", local_path.stem) or "ref"
        key = f"video-gen/assets/{digest}/{safe_stem}{ext}"
        self.put_bytes(key, data, mime)
        return self.object_url(key, prefer_public_direct=prefer_public_direct), key


class AliyunOssClient:
    """Pure-Python Aliyun OSS HMAC-SHA1 client (for seamless switch to same-region Aliyun OSS)."""

    def __init__(self, ak: str, sk: str, bucket: str, endpoint: str, public_read: bool = False):
        self.ak = ak.strip()
        self.sk = sk.strip()
        self.bucket = bucket.strip()
        self.endpoint = endpoint.strip().rstrip("/")
        self.public_read = bool(public_read)

    @property
    def configured(self) -> bool:
        return bool(self.ak and self.sk and self.bucket and self.endpoint)

    def _host(self) -> str:
        clean_ep = self.endpoint.replace("https://", "").replace("http://", "").rstrip("/")
        return f"{self.bucket}.{clean_ep}" if not clean_ep.startswith(f"{self.bucket}.") else clean_ep

    def _sign_req(self, method: str, key: str, body: bytes | None, content_type: str = "", timeout: int = 180):
        date_str = email.utils.formatdate(usegmt=True)
        canonical_res = f"/{self.bucket}/{key.lstrip('/')}"
        sts = f"{method}\n\n{content_type}\n{date_str}\n{canonical_res}"
        sig = base64.b64encode(hmac.new(self.sk.encode("utf-8"), sts.encode("utf-8"), hashlib.sha1).digest()).decode("ascii")
        headers = {"Date": date_str, "Authorization": f"OSS {self.ak}:{sig}"}
        if content_type:
            headers["Content-Type"] = content_type
        url = f"https://{self._host()}/{urllib.parse.quote(key.lstrip('/'), safe='/')}"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        return urllib.request.urlopen(req, timeout=timeout)

    def head_meta(self, key: str) -> dict[str, Any] | None:
        try:
            with self._sign_req("HEAD", key, None, "", timeout=20) as resp:
                return {"bytes": int(resp.headers.get("Content-Length") or 0)}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def put_bytes(self, key: str, data: bytes, media_type: str) -> str:
        meta = self.head_meta(key)
        if not meta or meta["bytes"] != len(data):
            with self._sign_req("PUT", key, data, media_type, timeout=180):
                pass
        return f"https://{self._host()}/{urllib.parse.quote(key.lstrip('/'), safe='/')}"

    def get_bytes(self, key: str) -> bytes:
        with self._sign_req("GET", key, None, "", timeout=180) as resp:
            return resp.read()

    def test_connection(self) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "provider": "oss", "error": "阿里云 OSS 凭证未完整配置"}
        self.head_meta("video-gen/_health_probe_nonexistent")
        return {"ok": True, "provider": "oss", "bucket": self.bucket, "endpoint": self.endpoint}


class S3CompatClient:
    """Pure-Python AWS SigV4 client compatible with Tencent COS (cos.<region>.myqcloud.com) & S3/MinIO."""

    def __init__(self, ak: str, sk: str, bucket: str, region: str, endpoint: str, public_read: bool = False):
        self.ak = ak.strip()
        self.sk = sk.strip()
        self.bucket = bucket.strip()
        self.region = region.strip() or "ap-guangzhou"
        self.endpoint = endpoint.strip().rstrip("/")
        self.public_read = bool(public_read)

    @property
    def configured(self) -> bool:
        return bool(self.ak and self.sk and self.bucket and self.endpoint)

    def _host(self) -> str:
        clean_ep = self.endpoint.replace("https://", "").replace("http://", "").rstrip("/")
        return f"{self.bucket}.{clean_ep}" if not clean_ep.startswith(f"{self.bucket}.") else clean_ep

    def _signing_key(self, date_stamp: str) -> bytes:
        def _d(seed: bytes, v: str) -> bytes:
            return hmac.new(seed, v.encode("utf-8"), hashlib.sha256).digest()

        return _d(_d(_d(_d(f"AWS4{self.sk}".encode("utf-8"), date_stamp), self.region), "s3"), "aws4_request")

    def _sign_req(self, method: str, key: str, body: bytes | None, content_type: str | None = None, timeout: int = 180):
        host = self._host()
        now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now[:8]
        canon_uri = "/" + "/".join(urllib.parse.quote(p, safe="") for p in key.lstrip("/").split("/"))
        payload_hash = hashlib.sha256(body if body is not None else b"").hexdigest()
        signed = ["host", "x-amz-content-sha256", "x-amz-date"]
        hvals = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": now}
        canon_h = "".join(f"{k}:{hvals[k]}\n" for k in signed)
        canon_req = f"{method}\n{canon_uri}\n\n{canon_h}\n{';'.join(signed)}\n{payload_hash}"
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        sts = f"AWS4-HMAC-SHA256\n{now}\n{scope}\n{hashlib.sha256(canon_req.encode('utf-8')).hexdigest()}"
        sig = hmac.new(self._signing_key(date_stamp), sts.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = {
            "x-amz-date": now,
            "x-amz-content-sha256": payload_hash,
            "Authorization": f"AWS4-HMAC-SHA256 Credential={self.ak}/{scope}, SignedHeaders={';'.join(signed)}, Signature={sig}",
        }
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(f"https://{host}{canon_uri}", data=body, headers=headers, method=method)
        return urllib.request.urlopen(req, timeout=timeout)

    def head_meta(self, key: str) -> dict[str, Any] | None:
        try:
            with self._sign_req("HEAD", key, None, None, timeout=20) as resp:
                return {"bytes": int(resp.headers.get("Content-Length") or 0)}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def put_bytes(self, key: str, data: bytes, media_type: str) -> str:
        meta = self.head_meta(key)
        if not meta or meta["bytes"] != len(data):
            with self._sign_req("PUT", key, data, media_type, timeout=180):
                pass
        return f"https://{self._host()}/{urllib.parse.quote(key.lstrip('/'), safe='/')}"

    def get_bytes(self, key: str) -> bytes:
        with self._sign_req("GET", key, None, None, timeout=180) as resp:
            return resp.read()

    def test_connection(self) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "provider": "cos", "error": "腾讯云 COS / S3 凭证未完整配置"}
        self.head_meta("video-gen/_health_probe_nonexistent")
        return {"ok": True, "provider": "cos", "bucket": self.bucket, "region": self.region, "endpoint": self.endpoint}


# ==============================================================================
# Unified DB-Configurable Object Storage Facade
# ==============================================================================
def load_object_storage_config(db: Session | None = None) -> dict[str, Any]:
    """Read live object storage config from Admin DB (falling back cleanly to env Volcengine TOS)."""
    s = get_settings()
    env_has_tos = bool(s.TOS_ACCESS_KEY_ID and s.TOS_SECRET_ACCESS_KEY and s.TOS_BUCKET)
    cfg: dict[str, Any] = {
        "provider": "tos" if env_has_tos else "local",
        "bucket": s.TOS_BUCKET if env_has_tos else "",
        "region": s.TOS_REGION or "cn-beijing",
        "endpoint": s.TOS_ENDPOINT or "https://tos-cn-beijing.volces.com",
        "access_key_id": s.TOS_ACCESS_KEY_ID,
        "secret_access_key": s.TOS_SECRET_ACCESS_KEY,
        "public_read": bool(s.TOS_PUBLIC_READ),
        "prefix": "video-gen/enterprise-assets",
        "auto_sync_cloud": True,
    }
    if db is not None:
        from app.models.entities import PlatformConfig

        row = db.get(PlatformConfig, "object_storage")
        if row and isinstance(row.value, dict):
            v = row.value
            cfg["provider"] = str(v.get("provider") or cfg["provider"]).lower()
            cfg["bucket"] = str(v.get("bucket") or cfg["bucket"])
            cfg["region"] = str(v.get("region") or cfg["region"])
            cfg["endpoint"] = str(v.get("endpoint") or cfg["endpoint"])
            cfg["public_read"] = bool(v.get("public_read", cfg["public_read"]))
            cfg["prefix"] = str(v.get("prefix") or cfg["prefix"]).strip("/") or "video-gen/enterprise-assets"
            cfg["auto_sync_cloud"] = bool(v.get("auto_sync_cloud", True))
            if v.get("access_key_encrypted"):
                cfg["access_key_id"] = decrypt_secret(v["access_key_encrypted"])
            if v.get("secret_key_encrypted"):
                cfg["secret_access_key"] = decrypt_secret(v["secret_key_encrypted"])
    return cfg


def get_public_storage_summary(db: Session | None = None) -> dict[str, Any]:
    cfg = load_object_storage_config(db)
    prov = cfg["provider"]
    labels = {
        "tos": "火山引擎 TOS（对象存储 + 本地热缓存双写）",
        "oss": "阿里云 OSS（对象存储 + 本地热缓存双写）",
        "cos": "腾讯云 COS / S3（对象存储 + 本地热缓存双写）",
        "local": "本地持久化存储卷（未开启云端同步）",
    }
    return {
        "provider": prov,
        "provider_label": labels.get(prov, prov),
        "bucket": cfg["bucket"],
        "region": cfg["region"],
        "endpoint": cfg["endpoint"],
        "public_read": cfg["public_read"],
        "prefix": cfg["prefix"],
        "auto_sync_cloud": cfg["auto_sync_cloud"],
        "has_credentials": bool(cfg["access_key_id"] and cfg["secret_access_key"]),
        "access_key_masked": mask_secret(cfg["access_key_id"]) if cfg["access_key_id"] else "",
        "secret_key_masked": mask_secret(cfg["secret_access_key"]) if cfg["secret_access_key"] else "",
    }


def _build_cloud_client(cfg: dict[str, Any]):
    prov = cfg["provider"]
    if prov == "tos":
        return VolcTosClient(
            ak=cfg["access_key_id"],
            sk=cfg["secret_access_key"],
            bucket=cfg["bucket"],
            region=cfg["region"],
            endpoint=cfg["endpoint"],
            public_read=cfg["public_read"],
        )
    if prov == "oss":
        return AliyunOssClient(
            ak=cfg["access_key_id"],
            sk=cfg["secret_access_key"],
            bucket=cfg["bucket"],
            endpoint=cfg["endpoint"],
            public_read=cfg["public_read"],
        )
    if prov in {"cos", "s3"}:
        return S3CompatClient(
            ak=cfg["access_key_id"],
            sk=cfg["secret_access_key"],
            bucket=cfg["bucket"],
            region=cfg["region"],
            endpoint=cfg["endpoint"],
            public_read=cfg["public_read"],
        )
    return None


def sync_bytes_to_cloud_storage(
    db: Session | None,
    *,
    data: bytes,
    sha256_hex: str,
    filename: str,
    mime: str,
    kind: str,
) -> dict[str, Any]:
    """
    Upload asset bytes to active Cloud Object Storage (TOS / OSS / COS) using SHA-256 content-addressed key.
    Gracefully degrades to `local_only` if cloud is disabled or temporarily unreachable so UX never breaks.
    """
    cfg = load_object_storage_config(db)
    prov = cfg["provider"]
    if prov == "local" or not cfg["auto_sync_cloud"]:
        return {
            "storage_backend": "local",
            "storage_bucket": None,
            "tos_key": None,
            "storage_url": None,
            "sync_status": "local_only",
            "sync_error": None,
        }
    client = _build_cloud_client(cfg)
    if not client or not client.configured:
        return {
            "storage_backend": "local",
            "storage_bucket": None,
            "tos_key": None,
            "storage_url": None,
            "sync_status": "local_only",
            "sync_error": "云对象存储凭证未完整配置",
        }
    ext_map = {**ALLOWED_IMAGE_MIMES, **ALLOWED_VIDEO_MIMES, **ALLOWED_AUDIO_MIMES}
    ext = ext_map.get(mime, Path(filename).suffix.lower() or ".bin")
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).stem)[:64] or kind
    key = f"{cfg['prefix']}/{kind}s/{sha256_hex[:2]}/{sha256_hex}/{safe_stem}{ext}"
    try:
        url = client.put_bytes(key, data, mime)
        return {
            "storage_backend": prov,
            "storage_bucket": cfg["bucket"],
            "tos_key": key,
            "storage_url": url,
            "sync_status": "synced",
            "sync_error": None,
        }
    except Exception as exc:
        logger.warning("Cloud storage sync (%s) failed for %s: %s", prov, filename, exc)
        return {
            "storage_backend": prov,
            "storage_bucket": cfg["bucket"],
            "tos_key": None,
            "storage_url": None,
            "sync_status": "local_only",
            "sync_error": str(exc)[:300],
        }


def download_from_cloud_storage(db: Session | None, storage_backend: str, key: str) -> bytes | None:
    """Read-through recovery: restore missing local cache file directly from Cloud Object Storage."""
    if not key or storage_backend == "local":
        return None
    cfg = load_object_storage_config(db)
    cfg = {**cfg, "provider": storage_backend}
    client = _build_cloud_client(cfg)
    if not client or not client.configured:
        return None
    try:
        return client.get_bytes(key)
    except Exception as exc:
        logger.warning("Cloud read-through failed (%s/%s): %s", storage_backend, key, exc)
        return None


def test_cloud_storage_connection(db: Session | None) -> dict[str, Any]:
    cfg = load_object_storage_config(db)
    if cfg["provider"] == "local":
        return {"ok": True, "provider": "local", "message": "当前使用本地持久化存储卷"}
    client = _build_cloud_client(cfg)
    if not client:
        return {"ok": False, "provider": cfg["provider"], "error": "未知存储提供商"}
    try:
        return client.test_connection()
    except Exception as exc:
        return {"ok": False, "provider": cfg["provider"], "error": str(exc)}
