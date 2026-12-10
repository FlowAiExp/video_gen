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
    "anchor_lean": "口播带货",
    "img2vid": "图生视频",
}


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
    recent_audits = db.scalars(
        select(AuditLog).where(AuditLog.org_id == org.id).order_by(AuditLog.created_at.desc()).limit(6)
    ).all()

    roles_map = {r.id: r.name for r in db.scalars(select(Role)).all()}
    active_members = sum(1 for m in members if m.status == "active")
    running_tasks = sum(1 for t in tasks if t.status in {"queued", "running"})
    paused_tasks = sum(1 for t in tasks if t.status == "paused")
    completed_tasks = sum(1 for t in tasks if t.status == "completed")
    failed_tasks = sum(1 for t in tasks if t.status == "failed")

    # Pipeline business breakdown (no internal cost or model names)
    mode_breakdown: dict[str, int] = {}
    tasks_by_user: dict[str, dict[str, int]] = {}
    for t in tasks:
        lbl = MODE_LABELS_ZH.get(t.pipeline_type, t.mode_label or "商业视频")
        mode_breakdown[lbl] = mode_breakdown.get(lbl, 0) + 1
        uid = t.user_id or ""
        if uid:
            b = tasks_by_user.setdefault(uid, {"total": 0, "completed": 0})
            b["total"] += 1
            if t.status == "completed":
                b["completed"] += 1

    member_board = [
        {
            "id": m.id,
            "name": m.name,
            "email": m.email,
            "department": m.department,
            "role_name": roles_map.get(m.role_id, m.role_id),
            "status": m.status,
            "tasks_total": tasks_by_user.get(m.id, {}).get("total", 0),
            "tasks_completed": tasks_by_user.get(m.id, {}).get("completed", 0),
            "used_credits": int(m.used_credits or 0),
            "quota_credits": int(m.monthly_quota_credits or 0),
        }
        for m in members
    ]
    member_board.sort(key=lambda x: (x["tasks_completed"], x["used_credits"]), reverse=True)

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
            "running_tasks": running_tasks,
            "paused_tasks": paused_tasks,
            "completed_tasks": completed_tasks,
            "success_rate": round((completed_tasks / max(1, completed_tasks + failed_tasks)) * 100, 1)
            if (completed_tasks + failed_tasks)
            else 100.0,
            "videos_count": int(videos_count),
            "products_count": int(products_count),
            "mode_breakdown": mode_breakdown,
        },
        "member_leaderboard": member_board[:12],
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
    return {
        "max_members": int(org.max_members or 20),
        "org_quota_credits": int(org.monthly_quota_credits or 0),
        "items": [
            {
                "id": u.id,
                "name": u.name,
                "email": u.email,
                "phone": u.phone or "",
                "department": u.department,
                "role_id": u.role_id,
                "role_name": roles_map.get(u.role_id, u.role_id),
                "quota": int(u.monthly_quota_credits or 0),
                "used": int(u.used_credits or 0),
                "remaining": max(0, int(u.monthly_quota_credits or 0) - int(u.used_credits or 0)),
                "status": u.status,
                "is_self": u.id == actor.id,
                "is_org_owner": u.role_id in {"org_admin", "super_admin"},
                "last_active": u.last_active_at.strftime("%Y-%m-%d %H:%M") if u.last_active_at else "尚未登录",
                "created_at": u.created_at.strftime("%Y-%m-%d") if u.created_at else "",
            }
            for u in members
        ],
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
    org_id: str | None = None,
    limit: int = 80,
    ctx: tuple[User, Role | None] = Depends(require_org_or_platform_admin),
    db: Session = Depends(get_db),
):
    """Business-only view of team video production tasks & finished videos (strictly sanitized)."""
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

    items = []
    for t in tasks:
        snap = t.input_snapshot or {}
        vid = db.get(VideoRecord, t.final_video_id) if t.final_video_id else vid_by_task.get(t.id)
        cover_aid = (vid.poster_asset_id if vid and vid.poster_asset_id else None) or (snap.get("image_asset_ids") or [None])[0]
        owner = members_map.get(t.user_id or "", {"name": "团队成员", "department": ""})
        items.append(
            {
                "id": t.id,
                "name": t.name,
                "mode_label": MODE_LABELS_ZH.get(t.pipeline_type, t.mode_label),
                "pipeline_type": t.pipeline_type,
                "status": t.status,
                "progress": t.progress,
                "version": t.version,
                "spec_summary": _clean_spec_for_enterprise(t.spec_summary),
                "credits_cost": int(t.credits_cost or 0),
                "duration_sec": _task_duration_sec(t),
                "cover_url": f"/api/v1/assets/{cover_aid}/content" if cover_aid else "",
                "owner_name": owner["name"],
                "owner_department": owner["department"],
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else "",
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
