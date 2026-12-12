"""Unit tests for the Sand AI offline batch helpers."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from app.providers.sand_batch import (  # noqa: E402
    ark_content_to_parts,
    build_jsonl,
    build_native_body,
    native_base,
)


def test_native_base_strips_compat_suffix():
    assert native_base("https://api.sand.ai/compatible/ark") == "https://api.sand.ai"
    assert native_base("https://api.sand.ai/compatible/ark/api/v3") == "https://api.sand.ai"
    assert native_base("https://api.sand.ai") == "https://api.sand.ai"


def test_ark_content_converts_to_native_parts():
    parts = ark_content_to_parts([
        {"type": "text", "text": "hello"},
        {"type": "image_url", "role": "reference_image", "image_url": {"url": "https://x/a.jpg"}},
        {"type": "audio_url", "role": "reference_audio", "audio_url": {"url": "https://x/a.wav"}},
    ])
    assert parts[0] == {"type": "text", "text": "hello"}
    assert parts[1] == {"type": "reference_image", "image": {"url": "https://x/a.jpg"}}
    assert parts[2] == {"type": "reference_audio", "audio": {"url": "https://x/a.wav"}}
    assert all("role" not in p for p in parts)


def test_native_body_uses_camel_case_and_1080p():
    body = build_native_body(
        model="magi-2",
        prompt="p",
        duration=15,
        ratio="9:16",
        image_urls=["https://x/a.jpg"],
        audio_urls=["https://x/a.wav"],
    )
    assert body["aspectRatio"] == "9:16"
    assert body["generateAudio"] is True
    assert body["resolution"] == "1080p"
    assert [p["type"] for p in body["parts"]] == ["text", "reference_image", "reference_audio"]
    assert "ratio" not in body and "content" not in body


def test_native_body_clamps_duration():
    assert build_native_body(model="magi-2", prompt="p", duration=1, ratio="1:1")["duration"] == 4
    assert build_native_body(model="magi-2", prompt="p", duration=99, ratio="1:1")["duration"] == 30


def test_jsonl_requires_custom_id():
    try:
        build_jsonl([{"body": {}}])
    except ValueError as exc:
        assert "custom_id" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_jsonl_roundtrip():
    payload = build_jsonl([{"custom_id": "a:1", "body": {"model": "magi-2"}}])
    assert payload.endswith(b"\n")
    line = json.loads(payload.decode("utf-8").strip())
    assert line == {"custom_id": "a:1", "body": {"model": "magi-2"}}


def test_due_for_poll_respects_interval():
    from datetime import datetime, timedelta, timezone

    from app.providers.sand_batch import due_for_poll

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert due_for_poll(None, now, 7200) is True
    assert due_for_poll(now - timedelta(hours=1, minutes=59), now, 7200) is False
    assert due_for_poll(now - timedelta(hours=2), now, 7200) is True
    assert due_for_poll(now - timedelta(days=1), now, 0) is False
