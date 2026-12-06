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
    AuditLog,
    ComplianceTerm,
    HostProfile,
    LocationProfile,
    ModelTool,
    PipelineBinding,
    PlatformConfig,
    PlotTemplate,
    Product,
    Role,
    User,
    YYModelCatalog,
)

logger = logging.getLogger(__name__)


def _seed_roles_and_users(db: Session) -> None:
    s = get_settings()
    roles_data = [
        {
            "id": "super_admin",
            "name": "👑 超级管理员",
            "is_system": True,
            "description": "拥有平台全量创作、资产、模型工具配置、链路编排与权限管理最高权限",
            "permissions": [
                "studio.avatar", "studio.img2vid", "studio.sofa_replicate", "studio.drama", "studio.ugc",
                "studio.batch", "studio.vip_engine",
                "video.view_own", "video.view_team", "video.regen", "video.download", "video.delete",
                "asset.view", "asset.sku_edit", "asset.host_edit", "asset.plot_edit", "asset.compliance",
                "dist.view", "dist.publish", "dist.account",
                "admin.config", "admin.models", "admin.pipelines", "admin.users", "admin.roles",
            ],
        },
        {
            "id": "ops_lead",
            "name": "🧭 运营主管 / 编导长",
            "is_system": True,
            "description": "负责团队素材质量、资产库维护、批量裂变、AI 诊断改版与投放推流",
            "permissions": [
                "studio.avatar", "studio.img2vid", "studio.sofa_replicate", "studio.drama", "studio.ugc",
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
                "studio.avatar", "studio.img2vid", "studio.sofa_replicate", "studio.drama", "studio.ugc",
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
        if not db.get(Role, r["id"]):
            db.add(Role(**r))

    db.flush()

    users_data = [
        {
            "id": "usr_admin",
            "name": "陈思远",
            "email": s.ADMIN_EMAIL,
            "password_hash": hash_password(s.ADMIN_PASSWORD),
            "department": "平台增长部",
            "role_id": "super_admin",
            "monthly_quota_credits": 5000,
            "used_credits": 0,
            "status": "active",
        },
        {
            "id": "usr_ops",
            "name": "林嘉琪",
            "email": "jiaqi.lin@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "北美创意编导组",
            "role_id": "ops_lead",
            "monthly_quota_credits": 2000,
            "used_credits": 0,
            "status": "active",
        },
        {
            "id": "usr_creator",
            "name": "周明宇",
            "email": "mingyu.zhou@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "北美创意编导组",
            "role_id": "creator",
            "monthly_quota_credits": 1000,
            "used_credits": 0,
            "status": "active",
        },
        {
            "id": "usr_buyer",
            "name": "王若彤",
            "email": "ruotong.wang@flowai.com",
            "password_hash": hash_password("FlowAI@2026"),
            "department": "TikTok 效果投放组",
            "role_id": "buyer",
            "monthly_quota_credits": 1200,
            "used_credits": 0,
            "status": "active",
        },
    ]
    for u in users_data:
        existing = db.scalars(select(User).where(User.email == u["email"])).first()
        if not existing:
            db.add(User(**u))
    db.flush()


def _seed_model_tools(db: Session) -> None:
    """Requirement 4.1: Preload every required model & local tool with pricing, base URL, and encrypted API key."""
    s = get_settings()
    gemini_key = encrypt_secret(s.GEMINI_API_KEY)
    gemini_url = s.GEMINI_BASE_URL or "https://sapi.zly168.cn/v1beta"
    yy_key = encrypt_secret(s.YINGYUE_API_KEY)
    yy_url = s.YINGYUE_BASE_URL or "https://yingyue.video"
    dash_key = encrypt_secret(s.DASHSCOPE_API_KEY)
    dash_url = s.DASHSCOPE_API_BASE_URL or "https://ws-n4t6m8fpabxep4qm.cn-beijing.maas.aliyuncs.com/api/v1"

    tools = [
        # 1. 文本与多模态理解 (0.06 元/次)
        {
            "code": "gemini-3.1-pro-preview",
            "name": "Gemini 3.1 Pro Preview (多模态理解/编剧/导演)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-3.1-pro-preview",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次（支持在后台切换为按 token 计价）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 32768},
            "enabled": True,
            "is_default": True,
            "sort_order": 10,
        },
        {
            "code": "gemini-3.8-flash",
            "name": "Gemini 3.8 Flash (高速资料整理/审修/分镜)",
            "category": "llm_multimodal",
            "provider": "gemini_relay",
            "model_name": "gemini-3.8-flash",
            "is_local": False,
            "base_url": gemini_url,
            "api_key_encrypted": gemini_key,
            "billing_mode": "per_call",
            "unit_price_yuan": Decimal("0.0600"),
            "price_note": "0.06 元/次（高性价比快速推理）",
            "capabilities": {"vision": True, "json_mode": True, "max_output_tokens": 16384},
            "enabled": True,
            "is_default": False,
            "sort_order": 11,
        },
        # 2. AI 生图 (0.15 元/张/次)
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
            # Backfill encrypted key on boot if DB row has empty key but .env now provides one
            if not existing.api_key_encrypted and item["api_key_encrypted"]:
                existing.api_key_encrypted = item["api_key_encrypted"]
            if not existing.base_url and item["base_url"]:
                existing.base_url = item["base_url"]
            if existing.code == "local-remotion" and existing.base_url == "http://ai_export_ai_video-renderer-1:4000":
                existing.base_url = item["base_url"]
                existing.name = item["name"]
                existing.model_name = item["model_name"]
                existing.price_note = item["price_note"]
    db.flush()


def _seed_pipeline_bindings(db: Session) -> None:
    """Requirement 4.2: Default step -> model/tool mappings (all live-editable in Admin Console)."""
    bindings = [
        # ---- 口播带货 (lean-minimal-v2.md) ----
        ("anchor_lean", "step0", "step0 · 客户资料整理", 1, "llm_queue", "gemini-3.8-flash", ["gemini-3.1-pro-preview"], ["local-pillow"], {"temperature": 0.2}),
        ("anchor_lean", "step1", "step1 · 商品理解与分图", 2, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], ["local-pillow"], {"temperature": 0.25}),
        ("anchor_lean", "step2", "step2 · 编剧时间轴与台词", 3, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.45}),
        ("anchor_lean", "step3", "step3 · 导演快修(修编剧稿)", 4, "llm_queue", "gemini-3.8-flash", ["gemini-3.1-pro-preview"], [], {"temperature": 0.2}),
        ("anchor_lean", "step4", "step4 · 导演可执行剧本", 5, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.35}),
        ("anchor_lean", "step5", "step5 · 导演快修(重做反馈)", 6, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.3}),
        ("anchor_lean", "step_final", "step_final · 影跃视频生成", 7, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["local-pillow", "local-ffmpeg"], {"use_plaza_router": True}),
        # ---- 场景运镜广告 (参考 ai_export_ads_video: 场景融图 -> 分镜配音 -> Remotion 4 运镜合成，不用 AI 生视频) ----
        ("img2vid", "i2v_scene_fusion", "阶段1 · 场景融图 (视觉分析+抠图+AI融图)", 1, "image_queue", "gpt-image-2.6", ["gemini-3.1-flash-image"], ["gemini-3.1-pro-preview", "local-rembg", "local-pillow"], {"scene_count": 3}),
        ("img2vid", "i2v_storyboard_tts", "阶段2 · 分镜编导与配音 (LLM+CosyVoice)", 2, "llm_queue", "gemini-3.8-flash", ["gemini-3.1-pro-preview"], ["cosyvoice-v3-flash", "local-ffmpeg"], {"voice": "longanyang"}),
        ("img2vid", "i2v_video_gen", "阶段3 · 场景运镜合成 (Remotion 4 + FFmpeg)", 3, "render_queue", "local-remotion", ["local-ffmpeg"], ["local-ffmpeg"], {"render_with_remotion": True, "motion_mode": "photo_motion", "fps": 30}),
        # ---- 视频复刻 (沙发成品+定制 6 步引擎) ----
        ("sofa_replicate", "rep_step0_deconstruct", "步骤0 · 爆款拉片与留人/促单归因", 1, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], ["local-ffmpeg"], {"max_keyframes": 12}),
        ("sofa_replicate", "rep_step1_sofa_market", "步骤1 · 沙发档案(成品/定制)与人文适配", 2, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], ["local-pillow"], {}),
        ("sofa_replicate", "rep_step2_script", "步骤2 · 复刻分镜与本土促单口播", 3, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {}),
        ("sofa_replicate", "rep_step3_keyframe_fusion", "步骤3 · 客厅空间融图与沙发锁形", 4, "image_queue", "gpt-image-2.6", ["gemini-3.1-flash-image"], ["local-rembg", "local-pillow"], {}),
        ("sofa_replicate", "rep_step4_shot_video_tts", "步骤4 · 分镜动态视频与本土配音", 5, "video_queue", "yy-v-z02g", ["yy-v-n93c"], ["cosyvoice-v3-flash"], {"use_plaza_router": True}),
        ("sofa_replicate", "rep_step5_edit_pack", "步骤5 · 卡点剪辑与TikTok安全区包装", 6, "render_queue", "local-ffmpeg", [], ["local-remotion"], {}),
        # ---- AI 契约质量诊断引擎 (2.2) ----
        ("diagnosis", "contract_diagnose", "AI 契约根因诊断引擎", 1, "llm_queue", "gemini-3.1-pro-preview", ["gemini-3.8-flash"], [], {"temperature": 0.2}),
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
    defaults = {
        "modules": [
            {"id": "avatar", "icon": "🗣️", "name": "口播带货工作台", "desc": "去 DSH 纯 Python 版 Lean 链路（step0→step5→step_final），单图片池自动分色与搭配识别", "status": "live", "badge": "主推"},
            {"id": "img2vid", "icon": "🖼️", "name": "场景运镜广告", "desc": "参考 ai_export_ads_video：AI 商业场景融图 → 分镜配音 → Remotion 4 运镜与卖点卡/CTA 合成（无 AI 生视频，零商品变形）", "status": "live", "badge": "Remotion 4"},
            {"id": "clone", "icon": "🛋️", "name": "沙发爆款视频复刻（成品/定制）", "desc": "商业编导脑 + 导演剪辑眼 6 步复刻引擎，内置 4 套 TikTok 爆款骨架、5 大区域人文库与客厅锁形融图（后台可一键开启）", "status": "coming", "badge": "待开放"},
            {"id": "drama", "icon": "🎭", "name": "剧情带货（真人剧情）", "desc": "痛点反转、闺蜜安利等剧情模板；复用 Lean 链路注入剧情结构", "status": "coming", "badge": "待开放"},
            {"id": "ugc", "icon": "✨", "name": "UGC 种草模式", "desc": "模拟买家随手拍开箱视角，降低广告感", "status": "coming", "badge": "待开放"},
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
                {"val": "es", "label": "🇪🇸 西班牙语", "on": True},
                {"val": "de", "label": "🇩🇪 德语", "on": True},
                {"val": "ja", "label": "🇯🇵 日语", "on": True},
            ],
        },
        "engines": [
            {
                "id": "high",
                "name": "⚡ 高质标准版",
                "pipeline": "anchor/lean/v2 · Seedance 2.5 (720p)",
                "credits": 10,
                "maxConc": 8,
                "avgMin": "4–8m",
                "enabled": True,
                "tag": "推荐",
                "video_model": "yy-v-z02g",
                "llm_model": "gemini-3.1-pro-preview",
                "allowed_resolutions": ["720p"],
            },
            {
                "id": "fast",
                "name": "🚀 极速测款版",
                "pipeline": "anchor/lean/v2 · Seedance 2.0 (720p)",
                "credits": 8,
                "maxConc": 12,
                "avgMin": "3–6m",
                "enabled": True,
                "tag": "测款",
                "video_model": "yy-v-n93c",
                "llm_model": "gemini-3.8-flash",
                "allowed_resolutions": ["720p"],
            },
            {
                "id": "i2v_pro",
                "name": "🖼️ 场景运镜广告 Remotion 4 引擎",
                "pipeline": "img2vid · 融图+配音+Remotion 4 运镜合成 (零AI视频费)",
                "credits": 4,
                "maxConc": 10,
                "avgMin": "1–2m",
                "enabled": True,
                "tag": "运镜专用",
                "video_model": "local-remotion",
                "llm_model": "gemini-3.8-flash",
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
                "llm_model": "gemini-3.1-pro-preview",
                "allowed_resolutions": ["720p", "1080p"],
            },
        ],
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
            "price_max": 5.0,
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
        if not db.get(PlatformConfig, key):
            db.add(PlatformConfig(key=key, value=val, updated_by="system"))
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
                outfits=[
                    {"id": "C001", "label": "C001 休闲基础穿搭"},
                    {"id": "C002", "label": "C002 默认日常穿搭 (推荐)"},
                    {"id": "C003", "label": "C003 蓝灰细横纹连衣裙 + 裸粉细跟"},
                ],
                default_location="P001",
                preview_url="/assets/ui-previews/lulu-c002.jpg",
                voice_asset_path=".agents/skills/ecommerce-hosts/references/lulu/鹿鹿音色.wav",
                profile_markdown=lulu_md,
                is_builtin=True,
            )
        )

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
    _seed_roles_and_users(db)
    _seed_model_tools(db)
    _seed_pipeline_bindings(db)
    _seed_yy_catalog(db)
    _seed_platform_configs(db)
    _seed_assets_library(db)
    db.commit()
    logger.info("FlowAI database seed check completed.")
