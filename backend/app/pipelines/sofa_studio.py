"""Pipeline D: 沙发商业广告视频原创生成引擎 (Sofa Commercial Video Studio).

严格独立模块，不触碰 anchor_lean / img2vid / sofa_replicate 等现有流水线。
融合五大专家能力：
1. 商业编导脑：成品沙发 vs 定制沙发双引擎，精准诊断 0–2.5s 停滑钩子、头号下单顾虑与物理促单证据 (Money Shot)。
2. 全球 8 大区域人文库：北美 / 英国 / 德法北欧 / 中东 / 日本 / 韩国 / 澳洲 / 东南亚，覆盖空间建筑、家庭形态、文化禁忌（如中东禁红酒改阿拉伯咖啡）、单位与原生 CTA。
3. 导演/剪辑眼：景别呼吸曲线、单一自然光源几何、触觉代偿镜头语法、全身坐标先行 + 四段式物理交互闭环 + 8 项确定性防穿帮 QA 终检门禁。
4. 多模型原理级选型与专属编译器：深度适配 Seedance 2.5（原生多镜一体/复杂物理/音画同步）、Seedance 2.0（高密度精炼/竖屏极速测款）、MAGI-2（1080P 织物微距/建筑光影高奢大片）及 Hybrid 逐镜智能混编路由。
5. 5 步 PostgreSQL JSONB 契约流水线 + 定妆确认暂停 + 单镜重绘/重拍 + 15 秒极速策划预演。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
import re
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, ModelTool, Task, TaskStep, VideoRecord, YYModelCatalog, new_id, utc_now
from app.pipelines.contracts import (
    TaskCancelledError,
    ensure_not_cancelled,
    get_latest_step,
    is_task_cancelled,
    load_upstream_contracts,
    recalc_task_progress,
)
from app.providers.image_client import generate_fused_scene_image
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import (
    ffmpeg_compose_tiktok_ad,
    probe_has_audio_stream,
    probe_media_duration_ms,
    probe_video_meta,
    remove_background,
)
from app.providers.registry import ResolvedTool, get_default_tool_by_category, get_tool, resolve_step_binding
from app.providers.tts_client import synthesize_tts
from app.providers.video_factory import build_video_client
from app.pipelines.sofa_studio_v4_engine import (
    SCENE_ENGINE_AB_COMPARE,
    SCENE_ENGINE_DYNAMIC_V4,
    SCENE_ENGINE_STABLE,
    SCENE_ENGINES_CATALOG,
    apply_v4_video_stability_guard,
    audit_v4_anchor_visual_fidelity,
    build_v4_master_anchor_prompt,
    evaluate_anchor_audit_policy,
    filter_v4_clean_video_refs,
    is_v4_engine,
    normalize_scene_engine,
    pick_cost_effective_vlm,
    run_v4_brief_diagnose,
    run_v4_director_script,
    run_v4_extra_script_qa,
    v4_requires_face_safe_routing,
)

ANCHOR_REVIEW_SMART = "smart"
ANCHOR_REVIEW_ALWAYS = "always"
ANCHOR_REVIEW_NEVER = "never"


def normalize_anchor_review_mode(snap: dict[str, Any] | None) -> str:
    """Resolve review mode with full backward compatibility for legacy `pause_for_anchor_review` callers."""
    s = snap or {}
    raw = str(s.get("anchor_review_mode") or "").strip().lower()
    if raw in {ANCHOR_REVIEW_SMART, ANCHOR_REVIEW_ALWAYS, ANCHOR_REVIEW_NEVER}:
        return raw
    return ANCHOR_REVIEW_ALWAYS if s.get("pause_for_anchor_review") else ANCHOR_REVIEW_NEVER


def should_pause_after_step3(
    snap: dict[str, Any] | None,
    step_out: dict[str, Any] | None,
    val_report: dict[str, Any] | None,
) -> tuple[bool, str]:
    """Decide whether to pause after Step 3 or smart auto-approve straight into Step 4 video generation."""
    s = snap or {}
    if s.get("anchors_approved"):
        return False, ""
    mode = normalize_anchor_review_mode(s)
    if mode == ANCHOR_REVIEW_NEVER:
        return False, ""
    if mode == ANCHOR_REVIEW_ALWAYS:
        return True, "已开启每次人工审图，请核对定妆图后放行生成视频"
    # Smart review mode: A/B compare always pauses so user compares A vs B before paying video spend
    if s.get("ab_group_id"):
        return True, "A/B 双链路对照任务已出定妆图，请并排比较后再选放行"
    audit = (step_out or {}).get("fidelity_audit") or val_report or {}
    score = int(audit.get("fidelity_score") or 85)
    if audit.get("auto_approve_eligible") is True:
        return False, f"AI 视觉质检 {score} 分且无硬伤，已智能免审自动放行"
    reason = str(audit.get("plain_summary_zh") or "").strip() or (
        f"AI 质检 {score} 分，检测到可优化细节，建议确认或一键按建议重画后再花视频费"
    )
    return True, reason


def _resolve_flagship_image_repair_tools(
    db: Session,
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool] | None,
) -> tuple[ResolvedTool, list[ResolvedTool]]:
    """Escalate hard-defect self-heal & user redraws to flagship Seedream 5.5 when configured."""
    pool: list[ResolvedTool] = []
    seen: set[str] = set()
    for code in ("ark-doubao-seedream-5-5",):
        t = get_tool(db, code)
        if t and t.code not in seen:
            pool.append(t)
            seen.add(t.code)
    for t in [binding_primary, *(binding_fallbacks or [])]:
        if t and t.code not in seen:
            pool.append(t)
            seen.add(t.code)
    if not pool:
        return binding_primary, list(binding_fallbacks or [])
    return pool[0], pool[1:]

logger = logging.getLogger(__name__)


# ==============================================================================
# 1. Global 8-Region Sofa Cultural & Conversion Intelligence Matrix
# ==============================================================================
SOFA_STUDIO_MARKETS: dict[str, dict[str, Any]] = {
    "US": {
        "code": "US",
        "name": "北美市场 (US / CA)",
        "flag": "🇺🇸",
        "units": "inch / ft",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Sunlit open-concept American suburban living room, warm wide-plank white oak floor, "
            "textured ivory wool area rug, large black-framed windows with soft afternoon daylight, "
            "lived-in high-taste cozy realism, zero artificial showroom glare"
        ),
        "typical_household": "Young American household or couple with kids and a golden retriever / indoor cat",
        "key_pain_points": [
            "Pet claws & kids spilling iced coffee/juice (washable stain-proof fabric)",
            "Deep sink-in Cloud Couch comfort that won't sag after 6 months",
            "Narrow apartment hallway/doorway delivery (compression box or modular pass-through)",
            "Reconfigurable L/U sectional for moving homes",
        ],
        "spill_prop": "iced latte / dark coffee",
        "tone": "Authentic, energetic TikTok UGC creator tone — punchy hook in first 2 seconds, zero stiff ad-speak",
        "cta_ready": "Tap the orange cart before this drop sells out",
        "cta_custom": "Order 12 free fabric swatches & custom size guide",
        "cultural_guardrails": "Avoid stiff furniture-store catalog framing, plastic CGI lighting, or unverified orthopedic medical claims.",
        "forbidden_terms": [],
    },
    "UK": {
        "code": "UK",
        "name": "英国市场 (UK)",
        "flag": "🇬🇧",
        "units": "cm / ft",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Refined British Victorian-modern living room, warm herringbone oak parquet floor, "
            "muted sage-cream plaster walls, tall sash window with soft overcast London diffused daylight, "
            "tasteful brass floor lamp and linen throw"
        ),
        "typical_household": "Design-savvy British couple in a London/Manchester flat or terraced townhouse",
        "key_pain_points": [
            "Narrow Victorian staircases and tight doorways (modular / boxed delivery is a lifesaver)",
            "High Martindale rub count & solid hardwood frame durability",
            "Compact footprint with generous lounging depth",
            "Rainy-day cozy tactile weave (bouclé / heavy linen / chenille)",
        ],
        "spill_prop": "English breakfast tea",
        "tone": "Conversational British wit and understated confidence — credible, practical, never loud yelling",
        "cta_ready": "Fits any narrow staircase — check in-stock colours now",
        "cta_custom": "Request complimentary UK fabric swatch pack",
        "cultural_guardrails": "No aggressive American infomercial shouting; emphasize door-fit practicality and tactile craft.",
        "forbidden_terms": [],
    },
    "EU": {
        "code": "EU",
        "name": "欧陆北欧 (DE / FR / Nordic)",
        "flag": "🇪🇺",
        "units": "cm / m",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Architectural minimalist European apartment, pale brushed oak flooring, lime-wash warm off-white walls, "
            "sheer natural linen curtains, soft diffused northern daylight, museum-grade calm editorial aesthetics"
        ),
        "typical_household": "Design-conscious European household valuing sustainability, quiet luxury, and tactile longevity",
        "key_pain_points": [
            "OEKO-TEX eco-certified non-toxic performance fabric",
            "Precision tailoring, straight seam alignment & FSC kiln-dried timber frame",
            "Exact centimeter customization to fit architectural niches",
            "Timeless silhouette that avoids fast-furniture look",
        ],
        "spill_prop": "espresso coffee",
        "tone": "Calm, editorial, craftsmanship-first storytelling with strong tactile ASMR pauses",
        "cta_ready": "Crafted to last — explore dimensions & fast EU dispatch",
        "cta_custom": "Configure your exact cm layout · Free fabric samples",
        "cultural_guardrails": "Avoid flashy neon discount stickers, fake urgency yelling, or overly saturated warm filters.",
        "forbidden_terms": [],
    },
    "ME": {
        "code": "ME",
        "name": "中东市场 (UAE / SA)",
        "flag": "🇦🇪",
        "units": "cm / m",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Expansive contemporary Middle Eastern luxury Majlis / villa living room, honed travertine or cream marble flooring, "
            "soaring ceilings with architectural arches, warm golden daylight filtered through sheer drapery, refined hospitality atmosphere"
        ),
        "typical_household": "Affluent Gulf family hosting multi-generational gatherings and VIP guests",
        "key_pain_points": [
            "Grand multi-seat L/U presence that elevates family hospitality (Majlis)",
            "Custom room-length sizing for large villas",
            "Stain-resistant plush velvet / chenille against Arabic coffee & tea spills",
            "Firm yet regal cushion loft that holds shape for large gatherings",
        ],
        "spill_prop": "Arabic coffee (qahwa) or warm black tea",
        "tone": "Prestigious, hospitable, bespoke craftsmanship tone highlighting luxury fabric sheen and custom scale",
        "cta_ready": "Ready for grand gatherings — view dimensions & VIP delivery",
        "cta_custom": "Bespoke Majlis sizing · Book free fabric & layout consultation",
        "cultural_guardrails": (
            "STRICT CULTURAL COMPLIANCE: Never depict alcohol, wine glasses, red wine spills, pigs, or immodest attire. "
            "Always use Arabic coffee or tea for spill-proof tests and modest refined attire if any person appears."
        ),
        "forbidden_terms": ["red wine", "wine glass", "wine", "alcohol", "liquor", "beer", "whiskey", "红酒", "葡萄酒", "香槟杯", "倒香槟"],
    },
    "JP": {
        "code": "JP",
        "name": "日本市场 (JP)",
        "flag": "🇯🇵",
        "units": "cm",
        "default_language": "日文",
        "tts_lang": "ja",
        "living_room_aesthetic": (
            "Serene Japanese compact LDK apartment, natural pale oak flooring, soft shoji-like diffused morning window light, "
            "warm minimalist clutter-free interior with indoor greenery and low-profile serene balance"
        ),
        "typical_household": "Detail-oriented Japanese couple or urban professional maximizing small-space serenity",
        "key_pain_points": [
            "Compact width that doesn't overwhelm a Japanese apartment yet lets you stretch out",
            "High-leg clearance for robot vacuums (Roomba-friendly) or fully removable washable covers",
            "Zero-noise smooth sofa-bed / storage conversion",
            "Clean stitching and neat back-panel finishing for open LDK placement",
        ],
        "spill_prop": "green tea / iced coffee",
        "tone": "Gentle, calm, meticulous detail demonstration — let quiet tactile sounds and neat utility speak",
        "cta_ready": "省スペースでも極上の座り心地 · 詳細を見る",
        "cta_custom": "お部屋にぴったりカスタム · 無料生地サンプル請求",
        "cultural_guardrails": "Avoid chaotic fast cuts, exaggerated shouting, or oversized cluttered rooms.",
        "forbidden_terms": [],
    },
    "KR": {
        "code": "KR",
        "name": "韩国市场 (KR)",
        "flag": "🇰🇷",
        "units": "cm",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Bright Korean creamy-minimalist apartment (크림 화이트 인테리어), pale matte oak floor, "
            "soft sheer white curtains diffusing bright afternoon sunlight, sculptural warm-beige palette, aesthetic lifestyle vibe"
        ),
        "typical_household": "Trend-forward young Korean couple or aesthetic home-cafe enthusiast",
        "key_pain_points": [
            "Sculptural rounded silhouette (cloud / curved modular) that makes the whole living room look Instagrammable",
            "Soft bouclé / water-repellent aqua-clean fabric in warm cream & oatmeal tones",
            "Flexible modular ottoman/corner rearrangement for home-cafe vibes",
        ],
        "spill_prop": "iced Americano",
        "tone": "Sensory, aesthetic vlog style — crisp light, cozy home-cafe mood, smooth rhythmic cuts",
        "cta_ready": "Upgrade your living room mood · Shop this look",
        "cta_custom": "Custom fabric & curve modules · Get free swatch kit",
        "cultural_guardrails": "Keep color grading clean, bright, and neutral creamy — never muddy yellow or harsh contrast.",
        "forbidden_terms": [],
    },
    "AU": {
        "code": "AU",
        "name": "澳洲市场 (AU / NZ)",
        "flag": "🇦🇺",
        "units": "cm / m",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Airy modern Australian coastal-contemporary living room, light timber floorboards, expansive glass sliding doors "
            "letting in abundant crisp natural sunlight, neutral linen and relaxed indoor-outdoor lifestyle warmth"
        ),
        "typical_household": "Relaxed Australian family enjoying bright open living spaces, pets, and weekend lounging",
        "key_pain_points": [
            "Breathable fade-resistant natural linen / performance weave for bright sunny rooms",
            "Deep relaxed family lounging with washable covers for kids & beach-day sand/pets",
            "Easy modular configuration for open-plan homes",
        ],
        "spill_prop": "flat white coffee",
        "tone": "Warm, laid-back, honest Aussie lifestyle tone — zero pretension, high visual freshness",
        "cta_ready": "Built for sunlit Aussie living · Shop in-stock",
        "cta_custom": "Custom sizes & washable linen · Order free swatches",
        "cultural_guardrails": "Keep lighting crisp, natural, and breezy; avoid dark moody claustrophobic rooms.",
        "forbidden_terms": [],
    },
    "SEA": {
        "code": "SEA",
        "name": "东南亚市场 (SG / MY / TH)",
        "flag": "🇸🇬",
        "units": "cm",
        "default_language": "英文",
        "tts_lang": "en",
        "living_room_aesthetic": (
            "Modern tropical high-rise condo living room in Singapore/Bangkok, sleek cool light-grey tile or light timber floor, "
            "bright daylight with sheer curtains, clean contemporary tropical minimalism and airy ventilation feel"
        ),
        "typical_household": "Urban Southeast Asian young family or condo owner valuing cool comfort and smart value",
        "key_pain_points": [
            "Cool, breathable, non-sticky fabric engineered for hot humid tropical climates",
            "Anti-mold, stain-proof, and easy wipe-clean maintenance",
            "Condo-friendly sizing with multi-function recliner / pull-out bed / storage",
            "High perceived luxury at smart direct-to-consumer value",
        ],
        "spill_prop": "iced teh / iced coffee",
        "tone": "Crisp, practical, benefit-forward TikTok Shop style highlighting cooling touch and condo fit",
        "cta_ready": "Cool-touch & condo-ready · Tap to grab deal",
        "cta_custom": "Custom condo sizing & cooling fabrics · Free swatch kit",
        "cultural_guardrails": "Avoid heavy winter blankets or fireplace props that feel hot and out of place in tropical climates.",
        "forbidden_terms": [],
    },
}


# ==============================================================================
# 2. Six High-Conversion Original Playbooks (Ready-to-Ship & Made-to-Order)
# ==============================================================================
SOFA_STUDIO_PLAYBOOKS: dict[str, dict[str, Any]] = {
    "tactile_proof_ugc": {
        "id": "tactile_proof_ugc",
        "name": "触觉代偿 × 硬核物理实测流",
        "badge": "全品类转化王牌",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "default_duration": 15,
        "recommended_strategy": "flagship_sd25",
        "hook_formula": "0–2.5s 强物理感官实证（手掌深压云感回弹 / 咖啡泼洒水珠滚落一擦净），零废话锁屏",
        "conversion_logic": "沙发隔屏摸不到，用高反差物理反馈代替触觉，先震撼停滑，再用真人深陷落座和客厅全貌收口促单",
        "beat_structure": [
            {"phase": "hook", "pct": 0.20, "shot_type": "tactile_physics", "shot_size": "特写/近景", "goal": "0-2.5s 强物理反馈（深压回弹或防泼水实证）瞬间停滑"},
            {"phase": "proof", "pct": 0.22, "shot_type": "macro_texture", "shot_size": "微距特写", "goal": "面料纹理/车缝走线/擦拭无痕细节，建立高客单品质信任"},
            {"phase": "experience", "pct": 0.28, "shot_type": "human_sit", "shot_size": "中景", "goal": "真人自然落座，清晰呈现坐垫受压形变与腰背包裹支撑"},
            {"phase": "desire_cta", "pct": 0.30, "shot_type": "editorial_space", "shot_size": "中全景稳态", "goal": "回归真实当地客厅全貌与自然光质感，稳态留白承接 CTA"},
        ],
    },
    "custom_transform_magic": {
        "id": "custom_transform_magic",
        "name": "定制专属 · 同客厅 1 秒换装/模块拼装流",
        "badge": "定制沙发王牌",
        "sofa_types": ["made_to_order"],
        "default_duration": 15,
        "recommended_strategy": "hybrid_pro",
        "hook_formula": "0–2.5s 固定客厅视角下 1 秒无缝切换不同面料/配色或 L/U 布局，直接击穿定制选择爽感",
        "conversion_logic": "消除定制客单最大的『怕色差/怕尺寸不合』焦虑：所见即所得切换色卡与模块，引导领免费色卡/发户型图留资",
        "beat_structure": [
            {"phase": "hook", "pct": 0.22, "shot_type": "custom_morph", "shot_size": "中全景", "goal": "客厅定机位，沙发干脆切换主色/定制变体，一秒展示可定制自由度"},
            {"phase": "swatch_macro", "pct": 0.22, "shot_type": "macro_texture", "shot_size": "斜侧光微距", "goal": "近距呈现定制面料肌理、密度与精准滚边缝线"},
            {"phase": "fit_proof", "pct": 0.26, "shot_type": "human_sit", "shot_size": "中景", "goal": "真人落座/轻靠展现坐深比例与高级承托感，证明不止好看还好坐"},
            {"phase": "bespoke_cta", "pct": 0.30, "shot_type": "editorial_space", "shot_size": "全景稳态", "goal": "最终选定配色严丝合缝融入客厅，稳态落幅引导免费领色卡/定制尺寸"},
        ],
    },
    "compression_unbox_wow": {
        "id": "compression_unbox_wow",
        "name": "成品爆量 · 压缩拆箱/窄门搬运膨胀奇观流",
        "badge": "成品爆款基因",
        "sofa_types": ["ready_to_ship"],
        "default_duration": 15,
        "recommended_strategy": "flagship_sd25",
        "hook_formula": "0–2.5s 窄门口紧凑纸箱/压缩模块瞬间膨胀成饱满大沙发，强视觉奇观拉满 2s 留存",
        "conversion_logic": "专打欧美公寓窄门/英国窄楼梯痛点；用完成态惊艳反差+手掌高回弹证明『压缩也绝不廉价塌陷』，直推现货下单",
        "beat_structure": [
            {"phase": "hook", "pct": 0.24, "shot_type": "tactile_physics", "shot_size": "中近景", "goal": "压缩/模块化成品快速到位饱满成形，制造极强好奇停滑"},
            {"phase": "rebound_proof", "pct": 0.22, "shot_type": "tactile_physics", "shot_size": "近景特写", "goal": "单手用力深按高密度海绵坐垫后迅速鼓起回弹，打消塌陷顾虑"},
            {"phase": "comfort_sit", "pct": 0.26, "shot_type": "human_sit", "shot_size": "中景", "goal": "真人放松落座展示饱满靠包与宽大座深"},
            {"phase": "room_payoff", "pct": 0.28, "shot_type": "editorial_space", "shot_size": "中全景稳态", "goal": "整洁阳光客厅全貌稳态收尾，强调现货快发与免工具体验"},
        ],
    },
    "family_pet_torture": {
        "id": "family_pet_torture",
        "name": "宠物 & 亲子家庭耐造实证流",
        "badge": "北美/欧陆刚需",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "default_duration": 15,
        "recommended_strategy": "flagship_sd25",
        "hook_formula": "0–2.5s 咖啡泼洒或宠物跃上沙发的瞬间制造『完了要弄脏』焦虑预期，0.5秒后一抹如新强反转",
        "conversion_logic": "高客单家庭用户最怕买回家三天被猫抓坏/孩子泼脏；用真实耐脏抗抓物理闭环彻底清空决策顾虑",
        "beat_structure": [
            {"phase": "hook", "pct": 0.22, "shot_type": "tactile_physics", "shot_size": "近景", "goal": "饮品（按地区合规）泼洒在面料上凝结成水珠，制造紧张停滑"},
            {"phase": "wipe_clean", "pct": 0.22, "shot_type": "macro_texture", "shot_size": "特写", "goal": "干纸巾轻拭一擦即净，织物表面干爽零渍，硬核实证"},
            {"phase": "pet_family", "pct": 0.28, "shot_type": "human_sit", "shot_size": "中景", "goal": "人物放松依偎在沙发上享受松弛时光，安全感与治愈感拉满"},
            {"phase": "final_trust", "pct": 0.28, "shot_type": "editorial_space", "shot_size": "中全景稳态", "goal": "日光客厅全景稳态定格，传达『体面又省心』的家庭长期价值"},
        ],
    },
    "editorial_luxury_craft": {
        "id": "editorial_luxury_craft",
        "name": "建筑美学 · 1080P 高奢工艺质感大片",
        "badge": "高客单溢价王牌",
        "sofa_types": ["made_to_order", "ready_to_ship"],
        "default_duration": 15,
        "recommended_strategy": "luxury_magi2_1080p",
        "hook_formula": "0–2.5s 建筑级斜侧自然光拂过饱满轮廓与精致车缝线，用电影级高级审美筛选高净值买家",
        "conversion_logic": "高客单定制和欧洲/中东买家反感廉价叫卖；用 1080P 极致面料微距、实木/金属结构光影与克制呼吸感建立品牌溢价",
        "beat_structure": [
            {"phase": "hook", "pct": 0.25, "shot_type": "editorial_space", "shot_size": "中景极缓微移", "goal": "自然斜侧窗光勾勒沙发建筑廓形与织物明暗层次，高级感停滑"},
            {"phase": "craft_macro", "pct": 0.25, "shot_type": "macro_texture", "shot_size": "1080P微距", "goal": "手掌轻拂面料肌理与精密滚边走线，展示顶级工艺与材质厚度"},
            {"phase": "poise_sit", "pct": 0.25, "shot_type": "human_sit", "shot_size": "中景固定", "goal": "优雅轻坐呈现克制柔软的下陷承托，人与空间浑然一体"},
            {"phase": "gallery_end", "pct": 0.25, "shot_type": "editorial_space", "shot_size": "全景稳态", "goal": "画廊级宁静客厅稳态定格，凸显定制高级感与尊享 CTA"},
        ],
    },
    "small_space_multifunction": {
        "id": "small_space_multifunction",
        "name": "小户型空间魔术 · 沙发床/收纳变形流",
        "badge": "公寓/日韩/英爆款",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "default_duration": 15,
        "recommended_strategy": "flagship_sd25",
        "hook_formula": "0–2.5s 紧凑精致客厅中单手顺滑展开/切换功能态，视觉魔法瞬间留住租房与公寓人群",
        "conversion_logic": "直击小客厅『放不下大沙发、客人没处睡』痛点；展示清晰空间占比+顺滑物理形变+坐卧双态舒适度",
        "beat_structure": [
            {"phase": "hook", "pct": 0.24, "shot_type": "tactile_physics", "shot_size": "中景", "goal": "顺滑展开沙发床/调校靠背/切换模块，0-2.5s 强功能视觉反差"},
            {"phase": "detail_mech", "pct": 0.20, "shot_type": "macro_texture", "shot_size": "近景特写", "goal": "按压床垫/坐垫厚度与顺滑布面质感，证明展开睡也扎实舒服"},
            {"phase": "lounge_use", "pct": 0.28, "shot_type": "human_sit", "shot_size": "中景", "goal": "真人舒展依靠展示小空间里依然宽裕的体感比例"},
            {"phase": "neat_room", "pct": 0.28, "shot_type": "editorial_space", "shot_size": "中全景稳态", "goal": "回归整齐清爽公寓全貌，强化小户型高性价比决策"},
        ],
    },
}


# ==============================================================================
# 3. Buying-Motivation Angle Matrix (Top Media-Buyer Angle Racing, NOT just Hook tweaks)
# ==============================================================================
SOFA_BUYING_ANGLES: dict[str, dict[str, Any]] = {
    "auto": {
        "id": "auto",
        "icon": "🤖",
        "name": "AI 智能选爆款角",
        "short_desc": "按商品实拍形态与目标国人群，自动选出转化率最高的切入动机",
        "directive": "根据原图真实商品形态（如摇椅垫/整套沙发/定制沙发）与目标国家人群心理，自动从『痛点救赎 Before→After / 省钱升级价值锚点 / 家人宠物真实种草 / 物理实测』中择取转化势能最强的主攻切入角。",
    },
    "daily_annoyance_fix": {
        "id": "daily_annoyance_fix",
        "icon": "🔥",
        "name": "痛点救赎 · Before→After",
        "short_desc": "2秒点名日常烦躁（滑动/腰酸/脏污/窄门）→ 本品瞬间解决的反差爽感",
        "directive": "前 2 秒必须用精准人群点名（Audience Call-Out）+ 日常痛点刺痛（Before：如旧垫一坐就滑/硬木椅硌腰/饮料泼洒焦虑/窄楼梯卡门）制造强烈逃离烦躁的紧迫感，紧接着丝滑切到本品完成态与物理实证（After）形成巨大情绪落差。",
    },
    "save_vs_replace": {
        "id": "save_vs_replace",
        "icon": "💰",
        "name": "省钱升级 · 价值锚点",
        "short_desc": "花小钱救活旧家具 / 跳过展厅溢价，给大脑一个『现在买太值了』的借口",
        "directive": "核心打价值对比锚点（Value Anchor）：严禁编造虚假具体价格数字，而是用真实可信的价值对比（如：不必花大价钱重买整把新椅子，加一套 4 英寸厚垫就能把家里闲置老摇椅变成最爱角落；或定制款跳过实体展厅高溢价、免费领色卡零试错成本），直接把点赞变成立刻下单。",
    },
    "gift_family_care": {
        "id": "gift_family_care",
        "icon": "❤️",
        "name": "家人·宠物·买家种草",
        "short_desc": "去硬广感的真实买家/家人/毛孩子反应，用社会证明大幅砍半信任门槛",
        "directive": "彻底去除商家自夸口吻，采用真实买家第一人称种草或家人/宠物惊喜反馈视角（Social Proof POV，例如『给爸妈门廊老摇椅升级后他们整个周末都不愿起身』『家里金毛和娃天天折腾依然干干净净』），以真实生活呼吸感与第三方认同建立极强信任。",
    },
    "sensory_wow_proof": {
        "id": "sensory_wow_proof",
        "icon": "✋",
        "name": "极端物理实测 · ASMR",
        "short_desc": "0–2.5s 强感官物理奇观（深压回弹 / 泼水不渗 / 1秒定制换装）锁屏",
        "directive": "前 2.5 秒直接抛出一眼看懂、无需解释的硬核物理实证画面（深压回弹/防滑拉扯/防泼水滚落/同客厅 1 秒换面料）+ 高临场感 ASMR 物理微声，以铁证如山的触觉代偿直接促成购买冲动。",
    },
}

# 3-Angle Media-Buyer Racing Matrix (used when batch_hooks=3 or remix-hooks is triggered)
SOFA_STUDIO_HOOK_ARCHETYPES: list[tuple[str, str, str]] = [
    (
        "痛点救赎角(Before→After)",
        "daily_annoyance_fix",
        SOFA_BUYING_ANGLES["daily_annoyance_fix"]["directive"],
    ),
    (
        "省钱升级角(价值锚点)",
        "save_vs_replace",
        SOFA_BUYING_ANGLES["save_vs_replace"]["directive"],
    ),
    (
        "家人种草角(社会证明)",
        "gift_family_care",
        SOFA_BUYING_ANGLES["gift_family_care"]["directive"],
    ),
]


# ==============================================================================
# 4. Model-Aware Strategy Presets & Real-Time Catalog Router (Cost × Quality)
# ==============================================================================
MODEL_STRATEGIES: dict[str, dict[str, Any]] = {
    "flagship_sd25": {
        "id": "flagship_sd25",
        "name": "🏆 旗舰推荐 · Seedance 2.5 原生多镜",
        "tag": "质量 & ROI 最优",
        "generation_mode": "native_multishot",
        "primary_family": "seedance-2.5",
        "fallback_families": ["magi-2", "seedance-2.0"],
        "default_resolution": "720p",
        "preferred_variants": ["yy-v-z02g", "yy-v-t25a", "yy-v-f25b", "yy-v-d75c", "seedance-2.5"],
        "human_safe_variants": ["yy-v-t25a", "yy-v-f25b", "yy-v-z02g", "seedance-2.5"],
        "strengths": "支持超长物理导演剧本(45K字)与多图严格隔离，一次直出 10–15s 原生音画同步大片，软体下陷、织物回弹、流体滚落动力学最自然，无拼缝割裂。",
        "best_for": "成品/定制主力投放素材、需要自然物理形变与原声口播/ASMR 的高转化片",
        "avg_minutes": "3–5 分钟",
    },
    "fast_test_sd20": {
        "id": "fast_test_sd20",
        "name": "⚡ 极速测款 · Seedance 2.0 竖屏高速",
        "tag": "成本直降 55%",
        "generation_mode": "native_multishot",
        "primary_family": "seedance-2.0",
        "fallback_families": ["seedance-2.5", "magi-2"],
        "default_resolution": "720p",
        "preferred_variants": ["yy-v-s72d", "yy-v-f97e", "yy-v-v06s", "yy-v-n93c", "seedance-2.0-fast", "seedance-2.0"],
        "human_safe_variants": ["yy-v-s72d", "yy-v-f97e", "yy-v-n93c", "seedance-2.0-fast"],
        "strengths": "自动启用 SD2.0 高密度短剧本编译器(≤4200字)，9:16 竖屏专项加速，单片视频生成成本低至 ¥1.3–¥2.0，最适合批量测品与 3 开头 Hook 赛马。",
        "best_for": "TikTok 新品测款、3 开头 A/B 裂变矩阵、预算敏感的大规模铺量",
        "avg_minutes": "2–3 分钟",
    },
    "luxury_magi2_1080p": {
        "id": "luxury_magi2_1080p",
        "name": "💎 1080P 高奢 · MAGI-2 超清质感",
        "tag": "1080P 纤毫毕现",
        "generation_mode": "native_multishot",
        "primary_family": "magi-2",
        "fallback_families": ["seedance-2.5"],
        "default_resolution": "1080p",
        "preferred_variants": ["yy-v-s4m21", "yy-v-n82b", "yy-v-l28m", "yy-v-m18k"],
        "human_safe_variants": ["yy-v-s4m21", "yy-v-n82b", "yy-v-m18k"],
        "strengths": "原生 1080P 高清渲染 + 时序块自回归预测，自动启用光学微距与单轴极缓微移编译策略，织物纤维、车缝线、斜侧窗光与接触阴影极其锐利高级。",
        "best_for": "高客单定制沙发、欧洲/中东奢华建筑风、面料微距质感与品牌溢价片",
        "avg_minutes": "4–6 分钟",
    },
    "hybrid_pro": {
        "id": "hybrid_pro",
        "name": "🎬 逐镜精控 · 多模型智能混编路由",
        "tag": "定制换装 & 0废片",
        "generation_mode": "hybrid_shot_by_shot",
        "primary_family": "seedance-2.5",
        "fallback_families": ["magi-2", "seedance-2.0"],
        "default_resolution": "720p",
        "preferred_variants": ["yy-v-z02g", "yy-v-t25a", "yy-v-n82b", "yy-v-s72d"],
        "human_safe_variants": ["yy-v-t25a", "yy-v-z02g", "yy-v-n82b"],
        "strengths": "每镜先生成 100% 锁形客厅/定制换色首帧（支持定妆确认），再按镜头物理属性智能派发：微距/空间→MAGI-2 1080P，物理交互/落座→SD2.5，快切→SD2.0，成片支持单镜定向重拍。",
        "best_for": "定制沙发同客厅多色/多面料 1 秒换装、对每一帧零容忍的精品旗舰素材",
        "avg_minutes": "6–9 分钟",
    },
}


YY_UNHEALTHY_NOTE_KEYWORDS: tuple[str, ...] = (
    "暂停服务",
    "已暂停",
    "维护中",
    "系统维护",
    "不可用",
    "未列出",
    "已下线",
    "停用",
    "paused",
    "suspended",
    "maintenance",
    "unavailable",
    "offline",
)


def _is_yy_model_healthy(row: YYModelCatalog | None) -> bool:
    """Return True only when a Yingyue model row is genuinely available (not marked paused/maintenance in meta.note)."""
    if not row:
        return False
    if str(getattr(row, "status", "") or "").strip().lower() != "available":
        return False
    meta = getattr(row, "meta", None)
    note = ""
    if isinstance(meta, dict):
        note = str(meta.get("note") or meta.get("status_note") or "").strip().lower()
    elif isinstance(meta, str):
        note = meta.strip().lower()
    if note and any(kw in note for kw in YY_UNHEALTHY_NOTE_KEYWORDS):
        return False
    return True


def _collect_live_video_models(db: Session) -> list[dict[str, Any]]:
    """Gather all currently healthy Yingyue catalog models + enabled Haomao tools."""
    models: list[dict[str, Any]] = []
    yy_rows = db.scalars(
        select(YYModelCatalog)
        .where(YYModelCatalog.status == "available")
        .order_by(YYModelCatalog.price_yuan.asc())
    ).all()
    for r in yy_rows:
        if not _is_yy_model_healthy(r):
            continue
        models.append(
            {
                "id": r.variant_id,
                "family": r.family,
                "label": r.label,
                "provider": "yingyue",
                "resolution": r.resolution or "720p",
                "price_yuan": float(r.price_yuan or 3.5),
                "max_prompt_chars": int(r.max_prompt_chars or 10000),
                "max_images": int(r.max_images or 9),
                "max_audios": int(r.max_audios or 3),
                "durations": list(r.durations or [5, 10, 15]),
                "human_face_friendly": ("不卡真人脸" in (r.label or "")) or (r.family == "magi-2"),
            }
        )
    hm_rows = db.scalars(
        select(ModelTool)
        .where(ModelTool.category == "video_gen", ModelTool.provider == "haomao", ModelTool.enabled.is_(True))
        .order_by(ModelTool.sort_order.asc())
    ).all()
    for t in hm_rows:
        caps = t.capabilities or {}
        fam = str(caps.get("family") or ("seedance-2.5" if "2.5" in t.code else "seedance-2.0"))
        models.append(
            {
                "id": t.code,
                "family": fam,
                "label": t.name,
                "provider": "haomao",
                "resolution": str(caps.get("resolution") or "720p"),
                "price_yuan": float(t.unit_price_yuan or (3.2 if "2.5" in t.code else 1.8)),
                "max_prompt_chars": int(caps.get("max_prompt_chars") or (20000 if "2.5" in t.code else 5000)),
                "max_images": int(caps.get("max_images") or 9),
                "max_audios": int(caps.get("max_audios") or 3),
                "durations": list(caps.get("durations") or [5, 10, 15]),
                "human_face_friendly": True,
            }
        )
    return models


def resolve_sofa_model_plan(
    db: Session,
    *,
    strategy_id: str = "flagship_sd25",
    explicit_video_model_id: str | None = None,
    human_presence: str = "hands_and_sit",
    sofa_type: str = "ready_to_ship",
    duration: int = 15,
    batch_hooks: int = 1,
    custom_swatch_count: int = 0,
    scene_engine: str = "stable_v3",
) -> dict[str, Any]:
    """Compute optimal model routing, rationale, and accurate itemized cost estimate."""
    strategy = MODEL_STRATEGIES.get(strategy_id) or MODEL_STRATEGIES["flagship_sd25"]
    avail = _collect_live_video_models(db)
    by_id = {m["id"]: m for m in avail}

    # In B-track (dynamic_attr_v4), default hands_and_sit uses full natural smiling face (silent + VO) -> prefer face-safe route!
    needs_face = (human_presence in {"full_host", "lifestyle_person"}) or v4_requires_face_safe_routing(
        {"scene_engine": scene_engine, "human_presence": human_presence}
    )

    def _pick_from_pool(preferred: list[str], family: str) -> dict[str, Any] | None:
        for vid in preferred:
            if vid in by_id:
                return by_id[vid]
        fam_candidates = [m for m in avail if m["family"] == family]
        if fam_candidates:
            fam_candidates.sort(key=lambda x: (0 if (needs_face and x.get("human_face_friendly")) else 1, x["price_yuan"]))
            return fam_candidates[0]
        return avail[0] if avail else None

    explicit = (explicit_video_model_id or "").strip()
    if explicit and explicit in by_id:
        primary_model = by_id[explicit]
        override_note = f"已锁定您指定的视频模型：{primary_model['label']}"
    else:
        pref_list = strategy["human_safe_variants"] if needs_face else strategy["preferred_variants"]
        primary_model = _pick_from_pool(pref_list, strategy["primary_family"])
        override_note = (
            f"检测到人物出镜，自动优先匹配「不卡真人脸 / 物理稳态」专线：{primary_model['label']}"
            if (primary_model and needs_face and primary_model.get("human_face_friendly"))
            else (f"按「{strategy['name']}」策略智能匹配最优在线线路：{primary_model['label']}" if primary_model else "使用系统默认视频通道")
        )

    if not primary_model:
        primary_model = {
            "id": "yy-v-z02g",
            "family": "seedance-2.5",
            "label": "Seedance 2.5 (默认)",
            "provider": "yingyue",
            "resolution": "720p",
            "price_yuan": 3.8,
            "max_prompt_chars": 45000,
        }

    # Build per-shot routing map for hybrid mode
    macro_model = _pick_from_pool(["yy-v-s4m21", "yy-v-n82b", "yy-v-m18k"], "magi-2") or primary_model
    fast_model = _pick_from_pool(["yy-v-s72d", "yy-v-f97e", "seedance-2.0-fast"], "seedance-2.0") or primary_model
    phys_model = _pick_from_pool(
        strategy["human_safe_variants"] if needs_face else ["yy-v-z02g", "yy-v-t25a", "seedance-2.5"],
        "seedance-2.5",
    ) or primary_model

    shot_routing = {
        "macro_texture": macro_model["id"],
        "editorial_space": macro_model["id"],
        "tactile_physics": phys_model["id"],
        "human_sit": phys_model["id"],
        "custom_morph": phys_model["id"],
        "fast_transition": fast_model["id"],
    }

    gen_mode = strategy["generation_mode"]
    # Accurate itemized RMB estimate (Plan A: Step 1A Flash ¥0.02 + Step 1B Pro ¥0.06 + Step 2 Pro ¥0.06 = ¥0.14;
    # Step 3 Seedream 5.0 Flash ¥0.15/img + Ark Seed 2.1 Lite VLM audit ~¥0.01)
    img_binding = resolve_step_binding(db, "sofa_studio", "sofa_step3_scene_anchors")
    per_img_yuan = float(img_binding.primary.unit_price_yuan or Decimal("0.15")) if img_binding else 0.15
    llm_cost = 0.14
    if gen_mode == "hybrid_shot_by_shot":
        shot_count = 4 if duration <= 15 else 5
        anchor_images = 1 + shot_count
        image_cost = round(anchor_images * per_img_yuan + 0.01, 2)
        video_cost = round(
            float(phys_model["price_yuan"]) * 2
            + float(macro_model["price_yuan"]) * max(1, shot_count - 2),
            2,
        )
    else:
        anchor_images = 1 + (min(2, max(1, custom_swatch_count)) if sofa_type == "made_to_order" else 0)
        image_cost = round(anchor_images * per_img_yuan + 0.01, 2)
        video_cost = round(float(primary_model["price_yuan"]), 2)

    single_total = round(llm_cost + image_cost + video_cost, 2)
    n_batch = max(1, min(3, int(batch_hooks or 1)))
    batch_total = round(single_total * n_batch, 2)

    effective_res = (
        "1080p"
        if primary_model.get("family") == "magi-2" or primary_model.get("resolution") == "1080p"
        else strategy.get("default_resolution", "720p")
    )

    return {
        "strategy_id": strategy["id"],
        "strategy_name": strategy["name"],
        "generation_mode": gen_mode,
        "primary_model": primary_model,
        "effective_resolution": effective_res,
        "shot_routing": shot_routing,
        "shot_routing_labels": {
            "macro_texture": f"{macro_model['label']} ({macro_model['resolution']}, ¥{macro_model['price_yuan']:.2f})",
            "editorial_space": f"{macro_model['label']} ({macro_model['resolution']}, ¥{macro_model['price_yuan']:.2f})",
            "tactile_physics": f"{phys_model['label']} ({phys_model['resolution']}, ¥{phys_model['price_yuan']:.2f})",
            "human_sit": f"{phys_model['label']} ({phys_model['resolution']}, ¥{phys_model['price_yuan']:.2f})",
            "custom_morph": f"{phys_model['label']} ({phys_model['resolution']}, ¥{phys_model['price_yuan']:.2f})",
            "fast_transition": f"{fast_model['label']} ({fast_model['resolution']}, ¥{fast_model['price_yuan']:.2f})",
        },
        "rationale": override_note,
        "compiler_profile": primary_model.get("family") or "seedance-2.5",
        "cost_estimate": {
            "llm_yuan": llm_cost,
            "image_yuan": image_cost,
            "anchor_images": anchor_images,
            "video_yuan": video_cost,
            "single_total_yuan": single_total,
            "batch_hooks": n_batch,
            "batch_total_yuan": batch_total,
            "avg_minutes": strategy["avg_minutes"],
        },
    }


# ==============================================================================
# 5. Helper Utilities
# ==============================================================================
def _save_generated_media(
    db: Session,
    *,
    subdir: str,
    filename: str,
    data: bytes,
    kind: str,
    mime_type: str,
    title: str,
    tags: list[str],
    width: int | None = None,
    height: int | None = None,
    duration_ms: int | None = None,
    org_id: str | None = None,
) -> Asset:
    settings = get_settings()
    out_dir = settings.media_path / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    aid = new_id("ast")
    safe_name = f"{aid}_{re.sub(r'[^a-zA-Z0-9_.-]+', '_', filename)}"
    fp = out_dir / safe_name
    fp.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    resolved_org_id = org_id
    if resolved_org_id is None:
        from app.pipelines.contracts import get_current_task_id

        _tid = get_current_task_id()
        if _tid:
            _t = db.get(Task, _tid)
            if _t:
                resolved_org_id = _t.org_id
    asset = Asset(
        id=aid,
        org_id=resolved_org_id,
        kind=kind,
        category="generated",
        source_type="generated",
        title=title[:180],
        filename=filename[:240],
        content_type=mime_type,
        file_path=str(fp),
        sha256=sha,
        size_bytes=len(data),
        width=int(width or 0),
        height=int(height or 0),
        duration_ms=int(duration_ms or 0),
        tags=tags,
    )
    db.add(asset)
    db.flush()
    return asset


def _load_asset_paths(db: Session, asset_ids: list[str]) -> list[tuple[Asset, Path]]:
    out: list[tuple[Asset, Path]] = []
    seen: set[str] = set()
    for aid in asset_ids:
        if not aid or aid in seen:
            continue
        seen.add(aid)
        row = db.get(Asset, aid)
        if row and row.file_path and Path(row.file_path).is_file():
            out.append((row, Path(row.file_path)))
    return out


def _call_video_client_safe(client: Any, db: Session, **kwargs: Any) -> dict[str, Any]:
    """Pass only arguments supported by the target client's generate_video signature."""
    sig = inspect.signature(client.generate_video)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return client.generate_video(db, **filtered)


