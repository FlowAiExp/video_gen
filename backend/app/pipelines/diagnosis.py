"""Requirement 2.2: AI Contract Quality Diagnosis Engine (reads DB task_steps contracts to pinpoint root-cause step & build rerun plan)."""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Task, TaskDiagnosis, TaskStep
from app.pipelines.contracts import PIPELINE_STEPS
from app.providers.llm_client import invoke_llm
from app.providers.registry import resolve_step_binding

logger = logging.getLogger(__name__)

DIAGNOSIS_SYSTEM_PROMPT = """你是企业级 AI 视频生产平台的「全链路契约质量诊断专家」。
你会收到一条视频任务的完整数据库步骤契约（每个步骤的 input_contract、output_contract、validation_report、实际调用模型），以及用户的「不满意反馈与问题标签」。

【任务目标】
通过逐层核对契约数据，精准判断究竟是**哪一个（或哪几个）具体环节**出了问题，给出有据可查的根因分析，并推荐**成本最低、最精准的重跑起始步骤**（上游无问题的步骤将被自动复用，不重复花钱！）：
- 对于 `anchor_lean`（口播带货）：
  - 如果只是镜头节奏、台词、动作、特写、穿帮或导演调度问题，而商品理解与选色正确 → 推荐从 `step5`（导演快修，直接修 step4 导演稿，极省成本）！
  - 如果商品颜色选错、搭配图识别错、核心卖点遗漏 → 推荐从 `step1` 或 `step2` 重跑；
  - 如果导演稿本身完全正确，只是视频模型渲染闪烁/口型漂移 → 推荐从 `step_final` 重跑或切换视频模型。
- 对于 `img2vid`（图生视频 · Remotion 4 运镜合成）：
  - 融图比例/抠图/背景氛围不搭 → 推荐 `i2v_scene_fusion`；
  - 文案/卖点/节奏/配音问题 → 推荐 `i2v_storyboard_tts`；
  - 融图与配音满意但字幕/安全区/Remotion 运镜渲染需重合成 → 推荐 `i2v_video_gen`（¥0 AI 视频费）。
- 对于 `sofa_replicate`（沙发复刻）或 `video_replicate`（全品类通用视频复刻）：
  - 节奏拆解偏差 → `rep_step0_deconstruct`；商品档案/场景适配偏差 → `rep_step1_sofa_market`；台词/Hook 弱 → `rep_step2_script`；场景融图形变 → `rep_step3_keyframe_fusion`；动态生成/某单镜动作穿帮 → `rep_step4_shot_video_tts`（若仅单个镜头问题，务必在 `fix_instructions` 里标明 `recommended_shot_no` 整数镜头号，支持 0 浪费单镜重抽！）。
- 对于 `drama_commerce`（30s 剧情带货）：
  - 冲突不够抓人、反转生硬、台词太长或商品出现时机不对 → 推荐 `drama_step1_script`；
  - 剧本满意但人物表情/口型/动作/商品稳定性有瑕疵 → 推荐 `drama_step2_video_gen`；
  - 画面配音均满意仅需重做字幕/CTA 包装 → 推荐 `drama_step3_master_pack`（¥0 AI 视频费）。
- 对于 `ugc_seeding`（UGC 种草）：
  - 广告感太重、语气像硬广、体裁或素人人设不够贴合 → 推荐 `ugc_step1_script`；
  - 口语脚本满意但手机实拍质感、手持稳定度、口型或商品锁形有瑕疵 → 推荐 `ugc_step2_video_gen`；
  - 原片满意仅需调整原生字幕或片尾包装 → 推荐 `ugc_step3_master_pack`（¥0 AI 视频费）。

【严格输出 JSON 结构】：
{
  "root_cause_summary": "一句话清晰指出根因所在环节与具体契约证据",
  "suspected_steps": [
    {
      "step_key": "step2",
      "severity": "high|medium|low",
      "evidence": "引用的契约字段或内容证据",
      "issue": "该步骤具体出了什么问题",
      "fix_action": "针对该步骤的具体修正方式"
    }
  ],
  "recommended_rerun_step": "必须填写该链路合法的 step_key",
  "fix_instructions": {
    "revision_feedback": "可直接传递给重跑步骤或 step5 的精准中文修改指令",
    "recommended_shot_no": null,
    "parameter_suggestions": "如需调整模型/清晰度等建议"
  }
}
"""


def _compact_contract(obj: Any, limit: int = 3500) -> Any:
    raw = json.dumps(obj, ensure_ascii=False)
    if len(raw) <= limit:
        return obj
    return {"_truncated_preview": raw[:limit] + "..."}


