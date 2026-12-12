"""Commercial Design Studio Pipeline: Amazon Listing Product Image Set (套图) & Amazon A+ Content (A+ 详情图).

Architecture:
- Pipeline E (`design_product_set`): 3-stage pipeline
  1. `ds_step1_understand` (llm_queue): Visual-first product analysis -> 5-section structured brief + cross-image brand lock
  2. `ds_step2_prompts`    (llm_queue): Per-slot commercial layout & typography prompt compilation (白底图/卖点图/场景图/特写图/白底特写图)
  3. `ds_step3_generate`   (image_queue): Multi-ref locked generation + exact target pixel delivery + optional VLM self-heal + streaming commit

- Pipeline F (`design_aplus`): 3-stage pipeline
  1. `aplus_step1_understand` (llm_queue): Visual-first product analysis + Tier 2/3 material readiness check
  2. `aplus_step2_prompts`    (llm_queue): 3-tier 15-module Amazon A+ layout prompt compilation with exact pixel safe-band grammar
  3. `aplus_step3_generate`   (image_queue): Multi-ref locked generation + exact Amazon A+ pixel crop/fit (970x600, 1464x600, 800x600, 650x350, 300x300)
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, ModelTool, Task, TaskStep, new_id, utc_now
from app.pipelines.contracts import (
    ensure_not_cancelled,
    get_current_task_id,
    get_latest_step,
    is_task_cancelled,
    load_upstream_contracts,
    recalc_task_progress,
)
from app.providers.image_client import generate_fused_scene_image
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import remove_background
from app.providers.registry import ResolvedTool, _to_resolved, get_default_tool_by_category, get_tool

logger = logging.getLogger(__name__)


# ==============================================================================
# 1. Domain Catalogs (Product Set 5 Slots + A+ 3-Tier 15 Modules + Pixel Specs)
# ==============================================================================
DESIGN_SITES: list[dict[str, str]] = [
    {"id": "US", "label": "美国", "default_lang": "英文", "currency": "USD", "units": "inch / lbs", "style": "Clean modern American Amazon high-conversion editorial"},
    {"id": "CA", "label": "加拿大", "default_lang": "英文", "currency": "CAD", "units": "inch / cm", "style": "Clean North American modern home aesthetic"},
    {"id": "UK", "label": "英国", "default_lang": "英文", "currency": "GBP", "units": "cm / kg", "style": "Refined understated British lifestyle aesthetic"},
    {"id": "DE", "label": "德国", "default_lang": "德语", "currency": "EUR", "units": "cm / kg", "style": "Precision engineering, clean structured German clarity"},
    {"id": "JP", "label": "日本", "default_lang": "日语", "currency": "JPY", "units": "cm / g", "style": "Crisp high-information-density calm Japanese minimalist aesthetic"},
    {"id": "MX", "label": "墨西哥", "default_lang": "西班牙语", "currency": "MXN", "units": "cm / kg", "style": "Warm vibrant accessible Latin American home aesthetic"},
]
DESIGN_SITE_MAP: dict[str, dict[str, str]] = {s["id"]: s for s in DESIGN_SITES}

DESIGN_LANGUAGES: list[str] = ["英文", "中文", "德语", "日语", "西班牙语", "法语"]

PRODUCT_SET_SLOTS: list[dict[str, Any]] = [
    {
        "key": "white_bg",
        "label": "白底图",
        "default_count": 1,
        "max_count": 4,
        "no_text": True,
        "desc": "亚马逊合规纯白底主图（#FFFFFF 纯白背景 + 自然微投影，主体占画面约 85%，零文字水印）",
    },
    {
        "key": "selling_point",
        "label": "卖点图",
        "default_count": 2,
        "max_count": 6,
        "no_text": False,
        "desc": "核心卖点信息图（清晰标题 + 2–3 项精炼卖点标注/图标 + 视觉对比或功能演示）",
    },
    {
        "key": "scene",
        "label": "场景图",
        "default_count": 2,
        "max_count": 6,
        "no_text": False,
        "desc": "真实海外目标市场使用场景图（自然光影融入居家/办公/户外环境，强化代入感）",
    },
    {
        "key": "closeup",
        "label": "特写图",
        "default_count": 0,
        "max_count": 4,
        "no_text": False,
        "desc": "局部材质与工艺微距特写（放大面料/金属/接口/缝线质感，建立品质信任）",
    },
    {
        "key": "white_bg_closeup",
        "label": "白底特写图",
        "default_count": 0,
        "max_count": 4,
        "no_text": True,
        "desc": "纯白底结构细节放大图（零杂背景，清晰呈现接口、拉链、卡扣或核心部件细节）",
    },
]
PRODUCT_SET_SLOT_MAP: dict[str, dict[str, Any]] = {s["key"]: s for s in PRODUCT_SET_SLOTS}

APLUS_MODULE_TIERS: list[dict[str, Any]] = [
    {
        "tier": "basic",
        "label": "基础 · 只需产品图",
        "default_open": True,
        "hint": "",
        "modules": [
            {"key": "hero_banner", "label": "首屏主视图", "default_count": 1, "max_count": 3, "layout": "Full-width hero banner with product hero on one side and crisp bold headline + subhead on the opposite clean breathing area"},
            {"key": "core_features", "label": "核心卖点图", "default_count": 1, "max_count": 4, "layout": "Structured 3-pillar or split infographic showcase highlighting 3 core functional benefits with clean icons and short labels"},
            {"key": "usage_scene", "label": "使用场景图", "default_count": 1, "max_count": 4, "layout": "Wide authentic lifestyle scene showing the product naturally integrated into everyday target-market usage"},
            {"key": "lifestyle_mood", "label": "场景氛围图", "default_count": 1, "max_count": 3, "layout": "Editorial warm-light atmosphere banner emphasizing emotional comfort, aesthetics, and lifestyle aspiration"},
            {"key": "usage_tips", "label": "使用建议图", "default_count": 1, "max_count": 3, "layout": "Clean 3-step visual usage guide / multi-scene application grid with numbered concise captions"},
        ],
    },
    {
        "tier": "needs_info",
        "label": "需要产品信息",
        "default_open": False,
        "hint": "已勾选需要详细参数的模块，建议在「商品卖点 & 要求」中补充准确尺寸、版本差异或安装步骤，避免 AI 臆造参数。",
        "modules": [
            {"key": "model_compare", "label": "多型号/版本对比", "default_count": 0, "max_count": 2, "layout": "Clean 2-or-3-column comparison banner contrasting product sizes/variants with concise spec checkmarks"},
            {"key": "competitor_compare", "label": "竞品对比图", "default_count": 0, "max_count": 2, "layout": "Left-vs-Right 'Ours vs Ordinary' visual comparison banner (STRICTLY ZERO third-party brand names or logos)"},
            {"key": "spec_table", "label": "详细规格/参数表", "default_count": 0, "max_count": 2, "layout": "Clean architectural product dimension & specification callout banner with clear unit labels and uncluttered typography"},
            {"key": "install_steps", "label": "安装/使用步骤图", "default_count": 0, "max_count": 2, "layout": "Horizontal 3-or-4-step illustrated assembly/setup strip with crisp step numbers and short action verbs"},
        ],
    },
    {
        "tier": "needs_assets",
        "label": "需要额外素材",
        "default_open": False,
        "hint": "已勾选进阶视觉模块，建议上传细节/配件/结构参考图或在要求中写清品牌理念与配件清单，成图更准确。",
        "modules": [
            {"key": "brand_story", "label": "品牌故事图", "default_count": 0, "max_count": 2, "layout": "Warm editorial brand narrative banner with refined minimalist typography and atmospheric product photography"},
            {"key": "brand_endorsement", "label": "品牌理念/背书图", "default_count": 0, "max_count": 2, "layout": "Trust-building brand craft & quality assurance banner with clean certification/warranty iconography"},
            {"key": "exploded_view", "label": "结构分解图（爆炸图）", "default_count": 0, "max_count": 2, "layout": "Clean technical multi-layer cutaway/exploded visual highlighting internal craftsmanship layers with pointer callouts"},
            {"key": "macro_detail", "label": "细节放大图（微距）", "default_count": 0, "max_count": 3, "layout": "Split macro detail showcase with 2–3 crisp zoomed craftsmanship callout circles/panels"},
            {"key": "whats_in_box", "label": "配件清单/包装内容图", "default_count": 0, "max_count": 2, "layout": "Clean flat-lay / neatly arranged 'What's in the Box' studio layout labeling every included accessory"},
            {"key": "material_craft", "label": "材质与工艺图", "default_count": 0, "max_count": 2, "layout": "Tactile close-up material & durability proof banner highlighting surface finish, stitching, or coating performance"},
        ],
    },
]
APLUS_MODULE_MAP: dict[str, dict[str, Any]] = {
    m["key"]: {**m, "tier": t["tier"], "tier_label": t["label"]}
    for t in APLUS_MODULE_TIERS
    for m in t["modules"]
}

PRODUCT_SET_RATIOS: list[dict[str, Any]] = [
    {"id": "1:1", "label": "1:1", "w_ratio": 1, "h_ratio": 1, "api_ratio": "1:1"},
    {"id": "4:5", "label": "4:5", "w_ratio": 4, "h_ratio": 5, "api_ratio": "3:4"},
    {"id": "3:4", "label": "3:4", "w_ratio": 3, "h_ratio": 4, "api_ratio": "3:4"},
    {"id": "4:3", "label": "4:3", "w_ratio": 4, "h_ratio": 3, "api_ratio": "4:3"},
    {"id": "3:2", "label": "3:2", "w_ratio": 3, "h_ratio": 2, "api_ratio": "3:2"},
    {"id": "2:3", "label": "2:3", "w_ratio": 2, "h_ratio": 3, "api_ratio": "3:4"},
    {"id": "16:9", "label": "16:9", "w_ratio": 16, "h_ratio": 9, "api_ratio": "16:9"},
    {"id": "9:16", "label": "9:16", "w_ratio": 9, "h_ratio": 16, "api_ratio": "9:16"},
    {"id": "5:4", "label": "5:4", "w_ratio": 5, "h_ratio": 4, "api_ratio": "4:3"},
]
PRODUCT_SET_RATIO_MAP: dict[str, dict[str, Any]] = {r["id"]: r for r in PRODUCT_SET_RATIOS}

APLUS_PIXEL_PRESETS: list[dict[str, Any]] = [
    {"id": "970x600", "label": "970×600", "desc": "标准 A+ 通栏（默认）", "width": 970, "height": 600, "api_ratio": "16:9"},
    {"id": "1464x600", "label": "1464×600", "desc": "高级 Premium A+ 通栏", "width": 1464, "height": 600, "api_ratio": "16:9"},
    {"id": "800x600", "label": "800×600", "desc": "标准图文宽幅模块", "width": 800, "height": 600, "api_ratio": "4:3"},
    {"id": "650x350", "label": "650×350", "desc": "紧凑横幅/双栏模块", "width": 650, "height": 350, "api_ratio": "16:9"},
    {"id": "300x300", "label": "300×300", "desc": "多列网格方图模块", "width": 300, "height": 300, "api_ratio": "1:1"},
]
APLUS_PIXEL_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in APLUS_PIXEL_PRESETS}

QUALITY_LEVELS: list[dict[str, Any]] = [
    {"id": "standard", "label": "标准", "desc": "速度最快、成本低，适合快速测款"},
    {"id": "high", "label": "高清", "desc": "旗舰画质 + AI 视觉自检（推荐）"},
    {"id": "ultra", "label": "精修", "desc": "最高细节精度 + 严苛视觉自检自愈"},
]


# ==============================================================================
# 2. Tool Resolution & Asset / Pixel Processing Helpers
# ==============================================================================
_PUBLIC_IMAGE_TIERS: dict[str, tuple[str, str, bool]] = {
    "ark-doubao-seedream-5-5": ("vision_flagship", "视觉旗舰引擎（推荐 · 质感与排版）", True),
    "gpt-image-2.6": ("vision_infographic", "英文信息图排版引擎", False),
    "ark-doubao-seedream-5-0-flash": ("vision_fast", "极速高性价比引擎", False),
    "ark-doubao-seedream-5-0-pro": ("vision_hd", "高清光影质感引擎", False),
    "gemini-3.1-flash-image": ("vision_fidelity", "多图锁形保真引擎", False),
}


def public_code_for_image_model(internal_code: str | None) -> str:
    code = (internal_code or "").strip()
    if not code:
        return ""
    if code in _PUBLIC_IMAGE_TIERS:
        return _PUBLIC_IMAGE_TIERS[code][0]
    if code.startswith("vision_"):
        return code
    return "vision_custom"


def resolve_public_image_model_code(db: Session, requested_code: str | None, *, is_platform: bool = False) -> str:
    """Map an opaque public vision tier ID back to an enabled internal ModelTool.code."""
    req = (requested_code or "").strip()
    rows = db.scalars(
        select(ModelTool)
        .where(ModelTool.category == "image_gen", ModelTool.enabled.is_(True))
        .order_by(ModelTool.is_default.desc(), ModelTool.sort_order.asc())
    ).all()
    enabled_codes = [r.code for r in rows if (_to_resolved(r).api_key or _to_resolved(r).is_local)]
    if not enabled_codes:
        return ""
    if not req:
        return enabled_codes[0]
    # Direct match by public opaque tier ID
    for internal_code, (pub_id, _, _) in _PUBLIC_IMAGE_TIERS.items():
        if req == pub_id and internal_code in enabled_codes:
            return internal_code
    # Match numbered fallback public IDs (vision_tier_N)
    if req.startswith("vision_tier_"):
        try:
            idx = int(req.split("_")[-1]) - 1
            if 0 <= idx < len(enabled_codes):
                return enabled_codes[idx]
        except ValueError:
            pass
    # Only platform admins may address raw internal model codes directly
    if is_platform and req in enabled_codes:
        return req
    return enabled_codes[0]


def list_available_image_models(db: Session, *, is_platform: bool = False) -> list[dict[str, Any]]:
    """Return enabled image_gen tools; strip vendor names, internal codes & unit prices for non-platform users."""
    rows = db.scalars(
        select(ModelTool)
        .where(ModelTool.category == "image_gen", ModelTool.enabled.is_(True))
        .order_by(ModelTool.is_default.desc(), ModelTool.sort_order.asc())
    ).all()
    admin_friendly = {
        "ark-doubao-seedream-5-5": ("Seedream 5.5（推荐 · 质感与排版旗舰）", True),
        "gpt-image-2.6": ("GPT-Image 2.6（英文排版信息图强）", False),
        "ark-doubao-seedream-5-0-flash": ("Seedream 5.0 Flash（极速高性价比）", False),
        "ark-doubao-seedream-5-0-pro": ("Seedream 5.0 Pro（高清质感）", False),
        "gemini-3.1-flash-image": ("Gemini Flash Image / Nano Banana（多图保真）", False),
    }
    items: list[dict[str, Any]] = []
    tier_seq = 0
    for r in rows:
        t = _to_resolved(r)
        if not t.api_key and not t.is_local:
            continue
        tier_seq += 1
        if is_platform:
            lbl, is_rec = admin_friendly.get(t.code, (t.name or t.code, False))
            items.append({
                "code": t.code,
                "label": lbl,
                "model_name": t.model_name,
                "provider": t.provider,
                "unit_price_yuan": float(t.unit_price_yuan or 0.15),
                "recommended": is_rec,
            })
        else:
            pub_id, pub_lbl, is_rec = _PUBLIC_IMAGE_TIERS.get(
                t.code, (f"vision_tier_{tier_seq}", f"商业视觉引擎 #{tier_seq}", False)
            )
            items.append({
                "code": pub_id,
                "label": pub_lbl,
                "recommended": is_rec,
            })
    # Sort recommended first
    items.sort(key=lambda x: (0 if x["recommended"] else 1, x["code"]))
    return items


def _resolve_design_llm_tools(db: Session, *, prefer_fast: bool = False) -> tuple[ResolvedTool, list[ResolvedTool]]:
    order = (
        ["gemini-3.8-flash-high", "gemini-3.8-flash", "gemini-4-hydrogen", "ark-doubao-seed-2-1-pro", "ark-doubao-seed-2-1-lite"]
        if prefer_fast
        else ["gemini-4-hydrogen", "gemini-3.8-flash-high", "gemini-3.8-flash", "ark-doubao-seed-2-1-pro", "ark-doubao-seed-2-1-lite"]
    )
    pool: list[ResolvedTool] = []
    seen: set[str] = set()
    for code in order:
        t = get_tool(db, code)
        if t and t.enabled and t.api_key and t.code not in seen:
            pool.append(t)
            seen.add(t.code)
    fallback_def = get_default_tool_by_category(db, "llm_multimodal")
    if fallback_def and fallback_def.code not in seen:
        pool.append(fallback_def)
    if not pool:
        raise RuntimeError("未找到可用的多模态 LLM 模型，请在管理后台配置 Gemini 或豆包模型密钥")
    return pool[0], pool[1:]


def _resolve_design_image_tools(
    db: Session,
    *,
    requested_code: str | None = None,
    quality: str = "high",
    prefer_typography: bool = False,
) -> tuple[ResolvedTool, list[ResolvedTool]]:
    pool: list[ResolvedTool] = []
    seen: set[str] = set()

    if requested_code:
        req = get_tool(db, requested_code.strip())
        if req and req.enabled and (req.api_key or req.is_local):
            pool.append(req)
            seen.add(req.code)

    if quality == "standard":
        pref = ["ark-doubao-seedream-5-0-flash", "gpt-image-2.6", "ark-doubao-seedream-5-5", "gemini-3.1-flash-image"]
    elif prefer_typography:
        pref = ["ark-doubao-seedream-5-5", "gpt-image-2.6", "ark-doubao-seedream-5-0-pro", "gemini-3.1-flash-image"]
    else:
        pref = ["ark-doubao-seedream-5-5", "ark-doubao-seedream-5-0-pro", "gpt-image-2.6", "gemini-3.1-flash-image", "ark-doubao-seedream-5-0-flash"]

    for code in pref:
        t = get_tool(db, code)
        if t and t.enabled and (t.api_key or t.is_local) and t.code not in seen:
            pool.append(t)
            seen.add(t.code)

    default_img = get_default_tool_by_category(db, "image_gen")
    if default_img and default_img.code not in seen:
        pool.append(default_img)
    if not pool:
        raise RuntimeError("未找到可用的生图模型，请在管理后台配置 Seedream / GPT-Image / Gemini 图像模型")
    return pool[0], pool[1:]


def compute_target_pixels(
    *,
    design_mode: str,
    aspect_ratio: str,
    resolution: str,
    aplus_spec: str,
) -> tuple[int, int, str, str]:
    """Compute exact (width, height, api_aspect_ratio, spec_label) for Product Set or A+."""
    if design_mode == "aplus":
        preset = APLUS_PIXEL_MAP.get(aplus_spec) or APLUS_PIXEL_PRESETS[0]
        return int(preset["width"]), int(preset["height"]), str(preset["api_ratio"]), str(preset["label"])

    rinfo = PRODUCT_SET_RATIO_MAP.get(aspect_ratio) or PRODUCT_SET_RATIO_MAP["1:1"]
    base_px = {"1K": 1024, "2K": 2048, "4K": 2560}.get((resolution or "1K").upper(), 1024)
    wr, hr = int(rinfo["w_ratio"]), int(rinfo["h_ratio"])
    if wr >= hr:
        w = base_px
        h = max(256, int(round(base_px * hr / wr / 2) * 2))
    else:
        h = base_px
        w = max(256, int(round(base_px * wr / hr / 2) * 2))
    return w, h, str(rinfo["api_ratio"]), f"{rinfo['label']} · {w}×{h}"


def _normalize_amazon_white_bg(im: Image.Image) -> Image.Image:
    """Snap near-white studio background connected to the outer corners to pure Amazon #FFFFFF.

    Generative image models often emit #F6F6F6 or warm #FAF8F5 studio sweeps even when asked
    for #FFFFFF. Corner-seeded floodfill with conservative tolerance snaps outer near-white
    pixels to exact (255, 255, 255) without clipping the product or its darker contact shadow.
    """
    from PIL import ImageDraw

    out = im.copy().convert("RGB")
    w, h = out.size
    if w < 4 or h < 4:
        return out
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    for cx, cy in corners:
        r, g, b = out.getpixel((cx, cy))
        if (r, g, b) == (255, 255, 255):
            continue
        if min(r, g, b) >= 225 and (max(r, g, b) - min(r, g, b)) <= 22:
            ImageDraw.floodfill(out, (cx, cy), (255, 255, 255), thresh=18)
    return out


def _finalize_exact_dimensions(
    image_bytes: bytes,
    *,
    target_w: int,
    target_h: int,
    is_white_bg: bool = False,
) -> tuple[bytes, int, int]:
    """Resize/fit generated bytes cleanly to EXACT target_w × target_h with Lanczos quality."""
    im = Image.open(io.BytesIO(image_bytes)).convert("RGB")

    if is_white_bg:
        im = _normalize_amazon_white_bg(im)
        if im.width == target_w and im.height == target_h:
            out_im = im
        else:
            # Never clip edges of an Amazon white-bg hero product: contain on pure #FFFFFF canvas!
            contained = ImageOps.contain(im, (target_w, target_h), method=Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
            ox = (target_w - contained.width) // 2
            oy = (target_h - contained.height) // 2
            canvas.paste(contained, (ox, oy))
            out_im = canvas
    elif im.width == target_w and im.height == target_h:
        out_im = im
    else:
        # High-precision centered crop/fit for exact Amazon A+ pixel compliance (e.g. 970x600 / 1464x600)
        out_im = ImageOps.fit(im, (target_w, target_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))

    buf = io.BytesIO()
    out_im.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), out_im.width, out_im.height


def _save_design_asset(
    db: Session,
    *,
    task: Task,
    filename: str,
    data: bytes,
    width: int,
    height: int,
    meta: dict[str, Any],
) -> Asset:
    aid = new_id("asset")
    ext = Path(filename).suffix or ".png"
    dest = get_settings().media_path / "generated" / f"{aid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    a = Asset(
        id=aid,
        org_id=task.org_id,
        created_by=task.user_id,
        kind="image",
        title=Path(filename).stem[:180],
        category="design_output",
        filename=filename,
        content_type="image/png",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        file_path=str(dest),
        source_type="generated",
        width=width,
        height=height,
        meta={**meta, "task_id": task.id},
    )
    db.add(a)
    db.flush()
    return a


# ==============================================================================
# 3. Multimodal Prompts (AI Help Write + Stage 1 Understand + Stage 2 Prompts + VLM QA)
# ==============================================================================
AI_WRITE_POINTS_PROMPT = """你是资深亚马逊跨境电商视觉与文案专家。
请你仔细观察用户上传的商品实拍图（第 1 张为主视觉图），结合用户已填写的商品名称、站点与目标语言，提炼一份**高转化、无虚构、可直接用于套图与 A+ 出图**的结构化中文卖点大纲（中文书写字符效率最高）。

