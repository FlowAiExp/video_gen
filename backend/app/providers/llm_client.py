"""Unified Multimodal LLM Client supporting Gemini Relay (/v1beta) and OpenAI-Compatible Relay (/v1)."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageOps

from app.core.storage import sniff_mime
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)

MAX_VISION_EDGE = 2048
MAX_INLINE_BYTES = 4 * 1024 * 1024


def _prepare_inline_image(path: Path) -> tuple[bytes, str]:
    raw = path.read_bytes()
    mime = sniff_mime(raw, path.name)
    if len(raw) <= MAX_INLINE_BYTES and mime in {"image/jpeg", "image/png", "image/webp"}:
        return raw, mime
    img = Image.open(io.BytesIO(raw))
    img = ImageOps.exif_transpose(img)
    if img.mode in {"RGBA", "LA", "P"}:
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    if max(img.size) > MAX_VISION_EDGE:
        r = MAX_VISION_EDGE / max(img.size)
        img = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue(), "image/jpeg"


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Model did not return a valid JSON object: {text[:300]}")


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for cand in payload.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            if not isinstance(part, dict) or part.get("thought") is True:
                continue
            t = part.get("text")
            if isinstance(t, str) and t.strip():
                chunks.append(t.strip())
    return "\n".join(chunks).strip()


def _create_http(timeout: float = 240.0) -> httpx.Client:
    limits = httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=15.0)
    has_env_proxy = any((os.environ.get(k) or "").strip() for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"))
    if has_env_proxy:
        return httpx.Client(timeout=timeout, limits=limits, follow_redirects=True)
    return httpx.Client(transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2), timeout=timeout, limits=limits, follow_redirects=True)


def _call_single_tool(
    tool: ResolvedTool,
    *,
    system_instruction: str,
    user_text: str,
    images: list[tuple[str, Path]] | None = None,
    response_json: bool = True,
    temperature: float = 0.35,
    max_output_tokens: int = 32768,
    timeout: float = 240.0,
) -> dict[str, Any]:
    if not tool.api_key:
        raise RuntimeError(f"模型「{tool.code}」未配置 API Key，请在管理后台 → 基础模型工具配置中填写")
    base = tool.base_url.rstrip("/")
    if not base:
        raise RuntimeError(f"模型「{tool.code}」未配置访问 URL")

    started = time.monotonic()
    is_openai_chat = tool.provider == "openai_relay" or base.endswith("/v1") and "generativelanguage" not in base and "v1beta" not in base

    with _create_http(timeout=timeout) as client:
        if is_openai_chat:
            url = f"{base}/chat/completions" if not base.endswith("/chat/completions") else base
            content_parts: list[dict[str, Any]] = []
            for label, path in images or []:
                raw_b, mime = _prepare_inline_image(path)
                content_parts.append({"type": "text", "text": f"[{label}]"})
                content_parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw_b).decode('ascii')}"}})
            content_parts.append({"type": "text", "text": user_text})
            messages: list[dict[str, Any]] = []
            if system_instruction.strip():
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": content_parts})
            body: dict[str, Any] = {"model": tool.model_name, "messages": messages, "temperature": temperature}
            if response_json:
                body["response_format"] = {"type": "json_object"}
            headers = {"Authorization": f"Bearer {tool.api_key}", "Content-Type": "application/json"}
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code >= 400:
                raise RuntimeError(f"OpenAI Relay ({tool.model_name}) HTTP {resp.status_code}: {resp.text[:400]}")
            payload = resp.json()
            text = (((payload.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
            usage = payload.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
        else:
            url = f"{base}/{tool.model_name}:generateContent" if base.endswith("/models") else f"{base}/models/{tool.model_name}:generateContent"
            parts: list[dict[str, Any]] = []
            for label, path in images or []:
                raw_b, mime = _prepare_inline_image(path)
                parts.append({"text": f"[{label}]"})
                parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(raw_b).decode("ascii")}})
            parts.append({"text": user_text})
            gen_cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_output_tokens}
            if response_json:
                gen_cfg["responseMimeType"] = "application/json"
            body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": gen_cfg}
            if system_instruction.strip():
                body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
            headers = {
                "Authorization": f"Bearer {tool.api_key}",
                "x-goog-api-key": tool.api_key,
                "Content-Type": "application/json",
            }
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini Relay ({tool.model_name}) HTTP {resp.status_code}: {resp.text[:400]}")
            payload = resp.json()
            text = _extract_gemini_text(payload)
            meta = payload.get("usageMetadata") or {}
            in_tok = int(meta.get("promptTokenCount") or 0)
            out_tok = int(meta.get("candidatesTokenCount") or 0)

    if not text.strip():
        raise RuntimeError(f"LLM ({tool.model_name}) returned empty text")

    latency_ms = int((time.monotonic() - started) * 1000)
    cost = tool.calc_cost(calls=1, prompt_tokens=in_tok, completion_tokens=out_tok)
    parsed = extract_json_object(text) if response_json else None
    return {
        "tool_code": tool.code,
        "model": tool.model_name,
        "text": text,
        "json": parsed,
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "cost_yuan": cost,
        "latency_ms": latency_ms,
    }


def invoke_llm(
    primary: ResolvedTool,
    fallbacks: list[ResolvedTool] | None = None,
    *,
    system_instruction: str,
    user_text: str,
    images: list[tuple[str, Path]] | None = None,
    response_json: bool = True,
    temperature: float = 0.35,
    max_output_tokens: int = 32768,
    timeout: float = 240.0,
) -> dict[str, Any]:
    candidates = [primary, *(fallbacks or [])]
    last_exc: Exception | None = None
    for idx, tool in enumerate(candidates):
        try:
            return _call_single_tool(
                tool,
                system_instruction=system_instruction,
                user_text=user_text,
                images=images,
                response_json=response_json,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                timeout=timeout,
            )
        except Exception as exc:
            last_exc = exc
            logger.warning("LLM candidate %s failed (%d/%d): %s", tool.code, idx + 1, len(candidates), exc)
            if idx + 1 < len(candidates):
                time.sleep(1.5)
    raise RuntimeError(f"All LLM candidates failed: {last_exc}")


def test_llm_connection(tool: ResolvedTool) -> dict[str, Any]:
    res = _call_single_tool(
        tool,
        system_instruction="Return compact JSON only.",
        user_text='Return {"ok": true, "pong": "ready"}',
        response_json=True,
        temperature=0.0,
        max_output_tokens=64,
        timeout=30.0,
    )
    return {
        "ok": True,
        "model": res["model"],
        "latency_ms": res["latency_ms"],
        "reply": res["json"],
    }
