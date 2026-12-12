"""Comprehensive unit & API integration tests for FlowAI Video Generation Platform."""
from __future__ import annotations

import io
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Importing any app module pulls in app.core.database, which builds its engine at import
# time. Give standalone test runs a sqlite URL so they do not need psycopg installed.
os.environ.setdefault("DATABASE_URL", "sqlite://")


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
        # Lean v20261208 step0
        elif "# step0 客户资料整理" in ctx:
            obj = {
                "商品名称": "北欧三防科技布模块化沙发",
                "images": [{"index": 1, "faces": []}, {"index": 2, "faces": []}],
                "客户要求": [{"内容": "突出防水防猫抓和深坐感", "类型": "重点", "原文": "防水防猫抓", "来源": "创作要求"}],
                "商品事实": [{"内容": "北欧三防科技布模块化沙发，宽280cm", "原文": "280cm 三座带贵妃位", "来源": "商品详情"}],
                "卖点与声明": [{"内容": "纳米三防一擦即净", "原文": "防水防猫抓", "类型": "客户卖点", "来源": "商品详情"}],
                "操作流程": [{"步骤序号": 1, "操作对象": "科技布表面", "动作与路径": "纸巾轻擦咖啡水珠", "操作位置": "坐垫表面", "完成状态": "洁净无痕", "原文": "防水防猫抓", "来源": "商品详情", "资料缺口": []}],
                "图片清单": [
                    {"index": 1, "可见内容": "浅灰色模块化沙发侧面结构图", "颜色": "浅灰色", "文字": "", "文字置信度": "高", "暂定角色": "商品主体", "置信度": "高"},
                    {"index": 2, "可见内容": "米白色模块化沙发全景主图", "颜色": "米白色", "文字": "", "文字置信度": "高", "暂定角色": "商品主体", "置信度": "高"},
                ],
                "搭配要求": [],
                "疑点": [],
            }
        # Lean v20261208 step1
        elif "# step1 商品理解" in ctx:
            obj = {
                "商品": {
                    "名称": "北欧三防科技布模块化沙发",
                    "品牌": "",
                    "款色": {
                        "款": "三座带贵妃位模块化组合款",
                        "颜色": [
                            {"名称": "浅灰色", "图片序号": [1], "区分特征": "浅灰哑光布面"},
                            {"名称": "米白色", "图片序号": [2], "区分特征": "暖米白哑光布面"},
                        ],
                    },
                    "详细描述": "280cm 三座带贵妃位纳米三防科技布模块化组合沙发，圆润厚实扶手配极细黑脚。",
                    "外观约束": [{"特征": "保持哑光科技布纹理与宽厚扶手轮廓不变形"}],
                    "操作步骤": ["泼洒咖啡形成水珠后用纸巾轻擦", "自然坐下测试高回弹坐垫"],
                    "注意事项": [],
                    "卖点": [
                        {"内容": "纳米三防一擦即净", "依据": "客户文字", "客户需求": "是", "边界": "客户声明"},
                        {"内容": "高回弹云感深坐深", "依据": "客户文字", "客户需求": "是", "边界": "资料称"},
                    ],
                    "禁写": ["100%永不损坏", "医疗认证"],
                },
                "图片角色": {
                    "商品参考图": [1, 2],
                    "商品图说明": [
                        {"图片序号": 1, "用途": "侧面结构", "限制": "不带入背景陈设"},
                        {"图片序号": 2, "用途": "米白色正面上屏外观", "限制": "横带只在背面，正面不出现"},
                    ],
                    "搭配参考": [],
                    "其他": [],
                },
                "疑点": [],
            }
        # Lean v20261208 step5 (check before step4)
        elif "# step5 导演快修" in ctx:
            obj = {
                "详细分镜剧本": (
                    "### 全片设定\n\nTikTok商品广告，15秒，9:16，720p，米白色三座带贵妃位模块化沙发，"
                    "鹿鹿日常穿搭，美式木庭院客厅明亮自然光，现场听感英文口播。\n\n"
                    "### 镜头01｜0.00–2.50 秒｜前3秒泼水反差钩子\n\n"
                    "- 画面：0.00秒空镜展示完整米白沙发全景，随后微距特写咖啡水珠滚落，鹿鹿微笑一纸擦净。\n"
                    "- 台词：0.20–2.30秒：Wait—coffee on a white sofa? Watch it wipe clean!\n"
                    "- 拍摄：中全景快切微距特写，自然窗光。\n\n"
                    "### 镜头02｜2.50–15.00 秒｜深坐感与促单收尾\n\n"
                    "- 画面：鹿鹿自然坐入沙发按压高回弹坐垫并面向镜头开口促单，保持完整米白沙发至片尾。\n"
                    "- 台词：2.80–14.50秒：Pet-proof fabric and cloud-deep comfort built for real life. Tap below now!\n"
                    "- 拍摄：45度中景缓拉至全景，保持结果窗口至结束。"
                ),
                "重做反馈落实情况": [
                    {"反馈": "前3秒加强泼水特写反差", "处理": "缩短镜头01至2.5秒并增加微距咖啡水珠擦净动作", "镜号": [1], "未修正原因": ""}
                ],
            }
        # Lean v20261208 step4
        elif "# step4 导演" in ctx:
            obj = {
                "创作资产补充建议": [],
                "详细分镜剧本": (
                    "### 全片设定\n\nTikTok商品广告，15秒，9:16，720p，米白色三座带贵妃位模块化沙发，"
                    "鹿鹿日常穿搭，美式木庭院客厅明亮自然光，现场听感英文口播。\n\n"
                    "### 镜头01｜0.00–3.50 秒｜首帧全景与防污展示\n\n"
                    "- 画面：0.00秒完整展示米白沙发全貌无遮挡，随后鹿鹿走近用纸巾擦拭咖啡水珠并开口说话。\n"
                    "- 台词：0.30–3.20秒：Wait—coffee on a white sofa? Watch it wipe clean in one second!\n"
                    "- 拍摄：中全景固定机位，明亮自然窗光。\n\n"
                    "### 镜头02｜3.50–10.00 秒｜深坐深回弹体验\n\n"
                    "- 画面：鹿鹿坐入米白沙发按压坐垫并开口讲解。\n"
                    "- 台词：3.80–9.60秒：Zero stain, pet-proof fabric, and cloud-deep modular comfort.\n"
                    "- 拍摄：45度中景，画面稳定。\n\n"
                    "### 镜头03｜10.00–15.00 秒｜完整结果与行动引导\n\n"
                    "- 画面：鹿鹿微笑面向镜头完成促单，保持完整沙发状态至片尾。\n"
                    "- 台词：10.20–14.60秒：Tap below now before our flash deal ends!\n"
                    "- 拍摄：缓拉全景，保持最终结果至结束。"
                ),
            }
        # Lean v20261208 step2 / step3
        elif "# step2 编剧" in ctx or "# step3 编剧快修" in ctx:
            obj = {
                "制作参数调整": {},
                "本片设定": {
                    "商品与版本": "三座带贵妃位模块化组合款 · 米白色 · 完整安装就位态开场",
                    "人物与造型": "鹿鹿，亲和自然，默认日常穿搭",
                    "场地与光线": "木质庭院客厅，明亮通透自然窗光",
                    "全片保持": ["米白色哑光科技布外观不变形", "同一主播现场听感口播"],
                    "客户要求的具体落实情况": [{"要求": "防水防猫抓", "镜号": [1, 2], "未落实原因": ""}],
                    "配时预算": {
                        "准备步骤镜号": [],
                        "完整流程依据": "",
                        "客户结果窗口": [{"要求": "防水防猫抓与深坐感结果", "镜号": 3, "开始秒": 10.0, "结束秒": 15.0}],
                    },
                    "主参考图片序号": [2],
                    "参考图说明": [],
                },
                "本片展示搭配": [],
                "镜头": [
                    {
                        "镜号": 1,
                        "开始秒": 0.0,
                        "结束秒": 3.5,
                        "作用": "首帧展示完整米白沙发全貌并展示防污一擦即净",
                        "画面": "0.00秒空镜展示米白沙发全貌，0.3秒鹿鹿入画站立于沙发右侧擦净水珠并开口说话。",
                        "口播": [{"文本": "Wait—coffee on a white sofa? Watch it wipe clean in one second!", "开始秒": 0.3, "结束秒": 3.2, "声画方式": "出镜同步"}],
                        "其他声画": "",
                        "拍摄": "中全景，明亮自然窗光",
                        "接续": "鹿鹿收起纸巾面向坐垫，下一镜自然入座",
                    },
                    {
                        "镜号": 2,
                        "开始秒": 3.5,
                        "结束秒": 10.0,
                        "作用": "展示高回弹深坐深与防猫抓科技布",
                        "画面": "鹿鹿坐入米白沙发右侧，左手按压坐垫展示回弹，开口逐词发音。",
                        "口播": [{"文本": "Zero stain, pet-proof fabric, and cloud-deep modular comfort.", "开始秒": 3.8, "结束秒": 9.6, "声画方式": "出镜同步"}],
                        "其他声画": "",
                        "拍摄": "45度中景，自然窗光",
                        "接续": "鹿鹿微抬身面向镜头，接入尾镜",
                    },
                    {
                        "镜号": 3,
                        "开始秒": 10.0,
                        "结束秒": 15.0,
                        "作用": "呈现整体客厅质感与行动引导",
                        "画面": "鹿鹿自然坐姿面向镜头微笑开口促单，保持米白沙发完整展示至片尾。",
                        "口播": [{"文本": "Tap below now before our flash deal ends!", "开始秒": 10.2, "结束秒": 14.6, "声画方式": "出镜同步"}],
                        "其他声画": "",
                        "拍摄": "全景，明亮通透自然光",
                        "接续": "保持片尾完成态至结束",
                    },
                ],
                "创作资产补充建议": [],
            }
        # Img2Vid step1
        elif "target_scenes" in ctx:
            obj = {
                "product_summary": "北欧三防科技布模块化沙发",
                "recommended_scene_count": 3,
                "scene_decision_reason": "多卖点大型家具产品，采用全景+防污细节+客厅生活3场景组合转化最高",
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

    def fake_ffmpeg_tiktok(*, shot_items, output_path, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(fake_mp4)
        return {
            "output_path": str(output_path),
            "total_duration_sec": sum(float(s.get("target_sec") or 3.5) for s in shot_items),
            "overlays_burned": True,
            "timeline_shots": [
                {"shot_no": s.get("shot_no", i + 1), "duration_sec": float(s.get("target_sec") or 3.5)}
                for i, s in enumerate(shot_items)
            ],
        }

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
    monkeypatch.setattr("app.pipelines.sofa_replicate.ffmpeg_compose_tiktok_ad", fake_ffmpeg_tiktok)
    monkeypatch.setattr("app.pipelines.sofa_replicate.probe_media_duration_ms", lambda *a, **kw: 2600)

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

    # Sofa Replication V2 (`clone`) is live by default; `drama` remains `coming`
    live_cfg = client.get("/api/v1/config/live").json()
    mod_map = {m["id"]: m["status"] for m in live_cfg["modules"]}
    assert mod_map["avatar"] == "live"
    assert mod_map["img2vid"] == "live"
    assert mod_map["clone"] == "live"
    assert mod_map["drama"] == "coming"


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
        json={"mode": "drama", "product_name": "待开放剧情模块校验", "image_asset_ids": [asset_id]},
    )
    assert blocked.status_code == 403


def test_anchor_lean_contracts_ai_diagnosis_and_versioned_redo(client, monkeypatch):
    _install_fake_providers(monkeypatch)

    up1 = client.post(
        "/api/v1/uploads",
        files={"file": ("grey_sofa.png", _make_png_bytes((140, 145, 150)), "image/png")},
    )
    up2 = client.post(
        "/api/v1/uploads",
        files={"file": ("cream_sofa.png", _make_png_bytes((235, 225, 210)), "image/png")},
    )
    assert up1.status_code == 200 and up2.status_code == 200
    asset_id_1 = up1.json()["asset_id"]
    asset_id_2 = up2.json()["asset_id"]

    res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "avatar",
            "product_name": "北欧三防科技布模块化沙发",
            "product_detail": "280cm 米白色/浅灰色三座带贵妃位，防水防猫抓",
            "image_asset_ids": [asset_id_1, asset_id_2],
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
        assert step_map[k]["validation_report"].get("prompt_set") == "anchor/lean/v20261208"
    # v20261208 checks: full normalized production params + primary color (#2 米白色) + supplemental structure ref (#1 浅灰色)
    assert step_map["step2"]["input_contract"]["制作参数"]["视频时长"] == 15
    assert step_map["step2"]["input_contract"]["制作参数"]["是否生成音频"] == "是"
    # 主参考由 step2 `本片设定.主参考图片序号` 决定（米白色 = 图2），其余商品图作结构补充
    assert step_map["step_final"]["input_contract"]["商品主参考序号"] == [2]
    assert step_map["step_final"]["input_contract"]["商品补充参考序号"] == [1]
    assert step_map["step_final"]["input_contract"]["其他参考序号"] == []
    assert "商品主参考" in step_map["step_final"]["output_contract"]["最终提示词"]
    assert "商品补充参考" in step_map["step_final"]["output_contract"]["最终提示词"]
    assert step_map["step0"]["input_contract"]["商品名称"] == "北欧三防科技布模块化沙发"
    assert "matching_images" not in step_map["step0"]["output_contract"]
    assert step_map["step_final"]["output_contract"]["最终提示词全文"].endswith(".txt")

    # 池图先上传：池序号 N 必须就是 @图片N（主播/场地排在池图之后）
    refs = step_map["step_final"]["input_contract"]["参考素材"]
    pool_refs = [r for r in refs if r["role"] == "pool"]
    assert [r["number"] for r in pool_refs] == [r["pool_index"] for r in pool_refs], pool_refs
    host_ref = next(r for r in refs if r["role"] == "host")
    assert host_ref["number"] == len(pool_refs) + 1
    final_prompt = step_map["step_final"]["output_contract"]["最终提示词"]
    assert f"@图片{len(pool_refs) + 1} ：主播身份" in final_prompt
    # 主参考是池图 2（米白色），它必须带的是 @图片2 而不是被主播顶掉
    primary_ref = next(r for r in pool_refs if "primary" in r["roles"])
    assert primary_ref["number"] == primary_ref["pool_index"] == 2
    assert "@图片2 ：商品主参考" in final_prompt
    # step1 的逐图说明要进最终提示词（step2 不再重复正背面/部件位置）
    assert "米白色正面上屏外观" in final_prompt
    assert "图示内容：" not in final_prompt
    # 步骤标签与 PE 文件名一致
    assert [step_map[k]["step_label"] for k in ("step0", "step1", "step2", "step3", "step4", "step_final")] == [
        "客户资料整理", "商品理解", "编剧", "编剧快修", "导演", "视频生成",
    ]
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

    # Pipeline A: 图生视频 (3 steps, AI auto-decides scene count & scenes, caption ON -> bottom_compact)
    live_mods = {m["id"]: m for m in client.get("/api/v1/config/live").json()["modules"]}
    assert live_mods["img2vid"]["name"] == "图生视频"
    i2v_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "img2vid",
            "product_name": "云朵模块化科技布沙发",
            "product_detail": "防水防猫抓，可拆洗；规格信息：参考价：$899 · 目标市场：US TikTok",
            "scene_style": "",
            "scene_count": None,
            "caption_style": {"enabled": True, "position": "bottom_compact"},
            "image_asset_ids": [asset_id],
            "params": {"duration": 15, "resolution": "1080p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert i2v_res.status_code == 200
    i2v = client.get(f"/api/v1/tasks/{i2v_res.json()['id']}").json()
    assert i2v["status"] == "completed"
    assert [s["step_key"] for s in i2v["steps"]] == ["i2v_scene_fusion", "i2v_storyboard_tts", "i2v_video_gen"]
    assert all(s["status"] == "succeeded" for s in i2v["steps"])
    assert i2v["steps"][0]["input_contract"]["scene_count"] == "auto"
    assert i2v["steps"][0]["output_contract"]["scene_count_mode"] == "ai_auto"
    assert i2v["steps"][0]["output_contract"]["scene_decision_reason"]
    assert len(i2v["steps"][0]["output_contract"]["fused_scenes"]) == 3
    assert i2v["steps"][2]["input_contract"]["caption_style"] == {"enabled": True, "position": "bottom_compact"}
    assert i2v["steps"][2]["queue_name"] == "render_queue"
    assert i2v["steps"][2]["tool_code"] == "local-remotion"
    assert i2v["steps"][2]["cost_yuan"] == 0.0
    assert i2v["steps"][2]["output_contract"]["render_engine"] == "remotion"
    assert i2v["video"] is not None

    # Pipeline A with manual scene_count=1 & caption OFF (bottom_compact disabled)
    i2v_1_res = client.post(
        "/api/v1/tasks",
        json={
            "mode": "img2vid",
            "product_name": "单场景测款沙发",
            "product_detail": "防水防猫抓，可拆洗",
            "scene_count": 1,
            "caption_style": {"enabled": False, "position": "bottom_compact"},
            "image_asset_ids": [asset_id],
            "params": {"duration": 15, "resolution": "1080p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert i2v_1_res.status_code == 200
    i2v_1 = client.get(f"/api/v1/tasks/{i2v_1_res.json()['id']}").json()
    assert i2v_1["status"] == "completed"
    assert i2v_1["steps"][0]["output_contract"]["scene_count_mode"] == "manual"
    assert len(i2v_1["steps"][0]["output_contract"]["fused_scenes"]) == 1
    assert i2v_1["steps"][2]["input_contract"]["caption_style"] == {"enabled": False, "position": "bottom_compact"}
    assert i2v_1["steps"][2]["output_contract"]["shots_count"] == 4
    assert i2v_1["steps"][2]["cost_yuan"] == 0.0

    # Sofa Video Replication V2 is live by default & exposes 5 markets + 4 viral blueprints
    live_cfg = client.get("/api/v1/config/live").json()
    clone_mod = next(m for m in live_cfg["modules"] if m["id"] == "clone")
    assert clone_mod["status"] == "live"
    assert len(live_cfg["sofa_markets"]) >= 5
    assert len(live_cfg["sofa_blueprints"]) >= 4

    # Pipeline C: Sofa Video Replication V2 (Pause at Keyframes -> Redraw Shot -> Approve -> Per-Shot Video -> Single-Shot Regen -> Hook Remix)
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
            "human_presence": "hands_only",
            "generation_mode": "per_shot",
            "pause_before_render": True,
            "reference_video_notes": "原爆款前2秒往白色沙发倒咖啡，纸巾一抹干净",
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert sofa_res.status_code == 200
    sofa_tid = sofa_res.json()["id"]
    sofa_paused = client.get(f"/api/v1/tasks/{sofa_tid}").json()
    assert sofa_paused["status"] == "paused"
    p_map = {s["step_key"]: s for s in sofa_paused["steps"]}
    assert p_map["rep_step3_keyframe_fusion"]["status"] == "succeeded"
    assert p_map["rep_step3_keyframe_fusion"]["output_contract"].get("master_anchor_asset_id")
    assert p_map["rep_step4_shot_video_tts"]["status"] == "pending"

    # Surgical ¥0.15 single-shot keyframe redraw
    rd = client.post(f"/api/v1/tasks/{sofa_tid}/shots/1/redraw-keyframe", json={"prompt_note": "阳光更通透"})
    assert rd.status_code == 200
    assert rd.json()["keyframe"]["version"] == 2

    # Approve keyframes with inline script edit -> resumes Step 4 (per-shot) -> Step 5 (TikTok packaging)
    app_res = client.post(
        f"/api/v1/tasks/{sofa_tid}/approve-keyframes",
        json={"shots": [{"shot_no": 1, "on_screen_hook_text": "ZERO STAIN MAGIC"}]},
    )
    assert app_res.status_code == 200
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
    assert len(sofa["steps"][4]["output_contract"]["shot_clips"]) >= 2
    assert sofa["video"] is not None

    # Surgical single-shot video regen (reuses other shots at ¥0!)
    sregen = client.post(
        f"/api/v1/tasks/{sofa_tid}/shots/2/regenerate-video",
        json={"fix_instruction": "加大坐垫慢回弹按压幅度"},
    )
    assert sregen.status_code == 200
    sregen_done = client.get(f"/api/v1/tasks/{sregen.json()['id']}").json()
    assert sregen_done["status"] == "completed"
    assert sregen_done["version"] == 2

    # Low-cost Hook Remix (reuses shots 2..N at ¥0, regenerates only Shot #1!)
    remix_res = client.post(f"/api/v1/tasks/{sofa_tid}/remix-hooks", json={"count": 3})
    assert remix_res.status_code == 200
    assert len(remix_res.json()["items"]) == 3
    assert remix_res.json()["reused_tail_shots"] >= 1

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
        if "# step3 编剧快修" in system_instruction and call_counter["step3_fails"] == 0:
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


def test_clean_image_for_yy_strips_wechat_trailing_bytes_and_extra_markers():
    from app.core.storage import clean_image_for_yy

    # 1. Clean baseline JPEG stays untouched byte-for-byte (preserves studio 4K TOS keys)
    buf = io.BytesIO()
    Image.new("RGB", (640, 640), (200, 180, 160)).save(buf, format="JPEG", quality=92)
    clean_jpg = buf.getvalue()
    assert clean_jpg.endswith(b"\xff\xd9")
    out_clean, mime_clean, _ = clean_image_for_yy(clean_jpg)
    assert out_clean is clean_jpg
    assert mime_clean == "image/jpeg"

    # 2. WeChat-saved JPEG carrying 24-byte proprietary trailer after EOI MUST be re-encoded cleanly
    wechat_trailer = b"\x9c\xea\xf7\r\x00\x00\x00\x00" + bytes(range(16))
    wechat_jpg = clean_jpg + wechat_trailer
    assert not wechat_jpg.endswith(b"\xff\xd9")
    out_fixed, mime_fixed, reason_fixed = clean_image_for_yy(wechat_jpg)
    assert out_fixed is not wechat_jpg
    assert mime_fixed == "image/jpeg"
    assert "container" in reason_fixed, reason_fixed
    assert out_fixed.startswith(b"\xff\xd8") and out_fixed.endswith(b"\xff\xd9")
    # Re-running on fixed output hits clean fast-path
    out_fixed2, _, _ = clean_image_for_yy(out_fixed)
    assert out_fixed2 is out_fixed

    # 3. PNG carrying trailing garbage after IEND MUST be sanitized to clean JPEG
    png_buf = io.BytesIO()
    Image.new("RGB", (600, 600), (120, 150, 180)).save(png_buf, format="PNG")
    dirty_png = png_buf.getvalue() + b"TRAILING_GARBAGE"
    out_png_fixed, mime_png_fixed, _ = clean_image_for_yy(dirty_png)
    assert out_png_fixed is not dirty_png
    assert mime_png_fixed == "image/jpeg"
    assert out_png_fixed.endswith(b"\xff\xd9")

    # 4. A clean 4K reference photo keeps its resolution (host/location refs are 4K on purpose)
    big_buf = io.BytesIO()
    Image.new("RGB", (3840, 3840), (190, 170, 150)).save(big_buf, format="JPEG", quality=92)
    out_4k, mime_4k, _ = clean_image_for_yy(big_buf.getvalue())
    assert mime_4k == "image/jpeg"
    with Image.open(io.BytesIO(out_4k)) as kept_im:
        assert max(kept_im.size) == 3840


def test_yy_client_504_idempotent_retry_and_html_error_cleanup(client, monkeypatch, tmp_path):
    import httpx
    from app.core.database import SessionLocal
    from app.providers.registry import ResolvedTool
    from app.providers.yy_client import YingyueVideoClient, format_yy_error

    # 1. Nginx HTML 504 page is stripped into clean plain text (no raw HTML tags)
    nginx_504 = "<html>\r\n<head><title>504 Gateway Time-out</title></head>\r\n<body><center><h1>504 Gateway Time-out</h1></center><hr><center>nginx</center></body></html>"
    cleaned_err = format_yy_error(504, nginx_504)
    assert "<" not in cleaned_err and ">" not in cleaned_err
    assert "504" in cleaned_err

    # 2. Transient 504 automatically retries with the EXACT SAME Idempotency-Key and succeeds
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 256
    seen_idem_keys: list[str] = []
    post_calls = {"n": 0}

    class FakeResp:
        def __init__(self, status_code: int, *, text: str = "", json_data=None, content: bytes = b""):
            self.status_code = status_code
            self.text = text
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            post_calls["n"] += 1
            seen_idem_keys.append((headers or {}).get("Idempotency-Key", ""))
            if post_calls["n"] == 1:
                return FakeResp(504, text=nginx_504)
            return FakeResp(200, json_data={"id": "yy_task_after_504_ok"})

        def get(self, url, headers=None, timeout=None):
            if url.endswith("/content"):
                return FakeResp(200, content=fake_mp4)
            return FakeResp(200, json_data={"id": "yy_task_after_504_ok", "status": "completed"})

    monkeypatch.setattr("app.providers.yy_client._get", FakeClient().get)
    monkeypatch.setattr("app.providers.yy_client._post_video",
                        lambda url, *, headers, body: FakeClient().post(url, headers=headers, json=body))
    monkeypatch.setattr("app.providers.yy_client.time.sleep", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.providers.yy_client.VolcTosClient.configured",
        property(lambda self: True),
    )
    monkeypatch.setattr(
        "app.providers.yy_client.VolcTosClient.ensure_uploaded_url",
        lambda self, p, **kw: ("https://tos.example/clean.jpg", "k/clean.jpg"),
    )

    tool = ResolvedTool(
        code="yy-v-z02g",
        name="Seedance 2.5",
        category="video_gen",
        provider="yingyue",
        is_local=False,
        model_name="yy-v-z02g",
        base_url="https://yingyue.video",
        api_key="yy-test-key",
        billing_mode="per_call",
        unit_price_yuan=Decimal("3.5"),
        input_token_price_per_1k=Decimal("0"),
        output_token_price_per_1k=Decimal("0"),
        capabilities={},
        extra_config={},
        enabled=True,
    )
    yy = YingyueVideoClient(tool)
    img_p = tmp_path / "p.jpg"
    img_p.write_bytes(_make_png_bytes())
    out_p = tmp_path / "out.mp4"
    with SessionLocal() as db:
        res = yy.generate_video(
            db,
            prompt="Test prompt",
            duration=15,
            ratio="9:16",
            resolution="720p",
            image_paths=[(img_p, None)],
            output_path=out_p,
            idempotency_seed="task_test_504:step_final:abc123",
            submit_retry_delays=(0, 0),
        )
    assert post_calls["n"] == 2
    assert len(seen_idem_keys) == 2 and seen_idem_keys[0] and seen_idem_keys[0] == seen_idem_keys[1]
    assert res["yy_task_id"] == "yy_task_after_504_ok"
    assert out_p.is_file()


@pytest.mark.parametrize("transient_inline", [False, True])
def test_yy_reference_dns_fallback_uses_uploaded_bytes_and_distinct_idempotency(client, monkeypatch, tmp_path, transient_inline):
    import base64
    from app.core.database import SessionLocal
    from app.providers.registry import get_tool
    from app.providers import yy_client

    uploaded_image = _make_png_bytes((10, 120, 30))
    uploaded_audio = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 24
    mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 256
    posts = []
    submitted = []

    class Response:
        def __init__(self, status, data=None, content=b""):
            self.status_code = status
            self.data = data
            self.text = json.dumps(data or {})
            self.content = content

        def json(self):
            return self.data

        def raise_for_status(self):
            assert self.status_code < 400

    class Http:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def post(self, url, headers=None, json=None):
            from copy import deepcopy
            posts.append((dict(headers), deepcopy(json)))
            if len(posts) == 1:
                return Response(400, {"error": {"code": "INVALID_REFERENCE", "message": "参考图域名无法解析：tos.example"}})
            if transient_inline and len(posts) == 2:
                return Response(504, {"error": "timeout"})
            return Response(200, {"id": "yy-inline-accepted"})

        def get(self, url, headers=None, timeout=None):
            if url.startswith("https://tos.example/"):
                return Response(200, content=uploaded_audio if url.endswith(".wav") else uploaded_image)
            if url.endswith("/content"):
                return Response(200, content=mp4)
            return Response(200, {"status": "completed"})

    monkeypatch.setattr(yy_client, "_get", Http().get)
    monkeypatch.setattr(yy_client, "_post_video",
                        lambda url, *, headers, body: Http().post(url, headers=headers, json=body))
    monkeypatch.setattr(yy_client.time, "sleep", lambda *a: None)
    monkeypatch.setattr(yy_client.VolcTosClient, "configured", property(lambda self: True))
    monkeypatch.setattr(yy_client.VolcTosClient, "ensure_uploaded_url",
                        lambda self, p, **kw: ("https://tos.example/" + Path(p).name, "k"))
    image = tmp_path / "ref.png"
    image.write_bytes(_make_png_bytes((200, 0, 0)))  # local source deliberately differs
    audio = tmp_path / "voice.wav"
    audio.write_bytes(uploaded_audio)
    with SessionLocal() as db:
        yy = yy_client.YingyueVideoClient(get_tool(db, "yy-v-z02g"))
        result = yy.generate_video(db, prompt="Test", duration=15, ratio="9:16", resolution="720p",
                                   image_paths=[(image, None)], audio_paths=[(audio, None)],
                                   output_path=tmp_path / "out.mp4", idempotency_seed="inline-test",
                                   submit_retry_delays=(0, 0) if transient_inline else (),
                                   on_submitted=lambda *args: submitted.append(args))
    assert len(posts) == (3 if transient_inline else 2)
    assert posts[0][1]["images"] == ["https://tos.example/ref.png"]
    assert base64.b64decode(posts[1][1]["images"][0].split(",", 1)[1]) == uploaded_image
    assert base64.b64decode(posts[1][1]["audios"][0].split(",", 1)[1]) == uploaded_audio
    assert posts[0][0]["Idempotency-Key"] != posts[1][0]["Idempotency-Key"]
    if transient_inline:
        assert posts[1] == posts[2]
    assert len(submitted) == 1
    assert result["reference_transport"] == "inline"
    assert result["model"] == posts[0][1]["model"] == posts[1][1]["model"]


@pytest.mark.parametrize("status,payload,allowed", [
    (400, {"error": "INVALID_REFERENCE 域名无法解析"}, True),
    (400, {"error": "INVALID_REFERENCE 图片格式错误"}, False),
    (400, {"id": "accepted", "error": "INVALID_REFERENCE DNS"}, False),
    (504, {"error": "INVALID_REFERENCE DNS"}, False),
    (403, {"error": "INVALID_REFERENCE DNS"}, False),
])
def test_yy_inline_fallback_requires_definite_dns_rejection(status, payload, allowed):
    import httpx
    from app.providers.yy_client import _reference_dns_rejected
    assert _reference_dns_rejected(httpx.Response(status, json=payload)) is allowed


@pytest.mark.parametrize("status", [200, 400, 504])
def test_yy_urllib_submission_preserves_payload_and_provider_errors(monkeypatch, status):
    from urllib.error import HTTPError
    from app.providers import yy_client

    payload = {"prompt": "背垫在前，弹力带在后", "images": ["https://tos.example/ref.png"],
               "audios": ["https://tos.example/voice.wav"], "model": "yy-v-z02g"}
    response_body = b'{"id":"accepted"}' if status == 200 else b'{"error":"rejected"}'

    def urlopen(request, timeout):
        assert request.method == "POST" and timeout == 180.0
        assert request.get_header("Authorization") == "Bearer test-key"
        assert request.get_header("Idempotency-key") == "same-key"
        assert request.get_header("User-agent") == "Python-urllib/3.9"
        assert request.data == json.dumps(payload, ensure_ascii=False).encode("utf-8")
        response = HTTPError(request.full_url, status, "test", {}, io.BytesIO(response_body))
        if status >= 400:
            raise response
        return response

    monkeypatch.setattr(yy_client.urllib.request, "urlopen", urlopen)
    response = yy_client._post_video("https://yingyue.video/v1/videos",
                                    headers={"Authorization": "Bearer test-key", "Idempotency-Key": "same-key"},
                                    body=payload)
    assert response.status_code == status and response.content == response_body
    assert response.json() == json.loads(response_body)


@pytest.mark.parametrize("during_read", [False, True])
def test_yy_urllib_timeout_enters_existing_transport_retry(monkeypatch, during_read):
    import httpx
    from urllib.error import HTTPError
    from app.providers import yy_client

    def fail(*args):
        raise TimeoutError("timed out")

    def urlopen(*args, **kwargs):
        if not during_read:
            fail()
        response = HTTPError("https://yingyue.video/v1/videos", 200, "test", {}, io.BytesIO())
        response.read = fail
        return response

    monkeypatch.setattr(yy_client.urllib.request, "urlopen", urlopen)
    with pytest.raises(httpx.ConnectError, match="timed out"):
        yy_client._post_video("https://yingyue.video/v1/videos", headers={}, body={})


@pytest.mark.parametrize("path,content", [
    ("/v1/models", b'{"data":[]}'),
    ("/v1/videos/existing-task", b'{"status":"completed"}'),
    ("/v1/videos/existing-task/content", b'\x00\x00\x00\x18ftypmp42\x00\x00'),
])
def test_yy_queries_and_download_use_urllib_without_resubmitting(monkeypatch, path, content):
    from urllib.error import HTTPError
    from app.providers import yy_client

    seen = []
    def urlopen(request, timeout):
        seen.append(request)
        assert request.method == "GET" and request.data is None
        assert request.full_url == "https://yingyue.video" + path
        assert request.get_header("Authorization") == "Bearer test-key"
        assert timeout == 300.0
        return HTTPError(request.full_url, 200, "test", {}, io.BytesIO(content))

    monkeypatch.setattr(yy_client.urllib.request, "urlopen", urlopen)
    response = yy_client._get("https://yingyue.video" + path,
                              headers={"Authorization": "Bearer test-key"}, timeout=300.0)
    assert len(seen) == 1 and response.content == content
    response.raise_for_status()


def test_reference_summary_preserves_view_boundaries_without_duplicate_instructions():
    from app.pipelines.lean_prompts import build_step_final_prompt
    text = build_step_final_prompt(director_script='### 全片设定\n测试', references=[
        {'number': 1, 'role': 'pool', 'roles': ['primary', 'matching'],
         'product_note': '正面完成态；椅子非售卖商品',
         'note': '参考对象：木椅（客户指定的搭配物，非售卖商品）。本片用法：完整安装操作。'},
        {'number': 2, 'role': 'pool', 'roles': ['supplement'],
         'product_note': '背面固定件；不能当作正面外观', 'usage': '重复的本片安装流程'},
        {'number': 3, 'role': 'pool', 'roles': ['supplement'], 'usage': '旧稿缺逐图说明时的底面边界'},
    ])
    assert text.count('- @图片1 ：') == 1
    assert '图里的木椅是本片搭配物' in text
    assert '背面固定件；不能当作正面外观' in text
    assert '旧稿缺逐图说明时的底面边界' in text
    assert '本片用法' not in text and '完整安装操作' not in text and '重复的本片安装流程' not in text


def test_production_overrides_report_rejected_values():
    """A typo in a workbench override must leave a trace, not fall back silently."""
    from app.pipelines.lean_prompts import normalize_v2_production

    warnings: list[str] = []
    effective = normalize_v2_production(
        {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        {"是否加字幕": "是", "口播量": "超高", "不存在的字段": "x", "拍摄与声音限制": []},
        warnings=warnings,
    )
    assert effective["是否加字幕"] == "是"
    assert effective["口播量"] == "高密度"  # rejected -> default
    joined = "；".join(warnings)
    assert joined, "expected at least one warning"
    assert "超高" in joined
    assert "不存在的字段" in joined
    # 空的 拍摄与声音限制 是合法值，不应产生告警
    assert "拍摄与声音限制" not in joined

    clean: list[str] = []
    normalize_v2_production(
        {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        {"是否加字幕": "是", "口播量": "适中"},
        warnings=clean,
    )
    assert clean == []


def test_lean_skill_context_follows_v20261208_policy():
    """step2 gets selected descriptions + three method excerpts; step4 gets nothing."""
    from app.pipelines.skill_loader import load_lean_skill_context

    class _Db:
        def get(self, _model, _key):
            return None

    writer = load_lean_skill_context(_Db(), "step2", "Z001", "C003", "P001")
    assert "主播档案（Z001）" in writer
    assert "### 1. 人物身份与气质" in writer
    assert "- 语音语言、" in writer
    assert "## 一、完整基础穿搭描述" in writer
    assert "## 一、用户提供的场地资料" in writer
    assert "## 二、视频使用规则与解释边界" in writer
    for name in ("goal-to-choice", "process-to-result", "information-sharing"):
        assert f"### 可选编剧方法摘录｜{name}" in writer
    # 1208 deliberately ships no full SKILL.md, no 14k demonstration handbook, no story case.
    assert "编剧 Skill：" not in writer
    assert "general-product-demonstration" not in writer
    assert "table-color-choice" not in writer
    assert "导演 Skill" not in writer

    assert load_lean_skill_context(_Db(), "step4", "Z001", "C003", "P001") == ""


def test_lean_skill_context_rejects_unmapped_custom_profiles():
    """1208 needs a known profile file; a custom ID must fail loudly, not silently drift."""
    from app.pipelines.skill_loader import load_lean_skill_context

    class _Db:
        def get(self, _model, _key):
            return None

    with pytest.raises(ValueError, match="只认内置主播档案"):
        load_lean_skill_context(_Db(), "step2", "Z900", "C003", "P001")
    with pytest.raises(ValueError, match="只认内置穿搭档案"):
        load_lean_skill_context(_Db(), "step2", "Z001", "C999", "P001")
    with pytest.raises(ValueError, match="只认内置场地档案"):
        load_lean_skill_context(_Db(), "step2", "Z001", "C003", "P900")


def test_max_output_tokens_resolution():
    """Per-model Admin override beats the global default; thinking shares this budget."""
    from types import SimpleNamespace

    from app.providers.llm_client import resolve_max_output_tokens

    def tool(extra: dict | None):
        return SimpleNamespace(extra_config=extra or {})

    assert resolve_max_output_tokens(tool(None)) == 131072
    assert resolve_max_output_tokens(tool(None), 8192) == 8192
    assert resolve_max_output_tokens(tool({"max_output_tokens": 262144}), 8192) == 262144
    assert resolve_max_output_tokens(tool({"max_output_tokens": 65536})) == 65536


def test_image_upload_rejects_oversized_reference(client, monkeypatch):
    """Reference images ship to the video model as-is, so the ceiling belongs to upload."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "MAX_IMAGE_UPLOAD_MB", 1)

    small = client.post(
        "/api/v1/uploads",
        files={"file": ("ok.png", _make_png_bytes((10, 20, 30)), "image/png")},
    )
    assert small.status_code == 200, small.text

    # 1.2 MB of incompressible noise passes as PNG data and exceeds the 1 MB ceiling
    import os
    big = _make_png_bytes((10, 20, 30), size=(900, 900))
    big = big + os.urandom(1200 * 1024)
    rejected = client.post("/api/v1/uploads", files={"file": ("big.png", big, "image/png")})
    assert rejected.status_code == 400
    assert "参考图片不能超过" in rejected.json()["detail"]


def test_reference_image_cleaning_preserves_resolution():
    """Host / location references are 4K on purpose; cleaning must not shrink them."""
    import io as _io

    from app.core.storage import clean_image_for_yy

    buf = _io.BytesIO()
    Image.new("RGB", (4096, 4096), (180, 170, 160)).save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()

    out, mime, reason = clean_image_for_yy(raw)
    assert Image.open(_io.BytesIO(out)).size == (4096, 4096), "long edge must not be capped"
    assert reason == ""
    assert mime == "image/jpeg"
    assert out is raw, "a clean 4K JPEG should pass through untouched"

    # Explicit opt-in still downsizes, for providers that start rejecting large files.
    capped, _, _ = clean_image_for_yy(raw, max_edge=2048)
    assert Image.open(_io.BytesIO(capped)).size == (2048, 2048)

    # Metadata is still stripped when present.
    with_exif = _io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "TestCam"
    Image.new("RGB", (2000, 1500), (10, 20, 30)).save(with_exif, format="JPEG", exif=exif)
    cleaned, _, reason_exif = clean_image_for_yy(with_exif.getvalue())
    assert "exif" in reason_exif
    assert not Image.open(_io.BytesIO(cleaned)).getexif()
    assert Image.open(_io.BytesIO(cleaned)).size == (2000, 1500)


def test_upload_normalizes_image_bytes_once(client):
    """Ingest is the only place images get rewritten; what lands in storage is final."""
    import hashlib
    import io as _io

    from PIL import Image

    # PNG with trailing garbage + EXIF-bearing JPEG both get normalized to a clean JPEG.
    png_buf = _io.BytesIO()
    Image.new("RGB", (900, 700), (90, 120, 150)).save(png_buf, format="PNG")
    dirty = png_buf.getvalue() + b"TRAILING_GARBAGE"

    res = client.post("/api/v1/uploads", files={"file": ("shot.png", dirty, "image/png")}, data={"category": "product"})
    assert res.status_code == 200, res.text
    asset = res.json()
    assert asset["content_type"] == "image/jpeg"
    assert asset["filename"].endswith(".jpg"), asset["filename"]
    assert asset["meta"].get("image_normalized") is True
    assert "container" in (asset["meta"].get("normalized_reason") or ""), asset["meta"]
    assert (asset["width"], asset["height"]) == (900, 700)

    stored = client.get(asset["url"]).content
    assert stored.startswith(b"\xff\xd8") and stored.endswith(b"\xff\xd9")
    assert asset["size_bytes"] == len(stored)
    assert asset["sha256"] == hashlib.sha256(stored).hexdigest()

    # A clean 4K JPEG is not re-encoded and keeps its resolution.
    big_buf = _io.BytesIO()
    Image.new("RGB", (4096, 3072), (200, 190, 180)).save(big_buf, format="JPEG", quality=90)
    big = big_buf.getvalue()
    res2 = client.post("/api/v1/uploads", files={"file": ("room.jpg", big, "image/jpeg")})
    assert res2.status_code == 200, res2.text
    asset2 = res2.json()
    assert (asset2["width"], asset2["height"]) == (4096, 3072)
    assert asset2["size_bytes"] == len(big)
    assert asset2["meta"].get("image_normalized") is None

    # Re-uploading the same dirty file dedups onto the normalized asset.
    again = client.post("/api/v1/uploads", files={"file": ("shot.png", dirty, "image/png")}, data={"category": "product"})
    assert again.status_code == 200
    assert again.json()["asset_id"] == asset["asset_id"]
    assert again.json()["deduplicated"] is True


def test_upload_rejects_unreadable_image(client):
    res = client.post("/api/v1/uploads", files={"file": ("broken.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "image/png")})
    assert res.status_code == 400
    assert "图片无法解析" in res.json()["detail"]


def test_progressive_jpeg_is_not_recompressed():
    """Progressive is a standard encoding, not a defect: it must pass through byte-for-byte."""
    import io as _io

    from app.core.storage import clean_image_for_yy

    buf = _io.BytesIO()
    Image.new("RGB", (1600, 1200), (120, 130, 140)).save(buf, format="JPEG", quality=95, progressive=True)
    progressive = buf.getvalue()

    opened = Image.open(_io.BytesIO(progressive))
    assert bool(opened.info.get("progressive")), "fixture must actually be progressive"

    out, mime, reason = clean_image_for_yy(progressive)
    assert out is progressive, "progressive JPEG must not be re-encoded"
    assert reason == ""
    assert mime == "image/jpeg"
    assert Image.open(_io.BytesIO(out)).size == (1600, 1200)


def test_grayscale_passes_through_and_cmyk_is_converted():
    """Grayscale is a valid encoding; CMYK is a different colour space and must be converted."""
    import io as _io

    from app.core.storage import clean_image_for_yy

    for fmt, save_kw in (("JPEG", {}), ("PNG", {})):
        buf = _io.BytesIO()
        Image.new("L", (1200, 900), 128).save(buf, format=fmt, **save_kw)
        raw = buf.getvalue()
        out, mime, reason = clean_image_for_yy(raw)
        assert out is raw, f"grayscale {fmt} must not be re-encoded"
        assert reason == ""
        assert mime == ("image/jpeg" if fmt == "JPEG" else "image/png")
        assert Image.open(_io.BytesIO(out)).mode == "L"

    cmyk_buf = _io.BytesIO()
    Image.new("CMYK", (1200, 900), (0, 120, 200, 10)).save(cmyk_buf, format="JPEG")
    out, mime, reason = clean_image_for_yy(cmyk_buf.getvalue())
    assert "mode" in reason, reason
    assert mime == "image/jpeg"
    assert Image.open(_io.BytesIO(out)).mode == "RGB"


def test_video_model_pool_is_scoped_by_engine(client):
    """fast = Seedance 2.0 only; high = 2.5 then MAGI; 1080p = MAGI only."""
    from app.core.database import SessionLocal
    from app.models.entities import YYModelCatalog
    from app.providers.yy_client import select_yy_candidates

    db = SessionLocal()
    try:
        s72d = db.get(YYModelCatalog, "yy-v-s72d")
        assert s72d is not None
        s72d.status = "available"  # the shipped snapshot marks it unavailable
        db.commit()

        req = dict(prompt_len=3000, image_count=6, audio_count=1, ratio="9:16", duration=15)

        fast = select_yy_candidates(db, requested_model_id=None, allowed_families=["seedance-2.0"],
                                    resolution="720p", tier_scoped=True, **req)
        assert fast, "fast tier must have candidates"
        assert {c.family for c in fast} == {"seedance-2.0"}, [c.variant_id for c in fast]

        # 720p is an exact match: a 1080p-only model must never be bought for it.
        high = select_yy_candidates(db, requested_model_id="yy-v-z02g", allowed_families=["seedance-2.5", "magi-2"],
                                    resolution="720p", tier_scoped=True, **req)
        assert high and {c.family for c in high} == {"seedance-2.5"}, [c.variant_id for c in high]
        assert all(c.resolution == "720p" for c in high)
        assert high[0].variant_id == "yy-v-z02g"

        hd = select_yy_candidates(db, requested_model_id="yy-v-z02g", allowed_families=["seedance-2.5", "magi-2"],
                                  resolution="1080p", tier_scoped=True, **req)
        assert hd, "1080p must still find a model"
        assert {c.family for c in hd} == {"magi-2"}, [c.variant_id for c in hd]
        assert all(c.resolution == "1080p" for c in hd)

        # No explicit model: the tier pool still cannot leak into another family.
        leaked = select_yy_candidates(db, requested_model_id=None, allowed_families=["seedance-2.0"],
                                      resolution="720p", tier_scoped=True, **req)
        assert leaked and {c.family for c in leaked} == {"seedance-2.0"}
    finally:
        db.close()


def test_engine_rejects_unsupported_resolution(client):
    """1080p is MAGI-only, so a Seedance-2.0-only tier must fail before any LLM call."""
    up = client.post("/api/v1/uploads", files={"file": ("p.png", _make_png_bytes(), "image/png")})
    asset_id = up.json()["asset_id"]
    bad = client.post(
        "/api/v1/tasks",
        json={
            "mode": "avatar",
            "product_name": "测试商品",
            "product_detail": "测试详情",
            "image_asset_ids": [asset_id],
            "engine_tier": "fast",
            "params": {"duration": 15, "resolution": "1080p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert bad.status_code == 400
    assert "该档位只支持" in bad.json()["detail"]


def test_catalog_sync_guards_against_partial_payload(client, monkeypatch):
    """A truncated plaza response must not disable the rest of the catalog."""
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models.entities import YYModelCatalog
    from app.providers import yy_client

    class _Resp:
        status_code = 200
        text = ""

        def json(self):
            return {
                "data": [
                    {
                        "id": "yy-v-z02g",
                        "media_type": "video",
                        "series": "Seedance 2.5",
                        "label": "Seedance 2.5",
                        "resolutions": ["720p"],
                        "pricing": [{"resolution": "720p", "duration": 15, "yuan": 3.9}],
                        "durations": [5, 10, 15],
                        "ratios": ["9:16"],
                        "max_images": 30,
                        "max_videos": 3,
                        "max_audios": 10,
                        "max_prompt_chars": 45000,
                    }
                ]
            }

    monkeypatch.setattr(yy_client, "_get", lambda *a, **k: _Resp())
    monkeypatch.setattr(yy_client, "_plaza_models", lambda **kw: {"yy-v-z02g": {}})

    db = SessionLocal()
    try:
        others = [r.variant_id for r in db.scalars(select(YYModelCatalog)).all() if r.variant_id != "yy-v-z02g"]
        available_before = [r.variant_id for r in db.scalars(select(YYModelCatalog)).all() if r.status == "available"]
        assert available_before, "catalog should be seeded from config/yy/models.json"

        result = yy_client._sync_from_v1_models_api(db)
        assert result and result["synced"] == 1
        assert result["skipped_disable"] is True

        db.expire_all()
        still_available = {r.variant_id for r in db.scalars(select(YYModelCatalog)).all() if r.status == "available"}
        assert set(available_before) <= still_available, "partial payload must not disable other variants"
        assert "yy-v-z02g" in still_available
        assert float(db.get(YYModelCatalog, "yy-v-z02g").price_yuan) == 3.9
        assert any("3.8" in c or "3.9" in c for c in result["changes"]["repriced"]), result["changes"]
    finally:
        db.close()


def test_catalog_sync_periodic_path_never_scrapes(client, monkeypatch):
    from app.core.database import SessionLocal
    from app.providers import yy_client

    def boom(*_a, **_k):
        raise RuntimeError("network down")

    monkeypatch.setattr(yy_client, "_sync_from_v1_models_api", boom)
    monkeypatch.setattr(yy_client.urllib.request, "urlopen", boom)

    db = SessionLocal()
    try:
        result = yy_client.sync_yy_plaza_to_db(db, allow_scrape=False)
        assert result["ok"] is False
        assert result["synced"] == 0
    finally:
        db.close()


def test_internal_codes_strip_without_leaving_empty_brackets():
    """`鹿鹿（Z001）` must not become `鹿鹿（）` once the internal code is removed."""
    from app.pipelines.lean_prompts import strip_internal_codes

    assert strip_internal_codes("主播鹿鹿（Z001），穿蓝灰色连衣裙") == "主播鹿鹿，穿蓝灰色连衣裙"
    assert strip_internal_codes("主播鹿鹿(Z001)穿C002") == "主播鹿鹿穿"
    assert strip_internal_codes("主体（P001/C002）与C003") == "主体与"
    assert strip_internal_codes("鹿鹿 ( Z001 | C002 ) 出镜") == "鹿鹿出镜"
    # A bracket that never held a code is left alone.
    assert strip_internal_codes("正常（无编号）文本") == "正常（无编号）文本"


def test_engine_tier_provider_defaults_for_haomao(client):
    """极速档=seedance-2.0@480p，高质档=seedance-2.5-flash@720p；影跃档位保持原样。"""
    from app.core.database import SessionLocal
    from app.core.video_tiers import get_engine_row, pick_resolution, resolve_video_provider, tier_plan
    from app.models.entities import ModelTool

    db = SessionLocal()
    try:
        high = get_engine_row(db, "high")
        fast = get_engine_row(db, "fast")
        assert high and fast

        high_plan = tier_plan(high, "haomao")
        assert high_plan["model"] == "seedance-2.5-flash"
        assert high_plan["resolutions"] == ["720p"]
        assert high_plan["families"] == ["seedance-2.5"]

        fast_plan = tier_plan(fast, "haomao")
        assert fast_plan["model"] == "seedance-2.0"
        assert fast_plan["resolutions"] == ["480p"]
        assert fast_plan["families"] == ["seedance-2.0"]

        # Yingyue keeps its previous models and resolutions.
        assert tier_plan(high, "yingyue")["model"] == "yy-v-z02g"
        assert tier_plan(fast, "yingyue")["resolutions"] == ["720p"]

        # The workbench always submits 720p; the fast Haomao tier owns 480p instead.
        assert pick_resolution("720p", fast_plan, fast) == ("480p", "720p")
        # 720p is native on the high Haomao tier, so nothing changes.
        assert pick_resolution("720p", high_plan, high) == ("720p", None)
        # 1080p is outside the fast tier: keep it so task creation rejects it.
        assert pick_resolution("1080p", fast_plan, fast) == ("1080p", None)

        # Provider inference from the chosen model row.
        assert resolve_video_provider(db, pipeline_type="anchor_lean", engine_row=high,
                                      video_model_id="seedance-2.5-flash") == "haomao"
        assert resolve_video_provider(db, pipeline_type="anchor_lean", engine_row=high,
                                      video_model_id="yy-v-z02g") == "yingyue"

        # Tier default models must exist as selectable tools (otherwise the snapshot
        # would point at a code the registry cannot resolve).
        for code in ("seedance-2.0", "seedance-2.5-flash"):
            row = db.query(ModelTool).filter(ModelTool.code == code).first()
            assert row is not None and row.provider == "haomao" and row.enabled
    finally:
        db.close()


def test_task_snapshot_freezes_haomao_tier_model_and_resolution(client, monkeypatch):
    """创建任务时按 provider 落到档位模型，并把清晰度与模型族冻结进快照。"""
    import app.api.v1.tasks as tasks_mod
    from app.core.database import SessionLocal
    from app.models.entities import Task

    monkeypatch.setattr(tasks_mod, "dispatch_next_pending_step", lambda task_id: None)

    up = client.post("/api/v1/uploads", files={"file": ("p.png", _make_png_bytes(), "image/png")})
    asset_id = up.json()["asset_id"]

    def create(tier: str, resolution: str):
        resp = client.post(
            "/api/v1/tasks",
            json={
                "mode": "avatar",
                "product_name": "测试商品",
                "product_detail": "测试详情",
                "image_asset_ids": [asset_id],
                "engine_tier": tier,
                "video_provider": "haomao",
                "params": {"duration": 15, "resolution": resolution, "ratio": "9:16", "language": "英文"},
            },
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["task_id"]

    fast_id = create("fast", "720p")
    high_id = create("high", "720p")

    db = SessionLocal()
    try:
        fast = db.get(Task, fast_id)
        assert fast.input_snapshot["video_provider"] == "haomao"
        assert fast.input_snapshot["video_model_id"] == "seedance-2.0"
        assert fast.input_snapshot["params"]["resolution"] == "480p"
        assert fast.input_snapshot["resolution_adjusted_from"] == "720p"
        assert fast.input_snapshot["video_families"] == ["seedance-2.0"]
        assert "480p" in fast.spec_summary

        high = db.get(Task, high_id)
        assert high.input_snapshot["video_model_id"] == "seedance-2.5-flash"
        assert high.input_snapshot["params"]["resolution"] == "720p"
        assert high.input_snapshot["video_families"] == ["seedance-2.5"]
        assert "resolution_adjusted_from" not in high.input_snapshot
    finally:
        db.close()


def test_default_provider_stays_yingyue(client, monkeypatch):
    """不指定 provider 时仍走影跃默认档位（绑定与档位都没被好猫影响）。"""
    import app.api.v1.tasks as tasks_mod
    from app.core.database import SessionLocal
    from app.models.entities import Task

    monkeypatch.setattr(tasks_mod, "dispatch_next_pending_step", lambda task_id: None)
    up = client.post("/api/v1/uploads", files={"file": ("p.png", _make_png_bytes(), "image/png")})
    asset_id = up.json()["asset_id"]
    resp = client.post(
        "/api/v1/tasks",
        json={
            "mode": "avatar",
            "product_name": "测试商品",
            "product_detail": "测试详情",
            "image_asset_ids": [asset_id],
            "engine_tier": "high",
            "params": {"duration": 15, "resolution": "720p", "ratio": "9:16", "language": "英文"},
        },
    )
    assert resp.status_code == 200, resp.text
    db = SessionLocal()
    try:
        task = db.get(Task, resp.json()["task_id"])
        assert task.input_snapshot["video_provider"] == "yingyue"
        assert task.input_snapshot["video_model_id"] == "yy-v-z02g"
        assert task.input_snapshot["params"]["resolution"] == "720p"
        assert task.input_snapshot["video_families"] == ["seedance-2.5", "magi-2"]
    finally:
        db.close()


def test_reasoning_effort_is_sent_only_to_openai_compatible_tools(monkeypatch):
    """binding.params.reasoning_effort must become `thinking` on Ark, and stay off Gemini."""
    from decimal import Decimal

    from app.providers import llm_client
    from app.providers.registry import ResolvedTool

    sent: list[dict] = []

    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _Client:
        def __init__(self, payload):
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, url, headers=None, json=None):
            sent.append({"url": url, "body": json})
            return _Resp(self._payload)

    def _tool(provider: str, base_url: str, model: str) -> ResolvedTool:
        return ResolvedTool(
            code=model, name=model, category="llm_multimodal", provider=provider,
            model_name=model, is_local=False, base_url=base_url, api_key="k",
            billing_mode="per_call", unit_price_yuan=Decimal("0.06"),
            input_token_price_per_1k=None, output_token_price_per_1k=None,
            capabilities={}, extra_config={}, enabled=True,
        )

    ark = _tool("openai_relay", "https://ark.cn-beijing.volces.com/api/v3", "deepseek-v4-1-flash-261017")
    gem = _tool("gemini_relay", "https://relay.example/v1beta", "gemini-3.1-pro-preview")

    # Ark: effort high -> thinking enabled + reasoning_effort echoed
    monkeypatch.setattr(llm_client, "_create_http", lambda timeout=240.0: _Client(
        {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                   "completion_tokens_details": {"reasoning_tokens": 321}}}))
    res = llm_client._call_single_tool(ark, system_instruction="s", user_text="u",
                                       response_json=True, reasoning_effort="high")
    assert sent[-1]["body"]["thinking"] == {"type": "enabled"}
    assert sent[-1]["body"]["reasoning_effort"] == "high"
    # thinking tokens live under completion_tokens_details on Ark
    assert res["thought_tokens"] == 321
    assert res["reasoning_effort"] == "high"

    # Ark: off -> thinking disabled
    llm_client._call_single_tool(ark, system_instruction="s", user_text="u",
                                 response_json=True, reasoning_effort="off")
    assert sent[-1]["body"]["thinking"] == {"type": "disabled"}

    # Gemini keeps its own body: no thinking field at all
    monkeypatch.setattr(llm_client, "_create_http", lambda timeout=240.0: _Client(
        {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}, "finishReason": "STOP"}],
         "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3, "thoughtsTokenCount": 77}}))
    res2 = llm_client._call_single_tool(gem, system_instruction="s", user_text="u",
                                        response_json=True, reasoning_effort="high")
    assert "thinking" not in sent[-1]["body"]
    assert "reasoning_effort" not in sent[-1]["body"]["generationConfig"]
    assert res2["thought_tokens"] == 77


def test_llm_presets_switch_every_step_at_once(client):
    """A preset is one click: every binding is rewritten, and switching back restores Gemini."""
    presets = client.get("/api/v1/admin/llm-presets").json()
    names = {i["name"] for i in presets["items"]}
    assert names == {"google", "ark", "mixed"}, names
    # A fresh database adopts Ark when its key is configured, Gemini otherwise. Pin the
    # expected starting point to that rule so this switch test is host-independent.
    from app.core.config import get_settings

    assert presets["active"] == ("ark" if get_settings().ARK_API_KEY else "google")

    def binding(step: str) -> dict:
        rows = client.get("/api/v1/admin/pipeline-bindings").json()["items"]
        return next(b for b in rows if b["pipeline_type"] == "anchor_lean" and b["step_key"] == step)

    applied = client.post("/api/v1/admin/llm-presets/ark/apply", json={})
    assert applied.status_code == 200
    assert set(applied.json()["applied"]) == {"step0", "step1", "step2", "step3", "step4", "step5"}

    step2 = binding("step2")
    assert step2["primary_tool_code"] == "ark-deepseek-v4-flash"
    assert step2["params"]["reasoning_effort"] == "high"
    assert client.get("/api/v1/admin/llm-presets").json()["active"] == "ark"

    # `ark` mirrors ai_for_ads' lean plan across all steps
    assert binding("step0")["primary_tool_code"] == "ark-deepseek-v4-flash"
    assert binding("step0")["params"]["reasoning_effort"] == "high"
    assert binding("step1")["primary_tool_code"] == "ark-doubao-seed-2-1-pro"
    assert binding("step1")["params"]["reasoning_effort"] == "medium"
    assert binding("step3")["params"]["reasoning_effort"] == "off"

    # `mixed`: 编剧链路走方舟，导演留 Gemini
    client.post("/api/v1/admin/llm-presets/mixed/apply", json={})
    assert binding("step2")["primary_tool_code"] == "ark-deepseek-v4-flash"
    assert binding("step3")["primary_tool_code"] == "ark-deepseek-v4-flash"
    assert binding("step3")["params"]["reasoning_effort"] == "off"
    assert binding("step4")["primary_tool_code"] == "gemini-3.1-pro-preview"
    assert "reasoning_effort" not in (binding("step4")["params"] or {})

    client.post("/api/v1/admin/llm-presets/google/apply", json={})
    assert binding("step2")["primary_tool_code"] == "gemini-3.1-pro-preview"
    assert "reasoning_effort" not in (binding("step2")["params"] or {})

    assert client.post("/api/v1/admin/llm-presets/nope/apply", json={}).status_code == 404


def test_preset_can_be_saved_from_current_bindings(client):
    client.post("/api/v1/admin/llm-presets/ark/apply", json={})
    saved = client.post("/api/v1/admin/llm-presets/save", json={"name": "my-plan", "label": "临时方案"})
    assert saved.status_code == 200
    items = {i["name"]: i for i in client.get("/api/v1/admin/llm-presets").json()["items"]}
    assert items["my-plan"]["label"] == "临时方案"
    assert items["my-plan"]["steps"]["step2"]["primary"] == "ark-deepseek-v4-flash"
    client.post("/api/v1/admin/llm-presets/google/apply", json={})


def test_ark_preset_matches_ai_for_ads_direct_temperatures(client):
    """ai_for_ads' direct runner: 0.3 for step0/step1, 0.5 otherwise, 0.2 for the review step."""
    items = {i["name"]: i for i in client.get("/api/v1/admin/llm-presets").json()["items"]}
    steps = items["ark"]["steps"]
    expected = {"step0": 0.3, "step1": 0.3, "step2": 0.5, "step3": 0.2, "step4": 0.5, "step5": 0.5}
    assert {k: steps[k]["params"]["temperature"] for k in expected} == expected
    assert steps["step2"]["params"]["reasoning_effort"] == "high"
    assert steps["step3"]["params"]["reasoning_effort"] == "off"


def test_sofa_and_img2vid_routing_keep_legacy_behaviour(client):
    """复刻/图生视频 must not inherit the workbench's tier-scoped routing.

    Their video step passes a resolution but no allowlist and no `tier_scoped`, so the
    candidate list must still be "primary family all + cheapest of each fallback family",
    and a 720p request may still fall back to a 1080p model.
    """
    from app.core.database import SessionLocal
    from app.providers.yy_client import select_yy_candidates

    db = SessionLocal()
    try:
        req = dict(prompt_len=3000, image_count=6, audio_count=1, ratio="9:16", duration=15)

        legacy = select_yy_candidates(db, requested_model_id=None, resolution="720p", **req)
        families = {c.family for c in legacy}
        # 720p must NOT filter on resolution for these pipelines: MAGI is 1080p and stays eligible.
        assert "magi-2" in families, [c.variant_id for c in legacy]
        # …and each fallback family contributes at most one candidate.
        assert sum(1 for c in legacy if c.family == "magi-2") <= 1
        assert sum(1 for c in legacy if c.family == "seedance-2.0") <= 1

        # The same call under the workbench flag drops the 1080p fallback entirely.
        tiered = select_yy_candidates(db, requested_model_id=None, resolution="720p",
                                      allowed_families=["seedance-2.5", "magi-2"], tier_scoped=True, **req)
        assert {c.family for c in tiered} == {"seedance-2.5"}, [c.variant_id for c in tiered]
    finally:
        db.close()


def test_cancellation_helpers_and_video_abort(client):
    """The server-side cancel feature: a cancelled task raises, and video submit aborts before HTTP."""
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models.entities import Task
    from app.pipelines.contracts import TaskCancelledError, ensure_not_cancelled, is_task_cancelled
    from app.providers import yy_client
    from app.providers.registry import ResolvedTool
    from decimal import Decimal

    db = SessionLocal()
    try:
        row = Task(id="task_cancel_check", name="取消测试", pipeline_type="anchor_lean",
                   mode_label="口播带货", status="running", progress=10, user_id="u_admin",
                   input_snapshot={}, credits_cost=0, engine_tier="high")
        db.add(row)
        db.commit()
        assert is_task_cancelled(row.id) is False
        row.cancel_requested = True
        db.commit()
        assert is_task_cancelled(row.id) is True
        try:
            ensure_not_cancelled(row.id)
        except TaskCancelledError:
            pass
        else:
            raise AssertionError("cancelled task must raise")
    finally:
        db.close()

    # A cancelled shot must not even reach the submit HTTP call.
    tool = ResolvedTool(
        code="yy-v-z02g", name="yy", category="video_gen", provider="yingyue",
        model_name="yy-v-z02g", is_local=False, base_url="https://yingyue.video",
        api_key="k", billing_mode="per_call", unit_price_yuan=Decimal("3.5"),
        input_token_price_per_1k=None, output_token_price_per_1k=None,
        capabilities={}, extra_config={}, enabled=True,
    )

    def _boom(*_a, **_k):
        raise AssertionError("should not open HTTP for a cancelled task")

    import httpx
    original = yy_client._urllib_request
    yy_client._urllib_request = _boom
    try:
        client_obj = yy_client.YingyueVideoClient(tool)
        try:
            client_obj.generate_video(
                None, prompt="p", duration=15, ratio="9:16", resolution="720p",
                image_paths=[], audio_paths=[], output_path=__import__("pathlib").Path("/tmp/x.mp4"),
                should_cancel=lambda: True,
            )
        except yy_client.TaskCancelledError:
            pass
        else:
            raise AssertionError("cancelled video submit must abort")
    finally:
        yy_client._urllib_request = original


def test_hd_tier_creates_1080p_magi_task(client, monkeypatch):
    """1080p is its own tier: default MAGI model, MAGI family only, and 720p is rejected."""
    import app.api.v1.tasks as tasks_mod
    from app.core.database import SessionLocal
    from app.models.entities import PlatformConfig, Task

    monkeypatch.setattr(tasks_mod, "dispatch_next_pending_step", lambda task_id: None)

    up = client.post("/api/v1/uploads", files={"file": ("p.png", _make_png_bytes(), "image/png")})
    asset_id = up.json()["asset_id"]

    base = {
        "mode": "avatar",
        "product_name": "测试商品",
        "product_detail": "测试详情",
        "image_asset_ids": [asset_id],
        "engine_tier": "hd",
        "params": {"duration": 15, "resolution": "1080p", "ratio": "9:16", "language": "英文"},
    }
    ok = client.post("/api/v1/tasks", json=base)
    assert ok.status_code == 200, ok.text
    tid = ok.json()["id"]

    db = SessionLocal()
    try:
        engines = {e["id"]: e for e in db.get(PlatformConfig, "engines").value}
        assert "hd" in engines, "hd 档位必须写进配置"
        hd = engines["hd"]
        assert hd["video_model"] == "yy-v-m18k"
        assert hd["allowed_resolutions"] == ["1080p"]
        assert hd["allowed_families"] == ["magi-2"]
        assert not (hd.get("llm_model") or "").strip(), "空 llm_model 表示沿用每步绑定"

        snap = db.get(Task, tid).input_snapshot
        assert snap["video_model_id"] == "yy-v-m18k"
        assert snap["video_families"] == ["magi-2"]
        assert snap["params"]["resolution"] == "1080p"
        # Empty llm_model must not force one model onto every step.
        assert snap.get("override_llm_tool") in (None, "")
    finally:
        db.close()

    # The same tier must refuse 720p instead of silently rendering it.
    bad = client.post("/api/v1/tasks", json={**base, "params": {**base["params"], "resolution": "720p"}})
    assert bad.status_code == 400
    assert "1080p" in bad.json()["detail"]


def test_hd_tier_falls_back_within_magi_family(client):
    """If yy-v-m18k is unavailable, other MAGI models must be picked instead of failing."""
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models.entities import YYModelCatalog
    from app.providers.yy_client import select_yy_candidates

    db = SessionLocal()
    try:
        req = dict(prompt_len=2400, image_count=6, audio_count=1, ratio="9:16", duration=15)

        # Guarantee a second available MAGI model so "fall back inside the family" is testable
        # even when the shipped snapshot is thin.
        from decimal import Decimal
        spare = db.get(YYModelCatalog, "yy-v-test-magi-spare")
        if spare is None:
            db.add(YYModelCatalog(
                variant_id="yy-v-test-magi-spare", family="magi-2", label="测试用 MAGI 备用",
                status="available", resolution="1080p", max_prompt_chars=20000,
                price_yuan=Decimal("3.95"), durations=[4, 5, 10, 15, 30],
                ratios=["9:16", "16:9", "1:1"], max_images=10, max_videos=3, max_audios=5,
                aliases=["yy-v-test-magi-spare"], meta={},
            ))
            db.commit()

        # The local catalog snapshot may lag the live plaza, so assert the contract rather than
        # a specific id: whichever MAGI model is available must serve the 1080p request.
        first = select_yy_candidates(db, requested_model_id="yy-v-m18k", allowed_families=["magi-2"],
                                     resolution="1080p", tier_scoped=True, **req)
        assert first, "1080p 必须有候选"
        assert {c.family for c in first} == {"magi-2"}
        assert all(c.resolution == "1080p" for c in first)
        if db.get(YYModelCatalog, "yy-v-m18k") is not None:
            assert first[0].variant_id == "yy-v-m18k", "默认型号可用时必须排第一"

        chosen = first[0].variant_id
        db.get(YYModelCatalog, chosen).status = "unavailable"
        db.commit()
        fallback = select_yy_candidates(db, requested_model_id="yy-v-m18k", allowed_families=["magi-2"],
                                        resolution="1080p", tier_scoped=True, **req)
        assert fallback, "必须能在家族内顺延"
        assert all(c.variant_id != chosen for c in fallback)
        assert {c.family for c in fallback} == {"magi-2"}
        assert all(c.resolution == "1080p" for c in fallback)
    finally:
        db.close()


def test_hd_tier_is_hidden_from_picker_but_usable_via_api(client):
    """页面不展示 1080p 档，但接口可用；队列徽标只给显式标记的档位。"""
    from app.core.database import SessionLocal
    from app.models.entities import PlatformConfig

    db = SessionLocal()
    try:
        engines = {e["id"]: e for e in db.get(PlatformConfig, "engines").value}
        hd = engines["hd"]
        assert hd.get("hidden") is True, "工作台档位选择器要过滤掉它"
        assert hd.get("badge_in_queue") is True, "任务队列要能显示档位名"
        # 其它档位不带这两个标记，页面与队列行为保持不变
        for other in ("high", "fast", "sofa_rep_pro"):
            assert not engines[other].get("hidden")
            assert not engines[other].get("badge_in_queue")
    finally:
        db.close()


def test_seed_backfills_and_enables_env_keyed_tool(tmp_path, monkeypatch):
    """Adding a key to .env after the DB exists must also switch that tool on."""
    db_file = tmp_path / "seed_backfill.sqlite3"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARK_API_KEY", "ark-test-key-12345678")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "data/media"))
    monkeypatch.setenv("ASSETS_CACHE_DIR", str(tmp_path / "data/cache"))

    from sqlalchemy import select

    from app.core import database as db_mod
    from app.core.config import reload_settings
    from app.core.seed import _seed_model_tools
    from app.models.entities import ModelTool

    reload_settings()
    db_mod.reset_engine(f"sqlite:///{db_file}")
    db_mod.init_db()
    with db_mod.SessionLocal() as db:
        # Simulate a database first booted without ARK_API_KEY: row exists, key empty, disabled.
        db.add(ModelTool(
            code="ark-deepseek-v4-flash", name="DeepSeek V4 Flash", category="llm_multimodal",
            provider="openai_relay", model_name="deepseek-v4-1-flash-261017",
            base_url="", api_key_encrypted="", enabled=False,
        ))
        db.commit()
        _seed_model_tools(db)
        db.commit()
        row = db.scalars(select(ModelTool).where(ModelTool.code == "ark-deepseek-v4-flash")).first()
        assert row is not None
        assert row.api_key_encrypted, "the key from .env should be backfilled"
        assert row.enabled is True, "a row enabled only by a missing key must switch on"


@pytest.mark.parametrize("plaza_result", ["paused", "active", "failed"])
def test_api_listing_does_not_revive_a_paused_model(client, monkeypatch, plaza_result):
    from app.core.database import SessionLocal
    from app.models.entities import YYModelCatalog
    from app.providers import yy_client

    class Response:
        status_code = 200
        def json(self):
            return {"data": [{"id": "yy-v-z02g", "media_type": "video", "series": "Seedance 2.5"}]}
    monkeypatch.setattr(yy_client, "_get", lambda *a, **kw: Response())
    def plaza(**kw):
        if plaza_result == "failed":
            raise RuntimeError("plaza unavailable")
        return {"yy-v-z02g": {"disabled": plaza_result == "paused", "disabledReason": "$undefined"}}
    monkeypatch.setattr(yy_client, "_plaza_models", plaza)
    with SessionLocal() as db:
        row = db.get(YYModelCatalog, "yy-v-z02g")
        row.status = "unavailable"
        db.commit()
        result = yy_client._sync_from_v1_models_api(db)
        assert db.get(YYModelCatalog, "yy-v-z02g").status == ("available" if plaza_result == "active" else "unavailable")
        assert result["availability_verified"] == (plaza_result != "failed")


def test_standard_1080p_uses_same_magi_plan_as_hd(client, monkeypatch):
    import app.api.v1.tasks as tasks_mod
    from app.core.database import SessionLocal
    from app.models.entities import Task
    from app.providers.registry import get_tool

    monkeypatch.setattr(tasks_mod, "dispatch_next_pending_step", lambda task_id: None)
    upload = client.post("/api/v1/uploads", files={"file": ("p.png", _make_png_bytes(), "image/png")})
    for tier, resolution, expected in [("high", "1080p", "yy-v-m18k"), ("hd", "1080p", "yy-v-m18k"),
                                       ("high", "720p", "yy-v-z02g")]:
        response = client.post("/api/v1/tasks", json={"mode": "avatar", "product_name": "test",
            "image_asset_ids": [upload.json()["asset_id"]], "engine_tier": tier,
            "params": {"duration": 15, "ratio": "9:16", "resolution": resolution, "language": "英文"}})
        assert response.status_code == 200, response.text
        with SessionLocal() as db:
            snap = db.get(Task, response.json()["id"]).input_snapshot
            assert snap["video_model_id"] == expected
            assert snap["params"]["resolution"] == resolution
            if resolution == "1080p":
                assert snap["video_families"] == ["magi-2"]
                assert get_tool(db, expected).provider == "yingyue"


def test_plaza_pause_flags_are_preserved(monkeypatch):
    import httpx
    from app.providers import yy_client
    row = {"id": "yy-v-testpaused", "disabled": True, "disabledReason": "暂停服务"}
    html = "self.__next_f.push([1," + json.dumps(json.dumps(row)) + "])"
    monkeypatch.setattr(yy_client, "_get", lambda *a, **kw: httpx.Response(200, text=html,
        request=httpx.Request("GET", yy_client.PLAZA_URL)))
    parsed = yy_client._plaza_models()
    assert yy_client._plaza_disabled(parsed[row["id"]])
    assert not yy_client._plaza_disabled({"disabled": "$undefined", "disabledReason": "$undefined"})


def test_v32_face_visible_narration_multi_hand_guard_scene_dedup_and_ass_margin(tmp_path):
    """Verify V3.2 universal anti-glitch & generalization fixes:
    1. Off-camera narration on visible-person shots NEVER emits '脸在画外不入画', explicitly preserves face visibility.
    2. Ambiguous 'Hands enter from left and right' (4-hand deformity) is caught as critical and sanitized to single-person 2 hands.
    3. _resolve_effective_scene_setting strips legacy conflicting furniture & deduplicates overlapping ref/r1 descriptions.
    4. _format_rigid_and_soft_rules strips underside/hidden-face features (non-slip bottom dots) from front rigid locks.
    5. _build_direct_product_refs prioritizes clean_studio_product over dimension_reference charts when truncating.
    6. _build_tiktok_ass_file places vertical HookTop at 7.5% (clearing seated foreheads) and preserves strict CTA zero-overlap.
    """
    from types import SimpleNamespace
    from app.pipelines.sofa_replicate import (
        SOFA_MARKET_PLAYBOOK,
        _audit_rep_script,
        _build_direct_product_refs,
        _compile_native_multishot_prompt,
        _compile_single_shot_prompt,
        _format_rigid_and_soft_rules,
        _resolve_effective_scene_setting,
        _sanitize_rep_shots_deterministic,
    )
    from app.providers.local_tools import _build_tiktok_ass_file

    # 1. Ambiguous multi-hand detection + deterministic sanitization + face framing lock
    script = {
        "shots": [
            {
                "shot_no": 1,
                "start_sec": 0.0,
                "end_sec": 3.5,
                "duration_sec": 3.5,
                "shot_routing_class": "macro_proof",
                "keyframe_mode": "clean_product_scene",
                "video_motion_prompt": "Fixed camera. Spatial anchor: Hands enter from left and right frame and press down on the cushion.",
                "voiceover_line": "Instant cloud comfort on any chair.",
                "sound_design": {"on_camera_speaking": False, "foley_cue": "Soft fabric press"},
            },
            {
                "shot_no": 2,
                "start_sec": 3.5,
                "end_sec": 8.5,
                "duration_sec": 5.0,
                "shot_routing_class": "human_interaction",
                "keyframe_mode": "aligned_start_pose",
                "video_motion_prompt": "Fixed camera. Woman is seated squarely on the front of the cushion and closes her eyes smiling.",
                "voiceover_line": "Plush lumbar support that makes every afternoon effortless.",
                "sound_design": {"on_camera_speaking": False, "foley_cue": "Gentle rocking creak"},
            },
            {
                "shot_no": 3,
                "start_sec": 8.5,
                "end_sec": 15.0,
                "duration_sec": 6.5,
                "shot_routing_class": "space_dolly",
                "keyframe_mode": "clean_product_scene",
                "video_motion_prompt": "Slow pan across complete setup.",
                "voiceover_line": "Plus the non slip bottom and straps keep it perfectly in place every single day upgrade your favorite rocking chair right now today!",
                "sound_design": {"on_camera_speaking": False, "foley_cue": "Calm room tone"},
            },
        ]
    }
    issues = _audit_rep_script(script, duration=15, human_presence="local_talent", language="英文")
    assert any(i["severity"] == "critical" and i["shot_no"] == 1 for i in issues)
    assert any(i.get("needs_auto_fix") and i["shot_no"] == 3 for i in issues)

    _sanitize_rep_shots_deterministic(script["shots"], human_presence="local_talent")
    assert "two hands total of the same person" in script["shots"][0]["video_motion_prompt"]
    assert "full face and upper body clearly visible" in script["shots"][1]["video_motion_prompt"]

    # 2. Scene dedup + legacy chair conflict stripping + underside lock filtering
    r0 = {
        "style_blueprint": {
            "ref_scene_vibe": "Bright indoor living space with floor-to-ceiling windows overlooking a city skyline, warm sunlight, white wooden rocking chair",
            "talent_mode_detected": "local_talent",
        }
    }
    r1 = {
        "product_identity": "Warm beige tufted rocking chair cushion set",
        "primary_color_version": "warm beige",
        "support_object_needed": "Classic walnut wooden rocking chair",
        "rigid_lock_parts": [
            "Tufting pattern (4x2 back, 2x2 seat)",
            "Non-slip dotted texture on the bottom",
            "Warm beige matte fabric",
        ],
        "deformable_physics_parts": ["Realistic foam compression and rebound"],
        "market_cultural_fit": {
            "living_room_setting": "Bright indoor living space with floor-to-ceiling windows overlooking a city skyline, warm sunlight, light oak floor",
        },
        "primary_image_index": 1,
        "image_roles": [
            {"index": 1, "role": "primary_product_in_use", "keep": "main chair", "exclude": "text"},
            {"index": 2, "role": "dimension_reference", "keep": "dims", "exclude": "text, dimensions, arrows, lines"},
            {"index": 3, "role": "detail_features", "keep": "straps", "exclude": "text, circular inset borders"},
            {"index": 4, "role": "clean_studio_product", "keep": "clean cushion", "exclude": "white background"},
        ],
    }
    eff_scene = _resolve_effective_scene_setting("follow_ref_vibe", r0, r1, SOFA_MARKET_PLAYBOOK["US"])
    assert "white wooden rocking chair" not in eff_scene.lower()
    assert eff_scene.lower().count("city skyline") == 1  # No duplicate concatenation!

    rigid_txt, _ = _format_rigid_and_soft_rules(r1)
    assert "dotted" not in rigid_txt.lower()
    assert "Tufting pattern" in rigid_txt

    # 3. Clean-image priority ordering (clean_studio_product index 4 must NOT be truncated when max_images=3!)
    fake_assets = []
    for idx in range(1, 5):
        fp = tmp_path / f"prod_{idx}.jpg"
        fp.write_bytes(b"img")
        fake_assets.append(SimpleNamespace(id=f"asset_{idx}", file_path=str(fp), tos_key=None))
    _, _, preview = _build_direct_product_refs(fake_assets, r1, max_images=3, start_index=1)
    picked_ids = [p["asset_id"] for p in preview]
    assert picked_ids[0] == "asset_1"
    assert "asset_4" in picked_ids  # Clean zero-text studio image promoted ahead of dimension_reference!
    assert "asset_2" not in picked_ids

    # 4. Compiled prompts NEVER emit '脸在画外不入画', and preserve full face visibility on human shots
    r2 = {"talent_profile": "American woman in sage green knit cardigan", "shots": script["shots"]}
    profile_25 = {"family": "seedance_25", "native_audio": True, "native_multishot": True, "max_shots": 4, "prompt_style": "full_director_zh_en"}
    multi_prompt = _compile_native_multishot_prompt(
        model_profile=profile_25,
        duration=15,
        ratio="9:16",
        language="英文",
        market_info=SOFA_MARKET_PLAYBOOK["US"],
        sofa_type_label="成品款",
        human_presence="local_talent",
        audio_strategy="native_vo_and_foley",
        voiceover_enabled=True,
        r0=r0,
        r1=r1,
        r2=r2,
        shots=script["shots"],
        ref_manifest=["- @图片1 ：主锚点"],
        scene_strategy="follow_ref_vibe",
    )
    assert "脸在画外不入画" not in multi_prompt
    assert "保持完整清晰露脸" in multi_prompt

    single_prompt = _compile_single_shot_prompt(
        model_profile=profile_25,
        shot=script["shots"][1],
        ratio="9:16",
        language="英文",
        market_info=SOFA_MARKET_PLAYBOOK["US"],
        human_presence="local_talent",
        use_native_vo=True,
        r1=r1,
        r2=r2,
        ref_manifest=["- @图片1 ：首帧"],
    )
    assert "脸在画外不入画" not in single_prompt
    assert "保持完整清晰露脸" in single_prompt

    # 5. Vertical ASS HookTop MarginV clears foreheads (7.5% of 1280 = 96px, well above 13% = 166px)
    ass_path = _build_tiktok_ass_file(
        tmp_path / "v32.ass",
        width=720,
        height=1280,
        timeline_shots=[
            {"shot_no": 1, "timeline_start": 0.0, "timeline_end": 7.5, "hook_text": "Relax in Style", "voiceover_text": "Cloud comfort."},
            {"shot_no": 2, "timeline_start": 7.5, "timeline_end": 15.0, "hook_text": "Shop Today", "voiceover_text": "Upgrade your chair."},
        ],
        total_sec=15.0,
        cta_card={"headline": "Upgrade Now", "offer": "Ready to Ship", "button": "Shop ↓"},
    )
    ass_txt = ass_path.read_text(encoding="utf-8")
    hook_style_line = next(ln for ln in ass_txt.splitlines() if ln.startswith("Style: HookTop,"))
    hook_margin_v = int(hook_style_line.split(",")[-2])
    assert 80 <= hook_margin_v <= 110


def test_v32_single_pass_primary_cutout_and_master_anchor_redraw_sync(client, monkeypatch):
    """Verify V3.2 single_pass end-to-end fixes:
    1. Step 3 removes background from Step 1's primary_image_index (not blind index 0).
    2. Redrawing in single_pass (master_anchor_only) updates master_anchor_asset_id AND Step 4 actually uses the new image!
    3. Task DTO exposes generation_mode/human_presence/scene_strategy and approve-keyframes accepts script_direct.
    """
    _install_fake_providers(monkeypatch)
    # Authenticate cleanly against the isolated test SQLite DB using seeded admin account
    from app.core.config import get_settings
    s = get_settings()
    login_res = client.post("/api/v1/auth/login", json={"email": s.ADMIN_EMAIL, "password": s.ADMIN_PASSWORD})
    assert login_res.status_code == 200, login_res.text

    # Upload 2 distinct product images; fake Step 1 marks image #2 as primary_image_index!
    up1 = client.post("/api/v1/uploads", files={"file": ("dim_chart.png", _make_png_bytes((220, 220, 220)), "image/png")})
    up2 = client.post("/api/v1/uploads", files={"file": ("hero_front.png", _make_png_bytes((40, 120, 200)), "image/png")})
    assert up1.status_code == 200 and up2.status_code == 200
    a1_id, a2_id = up1.json()["asset_id"], up2.json()["asset_id"]

    cutout_seen_bytes: list[bytes] = []
    import app.pipelines.sofa_replicate as sr
    orig_rmbg = sr.remove_background

    def spy_rmbg(raw_bytes: bytes, prefer_rembg: bool = True):
        cutout_seen_bytes.append(raw_bytes)
        return orig_rmbg(raw_bytes, prefer_rembg=False)

    monkeypatch.setattr("app.pipelines.sofa_replicate.remove_background", spy_rmbg)

    orig_llm = sr.invoke_llm

    def llm_prim2(primary, fallbacks, *, system_instruction, user_text, **kw):
        res = orig_llm(primary, fallbacks, system_instruction=system_instruction, user_text=user_text, **kw)
        if "视觉总监" in system_instruction and isinstance(res.get("json"), dict):
            res["json"]["primary_image_index"] = 2
            res["json"]["image_roles"] = [
                {"index": 1, "role": "dimension_reference", "keep": "dims", "exclude": "text, dimensions, arrows"},
                {"index": 2, "role": "clean_studio_product", "keep": "hero sofa", "exclude": "white bg"},
            ]
        return res

    monkeypatch.setattr("app.pipelines.sofa_replicate.invoke_llm", llm_prim2)

    vid_ref_paths: list[list[str]] = []
    from app.providers.yy_client import YingyueVideoClient
    orig_yy = YingyueVideoClient.generate_video

    def spy_yy(self, db, **kwargs):
        vid_ref_paths.append([str(p) for p, _ in (kwargs.get("image_paths") or [])])
        return orig_yy(self, db, **kwargs)

    monkeypatch.setattr(YingyueVideoClient, "generate_video", spy_yy)

    create = client.post(
        "/api/v1/tasks",
        json={
            "mode": "clone",
            "product_name": "测试沙发",
            "image_asset_ids": [a1_id, a2_id],
            "blueprint_id": "bp_spill_wipe",
            "target_region": "US",
            "human_presence": "auto_match_ref",
            "scene_strategy": "follow_ref_vibe",
            "generation_mode": "single_pass",
            "pause_before_render": True,
        },
    )
    assert create.status_code == 200, create.text
    tid = create.json()["id"]
    paused = client.get(f"/api/v1/tasks/{tid}").json()
    assert paused["status"] == "paused"
    assert paused["generation_mode"] == "single_pass"
    assert paused["scene_strategy"] == "follow_ref_vibe"
    assert paused["human_presence"] == "auto_match_ref"

    # Step 3 must have cut out image #2 (primary_image_index=2), NOT image #1!
    assert len(cutout_seen_bytes) == 1
    from PIL import Image as _PilImg
    import io as _io
    px = _PilImg.open(_io.BytesIO(cutout_seen_bytes[0])).convert("RGB").getpixel((10, 10))
    assert px[2] > px[0] + 80  # Blue-dominant hero_front (40, 120, 200), NOT gray dim_chart (220, 220, 220)!

    s3_before = next(s for s in paused["steps"] if s["step_key"] == "rep_step3_keyframe_fusion")["output_contract"]
    old_master_id = s3_before["master_anchor_asset_id"]

    # Redraw master anchor -> must update master_anchor_asset_id AND all shared keyframes!
    red = client.post(f"/api/v1/tasks/{tid}/shots/1/redraw-keyframe", json={"prompt_note": "warmer golden sunlight"})
    assert red.status_code == 200, red.text
    new_master_id = red.json()["keyframe"]["asset_id"]
    assert new_master_id != old_master_id

    after_red = client.get(f"/api/v1/tasks/{tid}").json()
    s3_after = next(s for s in after_red["steps"] if s["step_key"] == "rep_step3_keyframe_fusion")["output_contract"]
    assert s3_after["master_anchor_asset_id"] == new_master_id
    assert all(kf["asset_id"] == new_master_id for kf in s3_after["fused_keyframes"])

    # Approve -> Step 4 must feed the NEW redrawn master anchor path as @图片1!
    appr = client.post(f"/api/v1/tasks/{tid}/approve-keyframes", json={"shots": []})
    assert appr.status_code == 200, appr.text
    done = client.get(f"/api/v1/tasks/{tid}").json()
    assert done["status"] == "completed"
    assert len(vid_ref_paths) == 1
    assert new_master_id in vid_ref_paths[0][0]


def test_builtin_outfit_previews_are_seeded_and_backfilled(client):
    """Every builtin outfit must carry its own preview image, including legacy databases."""
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.core.seed import seed_all
    from app.models.entities import HostProfile

    def _outfits(db, host_id):
        row = db.get(HostProfile, host_id)
        assert row is not None and isinstance(row.outfits, list)
        return {o["id"]: o for o in row.outfits}

    # 1. Fresh seed: each 鹿鹿 outfit points at its own existing preview file.
    with SessionLocal() as db:
        lulu = _outfits(db, "Z001")
        assert set(lulu) == {"C001", "C002", "C003"}
        previews = {oid: o.get("preview_url") for oid, o in lulu.items()}
        assert len(set(previews.values())) == 3, "每套穿搭必须有不同的预览图"
        for oid, url in previews.items():
            assert url, f"{oid} 缺少 preview_url"
            assert (PROJECT_ROOT / url.lstrip("/")).is_file(), f"{oid} 预览图文件不存在: {url}"

        # 2. Simulate a database seeded before per-outfit previews existed, plus an
        #    operator-customized label and an admin-added outfit that must both survive.
        row = db.get(HostProfile, "Z001")
        row.outfits = [
            {"id": "C001", "label": "C001 运营改名后的休闲套装"},
            {"id": "C002", "label": "C002 默认日常穿搭 (推荐)"},
            {"id": "C999", "label": "C999 运营新增造型"},
        ]
        db.commit()

    with SessionLocal() as db:
        seed_all(db)  # idempotent restart

    with SessionLocal() as db:
        backfilled = _outfits(db, "Z001")
        assert backfilled["C001"]["preview_url"] == "/assets/ui-previews/lulu-c001-body.jpg"
        assert backfilled["C002"]["preview_url"] == "/assets/ui-previews/lulu-c002-body.jpg"
        assert backfilled["C001"]["label"] == "C001 运营改名后的休闲套装", "不得覆盖运营改过的名字"
        assert backfilled["C999"]["label"] == "C999 运营新增造型", "不得丢弃运营新增的穿搭"
        assert "preview_url" not in backfilled["C999"], "代码不认识的穿搭不加图"
        assert [o["id"] for o in db.get(HostProfile, "Z001").outfits] == ["C001", "C002", "C999"], "不得改动顺序或复活删除项"
        # Custom hosts keep working without a code-owned preview entry.
        assert isinstance(db.get(HostProfile, "Z002").outfits[0].get("preview_url"), str)


def _install_fake_design_providers(monkeypatch):
    """Deterministic stubs for Commercial Design Studio (商品套图 & 亚马逊 A+) tests."""
    import io as _io
    from PIL import Image as _PilImg
    import app.pipelines.design_studio as ds

    def fake_llm(primary, fallbacks, *, system_instruction, user_text, **kw):
        sys_txt = system_instruction or ""
        if "视觉与文案专家" in sys_txt:
            return {
                "text": "1. 核心卖点：三防科技布防泼水抗猫抓，高密回弹坐垫\n2. 适用人群：养宠亲子家庭\n3. 使用场景：客厅观影、居家休闲\n4. 特殊要求：严禁第三方Logo或价格标。",
                "json": None,
                "cost_yuan": 0.01,
                "model": "fake-llm",
            }
        if "提示词精修专家" in sys_txt:
            return {
                "text": "REWRITTEN COMMERCIAL STUDIO PROMPT: Warm editorial lighting, ultra-sharp fabric weave, zero logos.",
                "json": None,
                "cost_yuan": 0.01,
                "model": "fake-llm",
            }
        if "产品分析专家" in sys_txt:
            return {
                "text": "{}",
                "json": {
                    "product_identification": "Nordic beige modular 3-seat fabric sofa with tufted backrest",
                    "core_selling_points": ["Stain-proof waterproof fabric", "High-density cloud seat foam", "Modular washable covers"],
                    "target_audience": ["US suburban families with pets", "Modern apartment upgraders"],
                    "usage_scenarios": ["Bright modern living room", "Cozy movie night lounging"],
                    "visual_compliance_notes": ["Pure #FFFFFF white main image", "Zero third-party logos or price tags"],
                    "primary_color_version": "暖米色 warm beige",
                    "rigid_lock_parts": ["Warm beige woven fabric", "Wide rounded armrests", "Deep tufted cushions"],
                    "dirty_image_isolation": ["Strip watermarks and dimension lines"],
                    "brand_visual_spec": {
                        "palette": "Warm beige, light oak, soft cream",
                        "lighting": "Soft natural daylight from upper left",
                        "typography": "Clean modern geometric sans-serif",
                    },
                    "material_gap_warnings": [],
                },
                "cost_yuan": 0.02,
                "model": "fake-llm",
            }
        if "商业平面视觉导演" in sys_txt:
            payload = json.loads(user_text) if user_text.strip().startswith("{") else {}
            specs = payload.get("requested_slots") or [{"index": 1, "slot_key": "white_bg", "slot_label": "白底主图"}]
            out_items = []
            for sp in specs:
                out_items.append({
                    "slot_key": sp["slot_key"],
                    "slot_label": sp.get("slot_label", sp["slot_key"]),
                    "focus_theme": f"Highlight {sp.get('slot_label', sp['slot_key'])}",
                    "layout_note": "Clean commercial composition",
                    "copy_lines": [] if "white" in sp["slot_key"] else ["Cloud Comfort Sofa"],
                    "prompt": f"Commercial photography for {sp.get('slot_label', sp['slot_key'])}, keep exact beige tufted sofa from reference image, studio lighting, crisp textures, zero logos.",
                })
            return {"text": "{}", "json": {"items": out_items}, "cost_yuan": 0.02, "model": "fake-llm"}
        if "视觉质检官" in sys_txt:
            return {
                "text": "{}",
                "json": {"fidelity_score": 94, "has_hard_defect": False, "defects_zh": [], "fix_hint_en": ""},
                "cost_yuan": 0.01,
                "model": "fake-llm",
            }
        return {"text": "ok", "json": {}, "cost_yuan": 0.01, "model": "fake-llm"}

    def fake_gen_image(primary, fallbacks, *, ref_paths=None, prompt="", aspect_ratio="1:1", should_cancel=None, **kw):
        # Intentionally slightly off-aspect on 16:9 so exact Amazon A+ pixel Lanczos fit is genuinely exercised!
        w, h = (1280, 720) if aspect_ratio == "16:9" else (1024, 1024)
        img = _PilImg.new("RGB", (w, h), (242, 236, 228))
        for y in range(h // 4, 3 * h // 4):
            for x in range(w // 4, 3 * w // 4):
                img.putpixel((x, y), (168, 134, 98))
        buf = _io.BytesIO()
        img.save(buf, format="PNG")
        return {
            "image_bytes": buf.getvalue(),
            "model": getattr(primary, "model_name", "fake-img"),
            "tool_code": getattr(primary, "code", "fake-img"),
            "cost_yuan": 0.15,
        }

    orig_rmbg = ds.remove_background
    monkeypatch.setattr(ds, "invoke_llm", fake_llm)
    monkeypatch.setattr(ds, "generate_fused_scene_image", fake_gen_image)
    monkeypatch.setattr(ds, "remove_background", lambda b, prefer_rembg=True: orig_rmbg(b, prefer_rembg=False))


def test_design_product_set_fine_2gate_ai_helpers_regen_and_zip(client, monkeypatch):
    """End-to-end test for Commercial Design Studio — 商品套图 (fine 2-gate mode):
    catalog -> AI 帮写 -> Gate 1 understand & edit -> Gate 2 prompts & AI 帮改 ->
    Stage 3 exact-size PNG generation & #FFFFFF white-bg -> single-item regenerate ->
    exclude item -> ZIP export contains strictly non-excluded PNG with exact pixels.
    """
    import io as _io
    import zipfile as _zipfile
    from PIL import Image as _PilImg
    from app.core.config import get_settings

    _install_fake_design_providers(monkeypatch)
    s = get_settings()
    login_res = client.post("/api/v1/auth/login", json={"email": s.ADMIN_EMAIL, "password": s.ADMIN_PASSWORD})
    assert login_res.status_code == 200, login_res.text

    # 1. Catalog exposes sites, languages, 5 product set slots, 3-tier 15 A+ modules, presets, active image models
    cat_res = client.get("/api/v1/design/catalog")
    assert cat_res.status_code == 200, cat_res.text
    cat = cat_res.json()
    assert len(cat["product_set_slots"]) == 5
    assert len(cat["aplus_tiers"]) == 3
    assert sum(len(t["modules"]) for t in cat["aplus_tiers"]) == 15
    assert len(cat["image_models"]) >= 1

    # 2. Upload 2 product images
    up1 = client.post("/api/v1/uploads", files={"file": ("sofa_main.png", _make_png_bytes((150, 120, 90)), "image/png")})
    up2 = client.post("/api/v1/uploads", files={"file": ("sofa_detail.png", _make_png_bytes((170, 140, 110)), "image/png")})
    assert up1.status_code == 200 and up2.status_code == 200
    a1, a2 = up1.json()["asset_id"], up2.json()["asset_id"]

    # 3. AI 帮写 selling points
    ai_wp = client.post("/api/v1/design/ai-write-points", json={
        "image_asset_ids": [a1, a2],
        "product_name": "Nordic Cloud Sofa",
        "site": "US",
        "language": "英文",
    })
    assert ai_wp.status_code == 200, ai_wp.text
    assert "三防科技布" in ai_wp.json()["text"]

    # 4. Create Product Set task in fine 2-gate mode
    cr = client.post("/api/v1/design/tasks", json={
        "design_mode": "product_set",
        "image_asset_ids": [a1, a2],
        "product_name": "Nordic Cloud Sofa",
        "selling_points": ai_wp.json()["text"],
        "output_plan": {"white_bg": 1, "selling_point": 1, "scene": 0, "closeup": 0, "white_bg_closeup": 0},
        "site": "US",
        "language": "英文",
        "quality": "high",
        "aspect_ratio": "1:1",
        "resolution": "1K",
        "execution_mode": "fine",
    })
    assert cr.status_code == 200, cr.text
    tid = cr.json()["id"]

    # Gate 1: Paused waiting for understanding confirmation
    t1 = client.get(f"/api/v1/design/tasks/{tid}").json()
    assert t1["status"] == "paused"
    assert t1["ui_stage"] == "wait_understand"
    assert len(t1["understanding"]["core_selling_points"]) >= 1

    # Confirm Gate 1 with user-edited selling points -> pauses at Gate 2
    edited_u = dict(t1["understanding"])
    edited_u["core_selling_points"] = ["Pet-proof waterproof fabric", "Deep cloud cushion"]
    c1 = client.post(f"/api/v1/design/tasks/{tid}/confirm-understanding", json=edited_u)
    assert c1.status_code == 200, c1.text
    t2 = client.get(f"/api/v1/design/tasks/{tid}").json()
    assert t2["status"] == "paused"
    assert t2["ui_stage"] == "wait_prompts"
    assert len(t2["prompts"]["items"]) == 2
    assert t2["understanding"]["core_selling_points"][0] == "Pet-proof waterproof fabric"

    # AI rewrite one prompt
    rw = client.post(f"/api/v1/design/tasks/{tid}/ai-rewrite-prompt", json={
        "slot_label": "卖点图",
        "current_prompt": t2["prompts"]["items"][1]["prompt"],
        "instruction": "强调科技布防泼水细节",
    })
    assert rw.status_code == 200, rw.text
    assert "REWRITTEN" in rw.json()["prompt"]

    # Confirm Gate 2 -> Stage 3 executes and completes
    p_items = list(t2["prompts"]["items"])
    p_items[1]["prompt"] = rw.json()["prompt"]
    c2 = client.post(f"/api/v1/design/tasks/{tid}/confirm-prompts", json={"items": p_items})
    assert c2.status_code == 200, c2.text
    t3 = client.get(f"/api/v1/design/tasks/{tid}").json()
    assert t3["status"] == "completed"
    assert t3["ui_stage"] == "completed"
    gen_items = t3["generation"]["items"]
    assert len(gen_items) == 2
    for it in gen_items:
        assert it["status"] == "succeeded"
        assert it["width"] == 1024 and it["height"] == 1024
        assert it["fidelity_score"] == 94

    # Verify white-bg image corner pixel is pure #FFFFFF
    wb_item = gen_items[0]
    wb_bytes = client.get(wb_item["url"]).content
    wb_img = _PilImg.open(_io.BytesIO(wb_bytes)).convert("RGB")
    assert wb_img.size == (1024, 1024)
    assert wb_img.getpixel((0, 0)) == (255, 255, 255)

    # Single-card regenerate
    old_aid = wb_item["asset_id"]
    rg = client.post(f"/api/v1/design/tasks/{tid}/items/{wb_item['id']}/regenerate", json={"custom_note": "brighter key light"})
    assert rg.status_code == 200, rg.text
    assert rg.json()["item"]["version"] == 2
    assert rg.json()["item"]["asset_id"] != old_aid

    # Exclude second item ("不要这张")
    ex = client.patch(f"/api/v1/design/tasks/{tid}/items/{gen_items[1]['id']}", json={"excluded": True})
    assert ex.status_code == 200 and ex.json()["excluded"] is True

    # Export ZIP -> must contain strictly 1 non-excluded PNG with exact 1024x1024 dimensions
    zres = client.get(f"/api/v1/design/tasks/{tid}/export-zip")
    assert zres.status_code == 200, zres.text
    assert "application/zip" in zres.headers.get("content-type", "")
    with _zipfile.ZipFile(_io.BytesIO(zres.content), "r") as zf:
        names = zf.namelist()
        assert len(names) == 1
        with zf.open(names[0]) as fp:
            im = _PilImg.open(fp)
            assert im.size == (1024, 1024)


def test_design_aplus_fast_mode_3tier_modules_and_exact_amazon_pixels(client, monkeypatch):
    """End-to-end test for Commercial Design Studio — 亚马逊 A+ (fast direct mode):
    3 tiers selected (hero_banner + spec_table + brand_story) with 1464x600 Amazon Premium Banner ->
    runs straight through with zero pauses -> emits material gap warning for Tier 2/3 ->
    outputs EXACT 1464x600 PNGs verified via PIL; also verifies task abandon workflow.
    """
    import io as _io
    from PIL import Image as _PilImg
    from app.core.config import get_settings

    _install_fake_design_providers(monkeypatch)
    s = get_settings()
    login_res = client.post("/api/v1/auth/login", json={"email": s.ADMIN_EMAIL, "password": s.ADMIN_PASSWORD})
    assert login_res.status_code == 200, login_res.text

    up1 = client.post("/api/v1/uploads", files={"file": ("chair_pad.png", _make_png_bytes((90, 130, 165)), "image/png")})
    assert up1.status_code == 200
    a1 = up1.json()["asset_id"]

    # Fast mode A+ with 1464x600 across Tier 1, Tier 2, Tier 3
    cr = client.post("/api/v1/design/tasks", json={
        "design_mode": "aplus",
        "image_asset_ids": [a1],
        "product_name": "Outdoor Tufted Chair Cushion",
        "selling_points": "Waterproof fabric",
        "output_plan": {"hero_banner": 1, "spec_table": 1, "brand_story": 1},
        "site": "US",
        "language": "英文",
        "quality": "standard",
        "aplus_spec": "1464x600",
        "execution_mode": "fast",
    })
    assert cr.status_code == 200, cr.text
    tid = cr.json()["id"]

    t_done = client.get(f"/api/v1/design/tasks/{tid}").json()
    assert t_done["status"] == "completed"
    assert t_done["ui_stage"] == "completed"
    assert t_done["design_mode"] == "aplus"
    # Tier 2/3 selected with short selling points -> proactive material gap warning present!
    assert len(t_done["understanding"].get("material_gap_warnings") or []) >= 1
    gen_items = t_done["generation"]["items"]
    assert len(gen_items) == 3
    for it in gen_items:
        assert it["status"] == "succeeded"
        assert it["width"] == 1464 and it["height"] == 600
        raw = client.get(it["url"]).content
        im = _PilImg.open(_io.BytesIO(raw))
        assert im.size == (1464, 600), f"Expected exact Amazon A+ 1464x600, got {im.size}"

    # Verify task list filter by design_mode
    lst = client.get("/api/v1/design/tasks?design_mode=aplus").json()
    assert any(x["id"] == tid for x in lst["items"])

    # Verify abandon workflow on a paused fine-mode A+ task
    cr2 = client.post("/api/v1/design/tasks", json={
        "design_mode": "aplus",
        "image_asset_ids": [a1],
        "product_name": "Abandon Test Cushion",
        "output_plan": {"hero_banner": 1},
        "aplus_spec": "970x600",
        "execution_mode": "fine",
    })
    assert cr2.status_code == 200
    tid2 = cr2.json()["id"]
    ab = client.post(f"/api/v1/design/tasks/{tid2}/abandon")
    assert ab.status_code == 200
    assert ab.json()["status"] == "cancelled"


def test_tob_toc_and_platform_admin_isolation_and_audit(client, monkeypatch):
    """End-to-end verification of agreed ToB Enterprise / ToC Personal / Platform Admin rules:
    1. ToB enterprise internal sharing + creator tracking + mutual deletion + /enterprise abuse-audit.
    2. Hard cross-enterprise & ToC personal 0% leak isolation.
    3. Platform super-admin clean split: /studio shows ONLY own space (org_platform),
       while /admin oversees ALL ToB enterprises and ToC personal accounts globally.
    4. Commercial Design Studio credit deduction & AuditLog closure.
    """
    from app.core.config import get_settings

    _install_fake_design_providers(monkeypatch)
    s = get_settings()

    def _hdr(tok: str, ip: str = "10.0.0.1") -> dict[str, str]:
        return {"Authorization": f"Bearer {tok}", "X-Real-IP": ip}

    # 0. Login as Platform Super Admin
    sa_login = client.post("/api/v1/auth/login", json={"email": s.ADMIN_EMAIL, "password": s.ADMIN_PASSWORD})
    assert sa_login.status_code == 200, sa_login.text
    sa_tok = sa_login.json()["access_token"]

    # 1. Register ToB Enterprise A (Admin A1), ToB Enterprise B (Admin B1), ToC Personal P1 & P2
    r_a1 = client.post(
        "/api/v1/auth/register-enterprise",
        headers={"X-Real-IP": "10.0.1.1"},
        json={
            "company_name": "蓝海家居科技A",
            "industry": "家居跨境",
            "admin_name": "张企管",
            "email": "a1@ent-a.test",
            "password": "EntA#Password9",
        },
    )
    assert r_a1.status_code == 200, r_a1.text
    a1_tok = r_a1.json()["access_token"]
    a1_user = r_a1.json()["user"]
    org_a_id = a1_user["org_id"]
    assert a1_user["org_type"] == "enterprise"

    # Admin A1 allocates Member A2 inside Enterprise A
    r_a2_create = client.post(
        "/api/v1/enterprise/members",
        headers=_hdr(a1_tok),
        json={
            "name": "李编导",
            "email": "a2@ent-a.test",
            "password": "EntA#Member29",
            "department": "创意部",
            "role_id": "creator",
            "monthly_quota_credits": 200,
        },
    )
    assert r_a2_create.status_code == 200, r_a2_create.text
    r_a2_login = client.post("/api/v1/auth/login", json={"email": "a2@ent-a.test", "password": "EntA#Member29"})
    assert r_a2_login.status_code == 200, r_a2_login.text
    a2_tok = r_a2_login.json()["access_token"]
    a2_id = r_a2_login.json()["user"]["id"]

    r_b1 = client.post(
        "/api/v1/auth/register-enterprise",
        headers={"X-Real-IP": "10.0.1.2"},
        json={
            "company_name": "星辰户外科技B",
            "industry": "户外用品",
            "admin_name": "王企管",
            "email": "b1@ent-b.test",
            "password": "EntB#Password9",
        },
    )
    assert r_b1.status_code == 200, r_b1.text
    b1_tok = r_b1.json()["access_token"]
    org_b_id = r_b1.json()["user"]["org_id"]

    r_p1 = client.post(
        "/api/v1/auth/register-personal",
        headers={"X-Real-IP": "10.0.1.3"},
        json={"name": "个人卖家P1", "email": "p1@toc.test", "password": "TocP1#Password9"},
    )
    assert r_p1.status_code == 200, r_p1.text
    p1_tok = r_p1.json()["access_token"]
    assert r_p1.json()["user"]["org_type"] == "personal"

    r_p2 = client.post(
        "/api/v1/auth/register-personal",
        headers={"X-Real-IP": "10.0.1.4"},
        json={"name": "个人卖家P2", "email": "p2@toc.test", "password": "TocP2#Password9"},
    )
    assert r_p2.status_code == 200, r_p2.text
    p2_tok = r_p2.json()["access_token"]

    # 2. Enterprise A1 uploads 2 images, creates a SKU, and runs a 2-image Design Studio task
    up_a1_keep = client.post(
        "/api/v1/uploads",
        headers=_hdr(a1_tok),
        files={"file": ("ent_a_sofa.png", _make_png_bytes((210, 195, 175)), "image/png")},
        data={"title": "企业A核心沙发主图"},
    )
    assert up_a1_keep.status_code == 200, up_a1_keep.text
    a1_asset_keep = up_a1_keep.json()["asset_id"]
    assert up_a1_keep.json()["creator_name"] == "张企管"

    up_a1_del = client.post(
        "/api/v1/uploads",
        headers=_hdr(a1_tok),
        files={"file": ("ent_a_temp.png", _make_png_bytes((150, 160, 170)), "image/png")},
        data={"title": "企业A待互删草图"},
    )
    assert up_a1_del.status_code == 200
    a1_asset_del = up_a1_del.json()["asset_id"]

    sku_a1 = client.post(
        "/api/v1/products",
        headers=_hdr(a1_tok),
        json={"name": "企业A明星沙发SKU", "detail": "三防科技布；高回弹海绵", "image_asset_ids": [a1_asset_keep]},
    )
    assert sku_a1.status_code == 200
    a1_sku_id = sku_a1.json()["id"]
    assert sku_a1.json()["creator_name"] == "张企管"

    me_a1_before = client.get("/api/v1/auth/me", headers=_hdr(a1_tok)).json()
    ds_a1 = client.post(
        "/api/v1/design/tasks",
        headers=_hdr(a1_tok),
        json={
            "design_mode": "product_set",
            "image_asset_ids": [a1_asset_keep],
            "product_name": "企业A明星沙发",
            "selling_points": "防水防猫抓，云感深坐深",
            "output_plan": {"white_bg": 1, "selling_point": 1},
            "execution_mode": "fast",
            "quality": "standard",
        },
    )
    assert ds_a1.status_code == 200, ds_a1.text
    a1_design_tid = ds_a1.json()["id"]
    # Verify credit deduction on user & org
    me_a1_after = client.get("/api/v1/auth/me", headers=_hdr(a1_tok)).json()
    assert me_a1_after["used_credits"] == me_a1_before["used_credits"] + 2
    assert me_a1_after["org_used_credits"] == me_a1_before["org_used_credits"] + 2

    # 3. Member A2 inside Enterprise A: shared visibility, creator attribution, mine_only filter, AND mutual deletion!
    a2_assets_all = client.get("/api/v1/assets", headers=_hdr(a2_tok)).json()["items"]
    assert any(x["id"] == a1_asset_keep and x["creator_name"] == "张企管" for x in a2_assets_all)
    a2_assets_mine = client.get("/api/v1/assets?mine_only=true", headers=_hdr(a2_tok)).json()["items"]
    assert not any(x["id"] == a1_asset_keep for x in a2_assets_mine)

    a2_prods = client.get("/api/v1/products", headers=_hdr(a2_tok)).json()["items"]
    assert any(x["id"] == a1_sku_id and x["creator_name"] == "张企管" for x in a2_prods)
    a2_ds_all = client.get("/api/v1/design/tasks", headers=_hdr(a2_tok)).json()["items"]
    assert any(x["id"] == a1_design_tid and x["creator_name"] == "张企管" for x in a2_ds_all)
    a2_ds_mine = client.get("/api/v1/design/tasks?mine_only=true", headers=_hdr(a2_tok)).json()["items"]
    assert not any(x["id"] == a1_design_tid for x in a2_ds_mine)

    # Mutual deletion within the same enterprise (agreed rule #1)
    assert client.delete(f"/api/v1/assets/{a1_asset_del}", headers=_hdr(a2_tok)).status_code == 200
    assert client.delete(f"/api/v1/products/{a1_sku_id}", headers=_hdr(a2_tok)).status_code == 200

    # Member A2 uploads an asset of their own (to verify enterprise admin cleanup & member breakdown)
    up_a2 = client.post(
        "/api/v1/uploads",
        headers=_hdr(a2_tok),
        files={"file": ("a2_clip.png", _make_png_bytes((75, 110, 145)), "image/png")},
        data={"title": "李编导上传参考图"},
    )
    assert up_a2.status_code == 200
    a2_asset_id = up_a2.json()["asset_id"]

    # 4. ToC Personal P1 uploads image & creates a design task
    up_p1 = client.post(
        "/api/v1/uploads",
        headers=_hdr(p1_tok),
        files={"file": ("p1_mug.png", _make_png_bytes((220, 120, 80)), "image/png")},
        data={"title": "个人卖家P1马克杯"},
    )
    assert up_p1.status_code == 200
    p1_asset_id = up_p1.json()["asset_id"]

    ds_p1 = client.post(
        "/api/v1/design/tasks",
        headers=_hdr(p1_tok),
        json={
            "design_mode": "aplus",
            "image_asset_ids": [p1_asset_id],
            "product_name": "P1 陶瓷杯",
            "output_plan": {"hero_banner": 1},
            "execution_mode": "fast",
            "quality": "standard",
        },
    )
    assert ds_p1.status_code == 200, ds_p1.text
    p1_design_tid = ds_p1.json()["id"]

    # 5. Cross-Enterprise & Cross-ToC HARD Isolation (0% leak)
    assert not any(x["id"] == a1_asset_keep for x in client.get("/api/v1/assets", headers=_hdr(b1_tok)).json()["items"])
    assert not any(x["id"] == a1_design_tid for x in client.get("/api/v1/design/tasks", headers=_hdr(b1_tok)).json()["items"])
    assert client.get(f"/api/v1/design/tasks/{a1_design_tid}", headers=_hdr(b1_tok)).status_code == 403
    assert client.delete(f"/api/v1/assets/{a1_asset_keep}", headers=_hdr(b1_tok)).status_code == 403

    assert not any(x["id"] == p1_asset_id for x in client.get("/api/v1/assets", headers=_hdr(p2_tok)).json()["items"])
    assert not any(x["id"] == a1_asset_keep for x in client.get("/api/v1/assets", headers=_hdr(p2_tok)).json()["items"])
    assert client.get(f"/api/v1/design/tasks/{p1_design_tid}", headers=_hdr(p2_tok)).status_code == 403
    assert client.get("/api/v1/enterprise/overview", headers=_hdr(p1_tok)).status_code == 403
    assert client.get("/api/v1/admin/assets", headers=_hdr(a1_tok)).status_code == 403

    # 6. ToB Enterprise Admin Portal (/enterprise) full visibility & abuse audit
    ent_ov = client.get(f"/api/v1/enterprise/overview?org_id={org_b_id}", headers=_hdr(a1_tok))
    assert ent_ov.status_code == 200
    # Enterprise A admin trying to pass org_b_id MUST stay locked to org_a!
    assert ent_ov.json()["organization"]["id"] == org_a_id
    assert ent_ov.json()["kpis"]["design_tasks"] >= 1
    assert ent_ov.json()["kpis"]["assets_count"] >= 2

    ent_work = client.get("/api/v1/enterprise/work?kind=design", headers=_hdr(a1_tok)).json()["items"]
    a1_work_row = next((w for w in ent_work if w["id"] == a1_design_tid), None)
    assert a1_work_row is not None
    assert a1_work_row["kind"] == "design"
    assert len(a1_work_row["design_images"]) == 2

    ent_assets = client.get("/api/v1/enterprise/assets", headers=_hdr(a1_tok)).json()
    assert any(a["id"] == a2_asset_id and a["creator_name"] == "李编导" for a in ent_assets["assets"])
    assert any(m["id"] == a2_id and m["assets_count"] >= 1 for m in ent_assets["by_member"])
    # Enterprise admin cleans up A2's asset
    assert client.delete(f"/api/v1/enterprise/assets/{a2_asset_id}", headers=_hdr(a1_tok)).status_code == 200

    # 7. Platform Super Admin CLEAN SPLIT:
    # 7a. /studio endpoints show ONLY super-admin's own workspace (org_platform) — ZERO client leaks!
    sa_studio_assets = client.get("/api/v1/assets", headers=_hdr(sa_tok)).json()["items"]
    assert not any(x["id"] in {a1_asset_keep, p1_asset_id} for x in sa_studio_assets)
    sa_studio_tasks = client.get("/api/v1/tasks", headers=_hdr(sa_tok)).json()["items"]
    assert not any(x["id"] in {a1_design_tid, p1_design_tid} for x in sa_studio_tasks)
    sa_studio_design = client.get("/api/v1/design/tasks", headers=_hdr(sa_tok)).json()["items"]
    assert not any(x["id"] in {a1_design_tid, p1_design_tid} for x in sa_studio_design)

    # 7b. /admin endpoints see ALL ToB enterprises AND ALL ToC personal accounts globally!
    adm_orgs = client.get("/api/v1/admin/organizations", headers=_hdr(sa_tok)).json()["items"]
    org_ids = {o["id"] for o in adm_orgs}
    assert {org_a_id, org_b_id, "org_platform"} <= org_ids
    assert any(o["org_type"] == "personal" for o in adm_orgs)

    adm_tasks_ent = client.get("/api/v1/admin/tasks?org_type=enterprise", headers=_hdr(sa_tok)).json()["items"]
    a1_adm_row = next((t for t in adm_tasks_ent if t["id"] == a1_design_tid), None)
    assert a1_adm_row is not None and a1_adm_row["org_type"] == "enterprise"
    assert len(a1_adm_row["design_images"]) == 2
    assert not any(t["id"] == p1_design_tid for t in adm_tasks_ent)

    adm_tasks_per = client.get("/api/v1/admin/tasks?org_type=personal", headers=_hdr(sa_tok)).json()["items"]
    assert any(t["id"] == p1_design_tid and t["org_type"] == "personal" for t in adm_tasks_per)
    assert not any(t["id"] == a1_design_tid for t in adm_tasks_per)

    adm_assets_ent = client.get("/api/v1/admin/assets?org_type=enterprise", headers=_hdr(sa_tok)).json()["assets"]
    assert any(a["id"] == a1_asset_keep and a["org_type"] == "enterprise" for a in adm_assets_ent)
    adm_assets_per = client.get("/api/v1/admin/assets?org_type=personal", headers=_hdr(sa_tok)).json()["assets"]
    assert any(a["id"] == p1_asset_id and a["org_type"] == "personal" for a in adm_assets_per)

    adm_audits_ent = client.get("/api/v1/admin/audit-logs?org_type=enterprise", headers=_hdr(sa_tok)).json()["items"]
    assert any(a["module"] == "商业作图" and a["org_type"] == "enterprise" for a in adm_audits_ent)
    assert any(a["module"] == "资产管理" and a["org_type"] == "enterprise" for a in adm_audits_ent)

    # Super admin can takedown an individual personal asset from /admin
    assert client.delete(f"/api/v1/admin/assets/{p1_asset_id}", headers=_hdr(sa_tok)).status_code == 200


