"""Pipeline B: 口播带货 (Zero-DSH Pure Python, strictly following official lean/v20261208 PE step0..step5..step_final)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, Task, TaskStep, VideoRecord, new_id, utc_now
from app.pipelines.contracts import (
    get_latest_step,
    is_task_cancelled,
    load_upstream_contracts,
    recalc_task_progress,
    validate_lean_step_contract,
)
from app.pipelines.lean_prompts import (
    DEFAULT_CLOSING,
    LEAN_PROMPT_SET,
    STEP3_CLOSING,
    STEP4_CLOSING,
    STEP5_CLOSING,
    apply_production_adjustments,
    build_step_final_prompt,
    load_lean_pe,
    normalize_v2_production,
    unescape_text,
)
from app.pipelines.skill_loader import default_outfit_for, load_lean_skill_context, resolve_host_and_location_media
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import probe_video_meta
from app.pipelines.llm_presets import get_presets
from app.providers.registry import get_tool, resolve_step_binding
from app.providers.video_factory import build_video_client

logger = logging.getLogger(__name__)


def _resolve_pool_images(db: Session, task: Task) -> list[dict[str, Any]]:
    """Unified single image pool with 1-based original index (per lean/v20261208)."""
    snap = task.input_snapshot or {}
    asset_ids = list(snap.get("image_asset_ids") or [])
    items: list[dict[str, Any]] = []
    for idx, aid in enumerate(asset_ids, 1):
        asset = db.get(Asset, aid)
        if asset and Path(asset.file_path).is_file():
            items.append({
                "index": idx,
                "asset_id": asset.id,
                "filename": asset.filename,
                "path": Path(asset.file_path),
                "tos_key": asset.tos_key,
            })
    return items


def _preset_binding(db, snap, step_key: str):
    """任务快照指定了 LLM 方案时，用该方案的模型与参数，忽略全局启用方案。"""
    name = (snap or {}).get("llm_preset")
    if not name:
        return None
    cfg = ((get_presets(db).get(name) or {}).get("steps") or {}).get(step_key)
    if not cfg or not cfg.get("primary"):
        return None
    binding = resolve_step_binding(db, "anchor_lean", step_key, override_primary_code=cfg["primary"])
    # 预设里写的降级模型要保留，否则一次 400 就把整步判死。
    fallbacks = []
    for code in cfg.get("fallbacks") or []:
        tool = get_tool(db, str(code))
        if tool and tool.enabled and tool.code != binding.primary.code:
            fallbacks.append(tool)
    binding.fallbacks = fallbacks
    binding.params = dict(cfg.get("params") or {})
    return binding


def _compose_stage_user_text(payload: dict[str, Any], skill_context: str, stage: str) -> str:
    """Assemble the direct user message matching `ai_for_ads/scripts/direct_stage.py`."""
    parts: list[str] = []
    if skill_context:
        parts.append(skill_context)
    header = "## 待审修稿件与核对依据（JSON）" if stage == "step3" else "## 本阶段业务输入（JSON）"
    closing = (
        STEP3_CLOSING
        if stage == "step3"
        else STEP4_CLOSING
        if stage == "step4"
        else STEP5_CLOSING
        if stage == "step5"
        else DEFAULT_CLOSING
    )
    parts.append(
        f"{header}\n\n```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```\n\n{closing}"
    )
    return "\n\n".join(parts)


def _load_effective_production(db: Session, task_id: str, base_production: dict[str, Any]) -> dict[str, Any]:
    """Read effective production settings persisted on step2.validation_report, else base_production."""
    s2_row = get_latest_step(db, task_id, "step2")
    if s2_row and isinstance(s2_row.validation_report, dict):
        eff = s2_row.validation_report.get("effective_production")
        if isinstance(eff, dict) and eff:
            return eff
    return base_production


def _parse_int_index(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _pool_numbers(values: Any, available: set[int], where: str, issues: list[str]) -> list[int]:
    """Keep the in-range image numbers; record every reference that cannot be used."""
    result: list[int] = []
    for item in values if isinstance(values, list) else []:
        number = _parse_int_index(item)
        if number is None or number not in available:
            if where:
                issues.append(f"{where} 引用了无效图片序号 {item!r}，未采用")
            continue
        if number not in result:
            result.append(number)
    return result


def _matching_note(row: dict[str, Any]) -> str:
    """One sentence per adopted matching item, mirroring the lean step_final wording."""
    obj = str(row.get("对象") or "").strip() or "指定搭配物"
    source = (
        "自主选配的搭配物，非售卖商品"
        if str(row.get("选择来源") or "").strip() == "自主选配"
        else "客户指定的搭配物，非售卖商品"
    )
    details: list[str] = []
    for part in (row.get("使用关系"), row.get("初始状态"), row.get("变化安排")):
        if isinstance(part, str):
            text = part.strip("；。 ")
            if text and text not in details:
                details.append(text)
    note = f"参考对象：{obj}（{source}）。"
    if details:
        note += f"本片用法：{'；'.join(details)}。"
    requirements: list[str] = []
    for part in row.get("保持要求") or []:
        if isinstance(part, str):
            text = part.strip()
            if text and text not in requirements:
                requirements.append(text)
    if requirements:
        note += "保持要求：" + "；".join(requirements) + "。"
    return note


def _resolve_pool_roles(
    pool_images: list[dict[str, Any]],
    s0: dict[str, Any],
    s1: dict[str, Any],
    s2: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Group every image of the v20261208 mixed pool exactly as step2 documents it:
    - 主参考图片序号 (required from step2) sets color & appearance
    - remaining step1 `图片角色.商品参考图` ship as structure/fixing refs
    - step2 `本片展示搭配.参考素材` ship as matching refs (must be step1 `搭配参考`)
    - step1 `图片角色.其他` and unclassified images ship as 其他参考图

    Never blocks the run: every problem becomes an issue string.
    """
    available_list = [item["index"] for item in pool_images]
    available = set(available_list)
    issues: list[str] = []

    roles_obj = s1.get("图片角色") if isinstance(s1.get("图片角色"), dict) else {}
    product_numbers = _pool_numbers(roles_obj.get("商品参考图"), available, "step1 图片角色.商品参考图", issues)
    other_numbers = _pool_numbers(roles_obj.get("其他"), available, "step1 图片角色.其他", issues)
    allowed_matching: set[int] = set()
    for row in roles_obj.get("搭配参考") or []:
        if isinstance(row, dict):
            allowed_matching.update(
                _pool_numbers(row.get("图片序号"), available, "step1 图片角色.搭配参考", issues)
            )

    setting = s2.get("本片设定") if isinstance(s2.get("本片设定"), dict) else {}
    primary_raw = setting.get("主参考图片序号")
    if isinstance(primary_raw, int):
        primary_raw = [primary_raw]
    primary = [
        number
        for number in _pool_numbers(primary_raw, available, "step2 本片设定.主参考图片序号", issues)
        if number in product_numbers
    ]
    if not primary and available_list:
        primary = (product_numbers[:1] or available_list[:1])
        issues.append(f"step2 没有给出有效的主参考图片序号，主参考改用图片 {primary[0]}")

    matching_notes: dict[int, list[str]] = {}
    for row in s2.get("本片展示搭配") or []:
        if not isinstance(row, dict):
            issues.append("step2 本片展示搭配 有一项不是对象，未采用")
            continue
        note = _matching_note(row)
        for number in _pool_numbers(row.get("参考素材"), available, "step2 本片展示搭配.参考素材", issues):
            if number not in allowed_matching:
                issues.append(f"step2 搭配参考素材 {number} 不在 step1 图片角色.搭配参考 里，未采用")
                continue
            notes = matching_notes.setdefault(number, [])
            if note not in notes:
                notes.append(note)

    product_notes: dict[int, str] = {}
    usage: dict[int, str] = {}
    # Step1 owns each view; step2 notes are a fallback, not an additional layer.
    for row in roles_obj.get("商品图说明") or []:
        if not isinstance(row, dict):
            continue
        parts = [
            str(row[key]).strip().rstrip("。； ")
            for key in ("用途", "限制")
            if isinstance(row.get(key), str) and row[key].strip()
        ]
        if not parts:
            continue
        for number in _pool_numbers([row.get("图片序号")], available, "step1 图片角色.商品图说明", issues):
            product_notes[number] = "；".join(parts) + "。"
    for row in setting.get("参考图说明") or []:
        if not isinstance(row, dict):
            continue
        parts = [
            f"{key}：{row[key]}"
            for key in ("用途", "限制")
            if isinstance(row.get(key), str) and row[key].strip()
        ]
        if not parts:
            continue
        for number in _pool_numbers([row.get("图片序号")], available, "step2 本片设定.参考图说明", issues):
            usage[number] = "；".join(parts) + "。"

    visible: dict[int, str] = {}
    for row in s0.get("图片清单") or []:
        if not isinstance(row, dict):
            continue
        for number in _pool_numbers([row.get("index")], available, "", []):
            visible[number] = str(row.get("可见内容") or "").strip()

    pool: list[dict[str, Any]] = []
    for index in available_list:
        row_roles: list[str] = []
        if index in primary:
            row_roles.append("primary")
        elif index in product_numbers:
            row_roles.append("supplement")
        if index in matching_notes:
            if index in other_numbers:
                issues.append(f"图片 {index} 被 step1 判为其他，未作为搭配参考")
            else:
                row_roles.append("matching")
        if not row_roles:
            row_roles.append("other")
            if index not in other_numbers:
                issues.append(f"图片 {index} 没有被 step1 分类，按其他参考图处理")
        pool.append({
            "index": index,
            "roles": row_roles,
            "note": " ".join(matching_notes.get(index, [])),
            "visible": visible.get(index, ""),
            "usage": usage.get(index, ""),
            "product_note": product_notes.get(index, ""),
        })
    return pool, issues


