"""Workspace APIs: live Admin config hydration, Cloud-backed Uploads & URL Import, Media Serving, and Enterprise Asset Library CRUD."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.storage import (
    LocalMediaStore,
    classify_media_mime,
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
    ComplianceTerm,
    HostProfile,
    LocationProfile,
    ModelTool,
    PipelineBinding,
    PlatformConfig,
    PlotTemplate,
    Product,
    YYModelCatalog,
    new_id,
)
from app.pipelines.sofa_replicate import SOFA_MARKET_PLAYBOOK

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


def _asset_dto(a: Asset, deduplicated: bool = False) -> dict[str, Any]:
    return {
        "id": a.id,
        "asset_id": a.id,
        "kind": a.kind,
        "title": a.title or a.filename,
        "name": a.title or a.filename,
        "filename": a.filename,
        "category": a.category or "general",
        "tags": list(a.tags or []),
        "content_type": a.content_type,
        "size_bytes": a.size_bytes,
        "sha256": a.sha256,
        "source_type": a.source_type or "upload",
        "source_url": a.source_url or "",
        "storage_backend": a.storage_backend or "local",
        "storage_bucket": a.storage_bucket or "",
        "tos_key": a.tos_key or "",
        "storage_url": a.storage_url or "",
        "sync_status": a.sync_status or ("synced" if a.tos_key else "local_only"),
        "width": a.width or 0,
        "height": a.height or 0,
        "duration_ms": a.duration_ms or 0,
        "poster_asset_id": a.poster_asset_id,
        "poster_url": f"/api/v1/assets/{a.poster_asset_id}/content" if a.poster_asset_id else "",
        "url": f"/api/v1/assets/{a.id}/content",
        "deduplicated": deduplicated,
        "meta": dict(a.meta or {}),
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _persist_media_asset(
    db: Session,
    *,
    data: bytes,
    filename: str,
    kind: str,
    mime: str,
    ext: str,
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
    sha = hashlib.sha256(data).hexdigest()
    clean_title = (title or "").strip()[:180]
    clean_cat = (category or "general").strip()[:48] or "general"
    clean_tags = _parse_tags(tags or [])

    # Instant content-addressed deduplication for user-managed assets
    existing = db.scalars(
        select(Asset)
        .where(Asset.sha256 == sha, Asset.kind == kind)
        .order_by(Asset.created_at.asc())
        .limit(1)
    ).first()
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
    meta_dict = dict(extra_meta or {})
    if cloud.get("sync_error"):
        meta_dict["last_sync_error"] = cloud["sync_error"]

    asset = Asset(
        id=aid,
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


@router.get("/config/live")
def get_live_workbench_config(db: Session = Depends(get_db)):
    """Workbench fetches live configuration dynamically published from Admin Console."""
    yy_avail = db.scalars(
        select(YYModelCatalog).where(YYModelCatalog.status == "available").order_by(YYModelCatalog.price_yuan.asc())
    ).all()
    tools = db.scalars(select(ModelTool).where(ModelTool.enabled.is_(True)).order_by(ModelTool.sort_order.asc())).all()
    bindings = db.scalars(select(PipelineBinding).order_by(PipelineBinding.pipeline_type, PipelineBinding.step_order)).all()
    return {
        "modules": _get_cfg(db, "modules", []),
        "specs": _get_cfg(db, "specs", {}),
        "engines": _get_cfg(db, "engines", []),
        "limits": _get_cfg(db, "limits", {}),
        "feedback_tags": _get_cfg(db, "feedback_tags", []),
        "storage_summary": get_public_storage_summary(db),
        "sofa_markets": [
            {
                "code": code,
                "name": v["name"],
                "units": v.get("units", "cm"),
                "living_room_aesthetic": v.get("living_room_aesthetic", ""),
                "pain_points": v.get("key_pain_points", []),
                "cta_style": v.get("cta_style", ""),
                "avoid": v.get("avoid", ""),
            }
            for code, v in SOFA_MARKET_PLAYBOOK.items()
        ],
        "available_video_models": [
            {
                "id": m.variant_id,
                "family": m.family,
                "label": m.label,
                "resolution": m.resolution,
                "price_yuan": float(m.price_yuan),
                "max_prompt_chars": m.max_prompt_chars,
            }
            for m in yy_avail
        ],
        "active_tools_count": len(tools),
        "pipeline_bindings_summary": [
            {"pipeline_type": b.pipeline_type, "step_key": b.step_key, "step_label": b.step_label, "primary_tool": b.primary_tool_code, "queue": b.queue_name}
            for b in bindings
        ],
    }


# ==============================================================================
# Media Uploads, Remote URL Import, Cloud Sync & Content Serving (Read-Through)
# ==============================================================================
@router.post("/uploads")
async def upload_media(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    category: str = Form(default="general"),
    tags: str = Form(default=""),
    db: Session = Depends(get_db),
):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件不能为空")
    max_bytes = get_settings().MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail=f"单文件不能超过 {get_settings().MAX_UPLOAD_MB}MB")

    mime = sniff_mime(data, file.filename or "", file.content_type)
    classified = classify_media_mime(mime)
    if not classified:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{mime}")
    kind, ext = classified
    fname = (file.filename or f"upload{ext}")[:200]

    asset, dedup = _persist_media_asset(
        db,
        data=data,
        filename=fname,
        kind=kind,
        mime=mime,
        ext=ext,
        source_type="upload",
        title=title,
        category=category,
        tags=_parse_tags(tags),
    )
    return _asset_dto(asset, deduplicated=dedup)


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
def import_asset_from_url(body: AssetImportUrlIn, db: Session = Depends(get_db)):
    """Ingest one or multiple remote image/video/audio URLs safely into Cloud Storage + PostgreSQL."""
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
            item_title = body.title.strip()
            if item_title and len(url_list) > 1:
                item_title = f"{item_title} #{idx + 1}"
            asset, dedup = _persist_media_asset(
                db,
                data=fetched["data"],
                filename=fetched["filename"],
                kind=fetched["kind"],
                mime=fetched["mime"],
                ext=fetched["ext"],
                source_type="url",
                source_url=u,
                title=item_title,
                category=body.category,
                tags=body.tags,
                extra_meta={"resolved_url": fetched["final_url"]},
            )
            imported.append(_asset_dto(asset, deduplicated=dedup))
        except Exception as exc:
            errors.append({"url": u, "error": str(exc)})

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
    limit: int = 200,
    db: Session = Depends(get_db),
):
    stmt = select(Asset).order_by(Asset.created_at.desc())
    if not include_posters:
        stmt = stmt.where(Asset.category != "poster")
    if kind and kind != "all":
        stmt = stmt.where(Asset.kind == kind)
    if category and category != "all":
        stmt = stmt.where(Asset.category == category)
    rows = db.scalars(stmt.limit(min(limit, 500))).all()

    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            a for a in rows
            if needle in f"{a.title} {a.filename} {a.category} {a.source_url or ''} {' '.join(a.tags or [])}".lower()
        ]

    all_non_poster = db.scalars(select(Asset).where(Asset.category != "poster")).all()
    counts = {
        "total": len(all_non_poster),
        "image": sum(1 for a in all_non_poster if a.kind == "image"),
        "video": sum(1 for a in all_non_poster if a.kind == "video"),
        "audio": sum(1 for a in all_non_poster if a.kind == "audio"),
        "synced_cloud": sum(1 for a in all_non_poster if a.sync_status == "synced" and a.tos_key),
    }
    return {
        "items": [_asset_dto(a) for a in rows],
        "counts": counts,
        "storage_summary": get_public_storage_summary(db),
    }


@router.patch("/assets/{asset_id}")
def patch_asset(asset_id: str, body: AssetPatchIn, db: Session = Depends(get_db)):
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    if body.title is not None:
        a.title = body.title.strip()[:180]
    if body.category is not None:
        a.category = body.category.strip()[:48] or "general"
    if body.tags is not None:
        a.tags = _parse_tags(body.tags)
    db.commit()
    db.refresh(a)
    return _asset_dto(a)


@router.post("/assets/{asset_id}/sync-cloud")
def sync_single_asset_to_cloud(asset_id: str, db: Session = Depends(get_db)):
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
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
    return _asset_dto(a)


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: str, db: Session = Depends(get_db)):
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    file_path = a.file_path
    poster_id = a.poster_asset_id
    db.delete(a)
    db.commit()
    # Clean up unreferenced local hot cache file safely
    still_used = db.scalar(select(func.count(Asset.id)).where(Asset.file_path == file_path)) or 0
    if still_used == 0 and file_path and Path(file_path).is_file():
        try:
            Path(file_path).unlink(missing_ok=True)
        except Exception:
            pass
    if poster_id:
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
def get_asset_content(asset_id: str, db: Session = Depends(get_db)):
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="素材不存在")
    p = Path(asset.file_path)
    # Self-healing read-through cache: if local disk file is missing, restore from Cloud Object Storage!
    if not p.is_file() and asset.tos_key and asset.storage_backend != "local":
        restored = download_from_cloud_storage(db, asset.storage_backend, asset.tos_key)
        if restored:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(restored)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="素材文件不存在且云端回源失败")
    headers = {"Cache-Control": "public, max-age=31536000, immutable"}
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


def _product_dto(db: Session, p: Product) -> dict[str, Any]:
    imgs = []
    for aid in p.image_asset_ids or []:
        a = db.get(Asset, aid)
        if a:
            imgs.append(_asset_dto(a))
    vids = []
    for vid in p.video_asset_ids or []:
        a = db.get(Asset, vid)
        if a:
            vids.append(_asset_dto(a))
    return {
        "id": p.id,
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
def list_products(db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).order_by(Product.updated_at.desc())).all()
    return {"items": [_product_dto(db, p) for p in rows]}


@router.post("/products")
def create_product(body: ProductIn, db: Session = Depends(get_db)):
    p = Product(
        name=body.name.strip(),
        category=body.category,
        market=body.market,
        price_display=body.price_display,
        detail=body.detail.strip(),
        selling_points=body.selling_points or [s.strip() for s in body.detail.replace("\n", "；").split("；") if s.strip()][:5],
        image_asset_ids=list(dict.fromkeys(body.image_asset_ids)),
        video_asset_ids=list(dict.fromkeys(body.video_asset_ids)),
        extra_specs=body.extra_specs,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _product_dto(db, p)


@router.patch("/products/{product_id}")
def update_product(product_id: str, body: ProductIn, db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(status_code=404, detail="商品不存在")
    p.name = body.name.strip()
    p.category = body.category
    p.market = body.market
    p.price_display = body.price_display
    p.detail = body.detail.strip()
    p.selling_points = body.selling_points or [s.strip() for s in body.detail.replace("\n", "；").split("；") if s.strip()][:5]
    p.image_asset_ids = list(dict.fromkeys(body.image_asset_ids))
    p.video_asset_ids = list(dict.fromkeys(body.video_asset_ids))
    p.extra_specs = body.extra_specs
    db.commit()
    db.refresh(p)
    return _product_dto(db, p)


@router.delete("/products/{product_id}")
def delete_product(product_id: str, db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(status_code=404, detail="商品不存在")
    db.delete(p)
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


def _host_dto(db: Session, h: HostProfile) -> dict[str, Any]:
    img_a = db.get(Asset, h.image_asset_id) if h.image_asset_id else None
    voice_a = db.get(Asset, h.voice_asset_id) if h.voice_asset_id else None
    return {
        "id": h.id,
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
        "storage_backend": img_a.storage_backend if img_a else ("tos" if h.is_builtin else "local"),
        "profile_markdown": h.profile_markdown,
        "is_builtin": h.is_builtin,
    }


def _location_dto(db: Session, l: LocationProfile) -> dict[str, Any]:
    img_a = db.get(Asset, l.image_asset_id) if l.image_asset_id else None
    return {
        "id": l.id,
        "name": l.name,
        "tag": l.tag,
        "description": l.description,
        "image_asset_id": l.image_asset_id,
        "preview_url": f"/api/v1/assets/{img_a.id}/content" if img_a else l.preview_url,
        "sync_status": img_a.sync_status if img_a else ("synced" if l.is_builtin else "local_only"),
        "storage_backend": img_a.storage_backend if img_a else ("tos" if l.is_builtin else "local"),
        "profile_markdown": l.profile_markdown,
        "is_builtin": l.is_builtin,
    }


@router.get("/hosts")
def list_hosts(db: Session = Depends(get_db)):
    rows = db.scalars(select(HostProfile).order_by(HostProfile.is_builtin.desc(), HostProfile.created_at.asc())).all()
    return {"items": [_host_dto(db, h) for h in rows]}


@router.post("/hosts")
def create_host(body: HostIn, db: Session = Depends(get_db)):
    hid = (body.id or new_id("H")).strip()
    img_a = db.get(Asset, body.image_asset_id) if body.image_asset_id else None
    voice_a = db.get(Asset, body.voice_asset_id) if body.voice_asset_id else None
    preview_url = f"/api/v1/assets/{img_a.id}/content" if img_a else body.preview_url
    voice_path = voice_a.file_path if voice_a else body.voice_asset_path

    h = HostProfile(
        id=hid,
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
    return _host_dto(db, h)


@router.patch("/hosts/{host_id}")
def update_host(host_id: str, body: HostIn, db: Session = Depends(get_db)):
    h = db.get(HostProfile, host_id)
    if not h:
        raise HTTPException(status_code=404, detail="主播不存在")
    h.name = body.name.strip()
    h.tag = body.tag.strip()
    h.default_outfit = body.default_outfit or h.default_outfit
    h.default_location = body.default_location or h.default_location
    if body.image_asset_id:
        img_a = db.get(Asset, body.image_asset_id)
        if img_a:
            h.image_asset_id = img_a.id
            h.preview_url = f"/api/v1/assets/{img_a.id}/content"
    if body.voice_asset_id:
        va = db.get(Asset, body.voice_asset_id)
        if va:
            h.voice_asset_id = va.id
            h.voice_asset_path = va.file_path
    if body.profile_markdown.strip():
        h.profile_markdown = body.profile_markdown.strip()
    db.commit()
    db.refresh(h)
    return _host_dto(db, h)


@router.delete("/hosts/{host_id}")
def delete_host(host_id: str, db: Session = Depends(get_db)):
    h = db.get(HostProfile, host_id)
    if not h:
        raise HTTPException(status_code=404, detail="主播不存在")
    if h.is_builtin:
        raise HTTPException(status_code=400, detail="内置默认主播档案不可删除")
    db.delete(h)
    db.commit()
    return {"ok": True, "id": host_id}


@router.get("/locations")
def list_locations(db: Session = Depends(get_db)):
    rows = db.scalars(select(LocationProfile).order_by(LocationProfile.is_builtin.desc(), LocationProfile.created_at.asc())).all()
    return {"items": [_location_dto(db, l) for l in rows]}


@router.post("/locations")
def create_location(body: LocationIn, db: Session = Depends(get_db)):
    lid = (body.id or new_id("P")).strip()
    img_a = db.get(Asset, body.image_asset_id) if body.image_asset_id else None
    preview_url = f"/api/v1/assets/{img_a.id}/content" if img_a else body.preview_url
    img_path = img_a.file_path if img_a else (body.image_path or body.preview_url)

    loc = LocationProfile(
        id=lid,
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
    return _location_dto(db, loc)


@router.patch("/locations/{loc_id}")
def update_location(loc_id: str, body: LocationIn, db: Session = Depends(get_db)):
    loc = db.get(LocationProfile, loc_id)
    if not loc:
        raise HTTPException(status_code=404, detail="场地不存在")
    loc.name = body.name.strip()
    loc.tag = body.tag.strip()
    loc.description = body.description.strip()
    if body.image_asset_id:
        img_a = db.get(Asset, body.image_asset_id)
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
def delete_location(loc_id: str, db: Session = Depends(get_db)):
    loc = db.get(LocationProfile, loc_id)
    if not loc:
        raise HTTPException(status_code=404, detail="场地不存在")
    if loc.is_builtin:
        raise HTTPException(status_code=400, detail="内置默认场地档案不可删除")
    db.delete(loc)
    db.commit()
    return {"ok": True, "id": loc_id}


@router.get("/plots")
def list_plots(db: Session = Depends(get_db)):
    rows = db.scalars(select(PlotTemplate).order_by(PlotTemplate.created_at.asc())).all()
    return {"items": [{"id": p.id, "title": p.title, "subtitle": p.subtitle, "rhythm": p.rhythm, "category": p.category} for p in rows]}


@router.post("/plots")
def create_plot(body: PlotIn, db: Session = Depends(get_db)):
    p = PlotTemplate(title=body.title.strip(), subtitle=body.subtitle.strip(), rhythm=body.rhythm.strip(), category=body.category)
    db.add(p)
    db.commit()
    return {"id": p.id, "title": p.title, "subtitle": p.subtitle, "rhythm": p.rhythm}


@router.delete("/plots/{plot_id}")
def delete_plot(plot_id: str, db: Session = Depends(get_db)):
    p = db.get(PlotTemplate, plot_id)
    if not p:
        raise HTTPException(status_code=404, detail="剧情模板不存在")
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.get("/compliance")
def list_compliance(db: Session = Depends(get_db)):
    rows = db.scalars(select(ComplianceTerm).order_by(ComplianceTerm.id.desc())).all()
    return {
        "items": [
            {"id": c.id, "blocked_term": c.blocked_term, "safe_alternative": c.safe_alternative, "platform": c.platform}
            for c in rows
        ]
    }


@router.post("/compliance")
def add_compliance(body: ComplianceIn, db: Session = Depends(get_db)):
    term = body.blocked_term.strip()
    if not term:
        raise HTTPException(status_code=400, detail="违禁词不能为空")
    existing = db.scalars(select(ComplianceTerm).where(ComplianceTerm.blocked_term == term)).first()
    if existing:
        return {"id": existing.id, "blocked_term": existing.blocked_term, "safe_alternative": existing.safe_alternative}
    c = ComplianceTerm(blocked_term=term, safe_alternative=body.safe_alternative.strip(), platform=body.platform)
    db.add(c)
    db.commit()
    return {"id": c.id, "blocked_term": c.blocked_term, "safe_alternative": c.safe_alternative}


@router.delete("/compliance/{term_id}")
def delete_compliance(term_id: int, db: Session = Depends(get_db)):
    c = db.get(ComplianceTerm, term_id)
    if not c:
        raise HTTPException(status_code=404, detail="词条不存在")
    db.delete(c)
    db.commit()
    return {"ok": True}
