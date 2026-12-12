"""Enterprise Admin Console APIs: Overview, Modules/Specs, 4.1 Model/Tools, 4.2 Pipeline Bindings, YY Plaza Sync, RBAC & Audit."""
from __future__ import annotations

import csv
import io
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth import (
    is_platform_admin,
    require_org_or_platform_admin,
    require_platform_admin,
)
from app.core.database import get_db
from app.core.security import (
    encrypt_secret,
    hash_password,
    mask_secret,
    sanitize_text,
    validate_email,
    validate_password_strength,
)
from app.core.storage import (
    get_public_storage_summary,
    load_object_storage_config,
    sync_bytes_to_cloud_storage,
    test_cloud_storage_connection,
)
from app.models.entities import (
    Asset,
    AuditLog,
    ModelTool,
    Organization,
    PipelineBinding,
    PlatformConfig,
    Product,
    Role,
    Task,
    TaskStep,
    User,
    VideoRecord,
    YYModelCatalog,
    new_id,
)
from app.core.config import get_settings
from app.providers.llm_client import test_llm_connection
from app.providers.registry import get_tool
from app.providers.haomao_client import HaomaoVideoClient, model_capabilities
from app.providers.yy_client import YingyueVideoClient, sync_yy_plaza_to_db

router = APIRouter(prefix="/admin", tags=["admin"])


ENTERPRISE_ASSIGNABLE_ROLES = {"ops_lead", "creator", "buyer", "viewer"}


def _log(
    db: Session,
    actor: str,
    module: str,
    detail: str,
    meta: dict[str, Any] | None = None,
    org_id: str | None = None,
) -> None:
    db.add(AuditLog(org_id=org_id, actor=actor, module=module, detail=detail, meta=meta or {}, ok=True))


def _tool_dto(t: ModelTool) -> dict[str, Any]:
    return {
        "id": t.id,
        "code": t.code,
        "name": t.name,
        "category": t.category,
        "provider": t.provider,
        "model_name": t.model_name,
        "is_local": t.is_local,
        "base_url": t.base_url,
        "api_key_masked": mask_secret(t.api_key_encrypted),
        "has_api_key": bool(t.api_key_encrypted),
        "billing_mode": t.billing_mode,
        "unit_price_yuan": float(t.unit_price_yuan) if t.unit_price_yuan is not None else None,
        "input_token_price_per_1k": float(t.input_token_price_per_1k) if t.input_token_price_per_1k is not None else None,
        "output_token_price_per_1k": float(t.output_token_price_per_1k) if t.output_token_price_per_1k is not None else None,
        "price_note": t.price_note,
        "capabilities": t.capabilities or {},
        "extra_config": t.extra_config or {},
        "enabled": t.enabled,
        "is_default": t.is_default,
        "sort_order": t.sort_order,
    }


def _binding_dto(b: PipelineBinding) -> dict[str, Any]:
    return {
        "id": b.id,
        "pipeline_type": b.pipeline_type,
        "step_key": b.step_key,
        "step_label": b.step_label,
        "step_order": b.step_order,
        "queue_name": b.queue_name,
        "primary_tool_code": b.primary_tool_code,
        "fallback_tool_codes": list(b.fallback_tool_codes or []),
        "aux_tool_codes": list(b.aux_tool_codes or []),
        "params": dict(b.params or {}),
        "enabled": b.enabled,
    }


# ==============================================================================
# Overview & Platform Dynamic Config
# ==============================================================================
@router.get("/overview")
def admin_overview(
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    org = db.get(Organization, actor.org_id) if actor.org_id else None

    if is_super:
        users = db.scalars(select(User)).all()
        tasks = db.scalars(select(Task)).all()
        videos_count = db.scalar(select(func.count(VideoRecord.id))) or 0
        assets_count = db.scalar(select(func.count(Asset.id)).where(Asset.category != "poster")) or 0
        products_count = db.scalar(select(func.count(Product.id))) or 0
        total_storage_bytes = db.scalar(select(func.coalesce(func.sum(Asset.size_bytes), 0)).where(Asset.category != "poster")) or 0
        recent_audits = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(8)).all()
        orgs = db.scalars(select(Organization)).all()
        tools = db.scalars(select(ModelTool)).all()
        enabled_tools = sum(1 for t in tools if t.enabled)
        bindings = db.scalars(select(PipelineBinding)).all()
        cfg_mods = db.get(PlatformConfig, "modules")
        live_mods = sum(1 for m in (cfg_mods.value if cfg_mods else []) if m.get("status") == "live")

        queue_stats = {}
        for q in ("llm_queue", "image_queue", "video_queue", "render_queue"):
            active_q = db.scalar(select(func.count(TaskStep.id)).where(TaskStep.queue_name == q, TaskStep.status == "running")) or 0
            pending_q = db.scalar(select(func.count(TaskStep.id)).where(TaskStep.queue_name == q, TaskStep.status == "pending")) or 0
            queue_stats[q] = {"running": active_q, "pending": pending_q}
        total_cost_yuan = round(float(sum(Decimal(str(t.total_cost_yuan or 0)) for t in tasks)), 4)
    else:
        oid = actor.org_id
        users = db.scalars(select(User).where(User.org_id == oid)).all()
        tasks = db.scalars(select(Task).where(Task.org_id == oid)).all()
        videos_count = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.org_id == oid)) or 0
        assets_count = db.scalar(select(func.count(Asset.id)).where(Asset.org_id == oid, Asset.category != "poster")) or 0
        products_count = db.scalar(select(func.count(Product.id)).where(Product.org_id == oid)) or 0
        total_storage_bytes = db.scalar(select(func.coalesce(func.sum(Asset.size_bytes), 0)).where(Asset.org_id == oid, Asset.category != "poster")) or 0
        recent_audits = db.scalars(select(AuditLog).where(AuditLog.org_id == oid).order_by(AuditLog.created_at.desc()).limit(8)).all()
        orgs = [org] if org else []
        tools = []
        enabled_tools = 0
        bindings = []
        live_mods = 0
        queue_stats = {}
        total_cost_yuan = 0.0

    active_users = sum(1 for u in users if u.status == "active")
    total_tasks = len(tasks)
    done_tasks = sum(1 for t in tasks if t.status == "completed")
    running_tasks = sum(1 for t in tasks if t.status in {"queued", "running"})
    failed_tasks = sum(1 for t in tasks if t.status == "failed")

    pipeline_counts: dict[str, int] = {}
    for t in tasks:
        pipeline_counts[t.pipeline_type] = pipeline_counts.get(t.pipeline_type, 0) + 1

    return {
        "scope": "platform" if is_super else "enterprise",
        "organization": (
            {
                "id": org.id,
                "name": org.name,
                "org_type": org.org_type,
                "industry": org.industry,
                "monthly_quota_credits": int(org.monthly_quota_credits or 0),
                "used_credits": int(org.used_credits or 0),
                "remaining_credits": max(0, int(org.monthly_quota_credits or 0) - int(org.used_credits or 0)),
                "max_members": int(org.max_members or 20),
                "status": org.status,
            }
            if org
            else None
        ),
        "kpis": {
            "active_users": active_users,
            "total_users": len(users),
            "max_members": int(org.max_members or 20) if org else len(users),
            "total_orgs": len(orgs),
            "enterprise_orgs": sum(1 for o in orgs if o.org_type == "enterprise"),
            "personal_orgs": sum(1 for o in orgs if o.org_type == "personal"),
            "total_tasks": total_tasks,
            "completed_tasks": done_tasks,
            "running_tasks": running_tasks,
            "failed_tasks": failed_tasks,
            "success_rate": round((done_tasks / max(1, done_tasks + failed_tasks)) * 100, 1) if (done_tasks + failed_tasks) else 100.0,
            "total_cost_yuan": total_cost_yuan,
            "videos_count": videos_count,
            "assets_count": int(assets_count),
            "products_count": int(products_count),
            "total_storage_mb": round(int(total_storage_bytes) / (1024 * 1024), 2),
            "design_tasks_count": sum(1 for t in tasks if t.pipeline_type in {"design_product_set", "design_aplus"}),
            "enabled_tools": enabled_tools,
            "total_tools": len(tools),
            "live_modules": live_mods,
            "pipeline_bindings_count": len(bindings),
            "pipeline_counts": pipeline_counts,
        },
        "queue_stats": queue_stats,
        "recent_audits": [
            {"id": a.id, "time": a.created_at.strftime("%Y-%m-%d %H:%M"), "actor": a.actor, "module": a.module, "detail": a.detail, "ok": a.ok}
            for a in recent_audits
        ],
    }


@router.get("/config")
def get_all_admin_configs(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(PlatformConfig)).all()
    return {r.key: r.value for r in rows}


class ConfigPutBody(BaseModel):
    value: Any
    audit_detail: str = ""