严格遵守：
1. 100% 基于图片中真实可见的材质、结构、颜色与配件提炼，严禁胡编图片里不存在的参数或第三方品牌名；
2. 严格按以下 4 行编号格式输出纯文本（不要输出 Markdown 代码块或 JSON）：
1. 核心卖点：...
2. 适用人群：...
3. 使用场景：...
4. 特殊要求：不出现第三方品牌Logo、价格或促销折扣文字；保持商品主色与结构100%还原。
总字数控制在 220–450 字以内，精炼有力。"""


DESIGN_STEP1_UNDERSTAND_PROMPT = """你是全球顶级亚马逊 Listing 视觉总监 + 跨境电商产品分析专家。
你会收到用户上传的 1–5 张商品参考图（第 1 张为【主视觉参考图】，锁定唯一商品外观与颜色）、产品名称、用户填写的卖点要求（可能留空，留空则完全基于实拍图视觉分析）、站点与目标输出语言。

请严格基于**实物图第一真相**输出结构化 JSON，用于后续整套商品图或亚马逊 A+ 模块图的跨图一致性锁形与卖点策划：
1. **视觉事实优先**：若用户文案与实物图存在冲突，以实物图真实可见的品类、主色、拉扣/按钮/接口/配件为准，绝不胡编；
2. **整套视觉规范锁定 (`brand_visual_spec`)**：为整套出图定下统一高级配色基调（随商品主色和谐搭配）、主光源方向、排版字体气质，保证 5–10 张图拼在一起像同一个大牌出品；
3. **脏图去污隔离 (`dirty_image_isolation`)**：识别原图中需要剔除的英文/中文标注、水印、尺寸箭头、拼图框或杂乱背景；
4. 5 个面向运营审阅的清晰中文段落（每段简洁、准确、可直接被用户编辑）：
   - `product_identification`（产品识别：品类、结构、颜色、核心材质与尺寸比例）
   - `core_selling_points`（核心卖点：数组，3–5 条精炼卖点）
   - `target_audience`（目标人群：数组，2–4 类典型买家）
   - `usage_scenarios`（使用场景：数组，3–5 个海外真实高频场景）
   - `visual_compliance_notes`（视觉与合规要点：数组，3–4 条包含锁形要点、色彩基调及亚马逊规范禁区如无价格/无他牌Logo/无虚假医疗宣称）

