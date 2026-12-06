FROM ai_export_ai_video-renderer:latest

# Install CJK fonts (Simplified/Traditional Chinese, Japanese, Korean) so Headless Chromium renders Chinese captions & cards cleanly (no □ tofu boxes)
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources; \
    elif [ -f /etc/apt/sources.list ]; then \
        sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends fonts-noto-cjk fontconfig; \
    fc-cache -fv; \
    rm -rf /var/lib/apt/lists/*

# Apply upgraded CJK-ready, high-legibility Remotion templates
COPY themes.ts /app/packages/video-templates/src/themes.ts
COPY MotionCardShot.tsx /app/packages/video-templates/src/components/MotionCardShot.tsx
COPY CtaEndCardShot.tsx /app/packages/video-templates/src/components/CtaEndCardShot.tsx
COPY CaptionBar.tsx /app/packages/video-templates/src/components/CaptionBar.tsx
