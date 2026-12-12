"""Independent API Router for Commercial Design Studio (/api/v1/design/*):
- 商品套图 (design_product_set): Amazon Listing main white-bg + selling-point + scene + closeup images
- 亚马逊 A+ 详情图 (design_aplus): 3-tier 15-module Amazon A+ banners at exact official pixel specs
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import can_access_org, enforce_studio_access, get_current_user, is_platform_admin
from app.core.database import get_db
from app.core.security import check_rate_limit, sanitize_user_error
from app.models.entities import Asset, AuditLog, Organization, Role, Task, TaskStep, User, new_id, utc_now
from app.pipelines.contracts import get_latest_step, init_task_steps, recalc_task_progress
from app.pipelines.design_studio import (
    APLUS_MODULE_MAP,
    APLUS_MODULE_TIERS,
    APLUS_PIXEL_PRESETS,
    DESIGN_LANGUAGES,
    DESIGN_SITES,
    PRODUCT_SET_RATIOS,
    PRODUCT_SET_SLOT_MAP,
    PRODUCT_SET_SLOTS,
    QUALITY_LEVELS,
    ai_rewrite_single_prompt,
    ai_write_selling_points,
    compute_target_pixels,
    list_available_image_models,
    public_code_for_image_model,
    regenerate_single_design_item,
    resolve_public_image_model_code,
)
from app.worker.tasks import dispatch_next_pending_step

router = APIRouter(prefix="/design", tags=["design-studio"])


# ==============================================================================
# Schemas
# ==============================================================================
class AiWritePointsIn(BaseModel):
    design_mode: str = "product_set"  # product_set | aplus
    image_asset_ids: list[str] = Field(default_factory=list)
    product_name: str = ""
    site: str = "US"
    language: str = "英文"


class DesignTaskCreateIn(BaseModel):
    design_mode: str = "product_set"  # product_set | aplus
    image_asset_ids: list[str] = Field(default_factory=list)
    product_name: str = ""
    selling_points: str = ""
    desired_effect: str = ""
    output_plan: dict[str, int] = Field(default_factory=dict)
    site: str = "US"
    language: str = "英文"
    image_model_code: str = ""
    quality: str = "high"  # standard | high | ultra
    aspect_ratio: str = "1:1"  # product_set only
    resolution: str = "1K"  # 1K | 2K | 4K
    aplus_spec: str = "970x600"  # aplus only: 970x600 | 1464x600 | 800x600 | 650x350 | 300x300
    execution_mode: str = "fast"  # fast (auto direct) | fine (pause Gate 1 & Gate 2)


class ConfirmUnderstandingIn(BaseModel):
    product_identification: str | None = None
    core_selling_points: list[str] | None = None
    target_audience: list[str] | None = None
    usage_scenarios: list[str] | None = None
    visual_compliance_notes: list[str] | None = None


class AiRewritePromptIn(BaseModel):
    item_id: str = ""
    slot_label: str = ""
    current_prompt: str
    instruction: str = ""


class PromptItemEditIn(BaseModel):
    id: str
    index: int | None = None
    slot_key: str = "selling_point"
    slot_label: str = "卖点图"
    tier: str = "basic"
    enabled: bool = True
    modified: bool = False
    focus_theme: str = ""
    layout_note: str = ""
    copy_lines: list[str] = Field(default_factory=list)
    prompt: str


class ConfirmPromptsIn(BaseModel):
    items: list[PromptItemEditIn] = Field(default_factory=list)


class RegenDesignItemIn(BaseModel):
    custom_note: str = ""
    prompt_override: str | None = None
    model_code: str | None = None


class PatchDesignItemIn(BaseModel):
    excluded: bool | None = None


# ==============================================================================
# DTO & Access Helpers
# ==============================================================================
def _assert_design_task_access(task: Task, user: User, role: Role | None) -> None:
    if task.pipeline_type not in {"design_product_set", "design_aplus"}:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    if not can_access_org(user, role, task.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权访问其他企业或他人的作图任务")


_DESIGN_SECRET_ITEM_KEYS = {
    "model", "cost_yuan", "total_cost_yuan", "model_used", "actual_model", "tool_code", "provider",
    "file_path", "tos_key", "storage_url", "storage_bucket", "raw_response", "raw_prompt",
}


def _sanitize_design_item_for_user(item: dict[str, Any], *, hide_prompt: bool = False) -> dict[str, Any]:
    drop = _DESIGN_SECRET_ITEM_KEYS | ({"prompt", "original_prompt"} if hide_prompt else set())
    out = {k: v for k, v in item.items() if k not in drop}
    if out.get("error"):
        out["error"] = sanitize_user_error(str(out["error"]))
    return out


def _sanitize_design_generation_for_user(out3: dict[str, Any] | None, *, hide_prompt: bool = False) -> dict[str, Any]:
    if not isinstance(out3, dict):
        return {}
    clean = {k: v for k, v in out3.items() if k not in _DESIGN_SECRET_ITEM_KEYS}
    if isinstance(clean.get("items"), list):
        clean["items"] = [
            _sanitize_design_item_for_user(it, hide_prompt=hide_prompt) if isinstance(it, dict) else it
            for it in clean["items"]
        ]
    return clean


def _design_task_dto(
    db: Session,
    t: Task,
    *,
    include_contracts: bool = True,
    is_platform: bool = False,
    user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    design_mode = "aplus" if t.pipeline_type == "design_aplus" else "product_set"
    s1_key = "aplus_step1_understand" if design_mode == "aplus" else "ds_step1_understand"
    s2_key = "aplus_step2_prompts" if design_mode == "aplus" else "ds_step2_prompts"
    s3_key = "aplus_step3_generate" if design_mode == "aplus" else "ds_step3_generate"

    rows = db.scalars(
        select(TaskStep).where(TaskStep.task_id == t.id).order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    latest: dict[str, TaskStep] = {}
    for r in rows:
        latest[r.step_key] = r
    s1, s2, s3 = latest.get(s1_key), latest.get(s2_key), latest.get(s3_key)
    snap = t.input_snapshot or {}

    # Derive explicit UI stage state (`understanding` | `wait_understand` | `prompting` | `wait_prompts` | `generating` | `completed` | `failed` | `cancelled`)
    if t.status == "cancelled":
        ui_stage = "cancelled"
    elif t.status == "failed":
        ui_stage = "failed"
    elif t.status == "completed":
        ui_stage = "completed"
    elif t.status == "paused" and t.current_step == s1_key:
        ui_stage = "wait_understand"
    elif t.status == "paused" and t.current_step == s2_key:
        ui_stage = "wait_prompts"
    elif s3 and s3.status == "running":
        ui_stage = "generating"
    elif s2 and s2.status == "running":
        ui_stage = "prompting"
    else:
        ui_stage = "understanding"

    ref_images = [
        {"asset_id": aid, "url": f"/api/v1/assets/{aid}/content", "is_primary": idx == 0}
        for idx, aid in enumerate(snap.get("image_asset_ids") or [])
    ]
    out3 = (s3.output_contract or {}) if s3 else {}
    gen_items = out3.get("items") or []
    cover_url = next((it.get("url") for it in gen_items if it.get("url") and not it.get("excluded")), "") or (
        ref_images[0]["url"] if ref_images else ""
    )

    creator_name = (user_map or {}).get(t.user_id or "", "") if t.user_id else ""
    if t.user_id and not creator_name and user_map is None:
        u_obj = db.get(User, t.user_id)
        creator_name = u_obj.name if u_obj else ""

    raw_model_code = str(snap.get("image_model_code") or "")
    dto: dict[str, Any] = {
        "id": t.id,
        "task_id": t.id,
        "org_id": t.org_id,
        "created_by": t.user_id,
        "creator_name": creator_name,
        "name": t.name,
        "pipeline_type": t.pipeline_type,
        "design_mode": design_mode,
        "mode_label": t.mode_label,
        "status": t.status,
        "ui_stage": ui_stage,
        "progress": int(t.progress or 0),
        "current_step": t.current_step,
        "spec_summary": t.spec_summary,
        "credits_cost": int(t.credits_cost or 0),
        "error_message": t.error_message if is_platform else (sanitize_user_error(t.error_message) if t.error_message else None),
        "cover_url": cover_url,
        "ref_images": ref_images,
        "config": {
            "product_name": snap.get("product_name") or "",
            "selling_points": snap.get("selling_points") or "",
            "desired_effect": snap.get("desired_effect") or "",
            "output_plan": snap.get("output_plan") or {},
            "site": snap.get("site") or "US",
            "language": snap.get("language") or "英文",
            "image_model_code": raw_model_code if is_platform else public_code_for_image_model(raw_model_code),
            "quality": snap.get("quality") or "high",
            "aspect_ratio": snap.get("aspect_ratio") or "1:1",
            "resolution": snap.get("resolution") or "1K",
            "aplus_spec": snap.get("aplus_spec") or "970x600",
            "execution_mode": snap.get("execution_mode") or "fast",
            "spec_label": snap.get("spec_label") or "",
            "target_width": snap.get("target_width") or 1024,
            "target_height": snap.get("target_height") or 1024,
            "total_requested": snap.get("total_requested") or len(gen_items),
        },
        "completed_count": int(out3.get("completed_count") or sum(1 for x in gen_items if x.get("status") == "succeeded")),
        "total_count": int(out3.get("total_count") or len(gen_items) or snap.get("total_requested") or 0),
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }
    if is_platform:
        dto["total_cost_yuan"] = float(t.total_cost_yuan or 0)
    if include_contracts:
        hide_fast_prompts = (not is_platform) and (str(snap.get("execution_mode") or "fast") != "fine")
        dto["understanding"] = (s1.output_contract or {}) if s1 else {}
        dto["understanding_status"] = s1.status if s1 else "pending"
        dto["prompts"] = {} if hide_fast_prompts else ((s2.output_contract or {}) if s2 else {})
        dto["prompts_status"] = s2.status if s2 else "pending"
        dto["generation"] = out3 if is_platform else _sanitize_design_generation_for_user(out3, hide_prompt=hide_fast_prompts)
        dto["generation_status"] = s3.status if s3 else "pending"
    return dto


# ==============================================================================
# Endpoints
# ==============================================================================
@router.get("/catalog")
def get_design_catalog(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return full Product Set & Amazon A+ configuration catalog + sanitized image engines."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    return {
        "sites": DESIGN_SITES,
        "languages": DESIGN_LANGUAGES,
        "product_set_slots": PRODUCT_SET_SLOTS,
        "aplus_tiers": APLUS_MODULE_TIERS,
        "product_set_ratios": PRODUCT_SET_RATIOS,
        "resolutions": ["1K", "2K", "4K"],
        "aplus_presets": APLUS_PIXEL_PRESETS,
        "quality_levels": QUALITY_LEVELS,
        "image_models": list_available_image_models(db, is_platform=is_plat),
    }


@router.post("/ai-write-points")
def post_ai_write_points(
    body: AiWritePointsIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Multimodal AI helper: inspect uploaded product photos and draft structured 4-part selling points."""
    user, role = ctx
    ok_rl, retry_rl = check_rate_limit("design_ai_write", user.id, max_requests=30, window_seconds=600)
    if not ok_rl:
        raise HTTPException(status_code=429, detail=f"AI 帮写请求过于频繁，请 {retry_rl} 秒后重试")
    assets: list[Asset] = []
    for aid in (body.image_asset_ids or [])[:5]:
        a = db.get(Asset, aid)
        if a and can_access_org(user, role, a.org_id, allow_shared=True):
            assets.append(a)
    try:
        res = ai_write_selling_points(
            db,
            image_assets=assets,
            product_name=body.product_name,
            site=body.site,
            language=body.language,
            design_mode=body.design_mode,
        )
    except ValueError as exc:
        msg = str(exc) if is_platform_admin(user, role) else sanitize_user_error(str(exc))
        raise HTTPException(status_code=400, detail=msg) from exc
    except Exception as exc:
        msg = str(exc)[:200] if is_platform_admin(user, role) else sanitize_user_error(str(exc))
        raise HTTPException(status_code=500, detail=f"AI 帮写失败：{msg}") from exc
    return res