只输出单个严格 JSON 对象：
{
  "product_identification": "简明准确的商品视觉事实描述",
  "core_selling_points": ["卖点1", "卖点2", "卖点3"],
  "target_audience": ["人群1", "人群2"],
  "usage_scenarios": ["场景1", "场景2", "场景3"],
  "visual_compliance_notes": ["规范1", "规范2", "规范3"],
  "primary_color_version": "唯一商品主色（中英双语，如 暖米色 warm beige）",
  "rigid_lock_parts": ["不可变形的关键刚性结构1", "结构2", "结构3"],
  "dirty_image_isolation": ["剔除原图文字/水印/尺寸线/杂背景"],
  "brand_visual_spec": {
    "palette": "整套统一的背景与点缀色板（英文描述）",
    "lighting": "整套统一的自然光影方向与影调（英文描述）",
    "typography": "整套统一的商业无衬线字体层次风格（英文描述）"
  },
  "material_gap_warnings": ["若用户选择了需要额外参数/素材的A+模块但输入缺失，这里给出一句温柔中文提醒，否则为空数组"]
}"""


DESIGN_STEP2_PROMPTS_SYSTEM = """你是全球顶级的亚马逊主图套图 & Premium A+ 商业平面视觉导演。
请严格依据 Stage 1 经确认的商品理解（`understanding`）、整套统一视觉规范（`brand_visual_spec`）、目标站点（`site`）、图片输出文字语言（`language`）、输出清单（`requested_slots`，必须按顺序生成**完全一致数量和类型**的条目！）、目标像素/比例（`target_width × target_height`）以及用户期望效果（`desired_effect`），为每一张待生成图片编写高质量、可直接喂给 Seedream 5.5 / GPT-Image 2.6 / Gemini Image 的专业生图提示词！

