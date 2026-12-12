"""Pipeline A: 图生视频 (场景融图 -> 分镜配音 -> Remotion 4 运镜合成, ZERO AI video model)."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, Task, TaskStep, VideoRecord, new_id, utc_now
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
    ffmpeg_compose_video,
    place_on_safe_canvas,
    probe_video_meta,
    remove_background,
    try_remotion_render,
)
from app.providers.registry import get_default_tool_by_category, get_tool, resolve_step_binding
from app.providers.tts_client import synthesize_tts

logger = logging.getLogger(__name__)

I2V_VISION_PROMPT = """You are a senior cross-border e-commerce visual director & product analyst.
Analyze the uploaded product photos, product name, selling points, and target video duration.
If `scene_count` is `"auto"`, YOU decide the optimal number of fused commercial scenes (`recommended_scene_count`: 1, 2, or 3) AND design each high-converting commercial scene automatically based on product complexity, selling points, and duration:
- 1 scene: simple single-benefit product or tight 10s flash reveal
- 2 scenes: balanced high-converting Hero Reveal + Detail/Texture/Usage Proof (most versatile)
- 3 scenes: multi-benefit or large-ticket lifestyle products (e.g. modular sofa, kitchen appliance, multi-feature gear) needing Hero + Detail + Lifestyle Closing

Output ONE compact JSON object with `target_scenes` containing EXACTLY `recommended_scene_count` items (or the requested integer `scene_count` if specified):
{
  "product_summary": "concise visual description of product shape, material, color, and key structure",
  "category_id": "home_kitchen | electronics_3c | apparel_beauty | outdoor_sports",
  "recommended_scene_count": 2,
  "scene_decision_reason": "简明中文说明为何选择该场景数量与风格方案",
  "visual_anchors": ["3-5 immutable product details that MUST stay identical in fused scenes"],
  "target_scenes": [
    {
      "shot_index": 1,
      "role": "Hook / Hero Reveal",
      "scene_prompt_en": "Detailed photorealistic commercial lifestyle photography prompt placing this exact product naturally into a high-converting scene, keeping product shape/color/details 100% faithful, no text overlay, no watermark, natural window lighting",
      "scene_prompt_zh": "中文场景构图说明"
    },
    {
      "shot_index": 2,
      "role": "Detail & Texture Proof",
      "scene_prompt_en": "...",
      "scene_prompt_zh": "..."
    }
  ]
}
"""

I2V_STORYBOARD_PROMPT = """You are a top Meta Reels / Google PMax / TikTok performance ad director (商业编导脑 + 导演剪辑眼).
Using the fused commercial scene images and product analysis, write a high-converting Remotion 2.5D motion-graphics video storyboard (NO AI video generation; scenes animate with smooth 2.5D Ken Burns dolly-in, parallax pan, and pull-back + crisp product cutout benefit card + CTA end card).

Structure the shots strictly as:
- One visual scene shot (`shot_type`: "ai_video") for EACH fused scene image (`scene_index`: 1..N)
- One 3-bullet feature showcase card (`shot_type`: "motion_card") with crisp on-screen bullets
- One closing CTA end card (`shot_type`: "cta_endcard")