@router.post("/tasks")
def create_design_task(
    body: DesignTaskCreateIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a Product Set (`design_product_set`) or Amazon A+ (`design_aplus`) 3-stage task."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    if idempotency_key:
        existing = db.scalars(
            select(Task).where(Task.idempotency_key == idempotency_key.strip(), Task.org_id == user.org_id)
        ).first()
        if existing:
            return _design_task_dto(db, existing, include_contracts=True, is_platform=is_plat)

    design_mode = "aplus" if body.design_mode == "aplus" else "product_set"
    pipeline_type = "design_aplus" if design_mode == "aplus" else "design_product_set"
    mode_label = "亚马逊 A+ 详情图" if design_mode == "aplus" else "商品套图"

    image_ids = [aid for aid in (body.image_asset_ids or []) if aid][:5]
    if not image_ids:
        raise HTTPException(status_code=400, detail="请至少上传 1 张商品图片（第 1 张将作为主视觉参考）")
    for aid in image_ids:
        a = db.get(Asset, aid)
        if not a:
            raise HTTPException(status_code=400, detail=f"图片素材不存在：{aid}")
        if not can_access_org(user, role, a.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail=f"无权引用素材：{aid}")

    prod_name = body.product_name.strip()
    if not prod_name:
        raise HTTPException(status_code=400, detail="请填写产品名称")

    # Normalize output plan with sane defaults & hard ceiling (<=12 images)
    raw_plan = dict(body.output_plan or {})
    if design_mode == "aplus":
        valid_keys = APLUS_MODULE_MAP
        default_plan = {"hero_banner": 1, "core_features": 1, "usage_scene": 1, "lifestyle_mood": 1, "usage_tips": 1}
    else:
        valid_keys = PRODUCT_SET_SLOT_MAP
        default_plan = {"white_bg": 1, "selling_point": 2, "scene": 2}
    clean_plan = {
        k: max(0, min(int(valid_keys[k]["max_count"]), int(v or 0)))
        for k, v in raw_plan.items()
        if k in valid_keys and int(v or 0) > 0
    }
    if not clean_plan:
        clean_plan = default_plan
    total_req = sum(clean_plan.values())
    if total_req > 12:
        raise HTTPException(status_code=400, detail="单次最多生成 12 张素材，请适当精简输出清单数量")

    target_w, target_h, _, spec_label = compute_target_pixels(
        design_mode=design_mode,
        aspect_ratio=body.aspect_ratio,
        resolution=body.resolution,
        aplus_spec=body.aplus_spec,
    )
    exec_mode = "fine" if body.execution_mode == "fine" else "fast"
    credits_cost = max(2, total_req)
    enforce_studio_access(
        db,
        mode="design",
        user=user,
        role=role,
        credits_needed=credits_cost,
    )

    snap: dict[str, Any] = {
        "design_mode": design_mode,
        "image_asset_ids": image_ids,
        "product_name": prod_name,
        "selling_points": body.selling_points.strip()[:1200],
        "desired_effect": body.desired_effect.strip()[:600],
        "output_plan": clean_plan,
        "total_requested": total_req,
        "site": (body.site or "US").upper(),
        "language": body.language or "英文",
        "image_model_code": resolve_public_image_model_code(db, body.image_model_code, is_platform=is_plat),
        "quality": body.quality if body.quality in {"standard", "high", "ultra"} else "high",
        "aspect_ratio": body.aspect_ratio or "1:1",
        "resolution": (body.resolution or "1K").upper(),
        "aplus_spec": body.aplus_spec or "970x600",
        "target_width": target_w,
        "target_height": target_h,
        "spec_label": spec_label,
        "execution_mode": exec_mode,
        "understanding_approved": exec_mode == "fast",
        "prompts_approved": exec_mode == "fast",
    }

    task = Task(
        id=new_id("task"),
        name=f"{prod_name[:32]}_{mode_label}",
        pipeline_type=pipeline_type,
        mode_label=mode_label,
        status="queued",
        progress=5,
        user_id=user.id,
        org_id=user.org_id,
        version=1,
        input_snapshot=snap,
        spec_summary=f"{total_req}张 · {spec_label} · {snap['site']} · {snap['language']} · {'精调' if exec_mode == 'fine' else '快速直出'}",
        engine_tier="design_pro",
        credits_cost=credits_cost,
        idempotency_key=(idempotency_key.strip() if idempotency_key else None),
    )
    db.add(task)
    db.flush()
    init_task_steps(db, task)
    user.used_credits = int(user.used_credits or 0) + credits_cost
    if user.org_id:
        org_obj = db.get(Organization, user.org_id)
        if org_obj:
            org_obj.used_credits = int(org_obj.used_credits or 0) + credits_cost
    db.add(AuditLog(
        org_id=user.org_id,
        actor=user.name,
        module="商业作图",
        detail=f"发起{mode_label}任务「{prod_name[:32]}」（{total_req}张 · 扣{credits_cost}点）",
    ))
    db.commit()

    dispatch_next_pending_step(task.id)
    db.refresh(task)
    return _design_task_dto(db, task, include_contracts=True, is_platform=is_plat)


@router.get("/tasks")
def list_design_tasks(
    design_mode: str | None = Query(default=None),
    mine_only: bool = Query(default=False),
    limit: int = Query(default=40, ge=1, le=100),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List caller's own org workspace Product Set and/or A+ design tasks."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    types = (
        ["design_aplus"] if design_mode == "aplus"
        else (["design_product_set"] if design_mode == "product_set" else ["design_product_set", "design_aplus"])
    )
    stmt = (
        select(Task)
        .where(Task.pipeline_type.in_(types), Task.org_id == user.org_id)
        .order_by(Task.created_at.desc())
    )
    if mine_only:
        stmt = stmt.where(Task.user_id == user.id)
    rows = db.scalars(stmt.limit(limit)).all()
    uids = [t.user_id for t in rows if t.user_id]
    umap = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(uids))).all()} if uids else {}
    return {"items": [_design_task_dto(db, t, include_contracts=False, is_platform=is_plat, user_map=umap) for t in rows]}