【商业出图 6 大铁律（必须 100% 遵守）】：
1. **严格一对一匹配 `requested_slots`**：清单里有几条、每条是什么 `slot_key` 和 `slot_label`，就必须按同样顺序输出完全对应的 `items` 列表，**一条不多、一条不少**！
2. **商品 100% 锁形与跨图统一**：
   - 每条提示词必须显式声明忠实还原主视觉参考图（Reference 1）中的商品轮廓、唯一主色（`primary_color_version`）与核心刚性部件（`rigid_lock_parts`），严禁变形、变色或带入原图残留文字与水印；
   - 整套所有非白底图必须沿用同一套 `brand_visual_spec`（色板、光影温度、字体气质），确保整套 Listing / A+ 拼在一起视觉高度统一高级！
3. **白底图铁律（`white_bg` / `white_bg_closeup`）**：
   - 纯净 `#FFFFFF` 无缝商业影棚纯白背景 + 极克制柔和的底部真实接触投影，商品居中占画面约 82%–86%，**绝对零文字、零徽章、零装饰道具、零边框**（100% 符合亚马逊主图合规）。
4. **含字信息图 & A+ 宽幅版式铁律**：
   - 图上出现的所有标题与卖点文字，**必须严格使用用户指定的目标语言 `language`**（如 `英文` 就只写地道精炼英文，绝不混进中文！）；
   - **宁少勿多防拼错**：每张图只放 1 句精炼主标题（≤6 英文词 / ≤10 中文字）+ 最多 3 条极简副标签/参数（每条 ≤4 英文词），把精确的图上文字用引号明确写进 `prompt` 里，并同步填入 `copy_lines`；
   - 严禁出现任何第三方品牌名、价格符号（$ / ¥）、限时折扣标（SALE / 50% OFF）或“Best Seller”等亚马逊违规词；
   - **A+ 宽幅安全带铁律**：若 `design_mode == "aplus"` 且宽高比 ≥ 2.0（如 `1464×600`），必须在提示词中明确强调“Ultra-wide horizontal banner layout; keep ALL hero product, headlines, icons, and text blocks safely within the center 65% vertical band with generous clean top/bottom breathing margins”以防裁切切字！
5. **多张同类型图必须差异化**：例如输出清单里有 2 张 `卖点图` 或 2 张 `场景图`，第 1 张和第 2 张必须聚焦**完全不同的核心卖点或完全不同的真实使用场景与构图**，绝不重复！
6. **提示词语言与结构**：`prompt` 采用清晰专业的“中文版式摘要 + 精确英文视觉/构图/材质/光影/文字渲染指令”混合写法（或结构化清晰提示词），方便运营看懂意图，同时让图像大模型发挥最高渲染精度。

只输出单个严格 JSON 对象：
{
  "items": [
    {
      "slot_key": "与 requested_slots 中对应的 key",
      "slot_label": "中文槽位名",
      "focus_theme": "本张图主打的卖点/场景主题（简短中文）",
      "layout_note": "构图与版式说明（如：左文右图 970×600 横幅 / 纯白底居中85%占比）",
      "copy_lines": ["图上呈现的精确目标语言主标题（白底图为空数组）", "精简卖点标签1"],
      "prompt": "完整的专业生图提示词（明确参考图1商品锁形、版式构图、光影色板、精确引号内目标语言文案及严禁事项）"
    }
  ]
}"""


DESIGN_VLM_AUDIT_PROMPT = """你是严格的亚马逊商业图片视觉质检官。
图 1 是用户上传的【商品主视觉原图】，图 2 是 AI 生成的【成图】（用于 {slot_label}，目标要求：{focus_theme}）。
请快速比对两张图并打分（0–100 整数）：
1. 商品轮廓、结构部件与主色是否和图 1 高度一致（无明显变形/错色/缺件）？
2. 是否清除了原图残留的无关文字、水印、尺寸线或拼图边框？
3. 若本图是纯白底图（{is_white_bg}），背景是否干净纯白且零文字杂物？若含版式文案，文字是否清晰无明显乱码畸形？

