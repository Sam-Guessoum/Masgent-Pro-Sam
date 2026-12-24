# Automated segmented AIMD workflow (current version)

Runs segmented ab initio molecular dynamics at several temperatures, with automatic continuation across wall-time limits and bounded retries, then computes the mean-squared displacement, diffusion coefficients and ionic conductivity.

Cluster profiles: use `bash AIMD.sh --cluster wpi`, or set `TACC_PROJECT` and select `--cluster stampede3`. Omitting it preserves `workflow_config.json`.
The dependent analysis/plotting job uses the selected profile’s `utility` resources (one node and one task), rather than reusing the production VASP allocation.

Last verified: 2026-10-23. Manage the shared MP credential only through [common/MP_KEY_GUIDE.md](../common/MP_KEY_GUIDE.md); never store it in source or workflow JSON.

## Submitting from the Masgent web app

Open **VASP workflows → AIMD: generate**. The page writes the structure (`CONTCAR`), `KPOINTS`, `workflow_config.json`,
`active_cluster.env` (POTCAR root and variants) and a per-job `common/cluster_profiles.json`, uploads them with these scripts
and runs `bash AIMD.sh --cluster wpi` on the login node. This folder holds only the scripts; `CONTCAR` and `KPOINTS` are inputs
you supply when running by hand.

## Single entry point

On the Slurm cluster login node:

```bash
chmod u+x AIMD.sh submit_aimd.sh launch_vasp.sh run_segment.slurm analysis.slurm magnetic_screen.slurm select_magnetism.slurm Ycell ptcar_matpjct
bash AIMD.sh
```

The MPI task count is set exactly once, in `scheduler.ntasks` of `workflow_config.json`. `submit_aimd.sh` passes it to the production AIMD (and to the optional legacy magnetic screen) with `sbatch --ntasks`; no Slurm file repeats `#SBATCH --ntasks=48`.

The MPI launch path is handled centrally by `launch_vasp.sh`, configured under the `scheduler` block of `workflow_config.json` (not at the top level). The current setting is the cluster-supported `srun --mpi=pmi2`:

```json
"scheduler": {
  "mpi_launcher": "srun",
  "srun_mpi_type": "pmi2",
  "openmpi_shm_backing_directory": "/tmp"
}
```

In `srun` mode, `launch_vasp.sh` first runs `srun --mpi=list` to confirm the plugin really is available and exits with an error when neither pmix nor pmi2 is present, rather than guessing. If you switch to an OpenMPI build of VASP, set `mpi_launcher` to `mpirun` (which then launches `mpirun -np $SLURM_NTASKS --bind-to core`) and keep `openmpi_shm_backing_directory` pointed at the node-local `/tmp`, which works around the Open MPI `vader_segment ... /dev/shm ... unlink` problem seen on WPI. Never infer the plugin name from the script alone.

Only if you turn on the legacy magnetic screening (`magnetism.screening=true`, off by default) does the workflow consult the Materials Project online database; configure this on the WPI login node:

```bash
python -m pip install --user mp-api pymatgen
# Configure and verify the shared private key using ../common/MP_KEY_GUIDE.md.
```

Do not put a key in `workflow_config.json`; set `MP_API_KEY`, or use `common/.secrets/mp_api_key` with mode 600 (shared `common/mp_credentials.py`). With the default settings no key is needed.

Before a production run, temporarily set `target_steps` in `workflow_config.json` to 20-50, complete one end-to-end short test, and then restore it to 10000.

