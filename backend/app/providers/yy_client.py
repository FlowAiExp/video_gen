"""Yingyue (影跃 AI) Direct HTTPS Video Client + No-Login Model Plaza RSC Sync + Commercial Router."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import VolcTosClient
from app.models.entities import PlatformConfig, YYModelCatalog, utc_now
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)

PLAZA_URL = "https://yingyue.video/models"
FAMILIES = {"Seedance 2.0": "seedance-2.0", "Seedance 2.5": "seedance-2.5", "MAGI 2": "magi-2"}
RSC_PUSH = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
MODEL_START = re.compile(r'\{\s*"id"\s*:\s*"yy-[vi]-[a-z0-9]+"')
TERMINAL_FAIL = {"failed", "cancelled", "expired"}


# ==============================================================================
# 1. No-Login Yingyue Model Plaza Crawler (sync_yy_models.py integrated into DB)
# ==============================================================================
def sync_yy_plaza_to_db(db: Session, url: str = PLAZA_URL, timeout: float = 25.0) -> dict[str, Any]:
    """Fetch public Next.js RSC model plaza WITHOUT login and refresh yy_model_catalog."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        html = resp.read().decode(charset, "replace")

    chunks = RSC_PUSH.findall(html)
    if not chunks:
        raise RuntimeError("No Next.js RSC payload found on Yingyue model plaza (may require login or format changed)")
    text = "".join(json.loads(c) for c in chunks)
    if "yy-v-" not in text:
        raise RuntimeError("RSC payload contains no yy-v- video models (plaza may now require login; falling back to default)")

    decoder = json.JSONDecoder()
    parsed: dict[str, dict[str, Any]] = {}
    for m in MODEL_START.finditer(text):
        try:
            row, _ = decoder.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].startswith("yy-v-"):
            parsed.setdefault(row["id"], row)

    seen_ids: set[str] = set()
    updated = 0
    for mid, row in parsed.items():
        fam = FAMILIES.get(str(row.get("series") or ""))
        if not fam or row.get("mediaType") != "VIDEO":
            continue
        resolutions = [str(x).lower() for x in row.get("resolutions") or []]
        res = "720p" if "720p" in resolutions else ("1080p" if "1080p" in resolutions else (resolutions[0] if resolutions else "720p"))
        tiers = [t for t in row.get("tiers") or [] if isinstance(t, dict) and str(t.get("resolution", "")).lower() == res]
        price = None
        for t in tiers:
            if t.get("durationSec") == 15 and isinstance(t.get("yuan"), (int, float)):
                price = float(t["yuan"])
                break
        if price is None:
            price = float(row.get("minYuan") or 3.5)
        if price <= 0:
            continue

        disabled = row.get("disabled") is True or (isinstance(row.get("disabledReason"), str) and row.get("disabledReason") not in {"", "$undefined"})
        status = "unavailable" if disabled else "available"
        by_res = row.get("durationByResolution") or {}
        win = by_res.get(res) if isinstance(by_res, dict) else None
        if isinstance(win, dict) and isinstance(win.get("min"), int) and isinstance(win.get("max"), int):
            durations = list(range(win["min"], win["max"] + 1))
        else:
            durations = sorted({int(x) for x in row.get("durations") or [5, 10, 15] if isinstance(x, int)})

        existing = db.get(YYModelCatalog, mid)
        if existing:
            existing.family = fam
            existing.label = str(row.get("label") or mid)
            existing.status = status
            existing.resolution = res
            existing.max_prompt_chars = int(row.get("maxPromptCodePoints") or existing.max_prompt_chars or 10000)
            existing.price_yuan = Decimal(f"{price:.2f}")
            existing.durations = durations
            existing.ratios = list(row.get("aspectRatios") or existing.ratios or ["9:16", "16:9", "1:1"])
            existing.max_images = int(row.get("maxImages") or 9)
            existing.max_videos = int(row.get("maxVideos") or 3)
            existing.max_audios = int(row.get("maxAudios") or 3)
            existing.synced_at = utc_now()
        else:
            db.add(
                YYModelCatalog(
                    variant_id=mid,
                    family=fam,
                    label=str(row.get("label") or mid),
                    status=status,
                    resolution=res,
                    max_prompt_chars=int(row.get("maxPromptCodePoints") or 10000),
                    price_yuan=Decimal(f"{price:.2f}"),
                    durations=durations,
                    ratios=list(row.get("aspectRatios") or ["9:16", "16:9", "1:1"]),
                    max_images=int(row.get("maxImages") or 9),
                    max_videos=int(row.get("maxVideos") or 3),
                    max_audios=int(row.get("maxAudios") or 3),
                    aliases=[mid],
                    synced_at=utc_now(),
                )
            )
        seen_ids.add(mid)
        updated += 1

    # Keep historical variants marked unavailable instead of deleting
    for row in db.scalars(select(YYModelCatalog)).all():
        if row.variant_id not in seen_ids and seen_ids:
            row.status = "unavailable"
    db.commit()
    avail = db.scalars(select(YYModelCatalog).where(YYModelCatalog.status == "available")).all()
    return {"synced": updated, "available_count": len(avail), "source": url}


