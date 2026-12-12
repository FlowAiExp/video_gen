"""SQLAlchemy 2.0 ORM models for FlowAI Enterprise Video Generation Platform (PostgreSQL 16 + JSONB)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, JsonBType


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


# ==============================================================================
# 1. Multi-Tenant Organizations, RBAC, Users, Platform Configs & Audit
# ==============================================================================
class Organization(Base):
    """Multi-tenant workspace: platform (official), enterprise (ToB), or personal (ToC)."""
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("org"))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(96), unique=True, index=True, nullable=False)
    org_type: Mapped[str] = mapped_column(String(32), index=True, default="enterprise")
    # platform | enterprise | personal
    industry: Mapped[str] = mapped_column(String(120), default="跨境电商 / 品牌营销")
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    contact_phone: Mapped[str] = mapped_column(String(48), default="")
    owner_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    monthly_quota_credits: Mapped[int] = mapped_column(Integer, default=1000)
    used_credits: Mapped[int] = mapped_column(Integer, default=0)
    max_members: Mapped[int] = mapped_column(Integer, default=20)
    status: Mapped[str] = mapped_column(String(32), default="active")  # active | suspended
    meta: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    permissions: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("usr"))
    org_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("organizations.id"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(48), default="")
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    department: Mapped[str] = mapped_column(String(120), default="跨境电商创意组")
    role_id: Mapped[str] = mapped_column(String(64), ForeignKey("roles.id"), nullable=False, default="creator")
    monthly_quota_credits: Mapped[int] = mapped_column(Integer, default=1000)
    used_credits: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="active")  # active | disabled
    token_version: Mapped[int] = mapped_column(Integer, default=1)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class PlatformConfig(Base):
    """Dynamic enterprise configuration pushed from Admin Console to Workbench."""
    __tablename__ = "platform_configs"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict[str, Any] | list[Any]] = mapped_column(JsonBType, default=dict)
    description: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(120), default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    module: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


# ==============================================================================
# 2. Admin Module 4.1 & 4.2: Model/Tool Registry & Pipeline Step Bindings
# ==============================================================================
class ModelTool(Base):
    """4.1 Foundation models & local tools configuration (API Key encrypted, Base URL, Pricing)."""
    __tablename__ = "model_tools"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tool"))
    code: Mapped[str] = mapped_column(String(96), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    # Categories: llm_multimodal | image_gen | video_gen | tts | cutout | image_proc | template_render | media_proc
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    # Providers: gemini_relay | openai_relay | yingyue | aliyun_dashscope | local_rembg | local_pillow | local_remotion | local_ffmpeg
    model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_local: Mapped[bool] = mapped_column(Boolean, default=False)
    base_url: Mapped[str] = mapped_column(String(512), default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    billing_mode: Mapped[str] = mapped_column(String(32), default="per_call")
    # per_call | per_token | per_image | per_second | per_char | free_local | unknown
    unit_price_yuan: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    input_token_price_per_1k: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    output_token_price_per_1k: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    price_note: Mapped[str] = mapped_column(String(200), default="")
    capabilities: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    extra_config: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class PipelineBinding(Base):
    """4.2 Per-pipeline, per-step model & tool selection managed dynamically via Admin Console."""
    __tablename__ = "pipeline_bindings"
    __table_args__ = (UniqueConstraint("pipeline_type", "step_key", name="uq_pipeline_step"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("bind"))
    pipeline_type: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    # pipeline_type: anchor_lean | img2vid | sofa_replicate | diagnosis
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    step_label: Mapped[str] = mapped_column(String(120), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, default=0)
    queue_name: Mapped[str] = mapped_column(String(48), default="llm_queue")
    primary_tool_code: Mapped[str] = mapped_column(String(96), nullable=False)
    fallback_tool_codes: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    aux_tool_codes: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    params: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class YYModelCatalog(Base):
    """Yingyue video model plaza catalog synced without login (RSC crawler) + commercial routing policy."""
    __tablename__ = "yy_model_catalog"

    variant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="available")
    resolution: Mapped[str] = mapped_column(String(24), default="720p")
    max_prompt_chars: Mapped[int] = mapped_column(Integer, default=10000)
    price_yuan: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("3.50"))
    durations: Mapped[list[int]] = mapped_column(JsonBType, default=list)
    ratios: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    max_images: Mapped[int] = mapped_column(Integer, default=9)
    max_videos: Mapped[int] = mapped_column(Integer, default=3)
    max_audios: Mapped[int] = mapped_column(Integer, default=3)
    aliases: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    meta: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ==============================================================================
# 3. Enterprise Asset Library (Uploads, SKUs, Hosts, Locations, Plots, Compliance)
# ==============================================================================
class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("asset"))
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # image | video | audio
    title: Mapped[str] = mapped_column(String(200), default="")
    category: Mapped[str] = mapped_column(String(48), index=True, default="general")
    # product | host | scene | reference_video | voice | generated | general
    tags: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), index=True, default="")
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), default="upload")  # upload | url | generated
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    storage_backend: Mapped[str] = mapped_column(String(32), default="local")  # tos | oss | cos | local
    storage_bucket: Mapped[str | None] = mapped_column(String(180), nullable=True)
    tos_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    storage_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    sync_status: Mapped[str] = mapped_column(String(24), default="local_only")  # synced | local_only | failed
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    poster_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("prd"))
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(180), index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="home")
    market: Mapped[str] = mapped_column(String(80), default="US TikTok")
    price_display: Mapped[str] = mapped_column(String(80), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    selling_points: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    image_asset_ids: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    video_asset_ids: Mapped[list[str]] = mapped_column(JsonBType, default=list)
    # Extra structured specs (e.g., sofa ready_to_ship vs made_to_order, dimensions, fabric swatches)
    extra_specs: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class HostProfile(Base):
    __tablename__ = "host_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # e.g. Z001
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    tag: Mapped[str] = mapped_column(String(180), default="")
    default_outfit: Mapped[str] = mapped_column(String(32), default="C002")
    outfits: Mapped[list[dict[str, Any]]] = mapped_column(JsonBType, default=list)
    default_location: Mapped[str] = mapped_column(String(64), default="P002")
    preview_url: Mapped[str] = mapped_column(String(512), default="")
    image_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    voice_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    voice_asset_path: Mapped[str] = mapped_column(String(512), default="")
    profile_markdown: Mapped[str] = mapped_column(Text, default="")
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class LocationProfile(Base):
    __tablename__ = "location_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # e.g. P001, P002
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    tag: Mapped[str] = mapped_column(String(180), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    preview_url: Mapped[str] = mapped_column(String(512), default="")
    image_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    image_path: Mapped[str] = mapped_column(String(512), default="")
    profile_markdown: Mapped[str] = mapped_column(Text, default="")
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PlotTemplate(Base):
    __tablename__ = "plot_templates"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("plot"))
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(300), default="")
    rhythm: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(64), default="general")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ComplianceTerm(Base):
    __tablename__ = "compliance_terms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    blocked_term: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    safe_alternative: Mapped[str] = mapped_column(String(240), default="")
    platform: Mapped[str] = mapped_column(String(64), default="TikTok / Meta")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ==============================================================================
# 4. Core Standardized Task & Step Contract Ledger (Requirements 2.1 - 2.4 & 3)
# ==============================================================================
class Task(Base):
    """Master video generation task linked across all stages via task_id."""
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_pipeline_status", "pipeline_type", "status"),
        Index("ix_tasks_parent", "parent_task_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("task"))
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    pipeline_type: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    # anchor_lean | img2vid | sofa_replicate
    mode_label: Mapped[str] = mapped_column(String(64), default="口播带货")
    status: Mapped[str] = mapped_column(String(32), index=True, default="queued")
    # queued | running | completed | failed | cancelled | paused
    progress: Mapped[int] = mapped_column(Integer, default=0)
    current_step: Mapped[str | None] = mapped_column(String(64), nullable=True)

    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    product_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    batch_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    parent_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    revision_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    rerun_from_step: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Full immutable input snapshot for reproducibility & contract chaining
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    spec_summary: Mapped[str] = mapped_column(String(160), default="15s · 720p · 9:16")
    engine_tier: Mapped[str] = mapped_column(String(48), default="high")
    credits_cost: Mapped[int] = mapped_column(Integer, default=10)
    total_cost_yuan: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))

    final_video_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    steps: Mapped[list["TaskStep"]] = relationship(
        "TaskStep", back_populates="task", cascade="all, delete-orphan", order_by="TaskStep.step_order, TaskStep.attempt_no"
    )
    diagnoses: Mapped[list["TaskDiagnosis"]] = relationship(
        "TaskDiagnosis", back_populates="task", cascade="all, delete-orphan", order_by="TaskDiagnosis.created_at.desc()"
    )


class TaskStep(Base):
    """
    Standardized Step Input/Output Contract Table (PostgreSQL 16 JSONB).
    Guarantees:
      2.1 Step N resumes/executes purely from Steps 0..N-1 stored output_contract rows.
      2.2 AI Diagnosis inspects every step's input_contract + output_contract to isolate defects.
    """
    __tablename__ = "task_steps"
    __table_args__ = (
        Index("ix_task_steps_task_step", "task_id", "step_key"),
        Index("ix_task_steps_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("stp"))
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=False)
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    step_label: Mapped[str] = mapped_column(String(120), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    # pending | running | succeeded | failed | skipped | cancelled

    queue_name: Mapped[str] = mapped_column(String(48), default="llm_queue")
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tool_code: Mapped[str] = mapped_column(String(96), default="")
    actual_model: Mapped[str] = mapped_column(String(160), default="")
    contract_schema_version: Mapped[str] = mapped_column(String(32), default="v2")

    # Standardized step contracts stored in PostgreSQL JSONB
    input_contract: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    output_contract: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    artifact_ids: Mapped[list[str]] = mapped_column(JsonBType, default=list)

    # Cost, usage & observability
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_yuan: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    external_task_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    task: Mapped["Task"] = relationship("Task", back_populates="steps")


class TaskDiagnosis(Base):
    """2.2 AI Contract Root-Cause Diagnosis when user is unsatisfied with generated video."""
    __tablename__ = "task_diagnoses"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("diag"))
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=False)
    user_feedback: Mapped[str] = mapped_column(Text, nullable=False)
    issue_tags: Mapped[list[str]] = mapped_column(JsonBType, default=list)

    # Structured AI diagnostic findings across the step contracts
    suspected_steps: Mapped[list[dict[str, Any]]] = mapped_column(JsonBType, default=list)
    root_cause_summary: Mapped[str] = mapped_column(Text, default="")
    recommended_rerun_step: Mapped[str] = mapped_column(String(64), default="")
    fix_instructions: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    reusable_steps: Mapped[list[str]] = mapped_column(JsonBType, default=list)

    applied_child_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_used: Mapped[str] = mapped_column(String(120), default="")
    cost_yuan: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    task: Mapped["Task"] = relationship("Task", back_populates="diagnoses")


class VideoRecord(Base):
    """Finished video asset library linked to task_id and SKU."""
    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("vid"))
    org_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id", ondelete="SET NULL"), index=True, nullable=True)
    product_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    pipeline_type: Mapped[str] = mapped_column(String(48), default="anchor_lean")
    mode_label: Mapped[str] = mapped_column(String(64), default="口播带货")
    spec_summary: Mapped[str] = mapped_column(String(160), default="15s · 720p · 9:16")
    version: Mapped[int] = mapped_column(Integer, default=1)
    revision_summary: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(String(300), default="")
    starred: Mapped[bool] = mapped_column(Boolean, default=False)
    publish_status: Mapped[str] = mapped_column(String(32), default="ready")  # ready | published
    utm_name: Mapped[str] = mapped_column(String(240), default="")

    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    poster_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=720)
    height: Mapped[int] = mapped_column(Integer, default=1280)
    model_used: Mapped[str] = mapped_column(String(120), default="")
    total_cost_yuan: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class SandBatch(Base):
    """Sand AI offline batch job: batch id + per-line custom_id mapping for later collection.

    Batch creation returns immediately (202), so the batch id is the only handle until the
    result manifest is downloaded. `items` maps custom_id -> {task_id, step_id, shot_no, ...}
    so a finished manifest can be routed back to the originating step without re-deriving it.
    """
    __tablename__ = "sand_batches"
    __table_args__ = (Index("ix_sand_batches_status", "status"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("sbt"))
    batch_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    step_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    provider: Mapped[str] = mapped_column(String(32), default="sand")
    model: Mapped[str] = mapped_column(String(120), default="magi-2")
    completion_window: Mapped[str] = mapped_column(String(16), default="72h")
    status: Mapped[str] = mapped_column(String(32), default="submitted")
    # submitted | running | finished | collected | failed
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    succeeded: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    result_path: Mapped[str] = mapped_column(String(1024), default="")
    items: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    progress: Mapped[dict[str, Any]] = mapped_column(JsonBType, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
