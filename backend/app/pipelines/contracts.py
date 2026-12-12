"""Standardized step contract definitions, DB contract handoff, and validators (Requirements 2.1 - 2.4)."""
from __future__ import annotations

from contextvars import ContextVar, Token
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Task, TaskStep, new_id, utc_now


class TaskCancelledError(Exception):
    """Raised cooperatively inside long-running steps when a task has been cancelled by the user."""


_CURRENT_TASK_ID: ContextVar[str | None] = ContextVar("flowai_current_task_id", default=None)


def set_current_task_id(task_id: str | None) -> Token[str | None]:
    return _CURRENT_TASK_ID.set(task_id)


def reset_current_task_id(token: Token[str | None]) -> None:
    _CURRENT_TASK_ID.reset(token)


def get_current_task_id() -> str | None:
    return _CURRENT_TASK_ID.get()


def is_task_cancelled(task_id: str) -> bool:
    """Read fresh committed DB state so in-flight worker threads detect cancellation immediately."""
    from app.core.database import session_scope

    with session_scope() as check_db:
        row = check_db.execute(
            select(Task.cancel_requested, Task.status).where(Task.id == task_id)
        ).first()
        if not row:
            return True
        return bool(row[0]) or row[1] == "cancelled"


def is_current_task_cancelled() -> bool:
    tid = _CURRENT_TASK_ID.get()
    if not tid:
        return False
    return is_task_cancelled(tid)


def ensure_not_cancelled(task_id: str | None) -> None:
    tid = task_id or _CURRENT_TASK_ID.get()
    if tid and is_task_cancelled(tid):
        raise TaskCancelledError(f"任务 {tid} 已被用户取消")

