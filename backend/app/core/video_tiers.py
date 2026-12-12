"""Per-provider engine tier defaults (视频供应商 × 档位 → 模型/清晰度/模型族).

The engine rows in `platform_configs["engines"]` describe a tier for the default provider
(Yingyue). Each row may also carry a `providers` map so the same tier can point at a
different model and resolution when the task runs on another provider — e.g. Haomao:

    high: haomao -> seedance-2.5-flash @720p
    fast: haomao -> seedance-2.0       @480p

Which provider a task runs on is decided at creation time (explicit request field →
chosen model's tool row → the bound video step's tool → the engine's default provider)
and frozen into the task snapshot, so later config edits cannot move an in-flight task.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ModelTool, PlatformConfig, YYModelCatalog
from app.providers.registry import resolve_step_binding

VIDEO_STEP_BY_PIPELINE: dict[str, str] = {
    "anchor_lean": "step_final",
    "sofa_replicate": "rep_step4_shot_video_tts",
    "video_replicate": "rep_step4_shot_video_tts",
    "drama_commerce": "drama_step2_video_gen",
    "ugc_seeding": "ugc_step2_video_gen",
    "sofa_studio": "sofa_step4_video_gen",
}

DEFAULT_PROVIDER = "yingyue"


def get_engine_row(db: Session, engine_tier: str) -> dict[str, Any] | None:
    row = db.get(PlatformConfig, "engines")
    engines = row.value if row and isinstance(row.value, list) else []
    return next((e for e in engines if isinstance(e, dict) and e.get("id") == engine_tier), None)


def provider_of_model(db: Session, video_model_id: str | None) -> str | None:
    """Resolve a tool code (e.g. `seedance-2.0`, `yy-v-z02g`) to its provider."""
    model = (video_model_id or "").strip()
    if not model:
        return None
    tool = db.scalars(select(ModelTool).where(ModelTool.code == model)).first()
    return (tool.provider or "").strip().lower() if tool else None


def provider_of_binding(db: Session, pipeline_type: str) -> str | None:
    """Ask the bound video step which provider is configured in Admin 4.2."""
    step_key = VIDEO_STEP_BY_PIPELINE.get(pipeline_type)
    if not step_key:
        return None
    try:
        binding = resolve_step_binding(db, pipeline_type, step_key)
    except Exception:
        return None
    return (binding.primary.provider or "").strip().lower() or None


def resolve_video_provider(
    db: Session,
    *,
    pipeline_type: str,
    engine_row: dict[str, Any] | None,
    video_model_id: str | None = None,
    explicit_provider: str | None = None,
) -> str:
    explicit = (explicit_provider or "").strip().lower()
    if explicit:
        return explicit
    by_model = provider_of_model(db, video_model_id)
    if by_model:
        return by_model
    by_binding = provider_of_binding(db, pipeline_type)
    if by_binding:
        return by_binding
    return str((engine_row or {}).get("provider") or DEFAULT_PROVIDER).strip().lower()


def tier_plan(engine_row: dict[str, Any] | None, provider: str, *, resolution: str | None = None) -> dict[str, Any]:
    """Model + resolution + family pool this engine tier uses for `provider`."""
    row = engine_row or {}
    providers = row.get("providers") if isinstance(row.get("providers"), dict) else {}
    block = providers.get(provider) if isinstance(providers.get(provider), dict) else None
    if block:
        overrides = block.get("resolution_overrides") or {}
        selected = overrides.get(resolution) if isinstance(overrides, dict) else None
        if isinstance(selected, dict):
            block = {**block, **selected}
        models = [str(m).strip() for m in (block.get("models") or []) if str(m).strip()]
        return {
            "provider": provider,
            "model": (block.get("model") or "").strip() or None,
            "models": models,
            "resolutions": [str(r) for r in (block.get("allowed_resolutions") or row.get("allowed_resolutions") or [])],
            "families": [str(f) for f in (block.get("allowed_families") or row.get("allowed_families") or [])],
            "from_provider_config": True,
        }
    return {
        "provider": provider,
        "model": (row.get("video_model") or "").strip() or None,
        "resolutions": [str(r) for r in (row.get("allowed_resolutions") or [])],
        "families": [str(f) for f in (row.get("allowed_families") or [])],
        "from_provider_config": False,
    }


def pick_tier_model(db: Session, plan: dict[str, Any]) -> str | None:
    """档位配置了 `models` 时，取第一个在模型库里状态可用的型号。

    都不可用时回落到 `model`，交给后面的候选池逻辑处理。
    """
    models = [str(m) for m in (plan.get("models") or []) if str(m).strip()]
    if not models:
        return plan.get("model")
    for variant in models:
        row = db.get(YYModelCatalog, variant)
        if row and str(row.status or "").strip().lower() == "available":
            return variant
    return plan.get("model") or models[0]


def pick_resolution(requested: str, plan: dict[str, Any], engine_row: dict[str, Any] | None) -> tuple[str, str | None]:
    """Return (effective_resolution, adjusted_from).

    A tier that only offers one resolution for this provider (fast+Haomao = 480p) accepts the
    workbench's default 720p by switching to the tier's own resolution, and reports what it
    changed. Anything genuinely outside the tier (fast+Haomao+1080p) must still be rejected
    by the caller.
    """
    allowed = [str(r) for r in (plan.get("resolutions") or [])]
    if not allowed or requested in allowed:
        return requested, None
    engine_allowed = [str(r) for r in ((engine_row or {}).get("allowed_resolutions") or [])]
    if requested in engine_allowed:
        return allowed[0], requested
    return requested, None
