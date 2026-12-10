#!/usr/bin/env python3
"""Offline check: does every `case/*/case.json` agree with video_gen's own code?

不需要数据库、不需要起服务，也不上传任何东西。核对三件事：

1. `derived_production` 与 `lean_prompts.normalize_v2_production(params, production_overrides)`
   算出来的结果逐项相等（31 项）；不一样说明手改过 case.json 或后端归一化逻辑变了。
2. `image_files` 每张图都在磁盘上，且 `image_asset_ids` 的 `{{upload:...}}` 与之一一对应。
3. `upload.categories` 只引用 `image_files` 里出现过的图。

用法：
    python3 case/check_derived.py            # 检查全部 case
    python3 case/check_derived.py skirt      # 只检查一个
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

CASE_ROOT = Path(__file__).resolve().parent
VIDEO_GEN = CASE_ROOT.parent

# lean_prompts 在导入时 `from app.core.config import get_settings`，而 get_settings 只被
# lean_prompt_dir() 用到；这里塞一个 stub，就不用宿主机安装 pydantic_settings。
sys.path.insert(0, str(VIDEO_GEN / "backend"))
_stub = types.ModuleType("app.core.config")


class _Settings:
    root_path = VIDEO_GEN


_stub.get_settings = lambda: _Settings()
sys.modules.setdefault("app.core", types.ModuleType("app.core"))
sys.modules["app.core.config"] = _stub

from app.pipelines.lean_prompts import normalize_v2_production  # noqa: E402


def check(case_dir: Path) -> list[str]:
    problems: list[str] = []
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    task = case.get("task") or {}

    expected = normalize_v2_production(task.get("params") or {}, task.get("production_overrides") or {})
    declared = {k: v for k, v in (case.get("derived_production") or {}).items() if k != "_note"}
    for key in sorted(set(expected) | set(declared)):
        if expected.get(key) != declared.get(key):
            problems.append(f"derived_production[{key!r}]: case.json={declared.get(key)!r} 代码算出={expected.get(key)!r}")

    files = list(case.get("image_files") or [])
    for rel in files:
        if not (case_dir / rel).is_file():
            problems.append(f"图片缺失：{rel}")
    placeholders = [
        str(item)[len("{{upload:"):].rstrip("}")
        for item in task.get("image_asset_ids") or []
        if str(item).startswith("{{upload:")
    ]
    if placeholders != files:
        problems.append(f"image_asset_ids 占位与 image_files 顺序/内容不一致：{placeholders} vs {files}")

    for rel in (case.get("upload") or {}).get("categories") or {}:
        if rel not in files:
            problems.append(f"upload.categories 引用了不在 image_files 里的图：{rel}")

    if (task.get("mode") or "") != "avatar":
        problems.append(f"mode={task.get('mode')!r}，口播带货应为 'avatar'")
    return problems


def main(argv: list[str]) -> int:
    wanted = set(argv)
    case_dirs = sorted(
        p for p in CASE_ROOT.iterdir()
        if p.is_dir() and (p / "case.json").is_file() and (not wanted or p.name in wanted)
    )
    if not case_dirs:
        print("no case directories found")
        return 1

    failed = 0
    for case_dir in case_dirs:
        problems = check(case_dir)
        if problems:
            failed += 1
            print(f"FAIL {case_dir.name}")
            for line in problems:
                print(f"  - {line}")
        else:
            case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
            task = case["task"]
            print(f"ok   {case_dir.name}  {len(case.get('image_files') or [])} 图  "
                  f"{task['host_id']}/{task['outfit_id']}/{task['location_id']}  "
                  f"{task['params']['duration']}s {task['params']['resolution']} "
                  f"{task['params']['ratio']} {task['params']['language']}")
    print(f"\n{len(case_dirs) - failed}/{len(case_dirs)} case(s) consistent")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
