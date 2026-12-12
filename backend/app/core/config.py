"""FlowAI Enterprise Video Generation Platform configuration."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "FlowAI Video Generation Platform"
    APP_VERSION: str = "2.0.0"
    APP_ENV: str = "production"
    APP_SECRET_KEY: str = "flowai-video-gen-change-me-in-production-32bytes"
    TZ: str = "Asia/Shanghai"

    BIND_HOST: str = "0.0.0.0"
    BIND_PORT: int = 8108
    PUBLIC_PORT: int = 3008
    CORS_ORIGINS: str = "*"

    # PostgreSQL 16 (native JSONB + GIN indexes)
    DATABASE_URL: str = "postgresql+psycopg://video_gen:video_gen_secret@postgres:5432/video_gen"

    # Redis & Celery (4 dedicated queues)
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_BROKER_URL: str = "redis://redis:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/2"
    CELERY_ALWAYS_EAGER: bool = False

    # Media & Roots
    PROJECT_ROOT: str = str(Path(__file__).resolve().parents[3])
    DATA_DIR: str = "/data/video_gen"
    MEDIA_DIR: str = "/data/video_gen/media"
    ASSETS_CACHE_DIR: str = "/data/video_gen/assets-cache"
    REMOTION_RENDERER_URL: str = ""
    INTERNAL_API_BASE_URL: str = "http://api:8108"

    # Default initial model credentials (seeded into Admin DB on first boot; editable live in Admin Console)
    GEMINI_API_KEY: str = ""
    GEMINI_BASE_URL: str = "https://sapi.zly168.cn/v1beta"
    GEMINI_PROXY_URL: str = ""

    YINGYUE_API_KEY: str = ""
    YINGYUE_BASE_URL: str = "https://yingyue.video"

    # Haomao (好猫) relay: Volc-compatible /api/v3/contents/generations/tasks video route
    HAOMAO_API_KEY: str = ""
    HAOMAO_BASE_URL: str = "https://haomao.pro"

    # Sand AI (sand.ai): Ark-compatible video route, currently MAGI-2 @1080p.
    # Opt-in only — nothing binds to it until a tool row is selected explicitly.
    SAND_API_KEY: str = ""
    SAND_BASE_URL: str = "https://api.sand.ai/compatible/ark"
    SAND_PRICE_CNY_PER_SECOND: float = 0.57
    # 实时任务：worker 内短请求轮询的间隔（秒），与方舟/影跃共用同一节奏。
    SAND_POLL_SECONDS: int = 15
    # 离线批次：不占 worker，由 Celery beat 定时同步；<=0 表示关闭自动同步。
    SAND_BATCH_POLL_SECONDS: int = 1800

    DASHSCOPE_API_KEY: str = ""
    DASHSCOPE_API_BASE_URL: str = "https://ws-n4t6m8fpabxep4qm.cn-beijing.maas.aliyuncs.com/api/v1"

    # Volcengine TOS for YY reference uploads
    TOS_ACCESS_KEY_ID: str = ""
    TOS_SECRET_ACCESS_KEY: str = ""
    TOS_BUCKET: str = "ark-auto-montxiao-1126-cn-beijing-default"
    TOS_REGION: str = "cn-beijing"
    TOS_ENDPOINT: str = "https://tos-cn-beijing.volces.com"
    TOS_PUBLIC_READ: bool = True

    # Auth / Admin defaults
    ADMIN_EMAIL: str = "admin@flowai.com"
    ADMIN_PASSWORD: str = "FlowAI@2026"
    AUTH_REQUIRED: bool = False  # Optional login toggle; RBAC role switching & real login supported

    # Execution guardrails
    VIDEO_TIMEOUT_SECONDS: int = 900
    VIDEO_POLL_SECONDS: int = 12
    LLM_TIMEOUT_SECONDS: int = 240  # per-candidate HTTP timeout
    LLM_STEP_BUDGET_SECONDS: int = 540  # total wall time for one LLM step across all candidates
    LLM_MAX_OUTPUT_TOKENS: int = 131072  # requested output ceiling; per-model override via model_tools.extra_config.max_output_tokens
    MAX_UPLOAD_MB: int = 100
    MAX_IMAGE_UPLOAD_MB: int = 19  # reference images handed to the video model must stay under this
    YINGYUE_CLEAN_IMAGES: bool = True  # strip EXIF/ICC/trailing junk before TOS upload; off = upload stored bytes as-is
    YINGYUE_REFERENCE_MAX_EDGE: int = 0
    YY_MODEL_SYNC_SECONDS: int = 1200
    # 火山方舟：与 ai_for_ads 复用同一套凭证，用作可切换的文本模型通道
    ARK_API_KEY: str = ""
    ARK_BASE_URL: str = "https://ark.cn-beijing.volces.com/api/v3"  # refresh the model catalog from /v1/models; 0 disables  # 0 keeps the original resolution; set e.g. 4096 only if the provider rejects large files

    @property
    def root_path(self) -> Path:
        return Path(self.PROJECT_ROOT).resolve()

    @property
    def data_path(self) -> Path:
        p = Path(self.DATA_DIR)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def media_path(self) -> Path:
        p = Path(self.MEDIA_DIR)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def cache_path(self) -> Path:
        p = Path(self.ASSETS_CACHE_DIR)
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
