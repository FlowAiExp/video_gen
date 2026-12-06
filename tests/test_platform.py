"""Comprehensive unit & API integration tests for FlowAI Video Generation Platform."""
from __future__ import annotations

import io
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _make_png_bytes(color: tuple[int, int, int] = (210, 180, 150), size: tuple[int, int] = (240, 240)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_video_gen.sqlite3"
    data_dir = tmp_path / "data"
    media_dir = data_dir / "media"
    cache_dir = data_dir / "cache"

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("ASSETS_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("PROJECT_ROOT", str(PROJECT_ROOT))
    monkeypatch.setenv("CELERY_ALWAYS_EAGER", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-12345678")
    monkeypatch.setenv("YINGYUE_API_KEY", "test-yy-key-12345678")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-dash-key-12345678")

    from app.core import database as db_mod
    from app.core.config import reload_settings
    from app.core.seed import seed_all
    from app.worker.celery_app import celery_app

    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = False

    db_mod.init_db()
    with db_mod.SessionLocal() as db:
        seed_all(db)

    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as tc:
        yield tc


def _install_fake_providers(monkeypatch: pytest.MonkeyPatch):
    """Stub only external paid APIs so DB contract chaining & validation run 100% real."""
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 512

    def fake_invoke_llm(
        primary,
        fallbacks=None,
        *,
        system_instruction="",
        user_text="",
        images=None,
        response_json=True,
        **kwargs,
    ):
        # Match strictly against system_instruction so upstream JSON in user_text never shadows the active stage
        ctx = system_instruction

        if "质量诊断" in ctx or "recommended_rerun_step" in ctx:
            obj = {
                "root_cause_summary": "原版前3秒反差不够剧烈、节奏偏缓，建议从 step5 定向加速开篇钩子与分镜节拍。",
                "suspected_steps": [{"step_key": "step4", "reason": "导演分镜前3秒缺乏强视觉钩子", "confidence": 0.9}],
                "recommended_rerun_step": "step5",
                "fix_instructions": {
                    "revision_feedback": "前3秒直接微距特写咖啡水珠在米白沙发滚落并一纸擦净，加快剪辑节奏",
                    "focus_points": ["强化前3秒视觉反差", "加快镜头切换节奏"],
                },
                "reusable_steps": ["step0", "step1", "step2", "step3", "step4"],
            }
        # Lean step0
        elif "卖点与声明" in ctx and "图片清单" in ctx:
            obj = {
                "客户要求": {"语言": "英文", "片长": 15, "画幅": "9:16", "清晰度": "720p"},
                "商品事实": {"名称": "北欧三防科技布模块化沙发", "核心材质": "纳米三防科技布", "尺寸": "280cm"},
                "卖点与声明": ["纳米三防一擦即净", "高回弹云感深坐深", "模块化自由拼接"],
                "操作流程": ["泼洒咖啡形成水珠", "纸巾轻擦零残留", "自然坐下测试回弹"],
                "图片清单": [{"序号": 1, "内容": "米白色模块化沙发全景主图", "款色": "米白色"}],
                "疑点": [],
            }
        # Lean step1
        elif "外观约束" in ctx and "图片角色" in ctx:
            obj = {
                "商品": {
                    "名称": "北欧三防科技布模块化沙发",
                    "款色": ["米白色"],
                    "详细描述": "280cm 米白色纳米三防科技布模块化组合沙发，圆润厚实扶手配极细黑脚。",
                    "外观约束": ["保持米白色哑光面料纹理与比例不变形", "保持宽厚扶手与贵妃位轮廓"],
                    "操作步骤": ["泼水擦拭实测", "按压坐垫演示回弹"],
                    "卖点": ["纳米三防一擦即净", "云感深坐深", "宠物抓挠无忧"],
                    "禁写": ["100%永不损坏", "医疗认证"],
                },
                "图片角色": {"商品参考图": [1], "搭配参考图": [], "丢弃图": []},
            }
        # Lean step5 (check before step4 since both output 详细分镜剧本)
        elif "重做反馈落实情况" in ctx:
            obj = {
                "重做反馈落实情况": ["已强化前2.5秒微距咖啡水珠反差钩子", "镜头节奏提速并突出结尾手势CTA"],
                "详细分镜剧本": (
                    "### 全片设定\n15秒 9:16 英文口播带货，美式阳光客厅（P001），鹿鹿（Z001/C002）。\n\n"
                    "### 分镜表\n"
                    "【0.0-2.5秒】微距特写咖啡水珠在米白沙发表面滚落，鹿鹿极速纸巾擦净，视觉爆点拉满。\n"
                    "【2.5-9.5秒】中景快切展示高回弹深坐深与模块化贵妃位。\n"
                    "【9.5-15.0秒】全景推拉展现客厅质感，鹿鹿坚定眼神引导点击下方链接下单。"
                ),
            }
        # Lean step4
        elif "详细分镜剧本" in ctx:
            obj = {
                "详细分镜剧本": (
                    "### 全片设定\n15秒 9:16 英文口播带货，美式阳光客厅（P001），鹿鹿（Z001/C002）。\n\n"
                    "### 分镜表\n"
                    "【0.0-3.5秒】中近景推镜，咖啡滴落米白沙发成水珠，鹿鹿一纸擦净。\n"
                    "【3.5-10.0秒】45度中景平摇，鹿鹿坐下按压高回弹坐垫展示深坐深。\n"
                    "【10.0-15.0秒】缓拉全景，鹿鹿指向下方链接促单。"
                ),
            }
        # Lean step2 / step3
        elif ("本片设定" in ctx and "镜头" in ctx) or "step3「导演快修" in ctx:
            obj = {
                "本片设定": {
                    "主推款色": "米白色",
                    "选用商品图序号": [1],
                    "展示方法": "痛点泼水反差 + 坐感实测促单",
                    "核心转化钩子": "前2秒咖啡洒在浅米白沙发上制造心疼反差，1秒擦净打消顾虑",
                },
                "本片展示搭配": [],
                "镜头": [
                    {
                        "序号": 1,
                        "开始秒": 0.0,
                        "结束秒": 3.5,
                        "画面": "中近景：咖啡泼洒在米白科技布沙发表面形成水珠，鹿鹿面带微笑一纸擦净。",
                        "口播": "Wait—coffee on a white sofa? Watch it wipe clean in one second!",
                    },
                    {
                        "序号": 2,
                        "开始秒": 3.5,
                        "结束秒": 10.0,
                        "画面": "45度中景平摇：鹿鹿自然坐入沙发并按压高回弹深坐垫，展示科技布防猫抓纹理。",
                        "口播": "Zero stain, pet-proof fabric, and cloud-deep modular comfort built for real life.",
                    },
                    {
                        "序号": 3,
                        "开始秒": 10.0,
                        "结束秒": 15.0,
                        "画面": "缓拉全景呈现阳光通透的美式大客厅氛围，鹿鹿微笑指向下方购物车CTA。",
                        "口播": "Tap below now before our limited flash deal ends!",
                    },
                ],
                "审核通过": True,
                "修订说明": "已核对总时长 15.0s 与商品事实 100% 一致",
            }
        # Img2Vid step1
        elif "target_scenes" in ctx:
            obj = {
                "product_summary": "北欧三防科技布模块化沙发",
                "visual_anchors": ["米白色哑光科技布", "宽厚圆润扶手", "黑色极细高脚"],
                "target_scenes": [
                    {"shot_index": 1, "role": "Hook / Hero Reveal", "scene_prompt_en": "Place exact cream modular sofa in sunlit modern living room, 4k photorealistic", "scene_prompt_zh": "阳光美式客厅全景"},
                    {"shot_index": 2, "role": "Detail & Texture Proof", "scene_prompt_en": "Macro studio commercial lighting on water-repellent cream woven sofa fabric", "scene_prompt_zh": "面料防污特写"},
                    {"shot_index": 3, "role": "Lifestyle Benefit / Closing", "scene_prompt_en": "Cozy sunlit family living room wide shot showcasing exact cream modular sofa", "scene_prompt_zh": "温馨客厅全景收尾"},
                ],
            }
        # Img2Vid step2
        elif "full_voiceover" in ctx and "shots" in ctx:
            obj = {
                "hook_strategy": "前3秒阳光客厅高颜值大场景+三防实测反差",
                "conversion_logic": "场景代入+打消清洗顾虑+限时CTA",
                "full_voiceover": "Upgrade your living room with our stain-proof cloud modular sofa. Tap below to save!",
                "cta_text": "Shop Now",
                "shots": [
                    {"shot_no": 1, "duration_sec": 7, "scene_index": 1, "headline": "Stain-Proof Cloud Sofa", "voiceover": "Upgrade your living room with our stain-proof cloud sofa.", "video_motion_prompt": "Smooth slow dolly-in towards cream modular sofa."},
                    {"shot_no": 2, "duration_sec": 8, "scene_index": 2, "headline": "Wipes Clean In 1 Sec", "voiceover": "Zero stains, built for pets and family. Tap below!", "video_motion_prompt": "Slow macro pan across water-repellent fabric."},
                ],
            }
        # Sofa replication step0 (deconstruct)
        elif "why_this_second_retains" in ctx:
            obj = {
                "viral_dna": {
                    "core_hook_formula": "前2秒浅色沙发泼咖啡强反差留人 + 1秒擦净建信任",
                    "hook_type": "spill_proof",
                    "pacing_style": "快节奏强反差（118 BPM，3.5秒一切镜）",
                    "conversion_arc": "Hook(泼咖啡) -> Trust Proof(一擦净+深坐回弹) -> Desire(北美阳光客厅+定制尺寸) -> CTA(免费领色卡)",
                },
                "shots": [
                    {
                        "shot_no": 1,
                        "start_sec": 0.0,
                        "end_sec": 3.0,
                        "shot_type": "近景特写",
                        "shot_routing_class": "macro_proof",
                        "camera_motion": "缓慢推进",
                        "visual_anchor": "浅米白沙发表面滚落的咖啡水珠",
                        "why_this_second_retains": "浅色家具泼深色液体制造极强心疼反差，强制停滑",
                        "why_this_shot_converts": "1秒纸巾擦净零残留，直接消除养宠/带娃家庭买浅色沙发的顾虑",
                        "audio_cue": "清晰倒水声 + 惊呼语气",
                        "subtitle_pattern": "顶部安全区 4 词大字：COFFEE ON WHITE SOFA?!",
                    },
                    {
                        "shot_no": 2,
                        "start_sec": 3.0,
                        "end_sec": 9.0,
                        "shot_type": "中景实测",
                        "shot_routing_class": "human_interaction",
                        "camera_motion": "手持跟拍",
                        "visual_anchor": "手掌按压云感坐垫慢回弹",
                        "why_this_second_retains": "解压慢回弹触感延续完播",
                        "why_this_shot_converts": "证明高密度回弹与定制尺寸贴合客厅",
                        "audio_cue": "低沉坐垫回弹拟音",
                        "subtitle_pattern": "CUSTOM SIZE · PET PROOF",
                    },
                ],
            }
        # Sofa replication step1 (sofa market profile)
        elif "visual_lock_rules" in ctx and "market_cultural_fit" in ctx:
            obj = {
                "sofa_type": "made_to_order",
                "product_identity": "北美定制 L 型米白科技布云朵沙发，宽厚圆润扶手配极细黑色高脚",
                "material_and_tactile": "纳米三防防猫抓科技布，哑光亲肤纹理",
                "dimension_and_scale_anchor": "宽 280cm × 坐深 105cm × 坐高 43cm，与美式开放式大客厅比例协调",
                "customizable_dimensions": ["240/280/320cm 模块化定制", "左右贵妃位互换", "12色防猫抓色卡"],
                "market_cultural_fit": {
                    "target_region": "US",
                    "living_room_setting": "阳光通透的美式郊区开放式客厅，橡木地板配厚实米色地毯",
                    "localized_pain_points": ["养宠抓挠", "浅色难打理", "成品尺寸不合墙宽"],
                    "conversion_offers": ["工厂直出定制尺寸", "免费寄送12色面料小样"],
                },
                "visual_lock_rules": [
                    "100% 锁定宽厚圆润扶手与 L 型贵妃位轮廓",
                    "锁定米白色哑光科技布纹理，严禁变成反光皮质",
                    "锁定沙发与客厅地毯的真实人体工学比例",
                ],
            }
        # Sofa replication step2 (replicated script)
        elif "replication_strategy" in ctx and "scene_fusion_prompt_en" in ctx:
            obj = {
                "replication_strategy": "保留原爆款前3秒泼咖啡反差钩子，完整重构为北美定制 L 型三防沙发本土口播",
                "full_voiceover": "Coffee on a white sofa? Watch it wipe clean in one second! Custom-sized for your living room with 12 pet-proof fabrics. Tap below for free swatches!",
                "shots": [
                    {
                        "shot_no": 1,
                        "start_sec": 0.0,
                        "end_sec": 3.5,
                        "shot_routing_class": "macro_proof",
                        "scene_fusion_prompt_en": "Photorealistic sunlit American living room, close-up of exact cream modular L-shaped sofa with water-repellent fabric",
                        "video_motion_prompt": "Macro slow push-in as coffee beads roll off cream stain-proof sofa and wipe clean effortlessly",
                        "voiceover_line": "Coffee on a white sofa? Watch it wipe clean in one second!",
                        "on_screen_hook_text": "COFFEE ON WHITE SOFA?!",
                        "retention_check": "前2秒强反差止滑",
                        "conversion_check": "瞬间打消浅色防污顾虑",
                    },
                    {
                        "shot_no": 2,
                        "start_sec": 3.5,
                        "end_sec": 15.0,
                        "shot_routing_class": "space_dolly",
                        "scene_fusion_prompt_en": "Photorealistic wide shot of exact cream modular L-shaped sofa fitting perfectly in bright American oak-floor living room",
                        "video_motion_prompt": "Smooth commercial dolly across plush cushions showcasing custom fit and cozy sunlight",
                        "voiceover_line": "Custom-sized for your living room with 12 pet-proof fabrics. Tap below for free swatches!",
                        "on_screen_hook_text": "FREE FABRIC SWATCHES",
                        "retention_check": "高颜值阳光客厅提升停留",
                        "conversion_check": "定制尺寸+免费小样降低决策门槛",
                    },
                ],
                "cta_card": {"headline": "Custom Fit Your Living Room", "offer": "12 Pet-Proof Swatches Free", "button": "Order Free Swatches"},
            }
        else:
            obj = {"ok": True}

        return {
            "tool_code": primary.code,
            "model": primary.model_name,
            "text": json.dumps(obj, ensure_ascii=False),
            "json": obj,
            "prompt_tokens": 420,
            "completion_tokens": 210,
            "cost_yuan": Decimal("0.0600"),
            "latency_ms": 120,
        }

    def fake_gen_image(primary, fallbacks=None, *, prompt, reference_images=None, aspect_ratio="9:16", **kwargs):
        return {
            "image_bytes": _make_png_bytes((235, 225, 210), (360, 640)),
            "mime_type": "image/png",
            "width": 360,
            "height": 640,
            "tool_code": primary.code,
            "model": primary.model_name,
            "cost_yuan": Decimal("0.1500"),
            "latency_ms": 210,
        }

    def fake_yy_generate(self, db, *, prompt, duration, ratio, resolution, image_paths, audio_paths=(), output_path, on_submitted=None, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(fake_mp4)
        if on_submitted:
            on_submitted("yy_test_task_001", "yy-v-z02g")
        return {
            "model": "yy-v-z02g",
            "family": "seedance-2.5",
            "resolution": resolution,
            "yy_task_id": "yy_test_task_001",
            "output_path": str(output_path),
            "size_bytes": len(fake_mp4),
            "cost_yuan": Decimal("3.5000"),
            "latency_ms": 850,
            "image_urls": [f"https://tos.example/img{i}.jpg" for i in range(len(image_paths))],
            "audio_urls": [f"https://tos.example/aud{i}.wav" for i in range(len(audio_paths))],
            "fallback_errors": [],
        }

    def fake_tts(tool, *, text, language="en", voice=None):
        return {
            "audio_bytes": b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 256,
            "mime_type": "audio/mpeg",
            "duration_ms": 9000,
            "model": tool.model_name,
            "voice": voice or "longbella_v2",
            "cost_yuan": Decimal("0.0000"),
        }

    def fake_ffmpeg_compose(*, clip_paths, audio_path, output_path, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(fake_mp4)
        return output_path

    def fake_probe(path):
        return {"duration_ms": 15000, "width": 720, "height": 1280, "size_bytes": Path(path).stat().st_size}

    monkeypatch.setattr("app.pipelines.anchor_lean.invoke_llm", fake_invoke_llm)
    monkeypatch.setattr("app.pipelines.img2vid.invoke_llm", fake_invoke_llm)
    monkeypatch.setattr("app.pipelines.sofa_replicate.invoke_llm", fake_invoke_llm)
    monkeypatch.setattr("app.pipelines.diagnosis.invoke_llm", fake_invoke_llm)

    monkeypatch.setattr("app.pipelines.img2vid.generate_fused_scene_image", fake_gen_image)
    monkeypatch.setattr("app.pipelines.sofa_replicate.generate_fused_scene_image", fake_gen_image)

    monkeypatch.setattr("app.providers.yy_client.YingyueVideoClient.generate_video", fake_yy_generate)
    monkeypatch.setattr("app.pipelines.img2vid.synthesize_tts", fake_tts)
    monkeypatch.setattr("app.pipelines.sofa_replicate.synthesize_tts", fake_tts)

    def fake_remotion_render(renderer_url, render_job_id, props):
        from app.core.config import get_settings
        out_p = get_settings().media_path / "renders" / f"{render_job_id}.mp4"
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(fake_mp4)
        return {
            "status": "completed",
            "renderJobId": render_job_id,
            "outputPath": str(out_p),
            "relativeKey": f"renders/{render_job_id}.mp4",
            "width": props["spec"]["width"],
            "height": props["spec"]["height"],
            "fps": props["spec"]["fps"],
            "durationInFrames": props["spec"]["durationInFrames"],
            "durationMs": 1200,
        }

    monkeypatch.setattr("app.pipelines.img2vid.try_remotion_render", fake_remotion_render)
    monkeypatch.setattr("app.pipelines.img2vid.ffmpeg_compose_video", fake_ffmpeg_compose)
    monkeypatch.setattr("app.pipelines.sofa_replicate.ffmpeg_compose_video", fake_ffmpeg_compose)

    monkeypatch.setattr("app.pipelines.anchor_lean.probe_video_meta", fake_probe)
    monkeypatch.setattr("app.pipelines.img2vid.probe_video_meta", fake_probe)
    monkeypatch.setattr("app.pipelines.sofa_replicate.probe_video_meta", fake_probe)


def test_health_pages_and_seeded_admin_catalog(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["postgres_ok"] is True
    assert set(body["queues"]) == {"llm_queue", "image_queue", "video_queue", "render_queue"}

    assert client.get("/").status_code == 200
    assert client.get("/admin").status_code == 200

    # 4.1: All 11 preloaded models & tools with prices & encrypted/masked API keys
    tools = {t["code"]: t for t in client.get("/api/v1/admin/model-tools").json()["items"]}
    expected = {
        "gemini-3.1-pro-preview",
        "gemini-3.8-flash",
        "gpt-image-2.6",
        "gemini-3.1-flash-image",
        "yy-v-z02g",
        "yy-v-n93c",
        "cosyvoice-v3-flash",
        "local-rembg",
        "local-pillow",
        "local-remotion",
        "local-ffmpeg",
    }
    assert expected.issubset(tools.keys())
    assert tools["gemini-3.1-pro-preview"]["unit_price_yuan"] == pytest.approx(0.06)
    assert tools["gpt-image-2.6"]["unit_price_yuan"] == pytest.approx(0.15)
    assert tools["yy-v-z02g"]["unit_price_yuan"] == pytest.approx(3.5)
    assert tools["cosyvoice-v3-flash"]["billing_mode"] == "unknown"
    assert tools["gemini-3.1-pro-preview"]["has_api_key"] is True
    assert "****" in tools["gemini-3.1-pro-preview"]["api_key_masked"]

    # 4.2: Pipeline bindings across all 3 pipelines
    bindings = client.get("/api/v1/admin/pipeline-bindings").json()["items"]
    assert len(bindings) >= 16

    # Decision 3.1: Clone / Sofa Replication defaults to `coming`
    live_cfg = client.get("/api/v1/config/live").json()
    mod_map = {m["id"]: m["status"] for m in live_cfg["modules"]}
    assert mod_map["avatar"] == "live"
    assert mod_map["img2vid"] == "live"
    assert mod_map["clone"] == "coming"


def test_admin_4_1_and_4_2_crud_and_module_switch(client):
    p = client.patch(
        "/api/v1/admin/model-tools/gemini-3.8-flash",
        json={"base_url": "https://relay.example.com/v1beta", "unit_price_yuan": 0.05, "api_key": "sk-new-secret-9999"},
    )
    assert p.status_code == 200
    updated = p.json()
    assert updated["base_url"] == "https://relay.example.com/v1beta"
    assert updated["unit_price_yuan"] == pytest.approx(0.05)
    assert "9999" in updated["api_key_masked"]

    b = client.put(
        "/api/v1/admin/pipeline-bindings/anchor_lean/step2",
        json={
            "primary_tool_code": "gemini-3.8-flash",
            "fallback_tool_codes": ["gemini-3.1-pro-preview"],
            "aux_tool_codes": [],
            "queue_name": "llm_queue",
            "enabled": True,
        },
    )
    assert b.status_code == 200
    assert b.json()["primary_tool_code"] == "gemini-3.8-flash"

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("sofa.png", _make_png_bytes(), "image/png")},
    )
    assert up.status_code == 200
    asset_id = up.json()["asset_id"]

    blocked = client.post(
        "/api/v1/tasks",
        json={"mode": "clone", "product_name": "北美定制云朵沙发", "image_asset_ids": [asset_id]},
    )
    assert blocked.status_code == 403


def test_anchor_lean_contracts_ai_diagnosis_and_versioned_redo(client, monkeypatch):
    _install_fake_providers(monkeypatch)

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("cream_sofa.png", _make_png_bytes(), "image/png")},
    )
    assert up.status_code == 200
    asset_id = up.json()["asset_id"]

    res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "avatar",
            "product_name": "北欧三防科技布模块化沙发",
            "product_detail": "280cm 米白色三座带贵妃位，防水防猫抓",
            "image_asset_ids": [asset_id],
            "host_id": "Z001",
            "outfit_id": "C002",
            "location_id": "P001",
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert res.status_code == 200
    task_id = res.json()["id"]

    detail = client.get(f"/api/v1/tasks/{task_id}").json()
    assert detail["status"] == "completed"
    assert detail["version"] == 1
    assert detail["video"] is not None
    step_map = {s["step_key"]: s for s in detail["steps"]}
    for k in ("step0", "step1", "step2", "step3", "step4", "step_final"):
        assert step_map[k]["status"] == "succeeded", f"{k} failed: {step_map[k]}"
        assert step_map[k]["validation_report"].get("ok") is True, f"{k} warnings: {step_map[k]['validation_report']}"
    assert step_map["step5"]["status"] == "skipped"
    assert step_map["step_final"]["output_contract"]["实际模型"] == "yy-v-z02g"

    v_res = client.get(detail["video"]["url"])
    assert v_res.status_code == 200
    assert len(v_res.content) > 100

    # Requirement 2.2: AI Contract Quality Diagnosis
    diag_res = client.post(
        f"/api/v1/tasks/{task_id}/diagnose",
        json={"user_feedback": "前3秒不够炸，节奏偏慢", "issue_tags": ["开头不够抓人", "节奏偏慢"]},
    )
    assert diag_res.status_code == 200
    diag = diag_res.json()
    assert diag["recommended_rerun_step"] == "step5"
    assert len(diag["suspected_steps"]) >= 1

    # Requirement 2.1 + 2.2: Versioned redo reuses step0..step4 contracts (cost == 0) and runs step5 -> step_final
    redo_res = client.post(
        f"/api/v1/tasks/{task_id}/redo",
        json={"diagnosis_id": diag["id"], "revision_feedback": "前3秒加强泼水特写反差"},
    )
    assert redo_res.status_code == 200
    v2_id = redo_res.json()["id"]
    v2 = client.get(f"/api/v1/tasks/{v2_id}").json()
    assert v2["status"] == "completed"
    assert v2["version"] == 2
    assert v2["parent_task_id"] == task_id
    v2_steps = {s["step_key"]: s for s in v2["steps"]}
    for reused in ("step0", "step1", "step2", "step3", "step4"):
        assert v2_steps[reused]["status"] == "succeeded"
        assert v2_steps[reused]["cost_yuan"] == 0.0
        assert v2_steps[reused]["output_contract"] == step_map[reused]["output_contract"]
    assert v2_steps["step5"]["status"] == "succeeded"
    assert v2_steps["step_final"]["status"] == "succeeded"


def test_img2vid_3step_and_sofa_replicate_6step_pipelines(client, monkeypatch):
    _install_fake_providers(monkeypatch)

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("sofa_ref.png", _make_png_bytes(), "image/png")},
    )
    assert up.status_code == 200
    asset_id = up.json()["asset_id"]

    # Pipeline A: 场景运镜广告 (3 steps, Remotion 4 photo-motion, zero AI video)
    i2v_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "img2vid",
            "product_name": "云朵模块化科技布沙发",
            "product_detail": "防水防猫抓，可拆洗",
            "scene_style": "北美极简阳光客厅",
            "image_asset_ids": [asset_id],
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert i2v_res.status_code == 200
    i2v = client.get(f"/api/v1/tasks/{i2v_res.json()['id']}").json()
    assert i2v["status"] == "completed"
    assert [s["step_key"] for s in i2v["steps"]] == ["i2v_scene_fusion", "i2v_storyboard_tts", "i2v_video_gen"]
    assert all(s["status"] == "succeeded" for s in i2v["steps"])
    assert len(i2v["steps"][0]["output_contract"]["fused_scenes"]) >= 2
    assert i2v["steps"][2]["queue_name"] == "render_queue"
    assert i2v["steps"][2]["tool_code"] == "local-remotion"
    assert i2v["steps"][2]["cost_yuan"] == 0.0
    assert i2v["steps"][2]["output_contract"]["render_engine"] == "remotion"
    assert i2v["video"] is not None

    # Pipeline A with user-selected scene_count=1 & caption_style (aligned with ai_export_ads_video)
    i2v_1_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "img2vid",
            "product_name": "单场景测款沙发",
            "product_detail": "防水防猫抓，可拆洗",
            "scene_count": 1,
            "caption_style": {"enabled": False, "position": "top"},
            "image_asset_ids": [asset_id],
            "params": {"duration": 15, "resolution": "1080p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert i2v_1_res.status_code == 200
    i2v_1 = client.get(f"/api/v1/tasks/{i2v_1_res.json()['id']}").json()
    assert i2v_1["status"] == "completed"
    assert len(i2v_1["steps"][0]["output_contract"]["fused_scenes"]) == 1
    assert i2v_1["steps"][2]["input_contract"]["caption_style"] == {"enabled": False, "position": "top"}
    assert i2v_1["steps"][2]["output_contract"]["shots_count"] == 4
    assert i2v_1["steps"][2]["cost_yuan"] == 0.0

    # Decision 3.1: Sofa Video Replication defaults to `coming`, then Admin enables it live in 1 click
    live_cfg = client.get("/api/v1/config/live").json()
    clone_mod = next(m for m in live_cfg["modules"] if m["id"] == "clone")
    assert clone_mod["status"] == "coming"
    assert len(live_cfg["sofa_markets"]) >= 5
    mods = client.get("/api/v1/admin/config").json()["modules"]
    for m in mods:
        if m["id"] == "clone":
            m["status"] = "live"
    assert client.put("/api/v1/admin/config/modules", json={"value": mods, "audit_detail": "测试开启沙发复刻"}).status_code == 200

    # Pipeline C: Sofa Video Replication (6 steps, Made-to-Order + Blueprint + US Market)
    sofa_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "clone",
            "product_name": "北美定制 L 型科技布云朵沙发",
            "product_detail": "支持尺寸/面料/贵妃位方向定制，免费寄色卡",
            "image_asset_ids": [asset_id],
            "blueprint_id": "bp_spill_wipe",
            "sofa_type": "made_to_order",
            "sofa_dimensions": "280cm × 105cm × 43cm",
            "fabric_swatches": "米白纳米防猫抓科技布 / 12色色卡",
            "custom_options": "支持 240/280/320cm 定制，12种防猫抓面料色卡",
            "target_region": "US",
            "reference_video_notes": "原爆款前2秒往白色沙发倒咖啡，纸巾一抹干净",
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert sofa_res.status_code == 200
    sofa_tid = sofa_res.json()["id"]
    sofa = client.get(f"/api/v1/tasks/{sofa_tid}").json()
    assert sofa["status"] == "completed"
    assert [s["step_key"] for s in sofa["steps"]] == [
        "rep_step0_deconstruct",
        "rep_step1_sofa_market",
        "rep_step2_script",
        "rep_step3_keyframe_fusion",
        "rep_step4_shot_video_tts",
        "rep_step5_edit_pack",
    ]
    assert all(s["status"] == "succeeded" for s in sofa["steps"])
    assert sofa["steps"][0]["output_contract"]["viral_dna"]["hook_type"] == "spill_proof"
    assert len(sofa["steps"][3]["output_contract"]["fused_keyframes"]) >= 2
    assert sofa["video"] is not None

    # Versioned redo from rep_step2_script reuses rep_step0 & rep_step1 contracts at 0 cost
    redo_sofa = client.post(
        f"/api/v1/tasks/{sofa_tid}/redo",
        json={"rerun_from_step": "rep_step2_script", "revision_feedback": "前3秒加强泼咖啡反差与免费寄色卡CTA"},
    )
    assert redo_sofa.status_code == 200
    sofa_v2 = client.get(f"/api/v1/tasks/{redo_sofa.json()['id']}").json()
    assert sofa_v2["status"] == "completed"
    assert sofa_v2["version"] == 2
    v2_map = {s["step_key"]: s for s in sofa_v2["steps"]}
    assert v2_map["rep_step0_deconstruct"]["cost_yuan"] == 0.0
    assert v2_map["rep_step1_sofa_market"]["cost_yuan"] == 0.0
    assert v2_map["rep_step2_script"]["status"] == "succeeded"

    # Batch Hook Remix (3 sofa hook variants in one submit)
    batch_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "clone",
            "product_name": "北美现货压缩云朵沙发",
            "product_detail": "真空压缩进窄门，防猫抓可拆洗",
            "image_asset_ids": [asset_id],
            "sofa_type": "ready_to_ship",
            "target_region": "US",
            "batch_hooks": 3,
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert batch_res.status_code == 200
    assert len(batch_res.json()["items"]) == 3


def test_step_failure_and_retry_resumes_from_failed_step(client, monkeypatch):
    _install_fake_providers(monkeypatch)
    up = client.post(
        "/api/v1/uploads",
        files={"file": ("retry_sofa.png", _make_png_bytes(), "image/png")},
    )
    assert up.status_code == 200
    asset_id = up.json()["asset_id"]

    call_counter = {"step3_fails": 0}
    orig_invoke = __import__("app.pipelines.anchor_lean", fromlist=["invoke_llm"]).invoke_llm

    def flaky_invoke(primary, fallbacks=None, *, system_instruction="", user_text="", **kwargs):
        if "step2_编剧稿" in user_text and call_counter["step3_fails"] == 0:
            call_counter["step3_fails"] += 1
            raise RuntimeError("Simulated transient gateway 502 on step3")
        return orig_invoke(primary, fallbacks, system_instruction=system_instruction, user_text=user_text, **kwargs)

    monkeypatch.setattr("app.pipelines.anchor_lean.invoke_llm", flaky_invoke)

    res = client.post(
        "/api/v1/tasks",
        json={"mode": "avatar", "product_name": "容错续跑测试沙发", "image_asset_ids": [asset_id]},
    )
    tid = res.json()["id"]
    failed = client.get(f"/api/v1/tasks/{tid}").json()
    assert failed["status"] == "failed"
    fmap = {s["step_key"]: s["status"] for s in failed["steps"]}
    assert fmap["step0"] == "succeeded"
    assert fmap["step1"] == "succeeded"
    assert fmap["step2"] == "succeeded"
    assert fmap["step3"] == "failed"

    retried = client.post(f"/api/v1/tasks/{tid}/retry")
    assert retried.status_code == 200
    done = client.get(f"/api/v1/tasks/{tid}").json()
    assert done["status"] == "completed"
    dmap = {s["step_key"]: s["status"] for s in done["steps"]}
    assert dmap["step3"] == "succeeded"
    assert dmap["step4"] == "succeeded"
    assert dmap["step_final"] == "succeeded"


def test_enterprise_asset_library_upload_url_cloud_sync_and_crud(client, monkeypatch):
    # In-memory fake Cloud Object Storage to verify dual-write + read-through self-healing without network
    cloud_bucket: dict[str, bytes] = {}

    def fake_sync_to_cloud(db, *, data, sha256_hex, filename, mime, kind):
        key = f"video-gen/enterprise-assets/{kind}s/{sha256_hex[:2]}/{sha256_hex}/{filename}"
        cloud_bucket[key] = data
        return {
            "storage_backend": "tos",
            "storage_bucket": "test-tos-bucket",
            "tos_key": key,
            "storage_url": f"https://test-tos-bucket.tos-cn-beijing.volces.com/{key}",
            "sync_status": "synced",
            "sync_error": None,
        }

    def fake_download_from_cloud(db, storage_backend, key):
        return cloud_bucket.get(key)

    monkeypatch.setattr("app.api.v1.workspace.sync_bytes_to_cloud_storage", fake_sync_to_cloud)
    monkeypatch.setattr("app.api.v1.workspace.download_from_cloud_storage", fake_download_from_cloud)

    # 1. Local upload with title/category/tags -> real dimensions + cloud TOS sync + DB record
    png_bytes = _make_png_bytes((180, 140, 110), (320, 480))
    up1 = client.post(
        "/api/v1/uploads",
        files={"file": ("sofa_hero.png", png_bytes, "image/png")},
        data={"title": "北欧云朵沙发正面主图", "category": "product", "tags": "沙发,米白,北美"},
    )
    assert up1.status_code == 200
    a1 = up1.json()
    assert a1["width"] == 320 and a1["height"] == 480
    assert a1["storage_backend"] == "tos"
    assert a1["sync_status"] == "synced"
    assert a1["source_type"] == "upload"
    assert a1["tos_key"] in cloud_bucket
    assert a1["tags"] == ["沙发", "米白", "北美"]
    assert a1["deduplicated"] is False

    # 2. Re-upload identical bytes -> SHA-256 instant deduplication!
    up_dup = client.post(
        "/api/v1/uploads",
        files={"file": ("sofa_hero_copy.png", png_bytes, "image/png")},
        data={"category": "product"},
    )
    assert up_dup.status_code == 200
    assert up_dup.json()["deduplicated"] is True
    assert up_dup.json()["asset_id"] == a1["asset_id"]

    # 3. SSRF protection on /api/v1/assets/import-url blocks private/metadata IPs
    ssrf = client.post("/api/v1/assets/import-url", json={"url": "http://127.0.0.1:8108/health"})
    assert ssrf.status_code == 400
    ssrf2 = client.post("/api/v1/assets/import-url", json={"url": "http://169.254.169.254/latest/meta-data/"})
    assert ssrf2.status_code == 400

    # 4. Valid URL import (image + video) persists source_type="url", source_url, and syncs to cloud!
    url_png = _make_png_bytes((60, 120, 180), (400, 400))
    url_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 1024

    def fake_fetch(url, max_bytes=100 * 1024 * 1024):
        if url.endswith(".mp4"):
            return {"data": url_mp4, "kind": "video", "mime": "video/mp4", "ext": ".mp4", "filename": "viral_sofa.mp4", "final_url": url}
        return {"data": url_png, "kind": "image", "mime": "image/png", "ext": ".png", "filename": "host_emily.png", "final_url": url}

    monkeypatch.setattr("app.api.v1.workspace.fetch_remote_media", fake_fetch)
    imp = client.post(
        "/api/v1/assets/import-url",
        json={
            "urls": ["https://cdn.example.com/host_emily.png", "https://cdn.example.com/viral_sofa.mp4"],
            "title": "外链批量导入素材",
            "category": "reference_video",
            "tags": ["爆款", "实拍"],
        },
    )
    assert imp.status_code == 200
    imp_items = imp.json()["items"]
    assert len(imp_items) == 2
    img_url_asset, vid_url_asset = imp_items[0], imp_items[1]
    assert img_url_asset["source_type"] == "url"
    assert img_url_asset["source_url"] == "https://cdn.example.com/host_emily.png"
    assert vid_url_asset["kind"] == "video"
    assert vid_url_asset["sync_status"] == "synced"

    # 5. Read-through self-healing cache: delete local disk file, GET /content restores from Cloud Storage!
    from app.core.database import SessionLocal
    from app.models.entities import Asset

    with SessionLocal() as db:
        row = db.get(Asset, a1["asset_id"])
        local_p = Path(row.file_path)
    assert local_p.is_file()
    local_p.unlink()
    assert not local_p.is_file()
    restored_res = client.get(f"/api/v1/assets/{a1['asset_id']}/content")
    assert restored_res.status_code == 200
    assert restored_res.content == png_bytes
    assert local_p.is_file()  # local hot cache re-hydrated automatically!
    assert "immutable" in restored_res.headers.get("cache-control", "")

    # 6. Enterprise Assets List & Search + Patch
    lst = client.get("/api/v1/assets?q=外链").json()
    assert len(lst["items"]) == 2
    assert lst["counts"]["synced_cloud"] >= 3
    patched = client.patch(f"/api/v1/assets/{img_url_asset['id']}", json={"title": "Emily 定妆照", "category": "host"})
    assert patched.status_code == 200
    assert patched.json()["title"] == "Emily 定妆照"

    # 7. SKU (images + videos), Custom Host (image + voice), Custom Scene CRUD
    sku = client.post(
        "/api/v1/products",
        json={
            "name": "定制三防科技布云朵沙发",
            "category": "sofa",
            "market": "US TikTok",
            "price_display": "$999",
            "detail": "防猫抓；纳米防水；模块化自由定制",
            "image_asset_ids": [a1["asset_id"]],
            "video_asset_ids": [vid_url_asset["id"]],
        },
    )
    assert sku.status_code == 200
    sku_data = sku.json()
    assert len(sku_data["images"]) == 1 and len(sku_data["videos"]) == 1

    host = client.post(
        "/api/v1/hosts",
        json={"name": "Emily", "tag": "北美家居博主", "image_asset_id": img_url_asset["id"]},
    )
    assert host.status_code == 200
    assert host.json()["image_asset_id"] == img_url_asset["id"]
    assert host.json()["preview_url"] == f"/api/v1/assets/{img_url_asset['id']}/content"
    assert client.delete(f"/api/v1/hosts/{host.json()['id']}").status_code == 200

    scene = client.post(
        "/api/v1/locations",
        json={"name": "加州阳光客厅", "tag": "自然光", "description": "挑高落地窗与橡木地板", "image_asset_id": a1["asset_id"]},
    )
    assert scene.status_code == 200
    assert scene.json()["image_asset_id"] == a1["asset_id"]
    assert client.delete(f"/api/v1/locations/{scene.json()['id']}").status_code == 200

    # 8. Admin Cloud Object Storage Config (switch provider + encrypted keys)
    st_get = client.get("/api/v1/admin/storage")
    assert st_get.status_code == 200
    assert st_get.json()["stats"]["total_assets"] >= 3
    st_put = client.put(
        "/api/v1/admin/storage",
        json={
            "provider": "cos",
            "bucket": "flowai-assets-1250000000",
            "region": "ap-guangzhou",
            "endpoint": "https://cos.ap-guangzhou.myqcloud.com",
            "access_key_id": "AKIDtest1234567890",
            "secret_access_key": "SKtestsecret987654321",
            "auto_sync_cloud": True,
        },
    )
    assert st_put.status_code == 200
    assert st_put.json()["config"]["provider"] == "cos"
    assert "****" in st_put.json()["config"]["access_key_masked"]
