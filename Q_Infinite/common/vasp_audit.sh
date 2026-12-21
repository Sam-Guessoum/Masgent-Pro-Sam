#!/usr/bin/env bash
# Source this file, then call q_infinite_vasp_record DIRECTORY WORKFLOW STAGE [post].
set -o pipefail

Q_INFINITE_ROOT=${Q_INFINITE_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
Q_INFINITE_VASP_CLI=${Q_INFINITE_VASP_CLI:-$Q_INFINITE_ROOT/common/vasp.py}
Q_INFINITE_VASP_WORKFLOW_POLICIES=${Q_INFINITE_VASP_WORKFLOW_POLICIES:-$Q_INFINITE_ROOT/common/workflow_parameter_sets.json}

q_infinite_vasp_record() {
    local directory=$1 workflow=$2 stage=$3 timing=${4:-pre}
    if [[ "$stage" == auto ]]; then
        if grep -Eiq "^[[:space:]]*NSW[[:space:]]*=[[:space:]]*0([[:space:]]|$)" "$directory/INCAR"; then
            stage=static
        else
            stage=relax
        fi
    fi

    local parameter_set
    if [[ ${Q_INFINITE_VASP_PARAMETER_SET+x} ]]; then
        parameter_set=$Q_INFINITE_VASP_PARAMETER_SET
    else
        parameter_set=$(python3 -c 'import json,sys; p=json.load(open(sys.argv[1])); print(p.get("workflows",{}).get(sys.argv[2],p.get("default","observed")))' "$Q_INFINITE_VASP_WORKFLOW_POLICIES" "$workflow")
    fi

    local args=(record "$directory" --workflow "$workflow" --stage "$stage" --strict)
    if [[ -n "$parameter_set" && "$parameter_set" != observed ]]; then
        args+=(--parameter-set "$parameter_set")
    fi
    python3 "$Q_INFINITE_VASP_CLI" "${args[@]}"

    if [[ "$timing" == post ]]; then
        local post_args=(record "$directory" --workflow "$workflow" --stage "$stage")
        if [[ -n "$parameter_set" && "$parameter_set" != observed ]]; then
            post_args+=(--parameter-set "$parameter_set")
        fi
        python3 "$Q_INFINITE_VASP_CLI" "${post_args[@]}"
    fi
}