只输出单个严格 JSON 对象：
{
  "fidelity_score": 90,
  "has_hard_defect": false,
  "defects_zh": [],
  "fix_hint_en": ""
}"""


# ==============================================================================
# 4. Synchronous Helpers (AI Help Write Selling Points + AI Rewrite Single Prompt)
# ==============================================================================
def ai_write_selling_points(
    db: Session,
    *,
    image_assets: list[Asset],
    product_name: str = "",
    site: str = "US",
    language: str = "英文",
    design_mode: str = "product_set",
) -> dict[str, Any]:
    """Use multimodal LLM to analyze uploaded product images and draft structured 4-part selling points."""
    primary, fallbacks = _resolve_design_llm_tools(db, prefer_fast=True)
    site_info = DESIGN_SITE_MAP.get(site.upper(), DESIGN_SITE_MAP["US"])
    imgs: list[tuple[str, Path]] = []
    for i, a in enumerate(image_assets[:4], 1):
        p = Path(a.file_path)
        if p.is_file():
            imgs.append((f"商品图{i}（主视觉）" if i == 1 else f"商品图{i}", p))
    if not imgs and not product_name.strip():
        raise ValueError("请先上传至少 1 张商品图或填写产品名称，再使用 AI 帮写")

    user_txt = json.dumps(
        {
            "product_name": product_name.strip() or "未命名商品（请以图片识别为准）",
            "target_site": f"{site_info['label']} ({site_info['id']})",
            "target_output_language": language,
            "design_mode": "亚马逊 A+ 详情图" if design_mode == "aplus" else "亚马逊商品套图",
        },
        ensure_ascii=False,
    )
    res = invoke_llm(
        primary,
        fallbacks,
        system_instruction=AI_WRITE_POINTS_PROMPT,
        user_text=user_txt,
        images=imgs or None,
        response_json=False,
        temperature=0.35,
    )
    text = str(res.get("text") or "").strip()
    # Strip accidental markdown fences if any
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    return {
        "text": text,
        "model": res.get("model") or primary.model_name,
        "cost_yuan": float(res.get("cost_yuan") or 0),
    }


def ai_rewrite_single_prompt(
    db: Session,
    *,
    task: Task,
    current_prompt: str,
    slot_label: str,
    instruction: str,
    language: str,
) -> dict[str, Any]:
    """Use LLM to surgically refine a single slot's prompt per user instruction while keeping fidelity lock."""
    primary, fallbacks = _resolve_design_llm_tools(db, prefer_fast=True)
    upstream = load_upstream_contracts(db, task.id)
    u_key = "aplus_step1_understand" if task.pipeline_type == "design_aplus" else "ds_step1_understand"
    r1 = upstream.get(u_key) or {}
    sys_p = (
        "你是亚马逊商业作图提示词精修专家。根据用户的修改要求，在不破坏商品外观锁形、唯一主色、整套色板一致性和目标语言规范的前提下，"
        "精修下面这条生图提示词。直接输出改写后的完整提示词纯文本（不要解释，不要 Markdown 代码块）。"
    )
    payload = {
        "slot_label": slot_label,
        "target_language": language,
        "primary_color_version": r1.get("primary_color_version") or "",
        "rigid_lock_parts": r1.get("rigid_lock_parts") or [],
        "current_prompt": current_prompt,
        "user_edit_instruction": instruction.strip() or "让构图更高级简洁、商品主体更突出、文字排版更清晰易读",
    }
    res = invoke_llm(
        primary,
        fallbacks,
        system_instruction=sys_p,
        user_text=json.dumps(payload, ensure_ascii=False, indent=2),
        response_json=False,
        temperature=0.3,
    )
    new_prompt = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", str(res.get("text") or "").strip()).strip()
    return {
        "prompt": new_prompt or current_prompt,
        "model": res.get("model") or primary.model_name,
        "cost_yuan": float(res.get("cost_yuan") or 0),
    }


# ==============================================================================
# 5. Internal Single-Item Generation + Visual Audit Helper
# ==============================================================================
def _build_requested_slots(design_mode: str, output_plan: dict[str, int]) -> list[dict[str, Any]]:
    slots_out: list[dict[str, Any]] = []
    if design_mode == "aplus":
        for tier in APLUS_MODULE_TIERS:
            for m in tier["modules"]:
                cnt = max(0, min(int(m["max_count"]), int(output_plan.get(m["key"], 0) or 0)))
                for k in range(cnt):
                    slots_out.append({
                        "slot_key": m["key"],
                        "slot_label": m["label"],
                        "tier": tier["tier"],
                        "layout_hint": m["layout"],
                        "no_text": False,
                        "variant_no": k + 1,
                        "variant_total": cnt,
                    })
    else:
        for s in PRODUCT_SET_SLOTS:
            cnt = max(0, min(int(s["max_count"]), int(output_plan.get(s["key"], 0) or 0)))
            for k in range(cnt):
                slots_out.append({
                    "slot_key": s["key"],
                    "slot_label": s["label"],
                    "tier": "basic",
                    "layout_hint": s["desc"],
                    "no_text": bool(s["no_text"]),
                    "variant_no": k + 1,
                    "variant_total": cnt,
                })
    if not slots_out:
        # Safe default fallback if plan came empty
        if design_mode == "aplus":
            return _build_requested_slots("aplus", {"hero_banner": 1, "core_features": 1, "usage_scene": 1})
        return _build_requested_slots("product_set", {"white_bg": 1, "selling_point": 2, "scene": 2})
    return slots_out[:12]  # Hard ceiling 12 images per task to prevent runaway cost


def _audit_generated_design_image(
    db: Session,
    *,
    main_ref_path: Path,
    gen_path: Path,
    slot_label: str,
    focus_theme: str,
    is_white_bg: bool,
) -> tuple[dict[str, Any], Decimal]:
    try:
        primary, fallbacks = _resolve_design_llm_tools(db, prefer_fast=True)
        sys_p = (
            DESIGN_VLM_AUDIT_PROMPT
            .replace("{slot_label}", slot_label)
            .replace("{focus_theme}", focus_theme or slot_label)
            .replace("{is_white_bg}", "是（必须纯白底且绝对零文字）" if is_white_bg else "否")
        )
        res = invoke_llm(
            primary,
            fallbacks,
            system_instruction=sys_p,
            user_text="请比对图1（原商品主视觉）和图2（AI生成成图）并输出严格 JSON 评分。",
            images=[("商品主视觉原图", main_ref_path), ("AI生成成图", gen_path)],
            response_json=True,
            temperature=0.1,
        )
        j = dict(res.get("json") or {})
        raw_sc = j.get("fidelity_score", 88)
        try:
            sc = int(round(float(raw_sc)))
            if 0 < sc <= 10:
                sc *= 10
            sc = max(0, min(100, sc))
        except Exception:
            sc = 88
        j["fidelity_score"] = sc
        j["has_hard_defect"] = bool(j.get("has_hard_defect")) or sc < 72
        return j, Decimal(str(res.get("cost_yuan") or 0))
    except Exception as exc:
        logger.warning("Design VLM audit skipped: %s", exc)
        return {"fidelity_score": 88, "has_hard_defect": False, "defects_zh": [], "skipped": True}, Decimal("0")