## Complete flow

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 26}}}%%
flowchart LR
    subgraph PREP["1. Prepare (once)"]
        direction TB
        A["bash AIMD.sh"] --> B{"Active job<br/>or lock?"}
        B -- "yes" --> B1["Refuse duplicate<br/>submission"]
        B -- "no" --> C["CONTCAR x multiplier -> Ycell -SN -> POSCAR<br/>defect.mode: pristine / vacancy /<br/>interstitial / custom<br/>check or build POTCAR"]
        C --> F{"Input preflight<br/>passed?"}
        F -- "no" --> F1["Stop: fix inputs or<br/>parallel settings"]
        F -- "yes" --> H["Write PBE / PBE+U INCAR<br/>(FM + ISPIN=2 if magnetic element)<br/>submit Slurm array, record submission.json"]
    end
    subgraph RUN["2. Each temperature (array task)"]
        direction TB
        J["Run one AIMD segment<br/>(STOPCAR on wall-clock warning)"] --> O{"Quality check<br/>OUTCAR, OSZICAR,<br/>XDATCAR, CONTCAR"}
        O -- "PASS / WARNING" --> T["Archive segment + quality.json,<br/>concatenate complete XDATCAR frames"]
        T --> U{"Steps >= target_steps?"}
        U -- "no: CONTCAR -> POSCAR,<br/>requeue" --> J
        U -- "yes" --> W["Write DONE"]
        O -- "retryable failure" --> Q{"Consecutive-failure<br/>limit reached?"}
        Q -- "no: archive failed_attempts,<br/>requeue" --> J
        Q -- "yes" --> S["Mark FAILED"]
        O -- "non-retryable failure" --> S
    end
    subgraph POST["3. Analyze"]
        direction TB
        X["All array tasks terminal<br/>(afterany)"] --> Y["AIMD.py: analyze each completed<br/>temperature, report failed ones"]
    end
    PREP --> RUN --> POST
