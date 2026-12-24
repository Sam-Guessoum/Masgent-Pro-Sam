# Shared VASP provenance

This directory provides read-only VASP parameter parsing, preflight checks, and energy-compatibility
judgments shared by the nine Q_Infinite modules. It never overwrites INCAR, POSCAR, POTCAR, or KPOINTS.

## Site paths

`site_paths.py` derives the project root from the actual location of `common/`, so moving the whole
Q_Infinite directory does not require rewriting `Q_INFINITE_ROOT`. To call the central code from a
separately packaged directory, set `Q_INFINITE_ROOT` explicitly. The default Python command is stored
in `site_config.json` and can be overridden with `Q_INFINITE_PYTHON`.

POTCAR handling still uses the existing `potcar_config.json` and `potcar.py`; there is no second
configuration. `POTCAR_ROOT`/`VASP_PP_ROOT` or command-line arguments take precedence over the central
defaults. Absolute paths in historical results, manifests, and provenance records document where a
calculation came from and should not be replaced in bulk.

## Cluster profiles

`cluster_profiles.json` is the single entry point for the WPI and Stampede3 cluster configuration. It
holds the VASP module, launcher, POTCAR root, allocation/account, and the Slurm resources of each
workflow. `cluster_profile.py` reads and merges the configuration per workflow. It is currently wired
into `EOS_temperature`, `DOS_Band`, `AIMD`, `Surface`, `Point_defect`, `neb`, and
`interface`. The VASP calculations of `Reaction_stability` reuse the `DOS_Band` profile; its Slurm
plotting/analysis jobs use a separate CPU resource stage and do not duplicate the VASP configuration.

The Stampede3 account is taken from an environment variable; set it before submitting:

```bash
export TACC_PROJECT="your_allocation_name"
```

Cluster differences are changed only in the central profile; the material method, k-points, magnetism,
and convergence parameters stay in each workflow's local settings. Command-line resource options have
the highest priority and can be used to override a single job.

Record a calculation:

```bash
python3 common/vasp.py record CALC_DIR --workflow EOS_temperature --stage static --strict
```

This writes `CALC_DIR/calculation_provenance.json`, containing the structure, the INCAR energy
parameters, per-element U/J, the POTCAR TITEL/ENMAX/per-block and whole-file SHA256, KPOINTS, parallel
parameters, VASP version, Slurm job ID, MP task ID, and optionally the raw MP parameters.

Compare two energies:

```bash
python3 common/vasp.py compare CALC_A CALC_B --output compatibility.json
```

A mismatch in functional, U/J, POTCAR of shared elements, ENCUT, PREC, LASPH, or smearing returns a
non-zero status. Differences in EDIFF, ALGO, or VASP version produce warnings. KPOINTS and parallel
parameters are recorded; different KPOINTS hashes for different cells do not automatically count as a
failure, and each cell still needs its own k-point convergence test. The default parameter sets are
stored in `vasp_parameter_sets.json`; an alternative must use a new named set, and the default set must
not be modified silently.

## Default policy and controlled exceptions

New jobs wired into `vasp_audit.sh` pick their policy automatically from `workflow_parameter_sets.json`.
Point_defect, Reaction_stability, interface, neb, and Voltage_battery enforce the named policy `mp_compat_pbe_u_2026`;
the other modules, which already have their own convergence benchmarks, use `observed` for now, which
records everything but does not claim MP compatibility. The named policy strictly checks the functional,
LDAUTYPE, per-element L/U/J, ENCUT, PREC, LASPH, POTCAR order and ENMAX, and the parallel-divisibility
relations. The whole-file and per-element-block POTCAR SHA256 values are always recorded; when the
shared-element block hashes of two calculations differ, the energy comparison fails outright.

If the MP-compatible method is genuinely not used, add and review a named parameter set in the central
JSON. To temporarily record only the measured parameters, set `Q_INFINITE_VASP_PARAMETER_SET=observed`
explicitly; this does not mean the energies are compatible with MP or with other workflows. The full
wiring matrix is in [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md).

Read-only audit of the whole tree:

```bash
python3 common/audit_vasp_tree.py . --max-depth 5 \
  --output common/vasp_provenance_audit.json
```

Without `--parameter-set` the central workflow policy table is used; use that option to force an
override on all modules only for a global comparison experiment. The auditor recognizes
`prescf`/`screen` as screening stages and does not mistake them for final static energies.

Add `--write-records` only when you explicitly need to backfill records into old directories.

## Materials Project credential

For the complete update guide see [MP_KEY_GUIDE.md](MP_KEY_GUIDE.md).

All modules read the MP key through `common/mp_credentials.py`; the key must not be stored in workflow
JSON or source code. The current private file is `common/.secrets/mp_api_key`; the file must be
`chmod 600` and the directory `chmod 700`. The read precedence is: the `MP_API_KEY` environment
variable, the private file selected by `Q_INFINITE_MP_KEY_FILE`, then the default common private file.

