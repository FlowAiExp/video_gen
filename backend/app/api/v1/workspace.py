"""Workspace APIs: live Admin config hydration, Cloud-backed Uploads & URL Import, Media Serving, and Enterprise Asset Library CRUD."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.auth import can_access_org, get_current_user, get_optional_user, is_platform_admin
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import clean_public_tags, clean_public_text, sanitize_user_error, verify_media_token
from app.core.storage import (
    ALLOWED_IMAGE_MIMES,
    LocalMediaStore,
    classify_media_mime,
    clean_image_for_yy,
    download_from_cloud_storage,
    extract_video_poster_bytes,
    fetch_remote_media,
    get_public_storage_summary,
    inspect_media_metadata,
    sniff_mime,
    sync_bytes_to_cloud_storage,
)
from app.models.entities import (
    Asset,
    AuditLog,
    ComplianceTerm,
    HostProfile,
    LocationProfile,
    ModelTool,
    Organization,
    PipelineBinding,
    PlatformConfig,
    PlotTemplate,
    Product,
    Role,
    User,
    VideoRecord,
    YYModelCatalog,
    new_id,
)
from app.pipelines.drama_commerce import DRAMA_TEMPLATES
from app.pipelines.sofa_replicate import (
    GENERIC_VIRAL_BLUEPRINTS,
    SOFA_MARKET_PLAYBOOK,
    SOFA_VIRAL_BLUEPRINTS,
)
from app.pipelines.ugc_seeding import UGC_FORMATS, UGC_PERSONAS

logger = logging.getLogger(__name__)

router = APIRouter(tags=["workspace"])


def _get_cfg(db: Session, key: str, default: Any) -> Any:
    row = db.get(PlatformConfig, key)
    return row.value if row else default


def _parse_tags(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()][:12]
    text = raw.strip()
    if text.startswith("["):
        try:
            arr = json.loads(text)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()][:12]
        except Exception:
            pass
    return [t.strip() for t in text.replace("，", ",").split(",") if t.strip()][:12]


def _user_name_map(db: Session, user_ids: set[str | None]) -> dict[str, str]:
    clean = [uid for uid in user_ids if uid]
    if not clean:
        return {}
    rows = db.scalars(select(User).where(User.id.in_(clean))).all()
    return {u.id: u.name for u in rows}


def _asset_dto(
    a: Asset,
    deduplicated: bool = False,
    *,
    is_platform: bool = False,
    user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    creator_name = (
        (user_map or {}).get(a.created_by or "", "")
        if a.created_by
        else ("平台内置" if a.org_id is None else "")
    )
    raw_title = a.title or a.filename
    pub_title = raw_title if is_platform else clean_public_text(raw_title)
    pub_filename = a.filename if is_platform else clean_public_text(a.filename)
    dto: dict[str, Any] = {
        "id": a.id,
        "asset_id": a.id,
        "org_id": a.org_id,
        "created_by": a.created_by,
        "creator_name": creator_name,
        "kind": a.kind,
        "title": pub_title,
        "name": pub_title,
        "filename": pub_filename,
        "category": a.category or "general",
        "tags": list(a.tags or []) if is_platform else clean_public_tags(a.tags),
        "is_viral": bool("爆款" in (a.tags or []) or (a.meta or {}).get("viral_hit")),
        "from_video_id": str((a.meta or {}).get("from_video_id") or ""),
        "content_type": a.content_type,
        "size_bytes": a.size_bytes,
        "sha256": a.sha256,
        "source_type": a.source_type or "upload",
        "source_url": a.source_url or "",
        "sync_status": a.sync_status or ("synced" if a.tos_key else "local_only"),
        "width": a.width or 0,
        "height": a.height or 0,
        "duration_ms": a.duration_ms or 0,
        "poster_asset_id": a.poster_asset_id,
        "poster_url": f"/api/v1/assets/{a.poster_asset_id}/content" if a.poster_asset_id else "",
        "url": f"/api/v1/assets/{a.id}/content",
        "deduplicated": deduplicated,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }
    if is_platform:
        dto["storage_backend"] = a.storage_backend or "local"
        dto["storage_bucket"] = a.storage_bucket or ""
        dto["tos_key"] = a.tos_key or ""
        dto["storage_url"] = a.storage_url or ""
        dto["meta"] = dict(a.meta or {})
    return dto


def _enforce_org_storage_quota(db: Session, org_id: str | None, new_bytes: int) -> None:
    """Prevent unbounded disk exhaustion DoS via per-tenant total storage ceilings."""
    if not org_id:
        return
    org = db.get(Organization, org_id)
    if not org or org.org_type == "platform":
        return
    limit_bytes = (50 if org.org_type == "enterprise" else 2) * 1024 * 1024 * 1024
    used_bytes = db.scalar(select(func.coalesce(func.sum(Asset.size_bytes), 0)).where(Asset.org_id == org_id)) or 0
    if int(used_bytes) + int(new_bytes) > limit_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"当前空间云端素材容量已达上限（{limit_bytes // (1024 * 1024 * 1024)}GB），请清理旧素材或联系扩容",
        )


def _persist_media_asset(
    db: Session,
    *,
    data: bytes,
    filename: str,
    kind: str,
    mime: str,
    ext: str,
    org_id: str | None = None,
    created_by: str | None = None,
    source_type: str = "upload",
    source_url: str | None = None,
    title: str = "",
    category: str = "general",
    tags: list[str] | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> tuple[Asset, bool]:
    """
    Content-addressed enterprise asset ingestion:
    1) SHA-256 deduplication (instant hit if already stored + synced)
    2) Local hot-cache persistence
    3) Automatic width/height/duration extraction + FFmpeg poster frame for videos
    4) Dual-write sync to active Cloud Object Storage (Volcengine TOS / Aliyun OSS / Tencent COS)
    5) Complete metadata ledger saved in PostgreSQL `assets` table
    """
    # Reference images are normalized once, at ingest: these exact bytes are what the video
    # model later fetches from TOS, so EXIF/ICC/trailing-junk stripping has to happen before
    # the content hash is taken. Resolution is preserved (no long-edge cap).
    normalized_meta: dict[str, Any] = {}
    if kind == "image":
        original_mime, original_bytes = mime, len(data)
        try:
            cleaned, cleaned_mime, cleaned_reason = clean_image_for_yy(data, min_edge=0)
        except Exception:  # noqa: BLE001 - an unreadable image cannot be a reference
            raise HTTPException(status_code=400, detail="上传的图片格式异常或文件已损坏，请换一张 JPG/PNG/WebP 图片重试") from None
        if cleaned is not data:
            data = cleaned
            if cleaned_mime != mime:
                mime = cleaned_mime
                new_ext = ALLOWED_IMAGE_MIMES.get(mime)
                if new_ext:
                    ext = new_ext
                    filename = str(Path(filename).with_suffix(new_ext))
            normalized_meta = {
                "image_normalized": True,
                # e.g. "exif+container" or "mode" — why this file had to be rewritten
                "normalized_reason": cleaned_reason,
                "normalized_from": {"mime": original_mime, "bytes": original_bytes},
            }

    sha = hashlib.sha256(data).hexdigest()
    clean_title = (title or "").strip()[:180]
    clean_cat = (category or "general").strip()[:48] or "general"
    clean_tags = _parse_tags(tags or [])

    # Instant content-addressed deduplication scoped strictly per tenant org_id
    dedup_stmt = select(Asset).where(Asset.sha256 == sha, Asset.kind == kind)
    if org_id is not None:
        dedup_stmt = dedup_stmt.where(Asset.org_id == org_id)
    else:
        dedup_stmt = dedup_stmt.where(Asset.org_id.is_(None))
    existing = db.scalars(dedup_stmt.order_by(Asset.created_at.asc()).limit(1)).first()
    if existing and (Path(existing.file_path).is_file() or existing.tos_key):
        # Ensure local hot cache exists if only cloud key survived
        if not Path(existing.file_path).is_file():
            store = LocalMediaStore()
            dest = store.put_bytes(f"uploads/{existing.id}{ext}", data)
            existing.file_path = str(dest)
        # Retry cloud sync automatically if previously local_only
        if existing.sync_status != "synced" or not existing.tos_key:
            cloud = sync_bytes_to_cloud_storage(
                db, data=data, sha256_hex=sha, filename=existing.filename, mime=existing.content_type, kind=kind
            )
            if cloud["sync_status"] == "synced":
                existing.storage_backend = cloud["storage_backend"]
                existing.storage_bucket = cloud["storage_bucket"]
                existing.tos_key = cloud["tos_key"]
                existing.storage_url = cloud["storage_url"]
                existing.sync_status = "synced"
        # Enrich title/category/tags if the caller supplied richer metadata
        if clean_title and not existing.title:
            existing.title = clean_title
        if clean_cat != "general" and (not existing.category or existing.category == "general"):
            existing.category = clean_cat
        if clean_tags:
            merged_tags = list(dict.fromkeys([*(existing.tags or []), *clean_tags]))[:12]
            existing.tags = merged_tags
        if source_url and not existing.source_url:
            existing.source_url = source_url[:1024]
        if created_by and not existing.created_by:
            existing.created_by = created_by
        db.commit()
        db.refresh(existing)
        return existing, True

    aid = new_id("asset")
    store = LocalMediaStore()
    dest = store.put_bytes(f"uploads/{aid}{ext}", data)
    media_meta = inspect_media_metadata(dest, kind)

    # Extract & persist JPEG poster frame for video assets (also synced to cloud!)
    poster_id: str | None = None
    if kind == "video":
        poster_bytes = extract_video_poster_bytes(dest)
        if poster_bytes:
            p_sha = hashlib.sha256(poster_bytes).hexdigest()
            p_aid = new_id("asset")
            p_dest = store.put_bytes(f"posters/{p_aid}.jpg", poster_bytes)
            p_meta = inspect_media_metadata(p_dest, "image")
            p_cloud = sync_bytes_to_cloud_storage(
                db, data=poster_bytes, sha256_hex=p_sha, filename=f"{aid}_poster.jpg", mime="image/jpeg", kind="image"
            )
            poster_row = Asset(
                id=p_aid,
                org_id=org_id,
                created_by=created_by,
                kind="image",
                title=f"{clean_title or filename} 封面"[:180],
                category="poster",
                tags=[],
                filename=f"{aid}_poster.jpg",
                content_type="image/jpeg",
                size_bytes=len(poster_bytes),
                sha256=p_sha,
                file_path=str(p_dest),
                source_type="generated",
                storage_backend=p_cloud["storage_backend"],
                storage_bucket=p_cloud["storage_bucket"],
                tos_key=p_cloud["tos_key"],
                storage_url=p_cloud["storage_url"],
                sync_status=p_cloud["sync_status"],
                width=p_meta["width"],
                height=p_meta["height"],
                meta={"poster_for_asset_id": aid},
            )
            db.add(poster_row)
            db.flush()
            poster_id = p_aid

    cloud = sync_bytes_to_cloud_storage(db, data=data, sha256_hex=sha, filename=filename, mime=mime, kind=kind)
    meta_dict = {**(extra_meta or {}), **normalized_meta}
    if cloud.get("sync_error"):
        meta_dict["last_sync_error"] = cloud["sync_error"]

    asset = Asset(
        id=aid,
        org_id=org_id,
        created_by=created_by,
        kind=kind,
        title=clean_title or Path(filename).stem[:180],
        category=clean_cat,
        tags=clean_tags,
        filename=filename[:255],
        content_type=mime,
        size_bytes=len(data),
        sha256=sha,
        file_path=str(dest),
        source_type=source_type,
        source_url=(source_url or "")[:1024] or None,
        storage_backend=cloud["storage_backend"],
        storage_bucket=cloud["storage_bucket"],
        tos_key=cloud["tos_key"],
        storage_url=cloud["storage_url"],
        sync_status=cloud["sync_status"],
        width=media_meta["width"],
        height=media_meta["height"],
        duration_ms=media_meta["duration_ms"],
        poster_asset_id=poster_id,
        meta=meta_dict,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset, False


_PUBLIC_TECH_PAREN_RE = re.compile(r"\s*[\(（][^\)）]*(?:seedance|seedream|magi|remotion|ffmpeg|gemini|doubao|deepseek|yingyue|haomao|volces)[^\)）]*[\)）]", re.I)
_PUBLIC_TECH_WORD_RE = re.compile(r"(?:Remotion\s*\d*|Seedance[\s\d\.-]*|Seedream[\s\d\.-]*|MAGI[\s\d\.-]*|FFmpeg)", re.I)


def _clean_public_label(text: Any) -> str:
    s = str(text or "")
    s = _PUBLIC_TECH_PAREN_RE.sub("", s)
    s = _PUBLIC_TECH_WORD_RE.sub("智能渲染", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _sanitize_specs_for_user(specs: Any) -> Any:
    if not isinstance(specs, dict):
        return specs
    out = dict(specs)
    if isinstance(out.get("resolutions"), list):
        out["resolutions"] = [
            {**r, "label": _clean_public_label(r.get("label"))} if isinstance(r, dict) else r
            for r in out["resolutions"]
        ]
    return out


@router.get("/config/live")
def get_live_workbench_config(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Workbench fetches live configuration dynamically published from Admin Console.

    Strictly strips internal model IDs, procurement prices, providers, cloud bucket info,
    and pipeline step bindings for all non-platform-admin callers.
    """
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    raw_engines = _get_cfg(db, "engines", [])
    raw_specs = _get_cfg(db, "specs", {})
    if is_plat:
        engines_out = raw_engines
        specs_out = raw_specs
    else:
        engines_out = [
            {
                "id": e.get("id"),
                "name": _clean_public_label(e.get("name")),
                "tag": _clean_public_label(e.get("tag")),
                "avgMin": e.get("avgMin"),
                "credits": e.get("credits"),
                "enabled": e.get("enabled", True),
                "allowed_resolutions": e.get("allowed_resolutions") or ["720p"],
            }
            for e in (raw_engines if isinstance(raw_engines, list) else [])
            if isinstance(e, dict)
        ]
        specs_out = _sanitize_specs_for_user(raw_specs)

    payload: dict[str, Any] = {
        "modules": _get_cfg(db, "modules", []),
        "specs": specs_out,
        "engines": engines_out,
        "limits": _get_cfg(db, "limits", {}),
        "ui_settings": _get_cfg(db, "ui_settings", {"show_price_in_studio": False}),
        "feedback_tags": _get_cfg(db, "feedback_tags", []),
        "sofa_markets": [
            {
                "code": code,
                "flag": v.get("flag", "🌍"),
                "name": v["name"],
                "units": v.get("units", "cm"),
                "default_language": v.get("default_language", "英文"),
                "living_room_aesthetic": v.get("living_room_aesthetic", ""),
                "pain_points": v.get("key_pain_points", []),
            }
            for code, v in SOFA_MARKET_PLAYBOOK.items()
        ],
        "sofa_blueprints": [
            {
                "id": bp["id"],
                "name": bp["name"],
                "sofa_types": bp["sofa_types"],
                "hook_formula": bp["hook_formula"],
                "default_duration": bp["default_duration"],
            }
            for bp in SOFA_VIRAL_BLUEPRINTS.values()
        ],
        "generic_blueprints": [
            {
                "id": bp["id"],
                "name": bp["name"],
                "tag": bp.get("tag", ""),
                "hook_formula": bp["hook_formula"],
                "default_duration": bp["default_duration"],
            }
            for bp in GENERIC_VIRAL_BLUEPRINTS.values()
        ],
        "drama_templates": [
            {
                "id": tpl["id"],
                "name": tpl["name"],
                "tag": tpl.get("tag", ""),
                "cast_hint": tpl.get("cast_hint", "dual_actor"),
                "hook_formula": tpl["hook_formula"],
                "beats_preview": tpl.get("beats_preview", []),
            }
            for tpl in DRAMA_TEMPLATES.values()
        ],
        "ugc_formats": [
            {
                "id": fmt["id"],
                "name": fmt["name"],
                "tag": fmt.get("tag", ""),
                "hands_only": bool(fmt.get("hands_only")),
                "hook_formula": fmt["hook_formula"],
                "beats_preview": fmt.get("beats_preview", []),
            }
            for fmt in UGC_FORMATS.values()
        ],
        "ugc_personas": [
            {
                "id": p["id"],
                "name": p["name"],
                "tag": p.get("tag", ""),
            }
            for p in UGC_PERSONAS.values()
        ],
    }

    if is_plat:
        yy_avail = db.scalars(
            select(YYModelCatalog).where(YYModelCatalog.status == "available").order_by(YYModelCatalog.price_yuan.asc())
        ).all()
        routing = _get_cfg(db, "yy_routing_policy", {}) or {}
        price_min = float(routing.get("price_min", 1.0))
        price_max = float(routing.get("price_max", 7.0))
        yy_avail = [m for m in yy_avail if price_min <= float(m.price_yuan or 0) <= price_max]
        tools = db.scalars(select(ModelTool).where(ModelTool.enabled.is_(True)).order_by(ModelTool.sort_order.asc())).all()
        bindings = db.scalars(select(PipelineBinding).order_by(PipelineBinding.pipeline_type, PipelineBinding.step_order)).all()
        payload["storage_summary"] = get_public_storage_summary(db)
        payload["available_video_models"] = [
            {
                "id": m.variant_id,
                "family": m.family,
                "label": m.label,
                "resolution": m.resolution,
                "price_yuan": float(m.price_yuan),
                "max_prompt_chars": m.max_prompt_chars,
                "provider": "yingyue",
            }
            for m in yy_avail
        ] + [
            {
                "id": t.code,
                "family": str((t.capabilities or {}).get("family") or "haomao"),
                "label": t.name,
                "resolution": str((t.capabilities or {}).get("resolution") or "720p"),
                "price_yuan": float(t.unit_price_yuan or 0),
                "max_prompt_chars": int((t.capabilities or {}).get("max_prompt_chars") or 0),
                # 显式可选：sand 只出现在下拉里，不进自动候选池（_collect_live_video_models 仍只收 haomao）。
                "provider": (t.provider or "haomao"),
                "billing_mode": t.billing_mode,
            }
            for t in tools
            if t.category == "video_gen" and (t.provider or "") in {"haomao", "sand"}
        ]
        payload["active_tools_count"] = len(tools)
        payload["pipeline_bindings_summary"] = [
            {"pipeline_type": b.pipeline_type, "step_key": b.step_key, "step_label": b.step_label, "primary_tool": b.primary_tool_code, "queue": b.queue_name}
            for b in bindings
        ]
    else:
        payload["available_video_models"] = []

    return payload


