#!/bin/bash
#SBATCH --job-name=dos-band
#SBATCH --partition=short
#SBATCH --nodes=1
#SBATCH --ntasks=48
#SBATCH --time=24:00:00
#SBATCH --output=slurm-dos-band-%j.out

# Masgent DOS & band structure workflow, run as one job (stages in the order of the Q_Infinite DOS_Band pipeline):
#   magnetic screening (FM/AFM candidates) or nonmagnetic electronic probe -> metal/non-metal classification
#   -> relaxation (bulk_robust: 00_pre_scf, 00_volume ISIF=7, 00_ions ISIF=2, 01_relax ISIF=3; direct: 01_relax)
#   -> 02_scf -> 03_dos -> 04_band -> band_dos_elements.png -> 05_btp2 (BoltzTraP2 transport)
# A stage whose VASP run already finished with electronic convergence is not run again: resubmit after a failure.
# Environment: VASP_COMMAND (default: vasp_command in workflow_settings.json), PYTHON (default python3),
#   STATIC_MODE=normal|stabilize|finalize, PIPELINE_STOP_AFTER=01_relax|02_scf|03_dos|04_band,
#   STAGE_ONLY=btp2 (transport only), RELAX_RESTART=1 (direct mode: continue 01_relax from its CONTCAR).
# Needs pymatgen in the Python environment; seekpath for the SeeK-path band path; BoltzTraP2 (btp2) for transport.
set -euo pipefail
root=${SLURM_SUBMIT_DIR:-$(cd "$(dirname "$0")" && pwd)}
root=$(cd "$root" && pwd)
cd "$root"
PY=${PYTHON:-python3}
helper() { "$PY" "$root/masgent_dos_band.py" "$@"; }
setting() { helper get "$@"; }
VASP_COMMAND=${VASP_COMMAND:-$(setting vasp_command)}

# VASP cannot read Windows line endings (inputs written on Windows).
find . -maxdepth 3 -type f \( -name INCAR -o -name KPOINTS -o -name POSCAR -o -name POTCAR -o -name 'POSCAR.*' -o -name '*.json' \) -exec sed -i 's/\r$//' {} +
[[ -s POTCAR ]] || { echo "POTCAR is missing: build it from the labels in POTCAR.spec (see README_dos_band.txt)" >&2; exit 2; }

run_btp2() {
  cd "$root/05_btp2"
  btp2 -n "$(setting btp2.nworkers)" -vv interpolate -m "$(setting btp2.interpolation_multiplier)" -o interpolation.bt2 ../03_dos > btp2_interpolate.out
  btp2 -n "$(setting btp2.nworkers)" -vv dope -t -- interpolation.bt2 "$(helper btp2-temperatures)" "$(helper btp2-dopings)" > btp2_dope.out
  cd "$root"
  helper btp2-post
}

# Transport only, from finished 03_dos and 04_band runs.
if [[ "${STAGE_ONLY:-}" == "btp2" ]]; then
  [[ -s 03_dos/vasprun.xml ]] || { echo "BTP2 requires completed 03_dos/vasprun.xml" >&2; exit 20; }
  [[ -s 04_band/vasprun.xml ]] || { echo "BTP2 requires completed 04_band/vasprun.xml" >&2; exit 21; }
  command -v btp2 >/dev/null || { echo "BTP2 executable is unavailable" >&2; exit 22; }
  run_btp2
  exit 0
fi
if helper flag btp2.enabled; then
  command -v btp2 >/dev/null || { echo "BTP2 is enabled but the btp2 command is not available (pip install BoltzTraP2, or set btp2.enabled to false)" >&2; exit 5; }
fi
method=$(setting method --file workflow_report.json)