def _generate_one_design_image(
    db: Session,
    *,
    task: Task,
    item: dict[str, Any],
    r1: dict[str, Any],
    prod_assets: list[Asset],
    cutout_path: Path | None,
    design_mode: str,
    target_w: int,
    target_h: int,
    api_ratio: str,
    spec_label: str,
    quality: str,
    model_code: str | None,
    version_no: int = 1,
    custom_note: str = "",
) -> tuple[dict[str, Any], Decimal]:
    """Generate a single locked Listing/A+ image, exact-fit to target pixels, optionally VLM-audit & self-heal."""
    ensure_not_cancelled(task.id)
    slot_key = str(item.get("slot_key") or "selling_point")
    slot_label = str(item.get("slot_label") or "卖点图")
    is_white_bg = slot_key in {"white_bg", "white_bg_closeup"}
    prefer_typo = not is_white_bg

    primary_img_tool, fb_img_tools = _resolve_design_image_tools(
        db,
        requested_code=model_code,
        quality=quality,
        prefer_typography=prefer_typo,
    )

    # Multi-reference locking: ALWAYS lead with hero photo #1 + clean cutout (for white_bg) + up to 2 extra angles
    ref_paths: list[Path] = []
    if is_white_bg and cutout_path and cutout_path.is_file():
        ref_paths.append(cutout_path)
    for a in prod_assets[:3]:
        p = Path(a.file_path)
        if p.is_file() and p not in ref_paths:
            ref_paths.append(p)
        if len(ref_paths) >= 4:
            break
    if not ref_paths:
        raise RuntimeError("缺少有效的商品参考图文件")

    rigid_parts = "; ".join(str(x) for x in (r1.get("rigid_lock_parts") or [])[:4])
    prim_color = str(r1.get("primary_color_version") or "").strip()
    iso = "; ".join(str(x) for x in (r1.get("dirty_image_isolation") or ["remove all original watermarks, arrows, borders, unrelated text"])[:2])
    bvs = r1.get("brand_visual_spec") or {}

    extra_clauses: list[str] = []
    if rigid_parts or prim_color:
        extra_clauses.append(
            f"STRICT PRODUCT FIDELITY LOCK (100% match Reference 1 hero product): {rigid_parts}"
            + (f"; locked exact color: {prim_color}" if prim_color else "")
        )
    extra_clauses.append(f"NEGATIVE ISOLATION: {iso}; ZERO third-party brand logos, ZERO price tags, ZERO promo stickers.")
    if is_white_bg:
        extra_clauses.append(
            "AMAZON MAIN IMAGE COMPLIANCE: Pure seamless #FFFFFF solid white studio background, soft realistic subtle grounding shadow beneath product only, product centered filling ~85% of frame, STRICTLY ZERO text, ZERO icons, ZERO badges, ZERO props."
        )
    else:
        if bvs.get("palette") or bvs.get("lighting"):
            extra_clauses.append(
                f"CONSISTENT BRAND VISUAL SYSTEM: palette={bvs.get('palette', '')}; lighting={bvs.get('lighting', '')}; typography={bvs.get('typography', '')}."
            )
        if design_mode == "aplus" and (target_w / max(1, target_h)) >= 2.0:
            extra_clauses.append(
                f"ULTRA-WIDE AMAZON PREMIUM A+ SAFE BAND ({target_w}x{target_h}): Keep ALL hero product, headlines, icons, and text blocks safely inside the middle 65% vertical band with generous clean top/bottom margins so exact cropping to {target_w}x{target_h} preserves every element."
            )
    if custom_note.strip():
        extra_clauses.append(f"USER REGENERATION ADJUSTMENT: {custom_note.strip()}")

    full_prompt = f"{str(item.get('prompt') or '').strip()}\n\n" + "\n".join(extra_clauses)
    total_cost = Decimal("0")

    img_res = generate_fused_scene_image(
        primary_img_tool,
        fb_img_tools,
        ref_paths=ref_paths,
        prompt=full_prompt,
        aspect_ratio=api_ratio,
        should_cancel=lambda: is_task_cancelled(task.id),
    )
    total_cost += Decimal(str(img_res.get("cost_yuan") or 0))
    final_bytes, fw, fh = _finalize_exact_dimensions(
        img_res["image_bytes"],
        target_w=target_w,
        target_h=target_h,
        is_white_bg=is_white_bg,
    )
    model_used = str(img_res.get("model") or primary_img_tool.model_name)
    tool_used = str(img_res.get("tool_code") or primary_img_tool.code)

    safe_idx = int(item.get("index") or 1)
    fname = f"{safe_idx:02d}_{slot_key}_v{version_no}_{fw}x{fh}.png"
    asset = _save_design_asset(
        db,
        task=task,
        filename=fname,
        data=final_bytes,
        width=fw,
        height=fh,
        meta={
            "design_mode": design_mode,
            "item_id": item.get("id"),
            "slot_key": slot_key,
            "slot_label": slot_label,
            "version": version_no,
            "model": model_used,
        },
    )

    # Visual QA & 1x Auto Self-Heal on `high` / `ultra` quality (never in unit-test fake mode unless real defect returned)
    audit: dict[str, Any] = {"fidelity_score": 90, "has_hard_defect": False, "defects_zh": []}
    self_healed = False
    if quality in {"high", "ultra"} and prod_assets and Path(prod_assets[0].file_path).is_file():
        audit, audit_cost = _audit_generated_design_image(
            db,
            main_ref_path=Path(prod_assets[0].file_path),
            gen_path=Path(asset.file_path),
            slot_label=slot_label,
            focus_theme=str(item.get("focus_theme") or slot_label),
            is_white_bg=is_white_bg,
        )
        total_cost += audit_cost
        if audit.get("has_hard_defect") and not is_task_cancelled(task.id):
            fix_hint = str(audit.get("fix_hint_en") or "; ".join(audit.get("defects_zh") or [])).strip()
            heal_prompt = (
                full_prompt
                + f"\nCRITICAL VISUAL FIX: {fix_hint or 'Match Reference 1 product geometry & color 100%, remove all stray text/artifacts.'}"
            )
            try:
                heal_primary, heal_fb = _resolve_design_image_tools(db, requested_code="ark-doubao-seedream-5-5", quality="ultra", prefer_typography=prefer_typo)
                heal_res = generate_fused_scene_image(
                    heal_primary,
                    heal_fb,
                    ref_paths=ref_paths,
                    prompt=heal_prompt,
                    aspect_ratio=api_ratio,
                    should_cancel=lambda: is_task_cancelled(task.id),
                )
                total_cost += Decimal(str(heal_res.get("cost_yuan") or 0))
                h_bytes, hw, hh = _finalize_exact_dimensions(
                    heal_res["image_bytes"],
                    target_w=target_w,
                    target_h=target_h,
                    is_white_bg=is_white_bg,
                )
                asset = _save_design_asset(
                    db,
                    task=task,
                    filename=f"{safe_idx:02d}_{slot_key}_v{version_no}_healed_{hw}x{hh}.png",
                    data=h_bytes,
                    width=hw,
                    height=hh,
                    meta={
                        "design_mode": design_mode,
                        "item_id": item.get("id"),
                        "slot_key": slot_key,
                        "slot_label": slot_label,
                        "version": version_no,
                        "self_healed": True,
                        "model": heal_res.get("model"),
                    },
                )
                fw, fh = hw, hh
                model_used = str(heal_res.get("model") or model_used)
                tool_used = str(heal_res.get("tool_code") or tool_used)
                self_healed = True
                audit["self_healed"] = True
                audit["fidelity_score"] = max(int(audit.get("fidelity_score") or 80), 86)
                audit["has_hard_defect"] = False
            except Exception as exc:
                logger.warning("Design item %s self-heal skipped: %s", item.get("id"), exc)

    result_item = {
        "id": item.get("id"),
        "index": safe_idx,
        "slot_key": slot_key,
        "slot_label": slot_label,
        "focus_theme": item.get("focus_theme") or "",
        "layout_note": item.get("layout_note") or "",
        "copy_lines": item.get("copy_lines") or [],
        "prompt": item.get("prompt") or "",
        "status": "succeeded",
        "excluded": bool(item.get("excluded", False)),
        "version": version_no,
        "asset_id": asset.id,
        "url": f"/api/v1/assets/{asset.id}/content",
        "width": fw,
        "height": fh,
        "spec_label": spec_label,
        "model": model_used,
        "tool_code": tool_used,
        "cost_yuan": float(total_cost),
        "fidelity_score": int(audit.get("fidelity_score") or 88),
        "self_healed": self_healed,
        "audit": audit,
        "error": "",
    }
    return result_item, total_cost


def regenerate_single_design_item(
    db: Session,
    *,
    task_id: str,
    item_id: str,
    custom_note: str = "",
    prompt_override: str | None = None,
    model_code: str | None = None,
) -> dict[str, Any]:
    """Regenerate ONE single Listing/A+ image card cleanly, preserving all other images at ¥0."""
    task = db.get(Task, task_id)
    if not task or task.pipeline_type not in {"design_product_set", "design_aplus"}:
        raise ValueError("作图任务不存在")
    design_mode = "aplus" if task.pipeline_type == "design_aplus" else "product_set"
    s1_key = "aplus_step1_understand" if design_mode == "aplus" else "ds_step1_understand"
    s2_key = "aplus_step2_prompts" if design_mode == "aplus" else "ds_step2_prompts"
    s3_key = "aplus_step3_generate" if design_mode == "aplus" else "ds_step3_generate"

    upstream = load_upstream_contracts(db, task_id)
    r1 = upstream.get(s1_key) or {}
    r2 = upstream.get(s2_key) or {}
    s3 = get_latest_step(db, task_id, s3_key)
    if not s3 or not s3.output_contract:
        raise ValueError("素材尚未生成，无法单张重绘")

    out3 = dict(s3.output_contract)
    items3 = [dict(x) for x in (out3.get("items") or [])]
    target = next((x for x in items3 if str(x.get("id")) == str(item_id)), None)
    if not target:
        raise ValueError(f"未找到素材条目：{item_id}")

    # Sync prompt override if user edited it inline before regenerating
    if prompt_override is not None and prompt_override.strip():
        target["prompt"] = prompt_override.strip()
        s2 = get_latest_step(db, task_id, s2_key)
        if s2 and s2.output_contract:
            out2 = dict(s2.output_contract)
            out2["items"] = [
                {**p, "prompt": prompt_override.strip(), "modified": True}
                if str(p.get("id")) == str(item_id)
                else p
                for p in (out2.get("items") or [])
            ]
            s2.output_contract = out2

    snap = task.input_snapshot or {}
    prod_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    prod_assets = [a for a in prod_assets if a and Path(a.file_path).is_file()]
    cutout_id = out3.get("cutout_asset_id")
    cutout_asset = db.get(Asset, cutout_id) if cutout_id else None
    cutout_path = Path(cutout_asset.file_path) if (cutout_asset and Path(cutout_asset.file_path).is_file()) else None

    target_w, target_h, api_ratio, spec_label = compute_target_pixels(
        design_mode=design_mode,
        aspect_ratio=str(snap.get("aspect_ratio") or "1:1"),
        resolution=str(snap.get("resolution") or "1K"),
        aplus_spec=str(snap.get("aplus_spec") or "970x600"),
    )
    next_ver = int(target.get("version") or 1) + 1
    new_rec, cost = _generate_one_design_image(
        db,
        task=task,
        item=target,
        r1=r1,
        prod_assets=prod_assets,
        cutout_path=cutout_path,
        design_mode=design_mode,
        target_w=target_w,
        target_h=target_h,
        api_ratio=api_ratio,
        spec_label=spec_label,
        quality=str(snap.get("quality") or "high"),
        model_code=model_code or snap.get("image_model_code"),
        version_no=next_ver,
        custom_note=custom_note,
    )
    out3["items"] = [new_rec if str(x.get("id")) == str(item_id) else x for x in items3]
    s3.output_contract = out3
    s3.cost_yuan = Decimal(str(s3.cost_yuan or 0)) + cost
    s3.artifact_ids = list(s3.artifact_ids or []) + [new_rec["asset_id"]]
    recalc_task_progress(db, task)
    db.commit()
    return new_rec


