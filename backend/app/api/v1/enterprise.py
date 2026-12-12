"""Dedicated ToB Enterprise Admin Portal APIs (/api/v1/enterprise/*).

Architecturally isolated from Platform Super-Admin APIs:
- Strictly scoped to the authenticated enterprise admin's own `org_id`.
- Physically strips ALL internal platform data (¥ procurement cost, model IDs,
  Celery queues, raw JSONB step contracts, raw stack traces, other tenants).
- Gives enterprise admins exactly what they need: org overview, credit pool,
  member allocation/quota/password/status, team videos & tasks progress,
  role capability guide, org profile, and org-scoped audit logs.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth import (
    is_org_admin,
    is_platform_admin,
    require_org_or_platform_admin,
)
from app.core.database import get_db
from app.core.security import (
    hash_password,
    sanitize_text,
    validate_email,
    validate_password_strength,
)
from app.models.entities import (
    Asset,
    AuditLog,
    Organization,
    Product,
    Role,
    Task,
    TaskStep,
    User,
    VideoRecord,
    new_id,
    utc_now,
)

router = APIRouter(prefix="/enterprise", tags=["enterprise"])

ENTERPRISE_ASSIGNABLE_ROLES = {"ops_lead", "creator", "buyer", "viewer"}

_INTERNAL_MODEL_RE = re.compile(r"seedance|magi|haomao|stable_v3|dynamic_attr|doubao|gemini|deepseek", re.I)

MODE_LABELS_ZH = {
    "sofa_studio": "沙发广告生成",
    "sofa_replicate": "沙发爆款复刻",
    "video_replicate": "视频复刻",
    "drama_commerce": "剧情带货",
    "ugc_seeding": "UGC 种草",
    "anchor_lean": "口播带货",
    "img2vid": "图生视频",
    "design_product_set": "商品套图",
    "design_aplus": "亚马逊 A+",
}
DESIGN_PIPELINES = {"design_product_set", "design_aplus"}


def _extract_design_images_by_task(db: Session, task_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not task_ids:
        return {}
    steps = db.scalars(
        select(TaskStep)
        .where(
            TaskStep.task_id.in_(task_ids),
            TaskStep.step_key.in_(["ds_step3_generate", "aplus_step3_generate"]),
        )
        .order_by(TaskStep.attempt_no.desc())
    ).all()
    latest: dict[str, TaskStep] = {}
    for st in steps:
        if st.task_id not in latest:
            latest[st.task_id] = st
    out: dict[str, list[dict[str, Any]]] = {}
    for tid, st in latest.items():
        items = (st.output_contract or {}).get("items") or []
        imgs = []
        for it in items:
            if not isinstance(it, dict):
                continue
            aid = it.get("asset_id")
            if it.get("status") != "succeeded" or not aid:
                continue
            imgs.append(
                {
                    "id": it.get("id") or aid,
                    "asset_id": aid,
                    "url": it.get("url") or f"/api/v1/assets/{aid}/content",
                    "slot_label": it.get("slot_label") or "",
                    "width": int(it.get("width") or 0),
                    "height": int(it.get("height") or 0),
                    "excluded": bool(it.get("excluded")),
                }
            )
        out[tid] = imgs
    return out


def _clean_spec_for_enterprise(spec: str | None) -> str:
    parts = [p.strip() for p in str(spec or "").split("·") if p.strip()]
    return " · ".join(p for p in parts if not _INTERNAL_MODEL_RE.search(p))


def _resolve_target_org(
    db: Session,
    actor: User,
    actor_role: Role | None,
    requested_org_id: str | None = None,
) -> Organization:
    """Enterprise admins are locked to their own org; super_admin may optionally preview any org."""
    if is_platform_admin(actor, actor_role) and requested_org_id:
        org = db.get(Organization, requested_org_id)
    else:
        org = db.get(Organization, actor.org_id) if actor.org_id else None
    if not org:
        raise HTTPException(status_code=404, detail="未找到所属企业空间")
    return org


def _task_duration_sec(t: Task) -> float:
    now = utc_now()
    if not t.created_at:
        return 0.0
    if t.status in {"completed", "failed", "cancelled"}:
        end_ts = t.completed_at or t.updated_at or t.created_at
    else:
        end_ts = now
    try:
        return round(max(0.0, (end_ts - t.created_at).total_seconds()), 1)
    except Exception:
        return 0.0


def _log_org(db: Session, org_id: str, actor: str, module: str, detail: str) -> None:
    db.add(AuditLog(org_id=org_id, actor=actor, module=module, detail=detail, meta={}, ok=True))


# ==============================================================================
# 1. Enterprise Overview & Member Contribution Leaderboard
# ==============================================================================
@router.get("/overview")
def enterprise_overview(
    org_id: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)

    members = db.scalars(select(User).where(User.org_id == org.id).order_by(User.created_at.asc())).all()
    tasks = db.scalars(select(Task).where(Task.org_id == org.id).order_by(Task.created_at.desc())).all()
    videos_count = db.scalar(select(func.count(VideoRecord.id)).where(VideoRecord.org_id == org.id)) or 0
    products_count = db.scalar(select(func.count(Product.id)).where(Product.org_id == org.id)) or 0
    org_assets = db.scalars(select(Asset).where(Asset.org_id == org.id, Asset.category != "poster")).all()
    recent_audits = db.scalars(
        select(AuditLog).where(AuditLog.org_id == org.id).order_by(AuditLog.created_at.desc()).limit(8)
    ).all()

    roles_map = {r.id: r.name for r in db.scalars(select(Role)).all()}
    active_members = sum(1 for m in members if m.status == "active")
    running_tasks = sum(1 for t in tasks if t.status in {"queued", "running"})
    paused_tasks = sum(1 for t in tasks if t.status == "paused")
    completed_tasks = sum(1 for t in tasks if t.status == "completed")
    failed_tasks = sum(1 for t in tasks if t.status == "failed")
    design_tasks_total = sum(1 for t in tasks if t.pipeline_type in DESIGN_PIPELINES)
    video_tasks_total = len(tasks) - design_tasks_total
    design_images_count = sum(1 for a in org_assets if a.category == "design_output")
    total_storage_bytes = sum(int(a.size_bytes or 0) for a in org_assets)
    storage_limit_mb = (50 if org.org_type == "enterprise" else 2) * 1024

    assets_by_user: dict[str, dict[str, int]] = {}
    for a in org_assets:
        uid = a.created_by or ""
        if uid:
            ab = assets_by_user.setdefault(uid, {"count": 0, "bytes": 0})
            ab["count"] += 1
            ab["bytes"] += int(a.size_bytes or 0)

    # Pipeline business breakdown (no internal cost or model names)
    mode_breakdown: dict[str, int] = {}
    tasks_by_user: dict[str, dict[str, int]] = {}
    for t in tasks:
        lbl = MODE_LABELS_ZH.get(t.pipeline_type, t.mode_label or "商业视频")
        mode_breakdown[lbl] = mode_breakdown.get(lbl, 0) + 1
        uid = t.user_id or ""
        if uid:
            b = tasks_by_user.setdefault(uid, {"total": 0, "completed": 0, "failed": 0, "video": 0, "design": 0})
            b["total"] += 1
            if t.pipeline_type in DESIGN_PIPELINES:
                b["design"] += 1
            else:
                b["video"] += 1
            if t.status == "completed":
                b["completed"] += 1
            elif t.status == "failed":
                b["failed"] += 1

    member_board = []
    for m in members:
        tb = tasks_by_user.get(m.id, {})
        ab = assets_by_user.get(m.id, {})
        quota = int(m.monthly_quota_credits or 0)
        used = int(m.used_credits or 0)
        q_pct = round((used / quota) * 100, 1) if quota > 0 else 0.0
        member_board.append(
            {
                "id": m.id,
                "name": m.name,
                "email": m.email,
                "department": m.department,
                "role_name": roles_map.get(m.role_id, m.role_id),
                "status": m.status,
                "tasks_total": tb.get("total", 0),
                "tasks_completed": tb.get("completed", 0),
                "video_tasks": tb.get("video", 0),
                "design_tasks": tb.get("design", 0),
                "assets_count": ab.get("count", 0),
                "storage_mb": round(ab.get("bytes", 0) / (1024 * 1024), 2),
                "used_credits": used,
                "quota_credits": quota,
                "quota_pct": q_pct,
                "abuse_alert": q_pct >= 80.0 or tb.get("failed", 0) >= 5,
            }
        )
    member_board.sort(key=lambda x: (x["used_credits"], x["tasks_total"]), reverse=True)

    org_quota = int(org.monthly_quota_credits or 0)
    org_used = int(org.used_credits or 0)
    return {
        "organization": {
            "id": org.id,
            "name": org.name,
            "org_type": org.org_type,
            "industry": org.industry,
            "contact_name": org.contact_name,
            "contact_phone": org.contact_phone,
            "monthly_quota_credits": org_quota,
            "used_credits": org_used,
            "remaining_credits": max(0, org_quota - org_used),
            "max_members": int(org.max_members or 20),
            "status": org.status,
            "created_at": org.created_at.strftime("%Y-%m-%d") if org.created_at else "",
        },
        "kpis": {
            "active_members": active_members,
            "total_members": len(members),
            "max_members": int(org.max_members or 20),
            "remaining_seats": max(0, int(org.max_members or 20) - len(members)),
            "total_tasks": len(tasks),
            "video_tasks": video_tasks_total,
            "design_tasks": design_tasks_total,
            "design_images_count": design_images_count,
            "running_tasks": running_tasks,
            "paused_tasks": paused_tasks,
            "completed_tasks": completed_tasks,
            "success_rate": round((completed_tasks / max(1, completed_tasks + failed_tasks)) * 100, 1)
            if (completed_tasks + failed_tasks)
            else 100.0,
            "videos_count": int(videos_count),
            "products_count": int(products_count),
            "assets_count": len(org_assets),
            "storage_mb": round(total_storage_bytes / (1024 * 1024), 2),
            "storage_limit_mb": storage_limit_mb,
            "mode_breakdown": mode_breakdown,
        },
        "member_leaderboard": member_board[:20],
        "recent_audits": [
            {
                "id": a.id,
                "time": a.created_at.strftime("%Y-%m-%d %H:%M"),
                "actor": a.actor,
                "module": a.module,
                "detail": a.detail,
            }
            for a in recent_audits
        ],
    }


# ==============================================================================
# 2. Enterprise Profile Self-Service (Org Name / Industry / Contact Only)
# ==============================================================================
class EnterpriseProfilePatch(BaseModel):
    name: str | None = None
    industry: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None


@router.patch("/profile")
def update_enterprise_profile(
    body: EnterpriseProfilePatch,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role)
    if body.name is not None:
        clean_name = sanitize_text(body.name, 120)
        if len(clean_name) < 2:
            raise HTTPException(status_code=400, detail="企业名称至少需要 2 个字符")
        org.name = clean_name
    if body.industry is not None:
        org.industry = sanitize_text(body.industry, 80)
    if body.contact_name is not None:
        org.contact_name = sanitize_text(body.contact_name, 60)
    if body.contact_phone is not None:
        org.contact_phone = sanitize_text(body.contact_phone, 32)

    _log_org(db, org.id, actor.name, "企业资料", f"更新企业资料：{org.name}（行业：{org.industry}）")
    db.commit()
    return {
        "ok": True,
        "organization": {
            "id": org.id,
            "name": org.name,
            "industry": org.industry,
            "contact_name": org.contact_name,
            "contact_phone": org.contact_phone,
        },
    }


# ==============================================================================
# 3. Enterprise Member Allocation & Account Lifecycle (Strictly Scoped to Org)
# ==============================================================================
class MemberCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    department: str = Field(default="运营创作组", max_length=80)
    phone: str = Field(default="", max_length=32)
    role_id: str = "creator"
    monthly_quota_credits: int = 500


class MemberPatchIn(BaseModel):
    name: str | None = None
    department: str | None = None
    phone: str | None = None
    role_id: str | None = None
    monthly_quota_credits: int | None = None
    status: str | None = None
    password: str | None = None


@router.get("/members")
def list_enterprise_members(
    org_id: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)
    members = db.scalars(select(User).where(User.org_id == org.id).order_by(User.created_at.asc())).all()
    roles_map = {r.id: r.name for r in db.scalars(select(Role)).all()}

    tasks = db.scalars(select(Task).where(Task.org_id == org.id)).all()
    assets = db.scalars(select(Asset).where(Asset.org_id == org.id, Asset.category != "poster")).all()
    t_map: dict[str, dict[str, int]] = {}
    for t in tasks:
        uid = t.user_id or ""
        if uid:
            b = t_map.setdefault(uid, {"video": 0, "design": 0, "failed": 0})
            if t.pipeline_type in DESIGN_PIPELINES:
                b["design"] += 1
            else:
                b["video"] += 1
            if t.status == "failed":
                b["failed"] += 1
    a_map: dict[str, dict[str, int]] = {}
    for a in assets:
        uid = a.created_by or ""
        if uid:
            ab = a_map.setdefault(uid, {"count": 0, "bytes": 0})
            ab["count"] += 1
            ab["bytes"] += int(a.size_bytes or 0)

    items = []
    for u in members:
        quota = int(u.monthly_quota_credits or 0)
        used = int(u.used_credits or 0)
        q_pct = round((used / quota) * 100, 1) if quota > 0 else 0.0
        tb = t_map.get(u.id, {})
        ab = a_map.get(u.id, {})
        items.append(
            {
                "id": u.id,
                "name": u.name,
                "email": u.email,
                "phone": u.phone or "",
                "department": u.department,
                "role_id": u.role_id,
                "role_name": roles_map.get(u.role_id, u.role_id),
                "quota": quota,
                "used": used,
                "remaining": max(0, quota - used),
                "quota_pct": q_pct,
                "video_tasks": tb.get("video", 0),
                "design_tasks": tb.get("design", 0),
                "assets_count": ab.get("count", 0),
                "storage_mb": round(ab.get("bytes", 0) / (1024 * 1024), 2),
                "abuse_alert": q_pct >= 80.0 or tb.get("failed", 0) >= 5,
                "status": u.status,
                "is_self": u.id == actor.id,
                "is_org_owner": u.role_id in {"org_admin", "super_admin"},
                "last_active": u.last_active_at.strftime("%Y-%m-%d %H:%M") if u.last_active_at else "尚未登录",
                "created_at": u.created_at.strftime("%Y-%m-%d") if u.created_at else "",
            }
        )
    return {
        "max_members": int(org.max_members or 20),
        "org_quota_credits": int(org.monthly_quota_credits or 0),
        "items": items,
    }


@router.post("/members")
def allocate_enterprise_member(
    body: MemberCreateIn,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role)

    email = body.email.strip().lower()
    if not validate_email(email):
        raise HTTPException(status_code=400, detail="请输入有效的员工邮箱地址")
    pwd_err = validate_password_strength(body.password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)
    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="该邮箱已被占用，请更换其他邮箱")

    role_id = (body.role_id or "creator").strip()
    if role_id not in ENTERPRISE_ASSIGNABLE_ROLES:
        raise HTTPException(status_code=403, detail="企业内仅可分配：运营主管、视频编导、广告投手或外部审片角色")

    cur_cnt = db.scalar(select(func.count(User.id)).where(User.org_id == org.id)) or 0
    if cur_cnt >= int(org.max_members or 20):
        raise HTTPException(
            status_code=403,
            detail=f"企业成员席位已满（{cur_cnt}/{org.max_members}），如需扩容请联系商务支持",
        )

    quota = max(0, int(body.monthly_quota_credits or 0))
    if org.monthly_quota_credits > 0 and quota > org.monthly_quota_credits:
        quota = int(org.monthly_quota_credits)

    u = User(
        id=new_id("usr"),
        org_id=org.id,
        name=sanitize_text(body.name, 60),
        email=email,
        phone=sanitize_text(body.phone, 32),
        password_hash=hash_password(body.password),
        department=sanitize_text(body.department or "运营创作组", 80),
        role_id=role_id,
        monthly_quota_credits=quota,
        used_credits=0,
        status="active",
        token_version=1,
    )
    db.add(u)
    _log_org(
        db,
        org.id,
        actor.name,
        "成员账号分配",
        f"分配新成员账号：{u.name} ({u.email})，部门={u.department}，角色={role_id}，月配额={quota}点",
    )
    db.commit()
    return {"ok": True, "id": u.id, "name": u.name, "email": u.email, "role_id": u.role_id, "quota": quota}


@router.patch("/members/{member_id}")
def update_enterprise_member(
    member_id: str,
    body: MemberPatchIn,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role)
    u = db.get(User, member_id)
    if not u or u.org_id != org.id:
        raise HTTPException(status_code=403, detail="无权操作非本企业的成员账号")
    if u.role_id == "super_admin" and not is_platform_admin(actor, actor_role):
        raise HTTPException(status_code=403, detail="无权修改平台管理员账号")
    if u.id == actor.id and body.status == "disabled":
        raise HTTPException(status_code=400, detail="不能禁用自己的企业管理员账号")

    revoke = False
    if body.name is not None and body.name.strip():
        u.name = sanitize_text(body.name, 60)
    if body.department is not None:
        u.department = sanitize_text(body.department, 80)
    if body.phone is not None:
        u.phone = sanitize_text(body.phone, 32)
    if body.role_id is not None and body.role_id != u.role_id:
        if u.id == actor.id or u.role_id in {"org_admin", "super_admin"}:
            raise HTTPException(status_code=400, detail="企业管理员角色不可变更")
        if body.role_id not in ENTERPRISE_ASSIGNABLE_ROLES:
            raise HTTPException(status_code=403, detail="不可分配该角色")
        u.role_id = body.role_id
        revoke = True
    if body.monthly_quota_credits is not None:
        quota = max(0, int(body.monthly_quota_credits))
        if org.monthly_quota_credits > 0 and quota > org.monthly_quota_credits:
            quota = int(org.monthly_quota_credits)
        u.monthly_quota_credits = quota
    if body.status in {"active", "disabled"} and body.status != u.status:
        u.status = body.status
        if body.status == "disabled":
            revoke = True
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
        revoke = True
    if revoke:
        u.token_version = int(u.token_version or 1) + 1

    _log_org(
        db,
        org.id,
        actor.name,
        "成员账号管理",
        f"更新成员「{u.name}」：角色={u.role_id}，配额={u.monthly_quota_credits}点，状态={u.status}" + ("（已强制下线重登）" if revoke else ""),
    )
    db.commit()
    return {"ok": True, "id": u.id}


# ==============================================================================
# 4. Sanitized Team Work & Videos Board (ZERO Internal Models / Cost / Logs)
# ==============================================================================
@router.get("/work")
def list_enterprise_work(
    member_id: str | None = None,
    status: str | None = None,
    mode: str | None = None,
    kind: str | None = None,
    org_id: str | None = None,
    limit: int = 80,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    """Business-only view of team video + design tasks & outputs (strictly sanitized)."""
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)

    stmt = select(Task).where(Task.org_id == org.id).order_by(Task.created_at.desc())
    if member_id and member_id != "all":
        stmt = stmt.where(Task.user_id == member_id)
    if status and status != "all":
        if status == "active":
            stmt = stmt.where(Task.status.in_(["queued", "running"]))
        else:
            stmt = stmt.where(Task.status == status)
    if kind == "design":
        stmt = stmt.where(Task.pipeline_type.in_(list(DESIGN_PIPELINES)))
    elif kind == "video":
        stmt = stmt.where(Task.pipeline_type.notin_(list(DESIGN_PIPELINES)))
    if mode and mode != "all":
        stmt = stmt.where(Task.pipeline_type == mode)

    tasks = db.scalars(stmt.limit(max(1, min(200, limit)))).all()
    members_map = {
        u.id: {"name": u.name, "department": u.department}
        for u in db.scalars(select(User).where(User.org_id == org.id)).all()
    }
    task_ids = [t.id for t in tasks]
    vid_by_task: dict[str, VideoRecord] = {}
    if task_ids:
        for v in db.scalars(select(VideoRecord).where(VideoRecord.task_id.in_(task_ids)).order_by(VideoRecord.created_at.desc())).all():
            if v.task_id and v.task_id not in vid_by_task:
                vid_by_task[v.task_id] = v
    design_tids = [t.id for t in tasks if t.pipeline_type in DESIGN_PIPELINES]
    design_imgs_by_task = _extract_design_images_by_task(db, design_tids)

    items = []
    for t in tasks:
        snap = t.input_snapshot or {}
        is_design = t.pipeline_type in DESIGN_PIPELINES
        d_imgs = design_imgs_by_task.get(t.id, []) if is_design else []
        vid = None if is_design else (db.get(VideoRecord, t.final_video_id) if t.final_video_id else vid_by_task.get(t.id))
        cover_url = ""
        if is_design and d_imgs:
            cover_url = next((im["url"] for im in d_imgs if not im.get("excluded")), d_imgs[0]["url"])
        if not cover_url:
            cover_aid = (vid.poster_asset_id if vid and vid.poster_asset_id else None) or (snap.get("image_asset_ids") or [None])[0]
            cover_url = f"/api/v1/assets/{cover_aid}/content" if cover_aid else ""
        owner = members_map.get(t.user_id or "", {"name": "团队成员", "department": ""})
        items.append(
            {
                "id": t.id,
                "name": t.name,
                "kind": "design" if is_design else "video",
                "mode_label": MODE_LABELS_ZH.get(t.pipeline_type, t.mode_label),
                "pipeline_type": t.pipeline_type,
                "status": t.status,
                "progress": t.progress,
                "version": t.version,
                "spec_summary": _clean_spec_for_enterprise(t.spec_summary),
                "credits_cost": int(t.credits_cost or 0),
                "duration_sec": _task_duration_sec(t),
                "cover_url": cover_url,
                "owner_id": t.user_id or "",
                "owner_name": owner["name"],
                "owner_department": owner["department"],
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else "",
                "design_images": d_imgs,
                "design_images_count": len([im for im in d_imgs if not im.get("excluded")]),
                "video": (
                    {
                        "id": vid.id,
                        "url": f"/api/v1/videos/{vid.id}/content",
                        "poster_url": f"/api/v1/assets/{vid.poster_asset_id}/content" if vid.poster_asset_id else "",
                        "duration_sec": round((vid.duration_ms or 0) / 1000.0, 1),
                        "publish_status": vid.publish_status,
                        "note": vid.note,
                    }
                    if vid
                    else None
                ),
            }
        )
    return {"items": items}


# ==============================================================================
# 4.5 Enterprise Assets, SKUs & Storage Audit (Catch Resource Abuse / Cleanup)
# ==============================================================================
@router.get("/assets")
def list_enterprise_assets(
    member_id: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    org_id: str | None = None,
    limit: int = 150,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    """Full visibility into all assets & SKUs created by members within this enterprise."""
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)

    members = db.scalars(select(User).where(User.org_id == org.id)).all()
    m_map = {m.id: {"name": m.name, "department": m.department} for m in members}

    all_org_assets = db.scalars(
        select(Asset)
        .where(Asset.org_id == org.id, Asset.category != "poster")
        .order_by(Asset.created_at.desc())
    ).all()
    all_org_products = db.scalars(
        select(Product).where(Product.org_id == org.id).order_by(Product.updated_at.desc())
    ).all()

    total_bytes = sum(int(a.size_bytes or 0) for a in all_org_assets)
    limit_mb = (50 if org.org_type == "enterprise" else 2) * 1024
    used_mb = round(total_bytes / (1024 * 1024), 2)

    by_member_acc: dict[str, dict[str, Any]] = {
        m.id: {"id": m.id, "name": m.name, "department": m.department, "assets_count": 0, "products_count": 0, "bytes": 0}
        for m in members
    }
    for a in all_org_assets:
        uid = a.created_by or ""
        if uid in by_member_acc:
            by_member_acc[uid]["assets_count"] += 1
            by_member_acc[uid]["bytes"] += int(a.size_bytes or 0)
    for p in all_org_products:
        uid = p.created_by or ""
        if uid in by_member_acc:
            by_member_acc[uid]["products_count"] += 1
    by_member = [
        {**v, "storage_mb": round(v["bytes"] / (1024 * 1024), 2)}
        for v in by_member_acc.values()
    ]
    by_member.sort(key=lambda x: (x["bytes"], x["assets_count"]), reverse=True)

    filtered_assets = all_org_assets
    filtered_products = all_org_products
    if member_id and member_id != "all":
        filtered_assets = [a for a in filtered_assets if a.created_by == member_id]
        filtered_products = [p for p in filtered_products if p.created_by == member_id]
    if kind and kind not in {"all", "product"}:
        filtered_assets = [a for a in filtered_assets if a.kind == kind]
    if q and q.strip():
        needle = q.strip().lower()
        filtered_assets = [
            a for a in filtered_assets
            if needle in f"{a.title} {a.filename} {a.category} {m_map.get(a.created_by or '', {}).get('name', '')}".lower()
        ]
        filtered_products = [
            p for p in filtered_products
            if needle in f"{p.name} {p.category} {p.market} {m_map.get(p.created_by or '', {}).get('name', '')}".lower()
        ]

    asset_dtos = [
        {
            "id": a.id,
            "kind": a.kind,
            "title": a.title or a.filename,
            "filename": a.filename,
            "category": a.category or "general",
            "size_bytes": int(a.size_bytes or 0),
            "size_mb": round((a.size_bytes or 0) / (1024 * 1024), 2),
            "width": a.width or 0,
            "height": a.height or 0,
            "duration_ms": a.duration_ms or 0,
            "source_type": a.source_type or "upload",
            "url": f"/api/v1/assets/{a.id}/content",
            "poster_url": f"/api/v1/assets/{a.poster_asset_id}/content" if a.poster_asset_id else "",
            "created_by": a.created_by or "",
            "creator_name": m_map.get(a.created_by or "", {}).get("name", "团队成员"),
            "creator_department": m_map.get(a.created_by or "", {}).get("department", ""),
            "created_at": a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else "",
        }
        for a in filtered_assets[: max(1, min(300, limit))]
    ]
    prod_dtos = []
    for p in filtered_products[:100]:
        first_img = (p.image_asset_ids or [None])[0]
        prod_dtos.append(
            {
                "id": p.id,
                "name": p.name,
                "category": p.category,
                "market": p.market,
                "price_display": p.price_display,
                "image_count": len(p.image_asset_ids or []),
                "cover_url": f"/api/v1/assets/{first_img}/content" if first_img else "",
                "created_by": p.created_by or "",
                "creator_name": m_map.get(p.created_by or "", {}).get("name", "团队成员"),
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
            }
        )
    return {
        "storage": {
            "used_bytes": total_bytes,
            "used_mb": used_mb,
            "limit_mb": limit_mb,
            "used_pct": round((used_mb / max(1, limit_mb)) * 100, 1),
            "total_assets": len(all_org_assets),
            "total_products": len(all_org_products),
        },
        "by_member": by_member,
        "assets": asset_dtos,
        "products": prod_dtos,
    }


@router.delete("/assets/{asset_id}")
def delete_enterprise_asset(
    asset_id: str,
    org_id: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)
    a = db.get(Asset, asset_id)
    if not a or a.org_id != org.id:
        raise HTTPException(status_code=404, detail="未找到本企业的该素材")
    fp = a.file_path
    poster_id = a.poster_asset_id
    label = a.title or a.filename
    db.delete(a)
    _log_org(db, org.id, actor.name, "企业资产审计", f"清理企业素材「{label}」（{asset_id}）")
    db.commit()
    still_used = db.scalar(select(func.count(Asset.id)).where(Asset.file_path == fp)) or 0
    if still_used == 0 and fp and Path(fp).is_file():
        try:
            Path(fp).unlink(missing_ok=True)
        except Exception:
            pass
    if poster_id:
        poster = db.get(Asset, poster_id)
        if poster and poster.org_id == org.id:
            pp = poster.file_path
            db.delete(poster)
            db.commit()
            try:
                Path(pp).unlink(missing_ok=True)
            except Exception:
                pass
    return {"ok": True, "id": asset_id}


@router.delete("/products/{product_id}")
def delete_enterprise_product(
    product_id: str,
    org_id: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)
    p = db.get(Product, product_id)
    if not p or p.org_id != org.id:
        raise HTTPException(status_code=404, detail="未找到本企业的该商品 SKU")
    name = p.name
    db.delete(p)
    _log_org(db, org.id, actor.name, "企业资产审计", f"清理企业商品 SKU「{name}」（{product_id}）")
    db.commit()
    return {"ok": True, "id": product_id}


# ==============================================================================
# 5. Role Capability Guide (Read-Only Clear Explanation for Enterprise Bosses)
# ==============================================================================
@router.get("/roles")
def list_enterprise_role_guide(
    _ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(Role).where(Role.id.in_(list(ENTERPRISE_ASSIGNABLE_ROLES)))).all()
    order = {"ops_lead": 1, "creator": 2, "buyer": 3, "viewer": 4}
    rows.sort(key=lambda r: order.get(r.id, 99))
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "capabilities": {
                    "create_video": any(p.startswith("studio.") for p in (r.permissions or [])),
                    "batch_remix": "studio.batch" in (r.permissions or []),
                    "view_team_videos": "video.view_team" in (r.permissions or []),
                    "download_video": "video.download" in (r.permissions or []),
                    "manage_assets": any(p in (r.permissions or []) for p in ("asset.sku_edit", "asset.host_edit", "asset.plot_edit")),
                    "delete_video": "video.delete" in (r.permissions or []),
                },
            }
            for r in rows
        ]
    }


# ==============================================================================
# 6. Org-Scoped Audit Logs & Export
# ==============================================================================
@router.get("/audit-logs")
def list_enterprise_audits(
    org_id: str | None = None,
    limit: int = 100,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)
    rows = db.scalars(
        select(AuditLog).where(AuditLog.org_id == org.id).order_by(AuditLog.created_at.desc()).limit(min(limit, 300))
    ).all()
    return {
        "items": [
            {
                "id": a.id,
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
def export_enterprise_audits_csv(
    org_id: str | None = None,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    actor, actor_role = ctx
    org = _resolve_target_org(db, actor, actor_role, org_id)
    rows = db.scalars(
        select(AuditLog).where(AuditLog.org_id == org.id).order_by(AuditLog.created_at.desc()).limit(1000)
    ).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["操作时间", "操作人", "业务模块", "变更详情", "状态"])
    for a in rows:
        w.writerow([a.created_at.strftime("%Y-%m-%d %H:%M:%S"), a.actor, a.module, a.detail, "成功" if a.ok else "失败"])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="enterprise_audit_logs.csv"'},
    )
