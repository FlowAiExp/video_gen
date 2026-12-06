"""Pipeline B: 口播带货 (Zero-DSH Pure Python, strictly following lean-minimal-v2.md step0..step5..step_final)."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Asset, Task, TaskStep, VideoRecord, new_id, utc_now
from app.pipelines.contracts import (
    get_latest_step,
    load_upstream_contracts,
    recalc_task_progress,
    validate_lean_step_contract,
)
from app.pipelines.lean_prompts import (
    STEP0_SYSTEM_PROMPT,
    STEP1_SYSTEM_PROMPT,
    STEP2_SYSTEM_PROMPT,
    STEP3_SYSTEM_PROMPT,
    STEP4_SYSTEM_PROMPT,
    STEP5_SYSTEM_PROMPT,
    build_step_final_prompt,
)
from app.pipelines.skill_loader import load_lean_skill_context, resolve_host_and_location_media
from app.providers.llm_client import invoke_llm
from app.providers.local_tools import probe_video_meta
from app.providers.registry import resolve_step_binding
from app.providers.yy_client import YingyueVideoClient

logger = logging.getLogger(__name__)


def _resolve_pool_images(db: Session, task: Task) -> list[dict[str, Any]]:
    """Unified single image pool with 1-based original index (per lean-minimal-v2.md, NO matching-NN!)."""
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
    artifact_ids: list[str] | None = None,
    external_task_id: str | None = None,
) -> TaskStep:
    step.status = "succeeded"
    step.output_contract = output_contract
    step.tool_code = tool_code
    step.actual_model = actual_model
    step.cost_yuan = cost_yuan
    step.latency_ms = latency_ms
    step.prompt_tokens = prompt_tokens
    step.completion_tokens = completion_tokens
    step.validation_report = validation or {"ok": True, "warnings": []}
    if artifact_ids:
        step.artifact_ids = artifact_ids
    if external_task_id:
        step.external_task_id = external_task_id
    step.finished_at = utc_now()
    recalc_task_progress(db, task)
    db.commit()
    return step


def execute_lean_step(db: Session, task_id: str, step_key: str) -> dict[str, Any]:
    """
    Execute ONE standardized Lean step purely from DB task.input_snapshot + upstream output_contracts (Requirement 2.1).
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
    duration = int(params.get("duration") or 15)
    pool_images = _resolve_pool_images(db, task)
    if not pool_images:
        raise RuntimeError("商品图片池为空，请至少上传 1 张图片")

    # Engine tier optional model overrides from Admin Console
    override_llm = snap.get("override_llm_tool") if step_key in {"step0", "step1", "step2", "step3", "step4", "step5"} else None
    override_video = snap.get("video_model_id") if step_key == "step_final" else None

    if step_key == "step0":
        # Minimal input per lean-minimal-v2.md: ONLY 商品图片 + 商品详情 + 创作要求
        inp = {
            "商品图片": [{"index": i["index"], "filename": i["filename"], "asset_id": i["asset_id"]} for i in pool_images],
            "商品详情": snap.get("product_detail") or "",
            "创作要求": snap.get("creative_requirements") or "",
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step0", override_primary_code=override_llm)
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP0_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=[(f"商品图片{i['index']}({i['filename']})", i["path"]) for i in pool_images],
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.2)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step0", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step1":
        s0 = upstream.get("step0") or {}
        inp = {
            "商品图片": [{"index": i["index"], "filename": i["filename"]} for i in pool_images],
            "商品详情": snap.get("product_detail") or "",
            "创作要求": snap.get("creative_requirements") or "",
            "step0_客户要求": s0.get("客户要求") or [],
            "step0_商品事实": s0.get("商品事实") or [],
            "step0_卖点与声明": s0.get("卖点与声明") or [],
            "step0_操作流程": s0.get("操作流程") or [],
            "step0_图片清单": s0.get("图片清单") or [],
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step1", override_primary_code=override_llm)
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP1_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=[(f"商品图片{i['index']}({i['filename']})", i["path"]) for i in pool_images],
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.25)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step1", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step2":
        s0 = upstream.get("step0") or {}
        s1 = upstream.get("step1") or {}
        host_id = snap.get("host_id") or "Z001"
        outfit_id = snap.get("outfit_id") or "C002"
        location_id = snap.get("location_id") or "P001"
        skill_ctx = load_lean_skill_context(db, "step2", host_id, outfit_id, location_id)
        inp = {
            "step0_客户要求": s0.get("客户要求") or [],
            "step1_商品理解": s1.get("商品") or {},
            "step1_图片角色": s1.get("图片角色") or {},
            "主播": host_id,
            "主播基础穿搭": outfit_id,
            "拍摄场地": location_id,
            "制作参数": params,
            "风格与剧情补充": snap.get("plot_hint") or "",
            "重做诊断补充要求": snap.get("diagnosis_fix_prompt") or "",
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step2", override_primary_code=override_llm)
        user_payload = json.dumps(inp, ensure_ascii=False, indent=2)
        if skill_ctx:
            user_payload = f"{skill_ctx}\n\n## 本次任务输入契约 JSON\n```json\n{user_payload}\n```"
        # Per lean-minimal-v2.md: step2 does NOT look at raw images directly
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP2_SYSTEM_PROMPT,
            user_text=user_payload,
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.45)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step2", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step3":
        s0 = upstream.get("step0") or {}
        s1 = upstream.get("step1") or {}
        s2 = upstream.get("step2") or {}
        inp = {
            "step2_编剧稿": s2,
            "step0_客户要求": s0.get("客户要求") or [],
            "step1_商品事实": s1.get("商品") or {},
            "制作参数": params,
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step3", override_primary_code=override_llm)
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP3_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.2)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step3", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step4":
        s1 = upstream.get("step1") or {}
        s3 = upstream.get("step3") or upstream.get("step2") or {}
        host_id = snap.get("host_id") or "Z001"
        outfit_id = snap.get("outfit_id") or "C002"
        location_id = snap.get("location_id") or "P001"
        skill_ctx = load_lean_skill_context(db, "step4", host_id, outfit_id, location_id)
        inp = {
            "step3_修订稿": s3,
            "step1_商品事实": s1.get("商品") or {},
            "制作参数": params,
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step4", override_primary_code=override_llm)
        user_payload = json.dumps(inp, ensure_ascii=False, indent=2)
        if skill_ctx:
            user_payload = f"{skill_ctx}\n\n## 本次任务输入契约 JSON\n```json\n{user_payload}\n```"
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP4_SYSTEM_PROMPT,
            user_text=user_payload,
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.35)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step4", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step5":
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
        inp = {
            "step4_详细分镜剧本": s4.get("详细分镜剧本") or "",
            "重做反馈": feedback,
            "step1_商品事实": s1.get("商品") or {},
            "制作参数": params,
            "step3_编剧稿参考": s3,
        }
        step = _prepare_step_row(db, task, step_key, inp)
        binding = resolve_step_binding(db, "anchor_lean", "step5", override_primary_code=override_llm)
        res = invoke_llm(
            binding.primary,
            binding.fallbacks,
            system_instruction=STEP5_SYSTEM_PROMPT,
            user_text=json.dumps(inp, ensure_ascii=False, indent=2),
            images=None,
            response_json=True,
            temperature=float(binding.params.get("temperature", 0.3)),
        )
        out = res["json"]
        val = validate_lean_step_contract("step5", out, duration)
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=res["tool_code"], actual_model=res["model"],
            cost_yuan=res["cost_yuan"], latency_ms=res["latency_ms"],
            prompt_tokens=res["prompt_tokens"], completion_tokens=res["completion_tokens"],
            validation=val,
        )
        return out

    if step_key == "step_final":
        # Pure-code stage per lean-minimal-v2.md: assemble selected color product images + adopted matching (deduped!) + host + room + voice -> YY
        s1 = upstream.get("step1") or {}
        s2 = upstream.get("step3") or upstream.get("step2") or {}
        s4 = upstream.get("step4") or {}
        s5 = upstream.get("step5") or {}
        director_script = (s5.get("详细分镜剧本") if not s5.get("skipped") else None) or s4.get("详细分镜剧本") or ""
        if not director_script.strip():
            raise RuntimeError("step_final 缺少上游导演稿（step4/step5）")

        pool_by_idx = {item["index"]: item for item in pool_images}
        # Color-filtered product indices from step2 -> fallback to step1 图片角色.商品参考图 -> fallback to all
        setting = s2.get("本片设定") or {}
        chosen_prod_indices = [
            int(i) for i in (setting.get("选用商品图序号") or [])
            if str(i).isdigit() and int(i) in pool_by_idx
        ]
        if not chosen_prod_indices:
            role_prods = ((s1.get("图片角色") or {}).get("商品参考图") or [])
            chosen_prod_indices = [int(i) for i in role_prods if str(i).isdigit() and int(i) in pool_by_idx]
        if not chosen_prod_indices:
            chosen_prod_indices = [item["index"] for item in pool_images[:7]]
        chosen_prod_indices = list(dict.fromkeys(chosen_prod_indices))[:7]

        # Adopted matching indices from step2 本片展示搭配.参考素材 (deduplicated against products!)
        matching_notes: dict[int, str] = {}
        for m in s2.get("本片展示搭配") or []:
            if not isinstance(m, dict):
                continue
            obj = str(m.get("对象") or "").strip()
            rel = str(m.get("使用关系") or "").strip()
            keep = "；".join(str(x) for x in (m.get("保持要求") or []) if str(x).strip())
            note = f"对象：{obj}；用法：{rel}" + (f"；保持：{keep}" if keep else "")
            for ref_i in m.get("参考素材") or []:
                if str(ref_i).isdigit() and int(ref_i) in pool_by_idx:
                    idx_i = int(ref_i)
                    matching_notes[idx_i] = (matching_notes.get(idx_i, "") + " " + note).strip()

        host_id = snap.get("host_id") or "Z001"
        outfit_id = snap.get("outfit_id") or "C002"
        location_id = snap.get("location_id") or "P001"
        media = resolve_host_and_location_media(db, host_id, outfit_id, location_id)

        # Strict mechanism order: host -> products (with dual-role dedup!) -> room -> pure matchings -> voice
        image_paths: list[tuple[Path, str | None]] = []
        audio_paths: list[tuple[Path, str | None]] = []
        references: list[dict[str, Any]] = []
        img_num = 0

        if media["host_image"] or media["host_tos_key"]:
            img_num += 1
            image_paths.append((media["host_image"], media["host_tos_key"]))
            references.append({"number": img_num, "role": "host", "source": f"{host_id}/{outfit_id}"})

        for pidx in chosen_prod_indices:
            item = pool_by_idx[pidx]
            img_num += 1
            image_paths.append((item["path"], item["tos_key"]))
            if pidx in matching_notes:
                references.append({"number": img_num, "role": "product_and_matching", "pool_index": pidx, "note": matching_notes[pidx]})
            else:
                references.append({"number": img_num, "role": "product", "pool_index": pidx})

        if media["location_image"] or media["location_tos_key"]:
            img_num += 1
            image_paths.append((media["location_image"], media["location_tos_key"]))
            references.append({"number": img_num, "role": "room", "source": location_id})

        for midx, mnote in matching_notes.items():
            if midx in chosen_prod_indices:
                continue  # Already uploaded once!
            item = pool_by_idx[midx]
            img_num += 1
            image_paths.append((item["path"], item["tos_key"]))
            references.append({"number": img_num, "role": "matching", "pool_index": midx, "note": mnote})

        has_spoken = any(bool(sh.get("口播")) for sh in (s2.get("镜头") or []) if isinstance(sh, dict))
        if has_spoken and (media["voice_audio"] or media["voice_tos_key"]):
            audio_paths.append((media["voice_audio"], media["voice_tos_key"]))
            references.append({"number": 1, "role": "voice", "source": f"{host_id}-voice"})

        final_prompt = build_step_final_prompt(director_script=director_script, references=references)
        inp = {
            "输入模型id": override_video or "",
            "设置": {
                "清晰度": str(params.get("resolution") or "720p"),
                "时长": duration,
                "画幅": str(params.get("ratio") or "9:16"),
                "语言": str(params.get("language") or "英文"),
            },
            "参考素材": references,
            "最终提示词字数": len(final_prompt),
            "导演稿来源": "step5" if (s5 and not s5.get("skipped")) else "step4",
        }
        step = _prepare_step_row(db, task, step_key, inp)

        binding = resolve_step_binding(db, "anchor_lean", "step_final", override_primary_code=override_video)
        yy = YingyueVideoClient(binding.primary)
        settings = get_settings()
        vid_id = new_id("vid")
        out_mp4 = settings.media_path / "videos" / f"{vid_id}.mp4"

        def _on_sub(yy_tid: str, mod: str) -> None:
            step.external_task_id = yy_tid
            step.actual_model = mod
            db.commit()

        yy_res = yy.generate_video(
            db,
            prompt=final_prompt,
            duration=duration,
            ratio=str(params.get("ratio") or "9:16"),
            resolution=str(params.get("resolution") or "720p"),
            image_paths=image_paths,
            audio_paths=audio_paths,
            requested_model_id=override_video or binding.primary.model_name,
            use_plaza_router=bool(binding.params.get("use_plaza_router", True)),
            timeout_seconds=settings.VIDEO_TIMEOUT_SECONDS,
            poll_seconds=settings.VIDEO_POLL_SECONDS,
            output_path=out_mp4,
            on_submitted=_on_sub,
        )

        meta = probe_video_meta(out_mp4)
        sha = hashlib.sha256(out_mp4.read_bytes()).hexdigest()
        poster_id = pool_images[0]["asset_id"] if pool_images else None
        vid = VideoRecord(
            id=vid_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=f"{duration}s · {yy_res['resolution']} · {params.get('ratio', '9:16')} · {params.get('language', '英文')}",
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
        task.final_video_id = vid_id
        task.status = "completed"
        task.completed_at = utc_now()

        out = {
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
            "最终提示词": final_prompt[:3000],
        }
        _finish_step_row(
            db, task, step,
            output_contract=out, tool_code=binding.primary.code, actual_model=yy_res["model"],
            cost_yuan=yy_res["cost_yuan"], latency_ms=yy_res["latency_ms"],
            artifact_ids=[vid_id], external_task_id=yy_res["yy_task_id"],
        )
        return out

    raise ValueError(f"Unknown anchor_lean step_key: {step_key}")
