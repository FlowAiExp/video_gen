"""Idempotent enterprise bootstrap seeder: RBAC, Admin 4.1 Model/Tools, 4.2 Pipeline Bindings, YY Catalog & Assets."""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import encrypt_secret, hash_password
from app.models.entities import (
    Asset,
    AuditLog,
    ComplianceTerm,
    HostProfile,
    LocationProfile,
    ModelTool,
    Organization,
    PipelineBinding,
    PlatformConfig,
    PlotTemplate,
    Product,
    Role,
    Task,
    User,
    VideoRecord,
    YYModelCatalog,
)

logger = logging.getLogger(__name__)

# Builtin outfit previews are code-owned: the studio shows one image per outfit, so a
# deployment seeded before outfits carried a preview image must pick these up on restart
# instead of falling back to the host photo (which made every outfit look identical).
BUILTIN_OUTFIT_PREVIEWS: dict[str, dict[str, str]] = {
    "Z001": {
        "C001": "/assets/ui-previews/lulu-c001-body.jpg",
        "C002": "/assets/ui-previews/lulu-c002-body.jpg",
        "C003": "/assets/ui-previews/lulu-c003-body.jpg",
    },
    "Z002": {"C004": "/assets/ui-previews/alber-c004-body.jpg"},
    "Z003": {"C005": "/assets/ui-previews/bella-c005-body.jpg"},
}


