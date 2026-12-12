"""Pipeline H: 商业视频 · UGC 种草引擎（反广告感手机实拍 · 极速 3 步链路 · 极致跑量矩阵）.

Engineered specifically to defeat the 0.8-second viewer "ad radar":
- ugc_step1_script (llm_queue, ~10-15s, ~¥0.10):
    1-call merged Multimodal Product Truth + Authentic Creator Persona Lock + 4-Beat Anti-Ad UGC Script
    + Built-in Anti-Sales-Speak / Word-Budget / Anti-Glitch QA Gate + Smart Auto-Approve.
- ugc_step2_video_gen (video_queue, 1×15s single-pass, ¥0 image fusion, ¥0 external TTS):
    Smartphone handheld 24-28mm visual & vocal compiler (suppressing studio key light / cinema gloss / announcer voice).
    Supports `volume_s20` (Seedance 2.0 `yy-v-s72d` ~¥1.30/15s for high-volume matrix testing)
    and `pro_s25` (Seedance 2.5 `yy-v-t25a` / `yy-v-z02g` ~¥3.30 for ultra-natural lip-sync & skin texture).
- ugc_step3_master_pack (render_queue, ~4s, ¥0):
    Local FFmpeg restrained native TikTok/Xiaohongshu caption burn-in (no loud ad banners by default),
    native audio loudness normalization, and VideoRecord persistence with full `created_by` attribution.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import (
    Asset,
    HostProfile,
    LocationProfile,
    Task,
    VideoRecord,
    YYModelCatalog,
    new_id,
    utc_now,
)
from app.pipelines.contracts import (
    ensure_not_cancelled,
    get_latest_step,
    is_task_cancelled,
    load_upstream_contracts,
    recalc_task_progress,
)
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import (
    extract_frame_at_timestamp,
    ffmpeg_compose_tiktok_ad,
    probe_has_audio_stream,
    probe_video_meta,
)
from app.providers.registry import get_default_tool_by_category, get_tool, resolve_step_binding
from app.providers.tts_client import synthesize_tts
from app.providers.video_factory import build_video_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 6 High-Converting Authentic UGC Seeding Formats
# ---------------------------------------------------------------------------
UGC_FORMATS: dict[str, dict[str, Any]] = {
    "ugc_honest_review": {
        "id": "ugc_honest_review",
        "name": "实话实说测评（先抑后扬）",
        "tag": "全品类信任王牌",
        "hands_only": False,
        "hook_formula": "0–3s 真实犹豫/微吐槽破冰 → 拿出实物上手实测 → 近景细节佐证 → 朋友式大实话安利",
        "beats_preview": [
            {"time": "0–3s", "role": "微吐槽破冰", "desc": "手持自拍感开场：“老实说我一开始以为是智商税…”"},
            {"time": "3–7s", "role": "上手展示", "desc": "自然拿起真实商品展示外观细节与日常尺寸参照"},
            {"time": "7–12s", "role": "感官实测", "desc": "近景实操演示核心体验（质地/效果/真实拟音）"},
            {"time": "12–15s", "role": "大实话收尾", "desc": "点出最打动自己的 1 个理由，像给闺蜜安利一样自然收口"},
        ],
        "director_blueprint": (
            "先抑后扬真实买家测评：0-3s 素人略带轻微犹豫/真实吐槽感开场（先承认自己原本怀疑或给一个无伤大雅的小前提），瞬间打消广告戒备；"
            "3-7s 随手拿起目标商品展示真实外观（零变形锁形）；"
            "7-12s 切近景或第一视角亲手使用/实测，用真实肉眼可见的质地、光泽或效果说话；"
            "12-15s 真诚总结“用了之后真回不去了”，轻快口语结尾不硬推。"
        ),
    },
    "ugc_unbox_first": {
        "id": "ugc_unbox_first",
        "name": "真实快递开箱初体验",
        "tag": "礼盒 / 食品 / 3C / 颜值品",
        "hands_only": False,
        "hook_formula": "0–3s 刚收快递随手拍拆封 → 第一眼颜值/细节惊喜 → 迫不及待现场试用 → 分享真实初印象",
        "beats_preview": [
            {"time": "0–3s", "role": "拆箱钩子", "desc": "窗边桌面随手拆封：“等了一周的快递终于到了！”"},
            {"time": "3–7s", "role": "第一眼细节", "desc": "取出商品近景细看质感、配色与包装做工（100% 锁形）"},
            {"time": "7–12s", "role": "现场初试", "desc": "当场打开/倒出/戴上/试用，捕捉真实惊喜微表情与拟音"},
            {"time": "12–15s", "role": "种草定格", "desc": "自然点评第一印象，画面干净稳态收尾"},
        ],
        "director_blueprint": (
            "第一视角/自拍混合真实开箱：0-3s 居家桌前自然光拆开快递/取出商品，带真实纸盒/开盖拟音；"
            "3-7s 把商品举近手机镜头展示真实轮廓、质感与精致细节（严格锁形）；"
            "7-12s 现场立刻试用/品尝/开机实测，流露自然不浮夸的惊喜反应；"
            "12-15s 一句真实口语安利收尾。"
        ),
    },
    "ugc_grwm_daily": {
        "id": "ugc_grwm_daily",
        "name": "GRWM 边用边聊随手拍",
        "tag": "美妆 / 个护 / 营养 / 便携",
        "hands_only": False,
        "hook_formula": "0–3s 日常准备出门边聊边拿 → 顺手使用展示真实体感 → 自然分享最近离不开的理由 → 轻松种草",
        "beats_preview": [
            {"time": "0–3s", "role": "日常切入", "desc": "梳妆台/桌边手机架拍，像和朋友视频一样随性聊天"},
            {"time": "3–7s", "role": "顺手登场", "desc": "自然拿起目标商品放进日常流程，毫无硬广生硬感"},
            {"time": "7–12s", "role": "真实上身", "desc": "亲手涂抹/冲泡/使用并拉近给到真实质感与好状态"},
            {"time": "12–15s", "role": "顺口安利", "desc": "轻松一句“最近每天都离不开它”，自然落幅"},
        ],
        "director_blueprint": (
            "GRWM（Get Ready With Me）高留存生活随手拍：手机固定或轻手持架在梳妆台/餐桌/洗漱台前，自然晨光。"
            "0-3s 素人边整理/忙手头事边像聊天一样抛出日常痛点；"
            "3-7s 顺手拿起目标商品（瓶身/外观清晰面向镜头锁形）；"
            "7-12s 真实演示上手使用过程与细腻质感反馈；"
            "12-15s 呈现满意松弛的微笑状态，顺口种草收尾。"
        ),
    },
    "ugc_compare_switch": {
        "id": "ugc_compare_switch",
        "name": "踩坑对比 · 为什么换它",
        "tag": "升级替代 / 性价比 / 家居",
        "hands_only": False,
        "hook_formula": "0–3s 吐槽之前踩过的雷 → 展示换上这款后的肉眼差距 → 关键结构/细节特写 → 省钱避坑建议",
        "beats_preview": [
            {"time": "0–3s", "role": "踩坑共鸣", "desc": "“以前买过一堆踩雷的，直到换了它才懂差距…”"},
            {"time": "3–7s", "role": "亮点直击", "desc": "把目标商品举到镜头前直指最解决痛点的核心设计"},
            {"time": "7–12s", "role": "对比实证", "desc": "近景实测展示顺滑/好用/真材实料的肉眼差异"},
            {"time": "12–15s", "role": "避坑总结", "desc": "干脆一句避坑建议，引导直接抄作业"},
        ],
        "director_blueprint": (
            "高转化避坑对比口吻：0-3s 一针见血吐槽同类旧品常见通病（不提竞品商标，纯讲真实生活痛点）；"
            "3-7s 拿出目标商品清晰展示核心差异化结构/材质（100% 锁死外观）；"
            "7-12s 实测验证为什么它能彻底解决老痛点，配清晰物理细节与拟音；"
            "12-15s 一句“早买早省心，直接抄作业”自然收口。"
        ),
    },
    "ugc_pov_hands": {
        "id": "ugc_pov_hands",
        "name": "第一视角纯手部实测",
        "tag": "不露脸 · 极致真实 · 零人脸风险",
        "hands_only": True,
        "hook_formula": "0–3s 手机俯拍/第一视角开干 → 纯手部拆封实操演示 → 微距质感与真实拟音 → 轻松画外音种草",
        "beats_preview": [
            {"time": "0–3s", "role": "POV 开场", "desc": "手机第一视角手部入画直接开启实操，配随性画外音"},
            {"time": "3–7s", "role": "细节展示", "desc": "单手翻转/轻触展示商品真实轮廓、材质与工艺细节"},
            {"time": "7–12s", "role": "沉浸实测", "desc": "一左一右双手真实演示使用过程与清晰操作拟音"},
            {"time": "12–15s", "role": "干净定格", "desc": "手部轻放稳态收尾，画外音利落点出购买理由"},
        ],
        "director_blueprint": (
            "纯第一视角手部 POV 实拍（全片不露脸，仅同一位素人的手部 + 真实商品 + 日常生活台面）："
            "0-3s 手机自然手持微动视角，单手拿起/打开商品搭配随性真实的画外音开场；"
            "3-7s 近景稳定展示商品主外观、配色与细节（严格锁形，零额外手臂）；"
            "7-12s 双手配合完成核心实测动作（倒出/涂抹/按压/擦拭/装配），突出真实 ASMR 操作拟音；"
            "12-15s 商品稳稳放回阳光台面，画外音自然种草收尾。"
        ),
    },
    "ugc_repurchase_share": {
        "id": "ugc_repurchase_share",
        "name": "真实回购 · 忍不住安利",
        "tag": "复购快消 / 食品 / 日用",
        "hands_only": False,
        "hook_formula": "0–3s 亮出“这是我第 N 次回购” → 边用边讲为什么全家/朋友都爱 → 细节佐证 → 真诚推荐",
        "beats_preview": [
            {"time": "0–3s", "role": "回购钩子", "desc": "“真不是吹，这已经是我今年回购第 3 次了…”"},
            {"time": "3–7s", "role": "高频场景", "desc": "真实日常场景里顺手拿出使用，极具长期真实感"},
            {"time": "7–12s", "role": "质感背书", "desc": "近景拉近呈现经得起考验的品质与体验细节"},
            {"time": "12–15s", "role": "朋友推荐", "desc": "真诚一句“还在犹豫的闭眼冲”，自然温暖收口"},
        ],
        "director_blueprint": (
            "老客复购口碑种草：0-3s 素人亲切对镜直接亮出复购事实建立超强信任背书；"
            "3-7s 在真实居家/桌面日常环境中自然拿起商品使用；"
            "7-12s 给到近景真实细节与令人舒适的体验反应；"
            "12-15s 像和好朋友聊天一样自然推荐，镜头落稳态。"
        ),
    },
}

# 4 Real-Person Creator Personas (anti-model, everyday relatable)
UGC_PERSONAS: dict[str, dict[str, Any]] = {
    "everyday_friend": {
        "id": "everyday_friend",
        "name": "真实买家 / 闺蜜感",
        "tag": "自然亲切 · 通杀",
        "appearance_en": "Relatable everyday woman in her late 20s with natural skin texture, minimal everyday makeup, casual relaxed knit tee or hoodie, messy-chic natural hair — looks like a real friend filming on her phone, NOT a studio model",
        "voice_en": "Warm casual authentic friend-to-friend phone mic voice with natural conversational pauses and genuine enthusiasm, zero sales announcer cadence",
        "setting_en": "Lived-in sunlit home table or bedroom corner with soft natural window light and subtle everyday items (coffee mug, notebook, plant)",
    },
    "picky_reviewer": {
        "id": "picky_reviewer",
        "name": "挑剔成分党 / 测评派",
        "tag": "理性重实测 · 高客单",
        "appearance_en": "Sharp candid everyday reviewer in their early 30s wearing clean minimalist casual shirt or sweater, natural skin texture, observant expressive eyes, authentic unpolished phone camera framing",
        "voice_en": "Candid articulate matter-of-fact reviewer voice, slight thoughtful pause before praising details, crisp close-mic smartphone clarity",
        "setting_en": "Bright clean daylight desk or bathroom vanity counter with natural window lighting, honest unretouched documentary feel",
    },
    "busy_pro": {
        "id": "busy_pro",
        "name": "熬夜打工人 / 效率派",
        "tag": "省时救急 · 办公居家",
        "appearance_en": "Relatable young professional in their late 20s in relaxed everyday workwear (soft cotton shirt or casual cardigan), authentic slightly tired-to-relieved expression, handheld smartphone perspective",
        "voice_en": "Fast-paced relatable everyday commuter/office voice, candid humor about saving time and avoiding hassle",
        "setting_en": "Real sunlit modern home office desk or apartment counter with laptop edge and warm afternoon daylight",
    },
    "home_mom": {
        "id": "home_mom",
        "name": "居家宝妈 / 务实派",
        "tag": "重安全省心与耐用",
        "appearance_en": "Warm practical mom in her early 30s with hair tied back casually, comfortable neutral loungewear, authentic friendly smile and natural skin texture, real home smartphone video feel",
        "voice_en": "Sincere grounded reassuring mom-to-mom conversational voice, focused on practical daily peace of mind and real value",
        "setting_en": "Bright cozy lived-in family kitchen counter or sunlit living area with warm natural daylight",
    },
}

# 3 Distinct Creator / Hook Matrix Variants for 1-Click 3x Batch Matrix Testing!
UGC_MATRIX_VARIANTS: list[tuple[str, str, str]] = [
    ("先抑后扬真香版", "everyday_friend", "前 3 秒用「老实说本来以为是智商税，结果被打脸」的真实微吐槽破冰，自然亲切闺蜜口吻"),
    ("细节实测测评版", "picky_reviewer", "前 3 秒直接抛出挑剔买家的核心疑问，迅速切近景细节与直观实测说话，理性高信任感"),
    ("日常救急回购版", "busy_pro", "前 3 秒用「打工/日常太忙了，这个真的救大命」的真实生活痛点切入，省时高效直击下单"),
]

UGC_MARKET_LOCALES: dict[str, dict[str, Any]] = {
    "US": {
        "name": "美国市场 (US)",
        "default_language": "英文",
        "slang_hint": "Authentic US TikTok UGC phrasing ('Okay wait, hear me out', 'Not gonna lie, I was skeptical', 'genuinely obsessed'), casual phone-mic rhythm, zero corporate ad copy.",
    },
    "UK": {
        "name": "英国市场 (UK)",
        "default_language": "英文",
        "slang_hint": "Candid UK everyday conversational tone ('Honestly wasn't expecting much', 'genuinely brilliant'), understated and trustworthy.",
    },
    "EU": {
        "name": "欧洲市场 (EU)",
        "default_language": "英文",
        "slang_hint": "Authentic minimalist European lifestyle tone, honest practical appreciation of quality and clean design.",
    },
    "CN": {
        "name": "中国市场 (CN)",
        "default_language": "中文",
        "slang_hint": "小红书/抖音真实素人碎碎念口吻（“老实说一开始以为智商税”“用完真香了”“听我一句劝”），短句口语化带自然气口，严禁电视购物播音腔！",
    },
    "JP": {
        "name": "日本市场 (JP)",
        "default_language": "日文",
        "slang_hint": "Natural polite Japanese personal review tone (本音レビュー), sincere focus on tactile quality and thoughtful daily comfort.",
    },
    "KR": {
        "name": "韩国市场 (KR)",
        "default_language": "韩文",
        "slang_hint": "Trendy candid Korean vlog / 내돈내산 (bought-with-my-own-money) honest review tone.",
    },
    "SEA": {
        "name": "东南亚市场 (SEA)",
        "default_language": "英文",
        "slang_hint": "Expressive friendly relatable everyday buyer review highlighting surprising quality for the price.",
    },
    "ME": {
        "name": "中东市场 (ME)",
        "default_language": "英文",
        "slang_hint": "Warm genuine personal recommendation highlighting refined quality, comfort and gifting value.",
    },
    "AU": {
        "name": "澳洲市场 (AU)",
        "default_language": "英文",
        "slang_hint": "Laid-back candid Australian everyday review tone ('Honestly didn't think I'd love this'), sunny natural authenticity.",
    },
}

UGC_STEP1_SYSTEM_PROMPT = """你是全球顶级的「反广告感 UGC 种草短视频编导 + 手机纪实视觉总监」。
你的核心任务是：为任意品类电商商品创作一条 **0.8 秒内就能骗过观众“广告雷达”的真实买家手机随手拍种草脚本**！

