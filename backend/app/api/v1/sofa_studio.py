"""Independent API Router for Sofa Commercial Video Studio (/api/v1/sofa-studio/*).

Strictly isolated from existing avatar / img2vid / sofa_replicate endpoints while sharing
the unified PostgreSQL task ledger, asset library, and Celery 4-queue workers.
"""
from __future__ import annotations

import hashlib
import mimetypes
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import can_access_org, enforce_studio_access, get_current_user, is_platform_admin
from app.core.database import get_db
from app.core.security import check_rate_limit, clean_public_text, sanitize_user_error
from app.models.entities import (
    Asset,
    HostProfile,
    LocationProfile,
    Organization,
    PlatformConfig,
    Product,
    Role,
    Task,
    TaskStep,
    User,
    VideoRecord,
    new_id,
    utc_now,
)
from app.pipelines.contracts import get_latest_step, init_task_steps, recalc_task_progress
from app.pipelines.skill_loader import resolve_host_and_location_media
from app.pipelines.sofa_studio import (
    ANCHOR_REVIEW_NEVER,
    MODEL_STRATEGIES,
    SCENE_ENGINE_AB_COMPARE,
    SCENE_ENGINE_DYNAMIC_V4,
    SCENE_ENGINE_STABLE,
    SCENE_ENGINES_CATALOG,
    SOFA_BUYING_ANGLES,
    SOFA_STUDIO_HOOK_ARCHETYPES,
    SOFA_STUDIO_MARKETS,
    SOFA_STUDIO_PLAYBOOKS,
    _collect_live_video_models,
    normalize_anchor_review_mode,
    normalize_scene_engine,
    preview_sofa_director_plan,
    redraw_sofa_studio_anchor,
    resolve_sofa_model_plan,
)
from app.worker.tasks import dispatch_next_pending_step

router = APIRouter(prefix="/sofa-studio", tags=["sofa-studio"])

CUSTOM_OPTION_PRESETS = [
    "厘米/英寸级尺寸自由定制",
    "100+ 面料与颜色任选",
    "L型 / U型 / 一字型模块自由组合",
    "左右贵妃位按户型互换",
    "坐垫软硬度（云感/适中/偏硬）可选",
    "免费寄送实体面料色卡",
    "发送客厅户型图免费出布局方案",
]

READY_FEATURE_PRESETS = [
    "纳米三防科技布 · 咖啡茶水一擦即净",
    "高密抗猫抓耐磨面料（宠物友好）",
    "全套外套可拆洗 / 机洗不缩水",
    "真空压缩盒装 · 窄门窄楼梯轻松入户",
    "高回弹云感深座深 · 久坐不塌陷",
    "3 秒顺滑展开变双人沙发床",
    "隐藏大容量储物箱（小户型神器）",
    "免工具 5 分钟卡扣极速拼装",
]


class SofaParamsIn(BaseModel):
    duration: int = 15
    ratio: str = "9:16"
    resolution: str = "720p"
    language: str = "英文"


class SofaEstimateIn(BaseModel):
    model_strategy: str = "flagship_sd25"
    video_model_id: str | None = None
    human_presence: str = "hands_and_sit"
    sofa_type: str = "ready_to_ship"
    duration: int = 15
    batch_hooks: int = 1
    custom_swatch_count: int = 0
    scene_engine: str = "stable_v3"


class SofaStudioTaskIn(BaseModel):
    name: str = ""
    product_id: str | None = None
    product_name: str = ""
    sofa_type: str = "ready_to_ship"  # ready_to_ship | made_to_order
    selling_points: str = ""
    sofa_dimensions: str = ""
    fabric_info: str = ""
    custom_options: list[str] = Field(default_factory=list)
    price_tier: str = "mid_high"  # value | mid_high | luxury
    creative_notes: str = ""

    image_asset_ids: list[str] = Field(default_factory=list)
    swatch_asset_ids: list[str] = Field(default_factory=list)
    room_asset_id: str | None = None
    host_asset_id: str | None = None
    location_id: str | None = None
    host_id: str | None = None
    outfit_id: str | None = None

    target_region: str = "US"
    playbook_id: str = "tactile_proof_ugc"
    buying_angle: str = "auto"  # auto | daily_annoyance_fix | save_vs_replace | gift_family_care | sensory_wow_proof
    human_presence: str = "hands_and_sit"  # product_only | hands_only | hands_and_sit | lifestyle_person | full_host
    audio_mode: str = "native_vo"  # native_vo | native_asmr | external_tts
    model_strategy: str = "flagship_sd25"
    video_model_id: str | None = None
    params: SofaParamsIn = Field(default_factory=SofaParamsIn)

    show_hook_text: bool = False
    show_subtitles: bool = True
    show_cta_card: bool = False
    overlay_style: str = "minimal_editorial"
    pause_for_anchor_review: bool = False
    anchor_review_mode: str = ""  # "" (legacy compat) | smart | always | never
    batch_hooks: int = 1
    scene_engine: str = "stable_v3"  # stable_v3 | dynamic_attr_v4 | ab_compare

    # Optional pre-approved preflight brief/script to skip duplicate LLM calls
    preflight_brief: dict[str, Any] | None = None
    preflight_script: dict[str, Any] | None = None


class ApproveAnchorsIn(BaseModel):
    note: str = ""
    hook_overlay_text: str | None = None
    edited_shots: list[dict[str, Any]] | None = None
    video_model_id: str | None = None


class RedrawAnchorIn(BaseModel):
    target: str  # master | shot_1 | custom_1
    feedback: str


class RegenShotIn(BaseModel):
    shot_no: int
    feedback: str = ""
    video_model_id: str | None = None


class SwitchModelRerunIn(BaseModel):
    model_strategy: str = "flagship_sd25"
    video_model_id: str | None = None
    note: str = ""


_SOFA_INTERNAL_RE = re.compile(r"seedance|magi|haomao|stable_v3|dynamic_attr|doubao|gemini|deepseek", re.I)

_STRATEGY_PUBLIC_TO_INTERNAL = {
    "standard_hd": "flagship_sd25",
    "fast_batch": "fast_test_sd20",
    "cinema_1080p": "luxury_magi2_1080p",
}
_STRATEGY_INTERNAL_TO_PUBLIC = {v: k for k, v in _STRATEGY_PUBLIC_TO_INTERNAL.items()}


def _resolve_strategy_id(raw: str | None) -> str:
    s = str(raw or "").strip()
    return _STRATEGY_PUBLIC_TO_INTERNAL.get(s, s or "flagship_sd25")


def _clean_sofa_spec(spec: str | None) -> str:
    parts = [p.strip() for p in str(spec or "").split("·") if p.strip()]
    return " · ".join(p for p in parts if not _SOFA_INTERNAL_RE.search(p))


