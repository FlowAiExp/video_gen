"""Alibaba Cloud DashScope CosyVoice v3 Flash TTS client."""
from __future__ import annotations

import logging
import time
from decimal import Decimal
from typing import Any

from app.providers.local_tools import probe_media_duration_ms
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)

VOICE_DEFAULTS = {
    "en": "longanyang",
    "zh": "longxiaochun_v3",
    "es": "longanyang",
    "de": "longanyang",
    "ja": "longxiaochun_v3",
}


def synthesize_tts(
    tool: ResolvedTool,
    *,
    text: str,
    language: str = "en",
    voice: str | None = None,
) -> dict[str, Any]:
    if not tool.api_key:
        raise RuntimeError("阿里云 CosyVoice TTS 未配置 API Key，请在管理后台 → 基础模型工具配置中填写")
    clean_text = (text or "").strip()
    if not clean_text:
        raise RuntimeError("TTS 口播文本不能为空")

    import dashscope
    from dashscope.audio.tts_v2 import SpeechSynthesizer

    started = time.monotonic()
    dashscope.api_key = tool.api_key
    api_base = (tool.base_url or "https://ws-n4t6m8fpabxep4qm.cn-beijing.maas.aliyuncs.com/api/v1").rstrip("/")
    dashscope.base_http_api_url = api_base
    ws_host = api_base.replace("https://", "").replace("http://", "").split("/", 1)[0]
    dashscope.base_websocket_api_url = f"wss://{ws_host}/api-ws/v1/inference"

    chosen_voice = (voice or "").strip() or VOICE_DEFAULTS.get(language.lower()[:2], "longanyang")
    audio_bytes: bytes | None = None
    last_exc: Exception | None = None
    for attempt in range(1, 4):
        try:
            synth = SpeechSynthesizer(model=tool.model_name, voice=chosen_voice)
            audio_bytes = synth.call(clean_text)
            if audio_bytes:
                break
            last_exc = RuntimeError("CosyVoice returned empty audio bytes")
        except Exception as exc:
            last_exc = exc
            if attempt >= 3:
                raise
            time.sleep(1.5 * attempt)

    if not audio_bytes:
        raise last_exc or RuntimeError("CosyVoice synthesis failed")

    duration_ms = probe_media_duration_ms(audio_bytes, suffix=".mp3")
    latency_ms = int((time.monotonic() - started) * 1000)
    cost = tool.calc_cost(calls=1)
    return {
        "tool_code": tool.code,
        "model": tool.model_name,
        "voice": chosen_voice,
        "audio_bytes": audio_bytes,
        "mime_type": "audio/mpeg",
        "duration_ms": duration_ms,
        "char_count": len(clean_text),
        "cost_yuan": cost,
        "latency_ms": latency_ms,
    }