# ==============================================================================
# Canonical step blueprints per pipeline
# ==============================================================================
PIPELINE_STEPS: dict[str, list[dict[str, Any]]] = {
    # Pipeline B: 口播带货 (strictly aligned with lean/v20261208 PE)
    # Labels mirror the lean/v20261208 PE file names exactly (step0_客户资料整理 … step_final).
    "anchor_lean": [
        {"key": "step0", "label": "客户资料整理", "order": 1, "queue": "llm_queue"},
        {"key": "step1", "label": "商品理解", "order": 2, "queue": "llm_queue"},
        {"key": "step2", "label": "编剧", "order": 3, "queue": "llm_queue"},
        {"key": "step3", "label": "编剧快修", "order": 4, "queue": "llm_queue"},
        {"key": "step4", "label": "导演", "order": 5, "queue": "llm_queue"},
        {"key": "step5", "label": "导演快修", "order": 6, "queue": "llm_queue"},
        {"key": "step_final", "label": "视频生成", "order": 7, "queue": "video_queue"},
    ],
    # Pipeline A: 图生视频 (场景融图 -> 分镜配音 -> Remotion 4 运镜合成, zero AI video)
    "img2vid": [
        {"key": "i2v_scene_fusion", "label": "场景融图", "order": 1, "queue": "image_queue"},
        {"key": "i2v_storyboard_tts", "label": "分镜配音", "order": 2, "queue": "llm_queue"},
        {"key": "i2v_video_gen", "label": "视频合成交付", "order": 3, "queue": "render_queue"},
    ],
    # Pipeline C: 视频复刻 (沙发成品 + 定制专属 TikTok 6 步复刻引擎)
    "sofa_replicate": [
        {"key": "rep_step0_deconstruct", "label": "爆款拉片与留人/促单归因", "order": 1, "queue": "llm_queue"},
        {"key": "rep_step1_sofa_market", "label": "沙发档案与区域人文适配", "order": 2, "queue": "llm_queue"},
        {"key": "rep_step2_script", "label": "复刻分镜与本土口播", "order": 3, "queue": "llm_queue"},
        {"key": "rep_step3_keyframe_fusion", "label": "客厅空间融图锁形", "order": 4, "queue": "image_queue"},
        {"key": "rep_step4_shot_video_tts", "label": "分镜视频与原生配音", "order": 5, "queue": "video_queue"},
        {"key": "rep_step5_edit_pack", "label": "卡点剪辑与转化包装", "order": 6, "queue": "render_queue"},
    ],
    # Pipeline C2: 商业视频 · 全品类通用视频复刻 (不限品类 · 爆款拉片 + 防穿帮重构 + 原生音画)
    "video_replicate": [
        {"key": "rep_step0_deconstruct", "label": "爆款拉片与留人/促单归因", "order": 1, "queue": "llm_queue"},
        {"key": "rep_step1_sofa_market", "label": "商品档案与区域场景适配", "order": 2, "queue": "llm_queue"},
        {"key": "rep_step2_script", "label": "复刻分镜与本土口播", "order": 3, "queue": "llm_queue"},
        {"key": "rep_step3_keyframe_fusion", "label": "场景参考融图锁形", "order": 4, "queue": "image_queue"},
        {"key": "rep_step4_shot_video_tts", "label": "分镜视频与原生配音", "order": 5, "queue": "video_queue"},
        {"key": "rep_step5_edit_pack", "label": "卡点剪辑与转化包装", "order": 6, "queue": "render_queue"},
    ],
    # Pipeline D: 沙发商业广告视频原创生成工作台 (成品 + 定制 · 8大区域人文 · 多模型智能路由)
    "sofa_studio": [
        {"key": "sofa_step1_brief_diagnose", "label": "多模态资产去污与商业转化诊断", "order": 1, "queue": "llm_queue"},
        {"key": "sofa_step2_director_script", "label": "导演分镜与防穿帮物理终检", "order": 2, "queue": "llm_queue"},
        {"key": "sofa_step3_scene_anchors", "label": "客厅锁形母版与定制首帧融图", "order": 3, "queue": "image_queue"},
        {"key": "sofa_step4_video_gen", "label": "多模型智能编译与动态视频生成", "order": 4, "queue": "video_queue"},
        {"key": "sofa_step5_master_pack", "label": "剪辑精修与TikTok安全区交付封装", "order": 5, "queue": "render_queue"},
    ],
    # Pipeline E: 商业作图 · 商品套图 (亚马逊主图白底/卖点/场景/特写 3 步流水线)
    "design_product_set": [
        {"key": "ds_step1_understand", "label": "产品理解与卖点拆解", "order": 1, "queue": "llm_queue"},
        {"key": "ds_step2_prompts", "label": "套图版式与提示词编排", "order": 2, "queue": "llm_queue"},
        {"key": "ds_step3_generate", "label": "锁形生图与高清交付", "order": 3, "queue": "image_queue"},
    ],
    # Pipeline F: 商业作图 · 亚马逊 A+ 详情图 (3层15模块 · 精准像素 3 步流水线)
    "design_aplus": [
        {"key": "aplus_step1_understand", "label": "产品理解与A+架构诊断", "order": 1, "queue": "llm_queue"},
        {"key": "aplus_step2_prompts", "label": "A+模块版式与提示词编排", "order": 2, "queue": "llm_queue"},
        {"key": "aplus_step3_generate", "label": "A+规定像素出图与质检", "order": 3, "queue": "image_queue"},
    ],
    # Pipeline G: 商业视频 · 30s 剧情带货 (极速 3 步链路 · 1×30s 原生音画直出 · 极低成本)
    "drama_commerce": [
        {"key": "drama_step1_script", "label": "商品诊断与 30s 剧情编剧", "order": 1, "queue": "llm_queue"},
        {"key": "drama_step2_video_gen", "label": "30s 原生音画剧情生成", "order": 2, "queue": "video_queue"},
        {"key": "drama_step3_master_pack", "label": "卡点剪辑与转化字幕交付", "order": 3, "queue": "render_queue"},
    ],
    # Pipeline H: 商业视频 · UGC 种草 (反广告感手机实拍 · 极速 3 步链路 · 极致跑量矩阵)
    "ugc_seeding": [
        {"key": "ugc_step1_script", "label": "反广告感 UGC 种草编导", "order": 1, "queue": "llm_queue"},
        {"key": "ugc_step2_video_gen", "label": "手机实拍原生音画直出", "order": 2, "queue": "video_queue"},
        {"key": "ugc_step3_master_pack", "label": "原生字幕与成片交付", "order": 3, "queue": "render_queue"},
    ],
}