def _sanitize_sofa_step_output(step_key: str, oc: dict[str, Any] | None) -> dict[str, Any]:
    """Expose ONLY clean UI fields required by the anchor review modal; NEVER expose prompts/models/costs."""
    if not isinstance(oc, dict):
        return {}
    if step_key == "sofa_step1_brief_diagnose":
        vt = oc.get("visual_truth") if isinstance(oc.get("visual_truth"), dict) else {}
        return {
            "visual_truth": {
                "exact_product_name_zh": vt.get("exact_product_name_zh") or "",
                "exact_product_name_en": vt.get("exact_product_name_en") or "",
            }
        }
    if step_key == "sofa_step2_director_script":
        return {
            "hook_overlay_text": oc.get("hook_overlay_text") or "",
            "hook_overlay_text_zh": oc.get("hook_overlay_text_zh") or "",
            "shots": [
                {
                    "shot_no": sh.get("shot_no"),
                    "start_sec": sh.get("start_sec"),
                    "end_sec": sh.get("end_sec"),
                    "shot_size": sh.get("shot_size") or "",
                    "camera_move": sh.get("camera_move") or "",
                    "voiceover": sh.get("voiceover") or "",
                    "voiceover_zh": sh.get("voiceover_zh") or "",
                    "caption_short": sh.get("caption_short") or "",
                    "conversion_reason": sh.get("conversion_reason") or "",
                    "retention_reason": sh.get("retention_reason") or "",
                }
                for sh in (oc.get("shots") or [])
                if isinstance(sh, dict)
            ],
        }
    if step_key == "sofa_step3_scene_anchors":
        audit = oc.get("fidelity_audit") if isinstance(oc.get("fidelity_audit"), dict) else {}
        clean_audit = {
            "fidelity_score": audit.get("fidelity_score"),
            "has_hard_defect": audit.get("has_hard_defect"),
            "form_factor_match": audit.get("form_factor_match"),
            "no_competing_background_furniture": audit.get("no_competing_background_furniture"),
            "text_watermark_removed": audit.get("text_watermark_removed"),
            "scene_attribute_match": audit.get("scene_attribute_match"),
            "defects_found": list(audit.get("defects_found") or []) if isinstance(audit.get("defects_found"), list) else [],
            "hard_defects_zh": list(audit.get("hard_defects_zh") or []) if isinstance(audit.get("hard_defects_zh"), list) else [],
            "plain_summary_zh": audit.get("plain_summary_zh") or "",
        }
        return {
            "master_anchor_asset_id": oc.get("master_anchor_asset_id") or "",
            "master_room_url": oc.get("master_room_url") or "",
            "custom_variant_anchors": [
                {
                    "variant_no": c.get("variant_no"),
                    "variant_name": c.get("variant_name") or "",
                    "asset_id": c.get("asset_id") or "",
                }
                for c in (oc.get("custom_variant_anchors") or [])
                if isinstance(c, dict)
            ],
            "shot_keyframes": [
                {"shot_no": k.get("shot_no"), "asset_id": k.get("asset_id") or ""}
                for k in (oc.get("shot_keyframes") or [])
                if isinstance(k, dict)
            ],
            "fidelity_audit": clean_audit,
        }
    return {}


def _step_dto(s: TaskStep, include_contracts: bool = False, *, is_platform: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": s.id,
        "step_key": s.step_key,
        "step_label": s.step_label if is_platform else clean_public_text(s.step_label),
        "step_order": s.step_order,
        "status": s.status,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "finished_at": s.finished_at.isoformat() if s.finished_at else None,
    }
    if is_platform:
        d.update(
            {
                "queue_name": s.queue_name,
                "tool_code": s.tool_code,
                "actual_model": s.actual_model,
                "cost_yuan": float(s.cost_yuan or 0),
                "latency_ms": s.latency_ms,
                "error_detail": s.error_detail,
                "artifact_ids": list(s.artifact_ids or []),
                "validation_report": s.validation_report or {},
            }
        )
        if include_contracts:
            d["output_contract"] = s.output_contract or {}
    else:
        d["error_detail"] = sanitize_user_error(s.error_detail) if s.error_detail else None
        if include_contracts:
            clean_oc = _sanitize_sofa_step_output(s.step_key, s.output_contract)
            if clean_oc:
                d["output_contract"] = clean_oc
    return d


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
        .order_by(TaskStep.step_order, TaskStep.attempt_no.desc())
    ).all()
    seen: set[str] = set()
    ordered: list[TaskStep] = []
    for r in rows:
        if r.step_key not in seen:
            seen.add(r.step_key)
            ordered.append(r)

    vid = db.scalars(
        select(VideoRecord).where(VideoRecord.task_id == t.id).order_by(VideoRecord.created_at.desc()).limit(1)
    ).first()
    video_dto = None
    if vid:
        video_dto = {
            "id": vid.id,
            "name": vid.name,
            "mode_label": vid.mode_label,
            "spec_summary": vid.spec_summary if is_platform else _clean_sofa_spec(vid.spec_summary),
            "duration_ms": vid.duration_ms,
            "width": vid.width,
            "height": vid.height,
            "poster_url": f"/api/v1/assets/{vid.poster_asset_id}/content" if vid.poster_asset_id else None,
            "stream_url": f"/api/v1/videos/{vid.id}/content",
            "created_at": vid.created_at.isoformat() if vid.created_at else None,
        }
        if is_platform:
            video_dto["model_used"] = vid.model_used
            video_dto["total_cost_yuan"] = float(vid.total_cost_yuan or 0)

    snap_dict = t.input_snapshot or {}
    eng = normalize_scene_engine(snap_dict.get("scene_engine"))
    ab_gid = snap_dict.get("ab_group_id") or (t.batch_id if str(t.batch_id or "").startswith("sofaab_") else None)

    creator_name = (user_map or {}).get(t.user_id or "", "") if t.user_id else ""
    if t.user_id and not creator_name and user_map is None:
        u_obj = db.get(User, t.user_id)
        creator_name = u_obj.name if u_obj else ""

    dto: dict[str, Any] = {
        "id": t.id,
        "org_id": t.org_id,
        "created_by": t.user_id,
        "creator_name": creator_name,
        "name": t.name,
        "pipeline_type": t.pipeline_type,
        "mode_label": t.mode_label,
        "status": t.status,
        "progress": t.progress,
        "current_step": t.current_step,
        "version": t.version,
        "parent_task_id": t.parent_task_id,
        "batch_id": t.batch_id,
        "spec_summary": t.spec_summary if is_platform else _clean_sofa_spec(t.spec_summary),
        "credits_cost": int(t.credits_cost or 0),
        "error_message": t.error_message if is_platform else (sanitize_user_error(t.error_message) if t.error_message else None),
        "steps": [_step_dto(s, include_contracts=include_contracts, is_platform=is_platform) for s in ordered],
        "video": video_dto,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }
    if is_platform:
        dto.update(
            {
                "scene_engine": eng,
                "ab_group_id": ab_gid,
                "anchor_review_mode": normalize_anchor_review_mode(snap_dict),
                "auto_approved_by_ai": bool(snap_dict.get("auto_approved_by_ai")),
                "auto_approved_reason": snap_dict.get("auto_approved_reason") or "",
                "pause_reason_zh": snap_dict.get("pause_reason_zh") or "",
                "total_cost_yuan": float(t.total_cost_yuan or 0),
                "input_snapshot": snap_dict,
            }
        )
    else:
        dto["input_snapshot"] = {
            "product_name": snap_dict.get("product_name") or "",
            "target_region": snap_dict.get("target_region") or "US",
            "sofa_type": snap_dict.get("sofa_type") or "ready_to_ship",
            "params": snap_dict.get("params") or {},
            "image_asset_ids": snap_dict.get("image_asset_ids") or [],
        }
    return dto