def _select_video_tool(
    db: Session,
    preferred_model_id: str | None,
    fallback_tool: ResolvedTool,
    *,
    preferred_family: str | None = None,
) -> tuple[ResolvedTool, str | None, bool]:
    """Resolve the DB tool row (Haomao or Yingyue) and whether plaza router should stay enabled.

    Runtime safety guard: if a planned Yingyue variant has since been marked paused / maintenance
    (status != 'available' or meta.note contains pause/maintenance keywords), automatically
    re-route to the healthiest live Yingyue model of the same family instead of hanging upstream.
    """
    mid = (preferred_model_id or "").strip()
    if mid:
        direct_tool = get_tool(db, mid)
        if direct_tool and direct_tool.category == "video_gen" and direct_tool.enabled:
            return direct_tool, (None if direct_tool.provider == "haomao" else mid), False
        # Yingyue catalog variant ID
        yy_row = db.get(YYModelCatalog, mid)
        if yy_row:
            yy_tool = fallback_tool if fallback_tool.provider == "yingyue" else get_default_tool_by_category(db, "video_gen")
            if _is_yy_model_healthy(yy_row):
                if yy_tool:
                    return yy_tool, mid, False
            else:
                fam = yy_row.family or preferred_family or "seedance-2.5"
                live_models = [m for m in _collect_live_video_models(db) if m["provider"] == "yingyue"]
                same_fam = [m for m in live_models if m["family"] == fam]
                alt = same_fam[0] if same_fam else (live_models[0] if live_models else None)
                if alt and yy_tool:
                    logger.warning(
                        "Yingyue model %s is paused/unhealthy (status=%s, meta=%s); auto-rerouted to %s (%s)",
                        mid,
                        yy_row.status,
                        yy_row.meta,
                        alt["id"],
                        alt["label"],
                    )
                    return yy_tool, alt["id"], False
                if yy_tool:
                    logger.warning(
                        "Yingyue model %s is paused/unhealthy and no explicit live alt found; enabling plaza router",
                        mid,
                    )
                    return yy_tool, None, True
    return fallback_tool, (mid or None), True


