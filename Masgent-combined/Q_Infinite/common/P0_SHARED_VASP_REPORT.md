# P0 shared VASP policy implementation report

Date: 2026-08-24

## Implemented controls

- Central named parameter registry, workflow policy map and JSON provenance schema.
- Strict pre-run validation of POSCAR/POTCAR order, POTCAR ENMAX, PBE(+U),
  element-resolved L/U/J, ENCUT/PREC/LASPH, and KPAR/NCORE layout.
- SHA256 for POSCAR, INCAR, KPOINTS, the complete POTCAR and every POTCAR dataset.
- Runtime capture of VASP version, Slurm job ID and final total magnetization.
- Optional MP task ID and original calculation-parameter attachment.
- Energy comparison gate for functional, Hubbard settings, shared-element POTCAR
  hashes, cutoff, precision, aspherical corrections, smearing and spin mode.
- Automatic pre/post hooks in every board that directly runs VASP.
- Reaction_stability rejects invalid or mixed EOS records before importing energy.

## Historical audit and remediation

The first global-policy scan found 84 input sets (41 valid, 43 invalid), but it
incorrectly imposed one policy on boards with intentionally different convergence
protocols. `workflow_parameter_sets.json` now supplies the audited board policy.

The first policy-aware scan found 84 sets (70 valid, 14 invalid): four elemental
Point_defect references lacked LASPH and ten LSCF EOS POTCAR files contained repeated
complete dataset sequences. Those results were recoverably archived and recomputed.
The four elemental jobs completed successfully. The ten EOS replacements are jobs
2183858--2183867 and all passed both EOS and shared startup preflight checks.

The EOS restart builder is now atomic and idempotent. Remediation also exposed a
second startup bug: the builder selected the established EOS `Gd` dataset while its
independent preflight declared `Gd_3`. The preflight was aligned with the existing EOS
curve (`Gd` and `Co_pv`), because changing only selected volume points would make one
curve internally inconsistent. A regression test locks this behavior; exact POTCAR
block hashes remain mandatory during cross-energy comparison.

A five-level workflow-aware audit then found 217 sets (184 valid, 33 invalid). Eight
apparent interface failures were eliminated by correctly classifying `prescf` and
`screen` as screening rather than final-energy stages. The remaining 33 were old
charged-defect final statics that omitted explicit ENCUT while their bulk reference
uses 520 eV. Their converged relaxations were retained, old static outputs were moved
to each directory's `archive/p0_missing_static_encut_20260824/`, and static-only
replacements were submitted as jobs 2183873--2183905. All prepared inputs pass the
shared strict policy. Their new energies remain provisional until the jobs finish and
`P0_STATIC_CONVERGED` is present.

## Evidence and recovery

The current audit command is:

```bash
python3 common/audit_vasp_tree.py . --max-depth 5 \
  --output common/vasp_provenance_audit.json
```

Machine-readable records:

- `vasp_provenance_audit_stagefixed_20260824.json`
- `p0_remediation_manifest.json`
- `p0_point_static_manifest.json`

No historical result was deleted. Provenance backfill is never used to legitimize an
energy generated with an invalid input; such an energy is recomputed.
