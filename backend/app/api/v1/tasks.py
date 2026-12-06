"""Tasks, Standardized Step Contracts, AI Quality Diagnosis (2.2), Versioned Redo (2.1/2.3/2.4) & Video Library APIs."""
from __future__ import annotations

import io
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.database import get_db
from app.models.entities import (
    Asset,
    PlatformConfig,
    Product,
    Role,
    Task,
    TaskDiagnosis,
    TaskStep,
    User,
    VideoRecord,
    new_id,
    utc_now,
)
from app.pipelines.contracts import PIPELINE_STEPS, init_task_steps, recalc_task_progress
from app.pipelines.diagnosis import diagnose_task_contracts
from app.pipelines.sofa_replicate import SOFA_HOOK_VARIANTS
from app.worker.tasks import dispatch_next_pending_step

router = APIRouter(tags=["tasks"])

MODE_TO_PIPELINE = {
    "avatar": ("anchor_lean", "口播带货"),
    "anchor": ("anchor_lean", "口播带货"),
    "anchor_lean": ("anchor_lean", "口播带货"),
    "drama": ("anchor_lean", "剧情带货"),
    "ugc": ("anchor_lean", "UGC种草"),
    "img2vid": ("img2vid", "场景运镜广告"),
    "clone": ("sofa_replicate", "沙发视频复刻"),
    "sofa_replicate": ("sofa_replicate", "沙发视频复刻"),
}


class TaskParams(BaseModel):
    duration: int = 15
    resolution: str = "720p"
    ratio: str = "9:16"
    language: str = "英文"


class TaskCreate(BaseModel):
    mode: str = "avatar"  # avatar | img2vid | clone | drama | ugc
    name: str | None = None
    product_id: str | None = None
    product_name: str = ""
    product_detail: str = ""
    creative_requirements: str = ""
    scene_style: str = ""
    scene_count: int | None = Field(default=None, ge=1, le=3)
    caption_style: dict[str, Any] | None = None
    plot_hint: str = ""
    image_asset_ids: list[str] = Field(default_factory=list)
    host_id: str = "Z001"
    outfit_id: str = "C002"
    location_id: str = "P001"
    engine_tier: str = "high"
    video_model_id: str | None = None
    params: TaskParams = Field(default_factory=TaskParams)
    # Sofa replication fields
    reference_video_asset_id: str | None = None
    reference_video_url: str = ""
    reference_video_notes: str = ""
    blueprint_id: str = ""
    sofa_type: str = "ready_to_ship"  # ready_to_ship | made_to_order
    sofa_dimensions: str = ""
    fabric_swatches: str = ""
    custom_options: str = ""
    target_region: str = "US"
    # Optional batch hook remix
    batch_hooks: int = 1


class DiagnoseIn(BaseModel):
    user_feedback: str = ""
    issue_tags: list[str] = Field(default_factory=list)


class RedoIn(BaseModel):
    revision_feedback: str = ""
    issue_tags: list[str] = Field(default_factory=list)
    rerun_from_step: str | None = None
    diagnosis_id: str | None = None
    video_model_id: str | None = None


class VideoPatch(BaseModel):
    note: str | None = None
    starred: bool | None = None
    publish_status: str | None = None


class BatchVideoIds(BaseModel):
    video_ids: list[str] = Field(default_factory=list)


def _step_dto(s: TaskStep, include_contracts: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": s.id,
        "step_key": s.step_key,
        "step_label": s.step_label,
        "step_order": s.step_order,
        "attempt_no": s.attempt_no,
        "status": s.status,
        "queue_name": s.queue_name,
        "tool_code": s.tool_code,
        "actual_model": s.actual_model,
        "cost_yuan": float(s.cost_yuan or 0),
        "latency_ms": s.latency_ms,
        "prompt_tokens": s.prompt_tokens,
        "completion_tokens": s.completion_tokens,
        "external_task_id": s.external_task_id,
        "artifact_ids": list(s.artifact_ids or []),
        "validation_report": s.validation_report or {},
        "error_detail": s.error_detail,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "finished_at": s.finished_at.isoformat() if s.finished_at else None,
    }
    if include_contracts:
        data["input_contract"] = s.input_contract or {}
        data["output_contract"] = s.output_contract or {}
    return data


