"""Tasks, Standardized Step Contracts, AI Quality Diagnosis (2.2), Versioned Redo (2.1/2.3/2.4) & Video Library APIs."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.v1.auth import (
    can_access_org,
    enforce_studio_access,
    get_current_user,
    get_optional_user,
    is_platform_admin,
)
from app.core.database import get_db
from app.core.security import (
    check_rate_limit,
    clean_public_text,
    safe_download_filename,
    sanitize_user_error,
    verify_media_token,
)
from app.core.storage import _validate_public_url, sync_bytes_to_cloud_storage
from app.core.video_tiers import (
    get_engine_row,
    pick_resolution,
    pick_tier_model,
    resolve_video_provider,
    tier_plan,
)
from app.models.entities import (
    Asset,
    AuditLog,
    HostProfile,
    LocationProfile,
    Organization,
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
from app.pipelines.skill_loader import default_outfit_for
from app.pipelines.contracts import PIPELINE_STEPS, get_latest_step, init_task_steps, recalc_task_progress
from app.pipelines.diagnosis import diagnose_task_contracts
from app.pipelines.drama_commerce import DRAMA_HOOK_VARIANTS
from app.pipelines.sofa_replicate import (
    GENERIC_HOOK_VARIANTS,
    SOFA_HOOK_VARIANTS,
    redraw_single_sofa_keyframe,
)
from app.pipelines.ugc_seeding import UGC_MATRIX_VARIANTS
from app.worker.tasks import dispatch_next_pending_step

router = APIRouter(tags=["tasks"])

MODE_TO_PIPELINE = {
    "avatar": ("anchor_lean", "口播带货"),
    "anchor": ("anchor_lean", "口播带货"),
    "anchor_lean": ("anchor_lean", "口播带货"),
    "drama": ("drama_commerce", "剧情带货"),
    "drama_commerce": ("drama_commerce", "剧情带货"),
    "ugc": ("ugc_seeding", "UGC种草"),
    "ugc_seeding": ("ugc_seeding", "UGC种草"),
    "img2vid": ("img2vid", "图生视频"),
    "replicate": ("video_replicate", "视频复刻"),
    "video_replicate": ("video_replicate", "视频复刻"),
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
    matching_requirements: str = ""
    face_mask: bool = False
    production_overrides: dict[str, Any] = Field(default_factory=dict)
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
    video_provider: str | None = None  # yingyue | haomao; omitted = infer from model/binding
    llm_preset: str | None = None  # 按任务指定 LLM 方案（ark/mixed/google），省略则用全局启用方案
    params: TaskParams = Field(default_factory=TaskParams)
    # Sofa replication fields (V2)
    reference_video_asset_id: str | None = None
    reference_video_url: str = ""
    reference_video_notes: str = ""
    blueprint_id: str = ""
    sofa_type: str = "ready_to_ship"  # ready_to_ship | made_to_order
    sofa_dimensions: str = ""
    fabric_swatches: str = ""
    custom_options: str = ""
    target_region: str = "US"
    human_presence: str = "auto_match_ref"  # auto_match_ref | hands_only | local_talent | none
    scene_strategy: str = "follow_ref_vibe"  # follow_ref_vibe | regional_localize | studio_clean
    audio_strategy: str = "auto"  # auto | native_vo_and_foley | native_asmr_foley
    overlay_style: str = "minimal_editorial"  # none | minimal_editorial | tiktok_high_impact
    generation_mode: str = "single_pass"  # single_pass | script_direct | per_shot
    review_mode: str | None = None  # smart | always | never (optional; overrides pause_before_render)
    pause_before_render: bool = False
    prepare_only: bool = False  # stop after the final prompt is built; never submit video
    show_hook_text: bool = True
    show_subtitles: bool = True
    show_cta_card: bool = True
    voiceover_enabled: bool | None = None
    mounted_shot_clips: dict[str, str] = Field(default_factory=dict)
    # 30s Commercial Drama fields
    drama_template_id: str = "drama_bestie_slap"
    drama_cast_mode: str = "dual_actor"  # dual_actor | solo_pov
    drama_quality_tier: str = "cost_opt"  # cost_opt (720p Seedance 2.5) | cinema_1080p (1080p MAGI-2)
    drama_host_explicit: bool = False
    drama_location_explicit: bool = False
    # UGC Seeding fields
    ugc_format_id: str = "ugc_honest_review"
    ugc_persona_id: str = "everyday_friend"
    ugc_cost_tier: str = "pro_s25"  # volume_s20 (¥1.30 Seedance 2.0) | pro_s25 (¥3.30 Seedance 2.5)
    ugc_host_explicit: bool = False
    ugc_location_explicit: bool = False
    # Optional batch hook remix
    batch_hooks: int = 1


class ShotOverrideIn(BaseModel):
    shot_no: int
    voiceover_line: str | None = None
    on_screen_hook_text: str | None = None
    video_motion_prompt: str | None = None
    override_clip_asset_id: str | None = None


class ApproveKeyframesIn(BaseModel):
    shots: list[ShotOverrideIn] = Field(default_factory=list)
    generation_mode: str | None = None
    show_hook_text: bool | None = None
    show_subtitles: bool | None = None
    show_cta_card: bool | None = None


class RedrawKeyframeIn(BaseModel):
    prompt_note: str = ""


class RegenShotVideoIn(BaseModel):
    fix_instruction: str = ""
    voiceover_line: str | None = None
    on_screen_hook_text: str | None = None
    override_clip_asset_id: str | None = None
    video_model_id: str | None = None


class RemixHooksIn(BaseModel):
    variants: list[dict[str, str]] = Field(default_factory=list)
    count: int = Field(default=3, ge=1, le=3)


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
    sync_to_assets: bool = True


class BatchVideoIds(BaseModel):
    video_ids: list[str] = Field(default_factory=list)


def _dt_diff_ms(start_dt, end_dt) -> int:
    if not start_dt or not end_dt:
        return 0
    try:
        return max(0, int((end_dt - start_dt).total_seconds() * 1000))
    except Exception:
        return 0


def compute_task_timing(t: Task, ordered_steps: list[TaskStep]) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    """Compute wall-clock duration, active compute time, queue wait time & per-step bottleneck stats."""
    now = utc_now()
    step_timing: dict[str, dict[str, int]] = {}
    prev_end = t.created_at
    active_compute_ms = 0
    last_finished = None
    bottleneck: dict[str, Any] | None = None

    for s in ordered_steps:
        dur_ms = int(s.latency_ms or 0)
        if dur_ms <= 0 and s.started_at:
            end_ref = s.finished_at or (now if s.status == "running" else None)
            dur_ms = _dt_diff_ms(s.started_at, end_ref)
        wait_ms = _dt_diff_ms(prev_end, s.started_at) if (prev_end and s.started_at) else 0
        step_timing[s.id] = {"duration_ms": dur_ms, "queue_wait_ms": wait_ms}
        active_compute_ms += dur_ms
        if s.finished_at:
            prev_end = s.finished_at
            if last_finished is None or s.finished_at > last_finished:
                last_finished = s.finished_at
        if dur_ms > 0 and (bottleneck is None or dur_ms > bottleneck["duration_ms"]):
            bottleneck = {
                "step_key": s.step_key,
                "step_label": s.step_label,
                "duration_ms": dur_ms,
                "duration_sec": round(dur_ms / 1000.0, 1),
            }

    if t.status in {"completed", "failed", "cancelled"}:
        end_ts = t.completed_at or last_finished or t.updated_at or t.created_at
        total_ms = _dt_diff_ms(t.created_at, end_ts)
        if total_ms < active_compute_ms:
            total_ms = active_compute_ms
    else:
        total_ms = _dt_diff_ms(t.created_at, now)

    wait_total_ms = max(0, total_ms - active_compute_ms)
    if bottleneck and active_compute_ms > 0:
        bottleneck["pct_of_compute"] = round((bottleneck["duration_ms"] / active_compute_ms) * 100.0, 1)

    timing_summary = {
        "total_duration_ms": total_ms,
        "total_duration_sec": round(total_ms / 1000.0, 1),
        "active_compute_ms": active_compute_ms,
        "active_compute_sec": round(active_compute_ms / 1000.0, 1),
        "queue_and_wait_ms": wait_total_ms,
        "queue_and_wait_sec": round(wait_total_ms / 1000.0, 1),
        "bottleneck_step": bottleneck,
    }
    return timing_summary, step_timing


_SPEC_INTERNAL_RE = re.compile(r"seedance|magi|haomao|stable_v3|dynamic_attr|doubao|gemini|deepseek", re.I)


def _clean_spec_for_user(spec: str | None) -> str:
    parts = [p.strip() for p in str(spec or "").split("·") if p.strip()]
    return " · ".join(p for p in parts if not _SPEC_INTERNAL_RE.search(p))


def _sanitize_step_output_for_user(step_key: str, oc: dict[str, Any] | None) -> dict[str, Any]:
    """Expose ONLY clean UI-display fields needed for review modals; NEVER expose prompts/models/costs."""
    if not isinstance(oc, dict):
        return {}
    if step_key == "rep_step2_script":
        return {
            "shots": [
                {
                    "shot_no": sh.get("shot_no"),
                    "start_sec": sh.get("start_sec"),
                    "end_sec": sh.get("end_sec"),
                    "duration_sec": sh.get("duration_sec"),
                    "ref_frame_url": sh.get("ref_frame_url") or "",
                    "why_this_second_retains": sh.get("why_this_second_retains") or sh.get("why_this_shot_retains") or sh.get("retention_check") or "",
                    "why_this_shot_retains": sh.get("why_this_shot_retains") or sh.get("why_this_second_retains") or sh.get("retention_check") or "",
                    "why_this_shot_converts": sh.get("why_this_shot_converts") or sh.get("conversion_check") or "",
                    "on_screen_hook_text": sh.get("on_screen_hook_text") or "",
                    "voiceover_line": sh.get("voiceover_line") or "",
                }
                for sh in (oc.get("shots") or [])
                if isinstance(sh, dict)
            ]
        }
    if step_key == "rep_step3_keyframe_fusion":
        return {
            "master_anchor_url": oc.get("master_anchor_url") or "",
            "fused_keyframes": [
                {
                    "shot_no": kf.get("shot_no"),
                    "url": kf.get("url") or "",
                    "version": kf.get("version") or 1,
                    "ref_frame_url": kf.get("ref_frame_url") or "",
                    "asset_id": kf.get("asset_id"),
                    "override_clip_asset_id": kf.get("override_clip_asset_id"),
                }
                for kf in (oc.get("fused_keyframes") or [])
                if isinstance(kf, dict)
            ],
        }
    if step_key == "rep_step4_shot_video_tts":
        return {
            "shot_clips": [
                {
                    "shot_no": c.get("shot_no"),
                    "clip_url": c.get("clip_url") or "",
                    "version": c.get("version") or 1,
                    "voiceover_text": c.get("voiceover_text") or "",
                    "hook_text": c.get("hook_text") or "",
                }
                for c in (oc.get("shot_clips") or [])
                if isinstance(c, dict)
            ]
        }
    if step_key == "drama_step1_script":
        return {
            "drama_concept": oc.get("drama_concept") or {},
            "cast_lock": oc.get("cast_lock") or {},
            "story_arc": oc.get("story_arc") or {},
            "template_used": oc.get("template_used") or "",
            "direct_ref_assets": list(oc.get("direct_ref_assets") or []),
            "beats": [
                {
                    "beat_no": b.get("beat_no"),
                    "start_sec": b.get("start_sec"),
                    "end_sec": b.get("end_sec"),
                    "duration_sec": b.get("duration_sec"),
                    "beat_role": b.get("beat_role") or "",
                    "speaker": b.get("speaker") or "",
                    "speaker_name": b.get("speaker_name") or "",
                    "product_visible": bool(b.get("product_visible")),
                    "dialogue_line": b.get("dialogue_line") or "",
                    "on_screen_hook_text": b.get("on_screen_hook_text") or "",
                }
                for b in (oc.get("beats") or [])
                if isinstance(b, dict)
            ],
        }
    if step_key == "ugc_step1_script":
        return {
            "ugc_angle": oc.get("ugc_angle") or {},
            "creator_and_setting": oc.get("creator_and_setting") or {},
            "format_used": oc.get("format_used") or "",
            "persona_used": oc.get("persona_used") or "",
            "direct_ref_assets": list(oc.get("direct_ref_assets") or []),
            "beats": [
                {
                    "beat_no": b.get("beat_no"),
                    "start_sec": b.get("start_sec"),
                    "end_sec": b.get("end_sec"),
                    "duration_sec": b.get("duration_sec"),
                    "beat_role": b.get("beat_role") or "",
                    "product_visible": bool(b.get("product_visible")),
                    "spoken_line": b.get("spoken_line") or "",
                    "native_caption": b.get("native_caption") or "",
                    "foley_cue": b.get("foley_cue") or "",
                }
                for b in (oc.get("beats") or [])
                if isinstance(b, dict)
            ],
        }
    return {}


def _step_dto(
    s: TaskStep,
    include_contracts: bool = False,
    step_timing: dict[str, int] | None = None,
    *,
    is_platform: bool = False,
) -> dict[str, Any]:
    dur_ms = (step_timing or {}).get("duration_ms", int(s.latency_ms or 0))
    wait_ms = (step_timing or {}).get("queue_wait_ms", 0)
    data: dict[str, Any] = {
        "id": s.id,
        "step_key": s.step_key,
        "step_label": s.step_label if is_platform else clean_public_text(s.step_label),
        "step_order": s.step_order,
        "attempt_no": s.attempt_no,
        "status": s.status,
        "duration_sec": round(dur_ms / 1000.0, 1),
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "finished_at": s.finished_at.isoformat() if s.finished_at else None,
    }
    if is_platform:
        data.update(
            {
                "queue_name": s.queue_name,
                "tool_code": s.tool_code,
                "actual_model": s.actual_model,
                "cost_yuan": float(s.cost_yuan or 0),
                "latency_ms": s.latency_ms,
                "duration_ms": dur_ms,
                "queue_wait_ms": wait_ms,
                "queue_wait_sec": round(wait_ms / 1000.0, 1),
                "prompt_tokens": s.prompt_tokens,
                "completion_tokens": s.completion_tokens,
                "external_task_id": s.external_task_id,
                "artifact_ids": list(s.artifact_ids or []),
                "validation_report": s.validation_report or {},
                "error_detail": s.error_detail,
            }
        )
        if include_contracts:
            data["input_contract"] = s.input_contract or {}
            data["output_contract"] = s.output_contract or {}
    else:
        data["error_detail"] = sanitize_user_error(s.error_detail) if s.error_detail else None
        if include_contracts:
            data["output_contract"] = _sanitize_step_output_for_user(s.step_key, s.output_contract)
    return data


def _user_name_map(db: Session, user_ids: set[str | None]) -> dict[str, str]:
    clean = [uid for uid in user_ids if uid]
    if not clean:
        return {}
    rows = db.scalars(select(User).where(User.id.in_(clean))).all()
    return {u.id: u.name for u in rows}


def _video_dto(
    v: VideoRecord,
    *,
    is_platform: bool = False,
    creator_id: str | None = None,
    creator_name: str = "",
) -> dict[str, Any]:
    eff_creator_id = v.created_by or creator_id
    dto: dict[str, Any] = {
        "id": v.id,
        "org_id": v.org_id,
        "created_by": eff_creator_id,
        "creator_name": creator_name,
        "task_id": v.task_id,
        "product_id": v.product_id,
        "name": v.name if is_platform else clean_public_text(v.name),
        "pipeline_type": v.pipeline_type,
        "mode_label": v.mode_label,
        "spec_summary": v.spec_summary if is_platform else _clean_spec_for_user(v.spec_summary),
        "version": v.version,
        "revision_summary": v.revision_summary if is_platform else clean_public_text(v.revision_summary),
        "note": v.note,
        "starred": bool(v.starred),
        "is_viral": bool(v.starred),
        "publish_status": v.publish_status,
        "utm_name": v.utm_name,
        "url": f"/api/v1/videos/{v.id}/content",
        "poster_url": f"/api/v1/assets/{v.poster_asset_id}/content" if v.poster_asset_id else "",
        "size_bytes": v.size_bytes,
        "duration_ms": v.duration_ms,
        "width": v.width,
        "height": v.height,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }
    if is_platform:
        dto["sha256"] = v.sha256
        dto["model_used"] = v.model_used
        dto["total_cost_yuan"] = float(v.total_cost_yuan or 0)
    return dto


def _task_dto(
    db: Session,
    t: Task,
    include_contracts: bool = False,
    *,
    is_platform: bool = False,
    user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == t.id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    latest_map: dict[str, TaskStep] = {}
    for r in rows:
        latest_map[r.step_key] = r
    ordered_steps = sorted(latest_map.values(), key=lambda x: x.step_order)
    vid = db.get(VideoRecord, t.final_video_id) if t.final_video_id else None
    if vid is None and t.status == "completed":
        vid = db.scalars(
            select(VideoRecord)
            .where(VideoRecord.task_id == t.id)
            .order_by(VideoRecord.created_at.desc())
            .limit(1)
        ).first()
    diags = db.scalars(
        select(TaskDiagnosis).where(TaskDiagnosis.task_id == t.id).order_by(TaskDiagnosis.created_at.desc())
    ).all()
    snap = t.input_snapshot or {}
    cover_aid = (snap.get("image_asset_ids") or [None])[0]
    if not cover_aid and vid and vid.poster_asset_id:
        cover_aid = vid.poster_asset_id
    timing_summary, step_timing = compute_task_timing(t, ordered_steps)
    creator_name = (user_map or {}).get(t.user_id or "", "") if t.user_id else ""
    if t.user_id and not creator_name and user_map is None:
        u_obj = db.get(User, t.user_id)
        creator_name = u_obj.name if u_obj else ""
    dto: dict[str, Any] = {
        "id": t.id,
        "task_id": t.id,
        "org_id": t.org_id,
        "created_by": t.user_id,
        "creator_name": creator_name,
        "name": t.name if is_platform else clean_public_text(t.name),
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
        "revision_feedback": t.revision_feedback if is_platform else clean_public_text(t.revision_feedback),
        "revision_summary": t.revision_summary if is_platform else clean_public_text(t.revision_summary),
        "spec_summary": t.spec_summary if is_platform else _clean_spec_for_user(t.spec_summary),
        "credits_cost": t.credits_cost,
        "error_message": t.error_message if is_platform else (sanitize_user_error(t.error_message) if t.error_message else None),
        "duration_sec": timing_summary["total_duration_sec"],
        "steps": [
            _step_dto(s, include_contracts=include_contracts, step_timing=step_timing.get(s.id), is_platform=is_platform)
            for s in ordered_steps
        ],
        "video": _video_dto(vid, is_platform=is_platform, creator_id=t.user_id, creator_name=creator_name) if vid else None,
        "auto_approved_by_ai": bool(snap.get("auto_approved_by_ai")),
        "diagnoses_count": len(diags),
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }
    if include_contracts:
        dto["input_snapshot"] = {
            "product_name": snap.get("product_name") or "",
            "product_detail": snap.get("product_detail") or "",
            "image_asset_ids": list(snap.get("image_asset_ids") or []),
            "reference_video_asset_id": snap.get("reference_video_asset_id"),
            "blueprint_id": snap.get("blueprint_id") or "",
            "drama_template_id": snap.get("drama_template_id") or "",
            "drama_cast_mode": snap.get("drama_cast_mode") or "dual_actor",
            "drama_quality_tier": snap.get("drama_quality_tier") or "cost_opt",
            "ugc_format_id": snap.get("ugc_format_id") or "",
            "ugc_persona_id": snap.get("ugc_persona_id") or "everyday_friend",
            "ugc_cost_tier": snap.get("ugc_cost_tier") or "pro_s25",
            "target_region": snap.get("target_region") or "US",
            "human_presence": snap.get("human_presence") or "auto_match_ref",
            "scene_strategy": snap.get("scene_strategy") or "follow_ref_vibe",
            "generation_mode": snap.get("generation_mode") or "script_direct",
            "review_mode": snap.get("review_mode") or ("always" if snap.get("pause_before_render") else "smart"),
            "show_hook_text": bool(snap.get("show_hook_text", True)),
            "show_subtitles": bool(snap.get("show_subtitles", True)),
            "show_cta_card": bool(snap.get("show_cta_card", True)),
            "params": snap.get("params") or {},
        }
    if is_platform:
        dto["rerun_from_step"] = t.rerun_from_step
        dto["engine_tier"] = t.engine_tier
        dto["total_cost_yuan"] = float(t.total_cost_yuan or 0)
        dto["timing"] = timing_summary
    return dto


def _check_module_enabled(db: Session, mode: str, role: Role | None) -> None:
    cfg = db.get(PlatformConfig, "modules")
    modules = cfg.value if cfg and isinstance(cfg.value, list) else []
    mod_map = {m.get("id"): m.get("status") for m in modules if isinstance(m, dict)}
    norm = (
        "clone" if mode in {"clone", "sofa_replicate"}
        else ("replicate" if mode in {"replicate", "video_replicate"}
        else ("drama" if mode in {"drama", "drama_commerce"}
        else ("ugc" if mode in {"ugc", "ugc_seeding"}
        else ("avatar" if mode in {"anchor", "anchor_lean"} else mode))))
    )
    st = mod_map.get(norm, "live")
    if st in {"coming", "hidden"}:
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前在管理后台设为「待开放/已隐藏」，请先在管理后台开启")
    if st == "beta" and (not role or role.id not in {"super_admin", "ops_lead"}):
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前仅对管理员/主管灰度开放")


def _assert_task_access(task: Task, user: User, role: Role | None) -> None:
    if not can_access_org(user, role, task.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权访问其他企业或他人的任务")


def _assert_video_access(video: VideoRecord, user: User, role: Role | None) -> None:
    if not can_access_org(user, role, video.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权访问其他企业或他人的视频")


@router.get("/tasks")
def list_tasks(
    limit: int = 100,
    mine_only: bool = False,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Studio task queue: ALWAYS scoped to caller's own org workspace (including platform super-admin).
    Cross-tenant global inspection lives in /admin.
    """
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    stmt = select(Task).where(Task.org_id == user.org_id).order_by(Task.created_at.desc())
    if mine_only:
        stmt = stmt.where(Task.user_id == user.id)
    rows = db.scalars(stmt.limit(min(limit, 300))).all()
    umap = _user_name_map(db, {t.user_id for t in rows})
    return {"items": [_task_dto(db, t, include_contracts=False, is_platform=is_plat, user_map=umap) for t in rows]}


