#!/usr/bin/env python3
"""Reject a NUL-separated snapshot file list containing the configured MP key."""
from __future__ import annotations

import argparse
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("file_list", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    secret_file = root / "common" / ".secrets" / "mp_api_key"
    if not secret_file.is_file():
        return 0
    secret = secret_file.read_bytes().strip()
    if not secret:
        return 0
    leaked = []
    for raw in args.file_list.read_bytes().split(b"\0"):
        if not raw:
            continue
        path = root / raw.decode()
        if secret in path.read_bytes():
            leaked.append(str(path.relative_to(root)))
    if leaked:
        raise SystemExit(
            "ERROR: snapshot refused; MP credential appears in: " + ", ".join(leaked)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