# ==============================================================================
# 2. Commercial Model Router (policy-based selection with prompt-len safety)
# ==============================================================================
def select_yy_candidates(
    db: Session,
    *,
    requested_model_id: str | None,
    prompt_len: int,
    image_count: int,
    audio_count: int,
    ratio: str,
    duration: int,
    use_plaza_router: bool = True,
) -> list[YYModelCatalog]:
    policy_row = db.get(PlatformConfig, "yy_routing_policy")
    policy = (policy_row.value if policy_row and isinstance(policy_row.value, dict) else {}) or {
        "primary_family": "seedance-2.5",
        "fallback_families": ["magi-2", "seedance-2.0"],
        "price_min": 1.0,
        "price_max": 5.0,
        "primary_min_prompt_chars": 10000,
        "fallback_min_prompt_chars": 10000,
    }
    all_rows = db.scalars(select(YYModelCatalog)).all()

    def _fits(c: YYModelCatalog, check_price: bool = True) -> bool:
        if c.status != "available":
            return False
        if c.max_prompt_chars < prompt_len:
            return False
        if c.max_images < image_count or c.max_audios < audio_count:
            return False
        if ratio and c.ratios and ratio not in c.ratios:
            return False
        if duration and c.durations and duration not in c.durations:
            return False
        if check_price:
            p = float(c.price_yuan or 0)
            if not (float(policy.get("price_min", 1.0)) <= p <= float(policy.get("price_max", 5.0))):
                return False
        return True

    ordered: list[YYModelCatalog] = []
    # Explicit model preference first if it satisfies hard technical limits
    if requested_model_id:
        exact = db.get(YYModelCatalog, requested_model_id)
        if exact and _fits(exact, check_price=False):
            ordered.append(exact)
            if not use_plaza_router:
                return ordered

    if use_plaza_router or not ordered:
        primary_fam = str(policy.get("primary_family") or "seedance-2.5")
        prim = [c for c in all_rows if c.family == primary_fam and _fits(c, check_price=True)]
        prim.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
        ordered.extend(prim)

        for fam in policy.get("fallback_families") or ["magi-2", "seedance-2.0"]:
            frows = [c for c in all_rows if c.family == fam and _fits(c, check_price=True)]
            frows.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
            if frows:
                ordered.append(frows[0])

    # Deduplicate preserving order
    unique: list[YYModelCatalog] = []
    seen: set[str] = set()
    for c in ordered:
        if c.variant_id not in seen:
            unique.append(c)
            seen.add(c.variant_id)

    # Final fallback: any available variant fitting hard constraints
    if not unique:
        any_fit = [c for c in all_rows if _fits(c, check_price=False)]
        any_fit.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
        unique = any_fit[:3]
    return unique