```

## Stage 1: configuration and structure preparation

The single configuration file is `workflow_config.json`. Its main parameters:

```text
temperatures              temperature list
supercell_atom_multiplier target atom-count multiplier passed to Ycell -SN (value in workflow_config.json)
defect.mode               pristine / vacancy / interstitial / custom (see below)
defect.charge             net charge of the defect cell (default 0; +1 removes one electron), written to NELECT
defect.operations         operation list for mode=custom; each uses count / fraction / per_formula_unit for concentration
target_steps              total AIMD steps
equilibration_steps       equilibration steps excluded from analysis
potim_fs                  time step
nblock                    XDATCAR write interval (currently pinned to 1)
mobile_element            migrating element
mobile_charge             migrating-ion charge
scheduler.ntasks          number of MPI ranks
incar.KPAR/NCORE          VASP parallel settings
reliability               failure retry limits and quality thresholds
```

The script reads the atom count of the root `CONTCAR`, computes `target = atoms x 8`, and runs `Ycell -SN target`. `-SN` may return an atom count near rather than exactly at the target in order to produce a better-shaped supercell; the workflow records both the requested and the actual value and generates the INCAR and the analysis from the actual POSCAR. The `defect` option is then applied to that supercell:

```json
"defect": {"mode": "pristine"}
```

means no defect;

The two most common forms need no coordinates or atom indices; the position is found automatically:

```json
"defect": {"mode": "interstitial", "element": "O", "count": 2}
```

searches the supercell for voids and places 2 interstitial O (the largest void by default, spread apart);

```json
"defect": {"mode": "vacancy", "element": "O", "count": 2}
```

chooses the sites automatically and removes 2 O. If the element has several inequivalent sites, the most populous type is used by default, with a warning and the site table on the terminal and in `defect_report.json`; to pick one yourself add `"wyckoff": "c"` or `"site_type": 1`.

To see which site types exist, run `python prepare_aimd.py find-vacancies` and `python prepare_aimd.py find-interstitials` before submitting; they list the number, Wyckoff letter, coordination, and population of each site type (details in the next section).

The old form `{"mode": "vacancy", "element": "Li", "site_index": 0}` (manually naming the 0th Li) still works but does no site classification and is not recommended for elements with several site types. Under this setting the 224-atom LiFePO<sub>4</sub> supercell becomes Li<sub>31</sub>Fe<sub>32</sub>P<sub>32</sub>O<sub>128</sub>.
Do not change the `defect` option in the middle of a `--resume`; a change requires a fresh restart. If the root directory has no `POTCAR`, `ptcar_matpjct` is run to build one.

General defects (vacancy, interstitial, and any combination) are written as a `custom` operation list:

```json
"defect": {
  "mode": "custom",
  "charge": 0,
  "operations": [
    {"type": "vacancy",      "element": "O", "count": 2},
    {"type": "interstitial", "element": "O", "count": 1}
  ]
}
```

All operations pick their sites automatically: no coordinates, no atom indices, and no site type to choose. Add `site_type` or `wyckoff` only when you want to pick one, for example:

```json
{"type": "vacancy", "element": "O", "wyckoff": "c", "count": 2}
{"type": "vacancy", "element": "O", "site_type": 1, "count": 2}
{"type": "interstitial", "element": "O", "site_type": 0, "count": 1}
```

A single defect may be written inline; the simplest form is `{"mode": "vacancy", "element": "O"}` (or `{"mode": "interstitial", "element": "O"}`).

**Where the defect goes (site selection)**

- Vacancy, one of: `site_index` (zero-based index within the element's block of the Ycell POSCAR), `site_type` (index of a symmetry-inequivalent site type), or `wyckoff` (Wyckoff letter such as `"c"` or `"4c"`).
- Interstitial: **with no position the void is found automatically**, and `site_type` picks the type (0 = largest void). A manual position (`frac_coords`, or `between` = minimum-image midpoint of two atoms) is only for exact control and places exactly one atom.
- **With no site type given the choice is automatic**: a single site type is used directly; with several, a vacancy takes the most populous type (`site_type 0`) and an interstitial the largest void (`site_type 0`). In that case a warning and the site table are printed to the terminal, and `defect_report.json` records `site_selection: automatic` and `warnings`. To make the run stop on such an ambiguity instead, set `"require_site_choice": true` inside `defect`.
- To see the types first: `python prepare_aimd.py find-vacancies [--element O]` and `python prepare_aimd.py find-interstitials` (reads the root POSCAR, else CONTCAR; `--structure` overrides; `--json` prints JSON). Vacancy numbering is the same in the parent cell and in a Ycell supercell. Interstitial numbering can differ (La<sub>2</sub>NiO<sub>4</sub>: 3 types in the parent cell, 5 in its 126-atom supercell), so choose an interstitial `site_type` from the supercell POSCAR; type 0 is the largest void in both.
- Vacancy types: with spglib installed, crystal symmetry (Wyckoff positions) is used; symmetry orbits with the same Wyckoff letter and the same local environment are merged (a supercell can split one physical site into several orbits), different environments never merge. Without spglib, or for a distorted (P1) structure, it falls back to the local environment (neighbour species and distances). The method used is reported. `symprec`, `neighbour_cutoff` (default 3.5 A) and `tolerance` (default 0.1 A) can be overridden per operation.
- Interstitial types: a periodic grid search finds the voids farthest from all atoms, refines them to local maxima, and groups them by (void radius, surrounding species). Repeated placements in one type each go to the free site farthest from those already placed.
- **All types are classified on the unmodified pristine supercell (after Ycell)**, so a vacancy made earlier in the same run never shows up as the "largest void" for an interstitial.
- An interstitial closer than `min_distance` (default 1.5 A) to any atom is rejected; override per operation. The automatic result is a geometric site, not an energetically verified one.

**Defect concentration (how many)**

Each operation sets its number with one of the following (at most one; default `count: 1`). All three end up as the same integer number of defects:

| Key | Meaning | When to use |
|---|---|---|
| `count` | number of defects | **Recommended default**: defects are discrete and the supercell is fixed, so a number is the most direct |
| `per_formula_unit` | defects per formula unit, e.g. the δ of La<sub>2</sub>NiO<sub>4+δ</sub>; formula units = gcd of the element counts | To keep the same δ across supercells of different size, or to match an experimental delta |
| `fraction` | share of the atoms of that element in the supercell, rounded to an integer | Generally not recommended: it rounds (2% of 128 O is 2.56, so 3 are placed) |

For example, δ = 0.0625 is 2 defects in the 224-atom supercell and 4 in the 448-atom one; the same value works for both:

```json
{"type": "interstitial", "element": "O", "per_formula_unit": 0.0625}
```

- The supercell sets the concentration step: the 224-atom La<sub>64</sub>Ni<sub>32</sub>O<sub>128</sub> has 32 formula units, so one defect is δ = 1/32 = 0.031, or 0.78% of the O atoms.
- A request that rounds to zero defects is an error that suggests a larger supercell; the concentration actually reached is written to `defect_report.json` under `concentration`.
- `site_index`, `frac_coords` and `between` place one atom and cannot be combined with `fraction`/`per_formula_unit` or `count` > 1.

**Other**

- **The root `CONTCAR` must be the pristine, defect-free structure.** Defects are added after the Ycell expansion; an interstitial already present in `CONTCAR` would be replicated together with the parent cell.
- A new element introduced by an interstitial is appended to the POSCAR species list and the POTCAR is built in that order; an element whose block becomes empty is dropped.
- Each defect's position, type, local environment, distance to the other defects, the final atom counts and the concentration are written to `defect_report.json`.
- On a bad setting, or with `require_site_choice` set and an ambiguous site, `apply-defect` prints `ERROR:` and the site table and aborts with exit code 2 (not a traceback).
- A nonzero `defect.charge` sets $`\mathrm{NELECT} = N_\mathrm{neutral} - q`$ (q = `defect.charge`) from the POTCAR ZVAL values; do not also set `incar.NELECT`.
- Analysis uses the actual mobile-ion count in the trajectory for carrier density.

## Stage 2: preflight before submission

On success, `preflight_report.json` is written. The preflight covers:

- POSCAR and POTCAR element order;
- total POSCAR atom count;
- whether the POTCAR looks like a duplicated concatenation;
- whether `ENCUT` is at least the largest POTCAR `ENMAX`;
- whether KPOINTS is parseable;
- whether `ntasks`, `KPAR`, and `NCORE` divide compatibly;
- SHA256 of POSCAR, POTCAR, and KPOINTS;
- available disk space.

A hard error blocks submission of a large-scale job.

## Stage 3: PBE+U and magnetism

The INCAR is generated from the element order of the generated POSCAR.

PBE+U modes:

```text
off     always PBE
auto    apply U only to POSCAR elements present in parameters
on      require at least one element to have U configured
```

The current automatic policy is:

```text
auto_policy = oxygen_and_configured_cation
```

The policy name is kept as `oxygen_and_configured_cation` for backward compatibility, but the current anion trigger list is `["O", "F"]`. The decision order is:

```text
POSCAR contains neither O nor F                              -> PBE
POSCAR contains O or F but no MP-candidate associated cation -> PBE
POSCAR contains O or F and the MP-candidate cations all have U -> PBE+U enabled automatically
POSCAR contains O or F but a candidate cation is missing U    -> stop with an error
```

The configuration already carries the Materials Project standard oxide/fluoride GGA+U parameters (`LDAUTYPE=2`, `L=2`, `J=0`, in eV):

| Element | V | Cr | Mn | Fe | Co | Ni | Mo | W |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| U | 3.25 | 3.70 | 3.90 | 5.30 | 3.32 | 6.20 | 4.38 | 6.20 |

"All" here means all 8 elements defined by MP's compatible scheme — not every element for which +U is physically defensible. TiO<sub>2</sub> and CuO, for instance, still use PBE under this rule; using other literature or project values requires adding and validating them explicitly in the configuration. After changing the PBE/+U policy, do not continue mid-way from an older PBE trajectory: clean the run directory or start a new one.

Magnetic setup (current workflow): there is no magnetic-order search. If the POSCAR contains an element listed in `magnetism.magnetic_elements`, the INCAR uses `ISPIN=2` with positive (FM) initial moments from `magnetism.initial_moments`; otherwise `ISPIN=1`. FM is the usual approximation of the paramagnetic state in high-temperature AIMD, and the total moment is free to change (no `NUPDOWN`). Overrides, in priority order: an explicit `magnetism.mode` of `NM`, `FM`, or `AFM` (AFM takes explicit `site_moments`, or alternating signs in POSCAR order), and `magnetism.ispin` (`auto`, `1`, `2`; `ispin: 2` without any magnetic element uses VASP's default MAGMOM).

Elements in `magnetic_elements` are treated as magnetic whatever their oxidation state, so a compound with only d0/f0 cations (Ti4+, Ce4+) would run `ISPIN=2` for nothing; set `ispin: 1` there. A system with a magnetic element but weak magnetism (a high-temperature paramagnet) is still run as FM.

The earlier Materials Project lookup and local NM/FM/AFM energy screening (`prepare-magnetism`, `select-magnetism`, `magnetic_screen.slurm`, `select_magnetism.slurm`, `magnetic_selection.json`) is still in the code behind `magnetism.screening=true`, but it is not part of the default workflow and is not described in this guide; read `prepare_aimd.py` if you need it. When it runs, an existing `magnetic_screen/` is renamed to `magnetic_screen.bak_<timestamp>` instead of being deleted.

Only one `runs/T####/` trajectory is computed per temperature. As currently required, multiple replicas, bootstrap, dynamic convergence testing, and automatic trajectory extension are not enabled.

