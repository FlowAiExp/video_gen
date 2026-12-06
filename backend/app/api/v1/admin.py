"""Enterprise Admin Console APIs: Overview, Modules/Specs, 4.1 Model/Tools, 4.2 Pipeline Bindings, YY Plaza Sync, RBAC & Audit."""
from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.database import get_db
from app.core.security import encrypt_secret, hash_password, mask_secret
from app.models.entities import (
    AuditLog,
    ModelTool,
    PipelineBinding,
    PlatformConfig,
    Role,
    Task,
    TaskStep,
    User,
    VideoRecord,
    YYModelCatalog,
    new_id,
)
from app.providers.llm_client import test_llm_connection
from app.providers.registry import get_tool
from app.providers.yy_client import YingyueVideoClient, sync_yy_plaza_to_db

router = APIRouter(prefix="/admin", tags=["admin"])


def _log(db: Session, actor: str, module: str, detail: str, meta: dict[str, Any] | None = None) -> None:
    db.add(AuditLog(actor=actor, module=module, detail=detail, meta=meta or {}, ok=True))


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
def admin_overview(db: Session = Depends(get_db)):
    users = db.scalars(select(User)).all()
    active_users = sum(1 for u in users if u.status == "active")
    tasks = db.scalars(select(Task)).all()
    total_tasks = len(tasks)
    done_tasks = sum(1 for t in tasks if t.status == "completed")
    running_tasks = sum(1 for t in tasks if t.status in {"queued", "running"})
    failed_tasks = sum(1 for t in tasks if t.status == "failed")
    total_cost_yuan = float(sum(Decimal(str(t.total_cost_yuan or 0)) for t in tasks))
    videos_count = db.scalar(select(func.count(VideoRecord.id))) or 0

    tools = db.scalars(select(ModelTool)).all()
    enabled_tools = sum(1 for t in tools if t.enabled)
    bindings = db.scalars(select(PipelineBinding)).all()
    cfg_mods = db.get(PlatformConfig, "modules")
    live_mods = sum(1 for m in (cfg_mods.value if cfg_mods else []) if m.get("status") == "live")

    # Queue runtime counts
    queue_stats = {}
    for q in ("llm_queue", "image_queue", "video_queue", "render_queue"):
        active_q = db.scalar(select(func.count(TaskStep.id)).where(TaskStep.queue_name == q, TaskStep.status == "running")) or 0
        pending_q = db.scalar(select(func.count(TaskStep.id)).where(TaskStep.queue_name == q, TaskStep.status == "pending")) or 0
        queue_stats[q] = {"running": active_q, "pending": pending_q}

    recent_audits = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(6)).all()
    return {
        "kpis": {
            "active_users": active_users,
            "total_users": len(users),
            "total_tasks": total_tasks,
            "completed_tasks": done_tasks,
            "running_tasks": running_tasks,
            "failed_tasks": failed_tasks,
            "success_rate": round((done_tasks / max(1, done_tasks + failed_tasks)) * 100, 1) if (done_tasks + failed_tasks) else 100.0,
            "total_cost_yuan": round(total_cost_yuan, 4),
            "videos_count": videos_count,
            "enabled_tools": enabled_tools,
            "total_tools": len(tools),
            "live_modules": live_mods,
            "pipeline_bindings_count": len(bindings),
        },
        "queue_stats": queue_stats,
        "recent_audits": [
            {"id": a.id, "time": a.created_at.strftime("%Y-%m-%d %H:%M"), "actor": a.actor, "module": a.module, "detail": a.detail, "ok": a.ok}
            for a in recent_audits
        ],
    }


@router.get("/config")
def get_all_admin_configs(db: Session = Depends(get_db)):
    rows = db.scalars(select(PlatformConfig)).all()
    return {r.key: r.value for r in rows}


class ConfigPutBody(BaseModel):
    value: Any
    audit_detail: str = ""


