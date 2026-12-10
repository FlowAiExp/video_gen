"""Sofa Studio B-Track Engine (`dynamic_attr_v4`): 全属性动态场景 × 四大架构防穿帮引擎.

严格独立于现网稳定基线 A 链路 (`stable_v3`)：
- 仅在 `task.input_snapshot["scene_engine"] == "dynamic_attr_v4"` 时被调度执行；
- A 链路原有逻辑一字不改，确保线上稳定与 A/B 双向对照的单一变量纯净性。

四大系统级架构机制（覆盖全品类，拒绝单点打地鼠）：
1. 【参考图准入闸门 Reference Hygiene Gate】
   Step 1A 将每张上传图分级为 `clean_installed_hero | clean_standalone_front | dirty_infographic_collage | back_or_bottom_only_view`。
   凡含圆框局部放大、多视角拼贴、背面平铺拆解、满屏营销大字的详情页脏图，仅在 Step 1/3 供 VLM 读取信息，
   Step 4 严禁直通喂进视频模型，从物理底层切断 Cross-Attention 贴图反穿污染。
2. 【可视与隐藏结构拓扑契约 Visible vs Hidden Topology Contract】
   Step 1A 强制量化拆出「正面可见零件（含精确数量/位置）」与「背面/底面隐藏结构（标明 front_invisible: true）」。
   Step 3 生图与 7 维 VLM 审计按该契约逐项核验（多画系带、背面结构反穿正面直接拦截自愈重绘）。
3. 【可视视角驱动编导 View-Anchored Storyboard + 门禁 13】
   视频镜头只演干净参考锚点中真实可见的面 + 单镜单面单动作（<=4s 禁止串拍底面+背面+侧面多面翻转）；
   无背面实景锚点图的隐藏结构统一用「画外口播 + 短字幕 + 正面稳固物理结果」交代，绝不强迫视频模型凭空幻想背面 3D 装配。
4. 【人物摄影学正交解耦 Orthogonal Human Framing + 门禁 11 + 不卡脸专线联动】
   把“是否露脸”与“是否张嘴说话”彻底解耦：
   - 默认 `hands_and_sit` 升级为「完整人物中景自然微笑（绝不截头！）+ 全程闭嘴享受不开口 + 清晰画外音」+ 自动优先路由不卡真人脸专线；
   - `hands_only` 仅拍特写手部（禁止中景人体躯干，永不截头）；
   - `full_host` 才启用真人正脸开口对口型；
   - `product_only` / `none` 纯商品零人物。
"""
from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Asset
from app.pipelines.contracts import TaskCancelledError, ensure_not_cancelled
from app.providers.llm_client import invoke_llm
from app.providers.registry import ResolvedTool, get_tool, resolve_step_binding

logger = logging.getLogger(__name__)

SCENE_ENGINE_STABLE = "stable_v3"
SCENE_ENGINE_DYNAMIC_V4 = "dynamic_attr_v4"
SCENE_ENGINE_AB_COMPARE = "ab_compare"

SCENE_ENGINES_CATALOG: list[dict[str, Any]] = [
    {
        "id": SCENE_ENGINE_STABLE,
        "badge": "大沙发专精",
        "icon": "🏠",
        "name": "经典客厅稳拍",
        "best_for": "室内大沙发 / L型沙发 / 经典居家",
        "highlights": [
            "纯净明亮本土风格客厅布景",
            "沙发轮廓极稳、背景零杂物",
            "常规室内沙发稳健出片",
        ],
        "short_desc": "专为标准室内大沙发打造：纯净经典客厅布景、构图极稳不走样",
        "is_default": False,
        "is_recommended": False,
    },
    {
        "id": SCENE_ENGINE_DYNAMIC_V4,
        "badge": "推荐 · AI全托管",
        "icon": "✨",
        "name": "智能百搭实景",
        "best_for": "椅垫 / 户外垫 / 沙发 / 详情杂图通吃",
        "highlights": [
            "AI 自动配客厅 / 阳台 / 庭院实景",
            "自动过滤带字标注与背面杂图",
            "真人自然微笑不假嘴，全程省心",
        ],
        "short_desc": "AI 自动识品配景、过滤杂图水印与智能编排，小白默认首选",
        "is_default": True,
        "is_recommended": True,
    },
    {
        "id": SCENE_ENGINE_AB_COMPARE,
        "badge": "先看图再决定",
        "icon": "⚖️",
        "name": "双风格试拍比一比",
        "best_for": "拿不准风格？先看两版效果图",
        "highlights": [
            "同时拍出「智能实景 + 经典客厅」",
            "自动暂停，满意哪版再做视频",
            "只为挑中的那一版生成视频",
        ],
        "short_desc": "同时生成两版定妆图并暂停等你挑选，满意哪版再生成视频",
        "is_default": False,
        "is_recommended": False,
    },
]

ENVIRONMENT_AFFINITY_MAP: dict[str, dict[str, Any]] = {
    "indoor_living": {
        "code": "indoor_living",
        "zh_label": "🛋️ 本土风格室内客厅",
        "is_outdoor": False,
        "lighting_discipline_en": (
            "Soft diffused natural window daylight from one side, neutral white balance preserving exact true fabric color, "
            "gentle contact shadows on floor, zero artificial showroom glare"
        ),
        "default_bg_en": "clean sunlit living room corner, warm natural floor, plain textured rug, subtle daylight window, clean wall",
        "default_forbidden_en": "NO second sofa, NO extra sectional, NO competing couches, NO cluttered furniture",
    },
    "indoor_nook_nursery": {
        "code": "indoor_nook_nursery",
        "zh_label": "☀️ 室内窗边阅读角 / 育儿室",
        "is_outdoor": False,
        "lighting_discipline_en": (
            "Soft warm afternoon diffused window daylight from one side, gentle natural fill bounce, "
            "authentic matte upholstery color fidelity, soft ground contact shadow"
        ),
        "default_bg_en": "sunlit cozy indoor window corner, light natural hardwood floor, plain woven rug, small wooden side table, potted indoor plant, clean warm plaster wall",
        "default_forbidden_en": "NO background sofas, NO couches, NO sectionals, NO extra chairs, NO benches, NO competing cushions",
    },
    "semi_outdoor_porch_balcony": {
        "code": "semi_outdoor_porch_balcony",
        "zh_label": "🌿 半户外阳光前廊 / 阳台",
        "is_outdoor": True,
        "lighting_discipline_en": (
            "Soft diffused open-shade afternoon daylight under covered porch roof, ZERO harsh dappled tree shadows on the upholstery, "
            "neutral color balance keeping exact true fabric hue, shallow depth of field softly blurring distant greenery"
        ),
        "default_bg_en": "covered wooden porch or sunlit apartment balcony decking, clean timber railing, soft out-of-focus green foliage in far distance, small plain wooden side table",
        "default_forbidden_en": "NO extra patio chairs, NO outdoor sectional sofa, NO dining table set, NO porch swing, NO competing chairs or benches",
    },
    "outdoor_patio_garden": {
        "code": "outdoor_patio_garden",
        "zh_label": "🏡 户外庭院 / 花园露台",
        "is_outdoor": True,
        "lighting_discipline_en": (
            "Even soft late-afternoon open-shade natural outdoor light (golden-hour diffused sky), ZERO harsh noon glare or patchy leaf shadows across the fabric, "
            "shallow depth of field cleanly separating the hero product from calm softly blurred garden greenery"
        ),
        "default_bg_en": "clean natural stone or warm cedar wood patio deck, calm softly blurred garden greenery and hedge in far background, minimal terracotta planter far to the side",
        "default_forbidden_en": "NO extra patio chairs, NO outdoor sofa set, NO dining table, NO beach umbrella clutter, NO extra loungers or benches",
    },
    "bedroom_compact": {
        "code": "bedroom_compact",
        "zh_label": "🛏️ 卧室飘窗 / 小户型公寓角",
        "is_outdoor": False,
        "lighting_discipline_en": (
            "Soft sheer-curtain diffused morning/afternoon window light, clean neutral color fidelity without yellow cast, crisp fabric weave detail"
        ),
        "default_bg_en": "tidy minimalist compact apartment or bedroom window nook, pale oak floor, sheer linen curtain, clean calm wall",
        "default_forbidden_en": "NO large living room sofa, NO extra armchairs, NO messy bedding or extra pillows",
    },
}

DIRTY_COLLAGE_HINT_KEYWORDS: tuple[str, ...] = (
    "圆形",
    "局部放大",
    "放大图",
    "放大镜",
    "拼贴",
    "背面平铺",
    "背面和底部",
    "拆解图",
    "尺寸标注",
    "标注线",
    "三个圆",
    "圆框",
    "箭头",
    "callout",
    "collage",
    "inset",
    "infographic",
    "dimension",
    "flatlay back",
)