`environment_report.json` is written before submission and records the VASP path, MPI version, linked libraries, modules, ntasks, KPAR, and NCORE. With `auto_ncore=true`, the value closest to `preferred_ncore` among those dividing `ntasks/KPAR` is chosen; the current 48 tasks with KPAR=1 give NCORE=8.

`scheduler.exclude` is passed automatically as `--exclude` to every `sbatch`; an AIMD job inherits the same exclusion list after `scontrol requeue`. The outer Slurm script redirects VASP's standard output to `vasp.out` (see "Single entry point" for the MPI launch path).

Consecutive identical initial moments automatically use VASP's compressed form, e.g.:

```text
60*0 8*5 8*-5
```

The alternating `5 -5 5 -5` of an AFM order is never reordered across atoms or merged incorrectly.

## Stage 4: multi-temperature jobs and automatic continuation

`run_segment.slurm` requeues only its own array task (`scontrol requeue ${SLURM_ARRAY_JOB_ID}_${SLURM_ARRAY_TASK_ID}`), so the other temperatures of the array keep running. The output and exit code of `finalize-segment` are appended to `runs/Txxxx/finalize.log`, and Slurm logs use `--open-mode=append` so a requeue does not overwrite them.

To resubmit existing segmented jobs manually:

```bash
bash AIMD.sh --resume
```

