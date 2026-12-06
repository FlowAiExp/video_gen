"""Standardized step contract definitions, DB contract handoff, and validators (Requirements 2.1 - 2.4)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Task, TaskStep, new_id, utc_now

# ==============================================================================
# Canonical step blueprints per pipeline
# ==============================================================================
PIPELINE_STEPS: dict[str, list[dict[str, Any]]] = {
    # Pipeline B: 口播带货 (strictly aligned with lean-minimal-v2.md)
    "anchor_lean": [
        {"key": "step0", "label": "客户资料整理", "order": 1, "queue": "llm_queue"},
        {"key": "step1", "label": "商品理解与分图", "order": 2, "queue": "llm_queue"},
        {"key": "step2", "label": "编剧分镜与台词", "order": 3, "queue": "llm_queue"},
        {"key": "step3", "label": "导演快修(编剧稿)", "order": 4, "queue": "llm_queue"},
        {"key": "step4", "label": "导演可执行稿", "order": 5, "queue": "llm_queue"},
        {"key": "step5", "label": "导演快修(重做反馈)", "order": 6, "queue": "llm_queue"},
        {"key": "step_final", "label": "视频组装与生成", "order": 7, "queue": "video_queue"},
    ],
    # Pipeline A: 场景运镜广告 (aligned with ai_export_ads_video: 场景融图 -> 分镜配音 -> Remotion 4 运镜合成, zero AI video)
    "img2vid": [
        {"key": "i2v_scene_fusion", "label": "场景融图", "order": 1, "queue": "image_queue"},
        {"key": "i2v_storyboard_tts", "label": "分镜配音", "order": 2, "queue": "llm_queue"},
        {"key": "i2v_video_gen", "label": "运镜合成 (Remotion 4)", "order": 3, "queue": "render_queue"},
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
    """Non-blocking contract checker aligned with lean-minimal-v2.md (records issues for AI diagnosis)."""
    warnings: list[str] = []
    if not isinstance(output, dict):
        return {"ok": False, "warnings": ["输出不是 JSON 对象"]}

    if step_key == "step0":
        for k in ("客户要求", "商品事实", "卖点与声明", "操作流程", "图片清单", "疑点"):
            if k not in output:
                warnings.append(f"step0 缺少字段：{k}")
    elif step_key == "step1":
        prod = output.get("商品")
        if not isinstance(prod, dict):
            warnings.append("step1 缺少 商品 对象")
        else:
            for k in ("名称", "款色", "详细描述", "外观约束", "操作步骤", "卖点", "禁写"):
                if k not in prod:
                    warnings.append(f"step1.商品 缺少字段：{k}")
            sp = prod.get("卖点") or []
            if isinstance(sp, list) and len(sp) > 6:
                warnings.append(f"step1 卖点超过 6 项（当前 {len(sp)} 项）")
        if not isinstance(output.get("图片角色"), dict):
            warnings.append("step1 缺少 图片角色 对象")
    elif step_key in ("step2", "step3"):
        if not isinstance(output.get("本片设定"), dict):
            warnings.append(f"{step_key} 缺少 本片设定")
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
    elif step_key in ("step4", "step5"):
        script = output.get("详细分镜剧本") or ""
        if not isinstance(script, str) or "### 全片设定" not in script:
            warnings.append(f"{step_key} 详细分镜剧本缺少 '### 全片设定'")
        if step_key == "step5" and "重做反馈落实情况" not in output:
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