```bash
mkdir -p common/.secrets
chmod 700 common/.secrets
# Save a one-line file containing only the key as common/.secrets/mp_api_key
chmod 600 common/.secrets/mp_api_key
python3 -c "from common.mp_credentials import credential_status; print(credential_status())"
```

The loader reports only the source and never prints the key; `.gitignore` and the snapshot leak check
keep credentials out of version control.

## Shared POTCAR builder

Every module that runs VASP directly calls `common/potcar.py`. The default pseudopotential-library
root is maintained only in `common/potcar_config.json`, and can also be overridden by `POTCAR_ROOT` in a
job directory's `active_cluster.env`. The builder concatenates strictly in the order of POSCAR line 6,
validates every TITEL, replaces the POTCAR atomically, and writes `POTCAR.provenance.json` (per-block
and whole-file SHA256, ENMAX, and labels). Both the `legacy` and `mp_compat` schemes now resolve to
exactly the same dataset for every element (verified element-by-element in code), so an older module and
a new module cannot end up with different POTCARs merely because they name a different scheme. The table
itself lives in `potcar_suffix` inside `common/vasp_parameter_sets.json`; see the next section.

```bash
# Run inside a directory containing POSCAR
./ptcar_matpjct

# Validate without writing
python3 common/potcar.py --validate-only

# Reviewed per-element override
python3 common/potcar.py --variant Fe=Fe_pv
```

AIMD, DOS_Band, EOS_temperature, Point_defect, Reaction_stability, interface, neb,
Surface, and Voltage_battery are wired in; SQS only generates structures and does not run VASP directly. Old calculation
directories and running jobs are not rewritten automatically; newly created or re-set-up jobs use the
shared entry point.

## POTCAR table vs MP and the VASP manual

On 2026-08-25, `potcar_suffix` (`common/vasp_parameter_sets.json`) was **fully synchronized** with the
Materials Project's own mapping (`MPRelaxSet.yaml`, shipped with pymatgen) — not a spot check:

- **89 elements** were checked one by one, and every element MP covers is written explicitly into the
  table, **including those for which MP chooses no suffix**. This matters: previously 25 elements (Ta,
  Cu, Mg, Hf, Ru, Re, Os, Rh, Tc, Be, Cs, Rb, Ga, Ge, In, Sn, Pb, Tl, Yb and the `_3` lanthanides) were
  not in the table at all and silently fell back to the dataset without a suffix, while the scheme was
  still named `mp_compat`. A missing entry can no longer silently go wrong.
- **The only deliberate deviation is Co:** this project uses `Co_pv`, MP uses plain `Co` (details below).
- The 7 elements MP does not define (Am, At, Cm, Fr, Po, Ra, Rn) follow **the recommendation printed in
  bold on the VASP Wiki page "Choosing pseudopotentials"**, giving `Fr_sv`, `Po_d`, `Ra_sv` and plain
  datasets for the rest. `Fr_sv`/`Ra_sv` do not even have a plain version in this machine's PBE library,
  so the old fall-through behavior would raise an error rather than pick the wrong one.

Check command (can be rerun at any time):

```bash
python3 - <<'EOF'
import json, os, yaml, pymatgen.io.vasp.sets as s
mp = yaml.safe_load(open(os.path.join(os.path.dirname(s.__file__), "MPRelaxSet.yaml")))["POTCAR"]
ours = json.load(open("common/vasp_parameter_sets.json"))["parameter_sets"]["mp_compat_pbe_u_2026"]["potcar_suffix"]
print([(e, e + ours[e], mp[e]) for e in sorted(mp) if e + ours[e] != mp[e]])   # -> [('Co', 'Co_pv', 'Co')]
EOF
```

### Why Co uses `Co_pv` while MP and VASP both use plain `Co`

The VASP Wiki says of d-block elements that whether the semi-core p states need to be included in the
valence depends on how deeply they are buried: "in most cases, however, reliable results can be obtained
even if the semi-core states are kept frozen", and it singles out only **Ti, V, Cr** (the 3d elements on
the left) for caution; the truly "most problematic" ones are the 4d row, for which it recommends `_pv`
all the way up to `Tc_pv`. Co is a 3d element on the right, with a deeply buried, inert 3p shell, so both
MP and VASP consider a frozen core sufficient:

| | ZVAL | ENMAX (eV) |
|---|---|---|
| `Co` | 9 | 267.968 |
| `Co_pv` | 15 | 271.042 |

