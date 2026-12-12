"""Unit tests for the Sand AI Ark-compatible client and its factory registration."""
from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from app.providers.registry import ResolvedTool  # noqa: E402
from app.providers.sand_client import (  # noqa: E402
    SandVideoClient,
    sand_tool_capabilities,
)
from app.providers.video_factory import build_video_client  # noqa: E402


def make_tool(**overrides) -> ResolvedTool:
    base = dict(
        code="sand-magi-2",
        name="Sand AI · MAGI-2 1080p",
        category="video_gen",
        provider="sand",
        model_name="magi-2",
        is_local=False,
        base_url="https://api.sand.ai/compatible/ark",
        api_key="sk-sand-test",
        billing_mode="per_second",
        unit_price_yuan=Decimal("0.5700"),
        input_token_price_per_1k=None,
        output_token_price_per_1k=None,
        capabilities=sand_tool_capabilities(),
        extra_config={},
        enabled=True,
    )
    base.update(overrides)
    return ResolvedTool(**base)


def build_body(tool: ResolvedTool, **overrides) -> dict:
    client = SandVideoClient(tool)
    kwargs = dict(
        model="magi-2",
        prompt="A slow push toward the sofa.",
        duration=5,
        ratio="9:16",
        resolution="1080p",
        image_urls=["https://files.example.com/a.jpg"],
        audio_urls=["https://files.example.com/a.wav"],
        caps=tool.capabilities,
    )
    kwargs.update(overrides)
    return client.build_request_body(**kwargs)


def test_factory_returns_sand_client():
    assert isinstance(build_video_client(make_tool()), SandVideoClient)


def test_body_never_sends_watermark():
    body = build_body(make_tool())
    assert "watermark" not in body


def test_body_forces_1080p_and_keeps_audio_by_default():
    body = build_body(make_tool(), resolution="720p")
    assert body["resolution"] == "1080p"
    assert body["generate_audio"] is True


def test_generate_audio_can_be_disabled_by_capabilities():
    caps = {**sand_tool_capabilities(), "generate_audio": False}
    body = build_body(make_tool(capabilities=caps))
    assert body["generate_audio"] is False


def test_body_clamps_duration_into_documented_range():
    assert build_body(make_tool(), duration=2)["duration"] == 4
    assert build_body(make_tool(), duration=45)["duration"] == 30


def test_content_uses_ark_roles():
    body = build_body(make_tool())
    kinds = [item["type"] for item in body["content"]]
    assert kinds == ["text", "image_url", "audio_url"]
    assert body["content"][1]["role"] == "reference_image"
    assert body["content"][2]["role"] == "reference_audio"


def test_capabilities_match_published_limits():
    caps = sand_tool_capabilities()
    assert caps["resolutions"] == ["1080p"]
    assert caps["max_images"] == 10
    assert caps["max_audios"] == 5
    assert caps["max_prompt_chars"] == 15000
    assert 4 in caps["durations"] and 30 in caps["durations"]


def test_cost_is_per_second():
    tool = make_tool()
    assert tool.calc_cost(seconds=15) == Decimal("8.5500")


def test_generate_video_tolerates_yingyue_only_kwargs():
    """口播流水线会无条件传影跃专用参数；sand 必须接受并忽略，而不是抛 TypeError。"""
    import inspect

    params = inspect.signature(SandVideoClient.generate_video).parameters
    assert any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def test_model_for_never_leaks_tool_code_upstream():
    client = SandVideoClient(make_tool())
    assert client.model_for("sand-magi-2") == "magi-2"
    assert client.model_for(None) == "magi-2"
    assert client.model_for("magi-2") == "magi-2"
