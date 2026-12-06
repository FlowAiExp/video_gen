"""Workspace APIs: live Admin config hydration, uploads, media serving, and Enterprise Asset Library CRUD."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.storage import (
    ALLOWED_AUDIO_MIMES,
    ALLOWED_IMAGE_MIMES,
    ALLOWED_VIDEO_MIMES,
    LocalMediaStore,
    sniff_mime,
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
from app.pipelines.sofa_replicate import SOFA_MARKET_PLAYBOOK, SOFA_VIRAL_BLUEPRINTS

router = APIRouter(tags=["workspace"])


def _get_cfg(db: Session, key: str, default: Any) -> Any:
    row = db.get(PlatformConfig, key)
    return row.value if row else default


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
        "sofa_markets": [
            {
                "code": code,
                "name": v["name"],
                "units": v.get("units", "cm"),
                "default_language": v.get("default_language", "英文"),
                "living_room_aesthetic": v.get("living_room_aesthetic", ""),
                "pain_points": v["key_pain_points"],
                "tone": v.get("tone", ""),
                "cta_style": v.get("cta_style", ""),
                "avoid": v.get("avoid", ""),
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
# Media Uploads & Content Serving
# ==============================================================================
@router.post("/uploads")
async def upload_media(file: UploadFile = File(...), db: Session = Depends(get_db)):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件不能为空")
    max_bytes = get_settings().MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail=f"单文件不能超过 {get_settings().MAX_UPLOAD_MB}MB")

    mime = sniff_mime(data, file.filename or "", file.content_type)
    if mime in ALLOWED_IMAGE_MIMES:
        kind, ext = "image", ALLOWED_IMAGE_MIMES[mime]
    elif mime in ALLOWED_VIDEO_MIMES:
        kind, ext = "video", ALLOWED_VIDEO_MIMES[mime]
    elif mime in ALLOWED_AUDIO_MIMES:
        kind, ext = "audio", ALLOWED_AUDIO_MIMES[mime]
    else:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{mime}")

    aid = new_id("asset")
    store = LocalMediaStore()
    dest = store.put_bytes(f"uploads/{aid}{ext}", data)
    sha = hashlib.sha256(data).hexdigest()

    asset = Asset(
        id=aid,
        kind=kind,
        filename=(file.filename or f"{aid}{ext}")[:200],
        content_type=mime,
        size_bytes=len(data),
        sha256=sha,
        file_path=str(dest),
    )
    db.add(asset)
    db.commit()
    return {
        "asset_id": asset.id,
        "kind": asset.kind,
        "name": asset.filename,
        "content_type": asset.content_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256,
        "url": f"/api/v1/assets/{asset.id}/content",
    }


@router.get("/assets/{asset_id}/content")
def get_asset_content(asset_id: str, db: Session = Depends(get_db)):
    asset = db.get(Asset, asset_id)
    if not asset or not Path(asset.file_path).is_file():
        raise HTTPException(status_code=404, detail="素材不存在")
    return FileResponse(asset.file_path, media_type=asset.content_type)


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
    extra_specs: dict[str, Any] = Field(default_factory=dict)


def _product_dto(db: Session, p: Product) -> dict[str, Any]:
    imgs = []
    for aid in p.image_asset_ids or []:
        a = db.get(Asset, aid)
        if a:
            imgs.append({"asset_id": a.id, "name": a.filename, "url": f"/api/v1/assets/{a.id}/content"})
    return {
        "id": p.id,
        "name": p.name,
        "category": p.category,
        "market": p.market,
        "price_display": p.price_display,
        "detail": p.detail,
        "selling_points": list(p.selling_points or []),
        "image_asset_ids": list(p.image_asset_ids or []),
        "images": imgs,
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
        selling_points=body.selling_points or [s.strip() for s in body.detail.split("；") if s.strip()][:5],
        image_asset_ids=body.image_asset_ids,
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
    p.selling_points = body.selling_points
    p.image_asset_ids = body.image_asset_ids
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
    name: str
    tag: str = ""
    default_outfit: str = "C002"
    default_location: str = "P001"
    preview_url: str = ""
    voice_asset_path: str = ""
    profile_markdown: str = ""


class LocationIn(BaseModel):
    id: str | None = None
    name: str
    tag: str = ""
    description: str = ""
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


@router.get("/hosts")
def list_hosts(db: Session = Depends(get_db)):
    rows = db.scalars(select(HostProfile).order_by(HostProfile.is_builtin.desc(), HostProfile.created_at.asc())).all()
    return {
        "items": [
            {
                "id": h.id, "name": h.name, "tag": h.tag, "default_outfit": h.default_outfit,
                "outfits": h.outfits or [], "default_location": h.default_location,
                "preview_url": h.preview_url, "is_builtin": h.is_builtin,
            }
            for h in rows
        ]
    }


@router.post("/hosts")
def create_host(body: HostIn, db: Session = Depends(get_db)):
    hid = (body.id or new_id("H")).strip()
    h = HostProfile(
        id=hid, name=body.name.strip(), tag=body.tag, default_outfit=body.default_outfit,
        outfits=[{"id": body.default_outfit, "label": f"{body.default_outfit} 默认穿搭"}],
        default_location=body.default_location, preview_url=body.preview_url,
        voice_asset_path=body.voice_asset_path, profile_markdown=body.profile_markdown, is_builtin=False,
    )
    db.add(h)
    db.commit()
    return {"id": h.id, "name": h.name, "tag": h.tag, "preview_url": h.preview_url}


@router.get("/locations")
def list_locations(db: Session = Depends(get_db)):
    rows = db.scalars(select(LocationProfile).order_by(LocationProfile.is_builtin.desc(), LocationProfile.created_at.asc())).all()
    return {
        "items": [
            {
                "id": l.id, "name": l.name, "tag": l.tag, "description": l.description,
                "preview_url": l.preview_url, "is_builtin": l.is_builtin,
            }
            for l in rows
        ]
    }


@router.post("/locations")
def create_location(body: LocationIn, db: Session = Depends(get_db)):
    lid = (body.id or new_id("P")).strip()
    loc = LocationProfile(
        id=lid, name=body.name.strip(), tag=body.tag, description=body.description,
        preview_url=body.preview_url, image_path=body.image_path or body.preview_url,
        profile_markdown=body.profile_markdown, is_builtin=False,
    )
    db.add(loc)
    db.commit()
    return {"id": loc.id, "name": loc.name, "tag": loc.tag, "description": loc.description, "preview_url": loc.preview_url}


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
