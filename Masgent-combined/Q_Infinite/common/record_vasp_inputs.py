#!/usr/bin/env python3
"""Record a VASP calculation whose inputs/OUTCAR live in different directories."""
from __future__ import annotations
import argparse
import tempfile
from pathlib import Path
from vasp_provenance import build_record, write_record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--poscar", default="POSCAR")
    parser.add_argument("--incar", default="INCAR")
    parser.add_argument("--potcar", default="POTCAR")
    parser.add_argument("--kpoints", default="KPOINTS")
    parser.add_argument("--outcar")
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--parameter-set")
    parser.add_argument("--output", default="calculation_provenance.json")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    root = Path(args.directory).expanduser().resolve()
    sources = {
        "POSCAR": (root / args.poscar).resolve(), "INCAR": (root / args.incar).resolve(),
        "POTCAR": (root / args.potcar).resolve(), "KPOINTS": (root / args.kpoints).resolve(),
    }
    if args.outcar:
        sources["OUTCAR"] = (root / args.outcar).resolve()
    with tempfile.TemporaryDirectory(prefix="q_infinite-vasp-") as temporary:
        staging = Path(temporary)
        for name, source in sources.items():
            if source.is_file():
                (staging / name).symlink_to(source)
        record = build_record(staging, workflow=args.workflow, stage=args.stage,
                              parameter_set_name=args.parameter_set)
    record["directory"] = str(root)
    record["input_sources"] = {name: str(path) for name, path in sources.items()}
    output = root / args.output
    write_record(record, output)
    print(("PASS" if record["validation"]["valid"] else "FAIL") + f": wrote {output}")
    for error in record["validation"]["errors"]:
        print(f"  ERROR: {error}")
    return 1 if args.strict and not record["validation"]["valid"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