# ==============================================================================
# 3. Yingyue Direct HTTPS Submission + Poll + Download
# ==============================================================================
class YingyueVideoClient:
    def __init__(self, tool: ResolvedTool):
        self.tool = tool
        if not tool.api_key:
            raise RuntimeError("影跃 AI 未配置 API Key，请在管理后台 → 基础模型工具配置中填写 YINGYUE_API_KEY")
        self.base_url = (tool.base_url or "https://yingyue.video").rstrip("/")
        self.api_key = tool.api_key

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json", "Content-Type": "application/json"}
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        return h

    def health(self) -> dict[str, Any]:
        with httpx.Client(timeout=30.0) as client:
            r = client.get(f"{self.base_url}/v1/models", headers={"Authorization": f"Bearer {self.api_key}"})
            if r.status_code >= 400:
                raise RuntimeError(f"YY health HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            models = data.get("data", data) if isinstance(data, dict) else data
            return {"ok": True, "base_url": self.base_url, "models_count": len(models) if isinstance(models, list) else 0}

    def generate_video(
        self,
        db: Session,
        *,
        prompt: str,
        duration: int,
        ratio: str,
        resolution: str,
        image_paths: list[tuple[Path, str | None]],  # (local_path, optional existing_tos_key)
        audio_paths: list[tuple[Path, str | None]] = (),
        requested_model_id: str | None = None,
        use_plaza_router: bool = True,
        timeout_seconds: int = 900,
        poll_seconds: int = 12,
        output_path: Path,
        on_submitted: Any = None,
    ) -> dict[str, Any]:
        tos_cfg = self.tool.extra_config or {}
        tos = VolcTosClient(
            bucket=tos_cfg.get("tos_bucket") or None,
            region=tos_cfg.get("tos_region") or None,
            endpoint=tos_cfg.get("tos_endpoint") or None,
            public_read=tos_cfg.get("tos_public_read"),
        )
        if not tos.configured:
            raise RuntimeError("火山引擎 TOS 凭证未配置，无法上传影跃 AI 参考素材链接")

        image_urls: list[str] = []
        for p, tkey in image_paths:
            u, _ = tos.ensure_uploaded_url(p, kind="image", existing_tos_key=tkey, clean_metadata=True)
            image_urls.append(u)
        audio_urls: list[str] = []
        for p, tkey in audio_paths:
            u, _ = tos.ensure_uploaded_url(p, kind="audio", existing_tos_key=tkey, clean_metadata=False)
            audio_urls.append(u)

        candidates = select_yy_candidates(
            db,
            requested_model_id=requested_model_id or self.tool.model_name,
            prompt_len=len(prompt),
            image_count=len(image_urls),
            audio_count=len(audio_urls),
            ratio=ratio,
            duration=duration,
            use_plaza_router=use_plaza_router,
        )
        if not candidates:
            raise RuntimeError(
                f"没有符合条件的影跃可用模型（prompt={len(prompt)}字, images={len(image_urls)}, audios={len(audio_urls)}, ratio={ratio}, duration={duration}s）"
            )

        errors: list[dict[str, str]] = []
        max_errors = 3
        with httpx.Client(timeout=180.0, follow_redirects=True) as client:
            for cand in candidates:
                if len(errors) >= max_errors:
                    break
                # Match candidate's native resolution (Seedance=720p, MAGI=1080p)
                actual_res = cand.resolution or resolution or "720p"
                body: dict[str, Any] = {
                    "model": cand.variant_id,
                    "prompt": prompt,
                    "duration": int(duration),
                    "ratio": ratio,
                    "resolution": actual_res,
                }
                if image_urls:
                    body["images"] = image_urls
                if audio_urls:
                    body["audios"] = audio_urls

                idem_key = str(uuid.uuid4())
                started = time.monotonic()
                try:
                    resp = client.post(f"{self.base_url}/v1/videos", headers=self._headers(idem_key), json=body)
                except httpx.HTTPError as exc:
                    # Network ambiguity: never blindly re-submit a second paid task!
                    raise RuntimeError(f"影跃提交网络异常（为防重复扣费已中止自动重发）：{exc}") from exc

                if resp.status_code >= 400:
                    err_txt = f"HTTP {resp.status_code}: {resp.text[:350]}"
                    if 400 <= resp.status_code < 500 and resp.status_code not in {408, 409}:
                        errors.append({"model": cand.variant_id, "error": err_txt})
                        logger.warning("YY model %s rejected: %s", cand.variant_id, err_txt)
                        continue
                    raise RuntimeError(f"影跃提交返回不确定错误 ({cand.variant_id}): {err_txt}")

                task_data = resp.json()
                yy_task_id = task_data.get("id")
                if not yy_task_id:
                    raise RuntimeError(f"影跃返回缺少 task_id: {task_data}")
                if on_submitted:
                    on_submitted(yy_task_id, cand.variant_id)

                # Poll task until completion or definite failure
                deadline = time.monotonic() + timeout_seconds
                while True:
                    time.sleep(max(3, poll_seconds))
                    st_resp = client.get(f"{self.base_url}/v1/videos/{yy_task_id}", headers={"Authorization": f"Bearer {self.api_key}"})
                    if st_resp.status_code >= 500:
                        if time.monotonic() >= deadline:
                            raise RuntimeError(f"影跃轮询超时，保留原任务 task_id={yy_task_id}")
                        continue
                    st_resp.raise_for_status()
                    st_json = st_resp.json()
                    status = str(st_json.get("status") or "").lower()
                    if status in {"completed", "succeeded"}:
                        output_path.parent.mkdir(parents=True, exist_ok=True)
                        dl_resp = client.get(
                            f"{self.base_url}/v1/videos/{yy_task_id}/content",
                            headers={"Authorization": f"Bearer {self.api_key}"},
                            timeout=300.0,
                        )
                        dl_resp.raise_for_status()
                        video_bytes = dl_resp.content
                        if not video_bytes or b"ftyp" not in video_bytes[:64]:
                            raise RuntimeError("影跃下载的内容不是合法 MP4 文件")
                        output_path.write_bytes(video_bytes)
                        latency_ms = int((time.monotonic() - started) * 1000)
                        cost = self.tool.unit_price_yuan if self.tool.unit_price_yuan > 0 else Decimal(str(cand.price_yuan or 3.5))
                        return {
                            "model": cand.variant_id,
                            "family": cand.family,
                            "resolution": actual_res,
                            "yy_task_id": yy_task_id,
                            "output_path": str(output_path),
                            "size_bytes": len(video_bytes),
                            "cost_yuan": cost,
                            "latency_ms": latency_ms,
                            "image_urls": image_urls,
                            "audio_urls": audio_urls,
                            "fallback_errors": errors,
                        }
                    if status in TERMINAL_FAIL:
                        errors.append({"model": cand.variant_id, "error": f"task {status}: {st_json.get('error')}"})
                        logger.warning("YY task %s (%s) terminal failure: %s", yy_task_id, cand.variant_id, status)
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"影跃视频生成超时，任务仍在运行中 (task_id={yy_task_id})")

        raise RuntimeError(f"影跃所有候选模型均失败：{json.dumps(errors, ensure_ascii=False)}")
