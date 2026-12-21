#!/usr/bin/env python3
"""Record, validate, and compare VASP calculation provenance."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from vasp_provenance import build_record, compare, write_record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record", help="write canonical calculation_provenance.json")
    record.add_argument("directory")
    record.add_argument("--workflow")
    record.add_argument("--stage")
    record.add_argument("--parameter-set", help="optional named policy to enforce; omission records observed values without imposing one")
    record.add_argument("--mp-task-id")
    record.add_argument("--mp-parameters")
    record.add_argument("--output")
    record.add_argument("--strict", action="store_true", help="return nonzero when validation fails")
    comparison = sub.add_parser("compare", help="decide whether two energies use compatible VASP settings")
    comparison.add_argument("left")
    comparison.add_argument("right")
    comparison.add_argument("--output", default="energy_compatibility.json")
    args = parser.parse_args()
    if args.command == "record":
        result = build_record(args.directory, workflow=args.workflow, stage=args.stage,
                              parameter_set_name=args.parameter_set, mp_task_id=args.mp_task_id,
                              mp_parameters=args.mp_parameters)
        output = Path(args.output) if args.output else Path(args.directory) / "calculation_provenance.json"
        write_record(result, output)
        print(("PASS" if result["validation"]["valid"] else "FAIL") + f": wrote {output}")
        for kind in ("errors", "warnings"):
            for message in result["validation"][kind]:
                print(f"  {kind[:-1].upper()}: {message}")
        return 1 if args.strict and not result["validation"]["valid"] else 0
    result = compare(args.left, args.right)
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(("ENERGY_COMPARABLE" if result["energy_comparable"] else "NOT_COMPARABLE") + f": wrote {args.output}")
    for message in result["errors"]:
        print(f"  ERROR: {message}")
    for message in result["warnings"]:
        print(f"  WARNING: {message}")
    return 0 if result["energy_comparable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

