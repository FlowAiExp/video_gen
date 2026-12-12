"""Sand AI offline batch CLI: submit a step replay, check progress, collect the manifest.

    PYTHONPATH=. ../.venv/bin/python scripts/sand_batch.py submit --dry-run
    PYTHONPATH=. ../.venv/bin/python scripts/sand_batch.py submit --duration 15
    PYTHONPATH=. ../.venv/bin/python scripts/sand_batch.py status --batch-id 123
    PYTHONPATH=. ../.venv/bin/python scripts/sand_batch.py collect --batch-id 123

`submit` returns immediately after the platform accepts the JSONL (202). The batch id is
persisted to `sand_batches` together with the `custom_id -> step` mapping, so `status` and
`collect` can be run later from a different process without re-deriving anything.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sand_probe as probe  # noqa: E402  (shares env loading + step replay helpers)

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.core.storage import VolcTosClient  # noqa: E402
from app.models.entities import SandBatch, Task, TaskStep, utc_now  # noqa: E402
from app.providers.sand_batch import (  # noqa: E402
    SandBatchClient,
    build_jsonl,
    build_native_body,
    sync_due_batches,
)

BATCH_PRICE_USD_PER_SEC = 0.05
USD_TO_CNY = 7.1


def _engine(settings):
    return create_engine(os.environ.get("DATABASE_URL") or settings.DATABASE_URL)


def _ensure_schema(engine) -> None:
    Base.metadata.create_all(bind=engine)


def _public_urls(refs: list[dict], *, dry_run: bool) -> tuple[list[str], list[str]]:
    """Reference media URLs. Batch input needs publicly downloadable HTTPS or asset:// ids."""
    images = [r for r in refs if r["kind"] == "image"]
    audios = [r for r in refs if r["kind"] == "audio"]
    if dry_run:
        return ([f"https://<tos>/{r['path'].name}" for r in images],
                [f"https://<tos>/{r['path'].name}" for r in audios])
    tos = VolcTosClient()
    if not tos.configured:
        raise SystemExit("火山 TOS 凭证未配置，batch 参考素材需要可公开下载的 URL")
    clean = bool(get_settings().YINGYUE_CLEAN_IMAGES)
    image_urls = [tos.ensure_uploaded_url(r["path"], kind="image", existing_tos_key=r["tos_key"],
                                         clean_metadata=clean, prefer_public_direct=True)[0] for r in images]
    audio_urls = [tos.ensure_uploaded_url(r["path"], kind="audio", existing_tos_key=r["tos_key"],
                                         clean_metadata=False, prefer_public_direct=True)[0] for r in audios]
    return image_urls, audio_urls


