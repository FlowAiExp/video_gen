"""Automated tests for Sofa Commercial Video Studio (sofa_studio) — strictly isolated."""
from __future__ import annotations

import io
import os
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image


def _make_sample_png() -> bytes:
    im = Image.new("RGB", (360, 640), (225, 218, 206))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_mp4(path: Path, duration_sec: float = 3.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=0x334155:s=360x640:d={duration_sec}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )


def test_qa_gate_and_middle_east_cultural_redline():
    from app.pipelines.sofa_studio import run_sofa_script_qa

    bad_me_script = {
        "master_setting": {
            "lighting_geometry": "Soft daylight from left window",
            "true_color_lock": "Keep warm beige true color",
        },
        "shots": [
            {
                "shot_no": 1,
                "start_sec": 0.0,
                "end_sec": 3.5,
                "visual_physics": "Pouring red wine onto the plush velvet sofa seat cushion while beads roll off cleanly.",
                "retention_reason": "Spill shock stops scrolling",
                "conversion_reason": "Proves stain resistance",
                "voiceover": "Watch red wine roll right off.",
                "caption_short": "Stain-Proof Velvet",
            },
            {
                "shot_no": 2,
                "start_sec": 3.5,
                "end_sec": 10.0,
                "visual_physics": "Steady wide living room shot holding calm for the final 1.5s.",
                "retention_reason": "Room payoff",
                "conversion_reason": "Custom Majlis fit",
                "voiceover": "Tailored to your Majlis.",
                "caption_short": "Custom Majlis Sizing",
            },
        ],
    }
    qa_me = run_sofa_script_qa(
        bad_me_script,
        duration_sec=10,
        market_code="ME",
        language="英文",
        expected_ref_count=2,
    )
    assert qa_me["ok"] is False
    assert any("文化合规红线" in i for i in qa_me["issues"])

    good_me_script = {
        "master_setting": {
            "lighting_geometry": "Single warm golden daylight from arched window on the left",
            "true_color_lock": "Keep warm champagne beige true color without yellow cast",
        },
        "shots": [
            {
                "shot_no": 1,
                "start_sec": 0.0,
                "end_sec": 3.2,
                "visual_physics": "右手从画框右侧伸入，将温热阿拉伯咖啡轻倾在坐垫表面，液滴立即聚成圆珠滑落不渗透，干纸巾一擦干爽无痕。",
                "retention_reason": "温热咖啡泼洒瞬间制造焦虑预期并秒级反转，强停滑",
                "conversion_reason": "打消中东大家庭待客最怕弄脏昂贵沙发的顾虑",
                "voiceover": "Arabic coffee beads right off in seconds.",
                "caption_short": "Zero-Stain Majlis Fabric",
            },
            {
                "shot_no": 2,
                "start_sec": 3.2,
                "end_sec": 10.0,
                "visual_physics": "固定中全景展示挑高大理石客厅中的定制 L 型沙发，最后 1.5 秒保持自然稳态静止定格。",
                "retention_reason": "退回全景建立空间体面感与视觉呼吸",
                "conversion_reason": "展示 Majlis 大宅严丝合缝的定制比例，促成留资",
                "voiceover": "Custom-sized to elevate every gathering.",
                "caption_short": "Bespoke Villa Sizing",
            },
        ],
    }
    qa_ok = run_sofa_script_qa(
        good_me_script,
        duration_sec=10,
        market_code="ME",
        language="英文",
        expected_ref_count=2,
    )
    assert qa_ok["ok"] is True
    assert qa_ok["score"] >= 90

    # Gate 9: Form-factor drift guard (rocking chair cushion MUST block "cloud couch / L型沙发" hallucinations!)
    drifted_cushion_script = {
        "master_setting": {
            "lighting_geometry": "Single soft window light from left",
            "true_color_lock": "Warm beige",
        },
        "master_room_image_prompt": "Warm ivory modular cloud couch in sunlit living room",
        "shots": [
            {
                "shot_no": 1, "start_sec": 0.0, "end_sec": 3.0,
                "visual_physics": "L型云朵沙发全景，女生向后重重砸进宽大座包并展示回弹。",
                "retention_reason": "r", "conversion_reason": "c", "voiceover": "So comfy.", "caption_short": "Cloud Couch",
            },
            {
                "shot_no": 2, "start_sec": 3.0, "end_sec": 10.0,
                "visual_physics": "固定全景展示整套客厅沙发，最后 1.5 秒自然稳态静止定格。",
                "retention_reason": "r", "conversion_reason": "c", "voiceover": "Shop now.", "caption_short": "Shop Now",
            },
        ],
    }
    qa_drift = run_sofa_script_qa(
        drifted_cushion_script,
        duration_sec=10,
        market_code="US",
        language="英文",
        expected_ref_count=2,
        visual_truth={"detected_form_factor": "chair_cushion_attached", "exact_product_name_zh": "米白拉扣系带摇椅坐靠垫"},
    )
    assert qa_drift["ok"] is False
    assert any("视觉真实性防穿帮门禁" in i for i in qa_drift["issues"])


def test_model_aware_compilers_sd25_sd20_magi2():
    from app.pipelines.sofa_studio import SOFA_STUDIO_MARKETS, compile_model_aware_prompt

    brief = {
        "sofa_rigid_lock": {
            "identity_summary": "米白色三座弧形雪尼尔模块化沙发",
            "armrest_and_legs": "低矮圆润宽扶手，隐藏式哑光胡桃木矮脚",
            "cushion_layout": "3 块宽大坐垫 + 3 个饱满靠包",
        },
        "sofa_soft_physics": {
            "fabric_feel": "哑光细腻雪尼尔织物肌理",
            "cushion_rebound": "手掌深压下陷 15% 后缓慢饱满回弹",
        },
    }
    script = {
        "master_setting": {
            "sofa_identity": "米白色三座弧形雪尼尔模块化沙发",
            "true_color_lock": "柔和暖米白，不惨白过曝不发青",
            "scene_anchor": "北美阳光白橡木地板客厅，沙发斜朝画面左前",
            "lighting_geometry": "单一午后自然窗光从左侧大窗斜射入内",
            "character_lock": "仅出镜手部与居家休闲人物，无多余首饰",
        },
        "shots": [
            {
                "shot_no": 1,
                "start_sec": 0.0,
                "end_sec": 3.0,
                "shot_size": "特写",
                "camera_move": "固定机位",
                "visual_physics": "右手从画框右侧伸入，掌心垂直向下深压坐垫中部压出清晰浅坑后抬掌回弹。" * 8,
                "tactile_cue": "坐垫下陷 15% 后 0.8 秒饱满回弹",
                "voiceover": "Feel that cloud-deep bounce.",
                "lip_sync_rule": "画外清晰口播，嘴不入画",
                "sound_design": "柔和织物下陷与回弹微声",
                "cut_transition": "坐垫回弹稳态后干脆硬切",
            }
        ],
    }
    refs = [
        {"role": "锁形干净客厅母版", "allow": "客厅架构与单向自然窗光", "forbid": "不篡改沙发轮廓"},
        {"role": "原商品实拍图1", "allow": "沙发轮廓与雪尼尔纹理", "forbid": "严禁带入水印与白底文字"},
    ]

    c25 = compile_model_aware_prompt(
        family="seedance-2.5", mode="native_multishot", script_data=script, brief_data=brief,
        market=SOFA_STUDIO_MARKETS["US"], ref_manifest=refs, duration_sec=15, ratio="9:16",
        resolution="720p", language="英文", audio_mode="native_vo",
    )
    assert c25["compiler"] == "seedance-2.5-director-physics"
    assert "### 全片设定" in c25["prompt"]
    assert "# 本次参考素材" in c25["prompt"]
    assert "@图片1" in c25["prompt"] and "@图片2" in c25["prompt"]

    c20 = compile_model_aware_prompt(
        family="seedance-2.0", mode="native_multishot", script_data=script, brief_data=brief,
        market=SOFA_STUDIO_MARKETS["US"], ref_manifest=refs, duration_sec=15, ratio="9:16",
        resolution="720p", language="英文", audio_mode="native_vo",
    )
    assert c20["compiler"] == "seedance-2.0-compact"
    assert len(c20["prompt"]) <= 4300

    cmagi = compile_model_aware_prompt(
        family="magi-2", mode="native_multishot", script_data=script, brief_data=brief,
        market=SOFA_STUDIO_MARKETS["EU"], ref_manifest=refs, duration_sec=15, ratio="9:16",
        resolution="1080p", language="英文", audio_mode="native_asmr",
    )
    assert cmagi["compiler"] == "magi-2-1080p-optical"
    assert "1080P" in cmagi["prompt"]