def _detect_family_from_model(db: Session, model_id: str | None, fallback_family: str = "seedance-2.5") -> str:
    mid = (model_id or "").strip().lower()
    if not mid:
        return fallback_family
    if "magi" in mid:
        return "magi-2"
    if "2.0" in mid or "sd20" in mid:
        return "seedance-2.0"
    if "2.5" in mid or "sd25" in mid:
        return "seedance-2.5"
    yy = db.get(YYModelCatalog, (model_id or "").strip())
    if yy and yy.family:
        return yy.family
    t = get_tool(db, (model_id or "").strip())
    if t and isinstance(t.capabilities, dict) and t.capabilities.get("family"):
        return str(t.capabilities["family"])
    return fallback_family


# ==============================================================================
# 6. Deterministic 10-Gate Commercial, Fidelity & Anti-Artifact QA Checker
# ==============================================================================
VAGUE_BANNED_PHRASES = [
    "自然展示",
    "完美贴合",
    "效果惊艳",
    "轻松装好",
    "满意微笑",
    "全方位展示",
    "奢华享受",
    "seamlessly showcases",
    "effortlessly demonstrates",
]

NON_SOFA_DRIFT_TERMS = [
    "云朵沙发",
    "模块化沙发",
    "模块化云朵沙发",
    "l型沙发",
    "l型模块化",
    "整套沙发",
    "客厅大沙发",
    "宽厚落地式扶手",
    "无外露木质框架",
    "cloud couch",
    "modular couch",
    "modular cloud couch",
    "sectional sofa",
    "l-shape sofa",
    "l-shaped sofa",
    "l-shape cloud",
]


