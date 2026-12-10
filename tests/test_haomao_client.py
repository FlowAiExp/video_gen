"""Unit tests for the Haomao (好猫) volc-route video client and the provider factory."""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from app.providers import haomao_client as hm  # noqa: E402
from app.providers.haomao_client import (  # noqa: E402
    HaomaoVideoClient,
    build_volc_body,
    build_volc_content,
    format_haomao_error,
    infer_family,
    resolve_model_id,
    validate_request,
)
from app.providers.registry import ResolvedTool  # noqa: E402
from app.providers.video_factory import build_video_client  # noqa: E402
from app.providers.yy_client import YingyueVideoClient  # noqa: E402


def make_tool(**overrides) -> ResolvedTool:
    base = dict(
        code="seedance-2.0-fast",
        name="好猫 · Seedance 2.0 Fast",
        category="video_gen",
        provider="haomao",
        model_name="seedance-2.0-fast",
        is_local=False,
        base_url="https://haomao.pro",
        api_key="sk-test-123456",
        billing_mode="per_call",
        unit_price_yuan=Decimal("1.2000"),
        input_token_price_per_1k=None,
        output_token_price_per_1k=None,
        capabilities={
            "family": "seedance-2.0",
            "resolution": "720p",
            "resolutions": ["720p"],
            "ratios": ["9:16", "16:9"],
            "durations": [5, 10, 15],
            "max_prompt_chars": 10000,
            "max_images": 9,
            "max_audios": 3,
        },
        extra_config={},
        enabled=True,
    )
    base.update(overrides)
    return ResolvedTool(**base)


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, content: bytes = b""):
        self.status_code = status_code
        self._payload = payload or {}
        self.content = content
        self.text = json.dumps(self._payload, ensure_ascii=False)

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    """Records requests and replays queued responses in order."""

    def __init__(self, responses: list, calls: list):
        self._responses = list(responses)
        self._calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def _next(self, method: str, url: str, **kwargs) -> FakeResponse:
        self._calls.append({"method": method, "url": url, **kwargs})
        if not self._responses:
            raise AssertionError(f"unexpected extra request: {method} {url}")
        resp = self._responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp

    def post(self, url, headers=None, json=None, **kwargs):
        return self._next("POST", url, headers=headers, json=json)

    def get(self, url, headers=None, timeout=None, **kwargs):
        return self._next("GET", url, headers=headers)


def install_fake_client(monkeypatch, responses: list) -> list:
    calls: list = []
    monkeypatch.setattr(hm.httpx, "Client", lambda *a, **k: FakeClient(responses, calls))
    return calls


# ---------------------------------------------------------------- payload shape
def test_build_volc_content_keeps_text_images_audio_order():
    content = build_volc_content("提示词", ["https://x/1.jpg", "https://x/2.jpg"], ["https://x/a.wav"])
    assert [c["type"] for c in content] == ["text", "image_url", "image_url", "audio_url"]
    assert content[0]["text"] == "提示词"
    assert content[1]["role"] == "reference_image"
    assert content[2]["image_url"]["url"] == "https://x/2.jpg"
    assert content[3]["role"] == "reference_audio"
    assert content[3]["audio_url"]["url"] == "https://x/a.wav"


def test_build_volc_body_matches_volc_contract():
    body = build_volc_body(
        model="seedance-2.0-fast",
        prompt="p",
        duration=15,
        ratio="9:16",
        resolution="720p",
        image_urls=[],
        audio_urls=[],
        generate_audio=True,
        watermark=False,
    )
    assert body["model"] == "seedance-2.0-fast"
    assert body["duration"] == 15
    assert body["ratio"] == "9:16"
    assert body["resolution"] == "720p"
    assert body["generate_audio"] is True
    assert body["watermark"] is False
    assert "seed" not in body


# ------------------------------------------------------------- model resolution
def test_resolve_model_prefers_tool_model_and_ignores_yy_ids():
    tool = make_tool()
    assert resolve_model_id(tool, None) == "seedance-2.0-fast"
    assert resolve_model_id(tool, "yy-v-z02g") == "seedance-2.0-fast"
    assert resolve_model_id(tool, "seedance-2.5") == "seedance-2.5"


def test_resolve_model_requires_model_name():
    tool = make_tool(model_name="")
    with pytest.raises(RuntimeError, match="未配置模型名"):
        resolve_model_id(tool, None)


def test_infer_family():
    assert infer_family("seedance-2.0-fast") == "seedance-2.0"
    assert infer_family("doubao-seedance-2.5-720p") == "seedance-2.5"
    assert infer_family("other-model") == "haomao"


# ---------------------------------------------------------------- preflight caps
def test_validate_request_accepts_supported_settings():
    validate_request(
        make_tool(),
        prompt="x" * 100,
        duration=15,
        ratio="9:16",
        resolution="720p",
        image_count=6,
        audio_count=1,
    )


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"prompt": "x" * 10001, "duration": 15, "ratio": "9:16", "resolution": "720p", "image_count": 1, "audio_count": 0}, "上限"),
        ({"prompt": "x", "duration": 7, "ratio": "9:16", "resolution": "720p", "image_count": 1, "audio_count": 0}, "不支持 7s"),
        ({"prompt": "x", "duration": 5, "ratio": "3:5", "resolution": "720p", "image_count": 1, "audio_count": 0}, "不支持画幅"),
        ({"prompt": "x", "duration": 5, "ratio": "9:16", "resolution": "1080p", "image_count": 1, "audio_count": 0}, "不支持清晰度"),
        ({"prompt": "x", "duration": 5, "ratio": "9:16", "resolution": "720p", "image_count": 10, "audio_count": 0}, "上限 9 张"),
        ({"prompt": "x", "duration": 5, "ratio": "9:16", "resolution": "720p", "image_count": 1, "audio_count": 4}, "上限 3 条"),
    ],
)
def test_validate_request_rejects_unsupported(kwargs, match):
    with pytest.raises(RuntimeError, match=match):
        validate_request(make_tool(), **kwargs)


