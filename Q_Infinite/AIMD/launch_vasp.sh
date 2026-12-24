#!/usr/bin/env bash
set -euo pipefail

CONFIG=${1:?Usage: launch_vasp.sh CONFIG}
VASP_COMMAND=${VASP_COMMAND:-$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["vasp_command"])' "$CONFIG")}
MPI_LAUNCHER=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"].get("mpi_launcher", "mpirun"))' "$CONFIG")
SRUN_MPI_TYPE=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"].get("srun_mpi_type", "pmix"))' "$CONFIG")
SHM_BASE=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["scheduler"].get("openmpi_shm_backing_directory", "/tmp"))' "$CONFIG")

export OMP_NUM_THREADS=${OMP_NUM_THREADS:-1}
export OMPI_MCA_btl_vader_backing_directory="$SHM_BASE"
export OMPI_MCA_btl_sm_backing_directory="$SHM_BASE"
if ! type module >/dev/null 2>&1; then case $- in *u*) set +u; source /etc/profile >/dev/null 2>&1 || true; set -u ;; *) source /etc/profile >/dev/null 2>&1 || true ;; esac; fi
if [[ -n ${Q_INFINITE_VASP_MODULE:-} ]]; then module load "$Q_INFINITE_VASP_MODULE"; fi

if [[ -n ${Q_INFINITE_CLUSTER:-} ]]; then
    # Keep the cluster's own srun first when the VASP module brings another Slurm version.
    exec bash -lc "${Q_INFINITE_SLURM_BIN:+PATH=$Q_INFINITE_SLURM_BIN:\$PATH; }$VASP_COMMAND"
fi

case "$MPI_LAUNCHER" in
    mpirun)
        command -v mpirun >/dev/null 2>&1 || {
            echo "mpi_launcher=mpirun, but mpirun is not available. Load the MPI/VASP module used to build vasp_std." >&2
            exit 127
        }
        exec mpirun -np "${SLURM_NTASKS:?SLURM_NTASKS is not set}" --bind-to core "$VASP_COMMAND"
        ;;
    srun)
        command -v srun >/dev/null 2>&1 || { echo "srun is unavailable" >&2; exit 127; }
        MPI_TYPES=$(srun --mpi=list 2>&1 || true)
        if [[ "$SRUN_MPI_TYPE" == "auto" ]]; then
            if grep -qw pmix_v3 <<< "$MPI_TYPES"; then
                SRUN_MPI_TYPE=pmix_v3
            elif grep -qw pmix_v4 <<< "$MPI_TYPES"; then
                SRUN_MPI_TYPE=pmix_v4
            elif grep -qw pmix <<< "$MPI_TYPES"; then
                SRUN_MPI_TYPE=pmix
            elif grep -qw pmi2 <<< "$MPI_TYPES"; then
                SRUN_MPI_TYPE=pmi2
            else
                echo "Neither pmix nor pmi2 is available from 'srun --mpi=list':" >&2
                echo "$MPI_TYPES" >&2
                exit 2
            fi
            echo "Auto-selected srun MPI type: $SRUN_MPI_TYPE" >&2
        elif ! grep -qw "$SRUN_MPI_TYPE" <<< "$MPI_TYPES"; then
            echo "Configured srun MPI type '$SRUN_MPI_TYPE' is unavailable:" >&2
            echo "$MPI_TYPES" >&2
            exit 2
        fi
        echo "Launching with srun --mpi=$SRUN_MPI_TYPE" >&2
        : "${SLURM_NTASKS:?SLURM_NTASKS is not set}"
        exec srun --mpi="$SRUN_MPI_TYPE" "$VASP_COMMAND"
        ;;
    *)
        echo "Unsupported scheduler.mpi_launcher=$MPI_LAUNCHER; use mpirun or srun." >&2
        exit 2
        ;;
esac
