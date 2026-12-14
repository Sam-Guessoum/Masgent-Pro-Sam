#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CONFIG=${AIMD_CONFIG:-$ROOT/workflow_config.json}
cd "$ROOT"

MODE=fresh
RESET_FAILURES=false
FORCE_FRESH=false
CLUSTER=${Q_INFINITE_CLUSTER:-}
while [[ $# -gt 0 ]]; do
    case "$1" in
        --resume) MODE=resume ;;
        --reset-failures) RESET_FAILURES=true ;;
        --force-fresh) FORCE_FRESH=true ;;
        --cluster) shift; CLUSTER=${1:?--cluster requires auto, wpi, or stampede3} ;;
        *) echo "Unknown option: $1 (usage: bash AIMD.sh [--resume [--reset-failures]] [--force-fresh])" >&2; exit 2 ;;
    esac
    shift
done
if [[ -n "$CLUSTER" ]]; then
    # Exported: ptcar_matpjct and the batch scripts locate common/ through it.
    export Q_INFINITE_ROOT=${Q_INFINITE_ROOT:-$(cd "$ROOT/.." && pwd)}
    eval "$(python3 "$Q_INFINITE_ROOT/common/cluster_profile_cli.py" "$CLUSTER" AIMD)"
fi
if [[ "$RESET_FAILURES" == true && "$MODE" != "resume" ]]; then
    echo "--reset-failures is only valid together with --resume" >&2
    exit 2
fi

LOCK_DIR="$ROOT/.submission.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "Another submission process holds $LOCK_DIR; refusing a duplicate submission." >&2
    exit 1
fi
printf '%s\n' "$$" > "$LOCK_DIR/owner_pid"
cleanup_lock() {
    rm -f "$LOCK_DIR/owner_pid"
    rmdir "$LOCK_DIR" 2>/dev/null || true
}
trap cleanup_lock EXIT

for command in python sbatch squeue; do
    command -v "$command" >/dev/null 2>&1 || { echo "Required command not found: $command" >&2; exit 1; }
done
[[ -x "$ROOT/launch_vasp.sh" ]] || chmod u+x "$ROOT/launch_vasp.sh"
python -c 'import numpy, matplotlib' >/dev/null 2>&1 || {
    echo "The cluster Python environment must provide numpy and matplotlib." >&2
    exit 1
}
[[ -s "$CONFIG" ]] || { echo "Missing or empty config: $CONFIG" >&2; exit 1; }
if [[ "$MODE" == "fresh" ]]; then
    for input in CONTCAR KPOINTS; do
        [[ -s "$ROOT/$input" ]] || { echo "Missing or empty input: $ROOT/$input" >&2; exit 1; }
    done
