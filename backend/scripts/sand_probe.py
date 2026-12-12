"""Replay one finished `step_final` against Sand AI's Ark-compatible MAGI-2 endpoint.

Opt-in probe: this script never writes pipeline bindings, engine tiers or task
snapshots. It reads a real step's saved prompt plus the same reference media the
run used, and sends one generation to Sand AI.

    PYTHONPATH=. ../.venv/bin/python scripts/sand_probe.py --dry-run
    PYTHONPATH=. ../.venv/bin/python scripts/sand_probe.py --execute

Without SAND_API_KEY the script can still dry-run and print the exact request body.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.models.entities import Asset, Task, TaskStep  # noqa: E402
from app.pipelines.skill_loader import resolve_host_and_location_media  # noqa: E402
from app.providers.registry import ResolvedTool  # noqa: E402
from app.providers.sand_client import sand_tool_capabilities  # noqa: E402
from app.providers.video_factory import build_video_client  # noqa: E402

STEP_KEY = "step_final"


def _latest_step_id(db: Session) -> str:
    row = db.scalars(
        select(TaskStep)
        .where(TaskStep.step_key == STEP_KEY, TaskStep.status == "succeeded")
        .order_by(TaskStep.created_at.desc())
        .limit(1)
    ).first()
    if not row:
        raise SystemExit(f"没有找到成功的 {STEP_KEY} 步骤")
    return row.id


def _prompt_text(step: TaskStep) -> str:
    out = step.output_contract or {}
    path = out.get("最终提示词全文")
    if path and Path(path).is_file():
        return Path(path).read_text(encoding="utf-8")
    inline = out.get("最终提示词") or (step.input_contract or {}).get("最终提示词")
    if inline:
        return str(inline)
    raise SystemExit(f"步骤 {step.id} 没有保存最终提示词")


def _refs(db: Session, step: TaskStep, task: Task) -> list[dict[str, Any]]:
    """Rebuild the same ordered reference list the step used: pool -> host -> room -> voice."""
    snap = task.input_snapshot or {}
    image_ids = list(snap.get("image_asset_ids") or [])
    media = resolve_host_and_location_media(
        db,
        str(snap.get("host_id") or "Z001"),
        str(snap.get("outfit_id") or ""),
        str(snap.get("location_id") or "P001"),
    )
    rows: list[dict[str, Any]] = []
    for ref in (step.input_contract or {}).get("参考素材") or []:
        role = str(ref.get("role") or "")
        if role == "pool":
            idx = int(ref.get("pool_index") or 0)
            if not (1 <= idx <= len(image_ids)):
                continue
            asset = db.get(Asset, image_ids[idx - 1])
            if asset and Path(asset.file_path).is_file():
                rows.append({"kind": "image", "tag": f"@图片{ref.get('number')}", "path": Path(asset.file_path), "tos_key": asset.tos_key, "role": role, "asset_id": asset.id})
        elif role == "host" and media.get("host_image"):
            rows.append({"kind": "image", "tag": f"@图片{ref.get('number')}", "path": Path(media["host_image"]), "tos_key": media.get("host_tos_key"), "role": role})
        elif role == "room" and media.get("location_image"):
            rows.append({"kind": "image", "tag": f"@图片{ref.get('number')}", "path": Path(media["location_image"]), "tos_key": media.get("location_tos_key"), "role": role})
        elif role == "voice" and media.get("voice_audio"):
            rows.append({"kind": "audio", "tag": f"@音频{ref.get('number')}", "path": Path(media["voice_audio"]), "tos_key": media.get("voice_tos_key"), "role": role})
    return rows


def _tool(settings: Any, price: float) -> ResolvedTool:
    return ResolvedTool(
        code="sand-magi-2",
        name="Sand AI · MAGI-2 1080p",
        category="video_gen",
        provider="sand",
        model_name="magi-2",
        is_local=False,
        base_url=settings.SAND_BASE_URL,
        api_key=settings.SAND_API_KEY,
        billing_mode="per_second",
        unit_price_yuan=Decimal(str(price)),
        input_token_price_per_1k=None,
        output_token_price_per_1k=None,
        capabilities=sand_tool_capabilities(),
        extra_config={
            "tos_bucket": settings.TOS_BUCKET,
            "tos_region": settings.TOS_REGION,
            "tos_endpoint": settings.TOS_ENDPOINT,
            "tos_public_read": settings.TOS_PUBLIC_READ,
        },
        enabled=True,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step-id", default=None, help=f"默认取最近一次成功的 {STEP_KEY}")
    ap.add_argument("--duration", type=int, default=None, help="秒，默认沿用该步骤的时长")
    ap.add_argument("--output", default=None, help="输出 mp4 路径")
    ap.add_argument("--execute", action="store_true", help="真实提交（会产生费用）")
    ap.add_argument("--with-audio", dest="with_audio", action="store_true", default=None, help="强制生成原生音轨")
    ap.add_argument("--no-audio", dest="with_audio", action="store_false", help="强制静音输出")
    ap.add_argument("--dry-run", action="store_true", help="只打印请求体，不联网提交")
    args = ap.parse_args()

    settings = get_settings()
    price = float(os.environ.get("SAND_PRICE_CNY_PER_SECOND") or settings.SAND_PRICE_CNY_PER_SECOND)
    engine = create_engine(os.environ.get("DATABASE_URL") or settings.DATABASE_URL)
    with Session(engine) as db:
        step_id = args.step_id or _latest_step_id(db)
        step = db.get(TaskStep, step_id)
        if not step:
            raise SystemExit(f"找不到步骤 {step_id}")
        task = db.get(Task, step.task_id)
        prompt = _prompt_text(step)
        refs = _refs(db, step, task)
        cfg = (step.input_contract or {}).get("设置") or {}
        duration = int(args.duration or cfg.get("时长") or 5)
        ratio = str(cfg.get("画幅") or "9:16")

    images = [r for r in refs if r["kind"] == "image"]
    audios = [r for r in refs if r["kind"] == "audio"]
    print(f"步骤 {step.id} · 任务 {step.task_id} · 源模型 {step.actual_model or step.tool_code}")
    print(f"提示词 {len(prompt)} 字 · 图片 {len(images)} 张 · 音频 {len(audios)} 条 · {duration}s · {ratio}")
    for r in refs:
        print(f"  {r['tag']:>6} {r['kind']:<5} {r['path'].name} (tos={'y' if r['tos_key'] else 'n'})")

    tool = _tool(settings, price)
    if args.with_audio is not None:
        tool.capabilities = {**tool.capabilities, "generate_audio": bool(args.with_audio)}
    if not args.execute and not tool.api_key:
        tool.api_key = "dry-run"
    client = build_video_client(tool)
    est = tool.calc_cost(calls=1, seconds=float(duration))
    print(f"供应商 sand · 模型 magi-2 · 1080p · 预估 {est} 元（{price} 元/秒）")

    if not args.execute:
        body = client.build_request_body(
            model="magi-2",
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution="1080p",
            image_urls=[f"https://<tos>/{r['path'].name}" for r in images],
            audio_urls=[f"https://<tos>/{r['path'].name}" for r in audios],
            caps=tool.capabilities,
        )
        body["content"][0]["text"] = body["content"][0]["text"][:200] + " …(截断)"
        print("\n请求体预览:")
        print(json.dumps(body, ensure_ascii=False, indent=2))
        print("\n(dry-run，未提交；加 --execute 才会真实调用)")
        return

    if not settings.SAND_API_KEY:
        raise SystemExit("SAND_API_KEY 未配置，无法真实提交")

    out = Path(args.output) if args.output else settings.media_path / "videos" / f"sand_magi2_{step.id}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    with Session(engine) as db:
        result = client.generate_video(
            db=db,
            prompt=prompt,
            duration=duration,
            ratio=ratio,
            resolution="1080p",
            image_paths=[(r["path"], r["tos_key"]) for r in images],
            audio_paths=[(r["path"], r["tos_key"]) for r in audios],
            requested_model_id="magi-2",
            output_path=out,
            timeout_seconds=1800,
            poll_seconds=int(settings.SAND_POLL_SECONDS or 15),
            on_submitted=lambda tid, model: print(f"已提交 task_id={tid} model={model}"),
        )
    print("\n完成:")
    print(json.dumps({k: v for k, v in result.items() if k not in {"image_urls", "audio_urls"}}, ensure_ascii=False, indent=2, default=str))
    print(f"文件: {out}")


if __name__ == "__main__":
    main()