【反广告感 & 防穿帮 5 大铁律】：
1. **彻底杀掉硬广腔与棚拍大片感**：
   - 严禁“大家好今天给大家推荐一款神器 / Hey guys check out this amazing product”等低转化硬广套话！
   - 前 3 秒必须用**真实犹豫、小吐槽、刚拆快递的随性反应或朋友闲聊语气**自然切入；
   - 视觉画面必须强制写成 **iPhone 24–28mm 手持自然窗光/室内生活实拍**（带轻微手持呼吸感、真实皮肤肌理、日常桌面环境），严禁影棚三点打光、严禁商业大片推拉轨。
2. **实物图永远是唯一真相（防变形/防串味）**：
   - 仔细观察上传的所有商品图，准确锁死商品品类、轮廓、主色、标签排版与真实尺寸比例，注明必须剔除的脏图元素（水印/促销贴纸/拼图框/杂背景）。
3. **边做真实动作边碎碎念（Show, Don't Tell）**：
   - 全片拆为 `beat_count` 段（15 秒固定 **4 段**，10 秒 **3 段**，20 秒 **5 段**），铺满 `0.0 -> target_duration_sec`；
   - 第 2–3 段必须让商品清晰入画，并搭配真实自然的上手机械/感官动作（拆封、拧盖、倒出、涂抹、试吃、按压、擦拭）与细腻真实拟音（`foley_cue`）。
