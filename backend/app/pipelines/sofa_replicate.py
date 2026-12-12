"""Pipeline C (V3): 通用商业家居/沙发爆款视频复刻引擎（全风格适配 · 多模型智能编译 · 防穿帮 QA 门禁 · 原生音画优先）.
核心架构：
- rep_step0_deconstruct: FFmpeg 真实切镜检测 + 16kHz 音轨抽提 + 5维全风格指纹解构（叙事母版/音频策略/人物协议/原片场景氛围/贴字风格）
- rep_step1_sofa_market: 视觉事实优先的商品数字档案（实物图覆盖脏表单，严格拆分刚体锁定 vs 柔体物理 + 承托物 + 脏图去污清单 + 场景策略）
- rep_step2_script: 全身物理锚定 + 四段式交互闭环 + 声音与口型绑定 + 确定性 Pre-Render QA 终检门禁（防穿帮/防冲突/防超拍）
- rep_step3_keyframe_fusion: 干净母版场景锚点（0假手污染）+ 按需干净分镜首帧（仅 aligned_start_pose 才含起始人物姿态，支持 paused 定妆确认）
- rep_step4_shot_video_tts: Model-Aware 多模型智能编译（Seedance 2.5/2.0 原生多镜一体+原生音画优先；MAGI-2 空镜/微距路由；WAN 精简单镜指令）+ 逐镜断点落盘 + 实拍混剪
- rep_step5_edit_pack: 统一商业包装器（无论原生多镜还是逐镜精剪，100%保留有效原生音轨+响度归一+防重叠短句字幕与独立尾帧 CTA）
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
from app.models.entities import Asset, Task, TaskStep, VideoRecord, new_id, utc_now
from app.pipelines.contracts import (
    ensure_not_cancelled,
    get_latest_step,
    is_task_cancelled,
    load_upstream_contracts,
    recalc_task_progress,
)
from app.providers.image_client import generate_fused_scene_image
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import (
    detect_video_scenes,
    extract_audio_track,
    extract_frame_at_timestamp,
    ffmpeg_compose_tiktok_ad,
    ffmpeg_compose_video,
    probe_has_audio_stream,
    probe_media_duration_ms,
    probe_video_meta,
    remove_background,
)
from app.providers.registry import get_default_tool_by_category, resolve_step_binding
from app.providers.tts_client import synthesize_tts
from app.providers.video_factory import build_video_client

logger = logging.getLogger(__name__)

# Built-in Regional Sofa Cultural & Conversion Intelligence Matrix
SOFA_MARKET_PLAYBOOK: dict[str, dict[str, Any]] = {
    "US": {
        "flag": "🇺🇸",
        "name": "北美市场 (US / CA)",
        "units": "inch / ft",
        "default_language": "英文",
        "living_room_aesthetic": "Architectural open-concept bright American suburban living room, warm wide-plank white oak floor, textured cream wool rug, sunlit floor-to-ceiling windows, soft afternoon daylight",
        "typical_family": "Young American household with kids and a golden retriever or cat, valuing real-life durability and cloud-deep comfort",
        "key_pain_points": [
            "Pet-friendly claw & scratch resistance",
            "Spill-proof & machine washable covers",
            "Modular reconfiguration for moving",
            "Narrow apartment doorway delivery (compression box)",
            "Deep sink-in cloud comfort",
        ],
        "tone": "Direct, authentic TikTok UGC conversational hook with immediate visual shock/relief proof",
        "cta_style": "Tap the orange cart / Order 12 free fabric swatches today",
        "avoid": "Overly stiff showroom formality, plastic sheen, or unverified medical posture claims",
    },
    "UK": {
        "flag": "🇬🇧",
        "name": "英国市场 (UK)",
        "units": "cm / ft",
        "default_language": "英文",
        "living_room_aesthetic": "Refined British terraced townhouse lounge, warm oak floorboards, soft sage or warm-white paneled wall, bay window diffused daylight, cozy understated elegance",
        "typical_family": "Design-aware UK household valuing cozy evening comfort, easy narrow-hallway delivery, and stain-resistant fabrics",
        "key_pain_points": [
            "Narrow Victorian hallway & doorway access",
            "Tea/coffee spill resistance & easy wipe-clean",
            "Cozy deep seating for rainy evenings",
            "Pet-friendly durable weave",
        ],
        "tone": "Warm, understated British everyday storytelling with tactile real-life proof",
        "cta_style": "Explore sizes & request complimentary fabric swatches",
        "avoid": "Loud aggressive shouting or overly artificial showroom lighting",
    },
    "EU": {
        "flag": "🇪🇺",
        "name": "欧陆北欧 (DE / FR / Nordic)",
        "units": "cm / m",
        "default_language": "英文",
        "living_room_aesthetic": "Editorial minimalist European apartment, herringbone oak parquet, muted warm-white plaster walls, linen curtains, soft diffused natural daylight, refined architectural calm",
        "typical_family": "Design-conscious European couple prioritizing craftsmanship, tactile eco-certified fabric, and narrow staircase access",
        "key_pain_points": [
            "Narrow European staircase/door access",
            "Martindale rub durability & FSC solid wood frame",
            "Eco-certified stain-resistant fabric",
            "Multi-year warranty & craftsmanship",
        ],
        "tone": "Understated, tactile, craftsmanship-driven trust without loud shouting",
        "cta_style": "Explore custom sizes & request complimentary fabric samples",
        "avoid": "Loud aggressive discount yelling or cheap glossy artificial lighting",
    },
    "ME": {
        "flag": "🇦🇪",
        "name": "中东市场 (UAE / SA)",
        "units": "cm / m",
        "default_language": "英文",
        "living_room_aesthetic": "Spacious luxury villa Majlis living room, polished warm travertine/marble floor, subtle brushed-brass and cream accents, grand L/U-shaped hospitality seating, warm architectural lighting",
        "typical_family": "Extended family hosting guests in a generous formal-meets-comfort luxury space",
        "key_pain_points": [
            "Large family gathering seating capacity",
            "Bespoke custom dimensions & velvet/leather luxury finishes",
            "Stain-resistant hospitality fabrics (Arabic coffee / tea proof)",
            "Fast custom delivery & white-glove presence",
        ],
        "tone": "Elevated hospitality, prestige craftsmanship, generous customizability",
        "cta_style": "Customize your exact Majlis dimensions — direct from factory",
        "avoid": "Cramped spaces, alcohol/wine props, or immodest styling",
    },
    "JP": {
        "flag": "🇯🇵",
        "name": "日本市场 (JP)",
        "units": "cm",
        "default_language": "日文",
        "living_room_aesthetic": "Serene Muji-inspired modern compact Japanese apartment, pale ash wood floor, tidy warm minimalism, sheer white curtain sunlight, calm balanced framing",
        "typical_family": "Compact urban Japanese household seeking calm tactile comfort, easy cleaning, and neat space-saving proportions",
        "key_pain_points": [
            "Compact proportion fit & narrow doorway delivery",
            "Easy cleaning & breathable skin-friendly fabric",
            "Quiet, soft-rebound everyday comfort",
        ],
        "tone": "Calm, practical ASMR tactile lifestyle story",
        "cta_style": "Check compact size options & easy doorway delivery",
        "avoid": "Oversized bulky framing or loud shouting tone",
    },
    "KR": {
        "flag": "🇰🇷",
        "name": "韩国市场 (KR)",
        "units": "cm",
        "default_language": "英文",
        "living_room_aesthetic": "Bright clean Seoul modern apartment, warm cream-white walls, light oak flooring, soft sheer curtain daylight, sleek curated aesthetic",
        "typical_family": "Style-forward Korean urban household valuing clean photogenic aesthetics, easy-clean fabric, and soft ergonomic support",
        "key_pain_points": [
            "Wipe-clean stain-resistant matte fabric",
            "Clean modern silhouette & color fidelity",
            "High-resilience cushion that holds shape",
        ],
        "tone": "Clean, aesthetic lifestyle vlog style with crisp close-up texture proof",
        "cta_style": "See colors & custom dimensions below",
        "avoid": "Cluttered dark interiors or dated ornate styling",
    },
    "AU": {
        "flag": "🇦🇺",
        "name": "澳洲市场 (AU / NZ)",
        "units": "cm / m",
        "default_language": "英文",
        "living_room_aesthetic": "Airy sunlit Australian coastal-modern indoor-outdoor living space, warm timber floor, abundant natural sunlight, relaxed coastal neutral tones",
        "typical_family": "Relaxed Australian family with pets enjoying indoor-outdoor living and durable easy-care fabrics",
        "key_pain_points": [
            "Sun-friendly breathable durable fabric",
            "Pet & kid spill-proof easy maintenance",
            "Relaxed deep lounging comfort",
        ],
        "tone": "Laid-back, sunny, genuine everyday lifestyle proof",
        "cta_style": "Tap below to explore fabrics & fast delivery",
        "avoid": "Stiff dark formal rooms or heavy winter aesthetics",
    },
    "SEA": {
        "flag": "🇸🇬",
        "name": "东南亚市场 (SG / MY / TH)",
        "units": "cm / ft",
        "default_language": "英文",
        "living_room_aesthetic": "Bright modern tropical condo living room, airy sheer daylight, cool-touch textiles, sleek light porcelain floor, indoor tropical greenery",
        "typical_family": "Modern condo residents looking for breathable cooling fabric and direct factory value",
        "key_pain_points": [
            "Breathable cooling fabric in humid climate",
            "Anti-mold / wipe-clean tech fabric",
            "High value direct-from-factory pricing",
        ],
        "tone": "Energetic, practical comparison & instant value clarity",
        "cta_style": "Factory-direct value — tap below for instant color options",
        "avoid": "Heavy winter wool visuals",
    },
}

# Built-in Proven TikTok Sofa Viral Blueprints (used when user has no reference MP4)
SOFA_VIRAL_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "bp_spill_wipe": {
        "id": "bp_spill_wipe",
        "name": "☕ 浅色沙发泼咖啡强反差（防污防猫抓通用爆款）",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "hook_formula": "0-3s 浅米白沙发被泼深色咖啡制造心疼反差 → 1 秒纸巾擦净无痕 → 坐感深回弹 + 客厅全景促单",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(macro_proof 微距特写)：深色冰美式/红酒直接洒在浅色沙发表面形成滚落水珠，纸巾一抹干净零残留（最强视觉止滑钩子）；"
            "3.2-7.5s 镜头2(human_interaction 中景实测)：手掌深按坐垫展示高密度云朵慢回弹与耐磨面料纹理；"
            "7.5-11.5s 镜头3(space_dolly 全景滑轨)：阳光客厅整体氛围、高级质感与尺寸/模块化适配；"
            "11.5-15.0s 镜头4(space_dolly 结尾促单)：慢拉全景配色卡/现货福利与行动号召。"
        ),
    },
    "bp_custom_fit": {
        "id": "bp_custom_fit",
        "name": "📐 成品留缝积灰 vs 定制严丝合缝（定制沙发高转化王牌）",
        "sofa_types": ["made_to_order"],
        "hook_formula": "0-3s 痛点直击：普通成品沙发尺寸尴尬留死角 → 镜头一转定制款严丝合缝贴合客厅 → 色卡微距 + 免费寄样 CTA",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(space_dolly 痛点引入)：45度视角呈现目标沙发严丝合缝嵌进客厅墙面，消除成品留缝尴尬；"
            "3.2-7.5s 镜头2(space_dolly 空间滑轨)：平滑横向推镜展示 L/U 型比例与左右贵妃位定制贴合；"
            "7.5-11.5s 镜头3(macro_proof 面料微距)：手指轻抚科技布/雪尼尔高定织物纹理与饱满缝线；"
            "11.5-15.0s 镜头4(space_dolly 信任促单)：工厂直出无中间商，免费领取12色面料小样。"
        ),
    },
    "bp_compression_unbox": {
        "id": "bp_compression_unbox",
        "name": "📦 真空压缩箱进窄门奇观开箱（成品跨境爆量结构）",
        "sofa_types": ["ready_to_ship"],
        "hook_formula": "0-3s 奇观钩子：大云朵沙发竟然能从窄公寓门轻松入户 → 饱满舒展无需工具 → 扑躺回弹实测 + 现货速发",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(human_interaction 奇观开场)：近景展示厚实云朵坐垫在阳光客厅瞬间饱满回弹的震撼视觉；"
            "3.2-7.5s 镜头2(human_interaction 舒适实测)：手掌深按展示高回弹包裹感与零工具轻松摆放；"
            "7.5-11.5s 镜头3(macro_proof 细节背书)：防污面料微距水珠滚落与拉链可拆洗细节；"
            "11.5-15.0s 镜头4(space_dolly 现货促单)：明亮客厅全景 + 现货包邮免搬楼烦恼。"
        ),
    },
    "bp_modular_cloud": {
        "id": "bp_modular_cloud",
        "name": "🧩 云朵模块化一秒变床 + 宠物友好（家庭种草爆款）",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "hook_formula": "0-3s 形态变化：模块化轻松拼出超大观影床 → 宠物友好耐磨实测 → 阳光客厅氛围 + 组合优惠",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(space_dolly 形态哇塞)：宽大深坐模块化组合呈现影院级大卧床视觉冲击；"
            "3.2-7.5s 镜头2(human_interaction 触感实测)：手掌轻抚耐磨猫抓布并用力按压展现厚实慢回弹；"
            "7.5-11.5s 镜头3(macro_proof 防污实测)：液体水珠在织物表面自然滑落不渗透；"
            "11.5-15.0s 镜头4(space_dolly 促单收尾)：全景阳光氛围 + 多模块自由搭配优惠。"
        ),
    },
}

# Universal Cross-Border Viral Blueprints (used by generic `video_replicate` when user picks a built-in template)
GENERIC_VIRAL_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "bp_gen_pain_proof": {
        "id": "bp_gen_pain_proof",
        "name": "痛点反差实测",
        "tag": "全品类通杀",
        "hook_formula": "0–3s 强痛点反差抓停 → 直观实测验证 → 核心材质/结构特写 → 场景收尾促单",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(macro_proof 痛点反差开场)：近景高反差展示日常痛点瞬间被目标商品轻松解决的直观结果（最强前3秒视觉止滑钩子）；"
            "3.2-7.5s 镜头2(human_interaction 实操验证)：自然单手或双手上镜实测目标商品核心功能与真实物理反馈；"
            "7.5-11.5s 镜头3(macro_proof 品质细节特写)：慢推微距突出工艺质感、核心配料/材质或精致细节建立信任；"
            "11.5-15.0s 镜头4(space_dolly 氛围促单)：完整商品置于最契合该品类的真实商业生活场景中，干净稳态收尾引导下单。"
        ),
    },
    "bp_gen_unbox_closeup": {
        "id": "bp_gen_unbox_closeup",
        "name": "开箱质感特写",
        "tag": "食品 / 美妆 / 礼盒",
        "hook_formula": "0–3s 高颜值开箱/拆封高光 → 质地与细节微距 → 真实使用享受 → 礼遇促单",
        "default_duration": 15,
        "notes": (
            "0.0-3.5s 镜头1(human_interaction 质感开箱)：自然光线桌面场景下优雅展示/打开商品主外观，第一眼建立高级感；"
            "3.5-7.5s 镜头2(macro_proof 质地微距)：特写拉近展示商品核心质地、色泽、光泽或精工细节（零变形锁死原外观）；"
            "7.5-11.5s 镜头3(human_interaction 真实体验)：人物自然享用、涂抹或上手使用，传递轻松愉悦的真实满足感；"
            "11.5-15.0s 镜头4(space_dolly 品牌定格)：商品主体稳态定格搭配自然光影氛围与简洁行动号召。"
        ),
    },
    "bp_gen_before_after": {
        "id": "bp_gen_before_after",
        "name": "效果前后对比",
        "tag": "个护 / 3C / 日用",
        "hook_formula": "0–3s 直观效果对比反差 → 关键原理与细节 → 真实体验反馈 → 立即下单",
        "default_duration": 15,
        "notes": (
            "0.0-3.2s 镜头1(macro_proof 结果先行)：先呈现使用后的清爽/高效/高颜值完成态与细节对比，瞬间抓住目标买家；"
            "3.2-7.5s 镜头2(macro_proof 核心卖点拆解)：特写镜头围绕商品关键结构、接口、质地或材质做清晰展示；"
            "7.5-11.5s 镜头3(human_interaction 日常场景实拍)：真实自然的使用互动镜头，证明操作省心易用；"
            "11.5-15.0s 镜头4(space_dolly 转化收尾)：整洁商业场景全景展示商品与核心卖点总结。"
        ),
    },
    "bp_gen_lifestyle_ugc": {
        "id": "bp_gen_lifestyle_ugc",
        "name": "真实生活种草",
        "tag": "UGC 原生感",
        "hook_formula": "0–3s 随手生活化开场 → 自然上手互动体验 → 核心卖点沉浸展示 → 温和种草",
        "default_duration": 15,
        "notes": (
            "0.0-3.5s 镜头1(ugc_talking 生活开场)：贴近真实买家的自然日常光线与视角，毫无硬广感地引出目标商品；"
            "3.5-7.5s 镜头2(human_interaction 上手互动)：真实手持、轻触或日常使用演示，突出好用与贴心设计；"
            "7.5-11.5s 镜头3(macro_proof 细节背书)：近景展现扎实做工、真材实料与细节品质；"
            "11.5-15.0s 镜头4(space_dolly 种草收尾)：自然生活场景里的美好瞬间定格，引导点击了解。"
        ),
    },
}

# Universal TikTok Hook Remix Variants (non-sofa)
GENERIC_HOOK_VARIANTS: list[tuple[str, str]] = [
    ("痛点反差开头", "前 3 秒用目标品类最戳痛点的强烈使用前后反差或直击提问瞬间留住手指"),
    ("质感微距高光开头", "前 3 秒直接给商品最有诱惑力的材质、光泽、质地或开箱微距高光镜头"),
    ("实测结果前置开头", "前 3 秒把最终高光使用效果前置呈现，立刻建立真实可信的购买欲望"),
]

# Category-Agnostic Human Presence Rules (ZERO sofa/backrest/cushion bias!)
GENERIC_HUMAN_PRESENCE_RULES: dict[str, str] = {
    "auto_match_ref": (
        "Dynamically match the reference video's talent presence: if the reference video features a person demonstrating/using/speaking, "
        "feature a fresh natural local resident (distinct original face for copyright safety); if hands-only, use clean hands-only interaction; "
        "if pure product showcase, zero humans."
    ),
    "hands_only": (
        "Hands-only tactile product interaction ONLY (camera framed tightly on hands + target product; NEVER depict disembodied torsos "
        "or awkward cropped heads; use one single hand or one left + one right hand of the same person entering naturally from frame edges "
        "with physically accurate grip, pouring, unboxing, applying, or tactile contact)."
    ),
    "local_talent": (
        "Consistent natural local resident matching the target region's demographics in tasteful cohesive attire contrasting cleanly with the product "
        "across ALL shots (fresh original face — NEVER clone the reference video's exact face). Keep full face and upper body naturally framed "
        "during personal demonstration, tasting, skincare application, or lifestyle usage. Only move lips when explicitly speaking on camera."
    ),
    "none": (
        "Pure editorial commercial product cinematography with zero humans — ultra-clean studio or natural lifestyle film with smooth single-axis "
        "camera motion and authentic micro-physics (natural daylight reflections, liquid sheen, gentle steam, fabric drape, crisp texture)."
    ),
}

# Sofa-specific TikTok Hook Remix Variants
SOFA_HOOK_VARIANTS: list[tuple[str, str]] = [
    ("泼污防抓强反差开头", "前 3 秒用浅色沙发泼咖啡/红酒水珠滚落并一纸擦净的极强视觉反差留住手指"),
    ("空间对比改造开头", "前 3 秒用高级阳光客厅严丝合缝贴合感与普通成品留缝痛点反问强抓眼球"),
    ("触感解压实测开头", "前 3 秒用超近景手掌深按云感坐垫慢回弹+耐磨纹理特写直接建信任"),
]

HUMAN_PRESENCE_RULES: dict[str, str] = {
    "auto_match_ref": (
        "Dynamically match the reference video's talent presence: if the reference video features a person relaxing/demonstrating/speaking, "
        "feature a fresh natural local resident (distinct face for copyright safety); if hands-only, use hands-only; if empty product showcase, zero humans."
    ),
    "hands_only": (
        "Hands-only tactile interaction ONLY (camera framed tightly on hands + product; NEVER depict a disembodied torso, "
        "headless shoulders, or a person leaning behind a chair/sofa backrest; hands enter naturally from frame edges with clear "
        "contact physics and immediate elastic rebound)."
    ),
    "local_talent": (
        "Consistent natural local resident matching the target region's demographics in casual cohesive attire across ALL shots "
        "(fresh original face — NEVER clone the reference video's exact face). STRICT FRONT-SEATING SPATIAL LOCK: whenever seated, "
        "the person is ALWAYS seated squarely ON the FRONT seat cushion facing forward/45-degree toward camera, hips on seat pad, "
        "back resting naturally against the FRONT surface of the backrest cushion, hands on armrests, legs/feet grounded naturally "
        "in front — NEVER standing, hovering, or appearing behind the backrest. When relaxing with eyes closed, mouth stays gently "
        "closed smiling while voiceover narrates off-camera; only move lips when explicitly speaking on camera."
    ),
    "none": (
        "Pure architectural / scenic product showcase with zero humans — ultra-clean film with single-axis subtle camera glide "
        "and natural micro-physics (daylight shift, fabric weave clarity, gentle breeze, water droplets)."
    ),
}

REP_STEP0_PROMPT = """你是全球顶级的跨境电商短视频「商业编导脑 + 导演/剪辑眼」全风格拉片专家。
你会收到对标爆款参考视频的真实 FFmpeg 切镜关键帧（以及可能附带的 16kHz 原视频音轨），或者内置爆款骨架描述。
请你**务必仔细观察每一张输入关键帧图片的真实画面内容**，把原视频的场景景色、人物出镜形态、切镜节奏与声音氛围完整拆透！

