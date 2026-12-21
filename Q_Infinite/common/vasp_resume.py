#!/usr/bin/env python3
"""Prepare a bounded, auditable VASP continuation after convergence failure."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path


class ResumeError(RuntimeError):
    pass


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _usable(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _input_fingerprint(directory: Path) -> dict[str, str | None]:
    """Inputs that must remain compatible with a saved electronic state."""
    return {name: _sha256(directory / name) for name in ("POTCAR", "KPOINTS")}


def _restart_manifest(directory: Path, source: str) -> dict:
    return {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "restart_source": source,
        "input_fingerprint": _input_fingerprint(directory),
        "wavecar_sha256": _sha256(directory / "WAVECAR"),
        "chgcar_sha256": _sha256(directory / "CHGCAR"),
    }


def _set_incar(path: Path, updates: dict[str, str | int]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    pending = {key.upper(): str(value) for key, value in updates.items()}
    output: list[str] = []
    for line in lines:
        match = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*=", line)
        key = match.group(1).upper() if match else None
        if key in pending:
            output.append(f"{key} = {pending.pop(key)}")
        else:
            output.append(line)
    output.extend(f"{key} = {value}" for key, value in pending.items())
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix="INCAR.resume.", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write("\n".join(output) + "\n")
    os.replace(temporary, path)


def prepare_static_transition(directory: Path) -> dict:
    """Prepare relax-to-static transfer: reuse CHGCAR, never a WAVECAR across k meshes."""
    directory = directory.resolve()
    incar = directory / "INCAR"
    if not incar.is_file():
        raise ResumeError("INCAR is missing")
    if _usable(directory / "CHGCAR"):
        restart = {"ISTART": 0, "ICHARG": 1}
        source = "CHGCAR"
    else:
        restart = {"ISTART": 0, "ICHARG": 2}
        source = "atomic"
    _set_incar(incar, restart)
    manifest = _restart_manifest(directory, source)
    (directory / "restart_provenance.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    record = {
        "schema_version": 1,
        "prepared_utc": datetime.now(timezone.utc).isoformat(),
        "transition": "relax-to-static",
        "restart_source": source,
        "ISTART": restart["ISTART"],
        "ICHARG": restart["ICHARG"],
        "potcar_sha256": manifest["input_fingerprint"]["POTCAR"],
        "static_kpoints_sha256": manifest["input_fingerprint"]["KPOINTS"],
        "chgcar_sha256": manifest["chgcar_sha256"],
    }
    (directory / "stage_transition.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    return record


def prepare(directory: Path, stage: str, max_retries: int) -> dict:
    directory = directory.resolve()
    state_path = directory / "resume_state.json"
    state = json.loads(state_path.read_text()) if state_path.is_file() else {"attempts": []}
    attempts = state.setdefault("attempts", [])
    if len(attempts) >= max_retries:
        raise ResumeError(f"maximum continuation count reached ({len(attempts)}/{max_retries})")
    incar = directory / "INCAR"
    if not incar.is_file():
        raise ResumeError("INCAR is missing")
    source = None
    if stage == "relax":
        contcar = directory / "CONTCAR"
        if _usable(contcar):
            source = _sha256(contcar)
            shutil.copy2(contcar, directory / "POSCAR")
        elif not _usable(directory / "POSCAR"):
            raise ResumeError("relax continuation requires a non-empty CONTCAR or POSCAR")
    wavecar = directory / "WAVECAR"
    chgcar = directory / "CHGCAR"
    if _usable(wavecar):
        restart = {"ISTART": 1, "ICHARG": 0}
        restart_source = "WAVECAR"
    elif _usable(chgcar):
        restart = {"ISTART": 0, "ICHARG": 1}
        restart_source = "CHGCAR"
    else:
        restart = {"ISTART": 0, "ICHARG": 2}
        restart_source = "atomic"
    _set_incar(incar, restart)
    manifest = _restart_manifest(directory, restart_source)
    (directory / "restart_provenance.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    record = {
        "attempt": len(attempts) + 1,
        "prepared_utc": datetime.now(timezone.utc).isoformat(),
        "stage": stage,
        "restart_source": restart_source,
        "ISTART": restart["ISTART"],
        "ICHARG": restart["ICHARG"],
        "poscar_from_contcar_sha256": source,
        "wavecar_sha256": _sha256(wavecar),
        "chgcar_sha256": _sha256(chgcar),
        "restart_provenance": "restart_provenance.json",
        "source_slurm_job_id": os.environ.get("SLURM_JOB_ID"),
        "submitted_job_id": None,
    }
    attempts.append(record)
    state.update({"schema_version": 1, "max_retries": max_retries, "last": record})
    state_path.write_text(json.dumps(state, indent=2) + "\n")
    return record


def validate_restart(directory: Path) -> dict:
    """Allow restart files only when their recorded inputs and contents still match."""
    directory = directory.resolve()
    incar = directory / "INCAR"
    manifest_path = directory / "restart_provenance.json"
    text = incar.read_text(encoding="utf-8", errors="replace") if incar.is_file() else ""
    restart_requested = bool(re.search(r"^\s*ISTART\s*=\s*[1-9]", text, re.MULTILINE) or re.search(r"^\s*ICHARG\s*=\s*(0|1|10|11)\b", text, re.MULTILINE))
    reasons = []
    manifest = None
    if restart_requested:
        if not manifest_path.is_file():
            reasons.append("restart provenance is missing")
        else:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                reasons.append(f"restart provenance is unreadable: {exc}")
        if manifest:
            recorded = manifest.get("input_fingerprint", {})
            current = _input_fingerprint(directory)
            source = manifest.get("restart_source")
            required_inputs = ("POTCAR", "KPOINTS") if source == "WAVECAR" else ("POTCAR",)
            for name in required_inputs:
                if not recorded.get(name) or recorded.get(name) != current.get(name):
                    reasons.append(f"{name} differs from the saved restart provenance")
            if source == "WAVECAR" and manifest.get("wavecar_sha256") != _sha256(directory / "WAVECAR"):
                reasons.append("WAVECAR is missing or its SHA256 changed")
            if source == "CHGCAR" and manifest.get("chgcar_sha256") != _sha256(directory / "CHGCAR"):
                reasons.append("CHGCAR is missing or its SHA256 changed")
    action = "restart" if restart_requested and not reasons else "atomic" if restart_requested else "none"
    if restart_requested and reasons:
        _set_incar(incar, {"ISTART": 0, "ICHARG": 2})
    report = {
        "schema_version": 1,
        "validated_utc": datetime.now(timezone.utc).isoformat(),
        "restart_requested": restart_requested,
        "action": action,
        "compatible": not reasons,
        "reasons": reasons,
    }
    (directory / "restart_validation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def mark_submitted(directory: Path, job_id: str) -> None:
    state_path = directory.resolve() / "resume_state.json"
    if not state_path.is_file():
        raise ResumeError("resume_state.json is missing")
    state = json.loads(state_path.read_text())
    if not state.get("attempts"):
        raise ResumeError("resume state has no prepared attempt")
    state["attempts"][-1]["submitted_job_id"] = job_id
    state["last"] = state["attempts"][-1]
    state_path.write_text(json.dumps(state, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("relax", "static", "stage-static", "validate-restart", "mark-submitted"))
    parser.add_argument("--directory", default=".")
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--job-id")
    args = parser.parse_args()
    try:
        if args.stage == "stage-static":
            result = prepare_static_transition(Path(args.directory))
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.stage == "validate-restart":
            result = validate_restart(Path(args.directory))
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.stage == "mark-submitted":
            if not args.job_id:
                raise ResumeError("--job-id is required for mark-submitted")
            mark_submitted(Path(args.directory), args.job_id)
            print(f"Recorded continuation job {args.job_id}")
            return 0
        result = prepare(Path(args.directory), args.stage, args.max_retries)
    except (OSError, ValueError, json.JSONDecodeError, ResumeError) as exc:
        parser.exit(2, f"ERROR: continuation not prepared: {exc}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