def init_task_steps(db: Session, task: Task, *, copy_from_task_id: str | None = None, rerun_from_step: str | None = None) -> list[TaskStep]:
    """
    Create standardized TaskStep rows for a task.
    If `copy_from_task_id` and `rerun_from_step` are given (Requirement 2.1 / 2.2),
    upstream steps strictly BEFORE `rerun_from_step` are hydrated directly from the parent
    task's succeeded DB contracts so downstream steps execute seamlessly without recomputing!
    """
    blueprint = PIPELINE_STEPS.get(task.pipeline_type)
    if not blueprint:
        raise ValueError(f"Unsupported pipeline_type: {task.pipeline_type}")

    parent_contracts: dict[str, TaskStep] = {}
    if copy_from_task_id:
        parent_rows = db.scalars(
            select(TaskStep)
            .where(TaskStep.task_id == copy_from_task_id, TaskStep.status == "succeeded")
            .order_by(TaskStep.step_order, TaskStep.attempt_no)
        ).all()
        for row in parent_rows:
            parent_contracts[row.step_key] = row

    rerun_order = None
    if rerun_from_step:
        for item in blueprint:
            if item["key"] == rerun_from_step:
                rerun_order = item["order"]
                break

    created: list[TaskStep] = []
    for item in blueprint:
        key = item["key"]
        order = item["order"]
        should_reuse = (
            rerun_order is not None
            and order < rerun_order
            and key in parent_contracts
            and bool(parent_contracts[key].output_contract)
        )
        # In anchor_lean, step5 is skipped unless revision_feedback is present
        is_step5_skip = (
            task.pipeline_type == "anchor_lean"
            and key == "step5"
            and not (task.revision_feedback or "").strip()
        )
        if should_reuse:
            src = parent_contracts[key]
            step = TaskStep(
                id=new_id("stp"),
                task_id=task.id,
                step_key=key,
                step_label=item["label"],
                step_order=order,
                attempt_no=1,
                status="succeeded",
                queue_name=item["queue"],
                tool_code=src.tool_code,
                actual_model=src.actual_model,
                contract_schema_version=src.contract_schema_version,
                input_contract=dict(src.input_contract or {}),
                output_contract=dict(src.output_contract or {}),
                validation_report={
                    **(src.validation_report or {}),
                    "reused_from_task_id": copy_from_task_id,
                    "reused_from_step_id": src.id,
                },
                artifact_ids=list(src.artifact_ids or []),
                cost_yuan=Decimal("0"),
                latency_ms=0,
                started_at=utc_now(),
                finished_at=utc_now(),
            )
        elif is_step5_skip:
            step = TaskStep(
                id=new_id("stp"),
                task_id=task.id,
                step_key=key,
                step_label=item["label"],
                step_order=order,
                attempt_no=1,
                status="skipped",
                queue_name=item["queue"],
                input_contract={"reason": "无重做反馈，跳过 step5 直接进入 step_final"},
                output_contract={"skipped": True},
            )
        else:
            step = TaskStep(
                id=new_id("stp"),
                task_id=task.id,
                step_key=key,
                step_label=item["label"],
                step_order=order,
                attempt_no=1,
                status="pending",
                queue_name=item["queue"],
                input_contract={},
                output_contract={},
            )
        db.add(step)
        created.append(step)
    db.flush()
    return created


def get_latest_step(db: Session, task_id: str, step_key: str) -> TaskStep | None:
    return db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id, TaskStep.step_key == step_key)
        .order_by(TaskStep.attempt_no.desc())
        .limit(1)
    ).first()


def load_upstream_contracts(db: Session, task_id: str) -> dict[str, dict[str, Any]]:
    """
    Requirement 2.1: Load all succeeded step output_contracts from PostgreSQL for a task_id.
    Downstream steps rely exclusively on this standardized dictionary + task.input_snapshot.
    """
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id, TaskStep.status == "succeeded")
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        out[row.step_key] = dict(row.output_contract or {})
    return out