【核心规则】：
1. **100% 忠实还原真实视觉画面（严禁臆造或套用默认客厅！）**：
   - 先看清原视频画面里到底是在哪里拍的（户外湖边木栈桥、山林露台、庭院草坪、卧室、阳光客厅、还是暗调影棚？），以及画面里有没有真实人物（全身上镜试坐放松、真人口播、还是只有手部？）。
   - `ref_scene_vibe` 必须用具体、生动、可渲染的英文写出原片的真实**环境空间与光影氛围**（包括地面/甲板材质、护栏/墙面、窗外湖面/森林/城市天际线、阳光方向与色温、边几/绿植/咖啡杯等纯氛围小道具；**严禁**写入原片旧商品或其专属承托椅/旧沙发的颜色款式，避免与目标新商品的承托家具发生颜色冲突，同时剔除品牌 Logo 与水印）。
2. **准确标注人物出镜形态 `talent_mode_detected`**：
   - `local_talent`：只要原片任意镜头出现完整人物/人脸/坐姿放松/真人出镜体验，**一律标为 `local_talent`**，并在 `talent_action_arc` 里写明人物在各镜中的动作与情绪表情（如微笑闭眼享受、轻靠椅背等）；
   - `hands_only`：全片仅出现手部实操、无人物全身或人脸；
   - `none`：全片纯空镜、完全无人物无手部。
3. 严格遵守 `shot_budget`（最大镜头数），只保留 Hook / Proof / Experience / CTA 黄金转化节拍，总时长贴合 `target_duration_sec`。
4. 完整抽取 `style_blueprint`：
   - `narrative_archetype`: `ugc_talking_head` | `hands_on_proof` | `before_after_makeover` | `cinematic_aesthetic` | `asmr_sensory` | `skit_pain_twist`
   - `audio_strategy`: `native_vo_and_foley` | `native_asmr_foley` | `music_beat_sync`
   - `talent_mode_detected`: `local_talent` | `hands_only` | `none`
   - `talent_action_arc`: 原片人物出镜与情绪表现弧线（无人填 `none`）
   - `ref_scene_vibe`: 原片真实景色、背景地貌、自然光源方向与氛围细节（英文）
   - `recommended_overlay_style`: `none` | `minimal_editorial` | `tiktok_high_impact`
5. 自动判断 `audio_mode`（`voiceover_driven` 或 `asmr_visual_driven`），为每镜标注 `shot_routing_class`（`macro_proof` / `space_dolly` / `human_interaction` / `ugc_talking`）。

只输出单个严格 JSON 对象：
{
  "style_blueprint": {
    "narrative_archetype": "hands_on_proof",
    "audio_strategy": "native_vo_and_foley",
    "talent_mode_detected": "local_talent",
    "talent_action_arc": "Shot 1 hands adjust cushion on outdoor wooden chair; Shot 2 smiling relaxed person leans back comfortably enjoying golden hour by the lake; Shot 3 product detail close-up",
    "ref_scene_vibe": "Serene outdoor lakeside wooden deck at golden hour, weathered warm wood planks and deck railing, calm shimmering lake and misty pine forest across the water, warm golden sunlight from upper-right, ceramic coffee mug on small wooden side table",
    "recommended_overlay_style": "minimal_editorial"
  },
  "viral_dna": {
    "core_hook_formula": "前3秒留人公式（视觉奇观/痛点反差/解压触感/空间反差）",
    "hook_type": "spill_proof|space_makeover|custom_fit|compression_unbox|modular_transform|comfort_proof",
    "pacing_style": "节奏风格与推荐 BPM",
    "conversion_arc": "完整转化弧线（Hook -> Trust Proof -> Desire -> CTA）",
    "audio_mode": "voiceover_driven|asmr_visual_driven",
    "bgm_mood": "upbeat_ugc|warm_editorial|luxury_calm|asmr_minimal"
  },
  "audio_analysis": {
    "has_voiceover": true,
    "original_transcript_summary": "原片口播核心内容与语气总结（无口播则填无）",
    "key_sfx_cues": ["布料按压声", "环境轻风"]
  },
  "shots": [
    {
      "shot_no": 1,
      "start_sec": 0.0,
      "end_sec": 3.5,
      "shot_type": "微距特写|中景实测|全景空间|45度展陈",
      "shot_routing_class": "macro_proof|space_dolly|human_interaction|ugc_talking",
      "camera_motion": "固定机位|极缓推进|极缓横移|固定微距",
      "composition_blueprint": "Pure semantic photography composition: camera angle, focal length, framing, single light direction, subject placement",
      "visual_anchor": "画面第一视觉重心",
      "why_this_second_retains": "商业编导剖析：这一秒为什么让用户停下手指不划走",
      "why_this_shot_converts": "转化归因：这个镜头消除什么顾虑或触发什么下单欲",
      "audio_cue": "人声语气/触感ASMR/节奏音效",
      "subtitle_pattern": "字幕信息密度与安全区位置"
    }
  ]
}
"""

GENERIC_REP_STEP1_PROMPT = """你是全球跨境电商全品类视觉总监 + AI 视频防穿帮结构分析师（覆盖食品保健、美妆个护、3C 数码、厨卫小家电、服装配饰、家居日用、母婴宠物、户外轻奢等所有品类）。
结合上传的目标商品多角度实物图、场景策略（`scene_strategy`: `follow_ref_vibe` 复刻原片氛围 | `regional_localize` 按目标市场本土生活化 | `studio_clean` 极简商业影棚）及目标国家/区域市场特征，输出严谨的商品数字档案 JSON。

【视觉事实第一铁律（最高优先级）】：
1. **实物图永远覆盖冲突文字**：先仔细审视上传的所有商品图片！100% 以实物图中真实可见的商品品类、造型轮廓、包装文字位置、颜色主调、尺寸比例与配件为唯一真相，严禁脑补未出现的配件或套用不相关品类（如把小件商品硬放进客厅沙发场景）。
2. **刚体锁定 vs 柔体/动态物理明确拆分 + 区分可见面与隐藏面**：
   - `rigid_lock_parts`：写**正常正面/侧面/3/4 视角下真实可见**且绝不可变形增减的刚性结构（如瓶身/礼盒轮廓、机身金属按键、Logo/标签位置与配色、主色相防偏色、扣件与比例）；严禁把底面/内部隐藏细节塞进刚体锁定导致 AI 乱画或翻转商品。
   - `deformable_physics_parts`：允许真实自然物理动态的部位（如液体倾倒与光泽流动、膏体/精华涂抹延展、热气轻烟、织物自然垂坠、弹性材质微形变等；纯刚体商品写光影高光反射与微距质感变化）。
3. **逐图角色分拣、唯一主色锁定与脏图去污（直喂视频模型防串味核心）**：
   - 锁定唯一主视觉款 `primary_color_version` 及最清晰的正面主体图序号 `primary_image_index`（从 1 开始）；
   - 为每张上传图片输出 `image_roles`（角色、要保留的真实外观结构、必须剔除的污染项如电商促销字/水印/箭头/拼图边框/杂乱背景）；
   - 若商品需要自然放置平面或承托道具（如大理石台面、原木餐桌、梳妆台、极简托盘等），在 `support_object_needed` 中明确锁定唯一台面/道具；纯手持或独立落地品留空或简述。
4. **场景与品类 100% 契合铁律（严禁强行套用无关客厅！）**：
   - 当 `scene_strategy == "follow_ref_vibe"` 且输入含非空 `ref_scene_vibe` 时，**忠实保留原片的自然光影、氛围质感与环境基调**，并自然适配当前商品的真实体量与合理摆放面；
   - 当 `scene_strategy == "regional_localize"` 时，根据**当前商品真实品类 + 目标市场本土审美**设计最真实高转化的生活商业空间（如燕窝/食品用暖阳原木餐桌或精致早餐台、护肤品用晨光大理石洗漱台/梳妆台、3C 数码用极简北欧书桌、家电用现代开放式厨房台面、户外用品用自然庭院/露营光影）；
   - 当 `scene_strategy == "studio_clean"` 时，采用极简高级商业摄影棚软光与干净中性背景。
   - `master_scene_prompt_en` 严禁出现文字或水印。

只输出单个严格 JSON 对象：
{
  "product_category": "beauty_skincare|food_beverage|consumer_electronics|apparel_fashion|kitchen_dining|home_living|pet_supplies|outdoor_sports|mother_baby|jewelry_watch|general_product",
  "form_mismatch_note": "若表单文字与实物图存在偏差则写明修正说明，一致则留空",
  "primary_image_index": 1,
  "primary_color_version": "全片锁定的唯一商品主色与包装主视觉（严禁中途变色或换包装）",
  "image_roles": [
    {"index": 1, "role": "primary_product", "keep": "锁定正面轮廓、唯一主色、真实标签排版与核心比例", "exclude": "不带入促销文字、水印、尺寸线、拼图框与杂背景"}
  ],
  "product_identity": "基于实物图的唯一商品品类、造型、核心部件、材质与颜色精确描述（中英双语关键特征）",
  "support_object_needed": "自然摆放台面或必备承托物（如 warm sunlit travertine vanity / natural oak dining table），独立品留空",
  "material_and_tactile": "核心材质、表面光泽/哑光质感与真实触感描述",
  "dimension_and_scale_anchor": "真实体量大小与手掌/环境比例锚点（防止小商品被画得过大或过小）",
  "rigid_lock_parts": ["刚体锁死项1（精确轮廓/主色/关键部件不形变）", "刚体锁死项2"],
  "deformable_physics_parts": ["允许真实物理动态的部位（如液体流动/膏体质地/光影反光/织物微动）"],
  "dirty_image_isolation": ["剔除促销字与贴纸", "剔除杂背景与拼图边框"],
  "visual_lock_rules": ["核心视觉一致性规则1", "核心视觉一致性规则2"],
  "lighting_anchor_en": "Single consistent natural lighting direction, color temperature, and true neutral white balance",
  "natural_setting_en": "Authentic commercial environment matching this exact product category and scene_strategy (English, rich lighting & surface detail, ZERO unrelated furniture)",
  "master_scene_prompt_en": "Clean editorial commercial photograph placing the EXACT target product from the reference image into the exact natural_setting_en with realistic contact shadows and single soft daylight, ZERO people, ZERO hands, ZERO text, ZERO watermark",
  "market_cultural_fit": {
    "living_room_setting": "Mirror of natural_setting_en for unified downstream compatibility",
    "local_pain_points": ["目标市场买家最关心的3大痛点与买点"],
    "tone_of_voice": "地道本土口播语气与节奏风格"
  }
}
"""


REP_STEP1_PROMPT = """你是全球跨境家居与消费品视觉总监 + AI 视频防穿帮结构分析师。
结合上传的目标商品多角度实物图、业务模式（`ready_to_ship` 成品现货 vs `made_to_order` 定制）、场景策略（`scene_strategy`: `follow_ref_vibe` 复刻原片氛围 | `regional_localize` 按目标市场本土化 | `studio_clean` 极简影棚）及目标国家人文规则，输出严谨的商品数字档案 JSON。

【视觉事实第一铁律（最高优先级）】：
1. **实物图永远覆盖冲突文字**：先仔细审视上传的所有商品图片！若表单文字（例如残留的默认“280cm模块化沙发”示例文案）与实物图片明显不符（例如图片实际是摇椅坐垫、沙发套、单人扶手椅、脚凳、床垫或家居小件），**100% 以实物图中真实可见的商品品类、尺寸比例、颜色与配件为唯一真相**，并在 `form_mismatch_note` 中注明。
2. **刚体锁定 vs 柔体物理明确拆分 + 严格区分可见面与隐藏面**（防视频模型语义冲突与底面溢绘）：
   - `rigid_lock_parts`：只写**正常展示正面/侧面/3/4 视角下真实可见**且绝不可变形增减的刚性结构（如拉扣数量与排布、扶手/椅架轮廓、脚座样式、外露绑带/拉链位置、真实主色相防偏色）；**严禁**将朝下底面或背面隐藏特征（如底部防滑颗粒、底面拉链、内部海绵层）塞入 `rigid_lock_parts`（这些隐藏卖点仅写在 `product_identity` 或卖点中供口播/专用翻转镜使用，防止 AI 把底面特征误画到侧面或莫名翻转商品）；
   - `deformable_physics_parts`：受力时允许真实自然物理形变的柔性部位（如高回弹海绵下陷回弹、织物表面微褶皱、水珠滚落、绑带受力拉紧）。
3. **逐图角色分拣、唯一主色锁定与脏图去污（直喂视频模型防串味核心！）**：
   - 若多图含不同颜色/SKU 且用户未指定，锁定唯一售卖颜色 `primary_color_version` 及最清晰的正面主体图序号 `primary_image_index`（从 1 开始），其余他色图仅标为 `same_style_other_color`（严禁中途变色）；
   - 为每张上传图片输出 `image_roles`（角色、要保留的结构/材质、必须剔除的污染项如文字/水印/尺寸箭头/拼图边框/无关模特/杂背景）；
   - 若商品需要承托物（如椅垫配经典木摇椅、沙发套配对应沙发架），在 `support_object_needed` 中锁定唯一款式与朝向；独立商品留空。
4. **场景景色复刻铁律（严禁在 `follow_ref_vibe` 时擅自改成室内客厅！）**：
   - 当 `scene_strategy == "follow_ref_vibe"` 且输入包含非空 `ref_scene_vibe` 时：**`market_cultural_fit.living_room_setting`、`lighting_anchor_en` 和 `master_living_room_prompt_en` 必须 100% 忠实延续 `ref_scene_vibe` 的真实户外/室内景色、背景地貌（如湖面、松林、木栈桥护栏、黄金暖阳、边几咖啡杯等）与光影情绪**，绝不可把它替换成普通美式室内客厅！
   - 当 `scene_strategy == "regional_localize"` 时，采用目标市场本土客厅美学；当 `scene_strategy == "studio_clean"` 时，采用极简建筑影棚光影。
   - `master_living_room_prompt_en` 严禁出现文字或水印。