def _role_indices(pool: list[dict[str, Any]], role: str) -> list[int]:
    return [row["index"] for row in pool if role in (row.get("roles") or [])]


_SPOKEN_LINE_RE = re.compile(r"^(\s*[-*]\s*\**台词\**\s*[:：]).*$")


def _strip_spoken_lines(script: str) -> tuple[str, int]:
    """Replace every per-shot `- 台词：…` line with 无台词 when the PE requires voice off.

    A missing audio reference alone does not stop the video model from reading the
    spoken lines out of the director script, so the lines have to go too.
    """
    replaced = 0
    out: list[str] = []
    for line in script.splitlines():
        match = _SPOKEN_LINE_RE.match(line)
        if match:
            out.append(f"{match.group(1)}无台词。")
            replaced += 1
            continue
        out.append(line)
    return "\n".join(out), replaced


def _prepare_step_row(db: Session, task: Task, step_key: str, input_contract: dict[str, Any]) -> TaskStep:
    step = get_latest_step(db, task.id, step_key)
    if not step:
        raise RuntimeError(f"TaskStep {step_key} missing for task {task.id}")
    step.status = "running"
    step.input_contract = input_contract
    step.started_at = utc_now()
    step.error_detail = None
    task.status = "running"
    task.current_step = step_key
    recalc_task_progress(db, task)
    db.commit()
    return step