def _assert_sofa_task_access(t: Task, user: User, role: Role | None) -> None:
    if not can_access_org(user, role, t.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权访问其他企业或他人的沙发任务")


@router.get("/catalog")
def get_sofa_studio_catalog(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return markets, buying angles, conversion playbooks, specs & UI settings (sanitized for non-platform users)."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    specs_row = db.get(PlatformConfig, "specs")
    ui_row = db.get(PlatformConfig, "ui_settings")
    mods_row = db.get(PlatformConfig, "modules")
    if is_plat:
        strategies_out = list(MODEL_STRATEGIES.values())
        scene_eng_out = SCENE_ENGINES_CATALOG
        avail_models = _collect_live_video_models(db)
    else:
        strategies_out = [
            {
                "id": _STRATEGY_INTERNAL_TO_PUBLIC.get(str(s.get("id") or ""), str(s.get("id") or "")),
                "label": _clean_sofa_spec(s.get("label") or s.get("name") or "") or "标准高清引擎",
                "resolution": s.get("resolution") or "720p",
                "badge": s.get("badge") or "",
            }
            for s in MODEL_STRATEGIES.values()
        ]
        scene_eng_out = [
            {"id": se.get("id"), "label": se.get("label"), "desc": se.get("desc")}
            for se in SCENE_ENGINES_CATALOG
            if isinstance(se, dict)
        ]
        avail_models = []
    raw_specs = specs_row.value if specs_row and isinstance(specs_row.value, dict) else {}
    if is_plat:
        specs_out = raw_specs
    else:
        specs_out = dict(raw_specs)
        if isinstance(specs_out.get("resolutions"), list):
            _paren_re = re.compile(r"\s*[\(（][^\)）]*(?:seedance|seedream|magi|remotion|ffmpeg|gemini|doubao|deepseek|yingyue|haomao|volces)[^\)）]*[\)）]", re.I)
            specs_out["resolutions"] = [
                {**r, "label": _paren_re.sub("", str(r.get("label") or "")).strip()} if isinstance(r, dict) else r
                for r in specs_out["resolutions"]
            ]
    if is_plat:
        playbooks_out = list(SOFA_STUDIO_PLAYBOOKS.values())
    else:
        playbooks_out = [
            {
                **pb,
                "recommended_strategy": _STRATEGY_INTERNAL_TO_PUBLIC.get(
                    str(pb.get("recommended_strategy") or ""),
                    str(pb.get("recommended_strategy") or "standard_hd"),
                ),
            }
            for pb in SOFA_STUDIO_PLAYBOOKS.values()
        ]
    return {
        "markets": list(SOFA_STUDIO_MARKETS.values()),
        "buying_angles": list(SOFA_BUYING_ANGLES.values()),
        "playbooks": playbooks_out,
        "hook_archetypes": [
            {"label": lbl, "id": hid, "desc": desc}
            for lbl, hid, desc in SOFA_STUDIO_HOOK_ARCHETYPES
        ],
        "model_strategies": strategies_out,
        "scene_engines": scene_eng_out,
        "available_video_models": avail_models,
        "custom_option_presets": CUSTOM_OPTION_PRESETS,
        "ready_feature_presets": READY_FEATURE_PRESETS,
        "specs": specs_out,
        "ui_settings": ui_row.value if ui_row and isinstance(ui_row.value, dict) else {"show_price_in_studio": False},
        "modules": mods_row.value if mods_row and isinstance(mods_row.value, list) else [],
    }


@router.post("/estimate")
def estimate_sofa_studio_plan(
    body: SofaEstimateIn,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Platform-admin-only internal model selection rationale and cost breakdown."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    return resolve_sofa_model_plan(
        db,
        strategy_id=body.model_strategy,
        explicit_video_model_id=body.video_model_id,
        human_presence=body.human_presence,
        sofa_type=body.sofa_type,
        duration=body.duration,
        batch_hooks=body.batch_hooks,
        custom_swatch_count=body.custom_swatch_count,
        scene_engine=body.scene_engine,
    )


@router.post("/preview-plan")
def api_preview_sofa_plan(
    body: SofaStudioTaskIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Platform-admin-only internal director prompt preview."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    if not body.image_asset_ids and not body.product_id:
        raise HTTPException(status_code=400, detail="请至少上传 1 张沙发实拍图或从 SKU 库选择一款沙发")
    payload = body.model_dump()
    if body.product_id and not payload["image_asset_ids"]:
        prod = db.get(Product, body.product_id)
        if prod:
            payload["image_asset_ids"] = list(prod.image_asset_ids or [])
            if not payload["product_name"]:
                payload["product_name"] = prod.name
            if not payload["selling_points"]:
                payload["selling_points"] = prod.detail or ""
    if not payload["image_asset_ids"]:
        raise HTTPException(status_code=400, detail="未检测到有效沙发图片，请先上传至少 1 张沙发图片")
    try:
        return preview_sofa_director_plan(db, payload)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=sanitize_user_error(str(exc)) or "策划预演失败，请稍后重试") from None


def _ensure_library_image_asset(
    db: Session,
    *,
    file_path: Path,
    tos_key: str | None,
    category: str,
    title: str,
    tags: list[str],
) -> str | None:
    """Idempotently resolve a built-in/library image file into an Asset row (reused by sha256)."""
    if not file_path or not file_path.is_file():
        return None
    raw = file_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    existing = db.scalars(
        select(Asset).where(Asset.sha256 == sha, Asset.kind == "image").limit(1)
    ).first()
    if existing and existing.file_path and Path(existing.file_path).is_file():
        if tos_key and not existing.tos_key:
            existing.tos_key = tos_key
            existing.storage_backend = "tos"
            existing.sync_status = "synced"
            db.flush()
        return existing.id

    ctype = mimetypes.guess_type(file_path.name)[0] or "image/jpeg"
    w, h = 0, 0
    try:
        from PIL import Image

        with Image.open(file_path) as im:
            w, h = im.width, im.height
    except Exception:
        pass

    ast = Asset(
        id=new_id("asset"),
        kind="image",
        title=title[:180],
        category=category,
        tags=tags,
        filename=file_path.name[:240],
        content_type=ctype,
        size_bytes=len(raw),
        sha256=sha,
        file_path=str(file_path.resolve()),
        source_type="library",
        storage_backend="tos" if tos_key else "local",
        tos_key=tos_key or None,
        sync_status="synced" if tos_key else "local_only",
        width=w,
        height=h,
        meta={"library_source": category},
    )
    db.add(ast)
    db.flush()
    return ast.id


@router.post("/tasks")
def create_sofa_studio_task(
    body: SofaStudioTaskIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Create 1 (or 3 hook A/B split-test) sofa_studio video generation task(s)."""
    user, _role = ctx
    image_ids = list(body.image_asset_ids or [])
    prod_name = body.product_name.strip()
    selling_points = body.selling_points.strip()

    # Resolve library location_id -> room_asset_id & library host_id (+outfit_id) -> host_asset_id
    resolved_room_asset_id: str | None = body.room_asset_id
    resolved_location_id: str | None = (body.location_id or "").strip() or None
    if not resolved_room_asset_id and resolved_location_id:
        loc_row = db.get(LocationProfile, resolved_location_id)
        if loc_row and loc_row.image_asset_id and db.get(Asset, loc_row.image_asset_id):
            resolved_room_asset_id = loc_row.image_asset_id
        else:
            media = resolve_host_and_location_media(db, "", "", resolved_location_id)
            loc_img = media.get("location_image")
            if loc_img:
                resolved_room_asset_id = _ensure_library_image_asset(
                    db,
                    file_path=Path(loc_img),
                    tos_key=media.get("location_tos_key"),
                    category="scene",
                    title=(loc_row.name if loc_row else resolved_location_id),
                    tags=["sofa_studio", "location_library", resolved_location_id],
                )

    resolved_host_asset_id: str | None = body.host_asset_id
    resolved_host_id: str | None = (body.host_id or "").strip() or None
    resolved_outfit_id: str | None = (body.outfit_id or "").strip() or None
    if not resolved_host_asset_id and resolved_host_id:
        host_row = db.get(HostProfile, resolved_host_id)
        eff_outfit = resolved_outfit_id or (host_row.default_outfit if host_row and host_row.default_outfit else "C002")
        resolved_outfit_id = eff_outfit
        media = resolve_host_and_location_media(db, resolved_host_id, eff_outfit, "")
        host_img = media.get("host_image")
        if host_img:
            resolved_host_asset_id = _ensure_library_image_asset(
                db,
                file_path=Path(host_img),
                tos_key=media.get("host_tos_key"),
                category="host",
                title=f"{host_row.name if host_row else resolved_host_id} ({eff_outfit})",
                tags=["sofa_studio", "host_library", resolved_host_id, eff_outfit],
            )
        elif host_row and host_row.image_asset_id and db.get(Asset, host_row.image_asset_id):
            resolved_host_asset_id = host_row.image_asset_id

    prod: Product | None = db.get(Product, body.product_id) if body.product_id else None
    if prod and not can_access_org(user, _role, prod.org_id, allow_shared=False):
        raise HTTPException(status_code=403, detail="无权引用其他租户的商品")
    if prod:
        if not image_ids:
            image_ids = list(prod.image_asset_ids or [])
        if not prod_name:
            prod_name = prod.name
        if not selling_points:
            selling_points = prod.detail or ""
    for aid in image_ids:
        a_obj = db.get(Asset, aid)
        if not a_obj:
            raise HTTPException(status_code=400, detail=f"图片素材不存在：{aid}")
        if not can_access_org(user, _role, a_obj.org_id, allow_shared=True):
            raise HTTPException(status_code=403, detail=f"无权引用素材：{aid}")
    if not image_ids:
        raise HTTPException(status_code=400, detail="请至少上传 1 张沙发实拍参考图")
    if not prod_name:
        prod_name = "定制高定沙发" if body.sofa_type == "made_to_order" else "爆款成品沙发"

    market_code = body.target_region.upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    params_dict = body.params.model_dump()
    duration_sec = max(5, min(30, int(params_dict.get("duration") or 15)))
    params_dict["duration"] = duration_sec

    req_engine = normalize_scene_engine(body.scene_engine)
    is_ab_compare = req_engine == SCENE_ENGINE_AB_COMPARE

    resolved_strategy = _resolve_strategy_id(body.model_strategy)
    n_batch = 1 if is_ab_compare else max(1, min(3, int(body.batch_hooks or 1)))
    est_credits_each = 6 if resolved_strategy == "fast_test_sd20" else 10
    est_credits_total = est_credits_each * (2 if is_ab_compare else n_batch)
    ok_rl, retry_s = check_rate_limit("sofa_submit", user.id, max_requests=20, window_seconds=60)
    if not ok_rl:
        raise HTTPException(status_code=429, detail=f"任务提交过于频繁，请 {retry_s} 秒后再试")
    enforce_studio_access(
        db,
        mode="sofa_studio",
        user=user,
        role=_role,
        batch_hooks=n_batch,
        credits_needed=est_credits_total,
    )
    ab_group_id = new_id("sofaab") if is_ab_compare else None
    batch_id = ab_group_id if is_ab_compare else (new_id("sofabatch") if n_batch > 1 else None)
    mode_label = "沙发定制广告" if body.sofa_type == "made_to_order" else "沙发成品广告"

    run_specs: list[tuple[str, str, int]] = (
        [(SCENE_ENGINE_STABLE, "_[经典客厅]", 0), (SCENE_ENGINE_DYNAMIC_V4, "_[智能实景]", 0)]
        if is_ab_compare
        else [(req_engine, "", k) for k in range(n_batch)]
    )

    created: list[Task] = []
    for run_engine, eng_suffix, k in run_specs:
        run_model_plan = resolve_sofa_model_plan(
            db,
            strategy_id=resolved_strategy,
            explicit_video_model_id=body.video_model_id,
            human_presence=body.human_presence,
            sofa_type=body.sofa_type,
            duration=duration_sec,
            batch_hooks=1 if is_ab_compare else body.batch_hooks,
            custom_swatch_count=len(body.swatch_asset_ids or []),
            scene_engine=run_engine,
        )
        run_params_dict = dict(params_dict)
        run_params_dict["resolution"] = run_model_plan["effective_resolution"]
        credits_per_task = (
            14
            if run_model_plan["generation_mode"] == "hybrid_shot_by_shot"
            else (6 if resolved_strategy == "fast_test_sd20" else 10)
        )
        hook_lbl, hook_id, hook_desc = SOFA_STUDIO_HOOK_ARCHETYPES[k % len(SOFA_STUDIO_HOOK_ARCHETYPES)]
        suffix = (f"_{hook_lbl}" if n_batch > 1 else "") + eng_suffix
        # Only reuse preflight script directly for single-task creation with matching engine (A/B compare must run cleanly independent!)
        use_preflight_brief = (
            body.preflight_brief
            if (not is_ab_compare and isinstance(body.preflight_brief, dict))
            else None
        )
        use_preflight_script = (
            body.preflight_script
            if (not is_ab_compare and n_batch == 1 and isinstance(body.preflight_script, dict))
            else None
        )

        eff_review_mode = normalize_anchor_review_mode(
            {
                "anchor_review_mode": body.anchor_review_mode,
                "pause_for_anchor_review": body.pause_for_anchor_review,
            }
        )
        snap: dict[str, Any] = {
            "product_id": prod.id if prod else body.product_id,
            "product_name": prod_name,
            "sofa_type": body.sofa_type,
            "selling_points": selling_points,
            "sofa_dimensions": body.sofa_dimensions.strip(),
            "fabric_info": body.fabric_info.strip(),
            "custom_options": list(body.custom_options or []),
            "price_tier": body.price_tier,
            "creative_notes": body.creative_notes.strip(),
            "image_asset_ids": image_ids,
            "swatch_asset_ids": list(body.swatch_asset_ids or []),
            "room_asset_id": resolved_room_asset_id,
            "host_asset_id": resolved_host_asset_id,
            "location_id": resolved_location_id,
            "host_id": resolved_host_id,
            "outfit_id": resolved_outfit_id,
            "target_region": market_code,
            "playbook_id": body.playbook_id,
            "buying_angle": hook_id if n_batch > 1 else body.buying_angle,
            "human_presence": body.human_presence,
            "audio_mode": body.audio_mode,
            "model_strategy": resolved_strategy,
            "video_model_id": body.video_model_id,
            "model_plan": run_model_plan,
            "params": run_params_dict,
            "show_hook_text": bool(body.show_hook_text),
            "show_subtitles": bool(body.show_subtitles),
            "show_cta_card": bool(body.show_cta_card),
            "overlay_style": body.overlay_style,
            "anchor_review_mode": eff_review_mode,
            "pause_for_anchor_review": eff_review_mode != ANCHOR_REVIEW_NEVER,
            "anchors_approved": False,
            "scene_engine": run_engine,
            **({"ab_group_id": ab_group_id} if ab_group_id else {}),
            "hook_variant_id": hook_id if n_batch > 1 else "",
            "hook_variant_hint": hook_desc if n_batch > 1 else "",
            **({"preflight_brief": use_preflight_brief} if use_preflight_brief else {}),
            **({"preflight_script": use_preflight_script} if use_preflight_script else {}),
        }

        eng_tag = " · ✨ 智能实景" if run_engine == SCENE_ENGINE_DYNAMIC_V4 else " · 🏠 经典客厅"
        t = Task(
            id=new_id("task"),
            name=(body.name.strip() or f"{prod_name[:22]}_{market_code}") + suffix,
            pipeline_type="sofa_studio",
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
                f"{duration_sec}s · {run_params_dict['resolution']} · {run_params_dict['ratio']} · "
                f"{market['flag']} {market_code} · {run_model_plan['primary_model']['family']}{eng_tag}"
            ),
            engine_tier=resolved_strategy,
            credits_cost=credits_per_task,
        )
        db.add(t)
        db.flush()
        init_task_steps(db, t)
        user.used_credits += credits_per_task
        if user.org_id:
            org_obj = db.get(Organization, user.org_id)
            if org_obj:
                org_obj.used_credits = int(org_obj.used_credits or 0) + credits_per_task
        created.append(t)

    db.commit()
    for t in created:
        dispatch_next_pending_step(t.id)

    is_plat = is_platform_admin(user, _role)
    if len(created) == 1:
        return _task_dto(db, created[0], include_contracts=False, is_platform=is_plat)
    return {
        "batch_id": batch_id,
        "ab_group_id": ab_group_id,
        "items": [_task_dto(db, t, include_contracts=False, is_platform=is_plat) for t in created],
    }


@router.get("/tasks")
def list_sofa_studio_tasks(
    limit: int = 30,
    mine_only: bool = False,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List recent sofa_studio tasks strictly scoped to caller's own org workspace."""
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    stmt = select(Task).where(Task.pipeline_type == "sofa_studio", Task.org_id == user.org_id)
    if mine_only:
        stmt = stmt.where(Task.user_id == user.id)
    rows = db.scalars(stmt.order_by(Task.created_at.desc()).limit(max(1, min(100, limit)))).all()
    uids = [t.user_id for t in rows if t.user_id]
    umap = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(uids))).all()} if uids else {}
    return {"items": [_task_dto(db, t, include_contracts=False, is_platform=is_plat, user_map=umap) for t in rows]}


