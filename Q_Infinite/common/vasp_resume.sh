#!/usr/bin/env bash
# Bounded EOS continuation helper. Source after active_cluster.env.

q_infinite_vasp_resume() {
    local stage=$1
    local script=$2
    local workflow=$3
    local maximum=${VASP_MAX_RETRIES:-3}
    local automatic=${VASP_AUTO_RESUBMIT:-1}
    local job_id

    exec 9>.vasp_resume.lock
    if ! flock -n 9; then
        echo "ERROR: another continuation handler holds .vasp_resume.lock" >&2
        return 1
    fi
    if ! python3 "$Q_INFINITE_ROOT/common/vasp_resume.py" "$stage" --directory . --max-retries "$maximum"; then
        echo "ERROR: $workflow continuation was not prepared" >&2
        return 1
    fi
    if [[ "$automatic" != "1" ]]; then
        echo "Continuation prepared but not submitted (VASP_AUTO_RESUBMIT=$automatic)"
        return 1
    fi
    job_id=$(sbatch --parsable "${SBATCH_EOS_ARGS[@]}" --job-name="resume-${workflow}-${stage}" "$script") || return 1
    python3 "$Q_INFINITE_ROOT/common/vasp_resume.py" mark-submitted --directory . --job-id "$job_id"
    echo "Submitted continuation job $job_id for $workflow $stage"
}
