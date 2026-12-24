#!/usr/bin/env python3
"""Recoverably prepare and submit the 2026-08-24 P0 provenance remediations."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAMP = "20260824"
MANIFEST = ROOT / "common" / "p0_remediation_manifest.json"

EOS_TARGETS = (
    ("La0.2Sr0.2Gd0.2Nd0.2Sm0.2Co0.2Fe0.8O3", "0.95"),
    ("La0.2Sr0.2Gd0.2Nd0.2Sm0.2Co0.2Fe0.8O3", "1.00"),
    ("La0.2Sr0.2Gd0.2Nd0.2Sm0.2Co0.2Fe0.8O3", "1.15"),
    ("La0.2Sr0.2Gd0.2Y0.2Nd0.2Co0.2Fe0.8O3", "1.00"),
    ("La0.2Sr0.2Gd0.2Y0.2Nd0.2Co0.2Fe0.8O3", "1.15"),
    ("La0.2Sr0.2Gd0.2Y0.2Nd0.2Co0.2Fe0.8O3", "1.20"),
    ("La0.2Sr0.2Gd0.2Y0.2Sm0.2Co0.2Fe0.8O3", "0.90"),
    ("La0.2Sr0.2Gd0.2Y0.2Sm0.2Co0.2Fe0.8O3", "1.10"),
    ("La0.2Sr0.2Pr0.2Gd0.2Y0.2Co0.2Fe0.8O3", "0.90"),
    ("La0.2Sr0.2Pr0.2Gd0.2Y0.2Co0.2Fe0.8O3", "1.10"),
)

POINT_TARGETS = (
    "phase_calculations/Fe/mp-1271068",
    "phase_calculations/Fe/mp-13",
    "phase_calculations/La/mp-156",
    "phase_calculations/La/mp-26",
)

EOS_TEMPLATE_FILES = (
    "runjob.sh", "ptcar_matpjct", "generate_incar.py", "generate_kpoints.py",
    "tune_vasp_parallel.py", "preflight_vasp.py", "validate_vasp_convergence.py",
)

POINT_KEEP = {
    "POSCAR.input", "POTCAR", "KPOINTS", "KPOINTS_bulk_nsf.py", "INCAR.common",
    "phase_settings.env", "ptcar_matpjct", "auto_resources.py", "magnetism.py",
    "magnetism_settings.json", "elements.txt", "kpoints_metadata.json",
    "kpoints_settings.json", "archive",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def write_manifest(records: list[dict]) -> None:
    payload = {"schema_version": 1, "updated_utc": now(), "records": records}
    temporary = MANIFEST.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n")
    temporary.replace(MANIFEST)


def archive_derived(parent: Path) -> None:
    destination = parent / "archive" / f"p0_repeated_potcar_{STAMP}" / "derived_before_repair"
    destination.mkdir(parents=True, exist_ok=True)
    for pattern in ("curvefit*.txt", "F_S_E*", "data.in", "fvib*", "vdos*"):
        for source in parent.glob(pattern):
            target = destination / source.name
            if source.is_file() and not target.exists():
                shutil.move(str(source), target)


def check_prerequisites() -> None:
    for material, scale in EOS_TARGETS:
        parent = ROOT / "Reaction_stability" / material
        calc = parent / f"V{scale}"
        archive = parent / "archive" / f"p0_repeated_potcar_{STAMP}" / f"V{scale}"
        required = [parent / "POSCAR.template", parent / "active_cluster.env", parent / "vasp_settings.json", calc / "POTCAR"]
        if not calc.is_dir() or archive.exists() or any(not path.is_file() for path in required):
            raise RuntimeError(f"EOS prerequisite failed for {calc}; archive={archive.exists()}; missing={[str(p) for p in required if not p.is_file()]}")
    for relative in POINT_TARGETS:
        calc = ROOT / "Point_defect" / relative
        archive = calc / "archive" / f"p0_missing_lasph_{STAMP}"
        required = [calc / "POSCAR.input", calc / "POTCAR", calc / "KPOINTS", calc / "INCAR.common", calc / "phase_settings.env"]
        if not calc.is_dir() or archive.exists() or any(not path.is_file() for path in required):
            raise RuntimeError(f"Point prerequisite failed for {calc}; archive={archive.exists()}; missing={[str(p) for p in required if not p.is_file()]}")


def prepare_eos() -> list[dict]:
    records = []
    handled_parents: set[Path] = set()
    template_root = ROOT / "EOS_temperature"
    for material, scale in EOS_TARGETS:
        parent = ROOT / "Reaction_stability" / material
        calc = parent / f"V{scale}"
        archive = parent / "archive" / f"p0_repeated_potcar_{STAMP}" / f"V{scale}"
        if parent not in handled_parents:
            archive_derived(parent)
            handled_parents.add(parent)
        if archive.exists():
            raise RuntimeError(f"archive already exists; refusing a second preparation: {archive}")
        if not calc.is_dir():
            raise FileNotFoundError(calc)
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(calc), archive)
        calc.mkdir()

        for name in EOS_TEMPLATE_FILES:
            shutil.copy2(template_root / name, calc / name)
        for name in ("active_cluster.env", "vasp_settings.json", "equilibrium_volume_estimate.json"):
            shutil.copy2(parent / name, calc / name)

        lines = (parent / "POSCAR.template").read_text().splitlines()
        if len(lines) < 8:
            raise ValueError(f"invalid POSCAR.template: {parent}")
        lines[1] = scale
        (calc / "POSCAR").write_text("\n".join(lines) + "\n")
        run([sys.executable, "generate_incar.py", "POSCAR", "--calculation", "eos", "--output", "INCAR"], calc)
        run([sys.executable, "generate_kpoints.py", "POSCAR", "--stage", "relax"], calc)
        run(["bash", "ptcar_matpjct"], calc)
        run([sys.executable, str(ROOT / "common" / "vasp.py"), "record", ".",
             "--workflow", "Reaction_stability", "--stage", "relax",
             "--parameter-set", "mp_compat_pbe_u_2026", "--strict"], calc)
        repair = {
            "reason": "historical POTCAR contained repeated complete dataset sequences",
            "prepared_utc": now(), "archive": str(archive), "source_structure": str(parent / "POSCAR.template"),
            "scale": scale, "status": "prepared", "job_id": None,
        }
        (calc / "P0_REMEDIATION.json").write_text(json.dumps(repair, indent=2) + "\n")
        records.append({"kind": "eos", "directory": str(calc), **repair})
    return records


def prepare_point() -> list[dict]:
    records = []
    source_root = ROOT / "Point_defect" / "automation"
    for relative in POINT_TARGETS:
        calc = ROOT / "Point_defect" / relative
        archive = calc / "archive" / f"p0_missing_lasph_{STAMP}"
        if archive.exists():
            raise RuntimeError(f"archive already exists; refusing a second preparation: {archive}")
        archive.mkdir(parents=True)
        for source in list(calc.iterdir()):
            if source.name not in POINT_KEEP:
                shutil.move(str(source), archive / source.name)
        shutil.copy2(calc / "POSCAR.input", calc / "POSCAR")
        for name in ("phase_job.sh", "auto_resources.py", "magnetism.py"):
            shutil.copy2(source_root / name, calc / name)
        incar = calc / "INCAR.common"
        lines = [line for line in incar.read_text().splitlines() if not line.strip().upper().startswith("LASPH")]
        lines.append("LASPH=.TRUE.")
        incar.write_text("\n".join(lines) + "\n")
        repair = {
            "reason": "historical elemental-reference input omitted LASPH",
            "prepared_utc": now(), "archive": str(archive), "source_structure": str(calc / "POSCAR.input"),
            "status": "prepared", "job_id": None,
        }
        (calc / "P0_REMEDIATION.json").write_text(json.dumps(repair, indent=2) + "\n")
        records.append({"kind": "point_phase", "directory": str(calc), **repair})
    return records


def submit() -> None:
    payload = json.loads(MANIFEST.read_text())
    active_directories = subprocess.run(
        ["squeue", "-u", os.environ.get("USER", ""), "-h", "-o", "%Z"],
        text=True, capture_output=True, check=True,
    ).stdout.splitlines()
    active = {str(Path(item).resolve()) for item in active_directories if item.strip()}
    for record in payload["records"]:
        calc = Path(record["directory"])
        if record["status"] != "prepared":
            continue
        if str(calc.resolve()) in active:
            raise RuntimeError(f"active Slurm job already exists in {calc}")
        if record["kind"] == "eos":
            command = 'source active_cluster.env; sbatch --parsable "${SBATCH_EOS_ARGS[@]}" --job-name="P0_' + calc.parent.name[:18] + '_' + calc.name + '" runjob.sh'
            result = subprocess.run(["bash", "-c", command], cwd=calc, text=True, capture_output=True, check=True)
        else:
            result = subprocess.run([
                "sbatch", "--parsable", "--nodes", "1", "--ntasks", "48", "--partition", "short",
                "--time", "24:00:00", "--exclude", "compute-2-[01-09],gpu-4-[11-15],aswin-[02-08]",
                "--job-name", f"P0_{calc.parent.name}_{calc.name}", "phase_job.sh",
            ], cwd=calc, text=True, capture_output=True, check=True)
        record["job_id"] = result.stdout.strip().split(";")[0]
        record["status"] = "submitted"
        record["submitted_utc"] = now()
        write_manifest(payload["records"])
        repair_file = calc / "P0_REMEDIATION.json"
        repair = json.loads(repair_file.read_text())
        repair.update(job_id=record["job_id"], status="submitted", submitted_utc=record["submitted_utc"])
        repair_file.write_text(json.dumps(repair, indent=2) + "\n")
        print(f"submitted {record['job_id']} {calc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "submit"))
    args = parser.parse_args()
    if args.action == "prepare":
        if MANIFEST.exists():
            raise RuntimeError(f"manifest already exists; refusing a second preparation: {MANIFEST}")
        check_prerequisites()
        records = prepare_eos() + prepare_point()
        write_manifest(records)
        print(f"prepared {len(records)} remediations; wrote {MANIFEST}")
    else:
        submit()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2)