4. **严格口语控字 & 拒绝多手穿帮**：
   - 每段口语自然短促（中文 `<= duration_sec * 3.9 字`，英文 `<= duration_sec * 2.4 词`），最后一段留足 1 秒自然收口不截词；
   - 若为 `hands_only`（纯手部 POV），全程不出现人脸或无头躯干，明确指定单手或同一人一左一右双手入画，严禁模糊复数手部词汇。
5. **人物与空间全程唯一**：若用户指定了 `selected_host_ref` 或 `selected_location_ref`，100% 忠实匹配；否则按人设与目标市场生成极具生活真实感的普通素人与日常环境。

只输出单个严格 JSON 对象：
{
  "product_truth": {
    "product_category": "food_beverage|beauty_skincare|consumer_electronics|kitchen_dining|home_living|apparel_fashion|pet_supplies|outdoor_sports|general_product",
    "primary_image_index": 1,
    "primary_color_version": "唯一商品主色与包装主视觉锁定",
    "product_identity": "基于实物图的商品品类、轮廓、比例与细节精确描述（中英双语关键特征）",
    "rigid_lock_parts": ["刚体锁死项1（精确轮廓/主色/标签不形变）", "刚体锁死项2"],
    "natural_physics_parts": ["真实自然物理动态（液体光泽/膏体质地/蒸汽/布料手感/开盖动作）"],
    "dirty_image_isolation": ["严禁带入原图促销字、水印、拼图框与杂背景"]
  },
  "ugc_angle": {
    "title": "本条种草钩子标题（<=14字）",
    "anti_ad_opener": "前3秒如何用微吐槽/随手拍消除广告防备心",
    "sensory_proof": "核心感官/实测证明动作是什么"
  },
  "creator_and_setting": {
    "hands_only": false,
    "creator_en": "Everyday relatable local creator appearance, natural skin texture, casual contrasting attire (or 'hands_only POV' if hands_only)",
    "voice_profile_en": "Natural close-mic smartphone conversational voice with realistic pauses, zero announcer polish",
    "location_en": "Authentic lived-in everyday environment matching product category with natural window/room daylight (English)",
    "camera_style_en": "Handheld iPhone 26mm natural documentary framing, subtle realistic micro-movement, natural unpolished daylight, zero studio gloss"
  },
  "beats": [
    {
      "beat_no": 1,
      "start_sec": 0.0,
      "end_sec": 3.5,
      "duration_sec": 3.5,
      "beat_role": "微吐槽破冰|上手展示|感官实测|大实话收尾",
      "product_visible": true,
      "on_camera_speaking": true,
      "spoken_line": "Natural imperfect colloquial native spoken line strictly within word budget",
      "foley_cue": "Subtle real unboxing/cap click/tactile foley + quiet everyday room tone",
      "camera_and_action_en": "Handheld smartphone natural shot. Clear creator/hand interaction with exact product lock when visible, single natural daylight, zero text, zero watermark.",
      "native_caption": "Clean short native TikTok/Xiaohongshu style caption (<=14字 / <=7 words)"
    }
  ]
}
"""

_AD_CLICHE_RE = re.compile(r"(大家好.{0,6}推荐|今天给大家带来|hey\s+guys\s+welcome\s+back|check\s+out\s+this\s+amazing\s+product)", re.I)
_MULTI_HAND_RE = re.compile(r"\b(hands\s+enter\s+from\s+(both|left\s+and\s+right)|multiple\s+hands|several\s+hands)\b", re.I)


def _resolve_ugc_binding(db: Session, step_key: str, **kwargs: Any):
    try:
        return resolve_step_binding(db, "ugc_seeding", step_key, **kwargs)
    except Exception:
        fallback_map = {
            "ugc_step1_script": ("drama_commerce", "drama_step1_script"),
            "ugc_step2_video_gen": ("drama_commerce", "drama_step2_video_gen"),
            "ugc_step3_master_pack": ("drama_commerce", "drama_step3_master_pack"),
        }
        fb_pipe, fb_step = fallback_map.get(step_key, ("sofa_replicate", "rep_step2_script"))
        try:
            return resolve_step_binding(db, fb_pipe, fb_step, **kwargs)
        except Exception:
            return resolve_step_binding(db, "sofa_replicate", "rep_step4_shot_video_tts" if "video" in step_key else "rep_step2_script", **kwargs)


def _beat_count_for_ugc(duration: int) -> int:
    if duration >= 18:
        return 5
    if duration <= 11:
        return 3
    return 4


def _save_ugc_asset(
    db: Session,
    *,
    task: Task,
    kind: str,
    filename: str,
    content_type: str,
    data: bytes,
    meta: dict[str, Any],
) -> Asset:
    aid = new_id("asset")
    ext = Path(filename).suffix or ".bin"
    dest = get_settings().media_path / "generated" / f"{aid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    a = Asset(
        id=aid,
        org_id=task.org_id,
        created_by=task.user_id,
        kind=kind,
        title=Path(filename).stem[:180],
        category="general",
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


def _normalize_ugc_beats(raw_beats: list[dict[str, Any]], *, duration: int, beat_count: int) -> list[dict[str, Any]]:
    beats = [dict(b) for b in (raw_beats or []) if isinstance(b, dict)][:beat_count]
    if not beats:
        return []
    raw_durs: list[float] = []
    for b in beats:
        d_raw = b.get("duration_sec")
        st_raw = b.get("start_sec")
        ed_raw = b.get("end_sec")
        if d_raw is not None and float(d_raw) > 0.8:
            d_val = float(d_raw)
        elif st_raw is not None and ed_raw is not None and float(ed_raw) > float(st_raw) + 0.8:
            d_val = float(ed_raw) - float(st_raw)
        else:
            d_val = float(duration) / max(1, len(beats))
        raw_durs.append(max(2.0, d_val))
    raw_sum = sum(raw_durs) or float(duration)
    cur_t = 0.0
    for idx, b in enumerate(beats):
        b["beat_no"] = idx + 1
        scaled = raw_durs[idx] * float(duration) / raw_sum
        st = round(cur_t, 2)
        ed = round(float(duration), 2) if idx == len(beats) - 1 else round(cur_t + scaled, 2)
        cur_t = ed
        b["start_sec"] = st
        b["end_sec"] = ed
        b["duration_sec"] = round(max(1.8, ed - st), 2)
    return beats


def _audit_ugc_script(script_obj: dict[str, Any], *, duration: int, language: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    beats = script_obj.get("beats") or []
    if not beats:
        return [{"severity": "critical", "beat_no": 0, "issue": "未生成 UGC 种草分镜"}]

    if not any(bool(b.get("product_visible")) for b in beats[: max(2, len(beats) - 1)]):
        issues.append({"severity": "critical", "beat_no": 2, "issue": "前中段未安排真实商品清晰入画"})

    is_cjk = any(k in (language or "") for k in ("中", "日", "韩", "zh", "ja", "ko"))
    for idx, b in enumerate(beats):
        bno = int(b.get("beat_no") or idx + 1)
        dur = float(b.get("duration_sec") or 3.5)
        line = str(b.get("spoken_line") or "").strip()
        if idx == 0 and _AD_CLICHE_RE.search(line):
            issues.append({"severity": "warning", "beat_no": 1, "issue": "开场台词含套路硬广腔，建议改为更自然的生活化切入"})
        if line:
            if is_cjk:
                cnt = len(re.sub(r"[\s，。！？、,.!?\"'“”]", "", line))
                if cnt > int(dur * 4.6) + 5:
                    issues.append({"severity": "warning", "beat_no": bno, "issue": f"第 {bno} 段口播偏长({cnt}字)"})
            else:
                words = len(re.findall(r"[A-Za-z0-9']+", line))
                if words > int(dur * 2.9) + 4:
                    issues.append({"severity": "warning", "beat_no": bno, "issue": f"Beat {bno} spoken line too long ({words} words)"})
    return issues


def _sanitize_ugc_beats(beats: list[dict[str, Any]]) -> None:
    for b in beats:
        act = str(b.get("camera_and_action_en") or "")
        if _MULTI_HAND_RE.search(act):
            act = _MULTI_HAND_RE.sub("one left hand and one right hand (two hands total of the same creator) enter naturally", act)
        b["camera_and_action_en"] = act.strip()


def _build_ugc_refs(
    db: Session,
    *,
    prod_assets: list[Asset],
    script_out: dict[str, Any],
    host_id: str | None = None,
    location_id: str | None = None,
    max_images: int = 6,
) -> tuple[list[tuple[Path, str | None]], list[str], list[dict[str, Any]]]:
    truth = script_out.get("product_truth") or {}
    prim_idx = 1
    try:
        prim_idx = int(truth.get("primary_image_index") or 1)
    except (TypeError, ValueError):
        prim_idx = 1
    if not (1 <= prim_idx <= max(1, len(prod_assets))):
        prim_idx = 1

    ordered: list[Asset] = []
    if prod_assets:
        ordered.append(prod_assets[prim_idx - 1])
        for i, a in enumerate(prod_assets, 1):
            if i != prim_idx:
                ordered.append(a)

    prim_color = str(truth.get("primary_color_version") or "").strip()
    dirty_iso = "；".join(str(x) for x in (truth.get("dirty_image_isolation") or ["严禁带入原图促销字、水印、拼图边框与杂背景"])[:2])

    paths: list[tuple[Path, str | None]] = []
    manifest: list[str] = []
    preview: list[dict[str, Any]] = []

    for pos, a in enumerate(ordered[:4]):
        p = Path(a.file_path)
        if not p.is_file() or len(paths) >= max_images:
            continue
        paths.append((p, a.tos_key))
        tag = f"@图片{len(paths)}"
        role_lbl = "主商品锁形参考" if pos == 0 else f"商品细节图 #{pos + 1}"
        keep = f"100% 锁死真实商品主色（{prim_color}）、轮廓、标签与比例" if pos == 0 and prim_color else "锁死商品真实细节与比例"
        manifest.append(f"- {tag} ：【{role_lbl}】{keep}；负向隔离：{dirty_iso}")
        preview.append({"ref_tag": tag, "asset_id": a.id, "url": f"/api/v1/assets/{a.id}/content", "role_label": role_lbl})

    if host_id and host_id not in {"auto", "none"} and len(paths) < max_images:
        h = db.get(HostProfile, host_id)
        if h and h.image_asset_id:
            ha = db.get(Asset, h.image_asset_id)
            if ha and Path(ha.file_path).is_file():
                paths.append((Path(ha.file_path), ha.tos_key))
                tag = f"@图片{len(paths)}"
                manifest.append(f"- {tag} ：【出镜素人形象参考】保持自然生活感外貌与气质，不要影棚精修滤镜。")
                preview.append({"ref_tag": tag, "asset_id": ha.id, "url": f"/api/v1/assets/{ha.id}/content", "role_label": f"人物：{h.name}"})

    if location_id and location_id not in {"auto", "none"} and len(paths) < max_images:
        loc = db.get(LocationProfile, location_id)
        if loc and loc.image_asset_id:
            la = db.get(Asset, loc.image_asset_id)
            if la and Path(la.file_path).is_file():
                paths.append((Path(la.file_path), la.tos_key))
                tag = f"@图片{len(paths)}"
                manifest.append(f"- {tag} ：【日常实拍空间参考】保持该真实居家/桌面光线与氛围。")
                preview.append({"ref_tag": tag, "asset_id": la.id, "url": f"/api/v1/assets/{la.id}/content", "role_label": f"场景：{loc.name}"})

    return paths, manifest, preview


def _compile_ugc_video_prompt(
    *,
    script_out: dict[str, Any],
    beats: list[dict[str, Any]],
    duration: int,
    ratio: str,
    language: str,
    market_info: dict[str, Any],
    ref_manifest: list[str],
    fix_prompt: str = "",
) -> str:
    truth = script_out.get("product_truth") or {}
    cs = script_out.get("creator_and_setting") or {}
    hands_only = bool(cs.get("hands_only"))
    rigid_txt = "；".join(str(x) for x in (truth.get("rigid_lock_parts") or [])[:4]) or "严格锁定商品真实外观、配色与标签"
    phys_txt = "；".join(str(x) for x in (truth.get("natural_physics_parts") or [])[:3]) or "真实自然的触感、开盖与光影物理反馈"

    beat_lines: list[str] = []
    for idx, b in enumerate(beats, 1):
        st = float(b.get("start_sec") or 0.0)
        ed = float(b.get("end_sec") or (st + 3.5))
        act = str(b.get("camera_and_action_en") or "")
        foley = str(b.get("foley_cue") or "subtle natural smartphone room ambience and tactile foley")
        line = str(b.get("spoken_line") or "").strip()
        on_cam = bool(b.get("on_camera_speaking", not hands_only)) and not hands_only
        if line:
            if on_cam:
                talk = f"出镜素人像和朋友视频聊天一样自然开口说{language}（口型自然同步、带轻微口语停顿，绝非播音腔）：“{line}”；细微环境拟音：{foley}。"
            else:
                talk = f"同一位素人自然随性的手机近麦画外音说{language}（第一人称碎碎念，绝非广告腔）：“{line}”；真实手部操作拟音：{foley}。"
        else:
            talk = f"无旁白，保留清晰真实的现场操作拟音：{foley}。"
        beat_lines.append(
            f"### 片段0{idx}｜{st:.1f}–{ed:.1f} 秒｜{b.get('beat_role', '')}\n"
            f"- 手机实拍画面与动作：{act}\n"
            f"- 真实口语与声音：{talk}"
        )

    fix_block = f"\n\n### 定向修改要求\n{fix_prompt}" if fix_prompt else ""
    return (
        f"### 原生 UGC 真实买家种草实拍（{duration} 秒 · {ratio} · {market_info['name']}）\n"
        f"- 拍摄质感铁律（反广告精装感）：{cs.get('camera_style_en', 'Authentic handheld iPhone 26mm natural documentary video, subtle realistic hand micro-movement, unpolished everyday daylight, zero commercial studio lighting, zero cinematic gloss, zero embedded text or watermark.')}\n"
        f"- 真实日常空间（全片同一空间自然光）：{cs.get('location_en', 'Sunlit lived-in home table with natural window daylight')}\n"
        f"- 出镜人物/视角锁定：{'纯第一视角手部实操 POV（全片不露脸、不出现无头躯干，仅同一人单手或一左一右双手入画）' if hands_only else cs.get('creator_en', 'Relatable everyday local person in casual attire with natural skin texture, consistent face & outfit across all shots')}\n"
        f"- 声音风格：{cs.get('voice_profile_en', 'Authentic phone-mic casual conversational voice, natural pauses, zero sales pitch cadence')}\n"
        f"- 商品视觉锁死：{truth.get('product_identity', '')}"
        + (f"（唯一主色：{truth.get('primary_color_version')}）" if truth.get("primary_color_version") else "") + "\n"
        f"- 刚体锁死（严禁变形变色）：{rigid_txt}｜自然物理反馈：{phys_txt}\n\n"
        + "\n\n".join(beat_lines)
        + "\n\n### 参考素材（严格隔离去污）\n"
        + "\n".join(ref_manifest)
        + fix_block
    )


def _pick_ugc_model(db: Session, cost_tier: str, duration: int, explicit_model: str | None) -> tuple[str | None, list[str] | None]:
    """Select ultra-low-cost Seedance 2.0 (`yy-v-s72d` ~¥1.30) for <=15s volume matrix OR Seedance 2.5 (`yy-v-t25a`/`yy-v-z02g`) for pro/20s."""
    if explicit_model:
        return explicit_model, None
    if cost_tier == "volume_s20" and duration <= 15:
        s20 = db.get(YYModelCatalog, "yy-v-s72d")
        if s20 and s20.status == "available":
            return "yy-v-s72d", ["seedance-2.0", "seedance-2.5"]
    # Pro native audio or >15s -> Seedance 2.5 cheapest high-quality variant (`yy-v-t25a` ¥3.30 -> fallback `yy-v-z02g` ¥3.40)
    for vid in ("yy-v-t25a", "yy-v-z02g"):
        row = db.get(YYModelCatalog, vid)
        if row and row.status == "available" and (not row.durations or duration in [int(x) for x in row.durations]):
            return vid, ["seedance-2.5"]
    return None, None


def _call_video_safe(video_client: Any, db: Session, **kwargs: Any) -> dict[str, Any]:
    try:
        return video_client.generate_video(db, **kwargs)
    except TypeError:
        slim = {
            k: v for k, v in kwargs.items()
            if k in {"prompt", "duration", "ratio", "resolution", "image_paths", "audio_paths", "output_path", "on_submitted", "idempotency_seed", "should_cancel", "timeout_seconds", "poll_seconds"}
        }
        return video_client.generate_video(**slim)


def _resolve_tts_lang(language: str, region_code: str) -> str:
    low = (language or "").lower()
    if "中" in language or low.startswith("zh"):
        return "zh"
    if "日" in language or low.startswith("ja") or region_code == "JP":
        return "ja"
    if "德" in language or low.startswith("de"):
        return "de"
    if "西" in language or low.startswith("es"):
        return "es"
    return "en"


def execute_ugc_seeding_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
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

    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task_id)
    params = snap.get("params") or {"resolution": "720p", "duration": 15, "ratio": "9:16", "language": "英文"}
    duration = max(10, min(20, int(params.get("duration") or 15)))
    ratio = str(params.get("ratio") or "9:16")
    resolution = str(params.get("resolution") or "720p")
    region_code = str(snap.get("target_region") or "US").upper()
    market_info = UGC_MARKET_LOCALES.get(region_code, UGC_MARKET_LOCALES["US"])
    language = str(params.get("language") or market_info["default_language"] or "英文")
    fmt_id = str(snap.get("ugc_format_id") or "ugc_honest_review")
    ugc_fmt = UGC_FORMATS.get(fmt_id, UGC_FORMATS["ugc_honest_review"])
    persona_id = str(snap.get("ugc_persona_id") or "everyday_friend")
    persona = UGC_PERSONAS.get(persona_id, UGC_PERSONAS["everyday_friend"])
    cost_tier = str(snap.get("ugc_cost_tier") or "pro_s25")  # volume_s20 (¥1.30) | pro_s25 (¥3.30)
    review_mode = str(snap.get("review_mode") or ("always" if snap.get("pause_before_render") else "smart")).strip().lower()
    beat_count = _beat_count_for_ugc(duration)

    prod_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    prod_assets = [a for a in prod_assets if a and Path(a.file_path).is_file()]
    if not prod_assets:
        raise RuntimeError("UGC 种草至少需要上传 1 张商品实物图")

    # ------------------------------------------------------------------
    # STEP 1: Anti-Ad UGC Script + Product Lock + QA Gate + Smart Auto-Approve
    # ------------------------------------------------------------------
    if step_key == "ugc_step1_script":
        host_id = snap.get("host_id") if snap.get("ugc_host_explicit") else None
        location_id = snap.get("location_id") if snap.get("ugc_location_explicit") else None
        host_obj = db.get(HostProfile, host_id) if host_id else None
        loc_obj = db.get(LocationProfile, location_id) if location_id else None
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()

        inp = {
            "product_name": snap.get("product_name") or "",
            "product_detail": snap.get("product_detail") or "",
            "ugc_format": {
                "id": ugc_fmt["id"],
                "name": ugc_fmt["name"],
                "hands_only": bool(ugc_fmt.get("hands_only")),
                "director_blueprint": ugc_fmt["director_blueprint"],
            },
            "creator_persona": {
                "id": persona["id"],
                "name": persona["name"],
                "appearance_en": persona["appearance_en"],
                "voice_en": persona["voice_en"],
                "setting_en": persona["setting_en"],
            },
            "target_duration_sec": duration,
            "beat_count": beat_count,
            "aspect_ratio": ratio,
            "target_region": region_code,
            "market_locale": market_info,
            "language": language,
            "selected_host_ref": {"name": host_obj.name} if host_obj else None,
            "selected_location_ref": {"name": loc_obj.name} if loc_obj else None,
            "creative_requirements": snap.get("creative_requirements") or "",
            "diagnosis_fix_prompt": fix_prompt,
        }

        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        llm_imgs: list[tuple[str, Path]] = [(f"目标商品实物图{i + 1}", Path(a.file_path)) for i, a in enumerate(prod_assets[:4])]
        if host_obj and host_obj.image_asset_id:
            ha = db.get(Asset, host_obj.image_asset_id)
            if ha and Path(ha.file_path).is_file():
                llm_imgs.append((f"指定出镜素人参考({host_obj.name})", Path(ha.file_path)))
        if loc_obj and loc_obj.image_asset_id:
            la = db.get(Asset, loc_obj.image_asset_id)
            if la and Path(la.file_path).is_file():
                llm_imgs.append((f"指定日常空间参考({loc_obj.name})", Path(la.file_path)))

        binding = _resolve_ugc_binding(db, "ugc_step1_script")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=UGC_STEP1_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=llm_imgs,
            response_json=True,
            temperature=0.45,
        )
        out = dict(res["json"] or {})
        beats = _normalize_ugc_beats(out.get("beats") or [], duration=duration, beat_count=beat_count)
        _sanitize_ugc_beats(beats)
        out["beats"] = beats
        if ugc_fmt.get("hands_only"):
            cs = dict(out.get("creator_and_setting") or {})
            cs["hands_only"] = True
            out["creator_and_setting"] = cs

        qa_issues = _audit_ugc_script(out, duration=duration, language=language)
        has_critical = any(i.get("severity") == "critical" for i in qa_issues)

        _, ref_manifest, ref_preview = _build_ugc_refs(
            db, prod_assets=prod_assets, script_out=out, host_id=host_id, location_id=location_id
        )
        out["direct_ref_assets"] = ref_preview
        out["direct_ref_manifest"] = ref_manifest
        out["format_used"] = ugc_fmt["id"]
        out["persona_used"] = persona["id"]

        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = Decimal(str(res.get("cost_yuan") or 0))
        step.latency_ms = int(res.get("latency_ms") or 0)
        step.prompt_tokens = int(res.get("prompt_tokens") or 0)
        step.completion_tokens = int(res.get("completion_tokens") or 0)
        step.validation_report = {
            "ok": bool(beats) and not has_critical,
            "beats_count": len(beats),
            "warnings": [i["issue"] for i in qa_issues],
        }
        step.finished_at = utc_now()

        ensure_not_cancelled(task_id)
        if not bool(snap.get("keyframes_approved")):
            if review_mode == "always":
                task.status = "paused"
                task.current_step = "ugc_step1_script"
            elif review_mode == "smart":
                if beats and not has_critical:
                    new_snap = dict(snap)
                    new_snap["auto_approved_by_ai"] = True
                    new_snap["keyframes_approved"] = True
                    task.input_snapshot = new_snap
                else:
                    task.status = "paused"
                    task.current_step = "ugc_step1_script"
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # STEP 2: Smartphone Handheld Native-Audio Single-Pass Video Gen (¥1.30 - ¥3.30)
    # ------------------------------------------------------------------
    if step_key == "ugc_step2_video_gen":
        s1 = upstream.get("ugc_step1_script") or {}
        beats = s1.get("beats") or []
        if not beats:
            raise RuntimeError("UGC 种草脚本为空")

        host_id = snap.get("host_id") if snap.get("ugc_host_explicit") else None
        location_id = snap.get("location_id") if snap.get("ugc_location_explicit") else None
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()

        req_model, allowed_fams = _pick_ugc_model(db, cost_tier, duration, snap.get("video_model_id"))
        tool_override = req_model if (req_model and get_tool(db, req_model)) else None
        binding = _resolve_ugc_binding(db, "ugc_step2_video_gen", override_primary_code=tool_override)
        eff_model = req_model or binding.primary.model_name

        step.status = "running"
        step.input_contract = {
            "cost_tier": cost_tier,
            "duration": duration,
            "ratio": ratio,
            "resolution": resolution,
            "requested_model": eff_model,
        }
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        settings = get_settings()
        ref_paths, ref_manifest, ref_preview = _build_ugc_refs(
            db, prod_assets=prod_assets, script_out=s1, host_id=host_id, location_id=location_id
        )
        prompt = _compile_ugc_video_prompt(
            script_out=s1,
            beats=beats,
            duration=duration,
            ratio=ratio,
            language=language,
            market_info=market_info,
            ref_manifest=ref_manifest,
            fix_prompt=fix_prompt,
        )
        raw_mp4 = settings.media_path / "generated" / f"{task.id}_ugc_raw.mp4"
        video_client = build_video_client(binding.primary)
        yy_res = _call_video_safe(
            video_client,
            db,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution=resolution,
            image_paths=ref_paths,
            audio_paths=(),
            requested_model_id=eff_model,
            use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
            allowed_families=allowed_fams or snap.get("video_families"),
            timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
            poll_seconds=settings.VIDEO_POLL_SECONDS,
            output_path=raw_mp4,
            on_submitted=lambda tid, mod: (
                setattr(step, "external_task_id", tid),
                setattr(step, "actual_model", mod),
                db.commit(),
            ),
            idempotency_seed=f"{task.id}:{step.id}:ugc_{duration}s",
            should_cancel=lambda: is_task_cancelled(task.id),
        )

        has_native_audio = probe_has_audio_stream(raw_mp4)
        vo_fallback_path: str | None = None
        warnings: list[str] = []
        if not has_native_audio:
            full_lines = " ".join(str(b.get("spoken_line") or "").strip() for b in beats if b.get("spoken_line")).strip()
            tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
            if full_lines and tts_tool and tts_tool.api_key:
                try:
                    tts = synthesize_tts(tts_tool, text=full_lines, language=_resolve_tts_lang(language, region_code))
                    va = _save_ugc_asset(
                        db, task=task, kind="audio", filename="ugc_fallback_vo.mp3",
                        content_type=tts.get("mime_type", "audio/mpeg"), data=tts["audio_bytes"], meta={"task_id": task.id},
                    )
                    vo_fallback_path = va.file_path
                    warnings.append("源视频未含音频轨，已自动补充 CosyVoice 配音")
                except Exception as exc:
                    warnings.append(f"兜底配音失败：{exc}")

        out = {
            "clip_path": str(raw_mp4),
            "audio_path": vo_fallback_path,
            "has_native_audio": has_native_audio,
            "model": str(yy_res.get("model") or eff_model),
            "resolution": resolution,
            "duration": duration,
            "direct_ref_assets": ref_preview,
            "compiled_prompt": prompt,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = out["model"]
        step.cost_yuan = Decimal(str(yy_res.get("cost_yuan") or 0))
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.validation_report = {"ok": True, "has_native_audio": has_native_audio, "warnings": warnings}
        step.finished_at = utc_now()
        ensure_not_cancelled(task_id)
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # STEP 3: Restrained Native Caption Delivery Pack (¥0, ~4s)
    # ------------------------------------------------------------------
    if step_key == "ugc_step3_master_pack":
        s1 = upstream.get("ugc_step1_script") or {}
        s2 = upstream.get("ugc_step2_video_gen") or {}
        beats = s1.get("beats") or []
        raw_mp4 = Path(s2.get("clip_path") or "")
        if not raw_mp4.is_file():
            raise RuntimeError("未找到第 2 步生成的 UGC 原始视频")

        step.status = "running"
        step.input_contract = {"duration": duration, "ratio": ratio}
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        settings = get_settings()
        vid_id = new_id("vid")
        final_mp4 = settings.media_path / "generated" / f"{vid_id}.mp4"

        # UGC defaults to anti-ad restrained styling: clean native captions only (no loud top hook/CTA unless requested!)
        show_hook_text = bool(snap.get("show_hook_text", False))
        show_subtitles = bool(snap.get("show_subtitles", True))
        show_cta_card = bool(snap.get("show_cta_card", False))
        raw_meta = probe_video_meta(raw_mp4)
        actual_sec = max(2.0, round(float(raw_meta.get("duration_ms") or duration * 1000) / 1000.0, 2))

        tl_overrides: list[dict[str, Any]] = []
        if beats:
            raw_sum = sum(max(1.2, float(b.get("duration_sec") or 3.5)) for b in beats)
            cur_t = 0.0
            for idx_b, b in enumerate(beats):
                bdur = actual_sec * (max(1.2, float(b.get("duration_sec") or 3.5)) / max(0.1, raw_sum))
                nxt_t = actual_sec if idx_b == len(beats) - 1 else round(cur_t + bdur, 2)
                tl_overrides.append({
                    "shot_no": b.get("beat_no", idx_b + 1),
                    "timeline_start": round(cur_t, 2),
                    "timeline_end": round(nxt_t, 2),
                    "duration_sec": round(nxt_t - cur_t, 2),
                    "hook_text": str(b.get("native_caption") or "") if (show_hook_text and idx_b == 0) else "",
                    "voiceover_text": str(b.get("native_caption") or b.get("spoken_line") or ""),
                })
                cur_t = nxt_t

        pack_res = ffmpeg_compose_tiktok_ad(
            shot_items=[{
                "shot_no": 1,
                "clip_path": str(raw_mp4),
                "target_sec": actual_sec,
                "audio_path": s2.get("audio_path"),
                "hook_text": "",
                "voiceover_text": "",
            }],
            output_path=final_mp4,
            aspect_ratio=ratio,
            resolution=str(s2.get("resolution") or resolution),
            show_hook_text=show_hook_text,
            show_subtitles=show_subtitles,
            cta_card=({"headline": snap.get("product_name") or "同款好物", "offer": "点击下方了解详情", "button": "查看同款"} if show_cta_card else None),
            bgm_path=None,
            overlay_style="minimal_editorial",
            preserve_native_audio=True,
            timeline_overrides=tl_overrides or None,
        )

        meta = probe_video_meta(final_mp4)
        sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()

        poster_id = prod_assets[0].id
        poster_jpg = settings.media_path / "generated" / f"{vid_id}_poster.jpg"
        poster_ts = min(max(0.8, actual_sec * 0.35), max(0.8, actual_sec - 0.8))
        if extract_frame_at_timestamp(final_mp4, poster_ts, poster_jpg) and poster_jpg.is_file():
            pa = _save_ugc_asset(
                db, task=task, kind="image", filename=f"{vid_id}_poster.jpg",
                content_type="image/jpeg", data=poster_jpg.read_bytes(), meta={"task_id": task.id, "video_id": vid_id},
            )
            poster_id = pa.id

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
            spec_summary=f"{duration}s · {s2.get('resolution', resolution)} · {ratio} · {region_code} · {ugc_fmt['name'].split('（')[0]}",
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(final_mp4),
            poster_asset_id=poster_id,
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=str(s2.get("model") or "yy-v-t25a"),
            total_cost_yuan=Decimal(str(task.total_cost_yuan or 0)),
        )
        db.add(vid)
        task.final_video_id = vid_id
        task.status = "completed"
        task.completed_at = utc_now()

        has_audio = bool(pack_res.get("has_audio_track", probe_has_audio_stream(final_mp4)))
        out = {
            "video_id": vid_id,
            "video_url": f"/api/v1/videos/{vid_id}/content",
            "sha256": sha,
            "size_bytes": meta["size_bytes"],
            "duration_ms": meta["duration_ms"],
            "has_audio_track": has_audio,
            "audio_source": str(pack_res.get("audio_source") or ("native_video_audio" if has_audio else "silent")),
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = "local-ffmpeg"
        step.actual_model = "ffmpeg"
        step.cost_yuan = Decimal("0")
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = [vid_id]
        step.validation_report = {"ok": True, "has_audio_track": has_audio, "warnings": [] if has_audio else ["未检测到音频轨"]}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    raise ValueError(f"Unknown ugc_seeding step_key: {step_key}")