Output ONE compact JSON object:
{
  "brand_name": "Short uppercase brand or product display name (<=22 chars)",
  "category_id": "home_kitchen | electronics_3c | apparel_beauty | outdoor_sports",
  "badge_text": "Short promo badge (e.g. FACTORY DIRECT OFFER / LIMITED DEAL)",
  "hook_strategy": "Why the first 3 seconds stop the scroll",
  "conversion_logic": "Why this sequence drives checkout",
  "full_voiceover": "Complete cohesive voiceover in requested language matching target_duration_sec",
  "shots": [
    {
      "shot_index": 1,
      "shot_type": "ai_video",
      "scene_index": 1,
      "duration_sec": 3.5,
      "headline": "SHORT BOLD HOOK (<=5 words)",
      "subheadline": "Crisp benefit pill (<=6 words)",
      "bullets": [],
      "voiceover_text": "Spoken line for this shot"
    },
    {
      "shot_index": 2,
      "shot_type": "ai_video",
      "scene_index": 2,
      "duration_sec": 3.5,
      "headline": "DETAIL PROOF (<=5 words)",
      "subheadline": "Key feature callout",
      "bullets": [],
      "voiceover_text": "Spoken line for this shot"
    },
    {
      "shot_index": 3,
      "shot_type": "ai_video",
      "scene_index": 3,
      "duration_sec": 3.5,
      "headline": "BUILT FOR DAILY LIFE",
      "subheadline": "Lifestyle upgrade",
      "bullets": [],
      "voiceover_text": "Spoken line for this shot"
    },
    {
      "shot_index": 4,
      "shot_type": "motion_card",
      "scene_index": null,
      "duration_sec": 2.5,
      "headline": "WHY BUYERS SWITCH",
      "subheadline": "",
      "bullets": ["Crisp Benefit 1 (<=36 chars)", "Crisp Benefit 2 (<=36 chars)", "Crisp Benefit 3 (<=36 chars)"],
      "voiceover_text": "Spoken line summarizing top benefits"
    },
    {
      "shot_index": 5,
      "shot_type": "cta_endcard",
      "scene_index": null,
      "duration_sec": 2.0,
      "headline": "UPGRADE TODAY",
      "subheadline": "",
      "bullets": [],
      "cta_text": "Shop Now →",
      "voiceover_text": "Spoken call-to-action closing line"
    }
  ],
  "cta_text": "Shop Now →"
}
"""

VALID_CATEGORIES = {"home_kitchen", "electronics_3c", "apparel_beauty", "outdoor_sports"}
CATEGORY_ACCENTS = {
    "home_kitchen": "#D97706",
    "electronics_3c": "#38BDF8",
    "apparel_beauty": "#E11D48",
    "outdoor_sports": "#F97316",
}


def _condense_ad_bullet(text: str, max_chars: int = 42) -> str:
    """Distill long selling points into crisp on-screen Remotion MotionCard bullets."""
    cleaned = " ".join(str(text or "").strip().split())
    if not cleaned:
        return ""
    for sep in (":", "：", " - ", " — "):
        if sep in cleaned:
            prefix = cleaned.split(sep, 1)[0].strip()
            if 4 <= len(prefix) <= max_chars + 12:
                cleaned = prefix
                break
    if cleaned.isupper() and len(cleaned) > 12:
        cleaned = cleaned.title()
    if len(cleaned) > max_chars:
        cut = cleaned[:max_chars].rsplit(" ", 1)[0].strip(" ,;:-")
        cleaned = cut if len(cut) >= 10 else cleaned[:max_chars].strip()
    return cleaned


def _infer_category_id(raw_cat: str | None, product_text: str) -> str:
    if raw_cat and str(raw_cat).strip() in VALID_CATEGORIES:
        return str(raw_cat).strip()
    low = product_text.lower()
    if any(k in low for k in ("sofa", "沙发", "kitchen", "厨", "家居", "灯", "lamp", "chair", "table", "bed", "pillow", "cup", "mug")):
        return "home_kitchen"
    if any(k in low for k in ("dress", "shoe", "鞋", "裤", "衣", "美妆", "护肤", "serum", "lipstick", "bag", "watch", "fashion")):
        return "apparel_beauty"
    if any(k in low for k in ("camp", "outdoor", "户外", "运动", "sport", "bike", "tent", "hike", "fitness", "yoga")):
        return "outdoor_sports"
    return "electronics_3c"


def _resolve_remotion_template_spec(ratio: str, resolution: str, fps: int = 30) -> dict[str, Any]:
    """Map ratio + resolution to ai_export_ads_video Remotion template dimensions & safeZone."""
    res_low = (resolution or "1080p").lower()
    is_720 = "720" in res_low

    if ratio == "16:9":
        w, h = (1280, 720) if is_720 else (1920, 1080)
        scale = w / 1920.0
        return {
            "template_id": "google_pmax_abcd",
            "width": w,
            "height": h,
            "fps": fps,
            "safe_zone": {
                "top": int(round(48 * scale)),
                "bottom": int(round(96 * scale)),
                "left": int(round(64 * scale)),
                "right": int(round(64 * scale)),
            },
        }
    if ratio == "1:1":
        w, h = (720, 720) if is_720 else (1080, 1080)
        scale = w / 1080.0
        return {
            "template_id": "meta_feed_scrollstop",
            "width": w,
            "height": h,
            "fps": fps,
            "safe_zone": {
                "top": int(round(90 * scale)),
                "bottom": int(round(160 * scale)),
                "left": int(round(52 * scale)),
                "right": int(round(52 * scale)),
            },
        }
    # Default 9:16 vertical (Meta Reels / TikTok / Shorts)
    w, h = (720, 1280) if is_720 else (1080, 1920)
    scale = w / 1080.0
    return {
        "template_id": "meta_reels_direct",
        "width": w,
        "height": h,
        "fps": fps,
        "safe_zone": {
            "top": int(round(250 * scale)),
            "bottom": int(round(520 * scale)),
            "left": int(round(60 * scale)),
            "right": int(round(160 * scale)),
        },
    }


def _extract_fallback_bullets(product_detail: str) -> list[str]:
    parts: list[str] = []
    for line in (product_detail or "").replace("；", "\n").replace(";", "\n").splitlines():
        txt = line.strip().lstrip("-•*0123456789.、 ")
        if not txt or txt.startswith("商品名称："):
            continue
        cond = _condense_ad_bullet(txt)
        if cond and cond not in parts:
            parts.append(cond)
        if len(parts) >= 3:
            break
    return parts or ["Premium Commercial Quality", "Built for Everyday Comfort", "Direct Factory Value"]


def _build_i2v_render_props(
    *,
    task: Task,
    snap: dict[str, Any],
    s1: dict[str, Any],
    s2: dict[str, Any],
    fused_scenes: list[dict[str, Any]],
    cutout_asset_id: str | None,
    raw_fallback_asset_id: str,
    vo_asset_id: str | None,
    vo_duration_ms: int,
    duration_sec: int,
    ratio: str,
    resolution: str,
    internal_api_base: str,
    fps: int = 30,
) -> dict[str, Any]:
    """
    Assemble the exact Remotion 4 `RenderProps` JSON contract consumed by
    `@ai-export-ads/renderer` (`AdVideo` composition), matching `ai_export_ads_video`.
    All visual scene shots use `mediaKind: "image"` (2.5D Ken Burns / Pan / Pull-Back),
    followed by `motion_card` (cutout + 3 bullets) and `cta_endcard` (cutout + CTA).
    """
    from app.core.security import sign_media_token

    base = internal_api_base.rstrip("/")
    asset_url = lambda aid: f"{base}/api/v1/assets/{aid}/content?sig={sign_media_token('asset', aid)}" if aid else None

    tpl = _resolve_remotion_template_spec(ratio, resolution, fps=fps)
    product_name = str(snap.get("product_name") or task.name or "FEATURED PRODUCT").strip()
    product_detail = str(snap.get("product_detail") or "").strip()
    category_id = _infer_category_id(
        s2.get("category_id") or s1.get("category_id"),
        f"{product_name} {product_detail} {s1.get('product_summary', '')}",
    )
    accent = CATEGORY_ACCENTS.get(category_id, "#38BDF8")
    brand_name = str(s2.get("brand_name") or product_name)[:24].strip() or "BRAND"
    cta_text = str(s2.get("cta_text") or "Shop Now →").strip()
    badge_text = str(s2.get("badge_text") or "DIRECT OFFER").strip()

    cutout_url = asset_url(cutout_asset_id) or asset_url(raw_fallback_asset_id)
    vo_url = asset_url(vo_asset_id) if vo_asset_id else None

    sb_shots = [sh for sh in (s2.get("shots") or []) if isinstance(sh, dict)]
    fallback_bullets = _extract_fallback_bullets(product_detail)

    # Separate storyboard shots into visual scenes, motion card, and cta endcard
    scene_sb = [sh for sh in sb_shots if sh.get("shot_type") not in {"motion_card", "cta_endcard"}]
    motion_sb = next((sh for sh in sb_shots if sh.get("shot_type") == "motion_card"), None)
    cta_sb = next((sh for sh in sb_shots if sh.get("shot_type") == "cta_endcard"), None)

    # Aligned with ai_export_ads_video:
    # - 1 fused scene: Shot 1 = AI fused scene + Shot 2 = real product photo macro motion (¥0) + motion_card + cta_endcard (4 shots)
    # - 2 fused scenes: 2 AI fused scenes + motion_card + cta_endcard (4 shots)
    # - 3 fused scenes: 3 AI fused scenes + motion_card + cta_endcard (5 shots)
    visual_entries: list[dict[str, Any]] = list(fused_scenes[:3])
    if len(visual_entries) == 1:
        detail_aid = s1.get("detail_fallback_asset_id") or raw_fallback_asset_id
        visual_entries.append({"scene_index": 2, "asset_id": detail_aid, "role": "Real Product Detail"})

    visual_count = max(1, len(visual_entries))
    total_target_ms = max(8000, int(duration_sec) * 1000)

    # Allocate shot durations matching ai_export_ads_video proportions:
    # For 15s & 3 visual scenes: 3500, 3500, 3500, 2500 (motion_card), 2000 (cta_endcard) = 15000ms
    # For 15s & 2 visual scenes (1-scene or 2-scene plan): 5000, 5000, 2500, 2500 = 15000ms
    card_ms = int(round(total_target_ms * (2.5 / 15.0)))
    cta_ms = int(round(total_target_ms * ((2.0 if visual_count >= 3 else 2.5) / 15.0)))
    scenes_total_ms = max(3000, total_target_ms - card_ms - cta_ms)
    per_scene_ms = int(round(scenes_total_ms / visual_count))

    assembled: list[dict[str, Any]] = []
    for idx, sc in enumerate(visual_entries):
        sb_item = scene_sb[idx] if idx < len(scene_sb) else {}
        sc_url = asset_url(sc.get("asset_id")) or cutout_url
        assembled.append(
            {
                "id": f"shot_scene_{idx + 1}",
                "type": "ai_video",
                "mediaUrl": sc_url,
                "mediaKind": "image",  # Always image -> Remotion 2.5D Ken Burns / Pan / Pull-Back
                "productCutoutUrl": cutout_url,
                "headline": str(sb_item.get("headline") or (product_name.upper()[:24] if idx == 0 else "")).strip(),
                "subheadline": str(sb_item.get("subheadline") or "").strip(),
                "bullets": [],
                "ctaText": None,
                "badgeText": badge_text if idx == 0 else None,
                "duration_ms": per_scene_ms,
                "voiceover_text": str(sb_item.get("voiceover_text") or "").strip(),
            }
        )

    # MotionCard shot (blurred last scene backdrop + crisp transparent product cutout + 3 staggered bullets)
    mc_bullets_raw = (motion_sb or {}).get("bullets") or []
    mc_bullets = [b for b in (_condense_ad_bullet(x) for x in mc_bullets_raw[:3]) if b]
    if not mc_bullets:
        # Also pull bullets from any shot if LLM put them on scene shots
        for sh in sb_shots:
            for b in sh.get("bullets") or []:
                cb = _condense_ad_bullet(b)
                if cb and cb not in mc_bullets:
                    mc_bullets.append(cb)
                if len(mc_bullets) >= 3:
                    break
            if len(mc_bullets) >= 3:
                break
    if not mc_bullets:
        mc_bullets = fallback_bullets

    last_scene_url = asset_url(fused_scenes[-1].get("asset_id")) if fused_scenes else cutout_url
    assembled.append(
        {
            "id": "shot_motion_card",
            "type": "motion_card",
            "mediaUrl": last_scene_url,
            "mediaKind": "image",
            "productCutoutUrl": cutout_url,
            "headline": str((motion_sb or {}).get("headline") or "WHY BUYERS SWITCH").strip(),
            "subheadline": "",
            "bullets": mc_bullets[:3],
            "ctaText": None,
            "badgeText": None,
            "duration_ms": card_ms,
            "voiceover_text": str((motion_sb or {}).get("voiceover_text") or "").strip(),
        }
    )

    # CTA EndCard shot (spotlight + crisp product cutout + brand + pulsing CTA pill)
    assembled.append(
        {
            "id": "shot_cta_endcard",
            "type": "cta_endcard",
            "mediaUrl": None,
            "mediaKind": "image",
            "productCutoutUrl": cutout_url,
            "headline": str((cta_sb or {}).get("headline") or "READY TO UPGRADE?").strip(),
            "subheadline": "",
            "bullets": [],
            "ctaText": str((cta_sb or {}).get("cta_text") or cta_text).strip(),
            "badgeText": badge_text,
            "duration_ms": cta_ms,
            "voiceover_text": str((cta_sb or {}).get("voiceover_text") or "").strip(),
        }
    )

    # Build frame timeline and proportional kinetic captions
    render_shots: list[dict[str, Any]] = []
    captions: list[dict[str, Any]] = []
    cursor_frame = 0
    cursor_ms = 200

    spoken_items = [sh for sh in assembled if sh["voiceover_text"]]
    if not spoken_items and str(s2.get("full_voiceover") or "").strip():
        # Split full_voiceover evenly across shots if per-shot voiceover_text was omitted
        full_vo = str(s2["full_voiceover"]).strip()
        words = full_vo.split()
        if len(words) >= len(assembled):
            chunk = max(1, len(words) // len(assembled))
            for i, sh in enumerate(assembled):
                seg = words[i * chunk :] if i == len(assembled) - 1 else words[i * chunk : (i + 1) * chunk]
                sh["voiceover_text"] = " ".join(seg)
        else:
            assembled[0]["voiceover_text"] = full_vo
        spoken_items = [sh for sh in assembled if sh["voiceover_text"]]

    def _text_weight(txt: str) -> int:
        sp = txt.split()
        return max(len(sp), len(txt) // 3, 1)

    total_weight = sum(_text_weight(sh["voiceover_text"]) for sh in spoken_items) or 1

    for sh in assembled:
        dur_frames = max(30, int(round((sh["duration_ms"] / 1000.0) * fps)))
        render_shots.append(
            {
                "id": sh["id"],
                "type": sh["type"],
                "startFrame": cursor_frame,
                "durationInFrames": dur_frames,
                "mediaUrl": sh["mediaUrl"],
                "mediaKind": sh["mediaKind"],
                "productCutoutUrl": sh["productCutoutUrl"],
                "headline": sh["headline"],
                "subheadline": sh["subheadline"],
                "bullets": sh["bullets"],
                "ctaText": sh["ctaText"],
                "badgeText": sh["badgeText"],
            }
        )
        vo_txt = sh["voiceover_text"]
        if vo_txt:
            if vo_duration_ms > 0:
                seg_ms = int(round((_text_weight(vo_txt) / total_weight) * vo_duration_ms))
            else:
                seg_ms = max(1200, sh["duration_ms"] - 250)
            captions.append(
                {
                    "text": vo_txt,
                    "startMs": cursor_ms,
                    "endMs": cursor_ms + max(900, seg_ms - 120),
                }
            )
            cursor_ms += seg_ms
        cursor_frame += dur_frames

    total_frames = max(fps * 8, cursor_frame)

    raw_cs = snap.get("caption_style") if isinstance(snap.get("caption_style"), dict) else {}
    cs_enabled = bool(raw_cs.get("enabled", True))
    cs_pos = str(raw_cs.get("position") or "bottom_compact").strip()
    if cs_pos not in {"bottom_compact", "bottom_safe", "top"}:
        cs_pos = "bottom_compact"
    caption_style = {"enabled": cs_enabled, "position": cs_pos}

    return {
        "projectId": task.id,
        "templateId": tpl["template_id"],
        "categoryId": category_id,
        "spec": {
            "width": tpl["width"],
            "height": tpl["height"],
            "fps": fps,
            "durationInFrames": total_frames,
            "safeZone": tpl["safe_zone"],
        },
        "brand": {
            "name": brand_name,
            "logoUrl": None,
            "primaryColor": "#0F172A",
            "accentColor": accent,
        },
        "audio": {
            "voiceoverUrl": vo_url,
            "bgmUrl": None,
            "bgmBaseVolume": 0.24,
            "bgmDuckVolume": 0.08,
        },
        "captions": captions,
        "captionStyle": caption_style,
        "shots": render_shots,
        "showSafeZone": False,
    }


def _save_generated_asset(db: Session, *, kind: str, filename: str, content_type: str, data: bytes, meta: dict[str, Any], org_id: str | None = None) -> Asset:
    aid = new_id("asset")
    ext = Path(filename).suffix or (".png" if kind == "image" else ".mp3" if kind == "audio" else ".mp4")
    dest = get_settings().media_path / "generated" / f"{aid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    resolved_org_id = org_id
    resolved_creator_id: str | None = None
    from app.pipelines.contracts import get_current_task_id

    _tid = (meta or {}).get("task_id") if isinstance(meta, dict) else None
    _tid = _tid or get_current_task_id()
    if _tid:
        _t = db.get(Task, _tid)
        if _t:
            if resolved_org_id is None:
                resolved_org_id = _t.org_id
            resolved_creator_id = _t.user_id
    asset = Asset(
        id=aid,
        org_id=resolved_org_id,
        created_by=resolved_creator_id,
        kind=kind,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        file_path=str(dest),
        meta=meta,
    )
    db.add(asset)
    db.flush()
    return asset


def execute_img2vid_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    """
    Execute ONE step of 图生视频 purely from DB contracts (aligned with ai_export_ads_video):
      1. i2v_scene_fusion   : Vision analysis + rembg cutout + Pillow canvas + AI scene fusion (gpt-image-2.6)
      2. i2v_storyboard_tts : Commercial storyboard (gemini-3.8-flash) + Aliyun cosyvoice-v3-flash TTS voiceover
      3. i2v_video_gen      : Remotion 4 (@remotion/renderer + Headless Chromium + FFmpeg H.264/AAC) 2.5D photo-motion composition (NO AI video model!)
    """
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
    params = snap.get("params") or {"resolution": "1080p", "duration": 15, "ratio": "9:16", "language": "英文"}
    duration = int(params.get("duration") or 15)
    ratio = str(params.get("ratio") or "9:16")
    resolution = str(params.get("resolution") or "1080p")
    language = str(params.get("language") or "英文")

    raw_assets = [db.get(Asset, aid) for aid in (snap.get("image_asset_ids") or [])]
    raw_assets = [a for a in raw_assets if a and Path(a.file_path).is_file()]
    if not raw_assets:
        raise RuntimeError("图生视频缺少商品参考图")

    # ------------------------------------------------------------------
    # Step 1: 场景融图 (i2v_scene_fusion)
    # ------------------------------------------------------------------
    if step_key == "i2v_scene_fusion":
        binding = resolve_step_binding(db, "img2vid", "i2v_scene_fusion")
        req_sc = snap.get("scene_count")
        default_sc = max(1, min(3, int(binding.params.get("scene_count", 2))))
        inp = {
            "product_name": snap.get("product_name") or "",
            "product_detail": snap.get("product_detail") or "",
            "scene_style": snap.get("scene_style") or snap.get("creative_requirements") or "",
            "scene_count": max(1, min(3, int(req_sc))) if req_sc is not None else "auto",
            "target_duration_sec": duration,
            "aspect_ratio": ratio,
            "image_asset_ids": [a.id for a in raw_assets],
            "diagnosis_fix_prompt": snap.get("diagnosis_fix_prompt") or "",
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.status = "running"
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        vision_pool = []
        seen_vis: set[str] = set()
        for t in binding.aux_tools.values():
            if t.category == "llm_multimodal" and t.enabled and t.code not in seen_vis:
                vision_pool.append(t)
                seen_vis.add(t.code)
        for fb_code in ("gemini-4-hydrogen", "gemini-3.8-flash-high", "gemini-3.8-flash"):
            if fb_code not in seen_vis:
                t = get_tool(db, fb_code)
                if t and t.enabled and t.api_key:
                    vision_pool.append(t)
                    seen_vis.add(t.code)
        if not vision_pool:
            default_vis = get_default_tool_by_category(db, "llm_multimodal")
            if default_vis:
                vision_pool.append(default_vis)
        if not vision_pool:
            raise RuntimeError("未配置多模态理解模型")
        vision_tool = vision_pool[0]
        vision_fallbacks = vision_pool[1:]

        # 1a. Cutout primary image via rembg / Pillow
        primary_bytes = Path(raw_assets[0].file_path).read_bytes()
        cutout_bytes, cw, ch, cutout_engine = remove_background(primary_bytes, prefer_rembg=True)
        cutout_asset = _save_generated_asset(
            db, kind="image", filename="product_cutout.png", content_type="image/png",
            data=cutout_bytes, meta={"task_id": task_id, "role": "cutout", "engine": cutout_engine, "w": cw, "h": ch},
        )
        canvas_bytes, scw, sch = place_on_safe_canvas(cutout_bytes, aspect_ratio=ratio)
        canvas_asset = _save_generated_asset(
            db, kind="image", filename="safe_canvas.png", content_type="image/png",
            data=canvas_bytes, meta={"task_id": task_id, "role": "safe_canvas", "w": scw, "h": sch},
        )

        # 1b. Vision analysis & target_scenes (1-3 scenes as requested)
        vis_res = invoke_llm(
            vision_tool,
            vision_fallbacks,
            system_instruction=I2V_VISION_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=[(f"商品图{i + 1}", Path(a.file_path)) for i, a in enumerate(raw_assets[:4])],
            response_json=True,
            temperature=0.35,
        )
        vis_json = vis_res["json"]
        total_cost = Decimal(str(vis_res["cost_yuan"]))
        ai_scenes_all = vis_json.get("target_scenes") or []
        if req_sc is not None:
            scene_count = max(1, min(3, int(req_sc)))
        else:
            ai_rec = vis_json.get("recommended_scene_count")
            try:
                scene_count = max(1, min(3, int(ai_rec))) if ai_rec is not None else (max(1, min(3, len(ai_scenes_all))) if ai_scenes_all else default_sc)
            except (TypeError, ValueError):
                scene_count = max(1, min(3, len(ai_scenes_all))) if ai_scenes_all else default_sc
        raw_scene_specs = ai_scenes_all[:scene_count]
        if not raw_scene_specs:
            raw_scene_specs = [
                {"shot_index": 1, "role": "Hero", "scene_prompt_en": f"Commercial lifestyle photo of {inp['product_name']}, natural daylight", "scene_prompt_zh": "自然光主视觉场景"}
            ]

        # 1c. AI Scene Fusion using gpt-image-2.6 / gemini-3.1-flash-image
        ref_paths = [Path(a.file_path) for a in raw_assets[:3]]
        fused_scenes: list[dict[str, Any]] = []
        artifact_ids = [cutout_asset.id, canvas_asset.id]
        for idx, spec in enumerate(raw_scene_specs, 1):
            ensure_not_cancelled(task_id)
            sprompt = str(spec.get("scene_prompt_en") or "").strip()
            if inp["diagnosis_fix_prompt"]:
                sprompt += f"\nFix instruction: {inp['diagnosis_fix_prompt']}"
            img_res = generate_fused_scene_image(
                binding.primary,
                binding.fallbacks,
                ref_paths=ref_paths,
                prompt=sprompt,
                aspect_ratio=ratio,
            )
            scene_asset = _save_generated_asset(
                db,
                kind="image",
                filename=f"fused_scene_{idx}.png",
                content_type=img_res["mime_type"],
                data=img_res["image_bytes"],
                meta={"task_id": task_id, "role": "fused_scene", "shot_index": idx, "model": img_res["model"]},
            )
            total_cost += Decimal(str(img_res["cost_yuan"]))
            artifact_ids.append(scene_asset.id)
            fused_scenes.append({
                "scene_index": idx,
                "role": spec.get("role") or f"Scene {idx}",
                "asset_id": scene_asset.id,
                "url": f"/api/v1/assets/{scene_asset.id}/content",
                "prompt_en": sprompt,
                "prompt_zh": spec.get("scene_prompt_zh") or "",
                "model": img_res["model"],
                "width": img_res["width"],
                "height": img_res["height"],
            })

        detail_fallback_asset_id = raw_assets[1].id if len(raw_assets) > 1 else raw_assets[0].id
        out = {
            "product_summary": vis_json.get("product_summary") or "",
            "category_id": vis_json.get("category_id") or "",
            "visual_anchors": vis_json.get("visual_anchors") or [],
            "scene_count": len(fused_scenes),
            "scene_count_mode": "ai_auto" if req_sc is None else "manual",
            "scene_decision_reason": vis_json.get("scene_decision_reason") or "",
            "detail_fallback_asset_id": detail_fallback_asset_id,
            "cutout_asset_id": cutout_asset.id,
            "cutout_engine": cutout_engine,
            "canvas_asset_id": canvas_asset.id,
            "fused_scenes": fused_scenes,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = f"{vision_tool.model_name} + {binding.primary.model_name}"
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = artifact_ids
        step.validation_report = {"ok": len(fused_scenes) > 0, "warnings": []}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # Step 2: 分镜配音 (i2v_storyboard_tts)
    # ------------------------------------------------------------------
    if step_key == "i2v_storyboard_tts":
        s1 = upstream.get("i2v_scene_fusion") or {}
        fused_scenes = s1.get("fused_scenes") or []
        if not fused_scenes:
            raise RuntimeError("分镜配音缺少上游场景融图契约输出")
        inp = {
            "product_name": snap.get("product_name") or "",
            "product_detail": snap.get("product_detail") or "",
            "creative_requirements": snap.get("creative_requirements") or "",
            "product_summary": s1.get("product_summary") or "",
            "category_id": s1.get("category_id") or "",
            "visual_anchors": s1.get("visual_anchors") or [],
            "fused_scenes": [{"scene_index": sc["scene_index"], "role": sc["role"], "prompt_zh": sc.get("prompt_zh", "")} for sc in fused_scenes],
            "scene_count": len(fused_scenes),
            "visual_shot_count": 3 if len(fused_scenes) >= 3 else 2,
            "target_duration_sec": duration,
            "language": language,
            "diagnosis_fix_prompt": snap.get("diagnosis_fix_prompt") or "",
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        binding = resolve_step_binding(db, "img2vid", "i2v_storyboard_tts")
        sb_res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=I2V_STORYBOARD_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            response_json=True,
            temperature=0.45,
        )
        sb = sb_res["json"]
        total_cost = Decimal(str(sb_res["cost_yuan"]))
        full_vo = str(sb.get("full_voiceover") or "").strip()
        if not full_vo:
            full_vo = " ".join(str(sh.get("voiceover_text") or "").strip() for sh in (sb.get("shots") or []) if isinstance(sh, dict)).strip()

        tts_tool = binding.aux_tools.get("tts") or get_default_tool_by_category(db, "tts")
        vo_asset_id = None
        vo_url = None
        vo_duration_ms = 0
        tts_warning = ""
        lang_code = "zh" if "中" in language or language.lower().startswith("zh") else "en"
        if tts_tool and tts_tool.api_key and full_vo:
            ensure_not_cancelled(task_id)
            try:
                tts_res = synthesize_tts(tts_tool, text=full_vo, language=lang_code, voice=binding.params.get("voice"))
                vo_asset = _save_generated_asset(
                    db, kind="audio", filename="voiceover.mp3", content_type=tts_res["mime_type"],
                    data=tts_res["audio_bytes"], meta={"task_id": task_id, "model": tts_res["model"], "voice": tts_res["voice"]},
                )
                vo_asset_id = vo_asset.id
                vo_url = f"/api/v1/assets/{vo_asset.id}/content"
                vo_duration_ms = tts_res["duration_ms"]
                total_cost += Decimal(str(tts_res["cost_yuan"]))
            except TaskCancelledError:
                raise
            except Exception as exc:
                tts_warning = f"CosyVoice TTS 降级跳过（成片将使用静音字幕运镜渲染）: {exc}"
                logger.warning(tts_warning)
        else:
            tts_warning = "TTS 未配置 API Key 或口播为空，跳过独立配音合成"

        out = {
            "brand_name": sb.get("brand_name") or (snap.get("product_name") or ""),
            "category_id": sb.get("category_id") or s1.get("category_id") or "",
            "badge_text": sb.get("badge_text") or "DIRECT OFFER",
            "hook_strategy": sb.get("hook_strategy") or "",
            "conversion_logic": sb.get("conversion_logic") or "",
            "full_voiceover": full_vo,
            "shots": sb.get("shots") or [],
            "cta_text": sb.get("cta_text") or "Shop Now →",
            "voiceover_asset_id": vo_asset_id,
            "voiceover_url": vo_url,
            "voiceover_duration_ms": vo_duration_ms,
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = binding.primary.code
        step.actual_model = f"{sb_res['model']}" + (f" + {tts_tool.model_name}" if vo_asset_id and tts_tool else "")
        step.cost_yuan = total_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.prompt_tokens = sb_res["prompt_tokens"]
        step.completion_tokens = sb_res["completion_tokens"]
        step.artifact_ids = [vo_asset_id] if vo_asset_id else []
        step.validation_report = {"ok": True, "warnings": [tts_warning] if tts_warning else []}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    # ------------------------------------------------------------------
    # Step 3: 图生视频合成 (i2v_video_gen) — Remotion 4 + Chromium + FFmpeg (ZERO AI video model!)
    # ------------------------------------------------------------------
    if step_key == "i2v_video_gen":
        s1 = upstream.get("i2v_scene_fusion") or {}
        s2 = upstream.get("i2v_storyboard_tts") or {}
        fused_scenes = s1.get("fused_scenes") or []
        if not fused_scenes:
            raise RuntimeError("运镜合成缺少场景融图输出")

        scene_paths: list[Path] = []
        valid_fused_scenes: list[dict[str, Any]] = []
        for sc in fused_scenes:
            a = db.get(Asset, sc.get("asset_id"))
            if a and Path(a.file_path).is_file():
                scene_paths.append(Path(a.file_path))
                valid_fused_scenes.append(sc)
        if not scene_paths:
            scene_paths = [Path(raw_assets[0].file_path)]
            valid_fused_scenes = [{"scene_index": 1, "asset_id": raw_assets[0].id}]

        vo_asset_id = s2.get("voiceover_asset_id")
        vo_path: Path | None = None
        if vo_asset_id:
            vo_a = db.get(Asset, vo_asset_id)
            if vo_a and Path(vo_a.file_path).is_file():
                vo_path = Path(vo_a.file_path)
            else:
                vo_asset_id = None

        settings = get_settings()
        binding = resolve_step_binding(db, "img2vid", "i2v_video_gen")
        fps = int(binding.params.get("fps") or 30)

        render_props = _build_i2v_render_props(
            task=task,
            snap=snap,
            s1=s1,
            s2=s2,
            fused_scenes=valid_fused_scenes,
            cutout_asset_id=s1.get("cutout_asset_id"),
            raw_fallback_asset_id=raw_assets[0].id,
            vo_asset_id=vo_asset_id,
            vo_duration_ms=int(s2.get("voiceover_duration_ms") or 0),
            duration_sec=duration,
            ratio=ratio,
            resolution=resolution,
            internal_api_base=settings.INTERNAL_API_BASE_URL,
            fps=fps,
        )

        inp = {
            "pipeline_mode": "photo_motion",
            "scene_count": len(valid_fused_scenes),
            "voiceover_asset_id": vo_asset_id,
            "duration": duration,
            "ratio": ratio,
            "resolution": resolution,
            "template_id": render_props["templateId"],
            "category_id": render_props["categoryId"],
            "shots_count": len(render_props["shots"]),
            "captions_count": len(render_props["captions"]),
            "caption_style": render_props["captionStyle"],
            "render_props": render_props,
        }
        step.status = "running"
        step.input_contract = inp
        step.started_at = utc_now()
        task.current_step = step_key
        recalc_task_progress(db, task)
        db.commit()

        started = time.monotonic()
        vid_id = new_id("vid")
        final_mp4 = settings.media_path / "videos" / f"{vid_id}.mp4"
        final_mp4.parent.mkdir(parents=True, exist_ok=True)

        # Resolve Remotion 4 renderer URL (primary tool or aux tool or env fallback)
        remotion_tool = (
            binding.primary
            if binding.primary.provider == "local_remotion" or binding.primary.category == "template_render"
            else binding.aux_tools.get("template_render") or binding.aux_tools.get("local-remotion")
        )
        remotion_url = (
            (remotion_tool.base_url if remotion_tool and remotion_tool.enabled else "")
            or settings.REMOTION_RENDERER_URL
            or ""
        ).strip()

        render_engine = "ffmpeg_photo_motion"
        actual_model = "local-ffmpeg (photo-motion fallback)"
        used_tool_code = "local-ffmpeg"
        render_warnings: list[str] = []
        remotion_ok = False
        remotion_meta: dict[str, Any] = {}

        if remotion_url and binding.params.get("render_with_remotion", True):
            rem_res = try_remotion_render(remotion_url, vid_id, render_props)
            if rem_res:
                candidate_paths: list[Path] = []
                if rem_res.get("outputPath"):
                    candidate_paths.append(Path(rem_res["outputPath"]))
                if rem_res.get("relativeKey"):
                    candidate_paths.append(settings.media_path / str(rem_res["relativeKey"]).lstrip("/"))
                rendered_file = next((p for p in candidate_paths if p.is_file()), None)
                if rendered_file:
                    shutil.copyfile(rendered_file, final_mp4)
                    render_engine = "remotion"
                    actual_model = "Remotion 4 (@remotion/renderer) + Headless Chromium + FFmpeg"
                    used_tool_code = remotion_tool.code if remotion_tool else "local-remotion"
                    remotion_ok = True
                    remotion_meta = {
                        "renderJobId": rem_res.get("renderJobId"),
                        "durationMs": rem_res.get("durationMs"),
                        "fps": rem_res.get("fps"),
                        "durationInFrames": rem_res.get("durationInFrames"),
                    }
                else:
                    msg = f"Remotion 返回成功但未找到渲染输出文件: {rem_res.get('outputPath')}，降级至本地 FFmpeg 运镜合成"
                    logger.warning(msg)
                    render_warnings.append(msg)
            else:
                msg = f"Remotion 渲染容器 ({remotion_url}) 暂不可达，已降级为本地 FFmpeg 运镜合成（未使用 AI 视频模型）"
                logger.warning(msg)
                render_warnings.append(msg)

        if not remotion_ok:
            ffmpeg_compose_video(
                clip_paths=scene_paths,
                audio_path=vo_path,
                output_path=final_mp4,
                aspect_ratio=ratio,
                resolution=resolution,
                target_duration_sec=duration,
            )

        meta = probe_video_meta(final_mp4)
        sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
        poster_id = valid_fused_scenes[0]["asset_id"] if valid_fused_scenes else raw_assets[0].id
        step_cost = Decimal("0.0000")

        vid = VideoRecord(
            id=vid_id,
            org_id=task.org_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=f"{duration}s · {resolution} · {ratio} · {language}",
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(final_mp4),
            poster_asset_id=poster_id,
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=actual_model,
            total_cost_yuan=Decimal(str(task.total_cost_yuan or 0)) + step_cost,
        )
        db.add(vid)
        task.final_video_id = vid_id
        task.status = "completed"
        task.completed_at = utc_now()

        out = {
            "实际模型": actual_model,
            "pipeline_mode": "photo_motion",
            "render_engine": render_engine,
            "template_id": render_props["templateId"],
            "category_id": render_props["categoryId"],
            "shots_count": len(render_props["shots"]),
            "remotion_meta": remotion_meta,
            "video_id": vid_id,
            "video_url": f"/api/v1/videos/{vid_id}/content",
            "sha256": sha,
            "size_bytes": meta["size_bytes"],
            "duration_ms": meta["duration_ms"],
        }
        step.status = "succeeded"
        step.output_contract = out
        step.tool_code = used_tool_code
        step.actual_model = actual_model
        step.cost_yuan = step_cost
        step.latency_ms = int((time.monotonic() - started) * 1000)
        step.artifact_ids = [vid_id]
        step.external_task_id = str(remotion_meta.get("renderJobId") or "")
        step.validation_report = {"ok": True, "warnings": render_warnings}
        step.finished_at = utc_now()
        recalc_task_progress(db, task)
        db.commit()
        return out

    raise ValueError(f"Unknown img2vid step_key: {step_key}")
