"""Video provider factory: one call site for every video backend.

Pipelines resolve a `ResolvedTool` from the DB (Admin 4.1 / 4.2) and hand it here; the tool's
`provider` field decides which client speaks to it. Adding a backend means adding a client class
and one registry entry, not touching the pipelines.
"""
from __future__ import annotations

from typing import Any, Protocol

from app.providers.haomao_client import HaomaoVideoClient
from app.providers.registry import ResolvedTool
from app.providers.sand_client import SandVideoClient
from app.providers.yy_client import YingyueVideoClient


class VideoClient(Protocol):
    tool: ResolvedTool

    def generate_video(self, db: Any, **kwargs: Any) -> dict[str, Any]: ...


VIDEO_CLIENTS: dict[str, type] = {
    "yingyue": YingyueVideoClient,
    "haomao": HaomaoVideoClient,
    "sand": SandVideoClient,
}

SUPPORTED_VIDEO_PROVIDERS = tuple(VIDEO_CLIENTS)


def build_video_client(tool: ResolvedTool) -> VideoClient:
    provider = (tool.provider or "").strip().lower()
    client_cls = VIDEO_CLIENTS.get(provider)
    if client_cls is None:
        raise RuntimeError(
            f"不支持的生视频供应商 provider={tool.provider!r}（工具 {tool.code}）；"
            f"当前支持：{', '.join(SUPPORTED_VIDEO_PROVIDERS)}"
        )
    return client_cls(tool)