def test_end_to_end_sofa_studio_api_and_pause_resume_upgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_sofa_studio.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("CELERY_ALWAYS_EAGER", "true")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    from app.core.config import reload_settings
    from app.core import database as db_mod

    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    db_mod.init_db()
    with db_mod.session_scope() as db:
        from app.core.seed import seed_all
        seed_all(db)

    from fastapi.testclient import TestClient
    from app.main import app
    from app.pipelines import sofa_studio as ss_mod
    from app.worker.celery_app import celery_app

    celery_app.conf.task_always_eager = True

    # Mock LLM, image fusion, and video generation (zero external spend; real DB, contracts, FFmpeg!)
    sample_png = _make_sample_png()

    def fake_invoke_llm(*args, **kwargs):
        user_text = kwargs.get("user_text") or ""
        if "blind_visual_inspection_task" in user_text:
            return {
                "json": {
                    "detected_form_factor": "full_sofa",
                    "exact_product_name_en": "Warm Cream Curved Modular Chenille Sofa",
                    "exact_product_name_zh": "暖米白弧形雪尼尔模块化沙发",
                    "literal_text_and_dims_in_images": "无",
                    "is_attachment_accessory": False,
                    "sellable_subject_visual": "暖米白三座弧形雪尼尔模块化沙发，低矮圆润扶手",
                    "support_furniture_visual": "无（商品本身为独立落地家具）",
                    "true_color_from_pixels": "Warm oatmeal cream, zero blue cast",
                    "must_exclude_background_objects": "NO second competing sofa",
                    "per_image_observations": [{"slot": 1, "what_is_literally_shown": "正面全景", "dirty_elements": "无"}],
                },
                "cost_yuan": Decimal("0.06"),
                "model": "gemini-3.1-pro-preview",
                "tool_code": "gemini-3.1-pro-preview",
            }
        if "expected_visual_truth" in user_text:
            return {
                "json": {
                    "form_factor_match": True,
                    "structure_and_details_match": True,
                    "no_competing_background_furniture": True,
                    "text_watermark_removed": True,
                    "color_and_lighting_natural": True,
                    "fidelity_score": 96,
                    "defects_found": [],
                    "repair_directive_en": "",
                },
                "cost_yuan": Decimal("0.06"),
                "model": "gemini-3.1-pro-preview",
                "tool_code": "gemini-3.1-pro-preview",
            }
        if '"master_room_image_prompt"' not in user_text:
            return {
                "json": {
                    "asset_triage": [{"slot": 1, "role": "hero_front", "extract_only": "sofa shape", "dirty_pollution_to_block": "watermark"}],
                    "sofa_rigid_lock": {
                        "identity_summary": "Warm cream curved modular chenille sofa",
                        "armrest_and_legs": "Low rounded arms, concealed oak base",
                        "cushion_layout": "3 seat cushions, 3 plush back cushions",
                        "true_color_lock": "Warm oatmeal cream, zero blue cast",
                    },
                    "sofa_soft_physics": {"fabric_feel": "Matte chenille weave", "cushion_rebound": "15% sink-in smooth rebound", "special_mechanism": "Stain-proof"},
                    "custom_variant_plan": {"enabled": True, "variants": ["Oatmeal Cream", "Caramel Chenille"], "custom_cta_angle": "Free swatches"},
                    "commercial_diagnosis": {
                        "scroll_stopper_hook": "1-sec living room fabric swap",
                        "why_this_second_retains": "Instant visual contrast holds thumb",
                        "primary_purchase_barrier": "Fear of color mismatch",
                        "money_shot_proof": "Macro weave + hand press rebound",
                        "why_this_shot_converts": "Tactile proof eliminates online hesitation",
                        "regional_adaptations": ["Bright US oak living room"],
                        "recommended_hook_line": "1-Sec Custom Sofa Swap",
                        "recommended_cta_line": "Order 12 Free Swatches",
                    },
                },
                "cost_yuan": Decimal("0.06"),
                "model": "gemini-3.1-pro-preview",
                "tool_code": "gemini-3.1-pro-preview",
            }
        return {
            "json": {
                "title": "Custom Cloud Sofa US Ad",
                "tiktok_caption": "Custom sizing without the showroom markup #sofa #homedecor",
                "hook_overlay_text": "1-Sec Custom Sofa Swap",
                "cta_card": {"headline": "Order Free Swatches", "subline": "Custom Size & 100+ Fabrics", "badge": "Custom"},
                "master_setting": {
                    "sofa_identity": "Warm cream curved modular chenille sofa",
                    "true_color_lock": "Warm oatmeal cream, zero blue cast",
                    "scene_anchor": "Bright sunlit US oak living room",
                    "lighting_geometry": "Single soft afternoon window daylight from left",
                    "character_lock": "Hands-only tactile demo",
                },
                "master_room_image_prompt": "Editorial US sunlit living room with exact cream sofa, zero people, zero text",
                "custom_variant_image_prompts": [
                    {"variant_name": "Caramel Chenille", "prompt_en": "Same living room, swap sofa fabric to warm caramel chenille, zero people"}
                ],
                "shots": [
                    {
                        "shot_no": 1, "start_sec": 0.0, "end_sec": 3.0, "phase": "hook",
                        "shot_type": "custom_morph", "shot_size": "中全景", "camera_move": "固定机位",
                        "visual_physics": "固定客厅中全景，柔和日光斜照，沙发由米白顺滑切换为焦糖色定制面料后稳态停留。",
                        "tactile_cue": "织物纹理与色泽真实转换", "retention_reason": "同场景瞬间换装制造极强好奇停滑",
                        "conversion_reason": "直观打消定制选色焦虑", "voiceover": "Same room, custom fabric in one second.",
                        "lip_sync_rule": "画外清晰口播，嘴不入画", "caption_short": "100+ Custom Fabrics",
                        "sound_design": "轻柔自然室音", "cut_transition": "配色稳态后硬切",
                        "recommended_model_family": "seedance-2.5", "model_reason": "复杂状态切换最稳",
                        "keyframe_prompt_en": "Locked US living room wide shot",
                    },
                    {
                        "shot_no": 2, "start_sec": 3.0, "end_sec": 10.0, "phase": "desire_cta",
                        "shot_type": "editorial_space", "shot_size": "中景", "camera_move": "固定机位",
                        "visual_physics": "右手从画框右侧伸入深按坐垫压出浅坑并抬掌饱满回弹，随后镜头最后 1.5 秒保持客厅全景自然稳态静止定格。",
                        "tactile_cue": "坐垫下陷 15% 后迅速回弹", "retention_reason": "物理按压回弹维持观看粘性",
                        "conversion_reason": "证明定制款同样坐感扎实并引导领色卡", "voiceover": "Order twelve free swatches today.",
                        "lip_sync_rule": "画外清晰口播，嘴不入画", "caption_short": "Free Swatch Kit",
                        "sound_design": "柔和坐垫回弹微音", "cut_transition": "稳态收束至片尾",
                        "recommended_model_family": "magi-2", "model_reason": "1080P 细节锐利",
                        "keyframe_prompt_en": "Medium shot sunlit living room sofa",
                    },
                ],
            },
            "cost_yuan": Decimal("0.06"),
            "model": "gemini-3.1-pro-preview",
            "tool_code": "gemini-3.1-pro-preview",
        }

    def fake_fused_img(*args, **kwargs):
        return {
            "tool_code": "gpt-image-2.6",
            "model": "gpt-image-2.6",
            "image_bytes": sample_png,
            "mime_type": "image/png",
            "width": 360,
            "height": 640,
            "cost_yuan": Decimal("0.15"),
            "latency_ms": 120,
        }

    class FakeVideoClient:
        def generate_video(self, db, *, output_path: Path, duration: int = 10, resolution: str = "720p", **kwargs):
            _make_sample_mp4(output_path, duration_sec=min(4.0, float(duration)))
            return {
                "model": kwargs.get("requested_model_id") or "yy-v-z02g",
                "family": "seedance-2.5",
                "resolution": resolution,
                "task_id": "mock_vid_001",
                "output_path": str(output_path),
                "cost_yuan": Decimal("3.50"),
                "latency_ms": 400,
            }

    monkeypatch.setattr(ss_mod, "invoke_llm", fake_invoke_llm)
    monkeypatch.setattr(ss_mod, "generate_fused_scene_image", fake_fused_img)
    monkeypatch.setattr(ss_mod, "build_video_client", lambda tool: FakeVideoClient())

    with TestClient(app) as client:
        # 1. Page & Catalog
        r_page = client.get("/sofa-studio")
        assert r_page.status_code == 200 and "Sofa Studio" in r_page.text

        r_cat = client.get("/api/v1/sofa-studio/catalog")
        assert r_cat.status_code == 200
        assert len(r_cat.json()["markets"]) == 8
        assert len(r_cat.json()["playbooks"]) == 6

        # 2. Upload sofa photo
        r_up = client.post(
            "/api/v1/uploads",
            files={"file": ("sofa.png", sample_png, "image/png")},
            data={"title": "Test Sofa", "category": "sofa_studio"},
        )
        assert r_up.status_code == 200
        aid = r_up.json()["id"]

        # 3. 15s Preflight Director Plan
        base_payload = {
            "product_name": "Cloud Bespoke Sofa",
            "sofa_type": "made_to_order",
            "selling_points": "Stain-proof chenille, custom sizing, free swatch kit",
            "image_asset_ids": [aid],
            "target_region": "US",
            "playbook_id": "custom_transform_magic",
            "model_strategy": "flagship_sd25",
            "params": {"duration": 10, "ratio": "9:16", "resolution": "720p", "language": "英文"},
            "pause_for_anchor_review": True,
        }
        r_pre = client.post("/api/v1/sofa-studio/preview-plan", json=base_payload)
        assert r_pre.status_code == 200, r_pre.text
        pre = r_pre.json()
        assert pre["qa_report"]["ok"] is True
        assert pre["compiled_prompt_preview"]["compiler"] == "seedance-2.5-director-physics"

        # 4. Create Task with preflight reuse + pause_for_anchor_review=True -> pauses cleanly at step3!
        task_payload = {**base_payload, "preflight_brief": pre["brief"], "preflight_script": pre["script"]}
        r_create = client.post("/api/v1/sofa-studio/tasks", json=task_payload)
        assert r_create.status_code == 200
        t_id = r_create.json()["id"]

        r_get = client.get(f"/api/v1/sofa-studio/tasks/{t_id}")
        t_data = r_get.json()
        assert t_data["status"] == "paused"
        step1 = next(s for s in t_data["steps"] if s["step_key"] == "sofa_step1_brief_diagnose")
        assert step1["cost_yuan"] == 0.0  # Reused preflight at zero extra LLM cost!

        # 5. Redraw master anchor while paused
        r_rd = client.post(
            f"/api/v1/sofa-studio/tasks/{t_id}/redraw-anchor",
            json={"target": "master", "feedback": "Make sunlight warmer"},
        )
        assert r_rd.status_code == 200 and r_rd.json()["ok"] is True

        # 6. Approve anchors -> finishes Step 4 (Video) & Step 5 (FFmpeg Master Pack) -> completed!
        r_app = client.post(f"/api/v1/sofa-studio/tasks/{t_id}/approve-anchors", json={"note": "LGTM"})
        assert r_app.status_code == 200
        t_done = client.get(f"/api/v1/sofa-studio/tasks/{t_id}").json()
        assert t_done["status"] == "completed"
        assert t_done["video"] is not None
        assert t_done["video"]["stream_url"].startswith("/api/v1/videos/")

        # 7. Lossless model upgrade rerun (Steps 1-3 copied at 0 cost -> v2 completed!)
        r_sw = client.post(
            f"/api/v1/sofa-studio/tasks/{t_id}/switch-model-rerun",
            json={"model_strategy": "luxury_magi2_1080p"},
        )
        assert r_sw.status_code == 200
        v2_id = r_sw.json()["id"]
        v2 = client.get(f"/api/v1/sofa-studio/tasks/{v2_id}").json()
        assert v2["version"] == 2
        assert v2["status"] == "completed"

        # 8. 3-Hook A/B Remix Matrix
        r_rm = client.post(f"/api/v1/sofa-studio/tasks/{t_id}/remix-hooks")
        assert r_rm.status_code == 200
        assert len(r_rm.json()["items"]) == 3


