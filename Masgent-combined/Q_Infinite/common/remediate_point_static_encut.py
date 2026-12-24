#!/usr/bin/env python3
"""Recoverably replace historical defect statics that omitted ENCUT=520."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "common" / "vasp_provenance_audit_stagefixed_20260824.json"
MANIFEST = ROOT / "common" / "p0_point_static_manifest.json"
ARCHIVE_NAME = "p0_missing_static_encut_20260824"
FINAL_FILES = (
    "POSCAR", "INCAR", "OUTCAR", "CONTCAR", "OSZICAR", "vasprun.xml",
    "DOSCAR", "CHGCAR", "LOCPOT", "AECCAR0", "AECCAR1", "AECCAR2",
    "WAVECAR", "EIGENVAL", "IBZKPT", "PCDAT", "PROCAR", "REPORT",
    "XDATCAR", "OUTCAR_static", "CONTCAR_static", "OSZICAR_static",
    "DOSCAR_static", "vasprun_static.xml", "calculation_provenance.json",
    "final_static_validation.json", "electronic_integration.json",
    "magnetic_ground_state.json", "P0_STATIC_CONVERGED",
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def targets() -> list[Path]:
    data = json.loads(AUDIT.read_text())
    result = []
    for record in data["records"]:
        errors = record.get("errors", [])
        if (record.get("workflow") == "Point_defect" and not record.get("valid")
                and errors and all("ENCUT" in item for item in errors)):
            directory = (ROOT / record["directory"]).resolve()
            expected = (ROOT / "Point_defect" / "Defect_calc_WPI" / "generated_campaign").resolve()
            if expected not in directory.parents:
                raise RuntimeError(f"refusing out-of-scope target: {directory}")
            result.append(directory)
    if len(result) != 33:
        raise RuntimeError(f"expected exactly 33 audited legacy defect statics, found {len(result)}")
    return result


def prepare() -> None:
    if MANIFEST.exists():
        raise RuntimeError(f"manifest already exists: {MANIFEST}")
    job_source = ROOT / "Point_defect" / "automation" / "p0_static_only.sh"
    final_static = ROOT / "Point_defect" / "automation" / "final_static.py"
    records = []
    for directory in targets():
        archive = directory / "archive" / ARCHIVE_NAME
        if archive.exists():
            raise RuntimeError(f"archive already exists: {archive}")
        required = ("INCAR", "CONTCAR_relax", "OUTCAR_relax", "POTCAR", "KPOINTS",
                    "defect_settings.env", "auto_resources.py")
        missing = [name for name in required if not (directory / name).is_file()]
        if missing:
            raise RuntimeError(f"missing prerequisites in {directory}: {missing}")
        archive.mkdir(parents=True)
        for name in FINAL_FILES:
            source = directory / name
            if source.exists():
                shutil.move(str(source), archive / name)
        shutil.copy2(archive / "INCAR", directory / "INCAR")
        shutil.copy2(directory / "CONTCAR_relax", directory / "POSCAR")
        shutil.copy2(job_source, directory / "p0_static_only.sh")
        subprocess.run([
            "python3", str(final_static), "apply", "--incar", "INCAR",
            "--role", "defect", "--encut", "520", "--ismear", "-5", "--sigma", "0.05",
        ], cwd=directory, check=True)
        subprocess.run([
            "python3", str(ROOT / "common" / "vasp.py"), "record", ".",
            "--workflow", "Point_defect", "--stage", "static",
            "--parameter-set", "mp_compat_pbe_u_2026", "--strict",
        ], cwd=directory, check=True)
        record = {
            "directory": str(directory), "archive": str(archive),
            "reason": "historical final-static INCAR omitted explicit ENCUT; bulk reference uses 520 eV",
            "scope": "static only; CONTCAR_relax and relaxation outputs preserved",
            "prepared_utc": now(), "status": "prepared", "job_id": None,
        }
        write_json(directory / "P0_REMEDIATION_STATIC.json", record)
        records.append(record)
    write_json(MANIFEST, {"schema_version": 1, "updated_utc": now(), "records": records})
    print(f"prepared {len(records)} static-only remediations; wrote {MANIFEST}")


def submit() -> None:
    payload = json.loads(MANIFEST.read_text())
    active = set(subprocess.run(
        ["squeue", "-u", os.environ.get("USER", ""), "-h", "-o", "%Z"],
        text=True, capture_output=True, check=True,
    ).stdout.splitlines())
    for index, record in enumerate(payload["records"], 1):
        if record["status"] != "prepared":
            continue
        directory = Path(record["directory"])
        if str(directory) in active:
            raise RuntimeError(f"active job already exists: {directory}")
        result = subprocess.run([
            "sbatch", "--parsable", "--nodes", "1", "--ntasks", "48",
            "--partition", "short", "--time", "24:00:00",
            "--exclude", "compute-2-[01-09],gpu-4-[11-15],aswin-[02-08]",
            "--job-name", f"P0D_{index:02d}_{directory.parent.name[:10]}",
            "p0_static_only.sh",
        ], cwd=directory, text=True, capture_output=True, check=True)
        record["job_id"] = result.stdout.strip().split(";")[0]
        record["status"] = "submitted"
        record["submitted_utc"] = now()
        write_json(directory / "P0_REMEDIATION_STATIC.json", record)
        payload["updated_utc"] = now()
        write_json(MANIFEST, payload)
        print(f"submitted {record['job_id']} {directory}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "submit"))
    action = parser.parse_args().action
    prepare() if action == "prepare" else submit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
