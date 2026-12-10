"""Local media tools: rembg cutout, Pillow processing, FFmpeg video/audio ops, and Remotion template renderer."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from collections import deque
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageFilter

logger = logging.getLogger(__name__)


# ==============================================================================
# 1. Local U2Net ONNX + rembg + flood-fill cutout (zero network hang guarantee)
# ==============================================================================
_U2NET_SESSION_CACHE: dict[str, Any] = {}


def _resolve_u2net_path() -> Path | None:
    candidates = [
        Path(os.getenv("U2NET_HOME", str(Path.home() / ".u2net"))) / "u2net.onnx",
        Path("/data/video_gen/u2net/u2net.onnx"),
        Path.home() / ".u2net" / "u2net.onnx",
    ]
    for p in candidates:
        try:
            if p.exists() and p.stat().st_size > 10 * 1024 * 1024:
                return p
        except OSError:
            continue
    return None


def _has_local_u2net() -> bool:
    return _resolve_u2net_path() is not None


def _run_u2net_onnx(img: Image.Image, model_path: Path) -> Image.Image:
    """Run official U2Net saliency segmentation directly via onnxruntime (fast, low-RAM)."""
    import onnxruntime as ort

    key = str(model_path.resolve())
    sess = _U2NET_SESSION_CACHE.get(key)
    if sess is None:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))
        opts.inter_op_num_threads = 1
        sess = ort.InferenceSession(key, sess_options=opts, providers=["CPUExecutionProvider"])
        _U2NET_SESSION_CACHE[key] = sess

    rgb = img.convert("RGB")
    resized = rgb.resize((320, 320), Image.Resampling.LANCZOS)
    arr = np.asarray(resized, dtype=np.float32)
    max_v = float(arr.max())
    if max_v > 0:
        arr = arr / max_v
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    arr = (arr - mean) / std
    inp = np.transpose(arr, (2, 0, 1))[None, :, :, :].astype(np.float32)

    input_name = sess.get_inputs()[0].name
    out = sess.run(None, {input_name: inp})[0]
    pred = np.squeeze(out).astype(np.float32)
    pmin, pmax = float(pred.min()), float(pred.max())
    if pmax - pmin > 1e-6:
        pred = (pred - pmin) / (pmax - pmin)
    else:
        pred = np.zeros_like(pred)

    mask_u8 = (np.clip(pred, 0.0, 1.0) * 255.0).astype(np.uint8)
    mask_img = Image.fromarray(mask_u8).resize(img.size, Image.Resampling.LANCZOS)
    mask_arr = np.array(mask_img, dtype=np.uint8)
    mask_arr[mask_arr < 24] = 0
    mask_arr[mask_arr > 235] = 255

    rgba = img.convert("RGBA")
    rgba.putalpha(Image.fromarray(mask_arr))
    return rgba


def _strip_small_disconnected_islands(alpha_img: Image.Image, min_ratio: float = 0.04) -> Image.Image:
    """Remove tiny disconnected foreground speckles (e.g. Amazon dimension labels/text) so product crops large & crisp."""
    w, h = alpha_img.size
    if w < 32 or h < 32:
        return alpha_img
    scale = min(1.0, 256.0 / max(w, h))
    sw, sh = max(16, int(round(w * scale))), max(16, int(round(h * scale)))
    small = alpha_img.resize((sw, sh), Image.Resampling.BILINEAR)
    fg = np.array(small, dtype=np.uint8) > 32

    visited = np.zeros((sh, sw), dtype=bool)
    components: list[list[tuple[int, int]]] = []
    for y in range(sh):
        for x in range(sw):
            if fg[y, x] and not visited[y, x]:
                q: deque[tuple[int, int]] = deque([(y, x)])
                visited[y, x] = True
                comp: list[tuple[int, int]] = []
                while q:
                    cy, cx = q.popleft()
                    comp.append((cy, cx))
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < sh and 0 <= nx < sw and fg[ny, nx] and not visited[ny, nx]:
                            visited[ny, nx] = True
                            q.append((ny, nx))
                components.append(comp)

    if len(components) <= 1:
        return alpha_img

    max_area = max(len(c) for c in components)
    min_keep = max(12, int(max_area * min_ratio))
    keep_small = np.zeros((sh, sw), dtype=np.uint8)
    kept_any = False
    for comp in components:
        if len(comp) >= min_keep:
            kept_any = True
            for cy, cx in comp:
                keep_small[cy, cx] = 255
    if not kept_any:
        return alpha_img

    keep_img = Image.fromarray(keep_small).filter(ImageFilter.MaxFilter(3)).resize((w, h), Image.Resampling.BILINEAR)
    keep_mask = np.array(keep_img, dtype=np.uint8) > 64
    arr = np.array(alpha_img, dtype=np.uint8)
    arr[~keep_mask] = 0
    return Image.fromarray(arr)


def _flood_fill_white_cutout(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8)
    h, w = arr.shape[:2]
    r, g, b = arr[:, :, 0].astype(np.int16), arr[:, :, 1].astype(np.int16), arr[:, :, 2].astype(np.int16)
    max_diff = np.maximum(np.maximum(255 - r, 255 - g), 255 - b)
    chroma = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    bg_cand = ((max_diff < 26) & (chroma < 16)) | ((max_diff < 62) & (chroma < 12))

    visited = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if bg_cand[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))
    for y in range(1, h - 1):
        for x in (0, w - 1):
            if bg_cand[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and bg_cand[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    alpha = arr[:, :, 3].copy()
    alpha[visited] = 0
    arr[:, :, 3] = alpha
    return Image.fromarray(arr)


def remove_background(image_bytes: bytes, prefer_rembg: bool = True) -> tuple[bytes, int, int, str]:
    img = Image.open(BytesIO(image_bytes)).convert("RGBA")
    img.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
    cutout: Image.Image | None = None
    engine_used = "pillow_floodfill"

    model_path = _resolve_u2net_path() if prefer_rembg else None
    if model_path is not None:
        try:
            cutout = _run_u2net_onnx(img, model_path)
            engine_used = "u2net_onnx"
        except Exception as exc:
            logger.warning("u2net_onnx failed (%s); trying rembg or flood-fill fallback", exc)
            try:
                from rembg import remove

                buf = BytesIO()
                img.save(buf, format="PNG")
                out_b = remove(buf.getvalue())
                cutout = Image.open(BytesIO(out_b)).convert("RGBA")
                engine_used = "rembg_u2net"
            except Exception as exc2:
                logger.warning("rembg failed (%s); falling back to flood-fill cutout", exc2)

    if cutout is None:
        cutout = _flood_fill_white_cutout(img)

    # Strip tiny disconnected text/annotation islands + mild edge defringe
    alpha = _strip_small_disconnected_islands(cutout.getchannel("A"))
    eroded = alpha.filter(ImageFilter.MinFilter(3))
    arr_o, arr_e = np.array(alpha, dtype=np.uint8), np.array(eroded, dtype=np.uint8)
    cutout.putalpha(Image.fromarray(np.where(arr_o < 245, arr_e, arr_o).astype(np.uint8)))

    bbox = cutout.getbbox()
    if bbox:
        cutout = cutout.crop(bbox)
    out = BytesIO()
    cutout.save(out, format="PNG", optimize=True)
    return out.getvalue(), cutout.width, cutout.height, engine_used


# ==============================================================================
# 2. Local Pillow Safe-Zone Canvas
# ==============================================================================
def place_on_safe_canvas(cutout_bytes: bytes, aspect_ratio: str = "9:16") -> tuple[bytes, int, int]:
    dims = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (1024, 1024)}.get(aspect_ratio, (720, 1280))
    cw, ch = dims
    prod = Image.open(BytesIO(cutout_bytes)).convert("RGBA")
    max_w, max_h = int(cw * 0.68), int(ch * 0.56)
    prod.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (cw, ch), (255, 255, 255, 0))
    px = (cw - prod.width) // 2
    py = int(ch * 0.16) + (max_h - prod.height) // 2
    canvas.alpha_composite(prod, (px, py))
    out = BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue(), cw, ch


# ==============================================================================
# 3. Local FFmpeg utilities (probe, keyframe extract, concat, audio mux, ken burns)
# ==============================================================================
def probe_media_duration_ms(data_or_path: bytes | Path, suffix: str = ".mp4") -> int:
    tmp_file: Path | None = None
    try:
        if isinstance(data_or_path, (bytes, bytearray)):
            fd, name = tempfile.mkstemp(suffix=suffix)
            os.close(fd)
            tmp_file = Path(name)
            tmp_file.write_bytes(data_or_path)
            target = str(tmp_file)
        else:
            target = str(data_or_path)
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", target]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode == 0:
            info = json.loads(proc.stdout or "{}")
            dur = float((info.get("format") or {}).get("duration") or 0)
            if dur > 0:
                return int(round(dur * 1000))
    except Exception:
        pass
    finally:
        if tmp_file and tmp_file.exists():
            tmp_file.unlink(missing_ok=True)
    return 0


def probe_video_meta(video_path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size",
        "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate",
        "-of", "json", str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return {"duration_ms": 0, "width": 720, "height": 1280, "size_bytes": video_path.stat().st_size}
    data = json.loads(proc.stdout or "{}")
    vstream = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video"), {})
    dur_s = float((data.get("format") or {}).get("duration") or 0)
    return {
        "duration_ms": int(round(dur_s * 1000)),
        "width": int(vstream.get("width") or 720),
        "height": int(vstream.get("height") or 1280),
        "size_bytes": video_path.stat().st_size,
    }


def extract_video_keyframes(video_path: Path, out_dir: Path, max_frames: int = 10) -> list[dict[str, Any]]:
    """Extract evenly spaced keyframes from reference video for multimodal deconstruction."""
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = probe_video_meta(video_path)
    dur_sec = max(1.0, (meta["duration_ms"] or 15000) / 1000.0)
    count = min(max_frames, max(4, int(round(dur_sec))))
    frames: list[dict[str, Any]] = []
    for i in range(count):
        ts = round((i / max(1, count - 1)) * max(0.2, dur_sec - 0.2), 2)
        out_jpg = out_dir / f"frame_{i + 1:02d}_{ts:.2f}s.jpg"
        cmd = [
            "ffmpeg", "-y", "-ss", str(ts), "-i", str(video_path),
            "-frames:v", "1", "-q:v", "3", "-vf", "scale='min(960,iw)':-2", str(out_jpg),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode == 0 and out_jpg.is_file():
            frames.append({"index": i + 1, "timestamp_sec": ts, "path": str(out_jpg)})
    return frames


def detect_video_scenes(
    video_path: Path,
    out_dir: Path,
    *,
    max_shots: int = 6,
    threshold: float = 0.28,
) -> dict[str, Any]:
    """
    Real FFmpeg scene-cut detector (`select='gt(scene,T)',showinfo`) with smart shot-budgeting.
    Extracts exact shot segments `[start_sec, end_sec]` and representative middle-frame JPEGs.
    Falls back cleanly to evenly paced segments on single-take videos.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = probe_video_meta(video_path)
    dur_sec = max(2.0, (meta.get("duration_ms") or 15000) / 1000.0)
    raw_cuts: list[float] = [0.0]

    try:
        cmd = [
            "ffmpeg", "-hide_banner", "-i", str(video_path),
            "-vf", f"select='gt(scene,{threshold})',showinfo",
            "-f", "null", "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        for m in re.finditer(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr or ""):
            ts = float(m.group(1))
            if ts - raw_cuts[-1] >= 1.0 and dur_sec - ts >= 0.8:
                raw_cuts.append(round(ts, 2))
    except Exception as exc:
        logger.warning("FFmpeg scene detect fallback (%s)", exc)

    # Build segments from detected cuts, or balanced 3-4s beats if single-take
    if len(raw_cuts) < 2:
        target_n = min(max_shots, max(3, int(round(dur_sec / 3.8))))
        raw_cuts = [round(i * dur_sec / target_n, 2) for i in range(target_n)]

    # Merge tiny excess cuts to stay within shot budget (prevent runaway cost on 45s 18-cut videos)
    while len(raw_cuts) > max_shots:
        # Merge the shortest segment into its neighbor
        durs = [
            (raw_cuts[i + 1] if i + 1 < len(raw_cuts) else dur_sec) - raw_cuts[i]
            for i in range(len(raw_cuts))
        ]
        shortest_idx = min(range(1, len(durs)), key=lambda i: durs[i])
        raw_cuts.pop(shortest_idx)

    segments: list[dict[str, Any]] = []
    for idx, st in enumerate(raw_cuts):
        ed = round(raw_cuts[idx + 1], 2) if idx + 1 < len(raw_cuts) else round(dur_sec, 2)
        if ed <= st + 0.15:
            continue
        mid_ts = round(st + (ed - st) * 0.45, 2)
        out_jpg = out_dir / f"scene_{idx + 1:02d}_{mid_ts:.2f}s.jpg"
        f_cmd = [
            "ffmpeg", "-y", "-ss", str(mid_ts), "-i", str(video_path),
            "-frames:v", "1", "-q:v", "3", "-vf", "scale='min(960,iw)':-2", str(out_jpg),
        ]
        proc = subprocess.run(f_cmd, capture_output=True, text=True, timeout=30)
        segments.append({
            "shot_no": len(segments) + 1,
            "start_sec": st,
            "end_sec": ed,
            "duration_sec": round(ed - st, 2),
            "mid_timestamp_sec": mid_ts,
            "frame_path": str(out_jpg) if proc.returncode == 0 and out_jpg.is_file() else "",
        })

    return {
        "video_meta": meta,
        "duration_sec": round(dur_sec, 2),
        "detected_cut_count": len(segments),
        "segments": segments,
    }


def extract_frame_at_timestamp(video_path: Path, timestamp_sec: float, out_jpg: Path) -> bool:
    """Extract a single scaled JPEG frame at `timestamp_sec` for multi-frame Step 0 coverage of long shots."""
    try:
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-ss", f"{max(0.0, float(timestamp_sec)):.2f}", "-i", str(video_path),
            "-frames:v", "1", "-q:v", "3", "-vf", "scale='min(960,iw)':-2", str(out_jpg),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return proc.returncode == 0 and out_jpg.is_file() and out_jpg.stat().st_size > 200
    except Exception:
        return False


def extract_audio_track(video_path: Path, out_mp3: Path, max_sec: int = 45) -> dict[str, Any]:
    """Extract compact 16kHz mono MP3 audio track from reference video for multimodal hearing/ASR."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    has_audio = False
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "json", str(video_path)],
            capture_output=True, text=True, timeout=20,
        )
        if probe.returncode == 0:
            info = json.loads(probe.stdout or "{}")
            has_audio = bool(info.get("streams"))
    except Exception:
        has_audio = False

    if not has_audio:
        return {"has_audio": False, "path": "", "duration_ms": 0}

    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-t", str(max_sec), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
        str(out_mp3),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if proc.returncode == 0 and out_mp3.is_file() and out_mp3.stat().st_size > 200:
        return {
            "has_audio": True,
            "path": str(out_mp3),
            "duration_ms": probe_media_duration_ms(out_mp3, suffix=".mp3"),
        }
    return {"has_audio": False, "path": "", "duration_ms": 0}


def _detect_subtitle_font() -> str:
    """Detect available CJK-capable font in Linux Docker (Noto Sans CJK) or macOS (PingFang SC)."""
    candidates = [
        ("Noto Sans CJK SC", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        ("Noto Sans CJK SC", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc"),
        ("Noto Sans SC", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        ("PingFang SC", "/System/Library/Fonts/PingFang.ttc"),
        ("DejaVu Sans", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for name, fpath in candidates:
        if Path(fpath).exists():
            return name
    return "Arial"


def _fmt_ass_ts(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc_ass_text(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N").strip()


def probe_has_audio_stream(video_path: Path) -> bool:
    """Return True if the media file contains at least one audio stream."""
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "a",
                "-show_entries", "stream=codec_type",
                "-of", "csv=p=0", str(video_path),
            ],
            capture_output=True, text=True, timeout=20,
        )
        return proc.returncode == 0 and "audio" in (proc.stdout or "").lower()
    except Exception:
        return False


def _split_caption_chunks(text: str, *, max_words: int = 7, max_cjk: int = 14) -> list[str]:
    """Split a spoken line into compact, high-readability short caption chunks (never walls of text)."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return []
    import re as _re

    has_cjk = bool(_re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", clean))
    # Split first by natural sentence / clause punctuation
    raw_clauses = [c.strip() for c in _re.split(r"(?<=[.!?。！？；;])\s+|(?<=[,，])\s+", clean) if c.strip()]
    if not raw_clauses:
        raw_clauses = [clean]

    chunks: list[str] = []
    if has_cjk:
        for cl in raw_clauses:
            if len(cl) <= max_cjk:
                chunks.append(cl)
            else:
                for i in range(0, len(cl), max_cjk):
                    part = cl[i:i + max_cjk].strip()
                    if part:
                        chunks.append(part)
        # Merge very short trailing fragments (<=3 chars) into previous chunk
        merged: list[str] = []
        for ch in chunks:
            if merged and len(ch) <= 3 and len(merged[-1]) + len(ch) <= max_cjk + 3:
                merged[-1] = merged[-1] + ch
            else:
                merged.append(ch)
        return merged

    # Space-separated languages (English, EU, Arabic, etc.)
    for cl in raw_clauses:
        words = cl.split()
        if len(words) <= max_words:
            chunks.append(cl)
        else:
            for i in range(0, len(words), max_words):
                chunks.append(" ".join(words[i:i + max_words]))
    merged_en: list[str] = []
    for ch in chunks:
        if merged_en and len(ch.split()) <= 2 and len((merged_en[-1] + " " + ch).split()) <= max_words + 2:
            merged_en[-1] = merged_en[-1] + " " + ch
        else:
            merged_en.append(ch)
    return merged_en


def _build_tiktok_ass_file(
    out_ass: Path,
    *,
    width: int,
    height: int,
    timeline_shots: list[dict[str, Any]],
    total_sec: float,
    show_hook_text: bool = True,
    show_subtitles: bool = True,
    cta_card: dict[str, Any] | None = None,
    overlay_style: str = "minimal_editorial",
) -> Path:
    """
    Generate TikTok Safe-Zone ASS subtitle script with mathematical zero-overlap guarantees:
    - Subtitle chunks are strictly time-clamped to end >=0.15s BEFORE the ending CTA card appears.
    - Subtitles (MarginV 30%) and CTA card (MarginV 21%) also occupy separated vertical bands.
    - Top Hook banner flashes cleanly for the opening 1.5–2.6s of each shot instead of cluttering the full frame.
    - Supports `minimal_editorial` (default clean luxury), `tiktok_high_impact`, and `none`.
    """
    font = _detect_subtitle_font()
    is_vertical = height >= width
    hook_size = max(28, int(round(width * 0.044))) if is_vertical else max(26, int(round(height * 0.046)))
    sub_size = max(25, int(round(width * 0.038))) if is_vertical else max(23, int(round(height * 0.040)))
    cta_size = max(28, int(round(width * 0.043))) if is_vertical else max(26, int(round(height * 0.044)))

    # Symmetrical Safe-Zone margins: visually balanced, clears TikTok top bar & right icons, NEVER covers seated faces/foreheads!
    margin_l = int(round(width * (0.08 if is_vertical else 0.06)))
    margin_r = int(round(width * (0.12 if is_vertical else 0.06)))
    hook_margin_v = int(round(height * (0.075 if is_vertical else 0.06)))
    sub_margin_v = int(round(height * (0.30 if is_vertical else 0.13)))
    cta_margin_v = int(round(height * (0.21 if is_vertical else 0.11)))

    if overlay_style == "tiktok_high_impact":
        hook_style = f"Style: HookTop,{font},{hook_size},&H0017202A,&H000000FF,&H0015CCFA,&H0015CCFA,-1,0,0,0,100,100,0,0,3,10,0,8,{margin_l},{margin_r},{hook_margin_v},1"
        sub_style = f"Style: SubMid,{font},{sub_size},&H00FFFFFF,&H000000FF,&H780F172A,&H780F172A,-1,0,0,0,100,100,0,0,3,8,0,2,{margin_l},{margin_r},{sub_margin_v},1"
        cta_style = f"Style: CtaCard,{font},{cta_size},&H00FFFFFF,&H000000FF,&H001673F9,&H001673F9,-1,0,0,0,100,100,0,0,3,12,0,2,{margin_l},{margin_r},{cta_margin_v},1"
    else:
        # minimal_editorial: refined translucent charcoal glass pill & warm crisp typography
        hook_style = f"Style: HookTop,{font},{hook_size},&H00F8FAFC,&H000000FF,&H38111622,&H38111622,-1,0,0,0,100,100,0.4,0,3,10,0,8,{margin_l},{margin_r},{hook_margin_v},1"
        sub_style = f"Style: SubMid,{font},{sub_size},&H00FFFFFF,&H000000FF,&H7010141C,&H7010141C,-1,0,0,0,100,100,0.2,0,3,7,0,2,{margin_l},{margin_r},{sub_margin_v},1"
        cta_style = f"Style: CtaCard,{font},{cta_size},&H00FFFFFF,&H000000FF,&H181E293B,&H181E293B,-1,0,0,0,100,100,0.3,0,3,12,0,2,{margin_l},{margin_r},{cta_margin_v},1"

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"{hook_style}\n"
        f"{sub_style}\n"
        f"{cta_style}\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    cta_active = bool(cta_card and (cta_card.get("headline") or cta_card.get("offer") or cta_card.get("button")))
    cta_dur = min(2.4, max(1.7, total_sec * 0.16)) if cta_active else 0.0
    cta_start = max(0.6, total_sec - cta_dur) if cta_active else total_sec
    # Hard mutual-exclusion timestamp: all subtitles & hooks clear out >=0.15s before CTA appears
    sub_hard_end = max(0.0, cta_start - 0.15) if cta_active else total_sec

    events: list[str] = []
    for sh in timeline_shots:
        st = float(sh.get("timeline_start", 0.0))
        ed = float(sh.get("timeline_end", st + 3.0))
        dur = max(0.5, ed - st)

        if show_hook_text and sh.get("hook_text"):
            ht = _esc_ass_text(str(sh["hook_text"]))
            hook_st = st + 0.10
            hook_ed = min(st + min(2.5, max(1.4, dur * 0.65)), ed - 0.20, sub_hard_end)
            if ht and hook_ed - hook_st >= 0.45:
                events.append(f"Dialogue: 2,{_fmt_ass_ts(hook_st)},{_fmt_ass_ts(hook_ed)},HookTop,,0,0,0,,{ht}")

        if show_subtitles and sh.get("voiceover_text"):
            win_st = st + 0.08
            win_ed = min(ed - 0.10, sub_hard_end)
            if win_ed - win_st >= 0.40:
                chunks = _split_caption_chunks(str(sh["voiceover_text"]))
                if chunks:
                    weights = [max(4, len(c)) for c in chunks]
                    wsum = float(sum(weights))
                    cur = win_st
                    for ci, ch in enumerate(chunks):
                        seg_len = (win_ed - win_st) * (weights[ci] / wsum)
                        nxt = win_ed if ci == len(chunks) - 1 else min(win_ed, cur + seg_len)
                        if nxt - cur >= 0.30:
                            events.append(
                                f"Dialogue: 1,{_fmt_ass_ts(cur)},{_fmt_ass_ts(max(cur + 0.25, nxt - 0.04))},SubMid,,0,0,0,,{_esc_ass_text(ch)}"
                            )
                        cur = nxt

    if cta_active and cta_card:
        headline = str(cta_card.get("headline") or "").strip()
        offer = str(cta_card.get("offer") or "").strip()
        button = str(cta_card.get("button") or "").strip()
        line1 = headline or offer
        line2_parts = [p for p in ([offer] if headline and offer else []) + ([button] if button else []) if p]
        line2 = " · ".join(line2_parts)
        cta_txt = _esc_ass_text(f"{line1}\n{line2}" if (line1 and line2) else (line1 or line2))
        if cta_txt and total_sec - cta_start >= 0.5:
            events.append(f"Dialogue: 3,{_fmt_ass_ts(cta_start)},{_fmt_ass_ts(total_sec)},CtaCard,,0,0,0,,{cta_txt}")

    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass


def ffmpeg_compose_tiktok_ad(
    *,
    shot_items: list[dict[str, Any]],
    output_path: Path,
    aspect_ratio: str = "9:16",
    resolution: str = "720p",
    show_hook_text: bool = True,
    show_subtitles: bool = True,
    cta_card: dict[str, Any] | None = None,
    bgm_path: Path | None = None,
    overlay_style: str = "minimal_editorial",
    preserve_native_audio: bool = True,
    timeline_overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Commercial TikTok ad packager (supports BOTH per-shot clips AND single-pass native multi-shot videos):
    1. Trims each shot clip precisely to `target_sec` (pads gracefully if shorter, never ugly time-stretches).
    2. Preserves native video audio (48kHz->44.1kHz stereo with 0.06s fade-in/out to eliminate cut clicks!)
       instead of blindly stripping `-an`, guaranteeing zero silent outputs when external TTS is skipped/unavailable.
    3. Mixes external per-shot TTS voiceover via `adelay` + `amix` (ducking native foley bed to 18%),
       or normalizes native audio (`loudnorm`) when using Seedance native voiceover/ASMR.
    4. Optionally mixes copyright-safe BGM with automatic voice ducking (`sidechaincompress`).
    5. Burns zero-overlap TikTok Safe-Zone ASS overlays (Hook + Chunked Subtitles + Exclusive Ending CTA).
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    dim_map = {
        ("9:16", "720p"): (720, 1280),
        ("9:16", "1080p"): (1080, 1920),
        ("16:9", "720p"): (1280, 720),
        ("16:9", "1080p"): (1920, 1080),
        ("1:1", "720p"): (720, 720),
        ("1:1", "1080p"): (1080, 1080),
    }
    w, h = dim_map.get((aspect_ratio, resolution), (720, 1280))

    with tempfile.TemporaryDirectory(prefix="fg_tiktok_pack_") as tmp:
        tmp_dir = Path(tmp)
        norm_clips: list[Path] = []
        native_audio_segs: list[Path] = []
        any_native_audio = False
        timeline_shots: list[dict[str, Any]] = []
        audio_tracks: list[tuple[Path, int]] = []
        cursor_sec = 0.0

        for idx, item in enumerate(shot_items):
            src = Path(item["clip_path"])
            target_sec = max(1.5, float(item.get("target_sec") or 3.5))
            norm = tmp_dir / f"shot_{idx:02d}.mp4"
            is_img = src.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
            base_vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,format=yuv420p"

            if is_img:
                cmd = [
                    "ffmpeg", "-y", "-loop", "1", "-t", f"{target_sec:.2f}", "-i", str(src),
                    "-vf", base_vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-an", str(norm),
                ]
            else:
                src_meta = probe_video_meta(src)
                src_dur = (src_meta.get("duration_ms") or 0) / 1000.0
                pad_vf = base_vf
                if 0 < src_dur < target_sec - 0.1:
                    pad_sec = round(target_sec - src_dur + 0.15, 2)
                    pad_vf = f"{base_vf},tpad=stop_mode=clone:stop_duration={pad_sec}"
                cmd = [
                    "ffmpeg", "-y", "-i", str(src), "-t", f"{target_sec:.2f}",
                    "-vf", pad_vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-an", str(norm),
                ]

            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg shot normalize failed (#{idx + 1}): {proc.stderr[-400:]}")
            norm_clips.append(norm)

            # Extract & smoothly fade native audio stream per shot (prevents silent outputs & cut clicks!)
            if preserve_native_audio:
                nat_seg = tmp_dir / f"nat_{idx:02d}.m4a"
                has_nat = (not is_img) and probe_has_audio_stream(src)
                if has_nat:
                    fade_out_st = max(0.0, target_sec - 0.06)
                    nat_af = (
                        f"aresample=44100,aformat=channel_layouts=stereo,"
                        f"apad=whole_dur={target_sec:.2f},atrim=0:{target_sec:.2f},"
                        f"afade=t=in:st=0:d=0.05,afade=t=out:st={fade_out_st:.2f}:d=0.06"
                    )
                    n_proc = subprocess.run(
                        [
                            "ffmpeg", "-y", "-i", str(src), "-vn",
                            "-af", nat_af, "-t", f"{target_sec:.2f}",
                            "-c:a", "aac", "-b:a", "128k", str(nat_seg),
                        ],
                        capture_output=True, text=True, timeout=90,
                    )
                    if n_proc.returncode == 0 and nat_seg.is_file():
                        any_native_audio = True
                        native_audio_segs.append(nat_seg)
                    else:
                        has_nat = False
                if not has_nat:
                    # Silent placeholder segment keeps native timeline strictly aligned across mixed clips
                    s_proc = subprocess.run(
                        [
                            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                            "-t", f"{target_sec:.2f}", "-c:a", "aac", "-b:a", "128k", str(nat_seg),
                        ],
                        capture_output=True, text=True, timeout=60,
                    )
                    if s_proc.returncode == 0 and nat_seg.is_file():
                        native_audio_segs.append(nat_seg)

            ap = Path(item["audio_path"]) if item.get("audio_path") else None
            if ap and ap.is_file():
                audio_tracks.append((ap, int(round(cursor_sec * 1000))))

            timeline_shots.append({
                "shot_no": item.get("shot_no", idx + 1),
                "timeline_start": round(cursor_sec, 2),
                "timeline_end": round(cursor_sec + target_sec, 2),
                "duration_sec": round(target_sec, 2),
                "hook_text": item.get("hook_text") or "",
                "voiceover_text": item.get("voiceover_text") or "",
            })
            cursor_sec += target_sec

        effective_timeline = list(timeline_overrides) if timeline_overrides else timeline_shots

        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{c.as_posix()}'" for c in norm_clips) + "\n", encoding="utf-8")
        merged_video = tmp_dir / "merged_video.mp4"
        c_proc = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(merged_video)],
            capture_output=True, text=True, timeout=180,
        )
        if c_proc.returncode != 0:
            raise RuntimeError(f"FFmpeg concat failed: {c_proc.stderr[-400:]}")

        # Burn ASS TikTok Safe-Zone overlays if enabled (and overlay_style != "none")
        styled_video = merged_video
        overlays_burned = False
        has_any_overlay = (
            overlay_style != "none"
            and (
                (show_hook_text and any(s.get("hook_text") for s in effective_timeline))
                or (show_subtitles and any(s.get("voiceover_text") for s in effective_timeline))
                or bool(cta_card and (cta_card.get("headline") or cta_card.get("offer") or cta_card.get("button")))
            )
        )
        if has_any_overlay:
            ass_file = _build_tiktok_ass_file(
                tmp_dir / "overlays.ass",
                width=w,
                height=h,
                timeline_shots=effective_timeline,
                total_sec=cursor_sec,
                show_hook_text=show_hook_text,
                show_subtitles=show_subtitles,
                cta_card=cta_card,
                overlay_style=overlay_style,
            )
            burned = tmp_dir / "burned.mp4"
            ass_esc = ass_file.as_posix().replace(":", "\\:")
            b_proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(merged_video),
                    "-vf", f"ass='{ass_esc}'",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-an", str(burned),
                ],
                capture_output=True, text=True, timeout=240,
            )
            if b_proc.returncode == 0 and burned.is_file():
                styled_video = burned
                overlays_burned = True
            else:
                logger.warning("ASS overlay burn skipped (libass unavailable?): %s", (b_proc.stderr or "")[-250:])

        # Concatenate preserved native audio bed if any shot had real native audio
        native_bed: Path | None = None
        if any_native_audio and len(native_audio_segs) == len(norm_clips):
            nat_concat_txt = tmp_dir / "nat_concat.txt"
            nat_concat_txt.write_text("\n".join(f"file '{c.as_posix()}'" for c in native_audio_segs) + "\n", encoding="utf-8")
            nat_merged = tmp_dir / "native_bed.m4a"
            nc_proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(nat_concat_txt),
                    "-t", f"{cursor_sec:.2f}", "-c:a", "aac", "-b:a", "128k", str(nat_merged),
                ],
                capture_output=True, text=True, timeout=120,
            )
            if nc_proc.returncode == 0 and nat_merged.is_file():
                native_bed = nat_merged

        # Build aligned master audio track (external TTS + ducked native bed OR normalized native audio + optional BGM)
        master_audio: Path | None = None
        audio_source = "silent"
        if audio_tracks:
            vo_mix = tmp_dir / "vo_mix.m4a"
            a_cmd = ["ffmpeg", "-y"]
            fc_parts: list[str] = []
            mix_labels: list[str] = []
            for a_idx, (ap, delay_ms) in enumerate(audio_tracks):
                a_cmd.extend(["-i", str(ap)])
                lbl = f"a{a_idx}"
                fc_parts.append(f"[{a_idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms}[{lbl}]")
                mix_labels.append(f"[{lbl}]")
            if len(mix_labels) == 1:
                fc_parts.append(f"{mix_labels[0]}apad=whole_dur={cursor_sec:.2f}[vout]")
            else:
                fc_parts.append(
                    f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,apad=whole_dur={cursor_sec:.2f}[vout]"
                )
            a_cmd.extend([
                "-filter_complex", ";".join(fc_parts),
                "-map", "[vout]", "-t", f"{cursor_sec:.2f}",
                "-c:a", "aac", "-b:a", "128k", str(vo_mix),
            ])
            a_proc = subprocess.run(a_cmd, capture_output=True, text=True, timeout=120)
            if a_proc.returncode == 0 and vo_mix.is_file():
                if native_bed and native_bed.is_file():
                    # Keep subtle tactile foley bed (18%) beneath crisp external TTS voiceover
                    blended = tmp_dir / "tts_plus_native.m4a"
                    bl_proc = subprocess.run(
                        [
                            "ffmpeg", "-y", "-i", str(vo_mix), "-i", str(native_bed),
                            "-filter_complex",
                            "[1:a]volume=0.18[bed];[0:a][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]",
                            "-map", "[outa]", "-t", f"{cursor_sec:.2f}",
                            "-c:a", "aac", "-b:a", "128k", str(blended),
                        ],
                        capture_output=True, text=True, timeout=120,
                    )
                    if bl_proc.returncode == 0 and blended.is_file():
                        master_audio = blended
                        audio_source = "external_tts_plus_native"
                    else:
                        master_audio = vo_mix
                        audio_source = "external_tts"
                else:
                    master_audio = vo_mix
                    audio_source = "external_tts"
            else:
                logger.warning("Per-shot audio align mix failed: %s", (a_proc.stderr or "")[-300:])

        if master_audio is None and native_bed and native_bed.is_file():
            # Preserve & gently loudness-normalize Seedance native voiceover/foley audio!
            nat_norm = tmp_dir / "native_norm.m4a"
            ln_proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(native_bed),
                    "-af", "loudnorm=I=-15:TP=-1.5:LRA=11",
                    "-t", f"{cursor_sec:.2f}", "-c:a", "aac", "-b:a", "128k", str(nat_norm),
                ],
                capture_output=True, text=True, timeout=120,
            )
            master_audio = nat_norm if (ln_proc.returncode == 0 and nat_norm.is_file()) else native_bed
            audio_source = "native_video_audio"

        if bgm_path and bgm_path.is_file():
            bgm_mixed = tmp_dir / "bgm_mixed.m4a"
            if master_audio:
                duck_cmd = [
                    "ffmpeg", "-y", "-i", str(master_audio), "-stream_loop", "-1", "-i", str(bgm_path),
                    "-filter_complex",
                    "[1:a]volume=0.22[bgm];[bgm][0:a]sidechaincompress=threshold=0.03:ratio=6:attack=25:release=250[duck];[0:a][duck]amix=inputs=2:duration=first:normalize=0[outa]",
                    "-map", "[outa]", "-t", f"{cursor_sec:.2f}", "-c:a", "aac", "-b:a", "128k", str(bgm_mixed),
                ]
            else:
                duck_cmd = [
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(bgm_path),
                    "-t", f"{cursor_sec:.2f}", "-af", "volume=0.35", "-c:a", "aac", "-b:a", "128k", str(bgm_mixed),
                ]
                audio_source = "bgm_only"
            d_proc = subprocess.run(duck_cmd, capture_output=True, text=True, timeout=120)
            if d_proc.returncode == 0 and bgm_mixed.is_file():
                master_audio = bgm_mixed

        # Final mux
        if master_audio and master_audio.is_file():
            f_cmd = [
                "ffmpeg", "-y", "-i", str(styled_video), "-i", str(master_audio),
                "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                "-shortest", "-movflags", "+faststart", str(output_path),
            ]
        else:
            f_cmd = ["ffmpeg", "-y", "-i", str(styled_video), "-c", "copy", "-movflags", "+faststart", str(output_path)]
        f_proc = subprocess.run(f_cmd, capture_output=True, text=True, timeout=180)
        if f_proc.returncode != 0:
            raise RuntimeError(f"FFmpeg TikTok finalize failed: {f_proc.stderr[-400:]}")

    return {
        "output_path": str(output_path),
        "total_duration_sec": round(cursor_sec, 2),
        "overlays_burned": overlays_burned,
        "overlay_style": overlay_style,
        "has_audio_track": probe_has_audio_stream(output_path),
        "audio_source": audio_source,
        "timeline_shots": effective_timeline,
    }


