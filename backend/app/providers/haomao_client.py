"""Haomao (好猫) relay video client — Volcengine-style `/api/v3/contents/generations/tasks` route.

Interface-parity with `YingyueVideoClient` so pipelines can swap providers without changes:

    client = build_video_client(binding.primary)   # provider=haomao | yingyue
    result = client.generate_video(db, prompt=..., image_paths=[...], audio_paths=[...], ...)

Differences from Yingyue:
* body is the Volc `content[]` shape (text + image_url/audio_url with roles) instead of `{prompt, images[], audios[]}`
* model id comes from the tool row's `model_name` (or a non-`yy-` `requested_model_id`)
* task lifecycle is queued/pending → processing → succeeded, result at `content.video_url`
* no automatic resubmit on network errors: a paid task must never be duplicated, so failures surface with
  the message that no retry happened (the caller can inspect/retry deliberately).
"""
from __future__ import annotations

import json
import logging
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.storage import VolcTosClient
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)

TASK_PATH = "/api/v3/contents/generations/tasks"
MODELS_PATH = "/v1/models"
DEFAULT_BASE_URL = "https://haomao.pro"

SUCCESS_STATUSES = {"succeeded", "completed", "success"}
FAILURE_STATUSES = {"failed", "cancelled", "expired"}
PENDING_STATUSES = {"queued", "pending", "processing", "running", "in_progress"}

# Known model capabilities on the Haomao relay. Only ranges we have actually exercised are
# listed as supported; anything else falls back to the conservative defaults below.
MODEL_CAPABILITIES: dict[str, dict[str, Any]] = {
    "seedance-2.0": {
        "family": "seedance-2.0",
        "resolution": "720p",
        "resolutions": ["480p", "720p"],
        "durations": [5, 10, 15],
        "max_prompt_chars": 10000,
    },
    "seedance-2.0-fast": {
        "family": "seedance-2.0",
        "resolution": "720p",
        "resolutions": ["720p"],
        "durations": [5, 10, 15],
        "max_prompt_chars": 10000,
    },
    "seedance-2.5": {
        "family": "seedance-2.5",
        "resolution": "720p",
        "resolutions": ["720p", "1080p"],
        "durations": [5, 10, 15],
        "max_prompt_chars": 20000,
    },
    "seedance-2.5-flash": {
        "family": "seedance-2.5",
        "resolution": "720p",
        "resolutions": ["720p"],
        "durations": [5, 10, 15],
        "max_prompt_chars": 20000,
    },
}


def model_capabilities(model: str) -> dict[str, Any]:
    """Capability block for a Haomao model id, falling back to family heuristics."""
    mid = (model or "").strip().lower()
    if mid in MODEL_CAPABILITIES:
        return dict(MODEL_CAPABILITIES[mid])
    family = infer_family(mid)
    resolutions = ["720p", "1080p"] if family == "seedance-2.5" else (["480p", "720p"] if family == "seedance-2.0" else ["720p"])
    return {
        "family": family,
        "resolution": "720p",
        "resolutions": resolutions,
        "durations": [5, 10, 15],
        "max_prompt_chars": 20000 if family == "seedance-2.5" else 10000,
        "max_images": 9,
        "max_audios": 3,
        "generate_audio": True,
    }


# Seedance 2.0 family caps used when the tool row carries no explicit capabilities.
DEFAULT_CAPABILITIES: dict[str, Any] = {
    "resolution": "720p",
    "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
    "durations": [5, 10, 15],
    "max_prompt_chars": 10000,
    "max_images": 9,
    "max_audios": 3,
}


def format_haomao_error(status_code: int, text: str) -> str:
    """Compact a new-api style error body (`{"error":{"message":...}}`) into one line."""
    raw = (text or "").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("code") or "").strip()
                if msg:
                    return f"HTTP {status_code}: {msg}"
            elif err:
                return f"HTTP {status_code}: {str(err)[:300]}"
            if parsed.get("message"):
                return f"HTTP {status_code}: {str(parsed['message'])[:300]}"
    except Exception:
        pass
    return f"HTTP {status_code}: {raw[:350] or 'request failed'}"


