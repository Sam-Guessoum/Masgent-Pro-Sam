#!/usr/bin/env bash
#SBATCH --job-name=aimd
#SBATCH --nodes=1
#SBATCH --time=24:00:00
#SBATCH --partition=short
#SBATCH --requeue
#SBATCH --open-mode=append
#SBATCH --signal=B:USR1@1200

set -uo pipefail

ROOT=${AIMD_ROOT:?AIMD_ROOT is not set}
Q_INFINITE_ROOT=${Q_INFINITE_ROOT:-/path/to/Q_Infinite}
source "$Q_INFINITE_ROOT/common/vasp_audit.sh"
CONFIG=${AIMD_CONFIG:-$ROOT/workflow_config.json}
TASK_ID=${SLURM_ARRAY_TASK_ID:?This script must run as a Slurm array task}
TEMPERATURE=$(python -c '
import json, sys
temperatures = json.load(open(sys.argv[1]))["temperatures"]
task_id = int(sys.argv[2])
if task_id < 0 or task_id >= len(temperatures):
    raise SystemExit(f"SLURM_ARRAY_TASK_ID={task_id} is outside task list")
print(int(temperatures[task_id]))
' "$CONFIG" "$TASK_ID")
RUN_DIR="$ROOT/runs/T$(printf '%04d' "$TEMPERATURE")"

cd "$RUN_DIR"

on_walltime() {
    printf 'LSTOP = .TRUE.\n' > STOPCAR
    echo "Wall-time signal received; VASP will stop after the next ionic step." >&2
}
trap on_walltime USR1

python "$ROOT/prepare_aimd.py" prepare-segment \
    --config "$CONFIG" --run-dir "$RUN_DIR" --temperature "$TEMPERATURE"
PREPARE_STATUS=$?
if [[ $PREPARE_STATUS -eq 3 ]]; then
    exit 0
elif [[ $PREPARE_STATUS -ne 0 ]]; then
    exit "$PREPARE_STATUS"
fi

q_infinite_vasp_record . AIMD aimd

"$ROOT/launch_vasp.sh" "$CONFIG" > vasp.out 2>&1 &
VASP_PID=$!
# `wait` is interrupted when Bash receives USR1. Keep waiting after writing
# STOPCAR so archiving cannot race a still-running VASP process.
while true; do
    wait "$VASP_PID"
    WAIT_STATUS=$?
    if ! kill -0 "$VASP_PID" 2>/dev/null; then
        VASP_STATUS=$WAIT_STATUS
        break
    fi
done

{
    echo "=== finalize-segment start $(date -Is) job=$SLURM_JOB_ID vasp_exit=$VASP_STATUS"
    python "$ROOT/prepare_aimd.py" finalize-segment \
        --config "$CONFIG" --run-dir "$RUN_DIR" --temperature "$TEMPERATURE" \
        --vasp-exit-code "$VASP_STATUS"
    echo "=== finalize-segment exit=$? $(date -Is)"
} 2>&1 | tee -a "$RUN_DIR/finalize.log"
FINAL_STATUS=$(grep -o 'finalize-segment exit=[0-9]*' "$RUN_DIR/finalize.log" | tail -1 | cut -d= -f2)
FINAL_STATUS=${FINAL_STATUS:-1}
rm -f "$RUN_DIR/ACTIVE_JOB"
q_infinite_vasp_record . AIMD aimd post || true

if [[ $FINAL_STATUS -eq 10 || $FINAL_STATUS -eq 11 ]]; then
    if [[ $FINAL_STATUS -eq 11 ]]; then
        echo "Retrying transient failure for T=$TEMPERATURE K"
    else
        echo "Continuing incomplete trajectory for T=$TEMPERATURE K"
    fi
    echo "Requeueing Slurm job $SLURM_JOB_ID"
    # Requeue only THIS array task. The last task of an array keeps the array's
    # master job id, and `scontrol requeue <master id>` requeues the whole array,
    # killing every sibling still running before it can finalize.
    if [[ -n "${SLURM_ARRAY_JOB_ID:-}" && -n "${SLURM_ARRAY_TASK_ID:-}" ]]; then
        scontrol requeue "${SLURM_ARRAY_JOB_ID}_${SLURM_ARRAY_TASK_ID}"
    else
        scontrol requeue "$SLURM_JOB_ID"
    fi
    exit 0
fi
exit "$FINAL_STATUS"