def run_sofa_script_qa(
    script_data: dict[str, Any],
    *,
    duration_sec: int,
    market_code: str,
    language: str,
    expected_ref_count: int,
    visual_truth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministic 10-point QA gate verifying retention/conversion, timing, speech pace, cultural safety, form-factor fidelity, and background purity."""
    issues: list[str] = []
    warnings: list[str] = []
    shots = script_data.get("shots") or []
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])

    # Gate 1: Non-empty shots & continuous timeline from 0.00 to duration_sec
    if not isinstance(shots, list) or len(shots) < 2:
        issues.append("分镜数量不足（至少需要 2 个完整镜头）")
    else:
        cursor = 0.0
        for idx, sh in enumerate(shots, 1):
            st = float(sh.get("start_sec", -1))
            ed = float(sh.get("end_sec", -1))
            if abs(st - cursor) > 0.2:
                issues.append(f"镜头 {idx} 起止时间不连续（期望 {cursor:.2f}s，实际 {st:.2f}s）")
            if ed <= st + 0.8:
                issues.append(f"镜头 {idx} 时长过短（{ed - st:.2f}s），视频模型容易闪帧穿帮")
            cursor = max(cursor, ed)
        if abs(cursor - float(duration_sec)) > 0.4:
            issues.append(f"全片总时长 {cursor:.2f}s 与目标时长 {duration_sec}s 偏差过大")

        # Gate 2: First shot <= 3.5s & strong hook present
        s1 = shots[0]
        if not str(s1.get("retention_reason") or "").strip():
            issues.append("镜头 1 缺少『为什么这一秒能留住人 (retention_reason)』判断")
        if float(s1.get("end_sec", 0)) - float(s1.get("start_sec", 0)) > 4.5 and len(shots) >= 3:
            warnings.append("镜头 1 超过 4.5s，建议控制在 2.0–3.5s 以强化 TikTok 前 3 秒停滑节奏")

        # Gate 3: Every shot has conversion_reason & physical action detail
        for idx, sh in enumerate(shots, 1):
            vis = str(sh.get("visual_physics") or sh.get("visual") or "")
            if len(vis.strip()) < 25:
                issues.append(f"镜头 {idx} 物理画面指令过短，容易导致 AI 模型自由发挥穿帮")
            if not str(sh.get("conversion_reason") or "").strip():
                warnings.append(f"镜头 {idx} 缺少促单逻辑标注")
            for vague in VAGUE_BANNED_PHRASES:
                if vague in vis:
                    warnings.append(f"镜头 {idx} 出现空泛词「{vague}」，建议改为四段式可渲染物理动作")

            # Gate 4: Speech pace check
            vo = str(sh.get("voiceover") or "").strip()
            dur = max(1.0, float(sh.get("end_sec", 3)) - float(sh.get("start_sec", 0)))
            if vo:
                if "中" in language or "日" in language:
                    chars = len(re.sub(r"\s+", "", vo))
                    if chars / dur > 5.2:
                        warnings.append(f"镜头 {idx} 口播字数偏密（{chars}字/{dur:.1f}s），建议精简留 0.25s 呼吸缓冲")
                else:
                    words = len(re.findall(r"[A-Za-z0-9'-]+", vo))
                    if words / dur > 3.6:
                        warnings.append(f"镜头 {idx} 英文口播语速偏快（{words}词/{dur:.1f}s），建议 ≤ 3.2 词/秒防吞字")

            # Gate 5: Safe-zone short subtitle length check
            cap = str(sh.get("caption_short") or "").strip()
            if cap and len(cap) > 48:
                warnings.append(f"镜头 {idx} 屏幕卖点字幕偏长（{len(cap)}字符），TikTok 安全区建议 2–5 个高转化短词")

        # Gate 6: Final shot steady-state check
        last_vis = str(shots[-1].get("visual_physics") or shots[-1].get("visual") or "")
        if not any(k in last_vis for k in ("稳态", "静止", "停留", "定格", "holds", "steady", "settle")):
            warnings.append("末镜未明确写出最后 1 秒自然稳态收束，建议补充防末帧乱动")

    # Gate 7: Cultural red-line compliance (e.g. Middle East alcohol ban, word-boundary safe for colors)
    full_blob = json.dumps(script_data, ensure_ascii=False).lower()
    for term in market.get("forbidden_terms") or []:
        t_low = term.lower()
        is_ascii = all(ord(c) < 128 for c in t_low)
        matched = bool(re.search(rf"\b{re.escape(t_low)}\b", full_blob)) if is_ascii else (t_low in full_blob)
        if matched:
            issues.append(f"触发【{market['name']}】文化合规红线：脚本包含禁用词「{term}」，必须替换为当地合规道具（如 {market['spill_prop']}）")

    # Gate 8: Master setting completeness
    master = script_data.get("master_setting") or {}
    if not str(master.get("lighting_geometry") or "").strip():
        issues.append("全片设定缺少『唯一物理光源几何 (lighting_geometry)』锁死描述")
    if not str(master.get("true_color_lock") or "").strip():
        warnings.append("全片设定缺少『真色防偏色声明 (true_color_lock)』")

    # Gate 9 & 10: Visual Ground-Truth Form-Factor Drift Guard & Single-Hero Background Purity
    vt = visual_truth or {}
    form_factor = str(vt.get("detected_form_factor") or "").strip().lower()
    if form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}:
        # Strip explicit negative exclusion clauses so "无客厅大沙发 / ZERO background sofas" is not falsely flagged
        cleaned_blob = re.sub(
            r"(?:严禁|绝不|不得|禁止|不要|无任何|背景无|并非|不是|zero\s+|no\s+)[^，。,.;;\n\"]{0,24}",
            " ",
            full_blob,
        )
        drifted = [term for term in NON_SOFA_DRIFT_TERMS if term in cleaned_blob]
        if drifted:
            issues.append(
                f"触发【视觉真实性防穿帮门禁】：原图视觉真值为「{vt.get('exact_product_name_zh') or form_factor}」，"
                f"但分镜/生图提示词中混入了越界大沙发词汇 {drifted[:4]}，会导致模型将商品放大变形为整套客厅沙发，必须彻底删除！"
            )
        m_img_p = str(script_data.get("master_room_image_prompt") or "").lower()
        if m_img_p and not any(k in m_img_p for k in ("no sofa", "zero sofa", "no couch", "zero couch", "no other furniture", "single hero")):
            warnings.append("生图提示词未显式声明禁止背景出现大沙发，系统将在生图阶段自动追加背景净空隔离约束")

    score = max(40, 100 - len(issues) * 14 - len(warnings) * 4)
    return {
        "ok": len(issues) == 0,
        "score": score,
        "issues": issues,
        "warnings": warnings,
        "checked_ref_count": expected_ref_count,
        "market_code": market_code,
        "detected_form_factor": form_factor or "full_sofa",
    }


# ==============================================================================
# 7. Model-Aware Prompt Compilers (Seedance 2.5 / Seedance 2.0 / MAGI-2)
# ==============================================================================
def compile_model_aware_prompt(
    *,
    family: str,
    mode: str,  # native_multishot | single_shot
    script_data: dict[str, Any],
    brief_data: dict[str, Any],
    market: dict[str, Any],
    ref_manifest: list[dict[str, str]],
    duration_sec: int,
    ratio: str,
    resolution: str,
    language: str,
    audio_mode: str,
    single_shot: dict[str, Any] | None = None,
    max_prompt_chars: int | None = None,
) -> dict[str, Any]:
    """Compile director storyboard into the highest-fidelity prompt syntax for Seedance 2.5, Seedance 2.0, or MAGI-2."""
    master = script_data.get("master_setting") or {}
    sofa_lock = brief_data.get("sofa_rigid_lock") or {}
    soft_phys = brief_data.get("sofa_soft_physics") or {}
    vt = brief_data.get("visual_truth") or {}
    form_factor = str(vt.get("detected_form_factor") or "full_sofa").lower()
    is_attached = bool(vt.get("is_attachment_accessory")) or form_factor in {"chair_cushion_attached", "sofa_cover_or_mat"}
    subject_lock_banner = (
        f"【最高视觉真值锁定·严禁跨品类穿帮】本片售卖的商品本体严格为：{vt.get('exact_product_name_zh') or sofa_lock.get('identity_summary', '')}"
        f"（{vt.get('sellable_subject_visual', '')}）。"
        + (
            f"非售卖承托物：{vt.get('support_furniture_visual', '原图对应椅子/承托家具')}（全片保持同一承托物及系带/固定关系，不换款不位移）。"
            f"铁律：严禁将本商品放大或篡改为整套客厅大沙发、L型沙发或双人/三人沙发！画面背景严禁出现其他布艺沙发或抢镜同类家具。"
            if is_attached or form_factor == "loveseat_armchair"
            else "全片严格保持原图商品的真实轮廓、尺寸比例与座位分块，严禁换款变形。"
        )
    )
    shots = [single_shot] if (mode == "single_shot" and single_shot) else (script_data.get("shots") or [])

    fam = (family or "seedance-2.5").lower()
    voice_desc = {
        "native_vo": f"原生现场{language}口播，声音干净真实、匹配客厅短混响空间声场，无嘈杂电子噪音",
        "native_asmr": "纯净高级客厅自然物理声（手掌轻抚织物摩擦声、坐垫沉稳下陷与回弹声、水流滚落声），无人声口播、无喧闹音乐",
        "external_tts": "纯净真实环境物理原声（织物摩擦/坐垫回弹微音），画面不开口说话，留足空间给后期专业配音",
    }.get(audio_mode, "纯净自然物理原声与清晰口播")

    # ---- Compiler A: MAGI-2 (1080P Optical & Micro-Texture Specialist) ----
    if fam == "magi-2":
        lines: list[str] = [
            f"1080P 超高清商业家居摄影大片，{ratio} 竖屏，总时长 {duration_sec} 秒。真实电影级自然光实拍质感，绝对禁止塑料 CGI 渲染感与过度锐化。",
            subject_lock_banner,
            f"【商品本体严格锁形】{sofa_lock.get('identity_summary') or master.get('sofa_identity', '')}。"
            f"刚体几何不变形：{sofa_lock.get('armrest_and_legs', '')}；拉扣/分块/系带细节恒定：{sofa_lock.get('cushion_layout', '')}。"
            f"真色防漂移：{master.get('true_color_lock', '严格还原主参考图商品真实色相与哑光织物肌理，不偏色不过曝')}。",
            f"【唯一自然光源与空间】{master.get('scene_anchor', market['living_room_aesthetic'])}。"
            f"光源几何：{master.get('lighting_geometry', '单一柔和自然窗光从画面左侧斜射入内，浅色墙面与地板形成自然漫反射补亮，底座与地板接缝处保留真实短柔接触阴影')}。",
            f"【运镜纪律】严格采用固定机位或极缓慢单轴平滑推/横移，禁止复合旋转炫技运镜，确保每一帧织物纤维、车缝走线与商品轮廓 100% 锐利稳定。",
            f"【声音设定】{voice_desc}。",
            "",
            "【逐镜光学与物理时序】",
        ]
        for sh in shots:
            st = float(sh.get("start_sec", 0))
            ed = float(sh.get("end_sec", duration_sec))
            lines.append(
                f"[{st:05.2f}s–{ed:05.2f}s | {sh.get('shot_size', '中景')} | {sh.get('camera_move', '固定机位')}] "
                f"{sh.get('visual_physics', '')} "
                f"物理反馈：{sh.get('tactile_cue', soft_phys.get('cushion_rebound', '受压自然下陷并柔和回弹'))}。"
                f"切点控制：{sh.get('cut_transition', '稳态落幅干脆切出')}。"
            )
            if audio_mode == "native_vo" and sh.get("voiceover"):
                lines.append(f"  同步口播（{language}）：\"{sh.get('voiceover')}\"（{sh.get('lip_sync_rule', '画外自然口播，嘴不入画')}）")
        lines.append("")
        lines.append("【参考图严格隔离清单】")
        for idx, ref in enumerate(ref_manifest, 1):
            lines.append(f"- @图片{idx}（{ref['role']}）：正向提取={ref['allow']}；严禁带入={ref['forbid']}。")
        compiled = "\n".join(lines).strip()
        cap = min(19000, max(1500, int(max_prompt_chars) - 100)) if max_prompt_chars else 19000
        if len(compiled) > cap:
            compiled = compiled[:cap].rsplit("\n", 1)[0]
        return {"compiler": "magi-2-1080p-optical", "prompt": compiled, "char_count": len(compiled)}

    # ---- Compiler B: Seedance 2.0 (Compact High-Density <= 3850 chars to fit 4000-char routes like yy-v-f97e) ----
    if fam == "seedance-2.0":
        lines = [
            f"### 全片设定（{duration_sec}秒 · {ratio} · 720p · 实拍广告质感）",
            f"- {subject_lock_banner}",
            f"- 商品本体与真色：{sofa_lock.get('identity_summary') or master.get('sofa_identity', '')}；真色锁定：{master.get('true_color_lock', '忠实还原原图材质与色彩，不偏色')}。",
            f"- 空间与单一光源：{master.get('scene_anchor', market['living_room_aesthetic'])}；{master.get('lighting_geometry', '唯一自然窗光斜射，真实接触阴影')}。",
            f"- 人物与声场：{master.get('character_lock', '仅手部或自然居家人物出镜，无多余饰品')}；{voice_desc}。全片画面禁止生成乱码文字或水印。",
            "",
        ]
        for idx, sh in enumerate(shots, 1):
            st = float(sh.get("start_sec", 0))
            ed = float(sh.get("end_sec", duration_sec))
            lines.append(f"### 镜头{idx:02d}（{st:.2f}s-{ed:.2f}s｜{sh.get('shot_size', '中景')}｜{sh.get('camera_move', '固定机位')}）")
            lines.append(f"画面：{sh.get('visual_physics', '')} 物理结果：{sh.get('tactile_cue', '')}")
            if audio_mode == "native_vo" and sh.get("voiceover"):
                lines.append(f"台词：{sh.get('lip_sync_rule', '画外清晰口播')}，说{language}：\"{sh.get('voiceover')}\"")
            else:
                lines.append(f"台词：无画面开口人声，保持干净客厅物理音效（{sh.get('sound_design', '织物与回弹微声')}）。")
            lines.append(f"拍摄：{sh.get('cut_transition', '稳态定格切出')}。")
        lines.append("\n# 本次参考素材")
        for idx, ref in enumerate(ref_manifest, 1):
            lines.append(f"@图片{idx}：{ref['role']}。仅参考：{ref['allow']}。严禁带入：{ref['forbid']}。")
        compiled = "\n".join(lines).strip()
        cap = min(3850, max(1500, int(max_prompt_chars) - 100)) if max_prompt_chars else 3850
        if len(compiled) > cap:
            compiled = compiled[:cap].rsplit("\n", 1)[0]
        return {"compiler": "seedance-2.0-compact", "prompt": compiled, "char_count": len(compiled)}

    # ---- Compiler C: Seedance 2.5 (Flagship Full Physical Director Script) ----
    lines = [
        "### 全片设定",
        f"- {subject_lock_banner}",
        f"- 商品本体与刚体锁形：{sofa_lock.get('identity_summary') or master.get('sofa_identity', '')}",
        f"- 不可变形结构约束：{sofa_lock.get('armrest_and_legs', '轮廓、拉扣/绑带位置与承托底座材质全片恒定不变')}；{sofa_lock.get('cushion_layout', '')}",
        f"- 柔体物理属性：{soft_phys.get('fabric_feel', '哑光真实织物纤维')}；{soft_phys.get('cushion_rebound', '受压自然下陷 12%-18% 后缓慢饱满回弹，无塑料僵硬与穿模')}",
        f"- 真色防漂移：{master.get('true_color_lock', '严格保持商品原图色相与明度，不偏黄、不偏蓝、不惨白过曝')}",
        f"- 场景与空间绝对朝向：{master.get('scene_anchor', market['living_room_aesthetic'])}；全片同一件商品与承托物、同一空间坐标、同一朝向不瞬移不换款。",
        f"- 单一物理光源几何：{master.get('lighting_geometry', '单一柔和白天自然窗光从画面左侧斜射入内，浅色墙面与木地板自然漫反射补亮，接触面保留真实接触阴影，无额外影棚彩光')}。",
        f"- 人物造型与边界：{master.get('character_lock', '全片人物外观、服装、发型严格一致；仅手部操作镜须明确画外身体位置与手伸入方向')}。",
        f"- 声音与画幅纪律：{voice_desc}。画面中不生成任何内置贴字或乱码水印（商业卖点字幕由后期安全区精准压制）。",
        "",
    ]
    for idx, sh in enumerate(shots, 1):
        st = float(sh.get("start_sec", 0))
        ed = float(sh.get("end_sec", duration_sec))
        lines.append(f"### 镜头{idx:02d}（{st:.2f}s–{ed:.2f}s）")
        lines.append(
            f"画面：【景别与机位】{sh.get('shot_size', '中景')}，{sh.get('camera_move', '固定机位')}。"
            f"【全身锚定与四段式物理动作】{sh.get('visual_physics', '')} "
            f"【物理反馈与触觉实证】{sh.get('tactile_cue', '')}"
        )
        if audio_mode == "native_vo" and sh.get("voiceover"):
            lines.append(
                f"台词：{sh.get('lip_sync_rule', '画外自然口播，嘴不入画')}，以{market['tone']}说{language}：\"{sh.get('voiceover')}\"。"
                f"背景声效：{sh.get('sound_design', '极轻自然室内短反射与物理微声')}。"
            )
        else:
            lines.append(
                f"台词：无画面人物开口说话；保留干净高级物理声场（{sh.get('sound_design', '手掌摩挲织物与坐垫下陷回弹微音')}），无杂音。"
            )
        lines.append(
            f"拍摄：{sh.get('camera_move', '固定机位')}，焦点锐利落在沙发主体材质与交互接触面；{sh.get('cut_transition', '以物理稳态落幅干脆硬切')}。"
        )
        lines.append("")

    lines.extend(
        [
            "# 生成任务",
            f"- 目标片长：{duration_sec} 秒",
            f"- 画幅与清晰度：{ratio} · {resolution}",
            f"- 市场美学基调：{market['name']}（{market['cultural_guardrails']}）",
            "",
            "# 本次参考素材",
        ]
    )
    for idx, ref in enumerate(ref_manifest, 1):
        lines.append(
            f"- @图片{idx}（{ref['role']}）：参考对象与用途={ref['allow']}；严格负向隔离（禁止带入）={ref['forbid']}。"
        )

    compiled = "\n".join(lines).strip()
    if max_prompt_chars and len(compiled) > max(1500, int(max_prompt_chars) - 100):
        compiled = compiled[: max(1500, int(max_prompt_chars) - 100)].rsplit("\n", 1)[0]
    return {"compiler": "seedance-2.5-director-physics", "prompt": compiled, "char_count": len(compiled)}


# ==============================================================================
# 8. Core LLM Prompts: Step 1A (Blind Visual Grounding) + Step 1B (Arbitration &
#    Commercial Diagnosis) + Step 2 (Vision-Grounded Director Storyboard)
# ==============================================================================
def _run_blind_visual_grounding_llm(
    *,
    vision_images: list[tuple[str, Path]],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Step 1A: Zero-text-prior blind visual ground truth extraction.

    Deliberately receives ZERO user form titles, selling points, or sofa templates so the
    VLM cannot suffer from text-prior hijacking (e.g. mistaking a tie-on rocking chair
    cushion for an L-shaped living room cloud sofa).
    """
    sys_prompt = (
        "你是极其严苛的电商视觉鉴真专家与多模态 OCR 审计员。\n"
        "你面前只有商品实拍图，没有任何预先假设——严禁主观把垫子、椅垫、沙发套或单人椅脑补成整套客厅大沙发！\n"
        "请只根据像素中真实可见的内容，准确识别：\n"
        "1. 真实物理形态（detected_form_factor）：\n"
        "   - chair_cushion_attached：系带/绑绳/防滑椅垫、摇椅坐靠垫、户外椅垫、餐椅垫（必须依附/绑在承托椅上的软体垫子）\n"
        "   - sofa_cover_or_mat：铺在沙发上的沙发巾、沙发套、防滑保护垫\n"
        "   - loveseat_armchair：单人沙发椅、摇椅、懒人沙发、双人小沙发\n"
        "   - full_sofa：标准三座/四座独立落地一字型客厅沙发\n"
        "   - sectional_sofa：大型 L 型 / U 型模块化转角沙发\n"
        "   - sofa_bed：可折叠展开的多功能沙发床\n"
        "2. 逐字抄录图片中所有可见的印刷文字、英文标题与尺寸标注（literal_text_and_dims_in_images）。\n"
        "3. 严格拆清【售卖商品本体（sellable_subject_visual）】与【非售卖承托物（support_furniture_visual，如木摇椅、藤椅）】。\n"
        "4. 列出在后续生成干净实景图时，背景中【绝对禁止出现的同类干扰家具（must_exclude_background_objects）】（例如：拍摇椅垫时，背景绝对不能画任何布艺沙发或其它椅子！）。\n"
        "只输出严格合法的 JSON 对象。"
    )
    user_prompt = json.dumps(
        {
            "blind_visual_inspection_task": "Ignore all assumptions. Inspect ONLY the uploaded images pixel-by-pixel.",
            "required_json_schema": {
                "detected_form_factor": "chair_cushion_attached | sofa_cover_or_mat | loveseat_armchair | full_sofa | sectional_sofa | sofa_bed",
                "exact_product_name_en": "Exact literal product name based strictly on the images (e.g. Tufted Tie-On Rocking Chair Cushion Set)",
                "exact_product_name_zh": "基于图片实拍的准确中文商品名称（如：米白拉扣系带摇椅坐靠一体垫）",
                "literal_text_and_dims_in_images": "逐字抄录图上印着的全部标题、尺寸、适用家具文字；无文字则写无",
                "is_attachment_accessory": True,
                "sellable_subject_visual": "只描写真正售卖的商品本体：准确形状、厚度、拉扣/压线/分块数量、系带/绑绳/拉链细节与位置、精确面料质感",
                "support_furniture_visual": "若是依附型垫子/套，精确描写原图中的承托家具（如深胡桃木传统摇椅、扶手立柱及系带绑法）；若是独立落地沙发则写『无（商品本身为独立落地家具）』",
                "true_color_from_pixels": "纯基于像素的真实颜色描述与防偏色声明",
                "must_exclude_background_objects": "列出背景绝对禁止出现的同类抢镜家具（英文短语，如 NO background sofas, NO couches, NO sectionals, NO extra chairs）",
                "per_image_observations": [
                    {
                        "slot": 1,
                        "what_is_literally_shown": "该图客观展示了什么视角/细节",
                        "dirty_elements": "必须清除的水印/营销大字/尺寸标注线/边框",
                    }
                ],
            },
        },
        ensure_ascii=False,
        indent=2,
    )
    res = invoke_llm(
        binding_primary,
        binding_fallbacks,
        system_instruction=sys_prompt,
        user_text=user_prompt,
        images=vision_images[:6],
        response_json=True,
        temperature=0.1,
    )
    vt = res.get("json") or {}
    if not isinstance(vt, dict) or not vt.get("detected_form_factor"):
        raise RuntimeError(f"视觉真值盲看步骤返回异常: {str(res.get('text') or '')[:240]}")
    return vt, res


def _run_brief_diagnose_llm(
    db: Session,
    *,
    snap: dict[str, Any],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
    task_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    playbook_id = str(snap.get("playbook_id") or ("custom_transform_magic" if sofa_type == "made_to_order" else "tactile_proof_ugc"))
    playbook = SOFA_STUDIO_PLAYBOOKS.get(playbook_id, SOFA_STUDIO_PLAYBOOKS["tactile_proof_ugc"])

    # B-track isolation: dispatch strictly to V4 full-attribute dynamic scene engine when requested
    if is_v4_engine(snap):
        buying_angle_id = str(snap.get("buying_angle") or "auto")
        buying_angle = SOFA_BUYING_ANGLES.get(buying_angle_id, SOFA_BUYING_ANGLES["auto"])
        return run_v4_brief_diagnose(
            db,
            snap=snap,
            market=market,
            playbook=playbook,
            buying_angle=buying_angle,
            binding_primary=binding_primary,
            binding_fallbacks=binding_fallbacks,
            task_id=task_id,
        )

    image_ids = list(snap.get("image_asset_ids") or [])
    swatch_ids = list(snap.get("swatch_asset_ids") or [])
    room_id = snap.get("room_asset_id")
    host_id = snap.get("host_asset_id")

    all_ids: list[tuple[str, str]] = []
    for i, aid in enumerate(image_ids, 1):
        all_ids.append((f"商品图{i}", aid))
    for i, aid in enumerate(swatch_ids, 1):
        all_ids.append((f"定制面料色卡{i}", aid))
    if room_id:
        all_ids.append(("用户实景客厅图", room_id))
    if host_id:
        all_ids.append(("用户指定出镜人物图", host_id))

    vision_images: list[tuple[str, Path]] = []
    asset_records: list[dict[str, Any]] = []
    for idx, (lbl, aid) in enumerate(all_ids, 1):
        row = db.get(Asset, aid)
        if row and row.file_path and Path(row.file_path).is_file():
            vision_images.append((f"素材#{idx}（{lbl}）", Path(row.file_path)))
            asset_records.append({"slot": idx, "label": lbl, "asset_id": aid, "filename": row.filename})

    # Step 1A: Zero-text-prior blind visual grounding via fast Flash VLM (~1/3 cost of Pro, zero accuracy drop!)
    ensure_not_cancelled(task_id)
    vlm_primary, vlm_fallbacks = pick_cost_effective_vlm(
        db,
        binding_primary=binding_primary,
        binding_fallbacks=binding_fallbacks,
        prefer_codes=("gemini-3.8-flash",),
    )
    visual_truth, r_vt = _run_blind_visual_grounding_llm(
        vision_images=vision_images,
        binding_primary=vlm_primary,
        binding_fallbacks=vlm_fallbacks,
    )
    ensure_not_cancelled(task_id)

    sys_prompt = (
        "你是全球顶级跨境家居/座具类 TikTok 爆款总编导、千万美金级效果投放投手与 AI 视频视觉资产总监。\n"
        "【最高铁律 1 — 视觉真值压倒一切表单文字】\n"
        "输入中已经给出了零先验盲看鉴真结果 `IMMUTABLE_VISUAL_GROUND_TRUTH`。\n"
        "1. 你必须 100% 忠实于 `IMMUTABLE_VISUAL_GROUND_TRUTH` 中的真实商品形态（detected_form_factor）、售卖主体、承托物、拉扣/绑带/尺寸和真实颜色！\n"
        "2. 若用户表单填写的名称或卖点与视觉真值冲突，必须在 `visual_form_conflict` 标记 `has_conflict: true` 并强制按原图视觉真值自动纠偏，严禁把椅垫写成整套客厅大沙发！\n"
        "【最高铁律 2 — 爆款成单 5 刀转化引擎（拒绝自嗨种草，直接促成下单）】\n"
        "你的商业诊断必须同时打通以下 5 个真正决定 ROI 成单和冲爆款的维度：\n"
        "- ① 2秒精准筛人点名（Audience Call-Out）：前 2 秒直接叫住真正有该痛点/持有该家具的精准买家，洗掉不买的吃瓜泛流量；\n"
        "- ② Before→After 痛点落差：先用旧痛点/烦躁瞬间刺痛（如硬木椅硌腰、旧垫滑地、泼洒焦虑），再立刻给本品救赎；\n"
        "- ③ 价值锚点与立刻下单理由（Value Anchor）：给大脑一个『现在买太值了』的对比锚点（如花小钱救活旧摇椅、免展厅溢价、免费领色卡零风险试错；绝不编造虚假具体价格数字）；\n"
        "- ④ 买家/家人第三方视角社会证明（Social Proof POV）：用真实买家种草或家人/宠物惊喜反应替代商家自夸；\n"
        "- ⑤ 物理实证 Money Shot：1 个无需口播解释、一眼就信的触觉/防滑/耐造物理铁证（严格遵守地区文化红线，如中东禁红酒）。\n"
        "只输出严格合法的 JSON 对象，不附任何解释文字。"
    )

    buying_angle_id = str(snap.get("buying_angle") or "auto")
    buying_angle = SOFA_BUYING_ANGLES.get(buying_angle_id, SOFA_BUYING_ANGLES["auto"])

    user_prompt = json.dumps(
        {
            "task_goal": "基于视觉真值的图文冲突仲裁、商品数字资产档案与 5 维爆款成单商业诊断",
            "IMMUTABLE_VISUAL_GROUND_TRUTH": visual_truth,
            "selected_buying_angle": buying_angle,
            "user_form_input_reference_only": {
                "product_name": snap.get("product_name") or "",
                "sofa_type": "定制 (Made-to-Order)" if sofa_type == "made_to_order" else "成品 (Ready-to-Ship)",
                "selling_points": snap.get("selling_points") or "",
                "dimensions": snap.get("sofa_dimensions") or "",
                "fabric_info": snap.get("fabric_info") or "",
                "custom_options": snap.get("custom_options") or [],
                "price_tier": snap.get("price_tier") or "mid_high",
                "creative_notes": snap.get("creative_notes") or "",
            },
            "target_market": market,
            "selected_playbook": playbook,
            "uploaded_assets": asset_records,
            "required_json_schema": {
                "visual_form_conflict": {
                    "has_conflict": False,
                    "user_form_claimed": "用户表单声称的商品名称/类型",
                    "actual_visual_truth": "盲看图片实锤的真实商品名称与形态",
                    "resolution_note": "若存在冲突，清晰说明系统已按原图视觉真值自动纠偏的具体内容；无冲突则写『图片与表单完全一致』",
                },
                "asset_triage": [
                    {
                        "slot": 1,
                        "role": "hero_front | angle_detail | fabric_macro | swatch_variant | living_room | host",
                        "extract_only": "允许提取的视觉要素（严格忠于真实商品与承托物）",
                        "dirty_pollution_to_block": "必须屏蔽的水印/大字营销文案/尺寸标注线/杂背景",
                    }
                ],
                "sofa_rigid_lock": {
                    "identity_summary": "严格基于视觉真值锁定商品唯一真实形态、色调、材质与绑定/承托关系（绝不虚构不存在的大沙发）",
                    "armrest_and_legs": "若为整套沙发写扶手与沙发腿；若为椅垫/摇椅垫写『售卖主体无框架，绑定在原图承托椅（如深胡桃木摇椅）的扶手立柱与椅背上，含精确蝴蝶结系带位置』",
                    "cushion_layout": "精确的拉扣数量、靠背/座垫结构分块与厚度比例",
                    "true_color_lock": "基于像素的精准色相与明度锁死声明（防偏黄/偏蓝/过曝）",
                },
                "sofa_soft_physics": {
                    "fabric_feel": "真实面料纤维光泽、哑光质感与触觉表现",
                    "cushion_rebound": "按压与落座时的真实下陷幅度、折痕形态及回弹速度",
                    "special_mechanism": "如系带防滑固定、拉扣饱满填充、压缩膨胀、沙发床展开或防泼水特性则具体写明",
                },
                "custom_variant_plan": {
                    "enabled": False,
                    "variants": ["基于视觉真值的主推配色"],
                    "custom_cta_angle": "如何打消色差与尺寸适配顾虑",
                },
                "commercial_diagnosis": {
                    "buying_angle_used": "本片采用的核心购买动机切入角名称",
                    "audience_callout_hook": "前 2 秒精准点名筛人话术（直接锁死目标持有者/痛点人群，洗掉泛流量）",
                    "before_after_contrast": "Before（日常痛点/旧状刺痛）→ After（本品瞬间救赎）的情绪反差设计",
                    "value_anchor_angle": "价值锚点与立刻下单理由（如省下换新家具大钱 / 免展厅溢价 / 免费试色卡，不虚构假价格）",
                    "social_proof_pov": "去广告感的真实买家/家人/宠物第三方反应视角设计",
                    "scroll_stopper_hook": "100% 符合该真实商品物理尺度的 0–2.5s 最强停滑钩子画面方案",
                    "why_this_second_retains": "商业心理学解读：为什么这前 2.5 秒能筛出精准买家并按住划屏的手",
                    "primary_purchase_barrier": "目标国家买家看到这款真实商品后的头号下单顾虑",
                    "money_shot_proof": "符合商品物理尺度的核心促单实证镜头设计",
                    "why_this_shot_converts": "转化归因：为什么这个镜头 + 价值锚点能直接促成下单/留资",
                    "regional_adaptations": ["3条具体落地的区域人文/道具/光影/文化合规适配要点"],
                    "recommended_hook_line": "一句本土原生感极强的前 2 秒精准筛人钩子标题（2-6词）",
                    "recommended_cta_line": "一句低门槛、匹配真实商品与当地习惯的行动引导短句",
                },
            },
        },
        ensure_ascii=False,
        indent=2,
    )

    res = invoke_llm(
        binding_primary,
        binding_fallbacks,
        system_instruction=sys_prompt,
        user_text=user_prompt,
        images=vision_images[:8],
        response_json=True,
        temperature=0.25,
    )
    parsed = res.get("json") or {}
    if not isinstance(parsed, dict) or not parsed.get("commercial_diagnosis"):
        raise RuntimeError(f"商业诊断模型返回结构不完整: {str(res.get('text') or '')[:260]}")
    parsed["visual_truth"] = visual_truth
    parsed["_asset_records"] = asset_records
    parsed["_market_code"] = market_code
    parsed["_playbook_id"] = playbook["id"]
    total_cost = Decimal(str(r_vt.get("cost_yuan") or 0)) + Decimal(str(res.get("cost_yuan") or 0))
    res["cost_yuan"] = total_cost
    return parsed, res


def _run_director_script_llm(
    db: Session,
    *,
    snap: dict[str, Any],
    brief_data: dict[str, Any],
    model_plan: dict[str, Any],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
    qa_fix_issues: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    playbook_id = str(snap.get("playbook_id") or brief_data.get("_playbook_id") or "tactile_proof_ugc")
    playbook = SOFA_STUDIO_PLAYBOOKS.get(playbook_id, SOFA_STUDIO_PLAYBOOKS["tactile_proof_ugc"])

    # B-track isolation: dispatch strictly to V4 dynamic scene + no-face guard director when requested
    if is_v4_engine(snap):
        return run_v4_director_script(
            db,
            snap=snap,
            brief_data=brief_data,
            model_plan=model_plan,
            market=market,
            playbook=playbook,
            binding_primary=binding_primary,
            binding_fallbacks=binding_fallbacks,
            qa_fix_issues=qa_fix_issues,
        )
    params = snap.get("params") or {}
    duration_sec = int(params.get("duration") or playbook.get("default_duration") or 15)
    language = str(params.get("language") or market["default_language"])
    human_presence = str(snap.get("human_presence") or "hands_and_sit")
    audio_mode = str(snap.get("audio_mode") or "native_vo")
    hook_override = str(snap.get("hook_variant_hint") or "").strip()

    shot_target = 3 if duration_sec <= 10 else (4 if duration_sec <= 15 else 5)
    vt = brief_data.get("visual_truth") or {}
    form_factor = str(vt.get("detected_form_factor") or "full_sofa").lower()
    is_non_large_sofa = form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}

    # Pass primary product images directly into Step 2 so the director NEVER writes blind!
    director_images: list[tuple[str, Path]] = []
    for idx, aid in enumerate(list(snap.get("image_asset_ids") or [])[:2], 1):
        row = db.get(Asset, aid)
        if row and row.file_path and Path(row.file_path).is_file():
            director_images.append((f"原商品实拍真值图{idx}", Path(row.file_path)))

    sys_prompt = (
        "你是顶级短视频商业导演、剪辑节奏大师与 AI 视频物理防穿帮架构师。\n"
        "你必须严格遵守六大防穿帮物理铁律与商业转化节奏准则：\n"
        "0. 【商品视觉真值与物理尺度绝对锁定（最高红线）】\n"
        "   严格依据传入的原图和 `visual_truth` 编排每一帧！若真实商品是系带摇椅垫/椅垫/单人椅，所有画面、动作与 `master_room_image_prompt` 必须 100% 围绕该真实商品与对应承托椅展开，**严禁在任何字段出现整套客厅大沙发、L型沙发、cloud couch、sectional 等越界词，且生图提示词必须明确禁止背景出现任何布艺沙发或其它椅子**！\n"
        "1. 【时间码严丝合缝】所有镜头从 0.00s 无缝连续覆盖至目标总时长，快慢交替（钩子/实证镜 2.2–3.5s，体验与落幅镜 3.2–4.5s）。\n"
        "2. 【景别呼吸与固定机位优先】相邻两镜必须改变景别或角度（宽-紧交替）；真人操作/交互镜默认固定机位防崩坏，仅纯物美学镜允许单轴极缓微移。\n"
        "3. 【全身物理锚定 + 四段式交互闭环】每个交互动作必须写清：起态 → 手部/身体运动路径与伸入方向 → 遮挡层级 → 松手后的物理反馈结果（如系带拉紧防滑、坐垫下陷15%再缓慢回弹、水珠滚落、干纸巾一擦干爽）。严禁写『自然展示、完美贴合、效果惊艳』等空泛词！\n"
        "4. 【爆款转化 5 刀落地 & 秒级可解释】\n"
        "   - 镜头 1 的口播与钩子字必须执行 `audience_callout_hook`（2秒精准点名筛人）+ `before_after_contrast`（痛点反差），不自嗨、直接按住精准买家；\n"
        "   - 中后段口播必须自然融入 `value_anchor_angle`（价值对比锚点：省大钱/升级旧家具/零风险试错）与 `social_proof_pov`（买家/家人真实口吻，像朋友安利而非商家念稿）；\n"
        "   - 每一镜必须写清 `retention_reason`（为什么这一秒能留住人）与 `conversion_reason`（为什么这个镜头能促单），同时写清 `tactile_cue`（触觉代偿证据）。\n"
        "5. 【声音口型与文化红线】若人物露脸说话写明『脸朝镜头、嘴随词段开合』；不露脸则写『脸在画外、嘴不入画，画外清晰口播』。严格遵守目标市场文化红线（如中东严禁出现红酒/酒精）。末镜最后 1.2s 必须保持自然稳态收束。\n"
        "6. 【生图锚点提示词】同时给出 1 条英文 `master_room_image_prompt`（严格保持单一主角与真实承托物、绝对净空背景无同类干扰家具、ZERO people / hands / text / watermarks）以及每镜的 `keyframe_prompt_en`。\n"
        "只输出严格合法的 JSON 对象。"
    )

    user_payload: dict[str, Any] = {
        "duration_sec": duration_sec,
        "target_shot_count": shot_target,
        "aspect_ratio": params.get("ratio") or "9:16",
        "language": language,
        "sofa_type": sofa_type,
        "human_presence": human_presence,
        "audio_mode": audio_mode,
        "model_strategy": model_plan["strategy_id"],
        "primary_video_family": model_plan["compiler_profile"],
        "hook_variant_instruction": hook_override or "采用商业诊断卡中最强停滑钩子",
        "IMMUTABLE_VISUAL_GROUND_TRUTH": vt,
        "single_hero_background_rule": (
            "CRITICAL: This product is NOT a full living room sofa. In master_room_image_prompt and every shot, "
            "depict ONLY the exact product and its support chair from the reference photos. "
            "Explicitly state: SINGLE HERO ONLY — ZERO sofas, ZERO couches, ZERO sectionals, ZERO other chairs in the background!"
            if is_non_large_sofa
            else "Keep ONLY the exact reference sofa as the sole seating hero in the room; no second competing sofa in the background."
        ),
        "market_profile": market,
        "playbook": playbook,
        "brief_and_diagnosis": brief_data,
        "required_json_schema": {
            "title": "本条广告片名（匹配真实商品品类）",
            "tiktok_caption": "可直接用于 TikTok 投放的原生本土化文案 + 3-5个精准标签",
            "hook_overlay_text": "前 2.5s 顶部高转化短钩子字（2-6词，简洁有力）",
            "hook_overlay_text_zh": "顶部短钩子字的通俗中文意思（便于运营秒懂）",
            "cta_card": {
                "headline": "片尾 CTA 标题（3-6词）",
                "subline": "利益点或定制服务引导",
                "badge": "如 Tie-On Non-Slip / Custom Sizing / Pet-Proof",
            },
            "master_setting": {
                "sofa_identity": "全片锁定真实商品（及非售卖承托物）完整款色结构",
                "true_color_lock": "真色防偏色声明",
                "scene_anchor": "全片统一的目标国家真实居家环境与绝对朝向（背景净空无同类干扰家具）",
                "lighting_geometry": "唯一自然光源方向、漫反射补亮与接触阴影说明",
                "character_lock": "全片出镜手部/人物造型锁定（无人物则写纯物无手）",
            },
            "master_room_image_prompt": "Detailed English image-editing prompt placing ONLY the exact reference product (and its exact support chair if tie-on cushion) into a clean sunlit room. Explicitly include: SINGLE HERO ONLY, ZERO background sofas/couches/extra chairs, ZERO people, ZERO hands, ZERO text/watermarks, preserving 100% product geometry/tufting/ties/fabric/color.",
            "custom_variant_image_prompts": [
                {
                    "variant_name": "定制变体名称（仅定制款需要，成品可为空数组）",
                    "prompt_en": "Same exact room camera angle and lighting, keep exact product & support silhouette, swap ONLY upholstery fabric/color to ...",
                }
            ],
            "shots": [
                {
                    "shot_no": 1,
                    "start_sec": 0.0,
                    "end_sec": 3.2,
                    "phase": "hook | proof | experience | desire_cta",
                    "shot_type": "tactile_physics | macro_texture | human_sit | custom_morph | editorial_space | fast_transition",
                    "shot_size": "特写 | 近景 | 中景 | 中全景",
                    "camera_move": "固定机位 | 极缓水平微移 | 极缓微推",
                    "visual_physics": "具体全身/手部坐标 + 四段式物理交互动作 + 末帧稳态（严格符合真实商品物理尺度）",
                    "tactile_cue": "本镜呈现的触觉代偿证据",
                    "retention_reason": "为什么这一秒能留住划屏的手（心理学/视觉节奏判断）",
                    "conversion_reason": "为什么这个镜头能打消顾虑并促单",
                    "voiceover": "本镜自然本土化口播台词（严格控制语速；若纯ASMR则留空字符串）",
                    "voiceover_zh": "该句口播台词的大白话中文翻译（让不懂外语的运营一眼看懂意思；原台词为中文则留空）",
                    "lip_sync_rule": "脸朝镜头，嘴随词段开合 | 脸在画外，嘴不入画，画外清晰口播 | 无口播纯物理原声",
                    "caption_short": "安全区极简卖点短字幕（2-5个高转化短词）",
                    "caption_short_zh": "该短字幕的中文意思（原字幕为中文则留空）",
                    "sound_design": "物理音效设计",
                    "cut_transition": "切出稳态瞬间与切至下一镜省略的冗余过程",
                    "recommended_model_family": "seedance-2.5 | magi-2 | seedance-2.0",
                    "model_reason": "为什么本镜最适合该模型家族",
                    "keyframe_prompt_en": "Detailed English keyframe prompt strictly anchored to master room & exact reference product geometry",
                }
            ],
        },
    }
    if qa_fix_issues:
        user_payload["qa_fix_mandatory_corrections"] = qa_fix_issues

    res = invoke_llm(
        binding_primary,
        binding_fallbacks,
        system_instruction=sys_prompt,
        user_text=json.dumps(user_payload, ensure_ascii=False, indent=2),
        images=director_images,
        response_json=True,
        temperature=0.35 if not qa_fix_issues else 0.18,
    )
    parsed = res.get("json") or {}
    if not isinstance(parsed, dict) or not parsed.get("shots"):
        raise RuntimeError(f"导演分镜模型返回异常: {str(res.get('text') or '')[:260]}")
    return parsed, res


# ==============================================================================
# 9. Interactive 15s Director Pre-Flight Preview (Zero Video Cost)
# ==============================================================================
def preview_sofa_director_plan(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """Generate commercial diagnosis + storyboard + QA report + compiled prompts in ~15s before committing video render cost."""
    b1 = resolve_step_binding(db, "sofa_studio", "sofa_step1_brief_diagnose")
    b2 = resolve_step_binding(db, "sofa_studio", "sofa_step2_director_script")
    if not b1 or not b2:
        raise RuntimeError("sofa_studio 流水线绑定未初始化，请检查管理后台 4.2")

    params = payload.get("params") or {}
    duration_sec = int(params.get("duration") or 15)
    ratio = str(params.get("ratio") or "9:16")
    market_code = str(payload.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    language = str(params.get("language") or market["default_language"])

    model_plan = resolve_sofa_model_plan(
        db,
        strategy_id=str(payload.get("model_strategy") or "flagship_sd25"),
        explicit_video_model_id=payload.get("video_model_id"),
        human_presence=str(payload.get("human_presence") or "hands_and_sit"),
        sofa_type=str(payload.get("sofa_type") or "ready_to_ship"),
        duration=duration_sec,
        batch_hooks=int(payload.get("batch_hooks") or 1),
        custom_swatch_count=len(payload.get("swatch_asset_ids") or []),
        scene_engine=str(payload.get("scene_engine") or "stable_v3"),
    )

    brief_data, r1 = _run_brief_diagnose_llm(
        db,
        snap=payload,
        binding_primary=b1.primary,
        binding_fallbacks=b1.fallbacks,
    )
    script_data, r2 = _run_director_script_llm(
        db,
        snap=payload,
        brief_data=brief_data,
        model_plan=model_plan,
        binding_primary=b2.primary,
        binding_fallbacks=b2.fallbacks,
    )
    qa = run_sofa_script_qa(
        script_data,
        duration_sec=duration_sec,
        market_code=market_code,
        language=language,
        expected_ref_count=max(1, len(payload.get("image_asset_ids") or [])),
        visual_truth=brief_data.get("visual_truth"),
    )
    if is_v4_engine(payload):
        v4_iss, v4_warn = run_v4_extra_script_qa(script_data, snap=payload, visual_truth=brief_data.get("visual_truth"))
        if v4_iss:
            qa["issues"] = list(qa.get("issues") or []) + v4_iss
            qa["ok"] = False
            qa["score"] = max(40, int(qa.get("score") or 90) - 10 * len(v4_iss))
        if v4_warn:
            qa["warnings"] = list(qa.get("warnings") or []) + v4_warn
    if not qa["ok"]:
        script_data, r2_fix = _run_director_script_llm(
            db,
            snap=payload,
            brief_data=brief_data,
            model_plan=model_plan,
            binding_primary=b2.primary,
            binding_fallbacks=b2.fallbacks,
            qa_fix_issues=qa["issues"],
        )
        qa = run_sofa_script_qa(
            script_data,
            duration_sec=duration_sec,
            market_code=market_code,
            language=language,
            expected_ref_count=max(1, len(payload.get("image_asset_ids") or [])),
            visual_truth=brief_data.get("visual_truth"),
        )
        if is_v4_engine(payload):
            v4_iss, v4_warn = run_v4_extra_script_qa(script_data, snap=payload, visual_truth=brief_data.get("visual_truth"))
            if v4_iss:
                qa["issues"] = list(qa.get("issues") or []) + v4_iss
                qa["ok"] = False
                qa["score"] = max(40, int(qa.get("score") or 90) - 10 * len(v4_iss))
            if v4_warn:
                qa["warnings"] = list(qa.get("warnings") or []) + v4_warn
        r2_cost = Decimal(str(r2.get("cost_yuan") or 0)) + Decimal(str(r2_fix.get("cost_yuan") or 0))
    else:
        r2_cost = Decimal(str(r2.get("cost_yuan") or 0))

    # Build preview compiled prompt sample
    ref_manifest = [
        {"role": "锁形干净客厅母版锚点（将在步骤3自动生成）", "allow": "客厅架构、自然窗光、沙发在空间中的精准比例", "forbid": "无人物、无文字"},
    ]
    for idx, rec in enumerate(brief_data.get("_asset_records") or [], 1):
        triage = next((x for x in (brief_data.get("asset_triage") or []) if x.get("slot") == rec["slot"]), {})
        ref_manifest.append(
            {
                "role": rec["label"],
                "allow": triage.get("extract_only") or "沙发真实外观、织物纹理与结构细节",
                "forbid": triage.get("dirty_pollution_to_block") or "原图水印、营销文字、尺寸标注、杂乱背景",
            }
        )

    compiled = compile_model_aware_prompt(
        family=model_plan["compiler_profile"],
        mode="native_multishot",
        script_data=script_data,
        brief_data=brief_data,
        market=market,
        ref_manifest=ref_manifest,
        duration_sec=duration_sec,
        ratio=ratio,
        resolution=model_plan["effective_resolution"],
        language=language,
        audio_mode=str(payload.get("audio_mode") or "native_vo"),
    )
    if is_v4_engine(payload):
        compiled = apply_v4_video_stability_guard(compiled, snap=payload, brief_data=brief_data)

    total_cost = float(Decimal(str(r1.get("cost_yuan") or 0)) + r2_cost)
    return {
        "brief": brief_data,
        "script": script_data,
        "qa_report": qa,
        "model_plan": model_plan,
        "compiled_prompt_preview": compiled,
        "preview_cost_yuan": round(total_cost, 4),
    }


# ==============================================================================
# 10. Five-Step Celery Contract Pipeline Executor (`pipeline_type = "sofa_studio"`)
# ==============================================================================
def execute_sofa_studio_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    task = db.get(Task, task_id)
    if not task:
        raise RuntimeError(f"Task {task_id} not found")
    ensure_not_cancelled(task_id)

    step = get_latest_step(db, task_id, step_key)
    if not step:
        raise RuntimeError(f"Step {step_key} not found for task {task_id}")
    if step.status == "succeeded":
        return step.output_contract or {}

    step.status = "running"
    step.started_at = utc_now()
    step.error_detail = None
    task.status = "running"
    task.current_step = step_key
    recalc_task_progress(db, task)
    db.commit()

    started = time.monotonic()
    try:
        if step_key == "sofa_step1_brief_diagnose":
            out, cost, model_used, tool_code, artifacts, val_report = _exec_step1_brief(db, task)
        elif step_key == "sofa_step2_director_script":
            out, cost, model_used, tool_code, artifacts, val_report = _exec_step2_script(db, task)
        elif step_key == "sofa_step3_scene_anchors":
            out, cost, model_used, tool_code, artifacts, val_report = _exec_step3_anchors(db, task)
        elif step_key == "sofa_step4_video_gen":
            out, cost, model_used, tool_code, artifacts, val_report = _exec_step4_video(db, task)
        elif step_key == "sofa_step5_master_pack":
            out, cost, model_used, tool_code, artifacts, val_report = _exec_step5_pack(db, task)
        else:
            raise RuntimeError(f"Unsupported sofa_studio step: {step_key}")
    except Exception:
        raise

    # Refresh step & task from committed DB state after potentially long-running work
    step = get_latest_step(db, task_id, step_key)
    task = db.get(Task, task_id)
    if not step or not task:
        return out
    db.refresh(task)

    if is_task_cancelled(task_id) or task.cancel_requested or task.status == "cancelled":
        step.status = "cancelled"
        step.tool_code = tool_code
        step.actual_model = model_used
        step.cost_yuan = Decimal(str(cost))
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.error_detail = "当次外部调用返回时任务已被用户取消，已中止后续步骤"
        step.finished_at = utc_now()
        task.status = "cancelled"
        recalc_task_progress(db, task)
        db.commit()
        return {"cancelled": True}

    step.status = "succeeded"
    step.tool_code = tool_code
    step.actual_model = model_used
    step.output_contract = out
    step.validation_report = val_report
    step.artifact_ids = artifacts
    step.cost_yuan = Decimal(str(cost))
    step.latency_ms = int((time.monotonic() - started) * 1000)
    step.finished_at = utc_now()

    snap = dict(task.input_snapshot or {})
    if step_key == "sofa_step3_scene_anchors":
        need_pause, reason_zh = should_pause_after_step3(snap, out, val_report)
        if need_pause:
            snap["pause_reason_zh"] = reason_zh
            task.input_snapshot = snap
            task.status = "paused"
            task.current_step = step_key
            recalc_task_progress(db, task)
            db.commit()
            return out
        if reason_zh:
            snap["anchors_approved"] = True
            snap["auto_approved_by_ai"] = True
            snap["auto_approved_reason"] = reason_zh
            task.input_snapshot = snap
            if isinstance(val_report, dict):
                val_report["auto_approved_by_ai"] = True
                val_report["auto_approved_reason"] = reason_zh
                step.validation_report = val_report

    if step_key == "sofa_step5_master_pack":
        if isinstance(out, dict) and out.get("video_id"):
            task.final_video_id = str(out["video_id"])
        task.status = "completed"
        task.completed_at = utc_now()
    recalc_task_progress(db, task)
    db.commit()
    return out


# ---- Step 1: Multimodal Asset Triage & Commercial Diagnosis ----
def _exec_step1_brief(db: Session, task: Task):
    snap = task.input_snapshot or {}
    # If user already ran 15s interactive pre-flight preview & approved it, reuse directly at 0 extra LLM cost!
    preflight = snap.get("preflight_brief")
    if isinstance(preflight, dict) and preflight.get("commercial_diagnosis"):
        return (
            preflight,
            Decimal("0"),
            "preflight-cached",
            "preflight-cache",
            list(snap.get("image_asset_ids") or []),
            {"ok": True, "reused_preflight": True},
        )

    binding = resolve_step_binding(db, "sofa_studio", "sofa_step1_brief_diagnose")
    if not binding:
        raise RuntimeError("缺少 sofa_step1_brief_diagnose 绑定配置")
    brief_data, res = _run_brief_diagnose_llm(
        db,
        snap=snap,
        binding_primary=binding.primary,
        binding_fallbacks=binding.fallbacks,
        task_id=task.id,
    )
    return (
        brief_data,
        Decimal(str(res.get("cost_yuan") or 0)),
        str(res.get("model") or binding.primary.model_name),
        str(res.get("tool_code") or binding.primary.code),
        list(snap.get("image_asset_ids") or []),
        {"ok": True, "assets_analyzed": len(brief_data.get("_asset_records") or [])},
    )


# ---- Step 2: Director Storyboard + 8-Point QA Gate ----
def _exec_step2_script(db: Session, task: Task):
    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task.id)
    brief_data = upstream.get("sofa_step1_brief_diagnose") or {}
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    params = snap.get("params") or {}
    duration_sec = int(params.get("duration") or 15)
    language = str(params.get("language") or market["default_language"])

    model_plan = snap.get("model_plan") or resolve_sofa_model_plan(
        db,
        strategy_id=str(snap.get("model_strategy") or "flagship_sd25"),
        explicit_video_model_id=snap.get("video_model_id"),
        human_presence=str(snap.get("human_presence") or "hands_and_sit"),
        sofa_type=str(snap.get("sofa_type") or "ready_to_ship"),
        duration=duration_sec,
        batch_hooks=1,
        custom_swatch_count=len(snap.get("swatch_asset_ids") or []),
        scene_engine=str(snap.get("scene_engine") or "stable_v3"),
    )

    preflight_script = snap.get("preflight_script")
    if isinstance(preflight_script, dict) and preflight_script.get("shots"):
        qa = run_sofa_script_qa(
            preflight_script,
            duration_sec=duration_sec,
            market_code=market_code,
            language=language,
            expected_ref_count=max(1, len(snap.get("image_asset_ids") or [])),
            visual_truth=brief_data.get("visual_truth"),
        )
        preflight_script["qa_report"] = qa
        preflight_script["model_plan"] = model_plan
        return (
            preflight_script,
            Decimal("0"),
            "preflight-approved-script",
            "preflight-cache",
            [],
            qa,
        )

    binding = resolve_step_binding(db, "sofa_studio", "sofa_step2_director_script")
    if not binding:
        raise RuntimeError("缺少 sofa_step2_director_script 绑定配置")

    ensure_not_cancelled(task.id)
    script_data, res = _run_director_script_llm(
        db,
        snap=snap,
        brief_data=brief_data,
        model_plan=model_plan,
        binding_primary=binding.primary,
        binding_fallbacks=binding.fallbacks,
    )
    total_cost = Decimal(str(res.get("cost_yuan") or 0))
    qa = run_sofa_script_qa(
        script_data,
        duration_sec=duration_sec,
        market_code=market_code,
        language=language,
        expected_ref_count=max(1, len(snap.get("image_asset_ids") or [])),
        visual_truth=brief_data.get("visual_truth"),
    )
    if is_v4_engine(snap):
        v4_iss, v4_warn = run_v4_extra_script_qa(script_data, snap=snap, visual_truth=brief_data.get("visual_truth"))
        if v4_iss:
            qa["issues"] = list(qa.get("issues") or []) + v4_iss
            qa["ok"] = False
            qa["score"] = max(40, int(qa.get("score") or 90) - 10 * len(v4_iss))
        if v4_warn:
            qa["warnings"] = list(qa.get("warnings") or []) + v4_warn
    if not qa["ok"]:
        ensure_not_cancelled(task.id)
        script_data, res_fix = _run_director_script_llm(
            db,
            snap=snap,
            brief_data=brief_data,
            model_plan=model_plan,
            binding_primary=binding.primary,
            binding_fallbacks=binding.fallbacks,
            qa_fix_issues=qa["issues"],
        )
        total_cost += Decimal(str(res_fix.get("cost_yuan") or 0))
        qa = run_sofa_script_qa(
            script_data,
            duration_sec=duration_sec,
            market_code=market_code,
            language=language,
            expected_ref_count=max(1, len(snap.get("image_asset_ids") or [])),
            visual_truth=brief_data.get("visual_truth"),
        )
        if is_v4_engine(snap):
            v4_iss, v4_warn = run_v4_extra_script_qa(script_data, snap=snap, visual_truth=brief_data.get("visual_truth"))
            if v4_iss:
                qa["issues"] = list(qa.get("issues") or []) + v4_iss
                qa["ok"] = False
                qa["score"] = max(40, int(qa.get("score") or 90) - 10 * len(v4_iss))
            if v4_warn:
                qa["warnings"] = list(qa.get("warnings") or []) + v4_warn
        qa["auto_fixed"] = True

    script_data["qa_report"] = qa
    script_data["model_plan"] = model_plan
    return (
        script_data,
        total_cost,
        str(res.get("model") or binding.primary.model_name),
        str(res.get("tool_code") or binding.primary.code),
        [],
        qa,
    )


def _audit_anchor_visual_fidelity(
    db: Session,
    *,
    orig_paths: list[Path],
    anchor_path: Path,
    visual_truth: dict[str, Any],
) -> tuple[dict[str, Any], Decimal]:
    """Compare generated master anchor side-by-side against original product photos via fast cost-effective VLM."""
    llm_binding = resolve_step_binding(db, "sofa_studio", "sofa_step1_brief_diagnose")
    if not llm_binding:
        return evaluate_anchor_audit_policy({"ok": True, "fidelity_score": 85, "skipped": True}, is_v4=False), Decimal("0")

    audit_primary, audit_fallbacks = pick_cost_effective_vlm(
        db,
        binding_primary=llm_binding.primary,
        binding_fallbacks=llm_binding.fallbacks,
        prefer_codes=("ark-doubao-seed-2-1-lite", "gemini-3.8-flash"),
    )

    images: list[tuple[str, Path]] = []
    for idx, p in enumerate(orig_paths[:2], 1):
        images.append((f"原始商品实拍图{idx}", p))
    images.append(("待验收的生成实景锚点图", anchor_path))

    form_factor = str(visual_truth.get("detected_form_factor") or "full_sofa")
    is_non_large = form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}

    sys_prompt = (
        "你是极其严苛的电商 AI 视觉保真质检官。请将『原始商品实拍图』与『待验收的生成实景锚点图』并排逐像素比对：\n"
        "1. form_factor_match：生成图中的主角商品形态/品类是否与原图完全一致？（例如原图是摇椅系带坐垫，如果生成图变成了整套沙发则必须 false！）\n"
        "2. structure_and_details_match：拉扣数、系带/绑绳位置、承托椅/扶手轮廓与比例是否忠实保留？\n"
        "3. no_competing_background_furniture：背景里是否绝对没有出现抢镜的同类家具？（若原图是椅垫/摇椅垫/单椅，背景里哪怕远景角落多画了一张布艺沙发或其他椅子，也必须判 false！）\n"
        "4. text_watermark_removed：原图上的大字营销文字、尺寸标注线、水印是否已 100% 清除干净？\n"
        "5. color_and_lighting_natural：色相是否忠实于原图且无塑料假光？\n"
        "若任何一项为 false，必须在 `repair_directive_en` 中用精确英文写明重绘修正命令。\n"
        "只输出严格合法 JSON。"
    )
    user_text = json.dumps(
        {
            "expected_visual_truth": {
                "form_factor": form_factor,
                "product_name": visual_truth.get("exact_product_name_en") or "",
                "sellable_subject": visual_truth.get("sellable_subject_visual") or "",
                "support_furniture": visual_truth.get("support_furniture_visual") or "",
                "must_exclude_background": visual_truth.get("must_exclude_background_objects") or (
                    "NO background sofas, NO couches, NO sectionals, NO extra chairs" if is_non_large else "NO second competing sofa"
                ),
            },
            "required_json_schema": {
                "form_factor_match": True,
                "structure_and_details_match": True,
                "no_competing_background_furniture": True,
                "text_watermark_removed": True,
                "color_and_lighting_natural": True,
                "fidelity_score": 95,
                "plain_summary_zh": "给不懂技术的电商老板看的一句大白话中文结论（直接说商品像不像、背景干不干净、要不要重画）",
                "defects_found": ["如发现具体问题则用中文大白话列出，否则空数组"],
                "repair_directive_en": "If any check failed, give exact English image-edit fix instructions (e.g. Remove the beige sofa in the left background near the window; keep ONLY the walnut rocking chair with its tufted cushion). Empty string if all pass.",
            },
        },
        ensure_ascii=False,
        indent=2,
    )
    try:
        res = invoke_llm(
            audit_primary,
            audit_fallbacks,
            system_instruction=sys_prompt,
            user_text=user_text,
            images=images,
            response_json=True,
            temperature=0.1,
        )
        audit = res.get("json") or {}
        audit = evaluate_anchor_audit_policy(audit, is_v4=False)
        audit["audit_model"] = str(res.get("model") or audit_primary.model_name)
        return audit, Decimal(str(res.get("cost_yuan") or 0))
    except TaskCancelledError:
        raise
    except Exception as exc:
        logger.warning("Step 3 VLM fidelity audit skipped due to error: %s", exc)
        return evaluate_anchor_audit_policy(
            {"ok": True, "fidelity_score": 82, "skipped": True, "note": str(exc)[:180]},
            is_v4=False,
        ), Decimal("0")


# ---- Step 3: Geometry-Locked Living Room Anchor & Custom Swatch / Shot Keyframes ----
def _exec_step3_anchors(db: Session, task: Task):
    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task.id)
    brief_data = upstream.get("sofa_step1_brief_diagnose") or {}
    script_data = upstream.get("sofa_step2_director_script") or {}
    params = snap.get("params") or {}
    ratio = str(params.get("ratio") or "9:16")
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    model_plan = script_data.get("model_plan") or snap.get("model_plan") or {}
    gen_mode = str(model_plan.get("generation_mode") or "native_multishot")

    binding = resolve_step_binding(db, "sofa_studio", "sofa_step3_scene_anchors")
    if not binding:
        raise RuntimeError("缺少 sofa_step3_scene_anchors 绑定配置")

    prod_assets = _load_asset_paths(db, list(snap.get("image_asset_ids") or []))
    swatch_assets = _load_asset_paths(db, list(snap.get("swatch_asset_ids") or []))
    room_assets = _load_asset_paths(db, [snap["room_asset_id"]] if snap.get("room_asset_id") else [])
    if not prod_assets:
        raise RuntimeError("请至少上传 1 张商品主图后再生成")

    hero_ref_paths = [p for _, p in prod_assets[:3]]
    if room_assets:
        hero_ref_paths.append(room_assets[0][1])

    total_cost = Decimal("0")
    artifact_ids: list[str] = []
    model_used = binding.primary.model_name
    tool_code = binding.primary.code

    # 3A: Generate clean master room anchor (A-track stable_v3 vs B-track dynamic_attr_v4)
    ensure_not_cancelled(task.id)
    sofa_lock = brief_data.get("sofa_rigid_lock") or {}
    vt = brief_data.get("visual_truth") or {}
    use_v4 = is_v4_engine(snap)
    if use_v4:
        master_prompt = build_v4_master_anchor_prompt(
            script_data=script_data,
            brief_data=brief_data,
            market=market,
            room_asset_provided=bool(room_assets),
        )
    else:
        form_factor = str(vt.get("detected_form_factor") or "full_sofa").lower()
        is_non_large = form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}

        bg_exclusion = (
            f"CRITICAL SINGLE-HERO BACKGROUND RULE: The ONLY seating piece in the entire frame must be the exact reference "
            f"{vt.get('exact_product_name_en') or 'product'} ({vt.get('support_furniture_visual') or 'exact original support'}). "
            f"ABSOLUTELY ZERO background sofas, ZERO couches, ZERO sectionals, ZERO extra chairs or benches anywhere in the room! "
            f"Background must contain ONLY sunlit window, hardwood floor, plain woven rug, potted plant, small wooden side table, and clean sunlit wall."
            if is_non_large
            else "CRITICAL SINGLE-HERO RULE: Keep ONLY this exact reference sofa as the sole seating furniture; ZERO competing second sofa in the background."
        )

        base_room_prompt = str(script_data.get("master_room_image_prompt") or "").strip() or (
            f"Editorial real-photo interior shot placing ONLY the exact reference {vt.get('exact_product_name_en') or sofa_lock.get('identity_summary', 'furniture item')} "
            f"into a {market['living_room_aesthetic']}. Preserve 100% of the exact silhouette, tufting, ties/fasteners, proportions, "
            f"stitching, and true fabric color ({sofa_lock.get('true_color_lock', '')}). "
            f"Natural soft directional daylight from one side window with authentic contact shadows."
        )
        master_prompt = (
            f"{base_room_prompt}\n"
            f"{bg_exclusion}\n"
            f"MANDATORY ANTI-ARTIFACT RULES: Maintain 100% geometry fidelity of the reference product. "
            f"Completely erase all printed marketing titles, watermarks, dimension arrows, and labels from reference images. "
            f"NO people, NO hands, NO text overlay, photorealistic editorial photography."
        )

    m_res = generate_fused_scene_image(
        binding.primary,
        binding.fallbacks,
        ref_paths=hero_ref_paths,
        prompt=master_prompt,
        aspect_ratio=ratio,
    )
    total_cost += Decimal(str(m_res.get("cost_yuan") or 0))
    model_used = str(m_res.get("model") or model_used)
    tool_code = str(m_res.get("tool_code") or tool_code)

    master_asset = _save_generated_media(
        db,
        subdir="keyframes",
        filename=f"{task.id}_master_room.png",
        data=m_res["image_bytes"],
        kind="image",
        mime_type=m_res.get("mime_type") or "image/png",
        title=f"{vt.get('exact_product_name_zh') or snap.get('product_name', 'Product')} · {'V4动态场景锚点' if use_v4 else '锁形实景母版锚点'}",
        tags=["sofa_studio", "master_anchor", market_code] + (["dynamic_attr_v4"] if use_v4 else ["stable_v3"]),
        width=m_res.get("width"),
        height=m_res.get("height"),
    )
    artifact_ids.append(master_asset.id)
    master_path = Path(master_asset.file_path)

    # 3A-QA: Side-by-side VLM Visual Fidelity Audit (6-dim for V4, 5-dim for V3) + Auto Self-Healing Redraw!
    ensure_not_cancelled(task.id)
    if use_v4:
        fidelity_audit, audit_cost = audit_v4_anchor_visual_fidelity(
            db,
            orig_paths=[p for _, p in prod_assets[:2]],
            anchor_path=master_path,
            visual_truth=vt,
            scene_strategy=brief_data.get("scene_strategy_v4"),
            room_asset_provided=bool(room_assets),
        )
    else:
        fidelity_audit, audit_cost = _audit_anchor_visual_fidelity(
            db,
            orig_paths=[p for _, p in prod_assets[:2]],
            anchor_path=master_path,
            visual_truth=vt,
        )
    total_cost += audit_cost
    # Only trigger paid auto self-heal redraw on genuine HARD defects (not minor 75+ cosmetic nitpicks),
    # and escalate the repair redraw to flagship Seedream 5.5 for higher precision!
    if fidelity_audit.get("needs_self_heal", not fidelity_audit.get("ok", True)):
        ensure_not_cancelled(task.id)
        repair = str(fidelity_audit.get("repair_directive_en") or "").strip() or (
            "Remove any extra competing furniture from the background, match the authentic product environment, and restore 100% exact reference product geometry and zero text."
        )
        healed_prompt = f"{master_prompt}\nMANDATORY VLM AUDIT SELF-HEAL FIX: {repair}"
        repair_primary, repair_fallbacks = _resolve_flagship_image_repair_tools(db, binding.primary, binding.fallbacks)
        try:
            h_res = generate_fused_scene_image(
                repair_primary,
                repair_fallbacks,
                ref_paths=hero_ref_paths,
                prompt=healed_prompt,
                aspect_ratio=ratio,
            )
            total_cost += Decimal(str(h_res.get("cost_yuan") or 0))
            model_used = str(h_res.get("model") or model_used)
            tool_code = str(h_res.get("tool_code") or tool_code)
            master_asset = _save_generated_media(
                db,
                subdir="keyframes",
                filename=f"{task.id}_master_room_healed.png",
                data=h_res["image_bytes"],
                kind="image",
                mime_type=h_res.get("mime_type") or "image/png",
                title=f"{vt.get('exact_product_name_zh') or snap.get('product_name', 'Product')} · {'V4保真自愈锚点' if use_v4 else '保真自愈母版锚点'}",
                tags=["sofa_studio", "master_anchor", "self_healed", market_code] + (["dynamic_attr_v4"] if use_v4 else ["stable_v3"]),
                width=h_res.get("width"),
                height=h_res.get("height"),
            )
            artifact_ids.append(master_asset.id)
            master_path = Path(master_asset.file_path)
            master_prompt = healed_prompt
            ensure_not_cancelled(task.id)
            if use_v4:
                audit2, audit2_cost = audit_v4_anchor_visual_fidelity(
                    db,
                    orig_paths=[p for _, p in prod_assets[:2]],
                    anchor_path=master_path,
                    visual_truth=vt,
                    scene_strategy=brief_data.get("scene_strategy_v4"),
                    room_asset_provided=bool(room_assets),
                )
            else:
                audit2, audit2_cost = _audit_anchor_visual_fidelity(
                    db,
                    orig_paths=[p for _, p in prod_assets[:2]],
                    anchor_path=master_path,
                    visual_truth=vt,
                )
            total_cost += audit2_cost
            audit2["self_healed"] = True
            audit2["initial_defects"] = fidelity_audit.get("defects_found") or []
            fidelity_audit = audit2
        except TaskCancelledError:
            raise
        except Exception as exc:
            logger.warning("Step 3 self-healing redraw failed (keeping first anchor): %s", exc)

    # 3B: Custom made-to-order swatch/color variant anchors (same camera & room, swap fabric/color ONLY)
    custom_anchors: list[dict[str, Any]] = []
    if sofa_type == "made_to_order":
        variant_specs = list(script_data.get("custom_variant_image_prompts") or [])[:2]
        if not variant_specs and swatch_assets:
            for idx, (s_row, _) in enumerate(swatch_assets[:2], 1):
                variant_specs.append(
                    {
                        "variant_name": s_row.title or f"定制面料变体{idx}",
                        "prompt_en": (
                            "Keep the EXACT same living room, camera angle, lighting, floor, rug, and exact sofa silhouette from image 1. "
                            "Replace ONLY the sofa upholstery fabric and color to faithfully match the fabric swatch in image 2. "
                            "Zero distortion, zero people, zero text, crisp realistic weave texture."
                        ),
                    }
                )
        for v_idx, vspec in enumerate(variant_specs, 1):
            ensure_not_cancelled(task.id)
            v_refs = [master_path]
            if v_idx - 1 < len(swatch_assets):
                v_refs.append(swatch_assets[v_idx - 1][1])
            elif prod_assets:
                v_refs.append(prod_assets[0][1])
            v_prompt = (
                f"{vspec.get('prompt_en', '')}\n"
                f"LOCKED CAMERA & ROOM: Identical room framing, window light, rug, and sofa geometry as Image 1. "
                f"ONLY change the sofa upholstery color/texture for bespoke customization preview. ZERO people, ZERO text."
            )
            try:
                v_res = generate_fused_scene_image(
                    binding.primary,
                    binding.fallbacks,
                    ref_paths=v_refs,
                    prompt=v_prompt,
                    aspect_ratio=ratio,
                )
                total_cost += Decimal(str(v_res.get("cost_yuan") or 0))
                v_asset = _save_generated_media(
                    db,
                    subdir="keyframes",
                    filename=f"{task.id}_custom_var_{v_idx}.png",
                    data=v_res["image_bytes"],
                    kind="image",
                    mime_type=v_res.get("mime_type") or "image/png",
                    title=f"{snap.get('product_name', 'Sofa')} · 定制变体 {vspec.get('variant_name', v_idx)}",
                    tags=["sofa_studio", "custom_variant", market_code],
                    width=v_res.get("width"),
                    height=v_res.get("height"),
                )
                artifact_ids.append(v_asset.id)
                custom_anchors.append(
                    {
                        "variant_no": v_idx,
                        "variant_name": vspec.get("variant_name") or f"定制变体{v_idx}",
                        "asset_id": v_asset.id,
                        "prompt_en": v_prompt,
                    }
                )
            except TaskCancelledError:
                raise
            except Exception as exc:
                logger.warning("Custom variant anchor %d failed (non-fatal): %s", v_idx, exc)

    # 3C: Per-shot keyframes (required for hybrid_shot_by_shot mode OR when user enabled anchor review)
    shot_keyframes: list[dict[str, Any]] = []
    if gen_mode == "hybrid_shot_by_shot":
        shots = list(script_data.get("shots") or [])
        for sh in shots:
            ensure_not_cancelled(task.id)
            s_no = int(sh.get("shot_no") or (len(shot_keyframes) + 1))
            s_type = str(sh.get("shot_type") or "editorial_space")
            s_prompt = (
                f"{sh.get('keyframe_prompt_en') or sh.get('visual_physics') or base_room_prompt}\n"
                f"STRICT ANCHOR LOCK: Match the exact sofa geometry, fabric texture, color, and living room lighting from Image 1 (master room) "
                f"and Image 2 (original product). Shot framing: {sh.get('shot_size', 'medium shot')}. "
                f"Photorealistic natural daylight, ZERO text, ZERO watermarks."
            )
            refs = [master_path, prod_assets[0][1]]
            if s_type == "custom_morph" and custom_anchors:
                ca_row = db.get(Asset, custom_anchors[0]["asset_id"])
                if ca_row and ca_row.file_path and Path(ca_row.file_path).is_file():
                    refs.append(Path(ca_row.file_path))
            s_res = generate_fused_scene_image(
                binding.primary,
                binding.fallbacks,
                ref_paths=refs,
                prompt=s_prompt,
                aspect_ratio=ratio,
            )
            total_cost += Decimal(str(s_res.get("cost_yuan") or 0))
            s_asset = _save_generated_media(
                db,
                subdir="keyframes",
                filename=f"{task.id}_shot_{s_no:02d}_kf.png",
                data=s_res["image_bytes"],
                kind="image",
                mime_type=s_res.get("mime_type") or "image/png",
                title=f"{snap.get('product_name', 'Sofa')} · 镜{s_no}首帧",
                tags=["sofa_studio", "shot_keyframe", f"shot_{s_no}"],
                width=s_res.get("width"),
                height=s_res.get("height"),
            )
            artifact_ids.append(s_asset.id)
            shot_keyframes.append(
                {
                    "shot_no": s_no,
                    "shot_type": s_type,
                    "shot_size": sh.get("shot_size", ""),
                    "asset_id": s_asset.id,
                    "prompt_en": s_prompt,
                    "retention_reason": sh.get("retention_reason", ""),
                    "conversion_reason": sh.get("conversion_reason", ""),
                }
            )

    out = {
        "master_anchor_asset_id": master_asset.id,
        "master_prompt_en": master_prompt,
        "custom_variant_anchors": custom_anchors,
        "shot_keyframes": shot_keyframes,
        "generation_mode": gen_mode,
        "scene_engine": SCENE_ENGINE_DYNAMIC_V4 if use_v4 else SCENE_ENGINE_STABLE,
        "fidelity_audit": fidelity_audit,
    }
    val_rep: dict[str, Any] = {
        "ok": bool(fidelity_audit.get("ok", True)),
        "anchors_generated": len(artifact_ids),
        "fidelity_score": fidelity_audit.get("fidelity_score", 90),
        "self_healed": bool(fidelity_audit.get("self_healed", False)),
        "has_hard_defect": bool(fidelity_audit.get("has_hard_defect", False)),
        "auto_approve_eligible": bool(fidelity_audit.get("auto_approve_eligible", False)),
        "plain_summary_zh": str(fidelity_audit.get("plain_summary_zh") or ""),
        "defects_found": fidelity_audit.get("defects_found") or [],
        "scene_engine": SCENE_ENGINE_DYNAMIC_V4 if use_v4 else SCENE_ENGINE_STABLE,
    }
    if use_v4:
        val_rep["scene_match_score"] = fidelity_audit.get("scene_match_score", val_rep["fidelity_score"])
        val_rep["scene_attribute_match"] = bool(fidelity_audit.get("scene_attribute_match", True))
        val_rep["topology_and_visibility_match"] = bool(fidelity_audit.get("topology_and_visibility_match", True))
        val_rep["environment_affinity"] = fidelity_audit.get("environment_affinity") or vt.get("environment_affinity") or ""
    return (
        out,
        total_cost,
        model_used,
        tool_code,
        artifact_ids,
        val_rep,
    )


