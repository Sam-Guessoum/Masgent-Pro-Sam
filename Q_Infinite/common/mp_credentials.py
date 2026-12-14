#!/usr/bin/env python3
"""Single Materials Project credential loader for all Q_Infinite workflows.

The secret is never stored in workflow JSON, source code, logs, or provenance.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path


DEFAULT_KEY_FILE = Path(__file__).resolve().parent / ".secrets" / "mp_api_key"
KEY_FILE_ENV = "Q_INFINITE_MP_KEY_FILE"


def _read_private_key_file(path: Path) -> str:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Materials Project key file is missing: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise PermissionError(
            f"Materials Project key file must be private (chmod 600): {path} "
            f"has mode {mode:03o}"
        )
    key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError(f"Materials Project key file is empty: {path}")
    if any(character.isspace() for character in key):
        raise ValueError(f"Materials Project key file must contain one token only: {path}")
    return key


def get_mp_api_key(*, required: bool = False) -> tuple[str | None, str]:
    """Return ``(key, source)`` without logging or otherwise exposing the key.

    Precedence is MP_API_KEY, Q_INFINITE_MP_KEY_FILE, then the private common file.
    """
    environment = os.environ.get("MP_API_KEY", "").strip()
    if environment:
        return environment, "environment variable MP_API_KEY"

    configured = os.environ.get(KEY_FILE_ENV, "").strip()
    path = Path(configured) if configured else DEFAULT_KEY_FILE
    if path.exists() or configured:
        return _read_private_key_file(path), f"private key file {path.expanduser().resolve()}"

    if required:
        raise RuntimeError(
            "Materials Project API key is not configured. Set MP_API_KEY or create "
            f"{DEFAULT_KEY_FILE} with mode 600."
        )
    return None, "not configured"


def api_key_from_config(_config: dict | None = None, _config_path: Path | None = None) -> tuple[str | None, str]:
    """Compatibility entry point; per-workflow key settings are intentionally ignored."""
    return get_mp_api_key(required=False)


def credential_status() -> str:
    """Return a non-secret status string suitable for diagnostics."""
    key, source = get_mp_api_key(required=False)
    return f"configured ({source})" if key else "not configured"

