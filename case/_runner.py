#!/usr/bin/env python3
"""Shared submitter for every `video_gen/case/<name>/` directory.

每个 case 目录只放三样东西：`case.json`（提交规格）、`images/`、以及一个三行的
`run_case.py` 包装器。真正的上传 + 提交 + 轮询逻辑都在这里，改一处即可。

两步提交，和 3008 工作台一致：
  1. `POST /api/v1/uploads` 每张图一次（multipart）-> asset_id
  2. `POST /api/v1/tasks`    JSON，按上传顺序把 asset_id 填进 image_asset_ids

只用标准库（urllib），宿主机不需要 httpx / requests。

用法（在任一 case 目录内）：
    python3 run_case.py --dry-run
    python3 run_case.py --base-url http://127.0.0.1:8108
    python3 run_case.py --base-url http://127.0.0.1:8108 --wait

直接跑本文件时第一个位置参数是 case 目录：
    python3 case/_runner.py case/cushion-1 --dry-run
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

TERMINAL = {"completed", "failed", "cancelled"}
DEFAULT_CATEGORY = "product"


def load_case(case_dir: Path) -> dict:
    with (case_dir / "case.json").open(encoding="utf-8") as handle:
        return json.load(handle)


_AUTH_HEADER: dict[str, str] = {}


def _auth_headers(extra: dict | None = None) -> dict:
    merged = dict(_AUTH_HEADER)
    if extra:
        merged.update(extra)
    return merged


def login(base: str, email: str, password: str) -> str:
    """取 Bearer token 并记到全局，后续请求自动带上。"""
    res = _request(
        f"{base}/api/v1/auth/login",
        data=json.dumps({"email": email, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
        timeout=30.0,
    )
    token = res.get("access_token") or res.get("token")
    if not token:
        raise SystemExit("登录成功但响应里没有 token")
    _AUTH_HEADER["Authorization"] = f"Bearer {token}"
    return token


def _request(url: str, *, data: bytes | None = None, headers: dict | None = None, timeout: float = 120.0):
    req = urllib.request.Request(
        url, data=data, headers=_auth_headers(headers), method="POST" if data is not None else "GET"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        raise SystemExit(f"HTTP {exc.code} from {url}\n{detail}") from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"cannot reach {url}: {exc.reason}") from None
    return json.loads(raw.decode("utf-8")) if raw else {}


def upload_image(base: str, path: Path, category: str) -> str:
    boundary = "----videogen" + uuid.uuid4().hex
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"category\"\r\n\r\n{category}\r\n".encode(),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{path.name}\"\r\nContent-Type: {ctype}\r\n\r\n"
        ).encode("utf-8"),
        path.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    payload = _request(
        f"{base}/api/v1/uploads",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    asset_id = payload.get("asset_id") or payload.get("id")
    if not asset_id:
        raise SystemExit(f"upload of {path.name} returned no asset_id: {payload}")
    print(f"  uploaded {path.name} -> {asset_id}")
    return asset_id


def image_category(case: dict, rel: str) -> str:
    """每张图的上传分类：`upload.categories` 按相对路径覆写，否则用 `upload.fields.category`。"""
    upload = case.get("upload") or {}
    overrides = upload.get("categories") or {}
    return str(overrides.get(rel) or (upload.get("fields") or {}).get("category") or DEFAULT_CATEGORY)


def _placeholder_target(item: str) -> str | None:
    text = str(item)
    if not text.startswith("{{upload:"):
        return None
    return text[len("{{upload:"):].rstrip("}")


def resolve_task(case: dict) -> dict:
    """把 `{{upload:...}}` 占位替换成可读说明，用于 --dry-run 预览。"""
    task = dict(case["task"])
    files = list(case.get("image_files") or [])
    resolved: list[str] = []
    upload_index = 0
    for item in task.get("image_asset_ids") or []:
        rel = _placeholder_target(item)
        if rel is None:
            resolved.append(str(item))
            continue
        if rel not in files:
            raise SystemExit(f"placeholder references {rel!r}, which is not listed in image_files")
        upload_index += 1
        resolved.append(f"<asset_id of {rel} (upload #{upload_index})>")
    task["image_asset_ids"] = resolved
    return task


def _print_steps(task: dict) -> None:
    print(f"\ntask {task.get('id')}  status={task.get('status')}  progress={task.get('progress')}%")
    if task.get("error_message"):
        print(f"error: {task['error_message']}")
    for step in task.get("steps") or []:
        warnings = (step.get("validation_report") or {}).get("warnings") or []
        mark = {"succeeded": "OK  ", "skipped": "SKIP", "failed": "FAIL"}.get(step.get("status"), "....")
        print(f"  {mark} {step.get('step_order')}. {step.get('step_label')}  [{step.get('status')}]"
              f"  {step.get('actual_model') or ''}  {step.get('cost_yuan') or 0}")
        for line in warnings[:6]:
            print(f"        ! {line}")
    video = task.get("video") or {}
    if video:
        print(f"\nvideo: {video.get('spec_summary')}  ->  {video.get('url')}")


def clean_lang_label(label: str) -> str:
    """Mirror the workbench: the option value is the label with leading emoji/symbols stripped."""
    text = str(label or "")
    index = 0
    while index < len(text) and not (
        "\u4e00" <= text[index] <= "\u9fa5" or text[index].isascii() and text[index].isalpha()
    ):
        index += 1
    return text[index:]


def preflight(case: dict, task: dict, live: dict) -> tuple[list[str], list[str]]:
    """在花任何模型调用之前，挡掉工作台/接口会拒收的取值。

    返回 (problems, notes)：problems 非空则不上传、不提交；notes 只是提醒。
    """
    problems: list[str] = []
    notes: list[str] = []
    specs = live.get("specs") or {}

    engines = {str(e.get("id")) for e in (live.get("engines") or []) if e.get("enabled", True)}
    if engines and task.get("engine_tier") not in engines:
        problems.append(f"engine_tier={task.get('engine_tier')!r} 不在可用档位 {sorted(engines)}")

    params = task.get("params") or {}
    checks = (
        ("durations", str(params.get("duration")), "duration"),
        ("resolutions", str(params.get("resolution")), "resolution"),
        ("ratios", str(params.get("ratio")), "ratio"),
    )
    for spec_key, value, label in checks:
        allowed = {str(o.get("val")) for o in (specs.get(spec_key) or []) if o.get("on")}
        if allowed and value not in allowed:
            problems.append(f"params.{label}={value!r} 不在页面可选项 {sorted(allowed)}")

    languages = {clean_lang_label(o.get("label")) for o in (specs.get("languages") or []) if o.get("on")}
    if languages and str(params.get("language")) not in languages:
        problems.append(f"params.language={params.get('language')!r} 不在页面可选项 {sorted(languages)}")

    known = set((case.get("derived_production") or {}).keys()) - {"_note"}
    for key in (task.get("production_overrides") or {}):
        if known and key not in known:
            problems.append(f"production_overrides 含未知字段 {key!r}；后端会静默忽略")

    if not (task.get("image_asset_ids") or []):
        problems.append("image_asset_ids 为空")
    if not str(task.get("product_name") or "").strip():
        problems.append("product_name 为空（v20261208 step0/step1 必填）")
    if not str(task.get("product_detail") or "").strip():
        notes.append("product_detail 为空：接口不拒收，但 step0/step1 只能靠图片与创作要求推商品事实")

    # 空主播/穿搭/场地在 video_gen 会被 create_task 静默回填（P001 而非 ai_for_ads 的 P002），
    # 不是「自动识别」，所以这里必须提醒。
    for field, fallback in (("host_id", "Z001"), ("outfit_id", "C002"), ("location_id", "P001")):
        if not str(task.get(field) or "").strip():
            notes.append(f"{field} 为空，将被后端回填为 {fallback}")

    files = list(case.get("image_files") or [])
    placeholders = [rel for rel in map(_placeholder_target, task.get("image_asset_ids") or []) if rel]
    if len(placeholders) != len(files):
        notes.append(f"image_files={len(files)} 张，但占位符只有 {len(placeholders)} 个（上传数按 image_files 走）")
    for rel in files:
        if rel not in placeholders:
            notes.append(f"image_files 里的 {rel} 没有被 image_asset_ids 引用，会上传但不参与生成")

    return problems, notes


def run(case_dir: Path, argv: list[str] | None = None) -> int:
    case_dir = case_dir.resolve()
    parser = argparse.ArgumentParser(description=f"Submit video_gen {case_dir.name} to a running instance")
    parser.add_argument("--llm-preset", default=None, help="本任务使用的 LLM 方案：ark / mixed / google")
    parser.add_argument("--email", default=None, help="登录邮箱；接口开了鉴权时必填")
    parser.add_argument("--password", default=None, help="登录密码")
    parser.add_argument("--base-url", default="http://127.0.0.1:8108",
                        help="API base; use http://<host>:3008 when nginx fronts 8108")
    parser.add_argument("--dry-run", action="store_true", help="print the resolved request body, submit nothing")
    parser.add_argument("--wait", action="store_true", help="poll the task until it reaches a terminal status")
    parser.add_argument("--interval", type=float, default=10.0, help="poll interval in seconds (default 10)")
    parser.add_argument("--timeout", type=float, default=3600.0, help="max seconds to wait (default 3600)")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    case = load_case(case_dir)
    if args.llm_preset:
        case["task"]["llm_preset"] = args.llm_preset
    files = list(case.get("image_files") or [])

    if args.dry_run:
        print(f"# POST {base}/api/v1/tasks")
        print(f"# images to upload first: {len(files)}")
        for rel in files:
            exists = (case_dir / rel).is_file()
            print(f"#   {'ok ' if exists else 'MISSING'} {rel}  [{image_category(case, rel)}]")
        print()
        print(json.dumps(resolve_task(case), ensure_ascii=False, indent=2))
        return 0

    for rel in files:
        if not (case_dir / rel).is_file():
            raise SystemExit(f"missing image: {case_dir / rel}")

    if args.email and args.password:
        login(base, args.email, args.password)
        print(f"已登录 {args.email}")

    live = _request(f"{base}/api/v1/config/live", timeout=30.0)
    problems, notes = preflight(case, case["task"], live)
    if notes:
        print("preflight notes:")
        for line in notes:
            print(f"  - {line}")
    if problems:
        print("preflight failed:")
        for line in problems:
            print(f"  - {line}")
        raise SystemExit(1)
    print("preflight ok")

    print(f"uploading {len(files)} image(s) to {base}")
    mapping: dict[str, str] = {}
    for rel in files:
        mapping[rel] = upload_image(base, case_dir / rel, image_category(case, rel))

    task = dict(case["task"])
    task["image_asset_ids"] = [
        mapping[rel] if rel is not None else str(item)
        for item, rel in ((item, _placeholder_target(item)) for item in task.get("image_asset_ids") or [])
    ]

    created = _request(
        f"{base}/api/v1/tasks",
        data=json.dumps(task, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Idempotency-Key": f"case-{case_dir.name}-{uuid.uuid4().hex[:10]}"},
    )
    task_id = created.get("id")
    if not task_id:
        raise SystemExit(f"task creation returned no id: {created}")
    print(f"\ncreated task {task_id}")
    print(f"watch: {base}/api/v1/tasks/{task_id}")
    _print_steps(created)

    if not args.wait:
        print("\nnot waiting (pass --wait to poll).")
        return 0

    deadline = time.monotonic() + args.timeout
    last_status = None
    while time.monotonic() < deadline:
        time.sleep(args.interval)
        detail = _request(f"{base}/api/v1/tasks/{task_id}")
        status = detail.get("status")
        if status != last_status:
            print(f"  status={status} progress={detail.get('progress')}% current={detail.get('current_step')}")
            last_status = status
        if status in TERMINAL:
            _print_steps(detail)
            return 0 if status == "completed" else 1
    print(f"timed out after {args.timeout:.0f}s; the task keeps running on the server.")
    return 2


def main(argv: list[str] | None = None) -> int:
    """命令行入口：第一个位置参数是 case 目录。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="Submit a video_gen case directory")
    parser.add_argument("case_dir", help="case 目录，例如 case/cushion-1")
    known, rest = parser.parse_known_args(argv)
    return run(Path(known.case_dir), rest)


if __name__ == "__main__":
    sys.exit(main())
