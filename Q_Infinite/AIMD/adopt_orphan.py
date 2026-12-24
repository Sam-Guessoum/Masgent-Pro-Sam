#!/usr/bin/env python3
"""Adopt an orphaned attempt (output left behind when a job was killed before finalize)
as the next archived segment.

usage: python adopt_orphan.py runs/T1000 [attempt_dir_name] [--dry-run]
Checks: no other live job holds the run dir, orphan XDATCAR frames == OSZICAR steps,
boundary continuity with the previous segment, step budget. Then archives atomically,
updates POSCAR/state.json exactly like finalize-segment would.
"""
from __future__ import annotations
import argparse, json, re, shutil, sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_aimd as P
from merge_xdatcar import compatible, merge_xdatcar_files, read_xdatcar


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("attempt", nargs="?")
    ap.add_argument("--config", type=Path, default=Path(__file__).resolve().parent / "workflow_config.json")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    run = a.run_dir.resolve()
    config = json.loads(a.config.read_text())
    target = int(config["target_steps"])
    root = run / "orphaned_attempts"
    names = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []
    if a.attempt is None:
        if len(names) != 1:
            print(f"Specify one attempt; found: {names}", file=sys.stderr); return 2
        a.attempt = names[0]
    orphan = root / a.attempt
    if not (orphan / "XDATCAR").is_file():
        print(f"{orphan}/XDATCAR missing", file=sys.stderr); return 2
    holder = P.other_active_job(run)
    if holder:
        print(f"Run dir is held by live job {holder}; stop it first.", file=sys.stderr); return 2

    state = json.loads((run / "state.json").read_text())
    segs = sorted((run / "segments").glob("[0-9][0-9][0-9][0-9]"))
    number = len(segs) + 1
    if int(state["next_segment"]) != number or int(state["completed_steps"]) != sum(
            len(read_xdatcar(s / "XDATCAR").frames) for s in segs):
        print("state.json disagrees with archived segments; run resume-plan first.", file=sys.stderr); return 2

    traj = read_xdatcar(orphan / "XDATCAR")
    n = len(traj.frames)
    steps = sum(1 for l in (orphan / "OSZICAR").read_text().splitlines() if re.match(r"\s*\d+\s+T=", l)) \
        if (orphan / "OSZICAR").is_file() else None
    if n == 0 or (steps is not None and steps != n):
        print(f"Frame mismatch: XDATCAR={n}, OSZICAR={steps}", file=sys.stderr); return 2
    if not (orphan / "CONTCAR").is_file() or (orphan / "CONTCAR").stat().st_size == 0:
        print("CONTCAR missing: cannot restart from this attempt", file=sys.stderr); return 2
    if int(state["completed_steps"]) + n > target:
        print(f"{n} frames would exceed target {target}", file=sys.stderr); return 2
    jump = None
    if segs:
        prev = read_xdatcar(segs[-1] / "XDATCAR")
        compatible(prev, traj, orphan / "XDATCAR")
        d = traj.frames[0] - prev.frames[-1]
        if traj.coordinate_type.lower() == "direct":
            d -= np.rint(d); d = d @ traj.lattice
        jump = float(np.max(np.sqrt((d * d).sum(axis=1))))
        limit = float(config["reliability"]["maximum_single_step_displacement_A"])
        if jump > limit:
            print(f"Boundary displacement {jump:.3f} A > {limit:.3f} A: not continuous", file=sys.stderr); return 2
    print(f"{run.name}: adopting {a.attempt} as segment {number:04d}: {n} frames"
          + (f", boundary jump {jump:.3f} A" if jump is not None else ""))
    if a.dry_run:
        return 0

    quality = {"status": "PASS", "exit_reason": "adopted_orphan", "retryable": False,
               "complete_frames": n, "issues": [], "source": a.attempt}
    dest = run / "segments" / f"{number:04d}"
    tmp = run / f".adopt_tmp_{number:04d}"
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(orphan, tmp)
    traj.write(tmp / "XDATCAR")
    (tmp / "quality.json").write_text(json.dumps(quality, indent=2) + "\n")
    tmp.rename(dest)
    files = sorted((run / "segments").glob("*/XDATCAR"))
    merge_xdatcar_files(run / f"{P.MERGED_XDATCAR}.tmp", files)
    (run / f"{P.MERGED_XDATCAR}.tmp").replace(run / P.MERGED_XDATCAR)
    shutil.copy2(dest / "CONTCAR", run / "POSCAR")
    state.update(completed_steps=int(state["completed_steps"]) + n, next_segment=number + 1,
                 last_segment_frames=n, consecutive_failures=0, last_exit_reason="adopted_orphan",
                 last_quality="PASS", status="complete" if int(state["completed_steps"]) + n == target else "ready")
    state.pop("error", None)
    P.write_state(run, state)
    print(f"Done. Orphan {orphan} can now be deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