def _finish_step_row(
    db: Session,
    task: Task,
    step: TaskStep,
    *,
    output_contract: dict[str, Any],
    tool_code: str,
    actual_model: str,
    cost_yuan: Decimal,
    latency_ms: int,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    validation: dict[str, Any] | None = None,
    llm_meta: dict[str, Any] | None = None,
    artifact_ids: list[str] | None = None,
    external_task_id: str | None = None,
    mark_completed: bool = False,
    final_video_id: str | None = None,
) -> TaskStep:
    step.status = "succeeded"
    step.output_contract = output_contract
    step.tool_code = tool_code
    step.actual_model = actual_model
    step.cost_yuan = cost_yuan
    step.latency_ms = latency_ms
    step.prompt_tokens = prompt_tokens
    step.completion_tokens = completion_tokens
    val = dict(validation or {"ok": True, "warnings": []})
    if llm_meta:
        val["llm"] = llm_meta
    val.setdefault("prompt_set", LEAN_PROMPT_SET)
    step.validation_report = val
    if artifact_ids:
        step.artifact_ids = artifact_ids
    if external_task_id:
        step.external_task_id = external_task_id
    step.finished_at = utc_now()
    db.refresh(task)
    if is_task_cancelled(task.id) or task.cancel_requested or task.status == "cancelled":
        step.status = "cancelled"
        step.error_detail = "当次外部调用返回时任务已被用户取消，已中止后续步骤"
        task.status = "cancelled"
    elif mark_completed:
        if final_video_id:
            task.final_video_id = final_video_id
        task.status = "completed"
        task.completed_at = utc_now()
    recalc_task_progress(db, task)
    db.commit()
    return step