Six extra valence electrons (+67%) for an ENMAX only 3 eV higher is not worth it for high-throughput
work — this is MP's cost/benefit judgment for plain Co. This project keeps `Co_pv` for a reason that
comes from another sentence on the same page: "For HF-type and hybrid-functional calculations, we
strongly recommend using the `_sv` and `_pv` potentials whenever possible." **Energies of Co-containing
compounds must not be mixed between the two choices.**

### Elements where MP and the VASP manual disagree

This table follows MP (except for Co). For the following 15 elements, the bold recommendation on the
VASP Wiki differs from MP's choice; results computed with this table follow the MP convention but are
not the VASP manual's first choice — worth rechecking for hybrid functionals or properties sensitive to
semi-core states (elastic constants, high pressure, magnetism):

| Element | This table / MP | VASP recommendation | Note |
|---|---|---|---|
| Ti, V, Nb, Mo, W | `_pv` | `_sv` | VASP is stricter for the left-hand 3d and the 4d row; MP takes the cheaper `_pv` |
| Be, Cu, Fe, Mg, Ni, Os, Re | `_sv`/`_pv` | plain | MP is more conservative than the VASP manual and includes more semi-core states |
| Bi | plain | `_d` | |
| Eu | plain | `_2` | |
| Gd | plain | `_3` | consistent with this project's convention of plain suffixes for lanthanides |

(Cross-checked against the VASP Wiki "Available pseudopotentials / Choosing pseudopotentials",
2026-08-25. Ta, Cr, Mn, and Co agree across all three sources and are not in this table.)

## Automatic continuation

EOS_temperature and Reaction_stability use `common/vasp_resume.py` and `common/vasp_resume.sh`. When a
structure optimization fails, a non-empty CONTCAR is continued as POSCAR. Within the same stage, the
WAVECAR is used only when the POTCAR and KPOINTS fingerprints match (`ISTART=1, ICHARG=0`). When
switching from relax to static, reading an old-k-mesh WAVECAR is forbidden; a POTCAR-compatible CHGCAR is
preferred (`ISTART=0, ICHARG=1`), otherwise the run starts from atomic charges (`ISTART=0, ICHARG=2`).
Continuation preparation also writes `restart_provenance.json`, which stores the SHA256 of the POTCAR,
KPOINTS, and the electronic restart files. `validate-restart` must be run before VASP is started again;
incompatible or unverifiable old files are automatically downgraded to `ISTART=0, ICHARG=2`, and the
reason is written to `restart_validation.json`.

Every operation is written to `resume_state.json`, a file lock prevents duplicate submission, and by
default the job is resubmitted automatically up to 3 times:

```bash
VASP_AUTO_RESUBMIT=1
VASP_MAX_RETRIES=3
```

Set `VASP_AUTO_RESUBMIT=0` to prepare but not submit a continuation. The retry counter,
restart source, hashes, source Slurm ID and submitted job ID are recorded. Once the
limit is reached, the workflow stops for manual review instead of looping forever.

## Parent-lattice and prototype identification

`common/prototype_match.py` (with `common/sqs_prototypes.json`) matches a possibly disordered/SQS
structure against ordered aristotypes, recovering the parent lattice and each sublattice's composition.
The catalog covers the single-sublattice `bcc_a2`/`fcc_a1`/`hcp_a3` and multi-sublattice prototypes such
as `cscl_b2` (B2), `aucu_l10` (L1_0), `gamma_l12` (L1_2), `fe3al_d03`, `heusler_l21`, `sigma_d8b`, and the
Laves phases. Matching is species-blind and therefore works for **anion-free alloys/HEAs** as well — this
differs from `recover_sqs_parent_symmetry()` in `Equilibrium_volume_est.py` of `Reaction_stability`,
which requires exactly one framework anion (for example O in a perovskite) and returns `None` outright
for pure intermetallics.

The module was extracted from `Equilibrium_volume_est.py` with identical behavior. Note its inherent
limitation: `FrameworkComparator` ignores the element decoration entirely, so a purely disordered solid
solution and an ordered decoration on the same parent lattice sit on exactly the same point set, and the
disordered one **will** match that ordered prototype; an explicit prototype request is the trustworthy
path, `"auto"` is best-effort, and the reported match should be verified by hand.

```python
from common.prototype_match import match_prototype_catalog
match = match_prototype_catalog(structure, requested="auto")   # or "bcc" / "b2" / "l12"
```

`common/sqs_prototypes.json` currently duplicates the per-module copies (with identical content); keep
them in sync when the catalog changes.

## Magnetic SCF mixing

`magnetic_mixing` in `common/vasp_parameter_sets.json` is the single source of the SCF mixing tags (`AMIX`, `AMIX_MAG`, `BMIX`, `BMIX_MAG`, `AMIN`, `MAXMIX`) of spin-polarised jobs.

