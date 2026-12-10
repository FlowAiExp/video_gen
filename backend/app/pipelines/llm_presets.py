"""Named per-step model presets ("配置方案").

ai_for_ads keeps one JSON file per plan (`config/stage_models_lean.json`,
`stage_models_google.json`, ...) and points the runner at one of them. This is
the same idea stored in `PlatformConfig` so it can be switched from the admin
console without a redeploy:

    llm_presets        { "<方案名>": {"label": ..., "steps": {step_key: {...}}} }
    llm_preset_active  "<方案名>"

Applying a preset writes the values into `pipeline_bindings`, which stays the
single source of truth the runner reads. Nothing is resolved at request time,
so what the admin console shows is exactly what will run.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import PipelineBinding, PlatformConfig

PRESET_KEY = "llm_presets"
ACTIVE_KEY = "llm_preset_active"
DEFAULT_PIPELINE = "anchor_lean"


def get_presets(db: Session) -> dict[str, Any]:
    row = db.get(PlatformConfig, PRESET_KEY)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def get_active(db: Session) -> str | None:
    row = db.get(PlatformConfig, ACTIVE_KEY)
    if not row:
        return None
    value = row.value
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("name")
    return None


def set_active(db: Session, name: str, actor: str) -> None:
    row = db.get(PlatformConfig, ACTIVE_KEY)
    if row:
        row.value = name
        row.updated_by = actor
    else:
        db.add(PlatformConfig(key=ACTIVE_KEY, value=name, updated_by=actor))


def apply_preset(
    db: Session,
    name: str,
    *,
    actor: str = "system",
    pipeline_type: str = DEFAULT_PIPELINE,
) -> dict[str, Any]:
    """Copy one preset into the pipeline bindings. Unknown steps are skipped."""
    presets = get_presets(db)
    preset = presets.get(name)
    if not isinstance(preset, dict):
        raise KeyError(name)

    applied: list[str] = []
    skipped: list[str] = []
    for step_key, cfg in (preset.get("steps") or {}).items():
        if not isinstance(cfg, dict):
            continue
        binding = db.scalars(
            select(PipelineBinding).where(
                PipelineBinding.pipeline_type == pipeline_type,
                PipelineBinding.step_key == step_key,
            )
        ).first()
        if not binding:
            skipped.append(step_key)
            continue
        if cfg.get("primary"):
            binding.primary_tool_code = str(cfg["primary"])
        if isinstance(cfg.get("fallbacks"), list):
            binding.fallback_tool_codes = [str(x) for x in cfg["fallbacks"]]
        if cfg.get("queue"):
            binding.queue_name = str(cfg["queue"])
        # A preset fully defines the step's call parameters: replacing instead of merging
        # is what lets switching back to `google` clear a reasoning_effort left behind.
        binding.params = {k: v for k, v in (cfg.get("params") or {}).items() if v is not None}
        applied.append(step_key)

    set_active(db, name, actor)
    db.flush()
    return {"active": name, "applied": applied, "skipped": skipped}


def snapshot_preset(
    db: Session,
    name: str,
    *,
    label: str | None = None,
    pipeline_type: str = DEFAULT_PIPELINE,
) -> dict[str, Any]:
    """Save the current bindings as a named preset."""
    rows = db.scalars(
        select(PipelineBinding)
        .where(PipelineBinding.pipeline_type == pipeline_type)
        .order_by(PipelineBinding.step_order)
    ).all()
    steps: dict[str, Any] = {}
    for b in rows:
        steps[b.step_key] = {
            "primary": b.primary_tool_code,
            "fallbacks": list(b.fallback_tool_codes or []),
            "params": dict(b.params or {}),
        }
    presets = get_presets(db)
    presets[name] = {"label": label or name, "steps": steps}
    row = db.get(PlatformConfig, PRESET_KEY)
    if row:
        row.value = presets
    else:
        db.add(PlatformConfig(key=PRESET_KEY, value=presets))
    db.flush()
    return {"saved": name, "steps": list(steps)}


def describe(db: Session) -> dict[str, Any]:
    presets = get_presets(db)
    active = get_active(db)
    return {
        "active": active,
        "items": [
            {
                "name": name,
                "label": str((cfg or {}).get("label") or name),
                "active": name == active,
                "steps": (cfg or {}).get("steps") or {},
            }
            for name, cfg in presets.items()
        ],
    }