done_ok() {
  grep -q "General timing and accounting" "$1/OUTCAR" 2>/dev/null || return 1
  [[ -s "$1/vasprun.xml" ]] || return 1
  helper converged "$1/vasprun.xml"
}
bravais_error() {
  grep -qi "Inconsistent Bravais lattice types" "$1" 2>/dev/null || { [[ -f OUTCAR ]] && grep -qi "Inconsistent Bravais lattice types" OUTCAR; }
}
# VASP can print the Bravais-lattice error and still exit 0, so the log is always checked:
# retry with ISYM=0, then ISYM=-1 (both KPAR=1), then with the mesh written out as an explicit k-point list.
run_vasp_with_symmetry_retry() {
  local log=${1:-vasp.out} status=0
  $VASP_COMMAND </dev/null > "$log" 2>&1 || status=$?
  if ! bravais_error "$log"; then return "$status"; fi
  echo "Detected inconsistent direct/reciprocal Bravais lattices; retrying once with ISYM=0" >&2
  helper incar-set INCAR ISYM=0 KPAR=1
  rm -f OUTCAR OSZICAR vasprun.xml EIGENVAL PROCAR REPORT WAVECAR
  status=0
  $VASP_COMMAND </dev/null > vasp_retry_isym0.out 2>&1 || status=$?
  if ! bravais_error vasp_retry_isym0.out; then return "$status"; fi
  echo "ISYM=0 still failed the Bravais check; retrying with symmetry fully disabled (ISYM=-1)" >&2
  helper incar-set INCAR ISYM=-1 KPAR=1
  rm -f OUTCAR OSZICAR vasprun.xml EIGENVAL PROCAR REPORT WAVECAR
  status=0
  $VASP_COMMAND </dev/null > vasp_retry_isym_minus1.out 2>&1 || status=$?
  if ! bravais_error vasp_retry_isym_minus1.out; then return "$status"; fi
  echo "ISYM=-1 still failed; expanding the automatic mesh into a full explicit k-point list" >&2
  helper expand-mesh KPOINTS
  rm -f OUTCAR OSZICAR vasprun.xml EIGENVAL PROCAR REPORT WAVECAR
  $VASP_COMMAND </dev/null > vasp_retry_explicit_kpoints.out 2>&1
}

run_stage() (
  local stage=$1 source_poscar=$2
  cd "$root/$stage"
  cp "$root/$source_poscar" POSCAR
  cp "$root/POTCAR" POTCAR
  helper tune "$stage" --method "$method"
  if [[ "$stage" == "02_scf" || ( "$stage" == "01_relax" && "${RELAX_RESTART:-0}" == "1" ) ]]; then
    if [[ -s WAVECAR ]]; then helper incar-set INCAR ISTART=1; fi
    if [[ -s CHGCAR ]]; then helper incar-set INCAR ICHARG=1; fi
  fi
  if ! done_ok .; then run_vasp_with_symmetry_retry vasp.out; fi
  grep -q "General timing and accounting" OUTCAR || { echo "$stage did not finish cleanly" >&2; exit 2; }
  if [[ "$stage" == "01_relax" ]] && ! grep -q "reached required accuracy" OUTCAR; then
    echo "Relaxation finished but did not reach EDIFFG; refusing downstream calculations" >&2; exit 3
  fi
  case "$stage" in
    01_relax) [[ -s CONTCAR ]] || { echo "$stage finished but CONTCAR is missing or empty" >&2; exit 6; } ;;
    02_scf) [[ -s CHGCAR && -s vasprun.xml ]] || { echo "$stage outputs CHGCAR/vasprun.xml are incomplete" >&2; exit 6; }
            done_ok . || { echo "$stage did not reach electronic convergence (try STATIC_MODE=stabilize, then finalize)" >&2; exit 9; } ;;
    03_dos) [[ -s DOSCAR && -s vasprun.xml ]] || { echo "$stage outputs DOSCAR/vasprun.xml are incomplete" >&2; exit 6; } ;;
    04_band) [[ -s vasprun.xml ]] || { echo "$stage vasprun.xml is missing or empty" >&2; exit 6; } ;;
  esac
)