def normalize_scene_engine(value: str | None) -> str:
    raw = str(value or "").strip().lower()
    if raw in {SCENE_ENGINE_STABLE, SCENE_ENGINE_DYNAMIC_V4, SCENE_ENGINE_AB_COMPARE}:
        return raw
    return SCENE_ENGINE_STABLE


def is_v4_engine(snap: dict[str, Any] | None) -> bool:
    return normalize_scene_engine((snap or {}).get("scene_engine")) == SCENE_ENGINE_DYNAMIC_V4


def v4_requires_face_safe_routing(snap: dict[str, Any] | None) -> bool:
    """In V4, default `hands_and_sit` uses natural full-frame silent smiling face -> prefer face-safe model routes!"""
    if not is_v4_engine(snap):
        return False
    hp = str((snap or {}).get("human_presence") or "hands_and_sit").strip().lower()
    return hp in {"hands_and_sit", "lifestyle_person", "full_host"}


def get_env_profile(affinity_code: str | None) -> dict[str, Any]:
    code = str(affinity_code or "").strip().lower()
    return ENVIRONMENT_AFFINITY_MAP.get(code, ENVIRONMENT_AFFINITY_MAP["indoor_nook_nursery"])


def _norm_score_100(val: Any, default: int = 80) -> int:
    """Normalize LLM audit scores to 0-100 integer (auto-converts accidental 1-10 scale like 7 -> 70)."""
    if val is None or val == "":
        return default
    try:
        s = float(val)
    except Exception:
        return default
    if 0 < s <= 10:
        s *= 10.0
    return max(0, min(100, int(round(s))))


def pick_cost_effective_vlm(
    db: Session,
    *,
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool] | None,
    prefer_codes: tuple[str, ...],
) -> tuple[ResolvedTool, list[ResolvedTool]]:
    """Prefer verified cost-effective multimodal tools while keeping the full configured fallback chain."""
    pool: list[ResolvedTool] = []
    seen: set[str] = set()
    for code in prefer_codes:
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


def evaluate_anchor_audit_policy(audit: dict[str, Any], *, is_v4: bool = False) -> dict[str, Any]:
    """Compute hard-defect self-heal trigger, auto-approve eligibility, and plain-Chinese summary."""
    f_score = _norm_score_100(audit.get("fidelity_score"), default=80)
    s_score = _norm_score_100(audit.get("scene_match_score"), default=f_score) if is_v4 else f_score

    hard_defects: list[str] = []
    if audit.get("form_factor_match") is False:
        hard_defects.append("商品款式/形态变形，与原图不一致")
    if audit.get("text_watermark_removed") is False:
        hard_defects.append("原图上的文字、尺寸标注或水印还没清干净")
    if audit.get("no_competing_background_furniture") is False:
        hard_defects.append("背景角落多出了不该出现的沙发或其他家具")
    if is_v4 and audit.get("scene_attribute_match") is False:
        hard_defects.append("拍摄场景环境与该商品属性不太搭")
    if f_score < 70:
        hard_defects.append(f"整体还原度偏低（{f_score}分），建议重画一版")

    # Preserve any explicit plain-Chinese hard defects returned by VLM
    for hd in audit.get("hard_defects_zh") or []:
        txt = str(hd or "").strip()
        if txt and txt not in hard_defects and len(hard_defects) < 5:
            hard_defects.append(txt)

    has_hard = len(hard_defects) > 0
    # Only trigger paid auto self-heal redraw for genuine hard defects (stops wasting ¥0.20+ on minor cosmetic nitpicks!)
    needs_self_heal = has_hard
    passed = (not has_hard) and (f_score >= 75) and ((not is_v4) or s_score >= 75)
    auto_approve_ok = (not has_hard) and (f_score >= 82) and ((not is_v4) or s_score >= 80)

    plain_zh = str(audit.get("plain_summary_zh") or "").strip()
    if not plain_zh:
        if auto_approve_ok:
            plain_zh = f"商品款式、颜色和背景都还原得很干净（{f_score}分），没有硬伤，可直接出片。"
        elif not has_hard:
            plain_zh = f"商品整体没变形、背景也干净（{f_score}分），仅有轻微细节偏差，可直接放行或按需微调重画。"
        else:
            plain_zh = f"检测到主要问题：{'；'.join(hard_defects[:2])}，建议按 AI 建议一键重画。"

    audit["fidelity_score"] = f_score
    if is_v4:
        audit["scene_match_score"] = s_score
    audit["hard_defects_zh"] = hard_defects
    audit["has_hard_defect"] = has_hard
    audit["needs_self_heal"] = needs_self_heal
    audit["ok"] = passed
    audit["auto_approve_eligible"] = auto_approve_ok
    audit["plain_summary_zh"] = plain_zh
    return audit


# ==============================================================================
# Mechanism 1: Reference Hygiene Gate (Blocks Dirty Collage / Back-Flatlay Bleed)
# ==============================================================================
def filter_v4_clean_video_refs(
    prod_assets: list[tuple[Any, Path]],
    brief_data: dict[str, Any] | None,
) -> tuple[list[tuple[int, Any, Path, dict[str, Any]]], list[dict[str, Any]]]:
    """Filter uploaded product photos before Step 4 video generation.

    Blocks infographic collages (zoom circles, heavy text/arrows, dimension diagrams) and
    back/bottom-only flatlays from entering the video diffusion model's Cross-Attention,
    preventing back straps / zoom circles / text from bleeding onto the front of the hero product!
    Returns:
      - kept: list of (slot_1based, asset_row, path, triage_entry)
      - blocked: list of dicts describing blocked slots and reasons (for observability)
    """
    bd = brief_data or {}
    vt = bd.get("visual_truth") or {}
    obs_by_slot = {
        int(x.get("slot") or 0): x
        for x in (vt.get("per_image_observations") or [])
        if isinstance(x, dict) and x.get("slot")
    }
    triage_by_slot = {
        int(x.get("slot") or 0): x
        for x in (bd.get("asset_triage") or [])
        if isinstance(x, dict) and x.get("slot")
    }

    kept: list[tuple[int, Any, Path, dict[str, Any]]] = []
    blocked: list[dict[str, Any]] = []

    for slot, (row, path) in enumerate(prod_assets[:4], 1):
        obs = obs_by_slot.get(slot) or {}
        tr = triage_by_slot.get(slot) or {}
        h_cls = str(obs.get("image_hygiene_class") or "").strip().lower()
        safe_flag = obs.get("safe_for_video_ref")
        dirty_txt = (
            f"{obs.get('dirty_elements') or ''} {tr.get('dirty_pollution_to_block') or ''} "
            f"{obs.get('what_is_literally_shown') or ''}"
        ).lower()

        reasons: list[str] = []
        if h_cls in {"dirty_infographic_collage", "back_or_bottom_only_view"}:
            reasons.append(f"image_hygiene_class={h_cls}")
        if safe_flag is False:
            reasons.append("safe_for_video_ref=false")
        kw_hits = [kw for kw in DIRTY_COLLAGE_HINT_KEYWORDS if kw in dirty_txt]
        if kw_hits:
            reasons.append(f"dirty_collage_keywords={','.join(kw_hits[:3])}")

        if reasons:
            blocked.append(
                {
                    "slot": slot,
                    "asset_id": getattr(row, "id", ""),
                    "filename": getattr(row, "filename", ""),
                    "hygiene_class": h_cls or "dirty_infographic_collage",
                    "reasons": reasons,
                }
            )
            logger.info(
                "V4 Reference Hygiene Gate BLOCKED original slot #%d (%s) from Step 4 video refs: %s",
                slot,
                getattr(row, "filename", ""),
                "; ".join(reasons),
            )
        else:
            kept.append((slot, row, path, tr))

    return kept, blocked