This mode does not rerun Ycell, does not rebuild the POTCAR, and does not overwrite any temperature's existing inputs. Before submitting it cross-checks each temperature's `state.json` against the number of complete XDATCAR frames in `segments/`, requires segments to use consecutive four-digit numbering, and confirms that the run-directory POSCAR matches the last segment's CONTCAR. Only the unfinished temperatures are then submitted, as a sparse Slurm array; when everything is finished only the analysis job is submitted. The checks are written to `resume_report.json`. A temperature whose state or trajectory is inconsistent is skipped with a warning and the others are still submitted; the submission stops only when no temperature can be resumed.

Each temperature is one Slurm array task, with directories named:

```text
runs/T0500/
runs/T0600/
runs/T0700/
...
```

Each task reads its own temperature directly from `workflow_config.json` via `SLURM_ARRAY_TASK_ID`, rather than receiving a comma-separated temperature list through Slurm `--export`.

Slurm sends USR1 before the wall clock expires and the script writes:

```text
STOPCAR
LSTOP = .TRUE.
```

VASP exits after finishing the current ionic step. Every valid segment is saved to:

```text
runs/T0500/segments/0001/
runs/T0500/segments/0002/
```

containing the raw output and `quality.json`.

## Stage 5: quality checks and bounded retries

Each segment is checked for:

- the VASP/srun exit code;
- `BRMIX`, `EDDDAV`, `ZBRENT`, internal errors, insufficient NBANDS;
- whether the electronic loop hit `NELM`;
- deviation of the second-half mean temperature from the target;
- the largest single-frame atomic displacement;
- the number of complete XDATCAR frames;
- whether CONTCAR is usable for continuation;
- lattice, element, atom-count, and boundary continuity between the old and new segments.

A transient execution failure may be retried a bounded number of times. A definite input, SCF, or trajectory-quality error stops immediately. Failed output is kept in:

```text
runs/T0500/failed_attempts/attempt_0001/
```

A failed segment never enters the final trajectory, and its WAVECAR is moved into the same `failed_attempts` directory so it cannot be paired with an earlier POSCAR. The successful trajectory accumulates in `runs/T####/XDATCAR_merged`; the live `XDATCAR` belongs only to the current segment.

## Stage 6: state and duplicate-submission protection

Protection against losing or duplicating work:

- A segment that was killed before `finalize-segment` is not deleted by the next start: `prepare-segment` moves its outputs to `runs/Txxxx/orphaned_attempts/attempt_NNNN_<time>/` and prints a warning. `bash AIMD.sh` lists any such directories at submission. Adopt one as the next segment with `python adopt_orphan.py runs/Txxxx [attempt_name] [--dry-run]` (it checks frame counts, boundary continuity, and the step budget); delete it otherwise.
- Segment archives are written to a hidden temporary directory and renamed, so a partial `segments/000N` never appears.
- `runs/Txxxx/ACTIVE_JOB` records the Slurm job holding the directory; a different live job refuses to start there. `state.json` stores a fingerprint of `potim_fs`, `nblock`, `supercell_atom_multiplier`, `equilibration_steps`, and `magnetism`; changing them mid-trajectory is refused (delete `config_fingerprint` from `state.json` only if intentional).
- `bash AIMD.sh` without `--resume` refuses to run when `runs/` already contains progress; `--force-fresh` overrides (inputs are regenerated, `segments/` is kept). `--resume` skips a temperature whose validation fails (with a warning) instead of aborting all of them.