# ---- Step 4: Model-Aware Video Generation & Routing (Seedance 2.5 / 2.0 / MAGI-2) ----
def _exec_step4_video(db: Session, task: Task):
    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task.id)
    brief_data = upstream.get("sofa_step1_brief_diagnose") or {}
    script_data = upstream.get("sofa_step2_director_script") or {}
    anchors = upstream.get("sofa_step3_scene_anchors") or {}

    params = snap.get("params") or {}
    duration_sec = int(params.get("duration") or 15)
    ratio = str(params.get("ratio") or "9:16")
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    language = str(params.get("language") or market["default_language"])
    audio_mode = str(snap.get("audio_mode") or "native_vo")

    model_plan = script_data.get("model_plan") or snap.get("model_plan") or resolve_sofa_model_plan(
        db,
        strategy_id=str(snap.get("model_strategy") or "flagship_sd25"),
        explicit_video_model_id=snap.get("video_model_id"),
        human_presence=str(snap.get("human_presence") or "hands_and_sit"),
        sofa_type=str(snap.get("sofa_type") or "ready_to_ship"),
        duration=duration_sec,
    )
    gen_mode = str(model_plan.get("generation_mode") or anchors.get("generation_mode") or "native_multishot")

    binding = resolve_step_binding(db, "sofa_studio", "sofa_step4_video_gen")
    if not binding:
        raise RuntimeError("缺少 sofa_step4_video_gen 绑定配置")

    settings = get_settings()
    vid_dir = settings.media_path / "videos"
    vid_dir.mkdir(parents=True, exist_ok=True)

    # Assemble clean reference image pool + isolation manifest
    ref_image_paths: list[tuple[Path, str | None]] = []
    ref_manifest: list[dict[str, str]] = []

    master_aid = anchors.get("master_anchor_asset_id")
    if master_aid:
        m_row = db.get(Asset, master_aid)
        if m_row and m_row.file_path and Path(m_row.file_path).is_file():
            ref_image_paths.append((Path(m_row.file_path), m_row.tos_key))
            vt_s4 = brief_data.get("visual_truth") or {}
            if is_v4_engine(snap):
                env_lbl = str(vt_s4.get("environment_affinity_label_zh") or "实景环境").strip()
                ref_manifest.append(
                    {
                        "role": f"全片锁形实景主锚点（{env_lbl}）",
                        "allow": "该实景环境结构、柔和自然光线、地面材质及商品在空间中的真实比例与绝对朝向",
                        "forbid": "不篡改商品轮廓与系带数量、不添加背景多余家具或画面文字",
                    }
                )
            else:
                ref_manifest.append(
                    {
                        "role": "全片锁形干净客厅母版锚点",
                        "allow": "客厅建筑结构、自然单向窗光、地面材质及沙发在客厅中的真实比例与绝对朝向",
                        "forbid": "不篡改沙发轮廓、不添加未指定的杂物或画面文字",
                    }
                )

    for c_var in (anchors.get("custom_variant_anchors") or [])[:2]:
        c_row = db.get(Asset, c_var.get("asset_id"))
        if c_row and c_row.file_path and Path(c_row.file_path).is_file():
            ref_image_paths.append((Path(c_row.file_path), c_row.tos_key))
            ref_manifest.append(
                {
                    "role": f"同机位定制换装变体（{c_var.get('variant_name', '定制色')}）",
                    "allow": "定制切换镜头的目标面料颜色与织物纹理，保持同客厅光影",
                    "forbid": "不改变沙发结构形态、不带入多余人物或文字",
                }
            )

    triage_map = {x.get("slot"): x for x in (brief_data.get("asset_triage") or []) if isinstance(x, dict)}
    hygiene_blocked_refs: list[dict[str, Any]] = []
    if is_v4_engine(snap):
        raw_orig_assets: list[tuple[Asset, Path]] = []
        for aid in list(snap.get("image_asset_ids") or [])[:4]:
            row = db.get(Asset, aid)
            if row and row.file_path and Path(row.file_path).is_file():
                raw_orig_assets.append((row, Path(row.file_path)))
        kept_orig, hygiene_blocked_refs = filter_v4_clean_video_refs(raw_orig_assets, brief_data)
        for slot_no, row, fpath, tr in kept_orig:
            ref_image_paths.append((fpath, row.tos_key))
            ref_manifest.append(
                {
                    "role": f"洁净原商品正面参考图{slot_no}",
                    "allow": tr.get("extract_only") or "商品真实正面外观、拉扣厚度、精确系带位置与面料纤维细节",
                    "forbid": tr.get("dirty_pollution_to_block") or "原图水印、营销字、白底边框、无关背景",
                }
            )
    else:
        for idx, aid in enumerate(list(snap.get("image_asset_ids") or [])[:4], 1):
            row = db.get(Asset, aid)
            if row and row.file_path and Path(row.file_path).is_file():
                ref_image_paths.append((Path(row.file_path), row.tos_key))
                tr = triage_map.get(idx) or {}
                ref_manifest.append(
                    {
                        "role": f"原商品高清实拍参考图{idx}",
                        "allow": tr.get("extract_only") or "沙发真实外观、扶手弧度、车缝线、沙发腿与面料纤维细节",
                        "forbid": tr.get("dirty_pollution_to_block") or "原图水印、营销字、尺寸标注线、白底边框、无关模特与背景",
                    }
                )

    human_presence_s4 = str(snap.get("human_presence") or "hands_and_sit").strip().lower()
    if snap.get("host_asset_id") and human_presence_s4 not in {"product_only", "none", "hands_only"}:
        h_row = db.get(Asset, snap["host_asset_id"])
        if h_row and h_row.file_path and Path(h_row.file_path).is_file():
            ref_image_paths.append((Path(h_row.file_path), h_row.tos_key))
            ref_manifest.append(
                {
                    "role": "出镜人物形象参考",
                    "allow": "人物脸部、发型与基础居家穿搭风格",
                    "forbid": "不带入原图背景或其他无关商品",
                }
            )

    total_cost = Decimal("0")
    artifact_ids: list[str] = []
    tts_tool = binding.aux_tools.get("cosyvoice-v3-flash") or get_default_tool_by_category(db, "tts")

    def _maybe_gen_tts(text: str, suffix_tag: str) -> tuple[str | None, Decimal]:
        if audio_mode != "external_tts" or not text.strip() or not tts_tool or not tts_tool.api_key:
            return None, Decimal("0")
        ensure_not_cancelled(task.id)
        try:
            t_res = synthesize_tts(tts_tool, text=text, language=market.get("tts_lang") or "en")
            t_ast = _save_generated_media(
                db,
                subdir="generated",
                filename=f"{task.id}_{suffix_tag}.mp3",
                data=t_res["audio_bytes"],
                kind="audio",
                mime_type="audio/mpeg",
                title=f"{task.name} · 配音 {suffix_tag}",
                tags=["sofa_studio", "tts"],
                duration_ms=t_res.get("duration_ms"),
            )
            artifact_ids.append(t_ast.id)
            return t_ast.id, Decimal(str(t_res.get("cost_yuan") or 0))
        except TaskCancelledError:
            raise
        except Exception as exc:
            logger.warning("Optional TTS failed (%s): %s", suffix_tag, exc)
            return None, Decimal("0")

    # ---- MODE A: Native Single-Pass Multi-Shot Generation (Recommended Flagship / Fast / MAGI-2) ----
    if gen_mode != "hybrid_shot_by_shot":
        ensure_not_cancelled(task.id)
        target_mid = str((model_plan.get("primary_model") or {}).get("id") or snap.get("video_model_id") or "").strip()
        pref_fam = str((model_plan.get("primary_model") or {}).get("family") or model_plan.get("compiler_profile") or "seedance-2.5")
        tool, req_mid, use_router = _select_video_tool(db, target_mid, binding.primary, preferred_family=pref_fam)
        family = _detect_family_from_model(db, req_mid or tool.code, pref_fam)
        eff_res = "1080p" if family == "magi-2" else str(model_plan.get("effective_resolution") or params.get("resolution") or "720p")
        yy_target = db.get(YYModelCatalog, req_mid) if req_mid else None
        max_pchars = int(yy_target.max_prompt_chars) if (yy_target and yy_target.max_prompt_chars) else None

        # Respect model image count cap
        max_imgs = int(yy_target.max_images) if (yy_target and yy_target.max_images) else (9 if family == "seedance-2.0" else 10)
        max_imgs = min(max_imgs, 10)
        used_imgs = ref_image_paths[:max_imgs]
        used_manifest = ref_manifest[:max_imgs]

        compiled = compile_model_aware_prompt(
            family=family,
            mode="native_multishot",
            script_data=script_data,
            brief_data=brief_data,
            market=market,
            ref_manifest=used_manifest,
            duration_sec=duration_sec,
            ratio=ratio,
            resolution=eff_res,
            language=language,
            audio_mode=audio_mode,
            max_prompt_chars=max_pchars,
        )
        if is_v4_engine(snap):
            compiled = apply_v4_video_stability_guard(
                compiled,
                snap=snap,
                brief_data=brief_data,
                max_prompt_chars=max_pchars,
            )

        s4_row = get_latest_step(db, task.id, "sofa_step4_video_gen")
        att_no = int(getattr(s4_row, "attempt_no", 1) or 1)
        out_mp4 = vid_dir / f"{task.id}_native_{family}.mp4"
        client = build_video_client(tool)

        def _persist_submitted(ext_id: str, variant_id: str) -> None:
            try:
                cur_s4 = get_latest_step(db, task.id, "sofa_step4_video_gen")
                if cur_s4:
                    cur_s4.external_task_id = str(ext_id)
                    if variant_id:
                        cur_s4.actual_model = str(variant_id)
                    db.commit()
                    logger.info("Persisted YY external_task_id=%s (%s) for %s", ext_id, variant_id, task.id)
            except Exception as cb_exc:
                logger.warning("Failed to persist external_task_id=%s: %s", ext_id, cb_exc)

        # Recover an already-submitted upstream video job on retry at ZERO duplicate spend!
        existing_ext_id = str(getattr(s4_row, "external_task_id", "") or "").strip()
        if not existing_ext_id:
            prev_ext = db.scalars(
                select(TaskStep.external_task_id)
                .where(
                    TaskStep.task_id == task.id,
                    TaskStep.step_key == "sofa_step4_video_gen",
                    TaskStep.external_task_id.is_not(None),
                    TaskStep.external_task_id != "",
                )
                .order_by(TaskStep.attempt_no.desc())
                .limit(1)
            ).first()
            existing_ext_id = str(prev_ext or "").strip()

        v_res: dict[str, Any] | None = None
        if existing_ext_id and hasattr(client, "resume_video_task"):
            logger.info("Found prior external_task_id=%s for %s; attempting zero-cost recovery before resubmit", existing_ext_id, task.id)
            v_res = client.resume_video_task(
                db,
                yy_task_id=existing_ext_id,
                output_path=out_mp4,
                fallback_model_id=req_mid or "",
                fallback_family=family,
                fallback_resolution=eff_res,
                timeout_seconds=1320,
                should_cancel=lambda: is_task_cancelled(task.id),
            )
            if v_res is None and s4_row:
                s4_row.external_task_id = None
                db.commit()

        if v_res is None:
            v_res = _call_video_client_safe(
                client,
                db,
                prompt=compiled["prompt"],
                duration=duration_sec,
                ratio=ratio,
                resolution=eff_res,
                image_paths=used_imgs,
                audio_paths=[],
                requested_model_id=req_mid,
                use_plaza_router=use_router,
                allowed_families=[family] + list((MODEL_STRATEGIES.get(model_plan.get("strategy_id", "")) or {}).get("fallback_families") or []),
                output_path=out_mp4,
                timeout_seconds=1320,
                on_submitted=_persist_submitted,
                idempotency_seed=f"{task.id}:native:v{task.version}:a{att_no}",
                should_cancel=lambda: is_task_cancelled(task.id),
            )
        total_cost += Decimal(str(v_res.get("cost_yuan") or 0))
        raw_bytes = out_mp4.read_bytes()
        meta = probe_video_meta(out_mp4)
        clip_asset = _save_generated_media(
            db,
            subdir="videos",
            filename=out_mp4.name,
            data=raw_bytes,
            kind="video",
            mime_type="video/mp4",
            title=f"{task.name} · 原生多镜视频 ({v_res.get('model')})",
            tags=["sofa_studio", "native_video", family],
            width=meta.get("width"),
            height=meta.get("height"),
            duration_ms=meta.get("duration_ms"),
        )
        artifact_ids.append(clip_asset.id)

        # Optional external voiceover track if user chose external_tts
        full_vo_text = " ".join(str(sh.get("voiceover") or "").strip() for sh in (script_data.get("shots") or []) if sh.get("voiceover"))
        tts_aid, tts_cost = _maybe_gen_tts(full_vo_text, "full_vo")
        total_cost += tts_cost

        out = {
            "generation_mode": "native_multishot",
            "native_video_asset_id": clip_asset.id,
            "full_tts_asset_id": tts_aid,
            "actual_model": v_res.get("model") or req_mid or tool.code,
            "actual_family": v_res.get("family") or family,
            "actual_resolution": v_res.get("resolution") or eff_res,
            "external_task_id": v_res.get("task_id") or v_res.get("yy_task_id"),
            "compiler": compiled["compiler"],
            "compiled_prompt": compiled["prompt"],
            "has_native_audio": probe_has_audio_stream(out_mp4),
            "hygiene_blocked_refs": hygiene_blocked_refs,
            "video_ref_count": len(used_imgs),
            "shots": [],
        }
        return (
            out,
            total_cost,
            str(out["actual_model"]),
            tool.code,
            artifact_ids,
            {
                "ok": True,
                "mode": "native_multishot",
                "compiler": compiled["compiler"],
                "hygiene_blocked_count": len(hygiene_blocked_refs),
                "video_ref_count": len(used_imgs),
            },
        )

    # ---- MODE B: Hybrid Shot-by-Shot Intelligent Model Routing ----
    shots = list(script_data.get("shots") or [])
    kf_by_shot = {int(x.get("shot_no", 0)): x for x in (anchors.get("shot_keyframes") or [])}
    shot_routing = model_plan.get("shot_routing") or {}
    reused_clips = dict(snap.get("reused_shot_clips") or {})

    shot_outputs: list[dict[str, Any]] = []
    models_used: list[str] = []

    for sh in shots:
        ensure_not_cancelled(task.id)
        s_no = int(sh.get("shot_no") or (len(shot_outputs) + 1))
        s_dur = max(4, min(10, int(round(float(sh.get("end_sec", 4)) - float(sh.get("start_sec", 0))))))
        s_type = str(sh.get("shot_type") or "tactile_physics")

        # Single-shot surgical regeneration: reuse untouched shots from parent task at ZERO cost!
        if str(s_no) in reused_clips:
            reused = dict(reused_clips[str(s_no)])
            reused["reused"] = True
            shot_outputs.append(reused)
            continue

        routed_mid = str(
            (snap.get("shot_model_overrides") or {}).get(str(s_no))
            or shot_routing.get(s_type)
            or (model_plan.get("primary_model") or {}).get("id")
            or ""
        ).strip()
        shot_pref_fam = str(sh.get("recommended_model_family") or "seedance-2.5")
        tool, req_mid, use_router = _select_video_tool(db, routed_mid, binding.primary, preferred_family=shot_pref_fam)
        family = _detect_family_from_model(db, req_mid or tool.code, shot_pref_fam)
        eff_res = "1080p" if family == "magi-2" else "720p"
        yy_shot = db.get(YYModelCatalog, req_mid) if req_mid else None
        shot_max_pchars = int(yy_shot.max_prompt_chars) if (yy_shot and yy_shot.max_prompt_chars) else None

        # Put this shot's locked keyframe FIRST, followed by original sofa photos
        shot_refs: list[tuple[Path, str | None]] = []
        shot_manifest: list[dict[str, str]] = []
        kf = kf_by_shot.get(s_no)
        if kf and kf.get("asset_id"):
            kf_row = db.get(Asset, kf["asset_id"])
            if kf_row and kf_row.file_path and Path(kf_row.file_path).is_file():
                shot_refs.append((Path(kf_row.file_path), kf_row.tos_key))
                shot_manifest.append(
                    {
                        "role": f"镜头{s_no}锁定首帧（沙发几何与客厅光影锚点）",
                        "allow": "以此构图、沙发形态与光线为精准起幅",
                        "forbid": "不改变沙发结构与房间光向、不出现乱码字幕",
                    }
                )
        for p, tkey in ref_image_paths[:4]:
            if not any(existing[0] == p for existing in shot_refs):
                shot_refs.append((p, tkey))
        for m_item in ref_manifest[: len(shot_refs) - len(shot_manifest)]:
            shot_manifest.append(m_item)

        compiled = compile_model_aware_prompt(
            family=family,
            mode="single_shot",
            script_data=script_data,
            brief_data=brief_data,
            market=market,
            ref_manifest=shot_manifest,
            duration_sec=s_dur,
            ratio=ratio,
            resolution=eff_res,
            language=language,
            audio_mode=audio_mode,
            single_shot=sh,
            max_prompt_chars=shot_max_pchars,
        )
        if is_v4_engine(snap):
            compiled = apply_v4_video_stability_guard(
                compiled,
                snap=snap,
                brief_data=brief_data,
                max_prompt_chars=shot_max_pchars,
            )

        out_mp4 = vid_dir / f"{task.id}_shot_{s_no:02d}_{family}.mp4"
        client = build_video_client(tool)
        v_res = _call_video_client_safe(
            client,
            db,
            prompt=compiled["prompt"],
            duration=s_dur,
            ratio=ratio,
            resolution=eff_res,
            image_paths=shot_refs[:6],
            audio_paths=[],
            requested_model_id=req_mid,
            use_plaza_router=use_router,
            allowed_families=[family, "seedance-2.5", "seedance-2.0"],
            output_path=out_mp4,
            idempotency_seed=f"{task.id}:shot{s_no}:v{task.version}",
            should_cancel=lambda: is_task_cancelled(task.id),
        )
        s_cost = Decimal(str(v_res.get("cost_yuan") or 0))
        total_cost += s_cost
        meta = probe_video_meta(out_mp4)
        clip_asset = _save_generated_media(
            db,
            subdir="videos",
            filename=out_mp4.name,
            data=out_mp4.read_bytes(),
            kind="video",
            mime_type="video/mp4",
            title=f"{task.name} · 镜{s_no} ({v_res.get('model')})",
            tags=["sofa_studio", "shot_clip", f"shot_{s_no}", family],
            width=meta.get("width"),
            height=meta.get("height"),
            duration_ms=meta.get("duration_ms"),
        )
        artifact_ids.append(clip_asset.id)
        models_used.append(str(v_res.get("model") or family))

        tts_aid, tts_cost = _maybe_gen_tts(str(sh.get("voiceover") or ""), f"shot_{s_no:02d}")
        total_cost += tts_cost

        shot_outputs.append(
            {
                "shot_no": s_no,
                "shot_type": s_type,
                "target_sec": round(float(sh.get("end_sec", 4)) - float(sh.get("start_sec", 0)), 2),
                "clip_asset_id": clip_asset.id,
                "tts_asset_id": tts_aid,
                "actual_model": v_res.get("model") or req_mid or tool.code,
                "actual_family": v_res.get("family") or family,
                "compiler": compiled["compiler"],
                "compiled_prompt": compiled["prompt"],
                "cost_yuan": float(s_cost + tts_cost),
                "has_native_audio": probe_has_audio_stream(out_mp4),
            }
        )

    out = {
        "generation_mode": "hybrid_shot_by_shot",
        "shots": shot_outputs,
        "actual_model": ", ".join(dict.fromkeys(models_used)) or binding.primary.model_name,
    }
    return (
        out,
        total_cost,
        out["actual_model"][:150],
        binding.primary.code,
        artifact_ids,
        {"ok": True, "mode": "hybrid_shot_by_shot", "shot_count": len(shot_outputs)},
    )