def test_paused_yy_routes_filtered_and_rerouted():
    """Verify routes with status='available' but paused meta.note are filtered out AND auto-rerouted at runtime."""
    from decimal import Decimal
    from types import SimpleNamespace
    from app.core.database import SessionLocal
    from app.models.entities import YYModelCatalog
    from app.pipelines.sofa_studio import (
        _collect_live_video_models,
        _is_yy_model_healthy,
        _select_video_tool,
        resolve_sofa_model_plan,
    )
    from app.providers.registry import ResolvedTool

    # 1. Pure unit check on _is_yy_model_healthy
    assert _is_yy_model_healthy(SimpleNamespace(status="available", meta={"note": ""})) is True
    assert _is_yy_model_healthy(SimpleNamespace(status="available", meta={"note": "仅 1080P；不跟随本地 720P 锁定"})) is True
    assert _is_yy_model_healthy(SimpleNamespace(status="available", meta={"note": "该模型暂停服务，请稍后再试或选择其它可用模型"})) is False
    assert _is_yy_model_healthy(SimpleNamespace(status="available", meta={"note": "Model temporarily under maintenance"})) is False
    assert _is_yy_model_healthy(SimpleNamespace(status="unavailable", meta={"note": ""})) is False

    # 2. DB-level catalog filter + runtime _select_video_tool reroute
    db = SessionLocal()
    try:
        # Insert a paused-note route (cheaper) and a healthy route (same family)
        for row in (
            YYModelCatalog(
                variant_id="yy-test-paused-sd20",
                label="Paused SD2.0",
                family="seedance-2.0",
                status="available",
                price_yuan=Decimal("1.10"),
                resolution="720p",
                max_prompt_chars=10000,
                max_images=9,
                max_audios=3,
                durations=[5, 10, 15],
                ratios=["9:16"],
                meta={"note": "该模型暂停服务，请稍后再试或选择其它可用模型"},
            ),
            YYModelCatalog(
                variant_id="yy-test-live-sd20",
                label="Live SD2.0",
                family="seedance-2.0",
                status="available",
                price_yuan=Decimal("2.00"),
                resolution="720p",
                max_prompt_chars=4000,
                max_images=9,
                max_audios=3,
                durations=[5, 10, 15],
                ratios=["9:16"],
                meta={"note": ""},
            ),
        ):
            db.merge(row)
        db.commit()

        live_ids = {m["id"] for m in _collect_live_video_models(db)}
        assert "yy-test-paused-sd20" not in live_ids
        assert "yy-test-live-sd20" in live_ids

        plan = resolve_sofa_model_plan(db, strategy_id="fast_test_sd20", explicit_video_model_id="yy-test-paused-sd20")
        assert plan["primary_model"]["id"] != "yy-test-paused-sd20"

        dummy_fallback = SimpleNamespace(
            code="yingyue-video",
            name="Yingyue",
            category="video_gen",
            provider="yingyue",
            enabled=True,
        )
        _tool, chosen_mid, use_router = _select_video_tool(db, "yy-test-paused-sd20", dummy_fallback, preferred_family="seedance-2.0")
        assert chosen_mid != "yy-test-paused-sd20"
        assert chosen_mid in live_ids
        assert use_router is False
    finally:
        for vid in ("yy-test-paused-sd20", "yy-test-live-sd20"):
            existing = db.get(YYModelCatalog, vid)
            if existing:
                db.delete(existing)
        db.commit()
        db.close()


