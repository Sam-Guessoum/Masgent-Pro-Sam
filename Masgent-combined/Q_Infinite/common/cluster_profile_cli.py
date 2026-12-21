#!/usr/bin/env python3
"""Expose a common cluster profile safely to shell submission wrappers."""
from __future__ import annotations

import argparse
import shlex

from cluster_profile import (ClusterProfileError, load_cluster_profile,
                             profile_environment)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("cluster", choices=("auto", "wpi", "stampede3"))
    parser.add_argument("workflow")
    parser.add_argument("--stage", default="default")
    args = parser.parse_args()
    name, profile = load_cluster_profile(args.cluster, args.workflow)
    values = profile_environment(name, profile)
    try:
        resources = profile["resources"][args.stage]
    except KeyError as exc:
        raise ClusterProfileError(
            f"Workflow {args.workflow} has no resource stage {args.stage}"
        ) from exc
    values.update({
        "Q_INFINITE_PARTITION": resources.get("partition", ""),
        "Q_INFINITE_NODES": resources.get("nodes", ""),
        "Q_INFINITE_NTASKS": resources.get("ntasks", resources.get("tasks", "")),
        "Q_INFINITE_WALLTIME": resources.get("time", ""),
        "Q_INFINITE_CONSTRAINT": resources.get("constraint", ""),
        "Q_INFINITE_EXCLUDE": resources.get("exclude", ""),
        "Q_INFINITE_MEM": resources.get("mem", resources.get("memory", "")),
        "Q_INFINITE_CPUS_PER_TASK": resources.get("cpus_per_task", 1),
        "Q_INFINITE_ACCOUNT": profile.get("account", ""),
    })
    if any("${" in str(value) for value in values.values()):
        raise ClusterProfileError("Cluster profile requires its account environment variable")
    for key, value in values.items():
        print(f"export {key}={shlex.quote(str(value))}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ClusterProfileError as exc:
        raise SystemExit(str(exc)) from exc