fi
python "$ROOT/prepare_aimd.py" environment-report --root "$ROOT" --config "$CONFIG"
NTASKS=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"]["ntasks"])' "$CONFIG")
EXCLUDE=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"].get("exclude", "").strip())' "$CONFIG")
SBATCH_RESOURCE_ARGS=()
ANALYSIS_RESOURCE_ARGS=()
if [[ -n "$CLUSTER" ]]; then
    NTASKS=$Q_INFINITE_NTASKS
    EXCLUDE=""
    [[ -n ${Q_INFINITE_PARTITION:-} ]] && SBATCH_RESOURCE_ARGS+=(--partition="$Q_INFINITE_PARTITION")
    [[ -n ${Q_INFINITE_NODES:-} ]] && SBATCH_RESOURCE_ARGS+=(--nodes="$Q_INFINITE_NODES")
    [[ -n ${Q_INFINITE_WALLTIME:-} ]] && SBATCH_RESOURCE_ARGS+=(--time="$Q_INFINITE_WALLTIME")
    [[ -n ${Q_INFINITE_MEM:-} ]] && SBATCH_RESOURCE_ARGS+=(--mem="$Q_INFINITE_MEM")
    [[ -n ${Q_INFINITE_CONSTRAINT:-} ]] && SBATCH_RESOURCE_ARGS+=(--constraint="$Q_INFINITE_CONSTRAINT")
    [[ -n ${Q_INFINITE_ACCOUNT:-} ]] && SBATCH_RESOURCE_ARGS+=(--account="$Q_INFINITE_ACCOUNT")
    eval "$(python3 "$Q_INFINITE_ROOT/common/cluster_profile_cli.py" "$CLUSTER" AIMD --stage utility)"
    [[ -n ${Q_INFINITE_PARTITION:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--partition="$Q_INFINITE_PARTITION")
    [[ -n ${Q_INFINITE_NODES:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--nodes="$Q_INFINITE_NODES")
    [[ -n ${Q_INFINITE_NTASKS:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--ntasks="$Q_INFINITE_NTASKS")
    [[ -n ${Q_INFINITE_WALLTIME:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--time="$Q_INFINITE_WALLTIME")
    [[ -n ${Q_INFINITE_MEM:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--mem="$Q_INFINITE_MEM")
    [[ -n ${Q_INFINITE_CONSTRAINT:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--constraint="$Q_INFINITE_CONSTRAINT")
    [[ -n ${Q_INFINITE_ACCOUNT:-} ]] && ANALYSIS_RESOURCE_ARGS+=(--account="$Q_INFINITE_ACCOUNT")
fi
if [[ -n "$EXCLUDE" ]]; then
    SBATCH_RESOURCE_ARGS+=(--exclude="$EXCLUDE")
    echo "Excluded Slurm nodes: $EXCLUDE"
fi

if [[ -s "$ROOT/submission.json" ]]; then
    mapfile -t PREVIOUS_JOBS < <(
        python -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("array_job_id", "")); print(d.get("analysis_job_id", ""))' \
            "$ROOT/submission.json"
    )
    for previous_job in "${PREVIOUS_JOBS[@]}"; do
        [[ -z "$previous_job" || "$previous_job" == "pending" ]] && continue
        if [[ -n "$(squeue -h -j "$previous_job" 2>/dev/null)" ]]; then
            echo "A previous workflow job ($previous_job) is still active; refusing duplicate submission." >&2
            exit 1
        fi
    done
fi

mkdir -p "$ROOT/runs"  # a missing folder makes find fail, and set -e would then exit silently
ORPHANS=$(find "$ROOT/runs" -mindepth 3 -maxdepth 3 -path '*/orphaned_attempts/*' -type d 2>/dev/null | sort)
if [[ -n "$ORPHANS" ]]; then
    echo "WARNING: unarchived attempts were left behind by killed jobs (trajectory data NOT yet in segments/):" >&2
    echo "$ORPHANS" | sed 's/^/    /' >&2
    echo "  Adopt one with: python $ROOT/adopt_orphan.py <run_dir> [attempt_name] [--dry-run]" >&2
    echo "  (or delete it if it is not needed)." >&2
fi

MAGNETISM_JOB=""
SETUP_JOB=""
if [[ "$MODE" == "resume" ]]; then
    echo "Resume mode: preserving Ycell, POTCAR, magnetic selection, run inputs, and archived segments."
    RESUME_ARGS=()
    if [[ "$RESET_FAILURES" == true ]]; then
        RESUME_ARGS+=(--reset-failures)
        echo "Manual failure reset requested; previous failure details will be retained in state history."
    fi
    ARRAY_SPEC=$(python "$ROOT/prepare_aimd.py" resume-plan --root "$ROOT" --config "$CONFIG" "${RESUME_ARGS[@]}")
    echo "Resume array specification: $ARRAY_SPEC (report: $ROOT/resume_report.json)"
else
    if [[ "$FORCE_FRESH" != true ]]; then
        EXISTING=$(python - "$ROOT" <<'PY'
import json, sys, pathlib
root = pathlib.Path(sys.argv[1]) / "runs"
hits = []
for state in sorted(root.glob("T*/state.json")):
    try:
        done = int(json.loads(state.read_text()).get("completed_steps", 0))
    except Exception:
        done = -1
    segs = [p for p in (state.parent / "segments").glob("*") if p.is_dir()]
    if done != 0 or segs:
        hits.append(f"{state.parent.name}: completed_steps={done}, archived_segments={len(segs)}")
print("\n".join(hits))
PY
)
        if [[ -n "$EXISTING" ]]; then
            echo "Refusing fresh submission: existing AIMD progress found under $ROOT/runs:" >&2
            echo "$EXISTING" >&2
            echo "Use 'bash AIMD.sh --resume' to continue, or '--force-fresh' to regenerate inputs anyway" >&2
            echo "(force-fresh overwrites POSCAR/INCAR/magnetic selection but keeps runs/*/segments)." >&2
            exit 1
        fi
    fi
    if [[ ! -x "$ROOT/Ycell" ]]; then
        chmod u+x "$ROOT/Ycell"
    fi
    BASE_ATOMS=$(python -c 'import sys; lines=open(sys.argv[1]).read().splitlines(); print(sum(map(int, lines[6].split())))' "$ROOT/CONTCAR")
    SUPERCELL_MULTIPLIER=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["supercell_atom_multiplier"])' "$CONFIG")
    SUPERCELL_TARGET=$((BASE_ATOMS * SUPERCELL_MULTIPLIER))
    echo "Ycell target: $BASE_ATOMS atoms x $SUPERCELL_MULTIPLIER = $SUPERCELL_TARGET atoms"
    "$ROOT/Ycell" -SN "$SUPERCELL_TARGET" < "$ROOT/CONTCAR" > "$ROOT/POSCAR"
    python "$ROOT/prepare_aimd.py" apply-defect --root "$ROOT" --config "$CONFIG"

    if [[ ! -s "$ROOT/POTCAR" ]]; then
        [[ -f "$ROOT/ptcar_matpjct" ]] || { echo "POTCAR missing and ptcar_matpjct is unavailable" >&2; exit 1; }
        bash "$ROOT/ptcar_matpjct"
    fi

    set +e
    MAGNETISM_OUTPUT=$(python "$ROOT/prepare_aimd.py" prepare-magnetism --root "$ROOT" --config "$CONFIG")
    MAGNETISM_STATUS=$?
    set -e
    if [[ $MAGNETISM_STATUS -eq 10 ]]; then
        CANDIDATE_COUNT=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["candidate_count"])' \
            "$ROOT/magnetic_screen/manifest.json")
        MAGNETISM_JOB=$(sbatch --parsable "${SBATCH_RESOURCE_ARGS[@]}" --array="0-$((CANDIDATE_COUNT - 1))" \
            --ntasks="$NTASKS" \
            --export="ALL,AIMD_ROOT=$ROOT,AIMD_CONFIG=$CONFIG" "$ROOT/magnetic_screen.slurm")
        MAGNETISM_JOB=${MAGNETISM_JOB%%;*}
        SETUP_JOB=$(sbatch --parsable "${SBATCH_RESOURCE_ARGS[@]}" --dependency="afterany:$MAGNETISM_JOB" \
            --export="ALL,AIMD_ROOT=$ROOT,AIMD_CONFIG=$CONFIG" "$ROOT/select_magnetism.slurm")
        SETUP_JOB=${SETUP_JOB%%;*}
        python "$ROOT/prepare_aimd.py" record-submission --root "$ROOT" --config "$CONFIG" \
            --array-job "$MAGNETISM_JOB" --analysis-job "$SETUP_JOB"
        echo "Magnetic screening array: $MAGNETISM_JOB; selection/setup: $SETUP_JOB"
    elif [[ $MAGNETISM_STATUS -eq 0 ]]; then
        python "$ROOT/prepare_aimd.py" initialize --root "$ROOT" --config "$CONFIG"
    else
        echo "$MAGNETISM_OUTPUT" >&2
        exit "$MAGNETISM_STATUS"
    fi
    TEMPERATURES=$(python "$ROOT/prepare_aimd.py" temperatures --config "$CONFIG")
    IFS=',' read -r -a TEMP_ARRAY <<< "$TEMPERATURES"
    ARRAY_SPEC="0-$((${#TEMP_ARRAY[@]} - 1))"
fi
SIGNAL_SECONDS=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"]["walltime_signal_seconds"])' "$CONFIG")

DEPENDENCY_ARGS=()
if [[ -n "$SETUP_JOB" ]]; then
    DEPENDENCY_ARGS+=(--dependency="afterok:$SETUP_JOB")
fi
if [[ "$ARRAY_SPEC" == "COMPLETE" ]]; then
    ANALYSIS_JOB=$(sbatch --parsable "${ANALYSIS_RESOURCE_ARGS[@]}" \
        --export="ALL,AIMD_ROOT=$ROOT,AIMD_CONFIG=$CONFIG" "$ROOT/analysis.slurm")
    ANALYSIS_JOB=${ANALYSIS_JOB%%;*}
    python "$ROOT/prepare_aimd.py" record-submission --root "$ROOT" --config "$CONFIG" \
        --array-job complete --analysis-job "$ANALYSIS_JOB"
    printf 'All AIMD temperatures are complete; no AIMD job was submitted.\nAnalysis job: %s\n' "$ANALYSIS_JOB"
    exit 0
fi
JOB_ID=$(sbatch --parsable "${SBATCH_RESOURCE_ARGS[@]}" "${DEPENDENCY_ARGS[@]}" --array="$ARRAY_SPEC" \
    --ntasks="$NTASKS" --signal="B:USR1@$SIGNAL_SECONDS" \
    --export="ALL,AIMD_ROOT=$ROOT,AIMD_CONFIG=$CONFIG" \
    "$ROOT/run_segment.slurm")
JOB_ID=${JOB_ID%%;*}
python "$ROOT/prepare_aimd.py" record-submission --root "$ROOT" --config "$CONFIG" \
    --array-job "$JOB_ID" --analysis-job pending
ANALYSIS_JOB=$(sbatch --parsable "${ANALYSIS_RESOURCE_ARGS[@]}" --dependency="afterany:$JOB_ID" \
    --export="ALL,AIMD_ROOT=$ROOT,AIMD_CONFIG=$CONFIG" "$ROOT/analysis.slurm")
ANALYSIS_JOB=${ANALYSIS_JOB%%;*}
python "$ROOT/prepare_aimd.py" record-submission --root "$ROOT" --config "$CONFIG" \
    --array-job "$JOB_ID" --analysis-job "$ANALYSIS_JOB"

printf 'Magnetic screening job: %s\nMagnetic setup job: %s\nAIMD array job: %s\nAnalysis job: %s\n' \
    "${MAGNETISM_JOB:-not-required}" "${SETUP_JOB:-not-required}" "$JOB_ID" "$ANALYSIS_JOB"