def test_v4_dynamic_scene_engine_guards_and_prompt_builder():
    """Unit-test all 4 B-track architectural mechanisms: hygiene gate, topology lock, view-anchored QA 11-13, orthogonal framing."""
    from types import SimpleNamespace
    from pathlib import Path
    from app.pipelines.sofa_studio import SOFA_STUDIO_MARKETS
    from app.pipelines.sofa_studio_v4_engine import (
        apply_v4_video_stability_guard,
        build_v4_master_anchor_prompt,
        filter_v4_clean_video_refs,
        run_v4_extra_script_qa,
    )

    brief_outdoor = {
        "visual_truth": {
            "detected_form_factor": "chair_cushion_attached",
            "exact_product_name_en": "Tufted Tie-On Patio Rocking Chair Cushion",
            "support_furniture_visual": "Dark walnut outdoor wooden rocking chair",
            "environment_affinity": "semi_outdoor_porch_balcony",
            "dynamic_bg_elements_en": "covered warm cedar porch decking, white timber porch railing, softly blurred sunlit yard",
            "dynamic_forbidden_furniture_en": "NO extra patio chairs, NO outdoor sectional sofa, NO dining table, NO umbrella",
            "topology_contract": {
                "front_visible_parts": ["腰部折弯处左右各1对系带（共2处），靠背顶部严禁多画系带"],
                "hidden_rear_or_bottom_parts": [
                    {"part": "靠背背面横向褶皱弹性带", "location": "靠背背面", "front_invisible": True},
                    {"part": "坐垫底部灰色防滑颗粒面料", "location": "坐垫底面", "front_invisible": True},
                ],
                "exact_attachment_count_rule_en": "ONLY 1 pair of side ties at waist crease on each side; ZERO ties at backrest top; rear elastic band is 100% INVISIBLE from front.",
            },
            "per_image_observations": [
                {
                    "slot": 1,
                    "what_is_literally_shown": "垫子背面平铺及三个圆形局部放大图",
                    "dirty_elements": "大字标题、箭头、三个圆形放大插图",
                    "image_hygiene_class": "dirty_infographic_collage",
                    "safe_for_video_ref": False,
                },
                {
                    "slot": 2,
                    "what_is_literally_shown": "垫子正面L型立体展示",
                    "dirty_elements": "无",
                    "image_hygiene_class": "clean_standalone_front",
                    "safe_for_video_ref": True,
                },
            ],
        },
        "asset_triage": [
            {"slot": 1, "role": "fabric_macro", "extract_only": "防滑底", "dirty_pollution_to_block": "三个圆形局部放大图"},
            {"slot": 2, "role": "hero_front", "extract_only": "正面拉扣形态", "dirty_pollution_to_block": "白底"},
        ],
        "sofa_rigid_lock": {"true_color_lock": "Beige cream matte outdoor weave"},
        "scene_strategy_v4": {
            "environment_affinity": "semi_outdoor_porch_balcony",
            "dynamic_bg_elements_en": "covered warm cedar porch decking, white timber porch railing, softly blurred sunlit yard",
            "dynamic_forbidden_furniture_en": "NO extra patio chairs, NO outdoor sectional sofa, NO dining table, NO umbrella",
        },
    }

    # 1. Mechanism 1: Reference Hygiene Gate blocks dirty infographic collage (slot 1) and keeps clean front photo (slot 2)
    fake_assets = [
        (SimpleNamespace(id="a1", filename="WechatIMG88.jpg"), Path("/tmp/a1.jpg")),
        (SimpleNamespace(id="a2", filename="WechatIMG89.jpg"), Path("/tmp/a2.jpg")),
    ]
    kept, blocked = filter_v4_clean_video_refs(fake_assets, brief_outdoor)
    assert len(blocked) == 1 and blocked[0]["slot"] == 1
    assert len(kept) == 1 and kept[0][0] == 2

    # 2. Mechanism 2: Dynamic anchor prompt includes exact topology + front-invisible parts and ZERO hardcoded indoor room
    script_bad = {
        "master_setting": {"character_lock": "年轻女性，仅展示局部，不露脸"},
        "master_room_image_prompt": "A beige tufted cushion tied onto a dark walnut wooden rocking chair on a covered American wooden porch.",
        "shots": [
            {
                "shot_no": 1, "start_sec": 0.0, "end_sec": 3.5, "shot_type": "macro_texture",
                "visual_physics": "手掀起垫子底部防滑颗粒，再快速把背部弹力带套在椅背上，最后把侧边系带绑在椅背立柱下端。",
                "lip_sync_rule": "脸在画外，嘴不入画，画外清晰口播",
            },
            {
                "shot_no": 2, "start_sec": 3.5, "end_sec": 7.5, "shot_type": "human_sit",
                "visual_physics": "年轻女性落座，镜头只拍颈部以下不露脸。",
                "lip_sync_rule": "脸朝镜头，嘴随词段开合",
            },
        ],
    }
    anchor_p = build_v4_master_anchor_prompt(
        script_data=script_bad,
        brief_data=brief_outdoor,
        market=SOFA_STUDIO_MARKETS["US"],
        room_asset_provided=False,
    )
    assert "covered warm cedar porch decking" in anchor_p
    assert "NO extra patio chairs" in anchor_p
    assert "EXACT TOPOLOGY & ATTACHMENT COUNT LOCK" in anchor_p
    assert "FRONT-INVISIBLE PARTS" in anchor_p
    assert "plain woven rug" not in anchor_p

    # 3. Mechanism 3 & 4: QA Gates 11 (no fake lip-sync + no headless torso), 12 (no indoor revert), 13 (no rear flip / 3-surface overload)
    iss, _ = run_v4_extra_script_qa(
        script_bad,
        snap={"human_presence": "hands_and_sit"},
        visual_truth=brief_outdoor["visual_truth"],
    )
    assert any("正交人像门禁11" in x and "截头" in x for x in iss)
    assert any("正交人像门禁11" in x and "对口型" in x for x in iss)
    assert any("可视视角门禁13" in x for x in iss)
    assert any("单镜单面门禁13" in x for x in iss)

    bad_revert = {
        "master_setting": {"character_lock": "完整自然入镜微笑，全程闭嘴"},
        "master_room_image_prompt": "Rocking chair cushion inside an American nursery room with white oak floor",
        "shots": [{"shot_no": 1, "start_sec": 0.0, "end_sec": 3.0, "visual_physics": "正面手压垫子回弹", "lip_sync_rule": "脸在画外，嘴不入画，画外清晰口播"}],
    }
    iss2, _ = run_v4_extra_script_qa(
        bad_revert,
        snap={"human_presence": "hands_and_sit"},
        visual_truth=brief_outdoor["visual_truth"],
    )
    assert any("动态场景门禁12" in x for x in iss2)

    # Gate 12 MUST NOT false-positive on negative exclusion phrases like "NO indoor living room sofas"
    good_neg_clause = {
        "master_setting": {"character_lock": "完整自然入镜微笑，全程闭嘴"},
        "master_room_image_prompt": "Rocking chair cushion on a covered wooden porch, NO indoor living room sofas, ZERO bedroom clutter.",
        "shots": [{"shot_no": 1, "start_sec": 0.0, "end_sec": 3.0, "visual_physics": "正面手压垫子回弹", "lip_sync_rule": "脸在画外，嘴不入画，画外清晰口播"}],
    }
    iss_ok, _ = run_v4_extra_script_qa(
        good_neg_clause,
        snap={"human_presence": "hands_and_sit"},
        visual_truth=brief_outdoor["visual_truth"],
    )
    assert not any("动态场景门禁12" in x for x in iss_ok)

    # 10-point score normalization guard
    from app.pipelines.sofa_studio_v4_engine import _norm_score_100
    assert _norm_score_100(7) == 70
    assert _norm_score_100(8.5) == 85
    assert _norm_score_100(92) == 92

    # 4. Step 4 stability guard appends outdoor + topology + natural-silent-face guards within max_prompt_chars
    big_compiled = {"compiler": "seedance-2.0-compact", "prompt": ("镜头描述\n" * 900), "char_count": 4500}
    guarded = apply_v4_video_stability_guard(
        big_compiled,
        snap={"human_presence": "hands_and_sit"},
        brief_data=brief_outdoor,
        max_prompt_chars=4000,
    )
    assert guarded["v4_guards_applied"] == 3
    assert "V4户外稳态护栏" in guarded["prompt"]
    assert "V4拓扑防反穿护栏" in guarded["prompt"]
    assert "V4自然人像与防假嘴护栏" in guarded["prompt"]
    assert len(guarded["prompt"]) <= 3950