def _llm_meta(res: dict[str, Any]) -> dict[str, Any]:
    """What the model call actually spent, so truncation and thinking cost stay visible."""
    return {
        "finish_reason": res.get("finish_reason"),
        "thought_tokens": int(res.get("thought_tokens") or 0),
        "max_output_tokens": res.get("max_output_tokens"),
    }


def _merge_warnings(val: dict[str, Any], extra: list[str]) -> dict[str, Any]:
    """Fold task-level normalizer warnings into a step's validation report."""
    if extra:
        val["warnings"] = list(dict.fromkeys([*extra, *val.get("warnings", [])]))
        val["ok"] = not val["warnings"]
    return val


def execute_lean_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    """
    Execute ONE standardized Lean v20261208 step purely from DB task.input_snapshot + upstream output_contracts.
    """
    task = db.get(Task, task_id)
    if not task:
        raise RuntimeError(f"Task not found: {task_id}")
    if task.cancel_requested:
        task.status = "cancelled"
        db.commit()
        return {"cancelled": True}

    existing = get_latest_step(db, task_id, step_key)
    if existing and existing.status in {"succeeded", "skipped"}:
        return existing.output_contract

    snap = task.input_snapshot or {}
    upstream = load_upstream_contracts(db, task_id)
    params = snap.get("params") or {"resolution": "720p", "duration": 15, "ratio": "9:16", "language": "英文"}
    norm_warnings: list[str] = []
    base_production = normalize_v2_production(
        params, snap.get("production_overrides"), warnings=norm_warnings
    )
    duration = int(base_production["视频时长"])
    pool_images = _resolve_pool_images(db, task)
    if not pool_images:
        raise RuntimeError("商品图片池为空，请至少上传 1 张图片")
    # step0/step1 把商品名称列为必填输入，不能再靠拼进 商品详情 里传递。
    product_name = str(snap.get("product_name") or "").strip()

    # Engine tier optional model overrides from Admin Console
    override_llm = snap.get("override_llm_tool") if step_key in {"step0", "step1", "step2", "step3", "step4", "step5"} else None
    override_video = snap.get("video_model_id") if step_key == "step_final" else None

    if step_key == "step0":
        # step0_客户资料整理: 商品名称 + 商品图片 + 商品详情 + 创作要求 + 可选搭配要求 + 是否人脸遮盖
        inp: dict[str, Any] = {
            "商品名称": product_name,
            "商品详情": snap.get("product_detail") or "",
            "是否人脸遮盖": "是" if snap.get("face_mask") else "否",
            "原始图片编号与文件名": [
                {"index": i["index"], "filename": i["filename"]} for i in pool_images
            ],
        }
        if (snap.get("creative_requirements") or "").strip():
            inp["创作要求"] = snap["creative_requirements"].strip()
        if (snap.get("matching_requirements") or "").strip():
            inp["搭配要求"] = snap["matching_requirements"].strip()

        step = _prepare_step_row(
            db,
            task,
            step_key,
            {
                **inp,
                "商品图片": [{"index": i["index"], "filename": i["filename"]} for i in pool_images],
                "prompt_set": LEAN_PROMPT_SET,
            },
        )
        binding = _preset_binding(db, snap, "step0") or resolve_step_binding(
            db, "anchor_lean", "step0", override_primary_code=override_llm
        )
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=load_lean_pe("step0"),
            user_text=_compose_stage_user_text(inp, "", "step0"),
            images=[(f"图片{i['index']}: {i['filename']}", i["path"]) for i in pool_images],
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.2)),
            reasoning_effort=(binding.params or {}).get("reasoning_effort"),
        )
        out = res["json"]
        val = _merge_warnings(validate_lean_step_contract("step0", out, duration), norm_warnings)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val, llm_meta=_llm_meta(res),
        )
        return out

    if step_key == "step1":
        # step1_商品理解: 商品名称 + 商品图片 + 原文 + unpacked step0 fields
        s0 = upstream.get("step0") or {}
        inp = {"商品名称": product_name, "商品详情": snap.get("product_detail") or ""}
        if (snap.get("creative_requirements") or "").strip():
            inp["创作要求"] = snap["creative_requirements"].strip()
        if (snap.get("matching_requirements") or "").strip():
            inp["搭配要求"] = snap["matching_requirements"].strip()
        for key in ("客户要求", "商品事实", "卖点与声明", "操作流程", "图片清单", "搭配要求", "疑点"):
            if key in s0:
                inp[key] = s0[key]

        step = _prepare_step_row(
            db,
            task,
            step_key,
            {
                **inp,
                "商品图片": [{"index": i["index"], "filename": i["filename"]} for i in pool_images],
                "prompt_set": LEAN_PROMPT_SET,
            },
        )
        binding = _preset_binding(db, snap, "step1") or resolve_step_binding(
            db, "anchor_lean", "step1", override_primary_code=override_llm
        )
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=load_lean_pe("step1"),
            user_text=_compose_stage_user_text(inp, "", "step1"),
            images=[(f"图片{i['index']}: {i['filename']}", i["path"]) for i in pool_images],
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.25)),
            reasoning_effort=(binding.params or {}).get("reasoning_effort"),
        )
        out = res["json"]
        val = _merge_warnings(validate_lean_step_contract("step1", out, duration), norm_warnings)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val, llm_meta=_llm_meta(res),
        )
        return out

    if step_key == "step2":
        # step2_编剧: 客户要求 + 搭配要求 + 商品事实 + 图片角色 + 主播/穿搭/场地 + full 制作参数 + selected descriptions/methods (NO raw images)
        s0 = upstream.get("step0") or {}
        s1 = upstream.get("step1") or {}
        host_id = snap.get("host_id") or "Z001"
        outfit_id = snap.get("outfit_id") or default_outfit_for(db, host_id)
        location_id = snap.get("location_id") or "P001"
        skill_ctx = load_lean_skill_context(db, "step2", host_id, outfit_id, location_id)
        inp = {
            "客户要求": s0.get("客户要求") or [],
            "搭配要求": s0.get("搭配要求") or [],
            "商品事实": s1.get("商品") or {},
            "固定部件": s1.get("固定部件") or [],
            "图片角色": s1.get("图片角色") or {},
            "主播": host_id,
            "主播基础穿搭": outfit_id,
            "拍摄场地": location_id,
            "主播 skill": "ecommerce-hosts",
            "场地 skill": "ecommerce-locations",
            "编剧 skill": "overseas-ecommerce-writer",
            "制作参数": base_production,
        }
        if (snap.get("plot_hint") or "").strip():
            inp["风格与剧情补充"] = snap["plot_hint"].strip()
        if (snap.get("diagnosis_fix_prompt") or "").strip():
            inp["重做诊断补充要求"] = snap["diagnosis_fix_prompt"].strip()

        step = _prepare_step_row(db, task, step_key, {**inp, "prompt_set": LEAN_PROMPT_SET})
        binding = _preset_binding(db, snap, "step2") or resolve_step_binding(
            db, "anchor_lean", "step2", override_primary_code=override_llm
        )
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=load_lean_pe("step2"),
            user_text=_compose_stage_user_text(inp, skill_ctx, "step2"),
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.45)),
            reasoning_effort=(binding.params or {}).get("reasoning_effort"),
        )
        out = res["json"]
        eff_prod, prod_warns = apply_production_adjustments(base_production, out.get("制作参数调整"))
        val = _merge_warnings(validate_lean_step_contract("step2", out, duration), norm_warnings)
        if prod_warns:
            val["warnings"] = list(dict.fromkeys([*val.get("warnings", []), *prod_warns]))
            val["ok"] = len(val["warnings"]) == 0
        val["effective_production"] = eff_prod
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val, llm_meta=_llm_meta(res),
        )
        return out

    if step_key == "step3":
        # step3 编剧快修：口播链路已停用该步。快修模型反复在“重写整份 JSON”上出错
        # （口播变数字数组、字段丢失、键名带标点），而它的收益只是文字润色。
        # 现在直接把 step2 的成品当 step3 产出，保留结构完全不变，交导演阶段。
        s2_row = get_latest_step(db, task_id, "step2")
        if not s2_row or s2_row.status != "succeeded":
            raise RuntimeError("step3 已改为透传 step2，但 step2 尚无成功产出")
        out = dict(s2_row.output_contract or {})
        step = _prepare_step_row(db, task, step_key, {
            "prompt_set": LEAN_PROMPT_SET,
            "passthrough_from": "step2",
            "note": "编剧快修已停用，直接沿用编剧稿",
        })
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code="passthrough:step2", actual_model="",
            cost_yuan=Decimal("0"), latency_ms=0,
            validation={"ok": True, "warnings": [], "passthrough": True, "source": "step2"},
        )
        return out

    if step_key == "step4":
        # step4_导演: 编剧稿 + 商品事实 + 制作参数 + 编剧稿问题.
        # v20261208's director PE carries its own method and example and refuses external
        # skill material, so no skill context is injected here.
        s1 = upstream.get("step1") or {}
        s3 = upstream.get("step3") or upstream.get("step2") or {}
        s3_row = get_latest_step(db, task_id, "step3") or get_latest_step(db, task_id, "step2")
        s3_warnings = list((s3_row.validation_report or {}).get("warnings") or []) if s3_row else []
        eff_prod = _load_effective_production(db, task_id, base_production)
        inp = {
            "编剧稿": s3,
            "商品事实": s1.get("商品") or {},
            "固定部件": s1.get("固定部件") or [],
            "制作参数": eff_prod,
            "编剧稿问题": s3_warnings,
            "导演 skill": "overseas-ecommerce-director",
        }
        step = _prepare_step_row(db, task, step_key, {**inp, "prompt_set": LEAN_PROMPT_SET})
        binding = _preset_binding(db, snap, "step4") or resolve_step_binding(
            db, "anchor_lean", "step4", override_primary_code=override_llm
        )
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=load_lean_pe("step4"),
            user_text=_compose_stage_user_text(inp, "", "step4"),
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.35)),
            reasoning_effort=(binding.params or {}).get("reasoning_effort"),
        )
        out = res["json"]
        if isinstance(out.get("详细分镜剧本"), str):
            out["详细分镜剧本"] = unescape_text(out["详细分镜剧本"])
        val = _merge_warnings(validate_lean_step_contract("step4", out, duration), norm_warnings)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val, llm_meta=_llm_meta(res),
        )
        return out

    if step_key == "step5":
        # step5_导演快修（重做触发）: 详细分镜剧本 + 重做反馈 + 商品事实 + 制作参数 + 编剧稿
        feedback = (task.revision_feedback or "").strip()
        step = get_latest_step(db, task.id, "step5")
        if not feedback:
            if step:
                step.status = "skipped"
                step.output_contract = {"skipped": True}
                db.commit()
            return {"skipped": True}
        s1 = upstream.get("step1") or {}
        s3 = upstream.get("step3") or upstream.get("step2") or {}
        s4 = upstream.get("step4") or {}
        eff_prod = _load_effective_production(db, task_id, base_production)
        base_director_script = (snap.get("prev_director_script") or "").strip() or (s4.get("详细分镜剧本") or "")
        inp = {
            "详细分镜剧本": base_director_script,
            "重做反馈": feedback,
            "商品事实": s1.get("商品") or {},
            "制作参数": eff_prod,
            "编剧稿": s3,
        }
        step = _prepare_step_row(db, task, step_key, {**inp, "prompt_set": LEAN_PROMPT_SET})
        binding = _preset_binding(db, snap, "step5") or resolve_step_binding(
            db, "anchor_lean", "step5", override_primary_code=override_llm
        )
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=load_lean_pe("step5"),
            user_text=_compose_stage_user_text(inp, "", "step5"),
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.3)),
            reasoning_effort=(binding.params or {}).get("reasoning_effort"),
        )
        out = res["json"]
        if isinstance(out.get("详细分镜剧本"), str):
            out["详细分镜剧本"] = unescape_text(out["详细分镜剧本"])
        val = _merge_warnings(validate_lean_step_contract("step5", out, duration), norm_warnings)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val, llm_meta=_llm_meta(res),
        )
        return out

    if step_key == "step_final":
        # Pure-code step_final stage: every pool image ships once with the role step1/step2 gave it,
        # plus host, room and an optional voice reference -> YY.
        s0 = upstream.get("step0") or {}
        s1 = upstream.get("step1") or {}
        s2 = upstream.get("step3") or upstream.get("step2") or {}
        s4 = upstream.get("step4") or {}
        s5 = upstream.get("step5") or {}
        eff_prod = _load_effective_production(db, task_id, base_production)
        director_script = (s5.get("详细分镜剧本") if not s5.get("skipped") else None) or s4.get("详细分镜剧本") or ""
        if not director_script.strip():
            raise RuntimeError("step_final 缺少上游导演稿（step4/step5）")

        pool_by_idx = {item["index"]: item for item in pool_images}
        pool_roles, pool_issues = _resolve_pool_roles(pool_images, s0, s1, s2)

        spoken_enabled = (
            eff_prod.get("主播是否口播", "是") == "是"
            and eff_prod.get("声音模式", "正常") == "正常"
        )
        if not spoken_enabled:
            # 声音模式=无语音/全静音 or 主播是否口播=否: the PE requires all human voice off,
            # so the spoken lines must not survive into the video prompt.
            director_script, muted_lines = _strip_spoken_lines(director_script)
            if muted_lines:
                pool_issues.append(
                    f"声音模式/口播开关要求关闭人声，已把 {muted_lines} 处 `- 台词` 改为无台词"
                )

        host_id = snap.get("host_id") or "Z001"
        outfit_id = snap.get("outfit_id") or default_outfit_for(db, host_id)
        location_id = snap.get("location_id") or "P001"
        media = resolve_host_and_location_media(db, host_id, outfit_id, location_id)

        # Request order is fixed: whole pool (in upload order) -> host -> room -> voice.
        # Pool first so that pool index N is literally @图片N, which keeps step1 图片角色
        # numbering, the director script's references and the final prompt aligned.
        # Nothing is trimmed here: `select_yy_candidates` only offers models whose
        # max_images / max_prompt_chars can actually carry this request.
        image_paths: list[tuple[Path, str | None]] = []
        audio_paths: list[tuple[Path, str | None]] = []
        references: list[dict[str, Any]] = []
        img_num = 0

        for row in pool_roles:
            item = pool_by_idx[row["index"]]
            img_num += 1
            image_paths.append((item["path"], item["tos_key"]))
            references.append({
                "number": img_num,
                "role": "pool",
                "pool_index": row["index"],
                "roles": row["roles"],
                "note": row["note"],
                "visible": row["visible"],
                "usage": row["usage"],
                "product_note": row.get("product_note", ""),
            })

        if media["host_image"] or media["host_tos_key"]:
            img_num += 1
            image_paths.append((media["host_image"], media["host_tos_key"]))
            references.append({"number": img_num, "role": "host", "source": f"{host_id}/{outfit_id}"})

        if media["location_image"] or media["location_tos_key"]:
            img_num += 1
            image_paths.append((media["location_image"], media["location_tos_key"]))
            references.append({"number": img_num, "role": "room", "source": location_id})

        has_spoken = (
            spoken_enabled
            and any(bool(sh.get("口播")) for sh in (s2.get("镜头") or []) if isinstance(sh, dict))
        )
        if has_spoken and (media["voice_audio"] or media["voice_tos_key"]):
            audio_paths.append((media["voice_audio"], media["voice_tos_key"]))
            references.append({"number": 1, "role": "voice", "source": f"{host_id}-voice"})

        final_prompt = build_step_final_prompt(director_script=director_script, references=references)
        inp = {
            "prompt_set": LEAN_PROMPT_SET,
            "输入模型id": override_video or "",
            "设置": {
                "清晰度": str(eff_prod["清晰度"]),
                "时长": duration,
                "画幅": str(eff_prod["画幅"]),
                "语言": str(eff_prod["语音语言"]),
            },
            "商品主参考序号": _role_indices(pool_roles, "primary"),
            "商品补充参考序号": _role_indices(pool_roles, "supplement"),
            "搭配参考序号": _role_indices(pool_roles, "matching"),
            "其他参考序号": _role_indices(pool_roles, "other"),
            "参考素材": references,
            "固定部件": s1.get("固定部件") or [],
            "最终提示词字数": len(final_prompt),
            "导演稿来源": "step5" if (s5 and not s5.get("skipped")) else "step4",
        }
        step = _prepare_step_row(db, task, step_key, inp)

        binding = resolve_step_binding(db, "anchor_lean", "step_final", override_primary_code=override_video)
        video_client = build_video_client(binding.primary)
        settings = get_settings()
        vid_id = new_id("vid")
        out_mp4 = settings.media_path / "videos" / f"{vid_id}.mp4"

        # Keep the exact prompt bytes: the YY side is the only other copy, and it is not queryable.
        prompt_dir = settings.media_path / "prompts"
        prompt_dir.mkdir(parents=True, exist_ok=True)
        prompt_file = prompt_dir / f"{vid_id}.txt"
        prompt_file.write_text(final_prompt, encoding="utf-8")

        if bool(snap.get("prepare_only")):
            # Build-only mode: keep the exact prompt bytes and stop before any video submit.
            out = {
                "prompt_set": LEAN_PROMPT_SET,
                "prepare_only": True,
                "最终提示词": final_prompt[:3000],
                "最终提示词全文": str(prompt_file),
                "最终提示词字数": len(final_prompt),
                "参考素材": references,
                "参考素材数": {"images": len(image_paths), "audios": len(audio_paths)},
            }
            _finish_step_row(
                db, task, step,
                output_contract=out, tool_code=binding.primary.code, actual_model="",
                cost_yuan=Decimal("0"), latency_ms=0,
                validation={"ok": True, "warnings": pool_issues, "prepare_only": True},
                mark_completed=True,
            )
            return out

        def _on_sub(yy_tid: str, mod: str) -> None:
            step.external_task_id = yy_tid
            step.actual_model = mod
            db.commit()

        yy_res = video_client.generate_video(
            db,
            prompt=final_prompt,
            duration=duration,
            ratio=str(eff_prod["画幅"]),
            resolution=str(eff_prod["清晰度"]),
            image_paths=image_paths,
            audio_paths=audio_paths,
            requested_model_id=override_video or binding.primary.model_name,
            preferred_models=snap.get("video_models") or None,
            use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
            allowed_families=snap.get("video_families") or None,
            tier_scoped=True,
            timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
            poll_seconds=settings.VIDEO_POLL_SECONDS,
            output_path=out_mp4,
            on_submitted=_on_sub,
            idempotency_seed=f"{task.id}:step_final:{hashlib.sha256(final_prompt.encode('utf-8')).hexdigest()[:16]}",
            should_cancel=lambda: is_task_cancelled(task.id),
        )

        meta = probe_video_meta(out_mp4)
        sha = hashlib.sha256(out_mp4.read_bytes()).hexdigest()
        poster_id = pool_images[0]["asset_id"] if pool_images else None
        vid = VideoRecord(
            id=vid_id,
            org_id=task.org_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=f"{duration}s · {yy_res['resolution']} · {eff_prod['画幅']} · {eff_prod['语音语言']}",
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(out_mp4),
            poster_asset_id=poster_id,
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=yy_res["model"],
            total_cost_yuan=Decimal(str(task.total_cost_yuan or 0)) + yy_res["cost_yuan"],
        )
        db.add(vid)

        out = {
            "prompt_set": LEAN_PROMPT_SET,
            "实际模型": yy_res["model"],
            "模型家族": yy_res["family"],
            "实际清晰度": yy_res["resolution"],
            "yy_task_id": yy_res["yy_task_id"],
            "video_id": vid_id,
            "video_url": f"/api/v1/videos/{vid_id}/content",
            "sha256": sha,
            "size_bytes": meta["size_bytes"],
            "duration_ms": meta["duration_ms"],
            "参考素材数": {"images": len(image_paths), "audios": len(audio_paths)},
            "参考素材传输": yy_res.get("reference_transport", "url"),
            "最终提示词": final_prompt[:3000],
            "最终提示词全文": str(prompt_file),
        }
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=binding.primary.code, actual_model=yy_res["model"],
            cost_yuan=yy_res["cost_yuan"], latency_ms=yy_res["latency_ms"],
            validation={"ok": not pool_issues, "warnings": pool_issues},
            artifact_ids=[vid_id], external_task_id=yy_res["yy_task_id"],
            mark_completed=True, final_video_id=vid_id,
        )
        return out

    raise ValueError(f"Unknown anchor_lean step_key: {step_key}")
