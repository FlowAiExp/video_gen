"""Pipeline G: 商业视频 · 30s 剧情带货引擎（极速 3 步链路 · 1×30s 原生音画直出 · 自动双幕续接兜底 · 零融图失真）.

Architecture engineered for extreme quality, speed & cost efficiency:
- drama_step1_script (llm_queue, ~12-18s, ~¥0.12):
    Merged 1-call multimodal Product Visual Truth + Dual-Actor Cast Lock + 6-Beat 30s High-Conversion Drama Script
    + Built-in Anti-Glitch / Pacing QA Gate + Smart Auto-Approve (`smart` / `always` / `never`).
- drama_step2_video_gen (video_queue, 1× 30s call ~¥3.30-3.50 on Seedance 2.5 / MAGI-2):
    Zero-Fusion direct multi-reference dispatch (`@图片1..N` original product photos + optional Host / Location assets, ¥0 image cost)
    with native 48kHz multi-speaker dialogue & foley (`¥0` external TTS unless audio stream missing).
    Automatically falls back to `two_act_15s` (Act 1 0-15s -> FFmpeg last-frame continuity anchor -> Act 2 15-30s)
    if the active video model only supports <=15s durations.
- drama_step3_master_pack (render_queue, ~5s, ¥0):
    Local FFmpeg TikTok/Amazon safe-zone subtitle burn-in, optional punchy top hook + 1.8s exclusive CTA card,
    native audio loudness normalization, and VideoRecord persistence with full `created_by` ToB/ToC attribution.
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
from app.providers.registry import get_default_tool_by_category, resolve_step_binding
from app.providers.tts_client import synthesize_tts
from app.providers.video_factory import build_video_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 6 Battle-Tested Cross-Category 30s Commercial Drama Formulas
# ---------------------------------------------------------------------------
DRAMA_TEMPLATES: dict[str, dict[str, Any]] = {
    "drama_bestie_slap": {
        "id": "drama_bestie_slap",
        "name": "闺蜜暗讽 → 实测打脸",
        "tag": "美妆 / 食品 / 礼盒 / 穿搭",
        "cast_hint": "dual_actor",
        "hook_formula": "0–4s 闺蜜质疑“肯定是智商税” → 当场拆封/实测亮出真材实料 → 闺蜜真香抢着要链接 → 高光定格",
        "beats_preview": [
            {"time": "0–4s", "role": "冲突钩子", "desc": "闺蜜挑眉质疑：“你又交智商税了吧？”"},
            {"time": "4–9s", "role": "质疑升级", "desc": "闺蜜挑刺对比普通货痛点，主角淡定微笑"},
            {"time": "9–15s", "role": "商品破局", "desc": "主角拿出真实商品开箱/展示细节（锁形特写）"},
            {"time": "15–21s", "role": "实测打脸", "desc": "现场亲自试用/品尝/演示，直观效果拉满"},
            {"time": "21–26s", "role": "真香求链", "desc": "闺蜜瞬间表情破防，脱口说出卖点追问链接"},
            {"time": "26–30s", "role": "高光定格", "desc": "商品主体干净定格，利落口播引导下单"},
        ],
        "director_blueprint": (
            "双人闺蜜真实生活轻喜剧：Role A（主角，松弛自信）与 Role B（闺蜜，一开始嘴毒怀疑、最后彻底真香）。"
            "开场 0-4s Role B 直接吐槽/怀疑主角买的这款商品只是智商税；"
            "4-9s Role B 列举同类踩坑痛点施压；"
            "9-15s Role A 不废话直接亮出目标商品实物（清晰锁死包装/外观）并开始上手操作；"
            "15-21s 给出最具说服力的实测高光瞬间（质地/效果/体验反差）；"
            "21-26s Role B 瞳孔地震当场真香，亲口说出最戳人的核心卖点并抢着问链接；"
            "26-30s 切回商品高光稳态特写与简洁利益收口。"
        ),
    },
    "drama_partner_complain": {
        "id": "drama_partner_complain",
        "name": "伴侣吐槽 → 现场真香",
        "tag": "家居 / 3C / 厨卫 / 家电",
        "cast_hint": "dual_actor",
        "hook_formula": "0–4s 伴侣吐槽“又乱花钱买摆设” → 遇生活崩溃痛点 3 秒轻松化解 → 伴侣瞬间闭嘴自己抢着用",
        "beats_preview": [
            {"time": "0–4s", "role": "冲突钩子", "desc": "伴侣皱眉吐槽：“家里堆不下还乱买？”"},
            {"time": "4–9s", "role": "痛点爆发", "desc": "日常麻烦痛点当场发生，伴侣手忙脚乱"},
            {"time": "9–15s", "role": "商品破局", "desc": "主角淡定递出/启动商品，精准解决痛点"},
            {"time": "15–21s", "role": "高效实测", "desc": "近景展现顺滑体验与扎实工艺细节"},
            {"time": "21–26s", "role": "态度反转", "desc": "伴侣尴尬改口“还挺好用”，直接自己上手抢用"},
            {"time": "26–30s", "role": "高光定格", "desc": "温馨生活场景产品定格 + 福利收口"},
        ],
        "director_blueprint": (
            "夫妻/情侣居家真实互动：Role A（懂生活的买家）与 Role B（直男/务实派伴侣，起初嫌乱花钱）。"
            "0-4s Role B 看到新快递直接吐槽“又是智商税摆设”；"
            "4-9s 日常典型痛点突然爆发，Role B 束手无策；"
            "9-15s Role A 从容拿出目标商品（严格锁定商品原貌）当场演示；"
            "15-21s 镜头拉近展示核心功能/质感如何轻松秒解难题；"
            "21-26s Role B 瞬间态度 180 度大反转，忍不住夸赞卖点甚至顺手占为己有；"
            "26-30s 干净产品生活定格收尾。"
        ),
    },
    "drama_emergency_save": {
        "id": "drama_emergency_save",
        "name": "出门翻车 → 神器急救",
        "tag": "个护 / 护肤 / 营养品 / 便携",
        "cast_hint": "dual_actor",
        "hook_formula": "0–4s 重要约会/见客户前突发状态翻车 → 掏出秘密武器快速救场 → 现场惊艳被追问秘诀",
        "beats_preview": [
            {"time": "0–4s", "role": "危机钩子", "desc": "还有 10 分钟出门，镜子前突然崩溃翻车"},
            {"time": "4–9s", "role": "紧迫升温", "desc": "同伴催促时间来不及，焦急情绪拉满"},
            {"time": "9–15s", "role": "神器救场", "desc": "拿出目标商品快速上手，特写锁死外观与质地"},
            {"time": "15–21s", "role": "状态逆转", "desc": "直观呈现清爽/精致/高能量的对比蜕变"},
            {"time": "21–26s", "role": "惊艳追问", "desc": "同伴回头惊呆：“你刚偷偷用了什么？”"},
            {"time": "26–30s", "role": "高光定格", "desc": "产品特写稳态展示 + 立即入手引导"},
        ],
        "director_blueprint": (
            "高频急救反转剧情：Role A（即将赴重要约会/会议的主角）与 Role B（同行好友/搭档）。"
            "0-4s 出门倒计时，Role A 遭遇熬夜/疲态/仪容/便携等典型翻车危机；"
            "4-9s Role B 在门口催促加剧紧张感；"
            "9-15s Role A 掏出目标商品当场使用（特写精准锁定商品包装、色泽与质地）；"
            "15-21s 几秒内状态肉眼可见回血/焕新；"
            "21-26s Role B 看到后惊讶追问秘诀并脱口点出产品核心亮点；"
            "26-30s 主角亮出商品高光特写轻松收尾。"
        ),
    },
    "drama_boss_office": {
        "id": "drama_boss_office",
        "name": "职场崩溃 → 效率反杀",
        "tag": "3C 数码 / 办公 / 提神饮品 / 护具",
        "cast_hint": "dual_actor",
        "hook_formula": "0–4s 加班/差旅痛点崩溃 → 同事递来效率神器瞬间逆转 → 全组围观种草求链接",
        "beats_preview": [
            {"time": "0–4s", "role": "痛点钩子", "desc": "办公桌/差旅痛点爆发，Role B 抓狂叹气"},
            {"time": "4–9s", "role": "反差对比", "desc": "邻座 Role A 却状态松弛、游刃有余"},
            {"time": "9–15s", "role": "神器亮相", "desc": "Role A 递出目标商品，近景清晰呈现核心细节"},
            {"time": "15–21s", "role": "沉浸实测", "desc": "Role B 上手试用，直观体验瞬间提效/舒缓"},
            {"time": "21–26s", "role": "当场种草", "desc": "Role B 彻底被折服，边用边问购买方式"},
            {"time": "26–30s", "role": "高光定格", "desc": "桌面精致场景定格 + 限时福利口播"},
        ],
        "director_blueprint": (
            "现代职场/书桌轻喜剧：Role B（被噪音/疲惫/杂乱/低效折磨的同事）与 Role A（早有准备的松弛同事）。"
            "0-4s Role B 在工位/会议前崩溃抱怨典型痛点；"
            "4-9s Role B 转头看到 Role A 居然毫无压力，满脸疑惑；"
            "9-15s Role A 顺手亮出/递出目标商品（清晰锁死外观轮廓与设计感）；"
            "15-21s Role B 现场体验，微距镜头展现核心功能与舒适质感；"
            "21-26s Role B 瞬间眼前一亮，笑着说“难怪你下班这么快，链接发我”；"
            "26-30s 现代桌面阳光定格产品收尾。"
        ),
    },
    "drama_ocd_cure": {
        "id": "drama_ocd_cure",
        "name": "强迫症抓狂 → 极度解压治愈",
        "tag": "清洁 / 收纳 / 防污 / 厨具 / 宠物",
        "cast_hint": "dual_actor",
        "hook_formula": "0–4s 脏乱/痛点逼疯强迫症 → 一抹/一按瞬间清爽治愈（强拟音） → 从崩溃到极度舒爽安利",
        "beats_preview": [
            {"time": "0–4s", "role": "崩溃钩子", "desc": "顽固痛点/凌乱现场瞬间触发强迫症警报"},
            {"time": "4–9s", "role": "情绪蓄力", "desc": "尝试老办法越弄越糟，眉头紧锁"},
            {"time": "9–15s", "role": "高能破局", "desc": "拿出目标商品直击痛点，清脆真实拟音拉满"},
            {"time": "15–21s", "role": "解压特写", "desc": "超近景展现一秒洁净/规整/顺滑的极度治愈画面"},
            {"time": "21–26s", "role": "爽感释放", "desc": "人物长舒一口气露出治愈笑容，由衷安利卖点"},
            {"time": "26–30s", "role": "高光定格", "desc": "焕然一新的空间 + 商品稳态定格收口"},
        ],
        "director_blueprint": (
            "极度解压对比剧情：前紧后松、强视听爽感。"
            "0-4s 令人难受的日常脏乱/卡顿/繁琐痛点特写 + 人物皱眉抓狂反应；"
            "4-9s 痛点升级强化“受够了”的情绪共鸣；"
            "9-15s 主角利落拿出目标商品开始处理（严格锁定外观与操作真实物理）；"
            "15-21s 给予极度解压的近景实测画面与细腻 ASMR 真实操作拟音；"
            "21-26s 人物瞬间从焦躁变成极度舒爽的微笑，旁观者/主角脱口夸赞核心优势；"
            "26-30s 整洁画面搭配商品高光定格收尾。"
        ),
    },
    "drama_pov_reveal": {
        "id": "drama_pov_reveal",
        "name": "POV 真实自嘲种草",
        "tag": "全品类 UGC · 欧美爆量",
        "cast_hint": "solo_pov",
        "hook_formula": "0–4s 第一视角自嘲以前踩过的坑 → 展示换上好物后的真实体验 → 朋友推门追问在哪买的",
        "beats_preview": [
            {"time": "0–4s", "role": "POV 钩子", "desc": "面向镜头像朋友聊天一样自嘲踩坑经历"},
            {"time": "4–9s", "role": "痛点共鸣", "desc": "一句大实话戳中目标买家的日常困扰"},
            {"time": "9–15s", "role": "好物登场", "desc": "自然拿起真实商品展示外观与质感细节"},
            {"time": "15–21s", "role": "上手实测", "desc": "生活化真实使用演示，毫无硬广感"},
            {"time": "21–26s", "role": "口碑反转", "desc": "分享用后最意外的惊喜卖点（可带好友入画附和）"},
            {"time": "26–30s", "role": "真诚收口", "desc": "干净商品特写定格 + 自然口语种草 CTA"},
        ],
        "director_blueprint": (
            "原生 TikTok / Reels POV 轻喜剧种草（极低广告防备心）："
            "0-4s Role A 自然对镜（像跟闺蜜/网友吐槽）抛出高共鸣自嘲钩子；"
            "4-9s 快速带出之前踩雷的痛点槽点；"
            "9-15s 自然亮出目标商品并近景展示真实做工/质地（零变形锁形）；"
            "15-21s 第一人称真实使用演示，自然光线与生活化手部/表情互动；"
            "21-26s 坦诚说出最打动自己的核心亮点（绝不念说明书，用地道口语）；"
            "26-30s 镜头稳稳落回商品高光画面，轻松一句引导点击了解。"
        ),
    },
}

DRAMA_HOOK_VARIANTS: list[tuple[str, str]] = [
    ("情绪质疑冲突开头", "前 4 秒用对方当面泼冷水/质疑是智商税的强情绪冲突瞬间抓停观众"),
    ("突发危机翻车开头", "前 4 秒用出门/聚会/使用前的突发社死或崩溃痛点制造强悬念"),
    ("毒舌反问反差开头", "前 4 秒用一句戳心反问 + 表情突变直接制造情绪欠债，勾起看反转的欲望"),
]

DRAMA_MARKET_CULTURE: dict[str, dict[str, Any]] = {
    "US": {
        "name": "美国市场 (US)",
        "default_language": "英文",
        "tone": "Witty relatable American TikTok skit / POV comedy — natural conversational banter, subtle eye-roll & dry humor, zero melodramatic soap-opera acting.",
        "setting_hint": "Bright modern sunlit American home kitchen, vanity, living area, or cozy home office with natural daylight.",
    },
    "UK": {
        "name": "英国市场 (UK)",
        "default_language": "英文",
        "tone": "Dry British wit, understated playful teasing between friends/partners, authentic everyday realism.",
        "setting_hint": "Cozy refined British flat with natural window daylight, warm wood & neutral textures.",
    },
    "EU": {
        "name": "欧洲市场 (EU)",
        "default_language": "英文",
        "tone": "Effortless European editorial lifestyle humor, crisp authentic dialogue, quality-focused appreciation.",
        "setting_hint": "Minimalist sunlit European apartment with oak accents and clean modern aesthetics.",
    },
    "CN": {
        "name": "中国市场 (CN)",
        "default_language": "中文",
        "tone": "紧凑高能、接地气的抖音/小红书带货轻短剧：台词短促有梗、表情反差鲜明、节奏爽利不拖沓，真香反转直击买点。",
        "setting_hint": "明亮精致的现代中式/奶油风居家客厅、餐桌、梳妆台或都市白领工位，自然柔和日光。",
    },
    "JP": {
        "name": "日本市场 (JP)",
        "default_language": "日文",
        "tone": "Polite yet expressive Japanese lifestyle skit — subtle surprise over craftsmanship, cleanliness & thoughtful design details.",
        "setting_hint": "Serene tidy modern Japanese apartment with warm pale wood, soft sheer curtain daylight.",
    },
    "KR": {
        "name": "韩国市场 (KR)",
        "default_language": "韩文",
        "tone": "Trendy Seoul aesthetic lifestyle banter — quick expressive reactions, visual beauty & practical payoff.",
        "setting_hint": "Bright curated Seoul modern apartment or chic cafe-style desk with crisp soft daylight.",
    },
    "SEA": {
        "name": "东南亚市场 (SEA)",
        "default_language": "英文",
        "tone": "Lively expressive relatable drama — vivid facial reactions, high-value surprise & enthusiastic friend recommendation.",
        "setting_hint": "Bright airy modern tropical condo with natural daylight and clean warm surfaces.",
    },
    "ME": {
        "name": "中东市场 (ME)",
        "default_language": "英文",
        "tone": "Warm hospitable luxury-minded banter — tasteful elegance, admiration for quality & generous gifting appeal.",
        "setting_hint": "Spacious sunlit contemporary upscale home interior with warm travertine and refined accents.",
    },
    "AU": {
        "name": "澳洲市场 (AU)",
        "default_language": "英文",
        "tone": "Easygoing sunny Australian banter — candid friendly teasing, effortless practical payoff.",
        "setting_hint": "Airy sunlit Australian coastal-modern home space with abundant natural daylight.",
    },
}

DRAMA_STEP1_SYSTEM_PROMPT = """你是全球顶级的「30秒高转化商业带货短剧总编导 + 视觉防穿帮总监」。
你擅长把任意品类电商商品（食品保健、美妆个护、3C 数码、厨卫家电、服饰、家居、母婴宠物等）无缝植入 **30 秒高密度微短剧**，做到：
- **前 4 秒情绪欠债抓停**（冲突/质疑/翻车/自嘲，绝不硬广开场）；
- **第 3 幕（9–15 秒）商品作为“破局道具”自然登场**，外观 100% 锁死实物图；
- **第 4–5 幕实测打脸 + 借对手/同伴的震惊真香反应说出核心卖点**（比自夸转化高 3 倍）；
- **全程适配原生音画大模型一次直出（1×30s 单次生成）**，确保双人外貌/穿搭/声线稳定、嘴型与对白节奏自然、零穿帮！

