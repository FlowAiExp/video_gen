"""Unified AI Image Generation / Scene Fusion client for gpt-image-2.6 & gemini-3.1-flash-image."""
from __future__ import annotations

import base64
import io
import logging
import re
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from app.core.storage import sniff_mime
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)


def _openai_v1_base(base_url: str) -> str:
    base = base_url.rstrip("/")
    for suffix in ("/v1beta/models", "/v1beta", "/v1/models", "/v1"):
        if base.endswith(suffix):
            return base[: -len(suffix)] + "/v1"
    return f"{base}/v1"


def _map_openai_size(aspect_ratio: str) -> str:
    if aspect_ratio in {"16:9", "4:3", "3:2"}:
        return "1536x1024"
    if aspect_ratio == "1:1":
        return "1024x1024"
    return "1024x1536"


def _map_ark_seedream_size(aspect_ratio: str) -> str:
    if aspect_ratio == "16:9":
        return "2560x1440"
    if aspect_ratio in {"4:3", "3:2"}:
        return "2304x1728"
    if aspect_ratio == "3:4":
        return "1728x2304"
    if aspect_ratio == "1:1":
        return "2048x2048"
    return "1440x2560"


def _normalize_ref(path: Path, idx: int) -> tuple[str, bytes, str]:
    raw = path.read_bytes()
    mime = sniff_mime(raw, path.name)
    ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    if mime in ext_map:
        return f"ref_{idx}{ext_map[mime]}", raw, mime
    buf = io.BytesIO()
    Image.open(io.BytesIO(raw)).convert("RGBA").save(buf, format="PNG")
    return f"ref_{idx}.png", buf.getvalue(), "image/png"


def _download_or_decode(client: httpx.Client, ref: str) -> tuple[bytes | None, str]:
    ref = (ref or "").strip()
    if not ref:
        return None, "image/png"
    m = re.search(r"data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)", ref)
    if m:
        raw = base64.b64decode(re.sub(r"\s+", "", m.group(2)))
        return raw, sniff_mime(raw, declared=m.group(1))
    if ref.startswith(("http://", "https://")):
        r = client.get(ref, timeout=90.0)
        r.raise_for_status()
        return r.content, sniff_mime(r.content, declared=r.headers.get("content-type"))
    return None, "image/png"


def _extract_openai_image(client: httpx.Client, payload: dict[str, Any]) -> tuple[bytes | None, str]:
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        if item.get("b64_json"):
            raw = base64.b64decode(re.sub(r"\s+", "", str(item["b64_json"])))
            return raw, sniff_mime(raw)
        if item.get("url"):
            raw, mime = _download_or_decode(client, str(item["url"]))
            if raw:
                return raw, mime

    for choice in payload.get("choices") or []:
        msg = (choice or {}).get("message") or {}
        for img_item in msg.get("images") or []:
            if isinstance(img_item, str):
                raw, mime = _download_or_decode(client, img_item)
                if raw:
                    return raw, mime
            elif isinstance(img_item, dict):
                if img_item.get("b64_json"):
                    raw = base64.b64decode(re.sub(r"\s+", "", str(img_item["b64_json"])))
                    return raw, sniff_mime(raw)
                u = (img_item.get("image_url") or {}).get("url") if isinstance(img_item.get("image_url"), dict) else img_item.get("url")
                if u:
                    raw, mime = _download_or_decode(client, str(u))
                    if raw:
                        return raw, mime
        content = msg.get("content")
        texts: list[str] = []
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") in {"image_url", "image"}:
                    u = (part.get("image_url") or {}).get("url") if isinstance(part.get("image_url"), dict) else part.get("url")
                    if u:
                        raw, mime = _download_or_decode(client, str(u))
                        if raw:
                            return raw, mime
                if isinstance(part.get("text"), str):
                    texts.append(part["text"])
        for t in texts:
            raw, mime = _download_or_decode(client, t)
            if raw:
                return raw, mime
            m_md = re.search(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", t)
            if m_md:
                raw, mime = _download_or_decode(client, m_md.group(1))
                if raw:
                    return raw, mime
    return None, "image/png"


def _call_openai_image(tool: ResolvedTool, ref_paths: list[Path], prompt: str, aspect_ratio: str) -> tuple[bytes, str]:
    v1_base = _openai_v1_base(tool.base_url)
    size = _map_openai_size(aspect_ratio)
    headers = {"Authorization": f"Bearer {tool.api_key}"}
    refs = [_normalize_ref(p, i) for i, p in enumerate(ref_paths[:4])]

    with httpx.Client(timeout=240.0, follow_redirects=True) as client:
        # Attempt 1: /v1/images/edits
        edits_url = f"{v1_base}/images/edits"
        attempts = [
            (
                {"model": tool.model_name, "prompt": prompt, "n": "1", "size": size, "input_fidelity": "high"},
                [("image[]", it) for it in refs] if len(refs) > 1 else [("image", refs[0])],
            ),
            (
                {"model": tool.model_name, "prompt": prompt, "n": "1", "size": size},
                [("image", refs[0])],
            ),
        ]
        err1 = ""
        for form_data, form_files in attempts:
            resp = client.post(edits_url, headers=headers, data=form_data, files=form_files)
            if resp.status_code < 400:
                try:
                    raw, mime = _extract_openai_image(client, resp.json())
                    if raw:
                        return raw, mime
                except Exception as exc:
                    err1 = str(exc)
            else:
                err1 = f"HTTP {resp.status_code}: {resp.text[:300]}"
                if resp.status_code != 400:
                    break

        # Attempt 2: /v1/chat/completions multimodal fallback
        content_parts: list[dict[str, Any]] = []
        for _fn, b, m in refs:
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:{m};base64,{base64.b64encode(b).decode('ascii')}"}})
        content_parts.append({"type": "text", "text": f"{prompt}\nOutput aspect ratio: {aspect_ratio} ({size}). Return generated image directly."})
        resp2 = client.post(
            f"{v1_base}/chat/completions",
            headers={**headers, "Content-Type": "application/json"},
            json={"model": tool.model_name, "messages": [{"role": "user", "content": content_parts}], "stream": False},
        )
        if resp2.status_code < 400:
            raw, mime = _extract_openai_image(client, resp2.json())
            if raw:
                return raw, mime
        raise RuntimeError(f"OpenAI image ({tool.model_name}) failed: edits={err1}; chat=HTTP {resp2.status_code} {resp2.text[:250]}")


def _call_gemini_image(tool: ResolvedTool, ref_paths: list[Path], prompt: str, aspect_ratio: str) -> tuple[bytes, str]:
    base = tool.base_url.rstrip("/")
    url = f"{base}/{tool.model_name}:generateContent" if base.endswith("/models") else f"{base}/models/{tool.model_name}:generateContent"
    parts: list[dict[str, Any]] = []
    for p in ref_paths[:4]:
        _, b, mime = _normalize_ref(p, 0)
        parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(b).decode("ascii")}})
    parts.append({"text": prompt})
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE", "TEXT"],
            "imageConfig": {"aspectRatio": aspect_ratio if aspect_ratio in {"9:16", "16:9", "1:1", "3:4", "4:3"} else "9:16"},
        },
    }
    headers = {"Authorization": f"Bearer {tool.api_key}", "x-goog-api-key": tool.api_key, "Content-Type": "application/json"}
    with httpx.Client(timeout=240.0, follow_redirects=True) as client:
        resp = client.post(url, headers=headers, json=body)
        if resp.status_code == 400:
            body["generationConfig"] = {"responseModalities": ["IMAGE"]}
            resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini image ({tool.model_name}) HTTP {resp.status_code}: {resp.text[:350]}")
        payload = resp.json()
        for cand in payload.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    raw = base64.b64decode(inline["data"])
                    return raw, sniff_mime(raw, declared=inline.get("mimeType"))
    raise RuntimeError(f"Gemini image ({tool.model_name}) returned no image data")