# bulk_robust relaxation step: 00_pre_scf (single point) -> 00_volume (ISIF=7) -> 00_ions (ISIF=2) -> 01_relax (ISIF=3),
# each started from the previous structure, WAVECAR and CHGCAR, with the winning magnetic moments.
run_bulk_stage() (
  local stage=$1 source_structure previous
  case "$stage" in
    00_pre_scf) source_structure=POSCAR.bulk_seed; previous="" ;;
    00_volume) source_structure=POSCAR.bulk_seed; previous=00_pre_scf ;;
    00_ions) source_structure=00_volume/CONTCAR; previous=00_volume ;;
    01_relax) source_structure=00_ions/CONTCAR; previous=00_ions ;;
  esac
  cd "$root"
  if done_ok "$stage" && { [[ "$stage" == "00_pre_scf" ]] || grep -q "reached required accuracy" "$stage/OUTCAR"; }; then
    echo "$stage already finished"; exit 0
  fi
  if [[ -n "$winner" ]]; then helper transfer-magmom "00_mag_screen/$winner/OUTCAR" "$stage/INCAR"; fi
  [[ -s "$source_structure" ]] || { echo "Missing source structure $source_structure" >&2; exit 3; }
  helper mesh "$source_structure" "$stage/KPOINTS" --kppa "$(setting kppa_relax)"
  cp "$source_structure" "$stage/POSCAR"
  cp POTCAR "$stage/POTCAR"
  if [[ -n "$previous" ]]; then
    for f in WAVECAR CHGCAR; do if [[ -s "$previous/$f" ]]; then cp "$previous/$f" "$stage/$f"; fi; done
  fi
  cd "$stage"
  if [[ -s WAVECAR ]]; then helper incar-set INCAR ISTART=1; fi
  if [[ -s CHGCAR ]]; then helper incar-set INCAR ICHARG=1; fi
  helper tune "$stage" --method "$method"
  $VASP_COMMAND </dev/null > vasp.out 2>&1
  grep -q "General timing and accounting" OUTCAR || { echo "$stage did not finish cleanly" >&2; exit 4; }
  if [[ "$stage" != "00_pre_scf" ]]; then
    grep -q "reached required accuracy" OUTCAR || { echo "$stage did not reach its ionic/cell criterion" >&2; exit 5; }
    awk '/^(DAV:|RMM:)/{iteration=$2+0} /^[[:space:]]*[0-9]+ F=/{if(iteration>=120) exhausted++; final_iteration=iteration} END{if(exhausted && final_iteration<120) print "WARNING: an intermediate ionic step exhausted NELM=120; final ionic step converged" > "/dev/stderr"; exit(final_iteration>=120)}' OSZICAR \
      || { echo "$stage final ionic step exhausted NELM=120" >&2; exit 6; }
    [[ -s CONTCAR ]] || { echo "$stage has no valid CONTCAR" >&2; exit 7; }
  fi
)

# ---- 1. magnetic screening (magnetic elements) or electronic probe (nonmagnetic)
electronic_vasprun=""
electronic_source=""
winner=""
if helper flag magnetic --file workflow_report.json && helper flag magnetic_screening.enabled; then
  if [[ "${SKIP_MAG_SCREEN:-0}" != "1" ]]; then
    helper mag-prepare
    mapfile -t magnetic_candidates < <(helper mag-candidates)
    for candidate in "${magnetic_candidates[@]}"; do
      helper tune "00_mag_screen/$candidate" --method "$method"
      cd "$root/00_mag_screen/$candidate"
      if ! done_ok .; then run_vasp_with_symmetry_retry vasp.out || true; fi
      cd "$root"
    done
    helper mag-select
  else
    [[ -s magnetic_selection.json ]] || { echo "SKIP_MAG_SCREEN=1 requires magnetic_selection.json" >&2; exit 10; }
  fi
  winner=$(setting winner --file magnetic_selection.json)
  if [[ -s "00_mag_screen/$winner/vasprun.xml" ]]; then
    electronic_vasprun="00_mag_screen/$winner/vasprun.xml"
    electronic_source="winning magnetic candidate: $winner"
  fi
else
  echo "No configured magnetic elements: skipping magnetic screening"
  helper probe
  helper tune 00_electronic_probe --method "$method"
  cd "$root/00_electronic_probe"
  if ! done_ok .; then run_vasp_with_symmetry_retry vasp.out; fi
  grep -q "General timing and accounting" OUTCAR || { echo "Electronic probe did not finish cleanly" >&2; exit 4; }
  cd "$root"
  electronic_vasprun="00_electronic_probe/vasprun.xml"
  electronic_source="nonmagnetic electronic probe"
fi

# ---- 2. metal or not -> relaxation smearing (01_relax)
if helper flag electronic_classification.enabled; then
  if [[ -n "$electronic_vasprun" ]]; then
    helper classify "$electronic_vasprun" --source "$electronic_source"
  else
    [[ -s electronic_classification.json ]] || { echo "Missing reusable electronic_classification.json" >&2; exit 11; }
    echo "Reusing existing electronic_classification.json"
  fi
fi

# ---- 3. relaxation
if [[ "$(setting relaxation_mode)" == "bulk_robust" ]]; then
  [[ -s POSCAR.bulk_seed ]] || cp POSCAR POSCAR.bulk_seed
  for stage in 00_pre_scf 00_volume 00_ions 01_relax; do run_bulk_stage "$stage"; done
else
  relax_source=POSCAR
  if [[ "${RELAX_RESTART:-0}" == "1" ]]; then
    [[ -s 01_relax/CONTCAR ]] || { echo "RELAX_RESTART=1 but 01_relax/CONTCAR is unavailable" >&2; exit 8; }
    relax_source=01_relax/CONTCAR
    echo "Continuing relaxation from $relax_source"
  fi
  helper mesh "$relax_source" 01_relax/KPOINTS --kppa "$(setting kppa_relax)"
  run_stage 01_relax "$relax_source"
