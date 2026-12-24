#!/usr/bin/env python3
"""Central site-path resolution for Q_Infinite workflows."""
from __future__ import annotations

import json
import os
from pathlib import Path

COMMON_DIR = Path(__file__).resolve().parent
SITE_CONFIG = COMMON_DIR / "site_config.json"


def q_infinite_root() -> Path:
    configured = os.environ.get("Q_INFINITE_ROOT")
    root = Path(configured).expanduser().resolve() if configured else COMMON_DIR.parent
    if not (root / "common" / "site_config.json").is_file():
        raise RuntimeError(f"Invalid Q_INFINITE_ROOT: {root}")
    return root


def site_config() -> dict:
    return json.loads(SITE_CONFIG.read_text(encoding="utf-8"))


def site_value(name: str, *environment_names: str, default=None):
    for environment_name in environment_names:
        value = os.environ.get(environment_name)
        if value:
            return value
    return site_config().get(name, default)


def python_command() -> str:
    return str(site_value("python", "Q_INFINITE_PYTHON", default="python3"))