@router.put("/config/{key}")
def put_admin_config(
    key: str,
    body: ConfigPutBody,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    row = db.get(PlatformConfig, key)
    if row:
        row.value = body.value
        row.updated_by = user.name
    else:
        db.add(PlatformConfig(key=key, value=body.value, updated_by=user.name))
    _log(db, user.name, "功能配置", body.audit_detail or f"更新平台动态配置：{key}", org_id=user.org_id)
    db.commit()
    return {"ok": True, "key": key, "value": body.value}


# ==============================================================================
# Multi-Tenant Organization Management (Platform Super Admin Only)
# ==============================================================================
class OrgCreateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    org_type: str = "enterprise"  # enterprise | personal
    industry: str = "跨境电商 / 家居品牌"
    monthly_quota_credits: int = 2000
    max_members: int = 30
    admin_name: str = Field(..., min_length=1, max_length=60)
    admin_email: str = Field(..., min_length=5, max_length=160)
    admin_password: str = Field(..., min_length=8, max_length=128)
    contact_phone: str = ""


class OrgPatchIn(BaseModel):
    name: str | None = None
    industry: str | None = None
    monthly_quota_credits: int | None = None
    max_members: int | None = None
    status: str | None = None  # active | suspended


@router.get("/organizations")
def list_organizations(
    org_type: str | None = None,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    stmt = select(Organization).order_by(Organization.created_at.desc())
    if org_type and org_type != "all":
        stmt = stmt.where(Organization.org_type == org_type)
    orgs = db.scalars(stmt).all()

    user_counts = dict(db.execute(select(User.org_id, func.count(User.id)).group_by(User.org_id)).all())
    task_counts = dict(db.execute(select(Task.org_id, func.count(Task.id)).group_by(Task.org_id)).all())
    design_counts = dict(
        db.execute(
            select(Task.org_id, func.count(Task.id))
            .where(Task.pipeline_type.in_(["design_product_set", "design_aplus"]))
            .group_by(Task.org_id)
        ).all()
    )
    vid_counts = dict(db.execute(select(VideoRecord.org_id, func.count(VideoRecord.id)).group_by(VideoRecord.org_id)).all())
    asset_stats = {
        oid: (int(cnt or 0), int(sz or 0))
        for oid, cnt, sz in db.execute(
            select(Asset.org_id, func.count(Asset.id), func.coalesce(func.sum(Asset.size_bytes), 0))
            .where(Asset.category != "poster")
            .group_by(Asset.org_id)
        ).all()
    }
    prod_counts = dict(db.execute(select(Product.org_id, func.count(Product.id)).group_by(Product.org_id)).all())
    owner_ids = [o.owner_user_id for o in orgs if o.owner_user_id]
    owners = {u.id: u for u in db.scalars(select(User).where(User.id.in_(owner_ids))).all()} if owner_ids else {}

    return {
        "items": [
            {
                "id": o.id,
                "name": o.name,
                "slug": o.slug,
                "org_type": o.org_type,
                "industry": o.industry,
                "contact_name": o.contact_name,
                "contact_phone": o.contact_phone,
                "owner_email": owners[o.owner_user_id].email if o.owner_user_id in owners else "",
                "member_count": int(user_counts.get(o.id, 0)),
                "max_members": int(o.max_members or 1),
                "task_count": int(task_counts.get(o.id, 0)),
                "design_task_count": int(design_counts.get(o.id, 0)),
                "video_count": int(vid_counts.get(o.id, 0)),
                "asset_count": asset_stats.get(o.id, (0, 0))[0],
                "storage_mb": round(asset_stats.get(o.id, (0, 0))[1] / (1024 * 1024), 2),
                "product_count": int(prod_counts.get(o.id, 0)),
                "monthly_quota_credits": int(o.monthly_quota_credits or 0),
                "used_credits": int(o.used_credits or 0),
                "status": o.status,
                "created_at": o.created_at.strftime("%Y-%m-%d %H:%M") if o.created_at else "",
            }
            for o in orgs
        ]
    }


@router.post("/organizations")
def create_organization(
    body: OrgCreateIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Super admin directly provisions an enterprise/personal tenant + its initial administrator."""
    actor, _ = ctx
    email = body.admin_email.strip().lower()
    if not validate_email(email):
        raise HTTPException(status_code=400, detail="管理员邮箱格式无效")
    pwd_err = validate_password_strength(body.admin_password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)
    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="该管理员邮箱已存在")

    otype = body.org_type if body.org_type in {"enterprise", "personal"} else "enterprise"
    org_id = new_id("org")
    uid = new_id("usr")
    org = Organization(
        id=org_id,
        name=sanitize_text(body.name, 120),
        slug=f"{'ent' if otype == 'enterprise' else 'p'}-{uuid.uuid4().hex[:10]}",
        org_type=otype,
        industry=sanitize_text(body.industry, 80),
        contact_name=sanitize_text(body.admin_name, 60),
        contact_phone=sanitize_text(body.contact_phone, 32),
        owner_user_id=uid,
        monthly_quota_credits=max(0, int(body.monthly_quota_credits)),
        used_credits=0,
        max_members=max(1, int(body.max_members)) if otype == "enterprise" else 1,
        status="active",
    )
    user = User(
        id=uid,
        org_id=org_id,
        name=sanitize_text(body.admin_name, 60),
        email=email,
        phone=sanitize_text(body.contact_phone, 32),
        password_hash=hash_password(body.admin_password),
        department="企业管理中心" if otype == "enterprise" else "个人工作台",
        role_id="org_admin" if otype == "enterprise" else "personal_creator",
        monthly_quota_credits=max(0, int(body.monthly_quota_credits)),
        used_credits=0,
        status="active",
        token_version=1,
    )
    db.add(org)
    db.flush()
    db.add(user)
    _log(
        db,
        actor.name,
        "租户管理",
        f"平台开通{'企业租户' if otype == 'enterprise' else '个人租户'}：{org.name}（管理员：{email}，配额={org.monthly_quota_credits}，席位={org.max_members}）",
        org_id=org_id,
    )
    db.commit()
    return {"ok": True, "org_id": org_id, "admin_user_id": uid}


@router.patch("/organizations/{org_id}")
def patch_organization(
    org_id: str,
    body: OrgPatchIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    org = db.get(Organization, org_id)
    if not org:
        raise HTTPException(status_code=404, detail="企业/租户不存在")
    if org.id == "org_platform" and body.status == "suspended":
        raise HTTPException(status_code=400, detail="官方平台默认租户不可停用")
    if body.name is not None and body.name.strip():
        org.name = sanitize_text(body.name, 120)
    if body.industry is not None:
        org.industry = sanitize_text(body.industry, 80)
    if body.monthly_quota_credits is not None:
        org.monthly_quota_credits = max(0, int(body.monthly_quota_credits))
    if body.max_members is not None:
        org.max_members = max(1, int(body.max_members))
    if body.status in {"active", "suspended"}:
        org.status = body.status
        if body.status == "suspended":
            # Immediately invalidate all active tokens of members in this suspended org
            for m in db.scalars(select(User).where(User.org_id == org.id)).all():
                m.token_version = int(m.token_version or 1) + 1
    _log(
        db,
        actor.name,
        "租户管理",
        f"更新租户「{org.name}」：quota={org.monthly_quota_credits}, max_members={org.max_members}, status={org.status}",
        org_id=org.id,
    )
    db.commit()
    return {"ok": True, "id": org.id, "status": org.status}


# ==============================================================================
# 4.1 Foundation Models & Local Tools Configuration
# ==============================================================================
class ModelToolUpsert(BaseModel):
    code: str = Field(..., min_length=1, max_length=96)
    name: str
    category: str
    provider: str
    model_name: str
    is_local: bool = False
    base_url: str = ""
    api_key: str | None = None  # Omit or empty string to keep existing secret unchanged
    billing_mode: str = "per_call"
    unit_price_yuan: float | None = None
    input_token_price_per_1k: float | None = None
    output_token_price_per_1k: float | None = None
    price_note: str = ""
    capabilities: dict[str, Any] = Field(default_factory=dict)
    extra_config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    is_default: bool = False
    sort_order: int = 100


class ModelToolPatch(BaseModel):
    name: str | None = None
    model_name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    billing_mode: str | None = None
    unit_price_yuan: float | None = None
    input_token_price_per_1k: float | None = None
    output_token_price_per_1k: float | None = None
    price_note: str | None = None
    capabilities: dict[str, Any] | None = None
    extra_config: dict[str, Any] | None = None
    enabled: bool | None = None
    is_default: bool | None = None


@router.get("/model-tools")
def list_model_tools(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(ModelTool).order_by(ModelTool.sort_order.asc(), ModelTool.code.asc())).all()
    return {"items": [_tool_dto(t) for t in rows]}


@router.post("/model-tools")
def create_model_tool(
    body: ModelToolUpsert,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    code = body.code.strip()
    if db.scalars(select(ModelTool).where(ModelTool.code == code)).first():
        raise HTTPException(status_code=409, detail=f"模型/工具编码已存在：{code}")
    t = ModelTool(
        code=code,
        name=body.name.strip(),
        category=body.category,
        provider=body.provider,
        model_name=body.model_name.strip(),
        is_local=body.is_local,
        base_url=body.base_url.strip(),
        api_key_encrypted=encrypt_secret(body.api_key or ""),
        billing_mode=body.billing_mode,
        unit_price_yuan=Decimal(str(body.unit_price_yuan)) if body.unit_price_yuan is not None else None,
        input_token_price_per_1k=Decimal(str(body.input_token_price_per_1k)) if body.input_token_price_per_1k is not None else None,
        output_token_price_per_1k=Decimal(str(body.output_token_price_per_1k)) if body.output_token_price_per_1k is not None else None,
        price_note=body.price_note,
        capabilities=body.capabilities,
        extra_config=body.extra_config,
        enabled=body.enabled,
        is_default=body.is_default,
        sort_order=body.sort_order,
    )
    db.add(t)
    _log(db, user.name, "模型工具配置", f"新增基础模型/工具：{t.name} ({t.code})")
    db.commit()
    db.refresh(t)
    return _tool_dto(t)


@router.patch("/model-tools/{code}")
def patch_model_tool(
    code: str,
    body: ModelToolPatch,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    t = db.scalars(select(ModelTool).where(ModelTool.code == code)).first()
    if not t:
        raise HTTPException(status_code=404, detail=f"模型/工具不存在：{code}")

    if body.name is not None:
        t.name = body.name.strip()
    if body.model_name is not None:
        t.model_name = body.model_name.strip()
    if body.base_url is not None:
        t.base_url = body.base_url.strip()
    if body.api_key is not None and body.api_key.strip() and "****" not in body.api_key:
        t.api_key_encrypted = encrypt_secret(body.api_key.strip())
    if body.billing_mode is not None:
        t.billing_mode = body.billing_mode
    if body.unit_price_yuan is not None:
        t.unit_price_yuan = Decimal(str(body.unit_price_yuan))
    if body.input_token_price_per_1k is not None:
        t.input_token_price_per_1k = Decimal(str(body.input_token_price_per_1k))
    if body.output_token_price_per_1k is not None:
        t.output_token_price_per_1k = Decimal(str(body.output_token_price_per_1k))
    if body.price_note is not None:
        t.price_note = body.price_note
    if body.capabilities is not None:
        t.capabilities = body.capabilities
    if body.extra_config is not None:
        t.extra_config = body.extra_config
    if body.enabled is not None:
        t.enabled = body.enabled
    if body.is_default is not None:
        t.is_default = body.is_default

    _log(db, user.name, "模型工具配置", f"更新模型/工具配置：{t.name} ({t.code})")
    db.commit()
    db.refresh(t)
    return _tool_dto(t)


@router.delete("/model-tools/{code}")
def delete_model_tool(
    code: str,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    t = db.scalars(select(ModelTool).where(ModelTool.code == code)).first()
    if not t:
        raise HTTPException(status_code=404, detail="模型/工具不存在")
    db.delete(t)
    _log(db, user.name, "模型工具配置", f"删除模型/工具：{code}")
    db.commit()
    return {"ok": True}


@router.post("/model-tools/{code}/test")
def test_model_tool(
    code: str,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    tool = get_tool(db, code)
    if not tool:
        raise HTTPException(status_code=404, detail="模型/工具不存在")
    if tool.is_local:
        return {"ok": True, "code": code, "message": f"本地工具 {tool.name} 就绪"}
    try:
        if tool.category == "llm_multimodal":
            return test_llm_connection(tool)
        if tool.provider == "yingyue":
            return YingyueVideoClient(tool).health()
        if tool.provider == "haomao":
            return HaomaoVideoClient(tool).health()
        return {"ok": bool(tool.api_key and tool.base_url), "code": code, "message": "凭证与 URL 格式校验通过"}
    except Exception as exc:
        return {"ok": False, "code": code, "error": str(exc)}


@router.get("/yy-catalog")
def list_yy_catalog(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(YYModelCatalog).order_by(YYModelCatalog.family, YYModelCatalog.price_yuan)).all()
    return {
        "items": [
            {
                "variant_id": r.variant_id,
                "family": r.family,
                "label": r.label,
                "status": r.status,
                "resolution": r.resolution,
                "max_prompt_chars": r.max_prompt_chars,
                "price_yuan": float(r.price_yuan),
                "durations": r.durations,
                "ratios": r.ratios,
                "max_images": r.max_images,
                "max_audios": r.max_audios,
                "synced_at": r.synced_at.isoformat() if r.synced_at else None,
            }
            for r in rows
        ]
    }


@router.post("/yy-catalog/sync")
def trigger_yy_plaza_sync(
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Sync Yingyue video model plaza WITHOUT login (fallback gracefully to existing default catalog if login required)."""
    user, _ = ctx
    try:
        result = sync_yy_plaza_to_db(db)
        _log(db, user.name, "模型工具配置", f"同步影跃模型广场成功：更新 {result['synced']} 个模型，可用 {result['available_count']} 个")
        db.commit()
        return {"ok": True, **result}
    except Exception as exc:
        _log(db, user.name, "模型工具配置", f"影跃广场无登录同步跳过（继续沿用本地默认目录）：{str(exc)[:180]}")
        db.commit()
        return {"ok": False, "fallback_to_default": True, "message": str(exc)}


# ==============================================================================
# 4.1b Haomao (好猫) video model catalog — list live models, import as selectable tools
# ==============================================================================
def _haomao_credential_tool(db: Session) -> ModelTool | None:
    """Any enabled haomao video tool that already carries a key; used to browse the catalog."""
    rows = db.scalars(
        select(ModelTool)
        .where(ModelTool.category == "video_gen", ModelTool.provider == "haomao")
        .order_by(ModelTool.is_default.desc(), ModelTool.sort_order.asc())
    ).all()
    for row in rows:
        if row.enabled and row.api_key_encrypted:
            return row
    return rows[0] if rows else None


def _haomao_import_name(model: str) -> str:
    return f"好猫 · {model}"


@router.get("/haomao-catalog")
def list_haomao_catalog(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Live model list from the Haomao relay, annotated with whether a tool row already exists."""
    tool = _haomao_credential_tool(db)
    if not tool:
        raise HTTPException(status_code=400, detail="请先在 4.1 新增一个 provider=haomao 的视频工具并填入好猫 API Key")
    try:
        models = HaomaoVideoClient(get_tool(db, tool.code)).list_models()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    existing = {
        t.code: t.name
        for t in db.scalars(select(ModelTool).where(ModelTool.provider == "haomao")).all()
    }
    items = []
    for m in models:
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        items.append(
            {
                "model": mid,
                "owned_by": m.get("owned_by") or "",
                "imported": mid in existing,
                "tool_name": existing.get(mid),
            }
        )
    return {"items": items, "base_url": tool.base_url}


class HaomaoImportRequest(BaseModel):
    models: list[str] = Field(default_factory=list)
    unit_price_yuan: float | None = None
    billing_mode: str | None = None
    enabled: bool = True
    max_prompt_chars: int | None = None


@router.post("/haomao-catalog/import")
def import_haomao_models(
    body: HaomaoImportRequest,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Create/update one selectable video tool per chosen Haomao model (idempotent by model id)."""
    user, _ = ctx
    source = _haomao_credential_tool(db)
    if not source:
        raise HTTPException(status_code=400, detail="请先在 4.1 新增一个 provider=haomao 的视频工具并填入好猫 API Key")
    if not body.models:
        raise HTTPException(status_code=400, detail="models 不能为空")

    created, updated = [], []
    for raw in body.models:
        model = str(raw).strip()
        if not model:
            continue
        row = db.scalars(select(ModelTool).where(ModelTool.code == model)).first()
        caps = {
            **model_capabilities(model),
            "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
            "max_images": 9,
            "max_audios": 3,
            "generate_audio": True,
        }
        if body.max_prompt_chars:
            caps["max_prompt_chars"] = body.max_prompt_chars
        src_key = source.api_key_encrypted
        if row is None:
            row = ModelTool(
                code=model,
                name=_haomao_import_name(model),
                category="video_gen",
                provider="haomao",
                model_name=model,
                is_local=False,
                base_url=source.base_url or get_settings().HAOMAO_BASE_URL,
                api_key_encrypted=src_key,
                billing_mode=body.billing_mode or "per_call",
                unit_price_yuan=Decimal(str(body.unit_price_yuan)) if body.unit_price_yuan is not None else Decimal("0"),
                price_note="好猫中转；单价可在 4.1 修改（per_second + 每秒单价）",
                capabilities=caps,
                extra_config=dict(source.extra_config or {}),
                enabled=body.enabled,
                is_default=False,
                sort_order=60,
            )
            db.add(row)
            created.append(model)
        else:
            row.name = row.name or _haomao_import_name(model)
            row.model_name = model
            row.provider = "haomao"
            row.category = "video_gen"
            row.extra_config = dict(source.extra_config or {})
            if not row.api_key_encrypted:
                row.api_key_encrypted = src_key
            row.capabilities = {**caps, **(row.capabilities or {})}
            if body.unit_price_yuan is not None:
                row.unit_price_yuan = Decimal(str(body.unit_price_yuan))
            if body.billing_mode:
                row.billing_mode = body.billing_mode
            row.enabled = body.enabled
            updated.append(model)
    _log(
        db,
        user.name,
        "模型工具配置",
        f"好猫模型导入：新增 {len(created)} 个、更新 {len(updated)} 个（{', '.join(created + updated)[:160]}）",
    )
    db.commit()
    return {"ok": True, "created": created, "updated": updated}


# ==============================================================================
# 4.2 Per-Pipeline, Per-Step Model & Tool Orchestration Bindings
# ==============================================================================
class BindingUpdate(BaseModel):
    primary_tool_code: str
    fallback_tool_codes: list[str] = Field(default_factory=list)
    aux_tool_codes: list[str] = Field(default_factory=list)
    queue_name: str | None = None
    params: dict[str, Any] | None = None
    enabled: bool = True


@router.get("/pipeline-bindings")
def list_pipeline_bindings(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(PipelineBinding).order_by(PipelineBinding.pipeline_type, PipelineBinding.step_order)).all()
    return {"items": [_binding_dto(b) for b in rows]}


@router.put("/pipeline-bindings/{pipeline_type}/{step_key}")
def update_pipeline_binding(
    pipeline_type: str,
    step_key: str,
    body: BindingUpdate,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    b = db.scalars(
        select(PipelineBinding).where(
            PipelineBinding.pipeline_type == pipeline_type,
            PipelineBinding.step_key == step_key,
        )
    ).first()
    if not b:
        raise HTTPException(status_code=404, detail="链路步骤绑定不存在")
    if not db.scalars(select(ModelTool).where(ModelTool.code == body.primary_tool_code)).first():
        raise HTTPException(status_code=400, detail=f"所选主模型/工具不存在：{body.primary_tool_code}")

    b.primary_tool_code = body.primary_tool_code
    b.fallback_tool_codes = body.fallback_tool_codes
    b.aux_tool_codes = body.aux_tool_codes
    if body.queue_name in {"llm_queue", "image_queue", "video_queue", "render_queue"}:
        b.queue_name = body.queue_name
    if body.params is not None:
        b.params = body.params
    b.enabled = body.enabled

    _log(
        db,
        user.name,
        "链路模型编排",
        f"更新链路 {pipeline_type}.{step_key}：主模型={b.primary_tool_code}，备选={b.fallback_tool_codes}，辅助工具={b.aux_tool_codes}",
    )
    db.commit()
    db.refresh(b)
    return _binding_dto(b)


# ==============================================================================
# 4.3 模型方案（按步骤切换整套模型与思考强度）
# ==============================================================================
class PresetApply(BaseModel):
    pipeline_type: str = "anchor_lean"


class PresetSave(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    label: str | None = None


@router.get("/llm-presets")
def list_llm_presets(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    from app.pipelines.llm_presets import describe

    return describe(db)


@router.post("/llm-presets/{name}/apply")
def apply_llm_preset(
    name: str,
    body: PresetApply | None = None,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    from app.pipelines.llm_presets import apply_preset

    user, _ = ctx
    try:
        result = apply_preset(
            db, name, actor=user.name,
            pipeline_type=(body.pipeline_type if body else "anchor_lean"),
        )
    except KeyError:
        raise HTTPException(status_code=404, detail=f"模型方案不存在：{name}") from None
    _log(db, user.name, "链路模型编排", f"切换模型方案：{name}（{len(result['applied'])} 步）")
    db.commit()
    return result


@router.post("/llm-presets/save")
def save_llm_preset(
    body: PresetSave,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    from app.pipelines.llm_presets import snapshot_preset

    user, _ = ctx
    result = snapshot_preset(db, body.name, label=body.label)
    _log(db, user.name, "链路模型编排", f"保存模型方案：{body.name}")
    db.commit()
    return result


# ==============================================================================
# RBAC Users, Roles & Audit Logs
# ==============================================================================
class UserCreateIn(BaseModel):
    name: str
    email: str
    password: str
    department: str = "跨境电商运营组"
    role_id: str = "creator"
    monthly_quota_credits: int = 800
    org_id: str | None = None  # Ignored for org_admin; usable only by super_admin
    phone: str = ""


class UserPatchIn(BaseModel):
    name: str | None = None
    department: str | None = None
    role_id: str | None = None
    monthly_quota_credits: int | None = None
    status: str | None = None
    password: str | None = None


class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: list[str] = Field(default_factory=list)


@router.get("/users")
def list_users(
    org_id: str | None = None,
    org_type: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    org_map = {o.id: o for o in db.scalars(select(Organization)).all()}
    stmt = select(User).order_by(User.created_at.asc())
    if is_super:
        if org_id and org_id != "all":
            stmt = stmt.where(User.org_id == org_id)
        if org_type and org_type != "all":
            matching_oids = [oid for oid, o in org_map.items() if o.org_type == org_type]
            stmt = stmt.where(User.org_id.in_(matching_oids or ["__none__"]))
    else:
        stmt = stmt.where(User.org_id == actor.org_id)

    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": u.id,
                "org_id": u.org_id or "",
                "org_name": org_map[u.org_id].name if u.org_id in org_map else "",
                "org_type": org_map[u.org_id].org_type if u.org_id in org_map else "",
                "name": u.name,
                "email": u.email,
                "phone": u.phone or "",
                "department": u.department,
                "role_id": u.role_id,
                "quota": u.monthly_quota_credits,
                "used": u.used_credits,
                "status": u.status,
                "last_active": u.last_active_at.strftime("%Y-%m-%d %H:%M") if u.last_active_at else "未登录",
            }
            for u in rows
        ]
    }


@router.post("/users")
def create_user(
    body: UserCreateIn,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)

    email = body.email.strip().lower()
    if not validate_email(email):
        raise HTTPException(status_code=400, detail="请输入有效的邮箱地址")
    pwd_err = validate_password_strength(body.password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)
    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="邮箱已存在")

    target_org_id = (body.org_id or actor.org_id or "org_platform") if is_super else actor.org_id
    target_org = db.get(Organization, target_org_id) if target_org_id else None
    if not target_org:
        raise HTTPException(status_code=400, detail="目标企业/组织不存在")

    target_role_id = (body.role_id or "creator").strip()
    if not is_super:
        if target_role_id not in ENTERPRISE_ASSIGNABLE_ROLES:
            raise HTTPException(status_code=403, detail="企业管理员仅可分配运营主管、视频编导、广告投手或只读访客角色")
        member_count = db.scalar(select(func.count(User.id)).where(User.org_id == target_org.id)) or 0
        if member_count >= int(target_org.max_members or 20):
            raise HTTPException(
                status_code=403,
                detail=f"企业成员数已达上限（{member_count}/{target_org.max_members}），请联系平台扩容席位",
            )
    if not db.get(Role, target_role_id):
        raise HTTPException(status_code=400, detail=f"角色不存在：{target_role_id}")

    quota = max(0, int(body.monthly_quota_credits or 0))
    if not is_super and target_org.monthly_quota_credits > 0 and quota > target_org.monthly_quota_credits:
        quota = int(target_org.monthly_quota_credits)

    u = User(
        id=new_id("usr"),
        org_id=target_org.id,
        name=sanitize_text(body.name, 60),
        email=email,
        phone=sanitize_text(body.phone, 32),
        password_hash=hash_password(body.password),
        department=sanitize_text(body.department or "运营创作组", 80),
        role_id=target_role_id,
        monthly_quota_credits=quota,
        status="active",
        token_version=1,
    )
    db.add(u)
    _log(
        db,
        actor.name,
        "账号管理",
        f"分配成员账号：{u.name} ({u.email})，所属={target_org.name}，角色={u.role_id}，配额={u.monthly_quota_credits}",
        org_id=target_org.id,
    )
    db.commit()
    return {"id": u.id, "org_id": u.org_id, "name": u.name, "email": u.email, "role_id": u.role_id}


@router.patch("/users/{user_id}")
def patch_user(
    user_id: str,
    body: UserPatchIn,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="成员不存在")

    if not is_super:
        if u.org_id != actor.org_id:
            raise HTTPException(status_code=403, detail="无权修改其他企业的成员账号")
        if u.role_id == "super_admin":
            raise HTTPException(status_code=403, detail="无权修改平台超级管理员账号")
        if u.id == actor.id and body.status == "disabled":
            raise HTTPException(status_code=400, detail="不能禁用自己的管理员账号")
        if body.role_id is not None and body.role_id != u.role_id:
            if u.id == actor.id:
                raise HTTPException(status_code=400, detail="不能修改自己的企业管理员角色")
            if body.role_id not in ENTERPRISE_ASSIGNABLE_ROLES:
                raise HTTPException(status_code=403, detail="企业管理员无权授予超级管理员或越权角色")

    if u.id == actor.id and body.status == "disabled":
        raise HTTPException(status_code=400, detail="不能禁用当前登录的管理员账号")

    invalidate_token = False
    if body.name is not None and body.name.strip():
        u.name = sanitize_text(body.name, 60)
    if body.department is not None:
        u.department = sanitize_text(body.department, 80)
    if body.role_id is not None and body.role_id != u.role_id:
        if not db.get(Role, body.role_id):
            raise HTTPException(status_code=400, detail="指定角色不存在")
        u.role_id = body.role_id
        invalidate_token = True
    if body.monthly_quota_credits is not None:
        u.monthly_quota_credits = max(0, int(body.monthly_quota_credits))
    if body.status in {"active", "disabled"} and body.status != u.status:
        u.status = body.status
        if body.status == "disabled":
            invalidate_token = True
        else:
            u.failed_login_attempts = 0
            u.locked_until = None
    if body.password and body.password.strip():
        pwd_err = validate_password_strength(body.password.strip())
        if pwd_err:
            raise HTTPException(status_code=400, detail=pwd_err)
        u.password_hash = hash_password(body.password.strip())
        u.failed_login_attempts = 0
        u.locked_until = None
        invalidate_token = True
    if invalidate_token:
        u.token_version = int(u.token_version or 1) + 1

    _log(
        db,
        actor.name,
        "账号管理",
        f"更新成员「{u.name}」：role={u.role_id}, quota={u.monthly_quota_credits}, status={u.status}" + ("（已吊销旧会话）" if invalidate_token else ""),
        org_id=u.org_id,
    )
    db.commit()
    return {"ok": True, "id": u.id}


@router.get("/roles")
def list_roles(
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    rows = db.scalars(select(Role).order_by(Role.is_system.desc(), Role.created_at.asc())).all()
    if not is_super:
        allowed_view = ENTERPRISE_ASSIGNABLE_ROLES | {"org_admin"}
        rows = [r for r in rows if r.id in allowed_view]
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "is_system": r.is_system,
                "assignable": (True if is_super else r.id in ENTERPRISE_ASSIGNABLE_ROLES),
                "permissions": r.permissions or [],
            }
            for r in rows
        ]
    }


@router.post("/roles")
def create_role(
    body: RoleIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    rid = new_id("role")
    r = Role(id=rid, name=body.name.strip(), description=body.description.strip(), is_system=False, permissions=body.permissions)
    db.add(r)
    _log(db, actor.name, "角色权限", f"新建自定义角色「{r.name}」（{len(r.permissions)} 项权限）", org_id=actor.org_id)
    db.commit()
    return {"id": r.id, "name": r.name, "permissions": r.permissions}


@router.put("/roles/{role_id}")
def update_role(
    role_id: str,
    body: RoleIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    r = db.get(Role, role_id)
    if not r:
        raise HTTPException(status_code=404, detail="角色不存在")
    if r.id == "super_admin":
        raise HTTPException(status_code=400, detail="超级管理员权限不可修改")
    r.name = body.name.strip() or r.name
    r.description = body.description
    r.permissions = body.permissions
    _log(db, actor.name, "角色权限", f"更新角色「{r.name}」权限矩阵（{len(r.permissions)} 项）", org_id=actor.org_id)
    db.commit()
    return {"id": r.id, "name": r.name, "permissions": r.permissions}


@router.delete("/roles/{role_id}")
def delete_role(
    role_id: str,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    r = db.get(Role, role_id)
    if not r or r.is_system:
        raise HTTPException(status_code=400, detail="系统预置角色不可删除")
    db.delete(r)
    _log(db, actor.name, "角色权限", f"删除自定义角色：{r.name}", org_id=actor.org_id)
    db.commit()
    return {"ok": True}


@router.get("/audit-logs")
def list_audit_logs(
    module: str | None = None,
    org_id: str | None = None,
    org_type: str | None = None,
    limit: int = 100,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    org_map = {o.id: o for o in db.scalars(select(Organization)).all()}
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc())
    if not is_super:
        stmt = stmt.where(AuditLog.org_id == actor.org_id)
    else:
        if org_id and org_id != "all":
            stmt = stmt.where(AuditLog.org_id == org_id)
        if org_type and org_type != "all":
            matching_oids = [oid for oid, o in org_map.items() if o.org_type == org_type]
            stmt = stmt.where(AuditLog.org_id.in_(matching_oids or ["__none__"]))
    if module and module != "all":
        stmt = stmt.where(AuditLog.module == module)
    rows = db.scalars(stmt.limit(min(limit, 500))).all()
    return {
        "items": [
            {
                "id": a.id,
                "org_id": a.org_id or "",
                "org_name": org_map[a.org_id].name if a.org_id in org_map else "平台系统",
                "org_type": org_map[a.org_id].org_type if a.org_id in org_map else "platform",
                "time": a.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                "actor": a.actor,
                "module": a.module,
                "detail": a.detail,
                "ok": a.ok,
            }
            for a in rows
        ]
    }


@router.get("/audit-logs/export")
def export_audit_csv(
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    is_super = is_platform_admin(actor, actor_role)
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(1000)
    if not is_super:
        stmt = stmt.where(AuditLog.org_id == actor.org_id)
    rows = db.scalars(stmt).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ID", "租户ID", "操作时间", "操作人", "变更模块", "操作详情", "状态"])
    for a in rows:
        w.writerow([a.id, a.org_id or "", a.created_at.isoformat(), a.actor, a.module, a.detail, "成功" if a.ok else "失败"])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="flowai_audit_logs.csv"'},
    )


# ==============================================================================
# Cloud Object Storage Configuration (Volcengine TOS / Aliyun OSS / Tencent COS)
# ==============================================================================
class ObjectStorageIn(BaseModel):
    provider: str = "tos"  # tos | oss | cos | local
    bucket: str = ""
    region: str = "cn-beijing"
    endpoint: str = ""
    access_key_id: str | None = None
    secret_access_key: str | None = None
    public_read: bool = False
    prefix: str = "video-gen/enterprise-assets"
    auto_sync_cloud: bool = True


@router.get("/storage")
def get_admin_storage_config(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    summary = get_public_storage_summary(db)
    all_assets = db.scalars(select(Asset).where(Asset.category != "poster")).all()
    total_bytes = sum(int(a.size_bytes or 0) for a in all_assets)
    return {
        "config": summary,
        "stats": {
            "total_assets": len(all_assets),
            "synced_cloud": sum(1 for a in all_assets if a.sync_status == "synced" and a.tos_key),
            "local_only": sum(1 for a in all_assets if a.sync_status != "synced" or not a.tos_key),
            "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        },
    }


@router.put("/storage")
def update_admin_storage_config(
    body: ObjectStorageIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    prov = body.provider.strip().lower()
    if prov not in {"tos", "oss", "cos", "local"}:
        raise HTTPException(status_code=400, detail="不支持的对象存储提供商（仅支持 tos / oss / cos / local）")

    existing_cfg = load_object_storage_config(db)
    ak_plain = (
        body.access_key_id.strip()
        if (body.access_key_id is not None and body.access_key_id.strip() and "****" not in body.access_key_id)
        else existing_cfg["access_key_id"]
    )
    sk_plain = (
        body.secret_access_key.strip()
        if (body.secret_access_key is not None and body.secret_access_key.strip() and "****" not in body.secret_access_key)
        else existing_cfg["secret_access_key"]
    )

    payload = {
        "provider": prov,
        "bucket": body.bucket.strip(),
        "region": body.region.strip() or "cn-beijing",
        "endpoint": body.endpoint.strip(),
        "access_key_encrypted": encrypt_secret(ak_plain) if ak_plain else "",
        "secret_key_encrypted": encrypt_secret(sk_plain) if sk_plain else "",
        "public_read": bool(body.public_read),
        "prefix": body.prefix.strip().strip("/") or "video-gen/enterprise-assets",
        "auto_sync_cloud": bool(body.auto_sync_cloud),
    }
    row = db.get(PlatformConfig, "object_storage")
    if row:
        row.value = payload
        row.updated_by = actor.name
    else:
        db.add(PlatformConfig(key="object_storage", value=payload, updated_by=actor.name))
    _log(db, actor.name, "对象存储配置", f"更新企业资产对象存储：{prov.upper()} (bucket={payload['bucket'] or 'local'})")
    db.commit()
    return {"ok": True, "config": get_public_storage_summary(db)}


@router.post("/storage/test")
def test_admin_storage(
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    return test_cloud_storage_connection(db)


@router.post("/storage/sync-all")
def sync_all_local_assets(
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    import hashlib
    from pathlib import Path

    actor, _ = ctx
    rows = db.scalars(select(Asset).where((Asset.sync_status != "synced") | (Asset.tos_key.is_(None)))).all()
    synced = 0
    failed = 0
    for a in rows:
        p = Path(a.file_path)
        if not p.is_file():
            failed += 1
            continue
        data = p.read_bytes()
        sha = a.sha256 or hashlib.sha256(data).hexdigest()
        res = sync_bytes_to_cloud_storage(db, data=data, sha256_hex=sha, filename=a.filename, mime=a.content_type, kind=a.kind)
        if res["sync_status"] == "synced":
            a.storage_backend = res["storage_backend"]
            a.storage_bucket = res["storage_bucket"]
            a.tos_key = res["tos_key"]
            a.storage_url = res["storage_url"]
            a.sync_status = "synced"
            synced += 1
        else:
            failed += 1
    _log(db, actor.name, "对象存储配置", f"批量同步历史本地素材至云存储：成功 {synced}，跳过/失败 {failed}")
    db.commit()
    return {"ok": True, "synced": synced, "failed": failed}


# ==============================================================================
# Super-Admin Task Monitor, Step Contract Debugging & Performance Timing Analytics
# ==============================================================================
def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 1)


def _build_admin_task_rows(
    db: Session,
    *,
    org_id: str | None = None,
    org_type: str | None = None,
    status: str | None = None,
    pipeline_type: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from app.api.v1.enterprise import DESIGN_PIPELINES, _extract_design_images_by_task
    from app.api.v1.tasks import _step_dto, _video_dto, compute_task_timing

    all_orgs = db.scalars(select(Organization)).all()
    org_obj_map = {o.id: o for o in all_orgs}
    org_map = {o.id: o.name for o in all_orgs}

    stmt = select(Task).order_by(Task.created_at.desc())
    if org_id and org_id != "all":
        stmt = stmt.where(Task.org_id == org_id)
    if org_type and org_type != "all":
        matching_oids = [o.id for o in all_orgs if o.org_type == org_type]
        stmt = stmt.where(Task.org_id.in_(matching_oids or ["__none__"]))
    if status and status != "all":
        if status == "active":
            stmt = stmt.where(Task.status.in_(["queued", "running"]))
        else:
            stmt = stmt.where(Task.status == status)
    if pipeline_type and pipeline_type != "all":
        stmt = stmt.where(Task.pipeline_type == pipeline_type)
    tasks = db.scalars(stmt.limit(max(1, min(300, limit)))).all()

    user_map = {u.id: (u.name, u.email) for u in db.scalars(select(User)).all()}

    if q and q.strip():
        needle = q.strip().lower()
        tasks = [
            t for t in tasks
            if needle in f"{t.id} {t.name} {org_map.get(t.org_id or '', '')} {' '.join(user_map.get(t.user_id or '', ('', '')))}".lower()
        ]

    task_ids = [t.id for t in tasks]
    steps_by_task: dict[str, list[TaskStep]] = {tid: [] for tid in task_ids}
    if task_ids:
        all_steps = db.scalars(
            select(TaskStep)
            .where(TaskStep.task_id.in_(task_ids))
            .order_by(TaskStep.step_order.asc(), TaskStep.attempt_no.asc())
        ).all()
        for st in all_steps:
            steps_by_task.setdefault(st.task_id, []).append(st)

    vid_by_task: dict[str, VideoRecord] = {}
    if task_ids:
        for v in db.scalars(select(VideoRecord).where(VideoRecord.task_id.in_(task_ids)).order_by(VideoRecord.created_at.desc())).all():
            if v.task_id and v.task_id not in vid_by_task:
                vid_by_task[v.task_id] = v
    design_tids = [t.id for t in tasks if t.pipeline_type in DESIGN_PIPELINES]
    design_imgs_by_task = _extract_design_images_by_task(db, design_tids)

    items: list[dict[str, Any]] = []
    done_totals: list[float] = []
    done_computes: list[float] = []
    done_waits: list[float] = []
    pipe_buckets: dict[str, dict[str, Any]] = {}
    step_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    total_cost = Decimal("0")

    for t in tasks:
        raw_steps = steps_by_task.get(t.id, [])
        latest_map: dict[str, TaskStep] = {}
        for s in raw_steps:
            latest_map[s.step_key] = s
        ordered = sorted(latest_map.values(), key=lambda x: x.step_order)
        timing, step_timing = compute_task_timing(t, ordered)
        vid = db.get(VideoRecord, t.final_video_id) if t.final_video_id else vid_by_task.get(t.id)
        u_name, u_email = user_map.get(t.user_id or "", ("", ""))
        cost_val = Decimal(str(t.total_cost_yuan or 0))
        total_cost += cost_val

        pb = pipe_buckets.setdefault(
            t.pipeline_type,
            {"pipeline_type": t.pipeline_type, "count": 0, "completed": 0, "failed": 0, "totals": [], "cost_sum": 0.0},
        )
        pb["count"] += 1
        pb["cost_sum"] += float(cost_val)
        if t.status == "completed":
            pb["completed"] += 1
            if timing["total_duration_sec"] > 0:
                done_totals.append(timing["total_duration_sec"])
                done_computes.append(timing["active_compute_sec"])
                done_waits.append(timing["queue_and_wait_sec"])
                pb["totals"].append(timing["total_duration_sec"])
        elif t.status == "failed":
            pb["failed"] += 1

        step_dtos = []
        for s in ordered:
            sdto = _step_dto(s, include_contracts=False, step_timing=step_timing.get(s.id), is_platform=True)
            step_dtos.append(sdto)
            if s.status == "succeeded" and sdto["duration_sec"] > 0:
                bk = (t.pipeline_type, s.step_key)
                sb = step_buckets.setdefault(
                    bk,
                    {
                        "pipeline_type": t.pipeline_type,
                        "step_key": s.step_key,
                        "step_label": s.step_label,
                        "durs": [],
                        "waits": [],
                        "costs": [],
                        "tokens": [],
                    },
                )
                sb["durs"].append(sdto["duration_sec"])
                sb["waits"].append(sdto["queue_wait_sec"])
                sb["costs"].append(float(s.cost_yuan or 0))
                sb["tokens"].append(int(s.prompt_tokens or 0) + int(s.completion_tokens or 0))

        d_imgs = design_imgs_by_task.get(t.id, []) if t.pipeline_type in DESIGN_PIPELINES else []
        org_obj = org_obj_map.get(t.org_id or "")
        items.append(
            {
                "id": t.id,
                "name": t.name,
                "org_id": t.org_id or "",
                "org_name": org_map.get(t.org_id or "", "平台官方"),
                "org_type": org_obj.org_type if org_obj else "platform",
                "user_id": t.user_id or "",
                "user_name": u_name,
                "user_email": u_email,
                "pipeline_type": t.pipeline_type,
                "mode_label": t.mode_label,
                "status": t.status,
                "progress": t.progress,
                "version": t.version,
                "batch_id": t.batch_id,
                "spec_summary": t.spec_summary,
                "engine_tier": t.engine_tier,
                "credits_cost": int(t.credits_cost or 0),
                "total_cost_yuan": float(cost_val),
                "error_message": t.error_message,
                "revision_summary": t.revision_summary,
                "timing": timing,
                "steps": step_dtos,
                "design_images": d_imgs,
                "video": _video_dto(vid, is_platform=True) if vid else None,
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else "",
                "completed_at": t.completed_at.strftime("%Y-%m-%d %H:%M:%S") if t.completed_at else "",
            }
        )

    done_totals_sorted = sorted(done_totals)
    pipe_perf = []
    for pb in pipe_buckets.values():
        ts = sorted(pb["totals"])
        pipe_perf.append(
            {
                "pipeline_type": pb["pipeline_type"],
                "count": pb["count"],
                "completed": pb["completed"],
                "failed": pb["failed"],
                "avg_total_sec": round(sum(ts) / len(ts), 1) if ts else 0.0,
                "p50_total_sec": _percentile(ts, 0.5),
                "p95_total_sec": _percentile(ts, 0.95),
                "avg_cost_yuan": round(pb["cost_sum"] / max(1, pb["count"]), 4),
            }
        )

    step_perf = []
    for sb in step_buckets.values():
        ds = sorted(sb["durs"])
        ws = sb["waits"]
        step_perf.append(
            {
                "pipeline_type": sb["pipeline_type"],
                "step_key": sb["step_key"],
                "step_label": sb["step_label"],
                "runs": len(ds),
                "avg_sec": round(sum(ds) / len(ds), 1),
                "p50_sec": _percentile(ds, 0.5),
                "p95_sec": _percentile(ds, 0.95),
                "max_sec": round(max(ds), 1),
                "avg_wait_sec": round(sum(ws) / len(ws), 1) if ws else 0.0,
                "avg_cost_yuan": round(sum(sb["costs"]) / len(sb["costs"]), 4),
                "avg_tokens": int(sum(sb["tokens"]) / len(sb["tokens"])) if sb["tokens"] else 0,
            }
        )
    step_perf.sort(key=lambda x: x["avg_sec"], reverse=True)

    perf_summary = {
        "total_tasks": len(items),
        "running_count": sum(1 for x in items if x["status"] in {"queued", "running"}),
        "paused_count": sum(1 for x in items if x["status"] == "paused"),
        "completed_count": sum(1 for x in items if x["status"] == "completed"),
        "failed_count": sum(1 for x in items if x["status"] == "failed"),
        "cancelled_count": sum(1 for x in items if x["status"] == "cancelled"),
        "total_cost_yuan": round(float(total_cost), 4),
        "avg_total_sec": round(sum(done_totals) / len(done_totals), 1) if done_totals else 0.0,
        "p50_total_sec": _percentile(done_totals_sorted, 0.5),
        "p95_total_sec": _percentile(done_totals_sorted, 0.95),
        "avg_compute_sec": round(sum(done_computes) / len(done_computes), 1) if done_computes else 0.0,
        "avg_wait_sec": round(sum(done_waits) / len(done_waits), 1) if done_waits else 0.0,
        "pipeline_perf": sorted(pipe_perf, key=lambda x: x["count"], reverse=True),
        "step_perf": step_perf[:24],
    }
    return items, perf_summary


@router.get("/tasks")
def admin_list_tasks(
    org_id: str | None = None,
    org_type: str | None = None,
    status: str | None = None,
    pipeline_type: str | None = None,
    q: str | None = None,
    limit: int = 100,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Super-admin global task monitoring across ALL ToB enterprises & ToC personal users."""
    items, perf_summary = _build_admin_task_rows(
        db, org_id=org_id, org_type=org_type, status=status, pipeline_type=pipeline_type, q=q, limit=limit
    )
    return {"items": items, "perf_summary": perf_summary}


@router.get("/tasks/export-perf")
def admin_export_tasks_perf_csv(
    org_id: str | None = None,
    status: str | None = None,
    pipeline_type: str | None = None,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Export full task & per-step timing + cost dataset as CSV for data analysis & performance optimization."""
    items, _ = _build_admin_task_rows(
        db, org_id=org_id, status=status, pipeline_type=pipeline_type, limit=300
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "任务ID", "任务名称", "所属租户", "提交人", "链路类型", "状态",
        "创建时间", "完成时间", "端到端总耗时(秒)", "模型计算总耗时(秒)",
        "排队与等待耗时(秒)", "最慢瓶颈步骤", "瓶颈耗时(秒)", "总成本(元)", "各步骤耗时明细(秒)"
    ])
    for it in items:
        tm = it["timing"]
        bn = tm.get("bottleneck_step") or {}
        step_str = " | ".join(
            f"{s['step_key']}({s['actual_model'] or s['queue_name']}):{s['duration_sec']}s(wait {s['queue_wait_sec']}s)"
            for s in it["steps"]
        )
        w.writerow([
            it["id"], it["name"], it["org_name"], it["user_email"] or it["user_name"],
            it["pipeline_type"], it["status"], it["created_at"], it["completed_at"],
            tm["total_duration_sec"], tm["active_compute_sec"], tm["queue_and_wait_sec"],
            bn.get("step_key", ""), bn.get("duration_sec", ""), f"{it['total_cost_yuan']:.4f}", step_str,
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="flowai_task_performance.csv"'},
    )


@router.get("/tasks/{task_id}/steps")
def admin_get_task_steps(
    task_id: str,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Inspect all attempts and full JSONB step contracts + timing for super-admin debugging."""
    from app.api.v1.tasks import _step_dto, compute_task_timing

    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id)
        .order_by(TaskStep.step_order.asc(), TaskStep.attempt_no.asc())
    ).all()
    timing, step_timing = compute_task_timing(t, rows)
    return {
        "task_id": t.id,
        "name": t.name,
        "pipeline_type": t.pipeline_type,
        "status": t.status,
        "timing": timing,
        "steps": [_step_dto(r, include_contracts=True, step_timing=step_timing.get(r.id), is_platform=True) for r in rows],
    }


# ==============================================================================
# Global Multi-Tenant Assets & Content Oversight (All ToB Enterprises & ToC Users)
# ==============================================================================
@router.get("/assets")
def admin_list_global_assets(
    org_type: str | None = None,
    org_id: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    limit: int = 150,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Platform super-admin God's-eye asset & SKU audit across every enterprise and personal workspace."""
    orgs = db.scalars(select(Organization)).all()
    org_map = {o.id: o for o in orgs}
    users = db.scalars(select(User)).all()
    user_map = {u.id: (u.name, u.email) for u in users}

    all_assets = db.scalars(
        select(Asset).where(Asset.category != "poster").order_by(Asset.created_at.desc())
    ).all()
    all_products = db.scalars(select(Product).order_by(Product.updated_at.desc())).all()

    total_bytes = sum(int(a.size_bytes or 0) for a in all_assets)
    ent_cnt = sum(1 for a in all_assets if (org_map.get(a.org_id or "") and org_map[a.org_id].org_type == "enterprise"))
    per_cnt = sum(1 for a in all_assets if (org_map.get(a.org_id or "") and org_map[a.org_id].org_type == "personal"))
    plat_cnt = len(all_assets) - ent_cnt - per_cnt

    def _matches_tenant(target_oid: str | None) -> bool:
        if org_id and org_id != "all" and target_oid != org_id:
            return False
        if org_type and org_type != "all":
            o = org_map.get(target_oid or "")
            ot = o.org_type if o else "platform"
            if ot != org_type:
                return False
        return True

    filtered_assets = [a for a in all_assets if _matches_tenant(a.org_id)]
    filtered_products = [p for p in all_products if _matches_tenant(p.org_id)]

    if kind and kind not in {"all", "product"}:
        filtered_assets = [a for a in filtered_assets if a.kind == kind]
    if q and q.strip():
        needle = q.strip().lower()
        filtered_assets = [
            a for a in filtered_assets
            if needle in f"{a.id} {a.title} {a.filename} {a.category} {(org_map.get(a.org_id or '').name if a.org_id in org_map else '')} {' '.join(user_map.get(a.created_by or '', ('', '')))}".lower()
        ]
        filtered_products = [
            p for p in filtered_products
            if needle in f"{p.id} {p.name} {p.category} {(org_map.get(p.org_id or '').name if p.org_id in org_map else '')} {' '.join(user_map.get(p.created_by or '', ('', '')))}".lower()
        ]

    asset_dtos = []
    for a in filtered_assets[: max(1, min(300, limit))]:
        o = org_map.get(a.org_id or "")
        u_name, u_email = user_map.get(a.created_by or "", ("", ""))
        asset_dtos.append(
            {
                "id": a.id,
                "org_id": a.org_id or "",
                "org_name": o.name if o else "官方公共资产",
                "org_type": o.org_type if o else "platform",
                "created_by": a.created_by or "",
                "creator_name": u_name or ("平台内置" if a.org_id is None else ""),
                "creator_email": u_email,
                "kind": a.kind,
                "title": a.title or a.filename,
                "filename": a.filename,
                "category": a.category or "general",
                "size_bytes": int(a.size_bytes or 0),
                "size_mb": round((a.size_bytes or 0) / (1024 * 1024), 2),
                "width": a.width or 0,
                "height": a.height or 0,
                "source_type": a.source_type or "upload",
                "sync_status": a.sync_status or "local_only",
                "url": f"/api/v1/assets/{a.id}/content",
                "poster_url": f"/api/v1/assets/{a.poster_asset_id}/content" if a.poster_asset_id else "",
                "created_at": a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else "",
            }
        )

    prod_dtos = []
    for p in filtered_products[:100]:
        o = org_map.get(p.org_id or "")
        u_name, u_email = user_map.get(p.created_by or "", ("", ""))
        first_img = (p.image_asset_ids or [None])[0]
        prod_dtos.append(
            {
                "id": p.id,
                "org_id": p.org_id or "",
                "org_name": o.name if o else "官方平台",
                "org_type": o.org_type if o else "platform",
                "created_by": p.created_by or "",
                "creator_name": u_name,
                "creator_email": u_email,
                "name": p.name,
                "category": p.category,
                "market": p.market,
                "image_count": len(p.image_asset_ids or []),
                "cover_url": f"/api/v1/assets/{first_img}/content" if first_img else "",
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
            }
        )

    return {
        "summary": {
            "total_assets": len(all_assets),
            "total_products": len(all_products),
            "total_size_mb": round(total_bytes / (1024 * 1024), 2),
            "enterprise_assets": ent_cnt,
            "personal_assets": per_cnt,
            "platform_assets": plat_cnt,
        },
        "assets": asset_dtos,
        "products": prod_dtos,
    }


@router.delete("/assets/{asset_id}")
def admin_delete_global_asset(
    asset_id: str,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="素材不存在")
    fp = a.file_path
    poster_id = a.poster_asset_id
    oid = a.org_id
    label = a.title or a.filename
    db.delete(a)
    _log(db, actor.name, "平台资产审计", f"下架清理全平台素材「{label}」（{asset_id}，租户={oid or 'official'}）", org_id=oid)
    db.commit()
    still_used_assets = db.scalar(select(func.count(Asset.id)).where(Asset.file_path == fp)) or 0
    still_used_videos = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.file_path == fp)) or 0
    if still_used_assets == 0 and still_used_videos == 0 and fp and Path(fp).is_file():
        try:
            Path(fp).unlink(missing_ok=True)
        except Exception:
            pass
    if poster_id:
        poster_ref_assets = db.scalar(select(func.count(Asset.id)).where(Asset.poster_asset_id == poster_id)) or 0
        poster_ref_videos = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.poster_asset_id == poster_id)) or 0
        poster = db.get(Asset, poster_id) if (poster_ref_assets == 0 and poster_ref_videos == 0) else None
        if poster and poster.category == "poster":
            pp = poster.file_path
            db.delete(poster)
            db.commit()
            pp_used = (
                (db.scalar(select(func.count(Asset.id)).where(Asset.file_path == pp)) or 0)
                + (db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.file_path == pp)) or 0)
            )
            if pp_used == 0 and pp and Path(pp).is_file():
                try:
                    Path(pp).unlink(missing_ok=True)
                except Exception:
                    pass
    return {"ok": True, "id": asset_id}


# ==============================================================================
# Global Multi-Tenant Finished Videos Management & Safe Deletion (Super Admin)
# ==============================================================================
class AdminVideoBatchDeleteIn(BaseModel):
    video_ids: list[str] = Field(..., min_length=1, max_length=100)


def _safe_unlink_generated_file(file_path: str | None) -> tuple[bool, int]:
    """Unlink a local generated media file and return (deleted, freed_bytes)."""
    if not file_path:
        return False, 0
    fp_str = str(file_path)
    if "/.agents/" in fp_str or "/builtin/" in fp_str:
        return False, 0
    p = Path(fp_str)
    if not p.is_file():
        return False, 0
    try:
        sz = p.stat().st_size
    except Exception:
        sz = 0
    try:
        p.unlink(missing_ok=True)
        return True, sz
    except Exception:
        return False, 0


def _delete_video_record_safely(
    db: Session,
    v: VideoRecord,
    actor: User,
    *,
    audit_module: str = "平台视频管理",
) -> dict[str, Any]:
    """Delete a VideoRecord, unlink Task.final_video_id, and reclaim disk files only when unreferenced."""
    vid_id = v.id
    vid_name = v.name or vid_id
    oid = v.org_id
    fp = v.file_path
    poster_id = v.poster_asset_id

    linked_tasks = db.scalars(select(Task).where(Task.final_video_id == vid_id)).all()
    for t in linked_tasks:
        t.final_video_id = None

    db.delete(v)
    db.flush()

    freed_bytes = 0
    file_deleted = False
    if fp:
        rem_vids = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.file_path == fp)) or 0
        rem_assets = db.scalar(select(func.count(Asset.id)).where(Asset.file_path == fp)) or 0
        if rem_vids == 0 and rem_assets == 0:
            file_deleted, sz = _safe_unlink_generated_file(fp)
            freed_bytes += sz

    if poster_id:
        rem_pv = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.poster_asset_id == poster_id)) or 0
        rem_pa = db.scalar(select(func.count(Asset.id)).where(Asset.poster_asset_id == poster_id)) or 0
        if rem_pv == 0 and rem_pa == 0:
            poster = db.get(Asset, poster_id)
            if poster and poster.category == "poster":
                pp = poster.file_path
                db.delete(poster)
                db.flush()
                if pp:
                    pp_used = (
                        (db.scalar(select(func.count(Asset.id)).where(Asset.file_path == pp)) or 0)
                        + (db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.file_path == pp)) or 0)
                    )
                    if pp_used == 0:
                        _, psz = _safe_unlink_generated_file(pp)
                        freed_bytes += psz

    disk_note = f"释放 {round(freed_bytes / (1024 * 1024), 2)} MB" if file_deleted else "保留共享/缺失磁盘文件"
    _log(
        db,
        actor.name,
        audit_module,
        f"删除成品视频「{vid_name}」（{vid_id}，租户={oid or 'official'}，{disk_note}）",
        meta={"video_id": vid_id, "freed_bytes": freed_bytes, "file_deleted": file_deleted},
        org_id=oid,
    )
    return {
        "id": vid_id,
        "name": vid_name,
        "freed_bytes": freed_bytes,
        "file_deleted": file_deleted,
    }


@router.get("/videos")
def admin_list_global_videos(
    org_type: str | None = None,
    org_id: str | None = None,
    pipeline_type: str | None = None,
    starred_only: bool = False,
    q: str | None = None,
    limit: int = 200,
    _ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Platform super-admin global finished-video governance across all ToB enterprises & ToC users."""
    orgs = db.scalars(select(Organization)).all()
    org_map = {o.id: o for o in orgs}
    users = db.scalars(select(User)).all()
    user_map = {u.id: (u.name, u.email) for u in users}

    all_videos = db.scalars(select(VideoRecord).order_by(VideoRecord.created_at.desc())).all()
    task_ids = [v.task_id for v in all_videos if v.task_id and not v.created_by]
    task_owner_map: dict[str, str | None] = {}
    if task_ids:
        for tid, uid in db.execute(select(Task.id, Task.user_id).where(Task.id.in_(task_ids))).all():
            task_owner_map[tid] = uid

    total_bytes = sum(int(v.size_bytes or 0) for v in all_videos)
    ent_cnt = sum(1 for v in all_videos if (org_map.get(v.org_id or "") and org_map[v.org_id].org_type == "enterprise"))
    per_cnt = sum(1 for v in all_videos if (org_map.get(v.org_id or "") and org_map[v.org_id].org_type == "personal"))
    plat_cnt = len(all_videos) - ent_cnt - per_cnt
    viral_cnt = sum(1 for v in all_videos if v.starred)

    def _matches_tenant(target_oid: str | None) -> bool:
        if org_id and org_id != "all" and target_oid != org_id:
            return False
        if org_type and org_type != "all":
            o = org_map.get(target_oid or "")
            ot = o.org_type if o else "platform"
            if ot != org_type:
                return False
        return True

    filtered = [v for v in all_videos if _matches_tenant(v.org_id)]
    if pipeline_type and pipeline_type != "all":
        filtered = [v for v in filtered if v.pipeline_type == pipeline_type]
    if starred_only:
        filtered = [v for v in filtered if v.starred]
    if q and q.strip():
        needle = q.strip().lower()
        filtered = [
            v
            for v in filtered
            if needle
            in (
                f"{v.id} {v.task_id or ''} {v.name} {v.pipeline_type} {v.mode_label} {v.spec_summary} "
                f"{(org_map.get(v.org_id or '').name if v.org_id in org_map else '')} "
                f"{' '.join(user_map.get(v.created_by or task_owner_map.get(v.task_id or '') or '', ('', '')))}"
            ).lower()
        ]

    filtered_bytes = sum(int(v.size_bytes or 0) for v in filtered)
    capped = filtered[: max(1, min(500, limit))]
    items: list[dict[str, Any]] = []
    for v in capped:
        o = org_map.get(v.org_id or "")
        eff_uid = v.created_by or task_owner_map.get(v.task_id or "")
        u_name, u_email = user_map.get(eff_uid or "", ("", ""))
        p_obj = Path(v.file_path) if v.file_path else None
        file_exists = bool(p_obj and p_obj.is_file())
        size_b = int(v.size_bytes or 0)
        if size_b <= 0 and file_exists and p_obj is not None:
            try:
                size_b = p_obj.stat().st_size
            except Exception:
                size_b = 0
        items.append(
            {
                "id": v.id,
                "task_id": v.task_id or "",
                "org_id": v.org_id or "",
                "org_name": o.name if o else "官方平台",
                "org_type": o.org_type if o else "platform",
                "created_by": eff_uid or "",
                "creator_name": u_name or ("官方账号" if not v.org_id else ""),
                "creator_email": u_email,
                "name": v.name,
                "pipeline_type": v.pipeline_type,
                "mode_label": v.mode_label,
                "spec_summary": v.spec_summary,
                "version": int(v.version or 1),
                "starred": bool(v.starred),
                "publish_status": v.publish_status or "ready",
                "note": v.note or "",
                "size_bytes": size_b,
                "size_mb": round(size_b / (1024 * 1024), 2),
                "duration_ms": int(v.duration_ms or 0),
                "duration_sec": round((v.duration_ms or 0) / 1000.0, 1) if v.duration_ms else 0.0,
                "width": int(v.width or 0),
                "height": int(v.height or 0),
                "model_used": v.model_used or "",
                "total_cost_yuan": float(v.total_cost_yuan or 0),
                "file_exists": file_exists,
                "url": f"/api/v1/videos/{v.id}/content",
                "poster_url": f"/api/v1/assets/{v.poster_asset_id}/content" if v.poster_asset_id else "",
                "created_at": v.created_at.strftime("%Y-%m-%d %H:%M") if v.created_at else "",
            }
        )

    return {
        "summary": {
            "total_videos": len(all_videos),
            "total_size_mb": round(total_bytes / (1024 * 1024), 2),
            "enterprise_videos": ent_cnt,
            "personal_videos": per_cnt,
            "platform_videos": plat_cnt,
            "viral_videos": viral_cnt,
            "filtered_count": len(filtered),
            "filtered_size_mb": round(filtered_bytes / (1024 * 1024), 2),
        },
        "items": items,
    }


@router.delete("/videos/{video_id}")
def admin_delete_global_video(
    video_id: str,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Super-admin permanent deletion of a finished video across any tenant."""
    actor, _ = ctx
    v = db.get(VideoRecord, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="视频不存在")
    res = _delete_video_record_safely(db, v, actor)
    db.commit()
    return {
        "ok": True,
        "id": res["id"],
        "name": res["name"],
        "freed_bytes": res["freed_bytes"],
        "freed_mb": round(res["freed_bytes"] / (1024 * 1024), 2),
        "file_deleted": res["file_deleted"],
    }


@router.post("/videos/batch-delete")
def admin_batch_delete_global_videos(
    body: AdminVideoBatchDeleteIn,
    ctx: tuple[User, Role | None] = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """Super-admin batch deletion of finished videos across tenants."""
    actor, _ = ctx
    seen: set[str] = set()
    deleted_ids: list[str] = []
    not_found_ids: list[str] = []
    total_freed = 0
    for raw_id in body.video_ids:
        vid_id = (raw_id or "").strip()
        if not vid_id or vid_id in seen:
            continue
        seen.add(vid_id)
        v = db.get(VideoRecord, vid_id)
        if not v:
            not_found_ids.append(vid_id)
            continue
        res = _delete_video_record_safely(db, v, actor)
        deleted_ids.append(vid_id)
        total_freed += int(res["freed_bytes"] or 0)
    if not deleted_ids:
        raise HTTPException(status_code=404, detail="未找到可删除的视频记录")
    db.commit()
    return {
        "ok": True,
        "deleted_count": len(deleted_ids),
        "deleted_ids": deleted_ids,
        "not_found_ids": not_found_ids,
        "freed_bytes": total_freed,
        "freed_mb": round(total_freed / (1024 * 1024), 2),
    }