只输出单个严格 JSON 对象：
{
  "sofa_type": "ready_to_ship|made_to_order",
  "product_category": "full_sofa|chair_cushion|sofa_cover|accent_chair|home_furniture|home_decor|general_product",
  "form_mismatch_note": "若文字表单与实物图不符则写明修正说明，一致则留空",
  "primary_image_index": 1,
  "primary_color_version": "全片锁定的唯一商品主色（如 柔和米白色 warm beige，严禁中途变色）",
  "image_roles": [
    {"index": 1, "role": "primary_product", "keep": "锁定正面轮廓、唯一主色与核心部件比例", "exclude": "不带入原图文字、水印、尺寸线、拼图框、无关模特与背景"}
  ],
  "product_identity": "基于实物图的唯一商品款式、核心部件数量、轮廓、颜色与配件精确描述（中英双语关键特征）",
  "support_object_needed": "若商品需搭配固定承托物（如 classic wooden rocking chair）则精确描述，独立商品留空",
  "material_and_tactile": "面料/表面材质与真实哑光/光泽触感描述",
  "dimension_and_scale_anchor": "真实三维比例与环境占比锚点",
  "rigid_lock_parts": ["刚体锁死项1（如木椅架/拉扣6+4数量排布/颜色不偏蓝不惨白）", "刚体锁死项2"],
  "deformable_physics_parts": ["柔体允许自然物理形变项（如按压时海绵自然下陷与慢回弹/绑带受力拉直）"],
  "dirty_image_isolation": ["剔除原图中的中英文标注、尺寸线、水印、无关模特与背景"],
  "lighting_anchor_en": "Single physical daylight source direction and true-color lock (e.g. soft morning sunlight from upper-left window, neutral warm beige never washed out or bluish)",
  "customizable_dimensions": ["定制款写可定制维度/色卡；成品款写现货规格"],
  "master_living_room_prompt_en": "Editorial photography shot on 35mm lens placing the EXACT target product from the reference images in the chosen clean setting, matching exact silhouette, seams, tufts/details, straps, fabric weave and true color 100%, single natural daylight direction, realistic contact shadows, ZERO people, ZERO hands, ZERO text, ZERO watermark.",
  "market_cultural_fit": {
    "target_region": "",
    "living_room_setting": "符合当前场景策略与目标市场的空间材质、光线与色调规范",
    "localized_pain_points": ["本地高频痛点1", "痛点2", "痛点3"],
    "conversion_offers": ["核心转化卖点/履约优势"]
  },
  "visual_lock_rules": [
    "刚性结构锁死规则1",
    "真实色彩与材质纹理锁死规则2",
    "承托物/空间光源一致性锁死规则3"
  ]
}
"""

REP_STEP2_PROMPT = """你是全球顶级商业带货短视频「商业编导 + 电影级广告导演 + AI视频模型防穿帮工程师」。
严格复刻 `rep_step0` 的转化节奏与风格指纹，将主角彻底重构为 `rep_step1` 经实物图确认的真实商品，编写一份**可直接喂给 Seedance 2.5 / Seedance 2.0 / MAGI-2 且零穿帮、音画同步、显高级**的导演级分镜剧本！

【六大防穿帮与高级感铁律（必须 100% 遵守）】：
1. **固定机位优先 & 景别呼吸波**：
   - 人物/手部实操镜默认**固定机位**（靠真实动作与干净硬切带节奏，杜绝花哨360°复合运镜导致纹理融化）；仅纯空镜/微距材质镜允许单轴极缓微移。
   - 相邻两镜必变景别或角度（如中景全貌 → 近景按压 → 微距配件/纹理 → 中景情绪落幅），绝不平均分秒或同机位硬切。
2. **全身物理坐标先行、精确锁死手部数量 & 严禁同色穿模（重中之重！）**：
   - 无论景别多近，必须先写明人物/手部相对商品的绝对位置（**正前方 / 侧前方 / 右侧画外伸入**）与前后遮挡层级。
   - **手部数量精确铁律（严禁多手/4只手畸形！）**：凡涉及手部入画操作，必须显式写明单手还是同一人的双手（例如单手写 `One single right hand enters from the right edge`，双手写 `One left hand and one right hand (two hands total of the same person) enter naturally from the lower-front edges`），**绝对禁止**写模糊复数 `Hands enter from left and right`！
   - 当 `human_presence == "hands_only"` 时：**绝对禁止**出现“不露脸的肩膀/后背靠向椅背（shoulder/back lean into backrest）”或半截无头躯干！这类描述极易导致 AI 把人画到椅背后面穿帮！请将原片的“舒适体验镜”安全转译为 **100% 物理稳态镜头**（如：同一人的左右双掌从正前方慢压坐垫展示深陷回弹、单手近景抚过哑光面料与饱满拉扣、或双手从侧前方轻拉绑带展示稳固不滑）。
   - 当 `human_presence == "local_talent"` 时：**必须完整保留原片的人物情感代入与体验镜！**
     - 在顶层写出统一的 `talent_profile`（符合目标市场审美的自然本土人物形象与全片一致的休闲穿搭，全新面孔绝不克隆原片人脸）；
     - **服装与商品强对比避撞色铁律**：人物穿搭颜色必须与 `primary_color_version`（商品主色）形成清晰的明度或色相分隔（浅米/奶白商品配低饱和深色或莫兰迪色如鼠尾草绿、雾霾蓝、铁锈红、炭灰；深色/酒红/深棕商品配柔和奶白、燕麦色、浅灰蓝），**严禁服装与商品同色贴合**，避免人物边缘与商品糊化穿模；
     - 凡涉及坐/靠放松或真人露脸体验镜头，`video_motion_prompt` **必须明确写清正面露脸中景构图与坐标**（例如 `Medium portrait shot (45-degree front angle) showing the person's full face and upper body clearly in frame, seated squarely ON the FRONT seat cushion, hips on seat pad, back resting against the FRONT surface of the backrest, hands on armrests, legs naturally in front — NEVER behind the backrest`）；若人物闭眼微笑放松享受，明确写“保持清晰完整露脸与闭眼微笑，不张嘴，由画外温暖声线旁白”；仅在正面镜头说话时写“面朝镜头微笑开口，嘴随词段开合”。
   - 当 `human_presence == "none"` 时：全片零人物零手部，靠景色光影、微距材质与单一平滑推进展现高级感。
   - **景色忠实还原 & 承托物统一**：当 `scene_strategy == "follow_ref_vibe"` 时，每镜画面描述持续延续原片标志性环境与光线氛围（如湖面微光、落地窗城市天际线、黄金暖阳），但承托家具的款式与颜色必须 **100% 严格服从 Step 1 的 `support_object_needed` 与实物图**，绝不混入原片旧椅子的颜色！
3. **物理交互四段式闭环 & 刚柔分离**：
   - 每个交互动作写清：`起态 → 运动路径 → 前后遮挡层级 → 松手/定格稳态`。
   - **禁止自相矛盾**：写清“刚体部位（框架/拉扣数/颜色/绑带位置）锁定不变，柔体部位（海绵/织物）在受力处产生真实弹性下陷与自然回弹”。
4. **干净首帧原则 (`keyframe_mode`)**：
   - `clean_product_scene`（绝大多数动作/手部/空镜默认用这个！）：`scene_fusion_prompt_en` **严禁画入任何假手或人物**，只精确锁定该镜的干净机位、景别、商品与单一自然光源，让视频模型从 0 秒自然演进动作，避免首帧假手导致跳切穿帮！
   - `aligned_start_pose`：仅当镜头 0.0 秒必须以“人物已端坐就位”开场且 `human_presence == "local_talent"` 时使用，且必须保证首帧与 0.0 秒起始姿态 100% 同构。
5. **原生声画设计 & 严格语速控字（末镜为 CTA 留足呼吸感）**：
   - `voiceover_line` 用目标市场地道母语（非翻译腔），普通镜头严格控制在 `英文 <= duration_sec * 2.4 词` / `中文 <= duration_sec * 3.8 字`（日韩德西等按同等自然语速）；**最后一个镜头因为结尾要留出约 1.8 秒独立 CTA 卡片展示，口播必须更精炼（`英文 <= (duration_sec - 1.4) * 2.5 词` 且通常 ≤9 词，中文 ≤12 字）**，确保声音在 CTA 卡片出现前干脆说完不截词！若 `audio_strategy == "native_asmr_foley"` 且未强制口播，可留空。
   - 每镜明确 `sound_design`（`voice_profile` 统一声线描述、`on_camera_speaking` 是否露脸说话、`foley_cue` 真实操作细微音效如轻柔按压织物声/绑带摩擦声）。
   - 末镜最后 1 秒保持干净稳态，不突然追加新动作。
6. **落实全部定向要求**：若输入含 `diagnosis_fix_prompt` 或 `creative_requirements`，必须 100% 优先落实。

