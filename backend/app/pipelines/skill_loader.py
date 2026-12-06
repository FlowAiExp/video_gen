"""Direct local & DB Skill/Profile Loader (Zero DSH dependency)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import HostProfile, LocationProfile

OUTFIT_FILES = {
    ("Z001", "C001"): "references/lulu/outfits/c001/profile.md",
    ("Z001", "C002"): "references/lulu/outfits/c002/profile.md",
    ("Z001", "C003"): "references/lulu/outfits/c003/profile.md",
}

WRITER_FILES = (
    "SKILL.md",
    "references/overseas-ecommerce/general-product-demonstration.md",
)

DIRECTOR_FILES = ("SKILL.md",)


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


def load_lean_skill_context(db: Session, stage: str, host_id: str, outfit_id: str, location_id: str) -> str:
    """Inject host/outfit/location profiles + writer/director methodology directly into prompt (NO DSH)."""
    skills = get_settings().root_path / ".agents" / "skills"
    sections: list[str] = []

    if stage == "step2":
        host_row = db.get(HostProfile, host_id)
        if host_row and host_row.profile_markdown:
            sections.append(f"### 主播档案（{host_id} {host_row.name}）\n\n{host_row.profile_markdown}")
        outfit_rel = OUTFIT_FILES.get((host_id, outfit_id))
        if outfit_rel:
            txt = _read_opt(skills / "ecommerce-hosts" / outfit_rel)
            if txt:
                sections.append(f"### 主播基础穿搭档案（{host_id}/{outfit_id}）\n\n{txt}")
        loc_row = db.get(LocationProfile, location_id)
        if loc_row and loc_row.profile_markdown:
            sections.append(f"### 拍摄场地档案（{location_id} {loc_row.name}）\n\n{loc_row.profile_markdown}")
        elif loc_row:
            sections.append(f"### 拍摄场地档案（{location_id} {loc_row.name}）\n\n{loc_row.description}")

        for rel in WRITER_FILES:
            txt = _read_opt(skills / "overseas-ecommerce-writer" / rel)
            if txt:
                sections.append(f"### 编剧方法论（{rel}）\n\n{txt[:6000]}")

    elif stage == "step4":
        for rel in DIRECTOR_FILES:
            txt = _read_opt(skills / "overseas-ecommerce-director" / rel)
            if txt:
                sections.append(f"### 导演方法论（{rel}）\n\n{txt[:6000]}")

    if not sections:
        return ""
    return "## 已预加载档案与创作方法论\n\n" + "\n\n---\n\n".join(sections)
