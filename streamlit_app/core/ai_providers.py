"""AI providers added from the browser: any OpenAI-compatible endpoint with its own key.

Each entry lives in ``<config>/ai_providers.json`` (no secrets); its key is stored in the
workspace ``.env`` under ``CUSTOM_<ID>_API_KEY`` like every other key.
"""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from core.paths import config_dir

UNNAMED = "API key activated"
_lock = threading.RLock()
_ID = re.compile(r"[a-z0-9]{6,16}")


def _path():
    return config_dir() / "ai_providers.json"


def load() -> list[dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [p for p in data if isinstance(p, dict) and _ID.fullmatch(str(p.get("id", ""))) and p.get("base_url") and p.get("model")]


def save(entries: list[dict[str, Any]]) -> None:
    with _lock:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def key_env(provider_id: str) -> str:
    return f"CUSTOM_{provider_id.upper()}_API_KEY"


def label(entry: dict[str, Any]) -> str:
    """Name shown in the model menu: the provider's name, or 'API key activated · host' when it is unknown."""
    host = urlsplit(entry["base_url"]).hostname or "custom"
    return entry.get("name") or f"{UNNAMED} · {host}"


def specs() -> dict[str, dict[str, Any]]:
    """Custom providers in the same shape as ``core.agent.PROVIDERS``."""
    out: dict[str, dict[str, Any]] = {}
    for entry in load():
        name = label(entry)
        if name in out:
            name = f"{name} ({entry['id'][:4]})"
        out[name] = {"key": key_env(entry["id"]), "model": entry["model"], "base_url": entry["base_url"],
                     "custom": entry["id"]}
    return out