def infer_family(model: str) -> str:
    m = (model or "").lower()
    if "seedance-2.5" in m:
        return "seedance-2.5"
    if "seedance-2.0" in m:
        return "seedance-2.0"
    return "haomao"


def resolve_model_id(tool: ResolvedTool, requested_model_id: str | None, label: str = "好猫") -> str:
    """Prefer an explicit non-Yingyue model id; otherwise fall back to the tool row's own model."""
    requested = (requested_model_id or "").strip()
    if requested and not requested.startswith("yy-"):
        return requested
    model = (tool.model_name or "").strip()
    if not model:
        raise RuntimeError(f"{label}工具 {tool.code} 未配置模型名（model_name），无法生成视频")
    return model


def build_volc_content(prompt: str, image_urls: list[str], audio_urls: list[str]) -> list[dict[str, Any]]:
    """Volc multimodal content array: text first, then reference images, then reference audio."""
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for url in image_urls:
        content.append({"type": "image_url", "image_url": {"url": url}, "role": "reference_image"})
    for url in audio_urls:
        content.append({"type": "audio_url", "audio_url": {"url": url}, "role": "reference_audio"})
    return content


def build_volc_body(
    *,
    model: str,
    prompt: str,
    duration: int,
    ratio: str,
    resolution: str,
    image_urls: list[str],
    audio_urls: list[str],
    generate_audio: bool = True,
    watermark: bool = False,
    seed: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "content": build_volc_content(prompt, image_urls, audio_urls),
        "duration": int(duration),
        "ratio": ratio,
        "resolution": resolution,
        "generate_audio": bool(generate_audio),
        "watermark": bool(watermark),
    }
    if seed is not None:
        body["seed"] = int(seed)
    return body


def validate_request(
    tool: ResolvedTool,
    *,
    prompt: str,
    duration: int,
    ratio: str,
    resolution: str,
    image_count: int,
    audio_count: int,
) -> None:
    """Fail before spending money when the chosen model clearly cannot carry the request."""
    caps = {**DEFAULT_CAPABILITIES, **(tool.capabilities or {})}
    max_chars = int(caps.get("max_prompt_chars") or 0)
    if max_chars and len(prompt) > max_chars:
        raise RuntimeError(f"提示词 {len(prompt)} 字超过 {tool.name} 上限 {max_chars} 字")
    max_images = int(caps.get("max_images") or 0)
    if max_images and image_count > max_images:
        raise RuntimeError(f"参考图 {image_count} 张超过 {tool.name} 上限 {max_images} 张")
    max_audios = int(caps.get("max_audios") or 0)
    if max_audios and audio_count > max_audios:
        raise RuntimeError(f"参考音频 {audio_count} 条超过 {tool.name} 上限 {max_audios} 条")
    durations = [int(d) for d in (caps.get("durations") or []) if isinstance(d, (int, float))]
    if durations and int(duration) not in durations:
        raise RuntimeError(f"{tool.name} 不支持 {duration}s，可用时长：{durations}")
    ratios = [str(r) for r in (caps.get("ratios") or [])]
    if ratios and ratio not in ratios:
        raise RuntimeError(f"{tool.name} 不支持画幅 {ratio}，可用画幅：{ratios}")
    resolutions = [str(r) for r in (caps.get("resolutions") or [])]
    if resolutions and resolution not in resolutions:
        raise RuntimeError(f"{tool.name} 不支持清晰度 {resolution}，可用清晰度：{resolutions}")