# ==============================================================================
# Media Uploads, Remote URL Import, Cloud Sync & Content Serving (Read-Through)
# ==============================================================================
@router.post("/uploads")
async def upload_media(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    category: str = Form(default="general"),
    tags: str = Form(default=""),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件不能为空")
    max_bytes = get_settings().MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail=f"单文件不能超过 {get_settings().MAX_UPLOAD_MB}MB")
    _enforce_org_storage_quota(db, user.org_id, len(data))

    mime = sniff_mime(data, file.filename or "", file.content_type)
    classified = classify_media_mime(mime)
    if not classified:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{mime}")
    kind, ext = classified
    if kind == "image":
        # Images are normalized here and then shipped to the video model as-is, so the size
        # ceiling has to be enforced at ingest instead of by a later downscale.
        image_max = get_settings().MAX_IMAGE_UPLOAD_MB * 1024 * 1024
        if len(data) > image_max:
            raise HTTPException(
                status_code=400,
                detail=f"参考图片不能超过 {get_settings().MAX_IMAGE_UPLOAD_MB}MB（当前 {len(data) / (1024 * 1024):.1f}MB）",
            )
    fname = (file.filename or f"upload{ext}")[:200]

    asset, dedup = _persist_media_asset(
        db,
        data=data,
        filename=fname,
        kind=kind,
        mime=mime,
        ext=ext,
        org_id=user.org_id,
        created_by=user.id,
        source_type="upload",
        title=title,
        category=category,
        tags=_parse_tags(tags),
    )
    umap = _user_name_map(db, {asset.created_by})
    return _asset_dto(asset, deduplicated=dedup, is_platform=is_platform_admin(user, role), user_map=umap)