# --------------------------------------------------------------------- factory
def test_factory_picks_client_by_provider():
    assert isinstance(build_video_client(make_tool()), HaomaoVideoClient)
    yy = make_tool(provider="yingyue", code="yy-v-z02g", model_name="yy-v-z02g")
    assert isinstance(build_video_client(yy), YingyueVideoClient)


def test_factory_rejects_unknown_provider():
    with pytest.raises(RuntimeError, match="不支持的生视频供应商"):
        build_video_client(make_tool(provider="nope"))


# ------------------------------------------------------------------- error text
def test_format_haomao_error_parses_newapi_body():
    msg = format_haomao_error(401, '{"error":{"message":"Invalid token","code":"","type":"new_api_error"}}')
    assert msg == "HTTP 401: Invalid token"
    assert "HTTP 502" in format_haomao_error(502, "<html>bad gateway</html>")


# ------------------------------------------------------------- generation flow
def test_generate_video_submits_polls_and_downloads(tmp_path, monkeypatch):
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"0" * 64
    calls = install_fake_client(
        monkeypatch,
        [
            FakeResponse(200, {"id": "cgt-1", "status": "queued"}),
            FakeResponse(200, {"id": "cgt-1", "status": "processing"}),
            FakeResponse(
                200,
                {
                    "id": "cgt-1",
                    "status": "succeeded",
                    "model": "seedance-2.0-fast",
                    "resolution": "720p",
                    "duration": 15,
                    "ratio": "9:16",
                    "seed": 42,
                    "content": {"video_url": "https://cdn/x.mp4"},
                },
            ),
            FakeResponse(200, content=mp4),
        ],
    )
    submitted: list = []
    out = tmp_path / "out.mp4"
    result = HaomaoVideoClient(make_tool()).generate_video(
        db=None,
        prompt="镜头提示词",
        duration=15,
        ratio="9:16",
        resolution="720p",
        image_paths=[],
        audio_paths=[],
        output_path=out,
        poll_seconds=3,
        on_submitted=lambda tid, model: submitted.append((tid, model)),
    )

    assert submitted == [("cgt-1", "seedance-2.0-fast")]
    assert result["task_id"] == "cgt-1"
    assert result["yy_task_id"] == "cgt-1"
    assert result["model"] == "seedance-2.0-fast"
    assert result["family"] == "seedance-2.0"
    assert result["resolution"] == "720p"
    assert result["cost_yuan"] == Decimal("1.2")
    assert out.read_bytes() == mp4

    post = calls[0]
    assert post["url"] == "https://haomao.pro/api/v3/contents/generations/tasks"
    assert post["headers"]["Authorization"] == "Bearer sk-test-123456"
    assert post["json"]["content"][0]["text"] == "镜头提示词"
    assert post["json"]["duration"] == 15
    assert calls[1]["url"] == "https://haomao.pro/api/v3/contents/generations/tasks/cgt-1"


def test_generate_video_does_not_resubmit_after_network_error(tmp_path, monkeypatch):
    calls = install_fake_client(monkeypatch, [hm.httpx.ConnectError("boom")])
    with pytest.raises(RuntimeError, match="未自动重发"):
        HaomaoVideoClient(make_tool()).generate_video(
            db=None,
            prompt="p",
            duration=5,
            ratio="9:16",
            resolution="720p",
            image_paths=[],
            audio_paths=[],
            output_path=tmp_path / "o.mp4",
            poll_seconds=3,
        )
    assert len(calls) == 1


def test_generate_video_surfaces_task_failure(tmp_path, monkeypatch):
    install_fake_client(
        monkeypatch,
        [
            FakeResponse(200, {"id": "cgt-2", "status": "queued"}),
            FakeResponse(200, {"id": "cgt-2", "status": "failed", "error": {"message": "content rejected"}}),
        ],
    )
    with pytest.raises(RuntimeError, match="failed"):
        HaomaoVideoClient(make_tool()).generate_video(
            db=None,
            prompt="p",
            duration=5,
            ratio="9:16",
            resolution="720p",
            image_paths=[],
            audio_paths=[],
            output_path=tmp_path / "o.mp4",
            poll_seconds=3,
        )


def test_generate_video_requires_tos_for_reference_media(tmp_path, monkeypatch):
    install_fake_client(monkeypatch, [])
    tool = make_tool(extra_config={})
    monkeypatch.setenv("TOS_ACCESS_KEY_ID", "")
    monkeypatch.setenv("TOS_SECRET_ACCESS_KEY", "")
    from app.core.config import reload_settings

    reload_settings()
    try:
      with pytest.raises(RuntimeError, match="TOS"):
        HaomaoVideoClient(tool).generate_video(
            db=None,
            prompt="p",
            duration=5,
            ratio="9:16",
            resolution="720p",
            image_paths=[(tmp_path / "a.jpg", None)],
            audio_paths=[],
            output_path=tmp_path / "o.mp4",
            poll_seconds=3,
          )
    finally:
        reload_settings()