def test_ab_compare_dual_track_api_and_summary(monkeypatch, tmp_path):
    """End-to-end A/B compare test: dispatches A (stable_v3) + B (dynamic_attr_v4) side-by-side and checks /ab-compare & /ab-summary."""
    db_file = tmp_path / "test_sofa_ab.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("CELERY_ALWAYS_EAGER", "true")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    from decimal import Decimal
    from app.core.config import reload_settings
    from app.core import database as db_mod

    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    db_mod.init_db()
    with db_mod.session_scope() as db:
        from app.core.seed import seed_all
        seed_all(db)

    from fastapi.testclient import TestClient
    from app.main import app
    import app.pipelines.sofa_studio as ss_mod
    import app.pipelines.sofa_studio_v4_engine as v4_mod
    from app.worker.celery_app import celery_app

    celery_app.conf.task_always_eager = True

    sample_png = _make_sample_png()

    def fake_llm_dual(*args, **kwargs):
        user_text = kwargs.get("user_text", "")
        if "blind_visual_inspection_task" in user_text:
            base_vt = {
                "detected_form_factor": "chair_cushion_attached",
                "exact_product_name_en": "Tufted Tie-On Porch Rocking Chair Cushion",
                "exact_product_name_zh": "米白拉扣系带摇椅坐靠垫",
                "literal_text_and_dims_in_images": "Suitable for Adirondack Chair, Rocking Chair, Patio Chair",
                "is_attachment_accessory": True,
                "sellable_subject_visual": "4英寸厚米白拉扣坐靠一体垫，带防滑颗粒底和侧面系带",
                "support_furniture_visual": "深胡桃木摇椅",
                "true_color_from_pixels": "Warm beige cream matte",
                "must_exclude_background_objects": "NO extra patio chairs, NO background sofas",
                "per_image_observations": [
                    {
                        "slot": 1,
                        "what_is_literally_shown": "垫子背面平铺及三个圆形局部放大图",
                        "dirty_elements": "三个圆形局部放大图、英文字母、箭头",
                        "image_hygiene_class": "dirty_infographic_collage",
                        "safe_for_video_ref": False,
                    },
                    {
                        "slot": 2,
                        "what_is_literally_shown": "摇椅垫正面立体实拍",
                        "dirty_elements": "无",
                        "image_hygiene_class": "clean_standalone_front",
                        "safe_for_video_ref": True,
                    },
                ],
                "topology_contract": {
                    "front_visible_parts": ["仅腰部折弯处左右各1对系带（共2处），靠背顶部严禁多画系带"],
                    "hidden_rear_or_bottom_parts": [
                        {"part": "靠背背面横向褶皱弹性带", "location": "靠背背面", "front_invisible": True},
                    ],
                    "exact_attachment_count_rule_en": "ONLY 1 pair of side ties at waist crease; ZERO ties at top; rear elastic band invisible from front.",
                },
            }
            if "environment_affinity" in user_text:
                base_vt.update({
                    "environment_affinity": "semi_outdoor_porch_balcony",
                    "environment_affinity_reason_zh": "图片注明适用 Patio / Adirondack / Rocking Chair，适合美式阳光木质前廊",
                    "is_dual_scene_product": True,
                    "secondary_environment_affinity": "indoor_nook_nursery",
                    "material_weather_class": "outdoor_weather_resistant",
                    "recommended_persona_zh": "北美休闲居家女性，仅手部与颈下入画",
                    "dynamic_bg_elements_en": "covered warm cedar wood porch decking, white porch railing, blurred sunlit garden",
                    "dynamic_forbidden_furniture_en": "NO extra patio chairs, NO outdoor sectional sofa, NO dining table",
                })
            return {"json": base_vt, "cost_yuan": Decimal("0.06"), "model": "gemini-3.1-pro-preview", "tool_code": "gemini-3.1-pro-preview"}

        if "expected_visual_truth" in user_text:
            is_v4_audit = "scene_attribute_match" in user_text
            audit_json = {
                "form_factor_match": True,
                "structure_and_details_match": True,
                "no_competing_background_furniture": True,
                "text_watermark_removed": True,
                "color_and_lighting_natural": True,
                "fidelity_score": 93 if is_v4_audit else 88,
                "defects_found": [],
                "repair_directive_en": "",
            }
            if is_v4_audit:
                audit_json["scene_attribute_match"] = True
                audit_json["topology_and_visibility_match"] = True
                audit_json["scene_match_score"] = 95
            return {"json": audit_json, "cost_yuan": Decimal("0.06"), "model": "gemini-3.1-pro-preview", "tool_code": "gemini-3.1-pro-preview"}

        if '"master_room_image_prompt"' not in user_text:
            res_json = {
                "visual_form_conflict": {"has_conflict": False, "user_form_claimed": "摇椅垫", "actual_visual_truth": "米白拉扣摇椅垫", "resolution_note": "一致"},
                "asset_triage": [{"slot": 1, "role": "hero_front", "extract_only": "垫子与摇椅", "dirty_pollution_to_block": "无"}],
                "sofa_rigid_lock": {"identity_summary": "米白拉扣摇椅垫", "armrest_and_legs": "绑定在深胡桃木摇椅", "cushion_layout": "4英寸拉扣", "true_color_lock": "Warm beige"},
                "sofa_soft_physics": {"fabric_feel": "哑光耐磨布", "cushion_rebound": "按压深陷回弹", "special_mechanism": "系带+防滑底"},
                "custom_variant_plan": {"enabled": False, "variants": ["米白"], "custom_cta_angle": "测尺寸"},
                "commercial_diagnosis": {
                    "buying_angle_used": "痛点救赎", "audience_callout_hook": "硬木摇椅硌腰看过来", "before_after_contrast": "硬木椅变云朵座",
                    "value_anchor_angle": "花小钱救活旧摇椅", "social_proof_pov": "家人坐上不想起", "scroll_stopper_hook": "手掌深压4英寸回弹",
                    "why_this_second_retains": "强触觉停滑", "primary_purchase_barrier": "怕滑动", "money_shot_proof": "拉扯绑带推不动",
                    "why_this_shot_converts": "打消滑动顾虑", "regional_adaptations": ["美式前廊"], "recommended_hook_line": "Hard rocker? Watch this.", "recommended_cta_line": "Upgrade your rocker",
                },
            }
            if "scene_strategy_v4" in user_text:
                res_json["scene_strategy_v4"] = {
                    "environment_affinity": "semi_outdoor_porch_balcony",
                    "scene_title_zh": "北美午后阳光带顶木质前廊 Porch",
                    "why_scene_fits_product": "精准匹配 Patio/Adirondack/Rocking Chair 户外属性",
                    "dynamic_bg_elements_en": "covered warm cedar wood porch decking, white porch railing, blurred sunlit garden",
                    "dynamic_forbidden_furniture_en": "NO extra patio chairs, NO outdoor sectional sofa, NO dining table",
                    "lighting_discipline_en": "Soft diffused open-shade afternoon light",
                }
            return {"json": res_json, "cost_yuan": Decimal("0.06"), "model": "gemini-3.1-pro-preview", "tool_code": "gemini-3.1-pro-preview"}

        is_v4_dir = "dynamic_attr_v4" in user_text
        return {
            "json": {
                "title": "Porch Rocker Cushion Ad" if is_v4_dir else "Indoor Rocker Cushion Ad",
                "tiktok_caption": "Upgrade your rocker #porch #rockingchair",
                "hook_overlay_text": "Hard rocker? Watch this.",
                "cta_card": {"headline": "Upgrade Your Rocker", "subline": "Non-Slip Tie-On", "badge": "Patio Ready"},
                "master_setting": {
                    "sofa_identity": "米白拉扣摇椅垫绑在深胡桃木摇椅上",
                    "true_color_lock": "Warm beige cream",
                    "scene_anchor": "北美午后阳光带顶木质前廊 Porch，背景净空" if is_v4_dir else "美式温馨室内育儿室窗边",
                    "lighting_geometry": "柔和午后开放式阴影散射光",
                    "character_lock": "北美年轻女性穿米色针织衫完整自然入镜，全程闭嘴微笑享受、绝不截头" if is_v4_dir else "年轻美式女性居家服，不露脸",
                },
                "master_room_image_prompt": (
                    "Beige tufted cushion tied onto dark walnut wooden rocking chair on a covered American wooden porch with white railing, ZERO people, ZERO extra patio chairs"
                    if is_v4_dir
                    else "Beige tufted cushion tied onto dark walnut wooden rocking chair in sunlit American room, ZERO people"
                ),
                "custom_variant_image_prompts": [],
                "shots": [
                    {
                        "shot_no": 1, "start_sec": 0.0, "end_sec": 3.5, "phase": "hook",
                        "shot_type": "tactile_physics", "shot_size": "特写", "camera_move": "固定机位",
                        "visual_physics": "右手从画右伸入深压4英寸米白拉扣坐垫压出明显凹陷后抬手迅速饱满回弹。",
                        "tactile_cue": "深压饱满回弹", "retention_reason": "强触觉停滑", "conversion_reason": "打消塌陷顾虑",
                        "voiceover": "Hard rocking chair? Don't toss it.", "lip_sync_rule": "脸在画外，嘴不入画，画外清晰口播",
                        "caption_short": "4-Inch Thick", "sound_design": "织物按压微声", "cut_transition": "回弹稳态切出",
                        "recommended_model_family": "seedance-2.5", "model_reason": "物理最稳", "keyframe_prompt_en": "Close-up hand pressing cushion",
                    },
                    {
                        "shot_no": 2, "start_sec": 3.5, "end_sec": 10.0, "phase": "desire_cta",
                        "shot_type": "human_sit", "shot_size": "中景", "camera_move": "固定机位",
                        "visual_physics": "年轻女性完整上半身含自然微笑落座轻摇，全程闭嘴享受，最后1.5秒阳光稳态定格收束。" if is_v4_dir else "女性落座摇晃不露脸，最后1.5秒稳态收束。",
                        "tactile_cue": "摇晃纹丝不动", "retention_reason": "场景代入感强", "conversion_reason": "消除滑落担忧",
                        "voiceover": "Stays locked in place all weekend.", "lip_sync_rule": "人物完整自然入镜微笑，全程闭嘴不开口，画外清晰口播" if is_v4_dir else "脸在画外，嘴不入画，画外清晰口播",
                        "caption_short": "Zero Slip Ties", "sound_design": "轻柔木摇椅声", "cut_transition": "稳态定格收尾",
                        "recommended_model_family": "seedance-2.5", "model_reason": "场景稳定", "keyframe_prompt_en": "Medium wide shot porch rocker",
                    },
                ],
            },
            "cost_yuan": Decimal("0.06"),
            "model": "gemini-3.1-pro-preview",
            "tool_code": "gemini-3.1-pro-preview",
        }

    def fake_img(*args, **kwargs):
        return {
            "tool_code": "gpt-image-2.6",
            "model": "gpt-image-2.6",
            "image_bytes": sample_png,
            "mime_type": "image/png",
            "width": 360,
            "height": 640,
            "cost_yuan": Decimal("0.15"),
            "latency_ms": 100,
        }

    monkeypatch.setattr(ss_mod, "invoke_llm", fake_llm_dual)
    monkeypatch.setattr(v4_mod, "invoke_llm", fake_llm_dual)
    monkeypatch.setattr(ss_mod, "generate_fused_scene_image", fake_img)

    with TestClient(app) as client:
        r_cat = client.get("/api/v1/sofa-studio/catalog")
        assert r_cat.status_code == 200
        eng_ids = [e["id"] for e in r_cat.json().get("scene_engines", [])]
        assert eng_ids == ["stable_v3", "dynamic_attr_v4", "ab_compare"]

        r_up1 = client.post(
            "/api/v1/uploads",
            files={"file": ("dirty_back_collage.png", sample_png, "image/png")},
            data={"title": "Dirty Back Collage", "category": "sofa_studio"},
        )
        r_up2 = client.post(
            "/api/v1/uploads",
            files={"file": ("clean_front.png", sample_png, "image/png")},
            data={"title": "Clean Front", "category": "sofa_studio"},
        )
        assert r_up1.status_code == 200 and r_up2.status_code == 200
        aid1, aid2 = r_up1.json()["id"], r_up2.json()["id"]

        captured_video_ref_counts: list[int] = []

        class FakeAbVideoClient:
            def generate_video(self, db, *, output_path: Path, duration: int = 10, resolution: str = "720p", image_paths=None, **kwargs):
                captured_video_ref_counts.append(len(image_paths or []))
                _make_sample_mp4(output_path, duration_sec=min(4.0, float(duration)))
                return {
                    "model": kwargs.get("requested_model_id") or "yy-v-t25a",
                    "family": "seedance-2.5",
                    "resolution": resolution,
                    "task_id": "mock_ab_vid_001",
                    "output_path": str(output_path),
                    "cost_yuan": Decimal("3.30"),
                    "latency_ms": 300,
                }

        monkeypatch.setattr(ss_mod, "build_video_client", lambda tool: FakeAbVideoClient())

        r_ab = client.post(
            "/api/v1/sofa-studio/tasks",
            json={
                "product_name": "Rocking Chair Cushion",
                "sofa_type": "ready_to_ship",
                "image_asset_ids": [aid1, aid2],
                "target_region": "US",
                "model_strategy": "flagship_sd25",
                "scene_engine": "ab_compare",
                "params": {"duration": 10, "ratio": "9:16", "resolution": "720p", "language": "英文"},
                "pause_for_anchor_review": True,
            },
        )
        assert r_ab.status_code == 200, r_ab.text
        ab_res = r_ab.json()
        ab_gid = ab_res["ab_group_id"]
        assert ab_gid.startswith("sofaab_")
        assert len(ab_res["items"]) == 2
        assert {it["scene_engine"] for it in ab_res["items"]} == {"stable_v3", "dynamic_attr_v4"}

        # Query side-by-side compare API by ab_group_id AND by individual task_id
        r_cmp = client.get(f"/api/v1/sofa-studio/ab-compare/{ab_gid}")
        assert r_cmp.status_code == 200, r_cmp.text
        cmp_data = r_cmp.json()
        assert cmp_data["task_a"]["status"] == "paused"
        assert cmp_data["task_b"]["status"] == "paused"
        assert cmp_data["metrics_a"]["fidelity_score"] == 88
        assert cmp_data["metrics_b"]["fidelity_score"] == 93
        assert cmp_data["metrics_b"]["scene_match_score"] == 95
        assert cmp_data["metrics_b"]["topology_match"] is True
        assert cmp_data["metrics_b"]["natural_silent_face"] is True
        assert cmp_data["metrics_b"]["hygiene_blocked_count"] == 1
        assert cmp_data["metrics_b"]["environment_affinity"] == "semi_outdoor_porch_balcony"
        assert cmp_data["metrics_b"]["has_face_lipsync"] is False

        # Approve B-track -> Step 4 must receive ONLY 2 refs (master anchor + clean slot 2), blocking dirty slot 1!
        r_app_b = client.post(f"/api/v1/sofa-studio/tasks/{cmp_data['task_b']['id']}/approve-anchors", json={"note": "Approve B"})
        assert r_app_b.status_code == 200
        assert captured_video_ref_counts == [2]
        t_b_done = client.get(f"/api/v1/sofa-studio/tasks/{cmp_data['task_b']['id']}").json()
        assert t_b_done["status"] == "completed"
        s4_b = next(s for s in t_b_done["steps"] if s["step_key"] == "sofa_step4_video_gen")
        assert len(s4_b["output_contract"]["hygiene_blocked_refs"]) == 1
        assert s4_b["output_contract"]["hygiene_blocked_refs"][0]["slot"] == 1

        # Lookup by task B's ID also resolves the same AB group
        r_cmp2 = client.get(f"/api/v1/sofa-studio/ab-compare/{cmp_data['task_b']['id']}")
        assert r_cmp2.status_code == 200 and r_cmp2.json()["ab_group_id"] == ab_gid

        # Summary scoreboard includes both engines and our AB group
        r_sum = client.get("/api/v1/sofa-studio/ab-summary")
        assert r_sum.status_code == 200
        s_json = r_sum.json()
        assert s_json["engines"]["stable_v3"]["total"] >= 1
        assert s_json["engines"]["dynamic_attr_v4"]["total"] >= 1
        assert any(g["ab_group_id"] == ab_gid for g in s_json["recent_ab_groups"])


