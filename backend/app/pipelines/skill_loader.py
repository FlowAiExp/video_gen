"""Direct local & DB Skill/Profile Loader (Zero DSH dependency, aligned with ai_for_ads v20261208)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import HostProfile, LocationProfile

HOST_PROFILES = {
    "Z001": "references/lulu/profile.md",
    "Z002": "references/alber/profile.md",
    "Z003": "references/bella/profile.md",
}

OUTFIT_FILES = {
    ("Z001", "C001"): "references/lulu/outfits/c001/profile.md",
    ("Z001", "C002"): "references/lulu/outfits/c002/profile.md",
    ("Z001", "C003"): "references/lulu/outfits/c003/profile.md",
    ("Z002", "C004"): "references/alber/outfits/c004/profile.md",
    ("Z003", "C005"): "references/bella/outfits/c005/profile.md",
}

LOCATION_PROFILES = {
    "P001": "references/home/wood-courtyard-living-room/profile.md",
    "P002": "references/outdoor/lakeside-wooden-dock/profile.md",
    "P003": "references/outdoor/french-old-town-cobblestone-street/profile.md",
    "P004": "references/home/japanese-oak-living-room/profile.md",
}

# lean/v20261208 context policy (ported from ai_for_ads/scripts/skill_loader.py):
# step2 receives only the selected host/outfit/location descriptions plus three optional
# method excerpts; step4 receives no external skill at all.
def default_outfit_for(db: Session, host_id: str) -> str:
    """Return the host's own default outfit instead of a global C002 guess.

    Selecting alber (Z002) or bella (Z003) without an explicit outfit must not fall back
    to C002: that host/outfit pair has no profile and step2 fails with a mapping error.
    """
    row = db.get(HostProfile, host_id) if host_id else None
    outfit = (getattr(row, "default_outfit", "") or "").strip()
    return outfit or "C002"


V1208_HOST_SECTIONS = ("### 1. 人物身份与气质", "### 3. 头发与皮肤", "### 4. 身形与体态")
V1208_OUTFIT_SECTIONS = ("## 一、完整基础穿搭描述",)
V1208_LOCATION_SECTIONS = {
    "P001": ("## 一、用户提供的场地资料", "## 二、视频使用规则与解释边界"),
    "P002": ("## 一、基于参考图片的场地描述", "## 二、匹配参考与视频使用规则"),
    "P003": ("## 一、基于参考图片的场地描述", "## 二、匹配参考与视频使用规则"),
    "P004": ("## 一、用户提供的场地资料", "## 二、视频使用规则与解释边界"),
}
V1208_METHODS = (
    ("goal-to-choice", ("## 要解决什么问题", "## 什么时候用", "## 怎样构思")),
    ("process-to-result", ("## 要解决什么问题", "## 什么时候用", "## 怎样选择步骤")),
    ("information-sharing", ("## 要解决什么问题", "## 怎样分配信息", "## 同时说明，不只是机械去重")),
)


def _read_opt(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def resolve_host_and_location_media(
    db: Session, host_id: str, outfit_id: str, location_id: str
) -> dict[str, Any]:
    """Resolve physical file paths & optional TOS keys for host portrait, location image, and host voice."""
    root = get_settings().root_path
    skills = root / ".agents" / "skills"
    result: dict[str, Any] = {
        "host_id": host_id,
        "outfit_id": outfit_id,
        "location_id": location_id,
        "host_image": None,
        "host_tos_key": None,
        "voice_audio": None,
        "voice_tos_key": None,
        "location_image": None,
        "location_tos_key": None,
    }

    # Check builtin skill assets.json first for authoritative TOS keys & high-res originals
    host_manifest_path = skills / "ecommerce-hosts" / "assets.json"
    if host_manifest_path.is_file():
        manifest = json.loads(host_manifest_path.read_text(encoding="utf-8")).get("assets") or {}
        img_key = f"{host_id}-{outfit_id}-original-image"
        if img_key in manifest:
            row = manifest[img_key]
            result["host_tos_key"] = row.get("tos_key")
            cand = skills / "ecommerce-hosts" / row["file"]
            if cand.is_file():
                result["host_image"] = cand
        voice_key = f"{host_id}-voice-audio"
        if voice_key in manifest:
            row = manifest[voice_key]
            result["voice_tos_key"] = row.get("tos_key")
            cand = skills / "ecommerce-hosts" / row["file"]
            if cand.is_file():
                result["voice_audio"] = cand

    loc_manifest_path = skills / "ecommerce-locations" / "assets.json"
    if loc_manifest_path.is_file():
        manifest = json.loads(loc_manifest_path.read_text(encoding="utf-8")).get("assets") or {}
        loc_key = f"{location_id}-room-image"
        if loc_key in manifest:
            row = manifest[loc_key]
            result["location_tos_key"] = row.get("tos_key")
            cand = skills / "ecommerce-locations" / row["file"]
            if cand.is_file():
                result["location_image"] = cand

    # Fallback to DB custom hosts/locations (Asset IDs first, then file paths / previews)
    from app.models.entities import Asset

    host_row = db.get(HostProfile, host_id)
    if host_row and result["host_image"] is None:
        if host_row.image_asset_id:
            a = db.get(Asset, host_row.image_asset_id)
            if a:
                if a.tos_key:
                    result["host_tos_key"] = a.tos_key
                if Path(a.file_path).is_file():
                    result["host_image"] = Path(a.file_path)
        if result["host_image"] is None and host_row.preview_url:
            cand = root / host_row.preview_url.lstrip("/")
            if cand.is_file():
                result["host_image"] = cand
    if host_row and result["voice_audio"] is None:
        if host_row.voice_asset_id:
            va = db.get(Asset, host_row.voice_asset_id)
            if va:
                if va.tos_key:
                    result["voice_tos_key"] = va.tos_key
                if Path(va.file_path).is_file():
                    result["voice_audio"] = Path(va.file_path)
        if result["voice_audio"] is None and host_row.voice_asset_path:
            cand = Path(host_row.voice_asset_path)
            if not cand.is_absolute():
                cand = root / host_row.voice_asset_path
            if cand.is_file():
                result["voice_audio"] = cand

    loc_row = db.get(LocationProfile, location_id)
    if loc_row and result["location_image"] is None:
        if loc_row.image_asset_id:
            la = db.get(Asset, loc_row.image_asset_id)
            if la:
                if la.tos_key:
                    result["location_tos_key"] = la.tos_key
                if Path(la.file_path).is_file():
                    result["location_image"] = Path(la.file_path)
        if result["location_image"] is None and loc_row.image_path:
            cand = Path(loc_row.image_path)
            if not cand.is_absolute():
                cand = root / loc_row.image_path.lstrip("/")
            if cand.is_file():
                result["location_image"] = cand

    return result


def _extract_sections(body: str, headings: tuple[str, ...], source: Path) -> str:
    """Copy complete Markdown sections, keeping subordinate headings intact."""
    lines = body.splitlines()
    blocks: list[str] = []
    for heading in headings:
        try:
            start = lines.index(heading)
        except ValueError:
            raise ValueError(f"直连上下文缺少章节 {heading}：{source}") from None
        level = len(heading) - len(heading.lstrip("#"))
        end = len(lines)
        for idx in range(start + 1, len(lines)):
            match = re.match(r"^(#{1,6}) ", lines[idx])
            if match and len(match.group(1)) <= level:
                end = idx
                break
        block = "\n".join(lines[start:end]).strip()
        if not any(line.strip() and not line.startswith("#") for line in lines[start + 1:end]):
            raise ValueError(f"直连上下文章节为空 {heading}：{source}")
        blocks.append(block)
    return "\n\n".join(blocks)


def _voice_line(body: str) -> str:
    return next((line for line in body.splitlines() if line.startswith("- 语音语言、")), "")


def _host_text(skills: Path, host_id: str) -> str:
    rel = HOST_PROFILES.get(host_id)
    path = skills / "ecommerce-hosts" / rel if rel else None
    if not path or not path.is_file():
        raise ValueError(
            f"v20261208 口播只认内置主播档案：{host_id} 没有映射；"
            "自定义主播请先在 skill_loader.HOST_PROFILES 里补一份档案"
        )
    body = path.read_text(encoding="utf-8").strip()
    voice = _voice_line(body)
    if not voice:
        raise ValueError(f"直连上下文缺少主播声音边界：{path}")
    return _extract_sections(body, V1208_HOST_SECTIONS, path) + "\n\n" + voice


def _outfit_text(skills: Path, host_id: str, outfit_id: str) -> str:
    rel = OUTFIT_FILES.get((host_id, outfit_id))
    path = skills / "ecommerce-hosts" / rel if rel else None
    if not path or not path.is_file():
        raise ValueError(
            f"v20261208 口播只认内置穿搭档案：{host_id}/{outfit_id} 没有映射；"
            "自定义穿搭请先在 skill_loader.OUTFIT_FILES 里补一份档案"
        )
    return _extract_sections(path.read_text(encoding="utf-8").strip(), V1208_OUTFIT_SECTIONS, path)


def _location_text(skills: Path, location_id: str) -> str:
    rel = LOCATION_PROFILES.get(location_id)
    path = skills / "ecommerce-locations" / rel if rel else None
    headings = V1208_LOCATION_SECTIONS.get(location_id)
    if not path or not path.is_file() or not headings:
        raise ValueError(
            f"v20261208 口播只认内置场地档案：{location_id} 没有映射；"
            "自定义场地请先在 skill_loader.LOCATION_PROFILES 里补一份档案"
        )
    return _extract_sections(path.read_text(encoding="utf-8").strip(), headings, path)


def _method_excerpts(skills: Path) -> list[tuple[str, str]]:
    patterns = skills / "overseas-ecommerce-writer" / "references/overseas-ecommerce/knowledge/patterns"
    excerpts: list[tuple[str, str]] = []
    for name, headings in V1208_METHODS:
        path = patterns / name / "profile.md"
        if not path.is_file():
            # Optional material: the PE still allows writing without it.
            continue
        try:
            excerpts.append((name, _extract_sections(path.read_text(encoding="utf-8").strip(), headings, path)))
        except ValueError:
            continue
    return excerpts


def load_lean_skill_context(db: Session, stage: str, host_id: str, outfit_id: str, location_id: str) -> str:
    """Inject only what lean/v20261208 asks for: selected descriptions plus optional methods.

    step2 gets the selected host identity/voice, the full outfit description, the location
    description and its usage limits, then three method excerpts. step4 gets nothing: its PE
    carries its own method and example and explicitly refuses external skill material.
    """
    if stage != "step2":
        return ""
    skills = get_settings().root_path / ".agents" / "skills"

    sections = [
        f"### 主播档案（{host_id}）｜身份、外形与声音边界\n\n{_host_text(skills, host_id)}",
        f"### 主播基础穿搭档案（{host_id}/{outfit_id}）｜整套描述\n\n{_outfit_text(skills, host_id, outfit_id)}",
        f"### 拍摄场地档案（{location_id}）｜场地描述与使用边界\n\n{_location_text(skills, location_id)}",
    ]
    for name, body in _method_excerpts(skills):
        sections.append(f"### 可选编剧方法摘录｜{name}\n\n{body}")

    header = (
        "## 已预加载的档案描述与可选方法\n\n"
        "以下正文来自本次所选档案；没有提供图片或音频，不声称已看图、试听。"
        "方法摘录按任务需要使用，不是必套剧情或动作详细程度的模板。"
        "本次直连没有文件工具，不再检索、猜路径或打开链接；未提供的资料不声称读过。"
        "输出字段和简洁要求以系统 PE 为准。\n\n"
    )
    return header + "\n---\n\n".join(sections)
