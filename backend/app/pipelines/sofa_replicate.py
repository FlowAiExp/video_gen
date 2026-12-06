"""Pipeline C: 沙发类（成品 + 定制）跨境广告视频复刻引擎 (商业编导脑 + 导演剪辑眼 + 6 步标准化契约)."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, Task, VideoRecord, new_id, utc_now
from app.pipelines.contracts import get_latest_step, load_upstream_contracts, recalc_task_progress
from app.providers.image_client import generate_fused_scene_image
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import (
    extract_video_keyframes,
    ffmpeg_compose_video,
    probe_video_meta,
    remove_background,
)
from app.providers.registry import get_default_tool_by_category, resolve_step_binding
from app.providers.tts_client import synthesize_tts
from app.providers.yy_client import YingyueVideoClient

logger = logging.getLogger(__name__)

# Built-in Regional Sofa Cultural & Conversion Intelligence Matrix
SOFA_MARKET_PLAYBOOK: dict[str, dict[str, Any]] = {
    "US": {
        "name": "北美市场 (US / CA)",
        "units": "inch / ft",
        "default_language": "英文",
        "living_room_aesthetic": "Open-concept bright suburban living room, warm oak floor, plush rug, sunlit big windows, casual cozy throws",
        "typical_family": "Young family with kids and golden retriever/cat, prioritizing real-life durability and deep sink-in comfort",
        "key_pain_points": [
            "Pet-friendly scratch resistance",
            "Spill-proof & machine washable covers",
            "Modular reconfiguration for moving",
            "Narrow apartment doorway delivery (compression box)",
            "Deep sink-in cloud comfort",
        ],
        "tone": "Direct, authentic TikTok UGC conversational hook with immediate visual shock/relief proof",
        "cta_style": "Tap the orange cart / Order free fabric swatches today",
        "avoid": "Overly stiff showroom formality or unverified medical posture claims",
    },
    "EU": {
        "name": "欧洲市场 (UK / DE / FR)",
        "units": "cm / m",
        "default_language": "英文",
        "living_room_aesthetic": "Minimalist European apartment, muted linen/boucle tones, natural daylight, herringbone parquet, clean architectural lines",
        "typical_family": "Design-conscious urban couple valuing sustainability, tactile fabric craft, and tight staircase delivery",
        "key_pain_points": [
            "Narrow European staircase/door access",
            "Martindale rub durability & FSC solid wood frame",
            "Eco-certified stain-resistant fabric",
            "Multi-year warranty & craftsmanship",
        ],
        "tone": "Understated, tactile, craftsmanship-driven trust without loud shouting",
        "cta_style": "Explore custom sizes & request complimentary fabric samples",
        "avoid": "Loud aggressive discount yelling or cheap plastic sheen",
    },
    "ME": {
        "name": "中东市场 (UAE / SA)",
        "units": "cm / m",
        "default_language": "英文",
        "living_room_aesthetic": "Spacious luxury Majlis / villa living room, polished marble floors, warm gold/cream accents, grand L/U-shaped seating",
        "typical_family": "Extended family hosting guests in a generous formal-meets-comfort living room",
        "key_pain_points": [
            "Large family gathering seating capacity",
            "Bespoke custom dimensions & velvet/leather luxury finishes",
            "Stain-resistant hospitality fabrics",
            "Fast custom delivery & white-glove presence",
        ],
        "tone": "Elevated hospitality, prestige craftsmanship, generous customizability",
        "cta_style": "Customize your exact Majlis dimensions — direct from factory",
        "avoid": "Cramped spaces or casual low-end imagery",
    },
    "JP_KR": {
        "name": "日韩市场 (JP / KR)",
        "units": "cm",
        "default_language": "日语",
        "living_room_aesthetic": "Cozy Muji/modern compact apartment, warm natural wood, tidy storage, soft diffused daylight",
        "typical_family": "Compact urban household seeking multifunctional sofa-bed and calming tactile comfort",
        "key_pain_points": [
            "Space-saving foldable sofa bed & under-seat storage",
            "Easy cleaning & breathable fabric",
            "Soft rounded silhouette for small spaces",
        ],
        "tone": "Calm, practical ASMR tactile lifestyle story",
        "cta_style": "Check compact size options & easy delivery",
        "avoid": "Oversized bulky framing that feels cramped",
    },
    "SEA": {
        "name": "东南亚市场 (SG / MY / TH)",
        "units": "cm / ft",
        "default_language": "英文",
        "living_room_aesthetic": "Bright modern condo living room, tropical sunlight, airy cool-touch textiles, sleek tile floors",
        "typical_family": "Modern condo residents looking for breathable cooling fabric and direct factory value",
        "key_pain_points": [
            "Breathable cooling fabric in humid climate",
            "Anti-mold / wipe-clean tech fabric",
            "High value direct-from-factory pricing",
        ],
        "tone": "Energetic, practical comparison & instant value clarity",
        "cta_style": "Factory-direct price — tap below for instant color options",
        "avoid": "Heavy winter wool visuals",
    },
}

# Built-in Proven TikTok Sofa Viral Blueprints (ready-to-use when no MP4 is uploaded or combined with MP4)
SOFA_VIRAL_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "bp_spill_wipe": {
        "id": "bp_spill_wipe",
        "name": "☕ 浅色沙发泼咖啡强反差（防污防猫抓通用爆款）",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "hook_formula": "0-2.5s 浅米白沙发被泼深色咖啡制造心疼反差 → 1 秒纸巾擦净无痕 → 坐感深回弹 + 客厅全景促单",
        "default_duration": 15,
        "notes": (
            "0.0-3.0s 微距近景：深色冰美式/红酒直接洒在浅色沙发表面形成滚落水珠，纸巾一抹干净零残留（最强视觉止滑钩子）；"
            "3.0-7.5s 中景交互：手掌用力按压深坐垫展示云朵慢回弹与宠物抓挠不起球；"
            "7.5-11.5s 空间全景推镜：阳光客厅整体氛围与模块化/尺寸适配展示；"
            "11.5-15.0s 结尾促单：价格/色卡小样福利与行动号召。"
        ),
    },
    "bp_custom_fit": {
        "id": "bp_custom_fit",
        "name": "📐 成品留缝积灰 vs 定制严丝合缝（定制沙发高转化王牌）",
        "sofa_types": ["made_to_order"],
        "hook_formula": "0-3s 痛点对比：普通成品沙发靠墙留出尴尬死角积灰 → 镜头一转定制款严丝合缝卡满客厅 → 色卡/贵妃位自由选 + 免费寄样 CTA",
        "default_duration": 15,
        "notes": (
            "0.0-3.0s 痛点近景：强调买错成品沙发尺寸尴尬、贵妃位挡动线；"
            "3.0-7.5s 空间滑轨：展示定制沙发按客厅墙宽毫米级贴合，L型/U型与左右贵妃位自由定制；"
            "7.5-11.5s 面料色卡微距：抚摸雪尼尔/科技布/牛皮质感，切换多种色卡；"
            "11.5-15.0s 信任背书与促单：工厂直出无中间商，评论/点击领取免费面料小样。"
        ),
    },
    "bp_compression_unbox": {
        "id": "bp_compression_unbox",
        "name": "📦 真空压缩箱进窄门奇观开箱（成品跨境爆量结构）",
        "sofa_types": ["ready_to_ship"],
        "hook_formula": "0-3s 奇观开箱：一个箱子轻松推进窄楼梯/公寓门 → 剪开真空袋 3 秒膨胀成大云朵沙发 → 直接扑躺实测",
        "default_duration": 15,
        "notes": (
            "0.0-3.0s 奇观开箱钩子：小箱子进窄门，剪开包装瞬间膨胀舒展成饱满沙发（强完播奇观）；"
            "3.0-8.0s 舒适实测：人自然扑进深坐垫感受包裹感，零工具组装；"
            "8.0-12.0s 多场景适配：客厅全景展示高颜值与模块化拼接；"
            "12.0-15.0s 促单：现货速发+免搬楼烦恼，立刻点击下单。"
        ),
    },
    "bp_modular_cloud": {
        "id": "bp_modular_cloud",
        "name": "🧩 云朵模块化一秒变床 + 宠物实测（家庭种草爆款）",
        "sofa_types": ["ready_to_ship", "made_to_order"],
        "hook_formula": "0-3s 形态变化：单手推动模块 2 秒从 L 型沙发变身巨幕观影床 → 宠物/家庭放松互动 → 可拆洗打消顾虑",
        "default_duration": 15,
        "notes": (
            "0.0-3.0s 形态反差：快速把脚踏/模块拼成超大观影床，制造哇塞感；"
            "3.0-8.0s 生活代入：阳光午后放松躺卧、宠物安心趴在耐磨面料上；"
            "8.0-12.0s 细节证明：拉链可拆洗与厚实坐包特写；"
            "12.0-15.0s CTA：多种模块组合可选，点击查看今日优惠。"
        ),
    },
}

# Sofa-specific TikTok Hook Remix Variants (used when batch_hooks > 1)
SOFA_HOOK_VARIANTS: list[tuple[str, str]] = [
    ("泼污防抓强反差开头", "前 3 秒用浅色沙发泼咖啡/红酒水珠滚落并一纸擦净的极强视觉反差留住手指"),
    ("空间对比改造开头", "前 3 秒用普通客厅空旷/拥挤痛点秒切目标沙发入驻后的高颜值阳光客厅反差留人"),
    ("痛点反问实测开头", "前 3 秒用高共鸣反问（如买错尺寸/宠物抓烂沙发）配手掌按压慢回弹特写直接建信任"),
]

REP_STEP0_PROMPT = """你是顶级跨境电商沙发广告「商业编导脑 + 导演/剪辑眼」拉片专家。
基于提供的爆款参考视频关键帧（或参考视频链接/内置爆款骨架描述），逐镜拆解并揭示「为什么这一秒能留住人」「为什么这个镜头能促单」！
同时为每个镜头标注多模型路由类别 `shot_routing_class`（`macro_proof` 微距防污/材质实测 | `space_dolly` 客厅空间运镜 | `human_interaction` 人/宠交互与坐感形变 | `ugc_talking` 真人口播种草）。
只输出单个 JSON 对象：
{
  "viral_dna": {
    "core_hook_formula": "前3秒留人公式（视觉奇观/痛点反差/解压触感/价格冲击）",
    "hook_type": "spill_proof|space_makeover|custom_fit|compression_unbox|modular_transform",
    "pacing_style": "节奏类型与平均切镜频率（含推荐 BPM）",
    "conversion_arc": "完整转化逻辑链（Hook -> Trust Proof -> Desire -> CTA）"
  },
  "shots": [
    {
      "shot_no": 1,
      "start_sec": 0.0,
      "end_sec": 3.0,
      "shot_type": "近景特写|中景实测|全景空间|对比分屏",
      "shot_routing_class": "macro_proof|space_dolly|human_interaction|ugc_talking",
      "camera_motion": "手持跟拍|缓慢推进|固定机位|快切",
      "visual_anchor": "画面第一视觉重心",
      "why_this_second_retains": "商业编导剖析：这一秒为什么让用户停下手指不划走",
      "why_this_shot_converts": "转化归因：这个镜头消除什么顾虑或触发什么下单欲",
      "audio_cue": "人声语气/触感ASMR/节奏音效",
      "subtitle_pattern": "字幕信息密度与出现时机"
    }
  ]
}
"""

REP_STEP1_PROMPT = """你是跨境家居沙发品类与全球区域人文专家。
结合目标沙发素材（区分「成品现货款 ready_to_ship」与「定制款 made_to_order」）、尺寸规格、面料色板信息以及目标国家人文规则，输出沙发商业适配档案 JSON：
{
  "sofa_type": "ready_to_ship|made_to_order",
  "product_identity": "沙发款式、结构、扶手/靠包/脚座/缝线等不可漂移的刚性结构特征",
  "material_and_tactile": "面料材质与视觉触感卖点（科技布/猫抓布/雪尼尔/真皮等）",
  "dimension_and_scale_anchor": "真实三维比例与客厅占比锚点（防止AI把沙发生成过大或过小）",
  "customizable_dimensions": ["仅定制款填写：如尺寸模块/L型左右贵妃位/12色面料色卡；成品款可留空或写现货组合"],
  "market_cultural_fit": {
    "target_region": "",
    "living_room_setting": "符合该国中产真实审美的客厅软装与采光设计",
    "localized_pain_points": ["本地高频痛点1", "痛点2", "痛点3"],
    "conversion_offers": ["成品打现货快发/试坐/压缩箱进窄门；定制打工厂直出/免费领面料小样/尺寸随心定"]
  },
  "visual_lock_rules": ["必须100%锁定的结构与比例约束，防AI视频形变"]
}
"""

REP_STEP2_PROMPT = """你是跨境沙发爆款复刻编剧 + 剪辑节奏导演。
严格复刻 rep_step0 的镜头切点节奏与留人/促单杠杆，将原视频无缝换品为 rep_step1 中的目标沙发，用目标市场原生母语写高转化 TikTok 脚本！
如果输入中存在 `diagnosis_fix_prompt` 或 `creative_requirements`（如 Hook 裂变要求），必须 100% 优先落实！
只输出单个 JSON 对象：
{
  "replication_strategy": "如何保留原爆款灵魂并完成成品/定制沙发本土化重构",
  "full_voiceover": "完整流畅的本土口播全文（口语化、自然、符合总时长语速）",
  "shots": [
    {
      "shot_no": 1,
      "start_sec": 0.0,
      "end_sec": 3.0,
      "shot_routing_class": "macro_proof|space_dolly|human_interaction|ugc_talking",
      "scene_fusion_prompt_en": "Photorealistic interior photography prompt placing the EXACT target sofa into the localized living room, preserving armrests/stitching/legs/proportions 100%, camera angle matching original viral shot, natural daylight, no text, no watermark",
      "video_motion_prompt": "Detailed camera & subtle human/tactile interaction prompt (e.g. hand pressing cushion slow rebound, smooth dolly across fabric texture, modular rearrange) keeping sofa rigid structure consistent",
      "voiceover_line": "Native spoken line for this shot",
      "on_screen_hook_text": "TikTok safe-zone punchy text overlay (<=6 words)",
      "retention_check": "本镜留人点验证",
      "conversion_check": "本镜促单点验证"
    }
  ],
  "cta_card": {"headline": "", "offer": "", "button": ""}
}
"""


def _save_asset(db: Session, *, kind: str, filename: str, content_type: str, data: bytes, meta: dict[str, Any]) -> Asset:
    aid = new_id("asset")
    ext = Path(filename).suffix or ".bin"
    dest = get_settings().media_path / "generated" / f"{aid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    a = Asset(
        id=aid, kind=kind, filename=filename, content_type=content_type,
        size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), file_path=str(dest), meta=meta,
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


def execute_sofa_replicate_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    task = db.get(Task, task_id)
    if not task:
        raise RuntimeError(f"Task not found: {task_id}")
    if task.cancel_requested:
        task.status = "cancelled"
        db.commit()
        return {"cancelled": True}

    step = get_latest_step(db, task_id, step_key)
    if not step:
        raise RuntimeError(f"Step {step_key} not found on task {task_id}")
    if step.status == "succeeded":
        return step.output_contract

    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task_id)
    params = snap.get("params") or {"resolution": "720p", "duration": 15, "ratio": "9:16", "language": "英文"}
    duration = int(params.get("duration") or 15)
    ratio = str(params.get("ratio") or "9:16")
    resolution = str(params.get("resolution") or "720p")
    region_code = str(snap.get("target_region") or "US").upper()
    market_info = SOFA_MARKET_PLAYBOOK.get(region_code, SOFA_MARKET_PLAYBOOK["US"])
    language = str(params.get("language") or market_info.get("default_language") or "英文")
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    sofa_type_label = "定制款" if sofa_type == "made_to_order" else "成品款"

    sofa_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    sofa_assets = [a for a in sofa_assets if a and Path(a.file_path).is_file()]
    if not sofa_assets:
        raise RuntimeError("沙发视频复刻至少需要上传 1 张目标沙发图片")

    # ------------------------------------------------------------------
    # rep_step0_deconstruct: Reference Video Keyframe Extraction + Multimodal Viral Attribution
    # ------------------------------------------------------------------
    if step_key == "rep_step0_deconstruct":
        ref_video_id = snap.get("reference_video_asset_id")
        ref_video_url = snap.get("reference_video_url") or ""
        ref_notes = snap.get("reference_video_notes") or ""
        blueprint_id = str(snap.get("blueprint_id") or "").strip()
        blueprint = SOFA_VIRAL_BLUEPRINTS.get(blueprint_id) if blueprint_id else None
        if not ref_video_id and not ref_video_url and not ref_notes and not blueprint:
            # Auto-pick best matching viral blueprint by sofa_type
            blueprint = SOFA_VIRAL_BLUEPRINTS["bp_custom_fit" if sofa_type == "made_to_order" else "bp_spill_wipe"]

        frames_meta: list[dict[str, Any]] = []
        frame_images: list[tuple[str, Path]] = []
        ref_video_meta: dict[str, Any] = {}

        if ref_video_id:
            va = db.get(Asset, ref_video_id)
            if va and Path(va.file_path).is_file():
                ref_path = Path(va.file_path)
                ref_video_meta = probe_video_meta(ref_path)
                fdir = get_settings().media_path / "keyframes" / task.id
                frames_meta = extract_video_keyframes(ref_path, fdir, max_frames=10)
                frame_images = [(f"参考视频帧{f['index']}@{f['timestamp_sec']}s", Path(f["path"])) for f in frames_meta]

        inp = {
            "reference_video_asset_id": ref_video_id,
            "reference_video_url": ref_video_url,
            "reference_video_meta": ref_video_meta,
            "reference_video_notes": ref_notes,
            "selected_blueprint": blueprint,
            "extracted_keyframes": frames_meta,
            "target_duration_sec": duration,
            "target_region": region_code,
            "sofa_type": sofa_type,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        binding = resolve_step_binding(db, "sofa_replicate", "rep_step0_deconstruct")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=REP_STEP0_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=frame_images or None,
            response_json=True,
            temperature=0.3,
        )
        out = {
            **res["json"],
            "blueprint_used": blueprint["id"] if blueprint else "",
            "extracted_keyframes": frames_meta,
            "reference_video_meta": ref_video_meta,
        }
        shots = out.get("shots") or []
        warnings: list[str] = []
        if not shots:
            warnings.append("未拆解出分镜列表，请检查参考素材")
        elif any(not s.get("why_this_second_retains") or not s.get("why_this_shot_converts") for s in shots):
            warnings.append("部分镜头缺少留人/促单归因字段")

        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = res["cost_yuan"]
        step.latency_ms = res["latency_ms"]
        step.prompt_tokens = res["prompt_tokens"]
        step.completion_tokens = res["completion_tokens"]
        step.validation_report = {"ok": bool(shots), "shots_count": len(shots), "warnings": warnings}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step1_sofa_market: Ready-to-Ship vs Made-to-Order Sofa Profile & Regional Culture Fit
    # ------------------------------------------------------------------
    if step_key == "rep_step1_sofa_market":
        inp = {
            "sofa_name": snap.get("product_name") or "",
            "sofa_type": sofa_type,
            "sofa_detail": snap.get("product_detail") or "",
            "sofa_dimensions": snap.get("sofa_dimensions") or "",
            "fabric_swatches": snap.get("fabric_swatches") or "",
            "custom_options": snap.get("custom_options") or "",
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

        binding = resolve_step_binding(db, "sofa_replicate", "rep_step1_sofa_market")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=REP_STEP1_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=[(f"目标沙发图{i + 1}", Path(a.file_path)) for i, a in enumerate(sofa_assets[:4])],
            response_json=True,
            temperature=0.3,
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
            "warnings": [] if lock_rules else ["未生成沙发刚性锁形约束规则"],
        }
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step2_script: Shot-by-Shot Replicated Script & Localized Conversion Copy
    # ------------------------------------------------------------------
    if step_key == "rep_step2_script":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r1 = upstream.get("rep_step1_sofa_market") or {}
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()
        inp = {
            "viral_deconstruction": r0,
            "sofa_market_profile": r1,
            "target_duration_sec": duration,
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

        binding = resolve_step_binding(db, "sofa_replicate", "rep_step2_script")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=REP_STEP2_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            response_json=True,
            temperature=0.45,
        )
        out = res["json"]
        shots = out.get("shots") or []
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res["tool_code"]
        step.actual_model = res["model"]
        step.cost_yuan = res["cost_yuan"]
        step.latency_ms = res["latency_ms"]
        step.prompt_tokens = res["prompt_tokens"]
        step.completion_tokens = res["completion_tokens"]
        step.validation_report = {
            "ok": bool(shots and out.get("full_voiceover")),
            "shots_count": len(shots),
            "warnings": [] if shots else ["复刻分镜脚本为空"],
        }
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step3_keyframe_fusion: Sofa Cutout + Localized Living Room Keyframe Fusion (Anti-Deformation Lock)
    # ------------------------------------------------------------------
    if step_key == "rep_step3_keyframe_fusion":
        r1 = upstream.get("rep_step1_sofa_market") or {}
        r2 = upstream.get("rep_step2_script") or {}
        shots = (r2.get("shots") or [])[:4]
        lock_rules = r1.get("visual_lock_rules") or []
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()
        inp = {
            "shots_count": len(shots),
            "visual_lock_rules": lock_rules,
            "ratio": ratio,
            "target_region": region_code,
            "diagnosis_fix_prompt": fix_prompt,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        binding = resolve_step_binding(db, "sofa_replicate", "rep_step3_keyframe_fusion")
        cut_bytes, cw, ch, cut_engine = remove_background(Path(sofa_assets[0].file_path).read_bytes(), prefer_rembg=True)
        cut_asset = _save_asset(
            db, kind="image", filename="sofa_cutout.png", content_type="image/png",
            data=cut_bytes, meta={"task_id": task_id, "engine": cut_engine, "w": cw, "h": ch},
        )
        ref_paths = [Path(a.file_path) for a in sofa_assets[:3]]
        fused_frames: list[dict[str, Any]] = []
        artifact_ids = [cut_asset.id]
        total_cost = Decimal("0")
        lock_suffix = (
            f" STRICT SOFA STRUCTURE LOCK: {'; '.join(str(r) for r in lock_rules[:3])}."
            if lock_rules
            else ""
        )
        fix_suffix = f" REVISION FIX: {fix_prompt}" if fix_prompt else ""

        for idx, sh in enumerate(shots, 1):
            base_fp = str(
                sh.get("scene_fusion_prompt_en")
                or f"Photorealistic {market_info['living_room_aesthetic']} featuring exact target sofa, shot {idx}"
            )
            fp = f"{base_fp}{lock_suffix}{fix_suffix}".strip()
            img_res = generate_fused_scene_image(
                binding.primary,
                binding.fallbacks,
                ref_paths=ref_paths,
                prompt=fp,
                aspect_ratio=ratio,
            )
            fa = _save_asset(
                db, kind="image", filename=f"sofa_shot_{idx}.png", content_type=img_res["mime_type"],
                data=img_res["image_bytes"], meta={"task_id": task_id, "shot_no": idx, "model": img_res["model"]},
            )
            artifact_ids.append(fa.id)
            total_cost += Decimal(str(img_res["cost_yuan"]))
            fused_frames.append({
                "shot_no": idx,
                "shot_routing_class": sh.get("shot_routing_class") or "space_dolly",
                "asset_id": fa.id,
                "url": f"/api/v1/assets/{fa.id}/content",
                "model": img_res["model"],
                "prompt": fp,
            })

        out = {
            "cutout_asset_id": cut_asset.id,
            "cutout_url": f"/api/v1/assets/{cut_asset.id}/content",
            "cutout_engine": cut_engine,
            "fused_keyframes": fused_frames,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = binding.primary.model_name
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = artifact_ids
        step.validation_report = {"ok": bool(fused_frames), "keyframes_count": len(fused_frames), "warnings": []}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step4_shot_video_tts: Yingyue Video Generation + Native Voiceover TTS
    # ------------------------------------------------------------------
    if step_key == "rep_step4_shot_video_tts":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r1 = upstream.get("rep_step1_sofa_market") or {}
        r2 = upstream.get("rep_step2_script") or {}
        r3 = upstream.get("rep_step3_keyframe_fusion") or {}
        keyframes = r3.get("fused_keyframes") or []
        kf_paths: list[tuple[Path, str | None]] = []
        for kf in keyframes:
            a = db.get(Asset, kf["asset_id"])
            if a and Path(a.file_path).is_file():
                kf_paths.append((Path(a.file_path), a.tos_key))
        if not kf_paths:
            kf_paths = [(Path(a.file_path), a.tos_key) for a in sofa_assets[:2]]

        shot_lines = [
            f"镜头{sh.get('shot_no', i + 1)}（{sh.get('start_sec', 0)}-{sh.get('end_sec', 4)}s · {sh.get('shot_routing_class', 'space_dolly')}）：{sh.get('video_motion_prompt', '')}"
            for i, sh in enumerate(r2.get("shots") or [])
        ]
        ref_lines = [f"- @图片{i + 1} ：锁定沙发外观与{market_info['name']}客厅比例的分镜关键帧" for i in range(len(kf_paths))]
        fix_prompt = (snap.get("diagnosis_fix_prompt") or task.revision_feedback or "").strip()
        fix_section = f"\n\n### 定向改版修正指令\n{fix_prompt}" if fix_prompt else ""
        viral_dna = r0.get("viral_dna") or {}

        prompt = (
            f"### 沙发爆款复刻商业广告（{duration}s · {ratio} · {market_info['name']} · {sofa_type_label}）\n"
            f"核心留人公式：{viral_dna.get('core_hook_formula', '')}\n"
            f"沙发刚性结构锁定：{r1.get('product_identity', '')}\n"
            f"比例与材质锚点：{r1.get('dimension_and_scale_anchor', '')} | {r1.get('material_and_tactile', '')}\n"
            f"视觉约束（严禁形变）：{'；'.join(str(x) for x in (r1.get('visual_lock_rules') or []))}\n\n"
            f"### 逐镜运镜与物理调度\n" + "\n".join(shot_lines) + "\n\n"
            f"### 参考关键帧\n" + "\n".join(ref_lines) + fix_section
        )

        inp = {
            "keyframes": len(kf_paths),
            "duration": duration,
            "ratio": ratio,
            "resolution": resolution,
            "prompt": prompt,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        binding = resolve_step_binding(
            db, "sofa_replicate", "rep_step4_shot_video_tts", override_primary_code=snap.get("video_model_id")
        )
        settings = get_settings()
        raw_mp4 = settings.media_path / "generated" / f"{task.id}_rep_raw.mp4"
        yy = YingyueVideoClient(binding.primary)
        yy_res = yy.generate_video(
            db,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution=resolution,
            image_paths=kf_paths,
            audio_paths=(),
            requested_model_id=snap.get("video_model_id") or binding.primary.model_name,
            use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
            timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
            poll_seconds=settings.VIDEO_POLL_SECONDS,
            output_path=raw_mp4,
            on_submitted=lambda tid, mod: (
                setattr(step, "external_task_id", tid),
                setattr(step, "actual_model", mod),
                db.commit(),
            ),
        )
        total_cost = Decimal(str(yy_res["cost_yuan"]))

        vo_asset_id = None
        tts_voice = ""
        full_vo = str(r2.get("full_voiceover") or "").strip()
        tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
        if tts_tool and tts_tool.api_key and full_vo:
            try:
                lang_code = _resolve_tts_lang(language, region_code)
                tts_res = synthesize_tts(tts_tool, text=full_vo, language=lang_code)
                va = _save_asset(
                    db, kind="audio", filename="sofa_vo.mp3", content_type=tts_res["mime_type"],
                    data=tts_res["audio_bytes"], meta={"task_id": task_id, "voice": tts_res["voice"], "lang": lang_code},
                )
                vo_asset_id = va.id
                tts_voice = tts_res["voice"]
                total_cost += Decimal(str(tts_res["cost_yuan"]))
            except Exception as exc:
                logger.warning("Sofa TTS optional fallback: %s", exc)

        out = {
            "raw_video_path": str(raw_mp4),
            "model": yy_res["model"],
            "resolution": yy_res["resolution"],
            "yy_task_id": yy_res["yy_task_id"],
            "voiceover_asset_id": vo_asset_id,
            "tts_voice": tts_voice,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = yy_res["model"]
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.external_task_id = yy_res["yy_task_id"]
        step.validation_report = {"ok": True, "warnings": []}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # rep_step5_edit_pack: Beat-Synced FFmpeg/Remotion Packaging & Archival
    # ------------------------------------------------------------------
    if step_key == "rep_step5_edit_pack":
        r0 = upstream.get("rep_step0_deconstruct") or {}
        r2 = upstream.get("rep_step2_script") or {}
        r3 = upstream.get("rep_step3_keyframe_fusion") or {}
        r4 = upstream.get("rep_step4_shot_video_tts") or {}
        raw_path = Path(r4.get("raw_video_path") or "")
        if not raw_path.is_file():
            raise RuntimeError("成片包装缺少上游生成视频")

        inp = {
            "raw_video_path": str(raw_path),
            "voiceover_asset_id": r4.get("voiceover_asset_id"),
            "ratio": ratio,
            "cta_card": r2.get("cta_card") or {},
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        vid_id = new_id("vid")
        final_mp4 = get_settings().media_path / "videos" / f"{vid_id}.mp4"
        vo_path = None
        if r4.get("voiceover_asset_id"):
            va = db.get(Asset, r4["voiceover_asset_id"])
            if va and Path(va.file_path).is_file():
                vo_path = Path(va.file_path)

        ffmpeg_compose_video(
            clip_paths=[raw_path],
            audio_path=vo_path,
            output_path=final_mp4,
            aspect_ratio=ratio,
            resolution=str(r4.get("resolution") or resolution),
            target_duration_sec=duration,
        )
        meta = probe_video_meta(final_mp4)
        sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
        kfs = r3.get("fused_keyframes") or []
        poster_id = kfs[0]["asset_id"] if kfs else sofa_assets[0].id

        vid = VideoRecord(
            id=vid_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=f"{duration}s · {r4.get('resolution', resolution)} · {ratio} · {region_code} · {sofa_type_label}",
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

        out = {
            "video_id": vid_id,
            "video_url": f"/api/v1/videos/{vid_id}/content",
            "sha256": sha,
            "size_bytes": meta["size_bytes"],
            "duration_ms": meta["duration_ms"],
            "viral_dna": r0.get("viral_dna") or {},
            "cta_card": r2.get("cta_card") or {},
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = "local-ffmpeg"
        step.actual_model = "ffmpeg"
        step.cost_yuan = Decimal("0")
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = [vid_id]
        step.validation_report = {"ok": True, "warnings": []}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    raise ValueError(f"Unknown sofa_replicate step_key: {step_key}")
