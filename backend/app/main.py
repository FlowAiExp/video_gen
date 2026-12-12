"""FlowAI Enterprise Video Generation Platform FastAPI entry point."""
from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import re
import secrets

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.v1.auth import is_org_admin, is_platform_admin, resolve_page_session
from app.api.v1.router import api_router
from app.core import database as db_mod
from app.core.config import get_settings
from app.core.database import get_db
from app.core.seed import seed_all

logger = logging.getLogger("flowai.main")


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
is_prod = str(settings.APP_ENV or "production").lower() == "production"
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url=None if is_prod else "/docs",
    redoc_url=None if is_prod else "/redoc",
    openapi_url=None if is_prod else "/openapi.json",
)

origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
# Never combine wildcard '*' with allow_credentials=True (OWASP CSRF protection)
if not origins or "*" in origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("X-XSS-Protection", "1; mode=block")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "img-src 'self' data: blob: https:; "
        "media-src 'self' blob: https:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; "
        "font-src 'self' data:; "
        "frame-ancestors 'self'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "object-src 'none'",
    )
    return response


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, _exc: RequestValidationError):
    # Never expose internal Pydantic schema field paths on public validation errors
    return JSONResponse(
        status_code=422,
        content={"detail": "提交参数格式有误，请检查必填项与输入内容后重试"},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    trace_id = secrets.token_hex(4)
    logger.exception("Unhandled error [%s] on %s %s: %s", trace_id, request.method, request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": f"系统临时繁忙，请稍后重试（追踪号：{trace_id}）"},
    )


app.include_router(api_router)

NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


@app.get("/assets/{js_name}.js", include_in_schema=False)
def protected_studio_embed_js(js_name: str, request: Request, db: Session = Depends(get_db)):
    """Require authenticated session for ALL studio workbench JS bundles (anti-cloning)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", js_name or ""):
        raise HTTPException(status_code=404, detail="Not Found")
    if not resolve_page_session(request, db):
        raise HTTPException(status_code=404, detail="Not Found")
    assets_root = (settings.root_path / "assets").resolve()
    js_path = (assets_root / f"{js_name}.js").resolve()
    if assets_root not in js_path.parents or not js_path.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(js_path), media_type="application/javascript; charset=utf-8", headers=NO_CACHE_HEADERS)


assets_dir = settings.root_path / "assets"
if assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


@app.get("/health", include_in_schema=False)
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

    if not (db_ok and redis_ok):
        return JSONResponse({"ok": False}, status_code=503)
    return {"ok": True}


@app.get("/", include_in_schema=False)
@app.get("/home", include_in_schema=False)
@app.get("/landing.html", include_in_schema=False)
def landing_page():
    html = settings.root_path / "frontend" / "landing.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8", headers=NO_CACHE_HEADERS)


@app.get("/studio", include_in_schema=False)
@app.get("/workbench", include_in_schema=False)
@app.get("/enterprise-video-platform.html", include_in_schema=False)
def workbench_page(request: Request, db: Session = Depends(get_db)):
    if not resolve_page_session(request, db):
        return RedirectResponse(url="/?login=1&next=/studio", status_code=302, headers=NO_CACHE_HEADERS)
    html = settings.root_path / "frontend" / "enterprise-video-platform.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8", headers=NO_CACHE_HEADERS)


@app.get("/admin", include_in_schema=False)
@app.get("/enterprise-admin-console.html", include_in_schema=False)
def admin_console_page(request: Request, db: Session = Depends(get_db)):
    sess = resolve_page_session(request, db)
    if not sess:
        # Unauthenticated requests receive 404 so internal console HTML & route existence never leak
        raise HTTPException(status_code=404, detail="Not Found")
    user, role = sess
    if not is_platform_admin(user, role):
        if is_org_admin(user, role):
            return RedirectResponse(url="/enterprise", status_code=302, headers=NO_CACHE_HEADERS)
        raise HTTPException(status_code=404, detail="Not Found")
    html = settings.root_path / "frontend" / "enterprise-admin-console.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8", headers=NO_CACHE_HEADERS)


@app.get("/enterprise", include_in_schema=False)
@app.get("/org-admin", include_in_schema=False)
@app.get("/enterprise-portal.html", include_in_schema=False)
def enterprise_portal_page(request: Request, db: Session = Depends(get_db)):
    sess = resolve_page_session(request, db)
    if not sess:
        return RedirectResponse(url="/?login=1&next=/enterprise", status_code=302, headers=NO_CACHE_HEADERS)
    user, role = sess
    if not (is_platform_admin(user, role) or is_org_admin(user, role)):
        return RedirectResponse(url="/studio", status_code=302, headers=NO_CACHE_HEADERS)
    html = settings.root_path / "frontend" / "enterprise-portal.html"
    if not html.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(html), media_type="text/html; charset=utf-8", headers=NO_CACHE_HEADERS)


@app.get("/sofa-studio", include_in_schema=False)
@app.get("/sofa-studio.html", include_in_schema=False)
def sofa_studio_page():
    return RedirectResponse(url="/studio", status_code=302)
