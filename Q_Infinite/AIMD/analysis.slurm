#!/usr/bin/env bash
#SBATCH --job-name=aimd-analysis
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --time=01:00:00
#SBATCH --partition=short

set -euo pipefail
ROOT=${AIMD_ROOT:?AIMD_ROOT is not set}
CONFIG=${AIMD_CONFIG:-$ROOT/workflow_config.json}
cd "$ROOT"
python "$ROOT/AIMD.py" --config "$CONFIG" --root "$ROOT"
