"""Local media storage + Volcengine TOS v4 uploader (for YY reference links) with EXIF/ICC cleaning."""
from __future__ import annotations

import hashlib
import hmac
import io
import mimetypes
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageCms, ImageOps

from app.core.config import get_settings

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
        return "video/quicktime" if data[8:12] == b"qt  " else "video/mp4"
    if data.startswith(b"\x1aE\xdf\xa3"):
        return "video/webm"
    guessed, _ = mimetypes.guess_type(filename)
    return (declared or guessed or "application/octet-stream").split(";")[0].strip().lower()


def clean_image_for_yy(data: bytes, quality: int = 95, max_edge: int = 4096, min_edge: int = 512) -> tuple[bytes, str]:
    """Strip EXIF/ICC profiles & normalize dimensions for YY Seedance (prevents INVALID_REFERENCE)."""
    img = Image.open(io.BytesIO(data))
    img.load()
    has_meta = bool(img.getexif()) or bool(img.info.get("icc_profile"))
    oversized = max(img.size) > max_edge
    undersized = min(img.size) < min_edge
    progressive = bool(img.info.get("progressive"))
    if (
        not has_meta
        and not oversized
        and not undersized
        and not progressive
        and img.format in {"JPEG", "PNG", "WEBP"}
        and img.mode in {"RGB", "RGBA"}
    ):
        mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[img.format]
        return data, mime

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
    if max(img.size) > max_edge:
        r = max_edge / max(img.size)
        img = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))), Image.Resampling.LANCZOS)
    elif min(img.size) < min_edge:
        r = min_edge / min(img.size)
        img = img.resize((round(img.width * r), round(img.height * r)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), "image/jpeg"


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


class VolcTosClient:
    """Pure-Python Volcengine TOS4-HMAC-SHA256 client for YY reference media links."""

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

    def _signed_request(self, method: str, key: str, body: bytes | None, media_type: str | None) -> Any:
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
        return urllib.request.urlopen(req, timeout=180)

    def head_meta(self, key: str) -> dict[str, Any] | None:
        try:
            with self._signed_request("HEAD", key, None, None) as resp:
                return {
                    "bytes": int(resp.headers.get("Content-Length") or 0),
                    "content_type": resp.headers.get("Content-Type") or "",
                }
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def object_url(self, key: str) -> str:
        if self.public_read:
            return f"https://{self._host()}{self._canonical_uri(key)}"
        return self.presign_get_url(key, expires=86400)

    def ensure_uploaded_url(
        self,
        local_path: Path | None,
        kind: str = "image",
        existing_tos_key: str | None = None,
        clean_metadata: bool = True,
    ) -> tuple[str, str]:
        """Upload file to TOS if absent (content-addressed by sha256) and return (https_url, tos_key)."""
        if not self.configured:
            raise RuntimeError("Volcengine TOS credentials are not configured")
        if (local_path is None or not Path(local_path).is_file()) and existing_tos_key:
            meta = self.head_meta(existing_tos_key)
            if meta:
                return self.object_url(existing_tos_key), existing_tos_key
            raise FileNotFoundError(f"Neither local file nor TOS object found for key={existing_tos_key}")
        assert local_path is not None
        data = Path(local_path).read_bytes()
        mime = sniff_mime(data, local_path.name)
        if kind == "image" and clean_metadata:
            cleaned, cleaned_mime = clean_image_for_yy(data)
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
                return self.object_url(existing_tos_key), existing_tos_key

        ext_map = {**ALLOWED_IMAGE_MIMES, **ALLOWED_VIDEO_MIMES, **ALLOWED_AUDIO_MIMES}
        ext = ext_map.get(mime, local_path.suffix.lower() or ".bin")
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", local_path.stem) or "ref"
        key = f"video-gen/assets/{digest}/{safe_stem}{ext}"
        meta = self.head_meta(key)
        if not meta or meta["bytes"] != len(data):
            with self._signed_request("PUT", key, data, mime):
                pass
        return self.object_url(key), key