@router.get("/tasks/{task_id}")
def get_sofa_studio_task(
    task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    is_plat = is_platform_admin(user, role)
    t = db.get(Task, task_id)
    if not t or t.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="未找到该沙发视频生成任务")
    _assert_sofa_task_access(t, user, role)
    return _task_dto(db, t, include_contracts=True, is_platform=is_plat)


@router.post("/tasks/{task_id}/approve-anchors")
def api_approve_anchors(
    task_id: str,
    body: ApproveAnchorsIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Approve paused scene/shot anchor images (optionally saving edited script/VO) and resume video generation."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t or t.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_sofa_task_access(t, user, role)

    # Persist any inline script / voiceover / caption edits made in the review modal before rendering video
    if body.edited_shots or body.hook_overlay_text is not None:
        s2 = get_latest_step(db, t.id, "sofa_step2_director_script")
        if s2 and isinstance(s2.output_contract, dict):
            sc = dict(s2.output_contract)
            if body.hook_overlay_text is not None:
                sc["hook_overlay_text"] = body.hook_overlay_text.strip()
            if body.edited_shots:
                edit_map = {int(x.get("shot_no", 0)): x for x in body.edited_shots if isinstance(x, dict)}
                new_shots = []
                for sh in list(sc.get("shots") or []):
                    sh_copy = dict(sh)
                    ed = edit_map.get(int(sh_copy.get("shot_no", 0)))
                    if ed:
                        for fld in ("voiceover", "caption_short", "visual_physics"):
                            if fld in ed and ed[fld] is not None:
                                sh_copy[fld] = str(ed[fld])
                    new_shots.append(sh_copy)
                sc["shots"] = new_shots
            s2.output_contract = sc

    snap = dict(t.input_snapshot or {})
    snap["anchors_approved"] = True
    if body.note.strip():
        snap["anchor_approval_note"] = body.note.strip()
    if body.video_model_id and body.video_model_id.strip():
        snap["video_model_id"] = body.video_model_id.strip()
        params = dict(snap.get("params") or {})
        new_plan = resolve_sofa_model_plan(
            db,
            strategy_id=str(snap.get("model_strategy") or "flagship_sd25"),
            explicit_video_model_id=body.video_model_id.strip(),
            human_presence=str(snap.get("human_presence") or "hands_and_sit"),
            sofa_type=str(snap.get("sofa_type") or "ready_to_ship"),
            duration=int(params.get("duration") or 15),
            batch_hooks=1,
            custom_swatch_count=len(snap.get("swatch_asset_ids") or []),
            scene_engine=str(snap.get("scene_engine") or "stable_v3"),
        )
        snap["model_plan"] = new_plan
    t.input_snapshot = snap
    if t.status == "paused":
        t.status = "running"
    t.updated_at = utc_now()
    db.commit()
    dispatch_next_pending_step(t.id)
    return _task_dto(db, t, include_contracts=True, is_platform=is_platform_admin(user, role))


@router.post("/tasks/{task_id}/redraw-anchor")
def api_redraw_anchor(
    task_id: str,
    body: RedrawAnchorIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Redraw a single anchor or shot keyframe with user feedback before committing video spend."""
    user, role = ctx
    t = db.get(Task, task_id)
    if not t or t.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="任务不存在")
    _assert_sofa_task_access(t, user, role)
    if not body.feedback.strip():
        raise HTTPException(status_code=400, detail="请填写具体画面修改要求")
    try:
        res = redraw_sofa_studio_anchor(db, task=t, target=body.target, feedback=body.feedback)
        if not is_platform_admin(user, role) and isinstance(res, dict):
            return {k: v for k, v in res.items() if k not in {"model", "cost_yuan", "prompt"}}
        return res
    except Exception as exc:
        raise HTTPException(status_code=500, detail=sanitize_user_error(str(exc)) or "定妆图重绘失败，请稍后重试") from None


@router.post("/tasks/{task_id}/switch-model-rerun")
def api_switch_model_rerun(
    task_id: str,
    body: SwitchModelRerunIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Platform-admin-only internal model switch rerun."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    parent = db.get(Task, task_id)
    if not parent or parent.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="父任务不存在")
    _assert_sofa_task_access(parent, user, role)
    s3 = get_latest_step(db, parent.id, "sofa_step3_scene_anchors")
    if not s3 or s3.status != "succeeded":
        raise HTTPException(status_code=400, detail="需先完成步骤3（锁形场景锚点）才能切换模型无损重跑")

    snap = dict(parent.input_snapshot or {})
    params = dict(snap.get("params") or {})
    new_plan = resolve_sofa_model_plan(
        db,
        strategy_id=body.model_strategy,
        explicit_video_model_id=body.video_model_id,
        human_presence=str(snap.get("human_presence") or "hands_and_sit"),
        sofa_type=str(snap.get("sofa_type") or "ready_to_ship"),
        duration=int(params.get("duration") or 15),
        batch_hooks=1,
        custom_swatch_count=len(snap.get("swatch_asset_ids") or []),
    )
    snap["model_strategy"] = body.model_strategy
    snap["video_model_id"] = body.video_model_id
    snap["model_plan"] = new_plan
    snap["anchors_approved"] = True
    params["resolution"] = new_plan["effective_resolution"]
    snap["params"] = params

    child = Task(
        id=new_id("task"),
        name=f"{parent.name}_v{parent.version + 1}_{new_plan['primary_model']['family']}",
        pipeline_type="sofa_studio",
        mode_label=parent.mode_label,
        status="queued",
        progress=60,
        user_id=user.id,
        org_id=parent.org_id or user.org_id,
        product_id=parent.product_id,
        parent_task_id=parent.id,
        version=parent.version + 1,
        input_snapshot=snap,
        spec_summary=f"{params.get('duration', 15)}s · {params['resolution']} · {params.get('ratio', '9:16')} · {new_plan['primary_model']['family']}",
        engine_tier=body.model_strategy,
        credits_cost=8,
    )
    db.add(child)
    db.flush()
    init_task_steps(db, child, copy_from_task_id=parent.id, rerun_from_step="sofa_step4_video_gen")
    recalc_task_progress(db, child)
    db.commit()
    dispatch_next_pending_step(child.id)
    return _task_dto(db, child, include_contracts=True, is_platform=True)


@router.post("/tasks/{task_id}/regenerate-shot")
def api_regenerate_single_shot(
    task_id: str,
    body: RegenShotIn,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Surgical single-shot regeneration in hybrid mode: reuse all other shots at ZERO cost."""
    user, role = ctx
    parent = db.get(Task, task_id)
    if not parent or parent.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="父任务不存在")
    _assert_sofa_task_access(parent, user, role)
    s4 = get_latest_step(db, parent.id, "sofa_step4_video_gen")
    if not s4 or s4.status != "succeeded" or (s4.output_contract or {}).get("generation_mode") != "hybrid_shot_by_shot":
        raise HTTPException(status_code=400, detail="单镜外科手术式重拍仅适用于『逐镜精控混编模式』已完成的任务")

    reused: dict[str, Any] = {}
    for sh in (s4.output_contract or {}).get("shots") or []:
        sno = int(sh.get("shot_no", 0))
        if sno and sno != int(body.shot_no):
            reused[str(sno)] = sh

    snap = dict(parent.input_snapshot or {})
    snap["reused_shot_clips"] = reused
    snap["anchors_approved"] = True
    if body.video_model_id:
        overrides = dict(snap.get("shot_model_overrides") or {})
        overrides[str(body.shot_no)] = body.video_model_id
        snap["shot_model_overrides"] = overrides

    child = Task(
        id=new_id("task"),
        name=f"{parent.name}_重拍镜{body.shot_no}_v{parent.version + 1}",
        pipeline_type="sofa_studio",
        mode_label=parent.mode_label,
        status="queued",
        progress=65,
        user_id=user.id,
        org_id=parent.org_id or user.org_id,
        product_id=parent.product_id,
        parent_task_id=parent.id,
        version=parent.version + 1,
        input_snapshot=snap,
        spec_summary=parent.spec_summary,
        engine_tier=parent.engine_tier,
        credits_cost=4,
    )
    db.add(child)
    db.flush()
    init_task_steps(db, child, copy_from_task_id=parent.id, rerun_from_step="sofa_step4_video_gen")
    # If user gave feedback on that shot, inject into copied step2 script for this child
    if body.feedback.strip():
        s2_child = get_latest_step(db, child.id, "sofa_step2_director_script")
        if s2_child and isinstance(s2_child.output_contract, dict):
            sc = dict(s2_child.output_contract)
            shots = [dict(x) for x in (sc.get("shots") or [])]
            for x in shots:
                if int(x.get("shot_no", 0)) == int(body.shot_no):
                    x["visual_physics"] = f"{x.get('visual_physics', '')} 【定向修改要求：{body.feedback.strip()}】"
            sc["shots"] = shots
            s2_child.output_contract = sc
    recalc_task_progress(db, child)
    db.commit()
    dispatch_next_pending_step(child.id)
    return _task_dto(db, child, include_contracts=True, is_platform=is_platform_admin(user, role))


@router.post("/tasks/{task_id}/remix-hooks")
def api_remix_three_hooks(
    task_id: str,
    db: Session = Depends(get_db),
    ctx: tuple[User, Role | None] = Depends(get_current_user),
):
    """Spin off 3 hook A/B test variants from any sofa_studio task reusing Step 1 brief diagnosis."""
    user, role = ctx
    parent = db.get(Task, task_id)
    if not parent or parent.pipeline_type != "sofa_studio":
        raise HTTPException(status_code=404, detail="父任务不存在")
    _assert_sofa_task_access(parent, user, role)
    s1 = get_latest_step(db, parent.id, "sofa_step1_brief_diagnose")
    batch_id = new_id("sofaremix")
    children: list[Task] = []

    for hook_lbl, hook_id, hook_desc in SOFA_STUDIO_HOOK_ARCHETYPES:
        snap = dict(parent.input_snapshot or {})
        snap.pop("preflight_script", None)
        snap["buying_angle"] = hook_id
        snap["hook_variant_id"] = hook_id
        snap["hook_variant_hint"] = hook_desc
        snap["pause_for_anchor_review"] = False
        snap["anchors_approved"] = True
        if s1 and s1.status == "succeeded" and isinstance(s1.output_contract, dict):
            snap["preflight_brief"] = s1.output_contract
        child = Task(
            id=new_id("task"),
            name=f"{parent.name[:24]}_{hook_lbl}",
            pipeline_type="sofa_studio",
            mode_label=parent.mode_label,
            status="queued",
            progress=15,
            user_id=user.id,
            org_id=parent.org_id or user.org_id,
            product_id=parent.product_id,
            parent_task_id=parent.id,
            batch_id=batch_id,
            version=1,
            input_snapshot=snap,
            spec_summary=parent.spec_summary,
            engine_tier=parent.engine_tier,
            credits_cost=parent.credits_cost,
        )
        db.add(child)
        db.flush()
        init_task_steps(db, child)
        children.append(child)

    db.commit()
    for c in children:
        dispatch_next_pending_step(c.id)
    return {"batch_id": batch_id, "items": [_task_dto(db, c, include_contracts=False) for c in children]}


def _extract_ab_metrics(dto: dict[str, Any]) -> dict[str, Any]:
    steps = dto.get("steps") or []
    s1 = next((x for x in steps if x.get("step_key") == "sofa_step1_brief_diagnose"), None) or {}
    s2 = next((x for x in steps if x.get("step_key") == "sofa_step2_director_script"), None) or {}
    s3 = next((x for x in steps if x.get("step_key") == "sofa_step3_scene_anchors"), None) or {}
    s4 = next((x for x in steps if x.get("step_key") == "sofa_step4_video_gen"), None) or {}
    c1 = s1.get("output_contract") or {}
    c2 = s2.get("output_contract") or {}
    c3 = s3.get("output_contract") or {}
    c4 = s4.get("output_contract") or {}
    vt = c1.get("visual_truth") or {}
    audit = c3.get("fidelity_audit") or s3.get("validation_report") or {}
    ms = c2.get("master_setting") or {}
    scene_v4 = c1.get("scene_strategy_v4") or {}
    anchor_id = c3.get("master_anchor_asset_id")
    shots = c2.get("shots") or []
    has_face_lipsync = any("嘴随词段开合" in str(sh.get("lip_sync_rule") or "") for sh in shots)
    natural_silent_face = any("闭嘴" in str(sh.get("lip_sync_rule") or "") or "自然入镜微笑" in str(sh.get("lip_sync_rule") or "") for sh in shots)
    headless_risk = any(k in str(ms.get("character_lock") or "") for k in ("不露脸", "颈部以下"))
    obs = vt.get("per_image_observations") or []
    planned_hygiene_blocked = sum(1 for o in obs if isinstance(o, dict) and o.get("safe_for_video_ref") is False)
    actual_hygiene_blocked = len(c4.get("hygiene_blocked_refs") or [])
    pm = ((dto.get("input_snapshot") or {}).get("model_plan") or {}).get("primary_model") or {}

    return {
        "task_id": dto["id"],
        "name": dto["name"],
        "scene_engine": dto.get("scene_engine") or SCENE_ENGINE_STABLE,
        "status": dto["status"],
        "progress": dto["progress"],
        "total_cost_yuan": dto["total_cost_yuan"],
        "anchors_approved": bool((dto.get("input_snapshot") or {}).get("anchors_approved")),
        "primary_model_id": pm.get("id") or "",
        "primary_model_label": pm.get("label") or "",
        "detected_form_factor": vt.get("detected_form_factor") or "",
        "exact_product_name_zh": vt.get("exact_product_name_zh") or vt.get("exact_product_name_en") or "",
        "environment_affinity": vt.get("environment_affinity") or scene_v4.get("environment_affinity") or "",
        "environment_label_zh": vt.get("environment_affinity_label_zh") or scene_v4.get("scene_title_zh") or (ms.get("scene_anchor") or "")[:36],
        "is_dual_scene_product": bool(vt.get("is_dual_scene_product")),
        "scene_anchor": ms.get("scene_anchor") or "",
        "character_lock": ms.get("character_lock") or "",
        "has_face_lipsync": has_face_lipsync,
        "natural_silent_face": natural_silent_face,
        "headless_risk": headless_risk,
        "hygiene_blocked_count": actual_hygiene_blocked or planned_hygiene_blocked,
        "topology_match": audit.get("topology_and_visibility_match"),
        "qa_score": (s2.get("validation_report") or {}).get("score"),
        "fidelity_score": audit.get("fidelity_score"),
        "scene_match_score": audit.get("scene_match_score"),
        "scene_attribute_match": audit.get("scene_attribute_match"),
        "self_healed": bool(audit.get("self_healed")),
        "defects_found": list(audit.get("defects_found") or []),
        "anchor_asset_id": anchor_id,
        "anchor_url": f"/api/v1/assets/{anchor_id}/content" if anchor_id else None,
        "video": dto.get("video"),
    }


@router.get("/ab-compare/{group_or_task_id}")
def get_sofa_ab_compare(
    group_or_task_id: str,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Platform-admin-only A/B engine comparison."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    gid = group_or_task_id.strip()
    if gid.startswith("task_"):
        t_one = db.get(Task, gid)
        if not t_one or t_one.pipeline_type != "sofa_studio":
            raise HTTPException(status_code=404, detail="未找到该任务")
        _assert_sofa_task_access(t_one, user, role)
        snap = t_one.input_snapshot or {}
        gid = str(snap.get("ab_group_id") or t_one.batch_id or "")
        if not gid:
            raise HTTPException(status_code=400, detail="该任务不属于 A/B 双链路对照实验组")

    stmt = select(Task).where(Task.pipeline_type == "sofa_studio", Task.batch_id == gid)
    if not is_platform_admin(user, role):
        stmt = stmt.where(Task.org_id == user.org_id)
    rows = db.scalars(stmt.order_by(Task.created_at.asc())).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"未找到对照实验组 {gid}")

    dtos = [_task_dto(db, r, include_contracts=True, is_platform=True) for r in rows]
    task_a = next((d for d in dtos if d.get("scene_engine") == SCENE_ENGINE_STABLE), None)
    task_b = next((d for d in dtos if d.get("scene_engine") == SCENE_ENGINE_DYNAMIC_V4), None)
    orig_ids = list(((dtos[0].get("input_snapshot") or {}).get("image_asset_ids") or []))

    return {
        "ab_group_id": gid,
        "orig_image_urls": [f"/api/v1/assets/{aid}/content" for aid in orig_ids[:4]],
        "task_a": task_a,
        "task_b": task_b,
        "metrics_a": _extract_ab_metrics(task_a) if task_a else None,
        "metrics_b": _extract_ab_metrics(task_b) if task_b else None,
    }


@router.get("/ab-summary")
def get_sofa_ab_summary(
    limit: int = 80,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Platform-admin-only A/B quantitative scoreboard."""
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=404, detail="Not Found")
    stmt = select(Task).where(Task.pipeline_type == "sofa_studio")
    if not is_platform_admin(user, role):
        stmt = stmt.where(Task.org_id == user.org_id)
    rows = db.scalars(stmt.order_by(Task.created_at.desc()).limit(max(10, min(200, limit)))).all()

    buckets: dict[str, dict[str, Any]] = {
        SCENE_ENGINE_STABLE: {
            "engine": SCENE_ENGINE_STABLE,
            "label": "🏠 经典客厅稳拍版（A 链路）",
            "total": 0, "completed": 0, "paused": 0, "failed": 0, "approved": 0,
            "fidelity_scores": [], "scene_match_scores": [], "self_healed_cnt": 0, "s3_cnt": 0,
        },
        SCENE_ENGINE_DYNAMIC_V4: {
            "engine": SCENE_ENGINE_DYNAMIC_V4,
            "label": "✨ 智能百搭实景版（B 链路）",
            "total": 0, "completed": 0, "paused": 0, "failed": 0, "approved": 0,
            "fidelity_scores": [], "scene_match_scores": [], "self_healed_cnt": 0, "s3_cnt": 0,
        },
    }
    ab_groups_map: dict[str, dict[str, Any]] = {}

    for t in rows:
        snap = t.input_snapshot or {}
        eng = normalize_scene_engine(snap.get("scene_engine"))
        if eng not in buckets:
            eng = SCENE_ENGINE_STABLE
        b = buckets[eng]
        b["total"] += 1
        if t.status == "completed":
            b["completed"] += 1
        elif t.status == "paused":
            b["paused"] += 1
        elif t.status == "failed":
            b["failed"] += 1
        if snap.get("anchors_approved"):
            b["approved"] += 1

        s3 = get_latest_step(db, t.id, "sofa_step3_scene_anchors")
        if s3 and s3.status == "succeeded":
            b["s3_cnt"] += 1
            vr = s3.validation_report or {}
            if vr.get("fidelity_score") is not None:
                b["fidelity_scores"].append(float(vr["fidelity_score"]))
            if vr.get("scene_match_score") is not None:
                b["scene_match_scores"].append(float(vr["scene_match_score"]))
            if vr.get("self_healed"):
                b["self_healed_cnt"] += 1

        gid = snap.get("ab_group_id") or (t.batch_id if str(t.batch_id or "").startswith("sofaab_") else None)
        if gid:
            g = ab_groups_map.setdefault(gid, {
                "ab_group_id": gid,
                "product_name": snap.get("product_name") or t.name,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "a": None,
                "b": None,
            })
            item_brief = {
                "id": t.id,
                "status": t.status,
                "progress": t.progress,
                "fidelity_score": (s3.validation_report or {}).get("fidelity_score") if s3 else None,
                "scene_match_score": (s3.validation_report or {}).get("scene_match_score") if s3 else None,
                "self_healed": bool((s3.validation_report or {}).get("self_healed")) if s3 else False,
            }
            if eng == SCENE_ENGINE_STABLE:
                g["a"] = item_brief
            else:
                g["b"] = item_brief

    def _finalize(b: dict[str, Any]) -> dict[str, Any]:
        fs = b["fidelity_scores"]
        ss = b["scene_match_scores"]
        s3c = b["s3_cnt"]
        tot = b["total"]
        return {
            "engine": b["engine"],
            "label": b["label"],
            "total": tot,
            "completed": b["completed"],
            "paused": b["paused"],
            "failed": b["failed"],
            "avg_fidelity_score": round(sum(fs) / len(fs), 1) if fs else None,
            "avg_scene_match_score": round(sum(ss) / len(ss), 1) if ss else None,
            "self_heal_rate_pct": round(100.0 * b["self_healed_cnt"] / s3c, 1) if s3c else 0.0,
            "approve_rate_pct": round(100.0 * b["approved"] / tot, 1) if tot else 0.0,
        }

    return {
        "engines": {
            SCENE_ENGINE_STABLE: _finalize(buckets[SCENE_ENGINE_STABLE]),
            SCENE_ENGINE_DYNAMIC_V4: _finalize(buckets[SCENE_ENGINE_DYNAMIC_V4]),
        },
        "recent_ab_groups": list(ab_groups_map.values())[:15],
    }
