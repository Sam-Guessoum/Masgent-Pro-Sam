#!/usr/bin/env bash
#SBATCH --job-name=mag-select
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --time=00:20:00
#SBATCH --partition=short

set -euo pipefail
ROOT=${AIMD_ROOT:?AIMD_ROOT is not set}
CONFIG=${AIMD_CONFIG:-$ROOT/workflow_config.json}
python "$ROOT/prepare_aimd.py" select-magnetism --root "$ROOT" --config "$CONFIG"
python "$ROOT/prepare_aimd.py" initialize --root "$ROOT" --config "$CONFIG"