@router.put("/config/{key}")
def put_admin_config(
    key: str,
    body: ConfigPutBody,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    row = db.get(PlatformConfig, key)
    if row:
        row.value = body.value
        row.updated_by = user.name
    else:
        db.add(PlatformConfig(key=key, value=body.value, updated_by=user.name))
    _log(db, user.name, "功能配置", body.audit_detail or f"更新平台动态配置：{key}")
    db.commit()
    return {"ok": True, "key": key, "value": body.value}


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
def list_model_tools(db: Session = Depends(get_db)):
    rows = db.scalars(select(ModelTool).order_by(ModelTool.sort_order.asc(), ModelTool.code.asc())).all()
    return {"items": [_tool_dto(t) for t in rows]}


@router.post("/model-tools")
def create_model_tool(
    body: ModelToolUpsert,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
def test_model_tool(code: str, db: Session = Depends(get_db)):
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
        return {"ok": bool(tool.api_key and tool.base_url), "code": code, "message": "凭证与 URL 格式校验通过"}
    except Exception as exc:
        return {"ok": False, "code": code, "error": str(exc)}


@router.get("/yy-catalog")
def list_yy_catalog(db: Session = Depends(get_db)):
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
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
def list_pipeline_bindings(db: Session = Depends(get_db)):
    rows = db.scalars(select(PipelineBinding).order_by(PipelineBinding.pipeline_type, PipelineBinding.step_order)).all()
    return {"items": [_binding_dto(b) for b in rows]}


@router.put("/pipeline-bindings/{pipeline_type}/{step_key}")
def update_pipeline_binding(
    pipeline_type: str,
    step_key: str,
    body: BindingUpdate,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
# RBAC Users, Roles & Audit Logs
# ==============================================================================
class UserCreateIn(BaseModel):
    name: str
    email: str
    password: str = "FlowAI@2026"
    department: str = "跨境电商运营组"
    role_id: str = "creator"
    monthly_quota_credits: int = 800


class UserPatchIn(BaseModel):
    role_id: str | None = None
    monthly_quota_credits: int | None = None
    status: str | None = None


class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: list[str] = Field(default_factory=list)


@router.get("/users")
def list_users(db: Session = Depends(get_db)):
    rows = db.scalars(select(User).order_by(User.created_at.asc())).all()
    return {
        "items": [
            {
                "id": u.id, "name": u.name, "email": u.email, "department": u.department,
                "role_id": u.role_id, "quota": u.monthly_quota_credits, "used": u.used_credits,
                "status": u.status,
                "last_active": u.last_active_at.strftime("%Y-%m-%d %H:%M") if u.last_active_at else "未登录",
            }
            for u in rows
        ]
    }


@router.post("/users")
def create_user(
    body: UserCreateIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    email = body.email.strip().lower()
    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="邮箱已存在")
    u = User(
        id=new_id("usr"), name=body.name.strip(), email=email,
        password_hash=hash_password(body.password), department=body.department,
        role_id=body.role_id, monthly_quota_credits=body.monthly_quota_credits, status="active",
    )
    db.add(u)
    _log(db, actor.name, "账号管理", f"新增成员账号：{u.name} ({u.email})，角色={u.role_id}，配额={u.monthly_quota_credits}")
    db.commit()
    return {"id": u.id, "name": u.name, "email": u.email, "role_id": u.role_id}


@router.patch("/users/{user_id}")
def patch_user(
    user_id: str,
    body: UserPatchIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="成员不存在")
    if body.role_id is not None:
        u.role_id = body.role_id
    if body.monthly_quota_credits is not None:
        u.monthly_quota_credits = max(0, body.monthly_quota_credits)
    if body.status in {"active", "disabled"}:
        u.status = body.status
    _log(db, actor.name, "账号管理", f"更新成员「{u.name}」：role={u.role_id}, quota={u.monthly_quota_credits}, status={u.status}")
    db.commit()
    return {"ok": True, "id": u.id}


@router.get("/roles")
def list_roles(db: Session = Depends(get_db)):
    rows = db.scalars(select(Role).order_by(Role.is_system.desc(), Role.created_at.asc())).all()
    return {
        "items": [
            {"id": r.id, "name": r.name, "description": r.description, "is_system": r.is_system, "permissions": r.permissions or []}
            for r in rows
        ]
    }


@router.post("/roles")
def create_role(
    body: RoleIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    rid = new_id("role")
    r = Role(id=rid, name=body.name.strip(), description=body.description.strip(), is_system=False, permissions=body.permissions)
    db.add(r)
    _log(db, actor.name, "角色权限", f"新建自定义角色「{r.name}」（{len(r.permissions)} 项权限）")
    db.commit()
    return {"id": r.id, "name": r.name, "permissions": r.permissions}


@router.put("/roles/{role_id}")
def update_role(
    role_id: str,
    body: RoleIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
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
    _log(db, actor.name, "角色权限", f"更新角色「{r.name}」权限矩阵（{len(r.permissions)} 项）")
    db.commit()
    return {"id": r.id, "name": r.name, "permissions": r.permissions}


@router.delete("/roles/{role_id}")
def delete_role(
    role_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor, _ = ctx
    r = db.get(Role, role_id)
    if not r or r.is_system:
        raise HTTPException(status_code=400, detail="系统预置角色不可删除")
    db.delete(r)
    _log(db, actor.name, "角色权限", f"删除自定义角色：{r.name}")
    db.commit()
    return {"ok": True}


@router.get("/audit-logs")
def list_audit_logs(module: str | None = None, limit: int = 100, db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(limit, 500))
    if module and module != "all":
        stmt = stmt.where(AuditLog.module == module)
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {"id": a.id, "time": a.created_at.strftime("%Y-%m-%d %H:%M:%S"), "actor": a.actor, "module": a.module, "detail": a.detail, "ok": a.ok}
            for a in rows
        ]
    }


@router.get("/audit-logs/export")
def export_audit_csv(db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(1000)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ID", "操作时间", "操作人", "变更模块", "操作详情", "状态"])
    for a in rows:
        w.writerow([a.id, a.created_at.isoformat(), a.actor, a.module, a.detail, "成功" if a.ok else "失败"])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="flowai_audit_logs.csv"'},
    )
