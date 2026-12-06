"""Local media tools: rembg cutout, Pillow processing, FFmpeg video/audio ops, and Remotion template renderer."""
from __future__ import annotations

import json
import logging
import os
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