def _video_dto(v: VideoRecord) -> dict[str, Any]:
    return {
        "id": v.id,
        "task_id": v.task_id,
        "product_id": v.product_id,
        "name": v.name,
        "pipeline_type": v.pipeline_type,
        "mode_label": v.mode_label,
        "spec_summary": v.spec_summary,
        "version": v.version,
        "revision_summary": v.revision_summary,
        "note": v.note,
        "starred": v.starred,
        "publish_status": v.publish_status,
        "utm_name": v.utm_name,
        "url": f"/api/v1/videos/{v.id}/content",
        "poster_url": f"/api/v1/assets/{v.poster_asset_id}/content" if v.poster_asset_id else "",
        "sha256": v.sha256,
        "size_bytes": v.size_bytes,
        "duration_ms": v.duration_ms,
        "width": v.width,
        "height": v.height,
        "model_used": v.model_used,
        "total_cost_yuan": float(v.total_cost_yuan or 0),
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }


def _task_dto(db: Session, t: Task, include_contracts: bool = False) -> dict[str, Any]:
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == t.id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    # Keep latest attempt per step_key for summary
    latest_map: dict[str, TaskStep] = {}
    for r in rows:
        latest_map[r.step_key] = r
    ordered_steps = sorted(latest_map.values(), key=lambda x: x.step_order)
    vid = db.get(VideoRecord, t.final_video_id) if t.final_video_id else None
    diags = db.scalars(
        select(TaskDiagnosis).where(TaskDiagnosis.task_id == t.id).order_by(TaskDiagnosis.created_at.desc())
    ).all()
    snap = t.input_snapshot or {}
    cover_aid = (snap.get("image_asset_ids") or [None])[0]
    return {
        "id": t.id,
        "task_id": t.id,
        "name": t.name,
        "pipeline_type": t.pipeline_type,
        "mode_label": t.mode_label,
        "status": t.status,
        "progress": t.progress,
        "current_step": t.current_step,
        "product_id": t.product_id,
        "product_name": snap.get("product_name") or "",
        "cover_url": f"/api/v1/assets/{cover_aid}/content" if cover_aid else "",
        "batch_id": t.batch_id,
        "parent_task_id": t.parent_task_id,
        "version": t.version,
        "revision_feedback": t.revision_feedback,
        "revision_summary": t.revision_summary,
        "rerun_from_step": t.rerun_from_step,
        "spec_summary": t.spec_summary,
        "engine_tier": t.engine_tier,
        "credits_cost": t.credits_cost,
        "total_cost_yuan": float(t.total_cost_yuan or 0),
        "error_message": t.error_message,
        "steps": [_step_dto(s, include_contracts=include_contracts) for s in ordered_steps],
        "video": _video_dto(vid) if vid else None,
        "diagnoses_count": len(diags),
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }


def _check_module_enabled(db: Session, mode: str, role: Role | None) -> None:
    cfg = db.get(PlatformConfig, "modules")
    modules = cfg.value if cfg and isinstance(cfg.value, list) else []
    mod_map = {m.get("id"): m.get("status") for m in modules if isinstance(m, dict)}
    norm = "clone" if mode in {"clone", "sofa_replicate"} else ("avatar" if mode in {"anchor", "anchor_lean"} else mode)
    st = mod_map.get(norm, "live")
    if st in {"coming", "hidden"}:
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前在管理后台设为「待开放/已隐藏」，请先在管理后台开启")
    if st == "beta" and (not role or role.id not in {"super_admin", "ops_lead"}):
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前仅对管理员/主管灰度开放")


@router.get("/tasks")
def list_tasks(limit: int = 100, db: Session = Depends(get_db)):
    rows = db.scalars(select(Task).order_by(Task.created_at.desc()).limit(min(limit, 300))).all()
    return {"items": [_task_dto(db, t, include_contracts=False) for t in rows]}


