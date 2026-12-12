"""API v1 Router aggregator."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import admin, auth, design, enterprise, sofa_studio, tasks, workspace

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(workspace.router)
api_router.include_router(tasks.router)
api_router.include_router(admin.router)
api_router.include_router(enterprise.router)
api_router.include_router(sofa_studio.router)
api_router.include_router(design.router)