```python
from common.vasp_provenance import magnetic_mixing
magnetic_mixing()                                # the default profile
magnetic_mixing(profile="eos")                   # a named profile
magnetic_mixing({"AMIX": 0.1}, profile="dos_band")  # with an override on top
```

| profile | values | read by |
|---|---|---|
| `default` | `AMIX 0.4`, `AMIX_MAG 1.6`, `BMIX = BMIX_MAG = 1.0`, `AMIN 0.01`, `MAXMIX 80` (VASP's own mixing) | every module: Surface, Voltage_battery, EOS_temperature, DOS_Band, interface |
| `magnetic_mix` | `AMIX = AMIX_MAG = 0.05`, `BMIX = BMIX_MAG = 0.0001`, `AMIN 0.01`, `MAXMIX 80` (the earlier default) | nothing; use by name if a small bulk cell diverges |

- Change the default here and every reader follows; jobs already prepared are not touched.
- On 2026-11-23 `default` changed from `magnetic_mix` to VASP's own mixing: on a 192-atom fcc(111) slab (c = 37 Å) the old default diverged from the 6th electronic step. With `BMIX = 0.0001` the Kerker factor q²/(q²+BMIX²) is ~1 for every q, i.e. no damping of long-wavelength charge, which a long cell cannot take. The old default was measured on 48-atom CrFeCoNi SQS bulk (VASP's defaults diverged in 9 of 10 jobs there); use `magnetic_mix` by name if a small bulk cell diverges again.
- The values EOS_temperature (0.2/0.4), DOS_Band (0.1/0.4) and interface (retry after failure 0.02/0.01; stages 0.1/0.4 or 0.2/0.8) used before were merged into `default` **without being re-measured on their systems**. AIMD, neb and Point_defect set no mixing tags and use VASP's defaults.

### Choosing the mixing profile per module

Every module that writes mixing tags reads the same key `mixing_profile` (a profile name) from its own config; absent means `default`. The priority is the same everywhere:

1. explicit tags in `magnetic_mixing` (a dict, replaces the profile)
2. the profile named by `mixing_profile`
3. `default`

| module | where | example |
|---|---|---|
| Surface, interface, Voltage_battery | the `vasp` section of the config | `"vasp": {"mixing_profile": "magnetic_mix"}` |
| EOS_temperature | top level of `vasp_settings.json` | `{"mixing_profile": "magnetic_mix"}` |
| DOS_Band | top level of `workflow_settings.json` (also the SCF-stabilisation step) | `{"mixing_profile": "magnetic_mix"}` |

neb, AIMD and Point_defect write no mixing tags and have no such key. An unknown profile name raises an error listing the known ones.

## Hubbard U and initial moments

The parameter set `vasp_parameter_sets.json` is the single source of U, L, J and the initial-moment tables; modules read them through `common/vasp_provenance.py` (a config may still override single elements, absent means the central value).

```python
from common.vasp_provenance import hubbard_u, hubbard_l, initial_magmom, default_magmom
hubbard_u()                    # {"V": 3.25, "Cr": 3.7, ... "Mo": 4.38, "W": 6.2}   (the u_eV key)
hubbard_l()                    # {"V": 2, ...}                                       (the l key)
initial_magmom("custom")       # Surface, interface, neb:  V 3, Cr 4, Mn 5, Fe 5, Co 3, Ni 2
initial_magmom("metal")        # interface, metal slabs:   V 2, Cr 2, Mn 3, Fe 2.8, Co 1.6, Ni 0.6
initial_magmom("mp")           # pymatgen MPRelaxSet MAGMOM: EOS_temperature, Voltage_battery, interface fallback
initial_magmom("aimd")         # AIMD: 21 elements (Ti, Cu, lanthanides included; Cr 5)
initial_magmom("point_defect") # Point_defect: 35 elements (4d/5d metals included; Cr 4)
magnetic_elements("alloy")     # V Cr Mn Fe Co Ni: Surface, interface, neb
magnetic_elements("aimd")      # AIMD's longer list
default_magmom()               # 0.0 for an element no table lists
```

- The three moment tables differ (Co 3 / 1.6 / 0.6, Cr 4 / 1 / 5): history, not design, and not unified; a module picks one by role. A test fails when `mp` drifts from the installed pymatgen.
- When these tables were centralised, neb and interface started giving Mo and W a U (their old `u_values` had six elements, the central set has eight), so oxides containing Mo or W now get +U too.
- AIMD and Point_defect read these too: AIMD takes its +U parameters, candidate cations, magnetic elements and initial moments from here when its config omits them (a key the config writes wins); Point_defect's +U decision (`mp_hubbard_map`, `validate_consistency`) uses `hubbard_u()` and its default moment table is `point_defect`. The five moment tables (`custom`, `metal`, `mp`, `aimd`, `point_defect`) differ and are not merged.