【防穿帮与视觉锁死铁律】：
1. **实物图永远是唯一视觉真相**：先仔细观察上传的所有商品图！准确识别商品真实品类、轮廓、主色、标签/包装细节与真实尺寸比例（绝不脑补不存在的功能或配件），并注明需隔离剔除的脏图元素（水印/促销贴纸/拼图框/杂背景）。
2. **双人角色强区分防跳脸防撞衫**（`cast_mode == "dual_actor"` 时）：
   - 为 `role_a`（主角）与 `role_b`（对手/闺蜜/伴侣/同事）分别锁定截然不同、极具辨识度的外观特征、**对比色日常穿搭**（且绝不与商品主色撞色！）和**差异化声线**（如 A 温暖清脆 vs B 略带俏皮低沉/质疑感），确保视频模型 30 秒内绝不混脸、绝不串音！
   - 若输入包含用户指定的 `selected_host_ref`，`role_a` 的外貌特征必须 100% 忠实匹配该主播参考图。
3. **单一连贯空间与单一自然光源**：全片锁死在同一个最契合商品真实品类的真实生活空间（若用户指定了 `selected_location_ref` 则 100% 沿用），绝不在 30 秒内乱切 5 个无关地点导致人物跳戏。
4. **严格语速控字 & 留白切点**：
   - 全片拆为 `beat_count` 幕（30 秒固定 **6 幕**，20 秒 **5 幕**，15 秒 **4 幕**），时间轴严丝合缝铺满 `0.0 -> target_duration_sec`；
   - **每幕台词字数必须符合真实说话语速**（中文 `<= duration_sec * 3.9 字`，英文 `<= duration_sec * 2.4 词`，日/韩按同等自然语速），短句口语化，严禁书面语与说明书腔！
   - **最后一幕（结尾高光定格）**要给片尾 1.8 秒 CTA 卡片留足呼吸感，台词务必更短（中文 `<= 12 字`，英文 `<= 8 词`），确保说完再落稳态不截词！