fi
if [[ "${PIPELINE_STOP_AFTER:-}" == "01_relax" ]]; then exit 0; fi
cp 01_relax/CONTCAR CONTCAR.relaxed

# ---- 4. 02_scf (tetrahedron, CHGCAR), with the relaxed moments
for f in WAVECAR CHGCAR; do
  if [[ ! -s "02_scf/$f" && -s "01_relax/$f" ]]; then cp "01_relax/$f" "02_scf/$f"; fi
done
if helper flag magnetic --file workflow_report.json; then
  helper transfer-magmom 01_relax/OUTCAR 02_scf/INCAR 03_dos/INCAR 04_band/INCAR
fi
helper mesh CONTCAR.relaxed 02_scf/KPOINTS --kppa "$(setting kppa_scf)"
case "${STATIC_MODE:-normal}" in
  stabilize)
    echo "Preparing static stabilization from converged relax CHGCAR; discarding unstable static WAVECAR"
    cp 01_relax/CHGCAR 02_scf/CHGCAR
    rm -f 02_scf/WAVECAR 02_scf/OUTCAR 02_scf/OSZICAR 02_scf/vasprun.xml 02_scf/DOSCAR 02_scf/EIGENVAL 02_scf/IBZKPT 02_scf/PCDAT 02_scf/REPORT 02_scf/XDATCAR 02_scf/vasp.out
    helper scf-stabilize
    cp 02_scf/INCAR 02_scf/INCAR.stabilize
    ;;
  finalize)
    echo "Preparing final tetrahedron static calculation from stabilized CHGCAR/WAVECAR"
    [[ -s 02_scf/CHGCAR && -s 02_scf/WAVECAR ]] || { echo "Missing stabilized CHGCAR/WAVECAR" >&2; exit 12; }
    mkdir -p 02_scf_stabilize
    for f in INCAR.stabilize OUTCAR OSZICAR vasprun.xml CHGCAR; do
      if [[ -s "02_scf/$f" ]]; then cp "02_scf/$f" "02_scf_stabilize/$f"; fi
    done
    rm -f 02_scf/OUTCAR 02_scf/OSZICAR 02_scf/vasprun.xml 02_scf/DOSCAR 02_scf/EIGENVAL 02_scf/IBZKPT 02_scf/PCDAT 02_scf/REPORT 02_scf/XDATCAR 02_scf/vasp.out
    helper inputs --stage 02_scf > /dev/null
    if helper flag magnetic --file workflow_report.json; then helper transfer-magmom 01_relax/OUTCAR 02_scf/INCAR; fi
    ;;
  normal) ;;
  *) echo "STATIC_MODE must be normal, stabilize, or finalize" >&2; exit 13 ;;
esac
if helper flag btp2.enabled; then dos_kppa=$(setting btp2.kppa); else dos_kppa=$(setting kppa_dos); fi
helper mesh CONTCAR.relaxed 03_dos/KPOINTS --kppa "$dos_kppa"
run_stage 02_scf CONTCAR.relaxed
if [[ "${PIPELINE_STOP_AFTER:-}" == "02_scf" ]]; then exit 0; fi

# ---- 5. 03_dos: non-self-consistent run on the SCF density (DOS and the BoltzTraP2 eigenvalues)
if helper flag magnetic --file workflow_report.json; then
  helper transfer-magmom 02_scf/OUTCAR 03_dos/INCAR 04_band/INCAR
fi
if helper flag btp2.enabled; then helper btp2-nbands; fi
for f in CHGCAR WAVECAR; do cp "02_scf/$f" "03_dos/$f"; done
cp 02_scf/CHGCAR 04_band/CHGCAR
rm -f 04_band/WAVECAR
run_stage 03_dos CONTCAR.relaxed
if [[ "${PIPELINE_STOP_AFTER:-}" == "03_dos" ]]; then exit 0; fi

# ---- 6. 04_band: SeeK-path line path of the relaxed cell, then the band structure + DOS figure
helper band-kpoints 02_scf/vasprun.xml 04_band/KPOINTS
run_stage 04_band CONTCAR.relaxed
helper plot
if [[ "${PIPELINE_STOP_AFTER:-}" == "04_band" ]]; then exit 0; fi

# ---- 7. 05_btp2: BoltzTraP2 transport
if helper flag btp2.enabled; then run_btp2; fi
echo "DOS & band workflow finished: band_dos_elements.png, band_gap.json, 05_btp2/by_doping/"