def cmd_submit(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = _engine(settings)
    _ensure_schema(engine)
    with Session(engine) as db:
        step_id = args.step_id or probe._latest_step_id(db)
        step = db.get(TaskStep, step_id)
        if not step:
            raise SystemExit(f"找不到步骤 {step_id}")
        task = db.get(Task, step.task_id)
        prompt = probe._prompt_text(step)
        refs = probe._refs(db, step, task)
        cfg = (step.input_contract or {}).get("设置") or {}
        duration = int(args.duration or cfg.get("时长") or 5)
        ratio = str(cfg.get("画幅") or "9:16")

        image_urls, audio_urls = _public_urls(refs, dry_run=args.dry_run)
        body = build_native_body(
            model="magi-2",
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            image_urls=image_urls,
            audio_urls=audio_urls,
            generate_audio=True,
        )
        custom_id = f"{step.task_id}:{step.id}:v1"
        payload = build_jsonl([{"custom_id": custom_id, "body": body}])

        print(f"步骤 {step.id} · 任务 {step.task_id} · {len(prompt)} 字 · 图 {len(image_urls)} · 音 {len(audio_urls)}")
        print(f"custom_id={custom_id} · {duration}s · {ratio} · 1080p · 有声")
        print(f"预估 {duration * BATCH_PRICE_USD_PER_SEC:.2f} USD ≈ {duration * BATCH_PRICE_USD_PER_SEC * USD_TO_CNY:.2f} 元（批量价）")

        if args.dry_run:
            line = json.loads(payload.decode("utf-8").splitlines()[0])
            line["body"]["parts"][0]["text"] = line["body"]["parts"][0]["text"][:160] + " …(截断)"
            print("\nJSONL 首行预览:")
            print(json.dumps(line, ensure_ascii=False, indent=2))
            print("\n(dry-run，未提交；去掉 --dry-run 才会真实建批)")
            return

        if not settings.SAND_API_KEY:
            raise SystemExit("SAND_API_KEY 未配置，无法建批")

        client = SandBatchClient(settings.SAND_API_KEY, settings.SAND_BASE_URL)
        created = client.create_batch(
            payload,
            completion_window=args.completion_window,
            idempotency_key=args.idempotency_key or f"step-{step.id}-v1",
        )
        row = SandBatch(
            batch_id=str(created["id"]),
            task_id=step.task_id,
            step_id=step.id,
            completion_window=str(created.get("completionWindow") or args.completion_window),
            status=str(created.get("status") or "running"),
            total_count=int(created.get("totalCount") or 1),
            items={custom_id: {
                "task_id": step.task_id,
                "step_id": step.id,
                "duration": duration,
                "ratio": ratio,
                "prompt_chars": len(prompt),
                "images": len(image_urls),
                "audios": len(audio_urls),
            }},
        )
        db.add(row)
        db.commit()
        print(f"\n已建批 batch_id={row.batch_id} status={row.status} 过期时间={created.get('expiresAt')}")
        print(f"已写入 sand_batches.id={row.id}，之后可用 status / collect 按 batch_id 查询")


def _load_row(db: Session, batch_id: str) -> SandBatch:
    row = db.scalars(select(SandBatch).where(SandBatch.batch_id == str(batch_id))).first()
    if not row:
        raise SystemExit(f"本地没有 batch_id={batch_id} 的记录，先 submit 或手动补一条")
    return row


def cmd_status(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = _engine(settings)
    _ensure_schema(engine)
    client = SandBatchClient(settings.SAND_API_KEY, settings.SAND_BASE_URL)
    with Session(engine) as db:
        row = _load_row(db, args.batch_id)
        data = client.get_batch(row.batch_id)
        row.status = str(data.get("status") or row.status)
        row.progress = data.get("progress") or {}
        row.error = str((data.get("pause") or {}).get("reason") or "")
        row.last_synced_at = utc_now()
        db.commit()
        print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_collect(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = _engine(settings)
    _ensure_schema(engine)
    client = SandBatchClient(settings.SAND_API_KEY, settings.SAND_BASE_URL)
    with Session(engine) as db:
        row = _load_row(db, args.batch_id)
        rows = client.download_results(row.batch_id)
        out = settings.media_path / "batches" / f"{row.batch_id}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

        ok = [r for r in rows if str(r.get("status")) == "succeeded"]
        bad = [r for r in rows if str(r.get("status")) != "succeeded"]
        row.result_path = str(out)
        row.succeeded = len(ok)
        row.failed = len(bad)
        row.status = "collected" if rows else row.status
        row.last_synced_at = utc_now()
        db.commit()

        print(f"批次 {row.batch_id}：成功 {len(ok)}，失败 {len(bad)}，清单 {out}")
        for r in rows:
            cid = r.get("custom_id")
            if r.get("status") == "succeeded":
                output = r.get("output") or {}
                print(f"  {cid} ✓ {output.get('videoUrl')}  ({output.get('width')}x{output.get('height')}, {output.get('duration')}s)")
                meta = (row.items or {}).get(str(cid)) or {}
                if meta:
                    print(f"      对应 step={meta.get('step_id')} task={meta.get('task_id')}")
            else:
                print(f"  {cid} ✗ {((r.get('error') or {}).get('code'))}: {((r.get('error') or {}).get('message'))}")


def cmd_sync(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = _engine(settings)
    _ensure_schema(engine)
    client = SandBatchClient(settings.SAND_API_KEY, settings.SAND_BASE_URL)
    interval = int(args.interval or settings.SAND_BATCH_POLL_SECONDS or 7200)
    with Session(engine) as db:
        result = sync_due_batches(
            db,
            client,
            interval_seconds=interval,
            download_dir=settings.media_path / "batches",
            force=args.force,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("submit", help="建批并立刻返回 batch_id")
    s.add_argument("--step-id", default=None)
    s.add_argument("--duration", type=int, default=None)
    s.add_argument("--completion-window", default="72h")
    s.add_argument("--idempotency-key", default=None)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_submit)

    st = sub.add_parser("status", help="按 batch_id 查进度")
    st.add_argument("--batch-id", required=True)
    st.set_defaults(func=cmd_status)

    c = sub.add_parser("collect", help="下载结果清单并落库")
    c.add_argument("--batch-id", required=True)
    c.set_defaults(func=cmd_collect)

    sy = sub.add_parser("sync", help="按间隔同步所有在途批次（beat 任务的手动版）")
    sy.add_argument("--interval", type=int, default=None, help="覆盖 SAND_BATCH_POLL_SECONDS")
    sy.add_argument("--force", action="store_true", help="忽略间隔立刻查一次")
    sy.set_defaults(func=cmd_sync)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