def ffmpeg_compose_video(
    *,
    clip_paths: list[Path],
    audio_path: Path | None,
    output_path: Path,
    aspect_ratio: str = "9:16",
    resolution: str = "720p",
    target_duration_sec: int = 15,
) -> Path:
    """
    Deterministic FFmpeg composer: normalizes clips (images or videos) to uniform fps/size,
    concatenates them seamlessly, and mixes voiceover audio if supplied.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    dim_map = {
        ("9:16", "720p"): (720, 1280),
        ("9:16", "1080p"): (1080, 1920),
        ("16:9", "720p"): (1280, 720),
        ("16:9", "1080p"): (1920, 1080),
        ("1:1", "720p"): (720, 720),
        ("1:1", "1080p"): (1080, 1080),
    }
    w, h = dim_map.get((aspect_ratio, resolution), (720, 1280))
    seg_dur = max(2.0, target_duration_sec / max(1, len(clip_paths)))

    norm_clips: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="fg_compose_") as tmp:
        tmp_dir = Path(tmp)
        for idx, src in enumerate(clip_paths):
            norm = tmp_dir / f"seg_{idx:02d}.mp4"
            is_img = src.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,format=yuv420p"
            if is_img:
                cmd = [
                    "ffmpeg", "-y", "-loop", "1", "-t", f"{seg_dur:.2f}", "-i", str(src),
                    "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", str(norm),
                ]
            elif audio_path and audio_path.is_file():
                cmd = [
                    "ffmpeg", "-y", "-i", str(src),
                    "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", str(norm),
                ]
            else:
                # Preserve native audio track when no external TTS track replaces it
                cmd = [
                    "ffmpeg", "-y", "-i", str(src),
                    "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-c:a", "aac", "-b:a", "128k", str(norm),
                ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg normalize failed on {src.name}: {proc.stderr[-400:]}")
            norm_clips.append(norm)

        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{c.as_posix()}'" for c in norm_clips) + "\n", encoding="utf-8")
        merged = tmp_dir / "merged.mp4"
        c_proc = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(merged)],
            capture_output=True, text=True, timeout=180,
        )
        if c_proc.returncode != 0:
            raise RuntimeError(f"FFmpeg concat failed: {c_proc.stderr[-400:]}")

        if audio_path and audio_path.is_file():
            m_proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(merged), "-i", str(audio_path),
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                    "-shortest", "-movflags", "+faststart", str(output_path),
                ],
                capture_output=True, text=True, timeout=180,
            )
            if m_proc.returncode != 0:
                raise RuntimeError(f"FFmpeg audio mux failed: {m_proc.stderr[-400:]}")
        else:
            m_proc = subprocess.run(
                ["ffmpeg", "-y", "-i", str(merged), "-c", "copy", "-movflags", "+faststart", str(output_path)],
                capture_output=True, text=True, timeout=120,
            )
            if m_proc.returncode != 0:
                raise RuntimeError(f"FFmpeg finalize failed: {m_proc.stderr[-400:]}")
    return output_path


# ==============================================================================
# 4. Local Remotion HTTP Renderer Client (with clean graceful fallback signal)
# ==============================================================================
def try_remotion_render(renderer_url: str, render_job_id: str, props: dict[str, Any]) -> dict[str, Any] | None:
    url = (renderer_url or "").strip().rstrip("/")
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        with httpx.Client(timeout=360.0) as client:
            h = client.get(f"{url}/health", timeout=5.0)
            if h.status_code != 200:
                return None
            resp = client.post(f"{url}/render", json={"renderJobId": render_job_id, "props": props})
            if resp.status_code == 200:
                return resp.json()
            logger.warning("Remotion renderer returned HTTP %s: %s", resp.status_code, resp.text[:300])
    except Exception as exc:
        logger.warning("Remotion renderer unreachable (%s); falling back to local FFmpeg composer", exc)
    return None
