#!/usr/bin/env python3
"""Submit this case to a running video_gen instance.

上传、预检、提交与轮询逻辑都在 `../_runner.py`，这里只把本目录交给它。

    python3 run_case.py --dry-run
    python3 run_case.py --base-url http://127.0.0.1:8108
    python3 run_case.py --base-url http://127.0.0.1:8108 --wait
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _runner import run  # noqa: E402

if __name__ == "__main__":
    sys.exit(run(Path(__file__).resolve().parent))
