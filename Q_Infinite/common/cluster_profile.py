#!/usr/bin/env python3
"""Load a named cluster profile and one workflow's resource overrides."""
from __future__ import annotations

import json
import os
import shlex
import socket
from copy import deepcopy
from pathlib import Path

PROFILE_FILE = Path(__file__).resolve().with_name("cluster_profiles.json")


class ClusterProfileError(RuntimeError):
    pass


def _expand(value):
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item) for item in value]
    return os.path.expandvars(value) if isinstance(value, str) else value


def load_cluster_profile(requested: str, workflow: str, *, hostname: str | None = None,
                         profile_file: str | Path = PROFILE_FILE) -> tuple[str, dict]:
    data = json.loads(Path(profile_file).read_text(encoding="utf-8"))
    profiles = data.get("profiles", {})
    if requested == "auto":
        host = (hostname or socket.getfqdn()).lower()
        matches = [
            name for name, profile in profiles.items()
            if any(pattern.lower() in host for pattern in profile.get("hostname_patterns", []))
        ]
        if len(matches) != 1:
            raise ClusterProfileError(
                f"Could not uniquely detect cluster from hostname {host!r}; "
                f"choose one of: {', '.join(sorted(profiles))}"
            )
        requested = matches[0]
    if requested not in profiles:
        raise ClusterProfileError(f"Unknown cluster profile: {requested}")
    raw = deepcopy(profiles[requested])
    workflows = raw.pop("workflows", {})
    if workflow not in workflows:
        raise ClusterProfileError(f"Cluster {requested} has no profile for workflow {workflow}")
    raw.update(deepcopy(workflows[workflow]))
    return requested, _expand(raw)


def profile_environment(name: str, profile: dict) -> dict[str, str]:
    """Return the portable runtime variables consumed by batch scripts."""
    command = shlex.join([*map(str, profile["launcher"]), str(profile["vasp_executable"])])
    environment = {
        "Q_INFINITE_CLUSTER": name,
        "Q_INFINITE_VASP_MODULE": str(profile["vasp_module"]),
        "VASP_COMMAND": command,
        "Q_INFINITE_VASP_COMMAND": command,
    }
    if profile.get("potcar_root"):
        environment["POTCAR_ROOT"] = str(profile["potcar_root"])
        environment["VASP_PP_ROOT"] = str(profile["potcar_root"])
    return environment


def apply_resource_profile(target: dict, profile: dict, stage: str = "default") -> dict:
    """Overlay one common resource class without mutating the caller's mapping."""
    merged = deepcopy(target)
    merged.update(profile.get("resources", {}).get(stage, {}))
    account = str(profile.get("account", "") or "").strip()
    if "${" in account:
        raise ClusterProfileError("Cluster profile requires its account environment variable")
    if account:
        merged["account"] = account
    return merged