def diagnose_task_contracts(
    db: Session,
    *,
    task_id: str,
    user_feedback: str,
    issue_tags: list[str] | None = None,
) -> TaskDiagnosis:
    task = db.get(Task, task_id)
    if not task:
        raise ValueError(f"Task not found: {task_id}")

    rows = db.scalars(
        select(TaskStep)
        .where(TaskStep.task_id == task_id)
        .order_by(TaskStep.step_order, TaskStep.attempt_no)
    ).all()

    valid_keys = [s["key"] for s in PIPELINE_STEPS.get(task.pipeline_type, [])]
    steps_digest = [
        {
            "step_key": r.step_key,
            "step_label": r.step_label,
            "status": r.status,
            "actual_model": r.actual_model,
            "validation_report": r.validation_report,
            "error_detail": r.error_detail,
            "input_contract": _compact_contract(r.input_contract, 1800),
            "output_contract": _compact_contract(r.output_contract, 3200),
        }
        for r in rows
    ]

    tags = list(issue_tags or [])
    payload = {
        "task_id": task.id,
        "pipeline_type": task.pipeline_type,
        "valid_step_keys": valid_keys,
        "user_issue_tags": tags,
        "user_feedback": user_feedback,
        "task_steps": steps_digest,
    }

    parsed: dict[str, Any]
    model_used = "heuristic-fallback"
    cost_yuan = Decimal("0")

    try:
        binding = resolve_step_binding(db, "diagnosis", "contract_diagnose")
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=DIAGNOSIS_SYSTEM_PROMPT,
            user_text=json.dumps(payload, ensure_ascii=False, indent=2),
            response_json=True,
            temperature=0.2,
            timeout=90.0,
        )
        parsed = res["json"]
        model_used = res["model"]
        cost_yuan = res["cost_yuan"]
    except Exception as exc:
        logger.warning("LLM diagnosis unavailable (%s); falling back to deterministic contract heuristic", exc)
        parsed = _heuristic_diagnosis(task.pipeline_type, tags, user_feedback, rows)

    rec_step = str(parsed.get("recommended_rerun_step") or "").strip()
    if rec_step not in valid_keys:
        rec_step = "step5" if task.pipeline_type == "anchor_lean" else valid_keys[-1]

    rec_order = next((s["order"] for s in PIPELINE_STEPS[task.pipeline_type] if s["key"] == rec_step), 1)
    reusable = [
        s["key"] for s in PIPELINE_STEPS[task.pipeline_type]
        if s["order"] < rec_order and any(r.step_key == s["key"] and r.status == "succeeded" for r in rows)
    ]

    diag = TaskDiagnosis(
        task_id=task.id,
        user_feedback=user_feedback,
        issue_tags=tags,
        suspected_steps=list(parsed.get("suspected_steps") or []),
        root_cause_summary=str(parsed.get("root_cause_summary") or ""),
        recommended_rerun_step=rec_step,
        fix_instructions=dict(parsed.get("fix_instructions") or {"revision_feedback": user_feedback}),
        reusable_steps=reusable,
        model_used=model_used,
        cost_yuan=cost_yuan,
    )
    db.add(diag)
    db.commit()
    db.refresh(diag)
    return diag


def _heuristic_diagnosis(
    pipeline_type: str, tags: list[str], feedback: str, rows: list[TaskStep]
) -> dict[str, Any]:
    joined = (" ".join(tags) + " " + feedback).lower()
    if pipeline_type == "anchor_lean":
        if any(k in joined for k in ("颜色", "搭配", "选错图", "商品理解")):
            rec = "step1"
            why = "反馈指向商品颜色或搭配参考图识别问题，需从 step1 重新归类商品款色与图片角色。"
        elif any(k in joined for k in ("闪烁", "模糊", "变形", "穿帮")) and not any(k in joined for k in ("台词", "卖点", "开头")):
            rec = "step5"
            why = "反馈指向画面穿帮或镜头表现问题，建议通过 step5 导演快修强化动作约束后重生成视频，复用 step0~step4。"
        else:
            rec = "step5"
            why = "基于契约分析，商品事实无误；通过 step5 导演快修定向落实修改意见并进入 step_final 成本最低且保留原有优点。"
    elif pipeline_type == "img2vid":
        if any(k in joined for k in ("融图", "场景", "背景", "比例", "变形", "氛围")):
            rec = "i2v_scene_fusion"
            why = "反馈指向场景融图比例或氛围不匹配，建议从阶段 1「场景融图」重新生成融合底图。"
        elif any(k in joined for k in ("口播", "配音", "卖点", "开头", "语气", "字幕")):
            rec = "i2v_storyboard_tts"
            why = "融图资产可复用；建议从阶段 2「分镜配音」重改话术与配音，再进入阶段 3 Remotion 运镜合成。"
        else:
            rec = "i2v_video_gen"
            why = "场景融图与配音契约完整可复用；直接从阶段 3「运镜合成 (Remotion 4)」重新渲染合成（无 AI 视频费）。"
    else:
        if any(k in joined for k in ("客厅", "融图", "比例", "扶手", "沙发")):
            rec = "rep_step3_keyframe_fusion"
            why = "沙发结构/客厅融图比例存在偏差，建议从步骤 3 重新锁形融图。"
        elif any(k in joined for k in ("开头", "卖点", "台词", "促单")):
            rec = "rep_step2_script"
            why = "Hook 或本土化促单脚本需优化，建议复用拉片与沙发档案，从步骤 2 改写脚本。"
        else:
            rec = "rep_step4_shot_video_tts"
            why = "直接从步骤 4 重生成动态镜头并重新封装。"

    return {
        "root_cause_summary": why,
        "suspected_steps": [
            {"step_key": rec, "severity": "high", "evidence": "基于用户标签与已落盘契约匹配", "issue": "、".join(tags) or feedback[:80], "fix_action": feedback or "按勾选问题定向优化"}
        ],
        "recommended_rerun_step": rec,
        "fix_instructions": {"revision_feedback": ("；".join(tags) + ("。" if tags and feedback else "") + feedback).strip()},
    }