5. **明确手部数量与物理接触**：严禁写模糊的 `hands enter from both sides`（易长出 4 只手），必须写清具体角色单手或双手（如 `Role A holds the glass jar with her right hand and opens the lid with her left hand`）；明确区分刚体锁死（轮廓/主色/标签不形变）与真实物理动态（液体光泽/膏体延展/蒸汽/弹性）。

只输出单个严格 JSON 对象：
{
  "product_truth": {
    "product_category": "food_beverage|beauty_skincare|consumer_electronics|kitchen_dining|home_living|apparel_fashion|pet_supplies|outdoor_sports|general_product",
    "primary_image_index": 1,
    "primary_color_version": "唯一商品主色与包装主视觉锁定",
    "product_identity": "基于实物图的商品品类、外观轮廓、尺寸比例与核心细节精确描述（中英双语关键特征）",
    "rigid_lock_parts": ["刚体锁死项1（精确轮廓/主色/标签不形变）", "刚体锁死项2"],
    "natural_physics_parts": ["允许真实物理反馈的细节（如液体流动/膏体质地/蒸汽/光影反光/织物微动）"],
    "dirty_image_isolation": ["严禁带入原图促销字、水印、拼图边框与杂背景"],
    "image_roles": [
      {"index": 1, "role": "primary_product", "keep": "锁定主色、轮廓与真实外观", "exclude": "剔除水印、杂字与无关背景"}
    ]
  },
  "drama_concept": {
    "title": "本集短剧核心爆点标题（<=16字）",
    "conflict_hook": "前4秒如何制造情绪欠债",
    "product_breakthrough": "商品如何在第3幕作为破局道具丝滑登场",
    "reversal_payoff": "对手如何态度180度反转说出卖点"
  },
  "setting_and_lighting": {
    "location_en": "Single cohesive authentic lifestyle setting matching product category and target region (English, rich natural props, zero clutter)",
    "lighting_anchor_en": "Single consistent soft natural daylight direction, warm realistic skin tones, true neutral product color"
  },
  "cast_lock": {
    "cast_mode": "dual_actor|solo_pov",
    "role_a": {
      "label": "主角（如 闺蜜A / 妻子 / 主角）",
      "appearance_and_wardrobe_en": "Distinct natural local resident matching target region, exact hair, age, and contrasting wardrobe color (never clashing with product)",
      "voice_profile_en": "Warm confident natural native speaker voice"
    },
    "role_b": {
      "label": "对手角色（如 闺蜜B / 丈夫 / 同事；solo_pov 填 none）",
      "appearance_and_wardrobe_en": "Visually distinct second local resident with clearly contrasting hair & wardrobe color from Role A (or 'none' for solo_pov)",
      "voice_profile_en": "Expressive slightly skeptical-to-amazed contrasting native voice (or 'none')"
    }
  },
  "beats": [
    {
      "beat_no": 1,
      "start_sec": 0.0,
      "end_sec": 4.5,
      "duration_sec": 4.5,
      "beat_role": "冲突钩子|质疑升级|商品破局|实测打脸|真香求链|高光定格",
      "product_visible": false,
      "speaker": "role_b|role_a|voiceover|none",
      "speaker_name": "闺蜜B",
      "on_camera_speaking": true,
      "dialogue_line": "Short punchy natural native spoken line strictly within word budget",
      "emotion_cue": "Skeptical raised eyebrow, playful teasing tone",
      "foley_cue": "Subtle natural room ambience / realistic action sound",
      "camera_and_action_en": "Medium close-up 45-degree natural handheld lifestyle framing. Exact character posture, facial expression, spatial position, and single clear action (zero extra hands, exact product lock when visible). Single natural daylight.",
      "on_screen_hook_text": "Punchy top hook text (<=6 words, only on Beat 1 & key reversal beat; leave empty on others)"
    }
  ],
  "cta_card": {
    "headline": "Short punchy CTA headline (<=4 words / <=8字)",
    "offer": "Core conversion offer (<=5 words / <=10字)",
    "button": "Shop Now ↓"
  }
}
"""

DRAMA_QA_FIX_PROMPT = """你是资深 30 秒带货短剧防穿帮质检修复导演。
下面这份 30 秒短剧剧本未通过自动化防穿帮/节奏 QA 门禁（`qa_issues` 列出了具体问题）。
请你**只修复 `qa_issues` 指出的问题**，保持其余高质量剧情冲突、角色设定、商品视觉事实与 JSON 顶层结构完全不变，返回修复后的完整 JSON 对象。
重点规则：
- 若某幕台词超字数，精简为更短更有力的地道口语，确保说话自然不抢拍；
- 若出现模糊复数手部描述，明确指定为某一角色的单手或一左一右双手；
- 若商品在第 3 幕结束前仍未清晰登场，调整第 3 幕让商品以清晰锁形特写自然入画破局；
- 确保 `beats` 总时长严格贴合 `target_duration_sec`。
"""

_MULTI_HAND_RE = re.compile(
    r"\b(hands\s+enter\s+from\s+(both|left\s+and\s+right)|multiple\s+hands|several\s+hands)\b", re.I
)
_RIGID_CONFLICT_RE = re.compile(r"\b(fully\s+rigidly\s+locked\s+with\s+zero\s+morphing)\b", re.I)


def _resolve_drama_binding(db: Session, step_key: str, **kwargs: Any):
    """Resolve PipelineBinding for `drama_commerce`, falling back cleanly to `sofa_replicate` / `video_replicate`."""
    try:
        return resolve_step_binding(db, "drama_commerce", step_key, **kwargs)
    except Exception:
        fallback_map = {
            "drama_step1_script": ("video_replicate", "rep_step2_script"),
            "drama_step2_video_gen": ("video_replicate", "rep_step4_shot_video_tts"),
            "drama_step3_master_pack": ("video_replicate", "rep_step5_edit_pack"),
        }
        fb_pipe, fb_step = fallback_map.get(step_key, ("sofa_replicate", "rep_step2_script"))
        try:
            return resolve_step_binding(db, fb_pipe, fb_step, **kwargs)
        except Exception:
            return resolve_step_binding(db, "sofa_replicate", fb_step, **kwargs)


def _beat_count_for_duration(duration: int) -> int:
    if duration >= 25:
        return 6
    if duration >= 18:
        return 5
    return 4


def _save_drama_asset(
    db: Session,
    *,
    task: Task,
    kind: str,
    filename: str,
    content_type: str,
    data: bytes,
    meta: dict[str, Any],
    category: str = "general",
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


def _normalize_drama_beats(raw_beats: list[dict[str, Any]], *, duration: int, beat_count: int) -> list[dict[str, Any]]:
    beats = [dict(b) for b in (raw_beats or []) if isinstance(b, dict)][:beat_count]
    if not beats:
        return []
    raw_durs: list[float] = []
    for b in beats:
        d_raw = b.get("duration_sec")
        st_raw = b.get("start_sec")
        ed_raw = b.get("end_sec")
        if d_raw is not None and float(d_raw) > 1.0:
            d_val = float(d_raw)
        elif st_raw is not None and ed_raw is not None and float(ed_raw) > float(st_raw) + 1.0:
            d_val = float(ed_raw) - float(st_raw)
        else:
            d_val = float(duration) / max(1, len(beats))
        raw_durs.append(max(2.5, d_val))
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
        b["duration_sec"] = round(max(2.0, ed - st), 2)
    return beats


def _audit_drama_script(script_obj: dict[str, Any], *, duration: int, language: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    beats = script_obj.get("beats") or []
    if not beats:
        return [{"severity": "critical", "beat_no": 0, "issue": "未生成剧情分幕 beats", "needs_auto_fix": True}]

    is_cjk = any(k in (language or "") for k in ("中", "日", "韩", "zh", "ja", "ko"))
    any_product_early = any(bool(b.get("product_visible")) for b in beats[: max(3, len(beats) - 1)])
    if not any_product_early:
        issues.append({
            "severity": "critical",
            "beat_no": min(3, len(beats)),
            "issue": "前 3 幕均未让目标商品清晰登场破局，易导致完播不转化",
            "needs_auto_fix": True,
        })

    for idx, b in enumerate(beats):
        bno = int(b.get("beat_no") or idx + 1)
        dur = float(b.get("duration_sec") or 5.0)
        line = str(b.get("dialogue_line") or "").strip()
        act = str(b.get("camera_and_action_en") or "")
        is_last = idx == len(beats) - 1
        eff_dur = max(1.6, dur - 1.5) if is_last else dur
        if line:
            if is_cjk:
                cnt = len(re.sub(r"[\s，。！？、,.!?\"'“”]", "", line))
                budget = int(eff_dur * 4.5)
                if cnt > budget + 5:
                    issues.append({
                        "severity": "warning",
                        "beat_no": bno,
                        "issue": f"第 {bno} 幕台词偏长({cnt}字 > 建议{budget}字)，易抢拍或尾句被截断",
                        "needs_auto_fix": cnt > budget + 10,
                    })
            else:
                words = len(re.findall(r"[A-Za-z0-9']+", line))
                budget = int(eff_dur * 2.8)
                if words > budget + 4:
                    issues.append({
                        "severity": "warning",
                        "beat_no": bno,
                        "issue": f"Beat {bno} dialogue too long ({words} words > ~{budget} budget)",
                        "needs_auto_fix": words > budget + 8,
                    })
        if _MULTI_HAND_RE.search(act):
            issues.append({
                "severity": "warning",
                "beat_no": bno,
                "issue": f"第 {bno} 幕含模糊复数手部描述，存在多手畸形风险",
                "needs_auto_fix": False,
            })
    return issues


def _sanitize_drama_beats_deterministic(beats: list[dict[str, Any]]) -> None:
    for b in beats:
        act = str(b.get("camera_and_action_en") or "")
        if _MULTI_HAND_RE.search(act):
            act = _MULTI_HAND_RE.sub("Role A's right hand and left hand (two hands total of one person) enter naturally", act)
        if _RIGID_CONFLICT_RE.search(act):
            act = _RIGID_CONFLICT_RE.sub("product silhouette, branding and true color remain rigidly locked while materials show natural physics", act)
        b["camera_and_action_en"] = act.strip()


def _build_drama_refs(
    db: Session,
    *,
    prod_assets: list[Asset],
    script_out: dict[str, Any],
    host_id: str | None = None,
    location_id: str | None = None,
    extra_lead_ref: tuple[Path, str | None, str] | None = None,
    max_total_images: int = 8,
) -> tuple[list[tuple[Path, str | None]], list[str], list[dict[str, Any]]]:
    """Assemble strictly isolated `@图片1..N` references (0 AI fusion cost: direct real assets!)."""
    truth = script_out.get("product_truth") or {}
    prim_idx = 1
    try:
        prim_idx = int(truth.get("primary_image_index") or 1)
    except (TypeError, ValueError):
        prim_idx = 1
    if not (1 <= prim_idx <= max(1, len(prod_assets))):
        prim_idx = 1

    paths: list[tuple[Path, str | None]] = []
    manifest: list[str] = []
    preview: list[dict[str, Any]] = []

    if extra_lead_ref:
        lp, ltos, lnote = extra_lead_ref
        if lp.is_file():
            paths.append((lp, ltos))
            manifest.append(f"- @图片{len(paths)} ：【上一幕尾帧连续性锚点】{lnote}")

    # Reorder product assets so primary is first
    ordered_prod: list[Asset] = []
    if prod_assets:
        ordered_prod.append(prod_assets[prim_idx - 1])
        for i, a in enumerate(prod_assets, 1):
            if i != prim_idx:
                ordered_prod.append(a)

    prim_color = str(truth.get("primary_color_version") or "").strip()
    dirty_iso = "；".join(str(x) for x in (truth.get("dirty_image_isolation") or ["严禁带入促销文字、水印、拼图框与杂背景"])[:2])

    for pos, a in enumerate(ordered_prod[:4]):
        p = Path(a.file_path)
        if not p.is_file() or len(paths) >= max_total_images:
            continue
        paths.append((p, a.tos_key))
        tag = f"@图片{len(paths)}"
        role_lbl = "主商品锁形参考图" if pos == 0 else f"商品细节角度图 #{pos + 1}"
        keep = (
            f"100% 锁定商品唯一主色（{prim_color}）、外观轮廓、标签排版与真实尺寸比例"
            if pos == 0 and prim_color
            else "锁定商品外观轮廓、材质纹理与真实比例"
        )
        manifest.append(f"- {tag} ：【{role_lbl}】{keep}；负向隔离：{dirty_iso}")
        preview.append({"ref_tag": tag, "asset_id": a.id, "url": f"/api/v1/assets/{a.id}/content", "role_label": role_lbl})

    # Optional user-selected Host image from Asset Library
    if host_id and host_id not in {"auto", "none"} and len(paths) < max_total_images:
        host = db.get(HostProfile, host_id)
        if host and host.image_asset_id:
            ha = db.get(Asset, host.image_asset_id)
            if ha and Path(ha.file_path).is_file():
                paths.append((Path(ha.file_path), ha.tos_key))
                tag = f"@图片{len(paths)}"
                manifest.append(f"- {tag} ：【主角（Role A）人物形象参考】全片 Role A 保持此主播相貌与自然气质，严禁跳脸。")
                preview.append({"ref_tag": tag, "asset_id": ha.id, "url": f"/api/v1/assets/{ha.id}/content", "role_label": f"主角：{host.name}"})

    # Optional user-selected Location image from Asset Library
    if location_id and location_id not in {"auto", "none"} and len(paths) < max_total_images:
        loc = db.get(LocationProfile, location_id)
        if loc and loc.image_asset_id:
            la = db.get(Asset, loc.image_asset_id)
            if la and Path(la.file_path).is_file():
                paths.append((Path(la.file_path), la.tos_key))
                tag = f"@图片{len(paths)}"
                manifest.append(f"- {tag} ：【实景拍摄空间参考】全片锁定此空间的装修材质、光线方向与生活氛围，不中途换房间。")
                preview.append({"ref_tag": tag, "asset_id": la.id, "url": f"/api/v1/assets/{la.id}/content", "role_label": f"场地：{loc.name}"})

    return paths, manifest, preview


def _compile_drama_video_prompt(
    *,
    script_out: dict[str, Any],
    beats: list[dict[str, Any]],
    duration: int,
    ratio: str,
    language: str,
    market_info: dict[str, Any],
    ref_manifest: list[str],
    act_note: str = "",
    fix_prompt: str = "",
) -> str:
    """Compile a high-cohesion theatrical commercial drama prompt tailored for 30s single-pass or 15s Act-Chain."""
    truth = script_out.get("product_truth") or {}
    setting = script_out.get("setting_and_lighting") or {}
    cast = script_out.get("cast_lock") or {}
    concept = script_out.get("drama_concept") or {}

    role_a = cast.get("role_a") or {}
    role_b = cast.get("role_b") or {}
    is_dual = str(cast.get("cast_mode") or "dual_actor") == "dual_actor" and str(role_b.get("appearance_and_wardrobe_en") or "").lower() not in {"", "none"}

    rigid_txt = "；".join(str(x) for x in (truth.get("rigid_lock_parts") or [])[:4]) or "严格锁定商品真实外观、主色与比例"
    phys_txt = "；".join(str(x) for x in (truth.get("natural_physics_parts") or [])[:3]) or "自然真实的材质光影与交互反馈"

    cast_lines = (
        f"- 主角 Role A（{role_a.get('label', '主角')}）：{role_a.get('appearance_and_wardrobe_en', '')}｜声线：{role_a.get('voice_profile_en', '')}\n"
        + (
            f"- 对手 Role B（{role_b.get('label', '对手')}）：{role_b.get('appearance_and_wardrobe_en', '')}｜声线：{role_b.get('voice_profile_en', '')}\n"
            f"- 角色一致性铁律：全片仅此两位固定角色，外貌、发型、对比色穿搭与各自声线全程 100% 锁死不跳脸不串音！\n"
            if is_dual
            else "- 角色一致性铁律：全片保持同一位主角外貌、穿搭与亲切自然声线，不跳脸不变装。\n"
        )
    )

    beat_blocks: list[str] = []
    base_start = float(beats[0].get("start_sec") or 0.0) if beats else 0.0
    for idx, b in enumerate(beats, 1):
        rel_st = max(0.0, float(b.get("start_sec") or 0.0) - base_start)
        rel_ed = max(rel_st + 1.5, float(b.get("end_sec") or (rel_st + 4.5)) - base_start)
        role_tag = str(b.get("beat_role") or f"第{idx}幕")
        act = str(b.get("camera_and_action_en") or "")
        emo = str(b.get("emotion_cue") or "")
        foley = str(b.get("foley_cue") or "realistic subtle room ambience and action foley")
        line = str(b.get("dialogue_line") or "").strip()
        spk = str(b.get("speaker") or "role_a")
        spk_name = str(b.get("speaker_name") or ("主角" if spk == "role_a" else "对手"))
        on_cam = bool(b.get("on_camera_speaking", True))

        if line:
            if on_cam and spk in {"role_a", "role_b"}:
                talk = f"{spk_name}（{spk.upper()}）出镜自然开口说{language}（口型精准同步、微表情贴合情绪：{emo}）：“{line}”；同步现场拟音：{foley}。"
            else:
                talk = f"画外由 {spk_name} 用一致声线自然旁白说{language}（画面人物不张嘴抢口型）：“{line}”；同步现场拟音：{foley}。"
        else:
            talk = f"无台词，保留细腻真实的现场动作拟音：{foley}。"

        prod_flag = "【本幕商品清晰入画，100% 锁形零变形】" if b.get("product_visible") else "【剧情铺垫/反应镜】"
        beat_blocks.append(
            f"### 第0{idx}幕｜{rel_st:.1f}–{rel_ed:.1f} 秒｜{role_tag} {prod_flag}\n"
            f"- 表演与镜头调度：{act}\n"
            f"- 情绪与原生对白：{talk}"
        )

    act_header = f"- 段落衔接要求：{act_note}\n" if act_note else ""
    fix_block = f"\n\n### 定向改版指令（最高优先级）\n{fix_prompt}" if fix_prompt else ""

    return (
        f"### 商业带货微短剧全片设定（{duration} 秒 · {ratio} · {market_info['name']}）\n"
        f"- 剧情主题与节奏：{concept.get('title', '高转化剧情反转短剧')}｜表演基调：{market_info.get('tone', '')}\n"
        f"{act_header}"
        f"- 单一连贯空间与光源（全片同一空间不跳场景）：{setting.get('location_en', market_info.get('setting_hint', ''))}｜光源：{setting.get('lighting_anchor_en', 'Single soft natural daylight')}\n"
        f"{cast_lines}"
        f"- 破局商品视觉真相：{truth.get('product_identity', '')}"
        + (f"（全片唯一主色：{truth.get('primary_color_version')}）" if truth.get("primary_color_version") else "") + "\n"
        f"- 刚体锁死（严禁变形/漏字/变色）：{rigid_txt}\n"
        f"- 真实物理动态：{phys_txt}\n"
        f"- 音画铁律：全程开启原生音画同步，对话清晰自然贴近日常真实语境，禁止播音腔与机械感；画面干净无内嵌字幕、无水印、无贴纸；最后一秒落于干净稳态。\n\n"
        + "\n\n".join(beat_blocks)
        + "\n\n### 本次参考素材（严格边界隔离）\n"
        + "\n".join(ref_manifest)
        + fix_block
    )


def _model_supports_duration(db: Session, model_id: str | None, duration: int) -> bool:
    """Check YYModelCatalog to know if a single call supports `duration` (e.g. 30s on Seedance 2.5 / MAGI-2)."""
    if duration <= 15:
        return True
    if model_id:
        row = db.get(YYModelCatalog, model_id)
        if row and row.durations:
            return int(duration) in [int(x) for x in row.durations]
    # Check if ANY available seedance-2.5 / magi-2 catalog model supports `duration`
    cands = db.query(YYModelCatalog).filter(YYModelCatalog.status == "available").all()
    for c in cands:
        if c.durations and int(duration) in [int(x) for x in c.durations]:
            return True
    return False


def _call_video_with_fallback(video_client: Any, db: Session, **kwargs: Any) -> dict[str, Any]:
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


def execute_drama_commerce_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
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
    params = snap.get("params") or {"resolution": "720p", "duration": 30, "ratio": "9:16", "language": "英文"}
    duration = int(params.get("duration") or 30)
    duration = max(10, min(30, duration))
    ratio = str(params.get("ratio") or "9:16")
    resolution = str(params.get("resolution") or "720p")
    region_code = str(snap.get("target_region") or "US").upper()
    market_info = DRAMA_MARKET_CULTURE.get(region_code, DRAMA_MARKET_CULTURE["US"])
    language = str(params.get("language") or market_info["default_language"] or "英文")
    template_id = str(snap.get("drama_template_id") or "drama_bestie_slap")
    template = DRAMA_TEMPLATES.get(template_id, DRAMA_TEMPLATES["drama_bestie_slap"])
    cast_mode = str(snap.get("drama_cast_mode") or template.get("cast_hint") or "dual_actor")
    review_mode = str(snap.get("review_mode") or ("always" if snap.get("pause_before_render") else "smart")).strip().lower()
    beat_count = _beat_count_for_duration(duration)

    prod_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    prod_assets = [a for a in prod_assets if a and Path(a.file_path).is_file()]
    if not prod_assets:
        raise RuntimeError("剧情带货至少需要上传 1 张商品实物图")

    # ------------------------------------------------------------------
    # STEP 1: Merged Multimodal Product Truth + 6-Beat 30s Drama Script + Anti-Glitch QA + Smart Gate
    # ------------------------------------------------------------------
    if step_key == "drama_step1_script":
        host_id = snap.get("host_id") if snap.get("host_id") not in {None, "", "auto", "none", "Z001"} or snap.get("drama_host_explicit") else None
        location_id = snap.get("location_id") if snap.get("location_id") not in {None, "", "auto", "none", "P001"} or snap.get("drama_location_explicit") else None
        host_obj = db.get(HostProfile, host_id) if host_id else None
        loc_obj = db.get(LocationProfile, location_id) if location_id else None
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()

        inp = {
            "product_name": snap.get("product_name") or "",
            "product_detail": snap.get("product_detail") or "",
            "drama_template": {
                "id": template["id"],
                "name": template["name"],
                "hook_formula": template["hook_formula"],
                "director_blueprint": template["director_blueprint"],
            },
            "cast_mode": cast_mode,
            "target_duration_sec": duration,
            "beat_count": beat_count,
            "aspect_ratio": ratio,
            "target_region": region_code,
            "market_culture": market_info,
            "language": language,
            "selected_host_ref": {"name": host_obj.name, "persona": getattr(host_obj, "persona", "")} if host_obj else None,
            "selected_location_ref": {"name": loc_obj.name, "description": getattr(loc_obj, "description", "")} if loc_obj else None,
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

        llm_images: list[tuple[str, Path]] = [(f"目标商品实物图{i + 1}", Path(a.file_path)) for i, a in enumerate(prod_assets[:4])]
        if host_obj and host_obj.image_asset_id:
            ha = db.get(Asset, host_obj.image_asset_id)
            if ha and Path(ha.file_path).is_file():
                llm_images.append((f"指定主角参考图({host_obj.name})", Path(ha.file_path)))
        if loc_obj and loc_obj.image_asset_id:
            la = db.get(Asset, loc_obj.image_asset_id)
            if la and Path(la.file_path).is_file():
                llm_images.append((f"指定拍摄场地参考图({loc_obj.name})", Path(la.file_path)))

        binding = _resolve_drama_binding(db, "drama_step1_script")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=DRAMA_STEP1_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=llm_images,
            response_json=True,
            temperature=0.4,
        )
        out = dict(res["json"] or {})
        total_cost = Decimal(str(res.get("cost_yuan") or 0))
        total_lat = int(res.get("latency_ms") or 0)
        total_ptok = int(res.get("prompt_tokens") or 0)
        total_ctok = int(res.get("completion_tokens") or 0)

        beats = _normalize_drama_beats(out.get("beats") or [], duration=duration, beat_count=beat_count)
        out["beats"] = beats

        qa_issues = _audit_drama_script(out, duration=duration, language=language)
        auto_fix_needed = any(i.get("severity") == "critical" or i.get("needs_auto_fix") for i in qa_issues)
        qa_repaired = False
        if auto_fix_needed:
            try:
                ensure_not_cancelled(task_id)
                fix_res = invoke_llm(
                    binding.primary,
                    binding.fallbacks,
                    system_instruction=DRAMA_QA_FIX_PROMPT,
                    user_text=json.dumps(
                        {"qa_issues": qa_issues, "target_duration_sec": duration, "language": language, "script_to_fix": out},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    response_json=True,
                    temperature=0.2,
                )
                fixed = fix_res.get("json") or {}
                if isinstance(fixed, dict) and fixed.get("beats"):
                    out = {**out, **fixed}
                    beats = _normalize_drama_beats(out.get("beats") or [], duration=duration, beat_count=beat_count)
                    out["beats"] = beats
                    qa_repaired = True
                total_cost += Decimal(str(fix_res.get("cost_yuan") or 0))
                total_lat += int(fix_res.get("latency_ms") or 0)
                total_ptok += int(fix_res.get("prompt_tokens") or 0)
                total_ctok += int(fix_res.get("completion_tokens") or 0)
            except Exception as exc:
                logger.warning("Drama Step 1 QA auto-repair skipped: %s", exc)

        _sanitize_drama_beats_deterministic(beats)
        out["beats"] = beats
        remaining_qa = _audit_drama_script(out, duration=duration, language=language)
        has_critical = any(i.get("severity") == "critical" for i in remaining_qa)

        _, ref_manifest, ref_preview = _build_drama_refs(
            db,
            prod_assets=prod_assets,
            script_out=out,
            host_id=host_id,
            location_id=location_id,
        )
        out["direct_ref_assets"] = ref_preview
        out["direct_ref_manifest"] = ref_manifest
        out["template_used"] = template["id"]

        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = total_cost
        step.latency_ms = total_lat
        step.prompt_tokens = total_ptok
        step.completion_tokens = total_ctok
        step.validation_report = {
            "ok": bool(beats) and not has_critical,
            "beats_count": len(beats),
            "qa_repaired": qa_repaired,
            "remaining_issues": remaining_qa,
            "warnings": [i["issue"] for i in remaining_qa],
        }
        step.finished_at = utc_now()

        ensure_not_cancelled(task_id)
        if not bool(snap.get("keyframes_approved")):
            if review_mode == "always":
                task.status = "paused"
                task.current_step = "drama_step1_script"
            elif review_mode == "smart":
                if beats and not has_critical:
                    new_snap = dict(snap)
                    new_snap["auto_approved_by_ai"] = True
                    new_snap["keyframes_approved"] = True
                    task.input_snapshot = new_snap
                else:
                    task.status = "paused"
                    task.current_step = "drama_step1_script"
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # STEP 2: 1×30s Native Single-Pass Video Gen (Extreme Cost & Cohesion) + Automatic 2×15s Act-Chain Fallback
    # ------------------------------------------------------------------
    if step_key == "drama_step2_video_gen":
        s1 = upstream.get("drama_step1_script") or {}
        beats = s1.get("beats") or []
        if not beats:
            raise RuntimeError("剧情分幕为空，请先完成第 1 步剧情编剧")

        host_id = snap.get("host_id") if snap.get("drama_host_explicit") else None
        location_id = snap.get("location_id") if snap.get("drama_location_explicit") else None
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()

        quality_tier = str(snap.get("drama_quality_tier") or "cost_opt")  # cost_opt (720p Seedance 2.5) | cinema_1080p (MAGI-2)
        override_model = snap.get("video_model_id")
        if not override_model and quality_tier == "cinema_1080p":
            override_model = "yy-v-l28m"
            resolution = "1080p"

        binding = _resolve_drama_binding(db, "drama_step2_video_gen", override_primary_code=override_model)
        req_model = override_model or binding.primary.model_name
        can_single_pass = _model_supports_duration(db, req_model, duration)
        exec_strategy = "single_pass_native" if can_single_pass else "two_act_chain"

        step.status = "running"
        step.input_contract = {
            "exec_strategy": exec_strategy,
            "duration": duration,
            "ratio": ratio,
            "resolution": resolution,
            "beats_count": len(beats),
            "requested_model": req_model,
        }
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        settings = get_settings()
        video_client = build_video_client(binding.primary)
        total_cost = Decimal("0")
        step_warnings: list[str] = []
        act_clips: list[dict[str, Any]] = []
        used_model = req_model or binding.primary.model_name
        compiled_prompts: list[str] = []

        if exec_strategy == "single_pass_native":
            ref_paths, ref_manifest, ref_preview = _build_drama_refs(
                db, prod_assets=prod_assets, script_out=s1, host_id=host_id, location_id=location_id, max_total_images=8
            )
            prompt = _compile_drama_video_prompt(
                script_out=s1,
                beats=beats,
                duration=duration,
                ratio=ratio,
                language=language,
                market_info=market_info,
                ref_manifest=ref_manifest,
                fix_prompt=fix_prompt,
            )
            compiled_prompts.append(prompt)
            raw_mp4 = settings.media_path / "generated" / f"{task.id}_drama_raw.mp4"
            yy_res = _call_video_with_fallback(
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
                timeout_seconds=max(int(settings.VIDEO_TIMEOUT_SECONDS), 900),
                poll_seconds=settings.VIDEO_POLL_SECONDS,
                output_path=raw_mp4,
                on_submitted=lambda tid, mod: (
                    setattr(step, "external_task_id", tid),
                    setattr(step, "actual_model", mod),
                    db.commit(),
                ),
                idempotency_seed=f"{task.id}:{step.id}:drama_single_{duration}s",
                should_cancel=lambda: is_task_cancelled(task.id),
            )
            total_cost += Decimal(str(yy_res.get("cost_yuan") or 0))
            used_model = str(yy_res.get("model") or used_model)
            has_native_audio = probe_has_audio_stream(raw_mp4)
            vo_fallback_path: str | None = None
            if not has_native_audio:
                full_lines = " ".join(str(b.get("dialogue_line") or "").strip() for b in beats if b.get("dialogue_line")).strip()
                tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
                if full_lines and tts_tool and tts_tool.api_key:
                    try:
                        tts = synthesize_tts(tts_tool, text=full_lines, language=_resolve_tts_lang(language, region_code))
                        va = _save_drama_asset(
                            db, task=task, kind="audio", filename="drama_fallback_vo.mp3",
                            content_type=tts.get("mime_type", "audio/mpeg"), data=tts["audio_bytes"], meta={"task_id": task.id, "fallback": True},
                        )
                        vo_fallback_path = va.file_path
                        step_warnings.append("源视频未含音频轨，已自动启用 CosyVoice 兜底配音")
                    except Exception as exc:
                        step_warnings.append(f"兜底配音失败：{exc}")
            act_clips.append({
                "act_no": 1,
                "clip_path": str(raw_mp4),
                "target_sec": float(duration),
                "audio_path": vo_fallback_path,
                "has_native_audio": has_native_audio,
            })
        else:
            # Automatic 2-Act 15s Chain with FFmpeg last-frame continuity lock (for <=15s models!)
            mid_idx = max(1, len(beats) // 2)
            act1_beats = beats[:mid_idx]
            act2_beats = beats[mid_idx:]
            act1_dur = min(15, max(8, int(round(sum(float(b.get("duration_sec") or 5.0) for b in act1_beats)))))
            act2_dur = min(15, max(8, duration - act1_dur))

            # Act 1
            ref1_paths, ref1_manifest, ref_preview = _build_drama_refs(
                db, prod_assets=prod_assets, script_out=s1, host_id=host_id, location_id=location_id, max_total_images=8
            )
            prompt1 = _compile_drama_video_prompt(
                script_out=s1, beats=act1_beats, duration=act1_dur, ratio=ratio, language=language,
                market_info=market_info, ref_manifest=ref1_manifest,
                act_note="上半场（冲突起势 + 商品破局登场），结尾稳稳落于清晰商品与角色画面以便无缝衔接下半场。",
                fix_prompt=fix_prompt,
            )
            compiled_prompts.append(prompt1)
            act1_mp4 = settings.media_path / "generated" / f"{task.id}_drama_act1.mp4"
            res1 = _call_video_with_fallback(
                video_client, db, prompt=prompt1, duration=act1_dur, ratio=ratio, resolution=resolution,
                image_paths=ref1_paths, audio_paths=(), requested_model_id=req_model,
                use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
                allowed_families=snap.get("video_families"),
                timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS, poll_seconds=settings.VIDEO_POLL_SECONDS,
                output_path=act1_mp4,
                on_submitted=lambda tid, mod: (setattr(step, "external_task_id", tid), setattr(step, "actual_model", mod), db.commit()),
                idempotency_seed=f"{task.id}:{step.id}:drama_act1",
                should_cancel=lambda: is_task_cancelled(task.id),
            )
            total_cost += Decimal(str(res1.get("cost_yuan") or 0))
            used_model = str(res1.get("model") or used_model)
            act_clips.append({"act_no": 1, "clip_path": str(act1_mp4), "target_sec": float(act1_dur), "audio_path": None, "has_native_audio": probe_has_audio_stream(act1_mp4)})

            # Extract Act 1 crisp final frame as continuity anchor for Act 2!
            ensure_not_cancelled(task_id)
            meta1 = probe_video_meta(act1_mp4)
            tail_ts = max(0.2, (float(meta1.get("duration_ms") or act1_dur * 1000) / 1000.0) - 0.15)
            seam_jpg = settings.media_path / "generated" / f"{task.id}_act1_seam.jpg"
            seam_ref = None
            if extract_frame_at_timestamp(act1_mp4, tail_ts, seam_jpg) and seam_jpg.is_file():
                seam_ref = (seam_jpg, None, "100% 延续上半场尾帧的人物外貌、穿搭、空间环境与单一光线方向，绝不跳戏")

            ref2_paths, ref2_manifest, _ = _build_drama_refs(
                db, prod_assets=prod_assets, script_out=s1, host_id=host_id, location_id=location_id,
                extra_lead_ref=seam_ref, max_total_images=8,
            )
            prompt2 = _compile_drama_video_prompt(
                script_out=s1, beats=act2_beats, duration=act2_dur, ratio=ratio, language=language,
                market_info=market_info, ref_manifest=ref2_manifest,
                act_note="下半场（紧接 @图片1 上半场尾帧无缝续演：实测打脸 + 对手真香求链接 + 结尾商品高光定格）。",
                fix_prompt=fix_prompt,
            )
            compiled_prompts.append(prompt2)
            act2_mp4 = settings.media_path / "generated" / f"{task.id}_drama_act2.mp4"
            res2 = _call_video_with_fallback(
                video_client, db, prompt=prompt2, duration=act2_dur, ratio=ratio, resolution=resolution,
                image_paths=ref2_paths, audio_paths=(), requested_model_id=req_model,
                use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
                allowed_families=snap.get("video_families"),
                timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS, poll_seconds=settings.VIDEO_POLL_SECONDS,
                output_path=act2_mp4,
                idempotency_seed=f"{task.id}:{step.id}:drama_act2",
                should_cancel=lambda: is_task_cancelled(task.id),
            )
            total_cost += Decimal(str(res2.get("cost_yuan") or 0))
            act_clips.append({"act_no": 2, "clip_path": str(act2_mp4), "target_sec": float(act2_dur), "audio_path": None, "has_native_audio": probe_has_audio_stream(act2_mp4)})

        out = {
            "exec_strategy": exec_strategy,
            "model": used_model,
            "resolution": resolution,
            "duration": duration,
            "act_clips": act_clips,
            "direct_ref_assets": ref_preview,
            "compiled_prompts": compiled_prompts,
            "has_native_audio": any(bool(c.get("has_native_audio")) for c in act_clips),
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = used_model
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.validation_report = {"ok": True, "exec_strategy": exec_strategy, "clips_count": len(act_clips), "warnings": step_warnings}
        step.finished_at = utc_now()
        ensure_not_cancelled(task_id)
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # STEP 3: Local FFmpeg Master Delivery Pack (¥0, ~5s)
    # ------------------------------------------------------------------
    if step_key == "drama_step3_master_pack":
        s1 = upstream.get("drama_step1_script") or {}
        s2 = upstream.get("drama_step2_video_gen") or {}
        beats = s1.get("beats") or []
        act_clips = s2.get("act_clips") or []
        if not act_clips:
            raise RuntimeError("未找到第 2 步生成的短剧原始视频片段")

        step.status = "running"
        step.input_contract = {"clips_count": len(act_clips), "duration": duration, "ratio": ratio}
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        settings = get_settings()
        vid_id = new_id("vid")
        final_mp4 = settings.media_path / "generated" / f"{vid_id}.mp4"

        show_hook_text = bool(snap.get("show_hook_text", True))
        show_subtitles = bool(snap.get("show_subtitles", True))
        show_cta_card = bool(snap.get("show_cta_card", True))
        overlay_style = str(snap.get("overlay_style") or "minimal_editorial")
        cta_card = (s1.get("cta_card") or {}) if show_cta_card else None

        # Compute actual total video duration across acts to align 6-beat subtitle timeline cleanly
        shot_items: list[dict[str, Any]] = []
        actual_total_sec = 0.0
        for idx, c in enumerate(act_clips, 1):
            cp = Path(c["clip_path"])
            if not cp.is_file():
                raise RuntimeError(f"短剧原始片段不存在：{cp}")
            pm = probe_video_meta(cp)
            asec = max(2.0, round(float(pm.get("duration_ms") or c.get("target_sec", 15) * 1000) / 1000.0, 2))
            actual_total_sec += asec
            shot_items.append({
                "shot_no": idx,
                "clip_path": str(cp),
                "target_sec": asec,
                "audio_path": c.get("audio_path"),
                "hook_text": "",
                "voiceover_text": "",
            })

        tl_overrides: list[dict[str, Any]] = []
        if beats:
            raw_sum = sum(max(1.5, float(b.get("duration_sec") or 5.0)) for b in beats)
            cur_t = 0.0
            for idx_b, b in enumerate(beats):
                bdur = actual_total_sec * (max(1.5, float(b.get("duration_sec") or 5.0)) / max(0.1, raw_sum))
                nxt_t = actual_total_sec if idx_b == len(beats) - 1 else round(cur_t + bdur, 2)
                tl_overrides.append({
                    "shot_no": b.get("beat_no", idx_b + 1),
                    "timeline_start": round(cur_t, 2),
                    "timeline_end": round(nxt_t, 2),
                    "duration_sec": round(nxt_t - cur_t, 2),
                    "hook_text": str(b.get("on_screen_hook_text") or ""),
                    "voiceover_text": str(b.get("dialogue_line") or ""),
                })
                cur_t = nxt_t

        pack_res = ffmpeg_compose_tiktok_ad(
            shot_items=shot_items,
            output_path=final_mp4,
            aspect_ratio=ratio,
            resolution=str(s2.get("resolution") or resolution),
            show_hook_text=show_hook_text,
            show_subtitles=show_subtitles,
            cta_card=cta_card,
            bgm_path=None,
            overlay_style=overlay_style,
            preserve_native_audio=True,
            timeline_overrides=tl_overrides or None,
        )

        meta = probe_video_meta(final_mp4)
        sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()

        # Extract a clean mid-drama poster frame from the real generated video (fallback to product photo)
        poster_id = prod_assets[0].id
        poster_jpg = settings.media_path / "generated" / f"{vid_id}_poster.jpg"
        poster_ts = min(max(1.0, actual_total_sec * 0.35), max(1.0, actual_total_sec - 1.0))
        if extract_frame_at_timestamp(final_mp4, poster_ts, poster_jpg) and poster_jpg.is_file():
            pa = _save_drama_asset(
                db, task=task, kind="image", filename=f"{vid_id}_poster.jpg",
                content_type="image/jpeg", data=poster_jpg.read_bytes(),
                meta={"task_id": task.id, "video_id": vid_id},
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
            spec_summary=f"{duration}s · {s2.get('resolution', resolution)} · {ratio} · {region_code} · {template['name'].split('→')[0].strip()}",
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(final_mp4),
            poster_asset_id=poster_id,
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=str(s2.get("model") or "yy-v-z02g"),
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
            "overlays_burned": bool(pack_res.get("overlays_burned", False)),
            "has_audio_track": has_audio,
            "audio_source": str(pack_res.get("audio_source") or ("native_video_audio" if has_audio else "silent")),
            "timeline_shots": pack_res.get("timeline_shots") or [],
            "cta_card": cta_card or {},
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

    raise ValueError(f"Unknown drama_commerce step_key: {step_key}")
