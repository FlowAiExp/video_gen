"""Sand AI (sand.ai) video client — Ark-compatible surface for MAGI-2.

Sand exposes two shapes:

* native   ``POST https://api.sand.ai/v2/generations`` (``parts[]`` / ``aspectRatio``)
* Ark      ``POST https://api.sand.ai/compatible/ark/api/v3/contents/generations/tasks``

This client uses the Ark surface, so it inherits the Haomao relay client and only
overrides what Sand documents differently:

* only ``magi-2`` is offered, at ``1080p`` only
* ``watermark`` is not a documented field, so it is never sent
* ``generate_audio`` defaults to true (Sand's own default): with an audio
  reference in ``content[]`` the output carries a native voice track
* ``duration`` is any whole 4..30 s (or ``-1`` to let the model choose)
* text is capped at 15,000 code points, images 10, audio 5 (<= 30 s combined)

Creation is not idempotent, so like Haomao we never resubmit after a network error.
"""
from __future__ import annotations

from typing import Any

from app.providers.haomao_client import (
    DEFAULT_CAPABILITIES,
    HaomaoVideoClient,
    build_volc_body,
)

DEFAULT_BASE_URL = "https://api.sand.ai/compatible/ark"

SANDBOX_RATIOS = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16", "adaptive"]
SANDBOX_DURATIONS = list(range(4, 31))

# Capability block seeded onto the tool row. Values come from the public docs:
# https://platform.sand.ai/docs/ark-generations/ and /docs/model-pricing/
MODEL_CAPABILITIES: dict[str, dict[str, Any]] = {
    "magi-2": {
        "family": "magi-2",
        "resolution": "1080p",
        "resolutions": ["1080p"],
        "ratios": SANDBOX_RATIOS,
        "durations": SANDBOX_DURATIONS,
        "max_prompt_chars": 15000,
        "max_images": 10,
        "max_audios": 5,
        "max_audio_seconds": 30,
        "generate_audio": True,
    },
}


def model_capabilities(model: str) -> dict[str, Any]:
    """Capability block for a Sand model id, falling back to the documented MAGI-2 set."""
    return dict(MODEL_CAPABILITIES.get((model or "").strip().lower()) or MODEL_CAPABILITIES["magi-2"])


class SandVideoClient(HaomaoVideoClient):
    """Sand AI's Ark-compatible video endpoint."""

    label = "Sand AI"
    default_base_url = DEFAULT_BASE_URL

    def model_for(self, requested_model_id: str | None) -> str:
        """Sand only knows its own ids: a tool code like `sand-magi-2` must not leak upstream."""
        requested = (requested_model_id or "").strip().lower()
        if requested in MODEL_CAPABILITIES:
            return requested
        return (self.tool.model_name or "magi-2").strip().lower()

    def family_for(self, model: str) -> str:
        """Sand only serves MAGI-2; report the family the pipelines compile for."""
        return str(self.tool.capabilities.get("family") or "magi-2")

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
        body = build_volc_body(
            model=model,
            prompt=prompt,
            duration=max(4, min(30, int(duration))),
            ratio=ratio,
            # Sand rejects anything but 1080p (omitting it also defaults to 1080p).
            resolution="1080p",
            image_urls=image_urls,
            audio_urls=audio_urls,
            generate_audio=bool(caps.get("generate_audio", True)),
            watermark=False,
            seed=caps.get("seed") if isinstance(caps.get("seed"), int) else None,
        )
        # `watermark` is not in Sand's supported create fields; send nothing it did not document.
        body.pop("watermark", None)
        return body


def sand_tool_capabilities() -> dict[str, Any]:
    """Capabilities to write onto the `model_tools` row for `sand-magi-2`."""
    return {**DEFAULT_CAPABILITIES, **model_capabilities("magi-2")}
