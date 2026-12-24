#!/usr/bin/env bash
#SBATCH --job-name=mag-screen
#SBATCH --nodes=1
#SBATCH --time=04:00:00
#SBATCH --partition=short

# One Slurm array task = one magnetic-ordering candidate.
# submit_aimd.sh submits this as --array=0-(N-1); task k runs in
# $AIMD_ROOT/magnetic_screen/candidate_kk, which prepare-magnetism has already
# filled with INCAR / POSCAR / POTCAR / KPOINTS / candidate.json.
#
# select-magnetism (select_magnetism.slurm, dependency afterany) only counts a
# candidate when its directory holds exit_code == 0 plus OUTCAR / OSZICAR, so
# exit_code is written even when VASP fails (no `set -e`).

set -uo pipefail

ROOT=${AIMD_ROOT:?AIMD_ROOT is not set}
Q_INFINITE_ROOT=${Q_INFINITE_ROOT:-/path/to/Q_Infinite}
CONFIG=${AIMD_CONFIG:-$ROOT/workflow_config.json}
TASK_ID=${SLURM_ARRAY_TASK_ID:?This script must run as a Slurm array task}

if [[ -f "$Q_INFINITE_ROOT/common/vasp_audit.sh" ]]; then
    # shellcheck disable=SC1091
    source "$Q_INFINITE_ROOT/common/vasp_audit.sh"
fi

CANDIDATE_DIR="$ROOT/magnetic_screen/candidate_$(printf '%02d' "$TASK_ID")"
if [[ ! -d "$CANDIDATE_DIR" ]]; then
    echo "Candidate directory does not exist: $CANDIDATE_DIR" >&2
    exit 2
fi
cd "$CANDIDATE_DIR"

for required in INCAR POSCAR POTCAR KPOINTS; do
    if [[ ! -s "$required" ]]; then
        echo "Missing or empty $required in $CANDIDATE_DIR" >&2
        echo 2 > exit_code
        exit 2
    fi
done

# A rerun must not be mistaken for the previous attempt's result.
rm -f exit_code

if declare -F q_infinite_vasp_record >/dev/null; then
    q_infinite_vasp_record . AIMD auto || echo "VASP audit record failed (continuing)" >&2
fi

echo "Magnetic screening candidate $(basename "$CANDIDATE_DIR") on $(hostname), SLURM_NTASKS=${SLURM_NTASKS:-unset}"
"$ROOT/launch_vasp.sh" "$CONFIG" > vasp.out 2>&1
VASP_STATUS=$?

if declare -F q_infinite_vasp_record >/dev/null; then
    q_infinite_vasp_record . AIMD auto post || true
fi

echo "$VASP_STATUS" > exit_code
echo "VASP exit status: $VASP_STATUS"
exit "$VASP_STATUS"
