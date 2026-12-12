"""补偿入库：上游已完成、但本地因超时/中断判失败的任务，把成品拉回并恢复状态。

用法（不需要重启任何服务）：
    docker compose exec -T api python /tmp/rescue_timed_out_task.py <task_id> [yy_task_id]

- 不传 yy_task_id 时，从 task_steps.step_final.external_task_id 读取；
- 上游未完成则直接退出，不改任何数据；
- 已经有 final_video_id 的任务视为已恢复，跳过。
"""
from __future__ import annotations

import hashlib
import sys
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.entities import Task, TaskStep, VideoRecord, new_id, utc_now
from app.providers.local_tools import probe_video_meta
from app.providers.registry import get_tool

TOOL_CODE = "yy-v-z02g"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: rescue_timed_out_task.py <task_id> [yy_task_id]")
        return 2
    task_id = argv[1].strip()
    yy_task_id_arg = argv[2].strip() if len(argv) > 2 else ""

    db = SessionLocal()
    settings = get_settings()
    task = db.get(Task, task_id)
    if not task:
        print(f"task not found: {task_id}")
        return 1
    step = db.scalars(
        select(TaskStep).where(TaskStep.task_id == task_id, TaskStep.step_key == "step_final")
    ).first()
    if not step:
        print("step_final not found")
        return 1
    if task.final_video_id:
        print(f"already rescued: {task.final_video_id}")
        return 0

    yy_task_id = yy_task_id_arg or (step.external_task_id or "").strip()
    if not yy_task_id:
        print("no external_task_id on step_final; pass it explicitly")
        return 1

    tool = get_tool(db, TOOL_CODE)
    base = (tool.base_url or "").rstrip("/")
    headers = {"Authorization": f"Bearer {tool.api_key}"}

    r = httpx.get(f"{base}/v1/videos/{yy_task_id}", headers=headers, timeout=30)
    r.raise_for_status()
    st = r.json()
    print("upstream:", st.get("status"), "| progress:", st.get("progress"), "| model:", st.get("model"))
    if str(st.get("status")) != "completed":
        print("上游未完成，保持原状")
        return 0

    video_url = str(st.get("video_url") or "").strip()
    if not video_url:
        print("上游没有 video_url")
        return 1

    vid_id = new_id("vid")
    out_mp4 = settings.media_path / "videos" / f"{vid_id}.mp4"
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", video_url, headers=headers, timeout=600, follow_redirects=True) as resp:
        resp.raise_for_status()
        with open(out_mp4, "wb") as fh:
            for chunk in resp.iter_bytes():
                if chunk:
                    fh.write(chunk)

    meta = probe_video_meta(out_mp4)
    sha = hashlib.sha256(out_mp4.read_bytes()).hexdigest()

    setting = (step.input_contract or {}).get("设置") or {}
    spec = "{duration}s · {res} · {ratio} · {lang}".format(
        duration=setting.get("时长") or 15,
        res=setting.get("清晰度") or "720p",
        ratio=setting.get("画幅") or "9:16",
        lang=setting.get("语言") or "英文",
    )

    price = Decimal(str(tool.unit_price_yuan or 0))
    latency_ms = 0
    if st.get("created_at") and st.get("completed_at"):
        latency_ms = int((int(st["completed_at"]) - int(st["created_at"])) * 1000)

    db.add(
        VideoRecord(
            id=vid_id,
            org_id=task.org_id,
            task_id=task.id,
            product_id=task.product_id,
            name=task.name,
            pipeline_type=task.pipeline_type,
            mode_label=task.mode_label,
            spec_summary=spec,
            version=task.version,
            revision_summary=task.revision_summary or "",
            file_path=str(out_mp4),
            sha256=sha,
            size_bytes=meta["size_bytes"],
            duration_ms=meta["duration_ms"],
            width=meta["width"],
            height=meta["height"],
            model_used=str(st.get("model") or TOOL_CODE),
            total_cost_yuan=Decimal(str(task.total_cost_yuan or 0)) + price,
        )
    )

    task.status = "completed"
    task.progress = 100
    task.current_step = "step_final"
    task.error_message = None
    task.completed_at = utc_now()
    task.final_video_id = vid_id
    task.total_cost_yuan = Decimal(str(task.total_cost_yuan or 0)) + price

    step.status = "succeeded"
    step.actual_model = str(st.get("model") or TOOL_CODE)
    step.tool_code = TOOL_CODE
    step.external_task_id = yy_task_id
    step.cost_yuan = price
    step.latency_ms = latency_ms
    step.finished_at = utc_now()
    step.artifact_ids = [vid_id]
    step.error_detail = None
    step.output_contract = {
        "补偿入库": True,
        "实际模型": step.actual_model,
        "实际清晰度": setting.get("清晰度") or "720p",
        "yy_task_id": yy_task_id,
        "video_id": vid_id,
        "video_url": f"/api/v1/videos/{vid_id}/content",
        "sha256": sha,
        "size_bytes": meta["size_bytes"],
        "duration_ms": meta["duration_ms"],
        "上游完成用时秒": round(latency_ms / 1000, 1),
    }
    db.commit()

    print("rescued:", vid_id, "| size:", meta["size_bytes"], "| dur:", meta["duration_ms"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