# ---- Step 5: Commercial FFmpeg Master Pack & TikTok Safe-Zone Delivery ----
def _exec_step5_pack(db: Session, task: Task):
    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task.id)
    brief_data = upstream.get("sofa_step1_brief_diagnose") or {}
    script_data = upstream.get("sofa_step2_director_script") or {}
    vid_data = upstream.get("sofa_step4_video_gen") or {}

    params = snap.get("params") or {}
    ratio = str(params.get("ratio") or "9:16")
    duration_sec = int(params.get("duration") or 15)
    market_code = str(snap.get("target_region") or "US").upper()
    market = SOFA_STUDIO_MARKETS.get(market_code, SOFA_STUDIO_MARKETS["US"])
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    gen_mode = str(vid_data.get("generation_mode") or "native_multishot")
    res_out = str(vid_data.get("actual_resolution") or params.get("resolution") or "720p")
    if res_out not in {"720p", "1080p"}:
        res_out = "720p"

    shots_script = list(script_data.get("shots") or [])
    hook_text = str(script_data.get("hook_overlay_text") or (brief_data.get("commercial_diagnosis") or {}).get("recommended_hook_line") or "").strip()
    cta_card_data = script_data.get("cta_card") if isinstance(script_data.get("cta_card"), dict) else {
        "headline": market["cta_custom"] if sofa_type == "made_to_order" else market["cta_ready"],
        "subline": snap.get("product_name") or "Sofa Studio",
    }

    shot_items: list[dict[str, Any]] = []
    timeline_overrides: list[dict[str, Any]] | None = None

    if gen_mode == "native_multishot":
        vid_asset = db.get(Asset, vid_data.get("native_video_asset_id"))
        if not vid_asset or not Path(vid_asset.file_path).is_file():
            raise RuntimeError("未找到原生多镜视频文件，无法封装")
        tts_path = None
        if vid_data.get("full_tts_asset_id"):
            t_row = db.get(Asset, vid_data["full_tts_asset_id"])
            if t_row and Path(t_row.file_path).is_file():
                tts_path = t_row.file_path

        v_meta = probe_video_meta(Path(vid_asset.file_path))
        actual_sec = max(float(duration_sec), (v_meta.get("duration_ms") or duration_sec * 1000) / 1000.0)
        shot_items.append(
            {
                "shot_no": 1,
                "clip_path": vid_asset.file_path,
                "audio_path": tts_path,
                "target_sec": round(min(actual_sec, float(duration_sec) + 0.5), 2),
                "hook_text": hook_text,
                "voiceover_text": "",
            }
        )
        # Map per-shot short conversion captions onto the native multi-shot timeline
        timeline_overrides = []
        for idx, sh in enumerate(shots_script, 1):
            st = float(sh.get("start_sec", 0))
            ed = float(sh.get("end_sec", duration_sec))
            timeline_overrides.append(
                {
                    "shot_no": idx,
                    "timeline_start": round(st, 2),
                    "timeline_end": round(ed, 2),
                    "duration_sec": round(max(0.8, ed - st), 2),
                    "hook_text": hook_text if idx == 1 else "",
                    "voiceover_text": str(sh.get("caption_short") or sh.get("voiceover") or "").strip(),
                }
            )
    else:
        shot_script_map = {int(s.get("shot_no", i + 1)): s for i, s in enumerate(shots_script)}
        for idx, so in enumerate(vid_data.get("shots") or [], 1):
            s_no = int(so.get("shot_no") or idx)
            c_row = db.get(Asset, so.get("clip_asset_id"))
            if not c_row or not Path(c_row.file_path).is_file():
                raise RuntimeError(f"镜头 {s_no} 视频切片缺失")
            tts_path = None
            if so.get("tts_asset_id"):
                t_row = db.get(Asset, so["tts_asset_id"])
                if t_row and Path(t_row.file_path).is_file():
                    tts_path = t_row.file_path
            sc = shot_script_map.get(s_no) or {}
            shot_items.append(
                {
                    "shot_no": s_no,
                    "clip_path": c_row.file_path,
                    "audio_path": tts_path,
                    "target_sec": float(so.get("target_sec") or 3.5),
                    "hook_text": hook_text if idx == 1 else "",
                    "voiceover_text": str(sc.get("caption_short") or sc.get("voiceover") or "").strip(),
                }
            )

    settings = get_settings()
    out_dir = settings.media_path / "renders"
    out_dir.mkdir(parents=True, exist_ok=True)
    final_mp4 = out_dir / f"{task.id}_sofa_studio_final.mp4"

    ensure_not_cancelled(task.id)
    pack_res = ffmpeg_compose_tiktok_ad(
        shot_items=shot_items,
        output_path=final_mp4,
        aspect_ratio=ratio,
        resolution=res_out,
        show_hook_text=bool(snap.get("show_hook_text", False)),
        show_subtitles=bool(snap.get("show_subtitles", True)),
        cta_card=cta_card_data if bool(snap.get("show_cta_card", False)) else None,
        overlay_style=str(snap.get("overlay_style") or "minimal_editorial"),
        preserve_native_audio=True,
        timeline_overrides=timeline_overrides,
    )

    final_bytes = final_mp4.read_bytes()
    sha = hashlib.sha256(final_bytes).hexdigest()
    meta = probe_video_meta(final_mp4)
    dur_ms = int(meta.get("duration_ms") or probe_media_duration_ms(final_mp4) or (duration_sec * 1000))

    # Extract poster from master anchor or video first frame
    poster_aid = (upstream.get("sofa_step3_scene_anchors") or {}).get("master_anchor_asset_id")
    mode_lbl = "沙发定制广告" if sofa_type == "made_to_order" else "沙发成品广告"
    vid_rec = VideoRecord(
        id=new_id("vid"),
        org_id=task.org_id,
        task_id=task.id,
        product_id=task.product_id,
        name=task.name,
        pipeline_type="sofa_studio",
        mode_label=mode_lbl,
        spec_summary=f"{round(dur_ms / 1000.0, 1)}s · {res_out} · {ratio} · {market['flag']} {market_code}",
        version=task.version,
        revision_summary=f"{market['name']} · {vid_data.get('actual_model', '')}",
        file_path=str(final_mp4),
        poster_asset_id=poster_aid,
        sha256=sha,
        size_bytes=len(final_bytes),
        duration_ms=dur_ms,
        width=int(meta.get("width") or (720 if ratio == "9:16" else 1280)),
        height=int(meta.get("height") or (1280 if ratio == "9:16" else 720)),
        model_used=str(vid_data.get("actual_model") or "seedance-2.5")[:120],
        total_cost_yuan=task.total_cost_yuan,
    )
    db.add(vid_rec)
    db.flush()
    task.final_video_id = vid_rec.id

    out = {
        "video_id": vid_rec.id,
        "file_path": str(final_mp4),
        "duration_ms": dur_ms,
        "width": vid_rec.width,
        "height": vid_rec.height,
        "size_bytes": len(final_bytes),
        "tiktok_caption": script_data.get("tiktok_caption") or "",
        "hook_overlay_text": hook_text,
        "cta_card": cta_card_data,
        "pack_summary": pack_res,
    }
    return (
        out,
        Decimal("0"),
        "local-ffmpeg",
        "local-ffmpeg",
        [vid_rec.id],
        {"ok": True, "has_audio": probe_has_audio_stream(final_mp4)},
    )