The root `submission.json` records:

```text
array_job_id
analysis_job_id
submitted_at_utc
config_sha256
```

Each temperature's `state.json` records:

```text
completed_steps
next_segment
attempts_total
failures_total
consecutive_failures
walltime_restarts
last_exit_reason
last_quality
status
config_fingerprint
```

On a second `bash AIMD.sh`, the script checks for an active job through `.submission.lock` and `squeue`, so two campaigns cannot write into the same directory at once.

## Stage 7: trajectory concatenation

`merge_xdatcar.py` concatenates complete configurations only and applies no artificial offset to atomic coordinates. It:

- drops an incomplete trailing frame left by a wall-clock cut;
- validates the lattice, element order, and atom count;
- checks segment-boundary continuity;
- preserves the original Direct coordinates;
- appends in order and renumbers.

When the number of complete frames is below `target_steps`, the run continues from the previous segment's complete CONTCAR; once the target is reached, `DONE` is written.

## Stage 8: analysis and outputs

**Experimental overlay and plots.** `AIMD.py` can overlay experimental points on `Arrhenius_Diffusion.png` and `Arrhenius_Conductivity.png`: `--exp [CSV]` (default `<root>/exp.csv`), `--exp-series D2,D4,C1` to choose series, `--no-exp` to disable, or set `analysis.experiment = {"enabled": true, "csv": "exp.csv", "series": "all"}` in the config (the command line wins). The CSV layout is the same as the NEB workflow: `T{n}` is already `1000/T`, `D{n}` is the diffusion coefficient in cm^2/s, `C{n}` is `log10(sigma*T)` with sigma in S/cm. The conductivity plot shows `log10(sigma_NE*T)` (fitting and Ea still use ln). The diffusion value is the tracer coefficient D* from the MSD, so compare it with tracer (isotope-exchange) data, not chemical diffusion. With an overlay the x axis zooms on the simulated and measured range (`analysis.plot_x_range: [lo, hi]` overrides), and a far extrapolation such as 300 K is written in the legend instead of stretching the axis. `analysis_summary.json` gains `arrhenius.experiment` with each series' Ea. The Nernst-Einstein conductivity uses all mobile atoms with D* and no Haven ratio.

The analysis job uses `afterany`, so a failure at one temperature does not block processing of the others. If one temperature fails, every completed temperature is still analyzed and `results/workflow_report.md` explains the incomplete or failed tasks. The analysis covers:

- excluding the equilibration segment;
- periodic-boundary unwrapping;
- fixed-frame drift correction;
- multiple-time-origin MSD;
- MSD along x/y/z;
- diffusion coefficients and fit quality;
- Nernst-Einstein conductivity `sigma_NE`;
- Arrhenius activation energies for diffusion and conductivity;
- extrapolation to the configured temperatures.

Main outputs:

```text
results/workflow_report.md
results/workflow_status.csv
results/analysis_summary.json
results/diffusion_conductivity_data.csv
results/MSD_*.png
results/Arrhenius_Diffusion.png
results/Arrhenius_Conductivity.png
```

## First-time cluster validation

```bash
bash -n AIMD.sh submit_aimd.sh run_segment.slurm analysis.slurm ptcar_matpjct
```

Then use a short 20-50 step job to confirm:

1. the Slurm cluster permits user `scontrol requeue <array_job_id>_<task_id>` (the script requeues only its own array task);
2. USR1 does trigger STOPCAR;
3. `vasp_command` and the MPI launch path are correct;
4. the Python environment has NumPy and Matplotlib;
5. the CPU/GPU node type matches the VASP executable.

## Shared U and magnetic data (common)

`pbe_u.parameters`, `pbe_u.candidate_elements`, `magnetism.magnetic_elements` and `magnetism.initial_moments` are optional. When the config omits them, `prepare_aimd.py` fills them from `common/vasp_parameter_sets.json`: the +U parameters from `u_eV`, `l` and `j_eV`, the magnetic elements from `magnetism.magnetic_elements.aimd` and the initial moments from `magnetism.initial_magmom.aimd` (the values the shipped config used to carry). A key the config writes still wins. AIMD writes no SCF mixing tags (VASP defaults).