class HaomaoVideoClient:
    """Submit → poll → download against the Haomao relay's Volc-compatible video API."""

    label = "好猫"
    default_base_url = DEFAULT_BASE_URL

    def __init__(self, tool: ResolvedTool):
        if not tool.api_key:
            raise RuntimeError(f"{self.label} API Key 未配置，请在管理后台 → 基础模型工具配置中填写 {tool.code} 的密钥")
        self.tool = tool
        self.base_url = (tool.base_url or self.default_base_url).rstrip("/")
        self.api_key = tool.api_key

    # ---- HTTP helpers -------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _client(self, timeout: float = 120.0) -> httpx.Client:
        return httpx.Client(timeout=timeout, follow_redirects=True)

    def list_models(self) -> list[dict[str, Any]]:
        with self._client(40.0) as client:
            resp = client.get(f"{self.base_url}{MODELS_PATH}", headers={"Authorization": f"Bearer {self.api_key}"})
        if resp.status_code >= 400:
            raise RuntimeError(f"{self.label} /v1/models 失败 {format_haomao_error(resp.status_code, resp.text)}")
        payload = resp.json()
        items = payload.get("data", payload) if isinstance(payload, dict) else payload
        return [m for m in items if isinstance(m, dict)] if isinstance(items, list) else []

    def health(self) -> dict[str, Any]:
        models = self.list_models()
        ids = [str(m.get("id") or "") for m in models]
        return {
            "ok": True,
            "code": self.tool.code,
            "base_url": self.base_url,
            "models_count": len(ids),
            "model_available": (self.tool.model_name in ids) if self.tool.model_name else None,
        }

    # ---- Generation ---------------------------------------------------------
    def model_for(self, requested_model_id: str | None) -> str:
        """Model id to send upstream (subclasses may pin their own catalog)."""
        return resolve_model_id(self.tool, requested_model_id, self.label)

    def family_for(self, model: str) -> str:
        """Model family reported back to the pipelines (overridden by subclasses)."""
        return infer_family(model)

    def build_request_body(
        self,
        *,
        model: str,
        prompt: str,
        duration: int,
        ratio: str,
        resolution: str,
        image_urls: list[str],
        audio_urls: list[str],
        caps: dict[str, Any],
    ) -> dict[str, Any]:
        """Override point for relays that accept the Ark shape but reject some fields."""
        return build_volc_body(
            model=model,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution=resolution,
            image_urls=image_urls,
            audio_urls=audio_urls,
            generate_audio=bool(caps.get("generate_audio", True)),
            watermark=bool(caps.get("watermark", False)),
            seed=caps.get("seed") if isinstance(caps.get("seed"), int) else None,
        )

    def generate_video(
        self,
        db: Session,
        *,
        prompt: str,
        duration: int,
        ratio: str,
        resolution: str,
        image_paths: list[tuple[Path, str | None]],
        audio_paths: list[tuple[Path, str | None]] = (),
        requested_model_id: str | None = None,
        use_plaza_router: bool = False,
        allowed_families: list[str] | None = None,
        timeout_seconds: int = 900,
        poll_seconds: int = 6,
        output_path: Path,
        on_submitted: Any = None,
        idempotency_seed: str | None = None,
        submit_retry_delays: tuple[int, ...] = (),
        **_: Any,
    ) -> dict[str, Any]:
        """Extra keyword arguments are accepted and ignored on purpose.

        The pipelines call every video client with the same keyword set (Yingyue-only
        knobs such as `preferred_models` / `tier_scoped` included). A relay that speaks
        the Ark shape has no use for them, but it must not raise TypeError when a task
        explicitly selects it.
        """
        tos_cfg = self.tool.extra_config or {}
        tos = VolcTosClient(
            bucket=tos_cfg.get("tos_bucket") or None,
            region=tos_cfg.get("tos_region") or None,
            endpoint=tos_cfg.get("tos_endpoint") or None,
            public_read=tos_cfg.get("tos_public_read"),
        )
        if (image_paths or audio_paths) and not tos.configured:
            raise RuntimeError(f"火山引擎 TOS 凭证未配置，无法上传{self.label}参考素材链接")

        settings = get_settings()
        clean_images = bool(settings.YINGYUE_CLEAN_IMAGES)
        image_urls: list[str] = []
        for p, tkey in image_paths:
            url, _ = tos.ensure_uploaded_url(
                p, kind="image", existing_tos_key=tkey, clean_metadata=clean_images, prefer_public_direct=True
            )
            image_urls.append(url)
        audio_urls: list[str] = []
        for p, tkey in audio_paths:
            url, _ = tos.ensure_uploaded_url(
                p, kind="audio", existing_tos_key=tkey, clean_metadata=False, prefer_public_direct=True
            )
            audio_urls.append(url)
        logger.info(
            "Haomao ref URLs prepared: images=%d audios=%d urls=%s",
            len(image_urls),
            len(audio_urls),
            [u.split("?", 1)[0] for u in image_urls],
        )

        model = self.model_for(requested_model_id)
        caps = {**DEFAULT_CAPABILITIES, **model_capabilities(model), **(self.tool.capabilities or {})}
        supported_res = [str(r) for r in (caps.get("resolutions") or [])]
        actual_res = (
            resolution
            if (not supported_res or resolution in supported_res)
            else str(caps.get("resolution") or supported_res[0] or resolution or "720p")
        )
        validate_request(
            self.tool,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution=actual_res,
            image_count=len(image_urls),
            audio_count=len(audio_urls),
        )

        body = self.build_request_body(
            model=model,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution=actual_res,
            image_urls=image_urls,
            audio_urls=audio_urls,
            caps=caps,
        )

        started = time.monotonic()
        with self._client(180.0) as client:
            try:
                resp = client.post(f"{self.base_url}{TASK_PATH}", headers=self._headers(), json=body)
            except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                # Never resubmit automatically: a paid task may already exist upstream.
                raise RuntimeError(
                    f"{self.label}提交网络/超时异常（为避免重复计费未自动重发，请先核对后台任务列表）：{exc}"
                ) from exc
            if resp.status_code >= 400:
                raise RuntimeError(f"{self.label}提交失败 ({model}): {format_haomao_error(resp.status_code, resp.text)}")
            task_data = resp.json()
            task_id = str(task_data.get("id") or task_data.get("task_id") or "").strip()
            if not task_id:
                raise RuntimeError(f"{self.label}返回缺少 task_id: {task_data}")
            if on_submitted:
                on_submitted(task_id, model)

            deadline = time.monotonic() + timeout_seconds
            last: dict[str, Any] = task_data
            while True:
                time.sleep(max(3, poll_seconds))
                st_resp = client.get(f"{self.base_url}{TASK_PATH}/{urllib.parse.quote(task_id)}", headers=self._headers())
                if st_resp.status_code >= 500:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"{self.label}轮询超时，保留原任务 task_id={task_id}")
                    continue
                if st_resp.status_code >= 400:
                    raise RuntimeError(
                        f"{self.label}查询任务失败 {format_haomao_error(st_resp.status_code, st_resp.text)} (task_id={task_id})"
                    )
                last = st_resp.json()
                status = str(last.get("status") or "").lower()
                if status in SUCCESS_STATUSES:
                    video_url = str((last.get("content") or {}).get("video_url") or "").strip()
                    if not video_url:
                        raise RuntimeError(f"{self.label}任务成功但缺少 video_url: {last}")
                    dl = client.get(video_url, timeout=300.0)
                    dl.raise_for_status()
                    video_bytes = dl.content
                    if not video_bytes or b"ftyp" not in video_bytes[:64]:
                        raise RuntimeError(f"{self.label}下载的内容不是合法 MP4 文件")
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    output_path.write_bytes(video_bytes)
                    latency_ms = int((time.monotonic() - started) * 1000)
                    cost = self.tool.calc_cost(calls=1, seconds=float(duration))
                    return {
                        "model": str(last.get("model") or model),
                        "family": self.family_for(str(last.get("model") or model)),
                        "resolution": str(last.get("resolution") or actual_res),
                        "task_id": task_id,
                        "yy_task_id": task_id,  # pipeline contract keeps this key name
                        "output_path": str(output_path),
                        "size_bytes": len(video_bytes),
                        "cost_yuan": cost,
                        "latency_ms": latency_ms,
                        "image_urls": image_urls,
                        "audio_urls": audio_urls,
                        "duration": last.get("duration") or duration,
                        "ratio": last.get("ratio") or ratio,
                        "seed": last.get("seed"),
                        "usage": last.get("usage") or {},
                        "fallback_errors": [],
                    }
                if status in FAILURE_STATUSES:
                    raise RuntimeError(f"{self.label}任务 {status} (task_id={task_id}): {last.get('error') or last}")
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"{self.label}视频生成超时，任务仍在运行中 (task_id={task_id}, 最后状态={last.get('status')})"
                    )


