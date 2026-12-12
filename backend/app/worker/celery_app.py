"""Celery 5 + Redis 4-Queue Architecture (llm_queue / image_queue / video_queue / render_queue)."""
from __future__ import annotations

from celery import Celery
from kombu import Exchange, Queue

from app.core.config import get_settings

s = get_settings()

celery_app = Celery(
    "flowai_video_gen",
    broker=s.CELERY_BROKER_URL,
    backend=s.CELERY_RESULT_BACKEND,
    include=["app.worker.tasks"],
)

default_exchange = Exchange("flowai", type="direct")

def _sand_batch_seconds() -> float:
    """Batch reconcile interval; non-positive parks it at once a day (effectively off)."""
    value = int(s.SAND_BATCH_POLL_SECONDS or 0)
    return float(max(60, value)) if value > 0 else 86400.0


def _sync_seconds() -> float:
    """Catalog refresh interval; a non-positive setting parks it at once a day."""
    value = int(s.YY_MODEL_SYNC_SECONDS or 0)
    return float(value) if value > 0 else 86400.0


celery_app.conf.update(
    timezone=s.TZ,
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600},
    task_always_eager=s.CELERY_ALWAYS_EAGER,
    task_eager_propagates=False,
    task_default_queue="llm_queue",
    task_queues=(
        Queue("llm_queue", default_exchange, routing_key="llm_queue"),
        Queue("image_queue", default_exchange, routing_key="image_queue"),
        Queue("video_queue", default_exchange, routing_key="video_queue"),
        Queue("render_queue", default_exchange, routing_key="render_queue"),
    ),
    task_routes={
        "flowai.step.llm": {"queue": "llm_queue", "routing_key": "llm_queue"},
        "flowai.step.image": {"queue": "image_queue", "routing_key": "image_queue"},
        "flowai.step.video": {"queue": "video_queue", "routing_key": "video_queue"},
        "flowai.step.render": {"queue": "render_queue", "routing_key": "render_queue"},
        "flowai.maintenance.sync_yy_plaza": {"queue": "llm_queue", "routing_key": "llm_queue"},
        "flowai.maintenance.recover_stalled": {"queue": "llm_queue", "routing_key": "llm_queue"},
        "flowai.maintenance.sync_sand_batches": {"queue": "llm_queue", "routing_key": "llm_queue"},
    },
    beat_schedule={
        "sync-yy-model-catalog": {
            "task": "flowai.maintenance.sync_yy_plaza",
            # Model availability and pricing move; refresh often so the workbench's
            # candidate pool does not go stale. 0 disables the refresh entirely.
            "schedule": _sync_seconds(),
        },
        "recover-stalled-tasks-every-10m": {
            "task": "flowai.maintenance.recover_stalled",
            "schedule": 600.0,
        },
        "sync-sand-batches": {
            "task": "flowai.maintenance.sync_sand_batches",
            # Offline batches have no SLA; 2h keeps the platform quiet while still
            # resolving finished manifests the same day. Set <=0 to disable.
            "schedule": _sand_batch_seconds(),
        },
    },
)