def _call_ark_seedream_image(tool: ResolvedTool, ref_paths: list[Path], prompt: str, aspect_ratio: str) -> tuple[bytes, str]:
    """Call Volcengine Ark official Doubao Seedream multi-reference image generation/editing API."""
    base = tool.base_url.rstrip("/")
    url = base if base.endswith("/images/generations") else f"{base}/images/generations"
    size = _map_ark_seedream_size(aspect_ratio)
    ref_uris: list[str] = []
    for idx, p in enumerate(ref_paths[:4]):
        _, b, mime = _normalize_ref(p, idx)
        ref_uris.append(f"data:{mime};base64,{base64.b64encode(b).decode('ascii')}")

    body: dict[str, Any] = {
        "model": tool.model_name,
        "prompt": prompt,
        "size": size,
        "response_format": "b64_json",
        "watermark": False,
    }
    if ref_uris:
        body["image"] = ref_uris

    headers = {
        "Authorization": f"Bearer {tool.api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=180.0, follow_redirects=True) as client:
        resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise RuntimeError(f"Ark Seedream ({tool.model_name}) HTTP {resp.status_code}: {resp.text[:350]}")
        raw, mime = _extract_openai_image(client, resp.json())
        if raw:
            return raw, mime
    raise RuntimeError(f"Ark Seedream ({tool.model_name}) returned no image data")


def generate_fused_scene_image(
    primary: ResolvedTool,
    fallbacks: list[ResolvedTool] | None = None,
    *,
    ref_paths: list[Path],
    prompt: str,
    aspect_ratio: str = "9:16",
    should_cancel: Any = None,
) -> dict[str, Any]:
    from app.pipelines.contracts import TaskCancelledError, is_current_task_cancelled

    cancel_fn = should_cancel if callable(should_cancel) else is_current_task_cancelled
    candidates = [primary, *(fallbacks or [])]
    errors: list[str] = []
    for tool in candidates:
        if cancel_fn():
            raise TaskCancelledError(f"任务已取消，中止生图调用（{tool.code}）")
        if not tool.api_key:
            errors.append(f"{tool.code}: 未配置 API Key")
            continue
        started = time.monotonic()
        try:
            low = tool.model_name.lower()
            if tool.provider in {"volcengine_ark", "ark"} or "seedream" in low:
                img_bytes, mime = _call_ark_seedream_image(tool, ref_paths, prompt, aspect_ratio)
            elif tool.provider == "openai_relay" or low.startswith(("gpt-image", "dall-e", "grok-imagine")):
                img_bytes, mime = _call_openai_image(tool, ref_paths, prompt, aspect_ratio)
            else:
                img_bytes, mime = _call_gemini_image(tool, ref_paths, prompt, aspect_ratio)
            im = Image.open(io.BytesIO(img_bytes))
            latency_ms = int((time.monotonic() - started) * 1000)
            return {
                "tool_code": tool.code,
                "model": tool.model_name,
                "image_bytes": img_bytes,
                "mime_type": mime,
                "width": im.width,
                "height": im.height,
                "cost_yuan": tool.calc_cost(images=1),
                "latency_ms": latency_ms,
            }
        except TaskCancelledError:
            raise
        except Exception as exc:
            errors.append(f"{tool.code}: {exc}")
            logger.warning("Image gen candidate %s failed: %s", tool.code, exc)
            if cancel_fn():
                raise TaskCancelledError("任务已取消，跳过生图备选重试")
    raise RuntimeError(f"All image generation candidates failed: {' | '.join(errors)}")
