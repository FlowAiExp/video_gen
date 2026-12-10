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

from app.core.config import get_settings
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
    # 1. Try direct JSON parse first so inner markdown code fences inside string values never confuse extraction
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # 2. Strip outer ```json ... ``` fence if present
    outer_fenced = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", text, flags=re.IGNORECASE)
    if outer_fenced:
        try:
            parsed = json.loads(outer_fenced.group(1).strip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    # 3. Fallback: balanced outer braces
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


def _prepare_inline_audio(path: Path) -> tuple[bytes, str] | None:
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if not raw or len(raw) > 8 * 1024 * 1024:
        return None
    ext = path.suffix.lower()
    mime = {
        ".mp3": "audio/mp3",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".ogg": "audio/ogg",
    }.get(ext, "audio/mp3")
    return raw, mime


DISABLED_EFFORTS = {"off", "none", "disabled", "false", "0"}


def _normalize_effort(value: Any) -> str:
    """`off` still means off; anything else is a real level (low/medium/high)."""
    text = str(value or "").strip().lower()
    return text


def resolve_max_output_tokens(tool: ResolvedTool, explicit: int | None = None) -> int:
    """Output ceiling: explicit caller value > per-model Admin override > global default.

    Thinking tokens share this budget on models that reason before answering, so the
    ceiling must stay generous; it is also what truncation errors report back.
    """
    return int(
        (tool.extra_config or {}).get("max_output_tokens")
        or explicit
        or get_settings().LLM_MAX_OUTPUT_TOKENS
    )


def _call_single_tool(
    tool: ResolvedTool,
    *,
    system_instruction: str,
    user_text: str,
    images: list[tuple[str, Path]] | None = None,
    audios: list[tuple[str, Path]] | None = None,
    response_json: bool = True,
    temperature: float = 0.35,
    max_output_tokens: int | None = None,
    timeout: float = 240.0,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    if not tool.api_key:
        raise RuntimeError(f"模型「{tool.code}」未配置 API Key，请在管理后台 → 基础模型工具配置中填写")
    base = tool.base_url.rstrip("/")
    if not base:
        raise RuntimeError(f"模型「{tool.code}」未配置访问 URL")

    requested_max = resolve_max_output_tokens(tool, max_output_tokens)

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
            body: dict[str, Any] = {
                "model": tool.model_name,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": requested_max,
            }
            if response_json:
                body["response_format"] = {"type": "json_object"}
            effort = _normalize_effort(reasoning_effort if reasoning_effort is not None else (tool.extra_config or {}).get("reasoning_effort"))
            if effort:
                # Ark and most OpenAI-compatible relays take `thinking.type`. `reasoning_effort`
                # is only sent for real levels: Ark rejects the literal "off" (400 InvalidParameter),
                # so turning thinking off means "thinking disabled and no effort field".
                off = effort in DISABLED_EFFORTS
                body["thinking"] = {"type": "disabled" if off else "enabled"}
                if not off:
                    body["reasoning_effort"] = effort
            headers = {"Authorization": f"Bearer {tool.api_key}", "Content-Type": "application/json"}
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code >= 400:
                raise RuntimeError(f"OpenAI Relay ({tool.model_name}) HTTP {resp.status_code}: {resp.text[:400]}")
            payload = resp.json()
            choice = (payload.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            finish_reason = choice.get("finish_reason")
            usage = payload.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            details = usage.get("completion_tokens_details") or {}
            thought_tok = int(usage.get("reasoning_tokens") or details.get("reasoning_tokens") or 0)
        else:
            url = f"{base}/{tool.model_name}:generateContent" if base.endswith("/models") else f"{base}/models/{tool.model_name}:generateContent"
            parts: list[dict[str, Any]] = []
            for label, path in images or []:
                raw_b, mime = _prepare_inline_image(path)
                parts.append({"text": f"[{label}]"})
                parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(raw_b).decode("ascii")}})
            for label, path in audios or []:
                aud = _prepare_inline_audio(path)
                if aud:
                    raw_a, mime_a = aud
                    parts.append({"text": f"[{label}]"})
                    parts.append({"inlineData": {"mimeType": mime_a, "data": base64.b64encode(raw_a).decode("ascii")}})
            parts.append({"text": user_text})
            gen_cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": requested_max}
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
            finish_reason = ((payload.get("candidates") or [{}])[0] or {}).get("finishReason")
            meta = payload.get("usageMetadata") or {}
            in_tok = int(meta.get("promptTokenCount") or 0)
            out_tok = int(meta.get("candidatesTokenCount") or 0)
            thought_tok = int(meta.get("thoughtsTokenCount") or 0)

    truncated = str(finish_reason or "").upper() in {"MAX_TOKENS", "LENGTH"}
    if not text.strip():
        hint = (
            f"（输出上限 {requested_max} token 已被用完，思考 token {thought_tok}；调大该模型的 max_output_tokens）"
            if truncated
            else ""
        )
        raise RuntimeError(f"LLM ({tool.model_name}) returned empty text{hint}")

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
        "thought_tokens": thought_tok,
        "reasoning_effort": _normalize_effort(reasoning_effort) or None,
        "finish_reason": finish_reason,
        "max_output_tokens": requested_max,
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
    audios: list[tuple[str, Path]] | None = None,
    response_json: bool = True,
    temperature: float = 0.35,
    max_output_tokens: int | None = None,
    timeout: float | None = None,
    budget_seconds: float | None = None,
    reasoning_effort: str | None = None,
    should_cancel: Any = None,
) -> dict[str, Any]:
    """Try the primary tool, then the configured fallbacks, inside one step budget.

    Without a budget the worst case is candidates x per-call timeout, which used to
    exceed the Celery hard time limit and get the worker SIGKILLed (leaving the step
    stuck in `running` until the 25-minute stall sweeper). The budget stops us from
    starting a candidate that cannot finish in the remaining time.
    """
    from app.pipelines.contracts import TaskCancelledError, is_current_task_cancelled

    cancel_fn = should_cancel if callable(should_cancel) else is_current_task_cancelled
    settings = get_settings()
    per_call_timeout = float(timeout if timeout is not None else settings.LLM_TIMEOUT_SECONDS)
    budget = float(budget_seconds if budget_seconds is not None else settings.LLM_STEP_BUDGET_SECONDS)
    deadline = time.monotonic() + budget

    candidates = [primary, *(fallbacks or [])]
    last_exc: Exception | None = None
    for idx, tool in enumerate(candidates):
        if cancel_fn():
            raise TaskCancelledError(f"任务已取消，中止大模型调用（{tool.code}）")
        remaining = deadline - time.monotonic()
        if remaining < 30:
            logger.warning(
                "LLM budget %.0fs exhausted before candidate %s (%d/%d); not retrying further",
                budget, tool.code, idx + 1, len(candidates),
            )
            break
        attempt_timeout = min(per_call_timeout, max(30.0, remaining - 10.0))
        try:
            res = _call_single_tool(
                tool,
                system_instruction=system_instruction,
                user_text=user_text,
                images=images,
                audios=audios,
                response_json=response_json,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                timeout=attempt_timeout,
                reasoning_effort=reasoning_effort,
            )
            return res
        except TaskCancelledError:
            raise
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "LLM candidate %s failed (%d/%d, timeout=%.0fs): %s",
                tool.code, idx + 1, len(candidates), attempt_timeout, exc,
            )
            if cancel_fn():
                raise TaskCancelledError("任务已取消，跳过大模型备选重试")
            if idx + 1 < len(candidates) and (deadline - time.monotonic()) > 32:
                time.sleep(1.5)
                if cancel_fn():
                    raise TaskCancelledError("任务已取消，跳过大模型备选重试")
    raise RuntimeError(f"All LLM candidates failed: {last_exc}")


def test_llm_connection(tool: ResolvedTool) -> dict[str, Any]:
    res = _call_single_tool(
        tool,
        system_instruction="Return compact JSON only.",
        user_text='Return {"ok": true, "pong": "ready"}',
        response_json=True,
        temperature=0.0,
        # Thinking models can spend a small budget before writing the JSON body; 64 tokens
        # truncated the reply and made a healthy connection look like a parse failure.
        max_output_tokens=512,
        timeout=30.0,
    )
    return {
        "ok": True,
        "model": res["model"],
        "latency_ms": res["latency_ms"],
        "reply": res["json"],
    }