def validate_lean_step_contract(step_key: str, output: dict[str, Any], duration_sec: int = 15) -> dict[str, Any]:
    """Non-blocking contract checker strictly aligned with lean/v20261208 PE schemas."""
    warnings: list[str] = []
    if not isinstance(output, dict):
        return {"ok": False, "warnings": ["输出不是 JSON 对象"]}

    if step_key == "step0":
        # lean/v20261208 step0 has one mixed image pool (`images`); `matching_images` was removed.
        for k in ("商品名称", "images", "客户要求", "商品事实", "卖点与声明", "操作流程", "图片清单", "搭配要求", "疑点"):
            if k not in output:
                warnings.append(f"step0 缺少字段：{k}")
        if not str(output.get("商品名称") or "").strip():
            warnings.append("step0 商品名称 为空（v20261208 必填）")
        if "matching_images" in output:
            warnings.append("step0 输出了已废弃的 matching_images；v20261208 只有一个混合图片池")
    elif step_key == "step1":
        prod = output.get("商品")
        if not isinstance(prod, dict):
            warnings.append("step1 缺少 商品 对象")
        else:
            for k in ("名称", "品牌", "款色", "详细描述", "外观约束", "操作步骤", "注意事项", "卖点", "禁写"):
                if k not in prod:
                    warnings.append(f"step1.商品 缺少字段：{k}")
            sp = prod.get("卖点") or []
            if isinstance(sp, list) and len(sp) > 6:
                warnings.append(f"step1 卖点超过 6 项（当前 {len(sp)} 项）")
        if not isinstance(output.get("图片角色"), dict):
            warnings.append("step1 缺少 图片角色 对象")
        else:
            for k in ("商品参考图", "商品图说明", "搭配参考", "其他"):
                if k not in output["图片角色"]:
                    warnings.append(f"step1.图片角色 缺少字段：{k}")
    elif step_key in ("step2", "step3"):
        for k in ("本片设定", "本片展示搭配", "镜头", "创作资产补充建议"):
            if k not in output:
                warnings.append(f"{step_key} 缺少字段：{k}")
        if not isinstance(output.get("本片设定"), dict):
            warnings.append(f"{step_key} 本片设定 须为对象")
        else:
            primary = output["本片设定"].get("主参考图片序号")
            if not primary:
                warnings.append(f"{step_key} 本片设定.主参考图片序号 缺失（v20261208 必填，step_final 靠它定色）")
        shots = output.get("镜头") or []
        if not isinstance(shots, list) or not shots:
            warnings.append(f"{step_key} 缺少非空 镜头 数组")
        else:
            cursor = 0.0
            for idx, s in enumerate(shots, 1):
                if not isinstance(s, dict):
                    continue
                st = float(s.get("开始秒", -1))
                ed = float(s.get("结束秒", -1))
                if abs(st - cursor) > 0.15:
                    warnings.append(f"镜头{idx} 起止时间不连续（期望 {cursor:.2f}s，实际 {st:.2f}s）")
                if ed <= st:
                    warnings.append(f"镜头{idx} 结束秒 <= 开始秒")
                cursor = max(cursor, ed)
            if abs(cursor - float(duration_sec)) > 0.3:
                warnings.append(f"总镜头时长 {cursor:.2f}s 与锁定片长 {duration_sec}s 不一致")
    elif step_key == "step4":
        script = output.get("详细分镜剧本") or ""
        if not isinstance(script, str) or "### 全片设定" not in script:
            warnings.append("step4 详细分镜剧本缺少 '### 全片设定'")
        if "创作资产补充建议" not in output:
            warnings.append("step4 缺少 创作资产补充建议")
    elif step_key == "step5":
        script = output.get("详细分镜剧本") or ""
        if not isinstance(script, str) or "### 全片设定" not in script:
            warnings.append("step5 详细分镜剧本缺少 '### 全片设定'")
        if "重做反馈落实情况" not in output:
            warnings.append("step5 缺少 重做反馈落实情况")

    return {"ok": len(warnings) == 0, "warnings": warnings}


def recalc_task_progress(db: Session, task: Task) -> None:
    """Recompute task progress & total_cost_yuan from DB task_steps."""
    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task.id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()
    latest: dict[str, TaskStep] = {}
    total_cost = Decimal("0")
    for r in rows:
        latest[r.step_key] = r
        total_cost += Decimal(str(r.cost_yuan or 0))

    active_steps = [s for s in latest.values() if s.status != "skipped"]
    total = max(1, len(active_steps))
    done = sum(1 for s in active_steps if s.status == "succeeded")
    running = [s for s in active_steps if s.status == "running"]

    if task.status == "completed":
        task.progress = 100
    elif task.status == "cancelled":
        task.progress = 0
    else:
        pct = int(round((done / total) * 100))
        if running:
            pct = min(95, pct + max(5, int(round(50 / total))))
            task.current_step = running[0].step_key
        task.progress = min(98, pct)
    task.total_cost_yuan = total_cost
    task.updated_at = utc_now()
    db.flush()
