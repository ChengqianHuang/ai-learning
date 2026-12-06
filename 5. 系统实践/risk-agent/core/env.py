"""读项目根目录的 .env 到环境变量，已存在的变量不覆盖。"""
from __future__ import annotations

import os
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def load_env(path=None):
    target = Path(path) if path else BASE / ".env"
    if not target.exists():
        return 0
    loaded = 0
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() not in os.environ:
            os.environ[key.strip()] = value.strip()
            loaded += 1
    return loaded