class AssetImportUrlIn(BaseModel):
    url: str | None = None
    urls: list[str] = Field(default_factory=list)
    title: str = ""
    category: str = "general"
    tags: list[str] = Field(default_factory=list)


class AssetPatchIn(BaseModel):
    title: str | None = None
    category: str | None = None
    tags: list[str] | None = None


@router.post("/assets/import-url")
def import_asset_from_url(
    body: AssetImportUrlIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Ingest one or multiple remote image/video/audio URLs safely into Cloud Storage + PostgreSQL."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    raw_urls = [u.strip() for u in body.urls if u and u.strip()]
    if body.url and body.url.strip():
        raw_urls.insert(0, body.url.strip())
    # Deduplicate URLs preserving order (cap 10 per batch)
    url_list = list(dict.fromkeys(raw_urls))[:10]
    if not url_list:
        raise HTTPException(status_code=400, detail="请输入至少 1 条有效的图片或视频链接")

    max_bytes = get_settings().MAX_UPLOAD_MB * 1024 * 1024
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for idx, u in enumerate(url_list):
        try:
            fetched = fetch_remote_media(u, max_bytes=max_bytes)
            if fetched["kind"] == "image":
                image_max = get_settings().MAX_IMAGE_UPLOAD_MB * 1024 * 1024
                if len(fetched["data"]) > image_max:
                    raise ValueError(f"参考图片不能超过 {get_settings().MAX_IMAGE_UPLOAD_MB}MB")
            item_title = body.title.strip()
            if item_title and len(url_list) > 1:
                item_title = f"{item_title} #{idx + 1}"
            _enforce_org_storage_quota(db, user.org_id, len(fetched["data"]))
            asset, dedup = _persist_media_asset(
                db,
                data=fetched["data"],
                filename=fetched["filename"],
                kind=fetched["kind"],
                mime=fetched["mime"],
                ext=fetched["ext"],
                org_id=user.org_id,
                created_by=user.id,
                source_type="url",
                source_url=u,
                title=item_title,
                category=body.category,
                tags=body.tags,
                extra_meta={"resolved_url": fetched["final_url"]},
            )
            umap = _user_name_map(db, {asset.created_by})
            imported.append(_asset_dto(asset, deduplicated=dedup, is_platform=is_plat, user_map=umap))
        except Exception as exc:
            errors.append({"url": u, "error": sanitize_user_error(str(exc)) or "链接拉取失败，请确认地址可公开访问"})

    if not imported and errors:
        raise HTTPException(status_code=400, detail=errors[0]["error"])

    # Return single asset fields at top-level when single URL for ergonomic callers, plus `items` & `errors`
    resp: dict[str, Any] = {"items": imported, "errors": errors, "imported_count": len(imported)}
    if len(imported) == 1:
        resp.update(imported[0])
    return resp


@router.get("/assets")
def list_assets(
    kind: str | None = None,
    category: str | None = None,
    q: str | None = None,
    include_posters: bool = False,
    viral_only: bool = False,
    mine_only: bool = False,
    limit: int = 200,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Studio workspace assets: ALWAYS scoped to caller's own space (+ official shared templates).
    Platform super-admin manages cross-tenant assets in /admin, never polluting /studio.
    """
    user, role = ctx
    is_super = is_platform_admin(user, role)
    stmt = select(Asset).order_by(Asset.created_at.desc())
    if mine_only:
        stmt = stmt.where(Asset.org_id == user.org_id, Asset.created_by == user.id)
    else:
        stmt = stmt.where(or_(Asset.org_id == user.org_id, Asset.org_id.is_(None)))
    if not include_posters:
        stmt = stmt.where(Asset.category != "poster", ~Asset.filename.ilike("%_poster%"))
    if kind and kind != "all":
        stmt = stmt.where(Asset.kind == kind)
    if category and category != "all":
        stmt = stmt.where(Asset.category == category)
    rows = db.scalars(stmt.limit(min(limit, 500))).all()

    if viral_only:
        rows = [
            a for a in rows
            if "爆款" in (a.tags or []) or bool((a.meta or {}).get("viral_hit"))
        ]
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            a for a in rows
            if needle in f"{a.title} {a.filename} {a.category} {a.source_url or ''} {' '.join(a.tags or [])}".lower()
        ]

    cnt_stmt = select(Asset).where(
        Asset.category != "poster",
        ~Asset.filename.ilike("%_poster%"),
        or_(Asset.org_id == user.org_id, Asset.org_id.is_(None)),
    )
    all_non_poster = db.scalars(cnt_stmt).all()
    counts = {
        "total": len(all_non_poster),
        "image": sum(1 for a in all_non_poster if a.kind == "image"),
        "video": sum(1 for a in all_non_poster if a.kind == "video"),
        "audio": sum(1 for a in all_non_poster if a.kind == "audio"),
        "viral": sum(1 for a in all_non_poster if "爆款" in (a.tags or []) or bool((a.meta or {}).get("viral_hit"))),
        "synced_cloud": sum(1 for a in all_non_poster if a.sync_status == "synced" and a.tos_key),
    }
    umap = _user_name_map(db, {a.created_by for a in rows})
    res_assets: dict[str, Any] = {
        "items": [_asset_dto(a, is_platform=is_super, user_map=umap) for a in rows],
        "counts": counts,
    }
    if is_super:
        res_assets["storage_summary"] = get_public_storage_summary(db)
    return res_assets


@router.patch("/assets/{asset_id}")
def patch_asset(
    asset_id: str,
    body: AssetPatchIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    if not can_access_org(user, role, a.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权编辑该素材")
    if body.title is not None:
        a.title = body.title.strip()[:180]
    if body.category is not None:
        a.category = body.category.strip()[:48] or "general"
    if body.tags is not None:
        a.tags = _parse_tags(body.tags)
    db.commit()
    db.refresh(a)
    return _asset_dto(a, is_platform=is_platform_admin(user, role))


@router.post("/assets/{asset_id}/sync-cloud")
def sync_single_asset_to_cloud(
    asset_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    if not can_access_org(user, role, a.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权同步该素材")
    p = Path(a.file_path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="本地缓存文件不存在，无法补传")
    data = p.read_bytes()
    sha = a.sha256 or hashlib.sha256(data).hexdigest()
    cloud = sync_bytes_to_cloud_storage(db, data=data, sha256_hex=sha, filename=a.filename, mime=a.content_type, kind=a.kind)
    a.storage_backend = cloud["storage_backend"]
    a.storage_bucket = cloud["storage_bucket"]
    a.tos_key = cloud["tos_key"]
    a.storage_url = cloud["storage_url"]
    a.sync_status = cloud["sync_status"]
    if cloud.get("sync_error"):
        a.meta = {**(a.meta or {}), "last_sync_error": cloud["sync_error"]}
    db.commit()
    db.refresh(a)
    if a.sync_status != "synced":
        raise HTTPException(status_code=502, detail=cloud.get("sync_error") or "云端同步失败")
    return _asset_dto(a, is_platform=True)


@router.delete("/assets/{asset_id}")
def delete_asset(
    asset_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    if not can_access_org(user, role, a.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除该素材")
    file_path = a.file_path
    poster_id = a.poster_asset_id
    asset_org_id = a.org_id or user.org_id
    asset_label = a.title or a.filename
    db.delete(a)
    db.add(AuditLog(
        org_id=asset_org_id,
        actor=user.name,
        module="资产管理",
        detail=f"删除素材「{asset_label}」（{asset_id}）",
    ))
    db.commit()
    # Clean up unreferenced local hot cache file safely (never unlink files still owned by finished VideoRecords!)
    still_used_assets = db.scalar(select(func.count(Asset.id)).where(Asset.file_path == file_path)) or 0
    still_used_videos = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.file_path == file_path)) or 0
    if still_used_assets == 0 and still_used_videos == 0 and file_path and Path(file_path).is_file():
        try:
            Path(file_path).unlink(missing_ok=True)
        except Exception:
            pass
    if poster_id:
        poster_used_assets = db.scalar(select(func.count(Asset.id)).where(Asset.poster_asset_id == poster_id)) or 0
        poster_used_videos = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.poster_asset_id == poster_id)) or 0
        if poster_used_assets == 0 and poster_used_videos == 0:
            poster = db.get(Asset, poster_id)
            if poster:
                p_path = poster.file_path
                db.delete(poster)
                db.commit()
                try:
                    Path(p_path).unlink(missing_ok=True)
                except Exception:
                    pass
    return {"ok": True, "id": asset_id}


@router.get("/assets/{asset_id}/content")
def get_asset_content(
    asset_id: str,
    sig: str | None = Query(default=None),
    opt_ctx: tuple[User, Role | None] | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="素材不存在")
    if not verify_media_token(sig, "asset", asset_id):
        if opt_ctx is None:
            raise HTTPException(status_code=401, detail="请先登录后查看素材")
        user, role = opt_ctx
        if not can_access_org(user, role, asset.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail="无权访问其他租户的私有素材")
    p = Path(asset.file_path)
    # Self-healing read-through cache: if local disk file is missing, restore from Cloud Object Storage!
    if not p.is_file() and asset.tos_key and asset.storage_backend != "local":
        restored = download_from_cloud_storage(db, asset.storage_backend, asset.tos_key)
        if restored:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(restored)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="素材文件不存在且云端回源失败")
    headers = {"Cache-Control": "private, max-age=3600"}
    if asset.sha256:
        headers["ETag"] = f'"{asset.sha256}"'
    return FileResponse(str(p), media_type=asset.content_type, headers=headers)


# ==============================================================================
# Products / SKU Library
# ==============================================================================
class ProductIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=180)
    category: str = "home"
    market: str = "US TikTok"
    price_display: str = ""
    detail: str = ""
    selling_points: list[str] = Field(default_factory=list)
    image_asset_ids: list[str] = Field(default_factory=list)
    video_asset_ids: list[str] = Field(default_factory=list)
    extra_specs: dict[str, Any] = Field(default_factory=dict)


def _product_dto(db: Session, p: Product, *, user_map: dict[str, str] | None = None) -> dict[str, Any]:
    imgs = []
    for aid in p.image_asset_ids or []:
        a = db.get(Asset, aid)
        if a:
            imgs.append(_asset_dto(a, user_map=user_map))
    vids = []
    for vid in p.video_asset_ids or []:
        a = db.get(Asset, vid)
        if a:
            vids.append(_asset_dto(a, user_map=user_map))
    creator_name = (user_map or {}).get(p.created_by or "", "") if p.created_by else ""
    if p.created_by and not creator_name and user_map is None:
        u = db.get(User, p.created_by)
        creator_name = u.name if u else ""
    return {
        "id": p.id,
        "org_id": p.org_id,
        "created_by": p.created_by,
        "creator_name": creator_name,
        "name": p.name,
        "category": p.category,
        "market": p.market,
        "price_display": p.price_display,
        "detail": p.detail,
        "selling_points": list(p.selling_points or []),
        "image_asset_ids": [im["asset_id"] for im in imgs],
        "video_asset_ids": [vd["asset_id"] for vd in vids],
        "images": imgs,
        "videos": vids,
        "extra_specs": dict(p.extra_specs or {}),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


@router.get("/products")
def list_products(
    mine_only: bool = False,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    stmt = select(Product).where(Product.org_id == user.org_id).order_by(Product.updated_at.desc())
    if mine_only:
        stmt = stmt.where(Product.created_by == user.id)
    rows = db.scalars(stmt).all()
    umap = _user_name_map(db, {p.created_by for p in rows})
    return {"items": [_product_dto(db, p, user_map=umap) for p in rows]}


def _validate_safe_preview_url(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("/") and not s.startswith("//"):
        return s[:512]
    low = s.lower()
    if low.startswith(("https://", "http://")):
        return s[:512]
    raise HTTPException(status_code=400, detail="预览链接协议不合法，仅允许站内路径或 http(s) 链接")


def _resolve_tenant_asset(
    db: Session,
    asset_id: str | None,
    user: User,
    role: Role | None,
    *,
    allow_shared: bool = True,
) -> Asset | None:
    aid = (asset_id or "").strip()
    if not aid:
        return None
    a = db.get(Asset, aid)
    if not a:
        raise HTTPException(status_code=400, detail=f"引用的素材不存在：{aid}")
    if not can_access_org(user, role, a.org_id, allow_shared=allow_shared):
        raise HTTPException(status_code=403, detail="无权引用其他租户的私有素材")
    return a


@router.post("/products")
def create_product(
    body: ProductIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    img_ids = list(dict.fromkeys(body.image_asset_ids))
    vid_ids = list(dict.fromkeys(body.video_asset_ids))
    for aid in [*img_ids, *vid_ids]:
        _resolve_tenant_asset(db, aid, user, role, allow_shared=True)
    p = Product(
        org_id=user.org_id,
        created_by=user.id,
        name=body.name.strip(),
        category=body.category,
        market=body.market,
        price_display=body.price_display,
        detail=body.detail.strip(),
        selling_points=body.selling_points or [s.strip() for s in body.detail.replace("\n", "；").split("；") if s.strip()][:5],
        image_asset_ids=img_ids,
        video_asset_ids=vid_ids,
        extra_specs=body.extra_specs,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _product_dto(db, p, user_map={user.id: user.name})


@router.patch("/products/{product_id}")
def update_product(
    product_id: str,
    body: ProductIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(status_code=404, detail="商品不存在")
    if not can_access_org(user, role, p.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权修改其他租户的商品")
    img_ids = list(dict.fromkeys(body.image_asset_ids))
    vid_ids = list(dict.fromkeys(body.video_asset_ids))
    for aid in [*img_ids, *vid_ids]:
        _resolve_tenant_asset(db, aid, user, role, allow_shared=True)
    p.name = body.name.strip()
    p.category = body.category
    p.market = body.market
    p.price_display = body.price_display
    p.detail = body.detail.strip()
    p.selling_points = body.selling_points or [s.strip() for s in body.detail.replace("\n", "；").split("；") if s.strip()][:5]
    p.image_asset_ids = img_ids
    p.video_asset_ids = vid_ids
    p.extra_specs = body.extra_specs
    db.commit()
    db.refresh(p)
    return _product_dto(db, p)


@router.delete("/products/{product_id}")
def delete_product(
    product_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(status_code=404, detail="商品不存在")
    if not can_access_org(user, role, p.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除其他租户的商品")
    prod_org_id = p.org_id or user.org_id
    prod_name = p.name
    db.delete(p)
    db.add(AuditLog(
        org_id=prod_org_id,
        actor=user.name,
        module="资产管理",
        detail=f"删除商品 SKU「{prod_name}」（{product_id}）",
    ))
    db.commit()
    return {"ok": True, "id": product_id}


# ==============================================================================
# Hosts, Locations, Plots & Compliance Terms
# ==============================================================================
class HostIn(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=120)
    tag: str = ""
    default_outfit: str = "C002"
    default_location: str = "P001"
    image_asset_id: str | None = None
    voice_asset_id: str | None = None
    preview_url: str = ""
    voice_asset_path: str = ""
    profile_markdown: str = ""


class LocationIn(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=120)
    tag: str = ""
    description: str = ""
    image_asset_id: str | None = None
    preview_url: str = ""
    image_path: str = ""
    profile_markdown: str = ""


class PlotIn(BaseModel):
    title: str
    subtitle: str = ""
    rhythm: str = ""
    category: str = "general"


class ComplianceIn(BaseModel):
    blocked_term: str
    safe_alternative: str = ""
    platform: str = "TikTok / Meta"


def _host_dto(
    db: Session,
    h: HostProfile,
    *,
    is_platform: bool = False,
    user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    img_a = db.get(Asset, h.image_asset_id) if h.image_asset_id else None
    voice_a = db.get(Asset, h.voice_asset_id) if h.voice_asset_id else None
    creator_name = (
        (user_map or {}).get(h.created_by or "", "")
        if h.created_by
        else ("平台内置" if h.org_id is None else "")
    )
    # Security (anti-cloning): NEVER expose internal built-in skill markdown/file paths via workbench API
    safe_md = "" if h.is_builtin else (h.profile_markdown or "")
    dto: dict[str, Any] = {
        "id": h.id,
        "org_id": h.org_id,
        "created_by": h.created_by,
        "creator_name": creator_name,
        "name": h.name,
        "tag": h.tag,
        "default_outfit": h.default_outfit,
        "outfits": h.outfits or [],
        "default_location": h.default_location,
        "image_asset_id": h.image_asset_id,
        "voice_asset_id": h.voice_asset_id,
        "preview_url": f"/api/v1/assets/{img_a.id}/content" if img_a else h.preview_url,
        "voice_url": f"/api/v1/assets/{voice_a.id}/content" if voice_a else "",
        "sync_status": img_a.sync_status if img_a else ("synced" if h.is_builtin else "local_only"),
        "profile_markdown": safe_md,
        "is_builtin": h.is_builtin,
    }
    if is_platform:
        dto["storage_backend"] = img_a.storage_backend if img_a else ("tos" if h.is_builtin else "local")
    return dto


def _location_dto(
    db: Session,
    l: LocationProfile,
    *,
    is_platform: bool = False,
    user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    img_a = db.get(Asset, l.image_asset_id) if l.image_asset_id else None
    creator_name = (
        (user_map or {}).get(l.created_by or "", "")
        if l.created_by
        else ("平台内置" if l.org_id is None else "")
    )
    # Security (anti-cloning): NEVER expose internal built-in skill markdown/file paths via workbench API
    safe_md = "" if l.is_builtin else (l.profile_markdown or "")
    dto: dict[str, Any] = {
        "id": l.id,
        "org_id": l.org_id,
        "created_by": l.created_by,
        "creator_name": creator_name,
        "name": l.name,
        "tag": l.tag,
        "description": l.description,
        "image_asset_id": l.image_asset_id,
        "preview_url": f"/api/v1/assets/{img_a.id}/content" if img_a else l.preview_url,
        "sync_status": img_a.sync_status if img_a else ("synced" if l.is_builtin else "local_only"),
        "profile_markdown": safe_md,
        "is_builtin": l.is_builtin,
    }
    if is_platform:
        dto["storage_backend"] = img_a.storage_backend if img_a else ("tos" if l.is_builtin else "local")
    return dto


@router.get("/hosts")
def list_hosts(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    stmt = (
        select(HostProfile)
        .where(or_(HostProfile.org_id == user.org_id, HostProfile.org_id.is_(None)))
        .order_by(HostProfile.is_builtin.desc(), HostProfile.created_at.asc())
    )
    rows = db.scalars(stmt).all()
    umap = _user_name_map(db, {h.created_by for h in rows})
    return {"items": [_host_dto(db, h, is_platform=is_plat, user_map=umap) for h in rows]}


@router.post("/hosts")
def create_host(
    body: HostIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    hid = new_id("H")
    img_a = _resolve_tenant_asset(db, body.image_asset_id, user, role, allow_shared=True)
    voice_a = _resolve_tenant_asset(db, body.voice_asset_id, user, role, allow_shared=True)
    preview_url = f"/api/v1/assets/{img_a.id}/content" if img_a else _validate_safe_preview_url(body.preview_url)
    # Security: NEVER accept arbitrary server file paths from client body.voice_asset_path
    voice_path = voice_a.file_path if voice_a else ""

    h = HostProfile(
        id=hid,
        org_id=user.org_id,
        created_by=user.id,
        name=body.name.strip(),
        tag=body.tag.strip(),
        default_outfit=body.default_outfit or "C001",
        outfits=[{"id": body.default_outfit or "C001", "label": f"{body.default_outfit or 'C001'} 默认穿搭"}],
        default_location=body.default_location or "P001",
        preview_url=preview_url,
        image_asset_id=img_a.id if img_a else None,
        voice_asset_id=voice_a.id if voice_a else None,
        voice_asset_path=voice_path,
        profile_markdown=body.profile_markdown.strip() or f"# 主播档案：{body.name.strip()}\n风格定位：{body.tag.strip()}",
        is_builtin=False,
    )
    db.add(h)
    db.commit()
    db.refresh(h)
    return _host_dto(db, h, user_map={user.id: user.name})


@router.patch("/hosts/{host_id}")
def update_host(
    host_id: str,
    body: HostIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    h = db.get(HostProfile, host_id)
    if not h:
        raise HTTPException(status_code=404, detail="主播不存在")
    if not can_access_org(user, role, h.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权修改内置或他方主播档案")
    h.name = body.name.strip()
    h.tag = body.tag.strip()
    h.default_outfit = body.default_outfit or h.default_outfit
    h.default_location = body.default_location or h.default_location
    if body.image_asset_id:
        img_a = _resolve_tenant_asset(db, body.image_asset_id, user, role, allow_shared=True)
        if img_a:
            h.image_asset_id = img_a.id
            h.preview_url = f"/api/v1/assets/{img_a.id}/content"
    if body.voice_asset_id:
        va = _resolve_tenant_asset(db, body.voice_asset_id, user, role, allow_shared=True)
        if va:
            h.voice_asset_id = va.id
            h.voice_asset_path = va.file_path
    if body.profile_markdown.strip():
        h.profile_markdown = body.profile_markdown.strip()
    db.commit()
    db.refresh(h)
    return _host_dto(db, h)


@router.delete("/hosts/{host_id}")
def delete_host(
    host_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    h = db.get(HostProfile, host_id)
    if not h:
        raise HTTPException(status_code=404, detail="主播不存在")
    if h.is_builtin:
        raise HTTPException(status_code=400, detail="内置默认主播档案不可删除")
    if not can_access_org(user, role, h.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除该主播档案")
    db.delete(h)
    db.commit()
    return {"ok": True, "id": host_id}


@router.get("/locations")
def list_locations(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    stmt = (
        select(LocationProfile)
        .where(or_(LocationProfile.org_id == user.org_id, LocationProfile.org_id.is_(None)))
        .order_by(LocationProfile.is_builtin.desc(), LocationProfile.created_at.asc())
    )
    rows = db.scalars(stmt).all()
    umap = _user_name_map(db, {l.created_by for l in rows})
    return {"items": [_location_dto(db, l, is_platform=is_plat, user_map=umap) for l in rows]}


@router.post("/locations")
def create_location(
    body: LocationIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    lid = new_id("P")
    img_a = _resolve_tenant_asset(db, body.image_asset_id, user, role, allow_shared=True)
    preview_url = f"/api/v1/assets/{img_a.id}/content" if img_a else _validate_safe_preview_url(body.preview_url)
    # Security: NEVER accept arbitrary server file paths from client body.image_path
    img_path = img_a.file_path if img_a else ""

    loc = LocationProfile(
        id=lid,
        org_id=user.org_id,
        created_by=user.id,
        name=body.name.strip(),
        tag=body.tag.strip(),
        description=body.description.strip(),
        preview_url=preview_url,
        image_asset_id=img_a.id if img_a else None,
        image_path=img_path,
        profile_markdown=body.profile_markdown.strip() or f"# 拍摄场地：{body.name.strip()}\n{body.description.strip()}",
        is_builtin=False,
    )
    db.add(loc)
    db.commit()
    db.refresh(loc)
    return _location_dto(db, loc, user_map={user.id: user.name})


@router.patch("/locations/{loc_id}")
def update_location(
    loc_id: str,
    body: LocationIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    loc = db.get(LocationProfile, loc_id)
    if not loc:
        raise HTTPException(status_code=404, detail="场地不存在")
    if not can_access_org(user, role, loc.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权修改内置或他方场地档案")
    loc.name = body.name.strip()
    loc.tag = body.tag.strip()
    loc.description = body.description.strip()
    if body.image_asset_id:
        img_a = _resolve_tenant_asset(db, body.image_asset_id, user, role, allow_shared=True)
        if img_a:
            loc.image_asset_id = img_a.id
            loc.preview_url = f"/api/v1/assets/{img_a.id}/content"
            loc.image_path = img_a.file_path
    if body.profile_markdown.strip():
        loc.profile_markdown = body.profile_markdown.strip()
    db.commit()
    db.refresh(loc)
    return _location_dto(db, loc)


@router.delete("/locations/{loc_id}")
def delete_location(
    loc_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    loc = db.get(LocationProfile, loc_id)
    if not loc:
        raise HTTPException(status_code=404, detail="场地不存在")
    if loc.is_builtin:
        raise HTTPException(status_code=400, detail="内置默认场地档案不可删除")
    if not can_access_org(user, role, loc.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除该场地档案")
    db.delete(loc)
    db.commit()
    return {"ok": True, "id": loc_id}


@router.get("/plots")
def list_plots(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    stmt = (
        select(PlotTemplate)
        .where(or_(PlotTemplate.org_id == user.org_id, PlotTemplate.org_id.is_(None)))
        .order_by(PlotTemplate.created_at.asc())
    )
    rows = db.scalars(stmt).all()
    umap = _user_name_map(db, {p.created_by for p in rows})
    return {
        "items": [
            {
                "id": p.id,
                "org_id": p.org_id,
                "created_by": p.created_by,
                "creator_name": umap.get(p.created_by or "", "") if p.created_by else ("平台内置" if p.org_id is None else ""),
                "title": p.title,
                "subtitle": p.subtitle,
                "rhythm": p.rhythm,
                "category": p.category,
            }
            for p in rows
        ]
    }


@router.post("/plots")
def create_plot(
    body: PlotIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    p = PlotTemplate(
        org_id=user.org_id,
        created_by=user.id,
        title=body.title.strip(),
        subtitle=body.subtitle.strip(),
        rhythm=body.rhythm.strip(),
        category=body.category,
    )
    db.add(p)
    db.commit()
    return {"id": p.id, "title": p.title, "subtitle": p.subtitle, "rhythm": p.rhythm, "created_by": user.id, "creator_name": user.name}


@router.delete("/plots/{plot_id}")
def delete_plot(
    plot_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    p = db.get(PlotTemplate, plot_id)
    if not p:
        raise HTTPException(status_code=404, detail="剧情模板不存在")
    if not can_access_org(user, role, p.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除平台内置或他方剧情模板")
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.get("/compliance")
def list_compliance(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    stmt = (
        select(ComplianceTerm)
        .where(or_(ComplianceTerm.org_id == user.org_id, ComplianceTerm.org_id.is_(None)))
        .order_by(ComplianceTerm.id.desc())
    )
    rows = db.scalars(stmt).all()
    umap = _user_name_map(db, {c.created_by for c in rows})
    return {
        "items": [
            {
                "id": c.id,
                "org_id": c.org_id,
                "created_by": c.created_by,
                "creator_name": umap.get(c.created_by or "", "") if c.created_by else ("平台内置" if c.org_id is None else ""),
                "blocked_term": c.blocked_term,
                "safe_alternative": c.safe_alternative,
                "platform": c.platform,
            }
            for c in rows
        ]
    }


@router.post("/compliance")
def add_compliance(
    body: ComplianceIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    term = body.blocked_term.strip()
    if not term:
        raise HTTPException(status_code=400, detail="违禁词不能为空")
    existing = db.scalars(select(ComplianceTerm).where(ComplianceTerm.blocked_term == term)).first()
    if existing:
        if existing.org_id in {user.org_id, None}:
            return {"id": existing.id, "blocked_term": existing.blocked_term, "safe_alternative": existing.safe_alternative}
        raise HTTPException(status_code=409, detail="该违禁词条已存在")
    c = ComplianceTerm(
        org_id=user.org_id,
        created_by=user.id,
        blocked_term=term,
        safe_alternative=body.safe_alternative.strip(),
        platform=body.platform,
    )
    db.add(c)
    db.commit()
    return {"id": c.id, "blocked_term": c.blocked_term, "safe_alternative": c.safe_alternative}


@router.delete("/compliance/{term_id}")
def delete_compliance(
    term_id: int,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    c = db.get(ComplianceTerm, term_id)
    if not c:
        raise HTTPException(status_code=404, detail="词条不存在")
    if not can_access_org(user, role, c.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权删除平台公共或他方合规词条")
    db.delete(c)
    db.commit()
    return {"ok": True}