def test_yy_poll_timeout_resilience_and_resume_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify YYVideoClient survives transient read timeout during polling, recovers existing task_id at zero duplicate spend, and bills exact variant price."""
    from types import SimpleNamespace
    import httpx
    from app.providers import yy_client as yy_mod

    db_file = tmp_path / "test_yy_resilience.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    from app.core.config import reload_settings
    from app.core import database as db_mod
    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    db_mod.init_db()

    from app.models.entities import YYModelCatalog
    with db_mod.session_scope() as db:
        db.merge(
            YYModelCatalog(
                variant_id="yy-v-t25a",
                label="k-SD2.5-特（不卡真人脸）",
                family="seedance-2.5",
                status="available",
                price_yuan=Decimal("3.30"),
                resolution="720p",
                max_prompt_chars=10000,
                max_images=10,
                max_audios=3,
                durations=[5, 10, 15],
                ratios=["9:16"],
                meta={},
            )
        )
        db.commit()

    fake_mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 128

    class FakeResp:
        def __init__(self, status_code=200, json_data=None, content=b""):
            self.status_code = status_code
            self._json = json_data
            self.content = content
            self.text = str(json_data or "")

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._json

    poll_calls = {"n": 0}

    def fake_get(url, headers=None, timeout=60.0):
        if url.endswith("/content"):
            return FakeResp(200, content=fake_mp4_bytes)
        poll_calls["n"] += 1
        if poll_calls["n"] == 1:
            raise httpx.ConnectError("TimeoutError: The read operation timed out")
        return FakeResp(200, json_data={"id": "yy_job_777", "status": "completed", "model": "yy-v-t25a"})

    monkeypatch.setattr(yy_mod, "_get", fake_get)
    monkeypatch.setattr(yy_mod, "_sleep_with_cancel", lambda sec, cb=None: None)

    dummy_tool = SimpleNamespace(
        code="yy-v-z02g",
        base_url="https://yingyue.video",
        api_key="test-key",
        unit_price_yuan=Decimal("3.50"),
        extra_config={},
    )
    client = yy_mod.YingyueVideoClient(dummy_tool)
    out_file = tmp_path / "recovered.mp4"
    with db_mod.session_scope() as db:
        res = client.resume_video_task(
            db,
            yy_task_id="yy_job_777",
            output_path=out_file,
            fallback_model_id="yy-v-t25a",
            poll_seconds=1,
        )
    assert res is not None
    assert poll_calls["n"] == 2  # Survived poll #1 TimeoutError and succeeded on poll #2!
    assert res["yy_task_id"] == "yy_job_777"
    assert res["cost_yuan"] == Decimal("3.30")  # Exact variant catalog price, NOT overbilled 3.50!
    assert out_file.is_file() and b"ftyp" in out_file.read_bytes()[:64]


def test_plan_a_cost_routing_smart_review_and_hard_defect_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Plan A cost-effective VLM/image routing, hard-defect-only self-heal, and smart auto-approve."""
    from app.pipelines.sofa_studio import (
        ANCHOR_REVIEW_ALWAYS,
        ANCHOR_REVIEW_NEVER,
        ANCHOR_REVIEW_SMART,
        _resolve_flagship_image_repair_tools,
        normalize_anchor_review_mode,
        should_pause_after_step3,
    )
    from app.pipelines.sofa_studio_v4_engine import (
        evaluate_anchor_audit_policy,
        pick_cost_effective_vlm,
    )

    # 1. High-score clean audit -> no self-heal, auto-approve eligible!
    clean = evaluate_anchor_audit_policy(
        {
            "form_factor_match": True,
            "no_competing_background_furniture": True,
            "text_watermark_removed": True,
            "scene_attribute_match": True,
            "topology_and_visibility_match": True,
            "fidelity_score": 90,
            "scene_match_score": 92,
        },
        is_v4=True,
    )
    assert clean["needs_self_heal"] is False
    assert clean["has_hard_defect"] is False
    assert clean["auto_approve_eligible"] is True
    assert clean["ok"] is True
    assert clean["plain_summary_zh"]

    # 2. Minor cosmetic nitpick (score=75, zero hard defects) -> MUST NOT waste ¥0.20 auto-redraw!
    minor = evaluate_anchor_audit_policy(
        {
            "form_factor_match": True,
            "no_competing_background_furniture": True,
            "text_watermark_removed": True,
            "scene_attribute_match": True,
            "topology_and_visibility_match": False,
            "fidelity_score": 75,
            "scene_match_score": 80,
            "defects_found": ["绑带蝴蝶结略细"],
        },
        is_v4=True,
    )
    assert minor["needs_self_heal"] is False
    assert minor["has_hard_defect"] is False
    assert minor["auto_approve_eligible"] is False
    assert minor["ok"] is True

    # 3. Genuine hard defect (background sofa) -> triggers flagship self-heal & blocks auto-approve!
    hard = evaluate_anchor_audit_policy(
        {
            "form_factor_match": True,
            "no_competing_background_furniture": False,
            "text_watermark_removed": True,
            "scene_attribute_match": True,
            "fidelity_score": 78,
            "scene_match_score": 78,
        },
        is_v4=True,
    )
    assert hard["needs_self_heal"] is True
    assert hard["has_hard_defect"] is True
    assert hard["auto_approve_eligible"] is False
    assert any("背景" in d for d in hard["hard_defects_zh"])

    # 4. Smart review mode vs legacy pause_for_anchor_review backward compatibility
    assert normalize_anchor_review_mode({"pause_for_anchor_review": True}) == ANCHOR_REVIEW_ALWAYS
    assert normalize_anchor_review_mode({"pause_for_anchor_review": False}) == ANCHOR_REVIEW_NEVER
    assert normalize_anchor_review_mode({"anchor_review_mode": "smart", "pause_for_anchor_review": True}) == ANCHOR_REVIEW_SMART

    # Smart + high score -> auto-approves (does NOT pause)!
    need_p, reason = should_pause_after_step3(
        {"anchor_review_mode": "smart", "pause_for_anchor_review": True},
        {"fidelity_audit": clean},
        clean,
    )
    assert need_p is False
    assert "自动放行" in reason

    # Smart + minor score 75 -> pauses cleanly with plain Chinese explanation!
    need_p2, reason2 = should_pause_after_step3(
        {"anchor_review_mode": "smart", "pause_for_anchor_review": True},
        {"fidelity_audit": minor},
        minor,
    )
    assert need_p2 is True
    assert reason2

    # Smart + A/B compare -> ALWAYS pauses even at 90 score so user compares A vs B!
    need_p3, _ = should_pause_after_step3(
        {"anchor_review_mode": "smart", "pause_for_anchor_review": True, "ab_group_id": "sofaab_test"},
        {"fidelity_audit": clean},
        clean,
    )
    assert need_p3 is True

    # 5. Isolated DB check for Plan A VLM & tiered flagship image escalation
    db_file = tmp_path / "plan_a.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARK_API_KEY", "test-ark-key")
    from app.core.config import reload_settings
    from app.core import database as db_mod
    from app.core.seed import seed_all
    from app.providers.registry import resolve_step_binding

    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    db_mod.init_db()
    with db_mod.session_scope() as db:
        seed_all(db)
        b1 = resolve_step_binding(db, "sofa_studio", "sofa_step1_brief_diagnose")
        b3 = resolve_step_binding(db, "sofa_studio", "sofa_step3_scene_anchors")
        assert b1 is not None and b3 is not None
        # Step 3 first pass defaults to Seedream 5.0 Flash (¥0.15)
        assert b3.primary.code == "ark-doubao-seedream-5-0-flash"
        assert float(b3.primary.unit_price_yuan) == 0.15
        # Escalated repair puts flagship Seedream 5.5 (¥0.20) first!
        rep_p, rep_fb = _resolve_flagship_image_repair_tools(db, b3.primary, b3.fallbacks)
        assert rep_p.code == "ark-doubao-seedream-5-5"
        assert any(t.code == "ark-doubao-seedream-5-0-flash" for t in rep_fb)
        # Step 3 VLM audit prefers Ark Seed 2.1 Lite (per_token ~¥0.005)!
        aud_p, aud_fb = pick_cost_effective_vlm(
            db,
            binding_primary=b1.primary,
            binding_fallbacks=b1.fallbacks,
            prefer_codes=("ark-doubao-seed-2-1-lite", "gemini-3.8-flash"),
        )
        assert aud_p.code == "ark-doubao-seed-2-1-lite"
        assert aud_p.billing_mode == "per_token"
        assert aud_p.calc_cost(prompt_tokens=3000, completion_tokens=300) < Decimal("0.01")
        # Step 1A blind vision prefers Gemini 3.8 Flash (¥0.02)!
        s1a_p, _ = pick_cost_effective_vlm(
            db,
            binding_primary=b1.primary,
            binding_fallbacks=b1.fallbacks,
            prefer_codes=("gemini-3.8-flash",),
        )
        assert s1a_p.code == "gemini-3.8-flash"
        assert float(s1a_p.unit_price_yuan) == 0.02
    reload_settings()




