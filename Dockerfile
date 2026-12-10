FROM docker.xuanyuan.run/library/python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    PROJECT_ROOT=/app \
    TZ=Asia/Shanghai

WORKDIR /app

# Use Aliyun Debian mirror for fast, reliable builds on Mainland China ECS
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources; \
    elif [ -f /etc/apt/sources.list ]; then \
        sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk curl ca-certificates tzdata; \
    ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com -r /app/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend
COPY config /app/config
COPY prompts /app/prompts
COPY .agents /app/.agents
COPY assets /app/assets

RUN mkdir -p /data/video_gen/media /data/video_gen/assets-cache

EXPOSE 8108

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8108", "--workers", "2"]
