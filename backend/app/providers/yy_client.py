"""Yingyue (影跃 AI) Direct HTTPS Video Client + No-Login Model Plaza RSC Sync + Commercial Router."""
from __future__ import annotations

import base64
import http.client
import json
import logging
import re
import time
import urllib.request
import urllib.error
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.storage import VolcTosClient, sniff_mime
from app.models.entities import PlatformConfig, YYModelCatalog, utc_now
from app.pipelines.contracts import TaskCancelledError
from app.providers.registry import ResolvedTool

logger = logging.getLogger(__name__)

PLAZA_URL = "https://yingyue.video/models"
FAMILIES = {"Seedance 2.0": "seedance-2.0", "Seedance 2.5": "seedance-2.5", "MAGI 2": "magi-2", "WAN 3.0": "wan-3.0"}
RSC_PUSH = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
MODEL_START = re.compile(r'\{\s*"id"\s*:\s*"yy-[vi]-[a-z0-9]+"')
TERMINAL_FAIL = {"failed", "cancelled", "expired"}
TRANSIENT_SUBMIT_STATUSES = {408, 502, 503, 504, 520, 522, 524}
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _urllib_request(
    method: str, url: str, *, headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None, timeout: float = 180.0,
) -> httpx.Response:
    """All YY network I/O uses urllib; httpx only adapts responses and exceptions."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None,
        headers={"User-Agent": "Python-urllib/3.9", **(headers or {})},
        method=method,
    )
    try:
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return httpx.Response(
                response.code, content=response.read(), headers=dict(response.headers),
                request=httpx.Request(method, url),
            )
    except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise httpx.ConnectError(f"{type(exc).__name__}: {exc}") from exc


def _post_video(url: str, *, headers: dict[str, str], body: dict[str, Any]) -> httpx.Response:
    return _urllib_request("POST", url, headers=headers, body=body)


def _get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 180.0) -> httpx.Response:
    return _urllib_request("GET", url, headers=headers, timeout=timeout)


def _reference_dns_rejected(response: httpx.Response) -> bool:
    """Only a definite reference-DNS rejection permits changing the request body."""
    if response.status_code != 400:
        return False
    try:
        data = response.json()
    except (ValueError, TypeError):
        return False
    if not isinstance(data, dict) or data.get("id") or data.get("task_id"):
        return False
    # JSON gateways may escape Chinese diagnostics as \uXXXX on the wire.
    message = json.dumps(data, ensure_ascii=False).lower()
    return "invalid_reference" in message and any(
        marker in message for marker in ("域名无法解析", "域名解析失败", "could not resolve", "cannot resolve", "dns")
    )


def _inline_reference(url: str, kind: str) -> str:
    """Read the exact uploaded object; do not re-encode the local source image."""
    response = _get(url, timeout=60.0)
    response.raise_for_status()
    raw = response.content
    mime = sniff_mime(raw, Path(urlsplit(url).path).name)
    if mime == "audio/x-wav":
        mime = "audio/wav"
    if not raw or not mime.startswith(kind + "/"):
        raise RuntimeError(f"影跃内联参考不是有效的 {kind} 素材")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _sleep_with_cancel(seconds: float, should_cancel: Callable[[], bool] | None) -> None:
    """Sleep up to `seconds`, aborting within <=1s if `should_cancel()` becomes True."""
    if not should_cancel:
        time.sleep(seconds)
        return
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        if should_cancel():
            raise TaskCancelledError("任务已被用户取消，已停止影跃等待/轮询")
        step = min(1.0, remaining)
        time.sleep(step)
        remaining -= step
    if should_cancel():
        raise TaskCancelledError("任务已被用户取消，已停止影跃等待/轮询")


def format_yy_error(status_code: int, text: str) -> str:
    """Format Yingyue API error concisely as plain text (parses JSON error or strips nginx HTML error pages)."""
    raw = (text or "").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or "").strip()
                msg = str(err.get("message") or "").strip()
                detail = " ".join(p for p in (code, msg) if p)
                if detail:
                    return f"HTTP {status_code}: {detail}"
            elif err:
                return f"HTTP {status_code}: {str(err)[:300]}"
    except Exception:
        pass
    if "<html" in raw.lower() or "<body" in raw.lower() or "<h1" in raw.lower():
        plain = re.sub(r"\s+", " ", _HTML_TAG_RE.sub(" ", raw)).strip()
        # Deduplicate repeated nginx title + heading like "504 Gateway Time-out 504 Gateway Time-out nginx"
        parts = []
        for token in plain.split(" "):
            parts.append(token)
        plain = " ".join(parts)[:180]
        hint = "（影跃网关响应超时，请稍后重试）" if status_code in {504, 524, 408} else "（影跃网关暂时不可用）"
        return f"HTTP {status_code}: {plain or 'Gateway Error'}{hint}"
    return f"HTTP {status_code}: {raw[:350] or 'request failed'}"


# ==============================================================================
# 1. Authoritative Yingyue /v1/models Sync + No-Login Model Plaza Fallback
# ==============================================================================
# 广场返回的条目少于已知型号的这个比例时，视为残缺响应，不做批量下线
MIN_SYNC_COVERAGE = 0.5


def _plaza_models(url: str = PLAZA_URL, timeout: float = 25.0) -> dict[str, dict[str, Any]]:
    """The API omits pause flags; the public plaza supplies them."""
    response = _get(url, headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0"}, timeout=timeout)
    response.raise_for_status()
    chunks = RSC_PUSH.findall(response.text)
    text = "".join(json.loads(c) for c in chunks)
    decoder = json.JSONDecoder()
    parsed: dict[str, dict[str, Any]] = {}
    for match in MODEL_START.finditer(text):
        try:
            row, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("id", "").startswith("yy-v-"):
            parsed[row["id"]] = row
    if not parsed:
        raise RuntimeError("YY 广场未返回可识别的视频型号，保留已有可用状态")
    return parsed


def _plaza_disabled(row: dict[str, Any]) -> bool:
    reason = row.get("disabledReason")
    return row.get("disabled") is True or (isinstance(reason, str) and reason not in {"", "$undefined"})


def _catalog_status(family: str, resolution: str, page: dict[str, Any] | None) -> str:
    """Availability = plaza not paused AND resolution at least 720p.

    The workbench only offers 720p / 1080p Seedance models, so any 480p/540p catalog
    row stays unavailable even if the API still lists it.
    """
    if _resolution_rank(resolution) < 720:
        return "unavailable"
    return "available" if page is not None and not _plaza_disabled(page) else "unavailable"


def _sync_from_v1_models_api(db: Session, timeout: float = 25.0) -> dict[str, Any] | None:
    """Query live GET /v1/models using configured Yingyue API key so catalog matches real online variants."""
    from app.providers.registry import get_default_tool_by_category

    yy_tool = get_default_tool_by_category(db, "video_gen")
    if not yy_tool or yy_tool.provider != "yingyue" or not yy_tool.api_key:
        return None
    base = (yy_tool.base_url or "https://yingyue.video").rstrip("/")
    resp = _get(
        f"{base}/v1/models",
        headers={"Authorization": f"Bearer {yy_tool.api_key}", "Accept": "application/json"},
        timeout=timeout,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"YY /v1/models HTTP {resp.status_code}: {resp.text[:200]}")
    payload = resp.json()
    items = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        return None

    # The API lists paused models without a status field. Never revive one solely
    # because it reappeared there; verify availability against the public plaza.
    try:
        plaza = _plaza_models(timeout=timeout)
        api_video_count = sum(isinstance(r, dict) and str(r.get("id", "")).startswith("yy-v-") for r in items)
        if len(plaza) < max(1, int(api_video_count * MIN_SYNC_COVERAGE)):
            raise RuntimeError("YY 广场状态列表疑似残缺")
    except Exception as exc:
        logger.warning("YY availability verification failed; preserving known states: %s", exc)
        plaza = {}

    known_rows = db.scalars(select(YYModelCatalog)).all()
    before = {
        r.variant_id: (r.status, float(r.price_yuan or 0)) for r in known_rows
    }
    changes: dict[str, list[str]] = {"added": [], "enabled": [], "disabled": [], "repriced": []}

    seen_ids: set[str] = set()
    updated = 0
    for row in items:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("id") or "").strip()
        if not mid.startswith("yy-v-") or str(row.get("media_type") or "").lower() != "video":
            continue
        fam = FAMILIES.get(str(row.get("series") or "").strip())
        if not fam:
            continue

        resolutions = [str(x).lower() for x in (row.get("resolutions") or []) if x]
        res = "720p" if "720p" in resolutions else ("1080p" if "1080p" in resolutions else (resolutions[0] if resolutions else "720p"))

        price = None
        for tier in row.get("pricing") or []:
            if isinstance(tier, dict) and str(tier.get("resolution") or "").lower() == res and tier.get("duration") == 15:
                if isinstance(tier.get("yuan"), (int, float)):
                    price = float(tier["yuan"])
                    break
        if price is None:
            pf = row.get("price_from") or {}
            if isinstance(pf, dict) and isinstance(pf.get("yuan"), (int, float)):
                price = float(pf["yuan"])
        if price is None or price <= 0:
            price = 3.5

        durations = sorted({int(x) for x in (row.get("durations") or [5, 10, 15]) if isinstance(x, int)})
        ratios = [str(x) for x in (row.get("ratios") or ["9:16", "16:9", "1:1"]) if x]
        max_images = int(row.get("max_images") or 9)
        max_videos = int(row.get("max_videos") or 3)
        max_audios = int(row.get("max_audios") or 3)

        existing = db.get(YYModelCatalog, mid)
        if plaza:
            status = _catalog_status(fam, res, plaza.get(mid))
        else:
            status = existing.status if existing else "unavailable"
            if _resolution_rank(res) < 720:
                status = "unavailable"
        if existing:
            prev_status, prev_price = before.get(mid, (existing.status, float(existing.price_yuan or 0)))
            existing.family = fam
            existing.label = str(row.get("label") or row.get("display_name") or mid)
            existing.status = status
            existing.resolution = res
            existing.max_prompt_chars = int(row.get("max_prompt_chars") or existing.max_prompt_chars or 10000)
            existing.price_yuan = Decimal(f"{price:.2f}")
            existing.durations = durations
            existing.ratios = ratios
            existing.max_images = max_images
            existing.max_videos = max_videos
            existing.max_audios = max_audios
            existing.synced_at = utc_now()
            if prev_status != status:
                changes["enabled" if status == "available" else "disabled"].append(mid)
            if abs(prev_price - price) > 0.001:
                changes["repriced"].append(f"{mid} {prev_price:g}->{price:g}")
        else:
            changes["added"].append(mid)
            db.add(
                YYModelCatalog(
                    variant_id=mid,
                    family=fam,
                    label=str(row.get("label") or row.get("display_name") or mid),
                    status=status,
                    resolution=res,
                    max_prompt_chars=int(row.get("max_prompt_chars") or 10000),
                    price_yuan=Decimal(f"{price:.2f}"),
                    durations=durations,
                    ratios=ratios,
                    max_images=max_images,
                    max_videos=max_videos,
                    max_audios=max_audios,
                    aliases=[mid],
                    synced_at=utc_now(),
                )
            )
        seen_ids.add(mid)
        updated += 1

    # A partial or truncated payload must never disable the catalog. Trust "the rest is
    # gone" whenever the plaza cross-check succeeded (`plaza` 非空说明广场状态页可读，
    # 本次在线集可信）；否则退回历史覆盖率保护。注意：历史库会累积早已下架的型号，
    # 只按"覆盖历史库 50%"判定会让下架结论永久卡住，旧型号一直以 available 发给上游。
    skipped_disable = False
    if seen_ids:
        covered = len(seen_ids)
        coverage_floor = max(3, int(len(known_rows) * MIN_SYNC_COVERAGE))
        trusted = bool(plaza) or covered >= coverage_floor
        if trusted:
            for row in known_rows:
                if row.variant_id not in seen_ids and row.status != "unavailable":
                    row.status = "unavailable"
                    changes["disabled"].append(row.variant_id)
        else:
            skipped_disable = True
            logger.warning(
                "YY catalog sync returned %d variants but %d are known and the plaza check "
                "did not confirm them; skipping mass-disable",
                covered, len(known_rows),
            )
    db.commit()
    avail = db.scalars(select(YYModelCatalog).where(YYModelCatalog.status == "available")).all()
    return {
        "synced": updated,
        "available_count": len(avail),
        "source": f"{base}/v1/models",
        "changes": changes,
        "skipped_disable": skipped_disable,
        "availability_verified": bool(plaza),
        "availability_source": PLAZA_URL if plaza else "preserved",
    }


def sync_yy_plaza_to_db(
    db: Session,
    url: str = PLAZA_URL,
    timeout: float = 25.0,
    allow_scrape: bool = True,
) -> dict[str, Any]:
    """Refresh yy_model_catalog from live /v1/models API first, falling back to public plaza RSC.

    API supplies capabilities and pricing; the public plaza supplies pause flags.
    `allow_scrape` controls full-catalog HTML fallback if the API fails.
    """
    try:
        api_res = _sync_from_v1_models_api(db, timeout=timeout)
        if api_res and api_res.get("synced", 0) > 0:
            return api_res
    except Exception as exc:
        logger.warning("YY /v1/models sync failed: %s", exc)
        if not allow_scrape:
            return {"ok": False, "synced": 0, "error": str(exc), "source": "api"}
    if not allow_scrape:
        return {"ok": False, "synced": 0, "error": "/v1/models returned no usable variants", "source": "api"}

    parsed = _plaza_models(url, timeout)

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

        status = _catalog_status(fam, res, row)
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
RESOLUTION_RANK = {"480p": 480, "540p": 540, "720p": 720, "1080p": 1080, "1440p": 1440, "2160p": 2160}


def _resolution_rank(value: str | None) -> int:
    return RESOLUTION_RANK.get(str(value or "").strip().lower(), 0)


def select_yy_candidates(
    db: Session,
    *,
    requested_model_id: str | None,
    preferred_models: list[str] | None = None,
    prompt_len: int,
    image_count: int,
    audio_count: int,
    ratio: str,
    duration: int,
    use_plaza_router: bool = True,
    allowed_families: list[str] | None = None,
    resolution: str | None = None,
    tier_scoped: bool = False,
) -> list[YYModelCatalog]:
    """Order the models that can serve this request.

    `allowed_families` restricts the pool to the model families a workbench engine is
    allowed to use (e.g. fast = Seedance 2.0 only). `resolution` must match exactly:
    asking for 720p never silently buys a 1080p model, and 1080p only matches 1080p.
    """
    policy_row = db.get(PlatformConfig, "yy_routing_policy")
    policy = (policy_row.value if policy_row and isinstance(policy_row.value, dict) else {}) or {
        "primary_family": "seedance-2.5",
        "fallback_families": ["magi-2", "seedance-2.0"],
        "price_min": 1.0,
        "price_max": 7.0,
        "primary_min_prompt_chars": 10000,
        "fallback_min_prompt_chars": 10000,
    }
    all_rows = db.scalars(select(YYModelCatalog)).all()
    family_allow = {str(f).strip() for f in (allowed_families or []) if str(f).strip()}
    wanted_rank = _resolution_rank(resolution)

    def _fits(c: YYModelCatalog, check_price: bool = True, ignore_family: bool = False) -> bool:
        if c.status != "available":
            return False
        # Seedance 2.5's 480p line is not offered by the workbench; only 720p/1080p.
        if _resolution_rank(c.resolution) < 720:
            return False
        if not ignore_family and family_allow and str(c.family or "").strip() not in family_allow:
            return False
        if tier_scoped and wanted_rank and _resolution_rank(c.resolution) != wanted_rank:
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
            if not (float(policy.get("price_min", 1.0)) <= p <= float(policy.get("price_max", 7.0))):
                return False
        return True

    # Family order comes from the policy but is filtered by the engine's allowlist, so a
    # restricted tier can never leak into another family through the fallback chain.
    family_order: list[str] = []
    for fam in [str(policy.get("primary_family") or "seedance-2.5"),
                *(policy.get("fallback_families") or ["magi-2", "seedance-2.0"])]:
        fam = fam.strip()
        if not fam or fam in family_order:
            continue
        if family_allow and fam not in family_allow:
            continue
        family_order.append(fam)

    ordered: list[YYModelCatalog] = []
    # 按档位配置的优先级逐个试：能承载当前提示词就用，超长或不可用就换下一个。
    # 这些型号可以不属于档位家族（例如标准档临时用 2.0 的 n93c），
    # 家族白名单只约束后面的回落池，不拦显式指定的型号。
    priority = [m for m in [requested_model_id, *(preferred_models or [])] if m]
    seen_priority: set[str] = set()
    for variant in priority:
        if variant in seen_priority:
            continue
        seen_priority.add(variant)
        exact = db.get(YYModelCatalog, variant)
        if exact and _fits(exact, check_price=False, ignore_family=True):
            ordered.append(exact)
            if not use_plaza_router:
                return ordered

    if use_plaza_router or not ordered:
        if tier_scoped:
            # Workbench tiers pool every fitting model of the allowed families, cheapest first,
            # so a tier can fall back inside its own family instead of leaking to another one.
            for fam in family_order:
                rows = [c for c in all_rows if str(c.family or "").strip() == fam and _fits(c, check_price=True)]
                rows.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
                ordered.extend(rows)
        else:
            # Legacy behaviour for 复刻 / 图生视频: primary family takes the first two slots,
            # then each fallback family contributes its cheapest fit. Reserving a slot keeps
            # a primary-family outage from consuming every retry with same-family models.
            primary_fam = str(policy.get("primary_family") or "seedance-2.5")
            prim = [c for c in all_rows if str(c.family or "").strip() == primary_fam and _fits(c, check_price=True)]
            prim.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
            fallbacks: list[YYModelCatalog] = []
            for fam in (policy.get("fallback_families") or ["magi-2", "seedance-2.0"]):
                frows = [c for c in all_rows if str(c.family or "").strip() == fam and _fits(c, check_price=True)]
                frows.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
                if frows:
                    fallbacks.append(frows[0])
            ordered.extend(prim[:2])
            ordered.extend(fallbacks)
            ordered.extend(prim[2:])

    # Deduplicate preserving order
    unique: list[YYModelCatalog] = []
    seen: set[str] = set()
    for c in ordered:
        if c.variant_id not in seen:
            unique.append(c)
            seen.add(c.variant_id)

    # Final fallback stays inside the same allowlist / resolution floor.
    if not unique:
        any_fit = [c for c in all_rows if _fits(c, check_price=False)]
        any_fit.sort(key=lambda c: (float(c.price_yuan), c.variant_id))
        unique = any_fit

    return unique[:3]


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
        r = _get(f"{self.base_url}/v1/models", headers={"Authorization": f"Bearer {self.api_key}"}, timeout=30.0)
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
        preferred_models: list[str] | None = None,
        use_plaza_router: bool = True,
        allowed_families: list[str] | None = None,
        tier_scoped: bool = False,
        timeout_seconds: int = 900,
        poll_seconds: int = 12,
        output_path: Path,
        on_submitted: Any = None,
        idempotency_seed: str | None = None,
        submit_retry_delays: tuple[int, ...] = (5, 10),
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        from app.pipelines.contracts import is_current_task_cancelled

        if should_cancel is None:
            should_cancel = is_current_task_cancelled
        if should_cancel and should_cancel():
            raise TaskCancelledError("任务已被用户取消，跳过影跃视频提交")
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
        # Reference images are stored exactly as uploaded; format/size limits belong to the
        # upload endpoint, not to a re-encode on the way out. Set YINGYUE_CLEAN_IMAGES=true
        # to restore the old EXIF/ICC/trailing-byte strip + 2048px re-encode behaviour.
        clean_images = bool(get_settings().YINGYUE_CLEAN_IMAGES)
        for p, tkey in image_paths:
            u, _ = tos.ensure_uploaded_url(
                p, kind="image", existing_tos_key=tkey, clean_metadata=clean_images, prefer_public_direct=True
            )
            image_urls.append(u)
        audio_urls: list[str] = []
        for p, tkey in audio_paths:
            u, _ = tos.ensure_uploaded_url(
                p, kind="audio", existing_tos_key=tkey, clean_metadata=False, prefer_public_direct=True
            )
            audio_urls.append(u)
        logger.info(
            "YY ref URLs prepared: images=%d audios=%d urls=%s",
            len(image_urls),
            len(audio_urls),
            [u.split("?", 1)[0] for u in image_urls],
        )

        candidates = select_yy_candidates(
            db,
            requested_model_id=requested_model_id or self.tool.model_name,
            preferred_models=preferred_models,
            prompt_len=len(prompt),
            image_count=len(image_urls),
            audio_count=len(audio_urls),
            ratio=ratio,
            duration=duration,
            use_plaza_router=use_plaza_router,
            allowed_families=allowed_families,
            resolution=resolution,
            tier_scoped=tier_scoped,
        )
        if not candidates:
            raise RuntimeError(
                f"没有符合条件的影跃可用模型（prompt={len(prompt)}字, images={len(image_urls)}, audios={len(audio_urls)}, ratio={ratio}, duration={duration}s）"
            )

        errors: list[dict[str, str]] = []
        max_errors = 3
        for cand in candidates:
            if should_cancel and should_cancel():
                raise TaskCancelledError("任务已被用户取消，终止影跃模型回退")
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

            # Deterministic Idempotency-Key per (seed, model) guarantees safe retry on 504/network timeout without double billing
            idem_key = (
                str(uuid.uuid5(uuid.NAMESPACE_URL, f"flowai:yy:{idempotency_seed}:{cand.variant_id}"))
                if idempotency_seed
                else str(uuid.uuid4())
            )
            started = time.monotonic()
            resp: httpx.Response | None = None
            last_exc: Exception | None = None
            total_attempts = 1 + len(submit_retry_delays)
            attempt_idx = 0
            reference_transport = "url"
            while True:
                if should_cancel and should_cancel():
                    raise TaskCancelledError("任务已被用户取消，终止影跃提交/重试")
                last_exc = None
                try:
                    resp = _post_video(f"{self.base_url}/v1/videos", headers=self._headers(idem_key), body=body)
                except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                    last_exc = exc
                    if should_cancel and should_cancel():
                        raise TaskCancelledError("任务已被用户取消，终止影跃异常重试") from exc
                    if attempt_idx < len(submit_retry_delays):
                        wait_s = submit_retry_delays[attempt_idx]
                        logger.warning(
                            "YY %s submit network/timeout error (%s), idempotent retry %d/%d in %ds (idem=%s)",
                            cand.variant_id, exc, attempt_idx + 1, len(submit_retry_delays), wait_s, idem_key[:8],
                        )
                        _sleep_with_cancel(wait_s, should_cancel)
                        attempt_idx += 1
                        continue
                    raise RuntimeError(
                        f"影跃提交连续 {total_attempts} 次网络/超时异常（已使用同一幂等键重试防重复扣费）：{exc}"
                    ) from exc
                except httpx.HTTPError as exc:
                    raise RuntimeError(f"影跃提交网络异常（为防重复扣费已中止自动重发）：{exc}") from exc

                if reference_transport == "url" and (image_urls or audio_urls) and _reference_dns_rejected(resp):
                    errors.append({"model": cand.variant_id, "error": format_yy_error(resp.status_code, resp.text)})
                    if image_urls:
                        body["images"] = [_inline_reference(url, "image") for url in image_urls]
                    if audio_urls:
                        body["audios"] = [_inline_reference(url, "audio") for url in audio_urls]
                    # The URL body was explicitly rejected. The new body gets its own
                    # deterministic key; uncertain transport/5xx retries keep that key.
                    idem_key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{idem_key}:inline-references"))
                    reference_transport = "inline"
                    logger.warning("YY %s rejected reference DNS; retrying the same model with exact uploaded bytes inline", cand.variant_id)
                    continue

                if resp.status_code in TRANSIENT_SUBMIT_STATUSES and attempt_idx < len(submit_retry_delays):
                    if should_cancel and should_cancel():
                        raise TaskCancelledError("任务已被用户取消，终止影跃 5xx 重试")
                    wait_s = submit_retry_delays[attempt_idx]
                    logger.warning(
                        "YY %s returned %s, idempotent retry %d/%d in %ds (idem=%s)",
                        cand.variant_id, format_yy_error(resp.status_code, resp.text),
                        attempt_idx + 1, len(submit_retry_delays), wait_s, idem_key[:8],
                    )
                    _sleep_with_cancel(wait_s, should_cancel)
                    attempt_idx += 1
                    continue
                break

            assert resp is not None
            if resp.status_code >= 400:
                err_txt = format_yy_error(resp.status_code, resp.text)
                if resp.status_code == 404 and "MODEL_NOT_FOUND" in resp.text:
                    try:
                        cat_row = db.get(YYModelCatalog, cand.variant_id)
                        if cat_row:
                            cat_row.status = "unavailable"
                            db.commit()
                    except Exception:
                        pass
                if 400 <= resp.status_code < 500 and resp.status_code not in {408, 409}:
                    errors.append({"model": cand.variant_id, "error": err_txt})
                    logger.warning("YY model %s rejected: %s", cand.variant_id, err_txt)
                    if resp.status_code == 400 and "INVALID_REFERENCE" in resp.text:
                        break
                    continue
                raise RuntimeError(f"影跃提交失败 ({cand.variant_id}): {err_txt}")

            task_data = resp.json()
            yy_task_id = task_data.get("id")
            if not yy_task_id:
                raise RuntimeError(f"影跃返回缺少 task_id: {task_data}")
            if on_submitted:
                on_submitted(yy_task_id, cand.variant_id)

            # Poll task until completion or definite failure (resilient to transient socket/read timeouts!)
            deadline = time.monotonic() + timeout_seconds
            while True:
                _sleep_with_cancel(max(3, poll_seconds), should_cancel)
                if should_cancel and should_cancel():
                    raise TaskCancelledError(f"任务已被用户取消，已停止轮询影跃任务 {yy_task_id}")
                try:
                    st_resp = _get(
                        f"{self.base_url}/v1/videos/{yy_task_id}",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        timeout=45.0,
                    )
                except (httpx.HTTPError, TimeoutError, OSError) as poll_exc:
                    logger.warning(
                        "YY poll transient network error for %s (%s): %s — will retry",
                        yy_task_id,
                        cand.variant_id,
                        poll_exc,
                    )
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"影跃轮询网络超时，保留原任务 task_id={yy_task_id}: {poll_exc}") from poll_exc
                    continue
                if st_resp.status_code >= 500 or st_resp.status_code in {408, 429}:
                    logger.warning("YY poll HTTP %s for %s (%s) — will retry", st_resp.status_code, yy_task_id, cand.variant_id)
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"影跃轮询超时，保留原任务 task_id={yy_task_id}")
                    continue
                st_resp.raise_for_status()
                st_json = st_resp.json()
                status = str(st_json.get("status") or "").lower()
                if status in {"completed", "succeeded"}:
                    if should_cancel and should_cancel():
                        raise TaskCancelledError(f"任务已被用户取消，跳过下载影跃任务 {yy_task_id}")
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    video_bytes = self._download_completed_mp4(yy_task_id, st_json)
                    output_path.write_bytes(video_bytes)
                    latency_ms = int((time.monotonic() - started) * 1000)
                    cost = (
                        Decimal(str(cand.price_yuan))
                        if (cand.price_yuan and float(cand.price_yuan) > 0)
                        else (self.tool.unit_price_yuan if self.tool.unit_price_yuan > 0 else Decimal("3.5"))
                    )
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
                        "reference_transport": reference_transport,
                        "fallback_errors": errors,
                    }
                if status in TERMINAL_FAIL:
                    errors.append({"model": cand.variant_id, "error": f"task {status}: {st_json.get('error')}"})
                    logger.warning("YY task %s (%s) terminal failure: %s", yy_task_id, cand.variant_id, status)
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"影跃视频生成超时，任务仍在运行中 (task_id={yy_task_id})")

        raise RuntimeError(f"影跃所有候选模型均失败：{json.dumps(errors, ensure_ascii=False)}")

    def _download_completed_mp4(self, yy_task_id: str, st_json: dict[str, Any]) -> bytes:
        """Download completed MP4 with transient retry + fallback to direct video_url."""
        dl_urls = [f"{self.base_url}/v1/videos/{yy_task_id}/content"]
        direct_url = str(st_json.get("video_url") or "").strip()
        if direct_url.startswith(("http://", "https://")):
            dl_urls.append(direct_url)
        last_err: Exception | None = None
        for attempt in range(3):
            for u in dl_urls:
                hdrs = {"Authorization": f"Bearer {self.api_key}"} if u.startswith(self.base_url) else {}
                try:
                    dl_resp = _get(u, headers=hdrs, timeout=300.0)
                    dl_resp.raise_for_status()
                    video_bytes = dl_resp.content
                    if video_bytes and b"ftyp" in video_bytes[:64]:
                        return video_bytes
                    last_err = RuntimeError("影跃下载的内容不是合法 MP4 文件")
                except Exception as exc:
                    last_err = exc
                    logger.warning("YY download attempt %d failed (%s): %s", attempt + 1, u[:80], exc)
            time.sleep(min(6, 2 * (attempt + 1)))
        raise RuntimeError(f"影跃成片下载失败 (task_id={yy_task_id}): {last_err}")

    def resume_video_task(
        self,
        db: Session,
        *,
        yy_task_id: str,
        output_path: Path,
        fallback_model_id: str = "",
        fallback_family: str = "seedance-2.5",
        fallback_resolution: str = "720p",
        timeout_seconds: int = 900,
        poll_seconds: int = 12,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any] | None:
        """Recover an already-submitted Yingyue video job at ZERO duplicate spend.

        Returns video result dict if completed/succeeded; returns None if the upstream task is
        not found or terminally failed (so caller can safely submit a fresh job).
        """
        from app.pipelines.contracts import is_current_task_cancelled

        if should_cancel is None:
            should_cancel = is_current_task_cancelled
        tid = (yy_task_id or "").strip()
        if not tid:
            return None
        started = time.monotonic()
        deadline = started + timeout_seconds
        first_poll = True
        while True:
            if not first_poll:
                _sleep_with_cancel(max(3, poll_seconds), should_cancel)
            first_poll = False
            if should_cancel and should_cancel():
                raise TaskCancelledError(f"任务已被用户取消，停止续捞影跃任务 {tid}")
            try:
                st_resp = _get(
                    f"{self.base_url}/v1/videos/{tid}",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=45.0,
                )
            except (httpx.HTTPError, TimeoutError, OSError) as poll_exc:
                logger.warning("YY resume poll transient network error for %s: %s — will retry", tid, poll_exc)
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"影跃续捞轮询网络超时，保留原任务 task_id={tid}: {poll_exc}") from poll_exc
                continue
            if st_resp.status_code == 404:
                logger.warning("YY resume task %s returned 404; caller will submit fresh job", tid)
                return None
            if st_resp.status_code >= 500 or st_resp.status_code in {408, 429}:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"影跃续捞轮询超时，保留原任务 task_id={tid}")
                continue
            st_resp.raise_for_status()
            st_json = st_resp.json()
            status = str(st_json.get("status") or "").lower()
            actual_mid = str(st_json.get("model") or fallback_model_id or "").strip()
            cat_row = db.get(YYModelCatalog, actual_mid) if actual_mid else None
            actual_fam = (cat_row.family if cat_row else None) or fallback_family
            actual_res = (cat_row.resolution if cat_row else None) or fallback_resolution

            if status in {"completed", "succeeded"}:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                video_bytes = self._download_completed_mp4(tid, st_json)
                output_path.write_bytes(video_bytes)
                cost = (
                    Decimal(str(cat_row.price_yuan))
                    if (cat_row and cat_row.price_yuan and float(cat_row.price_yuan) > 0)
                    else (self.tool.unit_price_yuan if self.tool.unit_price_yuan > 0 else Decimal("3.5"))
                )
                logger.info("Recovered already-submitted YY video task %s (%s) at zero duplicate spend!", tid, actual_mid)
                return {
                    "model": actual_mid or fallback_model_id,
                    "family": actual_fam,
                    "resolution": actual_res,
                    "yy_task_id": tid,
                    "output_path": str(output_path),
                    "size_bytes": len(video_bytes),
                    "cost_yuan": cost,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "recovered_from_external_task_id": True,
                }
            if status in TERMINAL_FAIL:
                logger.warning("YY resume task %s ended in terminal status %s; caller will submit fresh job", tid, status)
                return None
            if time.monotonic() >= deadline:
                raise RuntimeError(f"影跃续捞超时，任务仍在运行中 (task_id={tid})")