只输出单个严格 JSON 对象：
{
  "replication_strategy": "如何保留原片景色氛围、人物情绪与转化杠杆，基于实物图完成防穿帮本土化重构",
  "talent_profile": "若启用 local_talent，锁死全片唯一本土人物外观与整套穿搭（如 Warm natural American woman in her early 30s wearing a soft rust-knit cardigan and cream trousers, fresh original face）；纯手部或纯空镜填 none",
  "voice_profile": "Consistent native speaker voice profile (e.g. warm authentic American female UGC voice, natural outdoor/indoor acoustics, no harsh echo)",
  "acoustic_style": "Clean studio-clear voiceover + subtle realistic fabric/interaction foley + optional soft warm acoustic underscore (or pure ASMR foley if no VO)",
  "full_voiceover": "各镜口播拼接后的完整流畅全文",
  "shots": [
    {
      "shot_no": 1,
      "start_sec": 0.0,
      "end_sec": 3.5,
      "duration_sec": 3.5,
      "shot_routing_class": "macro_proof|space_dolly|human_interaction|ugc_talking",
      "keyframe_mode": "clean_product_scene|aligned_start_pose",
      "scene_fusion_prompt_en": "Keep the EXACT same clean setting, single light source, and EXACT target product from Reference 1. Camera framing: ... ZERO hands, ZERO people (unless aligned_start_pose), ZERO text, ZERO watermark.",
      "video_motion_prompt": "Fixed camera / single-axis slow push-in. Spatial anchor + 4-stage physical action (start -> path -> occlusion layer -> elastic rebound/steady state). Rigid lock on frame/tufts/straps/color; realistic soft-body foam compression on cushion. Single natural daylight direction. No text, no watermark.",
      "cut_ellipsis": "切出稳态描述，以及切至下一镜有意省略的过渡过程",
      "voiceover_line": "Native spoken line strictly within word budget",
      "sound_design": {
        "on_camera_speaking": false,
        "foley_cue": "Soft muted fabric compression sound, gentle ambient daylight stillness"
      },
      "on_screen_hook_text": "Punchy top hook (<=5 words)",
      "retention_check": "本镜留人点验证",
      "conversion_check": "本镜促单点验证"
    }
  ],
  "cta_card": {
    "headline": "Short punchy CTA headline (<=4 words)",
    "offer": "Core conversion offer (<=5 words)",
    "button": "Shop Now ↓"
  }
}
"""

REP_QA_FIX_PROMPT = """你是资深 AI 视频防穿帮质检修复导演。
下面这份分镜脚本未能通过自动化防穿帮 QA 门禁（`qa_issues` 列出了具体违背项）。
请你**只修复 `qa_issues` 指出的问题**，保持其余优质内容、镜头数量、商品实物事实和转化逻辑不变，返回修复后的完整同结构 JSON 对象（不要增删顶层键）。
特别注意：
- 若 `hands_only` 存在无头肩背/椅背后穿模风险，立即改为同一人左右双掌正面深压回弹或单手近景抚摸材质/拉绑带动作；
- 若出现模糊复数手部描述（如 `Hands enter from left and right` 易诱发 4 只手畸形），立即改为 `One single right hand` 或 `One left hand and one right hand (two hands total of the same person)`；
- 若存在刚体与柔体词冲突，明确区分刚体框架/拉扣锁形 vs 柔体海绵弹性下陷回弹；
- 若 `clean_product_scene` 首帧提示词里出现了手或人，移除手/人并加注 `ZERO hands, ZERO people`；
- 若 `talent_profile` 服装与商品主色同色系撞色，改为对比度清晰、高级的莫兰迪/深浅对比穿搭；
- 若口播超字（尤其末镜需为结尾 CTA 留白），精炼至自然舒适语速内，不丢核心卖点。
只输出单个严格 JSON 对象。"""


def _save_asset(
    db: Session,
    *,
    kind: str,
    filename: str,
    content_type: str,
    data: bytes,
    meta: dict[str, Any],
    category: str = "general",
    org_id: str | None = None,
) -> Asset:
    aid = new_id("asset")
    ext = Path(filename).suffix or ".bin"
    dest = get_settings().media_path / "generated" / f"{aid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    resolved_org_id = org_id
    resolved_user_id: str | None = None
    if resolved_org_id is None or resolved_user_id is None:
        from app.pipelines.contracts import get_current_task_id

        _tid = (meta or {}).get("task_id") if isinstance(meta, dict) else None
        _tid = _tid or get_current_task_id()
        if _tid:
            _t = db.get(Task, _tid)
            if _t:
                if resolved_org_id is None:
                    resolved_org_id = _t.org_id
                resolved_user_id = _t.user_id
    a = Asset(
        id=aid,
        org_id=resolved_org_id,
        created_by=resolved_user_id,
        kind=kind,
        title=Path(filename).stem[:180],
        category=category,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        file_path=str(dest),
        source_type="generated",
        meta=meta,
    )
    db.add(a)
    db.flush()
    return a


def _resolve_tts_lang(language: str, region_code: str) -> str:
    low = (language or "").lower()
    if "中" in language or low.startswith("zh"):
        return "zh"
    if "西" in language or low.startswith("es"):
        return "es"
    if "德" in language or low.startswith("de"):
        return "de"
    if "日" in language or low.startswith("ja") or region_code == "JP_KR":
        return "ja"
    return "en"


def _shot_budget_for_duration(duration: int) -> int:
    if duration <= 10:
        return 3
    if duration <= 18:
        return 4
    return 6


def _pick_shot_model_id(
    binding_params: dict[str, Any],
    routing_class: str,
    override_model: str | None,
    default_model: str,
) -> str:
    if override_model:
        return override_model
    routing_map = binding_params.get("shot_routing") or {}
    mapped = routing_map.get(routing_class)
    if isinstance(mapped, str) and mapped.strip():
        return mapped.strip()
    return default_model


def _detect_video_model_profile(model_id: str | None) -> dict[str, Any]:
    """Model-aware capability profile covering Seedance 2.5 / 2.0, MAGI-2, and lightweight fallback models."""
    m = (model_id or "").lower().strip()
    if any(k in m for k in ("z02g", "seedance-2.5", "seedance_25", "sd2.5", "t25a")):
        return {
            "family": "seedance_25",
            "native_audio": True,
            "native_multishot": True,
            "max_shots": 5,
            "prompt_style": "full_director_zh_en",
        }
    if any(k in m for k in ("n93c", "seedance-2.0", "seedance_20", "sd2.0")):
        return {
            "family": "seedance_20",
            "native_audio": True,
            "native_multishot": True,
            "max_shots": 4,
            "prompt_style": "streamlined_director",
        }
    if "magi" in m:
        return {
            "family": "magi_2",
            "native_audio": False,
            "native_multishot": False,
            "max_shots": 1,
            "prompt_style": "cinematic_spatial",
        }
    return {
        "family": "lightweight_fallback",
        "native_audio": True,
        "native_multishot": False,
        "max_shots": 1,
        "prompt_style": "concise_single_action_en",
    }


def _should_use_external_tts(audio_strategy: str, model_profile: dict[str, Any], voiceover_enabled: bool) -> bool:
    """
    Native Audio First policy:
    - Seedance 2.5/2.0 generate 100% synchronized native voiceover + foley directly from the video prompt.
    - External CosyVoice TTS is only called when explicitly requested (`external_tts_plus_native_bed`)
      OR when the target model does not support native voiceover (e.g., MAGI-2).
    """
    if not voiceover_enabled:
        return False
    strat = (audio_strategy or "auto").lower().strip()
    if strat in {"native_vo_and_foley", "native_asmr_foley", "music_beat_sync"}:
        return False
    if strat == "external_tts_plus_native_bed":
        return True
    # `auto`: prefer native audio on native-audio models; use external TTS on silent/spatial models like MAGI-2
    return not bool(model_profile.get("native_audio", True))


def _call_video_client(video_client: Any, db: Session, **kwargs: Any) -> dict[str, Any]:
    """Invoke Yingyue or Haomao video client safely, passing optional kwargs only if supported."""
    try:
        sig = inspect.signature(video_client.generate_video)
        params = sig.parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if not accepts_var_kw:
            kwargs = {k: v for k, v in kwargs.items() if k in params}
    except Exception:
        pass
    return video_client.generate_video(db, **kwargs)


_HANDS_ONLY_GLITCH_RE = re.compile(
    r"\b(shoulder|backrest\s+behind|behind\s+the\s+backrest|torso|person'?s\s+back|lean\s+heavily\s+into\s+the\s+.*backrest)\b",
    re.IGNORECASE,
)
_RIGID_CONFLICT_RE = re.compile(
    r"(fully\s+rigidly\s+locked\s+with\s+zero\s+morphing|cushion\s+.*rigidly\s+locked)",
    re.IGNORECASE,
)
_STATIC_HAND_INJECT_RE = re.compile(
    r"\b(hands?\s+pressing|person'?s\s+hands?|arms?\s+reaching|hands?\s+adjusting|human\s+hands?)\b",
    re.IGNORECASE,
)
_MULTI_HAND_AMBIGUOUS_RE = re.compile(
    r"\bhands\s+(?:enter|reach|come|appear|extend)\s+(?:in\s+)?from\s+(?:both\s+)?(?:the\s+)?left\s+and\s+(?:the\s+)?right\b",
    re.IGNORECASE,
)
_PERSON_VISIBLE_RE = re.compile(
    r"\b(woman|man|person|resident|model|host|she\s+sits|he\s+sits|she\s+leans|he\s+leans|she\s+closes|he\s+closes|"
    r"smiling|eyes\s+closed|full\s+face|upper\s+body|seated\s+squarely|seated\s+on)\b|人物|女性|男性|女主|出镜|露脸|闭眼微笑",
    re.IGNORECASE,
)
_UNDERSIDE_LOCK_RE = re.compile(
    r"\b(non-?slip\s+(?:dotted|bottom|base|underside)|bottom\s+(?:dots|dotted|texture|zipper)|underside)\b|底部防滑|底面颗粒",
    re.IGNORECASE,
)


def _shot_has_visible_person(shot: dict[str, Any], human_presence: str) -> bool:
    """Return True when this shot genuinely depicts a visible person/face (not pure hands-only or empty showcase)."""
    if human_presence != "local_talent":
        return False
    mp = str(shot.get("video_motion_prompt") or "")
    fp = str(shot.get("scene_fusion_prompt_en") or "")
    cls = str(shot.get("shot_routing_class") or "")
    if cls == "ugc_talking":
        return True
    if _PERSON_VISIBLE_RE.search(mp):
        return True
    if cls == "human_interaction" and _PERSON_VISIBLE_RE.search(fp) and not re.search(r"\b(hand|hands|fingers)\s+enter", mp, re.I):
        return True
    return False


def _audit_rep_script(
    out: dict[str, Any],
    *,
    duration: int,
    human_presence: str,
    language: str,
) -> list[dict[str, Any]]:
    """Deterministic Pre-Render QA Gate checking physics conflicts, multi-hand glitches, face visibility & pacing."""
    issues: list[dict[str, Any]] = []
    shots = out.get("shots") or []
    if not shots:
        return [{"severity": "critical", "shot_no": 0, "issue": "分镜列表为空"}]

    is_cjk_lang = any(k in (language or "") for k in ("中", "日", "韩")) or (language or "").lower().startswith(("zh", "ja", "ko"))
    total_dur = 0.0
    n_shots = len(shots)
    for idx, sh in enumerate(shots, 1):
        sno = int(sh.get("shot_no") or idx)
        dur = float(sh.get("duration_sec") or 0)
        total_dur += dur
        mp = str(sh.get("video_motion_prompt") or "")
        fp = str(sh.get("scene_fusion_prompt_en") or "")
        vo = str(sh.get("voiceover_line") or "").strip()
        kf_mode = str(sh.get("keyframe_mode") or "clean_product_scene")
        is_last = idx == n_shots

        # 1. Behind-backrest / disembodied torso glitch detector under hands_only
        if human_presence == "hands_only" and _HANDS_ONLY_GLITCH_RE.search(mp):
            issues.append({
                "severity": "critical",
                "shot_no": sno,
                "issue": "hands_only 模式下出现肩背/躯干倚靠椅背描述，极易导致 AI 将无头人物穿模画到椅背后面；必须改为正面双掌深压回弹或近景抚摸材质/拉绑带",
            })

        # 1b. Multi-hand deformity detector ("Hands enter from left and right" often spawns 4 hands!)
        if _MULTI_HAND_AMBIGUOUS_RE.search(mp):
            issues.append({
                "severity": "critical",
                "shot_no": sno,
                "issue": "手部描述出现模糊复数 'Hands enter from left and right'，极易导致视频模型长出 4 只手；必须明确为 'One single right hand' 或 'One left hand and one right hand (two hands total of the same person)'",
            })

        # 2. Rigid-vs-soft physics contradiction detector
        if _RIGID_CONFLICT_RE.search(mp) and re.search(r"\b(press|indent|compress|sink|rebound|squish)", mp, re.I):
            issues.append({
                "severity": "warning",
                "shot_no": sno,
                "issue": "同一动作同时写了按压凹陷与坐垫刚性零形变，需拆分为：刚体框架/拉扣数量颜色锁定 + 柔体海绵允许自然下陷回弹",
            })

        # 3. Clean keyframe hygiene check (prevent fake frozen hands in clean_product_scene)
        if kf_mode == "clean_product_scene" and _STATIC_HAND_INJECT_RE.search(fp):
            issues.append({
                "severity": "warning",
                "shot_no": sno,
                "issue": "clean_product_scene 静态首帧提示词不应画入手部，应保持干净商品机位让视频模型自然演进动作",
            })

        # 4. Voiceover pacing budget check (final shot reserves ~1.4s for exclusive ending CTA card)
        if vo and dur > 0:
            eff_dur = max(1.6, dur - 1.3) if (is_last and n_shots >= 2 and dur >= 2.8) else dur
            if is_cjk_lang:
                max_c = int(round(eff_dur * 4.5))
                if len(vo) > max_c:
                    issues.append({
                        "severity": "warning",
                        "needs_auto_fix": (len(vo) - max_c) >= 3 or is_last,
                        "shot_no": sno,
                        "issue": f"镜#{sno}口播字数({len(vo)}字)超出 {eff_dur:.1f}s 舒适上限({max_c}字){'（末镜需为CTA留白）' if is_last else ''}，需精简",
                    })
            else:
                wc = len(vo.split())
                max_w = max(5, int(round(eff_dur * 3.0)))
                if wc > max_w:
                    issues.append({
                        "severity": "warning",
                        "needs_auto_fix": (wc - max_w) >= 2 or is_last,
                        "shot_no": sno,
                        "issue": f"镜#{sno}英文口播({wc}词)超出 {eff_dur:.1f}s 舒适上限({max_w}词){'（末镜需为CTA留白）' if is_last else ''}，需精简",
                    })

    if abs(total_dur - float(duration)) > max(2.0, duration * 0.25):
        issues.append({
            "severity": "warning",
            "shot_no": 0,
            "issue": f"分镜总时长({total_dur:.1f}s)与目标时长({duration}s)偏差较大",
        })
    return issues


def _sanitize_rep_shots_deterministic(
    shots: list[dict[str, Any]],
    *,
    human_presence: str,
    is_generic: bool = False,
) -> None:
    """Apply safe deterministic fallbacks so high-glitch patterns never slip into paid video generation."""
    for sh in shots:
        mp = str(sh.get("video_motion_prompt") or "")
        if not is_generic and human_presence == "hands_only" and _HANDS_ONLY_GLITCH_RE.search(mp):
            sh["video_motion_prompt"] = (
                "Fixed medium-close 45-degree front camera. One left hand and one right hand (two hands total of the same person) "
                "enter naturally from the lower-front frame edges and firmly press downward into the center of the seat cushion, "
                "creating a clear plush indentation, then slowly lift as the high-resilience cushion smoothly rebounds to full loft. "
                "Rigid lock on frame, tuft count/layout, tie straps, and neutral true color; realistic soft-body foam compression "
                "and elastic rebound. Single natural daylight source, zero text, zero watermark."
            )
            sh["keyframe_mode"] = "clean_product_scene"
            mp = sh["video_motion_prompt"]
        if _MULTI_HAND_AMBIGUOUS_RE.search(mp):
            mp = _MULTI_HAND_AMBIGUOUS_RE.sub(
                "One left hand and one right hand (two hands total of the same person) enter naturally from the lower-front edges",
                mp,
            )
            sh["video_motion_prompt"] = mp
        if _RIGID_CONFLICT_RE.search(mp):
            replacement = (
                "product silhouette, branding details and true color stay rigidly locked while natural materials show authentic realistic physics"
                if is_generic
                else "frame, tuft layout, straps and color stay rigidly locked while foam allows natural elastic compression and rebound"
            )
            mp = _RIGID_CONFLICT_RE.sub(replacement, mp)
            sh["video_motion_prompt"] = mp
        # For local_talent visible-person shots, ensure explicit front portrait face framing so model never crops the head
        if _shot_has_visible_person(sh, human_presence) and not re.search(
            r"\b(full\s+face|face\s+and\s+upper\s+body|medium\s+portrait|clearly\s+in\s+frame|露脸)\b", mp, re.I
        ):
            sh["video_motion_prompt"] = (
                "Medium portrait framing (45-degree front angle, full face and upper body clearly visible in frame). " + mp
            ).strip()


def _resolve_effective_human_presence(requested: str | None, r0: dict[str, Any] | None) -> str:
    """
    Resolve effective human presence dynamically from Step 0 reference analysis when `auto_match_ref` (default).
    Explicit user overrides (`local_talent`, `hands_only`, `none`) are always respected 100%.
    """
    req = (requested or "auto_match_ref").strip().lower()
    if req in {"hands_only", "local_talent", "none"}:
        return req
    r0 = r0 or {}
    style_bp = r0.get("style_blueprint") or {}
    detected = str(style_bp.get("talent_mode_detected") or "").strip().lower()
    if detected in {"local_talent", "body_in_scene", "anchored_host", "full_person", "ugc_talking"}:
        return "local_talent"
    if detected == "none":
        return "none"
    # Secondary semantic signal from Step 0 shots (catches full-person shots even if talent_mode_detected was omitted)
    for sh in r0.get("shots") or []:
        if str(sh.get("shot_routing_class") or "") == "ugc_talking":
            return "local_talent"
        blob = " ".join(
            str(sh.get(k) or "") for k in ("composition_blueprint", "visual_anchor", "why_this_second_retains")
        ).lower()
        if re.search(
            r"\b(person\s+is\s+sitting|woman|man|smiling|eyes\s+closed|relaxing\s+in|full\s+body|人物放松|人物微笑|闭眼享受|真人出镜|主播)\b",
            blob,
        ):
            return "local_talent"
    return "hands_only"


def _strip_conflicting_ref_furniture(text: str, support_obj: str) -> str:
    """Remove legacy support-chair/sofa clauses from ref_scene_vibe when Step 1 locks a distinct target support object."""
    if not text or not support_obj:
        return text
    # Strip trailing or comma-separated phrases naming an old chair/rocker/sofa from the reference video
    parts = [p.strip() for p in re.split(r"[,;]", text) if p.strip()]
    cleaned = [
        p for p in parts
        if not re.search(r"\b(white|red|black|blue|green|old|vintage|rustic)?\s*(wooden\s+)?(rocking\s+chair|armchair|chair|sofa|couch|loveseat)\b", p, re.I)
    ]
    return ", ".join(cleaned) if cleaned else text


def _resolve_effective_scene_setting(
    scene_strategy: str,
    r0: dict[str, Any],
    r1: dict[str, Any],
    market_info: dict[str, Any],
    *,
    is_generic: bool = False,
) -> str:
    """Resolve authoritative, deduplicated scene scenery description honoring `follow_ref_vibe` (default) vs regional/studio."""
    strat = (scene_strategy or "follow_ref_vibe").strip().lower()
    raw_ref_vibe = str((r0.get("style_blueprint") or {}).get("ref_scene_vibe") or "").strip()
    support_obj = str(r1.get("support_object_needed") or "").strip()
    ref_vibe = raw_ref_vibe if is_generic else _strip_conflicting_ref_furniture(raw_ref_vibe, support_obj)
    r1_setting = str(
        r1.get("natural_setting_en")
        or (r1.get("market_cultural_fit") or {}).get("living_room_setting")
        or ""
    ).strip()
    if strat == "follow_ref_vibe" and ref_vibe:
        if r1_setting and "suburban living room" not in r1_setting.lower():
            # Avoid duplicate concatenation when r1_setting already mirrors ref_vibe!
            t_ref = set(re.findall(r"[a-z0-9]+", ref_vibe.lower()))
            t_r1 = set(re.findall(r"[a-z0-9]+", r1_setting.lower()))
            overlap = (len(t_ref & t_r1) / max(1, min(len(t_ref), len(t_r1)))) if (t_ref and t_r1) else 0.0
            if overlap >= 0.45:
                cleaned_r1 = r1_setting if is_generic else _strip_conflicting_ref_furniture(r1_setting, support_obj)
                return cleaned_r1 if len(r1_setting) >= len(ref_vibe) * 0.75 else ref_vibe
            return f"{ref_vibe}; {r1_setting}"
        return ref_vibe
    if strat == "studio_clean":
        return "Minimalist architectural photography studio with soft diffused side daylight, refined warm neutral backdrop, zero clutter"
    if is_generic:
        return r1_setting or "Bright refined modern lifestyle commercial setting tailored to the target product, soft natural window daylight, clean warm neutral aesthetic"
    return r1_setting or str(market_info.get("living_room_aesthetic") or "")


def _format_rigid_and_soft_rules(r1: dict[str, Any]) -> tuple[str, str]:
    raw_rigid = r1.get("rigid_lock_parts") or r1.get("visual_lock_rules") or []
    # Filter out underside/hidden-face features from global front-view rigid locks to prevent side-bleed or random flipping
    visible_rigid = [str(x) for x in raw_rigid if not _UNDERSIDE_LOCK_RE.search(str(x))]
    rigid_list = visible_rigid or [str(x) for x in raw_rigid]
    soft_list = r1.get("deformable_physics_parts") or [
        "高回弹海绵与织物在受力按压处呈现真实自然的微幅下陷与慢回弹褶皱"
    ]
    rigid_txt = "；".join(str(x) for x in rigid_list[:4])
    soft_txt = "；".join(str(x) for x in soft_list[:3])
    return rigid_txt, soft_txt


def _build_direct_product_refs(
    sofa_assets: list[Asset],
    r1: dict[str, Any],
    *,
    max_images: int = 6,
    start_index: int = 1,
) -> tuple[list[tuple[Path, str | None]], list[str], list[dict[str, Any]]]:
    """
    Order uploaded real product photos with `primary_image_index` ALWAYS first as `@图片{start_index}`,
    followed by cleanest zero-text product photos before dimension/collage charts, with strict isolation rules.
    """
    if not sofa_assets:
        return [], [], []
    n = len(sofa_assets)
    raw_prim = r1.get("primary_image_index")
    try:
        prim_1 = int(raw_prim) if raw_prim is not None else 1
    except (TypeError, ValueError):
        prim_1 = 1
    if not (1 <= prim_1 <= n):
        prim_1 = 1

    roles_by_orig: dict[int, dict[str, Any]] = {}
    for item in r1.get("image_roles") or []:
        if isinstance(item, dict) and item.get("index"):
            try:
                roles_by_orig[int(item["index"])] = item
            except (TypeError, ValueError):
                pass

    def _cleanliness_rank(orig_idx: int) -> tuple[int, int]:
        info = roles_by_orig.get(orig_idx) or {}
        role = str(info.get("role") or "").lower().strip()
        excl = str(info.get("exclude") or "").lower()
        # Cleanest studio/product angles first; heavy dimension/collage/other-color photos last
        if role in {"clean_studio_product", "clean_product", "primary_product", "primary_product_in_use"}:
            base = 0
        elif role in {"detail_structure", "angle_view", "side_view", "back_view", "scene_ref"}:
            base = 1
        elif role in {"detail_features", "material_detail"}:
            base = 2
        elif role in {"dimension_reference", "size_chart", "spec_sheet"}:
            base = 3
        elif role == "same_style_other_color":
            base = 4
        else:
            base = 2
        dirty_penalty = 0
        if any(k in excl for k in ("dimension", "arrow", "inset", "collage", "grid", "尺寸", "圆框", "拼图")):
            dirty_penalty += 2
        elif any(k in excl for k in ("text", "watermark", "文字", "水印")):
            dirty_penalty += 1
        return (base + dirty_penalty, orig_idx)

    # Reorder: primary image first, then remaining uploaded images ranked by visual cleanliness
    remaining_pairs = [(orig_idx, asset) for orig_idx, asset in enumerate(sofa_assets, 1) if orig_idx != prim_1]
    remaining_pairs.sort(key=lambda pair: _cleanliness_rank(pair[0]))
    ordered_pairs: list[tuple[int, Asset]] = [(prim_1, sofa_assets[prim_1 - 1])] + remaining_pairs
    ordered_pairs = ordered_pairs[:max_images]

    default_exclude = "；".join(
        str(x) for x in (r1.get("dirty_image_isolation") or ["严禁带入原图文字、水印、尺寸线、拼图框、无关模特与杂背景"])[:2]
    )
    prim_color = str(r1.get("primary_color_version") or "").strip()

    paths: list[tuple[Path, str | None]] = []
    manifest: list[str] = []
    preview_items: list[dict[str, Any]] = []

    for pos, (orig_idx, asset) in enumerate(ordered_pairs):
        sp = Path(asset.file_path)
        if not sp.is_file():
            continue
        ref_no = start_index + len(paths)
        role_info = roles_by_orig.get(orig_idx) or {}
        role_code = str(role_info.get("role") or ("primary_product" if pos == 0 else "detail_structure"))
        if pos == 0:
            role_label = "主色与主体锁形图"
            keep = str(role_info.get("keep") or (f"锁定全片唯一颜色（{prim_color}）、正面轮廓、部件数量与材质纹理" if prim_color else "锁定全片唯一颜色、正面轮廓、部件数量与材质纹理"))
        elif role_code == "same_style_other_color":
            role_label = "同款结构补充（不取色）"
            keep = str(role_info.get("keep") or "仅参考缝线、背面或配件结构，颜色严格以 @图片1 与全片设定为准，严禁中途变色")
        elif role_code == "scene_ref":
            role_label = "场景环境参考"
            keep = str(role_info.get("keep") or "参考空间材质、光线基调与景深氛围")
        else:
            role_label = f"多角度细节图 #{pos + 1}"
            keep = str(role_info.get("keep") or "补充锁定背面/侧面/绑带/拉扣/面料织纹等真实细节，颜色与 @图片1 保持一致")
        exclude = str(role_info.get("exclude") or default_exclude)

        paths.append((sp, asset.tos_key))
        manifest.append(f"- @图片{ref_no} ：【{role_label}】{keep}；负向隔离：{exclude}")
        preview_items.append({
            "ref_tag": f"@图片{ref_no}",
            "asset_id": asset.id,
            "url": f"/api/v1/assets/{asset.id}/content",
            "role": role_code,
            "role_label": role_label,
            "keep": keep,
            "exclude": exclude,
        })
    return paths, manifest, preview_items


def _compile_native_multishot_prompt(
    *,
    model_profile: dict[str, Any],
    duration: int,
    ratio: str,
    language: str,
    market_info: dict[str, Any],
    sofa_type_label: str,
    human_presence: str,
    audio_strategy: str,
    voiceover_enabled: bool,
    r0: dict[str, Any],
    r1: dict[str, Any],
    r2: dict[str, Any],
    shots: list[dict[str, Any]],
    ref_manifest: list[str],
    scene_strategy: str = "follow_ref_vibe",
    fix_prompt: str = "",
    is_generic: bool = False,
) -> str:
    """Compile a commercial-video-director grade multi-shot prompt tailored to Seedance 2.5 / 2.0 / fallback models."""
    rigid_txt, soft_txt = _format_rigid_and_soft_rules(r1)
    light_anchor = str(r1.get("lighting_anchor_en") or "Single consistent soft natural daylight direction, true neutral color with zero color drift.")
    voice_profile = str(r2.get("voice_profile") or f"Natural authentic native {language} speaker voice, warm close-mic indoor room acoustics, zero harsh reverb.")
    acoustic_style = str(r2.get("acoustic_style") or "Clear native voiceover + subtle realistic interaction foley, no distracting loud noise.")
    use_native_vo = voiceover_enabled and audio_strategy != "native_asmr_foley" and bool(model_profile.get("native_audio", True))

    max_shots = int(model_profile.get("max_shots") or 4)
    active_shots = shots[:max_shots]

    if model_profile.get("prompt_style") == "concise_single_action_en":
        # Lightweight fallback model: keep concise, single coherent showcase without risky multi-cuts
        first_motion = str((active_shots[0] if active_shots else {}).get("video_motion_prompt") or "Smooth slow editorial camera push-in showcasing exact product texture and natural daylight.")
        return (
            f"Photorealistic {duration}s {ratio} commercial product showcase matching @图片1 setting and @图片2 product details 100%. "
            f"{first_motion} Rigid lock: {rigid_txt}. Soft physics: {soft_txt}. {light_anchor} Zero text, zero watermark."
        )

    hp_map = GENERIC_HUMAN_PRESENCE_RULES if is_generic else HUMAN_PRESENCE_RULES
    human_desc = hp_map.get(human_presence, hp_map["hands_only"])
    audio_header = (
        f"- 声音与原生配音：开启原生音画同步。全程同一位配音员（{voice_profile}）用自然地道{language}口播，搭配细腻真实的操作物理音效（{acoustic_style}）；不加刺耳杂音。\n"
        if use_native_vo
        else f"- 声音与原生音效：无旁白口播，仅保留干净真实的物理交互 ASMR 音效与轻柔自然环境底声（{acoustic_style}）。\n"
    )

    shot_blocks: list[str] = []
    for i, sh in enumerate(active_shots, 1):
        st_s = float(sh.get("start_sec") or 0.0)
        ed_s = float(sh.get("end_sec") or (st_s + 3.5))
        motion = str(sh.get("video_motion_prompt") or "")
        ellipsis = str(sh.get("cut_ellipsis") or "本镜落于稳定清晰画面后干脆硬切至下一镜，省略冗余走位与等待。")
        sd = sh.get("sound_design") or {}
        foley = str(sd.get("foley_cue") or "subtle natural tactile interaction sound")
        vo = str(sh.get("voiceover_line") or "").strip()
        if use_native_vo and vo:
            if sd.get("on_camera_speaking") and human_presence == "local_talent":
                talk_line = f"画面中人物自然面向镜头开口说{language}（嘴随词段自然开合）：“{vo}”；同步细微现场声：{foley}。"
            elif _shot_has_visible_person(sh, human_presence):
                talk_line = f"画外同一位{language}主播自然旁白配音（画面中人物保持完整清晰露脸与自然松弛微笑，闭口不对口型）：“{vo}”；同步细微现场声：{foley}。"
            else:
                talk_line = f"画外同一位{language}主播自然旁白配音：“{vo}”；同步细微现场声：{foley}。"
        else:
            talk_line = f"无口播，保留真实物理音效：{foley}。"

        shot_blocks.append(
            f"### 镜头0{i}｜{st_s:.2f}–{ed_s:.2f} 秒｜{sh.get('shot_routing_class', 'showcase')}\n"
            f"- 画面与物理调度：{motion}\n"
            f"- 台词与声音：{talk_line}\n"
            f"- 拍摄与切点：{ellipsis}"
        )

    fix_block = f"\n\n### 定向改版要求（最高优先级）\n{fix_prompt}" if fix_prompt else ""
    scene_setting = _resolve_effective_scene_setting(scene_strategy, r0, r1, market_info, is_generic=is_generic)
    prim_color = str(r1.get("primary_color_version") or "").strip()
    talent_profile = str(r2.get("talent_profile") or "").strip()
    talent_line = (
        f"- 出镜人物身份锁死（全片同一位本土真人与穿搭，不克隆原片人脸）：{talent_profile}\n"
        if human_presence == "local_talent" and talent_profile and talent_profile.lower() != "none"
        else ""
    )
    market_tag = market_info["name"] if is_generic else f"{market_info['name']} · {sofa_type_label}"
    return (
        f"### 全片设定\n"
        f"- 规格与目标：{duration} 秒，{ratio} 商业广告（{market_tag}），全程画面干净无内嵌文字、无水印、无贴纸。\n"
        f"- 唯一商品事实（视觉锁定）：{r1.get('product_identity', '')}"
        + (f"；全片唯一颜色版本：{prim_color}（严禁中途变色）" if prim_color else "")
        + (f"；自然摆放台面/承托物（全片保持一致）：{r1.get('support_object_needed')}" if r1.get("support_object_needed") else "") + "\n"
        f"- 单一场景与景色锁死（全片忠实保持此真实景色与氛围，不中途换房间或换时段）：{scene_setting}\n"
        f"{talent_line}"
        f"- 刚体锁死（严禁变形/漂移）：{rigid_txt}\n"
        f"- 自然物理动态（允许真实材质/液体/光影/弹性反馈）：{soft_txt}\n"
        f"- 单一光源与真色锚点：{light_anchor}\n"
        f"- 人物与空间防穿帮协议：{human_desc}\n"
        f"{audio_header}\n"
        + "\n\n".join(shot_blocks)
        + "\n\n### 本次参考素材（严格边界隔离）\n"
        + "\n".join(ref_manifest)
        + fix_block
    )


def _compile_single_shot_prompt(
    *,
    model_profile: dict[str, Any],
    shot: dict[str, Any],
    ratio: str,
    language: str,
    market_info: dict[str, Any],
    human_presence: str,
    use_native_vo: bool,
    r1: dict[str, Any],
    r2: dict[str, Any],
    ref_manifest: list[str],
    fix_instruction: str = "",
    is_generic: bool = False,
) -> str:
    """Compile a model-aware 5s single-shot prompt with rigid-vs-soft physics and optional native voiceover/foley."""
    rigid_txt, soft_txt = _format_rigid_and_soft_rules(r1)
    light_anchor = str(r1.get("lighting_anchor_en") or "Single consistent soft natural daylight direction, true neutral color.")
    motion = str(shot.get("video_motion_prompt") or "Fixed editorial camera showcasing exact product texture and natural daylight.")
    sd = shot.get("sound_design") or {}
    foley = str(sd.get("foley_cue") or "subtle realistic product interaction and ambient foley")
    vo = str(shot.get("voiceover_line") or "").strip()
    voice_profile = str(r2.get("voice_profile") or f"Warm natural native {language} voice, clean indoor room acoustics.")
    routing_class = str(shot.get("shot_routing_class") or "space_dolly")
    fix_txt = f"\n定向修改要求：{fix_instruction}" if fix_instruction else ""

    if model_profile.get("prompt_style") == "concise_single_action_en":
        phys_txt = "authentic natural physical interaction." if is_generic else "natural soft-body physics on cushion/fabric."
        return (
            f"5-second photorealistic {ratio} commercial shot strictly continuing @图片1 framing and @图片2 product texture. "
            f"{motion} Rigidly preserve product structure and color; {phys_txt} "
            f"{light_anchor} Zero text, zero watermark."
            + (f" Update: {fix_instruction}" if fix_instruction else "")
        )

    if model_profile.get("prompt_style") == "cinematic_spatial":
        return (
            f"### 1080p 空间/材质质感单镜（5秒 · {ratio} · {routing_class}）\n"
            f"- 唯一商品：{r1.get('product_identity', '')}\n"
            f"- 刚体锁死：{rigid_txt} | 自然物理：{soft_txt}\n"
            f"- 光源锚点：{light_anchor}\n"
            f"- 单一镜头动作：{motion}{fix_txt}\n"
            f"- 画面纯净：严禁文字、水印、闪烁或突然跳切。\n\n"
            f"### 本次参考素材\n" + "\n".join(ref_manifest)
        )

    if use_native_vo and vo:
        if sd.get("on_camera_speaking") and human_presence == "local_talent":
            sound_block = f"开启原生音画同步：{voice_profile}，画面中人物面向镜头自然说出{language}（嘴随词段开合）：“{vo}”；伴随细腻真实音效：{foley}。"
        elif _shot_has_visible_person(shot, human_presence):
            sound_block = f"开启原生音画同步：{voice_profile}，画外自然旁白说出{language}（画面中人物保持完整清晰露脸与自然松弛微笑，闭口不对口型）：“{vo}”；伴随细腻真实音效：{foley}。"
        else:
            sound_block = f"开启原生音画同步：{voice_profile}，画外自然旁白说出{language}：“{vo}”；伴随细腻真实音效：{foley}。"
    else:
        sound_block = f"无口播旁白，仅保留干净细腻的真实物理音效：{foley}，无杂音。"

    hp_map = GENERIC_HUMAN_PRESENCE_RULES if is_generic else HUMAN_PRESENCE_RULES
    human_rule = hp_map.get(human_presence, hp_map["hands_only"])
    shot_heading = "商业广告单镜实拍" if is_generic else "商业家居广告单镜实拍"
    return (
        f"### {shot_heading}（5秒 · {ratio} · {market_info['name']} · {routing_class}）\n"
        f"- 商品实物事实：{r1.get('product_identity', '')}\n"
        f"- 刚体锁死（绝不变形/增减部件）：{rigid_txt}\n"
        f"- 自然物理（允许真实材质/液体/弹性反馈）：{soft_txt}\n"
        f"- 单一光源与色彩：{light_anchor}\n"
        f"- 人物与空间防穿帮：{human_rule}\n\n"
        f"### 本镜唯一动作与运镜调度\n{motion}{fix_txt}\n\n"
        f"### 原生声音设计\n{sound_block}\n\n"
        f"### 本次参考素材（严格边界隔离）\n" + "\n".join(ref_manifest)
    )


def _generate_single_shot_video_clip(
    db: Session,
    *,
    task: Task,
    step: TaskStep,
    binding: Any,
    shot: dict[str, Any],
    keyframe: dict[str, Any] | None,
    master_anchor_asset: Asset | None,
    sofa_assets: list[Asset],
    r1: dict[str, Any],
    r2: dict[str, Any] | None = None,
    market_info: dict[str, Any],
    language: str,
    region_code: str,
    ratio: str,
    resolution: str,
    voiceover_enabled: bool,
    audio_strategy: str = "auto",
    human_presence: str = "hands_only",
    fix_instruction: str = "",
    version_no: int = 1,
) -> tuple[dict[str, Any], Decimal]:
    """Generate (or reuse mounted real clip) + model-aware native/TTS audio for ONE shot cleanly."""
    ensure_not_cancelled(task.id)
    settings = get_settings()
    shot_no = int(shot.get("shot_no") or 1)
    planned_sec = max(2.0, min(5.0, float(shot.get("duration_sec") or (float(shot.get("end_sec", 4.0)) - float(shot.get("start_sec", 0.0))) or 3.5)))
    routing_class = str(shot.get("shot_routing_class") or "space_dolly")
    vo_line = str(shot.get("voiceover_line") or "").strip()
    hook_text = str(shot.get("on_screen_hook_text") or "").strip()
    total_cost = Decimal("0")
    snap = task.input_snapshot or {}

    req_model = _pick_shot_model_id(
        binding.params or {},
        routing_class,
        snap.get("video_model_id"),
        binding.primary.model_name,
    )
    model_profile = _detect_video_model_profile(req_model)
    use_ext_tts = _should_use_external_tts(audio_strategy, model_profile, voiceover_enabled)

    # 1. External per-shot TTS ONLY when explicitly requested OR model lacks native speech (e.g. MAGI-2)
    vo_asset_id: str | None = None
    vo_path_str = ""
    audio_ms = 0
    tts_voice = ""
    tts_warning = ""
    tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
    if use_ext_tts and vo_line and tts_tool and tts_tool.api_key:
        try:
            lang_code = _resolve_tts_lang(language, region_code)
            tts_res = synthesize_tts(tts_tool, text=vo_line, language=lang_code)
            va = _save_asset(
                db,
                kind="audio",
                filename=f"sofa_shot_{shot_no}_v{version_no}_vo.mp3",
                content_type=tts_res["mime_type"],
                data=tts_res["audio_bytes"],
                meta={"task_id": task.id, "shot_no": shot_no, "voice": tts_res["voice"], "lang": lang_code},
            )
            vo_asset_id = va.id
            vo_path_str = va.file_path
            tts_voice = tts_res["voice"]
            audio_ms = probe_media_duration_ms(Path(va.file_path), suffix=".mp3")
            if audio_ms <= 0:
                words = max(1, len(vo_line.split()))
                audio_ms = int(round((words / 2.6) * 1000))
            total_cost += Decimal(str(tts_res["cost_yuan"]))
        except Exception as exc:
            tts_warning = f"镜#{shot_no} 外部 TTS 降级为视频原生音轨：{str(exc)[:180]}"
            logger.warning("Shot #%s external TTS fallback to native video audio: %s", shot_no, exc)

    # Target trim duration inside 5s generated clip (no ugly stretching!)
    audio_sec = (audio_ms / 1000.0 + 0.25) if audio_ms > 0 else 0.0
    target_sec = round(min(4.9, max(planned_sec, audio_sec)), 2)

    # 2. Check Hybrid real proof clip override (skip AI video gen at ¥0!)
    override_clip_id = (keyframe or {}).get("override_clip_asset_id") or shot.get("override_clip_asset_id")
    if override_clip_id:
        real_asset = db.get(Asset, override_clip_id)
        if real_asset and Path(real_asset.file_path).is_file():
            return (
                {
                    "shot_no": shot_no,
                    "version": version_no,
                    "shot_routing_class": routing_class,
                    "is_hybrid_real_clip": True,
                    "override_clip_asset_id": real_asset.id,
                    "clip_path": real_asset.file_path,
                    "clip_url": f"/api/v1/assets/{real_asset.id}/content",
                    "model": "hybrid-real-footage",
                    "yy_task_id": "",
                    "audio_asset_id": vo_asset_id,
                    "audio_path": vo_path_str,
                    "audio_ms": audio_ms,
                    "tts_voice": tts_voice,
                    "tts_warning": tts_warning,
                    "planned_sec": planned_sec,
                    "target_sec": target_sec,
                    "hook_text": hook_text,
                    "voiceover_text": vo_line,
                    "cost_yuan": float(total_cost),
                },
                total_cost,
            )

    # 3. AI Shot Video Generation with ORTHOGONAL Reference Isolation (NEVER feed two fighting scene angles!)
    ensure_not_cancelled(task.id)
    ref_imgs: list[tuple[Path, str | None]] = []
    ref_manifest: list[str] = []
    if keyframe and keyframe.get("asset_id"):
        ka = db.get(Asset, keyframe["asset_id"])
        if ka and Path(ka.file_path).is_file():
            ref_imgs.append((Path(ka.file_path), ka.tos_key))
            ref_manifest.append("- @图片1 ：本镜专用锁形起始定妆帧（构图、机位角度、光线与环境 100% 以此图为准）")
    elif master_anchor_asset and Path(master_anchor_asset.file_path).is_file():
        ref_imgs.append((Path(master_anchor_asset.file_path), master_anchor_asset.tos_key))
        ref_manifest.append("- @图片1 ：全片干净母版环境与商品锚点图（锁定空间光线、商品轮廓与比例）")

    # Attach 1 original product detail photo ONLY for material/tuft/strap fidelity (never a conflicting second room!)
    dirty_iso = "；".join(str(x) for x in (r1.get("dirty_image_isolation") or ["不带入原图文字、水印、尺寸线、陌生背景或模特"])[:2])
    for sa in sofa_assets[:2]:
        sp = Path(sa.file_path)
        if sp.is_file() and not any(p == sp for p, _ in ref_imgs):
            ref_imgs.append((sp, sa.tos_key))
            ref_manifest.append(
                f"- @图片{len(ref_imgs)} ：原始商品细节核对参考（仅核对面料纹理、颜色与局部配件，构图与机位 100% 以 @图片1 为准；{dirty_iso}）"
            )
            if len(ref_imgs) >= 2:
                break
    if not ref_imgs:
        ref_imgs = [(Path(a.file_path), a.tos_key) for a in sofa_assets[:2]]
        ref_manifest = [f"- @图片{i + 1} ：商品实物参考（{dirty_iso}）" for i in range(len(ref_imgs))]

    # Embed native voiceover in video prompt whenever external TTS was NOT produced and voiceover is wanted
    use_native_vo = voiceover_enabled and (not vo_path_str) and (audio_strategy != "native_asmr_foley") and bool(model_profile.get("native_audio", True))
    shot_prompt = _compile_single_shot_prompt(
        model_profile=model_profile,
        shot=shot,
        ratio=ratio,
        language=language,
        market_info=market_info,
        human_presence=human_presence,
        use_native_vo=use_native_vo,
        r1=r1,
        r2=r2 or {},
        ref_manifest=ref_manifest,
        fix_instruction=fix_instruction,
        is_generic=(task.pipeline_type == "video_replicate"),
    )

    clip_mp4 = settings.media_path / "generated" / f"{task.id}_shot{shot_no}_v{version_no}.mp4"
    video_client = build_video_client(binding.primary)
    yy_res = _call_video_client(
        video_client,
        db,
        prompt=shot_prompt,
        duration=5,
        ratio=ratio,
        resolution=resolution,
        image_paths=ref_imgs,
        audio_paths=(),
        requested_model_id=req_model,
        use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
        allowed_families=snap.get("video_families"),
        timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
        poll_seconds=settings.VIDEO_POLL_SECONDS,
        output_path=clip_mp4,
        on_submitted=lambda tid, mod: (
            setattr(step, "external_task_id", tid),
            setattr(step, "actual_model", mod),
            db.commit(),
        ),
        idempotency_seed=f"{task.id}:{step.id}:shot{shot_no}:v{version_no}",
        should_cancel=lambda: is_task_cancelled(task.id),
    )
    ensure_not_cancelled(task.id)
    shot_vid_cost = Decimal(str(yy_res["cost_yuan"]))
    total_cost += shot_vid_cost
    clip_asset = _save_asset(
        db,
        kind="video",
        filename=f"{task.id}_shot{shot_no}_v{version_no}.mp4",
        content_type="video/mp4",
        data=clip_mp4.read_bytes(),
        meta={"task_id": task.id, "shot_no": shot_no, "version": version_no, "model": yy_res["model"]},
    )

    return (
        {
            "shot_no": shot_no,
            "version": version_no,
            "shot_routing_class": routing_class,
            "is_hybrid_real_clip": False,
            "clip_asset_id": clip_asset.id,
            "clip_path": clip_asset.file_path,
            "clip_url": f"/api/v1/assets/{clip_asset.id}/content",
            "model": yy_res["model"],
            "model_family": model_profile["family"],
            "resolution": yy_res["resolution"],
            "yy_task_id": yy_res["yy_task_id"],
            "audio_asset_id": vo_asset_id,
            "audio_path": vo_path_str,
            "audio_ms": audio_ms,
            "tts_voice": tts_voice,
            "tts_warning": tts_warning,
            "native_vo_embedded": use_native_vo,
            "planned_sec": planned_sec,
            "target_sec": target_sec,
            "hook_text": hook_text,
            "voiceover_text": vo_line,
            "cost_yuan": float(total_cost),
        },
        total_cost,
    )


def _resolve_rep_binding(db: Session, pipeline_type: str, step_key: str, **kwargs: Any):
    """Resolve PipelineBinding for `video_replicate` or `sofa_replicate`, falling back cleanly to `sofa_replicate`."""
    try:
        return resolve_step_binding(db, pipeline_type, step_key, **kwargs)
    except Exception:
        if pipeline_type != "sofa_replicate":
            return resolve_step_binding(db, "sofa_replicate", step_key, **kwargs)
        raise


def redraw_single_sofa_keyframe(
    db: Session,
    *,
    task_id: str,
    shot_no: int,
    custom_prompt_note: str = "",
) -> dict[str, Any]:
    """Surgical ¥0.15 single-shot keyframe redraw preserving Master Scene Anchor + Product Lock."""
    task = db.get(Task, task_id)
    if not task or task.pipeline_type not in {"sofa_replicate", "video_replicate"}:
        raise ValueError("视频复刻任务不存在")
    is_generic = task.pipeline_type == "video_replicate"
    upstream = load_upstream_contracts(db, task_id)
    r1 = upstream.get("rep_step1_sofa_market") or {}
    r2 = upstream.get("rep_step2_script") or {}
    s3 = get_latest_step(db, task_id, "rep_step3_keyframe_fusion")
    if not s3 or not (s3.output_contract or {}).get("fused_keyframes"):
        raise ValueError("尚未生成客厅定妆关键帧，无法单镜重绘")

    snap = task.input_snapshot or {}
    ratio = str((snap.get("params") or {}).get("ratio") or "9:16")
    sofa_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    sofa_assets = [a for a in sofa_assets if a and Path(a.file_path).is_file()]
    out_prev = dict(s3.output_contract or {})
    is_master_shared = out_prev.get("keyframe_strategy") == "master_anchor_only"
    master_id = out_prev.get("master_anchor_asset_id")
    master_asset = db.get(Asset, master_id) if master_id else None
    cutout_id = out_prev.get("cutout_asset_id")
    cutout_asset = db.get(Asset, cutout_id) if cutout_id else None

    sorted_prod_refs, _, _ = _build_direct_product_refs(sofa_assets, r1, max_images=2, start_index=1)
    ref_paths: list[Path] = []
    if is_master_shared:
        # When redrawing the shared Master Scene Anchor, start fresh from cutout + clean primary product photos (avoid compounding old defects!)
        if cutout_asset and Path(cutout_asset.file_path).is_file():
            ref_paths.append(Path(cutout_asset.file_path))
        ref_paths.extend(p for p, _ in sorted_prod_refs)
    else:
        if master_asset and Path(master_asset.file_path).is_file():
            ref_paths.append(Path(master_asset.file_path))
        ref_paths.extend(p for p, _ in sorted_prod_refs)

    shots = r2.get("shots") or []
    shot = next((s for s in shots if int(s.get("shot_no") or 0) == shot_no), None)
    if not shot and not is_master_shared:
        raise ValueError(f"镜头 #{shot_no} 不存在")

    rigid_txt, _ = _format_rigid_and_soft_rules(r1)
    lock_suffix = f" STRICT PRODUCT STRUCTURE LOCK: {rigid_txt}." if rigid_txt else ""
    light_anchor = str(r1.get("lighting_anchor_en") or "")
    light_suffix = f" LIGHTING: {light_anchor}." if light_anchor else ""
    note_suffix = f" USER ART DIRECTION UPDATE: {custom_prompt_note.strip()}." if custom_prompt_note.strip() else ""
    if is_master_shared:
        base_fp = str(r1.get("master_scene_prompt_en") or r1.get("master_living_room_prompt_en") or (shot or {}).get("scene_fusion_prompt_en") or "")
        fp = f"{base_fp}{lock_suffix}{light_suffix}{note_suffix} STRICTLY ZERO people, ZERO hands, ZERO text, ZERO logo, ZERO watermark.".strip()
    else:
        fp = f"{(shot or {}).get('scene_fusion_prompt_en') or ''}{lock_suffix}{light_suffix}{note_suffix} Zero text, zero watermark.".strip()

    binding = _resolve_rep_binding(db, task.pipeline_type, "rep_step3_keyframe_fusion")
    img_res = generate_fused_scene_image(binding.primary, binding.fallbacks, ref_paths=ref_paths, prompt=fp, aspect_ratio=ratio)

    out = dict(s3.output_contract or {})
    kfs = [dict(k) for k in (out.get("fused_keyframes") or [])]
    target_kf = next((k for k in kfs if int(k.get("shot_no") or 0) == shot_no), kfs[0] if kfs else None)
    next_ver = int((target_kf or {}).get("version") or 1) + 1
    fa = _save_asset(
        db,
        kind="image",
        filename=f"sofa_master_v{next_ver}.png" if is_master_shared else f"sofa_shot_{shot_no}_v{next_ver}.png",
        content_type=img_res["mime_type"],
        data=img_res["image_bytes"],
        meta={"task_id": task_id, "shot_no": shot_no, "version": next_ver, "role": "master_anchor" if is_master_shared else "shot_kf", "model": img_res["model"]},
    )
    new_url = f"/api/v1/assets/{fa.id}/content"
    updated_kf = {
        **(target_kf or {"shot_no": shot_no, "shot_routing_class": (shot or {}).get("shot_routing_class") or "space_dolly"}),
        "asset_id": fa.id,
        "url": new_url,
        "version": next_ver,
        "model": img_res["model"],
        "prompt": fp,
    }
    if is_master_shared:
        # Sync master anchor AND every shared keyframe entry so Step 4 single_pass ACTUALLY uses the redrawn image!
        out["master_anchor_asset_id"] = fa.id
        out["master_anchor_url"] = new_url
        out["fused_keyframes"] = [
            {**k, "asset_id": fa.id, "url": new_url, "version": next_ver, "model": img_res["model"], "prompt": fp}
            for k in kfs
        ]
    else:
        out["fused_keyframes"] = [updated_kf if int(k.get("shot_no") or 0) == shot_no else k for k in kfs]
    s3.output_contract = out
    s3.cost_yuan = Decimal(str(s3.cost_yuan or 0)) + Decimal(str(img_res["cost_yuan"]))
    s3.artifact_ids = list(s3.artifact_ids or []) + [fa.id]
    recalc_task_progress(db, task)
    db.commit()
    return updated_kf


def execute_sofa_replicate_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    task = db.get(Task, task_id)
    if not task:
        raise RuntimeError(f"Task not found: {task_id}")
    if task.cancel_requested or task.status == "cancelled":
        ensure_not_cancelled(task_id)

    step = get_latest_step(db, task_id, step_key)
    if not step:
        raise RuntimeError(f"Step {step_key} not found on task {task_id}")
    if step.status == "succeeded":
        return step.output_contract

    is_generic = task.pipeline_type == "video_replicate"
    ptype = task.pipeline_type
    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task_id)
    params = snap.get("params") or {"resolution": "720p", "duration": 15, "ratio": "9:16", "language": "英文"}
    duration = int(params.get("duration") or 15)
    ratio = str(params.get("ratio") or "9:16")
    resolution = str(params.get("resolution") or "720p")
    region_code = str(snap.get("target_region") or "US").upper()
    market_info = SOFA_MARKET_PLAYBOOK.get(
        "JP" if region_code == "JP_KR" else region_code,
        SOFA_MARKET_PLAYBOOK["US"],
    )
    language = str(params.get("language") or market_info.get("default_language") or "英文")
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    sofa_type_label = "定制款" if sofa_type == "made_to_order" else "成品款"
    requested_human_presence = str(snap.get("human_presence") or "auto_match_ref")
    human_presence = _resolve_effective_human_presence(requested_human_presence, upstream.get("rep_step0_deconstruct"))
    scene_strategy = str(snap.get("scene_strategy") or "follow_ref_vibe")
    audio_strategy = str(snap.get("audio_strategy") or "auto")
    overlay_style = str(snap.get("overlay_style") or "minimal_editorial")
    review_mode = str(
        snap.get("review_mode")
        or ("always" if snap.get("pause_before_render") else ("smart" if is_generic else "never"))
    ).strip().lower()
    shot_budget = _shot_budget_for_duration(duration)
    hp_rules_map = GENERIC_HUMAN_PRESENCE_RULES if is_generic else HUMAN_PRESENCE_RULES

    sofa_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    sofa_assets = [a for a in sofa_assets if a and Path(a.file_path).is_file()]
    if not sofa_assets:
        raise RuntimeError("视频复刻至少需要上传 1 张目标商品图片" if is_generic else "沙发视频复刻至少需要上传 1 张目标沙发图片")

    # ------------------------------------------------------------------
    # rep_step0_deconstruct: Real FFmpeg Scene Cuts + Audio Track Multimodal Viral Attribution
    # ------------------------------------------------------------------
    if step_key == "rep_step0_deconstruct":
        ref_video_id = snap.get("reference_video_asset_id")
        ref_video_url = snap.get("reference_video_url") or ""
        ref_notes = snap.get("reference_video_notes") or ""
        blueprint_id = str(snap.get("blueprint_id") or "").strip()
        if is_generic:
            blueprint = GENERIC_VIRAL_BLUEPRINTS.get(blueprint_id) or SOFA_VIRAL_BLUEPRINTS.get(blueprint_id) if blueprint_id else None
            if not ref_video_id and not ref_video_url and not ref_notes and not blueprint:
                blueprint = GENERIC_VIRAL_BLUEPRINTS["bp_gen_pain_proof"]
        else:
            blueprint = SOFA_VIRAL_BLUEPRINTS.get(blueprint_id) if blueprint_id else None
            if not ref_video_id and not ref_video_url and not ref_notes and not blueprint:
                blueprint = SOFA_VIRAL_BLUEPRINTS["bp_custom_fit" if sofa_type == "made_to_order" else "bp_spill_wipe"]

        scene_segments: list[dict[str, Any]] = []
        frame_images: list[tuple[str, Path]] = []
        audio_inputs: list[tuple[str, Path]] = []
        ref_video_meta: dict[str, Any] = {}
        audio_meta: dict[str, Any] = {"has_audio": False}

        if ref_video_id:
            va = db.get(Asset, ref_video_id)
            if va and Path(va.file_path).is_file():
                ref_path = Path(va.file_path)
                fdir = get_settings().media_path / "keyframes" / task.id
                scene_info = detect_video_scenes(ref_path, fdir, max_shots=shot_budget)
                ref_video_meta = scene_info.get("video_meta") or {}
                for seg in scene_info.get("segments") or []:
                    fp = Path(seg["frame_path"]) if seg.get("frame_path") else None
                    ref_frame_asset_id = None
                    ref_frame_url = ""
                    if fp and fp.is_file():
                        frame_images.append((f"原视频镜头{seg['shot_no']}({seg['start_sec']}-{seg['end_sec']}s)", fp))
                        rfa = _save_asset(
                            db,
                            kind="image",
                            filename=f"ref_scene_{seg['shot_no']}.jpg",
                            content_type="image/jpeg",
                            data=fp.read_bytes(),
                            meta={"task_id": task.id, "ref_shot_no": seg["shot_no"]},
                        )
                        ref_frame_asset_id = rfa.id
                        ref_frame_url = f"/api/v1/assets/{rfa.id}/content"
                    scene_segments.append({
                        **seg,
                        "ref_frame_asset_id": ref_frame_asset_id,
                        "ref_frame_url": ref_frame_url,
                    })

                # Multi-frame boost: for long shots (>=4.0s), sample 1 extra late frame (78%) capped at 6 total frames
                # so mid-shot pans revealing a smiling face or full product are NEVER missed by Step 0!
                for seg in scene_segments:
                    if len(frame_images) >= 6:
                        break
                    seg_dur = float(seg.get("duration_sec") or 0.0)
                    if seg_dur >= 4.0:
                        late_ts = round(float(seg.get("start_sec") or 0.0) + seg_dur * 0.78, 2)
                        late_jpg = fdir / f"scene_{int(seg['shot_no']):02d}_late_{late_ts:.2f}s.jpg"
                        if extract_frame_at_timestamp(ref_path, late_ts, late_jpg):
                            frame_images.append((f"原视频镜头{seg['shot_no']}后段({late_ts}s)", late_jpg))

                audio_mp3 = fdir / "ref_audio_16k.mp3"
                audio_meta = extract_audio_track(ref_path, audio_mp3)
                if audio_meta.get("has_audio") and audio_meta.get("path"):
                    audio_inputs.append(("原视频16kHz音轨(用于听辨口播语气/ASMR/BGM节拍)", Path(audio_meta["path"])))

        inp = {
            "reference_video_asset_id": ref_video_id,
            "reference_video_url": ref_video_url,
            "reference_video_meta": ref_video_meta,
            "reference_video_notes": ref_notes,
            "selected_blueprint": blueprint,
            "detected_scenes": scene_segments,
            "audio_extracted": audio_meta,
            "target_duration_sec": duration,
            "shot_budget": shot_budget,
            "target_region": region_code,
            **({"product_scope": "universal_ecommerce_product"} if is_generic else {"sofa_type": sofa_type}),
        }
        ensure_not_cancelled(task_id)
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        binding = _resolve_rep_binding(db, ptype, "rep_step0_deconstruct")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=REP_STEP0_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=frame_images or None,
            audios=audio_inputs or None,
            response_json=True,
            temperature=0.25,
        )
        total_s0_cost = Decimal(str(res.get("cost_yuan") or 0))
        total_s0_lat = int(res.get("latency_ms") or 0)
        vision_retry_triggered = False

        # Multimodal Vision-Drop Guard: some LLM relays silently drop inlineData images when combined with MP3 audio,
        # resulting in tiny prompt_tokens (~1400 vs ~5500 for 3 frames) and hallucinated scenery. Detect & retry images-only!
        min_expected_vision_tokens = 1200 + len(frame_images) * 400
        ptok_first = int(res.get("prompt_tokens") or 0)
        if frame_images and 600 < ptok_first < min_expected_vision_tokens:
            logger.warning(
                "Step 0 relay vision drop suspected (prompt_tokens=%d < %d with %d frames); retrying with keyframes-only (no inline audio)",
                ptok_first,
                min_expected_vision_tokens,
                len(frame_images),
            )
            ensure_not_cancelled(task_id)
            retry_res = invoke_llm(
                binding.primary,
                binding.fallbacks,
                system_instruction=REP_STEP0_PROMPT,
                user_text=json.dumps(inp, ensure_ascii=False, indent=2),
                images=frame_images,
                audios=None,
                response_json=True,
                temperature=0.2,
            )
            total_s0_cost += Decimal(str(retry_res.get("cost_yuan") or 0))
            total_s0_lat += int(retry_res.get("latency_ms") or 0)
            vision_retry_triggered = True
            if int(retry_res.get("prompt_tokens") or 0) >= ptok_first:
                res = retry_res

        raw_out = dict(res["json"] or {})
        shots = (raw_out.get("shots") or [])[:shot_budget]
        # Attach extracted original ref frame preview URLs for UI side-by-side comparison ONLY (never pixel-fed to Step 3!)
        for idx, sh in enumerate(shots):
            if idx < len(scene_segments):
                sh["ref_frame_url"] = scene_segments[idx].get("ref_frame_url") or ""
                sh["ref_frame_asset_id"] = scene_segments[idx].get("ref_frame_asset_id")
        raw_out["shots"] = shots
        out = {
            **raw_out,
            "blueprint_used": blueprint["id"] if blueprint else "",
            "detected_scenes": scene_segments,
            "audio_extracted": audio_meta,
            "reference_video_meta": ref_video_meta,
            "shot_budget": shot_budget,
        }
        warnings: list[str] = []
        if vision_retry_triggered:
            warnings.append("检测到中转接口首次未加载参考帧图像，已自动切换纯视觉帧重试拉片")
        if not shots:
            warnings.append("未拆解出分镜列表，请检查参考素材")
        elif any(not s.get("why_this_second_retains") or not s.get("why_this_shot_converts") for s in shots):
            warnings.append("部分镜头缺少留人/促单归因字段")

        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = total_s0_cost
        step.latency_ms = total_s0_lat
        step.prompt_tokens = res["prompt_tokens"]
        step.completion_tokens = res["completion_tokens"]
        step.validation_report = {
            "ok": bool(shots),
            "shots_count": len(shots),
            "has_audio_analysis": bool(audio_meta.get("has_audio")),
            "vision_retry_triggered": vision_retry_triggered,
            "warnings": warnings,
        }
        step.finished_at = utc_now()
        ensure_not_cancelled(task_id)
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step1_sofa_market: Visual-First Product Truth + Rigid vs Soft Decomposition + Scene Strategy
    # ------------------------------------------------------------------
    if step_key == "rep_step1_sofa_market":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        style_bp = r0.get("style_blueprint") or {}
        if is_generic:
            inp = {
                "product_name": snap.get("product_name") or "",
                "product_detail": snap.get("product_detail") or "",
                "human_presence": human_presence,
                "human_presence_rule": hp_rules_map.get(human_presence, hp_rules_map["hands_only"]),
                "scene_strategy": scene_strategy,
                "ref_scene_vibe": style_bp.get("ref_scene_vibe") or "",
                "narrative_archetype": style_bp.get("narrative_archetype") or "",
                "target_region": region_code,
                "market_name": market_info.get("name", region_code),
                "default_language": language,
                "image_count": len(sofa_assets),
            }
        else:
            inp = {
                "sofa_name": snap.get("product_name") or "",
                "sofa_type": sofa_type,
                "sofa_detail": snap.get("product_detail") or "",
                "sofa_dimensions": snap.get("sofa_dimensions") or "",
                "fabric_swatches": snap.get("fabric_swatches") or "",
                "custom_options": snap.get("custom_options") or "",
                "human_presence": human_presence,
                "human_presence_rule": hp_rules_map.get(human_presence, hp_rules_map["hands_only"]),
                "scene_strategy": scene_strategy,
                "ref_scene_vibe": style_bp.get("ref_scene_vibe") or "",
                "narrative_archetype": style_bp.get("narrative_archetype") or "",
                "target_region": region_code,
                "market_playbook": market_info,
                "image_count": len(sofa_assets),
            }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        binding = _resolve_rep_binding(db, ptype, "rep_step1_sofa_market")
        img_prefix = "目标商品实物图" if is_generic else "目标沙发实物图"
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=GENERIC_REP_STEP1_PROMPT if is_generic else REP_STEP1_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=[(f"{img_prefix}{i + 1}", Path(a.file_path)) for i, a in enumerate(sofa_assets[:4])],
            response_json=True,
            temperature=0.25,
        )
        out = res["json"]
        lock_rules = out.get("visual_lock_rules") or []
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = res["cost_yuan"]
        step.latency_ms = res["latency_ms"]
        step.prompt_tokens = res["prompt_tokens"]
        step.completion_tokens = res["completion_tokens"]
        step.validation_report = {
            "ok": bool(out.get("product_identity")),
            "visual_lock_count": len(lock_rules),
            "warnings": [] if lock_rules else ["未生成商品刚性锁形约束规则" if is_generic else "未生成沙发刚性锁形约束规则"],
        }
        step.finished_at = utc_now()
        ensure_not_cancelled(task_id)
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step2_script: Shot-by-Shot Replicated Script + Pre-Render Physics/Pacing QA Gate
    # ------------------------------------------------------------------
    if step_key == "rep_step2_script":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r1 = upstream.get("rep_step1_sofa_market") or {}
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()
        audio_mode = ((r0.get("viral_dna") or {}).get("audio_mode")) or "voiceover_driven"
        style_bp = r0.get("style_blueprint") or {}
        eff_audio_strategy = (
            audio_strategy
            if audio_strategy != "auto"
            else str(style_bp.get("audio_strategy") or ("native_asmr_foley" if audio_mode == "asmr_visual_driven" else "native_vo_and_foley"))
        )
        inp = {
            "viral_deconstruction": r0,
            "sofa_market_profile": r1,
            "target_duration_sec": duration,
            "shot_budget": shot_budget,
            "audio_mode": audio_mode,
            "audio_strategy": eff_audio_strategy,
            "scene_strategy": scene_strategy,
            "human_presence": human_presence,
            "human_presence_rule": hp_rules_map.get(human_presence, hp_rules_map["hands_only"]),
            "language": language,
            "target_region": region_code,
            "creative_requirements": snap.get("creative_requirements") or "",
            "diagnosis_fix_prompt": fix_prompt,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        binding = _resolve_rep_binding(db, ptype, "rep_step2_script")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=REP_STEP2_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            response_json=True,
            temperature=0.35,
        )
        out = dict(res["json"] or {})
        total_cost_s2 = Decimal(str(res["cost_yuan"] or 0))
        total_lat_s2 = int(res.get("latency_ms") or 0)
        total_ptok = int(res.get("prompt_tokens") or 0)
        total_ctok = int(res.get("completion_tokens") or 0)

        def _normalize_rep_shots(raw_obj: dict[str, Any]) -> list[dict[str, Any]]:
            s_list = (raw_obj.get("shots") or [])[:shot_budget]
            r0_shots = r0.get("shots") or []
            if not s_list:
                return []
            # Compute raw positive durations and proportionally normalize to exact 0.0 -> target `duration`
            raw_durs: list[float] = []
            for idx, sh in enumerate(s_list):
                st_raw = sh.get("start_sec")
                ed_raw = sh.get("end_sec")
                d_raw = sh.get("duration_sec")
                if d_raw is not None and float(d_raw) > 0.5:
                    d_val = float(d_raw)
                elif st_raw is not None and ed_raw is not None and float(ed_raw) > float(st_raw) + 0.5:
                    d_val = float(ed_raw) - float(st_raw)
                else:
                    d_val = float(duration) / max(1, len(s_list))
                raw_durs.append(max(1.5, d_val))
            raw_sum = sum(raw_durs) or float(duration)
            need_rescale = abs(raw_sum - float(duration)) > 0.35
            cur_t = 0.0
            for idx, sh in enumerate(s_list):
                sh["shot_no"] = idx + 1
                scaled_d = (raw_durs[idx] * float(duration) / raw_sum) if need_rescale else raw_durs[idx]
                st_sec = round(cur_t, 2)
                ed_sec = round(float(duration), 2) if idx == len(s_list) - 1 else round(cur_t + scaled_d, 2)
                cur_t = ed_sec
                sh["start_sec"] = st_sec
                sh["end_sec"] = ed_sec
                sh["duration_sec"] = round(max(1.5, ed_sec - st_sec), 2)
                if not sh.get("keyframe_mode"):
                    sh["keyframe_mode"] = "clean_product_scene"
                if idx < len(r0_shots):
                    sh["ref_frame_url"] = r0_shots[idx].get("ref_frame_url") or ""
                    sh["why_this_second_retains"] = r0_shots[idx].get("why_this_second_retains") or sh.get("retention_check") or ""
                    sh["why_this_shot_converts"] = r0_shots[idx].get("why_this_shot_converts") or sh.get("conversion_check") or ""
            return s_list

        shots = _normalize_rep_shots(out)
        out["shots"] = shots

        # Pre-Render QA Gate: detect spatial glitches / multi-hand ambiguity / rigid-soft conflicts / severe voiceover overflow!
        qa_issues = _audit_rep_script(out, duration=duration, human_presence=human_presence, language=language)
        auto_fix_issues = [i for i in qa_issues if i.get("severity") == "critical" or i.get("needs_auto_fix")]
        qa_auto_repaired = False
        if auto_fix_issues:
            try:
                ensure_not_cancelled(task_id)
                fix_payload = {
                    "qa_issues": qa_issues,
                    "human_presence": human_presence,
                    "target_duration_sec": duration,
                    "language": language,
                    "script_to_fix": out,
                }
                fix_res = invoke_llm(
                    binding.primary,
                    binding.fallbacks,
                    system_instruction=REP_QA_FIX_PROMPT,
                    user_text=json.dumps(fix_payload, ensure_ascii=False, indent=2),
                    response_json=True,
                    temperature=0.2,
                )
                fixed_json = fix_res.get("json") or {}
                if isinstance(fixed_json, dict) and fixed_json.get("shots"):
                    out = {**out, **fixed_json}
                    shots = _normalize_rep_shots(out)
                    out["shots"] = shots
                    qa_auto_repaired = True
                total_cost_s2 += Decimal(str(fix_res.get("cost_yuan") or 0))
                total_lat_s2 += int(fix_res.get("latency_ms") or 0)
                total_ptok += int(fix_res.get("prompt_tokens") or 0)
                total_ctok += int(fix_res.get("completion_tokens") or 0)
            except Exception as exc:
                logger.warning("Step 2 QA auto-repair skipped (applying deterministic fallback): %s", exc)

        # Deterministic safety net ensures critical glitches NEVER reach video generation
        _sanitize_rep_shots_deterministic(shots, human_presence=human_presence, is_generic=is_generic)
        out["shots"] = shots
        out["full_voiceover"] = " ".join(
            str(s.get("voiceover_line") or "").strip() for s in shots if str(s.get("voiceover_line") or "").strip()
        ).strip() or str(out.get("full_voiceover") or "")
        remaining_qa = _audit_rep_script(out, duration=duration, human_presence=human_presence, language=language)

        # Attach ordered original product reference manifest so the Script Review Drawer shows exact @图片1..N inputs!
        _, direct_manifest, direct_ref_preview = _build_direct_product_refs(sofa_assets, r1, max_images=6, start_index=1)
        out["direct_ref_assets"] = direct_ref_preview
        out["direct_ref_manifest"] = direct_manifest
        out["requested_human_presence"] = requested_human_presence
        out["effective_human_presence"] = human_presence
        out["effective_scene_setting"] = _resolve_effective_scene_setting(scene_strategy, r0, r1, market_info, is_generic=is_generic)

        has_critical_qa = any(i.get("severity") == "critical" for i in remaining_qa)
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = total_cost_s2
        step.latency_ms = total_lat_s2
        step.prompt_tokens = total_ptok
        step.completion_tokens = total_ctok
        step.validation_report = {
            "ok": bool(shots) and not has_critical_qa,
            "shots_count": len(shots),
            "qa_gate": {
                "initial_issues_count": len(qa_issues),
                "auto_repaired": qa_auto_repaired,
                "remaining_issues": remaining_qa,
            },
            "warnings": ([i["issue"] for i in remaining_qa] if remaining_qa else ([] if shots else ["复刻分镜脚本为空"])),
        }
        step.finished_at = utc_now()

        # Smart Auto-Approve vs Manual Script Review Gate in `script_direct` mode
        gen_mode_s2 = str(snap.get("generation_mode") or "script_direct")
        has_mounted_s2 = bool(snap.get("mounted_shot_clips"))
        ensure_not_cancelled(task_id)
        if not bool(snap.get("keyframes_approved")) and gen_mode_s2 == "script_direct" and not has_mounted_s2:
            if review_mode == "always":
                task.status = "paused"
                task.current_step = "rep_step2_script"
            elif review_mode == "smart":
                if shots and not has_critical_qa:
                    new_snap = dict(snap)
                    new_snap["auto_approved_by_ai"] = True
                    new_snap["keyframes_approved"] = True
                    task.input_snapshot = new_snap
                else:
                    task.status = "paused"
                    task.current_step = "rep_step2_script"
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step3_keyframe_fusion: Zero-Fusion Skip in `script_direct` OR Optional Scene Anchor / Clean Per-Shot Keyframes
    # ------------------------------------------------------------------
    if step_key == "rep_step3_keyframe_fusion":
        r1 = upstream.get("rep_step1_sofa_market") or {}
        r2 = upstream.get("rep_step2_script") or {}
        shots = (r2.get("shots") or [])[:shot_budget]
        rigid_parts = r1.get("rigid_lock_parts") or r1.get("visual_lock_rules") or []
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()
        mounted_clips = snap.get("mounted_shot_clips") or {}
        gen_mode = str(snap.get("generation_mode") or "script_direct")

        # Script-Direct Zero-Fusion mode (default!): skip GPT-Image completely (¥0, 0ms, zero re-draw distortion!)
        if gen_mode == "script_direct" and not mounted_clips:
            out = {
                "skipped": True,
                "keyframe_strategy": "script_direct_zero_fusion",
                "reason": "剧本直发模式：跳过AI融图，原始高清商品实拍图直喂视频大模型（0重绘失真 · 省¥0.15–0.60）",
                "fused_keyframes": [],
            }
            step.status = "skipped"
            step.input_contract = {"generation_mode": gen_mode, "skipped": True}
            step.output_contract = out
            step.tool_code = "skipped"
            step.actual_model = "direct-original-assets"
            step.cost_yuan = Decimal("0")
            step.latency_ms = 0
            step.validation_report = {"ok": True, "keyframe_strategy": "script_direct_zero_fusion", "warnings": []}
            step.started_at = utc_now()
            step.finished_at = utc_now()
            ensure_not_cancelled(task_id)
            recalc_task_progress(db, task)
            db.commit()
            return out

        need_per_shot_keyframes = (gen_mode == "per_shot") or bool(mounted_clips)
        inp = {
            "generation_mode": gen_mode,
            "need_per_shot_keyframes": need_per_shot_keyframes,
            "shots_count": len(shots),
            "rigid_lock_parts": rigid_parts,
            "ratio": ratio,
            "scene_strategy": scene_strategy,
            "target_region": region_code,
            "human_presence": human_presence,
            "diagnosis_fix_prompt": fix_prompt,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        binding = _resolve_rep_binding(db, ptype, "rep_step3_keyframe_fusion")
        # Pick Step 1's verified primary product photo for cutout & cleanly ranked product photos for fusion!
        sorted_prod_refs, _, _ = _build_direct_product_refs(sofa_assets, r1, max_images=2, start_index=1)
        primary_prod_path = sorted_prod_refs[0][0] if sorted_prod_refs else Path(sofa_assets[0].file_path)
        cut_bytes, cw, ch, cut_engine = remove_background(primary_prod_path.read_bytes(), prefer_rembg=True)
        cut_asset = _save_asset(
            db, kind="image", filename="prod_cutout.png" if is_generic else "sofa_cutout.png", content_type="image/png",
            data=cut_bytes, meta={"task_id": task_id, "engine": cut_engine, "w": cw, "h": ch},
        )
        artifact_ids = [cut_asset.id]
        total_cost = Decimal("0")

        rigid_txt, _ = _format_rigid_and_soft_rules(r1)
        lock_suffix = f" STRICT PRODUCT STRUCTURE LOCK: {rigid_txt}." if rigid_txt else ""
        fix_suffix = f" REVISION FIX: {fix_prompt}" if fix_prompt else ""
        light_anchor = str(r1.get("lighting_anchor_en") or "")
        light_suffix = f" LIGHTING: {light_anchor}." if light_anchor else ""

        # PASS 1: Generate 100% CLEAN Master Scene Anchor (ZERO people, ZERO fake hands, ZERO text!)
        ensure_not_cancelled(task_id)
        fallback_setting = _resolve_effective_scene_setting(scene_strategy, upstream.get("rep_step0_deconstruct") or {}, r1, market_info, is_generic=is_generic)
        master_prompt = (
            str(
                r1.get("master_scene_prompt_en")
                or r1.get("master_living_room_prompt_en")
                or f"Editorial commercial photography placing the EXACT target product from the reference images into a {fallback_setting}, preserving exact silhouette, label details, material and true color 100%, natural soft daylight, realistic contact shadows."
            )
            + f"{lock_suffix}{light_suffix}{fix_suffix} STRICTLY ZERO people, ZERO hands, ZERO text, ZERO logo, ZERO watermark."
        ).strip()
        pass1_refs = [Path(cut_asset.file_path)] + [p for p, _ in sorted_prod_refs]
        master_res = generate_fused_scene_image(
            binding.primary,
            binding.fallbacks,
            ref_paths=pass1_refs,
            prompt=master_prompt,
            aspect_ratio=ratio,
        )
        master_asset = _save_asset(
            db,
            kind="image",
            filename="sofa_master_living_room.png",
            content_type=master_res["mime_type"],
            data=master_res["image_bytes"],
            meta={"task_id": task_id, "role": "master_anchor", "model": master_res["model"]},
        )
        artifact_ids.append(master_asset.id)
        total_cost += Decimal(str(master_res["cost_yuan"]))

        fused_frames: list[dict[str, Any]] = []
        if need_per_shot_keyframes:
            # PASS 2 (per_shot / Hybrid ONLY): Clean per-shot camera angles — NEVER inject fake frozen hands into clean_product_scene!
            cascade_refs = [Path(master_asset.file_path)] + [p for p, _ in sorted_prod_refs]
            for idx, sh in enumerate(shots, 1):
                ensure_not_cancelled(task_id)
                kf_mode = str(sh.get("keyframe_mode") or "clean_product_scene")
                base_fp = str(
                    sh.get("scene_fusion_prompt_en")
                    or f"Keep the EXACT same setting, lighting and EXACT target product from Reference 1. Camera framing for shot {idx}."
                )
                if kf_mode == "aligned_start_pose" and human_presence == "local_talent":
                    pose_clause = "Person naturally seated squarely ON the front seat facing forward (NEVER behind backrest)."
                else:
                    pose_clause = "Clean product-in-scene camera angle ONLY: STRICTLY ZERO hands, ZERO arms, ZERO people in this static starting frame."
                fp = f"{base_fp} {pose_clause}{lock_suffix}{light_suffix}{fix_suffix} Zero text, zero logo, zero watermark.".strip()
                img_res = generate_fused_scene_image(
                    binding.primary,
                    binding.fallbacks,
                    ref_paths=cascade_refs,
                    prompt=fp,
                    aspect_ratio=ratio,
                )
                fa = _save_asset(
                    db,
                    kind="image",
                    filename=f"sofa_shot_{idx}.png",
                    content_type=img_res["mime_type"],
                    data=img_res["image_bytes"],
                    meta={"task_id": task_id, "shot_no": idx, "keyframe_mode": kf_mode, "model": img_res["model"]},
                )
                artifact_ids.append(fa.id)
                total_cost += Decimal(str(img_res["cost_yuan"]))
                override_cid = mounted_clips.get(str(idx)) or mounted_clips.get(idx) or None
                fused_frames.append({
                    "shot_no": idx,
                    "version": 1,
                    "keyframe_mode": kf_mode,
                    "shot_routing_class": sh.get("shot_routing_class") or "space_dolly",
                    "asset_id": fa.id,
                    "url": f"/api/v1/assets/{fa.id}/content",
                    "ref_frame_url": sh.get("ref_frame_url") or "",
                    "override_clip_asset_id": override_cid,
                    "model": img_res["model"],
                    "prompt": fp,
                })
        else:
            # Native Multi-Shot mode: Master Anchor is the single clean hero scene anchor (saves ¥0.45 & prevents cross-frame image conflict!)
            for idx, sh in enumerate(shots, 1):
                fused_frames.append({
                    "shot_no": idx,
                    "version": 1,
                    "keyframe_mode": "master_anchor_shared",
                    "shot_routing_class": sh.get("shot_routing_class") or "space_dolly",
                    "asset_id": master_asset.id,
                    "url": f"/api/v1/assets/{master_asset.id}/content",
                    "ref_frame_url": sh.get("ref_frame_url") or "",
                    "override_clip_asset_id": None,
                    "model": master_res["model"],
                    "prompt": master_prompt,
                })

        out = {
            "cutout_asset_id": cut_asset.id,
            "cutout_url": f"/api/v1/assets/{cut_asset.id}/content",
            "cutout_engine": cut_engine,
            "master_anchor_asset_id": master_asset.id,
            "master_anchor_url": f"/api/v1/assets/{master_asset.id}/content",
            "keyframe_strategy": "per_shot_clean_angles" if need_per_shot_keyframes else "master_anchor_only",
            "fused_keyframes": fused_frames,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = binding.primary.model_name
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = artifact_ids
        step.validation_report = {
            "ok": bool(fused_frames),
            "keyframes_count": len(fused_frames),
            "master_locked": True,
            "keyframe_strategy": out["keyframe_strategy"],
            "warnings": [],
        }
        step.finished_at = utc_now()

        # Human-in-the-Loop Keyframe Review Pause Gate
        ensure_not_cancelled(task_id)
        if not bool(snap.get("keyframes_approved")):
            if review_mode == "always":
                task.status = "paused"
                task.current_step = "rep_step3_keyframe_fusion"
            elif review_mode == "smart" and not fused_frames:
                task.status = "paused"
                task.current_step = "rep_step3_keyframe_fusion"
            elif review_mode == "smart":
                new_snap = dict(snap)
                new_snap["auto_approved_by_ai"] = True
                new_snap["keyframes_approved"] = True
                task.input_snapshot = new_snap
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step4_shot_video_tts: Model-Aware Native Multi-Shot OR Per-Shot Routed 5s Video (Native Audio First!)
    # ------------------------------------------------------------------
    if step_key == "rep_step4_shot_video_tts":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r1 = upstream.get("rep_step1_sofa_market") or {}
        r2 = upstream.get("rep_step2_script") or {}
        r3 = upstream.get("rep_step3_keyframe_fusion") or {}
        keyframes = r3.get("fused_keyframes") or []
        shots = (r2.get("shots") or [])[:shot_budget]
        master_asset = db.get(Asset, r3.get("master_anchor_asset_id")) if r3.get("master_anchor_asset_id") else None

        gen_mode = str(snap.get("generation_mode") or "script_direct")
        audio_mode = ((r0.get("viral_dna") or {}).get("audio_mode")) or "voiceover_driven"
        style_bp = r0.get("style_blueprint") or {}
        eff_audio_strategy = (
            audio_strategy
            if audio_strategy != "auto"
            else str(style_bp.get("audio_strategy") or ("native_asmr_foley" if audio_mode == "asmr_visual_driven" else "native_vo_and_foley"))
        )
        voiceover_enabled = bool(snap.get("voiceover_enabled", audio_mode != "asmr_visual_driven"))
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()

        # Checkpoint recovery: reuse any shots already succeeded in a prior failed attempt of this same task!
        existing_clips_by_no: dict[int, dict[str, Any]] = {}
        prev_attempts = db.scalars(
            select(TaskStep)
            .where(TaskStep.task_id == task_id, TaskStep.step_key == "rep_step4_shot_video_tts")
            .order_by(TaskStep.attempt_no.asc())
        ).all()
        for pa in prev_attempts:
            for c in (pa.output_contract or {}).get("shot_clips") or []:
                cpath = Path(c.get("clip_path") or "")
                if c.get("shot_no") and cpath.is_file():
                    existing_clips_by_no[int(c["shot_no"])] = dict(c)

        # Also support pre-seeded reusable clips (used by low-cost Hook Remix reusing shots 2..N at ¥0!)
        for c in snap.get("preseeded_shot_clips") or []:
            cpath = Path(c.get("clip_path") or "")
            if c.get("shot_no") and cpath.is_file() and int(c["shot_no"]) not in existing_clips_by_no:
                existing_clips_by_no[int(c["shot_no"])] = dict(c)

        # If any hybrid override clips or preseeded clips exist, automatically use per_shot mode
        has_mounted_hybrid = any(bool(k.get("override_clip_asset_id")) for k in keyframes) or bool(existing_clips_by_no)
        if gen_mode == "per_shot" or has_mounted_hybrid:
            effective_mode = "per_shot"
        elif gen_mode == "script_direct":
            effective_mode = "script_direct"
        else:
            effective_mode = "native_multishot"

        inp = {
            "generation_mode": effective_mode,
            "requested_mode": gen_mode,
            "audio_strategy": eff_audio_strategy,
            "shots_count": len(shots),
            "reused_shots": sorted(existing_clips_by_no.keys()),
            "duration": duration,
            "ratio": ratio,
            "resolution": resolution,
            "voiceover_enabled": voiceover_enabled,
        }
        ensure_not_cancelled(task_id)
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        binding = _resolve_rep_binding(
            db, ptype, "rep_step4_shot_video_tts", override_primary_code=snap.get("video_model_id")
        )
        settings = get_settings()
        step_warnings: list[str] = []

        if effective_mode in {"script_direct", "native_multishot"} or not shots:
            # Unified 1-Call Dispatch (Seedance 2.5 / 2.0 sweet spot: unified lighting, person, native 48kHz audio, 1x billing!)
            req_model = snap.get("video_model_id") or binding.primary.model_name
            model_profile = _detect_video_model_profile(req_model)

            ref_paths: list[tuple[Path, str | None]] = []
            ref_manifest: list[str] = []
            direct_ref_preview: list[dict[str, Any]] = []

            if effective_mode == "script_direct":
                # Zero-Fusion Direct Mode: feed user's ORIGINAL real product photos sorted by primary_image_index!
                ref_paths, ref_manifest, direct_ref_preview = _build_direct_product_refs(
                    sofa_assets, r1, max_images=6, start_index=1
                )
            else:
                # Scene-Anchor Mode: @图片1 = Clean Master Scene Anchor, @图片2..4 = Ordered Original Product Photos
                if master_asset and Path(master_asset.file_path).is_file():
                    ref_paths.append((Path(master_asset.file_path), master_asset.tos_key))
                    ref_manifest.append(
                        "- @图片1 ：全片干净母版场景锚点图（100% 锁定空间环境、地面/承托物材质、单一自然光源与商品整体比例；无人物无手部）"
                    )
                    direct_ref_preview.append({
                        "ref_tag": "@图片1",
                        "asset_id": master_asset.id,
                        "url": f"/api/v1/assets/{master_asset.id}/content",
                        "role": "master_anchor",
                        "role_label": "干净母版场景锚点",
                    })
                p_paths, p_manifest, p_prev = _build_direct_product_refs(
                    sofa_assets, r1, max_images=3, start_index=len(ref_paths) + 1
                )
                ref_paths.extend(p_paths)
                ref_manifest.extend(p_manifest)
                direct_ref_preview.extend(p_prev)

            prompt = _compile_native_multishot_prompt(
                model_profile=model_profile,
                duration=duration,
                ratio=ratio,
                language=language,
                market_info=market_info,
                sofa_type_label=sofa_type_label,
                human_presence=human_presence,
                audio_strategy=eff_audio_strategy,
                voiceover_enabled=voiceover_enabled,
                r0=r0,
                r1=r1,
                r2=r2,
                shots=shots,
                ref_manifest=ref_manifest,
                scene_strategy=scene_strategy,
                fix_prompt=fix_prompt,
                is_generic=is_generic,
            )
            raw_mp4 = settings.media_path / "generated" / f"{task.id}_rep_raw.mp4"
            video_client = build_video_client(binding.primary)
            yy_res = _call_video_client(
                video_client,
                db,
                prompt=prompt,
                duration=duration,
                ratio=ratio,
                resolution=resolution,
                image_paths=ref_paths,
                audio_paths=(),
                requested_model_id=req_model,
                use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
                allowed_families=snap.get("video_families"),
                timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
                poll_seconds=settings.VIDEO_POLL_SECONDS,
                output_path=raw_mp4,
                on_submitted=lambda tid, mod: (
                    setattr(step, "external_task_id", tid),
                    setattr(step, "actual_model", mod),
                    db.commit(),
                ),
                idempotency_seed=f"{task.id}:{step.id}:{effective_mode}",
                should_cancel=lambda: is_task_cancelled(task.id),
            )
            ensure_not_cancelled(task_id)
            total_cost = Decimal(str(yy_res["cost_yuan"]))
            vo_asset_id = None
            full_vo = str(r2.get("full_voiceover") or "").strip()
            tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
            use_ext_tts = _should_use_external_tts(eff_audio_strategy, model_profile, voiceover_enabled)
            if use_ext_tts and tts_tool and tts_tool.api_key and full_vo:
                try:
                    lang_code = _resolve_tts_lang(language, region_code)
                    tts_res = synthesize_tts(tts_tool, text=full_vo, language=lang_code)
                    va = _save_asset(
                        db, kind="audio", filename="sofa_vo.mp3", content_type=tts_res["mime_type"],
                        data=tts_res["audio_bytes"], meta={"task_id": task_id, "voice": tts_res["voice"], "lang": lang_code},
                    )
                    vo_asset_id = va.id
                    total_cost += Decimal(str(tts_res["cost_yuan"]))
                except Exception as exc:
                    msg = f"外部 TTS 降级为视频原生音轨：{str(exc)[:180]}"
                    step_warnings.append(msg)
                    logger.warning("Unified dispatch external TTS fallback to native video audio: %s", exc)

            out = {
                "generation_mode": effective_mode,
                "model_family": model_profile["family"],
                "audio_strategy": eff_audio_strategy,
                "raw_video_path": str(raw_mp4),
                "model": yy_res["model"],
                "resolution": yy_res["resolution"],
                "yy_task_id": yy_res["yy_task_id"],
                "voiceover_asset_id": vo_asset_id,
                "ref_manifest": ref_manifest,
                "direct_ref_assets": direct_ref_preview,
                "compiled_prompt": prompt,
                "shot_clips": [],
            }
            step.actual_model = yy_res["model"]
            step.external_task_id = yy_res["yy_task_id"]
        else:
            # High-fidelity Per-Shot Routed 5s Generation with Per-Shot Checkpoint Persistence
            kf_by_no = {int(k.get("shot_no") or i + 1): k for i, k in enumerate(keyframes)}
            shot_clips: list[dict[str, Any]] = []
            total_cost = Decimal("0")
            models_used: list[str] = []

            for sh in shots:
                ensure_not_cancelled(task_id)
                sno = int(sh.get("shot_no") or 1)
                if sno in existing_clips_by_no:
                    reused = dict(existing_clips_by_no[sno])
                    reused["reused"] = True
                    reused["hook_text"] = str(sh.get("on_screen_hook_text") or reused.get("hook_text") or "")
                    reused["voiceover_text"] = str(sh.get("voiceover_line") or reused.get("voiceover_text") or "")
                    shot_clips.append(reused)
                    if reused.get("model"):
                        models_used.append(str(reused["model"]))
                    continue

                clip_rec, c_cost = _generate_single_shot_video_clip(
                    db,
                    task=task,
                    step=step,
                    binding=binding,
                    shot=sh,
                    keyframe=kf_by_no.get(sno),
                    master_anchor_asset=master_asset,
                    sofa_assets=sofa_assets,
                    r1=r1,
                    r2=r2,
                    market_info=market_info,
                    language=language,
                    region_code=region_code,
                    ratio=ratio,
                    resolution=resolution,
                    voiceover_enabled=voiceover_enabled,
                    audio_strategy=eff_audio_strategy,
                    human_presence=human_presence,
                    fix_instruction=fix_prompt,
                    version_no=1,
                )
                if clip_rec.get("tts_warning"):
                    step_warnings.append(str(clip_rec["tts_warning"]))
                shot_clips.append(clip_rec)
                total_cost += c_cost
                models_used.append(str(clip_rec.get("model") or binding.primary.model_name))
                # Incremental checkpoint commit after EVERY shot so partial failures never waste completed shots!
                ensure_not_cancelled(task_id)
                step.output_contract = {
                    "generation_mode": "per_shot",
                    "audio_strategy": eff_audio_strategy,
                    "shot_clips": shot_clips,
                    "model": models_used[-1],
                    "resolution": resolution,
                }
                step.cost_yuan = total_cost
                db.commit()

            out = {
                "generation_mode": "per_shot",
                "audio_strategy": eff_audio_strategy,
                "shot_clips": shot_clips,
                "model": models_used[0] if models_used else binding.primary.model_name,
                "resolution": resolution,
                "yy_task_id": next((c.get("yy_task_id") for c in shot_clips if c.get("yy_task_id")), ""),
            }
            step.actual_model = out["model"]

        ensure_not_cancelled(task_id)
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.validation_report = {
            "ok": True,
            "generation_mode": out["generation_mode"],
            "shots_generated": len(out.get("shot_clips") or []) or len(shots),
            "warnings": step_warnings,
        }
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step5_edit_pack: Unified Audio-Preserving Commercial Packager + Zero-Overlap TikTok Overlays
    # ------------------------------------------------------------------
    if step_key == "rep_step5_edit_pack":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r2 = upstream.get("rep_step2_script") or {}
        r3 = upstream.get("rep_step3_keyframe_fusion") or {}
        r4 = upstream.get("rep_step4_shot_video_tts") or {}
        shot_clips = r4.get("shot_clips") or []
        raw_path = Path(r4.get("raw_video_path") or "") if r4.get("raw_video_path") else None

        if not shot_clips and (not raw_path or not raw_path.is_file()):
            raise RuntimeError("成片包装缺少上游生成视频")

        show_hook_text = bool(snap.get("show_hook_text", True))
        show_subtitles = bool(snap.get("show_subtitles", True))
        show_cta_card = bool(snap.get("show_cta_card", True))
        cta_card = (r2.get("cta_card") or {}) if show_cta_card else None
        style_bp = r0.get("style_blueprint") or {}
        eff_overlay_style = overlay_style or str(style_bp.get("recommended_overlay_style") or "minimal_editorial")

        inp = {
            "generation_mode": r4.get("generation_mode", "native_multishot"),
            "shot_clips_count": len(shot_clips),
            "ratio": ratio,
            "overlay_style": eff_overlay_style,
            "show_hook_text": show_hook_text,
            "show_subtitles": show_subtitles,
            "cta_card": cta_card or {},
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        ensure_not_cancelled(task_id)
        started = time.monotonic()
        vid_id = new_id("vid")
        final_mp4 = get_settings().media_path / "videos" / f"{vid_id}.mp4"
        pack_res: dict[str, Any] = {}

        if shot_clips:
            pack_res = ffmpeg_compose_tiktok_ad(
                shot_items=shot_clips,
                output_path=final_mp4,
                aspect_ratio=ratio,
                resolution=str(r4.get("resolution") or resolution),
                show_hook_text=show_hook_text,
                show_subtitles=show_subtitles,
                cta_card=cta_card,
                bgm_path=None,
                overlay_style=eff_overlay_style,
                preserve_native_audio=True,
            )
        else:
            # Unified commercial packaging for native_multishot / single_pass too: preserves native 48kHz audio + zero-overlap ASS!
            vo_path_str = ""
            if r4.get("voiceover_asset_id"):
                va = db.get(Asset, r4["voiceover_asset_id"])
                if va and Path(va.file_path).is_file():
                    vo_path_str = va.file_path
            raw_meta = probe_video_meta(raw_path)
            actual_sec = round(max(2.0, (raw_meta.get("duration_ms") or duration * 1000) / 1000.0), 2)
            # Build proportional timeline_overrides from Step 2 script shots so multi-shot Hooks & Subtitles align accurately
            script_shots = r2.get("shots") or []
            tl_overrides: list[dict[str, Any]] = []
            if script_shots:
                raw_sum = sum(max(1.0, float(s.get("duration_sec") or 3.5)) for s in script_shots)
                cur_t = 0.0
                for idx_s, sh in enumerate(script_shots):
                    sh_dur = actual_sec * (max(1.0, float(sh.get("duration_sec") or 3.5)) / max(0.1, raw_sum))
                    nxt_t = actual_sec if idx_s == len(script_shots) - 1 else round(cur_t + sh_dur, 2)
                    tl_overrides.append({
                        "shot_no": sh.get("shot_no", idx_s + 1),
                        "timeline_start": round(cur_t, 2),
                        "timeline_end": round(nxt_t, 2),
                        "duration_sec": round(nxt_t - cur_t, 2),
                        "hook_text": sh.get("on_screen_hook_text") or "",
                        "voiceover_text": sh.get("voiceover_line") or "",
                    })
                    cur_t = nxt_t

            pack_res = ffmpeg_compose_tiktok_ad(
                shot_items=[{
                    "shot_no": 1,
                    "clip_path": str(raw_path),
                    "target_sec": actual_sec,
                    "audio_path": vo_path_str,
                    "hook_text": "",
                    "voiceover_text": "",
                }],
                output_path=final_mp4,
                aspect_ratio=ratio,
                resolution=str(r4.get("resolution") or resolution),
                show_hook_text=show_hook_text,
                show_subtitles=show_subtitles,
                cta_card=cta_card,
                bgm_path=None,
                overlay_style=eff_overlay_style,
                preserve_native_audio=True,
                timeline_overrides=tl_overrides or None,
            )

        meta = probe_video_meta(final_mp4)
        sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
        kfs = r3.get("fused_keyframes") or []
        direct_refs = r4.get("direct_ref_assets") or r2.get("direct_ref_assets") or []
        poster_id = (
            r3.get("master_anchor_asset_id")
            or (kfs[0]["asset_id"] if kfs else None)
            or (direct_refs[0]["asset_id"] if direct_refs else None)
            or sofa_assets[0].id
        )

        ensure_not_cancelled(task_id)
        vid = VideoRecord(
            id=vid_id,
            org_id=task.org_id,
            created_by=task.user_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=(
                f"{duration}s · {r4.get('resolution', resolution)} · {ratio} · {region_code}"
                if is_generic
                else f"{duration}s · {r4.get('resolution', resolution)} · {ratio} · {region_code} · {sofa_type_label}"
            ),
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(final_mp4),
            poster_asset_id=poster_id,
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=str(r4.get("model") or "yy-v-z02g"),
            total_cost_yuan=Decimal(str(task.total_cost_yuan or 0)),
        )
        db.add(vid)
        task.final_video_id = vid_id
        task.status = "completed"
        task.completed_at = utc_now()

        has_audio = bool(pack_res.get("has_audio_track", probe_has_audio_stream(final_mp4)))
        audio_src = str(pack_res.get("audio_source") or ("native_video_audio" if has_audio else "silent"))
        out = {
            "video_id": vid_id,
            "video_url": f"/api/v1/videos/{vid_id}/content",
            "sha256": sha,
            "size_bytes": meta["size_bytes"],
            "duration_ms": meta["duration_ms"],
            "overlays_burned": bool(pack_res.get("overlays_burned", False)),
            "overlay_style": eff_overlay_style,
            "has_audio_track": has_audio,
            "audio_source": audio_src,
            "timeline_shots": pack_res.get("timeline_shots") or [],
            "viral_dna": r0.get("viral_dna") or {},
            "cta_card": cta_card or {},
        }
        pack_warnings: list[str] = []
        if not has_audio:
            pack_warnings.append("最终成片未检测到音频流，请检查源视频模型音频或 TTS 账户余额")
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = "local-ffmpeg"
        step.actual_model = "ffmpeg"
        step.cost_yuan = Decimal("0")
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = [vid_id]
        step.validation_report = {"ok": True, "has_audio_track": has_audio, "audio_source": audio_src, "warnings": pack_warnings}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    raise ValueError(f"Unknown sofa_replicate step_key: {step_key}")
