"""Celery 4-queue step executors with DB contract chaining, rate limiting, timeout guards & auto-recovery."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.core.database import session_scope
from app.models.entities import Task, TaskStep, utc_now
from app.pipelines.anchor_lean import execute_lean_step
from app.pipelines.contracts import get_latest_step, recalc_task_progress
from app.pipelines.img2vid import execute_img2vid_step
from app.pipelines.sofa_replicate import execute_sofa_replicate_step
from app.providers.yy_client import sync_yy_plaza_to_db
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)

QUEUE_TASK_NAME = {
    "llm_queue": "flowai.step.llm",
    "image_queue": "flowai.step.image",
    "video_queue": "flowai.step.video",
    "render_queue": "flowai.step.render",
}


def dispatch_next_pending_step(task_id: str) -> str | None:
    """
    Find the next pending TaskStep in PostgreSQL for `task_id` and dispatch it to its
    dedicated Celery queue (`llm_queue` / `image_queue` / `video_queue` / `render_queue`).
    """
    with session_scope() as db:
        task = db.get(Task, task_id)
        if not task or task.status in {"completed", "cancelled", "failed"}:
            return None
        if task.cancel_requested:
            task.status = "cancelled"
            return None

        rows = db.scalars(
            select(TaskStep)
            .where(TaskStep.task_id == task_id)
            .order_by(TaskStep.step_order, TaskStep.attempt_no.desc())
        ).all()
        seen: set[str] = set()
        next_step: TaskStep | None = None
        for r in rows:
            if r.step_key in seen:
                continue
            seen.add(r.step_key)
            if r.status == "pending":
                next_step = r
                break

        if not next_step:
            return None

        qname = next_step.queue_name if next_step.queue_name in QUEUE_TASK_NAME else "llm_queue"
        task_name = QUEUE_TASK_NAME[qname]
        step_key = next_step.step_key

    if celery_app.conf.task_always_eager:
        _execute_step_core(task_id, step_key)
        return f"eager-{task_id}-{step_key}"

    async_res = celery_app.send_task(task_name, args=[task_id, step_key], queue=qname, routing_key=qname)
    try:
        with session_scope() as db:
            st = get_latest_step(db, task_id, step_key)
            if st and not st.celery_task_id:
                st.celery_task_id = async_res.id
    except Exception:
        pass
    return async_res.id


def _execute_step_core(task_id: str, step_key: str) -> dict[str, Any]:
    with session_scope() as db:
        task = db.get(Task, task_id)
        if not task:
            raise RuntimeError(f"Task {task_id} not found")
        if task.cancel_requested or task.status == "cancelled":
            task.status = "cancelled"
            return {"cancelled": True}
        ptype = task.pipeline_type

        try:
            if ptype == "anchor_lean":
                out = execute_lean_step(db, task_id, step_key)
            elif ptype == "img2vid":
                out = execute_img2vid_step(db, task_id, step_key)
            elif ptype == "sofa_replicate":
                out = execute_sofa_replicate_step(db, task_id, step_key)
            else:
                raise RuntimeError(f"Unknown pipeline_type: {ptype}")
        except Exception as exc:
            logger.exception("Step %s.%s failed for task %s", ptype, step_key, task_id)
            db.rollback()
            st = get_latest_step(db, task_id, step_key)
            if st:
                st.status = "failed"
                st.error_detail = str(exc)[:3000]
                st.finished_at = utc_now()
            task = db.get(Task, task_id)
            if task and task.status != "cancelled":
                task.status = "failed"
                task.error_message = f"[{step_key}] {str(exc)[:1000]}"
                recalc_task_progress(db, task)
            db.commit()
            if celery_app.conf.task_always_eager:
                return {"failed": True, "step_key": step_key, "error": str(exc)}
            raise

    # Chain strictly from PostgreSQL contract state to the next step's queue
    dispatch_next_pending_step(task_id)
    return out


@celery_app.task(
    name="flowai.step.llm",
    queue="llm_queue",
    rate_limit="30/m",
    soft_time_limit=260,
    time_limit=300,
    autoretry_for=(),
)
def run_llm_step(task_id: str, step_key: str) -> dict[str, Any]:
    return _execute_step_core(task_id, step_key)


@celery_app.task(
    name="flowai.step.image",
    queue="image_queue",
    rate_limit="15/m",
    soft_time_limit=360,
    time_limit=420,
    autoretry_for=(),
)
def run_image_step(task_id: str, step_key: str) -> dict[str, Any]:
    return _execute_step_core(task_id, step_key)


@celery_app.task(
    name="flowai.step.video",
    queue="video_queue",
    rate_limit="10/m",
    soft_time_limit=1200,
    time_limit=1320,
    autoretry_for=(),
)
def run_video_step(task_id: str, step_key: str) -> dict[str, Any]:
    return _execute_step_core(task_id, step_key)


@celery_app.task(
    name="flowai.step.render",
    queue="render_queue",
    rate_limit="10/m",
    soft_time_limit=600,
    time_limit=660,
    autoretry_for=(),
)
def run_render_step(task_id: str, step_key: str) -> dict[str, Any]:
    return _execute_step_core(task_id, step_key)


@celery_app.task(name="flowai.maintenance.sync_yy_plaza", queue="llm_queue")
def periodic_sync_yy_plaza() -> dict[str, Any]:
    with session_scope() as db:
        try:
            return sync_yy_plaza_to_db(db)
        except Exception as exc:
            logger.warning("Periodic YY plaza sync skipped (keeping default catalog): %s", exc)
            return {"ok": False, "error": str(exc)}


@celery_app.task(name="flowai.maintenance.recover_stalled", queue="llm_queue")
def recover_stalled_tasks() -> dict[str, Any]:
    """Detect steps orphaned by worker crash (>25 min in running) and mark failed safely without duplicate paid calls."""
    cutoff = utc_now() - timedelta(minutes=25)
    recovered = 0
    with session_scope() as db:
        stalled = db.scalars(
            select(TaskStep).where(TaskStep.status == "running", TaskStep.started_at < cutoff)
        ).all()
        for st in stalled:
            st.status = "failed"
            st.error_detail = (
                f"Worker 心跳超时已中断（{st.external_task_id or '无外部任务号'}），请核对后一键重试"
            )
            st.finished_at = utc_now()
            task = db.get(Task, st.task_id)
            if task and task.status == "running":
                task.status = "failed"
                task.error_message = f"[{st.step_key}] 任务执行超时，支持保留上游契约一键重试"
                recalc_task_progress(db, task)
            recovered += 1
    return {"recovered": recovered}
