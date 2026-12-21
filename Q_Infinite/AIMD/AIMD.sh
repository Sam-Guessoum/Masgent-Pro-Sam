#!/usr/bin/env bash
# Compatibility entry point: run with `bash AIMD.sh` on the login node.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec bash "$ROOT/submit_aimd.sh" "$@"