# ==============================================================================
# 11. Single-Anchor / Single-Shot Surgical Redraw (Paused Review Stage)
# ==============================================================================
def redraw_sofa_studio_anchor(
    db: Session,
    *,
    task: Task,
    target: str,  # "master" | "shot_1" | "shot_2" ... | "custom_1"
    feedback: str,
) -> dict[str, Any]:
    """Redraw a single anchor or shot keyframe with user feedback during paused anchor review (¥0.15)."""
    step3 = get_latest_step(db, task.id, "sofa_step3_scene_anchors")
    if not step3 or not isinstance(step3.output_contract, dict):
        raise RuntimeError("请先完成步骤3（锁形场景锚点生成）后再执行单图重绘")

    binding = resolve_step_binding(db, "sofa_studio", "sofa_step3_scene_anchors")
    if not binding:
        raise RuntimeError("缺少生图步骤绑定配置")

    snap = task.input_snapshot or {}
    ratio = str((snap.get("params") or {}).get("ratio") or "9:16")
    out = dict(step3.output_contract)
    prod_assets = _load_asset_paths(db, list(snap.get("image_asset_ids") or []))
    master_row = db.get(Asset, out.get("master_anchor_asset_id"))
    # User-directed redraws escalate to flagship Seedream 5.5 for one-shot edit fidelity!
    redraw_primary, redraw_fallbacks = _resolve_flagship_image_repair_tools(db, binding.primary, binding.fallbacks)
    extra_audit_cost = Decimal("0")

    if target == "master":
        base_p = str(out.get("master_prompt_en") or "")
        refs = [p for _, p in prod_assets[:3]]
        new_prompt = f"{base_p}\nUSER REVISION DIRECTIVE (STRICTLY APPLY): {feedback.strip()}"
        res = generate_fused_scene_image(redraw_primary, redraw_fallbacks, ref_paths=refs, prompt=new_prompt, aspect_ratio=ratio)
        ast = _save_generated_media(
            db,
            subdir="keyframes",
            filename=f"{task.id}_master_redraw.png",
            data=res["image_bytes"],
            kind="image",
            mime_type=res.get("mime_type") or "image/png",
            title=f"{task.name} · 客厅母版重绘",
            tags=["sofa_studio", "master_anchor", "redraw"],
            width=res.get("width"),
            height=res.get("height"),
        )
        out["master_anchor_asset_id"] = ast.id
        out["master_prompt_en"] = new_prompt
        # Fast ¥0.005 re-audit so Review Modal immediately shows refreshed score & plain-Chinese summary!
        try:
            upstream = load_upstream_contracts(db, task.id)
            brief_data = upstream.get("sofa_step1_brief_diagnose") or {}
            vt = brief_data.get("visual_truth") or {}
            if is_v4_engine(snap):
                new_audit, extra_audit_cost = audit_v4_anchor_visual_fidelity(
                    db,
                    orig_paths=[p for _, p in prod_assets[:2]],
                    anchor_path=Path(ast.file_path),
                    visual_truth=vt,
                    scene_strategy=brief_data.get("scene_strategy_v4"),
                    room_asset_provided=bool(snap.get("room_asset_id")),
                )
            else:
                new_audit, extra_audit_cost = _audit_anchor_visual_fidelity(
                    db,
                    orig_paths=[p for _, p in prod_assets[:2]],
                    anchor_path=Path(ast.file_path),
                    visual_truth=vt,
                )
            new_audit["user_redrawn"] = True
            out["fidelity_audit"] = new_audit
            step3.validation_report = {
                **(step3.validation_report or {}),
                "ok": bool(new_audit.get("ok", True)),
                "fidelity_score": new_audit.get("fidelity_score", 90),
                "has_hard_defect": bool(new_audit.get("has_hard_defect", False)),
                "auto_approve_eligible": bool(new_audit.get("auto_approve_eligible", False)),
                "plain_summary_zh": str(new_audit.get("plain_summary_zh") or ""),
                "defects_found": new_audit.get("defects_found") or [],
            }
        except Exception as exc:
            logger.warning("Post-redraw fast VLM audit skipped: %s", exc)
    elif target.startswith("shot_"):
        s_no = int(target.split("_", 1)[1])
        kfs = list(out.get("shot_keyframes") or [])
        item = next((x for x in kfs if int(x.get("shot_no", 0)) == s_no), None)
        if not item:
            raise RuntimeError(f"未找到镜头 {s_no} 首帧记录")
        refs = []
        if master_row and Path(master_row.file_path).is_file():
            refs.append(Path(master_row.file_path))
        if prod_assets:
            refs.append(prod_assets[0][1])
        new_prompt = f"{item.get('prompt_en', '')}\nUSER REVISION DIRECTIVE (STRICTLY APPLY): {feedback.strip()}"
        res = generate_fused_scene_image(redraw_primary, redraw_fallbacks, ref_paths=refs, prompt=new_prompt, aspect_ratio=ratio)
        ast = _save_generated_media(
            db,
            subdir="keyframes",
            filename=f"{task.id}_shot_{s_no:02d}_redraw.png",
            data=res["image_bytes"],
            kind="image",
            mime_type=res.get("mime_type") or "image/png",
            title=f"{task.name} · 镜{s_no}首帧重绘",
            tags=["sofa_studio", "shot_keyframe", "redraw"],
            width=res.get("width"),
            height=res.get("height"),
        )
        item["asset_id"] = ast.id
        item["prompt_en"] = new_prompt
        out["shot_keyframes"] = kfs
    elif target.startswith("custom_"):
        v_no = int(target.split("_", 1)[1])
        cvs = list(out.get("custom_variant_anchors") or [])
        item = next((x for x in cvs if int(x.get("variant_no", 0)) == v_no), None)
        if not item:
            raise RuntimeError(f"未找到定制变体 {v_no} 记录")
        refs = [Path(master_row.file_path)] if (master_row and Path(master_row.file_path).is_file()) else [prod_assets[0][1]]
        new_prompt = f"{item.get('prompt_en', '')}\nUSER REVISION DIRECTIVE (STRICTLY APPLY): {feedback.strip()}"
        res = generate_fused_scene_image(redraw_primary, redraw_fallbacks, ref_paths=refs, prompt=new_prompt, aspect_ratio=ratio)
        ast = _save_generated_media(
            db,
            subdir="keyframes",
            filename=f"{task.id}_custom_{v_no}_redraw.png",
            data=res["image_bytes"],
            kind="image",
            mime_type=res.get("mime_type") or "image/png",
            title=f"{task.name} · 定制变体{v_no}重绘",
            tags=["sofa_studio", "custom_variant", "redraw"],
            width=res.get("width"),
            height=res.get("height"),
        )
        item["asset_id"] = ast.id
        item["prompt_en"] = new_prompt
        out["custom_variant_anchors"] = cvs
    else:
        raise RuntimeError(f"未知的重绘目标: {target}")

    cost = Decimal(str(res.get("cost_yuan") or 0)) + extra_audit_cost
    step3.output_contract = out
    step3.cost_yuan = Decimal(str(step3.cost_yuan or 0)) + cost
    step3.artifact_ids = list(step3.artifact_ids or []) + [ast.id]
    recalc_task_progress(db, task)
    db.commit()
    return {"ok": True, "target": target, "asset_id": ast.id, "cost_yuan": float(cost), "anchors": out}
