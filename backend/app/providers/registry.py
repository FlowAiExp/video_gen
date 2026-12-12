"""Dynamic DB-driven Model/Tool Registry & Pipeline Binding Resolver (Requirements 4.1 & 4.2)."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret
from app.models.entities import ModelTool, PipelineBinding


@dataclass
class ResolvedTool:
    code: str
    name: str
    category: str
    provider: str
    model_name: str
    is_local: bool
    base_url: str
    api_key: str
    billing_mode: str
    unit_price_yuan: Decimal
    input_token_price_per_1k: Decimal | None
    output_token_price_per_1k: Decimal | None
    capabilities: dict[str, Any]
    extra_config: dict[str, Any]
    enabled: bool

    def calc_cost(
        self,
        *,
        calls: int = 1,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        images: int = 1,
        seconds: float = 0.0,
    ) -> Decimal:
        if self.is_local or self.billing_mode in {"free_local", "unknown"}:
            return Decimal("0")
        if self.billing_mode == "per_token" and (self.input_token_price_per_1k or self.output_token_price_per_1k):
            in_p = self.input_token_price_per_1k or Decimal("0")
            out_p = self.output_token_price_per_1k or Decimal("0")
            cost = (Decimal(prompt_tokens) / Decimal(1000)) * in_p + (Decimal(completion_tokens) / Decimal(1000)) * out_p
            return cost.quantize(Decimal("0.0001"))
        if self.billing_mode == "per_image":
            return (self.unit_price_yuan * Decimal(max(1, images))).quantize(Decimal("0.0001"))
        if self.billing_mode == "per_second" and seconds > 0:
            return (self.unit_price_yuan * Decimal(str(seconds))).quantize(Decimal("0.0001"))
        return (self.unit_price_yuan * Decimal(max(1, calls))).quantize(Decimal("0.0001"))


@dataclass
class ResolvedStepBinding:
    pipeline_type: str
    step_key: str
    queue_name: str
    primary: ResolvedTool
    fallbacks: list[ResolvedTool]
    aux_tools: dict[str, ResolvedTool]
    params: dict[str, Any]


def _to_resolved(row: ModelTool) -> ResolvedTool:
    return ResolvedTool(
        code=row.code,
        name=row.name,
        category=row.category,
        provider=row.provider,
        model_name=row.model_name,
        is_local=bool(row.is_local),
        base_url=(row.base_url or "").strip(),
        api_key=decrypt_secret(row.api_key_encrypted or ""),
        billing_mode=row.billing_mode or "per_call",
        unit_price_yuan=Decimal(str(row.unit_price_yuan or 0)),
        input_token_price_per_1k=Decimal(str(row.input_token_price_per_1k)) if row.input_token_price_per_1k is not None else None,
        output_token_price_per_1k=Decimal(str(row.output_token_price_per_1k)) if row.output_token_price_per_1k is not None else None,
        capabilities=dict(row.capabilities or {}),
        extra_config=dict(row.extra_config or {}),
        enabled=bool(row.enabled),
    )


def get_tool(db: Session, code: str) -> ResolvedTool | None:
    row = db.scalars(select(ModelTool).where(ModelTool.code == code)).first()
    return _to_resolved(row) if row else None


def get_default_tool_by_category(db: Session, category: str) -> ResolvedTool | None:
    row = db.scalars(
        select(ModelTool)
        .where(ModelTool.category == category, ModelTool.enabled.is_(True))
        .order_by(ModelTool.is_default.desc(), ModelTool.sort_order.asc())
        .limit(1)
    ).first()
    return _to_resolved(row) if row else None


def resolve_step_binding(
    db: Session,
    pipeline_type: str,
    step_key: str,
    *,
    override_primary_code: str | None = None,
) -> ResolvedStepBinding:
    binding = db.scalars(
        select(PipelineBinding).where(
            PipelineBinding.pipeline_type == pipeline_type,
            PipelineBinding.step_key == step_key,
        )
    ).first()
    if not binding:
        raise RuntimeError(f"PipelineBinding missing for {pipeline_type}.{step_key}; check Admin Console 4.2")

    primary_code = (override_primary_code or binding.primary_tool_code).strip()
    primary = get_tool(db, primary_code)
    if not primary:
        raise RuntimeError(f"Configured model/tool not found in Admin Console 4.1: {primary_code}")

    fallbacks: list[ResolvedTool] = []
    for fb_code in binding.fallback_tool_codes or []:
        t = get_tool(db, fb_code)
        if t and t.enabled and t.code != primary.code:
            fallbacks.append(t)

    aux: dict[str, ResolvedTool] = {}
    for aux_code in binding.aux_tool_codes or []:
        t = get_tool(db, aux_code)
        if t:
            aux.setdefault(t.category, t)
            aux[t.code] = t

    return ResolvedStepBinding(
        pipeline_type=pipeline_type,
        step_key=step_key,
        queue_name=binding.queue_name,
        primary=primary,
        fallbacks=fallbacks,
        aux_tools=aux,
        params=dict(binding.params or {}),
    )