@router.post("/tasks")
def create_task(
    body: TaskCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    ok_rl, retry_s = check_rate_limit("task_submit", user.id, max_requests=20, window_seconds=60)
    if not ok_rl:
        raise HTTPException(status_code=429, detail=f"任务提交过于频繁，请 {retry_s} 秒后再试")
    if idempotency_key:
        idem_stmt = select(Task).where(Task.idempotency_key == idempotency_key.strip())
        if not is_plat:
            idem_stmt = idem_stmt.where(Task.org_id == user.org_id)
        existing = db.scalars(idem_stmt).first()
        if existing:
            return _task_dto(db, existing, include_contracts=False, is_platform=is_plat)

    if body.mode not in MODE_TO_PIPELINE:
        raise HTTPException(status_code=400, detail=f"不支持的模式：{body.mode}")
    # Lookup engine tier credits before enforcing access & quota
    pipeline_type, mode_label = MODE_TO_PIPELINE[body.mode]
    engines_cfg_pre = db.get(PlatformConfig, "engines")
    eng_pre = next(
        (e for e in (engines_cfg_pre.value if engines_cfg_pre and isinstance(engines_cfg_pre.value, list) else []) if e.get("id") == body.engine_tier),
        None,
    )
    unit_est_credits = int((eng_pre or {}).get("credits") or 10)
    if pipeline_type == "drama_commerce":
        unit_est_credits = 12 if body.drama_quality_tier == "cinema_1080p" else 10
    elif pipeline_type == "ugc_seeding":
        unit_est_credits = 6 if (body.ugc_cost_tier == "volume_s20" and int(body.params.duration or 15) <= 15) else 8
    est_credits = unit_est_credits * max(1, min(3, int(body.batch_hooks or 1)))
    enforce_studio_access(
        db,
        mode=body.mode,
        user=user,
        role=role,
        batch_hooks=int(body.batch_hooks or 1),
        credits_needed=est_credits,
    )

    # Resolve product & image pool (enforce org isolation)
    prod = db.get(Product, body.product_id) if body.product_id else None
    if prod and not can_access_org(user, role, prod.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权引用其他租户的商品")
    image_ids = list(body.image_asset_ids or (prod.image_asset_ids if prod else []))
    if not image_ids:
        raise HTTPException(status_code=400, detail="请至少上传 1 张商品图片")
    for aid in image_ids:
        a_obj = db.get(Asset, aid)
        if not a_obj:
            raise HTTPException(status_code=400, detail=f"图片素材不存在：{aid}")
        if not can_access_org(user, role, a_obj.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail=f"无权引用素材：{aid}")

    # Security: enforce org isolation on reference video, host, location & mounted clips
    is_plat = is_platform_admin(user, role)
    if body.reference_video_asset_id:
        ref_a = db.get(Asset, body.reference_video_asset_id)
        if not ref_a:
            raise HTTPException(status_code=400, detail="参考视频素材不存在")
        if not can_access_org(user, role, ref_a.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail="无权引用其他租户的参考视频素材")
    if (body.reference_video_url or "").strip():
        try:
            _validate_public_url(body.reference_video_url.strip())
        except ValueError as exc:
            msg = str(exc) if is_plat else sanitize_user_error(str(exc))
            raise HTTPException(status_code=400, detail=msg) from exc
    if body.host_id:
        h_obj = db.get(HostProfile, body.host_id)
        if h_obj and not can_access_org(user, role, h_obj.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail="无权引用其他租户的主播档案")
    if body.location_id:
        l_obj = db.get(LocationProfile, body.location_id)
        if l_obj and not can_access_org(user, role, l_obj.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail="无权引用其他租户的拍摄场景")
    safe_mounted_clips: dict[str, Any] = {}
    for k_clip, v_aid in (body.mounted_shot_clips or {}).items():
        if v_aid:
            ca = db.get(Asset, str(v_aid))
            if not ca or not can_access_org(user, role, ca.org_id, allow_shared=True):
                raise HTTPException(status_code=403, detail="无权挂载其他租户的实拍素材")
            safe_mounted_clips[str(k_clip)] = str(v_aid)

    # Security (anti-arbitrage): non-platform users CANNOT override internal video/LLM model or provider
    req_video_model_id = body.video_model_id if is_plat else None
    req_video_provider = body.video_provider if is_plat else None
    req_llm_preset = (body.llm_preset or "").strip() or None if is_plat else None
    _FORBIDDEN_OVERRIDE_KEYS = {
        "video_model", "video_model_id", "video_provider", "llm_model", "override_llm_tool",
        "image_model", "image_model_code", "tool_code", "model_code", "provider", "credits_cost",
    }
    safe_overrides = (
        dict(body.production_overrides or {})
        if is_plat
        else {k: v for k, v in (body.production_overrides or {}).items() if str(k).lower() not in _FORBIDDEN_OVERRIDE_KEYS}
    )

    prod_name = (body.product_name or (prod.name if prod else "")).strip() or "未命名商品"
    prod_detail = (body.product_detail or (prod.detail if prod else "")).strip()
    # 口播链路把商品名称作为独立入参传给 step0/step1（v20261206 必填字段），
    # 不再拼进 商品详情，否则会在 step0 里被拆成一条假的商品事实。
    if pipeline_type != "anchor_lean" and prod_name and f"商品名称：{prod_name}" not in prod_detail:
        prod_detail = f"商品名称：{prod_name}\n{prod_detail}".strip()

    # Lookup engine tier overrides from Admin Console config
    engines_cfg = db.get(PlatformConfig, "engines")
    engine_row = next(
        (e for e in (engines_cfg.value if engines_cfg and isinstance(engines_cfg.value, list) else []) if e.get("id") == body.engine_tier),
        None,
    )
    credits_cost = int((engine_row or {}).get("credits") or 10)
    if pipeline_type in {"sofa_replicate", "video_replicate"}:
        if body.generation_mode == "per_shot":
            credits_cost = max(credits_cost * 3, 36)
        elif body.generation_mode == "script_direct":
            credits_cost = max(8, credits_cost - 2)
    elif pipeline_type == "drama_commerce":
        credits_cost = 12 if body.drama_quality_tier == "cinema_1080p" else 10
    elif pipeline_type == "ugc_seeding":
        credits_cost = 6 if (body.ugc_cost_tier == "volume_s20" and int(body.params.duration or 15) <= 15) else 8

    # 供应商与档位默认模型：同一档位在影跃/好猫上可以指向不同模型和清晰度，
    # 创建任务时解析一次并冻结进快照（后续后台改配置不会影响在途任务）。
    allowed_res = [str(x) for x in ((engine_row or {}).get("allowed_resolutions") or [])]
    video_families = list((engine_row or {}).get("allowed_families") or [])
    video_provider: str | None = None
    video_model_id: str | None = None
    plan: dict[str, Any] = {}
    effective_resolution = str(body.params.resolution)
    resolution_adjusted_from: str | None = None
    if pipeline_type != "img2vid":
        video_provider = resolve_video_provider(
            db,
            pipeline_type=pipeline_type,
            engine_row=engine_row,
            video_model_id=req_video_model_id,
            explicit_provider=req_video_provider,
        )
        plan = tier_plan(engine_row, video_provider, resolution=str(body.params.resolution))
        video_model_id = (
            req_video_model_id or pick_tier_model(db, plan) or (engine_row or {}).get("video_model")
        )
        allowed_res = plan.get("resolutions") or allowed_res
        video_families = plan.get("families") or video_families
        if pipeline_type == "ugc_seeding" and not req_video_model_id:
            # Let ugc_seeding._pick_ugc_model choose volume_s20 (yy-v-s72d ¥1.30) vs pro_s25 (yy-v-t25a ¥3.30)
            video_model_id = None
            video_families = []
        effective_resolution, resolution_adjusted_from = pick_resolution(
            str(body.params.resolution), plan, engine_row
        )

    # Reject a resolution the tier/model pool cannot deliver before spending six LLM steps.
    # Only the AI-video route is bound by model resolutions; img2vid renders with Remotion.
    if pipeline_type == "anchor_lean" and allowed_res and effective_resolution not in allowed_res:
        raise HTTPException(
            status_code=400,
            detail=f"该档位只支持 {'/'.join(allowed_res)}，当前选择 {body.params.resolution}",
        )
    # Standard recommended `high` tier respects Admin Console per-step bindings (e.g. Flash on
    # step0/step3, Pro on step1/2/4/5). A tier with an empty `llm_model` (e.g. the 1080p tier,
    # which only changes the video model) means the same thing: keep the per-step bindings.
    engine_llm = str((engine_row or {}).get("llm_model") or "").strip()
    override_llm = None if (body.engine_tier == "high" or not engine_llm) else engine_llm

    hook_variants = (
        SOFA_HOOK_VARIANTS
        if pipeline_type == "sofa_replicate"
        else GENERIC_HOOK_VARIANTS
        if pipeline_type == "video_replicate"
        else DRAMA_HOOK_VARIANTS
        if pipeline_type == "drama_commerce"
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
        row_ugc_persona = body.ugc_persona_id.strip() or "everyday_friend"
        if n_batch > 1:
            if pipeline_type == "ugc_seeding":
                u_label, u_persona, u_instr = UGC_MATRIX_VARIANTS[k % len(UGC_MATRIX_VARIANTS)]
                suffix = f"_{u_label}"
                row_ugc_persona = u_persona
                extra_req = (extra_req + f"\n素人矩阵变体要求：{u_instr}").strip()
            else:
                extra_req = (extra_req + f"\n开头变体要求：{hook_variants[k][1]}").strip()

        eff_show_hook = bool(body.show_hook_text)
        eff_show_cta = bool(body.show_cta_card)
        if pipeline_type == "ugc_seeding":
            if "show_hook_text" not in body.model_fields_set:
                eff_show_hook = False
            if "show_cta_card" not in body.model_fields_set:
                eff_show_cta = False

        snap: dict[str, Any] = {
            "product_id": prod.id if prod else body.product_id,
            "product_name": prod_name,
            "product_detail": prod_detail,
            "creative_requirements": extra_req,
            "matching_requirements": body.matching_requirements.strip(),
            "face_mask": bool(body.face_mask),
            "production_overrides": safe_overrides,
            "scene_style": body.scene_style.strip(),
            "scene_count": body.scene_count,
            "caption_style": body.caption_style,
            "plot_hint": body.plot_hint.strip(),
            "image_asset_ids": image_ids,
            "host_id": body.host_id or "Z001",
            "outfit_id": body.outfit_id or default_outfit_for(db, body.host_id or "Z001"),
            "location_id": body.location_id or "P001",
            "params": {**body.params.model_dump(), "resolution": effective_resolution},
            "override_llm_tool": override_llm,
            "llm_preset": req_llm_preset,
            "video_model_id": video_model_id,
            # Families this engine may use; frozen into the task so later config edits
            # cannot silently move an in-flight task to a different model pool.
            "video_families": video_families or None,
            "video_models": plan.get("models") or None,
            "video_provider": video_provider,
            **({"resolution_adjusted_from": resolution_adjusted_from} if resolution_adjusted_from else {}),
            "reference_video_asset_id": body.reference_video_asset_id,
            "reference_video_url": body.reference_video_url.strip(),
            "reference_video_notes": body.reference_video_notes.strip(),
            "blueprint_id": body.blueprint_id.strip(),
            "sofa_type": body.sofa_type,
            "sofa_dimensions": body.sofa_dimensions.strip(),
            "fabric_swatches": body.fabric_swatches.strip(),
            "custom_options": body.custom_options.strip(),
            "target_region": body.target_region.upper(),
            "human_presence": body.human_presence,
            "scene_strategy": body.scene_strategy or "follow_ref_vibe",
            "audio_strategy": body.audio_strategy or "auto",
            "overlay_style": body.overlay_style or "minimal_editorial",
            "generation_mode": body.generation_mode,
            "review_mode": (
                body.review_mode
                if body.review_mode in {"smart", "always", "never"}
                else ("always" if body.pause_before_render else ("smart" if pipeline_type in {"video_replicate", "drama_commerce", "ugc_seeding"} else "never"))
            ),
            "pause_before_render": bool(body.pause_before_render or body.review_mode == "always"),
            "drama_template_id": body.drama_template_id.strip() or "drama_bestie_slap",
            "drama_cast_mode": body.drama_cast_mode or "dual_actor",
            "drama_quality_tier": body.drama_quality_tier or "cost_opt",
            "drama_host_explicit": bool(body.drama_host_explicit),
            "drama_location_explicit": bool(body.drama_location_explicit),
            "ugc_format_id": body.ugc_format_id.strip() or "ugc_honest_review",
            "ugc_persona_id": row_ugc_persona,
            "ugc_cost_tier": body.ugc_cost_tier or "pro_s25",
            "ugc_host_explicit": bool(body.ugc_host_explicit),
            "ugc_location_explicit": bool(body.ugc_location_explicit),
            "prepare_only": bool(body.prepare_only),
            "keyframes_approved": False,
            "show_hook_text": eff_show_hook,
            "show_subtitles": bool(body.show_subtitles),
            "show_cta_card": eff_show_cta,
            "mounted_shot_clips": safe_mounted_clips,
            **({"voiceover_enabled": body.voiceover_enabled} if body.voiceover_enabled is not None else {}),
        }
        task = Task(
            id=new_id("task"),
            name=(body.name or f"{prod_name[:28]}_{mode_label}") + suffix,
            pipeline_type=pipeline_type,
            mode_label=mode_label,
            status="queued",
            progress=2,
            user_id=user.id,
            org_id=user.org_id,
            product_id=prod.id if prod else body.product_id,
            batch_id=batch_id,
            version=1,
            input_snapshot=snap,
            spec_summary=(
                f"{body.params.duration}s · {effective_resolution} · {body.params.ratio} · {body.params.language}"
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
        if user.org_id:
            org_obj = db.get(Organization, user.org_id)
            if org_obj:
                org_obj.used_credits = int(org_obj.used_credits or 0) + credits_cost
        created_tasks.append(task)

    db.commit()
    for t in created_tasks:
        dispatch_next_pending_step(t.id)

    if len(created_tasks) == 1:
        return _task_dto(db, created_tasks[0], include_contracts=False, is_platform=is_plat)
    return {"batch_id": batch_id, "items": [_task_dto(db, t, include_contracts=False, is_platform=is_plat) for t in created_tasks]}


@router.get("/tasks/{task_id}")
def get_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_task_access(t, user, role)
    return _task_dto(db, t, include_contracts=True, is_platform=is_plat)


@router.get("/tasks/{task_id}/steps")
def get_task_steps(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Platform-admin-only JSONB contract inspection."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    return {"task_id": task_id, "pipeline_type": t.pipeline_type, "steps": [_step_dto(r, include_contracts=True, is_platform=True) for r in rows]}


@router.post("/tasks/{task_id}/diagnose")
def diagnose_task(
    task_id: str,
    body: DiagnoseIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Requirement 2.2: AI analyzes all DB step contracts to pinpoint which step caused user dissatisfaction."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_task_access(t, user, role)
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
        msg = str(exc) if is_platform_admin(user, role) else sanitize_user_error(str(exc))
        raise HTTPException(status_code=404, detail=msg) from exc
    is_plat = is_platform_admin(user, role)
    diag_out: dict[str, Any] = {
        "id": diag.id,
        "task_id": diag.task_id,
        "root_cause_summary": diag.root_cause_summary,
        "suspected_steps": diag.suspected_steps,
        "recommended_rerun_step": diag.recommended_rerun_step,
        "fix_instructions": diag.fix_instructions,
        "reusable_steps": diag.reusable_steps,
        "created_at": diag.created_at.isoformat() if diag.created_at else None,
    }
    if is_plat:
        diag_out["model_used"] = diag.model_used
        diag_out["cost_yuan"] = float(diag.cost_yuan or 0)
    return diag_out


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
    user, role = ctx
    parent = db.get(Task, task_id)
    if not parent:
        raise HTTPException(status_code=404, detail="原任务不存在")
    _assert_task_access(parent, user, role)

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
        elif parent.pipeline_type == "drama_commerce":
            rerun_step = "drama_step1_script"
        elif parent.pipeline_type == "ugc_seeding":
            rerun_step = "ugc_step1_script"
        else:
            rerun_step = "rep_step2_script"

    next_ver = (parent.version or 1) + 1
    base_name = parent.name.rsplit("_v", 1)[0]
    new_snap = dict(parent.input_snapshot or {})
    new_snap["diagnosis_fix_prompt"] = combined_fb
    if body.video_model_id:
        # 换模型重改时同样按档位取该供应商的清晰度/模型族，避免出现
        # “模型换到 480p 那档、请求还写着 720p”这种自相矛盾的快照。
        redo_engine = get_engine_row(db, parent.engine_tier)
        redo_provider = resolve_video_provider(
            db,
            pipeline_type=parent.pipeline_type,
            engine_row=redo_engine,
            video_model_id=body.video_model_id,
        )
        redo_plan = tier_plan(redo_engine, redo_provider)
        new_snap["video_model_id"] = body.video_model_id
        new_snap["video_provider"] = redo_provider
        if redo_plan.get("families"):
            new_snap["video_families"] = redo_plan["families"]
        redo_params = dict(new_snap.get("params") or {})
        if redo_params.get("resolution"):
            res, adjusted = pick_resolution(str(redo_params["resolution"]), redo_plan, redo_engine)
            redo_params["resolution"] = res
            new_snap["params"] = redo_params
            if adjusted:
                new_snap["resolution_adjusted_from"] = adjusted
    # For chained v20261206 step5 redos (v2 -> v3), carry the latest succeeded director script
    if parent.pipeline_type == "anchor_lean" and rerun_step == "step5":
        parent_s5 = db.scalars(
            select(TaskStep)
            .where(TaskStep.task_id == parent.id, TaskStep.step_key == "step5", TaskStep.status == "succeeded")
            .order_by(TaskStep.attempt_no.desc())
            .limit(1)
        ).first()
        if parent_s5 and isinstance((parent_s5.output_contract or {}).get("详细分镜剧本"), str) and parent_s5.output_contract["详细分镜剧本"].strip():
            new_snap["prev_director_script"] = parent_s5.output_contract["详细分镜剧本"]

    child = Task(
        id=new_id("task"),
        name=f"{base_name}_v{next_ver}",
        pipeline_type=parent.pipeline_type,
        mode_label=parent.mode_label,
        status="queued",
        progress=10,
        user_id=user.id,
        org_id=parent.org_id or user.org_id,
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
def retry_failed_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Resume a failed task strictly from its failed step, keeping all succeeded upstream DB contracts!"""
    user, role = ctx
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_task_access(task, user, role)
    if task.status not in {"failed", "paused"}:
        raise HTTPException(status_code=400, detail="仅失败或暂停的任务支持重试")

    failed_steps = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id, TaskStep.status == "failed")
        .order_by(TaskStep.step_order.asc(), TaskStep.attempt_no.desc())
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


@router.post("/tasks/{task_id}/approve-keyframes")
def approve_sofa_keyframes(
    task_id: str,
    body: ApproveKeyframesIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Approve paused Sofa Replication keyframes (saving inline script/hybrid clip edits) and dispatch Step 4 -> 5."""
    user, role = ctx
    task = db.get(Task, task_id)
    if not task or task.pipeline_type not in {"sofa_replicate", "video_replicate", "drama_commerce", "ugc_seeding"}:
        raise HTTPException(status_code=404, detail="视频复刻/剧情/UGC 任务不存在")
    _assert_task_access(task, user, role)

    if task.pipeline_type == "ugc_seeding":
        s1 = get_latest_step(db, task_id, "ugc_step1_script")
        override_by_no = {item.shot_no: item for item in body.shots}
        if s1 and s1.output_contract and override_by_no:
            out1 = dict(s1.output_contract)
            new_beats = []
            for b in out1.get("beats") or []:
                bc = dict(b)
                ov = override_by_no.get(int(bc.get("beat_no") or 0))
                if ov:
                    if ov.voiceover_line is not None:
                        bc["spoken_line"] = ov.voiceover_line.strip()
                    if ov.on_screen_hook_text is not None:
                        bc["native_caption"] = ov.on_screen_hook_text.strip()
                    if ov.video_motion_prompt and ov.video_motion_prompt.strip():
                        bc["camera_and_action_en"] = ov.video_motion_prompt.strip()
                new_beats.append(bc)
            out1["beats"] = new_beats
            s1.output_contract = out1
        snap = dict(task.input_snapshot or {})
        snap["keyframes_approved"] = True
        snap["pause_before_render"] = False
        if body.show_hook_text is not None:
            snap["show_hook_text"] = body.show_hook_text
        if body.show_subtitles is not None:
            snap["show_subtitles"] = body.show_subtitles
        if body.show_cta_card is not None:
            snap["show_cta_card"] = body.show_cta_card
        task.input_snapshot = snap
        task.status = "queued"
        recalc_task_progress(db, task)
        db.commit()
        dispatch_next_pending_step(task.id)
        return _task_dto(db, task, include_contracts=True)

    if task.pipeline_type == "drama_commerce":
        s1 = get_latest_step(db, task_id, "drama_step1_script")
        override_by_no = {item.shot_no: item for item in body.shots}
        if s1 and s1.output_contract and override_by_no:
            out1 = dict(s1.output_contract)
            new_beats = []
            for b in out1.get("beats") or []:
                bc = dict(b)
                ov = override_by_no.get(int(bc.get("beat_no") or 0))
                if ov:
                    if ov.voiceover_line is not None:
                        bc["dialogue_line"] = ov.voiceover_line.strip()
                    if ov.on_screen_hook_text is not None:
                        bc["on_screen_hook_text"] = ov.on_screen_hook_text.strip()
                    if ov.video_motion_prompt and ov.video_motion_prompt.strip():
                        bc["camera_and_action_en"] = ov.video_motion_prompt.strip()
                new_beats.append(bc)
            out1["beats"] = new_beats
            s1.output_contract = out1
        snap = dict(task.input_snapshot or {})
        snap["keyframes_approved"] = True
        snap["pause_before_render"] = False
        if body.show_hook_text is not None:
            snap["show_hook_text"] = body.show_hook_text
        if body.show_subtitles is not None:
            snap["show_subtitles"] = body.show_subtitles
        if body.show_cta_card is not None:
            snap["show_cta_card"] = body.show_cta_card
        task.input_snapshot = snap
        task.status = "queued"
        recalc_task_progress(db, task)
        db.commit()
        dispatch_next_pending_step(task.id)
        return _task_dto(db, task, include_contracts=True)

    s2 = get_latest_step(db, task_id, "rep_step2_script")
    s3 = get_latest_step(db, task_id, "rep_step3_keyframe_fusion")
    override_by_no = {item.shot_no: item for item in body.shots}

    if s2 and s2.output_contract and override_by_no:
        out2 = dict(s2.output_contract)
        new_shots = []
        for sh in out2.get("shots") or []:
            sh_copy = dict(sh)
            ov = override_by_no.get(int(sh_copy.get("shot_no") or 0))
            if ov:
                if ov.voiceover_line is not None:
                    sh_copy["voiceover_line"] = ov.voiceover_line.strip()
                if ov.on_screen_hook_text is not None:
                    sh_copy["on_screen_hook_text"] = ov.on_screen_hook_text.strip()
                if ov.video_motion_prompt and ov.video_motion_prompt.strip():
                    sh_copy["video_motion_prompt"] = ov.video_motion_prompt.strip()
            new_shots.append(sh_copy)
        out2["shots"] = new_shots
        out2["full_voiceover"] = " ".join(s.get("voiceover_line", "") for s in new_shots if s.get("voiceover_line")).strip()
        s2.output_contract = out2

    if s3 and s3.output_contract and override_by_no:
        out3 = dict(s3.output_contract)
        new_kfs = []
        for kf in out3.get("fused_keyframes") or []:
            kf_copy = dict(kf)
            ov = override_by_no.get(int(kf_copy.get("shot_no") or 0))
            if ov and ov.override_clip_asset_id is not None:
                if ov.override_clip_asset_id:
                    clip_a = db.get(Asset, str(ov.override_clip_asset_id))
                    if not clip_a or not can_access_org(user, role, clip_a.org_id, allow_shared=True):
                        raise HTTPException(status_code=403, detail="无权挂载其他租户的实拍素材")
                kf_copy["override_clip_asset_id"] = ov.override_clip_asset_id or None
            new_kfs.append(kf_copy)
        out3["fused_keyframes"] = new_kfs
        s3.output_contract = out3

    snap = dict(task.input_snapshot or {})
    snap["keyframes_approved"] = True
    snap["pause_before_render"] = False
    if body.generation_mode in {"per_shot", "single_pass", "script_direct"}:
        snap["generation_mode"] = body.generation_mode
    if body.show_hook_text is not None:
        snap["show_hook_text"] = body.show_hook_text
    if body.show_subtitles is not None:
        snap["show_subtitles"] = body.show_subtitles
    if body.show_cta_card is not None:
        snap["show_cta_card"] = body.show_cta_card
    task.input_snapshot = snap
    task.status = "queued"
    recalc_task_progress(db, task)
    db.commit()

    dispatch_next_pending_step(task.id)
    return _task_dto(db, task, include_contracts=True)


@router.post("/tasks/{task_id}/shots/{shot_no}/redraw-keyframe")
def api_redraw_sofa_keyframe(
    task_id: str,
    shot_no: int,
    body: RedrawKeyframeIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Surgical ¥0.15 single-shot keyframe redraw keeping Master Living Room Anchor locked."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_task_access(t, user, role)
    try:
        kf = redraw_single_sofa_keyframe(
            db, task_id=task_id, shot_no=shot_no, custom_prompt_note=body.prompt_note
        )
    except ValueError as exc:
        msg = str(exc) if is_platform_admin(user, role) else sanitize_user_error(str(exc))
        raise HTTPException(status_code=400, detail=msg) from exc
    return {"ok": True, "keyframe": kf}


@router.post("/tasks/{task_id}/shots/{shot_no}/regenerate-video")
def api_regenerate_single_shot_video(
    task_id: str,
    shot_no: int,
    body: RegenShotVideoIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Surgical single-shot video regeneration: reuses step0..step3 + ALL other shots at ¥0 cost!"""
    user, role = ctx
    parent = db.get(Task, task_id)
    if not parent or parent.pipeline_type not in {"sofa_replicate", "video_replicate"}:
        raise HTTPException(status_code=404, detail="视频复刻任务不存在")
    _assert_task_access(parent, user, role)

    p4 = get_latest_step(db, parent.id, "rep_step4_shot_video_tts")
    parent_clips = list(((p4.output_contract or {}).get("shot_clips") or []) if p4 else [])
    reusable_clips = [c for c in parent_clips if int(c.get("shot_no") or 0) != shot_no]

    next_ver = (parent.version or 1) + 1
    base_name = parent.name.rsplit("_v", 1)[0]
    new_snap = dict(parent.input_snapshot or {})
    new_snap["pause_before_render"] = False
    new_snap["keyframes_approved"] = True
    new_snap["generation_mode"] = "per_shot"
    new_snap["diagnosis_fix_prompt"] = body.fix_instruction.strip()
    new_snap["preseeded_shot_clips"] = reusable_clips
    if body.video_model_id:
        new_snap["video_model_id"] = body.video_model_id

    child = Task(
        id=new_id("task"),
        name=f"{base_name}_镜{shot_no}重抽_v{next_ver}",
        pipeline_type=parent.pipeline_type,
        mode_label=parent.mode_label,
        status="queued",
        progress=65,
        user_id=user.id,
        org_id=parent.org_id or user.org_id,
        product_id=parent.product_id,
        parent_task_id=parent.id,
        version=next_ver,
        revision_feedback=body.fix_instruction.strip() or f"单镜重抽镜 #{shot_no}",
        revision_summary=f"单镜手术重抽 镜#{shot_no}（其余 {len(reusable_clips)} 镜 0 成本复用）",
        rerun_from_step="rep_step4_shot_video_tts",
        input_snapshot=new_snap,
        spec_summary=parent.spec_summary,
        engine_tier=parent.engine_tier,
        credits_cost=4,
    )
    db.add(child)
    db.flush()
    init_task_steps(db, child, copy_from_task_id=parent.id, rerun_from_step="rep_step4_shot_video_tts")

    # Apply inline script/clip edits for target shot onto child's copied step2/step3 contracts
    c2 = get_latest_step(db, child.id, "rep_step2_script")
    if c2 and c2.output_contract and (body.voiceover_line is not None or body.on_screen_hook_text is not None):
        out2 = dict(c2.output_contract)
        out2["shots"] = [
            {
                **sh,
                **({"voiceover_line": body.voiceover_line.strip()} if body.voiceover_line is not None else {}),
                **({"on_screen_hook_text": body.on_screen_hook_text.strip()} if body.on_screen_hook_text is not None else {}),
            }
            if int(sh.get("shot_no") or 0) == shot_no
            else sh
            for sh in (out2.get("shots") or [])
        ]
        c2.output_contract = out2
    c3 = get_latest_step(db, child.id, "rep_step3_keyframe_fusion")
    if c3 and c3.output_contract and body.override_clip_asset_id is not None:
        out3 = dict(c3.output_contract)
        out3["fused_keyframes"] = [
            {**kf, "override_clip_asset_id": body.override_clip_asset_id or None}
            if int(kf.get("shot_no") or 0) == shot_no
            else kf
            for kf in (out3.get("fused_keyframes") or [])
        ]
        c3.output_contract = out3

    recalc_task_progress(db, child)
    user.used_credits += child.credits_cost
    db.commit()

    dispatch_next_pending_step(child.id)
    return _task_dto(db, child, include_contracts=False)


@router.post("/tasks/{task_id}/remix-hooks")
def api_remix_sofa_hooks(
    task_id: str,
    body: RemixHooksIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Low-cost Hook Remix: reuses shots 2..N video & audio clips at ¥0, regenerating ONLY Shot #1 (0-3s Hook)!"""
    user, role = ctx
    parent = db.get(Task, task_id)
    if not parent or parent.pipeline_type not in {"sofa_replicate", "video_replicate", "drama_commerce", "ugc_seeding"}:
        raise HTTPException(status_code=404, detail="仅支持基于已完成的复刻、剧情带货或 UGC 种草任务裂变")
    _assert_task_access(parent, user, role)

    if parent.pipeline_type == "ugc_seeding":
        default_variants = [
            {"title": label, "persona_id": persona_id, "hook_instruction": desc}
            for label, persona_id, desc in UGC_MATRIX_VARIANTS[: body.count]
        ]
        variants = body.variants[:3] if body.variants else default_variants
        batch_id = new_id("batch")
        base_name = parent.name.rsplit("_v", 1)[0]
        p_snap = parent.input_snapshot or {}
        p_dur = int(((p_snap.get("params") or {}).get("duration")) or 15)
        u_cost = 6 if (p_snap.get("ugc_cost_tier") == "volume_s20" and p_dur <= 15) else 8
        created: list[Task] = []
        for idx, var in enumerate(variants, 1):
            title = str(var.get("title") or f"素人矩阵{idx}")
            persona_id = str(var.get("persona_id") or UGC_MATRIX_VARIANTS[(idx - 1) % len(UGC_MATRIX_VARIANTS)][1])
            instr = str(var.get("hook_instruction") or "切换全新真实素人视角与前 3 秒反广告感切入点")
            new_snap = dict(p_snap)
            new_snap["ugc_persona_id"] = persona_id
            new_snap["pause_before_render"] = False
            new_snap["review_mode"] = "smart"
            new_snap["keyframes_approved"] = False
            new_snap["diagnosis_fix_prompt"] = f"保留商品锁形与核心卖点，切换素人画像并重构前 3 秒真实口语切入点：{instr}"
            child = Task(
                id=new_id("task"),
                name=f"{base_name}_矩阵_{title}",
                pipeline_type="ugc_seeding",
                mode_label=parent.mode_label,
                status="queued",
                progress=5,
                user_id=user.id,
                org_id=parent.org_id or user.org_id,
                product_id=parent.product_id,
                batch_id=batch_id,
                parent_task_id=parent.id,
                version=(parent.version or 1) + 1,
                revision_feedback=instr,
                revision_summary=f"UGC 素人矩阵裂变｜{title}",
                input_snapshot=new_snap,
                spec_summary=parent.spec_summary,
                engine_tier=parent.engine_tier,
                credits_cost=u_cost,
            )
            db.add(child)
            db.flush()
            init_task_steps(db, child)
            recalc_task_progress(db, child)
            user.used_credits += child.credits_cost
            if user.org_id:
                org_obj = db.get(Organization, user.org_id)
                if org_obj:
                    org_obj.used_credits = int(org_obj.used_credits or 0) + child.credits_cost
            created.append(child)
        db.commit()
        for c in created:
            dispatch_next_pending_step(c.id)
        return {"batch_id": batch_id, "count": len(created), "items": [_task_dto(db, c, include_contracts=False) for c in created]}

    if parent.pipeline_type == "drama_commerce":
        default_variants = [
            {"title": label, "hook_instruction": desc}
            for label, desc in DRAMA_HOOK_VARIANTS[: body.count]
        ]
        variants = body.variants[:3] if body.variants else default_variants
        batch_id = new_id("batch")
        base_name = parent.name.rsplit("_v", 1)[0]
        created: list[Task] = []
        for idx, var in enumerate(variants, 1):
            title = str(var.get("title") or f"冲突开头{idx}")
            instr = str(var.get("hook_instruction") or "重构前 4 秒强情绪冲突开头")
            new_snap = dict(parent.input_snapshot or {})
            new_snap["pause_before_render"] = False
            new_snap["review_mode"] = "smart"
            new_snap["keyframes_approved"] = False
            new_snap["diagnosis_fix_prompt"] = f"保留商品卖点、角色穿搭与反转结局，重点重构第 1 幕（0–4 秒冲突钩子）：{instr}"
            child = Task(
                id=new_id("task"),
                name=f"{base_name}_裂变_{title}",
                pipeline_type="drama_commerce",
                mode_label=parent.mode_label,
                status="queued",
                progress=5,
                user_id=user.id,
                org_id=parent.org_id or user.org_id,
                product_id=parent.product_id,
                batch_id=batch_id,
                parent_task_id=parent.id,
                version=(parent.version or 1) + 1,
                revision_feedback=instr,
                revision_summary=f"剧情前 4 秒冲突钩子裂变｜{title}",
                input_snapshot=new_snap,
                spec_summary=parent.spec_summary,
                engine_tier=parent.engine_tier,
                credits_cost=10,
            )
            db.add(child)
            db.flush()
            init_task_steps(db, child)
            recalc_task_progress(db, child)
            user.used_credits += child.credits_cost
            created.append(child)
        db.commit()
        for c in created:
            dispatch_next_pending_step(c.id)
        return {"batch_id": batch_id, "count": len(created), "items": [_task_dto(db, c, include_contracts=False) for c in created]}

    p4 = get_latest_step(db, parent.id, "rep_step4_shot_video_tts")
    parent_clips = list(((p4.output_contract or {}).get("shot_clips") or []) if p4 else [])
    reusable_tail_clips = [c for c in parent_clips if int(c.get("shot_no") or 0) > 1]

    hook_pool = GENERIC_HOOK_VARIANTS if parent.pipeline_type == "video_replicate" else SOFA_HOOK_VARIANTS
    default_variants = [
        {"title": label, "hook_instruction": desc}
        for label, desc in hook_pool[: body.count]
    ]
    variants = body.variants[:3] if body.variants else default_variants
    batch_id = new_id("batch")
    base_name = parent.name.rsplit("_v", 1)[0]
    created: list[Task] = []

    for idx, var in enumerate(variants, 1):
        title = str(var.get("title") or f"Hook变体{idx}")
        instr = str(var.get("hook_instruction") or "前 3 秒打造全新高反差视觉钩子")
        new_snap = dict(parent.input_snapshot or {})
        new_snap["pause_before_render"] = False
        new_snap["keyframes_approved"] = True
        new_snap["generation_mode"] = "per_shot"
        new_snap["diagnosis_fix_prompt"] = f"仅重构镜头 #1（前 3 秒 Hook）：{instr}；保持第 2–N 镜与原片完全衔接。"
        new_snap["preseeded_shot_clips"] = reusable_tail_clips

        child = Task(
            id=new_id("task"),
            name=f"{base_name}_裂变_{title}",
            pipeline_type=parent.pipeline_type,
            mode_label=parent.mode_label,
            status="queued",
            progress=40,
            user_id=user.id,
            org_id=parent.org_id or user.org_id,
            product_id=parent.product_id,
            batch_id=batch_id,
            parent_task_id=parent.id,
            version=(parent.version or 1) + 1,
            revision_feedback=instr,
            revision_summary=f"低成本 Hook 裂变（复用第 2–{len(reusable_tail_clips) + 1} 镜省 65%+）｜{title}",
            rerun_from_step="rep_step4_shot_video_tts" if reusable_tail_clips else "rep_step2_script",
            input_snapshot=new_snap,
            spec_summary=parent.spec_summary,
            engine_tier=parent.engine_tier,
            credits_cost=4 if reusable_tail_clips else 8,
        )
        db.add(child)
        db.flush()
        start_step = "rep_step4_shot_video_tts" if reusable_tail_clips else "rep_step2_script"
        init_task_steps(db, child, copy_from_task_id=parent.id, rerun_from_step=start_step)

        # Customize Shot #1 hook text/motion in copied step2 contract when reusing tail clips directly
        c2 = get_latest_step(db, child.id, "rep_step2_script")
        if start_step == "rep_step4_shot_video_tts" and c2 and c2.output_contract:
            out2 = dict(c2.output_contract)
            shots2 = [dict(s) for s in (out2.get("shots") or [])]
            if shots2:
                if var.get("on_screen_hook_text"):
                    shots2[0]["on_screen_hook_text"] = str(var["on_screen_hook_text"])
                if var.get("voiceover_line"):
                    shots2[0]["voiceover_line"] = str(var["voiceover_line"])
                shots2[0]["video_motion_prompt"] = f"{shots2[0].get('video_motion_prompt', '')} | Hook变体要求：{instr}".strip()
                out2["shots"] = shots2
                c2.output_contract = out2

        recalc_task_progress(db, child)
        user.used_credits += child.credits_cost
        created.append(child)

    db.commit()
    for t in created:
        dispatch_next_pending_step(t.id)
    return {
        "batch_id": batch_id,
        "reused_tail_shots": len(reusable_tail_clips),
        "items": [_task_dto(db, t, include_contracts=False) for t in created],
    }


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.worker.celery_app import celery_app

    user, role = ctx
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_task_access(task, user, role)
    task.cancel_requested = True
    if task.status in {"queued", "running", "paused", "failed"}:
        task.status = "cancelled"
        refund_credits = int(task.credits_cost or 0)
        owner = db.get(User, task.user_id) if task.user_id else user
        if owner:
            owner.used_credits = max(0, int(owner.used_credits or 0) - refund_credits)
        if task.org_id:
            org_obj = db.get(Organization, task.org_id)
            if org_obj:
                org_obj.used_credits = max(0, int(org_obj.used_credits or 0) - refund_credits)

    steps = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task.id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    revoke_ids: list[str] = []
    for st in steps:
        if st.status == "pending":
            st.status = "cancelled"
            st.error_detail = "任务已取消，步骤未执行（¥0.00）"
            st.finished_at = utc_now()
            if st.celery_task_id:
                revoke_ids.append(st.celery_task_id)
        elif st.status == "running":
            st.error_detail = "已请求取消：当前在途单次调用结束后立即中止，不再执行后续步骤"
            if st.celery_task_id:
                revoke_ids.append(st.celery_task_id)
    recalc_task_progress(db, task)
    db.commit()

    # Best-effort revoke queued/prefetched Celery tasks so pending jobs never start on workers
    for cid in set(revoke_ids):
        try:
            celery_app.control.revoke(cid, terminate=False)
        except Exception:
            pass
    return _task_dto(db, task, include_contracts=False)


# ==============================================================================
# Video Library APIs
# ==============================================================================
@router.get("/videos")
def list_videos(
    mine_only: bool = False,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Studio video library: ALWAYS scoped to caller's own org workspace."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    stmt = select(VideoRecord).where(VideoRecord.org_id == user.org_id).order_by(VideoRecord.created_at.desc())
    if mine_only:
        my_task_ids = select(Task.id).where(Task.org_id == user.org_id, Task.user_id == user.id)
        stmt = stmt.where(or_(VideoRecord.created_by == user.id, VideoRecord.task_id.in_(my_task_ids)))
    rows = db.scalars(stmt.limit(200)).all()
    tids = [v.task_id for v in rows if v.task_id and not v.created_by]
    task_owner_map: dict[str, str | None] = {}
    if tids:
        for tid, uid in db.execute(select(Task.id, Task.user_id).where(Task.id.in_(tids))).all():
            task_owner_map[tid] = uid
    creator_ids = {(v.created_by or task_owner_map.get(v.task_id or "")) for v in rows}
    umap = _user_name_map(db, creator_ids)
    return {
        "items": [
            _video_dto(
                v,
                is_platform=is_plat,
                creator_id=v.created_by or task_owner_map.get(v.task_id or ""),
                creator_name=umap.get((v.created_by or task_owner_map.get(v.task_id or "")) or "", ""),
            )
            for v in rows
        ]
    }


@router.get("/videos/{video_id}/content")
def stream_video(
    video_id: str,
    sig: str | None = Query(default=None),
    opt_ctx: tuple[User, Role | None] | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    v = db.get(VideoRecord, video_id)
    if not v or not Path(v.file_path).is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    if not verify_media_token(sig, "video", video_id):
        if opt_ctx is None:
            raise HTTPException(status_code=401, detail="请先登录后播放视频")
        user, role = opt_ctx
        _assert_video_access(v, user, role)
    return FileResponse(
        v.file_path,
        media_type="video/mp4",
        filename=safe_download_filename(v.name, ".mp4"),
        headers={"Cache-Control": "private, max-age=3600"},
    )


def _sync_viral_video_to_asset(db: Session, v: VideoRecord, actor: User) -> Asset | None:
    """Promote a finished viral video into the Enterprise/Personal Asset Library (zero duplicate disk copies)."""
    fp = Path(v.file_path or "")
    target_org = v.org_id or actor.org_id
    sha = (v.sha256 or "").strip()
    if not sha and fp.is_file():
        sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        v.sha256 = sha

    # Deduplicate cleanly within the same org space by sha256 or file_path
    existing: Asset | None = None
    if sha:
        stmt = select(Asset).where(Asset.kind == "video", Asset.sha256 == sha)
        stmt = stmt.where(Asset.org_id == target_org) if target_org else stmt.where(Asset.org_id.is_(None))
        existing = db.scalars(stmt.limit(1)).first()
    if not existing and v.file_path:
        stmt = select(Asset).where(Asset.kind == "video", Asset.file_path == v.file_path)
        stmt = stmt.where(Asset.org_id == target_org) if target_org else stmt.where(Asset.org_id.is_(None))
        existing = db.scalars(stmt.limit(1)).first()

    base_tags = [t for t in ["爆款", v.mode_label] if t]
    if existing:
        existing.category = "reference_video"
        existing.tags = list(dict.fromkeys([*base_tags, *(existing.tags or [])]))[:12]
        if not existing.poster_asset_id and v.poster_asset_id:
            existing.poster_asset_id = v.poster_asset_id
        existing.meta = {
            **(existing.meta or {}),
            "viral_hit": True,
            "from_video_id": v.id,
            "pipeline_type": v.pipeline_type,
            "mode_label": v.mode_label,
        }
        return existing

    if not fp.is_file():
        return None

    data = fp.read_bytes()
    fname = safe_download_filename(v.name, ".mp4")
    cloud = sync_bytes_to_cloud_storage(
        db, data=data, sha256_hex=sha, filename=fname, mime="video/mp4", kind="video"
    )
    asset = Asset(
        id=new_id("asset"),
        org_id=target_org,
        created_by=actor.id,
        kind="video",
        title=(v.name or fname)[:180],
        category="reference_video",
        tags=list(dict.fromkeys(base_tags))[:12],
        filename=fname[:255],
        content_type="video/mp4",
        size_bytes=v.size_bytes or len(data),
        sha256=sha,
        file_path=str(fp),
        source_type="library",
        storage_backend=cloud["storage_backend"],
        storage_bucket=cloud["storage_bucket"],
        tos_key=cloud["tos_key"],
        storage_url=cloud["storage_url"],
        sync_status=cloud["sync_status"],
        width=v.width or 0,
        height=v.height or 0,
        duration_ms=v.duration_ms or 0,
        poster_asset_id=v.poster_asset_id,
        meta={
            "viral_hit": True,
            "from_video_id": v.id,
            "pipeline_type": v.pipeline_type,
            "mode_label": v.mode_label,
        },
    )
    db.add(asset)
    db.add(AuditLog(
        org_id=target_org,
        actor=actor.name,
        module="成品管理",
        detail=f"标记爆款成片「{v.name}」并同步沉淀至素材库（{asset.id}）",
    ))
    return asset


def _unmark_viral_asset_tag(db: Session, v: VideoRecord) -> None:
    target_org = v.org_id
    stmt = select(Asset).where(Asset.kind == "video")
    stmt = stmt.where(Asset.org_id == target_org) if target_org else stmt.where(Asset.org_id.is_(None))
    if v.sha256:
        stmt = stmt.where(or_(Asset.sha256 == v.sha256, Asset.file_path == v.file_path))
    else:
        stmt = stmt.where(Asset.file_path == v.file_path)
    for a in db.scalars(stmt).all():
        a.tags = [t for t in (a.tags or []) if t != "爆款"]
        if isinstance(a.meta, dict) and a.meta.get("viral_hit"):
            a.meta = {**a.meta, "viral_hit": False}


@router.patch("/videos/{video_id}")
def patch_video(
    video_id: str,
    body: VideoPatch,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    v = db.get(VideoRecord, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="视频不存在")
    _assert_video_access(v, user, role)
    if body.note is not None:
        v.note = body.note.strip()[:300]
    synced_asset: Asset | None = None
    if body.starred is not None:
        v.starred = body.starred
        if body.starred and body.sync_to_assets:
            synced_asset = _sync_viral_video_to_asset(db, v, user)
        elif not body.starred:
            _unmark_viral_asset_tag(db, v)
    if body.publish_status in {"ready", "published"}:
        v.publish_status = body.publish_status
    db.commit()
    dto = _video_dto(v, is_platform=is_platform_admin(user, role))
    if synced_asset:
        dto["viral_asset_id"] = synced_asset.id
        dto["synced_to_assets"] = True
    return dto


@router.post("/videos/batch-viral")
def batch_mark_viral_videos(
    body: BatchVideoIds,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Batch mark finished videos as viral hits and archive them into the Asset Library for reuse."""
    user, role = ctx
    marked = 0
    synced_ids: list[str] = []
    for vid_id in body.video_ids[:30]:
        v = db.get(VideoRecord, vid_id)
        if not v or not can_access_org(user, role, v.org_id, allow_shared=False):
            continue
        v.starred = True
        asset = _sync_viral_video_to_asset(db, v, user)
        if asset:
            synced_ids.append(asset.id)
        marked += 1
    if marked == 0:
        raise HTTPException(status_code=404, detail="未找到可标记的成片")
    db.commit()
    return {"ok": True, "marked": marked, "synced_asset_ids": synced_ids}


@router.delete("/videos/{video_id}")
def delete_video(
    video_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    v = db.get(VideoRecord, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="视频不存在")
    _assert_video_access(v, user, role)
    vid_org_id = v.org_id or user.org_id
    vid_name = v.name
    db.delete(v)
    db.add(AuditLog(
        org_id=vid_org_id,
        actor=user.name,
        module="成品管理",
        detail=f"删除成片「{vid_name}」（{video_id}）",
    ))
    db.commit()
    return {"ok": True, "id": video_id}


@router.post("/videos/batch-zip")
def batch_download_zip(
    body: BatchVideoIds,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for vid_id in body.video_ids[:30]:
            v = db.get(VideoRecord, vid_id)
            if v and can_access_org(user, role, v.org_id, allow_shared=False) and Path(v.file_path).is_file():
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
