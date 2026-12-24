# Shared VASP policy integration

`common/vasp_provenance.py` is the single parser, validator and energy-comparison
authority. New VASP job templates source `common/vasp_audit.sh`; the pre-run call is
strict and stops an incompatible input before VASP starts, while the post-run call
adds VASP version, Slurm job ID and final total magnetization.

| Board | Integration point | Behavior |
|---|---|---|
| AIMD | `run_segment.slurm` | strict check before every segment; refresh after finalize |
| DOS_Band | `run_pipeline.sh` | strict check and refresh for relax, SCF, DOS and band stages |
| EOS_temperature | `runjob.sh`, `run_static_only.sh` | strict checks for relax/static; POTCAR builder is restart-idempotent |
| Point_defect | `automation/*_job.sh` | strict checks around bulk, phase, charge-state and screening VASP calls |
| Reaction_stability | `solid_reference/import_eos_temperature.py` | writes records for every EOS volume and refuses mixed energy settings |
| SQS | DFT handoff only | no VASP is run here; downstream records hash the selected SQS POSCAR |
| Surface | generated `run.slurm` | strict check before and refresh after each of bulk_relax/slab_relax/static |
| interface | generated `run.slurm` | newly prepared calculations check before and refresh after VASP |
| neb | endpoint/NEB/frequency scripts | endpoints use normal records; NEB supports split root/image inputs |
| Voltage_battery | generated `run.slurm` | strict check before and refresh after every relax/static; analysis refuses energies that `vasp_provenance.compare` rejects |

The default is workflow-aware and is defined only in
`workflow_parameter_sets.json`. Point_defect, Reaction_stability, interface, neb, Surface and Voltage_battery
currently enforce `mp_compat_pbe_u_2026`; boards with established independent
convergence protocols use `observed` until a board-specific named policy is approved.
A project that deliberately uses another validated method must add another named set
to `vasp_parameter_sets.json` and select it centrally, or explicitly set
`Q_INFINITE_VASP_PARAMETER_SET=observed`. The latter records actual values but does not
claim MP compatibility, so cross-energy use still requires `vasp.py compare`.

Existing generated job scripts are not silently rewritten. Regenerate or re-run the
board's prepare/setup command before the next submission. Existing calculation
directories can be audited without modification using:

```bash
python3 common/audit_vasp_tree.py . --max-depth 5 \
  --output vasp_provenance_audit.json
```

Add `--write-records` only when per-directory backfilling is intended. Audit output
is evidence, not an automatic repair: failed historical calculations must be reviewed
and, when their energy is needed, regenerated or recomputed with compatible inputs.

## Shared POTCAR status

AIMD, DOS_Band, EOS_temperature, Point_defect, Reaction_stability, Voltage_battery,
interface, neb and Surface now resolve POTCAR data through `common/potcar.py`; their top-level
`ptcar_matpjct` files are identical thin wrappers. SQS is not applicable because it
does not run VASP. Workflow-specific settings and submission behavior are preserved.
The builder adds strict POSCAR/TITEL/order validation, atomic replacement and SHA256
provenance. The `legacy` and `mp_compat` schemes now resolve to an identical
dataset for every element, verified element-by-element in code, so a board naming one
scheme cannot silently get a different POTCAR from a board naming the other.

2026-08-25, `mp_compat_pbe_u_2026` POTCAR corrections. Three entries did not match
the Materials Project's own dataset choices (verified against pymatgen's bundled
`MPRelaxSet.yaml`, which carries MP's real element -> POTCAR mapping):

| Element | Was | Now | Note |
|---|---|---|---|
| Mo | `Mo_sv` | `Mo_pv` | wrong dataset |
| Ta | (absent, fell through to bare `Ta`) | `Ta_pv` | entry was missing entirely |
| W | `W_sv` | `W_pv` | wrong dataset; `W_sv` is also absent from this cluster's PBE library |

All three now also agree with this project's own `legacy` d-block `_pv` convention.
Any completed calculation that used `mp_compat` with Mo, Ta or W predates this fix
and used a different pseudopotential; its energies are not comparable to new ones
without re-running, and `vasp.py compare` will flag the mismatch.
Historical/running calculation directories are intentionally not rewritten.

2026-08-25 (later the same day), full sync of `potcar_suffix` against MP. The three
corrections above were found by spot-check; a full comparison against pymatgen's bundled
`MPRelaxSet.yaml` then showed the table was also *incomplete*: 25 elements (Ta, Cu, Mg,
Hf, Ru, Re, Os, Rh, Tc, Be, Cs, Rb, Ga, Ge, In, Sn, Pb, Tl, Yb and the `_3` lanthanides)
had no entry at all and fell through to a bare dataset while the scheme still called
itself `mp_compat`. All 89 elements MP covers are now listed explicitly, including those
whose MP choice *is* the bare dataset, so a missing entry can no longer resolve silently.

- Deviation, deliberate and singular: `Co` -> `Co_pv` (MP uses bare `Co`). Kept to match
  this project's own convention; see the Co discussion in `common/README.md`.
- The 7 elements MP does not define (Am, At, Cm, Fr, Po, Ra, Rn) follow the VASP Wiki's
  own bolded recommendation instead, giving `Fr_sv`, `Po_d`, `Ra_sv` and bare for the rest.
- 15 elements where MP and the VASP manual genuinely disagree are tabulated in
  `common/README.md`; this table follows MP. Relevant if you move to a hybrid functional
  or to semi-core-sensitive properties.

Verification, re-runnable at any time: the comparison snippet in `common/README.md`
prints `[('Co', 'Co_pv', 'Co')]` and nothing else; `common/tests/test_potcar.py` passes;
every resolved label has a matching file in this cluster's PBE library.