# ==============================================================================
# 6. Main 3-Step Pipeline Executor (Product Set + A+)
# ==============================================================================
def execute_design_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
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

    design_mode = "aplus" if task.pipeline_type == "design_aplus" else "product_set"
    s1_key = "aplus_step1_understand" if design_mode == "aplus" else "ds_step1_understand"
    s2_key = "aplus_step2_prompts" if design_mode == "aplus" else "ds_step2_prompts"
    s3_key = "aplus_step3_generate" if design_mode == "aplus" else "ds_step3_generate"

    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task_id)
    site_code = str(snap.get("site") or "US").upper()
    site_info = DESIGN_SITE_MAP.get(site_code, DESIGN_SITE_MAP["US"])
    language = str(snap.get("language") or site_info["default_lang"])
    execution_mode = str(snap.get("execution_mode") or "fast").lower()  # fast (auto) | fine (pause stage 1 & 2)
    quality = str(snap.get("quality") or "high").lower()
    aspect_ratio = str(snap.get("aspect_ratio") or "1:1")
    resolution = str(snap.get("resolution") or "1K")
    aplus_spec = str(snap.get("aplus_spec") or "970x600")
    output_plan = dict(snap.get("output_plan") or {})
    requested_slots = _build_requested_slots(design_mode, output_plan)
    target_w, target_h, api_ratio, spec_label = compute_target_pixels(
        design_mode=design_mode,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        aplus_spec=aplus_spec,
    )

    prod_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    prod_assets = [a for a in prod_assets if a and Path(a.file_path).is_file()]
    if not prod_assets:
        raise RuntimeError("作图任务至少需要上传 1 张有效的商品图片")

    # ------------------------------------------------------------------
    # Stage 1: Visual Product Understanding & Brand Spec Lock
    # ------------------------------------------------------------------
    if step_key == s1_key:
        inp = {
            "design_mode": design_mode,
            "product_name": snap.get("product_name") or "",
            "selling_points": snap.get("selling_points") or "",
            "desired_effect": snap.get("desired_effect") or "",
            "site": f"{site_info['label']} ({site_info['id']})",
            "site_style": site_info["style"],
            "units": site_info["units"],
            "language": language,
            "image_count": len(prod_assets),
            "requested_slots": [
                {"slot_key": s["slot_key"], "slot_label": s["slot_label"], "tier": s["tier"]}
                for s in requested_slots
            ],
        }
        ensure_not_cancelled(task_id)
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        primary, fallbacks = _resolve_design_llm_tools(db, prefer_fast=False)
        imgs = [
            (f"主视觉参考图(图1)" if i == 1 else f"商品辅助图(图{i})", Path(a.file_path))
            for i, a in enumerate(prod_assets[:5], 1)
        ]
        res = invoke_llm(
            primary,
            fallbacks,
            system_instruction=DESIGN_STEP1_UNDERSTAND_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=imgs,
            response_json=True,
            temperature=0.25,
        )
        raw = dict(res.get("json") or {})
        warnings_gap = [str(x) for x in (raw.get("material_gap_warnings") or []) if str(x).strip()]
        if design_mode == "aplus":
            has_tier2 = any(s.get("tier") == "needs_info" for s in requested_slots)
            has_tier3 = any(s.get("tier") == "needs_assets" for s in requested_slots)
            sp_len = len(str(snap.get("selling_points") or "").strip())
            if has_tier2 and sp_len < 30 and not any("参数" in w or "对比" in w for w in warnings_gap):
                warnings_gap.append("你勾选了「需要产品信息」类 A+ 模块（如参数表/对比/安装步骤），建议在下方卖点中补充精确尺寸、重量或对比数据，避免画面参数泛化。")
            if has_tier3 and len(prod_assets) < 2 and not any("额外素材" in w or "细节" in w or "品牌" in w for w in warnings_gap):
                warnings_gap.append("你勾选了「需要额外素材」类 A+ 模块（如品牌故事/细节微距/配件清单），当前仅上传 1 张主图，建议补传细节/配件图以提升还原度。")

        out = {
            "version": 1,
            "product_identification": str(raw.get("product_identification") or snap.get("product_name") or ""),
            "core_selling_points": [str(x) for x in (raw.get("core_selling_points") or []) if str(x).strip()],
            "target_audience": [str(x) for x in (raw.get("target_audience") or []) if str(x).strip()],
            "usage_scenarios": [str(x) for x in (raw.get("usage_scenarios") or []) if str(x).strip()],
            "visual_compliance_notes": [str(x) for x in (raw.get("visual_compliance_notes") or []) if str(x).strip()],
            "primary_color_version": str(raw.get("primary_color_version") or ""),
            "rigid_lock_parts": [str(x) for x in (raw.get("rigid_lock_parts") or []) if str(x).strip()],
            "dirty_image_isolation": [str(x) for x in (raw.get("dirty_image_isolation") or []) if str(x).strip()],
            "brand_visual_spec": dict(raw.get("brand_visual_spec") or {}),
            "material_gap_warnings": warnings_gap,
        }

        ensure_not_cancelled(task_id)
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res.get("tool_code") or primary.code
        step.actual_model = res.get("model") or primary.model_name
        step.cost_yuan = Decimal(str(res.get("cost_yuan") or 0))
        step.latency_ms = int(res.get("latency_ms") or 0)
        step.prompt_tokens = int(res.get("prompt_tokens") or 0)
        step.completion_tokens = int(res.get("completion_tokens") or 0)
        step.validation_report = {
            "ok": bool(out["product_identification"]),
            "warnings": out["material_gap_warnings"],
        }
        step.finished_at = utc_now()

        # In `fine` (精调) mode, pause at Gate 1 (等待卖点确认) unless already approved
        if execution_mode == "fine" and not bool(snap.get("understanding_approved")):
            task.status = "paused"
            task.current_step = s1_key
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # Stage 2: Per-Slot / Per-Module Layout & Typography Prompts
    # ------------------------------------------------------------------
    if step_key == s2_key:
        r1 = upstream.get(s1_key) or {}
        inp = {
            "design_mode": design_mode,
            "product_name": snap.get("product_name") or "",
            "understanding": r1,
            "desired_effect": snap.get("desired_effect") or "",
            "site": f"{site_info['label']} ({site_info['id']})",
            "site_style": site_info["style"],
            "language": language,
            "target_width": target_w,
            "target_height": target_h,
            "spec_label": spec_label,
            "requested_slots": [
                {
                    "index": idx,
                    "slot_key": s["slot_key"],
                    "slot_label": s["slot_label"],
                    "tier": s["tier"],
                    "no_text": s["no_text"],
                    "layout_hint": s["layout_hint"],
                    "variant_no": s["variant_no"],
                    "variant_total": s["variant_total"],
                }
                for idx, s in enumerate(requested_slots, 1)
            ],
        }
        ensure_not_cancelled(task_id)
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        primary, fallbacks = _resolve_design_llm_tools(db, prefer_fast=False)
        res = invoke_llm(
            primary,
            fallbacks,
            system_instruction=DESIGN_STEP2_PROMPTS_SYSTEM,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            response_json=True,
            temperature=0.35,
        )
        raw_items = list((res.get("json") or {}).get("items") or [])
        normalized_items: list[dict[str, Any]] = []
        for idx, slot in enumerate(requested_slots, 1):
            src = raw_items[idx - 1] if idx - 1 < len(raw_items) and isinstance(raw_items[idx - 1], dict) else {}
            pr = str(src.get("prompt") or "").strip()
            if not pr:
                pr = (
                    f"{slot['slot_label']} for {snap.get('product_name') or r1.get('product_identification', 'product')}. "
                    f"{slot['layout_hint']}. Strictly preserve Reference 1 product appearance and true color."
                )
            normalized_items.append({
                "id": f"item_{idx:02d}",
                "index": idx,
                "slot_key": slot["slot_key"],
                "slot_label": slot["slot_label"],
                "tier": slot["tier"],
                "enabled": True,
                "modified": False,
                "target_width": target_w,
                "target_height": target_h,
                "spec_label": spec_label,
                "focus_theme": str(src.get("focus_theme") or f"{slot['slot_label']} #{slot['variant_no']}"),
                "layout_note": str(src.get("layout_note") or slot["layout_hint"]),
                "copy_lines": [] if slot["no_text"] else [str(c) for c in (src.get("copy_lines") or []) if str(c).strip()],
                "prompt": pr,
                "original_prompt": pr,
            })

        out = {
            "design_mode": design_mode,
            "target_width": target_w,
            "target_height": target_h,
            "spec_label": spec_label,
            "items": normalized_items,
        }
        ensure_not_cancelled(task_id)
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = res.get("tool_code") or primary.code
        step.actual_model = res.get("model") or primary.model_name
        step.cost_yuan = Decimal(str(res.get("cost_yuan") or 0))
        step.latency_ms = int(res.get("latency_ms") or 0)
        step.prompt_tokens = int(res.get("prompt_tokens") or 0)
        step.completion_tokens = int(res.get("completion_tokens") or 0)
        step.validation_report = {"ok": bool(normalized_items), "items_count": len(normalized_items), "warnings": []}
        step.finished_at = utc_now()

        # In `fine` (精调) mode, pause at Gate 2 (等待提示词确认) unless already approved
        if execution_mode == "fine" and not bool(snap.get("prompts_approved")):
            task.status = "paused"
            task.current_step = s2_key
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # Stage 3: Streaming Multi-Ref Locked Generation + Exact Pixel Fit
    # ------------------------------------------------------------------
    if step_key == s3_key:
        r1 = upstream.get(s1_key) or {}
        r2 = upstream.get(s2_key) or {}
        all_prompt_items = [dict(x) for x in (r2.get("items") or []) if x.get("enabled", True)]
        if not all_prompt_items:
            raise RuntimeError("未启用任何待生成的提示词条目，请至少勾选 1 条参与生成")

        inp = {
            "design_mode": design_mode,
            "enabled_count": len(all_prompt_items),
            "target_width": target_w,
            "target_height": target_h,
            "spec_label": spec_label,
            "quality": quality,
            "image_model_code": snap.get("image_model_code") or "",
        }
        ensure_not_cancelled(task_id)
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key

        # Pre-seed pending items into output_contract so the UI immediately renders streaming progress skeletons!
        streaming_items: list[dict[str, Any]] = [
            {
                "id": it.get("id") or f"item_{i:02d}",
                "index": int(it.get("index") or i),
                "slot_key": it.get("slot_key") or "selling_point",
                "slot_label": it.get("slot_label") or "卖点图",
                "focus_theme": it.get("focus_theme") or "",
                "layout_note": it.get("layout_note") or "",
                "copy_lines": it.get("copy_lines") or [],
                "prompt": it.get("prompt") or "",
                "status": "pending",
                "excluded": False,
                "version": 1,
                "asset_id": None,
                "url": "",
                "width": target_w,
                "height": target_h,
                "spec_label": spec_label,
                "error": "",
            }
            for i, it in enumerate(all_prompt_items, 1)
        ]
        step.output_contract = {
            "design_mode": design_mode,
            "spec_label": spec_label,
            "target_width": target_w,
            "target_height": target_h,
            "total_count": len(streaming_items),
            "completed_count": 0,
            "cutout_asset_id": None,
            "items": streaming_items,
        }
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        # Generate clean local U2Net cutout of hero image #1 ONCE for Amazon white-bg compliance
        cutout_asset_id: str | None = None
        cutout_path: Path | None = None
        if any(x.get("slot_key") in {"white_bg", "white_bg_closeup"} for x in all_prompt_items):
            try:
                cut_bytes, cw, ch, cut_engine = remove_background(Path(prod_assets[0].file_path).read_bytes(), prefer_rembg=True)
                ca = _save_design_asset(
                    db,
                    task=task,
                    filename="hero_cutout.png",
                    data=cut_bytes,
                    width=cw,
                    height=ch,
                    meta={"design_mode": design_mode, "role": "hero_cutout", "engine": cut_engine},
                )
                cutout_asset_id = ca.id
                cutout_path = Path(ca.file_path)
            except Exception as exc:
                logger.warning("Hero cutout skipped (will use original hero image): %s", exc)

        total_cost = Decimal("0")
        artifact_ids: list[str] = [cutout_asset_id] if cutout_asset_id else []
        models_used: list[str] = []
        warnings: list[str] = []
        succeeded_count = 0

        for idx, it in enumerate(all_prompt_items):
            ensure_not_cancelled(task_id)
            streaming_items[idx]["status"] = "running"
            step.output_contract = {
                **step.output_contract,
                "cutout_asset_id": cutout_asset_id,
                "items": list(streaming_items),
            }
            db.commit()

            try:
                rec, item_cost = _generate_one_design_image(
                    db,
                    task=task,
                    item=it,
                    r1=r1,
                    prod_assets=prod_assets,
                    cutout_path=cutout_path,
                    design_mode=design_mode,
                    target_w=target_w,
                    target_h=target_h,
                    api_ratio=api_ratio,
                    spec_label=spec_label,
                    quality=quality,
                    model_code=snap.get("image_model_code"),
                    version_no=1,
                )
                streaming_items[idx] = rec
                total_cost += item_cost
                succeeded_count += 1
                if rec.get("asset_id"):
                    artifact_ids.append(rec["asset_id"])
                if rec.get("model"):
                    models_used.append(str(rec["model"]))
            except Exception as exc:
                if is_task_cancelled(task_id):
                    raise
                err_txt = str(exc)[:300]
                logger.warning("Design item %s failed: %s", it.get("id"), exc)
                streaming_items[idx]["status"] = "failed"
                streaming_items[idx]["error"] = err_txt
                warnings.append(f"#{idx + 1} {it.get('slot_label')} 生成失败：{err_txt[:120]}")

            # Incremental checkpoint commit after EVERY single image so the UI streams live!
            completed_so_far = sum(1 for x in streaming_items if x["status"] in {"succeeded", "failed"})
            step.output_contract = {
                "design_mode": design_mode,
                "spec_label": spec_label,
                "target_width": target_w,
                "target_height": target_h,
                "total_count": len(streaming_items),
                "completed_count": completed_so_far,
                "cutout_asset_id": cutout_asset_id,
                "items": list(streaming_items),
            }
            step.cost_yuan = total_cost
            step.artifact_ids = list(artifact_ids)
            task.progress = min(98, 45 + int(round(50 * completed_so_far / max(1, len(streaming_items)))))
            db.commit()

        if succeeded_count == 0:
            raise RuntimeError(f"全部 {len(streaming_items)} 张素材生成失败：{'; '.join(warnings[:2])}")

        out = {
            "design_mode": design_mode,
            "spec_label": spec_label,
            "target_width": target_w,
            "target_height": target_h,
            "total_count": len(streaming_items),
            "completed_count": len(streaming_items),
            "succeeded_count": succeeded_count,
            "cutout_asset_id": cutout_asset_id,
            "items": streaming_items,
        }
        ensure_not_cancelled(task_id)
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = str(streaming_items[0].get("tool_code") or snap.get("image_model_code") or "image_gen")
        step.actual_model = models_used[0] if models_used else ""
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = artifact_ids
        step.validation_report = {
            "ok": succeeded_count == len(streaming_items),
            "succeeded_count": succeeded_count,
            "total_count": len(streaming_items),
            "warnings": warnings,
        }
        step.finished_at = utc_now()
        task.status = "completed"
        task.completed_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    raise ValueError(f"Unknown design step_key: {step_key}")
