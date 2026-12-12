"""Sand AI offline batch API — submit JSONL, poll progress, download the result manifest.

Batch differs from the Ark-compatible realtime route in two ways:

* the request body per line follows the **native** shape (`parts[]`, `aspectRatio`,
  `generateAudio`), not Ark's `content[]` / `ratio`
* creation returns a batch id immediately (202) and never blocks; results arrive in a
  JSONL manifest that is appended in completion order, matched back by `custom_id`

This module is deliberately provider-level only: it never touches pipeline bindings.
"""
from __future__ import annotations

import json
from typing import Any, Iterable

import httpx

DEFAULT_NATIVE_BASE = "https://api.sand.ai"
BATCH_PATH = "/v2/batches"


def native_base(base_url: str | None) -> str:
    """Strip the Ark compatibility suffix so the native `/v2/batches` path resolves."""
    base = (base_url or DEFAULT_NATIVE_BASE).rstrip("/")
    for suffix in ("/compatible/ark/api/v3", "/compatible/ark", "/api/v3"):
        if base.endswith(suffix):
            return base[: -len(suffix)].rstrip("/") or DEFAULT_NATIVE_BASE
    return base


def ark_content_to_parts(content: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Ark `content[]` items into native `parts[]` items.

    Ark uses ``image_url.url`` / ``audio_url.url`` with a ``role``; native uses
    ``reference_image.image`` / ``reference_audio.audio`` and no role.
    """
    parts: list[dict[str, Any]] = []
    for item in content or []:
        kind = str(item.get("type") or "")
        if kind == "text":
            parts.append({"type": "text", "text": str(item.get("text") or "")})
        elif kind == "image_url":
            url = str((item.get("image_url") or {}).get("url") or "")
            if url:
                parts.append({"type": "reference_image", "image": {"url": url}})
        elif kind == "audio_url":
            url = str((item.get("audio_url") or {}).get("url") or "")
            if url:
                parts.append({"type": "reference_audio", "audio": {"url": url}})
        elif kind == "video_url":
            url = str((item.get("video_url") or {}).get("url") or "")
            if url:
                parts.append({"type": "reference_video", "video": {"url": url}})
    return parts


def build_native_body(
    *,
    model: str,
    prompt: str,
    duration: int,
    ratio: str,
    resolution: str = "1080p",
    image_urls: Iterable[str] = (),
    audio_urls: Iterable[str] = (),
    generate_audio: bool = True,
) -> dict[str, Any]:
    """One batch line's `body`, in the shape `POST /v2/generations` documents."""
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    parts.extend({"type": "reference_image", "image": {"url": u}} for u in image_urls)
    parts.extend({"type": "reference_audio", "audio": {"url": u}} for u in audio_urls)
    return {
        "model": model,
        "parts": parts,
        "duration": max(4, min(30, int(duration))),
        "aspectRatio": ratio,
        "resolution": "1080p" if resolution not in {"1080p"} else resolution,
        "generateAudio": bool(generate_audio),
    }


def build_jsonl(requests: Iterable[dict[str, Any]]) -> bytes:
    """Serialize `[{"custom_id": ..., "body": {...}}]` into a UTF-8 JSONL payload."""
    lines: list[str] = []
    for row in requests:
        custom_id = str(row.get("custom_id") or "").strip()
        if not custom_id:
            raise ValueError("batch 每条请求必须有 custom_id")
        lines.append(json.dumps({"custom_id": custom_id, "body": row.get("body") or {}}, ensure_ascii=False))
    if not lines:
        raise ValueError("batch 请求为空")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _error(label: str, resp: httpx.Response) -> RuntimeError:
    detail = (resp.text or "").strip()[:400]
    return RuntimeError(f"{label} HTTP {resp.status_code}: {detail}")


class SandBatchClient:
    """Minimal client for Sand's offline batch endpoints."""

    def __init__(self, api_key: str, base_url: str | None = None):
        if not api_key:
            raise RuntimeError("Sand API Key 未配置")
        self.api_key = api_key
        self.base_url = native_base(base_url)

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if extra:
            headers.update(extra)
        return headers

    def create_batch(
        self,
        jsonl: bytes,
        *,
        completion_window: str = "72h",
        idempotency_key: str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Upload the JSONL file and return the batch object (202)."""
        headers = self._headers({"Idempotency-Key": idempotency_key} if idempotency_key else None)
        files = {"file": ("input.jsonl", jsonl, "application/x-ndjson")}
        data = {"completionWindow": completion_window}
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.post(f"{self.base_url}{BATCH_PATH}", headers=headers, files=files, data=data)
        if resp.status_code >= 400:
            raise _error("Sand 批次创建失败", resp)
        payload = resp.json()
        if not str(payload.get("id") or "").strip():
            raise RuntimeError(f"Sand 批次创建返回缺少 id: {payload}")
        return payload

    def get_batch(self, batch_id: str, *, timeout: float = 60.0) -> dict[str, Any]:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(f"{self.base_url}{BATCH_PATH}/{batch_id}", headers=self._headers())
        if resp.status_code >= 400:
            raise _error(f"Sand 批次查询失败 ({batch_id})", resp)
        return resp.json()

    def download_results(self, batch_id: str, *, timeout: float = 300.0) -> list[dict[str, Any]]:
        """Stream the result manifest and parse it into rows (match by `custom_id`)."""
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(f"{self.base_url}{BATCH_PATH}/{batch_id}/result", headers=self._headers())
        if resp.status_code >= 400:
            raise _error(f"Sand 批次结果下载失败 ({batch_id})", resp)
        rows: list[dict[str, Any]] = []
        for line in resp.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows


# ==============================================================================
# Batch reconciliation: the non-blocking half of the flow.
# ==============================================================================
def due_for_poll(last_synced_at: Any, now: Any, interval_seconds: int) -> bool:
    """True when a batch has not been checked within `interval_seconds`."""
    if interval_seconds <= 0:
        return False
    if last_synced_at is None:
        return True
    try:
        return (now - last_synced_at).total_seconds() >= interval_seconds
    except TypeError:  # naive vs aware datetimes from older rows
        return True


def sync_due_batches(
    db: Any,
    client: "SandBatchClient",
    *,
    now: Any = None,
    interval_seconds: int = 7200,
    download_dir: Any = None,
    force: bool = False,
) -> dict[str, Any]:
    """Poll every due batch once; collect the manifest for finished ones.

    Called by the Celery beat task and by `scripts/sand_batch.py sync`. Never raises for a
    single bad batch: each failure is recorded on its row and the loop continues.
    """
    from datetime import datetime, timezone
    from pathlib import Path

    from sqlalchemy import select

    from app.models.entities import SandBatch

    now = now or datetime.now(timezone.utc)
    rows = db.scalars(
        select(SandBatch).where(SandBatch.status.in_(("submitted", "running"))).order_by(SandBatch.created_at.asc())
    ).all()

    checked = collected = skipped = 0
    errors: list[str] = []
    for row in rows:
        if not force and not due_for_poll(row.last_synced_at, now, interval_seconds):
            skipped += 1
            continue
        try:
            data = client.get_batch(row.batch_id)
        except Exception as exc:
            row.error = str(exc)[:400]
            row.last_synced_at = now
            errors.append(f"{row.batch_id}: {exc}")
            continue
        checked += 1
        row.status = str(data.get("status") or row.status)
        row.progress = data.get("progress") or {}
        row.last_synced_at = now
        pause = data.get("pause") or {}
        if pause:
            row.error = f"paused:{pause.get('reason') or 'unknown'}"

        if row.status == "finished":
            try:
                results = client.download_results(row.batch_id)
            except Exception as exc:
                row.error = str(exc)[:400]
                errors.append(f"{row.batch_id}: {exc}")
                continue
            if download_dir is not None:
                out = Path(download_dir) / f"{row.batch_id}.jsonl"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in results), encoding="utf-8")
                row.result_path = str(out)
            row.succeeded = sum(1 for r in results if str(r.get("status")) == "succeeded")
            row.failed = sum(1 for r in results if str(r.get("status")) != "succeeded")
            row.status = "collected"
            collected += 1

    db.commit()
    return {"checked": checked, "collected": collected, "skipped": skipped, "errors": errors}
