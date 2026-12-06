"""FlowAI Enterprise Video Generation Platform FastAPI entry point."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1.router import api_router
from app.core import database as db_mod
from app.core.config import get_settings
from app.core.seed import seed_all


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db_mod.init_db()
    db = db_mod.SessionLocal()
    try:
        seed_all(db)
    finally:
        db.close()
    yield


settings = get_settings()
app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan)

origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

assets_dir = settings.root_path / "assets"
if assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


@app.get("/health")
def health():
    db_ok = False
    try:
        with db_mod.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    redis_ok = False
    try:
        import redis

        r = redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
        redis_ok = bool(r.ping())
    except Exception:
        redis_ok = False

    return {
        "ok": db_ok,
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "postgres_ok": db_ok,
        "redis_ok": redis_ok,
        "queues": ["llm_queue", "image_queue", "video_queue", "render_queue"],
    }


@app.get("/", include_in_schema=False)
@app.get("/enterprise-video-platform.html", include_in_schema=False)
def workbench_page():
    html = settings.root_path / "frontend" / "enterprise-video-platform.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Workbench HTML not found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8")


@app.get("/admin", include_in_schema=False)
@app.get("/enterprise-admin-console.html", include_in_schema=False)
def admin_console_page():
    html = settings.root_path / "frontend" / "enterprise-admin-console.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Admin Console HTML not found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8")