@router.get("/tasks/{task_id}")
def get_design_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)
    return _design_task_dto(db, t, include_contracts=True, is_platform=is_platform_admin(user, role))


@router.post("/tasks/{task_id}/confirm-understanding")
def confirm_design_understanding(
    task_id: str,
    body: ConfirmUnderstandingIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Gate 1 (精调): Save edited 5-section product understanding and dispatch Stage 2 (prompts)."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)

    design_mode = "aplus" if t.pipeline_type == "design_aplus" else "product_set"
    s1_key = "aplus_step1_understand" if design_mode == "aplus" else "ds_step1_understand"
    s2_key = "aplus_step2_prompts" if design_mode == "aplus" else "ds_step2_prompts"
    s3_key = "aplus_step3_generate" if design_mode == "aplus" else "ds_step3_generate"

    s1 = get_latest_step(db, task_id, s1_key)
    if not s1 or not s1.output_contract:
        raise HTTPException(status_code=400, detail="产品理解步骤尚未完成")

    out1 = dict(s1.output_contract)
    edited = False
    if body.product_identification is not None:
        out1["product_identification"] = body.product_identification.strip()
        edited = True
    for fld in ("core_selling_points", "target_audience", "usage_scenarios", "visual_compliance_notes"):
        val = getattr(body, fld)
        if val is not None:
            out1[fld] = [str(x).strip() for x in val if str(x).strip()]
            edited = True
    if edited:
        out1["version"] = int(out1.get("version") or 1) + 1
    s1.output_contract = out1

    # If user re-edited understanding after Step 2/3 already ran, create fresh pending attempts for Step 2 & 3
    for sk in (s2_key, s3_key):
        st = get_latest_step(db, task_id, sk)
        if st and st.status != "pending":
            db.add(TaskStep(
                id=new_id("stp"),
                task_id=t.id,
                step_key=st.step_key,
                step_label=st.step_label,
                step_order=st.step_order,
                attempt_no=st.attempt_no + 1,
                status="pending",
                queue_name=st.queue_name,
            ))

    snap = dict(t.input_snapshot or {})
    snap["understanding_approved"] = True
    snap["prompts_approved"] = snap.get("execution_mode") == "fast"
    t.input_snapshot = snap
    t.status = "queued"
    t.error_message = None
    recalc_task_progress(db, t)
    db.commit()

    dispatch_next_pending_step(t.id)
    db.refresh(t)
    return _design_task_dto(db, t, include_contracts=True, is_platform=is_platform_admin(user, role))


@router.post("/tasks/{task_id}/ai-rewrite-prompt")
def post_ai_rewrite_prompt(
    task_id: str,
    body: AiRewritePromptIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Gate 2 AI helper: refine a single prompt card per user direction."""
    user, role = ctx
    ok_rl, retry_rl = check_rate_limit("design_ai_rewrite", user.id, max_requests=30, window_seconds=600)
    if not ok_rl:
        raise HTTPException(status_code=429, detail=f"AI 帮改请求过于频繁，请 {retry_rl} 秒后重试")
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)
    snap = t.input_snapshot or {}
    try:
        res = ai_rewrite_single_prompt(
            db,
            task=t,
            current_prompt=body.current_prompt,
            slot_label=body.slot_label or "商品图",
            instruction=body.instruction,
            language=str(snap.get("language") or "英文"),
        )
    except Exception as exc:
        msg = str(exc)[:200] if is_platform_admin(user, role) else sanitize_user_error(str(exc))
        raise HTTPException(status_code=500, detail=f"AI 帮改失败：{msg}") from exc
    return res


@router.post("/tasks/{task_id}/confirm-prompts")
def confirm_design_prompts(
    task_id: str,
    body: ConfirmPromptsIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Gate 2 (精调): Save curated/edited per-slot prompts and dispatch Stage 3 streaming image generation."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)

    design_mode = "aplus" if t.pipeline_type == "design_aplus" else "product_set"
    s2_key = "aplus_step2_prompts" if design_mode == "aplus" else "ds_step2_prompts"
    s3_key = "aplus_step3_generate" if design_mode == "aplus" else "ds_step3_generate"

    s2 = get_latest_step(db, task_id, s2_key)
    if not s2 or not s2.output_contract:
        raise HTTPException(status_code=400, detail="提示词撰写步骤尚未完成")

    if body.items:
        enabled_items = [it for it in body.items if it.enabled]
        if not enabled_items:
            raise HTTPException(status_code=400, detail="请至少勾选 1 条提示词参与生成")
        if len(enabled_items) > 12:
            raise HTTPException(status_code=400, detail="单次最多生成 12 张素材")

        prev_by_id = {str(x.get("id")): x for x in (s2.output_contract.get("items") or [])}
        snap = t.input_snapshot or {}
        tw = int(snap.get("target_width") or 1024)
        th = int(snap.get("target_height") or 1024)
        sl = str(snap.get("spec_label") or "")

        new_items: list[dict[str, Any]] = []
        for idx, it in enumerate(body.items, 1):
            prev = prev_by_id.get(it.id) or {}
            orig_p = str(prev.get("original_prompt") or it.prompt)
            clean_p = it.prompt.strip()
            new_items.append({
                "id": it.id or f"item_{idx:02d}",
                "index": idx,
                "slot_key": it.slot_key,
                "slot_label": it.slot_label,
                "tier": it.tier,
                "enabled": bool(it.enabled),
                "modified": bool(it.modified) or (clean_p != orig_p),
                "target_width": tw,
                "target_height": th,
                "spec_label": sl,
                "focus_theme": it.focus_theme or str(prev.get("focus_theme") or it.slot_label),
                "layout_note": it.layout_note or str(prev.get("layout_note") or ""),
                "copy_lines": it.copy_lines,
                "prompt": clean_p,
                "original_prompt": orig_p,
            })
        out2 = dict(s2.output_contract)
        out2["items"] = new_items
        s2.output_contract = out2

    st3 = get_latest_step(db, task_id, s3_key)
    if st3 and st3.status != "pending":
        db.add(TaskStep(
            id=new_id("stp"),
            task_id=t.id,
            step_key=st3.step_key,
            step_label=st3.step_label,
            step_order=st3.step_order,
            attempt_no=st3.attempt_no + 1,
            status="pending",
            queue_name=st3.queue_name,
        ))

    snap = dict(t.input_snapshot or {})
    snap["prompts_approved"] = True
    t.input_snapshot = snap
    t.status = "queued"
    t.error_message = None
    recalc_task_progress(db, t)
    db.commit()

    dispatch_next_pending_step(t.id)
    db.refresh(t)
    return _design_task_dto(db, t, include_contracts=True, is_platform=is_platform_admin(user, role))


@router.post("/tasks/{task_id}/items/{item_id}/regenerate")
def post_regenerate_design_item(
    task_id: str,
    item_id: str,
    body: RegenDesignItemIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Regenerate ONE single Listing/A+ image card cleanly without re-running the rest of the set."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    ok_rl, retry_rl = check_rate_limit("design_regen", user.id, max_requests=20, window_seconds=600)
    if not ok_rl:
        raise HTTPException(status_code=429, detail=f"单张重绘过于频繁，请 {retry_rl} 秒后重试")
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)
    resolved_model = resolve_public_image_model_code(db, body.model_code, is_platform=is_plat) if body.model_code else None
    try:
        rec = regenerate_single_design_item(
            db,
            task_id=task_id,
            item_id=item_id,
            custom_note=body.custom_note,
            prompt_override=body.prompt_override,
            model_code=resolved_model,
        )
    except ValueError as exc:
        msg = str(exc) if is_plat else sanitize_user_error(str(exc))
        raise HTTPException(status_code=400, detail=msg) from exc
    except Exception as exc:
        msg = str(exc)[:220] if is_plat else sanitize_user_error(str(exc))
        raise HTTPException(status_code=500, detail=f"单张重新生成失败：{msg}") from exc
    hide_p = (not is_plat) and (str((t.input_snapshot or {}).get("execution_mode") or "fast") != "fine")
    return {"ok": True, "item": rec if is_plat else _sanitize_design_item_for_user(rec, hide_prompt=hide_p)}


@router.patch("/tasks/{task_id}/items/{item_id}")
def patch_design_item(
    task_id: str,
    item_id: str,
    body: PatchDesignItemIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark a generated image as excluded ('不要这张') or restore it."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)

    s3_key = "aplus_step3_generate" if t.pipeline_type == "design_aplus" else "ds_step3_generate"
    s3 = get_latest_step(db, task_id, s3_key)
    if not s3 or not s3.output_contract:
        raise HTTPException(status_code=400, detail="素材尚未生成")
    out3 = dict(s3.output_contract)
    found = False
    new_items = []
    for it in out3.get("items") or []:
        c = dict(it)
        if str(c.get("id")) == str(item_id):
            if body.excluded is not None:
                c["excluded"] = bool(body.excluded)
            found = True
        new_items.append(c)
    if not found:
        raise HTTPException(status_code=404, detail="未找到该素材条目")
    out3["items"] = new_items
    s3.output_contract = out3
    db.commit()
    return {"ok": True, "item_id": item_id, "excluded": body.excluded}


@router.post("/tasks/{task_id}/abandon")
def abandon_design_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Abandon/cancel a paused or running design task cleanly."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)
    t.cancel_requested = True
    if t.status in {"queued", "running", "paused", "failed"}:
        t.status = "cancelled"
    for st in db.scalars(select(TaskStep).where(TaskStep.task_id == t.id)).all():
        if st.status in {"pending", "running"}:
            st.status = "cancelled"
            st.finished_at = utc_now()
    recalc_task_progress(db, t)
    db.commit()
    return _design_task_dto(db, t, include_contracts=False, is_platform=is_platform_admin(user, role))


@router.get("/tasks/{task_id}/export-zip")
def export_design_task_zip(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export all active (non-excluded) generated Product Set / A+ images as a clean ZIP archive."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="作图任务不存在")
    _assert_design_task_access(t, user, role)

    s3_key = "aplus_step3_generate" if t.pipeline_type == "design_aplus" else "ds_step3_generate"
    s3 = get_latest_step(db, task_id, s3_key)
    items = ((s3.output_contract or {}).get("items") or []) if s3 else []

    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, it in enumerate(items, 1):
            if it.get("excluded") or it.get("status") != "succeeded" or not it.get("asset_id"):
                continue
            a = db.get(Asset, it["asset_id"])
            if not a or not Path(a.file_path).is_file():
                continue
            label = "".join(ch if (ch.isalnum() or "\u4e00" <= ch <= "\u9fff" or ch in "_-") else "_" for ch in str(it.get("slot_label") or it.get("slot_key") or "img"))[:24]
            w = int(it.get("width") or a.width or 0)
            h = int(it.get("height") or a.height or 0)
            dim_tag = f"_{w}x{h}" if (w and h) else ""
            arcname = f"{idx:02d}_{label}{dim_tag}.png"
            zf.write(a.file_path, arcname=arcname)
            count += 1
    if count == 0:
        raise HTTPException(status_code=404, detail="没有可导出的有效成图（可能均已排除或尚未生成完成）")

    buf.seek(0)
    prefix = "aplus" if t.pipeline_type == "design_aplus" else "product_set"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="flowai_{prefix}_{t.id[-6:]}.zip"'},
    )