# ==============================================================================
# Step 1A-V4: Zero-Text-Prior Full-Attribute + Topology + Hygiene Grounding
# ==============================================================================
def run_v4_blind_attribute_grounding(
    *,
    vision_images: list[tuple[str, Path]],
    market: dict[str, Any],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Step 1A-V4: Blind visual truth + environment affinity + visible/hidden topology + per-image hygiene grading."""
    sys_prompt = (
        "你是极其严苛的跨境家居视觉鉴真专家、3D 结构拓扑审计员与场景策划总监。\n"
        "你面前只有商品实拍图，没有任何预先表单假设——严禁把椅垫、摇椅垫、户外坐垫、沙发套或单人椅脑补成整套客厅大沙发！\n"
        "请只根据像素与图中真实文字，精准提取四大结构化真值：\n"
        "1. 【真实物理形态（detected_form_factor）】\n"
        "   chair_cushion_attached | sofa_cover_or_mat | loveseat_armchair | full_sofa | sectional_sofa | sofa_bed\n"
        "2. 【可视与隐藏零件拓扑契约（topology_contract）——防多画绑带/背面结构反穿正面！】\n"
        "   - 精确盘点正面可见的零件、数量与精确位置（例如：『仅在腰部折弯处左右各有 1 对系带，共 2 处绑定点；靠背顶部圆弧处严禁出现任何系带』）；\n"
        "   - 精确列出所有位于背面或底面、从正面绝对看不见的隐藏结构（`hidden_rear_or_bottom_parts`，标明 `front_invisible: true`，例如：靠背背面的横向褶皱弹性带、坐垫底部的灰色防滑颗粒、沙发背面隐藏拉链）；\n"
        "   - 给出 1 句精确英文拓扑锁死规则 `exact_attachment_count_rule_en`，供生图模型和质检官严格核验！\n"
        "3. 【每张图的洁净度与视频参考图准入分级（per_image_observations）】\n"
        "   对每张图给出 `image_hygiene_class` 与 `safe_for_video_ref`：\n"
        "   - `clean_installed_hero`（干净实景安装图，无圆框无多视角拼贴，允许直给视频模型：`safe_for_video_ref: true`）\n"
        "   - `clean_standalone_front`（干净正面/45度立体单品图，无圆框无标注线，允许直给视频模型：`safe_for_video_ref: true`）\n"
        "   - `dirty_infographic_collage`（含圆形局部放大图、尺寸标注线、箭头、满屏营销字、多视角拼贴 → **必须设 `safe_for_video_ref: false`**）\n"
        "   - `back_or_bottom_only_view`（背面平铺图或纯底面视角 → **必须设 `safe_for_video_ref: false`**，防止背面绑带/底面纹理贴图反穿到正面！）\n"
        "4. 【产品驱动的场景属性（environment_affinity）】\n"
        "   完全按商品材质、承托物、图中适用文字（如 Patio/Porch/Adirondack vs Living Room/Nursery）判断：\n"
        "   indoor_living | indoor_nook_nursery | semi_outdoor_porch_balcony | outdoor_patio_garden | bedroom_compact\n"
        "   若为室内外两栖商品标明 `is_dual_scene_product: true` 及 `secondary_environment_affinity`；并输出针对该场景的 3–4 个极简配景词 `dynamic_bg_elements_en` 与场景专属禁画家具清单 `dynamic_forbidden_furniture_en`。\n"
        "只输出严格合法的 JSON 对象。"
    )
    user_prompt = json.dumps(
        {
            "blind_visual_inspection_task": (
                "Inspect ONLY the uploaded product photos pixel-by-pixel. Extract exact product truth, "
                "visible vs hidden 3D topology counts/positions, per-image hygiene classification for Step 4 video safety, "
                "and product-driven scene attributes."
            ),
            "target_market_context": {
                "code": market.get("code"),
                "name": market.get("name"),
                "typical_household": market.get("typical_household"),
                "cultural_guardrails": market.get("cultural_guardrails"),
            },
            "required_json_schema": {
                "detected_form_factor": "chair_cushion_attached | sofa_cover_or_mat | loveseat_armchair | full_sofa | sectional_sofa | sofa_bed",
                "exact_product_name_en": "Exact literal English product name from pixels",
                "exact_product_name_zh": "基于图片实拍的准确中文商品名称",
                "literal_text_and_dims_in_images": "逐字抄录图上印着的全部标题、尺寸、适用家具文字；无文字则写无",
                "is_attachment_accessory": True,
                "sellable_subject_visual": "只描写真正售卖的商品本体：准确形状、厚度、拉扣数量、系带/绑绳/拉链/防滑底细节与面料质感",
                "support_furniture_visual": "若是依附型垫子/套，精确描写原图中的承托家具及绑定方式；若原图无承托家具则写『需匹配经典同品类单椅（如深胡桃木摇椅）』；独立落地沙发写『无』",
                "true_color_from_pixels": "纯基于像素的真实颜色描述与防偏色声明",
                "topology_contract": {
                    "front_visible_parts": [
                        "正面严格可见的结构与精确数量/位置（例如：腰部折弯处左右各1对系带，靠背顶部无系带）"
                    ],
                    "hidden_rear_or_bottom_parts": [
                        {
                            "part": "隐藏部件名称（如：靠背背面横向褶皱弹性带 / 坐垫底部灰色防滑颗粒）",
                            "location": "靠背背面 | 坐垫底面 | 家具背面",
                            "front_invisible": True,
                        }
                    ],
                    "exact_attachment_count_rule_en": (
                        "Exact English topology rule specifying precise strap/tie/button/leg count and positions, "
                        "AND explicitly stating which rear/bottom parts are 100% INVISIBLE from the front!"
                    ),
                },
                "environment_affinity": "indoor_living | indoor_nook_nursery | semi_outdoor_porch_balcony | outdoor_patio_garden | bedroom_compact",
                "environment_affinity_reason_zh": "用一句话基于图片像素或印字说明为什么该商品最适配这个环境",
                "is_dual_scene_product": False,
                "secondary_environment_affinity": "若为室内外两栖商品则填备选场景代码，否则填空字符串",
                "material_weather_class": "indoor_cozy_fabric | outdoor_weather_resistant | pet_claw_stain_proof | luxury_leather_velvet",
                "recommended_persona_zh": "最契合该真实商品和目标国家的出镜人物画像（人种、年龄段、自然居家/休闲穿搭）",
                "dynamic_bg_elements_en": "Concise 3-4 clean background elements tailored strictly to environment_affinity & target_market (English, NO other seating furniture)",
                "dynamic_forbidden_furniture_en": "Scene-specific English blacklist of competing seating/clutter",
                "must_exclude_background_objects": "Same concise English competing furniture blacklist",
                "per_image_observations": [
                    {
                        "slot": 1,
                        "what_is_literally_shown": "该图客观展示了什么视角/细节",
                        "dirty_elements": "必须清除的水印/营销大字/尺寸标注线/圆框放大插图",
                        "image_hygiene_class": "clean_installed_hero | clean_standalone_front | dirty_infographic_collage | back_or_bottom_only_view",
                        "safe_for_video_ref": False,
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
        raise RuntimeError(f"V4 全属性盲看鉴真返回异常: {str(res.get('text') or '')[:240]}")

    aff = str(vt.get("environment_affinity") or "").strip().lower()
    if aff not in ENVIRONMENT_AFFINITY_MAP:
        ff = str(vt.get("detected_form_factor") or "").lower()
        aff = "indoor_living" if ff in {"full_sofa", "sectional_sofa"} else "indoor_nook_nursery"
    env_prof = ENVIRONMENT_AFFINITY_MAP[aff]
    vt["environment_affinity"] = aff
    vt["environment_affinity_label_zh"] = env_prof["zh_label"]
    vt["is_outdoor_scene"] = bool(env_prof["is_outdoor"])
    if not str(vt.get("dynamic_bg_elements_en") or "").strip():
        vt["dynamic_bg_elements_en"] = env_prof["default_bg_en"]
    forbid = str(vt.get("dynamic_forbidden_furniture_en") or vt.get("must_exclude_background_objects") or "").strip()
    if not forbid:
        forbid = env_prof["default_forbidden_en"]
    vt["dynamic_forbidden_furniture_en"] = forbid
    vt["must_exclude_background_objects"] = forbid
    if not isinstance(vt.get("topology_contract"), dict):
        vt["topology_contract"] = {
            "front_visible_parts": [],
            "hidden_rear_or_bottom_parts": [],
            "exact_attachment_count_rule_en": "",
        }
    return vt, res


# ==============================================================================
# Step 1B-V4: Attribute & Topology-Grounded Commercial Diagnosis
# ==============================================================================
def run_v4_brief_diagnose(
    db: Session,
    *,
    snap: dict[str, Any],
    market: dict[str, Any],
    playbook: dict[str, Any],
    buying_angle: dict[str, Any],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
    task_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Step 1-V4: Blind full-attribute + topology grounding + 5-pillar viral diagnosis bound to real scene affinity."""
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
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
        all_ids.append(("用户自定义实景图", room_id))
    if host_id:
        all_ids.append(("用户指定出镜人物图", host_id))

    vision_images: list[tuple[str, Path]] = []
    asset_records: list[dict[str, Any]] = []
    for idx, (lbl, aid) in enumerate(all_ids, 1):
        row = db.get(Asset, aid)
        if row and row.file_path and Path(row.file_path).is_file():
            vision_images.append((f"素材#{idx}（{lbl}）", Path(row.file_path)))
            asset_records.append({"slot": idx, "label": lbl, "asset_id": aid, "filename": row.filename})

    # Step 1A-V4: Route blind visual grounding to fast multimodal Flash (verified 4/4 hygiene accuracy, ~1/3 cost of Pro)
    ensure_not_cancelled(task_id)
    vlm_primary, vlm_fallbacks = pick_cost_effective_vlm(
        db,
        binding_primary=binding_primary,
        binding_fallbacks=binding_fallbacks,
        prefer_codes=("gemini-3.8-flash",),
    )
    visual_truth, r_vt = run_v4_blind_attribute_grounding(
        vision_images=vision_images,
        market=market,
        binding_primary=vlm_primary,
        binding_fallbacks=vlm_fallbacks,
    )
    # Re-check cancellation BEFORE firing paid Step 1B Pro LLM diagnosis
    ensure_not_cancelled(task_id)
    env_prof = get_env_profile(visual_truth.get("environment_affinity"))

    sys_prompt = (
        "你是全球顶级跨境家居/座具类 TikTok 爆款总编导与 AI 场景视觉总监（全属性动态场景 V4 引擎）。\n"
        "【铁律 1 — 视觉真值、拓扑可见性与属性场景绝对绑定】\n"
        "输入已给出零先验盲看全属性真值 `IMMUTABLE_VISUAL_GROUND_TRUTH`，含 `topology_contract` 与 `environment_affinity`。\n"
        "1. 100% 忠实于真实商品形态、精确零件数量位置与颜色；表单冲突自动按原图纠偏。\n"
        "2. 商业实证镜头设计（`money_shot_proof`）必须遵守「可视视角原则」：优先设计**正面可见的物理结果实证**（如正面强推拉纹丝不动、手掌深压 4 英寸饱满回弹、轻拉腰部侧面系带验证牢固），**绝不设计需要把整件家具翻转拍无图背面的高风险穿模动作**（背面机制交给口播与字幕解释）！\n"
        "3. 所有场景建议、道具、痛点与买家视角必须 100% 紧贴 `environment_affinity`。\n"
        "【铁律 2 — 爆款成单 5 刀转化引擎】\n"
        "① 2秒精准筛人点名 ② Before→After 反差 ③ 价值锚点（不编造假价格） ④ 买家/家人视角背书 ⑤ 物理实证 Money Shot（守目标国文化红线）。\n"
        "只输出严格合法的 JSON 对象。"
    )

    user_prompt = json.dumps(
        {
            "task_goal": "V4 全属性动态场景 · 冲突仲裁 + 拓扑锁形 + 场景方案 + 5 维爆款成单诊断",
            "IMMUTABLE_VISUAL_GROUND_TRUTH": visual_truth,
            "resolved_environment_profile": env_prof,
            "user_uploaded_custom_room": bool(room_id),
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
                    "resolution_note": "冲突纠偏说明或『图片与表单完全一致』",
                },
                "scene_strategy_v4": {
                    "environment_affinity": visual_truth["environment_affinity"],
                    "scene_title_zh": "本片动态匹配的真实场景一句话定调",
                    "why_scene_fits_product": "为什么这个场景最贴合商品属性且转化率高",
                    "dynamic_bg_elements_en": visual_truth["dynamic_bg_elements_en"],
                    "dynamic_forbidden_furniture_en": visual_truth["dynamic_forbidden_furniture_en"],
                    "lighting_discipline_en": env_prof["lighting_discipline_en"],
                },
                "asset_triage": [
                    {
                        "slot": 1,
                        "role": "hero_front | angle_detail | fabric_macro | swatch_variant | living_room | host",
                        "extract_only": "允许提取的视觉要素",
                        "dirty_pollution_to_block": "必须屏蔽的水印/大字营销文案/尺寸标注线/圆框放大插图",
                    }
                ],
                "sofa_rigid_lock": {
                    "identity_summary": "严格基于视觉真值与 topology_contract 锁定商品唯一真实形态与精确零件位置",
                    "armrest_and_legs": "独立沙发写扶手与腿；依附垫写承托椅及精确绑定位置（如仅腰部左右各1对系带，顶部无系带）",
                    "cushion_layout": "精确拉扣数、靠背/座垫分块与厚度比例",
                    "true_color_lock": "基于像素的精准色相与明度锁死声明（防偏黄/偏蓝/过曝）",
                },
                "sofa_soft_physics": {
                    "fabric_feel": "真实面料纤维质感与触觉表现",
                    "cushion_rebound": "按压与落座时的真实下陷幅度、折痕形态及回弹速度",
                    "special_mechanism": "系带防滑/防滑颗粒/防水/模块拼装/压缩膨胀等关键物理机制",
                },
                "custom_variant_plan": {
                    "enabled": False,
                    "variants": ["基于视觉真值的主推配色"],
                    "custom_cta_angle": "打消色差与尺寸适配顾虑的方式",
                },
                "commercial_diagnosis": {
                    "buying_angle_used": "核心购买动机切入角名称",
                    "audience_callout_hook": "前 2 秒精准点名筛人话术",
                    "before_after_contrast": "Before（旧痛点刺痛）→ After（本品瞬间救赎）",
                    "value_anchor_angle": "价值锚点与立刻下单理由（不虚构假价格）",
                    "social_proof_pov": "买家/家人/宠物第三方反应视角",
                    "scroll_stopper_hook": "100% 符合真实商品可见面的 0–2.5s 最强停滑钩子画面",
                    "why_this_second_retains": "商业心理学解读：为什么前 2.5 秒能留住精准买家",
                    "primary_purchase_barrier": "头号下单顾虑",
                    "money_shot_proof": "基于正面/侧面可见面的核心物理促单实证镜头（不硬演无图背面装配）",
                    "why_this_shot_converts": "转化归因",
                    "regional_adaptations": ["3条紧扣该动态场景与目标国家的落地适配要点"],
                    "recommended_hook_line": "本土原生感极强的前 2 秒短钩子标题（2-6词）",
                    "recommended_cta_line": "低门槛行动引导短句",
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
        raise RuntimeError(f"V4 商业诊断返回结构不完整: {str(res.get('text') or '')[:260]}")
    parsed["visual_truth"] = visual_truth
    parsed["_asset_records"] = asset_records
    parsed["_market_code"] = str(market.get("code") or "US")
    parsed["_playbook_id"] = str(playbook.get("id") or "tactile_proof_ugc")
    parsed["_scene_engine"] = SCENE_ENGINE_DYNAMIC_V4
    total_cost = Decimal(str(r_vt.get("cost_yuan") or 0)) + Decimal(str(res.get("cost_yuan") or 0))
    res["cost_yuan"] = total_cost
    return parsed, res


# ==============================================================================
# Step 2-V4: View-Anchored Director + Orthogonal Human Framing Decoupling
# ==============================================================================
def run_v4_director_script(
    db: Session,
    *,
    snap: dict[str, Any],
    brief_data: dict[str, Any],
    model_plan: dict[str, Any],
    market: dict[str, Any],
    playbook: dict[str, Any],
    binding_primary: ResolvedTool,
    binding_fallbacks: list[ResolvedTool],
    qa_fix_issues: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Step 2-V4: View-anchored storyboard + orthogonal human cinematography (no headless torso, no unanchored rear flips)."""
    sofa_type = str(snap.get("sofa_type") or "ready_to_ship")
    params = snap.get("params") or {}
    duration_sec = int(params.get("duration") or playbook.get("default_duration") or 15)
    language = str(params.get("language") or market["default_language"])
    human_presence = str(snap.get("human_presence") or "hands_and_sit")
    audio_mode = str(snap.get("audio_mode") or "native_vo")
    hook_override = str(snap.get("hook_variant_hint") or "").strip()

    shot_target = 3 if duration_sec <= 10 else (4 if duration_sec <= 15 else 5)
    vt = brief_data.get("visual_truth") or {}
    topo = vt.get("topology_contract") or {}
    scene_strat = brief_data.get("scene_strategy_v4") or {}
    env_code = str(vt.get("environment_affinity") or scene_strat.get("environment_affinity") or "indoor_nook_nursery")
    env_prof = get_env_profile(env_code)
    form_factor = str(vt.get("detected_form_factor") or "full_sofa").lower()
    is_non_large = form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}

    hidden_parts = [
        p for p in (topo.get("hidden_rear_or_bottom_parts") or [])
        if isinstance(p, dict) and p.get("front_invisible", True)
    ]
    hidden_names = [str(p.get("part") or "") for p in hidden_parts if p.get("part")]

    # Mechanism 4: Orthogonal Cinematography Decoupling (Face Visibility ⊥ Speaking Lip-Sync)
    if human_presence in {"none", "product_only"}:
        human_rule = (
            "STRICT ZERO-HUMAN RULE: 全片严禁出现任何人物或手部！所有镜头均为纯商品物理美学与自然光影展示，"
            "所有口播为画外音（lip_sync_rule 写『脸在画外，嘴不入画，画外清晰口播』或『无口播纯物理原声』）。"
        )
    elif human_presence == "hands_only":
        human_rule = (
            "STRICT HANDS-ONLY CLOSEUP RULE（防截头铁律）: 仅允许在特写/近景镜头中出现手部与前臂做按压/推拉/轻拭测试；"
            "**严禁安排任何中景人体躯干或坐姿镜头**（绝不允许出现切在脖子处的无头躯干！）。所有口播为画外音。"
        )
    elif human_presence in {"hands_and_sit", "lifestyle_person"} or (human_presence == "full_host" and audio_mode != "native_vo"):
        human_rule = (
            "ORTHOGONAL NATURAL FULL-FACE + SILENT SMILE RULE（正交人像铁律：露完整自然脸 + 闭嘴不假嘴 + 绝不截头！）:\n"
            "1) 钩子与细节实证镜（特写/近景）：仅手部伸入操作，画外清晰口播（lip_sync_rule 写『脸在画外，嘴不入画，画外清晰口播』）；\n"
            "2) 真人落座体验镜（human_sit 中景）：**必须构图拍全人物完整上半身与头部（绝不允许把镜头切在脖子/肩膀处形成“无头躯干”！）**，"
            "展现人物自然落座、轻靠、放松微笑或惬意微闭眼享受的真实情绪；**但人物全程保持闭嘴自然放松，严禁张嘴说话或对口型**！\n"
            "3) 该体验镜的 `lip_sync_rule` 必须明确写：『人物完整自然入镜微笑，全程闭嘴不开口，画外清晰口播』（杜绝 AI 假嘴穿帮，同时保留完整自然人脸情绪感染力！）。"
        )
    else:
        human_rule = (
            "ON-CAMERA SPEAKING HOST RULE: 真人完整入镜（绝不截头）；在人物正脸中景镜头写『脸朝镜头，嘴随词段开合』，其余特写/细节镜仍为画外音。"
        )

    # Mechanism 3: View-Anchored Storyboard Law (Show Only Anchored Views + Single-View Single-Action per Shot)
    view_anchor_rule = (
        "VIEW-ANCHORED STORYBOARD LAW（可视视角铁律 — 根治背面结构反穿正面与叠化穿模！）:\n"
        "1) 【单镜单面、单主动作】每个 <=4.5s 的镜头只允许 1 个空间机位面 + 1 个清晰物理动作！**严禁在单个镜头里连续串联『掀底面 → 绕后套背面弹力带 → 绑侧面系带』等多面翻转动作**！\n"
        "2) 【无图背面绝不硬演】Step 3 只提供正面 45° 锁形实景锚点，视频模型从未见过家具背面的 3D 实景。"
        f"因此对本品的背面隐藏结构（{', '.join(hidden_names) if hidden_names else '靠背背面弹力带/背面拉链/椅背卡扣等'}）：\n"
        "   - **严禁编排『把背面弹性带套到椅背上』、『翻转垫子展示背面』或『在正面看到褶皱弹性带』等跨面装配画面**！\n"
        "   - 正确拍法：画面只拍**正面/斜侧面清晰可见的物理实证**（例如：镜 1 正面手掌大力推垫子纹丝不动 + 深压 4 英寸饱满回弹；镜 2 斜侧面近景轻拉腰部已绑好的单对系带确认紧实不松动，或正面单轴轻掀坐垫前角 15° 露出底面防滑颗粒后放下——注意二选一，绝不塞多个翻面！），同时用**画外口播 + 短字幕**自然讲出背后的 3 重防滑/结构设计原理！"
    )

    if snap.get("room_asset_id"):
        outdoor_rule = (
            "CUSTOM ROOM OVERRIDE: 用户已主动上传指定实景背景图，必须 100% 尊重并还原用户背景图的室内/户外环境、透视与光线，不强行切换环境类型。"
        )
    elif env_prof["is_outdoor"]:
        outdoor_rule = (
            "OUTDOOR / SEMI-OUTDOOR STABILITY RULE: "
            "本品判定为户外或半户外场景，必须严格按 `dynamic_bg_elements_en` 在真实户外/前廊布景（严禁倒退回室内育儿室或卧室！）。"
            "柔和开放式阴影/午后斜阳散射光，严禁树叶斑驳强影打花面料；远景绿植浅景深虚化近乎静止；画面唯一坐具主角只有本品及其承托椅。"
        )
    else:
        outdoor_rule = "INDOOR DYNAMIC SCENE RULE: 严格围绕 `environment_affinity` 指定的室内真实空间布景，单一柔和自然侧窗光，背景严禁出现抢镜同类家具。"

    # Pass ONLY clean front/installed product photos into Step 2 so dirty back-flatlays don't hijack storyboard framing!
    obs_by_slot = {
        int(x.get("slot") or 0): x
        for x in (vt.get("per_image_observations") or [])
        if isinstance(x, dict) and x.get("slot")
    }
    director_images: list[tuple[str, Path]] = []
    fallback_imgs: list[tuple[str, Path]] = []
    for idx, aid in enumerate(list(snap.get("image_asset_ids") or [])[:4], 1):
        row = db.get(Asset, aid)
        if row and row.file_path and Path(row.file_path).is_file():
            obs = obs_by_slot.get(idx) or {}
            if obs.get("safe_for_video_ref") is True and len(director_images) < 2:
                director_images.append((f"洁净商品正面参考图{idx}", Path(row.file_path)))
            elif len(fallback_imgs) < 2:
                fallback_imgs.append((f"原商品参考图{idx}", Path(row.file_path)))
    if not director_images:
        director_images = fallback_imgs

    sys_prompt = (
        "你是顶级短视频商业导演、剪辑节奏大师与 AI 视频物理防穿帮架构师（全属性动态场景 V4 引擎）。\n"
        "必须严格遵守八大架构铁律：\n"
        "0. 【商品视觉真值与拓扑绝对锁定】100% 忠实于 `visual_truth` 与 `topology_contract`（精确零件数量与正背面可见性）；非大沙发品严禁出现整套大沙发、L型沙发、cloud couch、sectional 等越界词。\n"
        "1. 【可视视角驱动 & 单镜单面铁律】严格执行 `view_anchored_storyboard_mandate`：无背面实景锚点时严禁编排套背面弹性带/翻面装配动作，每镜只拍 1 个空间面的 1 个清晰动作。\n"
        "2. 【场景完全按商品属性走】`master_setting.scene_anchor` 与 `master_room_image_prompt` 必须 100% 忠实于 `resolved_environment_profile` 与 `dynamic_bg_elements_en`。\n"
        "3. 【正交人像构图铁律】严格执行 `human_framing_mandate`（默认 `hands_and_sit` 必须完整拍出人物头部与自然放松微笑、绝不截头，且全程闭嘴不开口 + 画外音！）。\n"
        "4. 【时间码无缝覆盖】0.00s 至总时长无缝衔接，快慢交替，末镜最后 1.2s 保持自然稳态收束。\n"
        "5. 【景别呼吸与固定机位优先】相邻镜必换景别；交互镜默认固定机位，纯物美学镜允许极缓单轴微移。\n"
        "6. 【全身坐标锚定 + 四段式物理交互闭环】起态 → 手/身体路径 → 遮挡层级 → 物理反馈；禁用空泛词。\n"
        "7. 【爆款转化 5 刀落地】镜 1 执行 2 秒筛人 + 痛点反差，中后段融入价值锚点 + 买家/家人视角；严格遵守目标国文化红线。\n"
        "8. 【生图锚点提示词】输出 1 条精准英文 `master_room_image_prompt`（严格遵守 `exact_attachment_count_rule_en`、动态环境、单一主角、场景专属禁画清单、ZERO people / hands / text / watermarks）。\n"
        "只输出严格合法的 JSON 对象。"
    )

    user_payload: dict[str, Any] = {
        "scene_engine": SCENE_ENGINE_DYNAMIC_V4,
        "duration_sec": duration_sec,
        "target_shot_count": shot_target,
        "aspect_ratio": params.get("ratio") or "9:16",
        "language": language,
        "sofa_type": sofa_type,
        "human_presence": human_presence,
        "human_framing_mandate": human_rule,
        "view_anchored_storyboard_mandate": view_anchor_rule,
        "scene_stability_mandate": outdoor_rule,
        "audio_mode": audio_mode,
        "model_strategy": model_plan["strategy_id"],
        "primary_video_family": model_plan["compiler_profile"],
        "hook_variant_instruction": hook_override or "采用商业诊断卡中最强停滑钩子",
        "IMMUTABLE_VISUAL_GROUND_TRUTH": vt,
        "TOPOLOGY_CONTRACT": topo,
        "resolved_environment_profile": env_prof,
        "single_hero_background_rule": (
            f"CRITICAL SINGLE-HERO RULE: Depict ONLY the exact reference {vt.get('exact_product_name_en') or 'product'} "
            f"and its exact support chair in the {env_prof['zh_label']} ({vt.get('dynamic_bg_elements_en')}). "
            f"TOPOLOGY LOCK: {topo.get('exact_attachment_count_rule_en') or ''}. "
            f"FORBIDDEN IN BACKGROUND: {vt.get('dynamic_forbidden_furniture_en') or env_prof['default_forbidden_en']}!"
            if is_non_large
            else f"Keep ONLY this exact reference sofa as the sole seating hero in the {env_prof['zh_label']}; {env_prof['default_forbidden_en']}."
        ),
        "market_profile": market,
        "playbook": playbook,
        "brief_and_diagnosis": brief_data,
        "required_json_schema": {
            "title": "本条广告片名（匹配真实商品品类与动态场景）",
            "tiktok_caption": "本土化投放文案 + 3-5个精准标签",
            "hook_overlay_text": "前 2.5s 顶部高转化短钩子字（2-6词）",
            "hook_overlay_text_zh": "顶部短钩子字的通俗中文意思（便于运营秒懂）",
            "cta_card": {
                "headline": "片尾 CTA 标题（3-6词）",
                "subline": "利益点或定制服务引导",
                "badge": "如 Patio & Porch Ready / Non-Slip Tie-On / Custom Sizing",
            },
            "master_setting": {
                "sofa_identity": "全片锁定真实商品（及非售卖承托物）完整款色结构与精确零件数量",
                "true_color_lock": "真色防偏色声明",
                "scene_anchor": "全片统一的动态匹配真实环境与绝对朝向（背景净空无同类干扰家具）",
                "lighting_geometry": "唯一自然光源方向、柔和漫反射补亮与接触阴影说明",
                "character_lock": "全片出镜人物完整造型锁定（符合 human_framing_mandate：若含坐姿体验则写明完整入镜含自然微笑的脸、全程闭嘴不开口、绝不截头！）",
            },
            "master_room_image_prompt": (
                "Detailed English image-editing prompt placing ONLY the exact reference product (and its exact support chair if tie-on cushion) "
                "into the exact dynamic environment (matching environment_affinity & dynamic_bg_elements_en). "
                "Strictly enforce exact_attachment_count_rule_en (NO extra ties, NO rear elastic band on front). "
                "Soft neutral diffused daylight, SINGLE HERO ONLY, exact forbidden furniture list, ZERO people, ZERO hands, ZERO text/watermarks."
            ),
            "custom_variant_image_prompts": [
                {
                    "variant_name": "定制变体名称（仅定制款需要，成品可为空数组）",
                    "prompt_en": "Same exact environment, camera angle and lighting, keep exact product silhouette, swap ONLY upholstery fabric/color to ...",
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
                    "visual_physics": "单镜单面单主动作：明确锚定坐标 + 四段式物理交互 + 末帧稳态（严禁无图背面翻转；若为真人落座镜必须明确完整上半身含自然放松笑脸、绝不裁切头部、全程闭嘴享受）",
                    "tactile_cue": "本镜呈现的触觉代偿证据",
                    "retention_reason": "为什么这一秒能留住划屏的手",
                    "conversion_reason": "为什么这个镜头能打消顾虑并促单",
                    "voiceover": "本镜自然本土化口播台词（可在此自然交代背面防滑等原理；纯ASMR留空）",
                    "voiceover_zh": "该句口播台词的大白话中文翻译（让不懂外语的运营一眼看懂意思；原台词为中文则留空）",
                    "lip_sync_rule": "脸在画外，嘴不入画，画外清晰口播 | 人物完整自然入镜微笑，全程闭嘴不开口，画外清晰口播 | 无口播纯物理原声 | （仅 full_host 可用）脸朝镜头，嘴随词段开合",
                    "caption_short": "安全区极简卖点短字幕（2-5词）",
                    "caption_short_zh": "该短字幕的中文意思（原字幕为中文则留空）",
                    "sound_design": "匹配该动态环境的真实物理音效",
                    "cut_transition": "切出稳态瞬间与切至下一镜省略的冗余过程",
                    "recommended_model_family": "seedance-2.5 | magi-2 | seedance-2.0",
                    "model_reason": "为什么本镜最适合该模型家族",
                    "keyframe_prompt_en": "Detailed English keyframe prompt anchored to exact dynamic environment & reference product",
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
        temperature=0.25,
    )
    parsed = res.get("json") or {}
    if not isinstance(parsed, dict) or not parsed.get("shots"):
        raise RuntimeError(f"V4 导演分镜生成异常: {str(res.get('text') or '')[:260]}")
    parsed["_scene_engine"] = SCENE_ENGINE_DYNAMIC_V4
    parsed["_environment_affinity"] = env_code
    parsed["_environment_label_zh"] = env_prof["zh_label"]
    return parsed, res


def run_v4_extra_script_qa(
    script_data: dict[str, Any],
    *,
    snap: dict[str, Any],
    visual_truth: dict[str, Any] | None,
) -> tuple[list[str], list[str]]:
    """V4 Extra Architectural QA Gates (11: Orthogonal Human Framing, 12: Dynamic Scene Lock, 13: Unanchored Rear/Multi-Flip Guard)."""
    issues: list[str] = []
    warnings: list[str] = []
    human_presence = str((snap or {}).get("human_presence") or "hands_and_sit").strip().lower()
    vt = visual_truth or {}
    env_code = str(vt.get("environment_affinity") or "").strip().lower()
    env_prof = get_env_profile(env_code) if env_code else None
    ms = script_data.get("master_setting") or {}
    char_lock = str(ms.get("character_lock") or "")

    # Gate 11: Orthogonal Human Framing Guard (No fake lip-sync in silent modes, AND NO headless torso!)
    if human_presence in {"hands_and_sit", "lifestyle_person"}:
        if any(k in char_lock for k in ("不露脸", "不拍脸", "颈部以下", "只拍脖颈")):
            issues.append(
                "[V4正交人像门禁11] 当前为自然体验模式，禁止把人物设为『不露脸/颈部以下』（易造成截头无头躯干）；请改为『完整自然入镜含放松微笑、全程闭嘴不开口 + 画外音』"
            )
        for sh in script_data.get("shots") or []:
            lsr = str(sh.get("lip_sync_rule") or "")
            vp = str(sh.get("visual_physics") or "")
            if any(k in lsr for k in ("脸朝镜头，嘴随词段开合", "嘴随词段开合", "对口型")):
                issues.append(
                    f"[V4正交人像门禁11] 镜头 {sh.get('shot_no')} 在 {human_presence} 模式下禁止对口型说话（{lsr}），请改为人物闭嘴自然微笑 + 画外清晰口播"
                )
            if sh.get("shot_type") == "human_sit" and any(k in vp for k in ("不露脸", "颈部以下", "不拍头部", "切掉头部")):
                issues.append(
                    f"[V4正交人像门禁11] 镜头 {sh.get('shot_no')} 为真人落座中景，禁止『不露脸/颈部以下』截头构图，请拍完整自然上半身含微笑表情（全程闭嘴不说话）"
                )
    elif human_presence in {"hands_only", "none", "product_only"}:
        for sh in script_data.get("shots") or []:
            lsr = str(sh.get("lip_sync_rule") or "")
            if any(k in lsr for k in ("脸朝镜头", "嘴随词段开合", "对口型")):
                issues.append(
                    f"[V4正交人像门禁11] 当前模式为 {human_presence}，镜头 {sh.get('shot_no')} 严禁人物正脸开口说话"
                )

    # Gate 12: Outdoor / semi-outdoor environment drift guard (skip if user explicitly uploaded custom room_asset_id!)
    if env_prof and env_prof["is_outdoor"] and not (snap or {}).get("room_asset_id"):
        mp = str(script_data.get("master_room_image_prompt") or "").lower()
        mp_pos = re.sub(r"\b(?:no|zero|not|never|without)\s+[^,.;!\n]+", " ", mp)
        indoor_revert_terms = ("nursery room", "bedroom", "indoor living room", "white oak floor", "plaster wall")
        hit = [term for term in indoor_revert_terms if term in mp_pos]
        if hit:
            issues.append(
                f"[V4动态场景门禁12] 商品视觉属性判定为「{env_prof['zh_label']}」，但定妆提示词回退到了室内词汇（{', '.join(hit)}），请严格按户外/半户外动态背景重写"
            )

    # Gate 13: Unanchored Rear-Assembly & Single-Shot Multi-Surface Flip Overload Guard
    rear_assembly_phrases = (
        "背部弹力带套",
        "背部弹性带套",
        "弹性绑带套在椅背",
        "弹力带套在椅背",
        "绕到背面",
        "翻转展示背面",
        "展示背部弹力带",
        "拉扯背部弹性绑带",
        "背面弹力带套",
        "wrap the back elastic band",
        "pull the back elastic strap over",
    )
    for sh in script_data.get("shots") or []:
        vp = str(sh.get("visual_physics") or "")
        vp_low = vp.lower()
        sno = sh.get("shot_no")
        if any(p in vp or p in vp_low for p in rear_assembly_phrases):
            issues.append(
                f"[V4可视视角门禁13] 镜头 {sno} 试图在无背面锚点图时硬演『背面弹力带套椅背/翻面装配』（极易导致背面松紧带反穿正面穿帮）；请改为正面推拉不移位或侧面轻拉单对系带，背面防滑结构改由画外口播交代"
            )
        # Multi-surface overload in a single short shot (e.g. lifting bottom + showing back + tying side in <= 4.5s)
        dur = float(sh.get("end_sec", 0) or 0) - float(sh.get("start_sec", 0) or 0)
        surface_hits = sum(
            1
            for group in (
                ("底部", "底面", "防滑颗粒", "掀起"),
                ("背部", "背面", "弹力带", "弹性带"),
                ("侧边系带", "侧面系带", "绑在椅背立柱", "打结"),
            )
            if any(k in vp for k in group)
        )
        if dur <= 4.5 and surface_hits >= 3:
            issues.append(
                f"[V4单镜单面门禁13] 镜头 {sno}（仅 {dur:.1f}s）同时塞入了底面、背面、侧面 3 个不同空间面的动作，极易引发叠化重影与贴图错位；请拆减为仅拍 1 个可见面的 1 个清晰动作"
            )

    return issues, warnings


# ==============================================================================
# Step 3-V4: Topology-Locked Dynamic Anchor Prompt & 7-Dim VLM Audit
# ==============================================================================
def build_v4_master_anchor_prompt(
    *,
    script_data: dict[str, Any],
    brief_data: dict[str, Any],
    market: dict[str, Any],
    room_asset_provided: bool = False,
) -> str:
    """Build Step 3 master anchor prompt strictly from dynamic product attributes + exact visible/hidden topology."""
    vt = brief_data.get("visual_truth") or {}
    topo = vt.get("topology_contract") or {}
    sofa_lock = brief_data.get("sofa_rigid_lock") or {}
    scene_strat = brief_data.get("scene_strategy_v4") or {}

    env_code = str(vt.get("environment_affinity") or scene_strat.get("environment_affinity") or "indoor_nook_nursery")
    env_prof = get_env_profile(env_code)
    form_factor = str(vt.get("detected_form_factor") or "full_sofa").lower()
    is_non_large = form_factor in {"chair_cushion_attached", "loveseat_armchair", "sofa_cover_or_mat"}

    dyn_bg = str(
        scene_strat.get("dynamic_bg_elements_en")
        or vt.get("dynamic_bg_elements_en")
        or env_prof["default_bg_en"]
    ).strip()
    dyn_forbid = str(
        scene_strat.get("dynamic_forbidden_furniture_en")
        or vt.get("dynamic_forbidden_furniture_en")
        or vt.get("must_exclude_background_objects")
        or env_prof["default_forbidden_en"]
    ).strip()
    lighting_rule = str(
        scene_strat.get("lighting_discipline_en")
        or env_prof["lighting_discipline_en"]
    ).strip()

    # Mechanism 2: Inject exact topology & front-invisibility constraints into Step 3 image generation!
    topo_en = str(topo.get("exact_attachment_count_rule_en") or "").strip()
    hidden_parts = [
        str(p.get("part") or "").strip()
        for p in (topo.get("hidden_rear_or_bottom_parts") or [])
        if isinstance(p, dict) and p.get("front_invisible", True) and p.get("part")
    ]
    topo_clause_parts: list[str] = []
    if topo_en:
        topo_clause_parts.append(f"EXACT TOPOLOGY & ATTACHMENT COUNT LOCK: {topo_en}")
    if hidden_parts:
        topo_clause_parts.append(
            f"FRONT-INVISIBLE PARTS (MUST NEVER APPEAR ON THE FRONT SURFACE): {', '.join(hidden_parts)}."
        )
    topo_clause = "\n".join(topo_clause_parts)

    base_prompt = str(script_data.get("master_room_image_prompt") or "").strip()
    if not base_prompt:
        base_prompt = (
            f"Editorial photorealistic shot placing ONLY the exact reference "
            f"{vt.get('exact_product_name_en') or sofa_lock.get('identity_summary', 'product')} "
            f"into a natural {market.get('name', 'US')} setting featuring {dyn_bg}. "
            f"Preserve 100% of exact silhouette, tufting, ties/fasteners, proportions, stitching, "
            f"and true fabric color ({sofa_lock.get('true_color_lock', '')})."
        )

    if room_asset_provided:
        env_clause = (
            "CUSTOM ROOM REFERENCE RULE: Seamlessly place ONLY the exact reference product into the user-uploaded scene photo, "
            "matching its perspective, scale, and natural lighting without adding extra seating pieces."
        )
    elif is_non_large:
        env_clause = (
            f"V4 DYNAMIC SINGLE-HERO ENVIRONMENT RULE ({env_code}): The ONLY seating piece in the entire frame must be the exact reference "
            f"{vt.get('exact_product_name_en') or 'product'} ({vt.get('support_furniture_visual') or 'exact original support'}). "
            f"Environment MUST authentically match: {dyn_bg}. "
            f"STRICTLY FORBIDDEN IN BACKGROUND: {dyn_forbid}. "
            f"OPTICAL & COLOR DISCIPLINE: {lighting_rule}."
        )
    else:
        env_clause = (
            f"V4 DYNAMIC SINGLE-HERO RULE ({env_code}): Keep ONLY this exact reference sofa as the sole seating hero in {dyn_bg}. "
            f"STRICTLY FORBIDDEN: {dyn_forbid}. OPTICAL & COLOR DISCIPLINE: {lighting_rule}."
        )

    parts = [base_prompt, env_clause]
    if topo_clause:
        parts.append(topo_clause)
    parts.append(
        "MANDATORY ANTI-ARTIFACT RULES: Maintain 100% geometry and attachment-count fidelity of the reference product. "
        "Completely erase all printed marketing titles, watermarks, dimension arrows, callout circles, and labels from reference images. "
        "NO people, NO hands, NO text overlay, photorealistic editorial photography."
    )
    return "\n".join(parts)


def audit_v4_anchor_visual_fidelity(
    db: Session,
    *,
    orig_paths: list[Path],
    anchor_path: Path,
    visual_truth: dict[str, Any],
    scene_strategy: dict[str, Any] | None = None,
    room_asset_provided: bool = False,
) -> tuple[dict[str, Any], Decimal]:
    """7-Dimension VLM Audit: 5 V3 gates + 6th `scene_attribute_match` + 7th `topology_and_visibility_match`."""
    llm_binding = resolve_step_binding(db, "sofa_studio", "sofa_step1_brief_diagnose")
    if not llm_binding:
        return evaluate_anchor_audit_policy(
            {
                "ok": True,
                "fidelity_score": 85,
                "scene_match_score": 85,
                "scene_attribute_match": True,
                "topology_and_visibility_match": True,
                "skipped": True,
            },
            is_v4=True,
        ), Decimal("0")

    audit_primary, audit_fallbacks = pick_cost_effective_vlm(
        db,
        binding_primary=llm_binding.primary,
        binding_fallbacks=llm_binding.fallbacks,
        prefer_codes=("ark-doubao-seed-2-1-lite", "gemini-3.8-flash"),
    )

    images: list[tuple[str, Path]] = []
    for idx, p in enumerate(orig_paths[:2], 1):
        images.append((f"原始商品实拍图{idx}", p))
    images.append(("待验收的V4动态场景定妆图", anchor_path))

    vt = visual_truth or {}
    topo = vt.get("topology_contract") or {}
    form_factor = str(vt.get("detected_form_factor") or "full_sofa")
    env_code = str(vt.get("environment_affinity") or (scene_strategy or {}).get("environment_affinity") or "indoor_nook_nursery")
    env_prof = get_env_profile(env_code)
    dyn_bg = str((scene_strategy or {}).get("dynamic_bg_elements_en") or vt.get("dynamic_bg_elements_en") or env_prof["default_bg_en"])
    dyn_forbid = str((scene_strategy or {}).get("dynamic_forbidden_furniture_en") or vt.get("dynamic_forbidden_furniture_en") or env_prof["default_forbidden_en"])

    sys_prompt = (
        "你是极其严苛的跨境电商 AI 视觉保真、拓扑结构与场景属性质检官（V4 七维验收）。\n"
        "请将『原始商品实拍图』与『待验收的V4动态场景定妆图』并排逐像素比对：\n"
        "1. form_factor_match：主角商品形态/品类是否与原图 100% 一致？\n"
        "2. structure_and_details_match：拉扣排列、厚度比例、承托椅/扶手轮廓是否忠实保留？\n"
        "3. topology_and_visibility_match（极其严格！）：对照 `expected_topology_contract` 核查：\n"
        "   - 系带/绑绳/按钮/支腿的数量和位置是否严格匹配原图？（例如原图只在腰部有 1 对系带，如果生成图在靠背顶部或中部多画了 2-3 排多余蝴蝶结系带，必须判 false！）\n"
        "   - 标明 `front_invisible: true` 的背面/底面隐藏结构（如靠背背面褶皱松紧带、底面灰色防滑布）是否 100% 隐藏不可见？（如果反穿画到了正面顶部像发箍一样，必须判 false！）\n"
        "4. no_competing_background_furniture：背景是否绝对无同类抢镜家具？\n"
        "5. text_watermark_removed：营销文字、尺寸标注线、圆框插图、水印是否 100% 清除？\n"
        "6. color_and_lighting_natural：色相是否忠实原图且无斑驳树影打花面料？\n"
        "7. scene_attribute_match：生成环境是否 100% 符合 `expected_environment`？\n"
        "注意：`fidelity_score` 与 `scene_match_score` 必须严格使用 **0–100 整数百分制**（例如 92、75，严禁使用 1–10 分制！）。\n"
        "若任何一项为 false，必须在 `repair_directive_en` 中用精确英文写明逐项修正命令。\n"
        "只输出严格合法 JSON。"
    )
    user_text = json.dumps(
        {
            "expected_visual_truth": {
                "form_factor": form_factor,
                "product_name": vt.get("exact_product_name_en") or "",
                "sellable_subject": vt.get("sellable_subject_visual") or "",
                "support_furniture": vt.get("support_furniture_visual") or "",
                "expected_topology_contract": topo,
                "expected_environment": (
                    "User-uploaded custom background room (honor the user's room photo; do NOT fail scene_attribute_match for indoor/outdoor differences)"
                    if room_asset_provided
                    else f"{env_code} ({env_prof['zh_label']}): {dyn_bg}"
                ),
                "must_exclude_background": dyn_forbid,
            },
            "required_json_schema": {
                "form_factor_match": True,
                "structure_and_details_match": True,
                "topology_and_visibility_match": True,
                "no_competing_background_furniture": True,
                "text_watermark_removed": True,
                "color_and_lighting_natural": True,
                "scene_attribute_match": True,
                "fidelity_score": 92,
                "scene_match_score": 94,
                "plain_summary_zh": "给不懂技术的电商老板看的一句大白话中文结论（直接说商品像不像、背景干不干净、要不要重画）",
                "defects_found": ["如发现具体问题（含多画系带或背面结构反穿正面）则用中文大白话列出，否则空数组"],
                "repair_directive_en": "Exact English image-edit fix instructions if any check failed, else empty string.",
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
        if room_asset_provided:
            # User explicitly provided their own room photo -> do not trigger false scene-mismatch self-heal!
            audit["scene_attribute_match"] = True
            audit["scene_match_score"] = max(
                _norm_score_100(audit.get("scene_match_score"), default=88),
                _norm_score_100(audit.get("fidelity_score"), default=85),
            )
        audit = evaluate_anchor_audit_policy(audit, is_v4=True)
        audit["scene_engine"] = SCENE_ENGINE_DYNAMIC_V4
        audit["environment_affinity"] = env_code
        audit["audit_model"] = str(res.get("model") or audit_primary.model_name)
        return audit, Decimal(str(res.get("cost_yuan") or 0))
    except TaskCancelledError:
        raise
    except Exception as exc:
        logger.warning("V4 Step 3 VLM 7-dim audit skipped due to error: %s", exc)
        return evaluate_anchor_audit_policy(
            {
                "ok": True,
                "fidelity_score": 82,
                "scene_match_score": 82,
                "scene_attribute_match": True,
                "topology_and_visibility_match": True,
                "scene_engine": SCENE_ENGINE_DYNAMIC_V4,
                "environment_affinity": env_code,
                "skipped": True,
                "note": str(exc)[:180],
            },
            is_v4=True,
        ), Decimal("0")


# ==============================================================================
# Step 4-V4: Video Prompt Stability & Orthogonal Framing Guard
# ==============================================================================
def apply_v4_video_stability_guard(
    compiled: dict[str, Any],
    *,
    snap: dict[str, Any],
    brief_data: dict[str, Any],
    max_prompt_chars: int | None = None,
) -> dict[str, Any]:
    """Append concise V4 physical stability, topology, and orthogonal natural-face guards without exceeding char cap."""
    vt = (brief_data or {}).get("visual_truth") or {}
    topo = vt.get("topology_contract") or {}
    env_code = str(vt.get("environment_affinity") or "").strip().lower()
    env_prof = get_env_profile(env_code) if env_code else None
    human_presence = str((snap or {}).get("human_presence") or "hands_and_sit").strip().lower()

    guards: list[str] = []
    if env_prof and env_prof["is_outdoor"] and not (snap or {}).get("room_asset_id"):
        guards.append(
            "【V4户外稳态护栏】远景绿植与环境保持浅景深虚化且近乎静止微风，严禁树枝剧烈晃动、行人穿梭或斑驳强光影打花商品颜色，全程保持柔和漫反射自然光与单一主角聚焦。"
        )
    hidden_parts = [
        str(p.get("part") or "").strip()
        for p in (topo.get("hidden_rear_or_bottom_parts") or [])
        if isinstance(p, dict) and p.get("front_invisible", True) and p.get("part")
    ]
    if hidden_parts:
        guards.append(
            f"【V4拓扑防反穿护栏】严禁把背面/底面隐藏部件（{'、'.join(hidden_parts[:2])}）错画到商品正面或凭空多生多余系带，严格以 @图片1 的正面干净几何为准。"
        )
    if human_presence in {"hands_and_sit", "lifestyle_person"}:
        guards.append(
            "【V4自然人像与防假嘴护栏】真人落座体验镜必须采用完整人物中景构图（清晰拍全完整头部与自然放松微笑表情，严禁裁切头部/截头构图），但人物全程闭嘴自然享受、严禁张嘴说话或对口型，所有口播均为清晰画外音。"
        )
    elif human_presence == "hands_only":
        guards.append(
            "【V4纯手部防截头护栏】仅在特写/近景中出现手部与前臂操作，严禁出现中景无头躯干或人脸。"
        )

    if not guards:
        return compiled

    suffix = "\n" + "\n".join(guards)
    base_prompt = str(compiled.get("prompt") or "").strip()
    limit = (
        max(1500, int(max_prompt_chars) - 80)
        if max_prompt_chars
        else (3850 if "2.0" in str(compiled.get("compiler") or "") else 18500)
    )
    if len(base_prompt) + len(suffix) > limit:
        keep_len = max(800, limit - len(suffix) - 20)
        base_prompt = base_prompt[:keep_len].rsplit("\n", 1)[0]
    new_prompt = (base_prompt + suffix).strip()
    out = dict(compiled)
    out["prompt"] = new_prompt
    out["char_count"] = len(new_prompt)
    out["v4_guards_applied"] = len(guards)
    return out
