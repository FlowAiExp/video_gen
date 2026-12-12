#!/usr/bin/env bash
# 用当前容器内的代码跑一次影跃广场同步（一次性进程，不需要重启任何服务）。
# 修复后的同步会在广场校验通过时，把 API 已不再返回的型号标为 unavailable。
set -euo pipefail
cd /opt/video_gen
docker compose exec -T api python - <<'PY'
from app.core.database import SessionLocal
from app.providers.yy_client import sync_yy_plaza_to_db

db = SessionLocal()
r = sync_yy_plaza_to_db(db)
ch = r.get('changes') or {}
print('synced:', r.get('synced'), '| available:', r.get('available_count'), '| skipped_disable:', r.get('skipped_disable'))
print('disabled:', ch.get('disabled') or [])
print('enabled :', ch.get('enabled') or [])
PY