@router.post("/tasks")
def create_task(
    body: TaskCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    if idempotency_key:
        existing = db.scalars(select(Task).where(Task.idempotency_key == idempotency_key.strip())).first()
        if existing:
            return _task_dto(db, existing, include_contracts=False)

    if body.mode not in MODE_TO_PIPELINE:
        raise HTTPException(status_code=400, detail=f"不支持的模式：{body.mode}")
    _check_module_enabled(db, body.mode, role)
    pipeline_type, mode_label = MODE_TO_PIPELINE[body.mode]

    # Resolve product & image pool
    prod = db.get(Product, body.product_id) if body.product_id else None
    image_ids = list(body.image_asset_ids or (prod.image_asset_ids if prod else []))
    if not image_ids:
        raise HTTPException(status_code=400, detail="请至少上传 1 张商品图片")
    for aid in image_ids:
        if not db.get(Asset, aid):
            raise HTTPException(status_code=400, detail=f"图片素材不存在：{aid}")

    prod_name = (body.product_name or (prod.name if prod else "")).strip() or "未命名商品"
    prod_detail = (body.product_detail or (prod.detail if prod else "")).strip()
    if prod_name and f"商品名称：{prod_name}" not in prod_detail:
        prod_detail = f"商品名称：{prod_name}\n{prod_detail}".strip()

    # Lookup engine tier overrides from Admin Console config
    engines_cfg = db.get(PlatformConfig, "engines")
    engine_row = next(
        (e for e in (engines_cfg.value if engines_cfg and isinstance(engines_cfg.value, list) else []) if e.get("id") == body.engine_tier),
        None,
    )
    credits_cost = int((engine_row or {}).get("credits") or 10)
    override_llm = (engine_row or {}).get("llm_model")
    video_model_id = None if pipeline_type == "img2vid" else (body.video_model_id or (engine_row or {}).get("video_model"))

    hook_variants = (
        SOFA_HOOK_VARIANTS
        if pipeline_type == "sofa_replicate"
        else [
            ("痛点直击开头", "前 3 秒用强痛点反问+视觉反差留住观众"),
            ("实测结果开头", "前 3 秒直接给完成态实测高光结果，立刻建立信任"),
            ("悬念反差开头", "前 3 秒制造出人意料的对比反差，引发好奇继续看"),
        ]
    )
    n_batch = max(1, min(3, int(body.batch_hooks or 1)))
    batch_id = new_id("batch") if n_batch > 1 else None

    created_tasks: list[Task] = []
    for k in range(n_batch):
        suffix = f"_{hook_variants[k][0]}" if n_batch > 1 else ""
        extra_req = body.creative_requirements.strip()
        if n_batch > 1:
            extra_req = (extra_req + f"\n开头变体要求：{hook_variants[k][1]}").strip()

        snap: dict[str, Any] = {
            "product_id": prod.id if prod else body.product_id,
            "product_name": prod_name,
            "product_detail": prod_detail,
            "creative_requirements": extra_req,
            "scene_style": body.scene_style.strip(),
            "scene_count": body.scene_count,
            "caption_style": body.caption_style,
            "plot_hint": body.plot_hint.strip(),
            "image_asset_ids": image_ids,
            "host_id": body.host_id or "Z001",
            "outfit_id": body.outfit_id or "C002",
            "location_id": body.location_id or "P001",
            "params": body.params.model_dump(),
            "override_llm_tool": override_llm,
            "video_model_id": video_model_id,
            "reference_video_asset_id": body.reference_video_asset_id,
            "reference_video_url": body.reference_video_url.strip(),
            "reference_video_notes": body.reference_video_notes.strip(),
            "blueprint_id": body.blueprint_id.strip(),
            "sofa_type": body.sofa_type,
            "sofa_dimensions": body.sofa_dimensions.strip(),
            "fabric_swatches": body.fabric_swatches.strip(),
            "custom_options": body.custom_options.strip(),
            "target_region": body.target_region.upper(),
        }
        task = Task(
            id=new_id("task"),
            name=(body.name or f"{prod_name[:28]}_{mode_label}") + suffix,
            pipeline_type=pipeline_type,
            mode_label=mode_label,
            status="queued",
            progress=2,
            user_id=user.id,
            product_id=prod.id if prod else body.product_id,
            batch_id=batch_id,
            version=1,
            input_snapshot=snap,
            spec_summary=(
                f"{body.params.duration}s · {body.params.resolution} · {body.params.ratio} · {body.params.language}"
                + (f" · {body.scene_count}张融图" if pipeline_type == "img2vid" and body.scene_count else "")
            ),
            engine_tier=body.engine_tier,
            credits_cost=credits_cost,
            idempotency_key=(idempotency_key.strip() if idempotency_key and k == 0 else None),
        )
        db.add(task)
        db.flush()
        init_task_steps(db, task)
        user.used_credits += credits_cost
        created_tasks.append(task)

    db.commit()
    for t in created_tasks:
        dispatch_next_pending_step(t.id)

    if len(created_tasks) == 1:
        return _task_dto(db, created_tasks[0], include_contracts=False)
    return {"batch_id": batch_id, "items": [_task_dto(db, t, include_contracts=False) for t in created_tasks]}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _task_dto(db, t, include_contracts=True)


@router.get("/tasks/{task_id}/steps")
def get_task_steps(task_id: str, db: Session = Depends(get_db)):
    """Inspect complete standardized input/output contracts stored in PostgreSQL JSONB."""
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    return {"task_id": task_id, "pipeline_type": t.pipeline_type, "steps": [_step_dto(r, include_contracts=True) for r in rows]}


@router.post("/tasks/{task_id}/diagnose")
def diagnose_task(task_id: str, body: DiagnoseIn, db: Session = Depends(get_db)):
    """Requirement 2.2: AI analyzes all DB step contracts to pinpoint which step caused user dissatisfaction."""
    if not body.user_feedback.strip() and not body.issue_tags:
        raise HTTPException(status_code=400, detail="请至少勾选一个问题标签或填写反馈意见")
    try:
        diag = diagnose_task_contracts(
            db,
            task_id=task_id,
            user_feedback=body.user_feedback.strip(),
            issue_tags=body.issue_tags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "id": diag.id,
        "task_id": diag.task_id,
        "root_cause_summary": diag.root_cause_summary,
        "suspected_steps": diag.suspected_steps,
        "recommended_rerun_step": diag.recommended_rerun_step,
        "fix_instructions": diag.fix_instructions,
        "reusable_steps": diag.reusable_steps,
        "model_used": diag.model_used,
        "cost_yuan": float(diag.cost_yuan or 0),
        "created_at": diag.created_at.isoformat() if diag.created_at else None,
    }


@router.post("/tasks/{task_id}/redo")
def redo_task(
    task_id: str,
    body: RedoIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Requirements 2.1 + 2.2 + 2.3 + 2.4:
    Create version v(N+1) child task that reuses all upstream DB step contracts before `rerun_from_step`!
    For `anchor_lean`, defaults to `step5` (director fast-fix) so step0~step4 are reused automatically.
    """
    user, _ = ctx
    parent = db.get(Task, task_id)
    if not parent:
        raise HTTPException(status_code=404, detail="原任务不存在")

    diag = db.get(TaskDiagnosis, body.diagnosis_id) if body.diagnosis_id else None
    feedback_parts = []
    if body.issue_tags:
        feedback_parts.append("问题标签：" + "、".join(body.issue_tags))
    if body.revision_feedback.strip():
        feedback_parts.append(body.revision_feedback.strip())
    elif diag and (diag.fix_instructions or {}).get("revision_feedback"):
        feedback_parts.append(str(diag.fix_instructions["revision_feedback"]))
    combined_fb = "；".join(feedback_parts).strip()
    if not combined_fb:
        raise HTTPException(status_code=400, detail="请填写修改反馈或先执行 AI 契约诊断")

    valid_keys = [s["key"] for s in PIPELINE_STEPS[parent.pipeline_type]]
    rerun_step = body.rerun_from_step or (diag.recommended_rerun_step if diag else None)
    if not rerun_step or rerun_step not in valid_keys:
        if parent.pipeline_type == "anchor_lean":
            rerun_step = "step5"
        elif parent.pipeline_type == "img2vid":
            rerun_step = "i2v_storyboard_tts"
        else:
            rerun_step = "rep_step2_script"

    next_ver = (parent.version or 1) + 1
    base_name = parent.name.rsplit("_v", 1)[0]
    new_snap = dict(parent.input_snapshot or {})
    new_snap["diagnosis_fix_prompt"] = combined_fb
    if body.video_model_id:
        new_snap["video_model_id"] = body.video_model_id

    child = Task(
        id=new_id("task"),
        name=f"{base_name}_v{next_ver}",
        pipeline_type=parent.pipeline_type,
        mode_label=parent.mode_label,
        status="queued",
        progress=10,
        user_id=user.id,
        product_id=parent.product_id,
        parent_task_id=parent.id,
        version=next_ver,
        revision_feedback=combined_fb,
        revision_summary=f"从 {rerun_step} 定向重改｜{combined_fb[:140]}",
        rerun_from_step=rerun_step,
        input_snapshot=new_snap,
        spec_summary=parent.spec_summary,
        engine_tier=parent.engine_tier,
        credits_cost=max(4, int(parent.credits_cost * 0.7)),
    )
    db.add(child)
    db.flush()
    init_task_steps(db, child, copy_from_task_id=parent.id, rerun_from_step=rerun_step)
    recalc_task_progress(db, child)
    if diag:
        diag.applied_child_task_id = child.id
    user.used_credits += child.credits_cost
    db.commit()

    dispatch_next_pending_step(child.id)
    return _task_dto(db, child, include_contracts=False)


@router.post("/tasks/{task_id}/retry")
def retry_failed_task(task_id: str, db: Session = Depends(get_db)):
    """Resume a failed task strictly from its failed step, keeping all succeeded upstream DB contracts!"""
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status not in {"failed", "paused"}:
        raise HTTPException(status_code=400, detail="仅失败或暂停的任务支持重试")

    failed_steps = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id, TaskStep.status == "failed")
        .order_by(TaskStep.step_order.asc())
    ).all()
    if failed_steps:
        first_failed = failed_steps[0]
        # Create a fresh attempt row preserving the failed attempt for auditability
        retry_step = TaskStep(
            id=new_id("stp"),
            task_id=task.id,
            step_key=first_failed.step_key,
            step_label=first_failed.step_label,
            step_order=first_failed.step_order,
            attempt_no=first_failed.attempt_no + 1,
            status="pending",
            queue_name=first_failed.queue_name,
        )
        db.add(retry_step)
    task.status = "queued"
    task.error_message = None
    recalc_task_progress(db, task)
    db.commit()

    dispatch_next_pending_step(task.id)
    return _task_dto(db, task, include_contracts=False)


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, _ = ctx
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    task.cancel_requested = True
    if task.status in {"queued", "running", "paused", "failed"}:
        task.status = "cancelled"
        user.used_credits = max(0, user.used_credits - (task.credits_cost or 0))
    db.commit()
    return _task_dto(db, task, include_contracts=False)


# ==============================================================================
# Video Library APIs
# ==============================================================================
@router.get("/videos")
def list_videos(db: Session = Depends(get_db)):
    rows = db.scalars(select(VideoRecord).order_by(VideoRecord.created_at.desc()).limit(200)).all()
    return {"items": [_video_dto(v) for v in rows]}


@router.get("/videos/{video_id}/content")
def stream_video(video_id: str, db: Session = Depends(get_db)):
    v = db.get(VideoRecord, video_id)
    if not v or not Path(v.file_path).is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    return FileResponse(v.file_path, media_type="video/mp4", filename=f"{v.name}.mp4")


@router.patch("/videos/{video_id}")
def patch_video(video_id: str, body: VideoPatch, db: Session = Depends(get_db)):
    v = db.get(VideoRecord, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="视频不存在")
    if body.note is not None:
        v.note = body.note.strip()[:300]
    if body.starred is not None:
        v.starred = body.starred
    if body.publish_status in {"ready", "published"}:
        v.publish_status = body.publish_status
    db.commit()
    return _video_dto(v)


@router.delete("/videos/{video_id}")
def delete_video(video_id: str, db: Session = Depends(get_db)):
    v = db.get(VideoRecord, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="视频不存在")
    db.delete(v)
    db.commit()
    return {"ok": True, "id": video_id}


@router.post("/videos/batch-zip")
def batch_download_zip(body: BatchVideoIds, db: Session = Depends(get_db)):
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for vid_id in body.video_ids[:30]:
            v = db.get(VideoRecord, vid_id)
            if v and Path(v.file_path).is_file():
                safe = "".join(ch if ch.isalnum() or ch in "._-（）()" else "_" for ch in v.name)[:60]
                zf.write(v.file_path, arcname=f"{safe}_{v.id[-6:]}.mp4")
                count += 1
    if count == 0:
        raise HTTPException(status_code=404, detail="未找到可打包的视频文件")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="flowai_videos_batch.zip"'},
    )
