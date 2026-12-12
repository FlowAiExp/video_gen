"""Register (or refresh) the Sand AI MAGI-2 video tool row — opt-in, never a default.

    PYTHONPATH=. ../.venv/bin/python scripts/register_sand_tool.py
    PYTHONPATH=. ../.venv/bin/python scripts/register_sand_tool.py --force   # refresh fields

Creates one `model_tools` row with provider=sand so the workbench can list it. It does not
touch `pipeline_bindings` or `platform_configs["engines"]`, so every existing pipeline keeps
its current default (口播仍是 yy-v-z02g); Sand only runs when a task explicitly selects it.
"""
from __future__ import annotations

import argparse
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from app.models.entities import ModelTool  # noqa: E402
from app.providers.sand_client import sand_tool_capabilities  # noqa: E402

CODE = "sand-magi-2"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="覆盖已有行的地址/能力/价格")
    args = ap.parse_args()

    settings = get_settings()
    if not settings.SAND_API_KEY:
        print("提示：SAND_API_KEY 为空，工具行会登记但调用时会报未配置密钥")

    engine = create_engine(os.environ.get("DATABASE_URL") or settings.DATABASE_URL)
    Base.metadata.create_all(bind=engine)

    caps = sand_tool_capabilities()
    with Session(engine) as db:
        row = db.scalars(select(ModelTool).where(ModelTool.code == CODE)).first()
        if row is None:
            row = ModelTool(
                code=CODE,
                name="Sand AI · MAGI-2 1080p（方舟兼容）",
                category="video_gen",
                provider="sand",
                model_name="magi-2",
                is_local=False,
                base_url=settings.SAND_BASE_URL,
                api_key_encrypted=encrypt_secret(settings.SAND_API_KEY) if settings.SAND_API_KEY else None,
                billing_mode="per_second",
                unit_price_yuan=Decimal(str(settings.SAND_PRICE_CNY_PER_SECOND)),
                price_note="按秒计费（0.08 USD/s，批量 0.05 USD/s）；仅 1080p，无原生多镜",
                capabilities=caps,
                extra_config={
                    "tos_bucket": settings.TOS_BUCKET,
                    "tos_region": settings.TOS_REGION,
                    "tos_endpoint": settings.TOS_ENDPOINT,
                    "tos_public_read": settings.TOS_PUBLIC_READ,
                },
                enabled=True,
                is_default=False,
                sort_order=36,
            )
            db.add(row)
            db.commit()
            print(f"已新增工具行 {CODE}（id={row.id}），enabled=True，is_default=False")
        elif args.force:
            row.base_url = settings.SAND_BASE_URL
            row.capabilities = caps
            row.unit_price_yuan = Decimal(str(settings.SAND_PRICE_CNY_PER_SECOND))
            if settings.SAND_API_KEY:
                row.api_key_encrypted = encrypt_secret(settings.SAND_API_KEY)
            db.commit()
            print(f"已刷新工具行 {CODE}")
        else:
            print(f"工具行 {CODE} 已存在（enabled={row.enabled}），如需刷新字段加 --force")

        row = db.scalars(select(ModelTool).where(ModelTool.code == CODE)).first()
        print(f"code={row.code} provider={row.provider} model={row.model_name} enabled={row.enabled} "
              f"default={row.is_default} price={row.unit_price_yuan}/秒")


if __name__ == "__main__":
    main()
