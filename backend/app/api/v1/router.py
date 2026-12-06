"""API v1 Router aggregator."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import admin, auth, tasks, workspace

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(workspace.router)
api_router.include_router(tasks.router)
api_router.include_router(admin.router)
