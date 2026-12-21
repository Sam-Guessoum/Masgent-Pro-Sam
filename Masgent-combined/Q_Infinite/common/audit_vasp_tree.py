#!/usr/bin/env python3
"""Audit every complete VASP input set below a Q_Infinite directory."""
from __future__ import annotations
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from vasp_provenance import build_record, parse_incar, write_record


def infer_stage(directory: Path) -> str:
    tags = parse_incar(directory / "INCAR")
    name = directory.name.lower()
    # Screening/pre-SCF calculations prepare charge densities or rank
    # candidates; they are not final energies even when NSW=0.
    if name in {"prescf", "pre_scf", "screen", "screening"}:
        return name
    if "IMAGES" in tags or name.startswith("neb"):
        return "neb"
    if int(tags.get("IBRION", -1)) in {5, 6, 7, 8}:
        return "frequency"
    if "MDALGO" in tags or (int(tags.get("IBRION", -1)) == 0 and int(tags.get("NSW", 0)) > 0):
        return "aimd"
    if int(tags.get("NSW", 0)) == 0:
        return "static"
    return "relax"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--max-depth", type=int, default=5)
    parser.add_argument("--write-records", action="store_true")
    parser.add_argument("--parameter-set", help="override one policy for every workflow")
    parser.add_argument("--workflow-policy-file", default=str(Path(__file__).with_name("workflow_parameter_sets.json")))
    parser.add_argument("--output", default="vasp_provenance_audit.json")
    args = parser.parse_args()
    root = Path(args.root).expanduser().resolve()
    policy_data = json.loads(Path(args.workflow_policy_file).read_text()) if args.workflow_policy_file else {}
    workflow_policies = policy_data.get("workflows", {})
    default_policy = policy_data.get("default")
    records = []
    for poscar in sorted(root.rglob("POSCAR")):
        directory = poscar.parent
        relative = directory.relative_to(root)
        if len(relative.parts) > args.max_depth:
            continue
        if any(part in {".git", "workflow_history", "archive", "failed_attempts"} for part in relative.parts):
            continue
        if not all((directory / name).is_file() for name in ("INCAR", "POTCAR", "KPOINTS")):
            continue
        workflow = relative.parts[0] if relative.parts else root.name
        stage = infer_stage(directory)
        policy_name = args.parameter_set or workflow_policies.get(workflow, default_policy)
        if policy_name == "observed":
            policy_name = None
        try:
            record = build_record(directory, workflow=workflow, stage=stage,
                                  parameter_set_name=policy_name)
            if args.write_records:
                write_record(record, directory / "calculation_provenance.json")
            records.append({
                "directory": str(relative), "workflow": workflow, "stage": stage,
                "valid": record["validation"]["valid"],
                "functional_family": record["method"]["functional_family"],
                "parameter_set": policy_name,
                "potcar_sha256": record["potcar"]["sha256"],
                "errors": record["validation"]["errors"],
                "warnings": record["validation"]["warnings"],
            })
        except Exception as exc:
            records.append({"directory": str(relative), "workflow": workflow, "stage": stage,
                            "valid": False, "errors": [f"audit exception: {type(exc).__name__}: {exc}"], "warnings": []})
    by_workflow = Counter(item["workflow"] for item in records)
    failed = [item for item in records if not item["valid"]]
    report = {
        "schema_version": 1, "created_utc": datetime.now(timezone.utc).isoformat(),
        "root": str(root), "max_depth": args.max_depth, "parameter_set_override": args.parameter_set,
        "workflow_policy_file": args.workflow_policy_file, "workflow_policies": workflow_policies,
        "calculation_count": len(records), "valid_count": len(records) - len(failed),
        "invalid_count": len(failed), "by_workflow": dict(sorted(by_workflow.items())),
        "records": records,
    }
    output = Path(args.output)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Audited {len(records)} VASP input sets: {len(records)-len(failed)} valid, {len(failed)} invalid; wrote {output}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