def _builtin_outfits(host_id: str, specs: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Build an outfit list that carries the code-owned preview image per outfit."""
    previews = BUILTIN_OUTFIT_PREVIEWS.get(host_id, {})
    outfits: list[dict[str, str]] = []
    for outfit_id, label in specs:
        entry = {"id": outfit_id, "label": label}
        if previews.get(outfit_id):
            entry["preview_url"] = previews[outfit_id]
        outfits.append(entry)
    return outfits


def _sync_builtin_outfit_previews(db: Session) -> None:
    """Fill the code-owned preview_url into already-seeded builtin outfits.

    Only the preview_url field is touched: labels, ordering and admin-edited outfits stay
    exactly as stored, so this is safe to run on every startup.
    """
    for host_id, previews in BUILTIN_OUTFIT_PREVIEWS.items():
        row = db.get(HostProfile, host_id)
        if row is None or not row.is_builtin or not isinstance(row.outfits, list):
            continue
        changed = False
        updated: list[object] = []
        for entry in row.outfits:
            if isinstance(entry, dict):
                wanted = previews.get(str(entry.get("id") or ""))
                if wanted and entry.get("preview_url") != wanted:
                    entry = {**entry, "preview_url": wanted}
                    changed = True
            updated.append(entry)
        if changed:
            row.outfits = updated


def _seed_roles_and_users(db: Session) -> None:
    s = get_settings()
    # 0. Platform default organization
    if not db.get(Organization, "org_platform"):
        db.add(
            Organization(
                id="org_platform",
                name="FlowAI 官方平台",
                slug="flowai-official",
                org_type="platform",
                industry="AI 商业视频生产引擎",
                contact_name="平台超级管理员",
                owner_user_id="usr_admin",
                monthly_quota_credits=100000,
                used_credits=0,
                max_members=500,
                status="active",
            )
        )
    db.flush()

    roles_data = [
        {
            "id": "super_admin",
            "name": "👑 平台超级管理员",
            "is_system": True,
            "description": "开发/平台方最高权限：可管理全平台 ToB 企业与 ToC 租户、底层模型与密钥、链路编排、全局开关与审计",
            "permissions": [
                "studio.sofa_studio", "studio.avatar", "studio.img2vid", "studio.video_replicate", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "studio.batch", "studio.vip_engine",
                "video.view_own", "video.view_team", "video.regen", "video.download", "video.delete",
                "asset.view", "asset.sku_edit", "asset.host_edit", "asset.plot_edit", "asset.compliance",
                "dist.view", "dist.publish", "dist.account",
                "admin.config", "admin.models", "admin.pipelines", "admin.users", "admin.roles", "admin.orgs", "admin.org_users",
            ],
        },
        {
            "id": "org_admin",
            "name": "🏢 企业管理员",
            "is_system": True,
            "description": "ToB 企业租户管理员：可在本企业内分配/管理员工账号、角色与配额，并拥有全部创作与资产权限（严禁越权访问平台底层模型与密钥）",
            "permissions": [
                "studio.sofa_studio", "studio.avatar", "studio.img2vid", "studio.video_replicate", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "studio.batch", "studio.vip_engine",
                "video.view_own", "video.view_team", "video.regen", "video.download", "video.delete",
                "asset.view", "asset.sku_edit", "asset.host_edit", "asset.plot_edit", "asset.compliance",
                "dist.view", "dist.publish", "dist.account",
                "admin.org_users", "admin.org_overview",
            ],
        },
        {
            "id": "personal_creator",
            "name": "✨ 个人创作者",
            "is_system": True,
            "description": "ToC 个人自助注册账号：拥有独立私有工作空间、素材库与视频创作能力",
            "permissions": [
                "studio.sofa_studio", "studio.avatar", "studio.img2vid", "studio.video_replicate", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "video.view_own", "video.regen", "video.download", "video.delete",
                "asset.view", "asset.sku_edit", "asset.host_edit", "asset.plot_edit",
            ],
        },
        {
            "id": "ops_lead",
            "name": "🧭 运营主管 / 编导长",
            "is_system": True,
            "description": "负责团队素材质量、资产库维护、批量裂变、AI 诊断改版与投放推流",
            "permissions": [
                "studio.sofa_studio", "studio.avatar", "studio.img2vid", "studio.video_replicate", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "studio.batch", "studio.vip_engine",
                "video.view_own", "video.view_team", "video.regen", "video.download", "video.delete",
                "asset.view", "asset.sku_edit", "asset.host_edit", "asset.plot_edit", "asset.compliance",
                "dist.view", "dist.publish",
            ],
        },
        {
            "id": "creator",
            "name": "🎬 视频编导 / 设计师",
            "is_system": True,
            "description": "专注日常视频生成、不满意改一版优化与资产库引用",
            "permissions": [
                "studio.sofa_studio", "studio.avatar", "studio.img2vid", "studio.video_replicate", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "video.view_own", "video.regen", "video.download", "asset.view",
            ],
        },
        {
            "id": "buyer",
            "name": "🚀 广告投手",
            "is_system": True,
            "description": "专注从团队成品库检索下载、一键裂变测款及导出投放包",
            "permissions": [
                "studio.batch", "video.view_own", "video.view_team", "video.download",
                "asset.view", "dist.view", "dist.publish",
            ],
        },
        {
            "id": "viewer",
            "name": "👀 外部审片 / 只读访客",
            "is_system": True,
            "description": "仅可浏览成品视频库并写审片备注，零算力消耗风险",
            "permissions": ["video.view_team", "asset.view"],
        },
    ]
    for r in roles_data:
        existing_role = db.get(Role, r["id"])
        if not existing_role:
            db.add(Role(**r))
        else:
            cur_perms = list(existing_role.permissions or [])
            changed = False
            if r["id"] == "super_admin":
                for req_p in ("admin.orgs", "admin.org_users", "studio.sofa_studio", "studio.video_replicate"):
                    if req_p not in cur_perms:
                        cur_perms.append(req_p)
                        changed = True
            elif "studio.img2vid" in cur_perms and "studio.video_replicate" not in cur_perms:
                cur_perms.append("studio.video_replicate")
                changed = True
            if changed:
                existing_role.permissions = cur_perms

    db.flush()

    users_data = [
        {
            "id": "usr_admin",
            "org_id": "org_platform",
            "name": "陈思远",
            "email": s.ADMIN_EMAIL,
            "password_hash": hash_password(s.ADMIN_PASSWORD),
            "department": "平台研发与运营部",
            "role_id": "super_admin",
            "monthly_quota_credits": 50000,
            "used_credits": 0,
            "status": "active",
            "token_version": 1,
        },
        {
            "id": "usr_ops",
            "org_id": "org_platform",
            "name": "林嘉琪",
            "email": "jiaqi.lin@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "北美创意编导组",
            "role_id": "ops_lead",
            "monthly_quota_credits": 2000,
            "used_credits": 0,
            "status": "active",
            "token_version": 1,
        },
        {
            "id": "usr_creator",
            "org_id": "org_platform",
            "name": "周明宇",
            "email": "mingyu.zhou@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "北美创意编导组",
            "role_id": "creator",
            "monthly_quota_credits": 1000,
            "used_credits": 0,
            "status": "active",
            "token_version": 1,
        },
        {
            "id": "usr_buyer",
            "org_id": "org_platform",
            "name": "王若彤",
            "email": "ruotong.wang@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "TikTok 效果投放组",
            "role_id": "buyer",
            "monthly_quota_credits": 1200,
            "used_credits": 0,
            "status": "active",
            "token_version": 1,
        },
    ]
    for u in users_data:
        existing = db.scalars(select(User).where(User.email == u["email"])).first()
        if not existing:
            db.add(User(**u))
    db.flush()

    # Idempotent multi-tenant backfill for existing historical data
    for u_row in db.scalars(select(User).where(User.org_id.is_(None))).all():
        u_row.org_id = "org_platform"
    for u_row in db.scalars(select(User).where(User.token_version.is_(None))).all():
        u_row.token_version = 1
    for u_row in db.scalars(select(User).where(User.failed_login_attempts.is_(None))).all():
        u_row.failed_login_attempts = 0
    for t_row in db.scalars(select(Task).where(Task.org_id.is_(None))).all():
        t_row.org_id = "org_platform"
    for v_row in db.scalars(select(VideoRecord).where(VideoRecord.org_id.is_(None))).all():
        v_row.org_id = "org_platform"
    for p_row in db.scalars(select(Product).where(Product.org_id.is_(None))).all():
        p_row.org_id = "org_platform"
    for a_row in db.scalars(select(AuditLog).where(AuditLog.org_id.is_(None))).all():
        a_row.org_id = "org_platform"
    # Backfill non-builtin uploaded/generated assets to org_platform while keeping builtin host/location media shared (org_id=NULL)
    builtin_asset_ids: set[str] = set()
    for h_row in db.scalars(select(HostProfile).where(HostProfile.is_builtin == True)).all():  # noqa: E712
        if h_row.image_asset_id:
            builtin_asset_ids.add(h_row.image_asset_id)
        if h_row.voice_asset_id:
            builtin_asset_ids.add(h_row.voice_asset_id)
    for l_row in db.scalars(select(LocationProfile).where(LocationProfile.is_builtin == True)).all():  # noqa: E712
        if l_row.image_asset_id:
            builtin_asset_ids.add(l_row.image_asset_id)
    for asset_row in db.scalars(select(Asset).where(Asset.org_id.is_(None))).all():
        if asset_row.id not in builtin_asset_ids:
            asset_row.org_id = "org_platform"
    db.flush()


def _seed_model_tools(db: Session) -> None:
    """Requirement 4.1: Preload every required model & local tool with pricing, base URL, and encrypted API key."""
    s = get_settings()
    gemini_key = encrypt_secret(s.GEMINI_API_KEY)
    gemini_url = s.GEMINI_BASE_URL or "https://sapi.zly168.cn/v1beta"
    yy_key = encrypt_secret(s.YINGYUE_API_KEY)
    yy_url = s.YINGYUE_BASE_URL or "https://yingyue.video"
    hm_key = encrypt_secret(s.HAOMAO_API_KEY)
    hm_url = s.HAOMAO_BASE_URL or "https://haomao.pro"
    hm_tos = {
        "tos_bucket": s.TOS_BUCKET,
        "tos_region": s.TOS_REGION,
        "tos_endpoint": s.TOS_ENDPOINT,
        "tos_public_read": s.TOS_PUBLIC_READ,
    }
    dash_key = encrypt_secret(s.DASHSCOPE_API_KEY)
    dash_url = s.DASHSCOPE_API_BASE_URL or "https://ws-n4t6m8fpabxep4qm.cn-beijing.maas.aliyuncs.com/api/v1"

    tools = [
        # 1. 文本与多模态理解 (主: gemini-4-hydrogen / 备1: gemini-3.8-flash-high / 备2: gemini-3.8-flash)
        {
            "code": "gemini-4-hydrogen",
            "name": "Gemini 4 Hydrogen (旗舰多模态理解/编剧/导演)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-4-hydrogen",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次（旗舰多模态，原生支持多图与严格 JSON）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 131072},
            "enabled": True,
            "is_default": True,
            "sort_order": 8,
        },
        {
            "code": "gemini-3.8-flash-high",
            "name": "Gemini 3.8 Flash High (高思考多模态/备选1)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-3.8-flash-high",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0300"),
            "price_note": "0.03 元/次（高思考多模态备选，支持多图）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 131072},
            "enabled": True,
            "is_default": False,
            "sort_order": 9,
        },
        {
            "code": "gemini-3.1-pro-preview",
            "name": "Gemini 3.1 Pro Preview (旧版兼容)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-3.1-pro-preview",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次（旧版兼容）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 131072},
            "enabled": True,
            "is_default": False,
            "sort_order": 12,
        },
        {
            "code": "gemini-3.8-flash",
            "name": "Gemini 3.8 Flash (高速多模态视觉/资料整理/审修)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-3.8-flash",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0200"),
            "price_note": "0.02 元/次（高性价比快速多模态推理，约为 Pro 成本 1/3）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 131072},
            "enabled": True,
            "is_default": False,
            "sort_order": 11,
        },
        # 1.1 火山方舟（与 ai_for_ads 共用凭证）：可按步骤切换的文本通道，
        # 思考开关由 pipeline_bindings.params.reasoning_effort 控制。
        {
            "code": "ark-deepseek-v4-flash",
            "name": "DeepSeek V4 Flash (方舟 · 可开思考)",
            "category": "llm_multimodal",
            "provider": "openai_relay",
            "model_name": "deepseek-v4-1-flash-261017",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次。实测 step2：high 思考 161 秒，产出 6 镜、3 万 token",
            "capabilities": {"vision": False, "json_mode": True, "max_output_tokens": 131072},
            "extra_config": {"max_output_tokens": 131072},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": False,
            "sort_order": 12,
        },
        {
            "code": "ark-doubao-seed-2-1-pro",
            "name": "Doubao Seed 2.1 Pro (方舟 · 多模态)",
            "category": "llm_multimodal",
            "provider": "openai_relay",
            "model_name": "doubao-seed-2-1-pro-260915",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次。实测 step2：关思考 58 秒，7 镜；开思考 5-10 分钟",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 131072},
            "extra_config": {"max_output_tokens": 131072},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": False,
            "sort_order": 13,
        },
        {
            "code": "ark-doubao-seed-2-1-lite",
            "name": "Doubao Seed 2.1 Lite (方舟官方 · 极速视觉质检)",
            "category": "llm_multimodal",
            "provider": "openai_relay",
            "model_name": "doubao-seed-2-1-lite-260915",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_token",
            "unit_price_yuan": Decimal("0.0100"),
            "input_token_price_per_1k": Decimal("0.0008"),
            "output_token_price_per_1k": Decimal("0.0027"),
            "price_note": "方舟官方按 Token 实价（输入 ¥0.8/百万、输出 ¥2.7/百万，单次视觉质检约 ¥0.004–¥0.006）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 16384},
            "extra_config": {"reasoning_effort": "off", "max_output_tokens": 16384},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": False,
            "sort_order": 14,
        },
        # 2. AI 生图 (优先火山方舟官方 Seedream 多图融合，初稿 5.0 Flash 降本、精修/重绘升级 5.5；保留 GPT-Image 兜底)
        {
            "code": "ark-doubao-seedream-5-0-flash",
            "name": "Doubao Seedream 5.0 Flash (方舟官方 · 高性价比多图融合)",
            "category": "image_gen",
            "provider": "volcengine_ark",
            "model_name": "doubao-seedream-5-0-flash-260915",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_image",
            "unit_price_yuan": Decimal("0.1500"),
            "price_note": "约 0.15 元/张（火山方舟官方直连 Seedream 5.0 Flash · 1440×2560 无水印，首帧主力降本通道）",
            "capabilities": {"multi_ref": True, "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"]},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": bool(s.ARK_API_KEY),
            "sort_order": 17,
        },
        {
            "code": "ark-doubao-seedream-5-5",
            "name": "Doubao Seedream 5.5 (方舟官方 · 旗舰精修与自愈重绘)",
            "category": "image_gen",
            "provider": "volcengine_ark",
            "model_name": "doubao-seedream-5-5-261028",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_image",
            "unit_price_yuan": Decimal("0.2000"),
            "price_note": "0.20 元/张（火山方舟官方直连旗舰编辑模型 · 1440×2560 无水印，用于硬伤自愈与人工定向重绘）",
            "capabilities": {"multi_ref": True, "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"]},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": False,
            "sort_order": 18,
        },
        {
            "code": "ark-doubao-seedream-5-0-pro",
            "name": "Doubao Seedream 5.0 Pro (方舟官方 · 备选融图)",
            "category": "image_gen",
            "provider": "volcengine_ark",
            "model_name": "doubao-seedream-5-0-pro-260628",
            "is_local": False,
            "base_url": s.ARK_BASE_URL,
            "api_key_encrypted": encrypt_secret(s.ARK_API_KEY) if s.ARK_API_KEY else None,
            "billing_mode": "per_image",
            "unit_price_yuan": Decimal("0.2000"),
            "price_note": "0.20 元/张（火山方舟官方直连备选通道 · 无水印）",
            "capabilities": {"multi_ref": True, "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"]},
            "enabled": bool(s.ARK_API_KEY),
            "is_default": False,
            "sort_order": 19,
        },
        {
            "code": "gpt-image-2.6",
            "name": "GPT-Image 2.6 (场景融图主力)",
            "category": "image_gen",
            "provider": "openai_relay",
            "model_name": "gpt-image-2.6",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_image",
            "unit_price_yuan": Decimal("0.1500"),
            "price_note": "0.15 元/张（中转代理 /v1/images/edits & chat/completions）",
            "capabilities": {"multi_ref": True, "ratios": ["9:16", "16:9", "1:1"]},
            "enabled": True,
            "is_default": True,
            "sort_order": 20,
        },
        {
            "code": "gemini-3.1-flash-image",
            "name": "Gemini 3.1 Flash Image (快速场景融图/备选)",
            "category": "image_gen",
            "provider": "gemini_relay",
            "model_name": "gemini-3.1-flash-image",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_image",
            "unit_price_yuan": Decimal("0.1500"),
            "price_note": "0.15 元/张（Gemini 原生生图端点）",
            "capabilities": {"multi_ref": True, "ratios": ["9:16", "16:9", "1:1"]},
            "enabled": True,
            "is_default": False,
            "sort_order": 21,
        },
        # 3. AI 生视频 (影跃 AI 默认 yy-v-z02g / yy-v-n93c, 3.5 元/次)
        {
            "code": "yy-v-z02g",
            "name": "影跃 AI · Seedance 2.5 满血p (yy-v-z02g)",
            "category": "video_gen",
            "provider": "yingyue",
            "model_name": "yy-v-z02g",
            "is_local": False,
            "base_url": yy_url,
            "api_key_encrypted": yy_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("3.5000"),
            "price_note": "默认 3.5 元/次（广场参考价 3.8 元，提示词上限 45,000 字，720P）",
            "capabilities": {
                "family": "seedance-2.5",
                "resolution": "720p",
                "ratios": ["9:16", "16:9", "1:1", "21:9"],
                "durations": [5, 10, 15, 20, 30],
                "max_prompt_chars": 45000,
                "max_images": 30,
                "max_audios": 10,
                "use_plaza_router": True,
            },
            "extra_config": {
                "tos_bucket": s.TOS_BUCKET,
                "tos_region": s.TOS_REGION,
                "tos_endpoint": s.TOS_ENDPOINT,
                "tos_public_read": s.TOS_PUBLIC_READ,
            },
            "enabled": True,
            "is_default": True,
            "sort_order": 30,
        },
        {
            "code": "yy-v-m18k",
            "name": "影跃 AI · MAGI 2 (1080p)",
            "category": "video_gen",
            "provider": "yingyue",
            "model_name": "yy-v-m18k",
            "is_local": False,
            "base_url": yy_url,
            "api_key_encrypted": yy_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("3.9000"),
            "price_note": "目录参考价，1080p；实际可用性与候选以同步目录为准",
            "capabilities": {"family": "magi-2", "resolution": "1080p"},
            "extra_config": {"tos_bucket": s.TOS_BUCKET, "tos_region": s.TOS_REGION,
                             "tos_endpoint": s.TOS_ENDPOINT, "tos_public_read": s.TOS_PUBLIC_READ},
            "enabled": True,
            "is_default": False,
            "sort_order": 32,
        },
        {
            "code": "yy-v-n93c",
            "name": "影跃 AI · Seedance 2.0 满血 (yy-v-n93c)",
            "category": "video_gen",
            "provider": "yingyue",
            "model_name": "yy-v-n93c",
            "is_local": False,
            "base_url": yy_url,
            "api_key_encrypted": yy_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("3.5000"),
            "price_note": "3.5 元/次（720P，提示词上限 5,000 字）",
            "capabilities": {
                "family": "seedance-2.0",
                "resolution": "720p",
                "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
                "durations": [4, 5, 10, 15],
                "max_prompt_chars": 5000,
                "max_images": 9,
                "max_audios": 3,
                "use_plaza_router": False,
            },
            "enabled": True,
            "is_default": False,
            "sort_order": 31,
        },
        # 3b. AI 生视频 (好猫中转 / volc 路由：模型名即工具编码，可逐个指定)
        {
            "code": "seedance-2.0",
            "name": "好猫 · Seedance 2.0 (seedance-2.0 · 480p/720p)",
            "category": "video_gen",
            "provider": "haomao",
            "model_name": "seedance-2.0",
            "is_local": False,
            "base_url": hm_url,
            "api_key_encrypted": hm_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "好猫按秒结算；极速档默认模型（480p），后台可改 per_second 并填单价",
            "capabilities": {
                "family": "seedance-2.0",
                "resolution": "720p",
                "resolutions": ["480p", "720p"],
                "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
                "durations": [5, 10, 15],
                "max_prompt_chars": 10000,
                "max_images": 9,
                "max_audios": 3,
                "generate_audio": True,
            },
            "extra_config": dict(hm_tos),
            "enabled": True,
            "is_default": False,
            "sort_order": 34,
        },
        {
            "code": "seedance-2.5-flash",
            "name": "好猫 · Seedance 2.5 Flash (seedance-2.5-flash)",
            "category": "video_gen",
            "provider": "haomao",
            "model_name": "seedance-2.5-flash",
            "is_local": False,
            "base_url": hm_url,
            "api_key_encrypted": hm_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "好猫按秒结算；高质档默认模型（720p），后台可改 per_second 并填单价",
            "capabilities": {
                "family": "seedance-2.5",
                "resolution": "720p",
                "resolutions": ["720p"],
                "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
                "durations": [5, 10, 15],
                "max_prompt_chars": 20000,
                "max_images": 9,
                "max_audios": 3,
                "generate_audio": True,
            },
            "extra_config": dict(hm_tos),
            "enabled": True,
            "is_default": False,
            "sort_order": 35,
        },
        # 4. AI 语音合成 (TTS)
        {
            "code": "cosyvoice-v3-flash",
            "name": "阿里云百炼 CosyVoice v3 Flash (TTS)",
            "category": "tts",
            "provider": "aliyun_dashscope",
            "model_name": "cosyvoice-v3-flash",
            "is_local": False,
            "base_url": dash_url,
            "api_key_encrypted": dash_key,
            "billing_mode": "unknown",
            "unit_price_yuan": None,
            "price_note": "单价未知（可在后台随时补填）",
            "capabilities": {
                "voices": ["longanyang", "longxiaochun_v3", "longbella_v3", "loongstella"],
                "languages": ["en", "zh", "es", "de", "ja"],
            },
            "enabled": True,
            "is_default": True,
            "sort_order": 40,
        },
        # 5. 本地工具套件
        {
            "code": "local-rembg",
            "name": "本地 rembg (AI 商品/沙发抠图)",
            "category": "cutout",
            "provider": "local_rembg",
            "model_name": "rembg-u2net",
            "is_local": True,
            "base_url": "local://rembg",
            "api_key_encrypted": "",
            "billing_mode": "free_local",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "本地工具（支持无模型时自动退回极速泛洪去背）",
            "capabilities": {"supports_alpha": True},
            "enabled": True,
            "is_default": True,
            "sort_order": 50,
        },
        {
            "code": "local-pillow",
            "name": "本地 Pillow (PIL 图像预处理/EXIF清理/安全区画布)",
            "category": "image_proc",
            "provider": "local_pillow",
            "model_name": "pillow",
            "is_local": True,
            "base_url": "local://pillow",
            "api_key_encrypted": "",
            "billing_mode": "free_local",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "本地图像处理工具",
            "capabilities": {"exif_clean": True, "safe_canvas": True},
            "enabled": True,
            "is_default": True,
            "sort_order": 51,
        },
        {
            "code": "local-remotion",
            "name": "本地 Remotion 4 (Headless Chromium + FFmpeg 运镜合成)",
            "category": "template_render",
            "provider": "local_remotion",
            "model_name": "remotion-4",
            "is_local": True,
            "base_url": s.REMOTION_RENDERER_URL or "http://renderer:4000",
            "api_key_encrypted": "",
            "billing_mode": "free_local",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "独立 Node.js Fastify Remotion 4 渲染容器 (renderer:4000)，不可达时降级本地 FFmpeg 运镜合成（¥0 AI 视频费）",
            "capabilities": {"resolutions": ["720p", "1080p"], "captions": True, "motion_mode": "photo_motion"},
            "enabled": True,
            "is_default": True,
            "sort_order": 52,
        },
        {
            "code": "local-ffmpeg",
            "name": "本地 FFmpeg (音视频底层裁剪/抽帧/混流/安全区压制)",
            "category": "media_proc",
            "provider": "local_ffmpeg",
            "model_name": "ffmpeg",
            "is_local": True,
            "base_url": "local://ffmpeg",
            "api_key_encrypted": "",
            "billing_mode": "free_local",
            "unit_price_yuan": Decimal("0.0000"),
            "price_note": "本地底层音视频处理引擎",
            "capabilities": {"probe": True, "extract_frames": True, "mux": True, "concat": True},
            "enabled": True,
            "is_default": True,
            "sort_order": 53,
        },
    ]

    for item in tools:
        existing = db.scalars(select(ModelTool).where(ModelTool.code == item["code"])).first()
        if not existing:
            db.add(ModelTool(**item))
        else:
            # Backfill encrypted key on boot if the DB row has an empty key but .env now
            # provides one. A row created before the key existed stays disabled, so adding
            # the key later must also flip it on; rows an admin deliberately disabled keep
            # their key and are left alone.
            if not existing.api_key_encrypted and item["api_key_encrypted"]:
                existing.api_key_encrypted = item["api_key_encrypted"]
                existing.enabled = True
            if not existing.base_url and item["base_url"]:
                existing.base_url = item["base_url"]
            if existing.code == "local-remotion" and existing.base_url == "http://ai_export_ai_video-renderer-1:4000":
                existing.base_url = item["base_url"]
                existing.name = item["name"]
                existing.model_name = item["model_name"]
                existing.price_note = item["price_note"]
    db.flush()


def _anchor_default_bindings() -> list[tuple]:
    """口播默认文本通道：有 Ark key 时用方舟，否则保留 Gemini 兜底。"""
    if get_settings().ARK_API_KEY:
        return [
            ("anchor_lean", "step0", "step0 · 客户资料整理", 1, "llm_queue", "ark-deepseek-v4-flash", [], ["local-pillow"], {"temperature": 0.3, "reasoning_effort": "high"}),
            ("anchor_lean", "step1", "step1 · 商品理解", 2, "llm_queue", "ark-doubao-seed-2-1-pro", [], ["local-pillow"], {"temperature": 0.3, "reasoning_effort": "medium"}),
            ("anchor_lean", "step2", "step2 · 编剧", 3, "llm_queue", "ark-deepseek-v4-flash", [], [], {"temperature": 0.5, "reasoning_effort": "high"}),
            ("anchor_lean", "step3", "step3 · 编剧快修", 4, "llm_queue", "ark-deepseek-v4-flash", [], [], {"temperature": 0.2, "reasoning_effort": "off"}),
            ("anchor_lean", "step4", "step4 · 导演", 5, "llm_queue", "ark-deepseek-v4-flash", [], [], {"temperature": 0.5, "reasoning_effort": "high"}),
            ("anchor_lean", "step5", "step5 · 导演快修", 6, "llm_queue", "ark-deepseek-v4-flash", [], [], {"temperature": 0.5, "reasoning_effort": "high"}),
            ("anchor_lean", "step_final", "step_final · 视频生成", 7, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["local-pillow", "local-ffmpeg"], {"use_plaza_router": True}),
        ]
    return [
        ("anchor_lean", "step0", "step0 · 客户资料整理", 1, "llm_queue", "gemini-3.8-flash", ["gemini-3.1-pro-preview"], ["local-pillow"], {"temperature": 0.2}),
        ("anchor_lean", "step1", "step1 · 商品理解", 2, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], ["local-pillow"], {"temperature": 0.25}),
        ("anchor_lean", "step2", "step2 · 编剧", 3, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.45}),
        ("anchor_lean", "step3", "step3 · 编剧快修", 4, "llm_queue", "gemini-3.8-flash", ["gemini-3.1-pro-preview"], [], {"temperature": 0.2}),
        ("anchor_lean", "step4", "step4 · 导演", 5, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.35}),
        ("anchor_lean", "step5", "step5 · 导演快修", 6, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.3}),
        ("anchor_lean", "step_final", "step_final · 视频生成", 7, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["local-pillow", "local-ffmpeg"], {"use_plaza_router": True}),
    ]


def _seed_pipeline_bindings(db: Session) -> None:
    """Requirement 4.2: Default step -> model/tool mappings (all live-editable in Admin Console)."""
    bindings = [
        # ---- 口播带货 (lean/v20261208 PE；默认文本通道优先方舟) ----
        *_anchor_default_bindings(),
        # ---- 图生视频 (场景融图 -> 分镜配音 -> Remotion 4 运镜合成，零商品变形) ----
        ("img2vid", "i2v_scene_fusion", "阶段1 · 场景融图 (视觉分析+抠图+AI融图)", 1, "image_queue", "gpt-image-2.6", ["gemini-3.1-flash-image"], ["gemini-4-hydrogen", "gemini-3.8-flash-high", "gemini-3.8-flash", "local-rembg", "local-pillow"], {"scene_count": 2}),
        ("img2vid", "i2v_storyboard_tts", "阶段2 · 分镜编导与配音 (LLM+CosyVoice)", 2, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], ["cosyvoice-v3-flash", "local-ffmpeg"], {"voice": "longanyang"}),
        ("img2vid", "i2v_video_gen", "阶段3 · 图生视频合成 (Remotion 4 + FFmpeg)", 3, "render_queue", "local-remotion", ["local-ffmpeg"], ["local-ffmpeg"], {"render_with_remotion": True, "motion_mode": "photo_motion", "fps": 30}),
        # ---- 视频复刻 (沙发成品+定制 6 步引擎) ----
        ("sofa_replicate", "rep_step0_deconstruct", "步骤0 · 爆款拉片与留人/促单归因", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], ["local-ffmpeg"], {"max_keyframes": 12}),
        ("sofa_replicate", "rep_step1_sofa_market", "步骤1 · 沙发档案(成品/定制)与人文适配", 2, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], ["local-pillow"], {}),
        ("sofa_replicate", "rep_step2_script", "步骤2 · 复刻分镜与本土促单口播", 3, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], [], {}),
        ("sofa_replicate", "rep_step3_keyframe_fusion", "步骤3 · 客厅空间融图与沙发锁形", 4, "image_queue", "gpt-image-2.6", ["gemini-3.1-flash-image"], ["local-rembg", "local-pillow"], {}),
        ("sofa_replicate", "rep_step4_shot_video_tts", "步骤4 · 逐镜动态视频与本土配音", 5, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["cosyvoice-v3-flash"], {"use_plaza_router": True, "shot_routing": {"macro_proof": "yy-v-z02g", "human_interaction": "yy-v-z02g", "space_dolly": "yy-v-z02g", "ugc_talking": "yy-v-z02g"}}),
        ("sofa_replicate", "rep_step5_edit_pack", "步骤5 · 卡点剪辑与TikTok安全区包装", 6, "render_queue", "local-ffmpeg", [], ["local-remotion"], {}),
        # ---- 商业视频 · 全品类通用视频复刻 (不限品类 6 步引擎) ----
        ("video_replicate", "rep_step0_deconstruct", "步骤0 · 爆款拉片与留人/促单归因", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], ["local-ffmpeg"], {"max_keyframes": 12}),
        ("video_replicate", "rep_step1_sofa_market", "步骤1 · 商品视觉档案与区域场景适配", 2, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], ["local-pillow"], {}),
        ("video_replicate", "rep_step2_script", "步骤2 · 复刻分镜与本土促单口播", 3, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], [], {}),
        ("video_replicate", "rep_step3_keyframe_fusion", "步骤3 · 场景参考融图与商品锁形", 4, "image_queue", "gpt-image-2.6", ["gemini-3.1-flash-image"], ["local-rembg", "local-pillow"], {}),
        ("video_replicate", "rep_step4_shot_video_tts", "步骤4 · 分镜动态视频与原生配音", 5, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["cosyvoice-v3-flash"], {"use_plaza_router": True, "shot_routing": {"macro_proof": "yy-v-z02g", "human_interaction": "yy-v-z02g", "space_dolly": "yy-v-z02g", "ugc_talking": "yy-v-z02g"}}),
        ("video_replicate", "rep_step5_edit_pack", "步骤5 · 卡点剪辑与安全区交付包装", 6, "render_queue", "local-ffmpeg", [], ["local-remotion"], {}),
        # ---- 商业视频 · 30s 剧情带货 (极速 3 步引擎 · 1×30s 原生音画直出) ----
        ("drama_commerce", "drama_step1_script", "阶段1 · 商品视觉诊断与 30s 6 幕剧情编剧", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], [], {"temperature": 0.4}),
        ("drama_commerce", "drama_step2_video_gen", "阶段2 · 30s 原生音画剧情直出 (Seedance 2.5 / MAGI-2)", 2, "video_queue", "yy-v-z02g", ["yy-v-t25a", "yy-v-l28m"], ["cosyvoice-v3-flash"], {"use_plaza_router": True}),
        ("drama_commerce", "drama_step3_master_pack", "阶段3 · 卡点剪辑与转化字幕交付", 3, "render_queue", "local-ffmpeg", [], [], {}),
        # ---- 商业视频 · UGC 种草 (反广告感手机实拍 · 极速 3 步链路 · 极致跑量矩阵) ----
        ("ugc_seeding", "ugc_step1_script", "阶段1 · 反广告感 UGC 种草编导与锁形", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], [], {"temperature": 0.45}),
        ("ugc_seeding", "ugc_step2_video_gen", "阶段2 · 手机实拍原生音画直出 (Seedance 2.0/2.5)", 2, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["cosyvoice-v3-flash"], {"use_plaza_router": True}),
        ("ugc_seeding", "ugc_step3_master_pack", "阶段3 · 原生字幕与安全区成片交付", 3, "render_queue", "local-ffmpeg", [], [], {}),
        # ---- 沙发广告视频生成工作台 (成品+定制原创引擎) ----
        ("sofa_studio", "sofa_step1_brief_diagnose", "步骤1 · 多模态资产去污与商业转化诊断", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash", "ark-doubao-seed-2-1-pro"], ["local-pillow"], {"temperature": 0.3}),
        ("sofa_studio", "sofa_step2_director_script", "步骤2 · 导演分镜与防穿帮物理终检", 2, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash", "ark-doubao-seed-2-1-pro"], [], {"temperature": 0.35}),
        ("sofa_studio", "sofa_step3_scene_anchors", "步骤3 · 客厅锁形母版与定制首帧融图", 3, "image_queue", ("ark-doubao-seedream-5-0-flash" if get_settings().ARK_API_KEY else "gpt-image-2.6"), (["ark-doubao-seedream-5-5", "ark-doubao-seedream-5-0-pro", "gpt-image-2.6"] if get_settings().ARK_API_KEY else ["gemini-3.1-flash-image"]), ["local-rembg", "local-pillow"], {}),
        ("sofa_studio", "sofa_step4_video_gen", "步骤4 · 多模型智能编译与动态视频生成", 4, "video_queue", "yy-v-z02g", ["yy-v-n93c", "yy-v-n82b"], ["cosyvoice-v3-flash"], {"use_plaza_router": True}),
        ("sofa_studio", "sofa_step5_master_pack", "步骤5 · 剪辑精修与TikTok安全区交付封装", 5, "render_queue", "local-ffmpeg", [], [], {}),
        # ---- AI 契约质量诊断引擎 (2.2) ----
        ("diagnosis", "contract_diagnose", "AI 契约根因诊断引擎", 1, "llm_queue", "gemini-4-hydrogen", ["gemini-3.8-flash-high", "gemini-3.8-flash"], [], {"temperature": 0.2}),
    ]
    for ptype, skey, slabel, order, qname, primary, fallbacks, aux, params in bindings:
        existing = db.scalars(
            select(PipelineBinding).where(
                PipelineBinding.pipeline_type == ptype,
                PipelineBinding.step_key == skey,
            )
        ).first()
        if not existing:
            db.add(
                PipelineBinding(
                    pipeline_type=ptype,
                    step_key=skey,
                    step_label=slabel,
                    step_order=order,
                    queue_name=qname,
                    primary_tool_code=primary,
                    fallback_tool_codes=fallbacks,
                    aux_tool_codes=aux,
                    params=params,
                    enabled=True,
                )
            )
        elif ptype == "anchor_lean" and existing.step_label != slabel:
            # Keep the admin step label identical to the PE step name; it is display-only.
            existing.step_label = slabel
        elif ptype == "img2vid" and skey == "i2v_video_gen" and existing.step_label and "场景运镜" in existing.step_label:
            existing.step_label = slabel
        elif ptype == "img2vid" and skey == "i2v_video_gen" and existing.primary_tool_code in {"yy-v-z02g", "yy-v-n93c"}:
            # Migrate legacy AI-video Stage 3 binding to Remotion 4 photo-motion rendering
            existing.step_label = slabel
            existing.queue_name = qname
            existing.primary_tool_code = primary
            existing.fallback_tool_codes = fallbacks
            existing.aux_tool_codes = aux
            existing.params = params
    db.flush()


def _seed_yy_catalog(db: Session) -> None:
    s = get_settings()
    catalog_path = s.root_path / "config" / "yy" / "models.json"
    if not catalog_path.is_file():
        return
    try:
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
    except Exception:
        return
    for family, group in (data.get("models") or {}).items():
        for row in (group or {}).get("variants") or []:
            vid = row.get("id")
            if not vid:
                continue
            if not db.get(YYModelCatalog, vid):
                db.add(
                    YYModelCatalog(
                        variant_id=vid,
                        family=family,
                        label=str(row.get("label") or vid),
                        status=str(row.get("status") or "available"),
                        resolution=str(row.get("resolution") or "720p"),
                        max_prompt_chars=int(row.get("max_prompt_chars") or 10000),
                        price_yuan=Decimal(str(row.get("price_yuan") or 3.5)),
                        durations=list(row.get("durations") or [5, 10, 15]),
                        ratios=list(row.get("ratios") or ["9:16", "16:9", "1:1"]),
                        max_images=int(row.get("max_images") or 9),
                        max_videos=int(row.get("max_videos") or 3),
                        max_audios=int(row.get("max_audios") or 3),
                        aliases=list(row.get("aliases") or [vid]),
                        meta={"note": row.get("note", ""), "billing": row.get("billing", "per_video")},
                    )
                )
    db.flush()


def _seed_platform_configs(db: Session) -> None:
    s = get_settings()
    defaults = {
        "modules": [
            {"id": "avatar", "icon": "🗣️", "name": "口播带货", "desc": "上传商品图与卖点，可视化选定出镜主播与实景场地，AI 自动分镜并生成真人音画同步口播成片", "status": "live", "badge": "主推"},
            {"id": "img2vid", "icon": "🖼️", "name": "图生视频", "desc": "上传商品图与卖点（或从 SKU 库一键带入）：AI 自动规划商业场景与融图张数，一键直出高清成片", "status": "live", "badge": "极速直出"},
            {"id": "replicate", "icon": "🎬", "name": "视频复刻", "desc": "放进参考爆款视频（或选通用爆款模板）+ 换成任意品类商品图，一键复刻同款切镜节奏、氛围与高转化口播", "status": "live", "badge": "NEW"},
            {"id": "clone", "icon": "🛋️", "name": "沙发爆款视频复刻", "desc": "放进参考爆款视频（或选内置爆款模板）+ 换成自家沙发图，3 步一键复刻同款切镜节奏与高转化成片", "status": "coming", "badge": "待开放"},
            {"id": "sofa_studio", "icon": "🛋️", "name": "沙发广告生成", "desc": "3 步出片：传商品图 → 选拍摄风格、8 大国家与画幅 → 一键生成；支持 SKU/素材/场景/主播库直选与智能免审", "status": "live", "badge": "原创旗舰"},
            {"id": "drama", "icon": "🎭", "name": "剧情带货", "desc": "内置 6 大高转化 30s 带货微短剧公式（闺蜜打脸/伴侣真香/翻车急救/POV），1 次 30s 原生音画直出、极致控本", "status": "live", "badge": "NEW"},
            {"id": "ugc", "icon": "✨", "name": "UGC 种草", "desc": "模拟真实买家手机随手拍测评/开箱/GRWM/纯手部实测，极致反广告感、支持 1 键生成 3 素人跑量矩阵", "status": "live", "badge": "NEW"},
            {"id": "batch", "icon": "⚡", "name": "批量裂变量产引擎", "desc": "工作台 1 次派生多套不同前 3 秒开头或换主播测款任务", "status": "live", "badge": "提效"},
            {"id": "compliance", "icon": "🛡️", "name": "卖点合规词实时拦截", "desc": "输入卖点/脚本时实时校验企业广告违禁词库并支持一键去敏", "status": "live", "badge": "风控"},
        ],
        "specs": {
            "durations": [
                {"val": "10", "label": "10 秒", "on": True},
                {"val": "15", "label": "15 秒 (推荐)", "on": True},
                {"val": "30", "label": "30 秒 (长口播)", "on": False},
            ],
            "ratios": [
                {"val": "9:16", "label": "9:16 竖屏", "on": True},
                {"val": "16:9", "label": "16:9 横屏", "on": True},
                {"val": "1:1", "label": "1:1 方形", "on": True},
            ],
            "resolutions": [
                {"val": "720p", "label": "720p 高清 (Seedance 锁定)", "on": True},
                {"val": "1080p", "label": "1080p 超清 (MAGI2 / Remotion)", "on": True},
                {"val": "480p", "label": "480p 流畅 (Seedance 暂不支持)", "on": False},
            ],
            "languages": [
                {"val": "en", "label": "🇺🇸 英文", "on": True},
                {"val": "zh", "label": "🇨🇳 中文", "on": True},
                {"val": "ja", "label": "🇯🇵 日文", "on": True},
                {"val": "de", "label": "🇩🇪 德文", "on": True},
                {"val": "fr", "label": "🇫🇷 法文", "on": True},
                {"val": "es", "label": "🇪🇸 西班牙文", "on": True},
                {"val": "ar", "label": "🇸🇦 阿拉伯文", "on": True},
            ],
        },
        "ui_settings": {
            "show_price_in_studio": False,
        },
        "engines": [
            {
                # 工作台的标准档：只出 Seedance 2.5 的 720p，不再兼做 1080p。
                "id": "high",
                "name": "标准档",
                "pipeline": "anchor/lean/v2 · Seedance 2.5 (720p)",
                "credits": 10,
                "maxConc": 8,
                "avgMin": "4–8m",
                "enabled": True,
                "tag": "标准",
                "video_model": "yy-v-z02g",
                "llm_model": "gemini-4-hydrogen",
                "allowed_resolutions": ["720p"],
                "allowed_families": ["seedance-2.5"],
                # 同一档位在别的供应商上的模型/清晰度（任务创建时按 provider 取用）
                "provider": "yingyue",
                "providers": {
                    "yingyue": {
                        # 有序优先级：建任务时取第一个在模型库里可用的，冻结进快照。
                        # n93c 失效时自动落到 z02g，之后仍走家族内的候选池。
                        "model": "yy-v-z02g",
                        "models": ["yy-v-n93c", "yy-v-z02g"],
                        "allowed_resolutions": ["720p"],
                        # 回落池只留 2.5；钉住的 n93c 属于 2.0，靠型号白名单单独放行
                        "allowed_families": ["seedance-2.5"],
                    },
                    "haomao": {
                        "model": "seedance-2.5-flash",
                        "allowed_resolutions": ["720p"],
                        "allowed_families": ["seedance-2.5"],
                    },
                },
            },
            {
                # 工作台的高清档：影跃目录里只有 MAGI 2 能出 1080p。
                # 默认 yy-v-m18k，不可用时由模型条件在该家族内顺延。
                "id": "hd",
                "name": "高清档",
                "pipeline": "anchor/lean/v2 · Sand AI MAGI-2 (1080p) · 实时通道",
                "credits": 12,
                "maxConc": 6,
                "avgMin": "5–10m",
                "enabled": True,
                # 任务队列卡片上显示档位名，便于认出 1080p 任务
                "badge_in_queue": True,
                "tag": "高清",
                "video_model": "sand-magi-2",
                # 空值表示沿用每一步自己的绑定，而不是整条链路换成同一个模型
                "llm_model": "",
                "allowed_resolutions": ["1080p"],
                "allowed_families": ["magi-2"],
                # 1080p 固定走 Sand AI 的 Ark 兼容实时通道（sand-magi-2），不再回落影跃 m18k
                "provider": "sand",
                "providers": {
                    "sand": {
                        "model": "sand-magi-2",
                        "allowed_resolutions": ["1080p"],
                        "allowed_families": ["magi-2"],
                    },
                },
            },
            {
                "id": "i2v_pro",
                "name": "🖼️ 图生视频 Remotion 4 引擎",
                "pipeline": "img2vid · 融图+配音+Remotion 4 运镜合成 (零AI视频费)",
                "credits": 4,
                "maxConc": 10,
                "avgMin": "1–2m",
                "enabled": True,
                "tag": "图生专用",
                "video_model": "local-remotion",
                "llm_model": "gemini-4-hydrogen",
                "allowed_resolutions": ["720p", "1080p"],
            },
            {
                "id": "sofa_rep_pro",
                "name": "🛋️ 沙发复刻6步引擎",
                "pipeline": "sofa_replicate · 拉片归因+锁形融图+Seedance 2.5",
                "credits": 12,
                "maxConc": 8,
                "avgMin": "4–7m",
                "enabled": True,
                "tag": "复刻专用",
                "video_model": "yy-v-z02g",
                "llm_model": "gemini-4-hydrogen",
                "allowed_resolutions": ["720p", "1080p"],
                "allowed_families": ["seedance-2.5"],
            },
        ],
        # 按步骤切换的模型方案，等价于 ai_for_ads 的 config/stage_models_*.json
        "llm_presets": {
            "google": {
                "label": "现状 · 全部 Gemini",
                "steps": {
                    "step0": {"primary": "gemini-3.8-flash", "fallbacks": ["gemini-3.1-pro-preview"], "params": {"temperature": 0.2}},
                    "step1": {"primary": "gemini-3.1-pro-preview", "fallbacks": ["gemini-3.8-flash"], "params": {"temperature": 0.25}},
                    "step2": {"primary": "gemini-3.1-pro-preview", "fallbacks": ["gemini-3.8-flash"], "params": {"temperature": 0.45}},
                    "step3": {"primary": "gemini-3.8-flash", "fallbacks": ["gemini-3.1-pro-preview"], "params": {"temperature": 0.2}},
                    "step4": {"primary": "gemini-3.1-pro-preview", "fallbacks": ["gemini-3.8-flash"], "params": {"temperature": 0.35}},
                    "step5": {"primary": "gemini-3.1-pro-preview", "fallbacks": ["gemini-3.8-flash"], "params": {"temperature": 0.3}},
                },
            },
            # 与 ai_for_ads 的 config/stage_models_lean.json 一一对应：
            # 推理重的步骤给 deepseek + high，读图/资料整理给 doubao。
            "ark": {
                "label": "方舟 · 对齐 ai_for_ads lean 配置",
                # 温度沿用 ai_for_ads/scripts/direct_stage.py 的规则：
                # step0/step1 取 0.3，其余取 0.5，审修（step3）取 0.2。
                "steps": {
                    "step0": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.3, "reasoning_effort": "high"}},
                    "step1": {"primary": "ark-doubao-seed-2-1-pro", "fallbacks": [], "params": {"temperature": 0.3, "reasoning_effort": "medium"}},
                    "step2": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.5, "reasoning_effort": "high"}},
                    "step3": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.2, "reasoning_effort": "off"}},
                    "step4": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.5, "reasoning_effort": "high"}},
                    "step5": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.5, "reasoning_effort": "high"}},
                },
            },
            "mixed": {
                "label": "混合 · 资料与快修走 Gemini，编剧与导演走方舟",
                "steps": {
                    "step0": {"primary": "gemini-3.8-flash", "fallbacks": ["gemini-3.1-pro-preview"], "params": {"temperature": 0.2}},
                    "step1": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.3, "reasoning_effort": "off"}},
                    "step2": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.5, "reasoning_effort": "high"}},
                    "step3": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.2, "reasoning_effort": "off"}},
                    "step4": {"primary": "ark-deepseek-v4-flash", "fallbacks": [], "params": {"temperature": 0.5, "reasoning_effort": "high"}},
                    "step5": {"primary": "gemini-3.1-pro-preview", "fallbacks": ["gemini-3.8-flash"], "params": {"temperature": 0.3}},
                },
            },
        },
        # Fresh installs default to Ark when its key is configured; Gemini remains the
        # fallback for deployments that only have a Gemini key. Existing databases keep
        # whatever the admin last applied.
        "llm_preset_active": "ark" if s.ARK_API_KEY else "google",
        "limits": {
            "max_images": 8,
            "max_mb": 19,
            "default_res": "720p",
            "max_queue_per_user": 10,
            "timeout_minutes": 20,
            "auto_refund_on_fail": True,
            "allow_manual_cancel": True,
        },
        "yy_routing_policy": {
            "primary_family": "seedance-2.5",
            "fallback_families": ["magi-2", "seedance-2.0"],
            "price_min": 1.0,
            "price_max": 7.0,
            "primary_min_prompt_chars": 10000,
            "fallback_min_prompt_chars": 10000,
            "min_images": 1,
            "min_videos": 0,
            "min_audios": 1,
            "max_errors": 3,
        },
        "feedback_tags": [
            {"cat": "话术与卖点", "label": "开头 3 秒不够抓人"},
            {"cat": "话术与卖点", "label": "卖点说得不够突出"},
            {"cat": "话术与卖点", "label": "口播太长 / 语速太快"},
            {"cat": "话术与卖点", "label": "语气太硬 / 广告感太重"},
            {"cat": "画面与镜头", "label": "商品特写太少 / 看不清细节"},
            {"cat": "画面与镜头", "label": "镜头切换太快 / 太乱"},
            {"cat": "画面与镜头", "label": "主播动作或表情生硬"},
            {"cat": "画面与镜头", "label": "商品颜色或搭配图选错"},
            {"cat": "画质与细节", "label": "口型 / 字幕不同步"},
            {"cat": "画质与细节", "label": "画面模糊 / 闪烁穿帮"},
            {"cat": "画质与细节", "label": "商品结构/融图比例变形"},
        ],
    }
    for key, val in defaults.items():
        row = db.get(PlatformConfig, key)
        if not row:
            db.add(PlatformConfig(key=key, value=val, updated_by="system"))
        elif key == "modules" and isinstance(row.value, list):
            changed = False
            updated_mods = []
            for m in row.value:
                if isinstance(m, dict) and m.get("id") == "avatar" and ("DSH" in str(m.get("desc") or "") or m.get("name") == "口播带货工作台"):
                    m = {**m, "name": "口播带货", "desc": defaults["modules"][0]["desc"]}
                    changed = True
                if isinstance(m, dict) and m.get("id") == "img2vid" and (m.get("name") != "图生视频" or m.get("badge") == "三步直出"):
                    m = {**m, "name": "图生视频", "desc": defaults["modules"][1]["desc"], "badge": "极速直出"}
                    changed = True
                if isinstance(m, dict) and m.get("id") == "clone" and (m.get("status") == "coming" or m.get("badge") == "待开放"):
                    clone_def = next((x for x in defaults["modules"] if x.get("id") == "clone"), None) or {}
                    m = {**m, "name": clone_def.get("name", m.get("name")), "desc": clone_def.get("desc", m.get("desc")), "status": "live", "badge": "沙发专享"}
                    changed = True
                if isinstance(m, dict) and m.get("id") == "drama" and (m.get("status") == "coming" or m.get("badge") == "待开放"):
                    drama_def = next((x for x in defaults["modules"] if x.get("id") == "drama"), None) or {}
                    m = {**m, "name": drama_def.get("name", "剧情带货"), "desc": drama_def.get("desc", m.get("desc")), "status": "live", "badge": "NEW"}
                    changed = True
                if isinstance(m, dict) and m.get("id") == "ugc" and (m.get("status") == "coming" or m.get("badge") == "待开放" or m.get("name") == "UGC 种草模式"):
                    ugc_def = next((x for x in defaults["modules"] if x.get("id") == "ugc"), None) or {}
                    m = {**m, "name": ugc_def.get("name", "UGC 种草"), "desc": ugc_def.get("desc", m.get("desc")), "status": "live", "badge": "NEW"}
                    changed = True
                updated_mods.append(m)
            has_replicate_mod = any(isinstance(m, dict) and m.get("id") == "replicate" for m in updated_mods)
            if not has_replicate_mod:
                rep_def = next((x for x in defaults["modules"] if x.get("id") == "replicate"), None)
                if rep_def:
                    ins_idx = next((i + 1 for i, x in enumerate(updated_mods) if isinstance(x, dict) and x.get("id") == "img2vid"), len(updated_mods))
                    updated_mods.insert(ins_idx, rep_def)
                    changed = True
            has_sofa_studio_mod = any(isinstance(m, dict) and m.get("id") == "sofa_studio" for m in updated_mods)
            if not has_sofa_studio_mod:
                sf_def = next((x for x in defaults["modules"] if x.get("id") == "sofa_studio"), None)
                if sf_def:
                    ins_idx = next((i for i, x in enumerate(updated_mods) if isinstance(x, dict) and x.get("id") == "clone"), len(updated_mods))
                    updated_mods.insert(ins_idx, sf_def)
                    changed = True
            if changed:
                row.value = updated_mods
        elif key == "engines" and isinstance(row.value, list):
            changed = False
            updated_engs = []
            default_families = {
                str(x.get("id")): x.get("allowed_families")
                for x in defaults["engines"] if x.get("allowed_families")
            }
            for e in row.value:
                if isinstance(e, dict) and e.get("id") == "i2v_pro" and "场景运镜" in str(e.get("name") or ""):
                    e = {**e, "name": "🖼️ 图生视频 Remotion 4 引擎", "tag": "图生专用"}
                    changed = True
                # `allowed_families` is code-owned: keep it in sync so switching a tier's
                # model pool (e.g. a temporary fallback to another family) only needs a restart.
                if isinstance(e, dict) and default_families.get(str(e.get("id"))):
                    wanted = default_families[str(e.get("id"))]
                    if e.get("allowed_families") != wanted:
                        e = {**e, "allowed_families": wanted}
                        changed = True
                # Per-provider tier defaults are code-owned too: the tier's model and
                # resolution for Haomao must not drift from what the pipeline expects.
                default_eng = next((x for x in defaults["engines"] if isinstance(x, dict) and x.get("id") == (e or {}).get("id")), None)
                if isinstance(e, dict) and default_eng and default_eng.get("providers"):
                    if e.get("provider") != default_eng.get("provider") or e.get("providers") != default_eng["providers"]:
                        e = {**e, "provider": default_eng.get("provider"), "providers": default_eng["providers"]}
                        changed = True
                updated_engs.append(e)
            # Append any default engine the stored config is missing (new tiers such as
            # `hd` must reach existing deployments without wiping operator edits).
            existing_ids = {str(e.get("id")) for e in updated_engs if isinstance(e, dict)}
            for default_eng in defaults["engines"]:
                if str(default_eng.get("id")) not in existing_ids:
                    updated_engs.append(default_eng)
                    changed = True
            if changed:
                row.value = updated_engs
    db.flush()


def _seed_assets_library(db: Session) -> None:
    s = get_settings()
    skills = s.root_path / ".agents" / "skills"

    # Real builtin Host: Z001 鹿鹿
    if not db.get(HostProfile, "Z001"):
        lulu_md = ""
        p = skills / "ecommerce-hosts" / "references" / "lulu" / "profile.md"
        if p.is_file():
            lulu_md = p.read_text(encoding="utf-8")
        db.add(
            HostProfile(
                id="Z001",
                name="鹿鹿 · 品牌专属主播 (Z001)",
                tag="中英双语 · 自然亲和 · 含真实音色",
                default_outfit="C002",
                outfits=_builtin_outfits(
                    "Z001",
                    [
                        ("C001", "C001 休闲基础穿搭"),
                        ("C002", "C002 默认日常穿搭 (推荐)"),
                        ("C003", "C003 蓝灰细横纹连衣裙 + 裸粉细跟"),
                    ],
                ),
                default_location="P001",
                preview_url="/assets/ui-previews/lulu-c002-body.jpg",
                voice_asset_path=".agents/skills/ecommerce-hosts/references/lulu/鹿鹿音色.wav",
                profile_markdown=lulu_md,
                is_builtin=True,
            )
        )

    # Real builtin Host: Z002 alber (no voice sample on file yet)
    if not db.get(HostProfile, "Z002"):
        alber_md = ""
        alber_profile = skills / "ecommerce-hosts" / "references" / "alber" / "profile.md"
        if alber_profile.is_file():
            alber_md = alber_profile.read_text(encoding="utf-8")
        db.add(
            HostProfile(
                id="Z002",
                name="alber · 品牌专属主播 (Z002)",
                tag="温柔知性 · 自然大方 · 轻熟亲和",
                default_outfit="C004",
                outfits=_builtin_outfits("Z002", [("C004", "C004 深咖Polo＋白直筒九分裤 (默认)")]),
                default_location="P001",
                preview_url="/assets/ui-previews/alber-c004-body.jpg",
                voice_asset_path=".agents/skills/ecommerce-hosts/references/alber/alber音色.wav",
                profile_markdown=alber_md,
                is_builtin=True,
            )
        )

    # Real builtin Host: Z003 bella (no voice sample on file yet)
    if not db.get(HostProfile, "Z003"):
        bella_md = ""
        bella_profile = skills / "ecommerce-hosts" / "references" / "bella" / "profile.md"
        if bella_profile.is_file():
            bella_md = bella_profile.read_text(encoding="utf-8")
        db.add(
            HostProfile(
                id="Z003",
                name="bella · 品牌专属主播 (Z003)",
                tag="清冷温柔 · 纯净优雅 · 安静克制",
                default_outfit="C005",
                outfits=_builtin_outfits("Z003", [("C005", "C005 奶油白挂脖长裙＋蕾丝中袜 (默认)")]),
                default_location="P001",
                preview_url="/assets/ui-previews/bella-c005-body.jpg",
                voice_asset_path=".agents/skills/ecommerce-hosts/references/bella/bella音色.wav",
                profile_markdown=bella_md,
                is_builtin=True,
            )
        )

    # Backfill per-outfit previews for databases seeded before outfits carried an image.
    _sync_builtin_outfit_previews(db)

    # Real builtin Locations: P001 & P002
    locations = [
        (
            "P001",
            "美式阳光客厅 (P001)",
            "居家 / 沙发 / 3C / 日用",
            "自然窗光 5200K，木质庭院客厅，适配欧美家居、沙发与日用好物展示",
            "/assets/ui-previews/living-room.jpg",
            "references/home/wood-courtyard-living-room/profile.md",
        ),
        (
            "P002",
            "户外湖边木栈桥 (P002)",
            "服饰 / 户外 / 便携 / 穿戴",
            "通透自然日光与水景景深，适配户外、穿戴与运动类产品",
            "/assets/ui-previews/lakeside-dock.jpg",
            "references/outdoor/lakeside-wooden-dock/profile.md",
        ),
        (
            "P003",
            "法国老城石板街 (P003)",
            "户外 / 街拍 / 服饰 / 生活",
            "暖黄石灰岩立面、单车道石板路与蓝色细线，强单点透视，适配街拍、服饰与生活方式展示",
            "/assets/ui-previews/french-street.jpg",
            "references/outdoor/french-old-town-cobblestone-street/profile.md",
        ),
        (
            "P004",
            "日式客厅 (P004)",
            "居家 / 日式 / 家居 / 生活",
            "现代日式原木风客厅，奶油白与浅橡木，左侧落地窗加木质百叶帘的午后条纹光影",
            "/assets/ui-previews/japanese-living-room.jpg",
            "references/home/japanese-oak-living-room/profile.md",
        ),
    ]
    for lid, name, tag, desc, preview, rel_md in locations:
        if not db.get(LocationProfile, lid):
            md_text = ""
            p = skills / "ecommerce-locations" / rel_md
            if p.is_file():
                md_text = p.read_text(encoding="utf-8")
            db.add(
                LocationProfile(
                    id=lid,
                    name=name,
                    tag=tag,
                    description=desc,
                    preview_url=preview,
                    image_path=preview,
                    profile_markdown=md_text,
                    is_builtin=True,
                )
            )

    # Plot templates
    if db.scalars(select(PlotTemplate)).first() is None:
        for pid, title, sub, rhythm in [
            ("plot_pain", "痛点反转剧", "日常尴尬 → 用产品秒解决", "0-3s 痛点冲突开场 → 3-10s 商品实测救场 → 10-15s 真香种草引导"),
            ("plot_friend", "闺蜜/同事安利", "真实聊天场景自然种草", "0-3s 闺蜜好奇追问 → 3-10s 现场上手体验 → 10-15s 链接分享促单"),
            ("plot_unbox", "开箱实测惊喜", "拆箱第一视角直观对比", "0-3s 快递拆箱悬念 → 3-10s 细节暴力实测 → 10-15s 限时福利收尾"),
            ("plot_sofa_custom", "沙发定制空间改造", "异形客厅痛点 → 尺寸面料定制焕新", "0-3s 窄门/小客厅痛点 → 3-9s 陷落坐感+抗猫抓测试 → 9-13s 色板/模块切换 → 13-15s 领免费面料小样"),
        ]:
            db.add(PlotTemplate(id=pid, title=title, subtitle=sub, rhythm=rhythm))

    # Compliance terms
    if db.scalars(select(ComplianceTerm)).first() is None:
        for term, alt in [
            ("Cure pain", "Relieve daily tension"),
            ("治愈疼痛", "舒缓日常紧绷感"),
            ("100% Guaranteed", "30-Day Risk-Free Trial"),
            ("Medical Grade", "Ergonomic Daily Support"),
            ("Instant Weight Loss", "Designed for Everyday Active Comfort"),
            ("全网第一", "深受海外买家好评"),
        ]:
            db.add(ComplianceTerm(blocked_term=term, safe_alternative=alt))

    # Starter Audit log
    if db.scalars(select(AuditLog)).first() is None:
        db.add(
            AuditLog(
                actor="System Bootstrap",
                module="系统初始化",
                detail="初始化 PostgreSQL 16 标准化契约底座、4.1 基础模型工具库与 4.2 链路步骤模型编排配置",
                ok=True,
            )
        )
    db.flush()


def seed_all(db: Session) -> None:
    # A brand-new database adopts the Ark text channel when its key exists; an established
    # database keeps whatever preset the admin last applied.
    fresh_preset = db.get(PlatformConfig, "llm_preset_active") is None
    _seed_roles_and_users(db)
    _seed_model_tools(db)
    _seed_pipeline_bindings(db)
    _seed_yy_catalog(db)
    _seed_platform_configs(db)
    if fresh_preset and get_settings().ARK_API_KEY:
        from app.pipelines.llm_presets import apply_preset

        apply_preset(db, "ark", actor="bootstrap")
    _seed_assets_library(db)
    db.commit()
    logger.info("FlowAI database seed check completed.")
