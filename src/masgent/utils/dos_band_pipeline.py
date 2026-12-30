#!/usr/bin/env python3
"""Masgent DOS & band structure workflow (methodology of the Q_Infinite DOS_Band workflow).

Masgent copies this file into every generated ``dos_band_calculations`` folder as
``masgent_dos_band.py``; ``RUN_ME.sh`` calls its sub-commands between the VASP runs:

    magnetic screening (FM/AFM candidates) or a nonmagnetic electronic probe
    -> metal / non-metal classification
    -> relaxation (bulk_robust: 00_pre_scf, 00_volume ISIF=7, 00_ions ISIF=2, 01_relax ISIF=3; or direct: 01_relax)
    -> 02_scf (tetrahedron, CHGCAR) -> 03_dos (NSCF, dense mesh, 1.5 x NBANDS with BoltzTraP2)
    -> 04_band (NSCF, SeeK-path HPKOT path in the original cell) -> band_dos_elements.png, band_gap.json
    -> 05_btp2 (BoltzTraP2 interpolate + dope, Wang et al. relaxation time, conductivity and Seebeck)

Only pymatgen, numpy and matplotlib are required; seekpath, scipy and BoltzTraP2 are used when installed.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

# --------------------------------------------------------------------------- settings
DEFAULT_SETTINGS = {
    "method": "auto",
    "auto_hse_max_atoms": 0,
    "magnetic_order": "fm",
    "magnetic_screening": {
        "enabled": True,
        "kppa": 1000,
        "max_concurrent": 5,
        "candidates": ["fm", "afm_alternating", "afm_layer_a", "afm_layer_b", "afm_layer_c"],
        "include_low_spin": False,
    },
    "electronic_classification": {
        "enabled": True,
        "gap_threshold_eV": 0.05,
        "probe_kppa": 1000,
        "metal_relax_ismear": 1,
        "metal_relax_sigma": 0.1,
        "insulator_relax_ismear": 0,
        "insulator_relax_sigma": 0.05,
    },
    "encut": 520,
    "symprec": 0.001,
    "lreal_auto_above_atoms": 30,
    "kppa_relax": 1000,
    "kppa_scf": 5000,
    "kppa_dos": 8000,
    "btp2": {
        "enabled": True,
        "kppa": 12000,
        "nbands_multiplier": 1.5,
        "interpolation_multiplier": 3,
        "temperature_range_K": {"start": 10, "stop": 1200, "step": 10},
        "doping_cm-3": [-1e19, 0, 1e19],
        "relaxation_time_model": "wang_tau_modern_btp2",
        "wang_x": 0.5,
        "tau_dos_bins": 5000,
        "uniform_relaxation_time_s": 1e-14,
        "nworkers": 8,
    },
    "ediff": 1e-06,
    "ediffg": -0.02,
    "nedos": 5000,
    "band_points": 15,
    "band_path": {"scheme": "seekpath_auto", "symprec": 0.01, "angle_tolerance": 5.0},
    "plot": {"energy_window_eV": [-4.0, 4.0], "dos_percentile": 99.5, "dos_margin": 1.1},
    "parallel": {
        "mode": "auto",
        "fallback_tasks": 48,
        "max_kpar": 8,
        "max_kpar_dos": 1,
        "max_kpar_hse": 2,
        "max_kpar_band": 1,
        "preferred_ncore": [8, 4, 2, 1],
    },
    "slurm": {
        "job_name": "dos-band",
        "partition": "short",
        "nodes": 1,
        "ntasks": 48,
        "time": "24:00:00",
        "constraint": "",
        "account": "",
    },
    "vasp_command": "srun --mpi=pmi2 vasp_std",
    "initial_moment": {
        "V": 3.0, "Cr": 4.0, "Mn": 5.0, "Fe": 5.0, "Co": 3.0, "Ni": 2.0,
        "Ce": 1.0, "Pr": 2.0, "Nd": 3.0, "Sm": 5.0, "Eu": 7.0, "Gd": 7.0,
    },
    "relaxation_mode": "bulk_robust",
    "relax_overrides": {
        "NELM": 120, "LMAXMIX": 6, "ISMEAR": 1, "SIGMA": 0.1, "LWAVE": ".TRUE.", "LCHARG": ".TRUE.",
    },
    "mixing_profile": "default",
}

# Materials Project compatible PBE(+U) policy: U values (applied only with an O or F anion),
# POTCAR datasets (MPRelaxSet mapping, Co kept as Co_pv) and the static ENCUT.
PARAMETER_SET = {
    "name": "mp_compat_pbe_u",
    "anion_triggers": ["O", "F"],
    "u_eV": {"V": 3.25, "Cr": 3.7, "Mn": 3.9, "Fe": 5.3, "Co": 3.32, "Ni": 6.2, "Mo": 4.38, "W": 6.2},
    "l": {"V": 2, "Cr": 2, "Mn": 2, "Fe": 2, "Co": 2, "Ni": 2, "Mo": 2, "W": 2},
    "encut": 520.0,
    "potcar_suffix": {
        "Ac": "", "Ag": "", "Al": "", "Am": "", "Ar": "", "As": "", "At": "", "Au": "", "B": "", "Ba": "_sv",
        "Be": "_sv", "Bi": "", "Br": "", "C": "", "Ca": "_sv", "Cd": "", "Ce": "", "Cl": "", "Cm": "", "Co": "_pv",
        "Cr": "_pv", "Cs": "_sv", "Cu": "_pv", "Dy": "_3", "Er": "_3", "Eu": "", "F": "", "Fe": "_pv", "Fr": "_sv",
        "Ga": "_d", "Gd": "", "Ge": "_d", "H": "", "He": "", "Hf": "_pv", "Hg": "", "Ho": "_3", "I": "", "In": "_d",
        "Ir": "", "K": "_sv", "Kr": "", "La": "", "Li": "_sv", "Lu": "_3", "Mg": "_pv", "Mn": "_pv", "Mo": "_pv",
        "N": "", "Na": "_pv", "Nb": "_pv", "Nd": "_3", "Ne": "", "Ni": "_pv", "Np": "", "O": "", "Os": "_pv", "P": "",
        "Pa": "", "Pb": "_d", "Pd": "", "Pm": "_3", "Po": "_d", "Pr": "_3", "Pt": "", "Pu": "", "Ra": "_sv", "Rb": "_sv",
        "Re": "_pv", "Rh": "_pv", "Rn": "", "Ru": "_pv", "S": "", "Sb": "", "Sc": "_sv", "Se": "", "Si": "", "Sm": "_3",
        "Sn": "_d", "Sr": "_sv", "Ta": "_pv", "Tb": "_3", "Tc": "_pv", "Te": "", "Th": "", "Ti": "_pv", "Tl": "_d",
        "Tm": "_3", "U": "", "V": "_pv", "W": "_pv", "Xe": "", "Y": "_sv", "Yb": "_2", "Zn": "", "Zr": "_sv",
    },
    "mixing_profiles": {
        "default": {"AMIX": 0.4, "AMIX_MAG": 1.6, "BMIX": 1.0, "BMIX_MAG": 1.0, "AMIN": 0.01, "MAXMIX": 80},
        "magnetic_mix": {"AMIX": 0.05, "AMIX_MAG": 0.05, "BMIX": 0.0001, "BMIX_MAG": 0.0001, "AMIN": 0.01, "MAXMIX": 80},
    },
}

STAGES = ("00_pre_scf", "00_volume", "00_ions", "01_relax", "02_scf", "03_dos", "04_band")


def default_settings() -> dict:
    return copy.deepcopy(DEFAULT_SETTINGS)


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings(root: Path) -> dict:
    path = Path(root) / "workflow_settings.json"
    if path.is_file():
        return _merge(DEFAULT_SETTINGS, json.loads(path.read_text(encoding="utf-8")))
    return default_settings()


def write_text(path: Path, text: str) -> None:
    """Write with Unix line endings on every platform: VASP cannot read CRLF input files."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_json(path: Path, data) -> None:
    write_text(path, json.dumps(data, indent=2, default=_json_default) + "\n")


def _json_default(value):
    try:
        import numpy as np
        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, np.ndarray):
            return value.tolist()
    except ImportError:
        pass
    return str(value)


# --------------------------------------------------------------------------- inputs
def read_poscar(path: Path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    # Element symbols (VASP 5 format) are needed for the POTCAR and the element projections.
    if len(lines) < 8 or all(re.fullmatch(r"[+-]?\d+", x) for x in lines[5].split()):
        raise ValueError("POSCAR must use VASP 5 element symbols on line 6")
    elements, counts = lines[5].split(), [int(x) for x in lines[6].split()]
    if len(elements) != len(counts):
        raise ValueError("POSCAR element and count lines differ in length")
    if len(elements) != len(set(elements)):
        raise ValueError(f"POSCAR repeats an element block: {elements}")
    return lines, elements, counts


def hubbard_u(elements) -> dict:
    p = PARAMETER_SET
    use_u = bool(set(elements) & set(p["anion_triggers"]))
    return {e: {"l": p["l"].get(e, -1), "u": p["u_eV"][e]} for e in elements if use_u and e in p["u_eV"]}


def potcar_labels(elements) -> list:
    return [e + PARAMETER_SET["potcar_suffix"].get(e, "") for e in elements]


def mixing_for(settings: dict) -> dict:
    explicit = settings.get("magnetic_mixing")
    if isinstance(explicit, dict) and explicit:
        return {str(k).upper(): v for k, v in explicit.items()}
    profile = settings.get("mixing_profile") or "default"
    profiles = PARAMETER_SET["mixing_profiles"]
    if profile not in profiles:
        raise KeyError(f"unknown mixing profile {profile!r}; known: {sorted(profiles)}")
    return dict(profiles[profile])


def choose_method(settings: dict, elements, counts, hub: dict) -> str:
    requested = str(settings["method"]).lower()
    if requested == "auto":
        method = "pbeu" if any(e in hub for e in elements) else "pbe"
        if settings.get("auto_hse_max_atoms", 0) and sum(counts) <= settings["auto_hse_max_atoms"]:
            method = "hse06"
    else:
        method = requested
    if method not in {"pbe", "pbeu", "hse06"}:
        raise ValueError("method must be auto, pbe, pbeu or hse06")
    return method


def incar_common(settings: dict, elements, counts, method: str, hub: dict):
    moments = [settings["initial_moment"].get(e, 0.0) for e in elements]
    magnetic = any(m != 0 for m in moments)
    tags = {"ENCUT": settings["encut"], "PREC": "Accurate", "EDIFF": settings["ediff"],
            "SYMPREC": settings.get("symprec", 1e-3), "ISPIN": 2 if magnetic else 1,
            "LASPH": ".TRUE.", "LREAL": ".FALSE.", "LORBIT": 11}
    if magnetic:
        order = str(settings.get("magnetic_order", "fm")).lower()
        values, index = [], 0
        for moment, count in zip(moments, counts):
            for _ in range(count):
                sign = -1 if order == "afm" and moment and index % 2 else 1
                values.append(sign * moment)
                if moment:
                    index += 1
        tags["MAGMOM"] = " ".join(f"{x:g}" for x in values)
    if method == "pbeu":
        tags.update({"LDAU": ".TRUE.", "LDAUTYPE": 2,
                     "LDAUL": " ".join(str(hub.get(e, {"l": -1})["l"]) for e in elements),
                     "LDAUU": " ".join(str(hub.get(e, {"u": 0})["u"]) for e in elements),
                     "LDAUJ": " ".join("0" for _ in elements),
                     "LMAXMIX": 6 if any(e in hub for e in elements) else 4})
    if method == "hse06":
        tags.update({"LHFCALC": ".TRUE.", "HFSCREEN": 0.2, "AEXX": 0.25, "ALGO": "Damped", "TIME": 0.4, "PRECFOCK": "Fast"})
    else:
        tags["ALGO"] = "Normal"
    if sum(counts) > int(settings.get("lreal_auto_above_atoms", 30)):
        tags["LREAL"] = "Auto"
    return tags, magnetic


def stage_incars(settings: dict, elements, counts):
    hub = hubbard_u(elements)
    method = choose_method(settings, elements, counts, hub)
    common, magnetic = incar_common(settings, elements, counts, method, hub)
    robust = {**common, "NELM": 120, "ISMEAR": 1, "SIGMA": 0.1, "LWAVE": ".TRUE.", "LCHARG": ".TRUE.",
              **mixing_for(settings), **settings.get("relax_overrides", {})}
    stages = {
        "00_pre_scf": {**robust, "IBRION": -1, "NSW": 0, "ISIF": 2, "EDIFF": 1e-5},
        "00_volume": {**robust, "IBRION": 2, "ISIF": 7, "NSW": 40, "EDIFF": 1e-5, "EDIFFG": 1e-4},
        "00_ions": {**robust, "IBRION": 2, "ISIF": 2, "NSW": 100, "EDIFF": 1e-5, "EDIFFG": -0.05},
        "01_relax": {**robust, "IBRION": 2, "ISIF": 3, "NSW": 100, "EDIFF": settings["ediff"], "EDIFFG": settings["ediffg"]},
        "02_scf": {**common, "IBRION": -1, "NSW": 0, "NELM": 150, "ISMEAR": -5, "LWAVE": ".TRUE.", "LCHARG": ".TRUE."},
        "03_dos": {**common, "IBRION": -1, "NSW": 0, "LREAL": "Auto", "ICHARG": 11, "ISMEAR": -5,
                   "NEDOS": settings["nedos"], "LORBIT": 11},
        "04_band": {**common, "IBRION": -1, "NSW": 0, "ISTART": 0, "ICHARG": 11, "ISMEAR": 0, "SIGMA": 0.05, "LORBIT": 11},
    }
    report = {"elements": list(elements), "counts": list(counts), "natoms": sum(counts), "method": method,
              "magnetic": magnetic,
              "magnetic_order": settings.get("magnetic_order", "fm") if magnetic else "nonmagnetic",
              "symprec": settings.get("symprec", 1e-3), "shared_parameter_set": PARAMETER_SET["name"],
              "u_values": {e: hub[e] for e in elements if e in hub},
              "potcar": potcar_labels(elements),
              "warning": "U values are workflow defaults, not universal constants; validate for the chemistry."}
    return stages, report


def format_incar(tags: dict) -> str:
    return "\n".join(f"{k} = {v}" for k, v in tags.items()) + "\n"


def write_inputs(root: Path, settings: dict | None = None, only: str | None = None) -> dict:
    """Write the INCAR of every stage (or only one) and workflow_report.json from root/POSCAR and the settings."""
    root = Path(root)
    settings = settings or load_settings(root)
    settings["encut"] = PARAMETER_SET["encut"]
    _, elements, counts = read_poscar(root / "POSCAR")
    stages, report = stage_incars(settings, elements, counts)
    for name, tags in stages.items():
        if only and name != only:
            continue
        (root / name).mkdir(exist_ok=True)
        write_text(root / name / "INCAR", format_incar(tags))
    (root / "05_btp2").mkdir(exist_ok=True)
    write_json(root / "workflow_report.json", report)
    return report


# --------------------------------------------------------------------------- small helpers
def _incar(path):
    from pymatgen.io.vasp import Incar
    return Incar.from_file(path)


def _settings_value(data: dict, dotted: str):
    value = data
    for part in dotted.split("."):
        value = value[part]
    return value


def mesh_kpoints(poscar, output, kppa: int) -> None:
    from pymatgen.io.vasp import Kpoints, Poscar
    structure = Poscar.from_file(poscar).structure
    Kpoints.automatic_density(structure, int(kppa), force_gamma=True).write_file(output)


def expand_mesh(path) -> dict:
    """Write an automatic Gamma mesh as the full explicit list of reciprocal k-points."""
    from pymatgen.io.vasp import Kpoints
    path = Path(path)
    kp = Kpoints.from_file(path)
    if "line" in str(kp.style).lower() or kp.num_kpts > 0:
        raise SystemExit("KPOINTS is not an automatic mesh")
    mesh = tuple(int(round(x)) for x in kp.kpts[0])
    if len(mesh) != 3 or min(mesh) < 1:
        raise SystemExit(f"Invalid automatic mesh: {mesh}")
    shift = tuple(float(x) for x in kp.kpts_shift)
    coords = []
    for ijk in itertools.product(*(range(n) for n in mesh)):
        point = []
        for i, n, s in zip(ijk, mesh, shift):
            x = (i + s) / n
            point.append(x - 1.0 if x >= 0.5 else x)
        coords.append(point)
    backup = path.with_name(path.name + ".automatic")
    if not backup.exists():
        shutil.copy2(path, backup)
    Kpoints(comment=f"Full explicit Gamma mesh {mesh[0]}x{mesh[1]}x{mesh[2]}", num_kpts=len(coords),
            style=Kpoints.supported_modes.Reciprocal, kpts=coords, kpts_weights=[1.0] * len(coords),
            coord_type="Reciprocal").write_file(path)
    return {"mesh": mesh, "explicit_kpoints": len(coords), "backup": str(backup)}


def _lattice_volume(matrix) -> float:
    a, b, c = ([float(x) for x in row] for row in matrix)
    return abs(a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]))


def band_kpoints(root: Path, vasprun, output) -> dict:
    """Line-mode KPOINTS: SeeK-path (HPKOT) path expressed in the reciprocal basis of the calculated cell."""
    from pymatgen.io.vasp import Kpoints
    from pymatgen.io.vasp.outputs import Vasprun
    from pymatgen.symmetry.bandstructure import HighSymmKpath

    root = Path(root)
    cfg = load_settings(root)
    divisions = int(cfg["band_points"])
    path_cfg = cfg.get("band_path", {})
    structure = Vasprun(vasprun, parse_potcar_file=False).final_structure

    def line_kpoints(points, paths, comment):
        labels, kpts = [], []
        for path in paths:
            for left, right in zip(path[:-1], path[1:]):
                labels.extend([left, right])
                kpts.extend([points[left], points[right]])
        return Kpoints(comment=comment, num_kpts=divisions, style=Kpoints.supported_modes.Line_mode,
                       kpts=kpts, labels=labels, coord_type="Reciprocal")

    try:
        if path_cfg.get("scheme", "seekpath_auto") != "seekpath_auto":
            raise ImportError
        import seekpath
        cell = (structure.lattice.matrix.tolist(), structure.frac_coords.tolist(), [int(site.specie.Z) for site in structure])
        result = seekpath.get_path_orig_cell(cell, with_time_reversal=True,
                                             symprec=float(path_cfg.get("symprec", 0.01)),
                                             angle_tolerance=float(path_cfg.get("angle_tolerance", 5.0)))
        points = {str(k): [float(x) for x in v] for k, v in result["point_coords"].items()}
        paths = [list(pair) for pair in result["path"]]
        display = {x: (r"$\Gamma$" if x.upper() == "GAMMA" else x) for x in points}
        scheme = (f"SeeK-path HPKOT: {result['spacegroup_international']} "
                  f"(No. {result['spacegroup_number']}), {result['bravais_lattice_extended']}")
        kpoints = line_kpoints(points, paths, scheme)
        ratio, source = None, "unavailable"
        if result.get("volume_original_wrt_prim") is not None:
            ratio, source = float(result["volume_original_wrt_prim"]), "seekpath"
        elif result.get("primitive_lattice") is not None:
            prim = _lattice_volume(result["primitive_lattice"])
            ratio, source = (float(structure.volume) / prim if prim > 0 else None), "computed_from_primitive_lattice"
        payload = {"scheme": scheme, "generator": "seekpath.get_path_orig_cell",
                   "seekpath_version": getattr(seekpath, "__version__", "unknown"),
                   "spacegroup_international": result["spacegroup_international"],
                   "spacegroup_number": int(result["spacegroup_number"]),
                   "bravais_lattice": result["bravais_lattice"],
                   "bravais_lattice_extended": result["bravais_lattice_extended"],
                   "input_volume_wrt_primitive": ratio, "volume_ratio_source": source,
                   "input_is_supercell": (abs(ratio - 1) > 0.1) if ratio is not None else None,
                   "display_paths": [[display[x] for x in path] for path in paths],
                   "points": {x: {"display_label": display[x], "fractional_reciprocal_coordinates": points[x]} for x in points}}
    except ImportError:
        kp = HighSymmKpath(structure, path_type="latimer_munro")
        kpoints = Kpoints.automatic_linemode(divisions=divisions, ibz=kp)
        display, index = {}, 1
        for branch in kp.kpath["path"]:
            for label in branch:
                if label in display:
                    continue
                if str(label).upper() in {"GAMMA", "\\GAMMA"} or str(label) == "Γ":
                    display[label] = r"$\Gamma$"
                else:
                    display[label] = f"K{index}"
                    index += 1
        payload = {"scheme": "Latimer-Munro fallback", "generator": "pymatgen",
                   "warning": "Install seekpath for automatic conventional labels.",
                   "display_paths": [[display[x] for x in path] for path in kp.kpath["path"]],
                   "points": {label: {"display_label": display[label],
                                      "fractional_reciprocal_coordinates": [float(x) for x in kp.kpath["kpoints"][label]]}
                              for label in display}}

    output = Path(output)
    kpoints.write_file(output)
    # A changed path invalidates an earlier band run in the same folder.
    signature = hashlib.sha256(output.read_bytes()).hexdigest()
    signature_file = output.parent / "kpath_signature.sha256"
    previous = signature_file.read_text().strip() if signature_file.exists() else ""
    if previous != signature:
        for name in ("OUTCAR", "OSZICAR", "vasprun.xml", "EIGENVAL", "PROCAR", "vasp.out"):
            (output.parent / name).unlink(missing_ok=True)
    write_text(signature_file, signature + "\n")
    write_json(root / "band_kpath.json", payload)
    return payload


# --------------------------------------------------------------------------- magnetism and classification
def prepare_probe(root: Path) -> None:
    """Fixed-structure single point (ISMEAR=0) on the input structure for the metal/non-metal decision."""
    from pymatgen.io.vasp import Kpoints, Poscar
    root = Path(root)
    s = load_settings(root)
    probe = root / "00_electronic_probe"
    probe.mkdir(exist_ok=True)
    structure = Poscar.from_file(root / "POSCAR").structure
    shutil.copy2(root / "POSCAR", probe / "POSCAR")
    shutil.copy2(root / "POTCAR", probe / "POTCAR")
    incar = _incar(root / "01_relax" / "INCAR")
    incar.update({"IBRION": -1, "NSW": 0, "ISIF": 2, "ISMEAR": 0, "SIGMA": 0.05, "LWAVE": False, "LCHARG": False})
    incar.pop("EDIFFG", None)
    incar.write_file(probe / "INCAR")
    Kpoints.automatic_density(structure, int(s["electronic_classification"]["probe_kppa"]), force_gamma=True).write_file(probe / "KPOINTS")


def classify(root: Path, vasprun, source: str) -> dict:
    """Metal if the probe gap is below the threshold; sets the 01_relax smearing accordingly."""
    from pymatgen.io.vasp.outputs import Vasprun
    root = Path(root)
    cfg = load_settings(root)["electronic_classification"]
    run = Vasprun(vasprun, parse_potcar_file=False, parse_projected_eigen=False)
    gap, cbm, vbm, direct = run.eigenvalue_band_properties
    threshold = float(cfg["gap_threshold_eV"])
    if float(gap) < threshold:
        ismear, sigma, label = int(cfg["metal_relax_ismear"]), float(cfg["metal_relax_sigma"]), "metal"
    else:
        ismear, sigma, label = int(cfg["insulator_relax_ismear"]), float(cfg["insulator_relax_sigma"]), "semiconductor_or_insulator"
    incar = _incar(root / "01_relax" / "INCAR")
    incar["ISMEAR"], incar["SIGMA"] = ismear, sigma
    incar.write_file(root / "01_relax" / "INCAR")
    report = {"classification": label, "calculated_gap_eV": float(gap), "gap_threshold_eV": threshold,
              "direct_gap": bool(direct), "vbm_eV": float(vbm), "cbm_eV": float(cbm), "source": source,
              "relax_ISMEAR": ismear, "relax_SIGMA": sigma,
              "warning": "Classification is based on a coarse fixed-structure DFT probe and may change after relaxation."}
    write_json(root / "electronic_classification.json", report)
    return report


def _magnetic_state(structure, base, magnetic, name):
    values = [0.0] * len(structure)
    if name == "fm":
        for i in magnetic:
            values[i] = base[i]
    elif name == "afm_alternating":
        for j, i in enumerate(magnetic):
            values[i] = base[i] * (1 if j % 2 == 0 else -1)
    elif name.startswith("afm_layer_"):
        axis = {"a": 0, "b": 1, "c": 2}[name[-1]]
        ordered = sorted(magnetic, key=lambda i: structure[i].frac_coords[axis])
        for j, i in enumerate(ordered):
            values[i] = base[i] * (1 if j < len(ordered) / 2 else -1)
    elif name == "low_spin_fm":
        for i in magnetic:
            values[i] = min(abs(base[i]), 1.0)
    else:
        raise ValueError(f"Unknown magnetic candidate: {name}")
    return values


def prepare_magnetic_screen(root: Path) -> dict:
    """Collinear FM/AFM candidates on the fixed input structure; identical moment patterns are run once."""
    from pymatgen.io.vasp import Kpoints, Poscar
    root = Path(root)
    s = load_settings(root)
    structure = Poscar.from_file(root / "POSCAR").structure
    base, magnetic = [], []
    for i, site in enumerate(structure):
        m = float(s["initial_moment"].get(site.specie.symbol, 0.0))
        base.append(m)
        if m:
            magnetic.append(i)
    if not magnetic:
        raise RuntimeError("workflow_report says magnetic but no magnetic sites were found")
    names = list(s["magnetic_screening"]["candidates"])
    if s["magnetic_screening"].get("include_low_spin") and "low_spin_fm" not in names:
        names.append("low_spin_fm")
    screen = root / "00_mag_screen"
    screen.mkdir(exist_ok=True)
    seen, manifest = set(), {}
    for name in names:
        values = _magnetic_state(structure, base, magnetic, name)
        key = tuple(round(x, 6) for x in values)
        if key in seen:
            continue
        seen.add(key)
        folder = screen / name
        folder.mkdir(exist_ok=True)
        shutil.copy2(root / "POSCAR", folder / "POSCAR")
        shutil.copy2(root / "POTCAR", folder / "POTCAR")
        incar = _incar(root / "01_relax" / "INCAR")
        incar.update({"IBRION": -1, "NSW": 0, "ISIF": 2, "ISMEAR": 0, "SIGMA": 0.05,
                      "LWAVE": False, "LCHARG": False, "MAGMOM": values})
        incar.pop("EDIFFG", None)
        incar.write_file(folder / "INCAR")
        Kpoints.automatic_density(structure, int(s["magnetic_screening"]["kppa"]), force_gamma=True).write_file(folder / "KPOINTS")
        digest = hashlib.sha256()
        for filename in ("POSCAR", "INCAR", "KPOINTS", "POTCAR"):
            digest.update((folder / filename).read_bytes())
        digest = digest.hexdigest()
        signature_file = folder / "input_signature.sha256"
        if (signature_file.read_text().strip() if signature_file.exists() else "") != digest:
            for filename in ("OUTCAR", "OSZICAR", "vasprun.xml", "WAVECAR", "CHGCAR", "CONTCAR",
                             "EIGENVAL", "DOSCAR", "IBZKPT", "PCDAT", "REPORT", "vasp.out"):
                (folder / filename).unlink(missing_ok=True)
        write_text(signature_file, digest + "\n")
        manifest[name] = {"directory": folder.relative_to(root).as_posix(), "initial_magmom": values}
    write_json(screen / "manifest.json", manifest)
    return manifest


def select_magnetic_state(root: Path) -> dict:
    """Lowest completed candidate wins; its final site moments go to 01_relax."""
    from pymatgen.io.vasp import Outcar, Poscar
    root = Path(root)
    manifest = json.loads((root / "00_mag_screen" / "manifest.json").read_text())
    natoms = len(Poscar.from_file(root / "POSCAR").structure)
    results, valid = {}, []
    for name, item in manifest.items():
        out = root / item["directory"] / "OUTCAR"
        record = {"status": "failed"}
        if out.exists():
            text = out.read_text(errors="ignore")
            energies = re.findall(r"free\s+energy\s+TOTEN\s*=\s*([-+0-9.Ee]+)", text)
            if energies and "General timing and accounting" in text:
                energy = float(energies[-1])
                try:
                    moments = [float(x["tot"]) for x in Outcar(out).magnetization]
                except Exception:
                    moments = item["initial_magmom"]
                if len(moments) != natoms:
                    moments = item["initial_magmom"]
                record = {"status": "completed", "energy_eV": energy, "energy_per_atom_eV": energy / natoms,
                          "final_magmom": moments, "total_moment": sum(moments)}
                valid.append((energy, name, moments))
        results[name] = record
    if not valid:
        raise RuntimeError("No magnetic-screening candidate completed successfully")
    valid.sort()
    energy, winner, moments = valid[0]
    for record in results.values():
        if record["status"] == "completed":
            record["delta_meV_per_atom"] = (record["energy_eV"] - energy) * 1000 / natoms
    incar = _incar(root / "01_relax" / "INCAR")
    incar["MAGMOM"] = moments
    incar.write_file(root / "01_relax" / "INCAR")
    summary = {"winner": winner, "winner_energy_eV": energy, "natoms": natoms, "candidates": results,
               "note": "Screening compares collinear initial states on the same unrelaxed structure."}
    write_json(root / "magnetic_selection.json", summary)
    return summary


def transfer_magmom(outcar, incars) -> int:
    from pymatgen.io.vasp import Outcar
    moments = [float(x["tot"]) for x in Outcar(outcar).magnetization]
    if not moments:
        raise RuntimeError(f"No site magnetization found in {outcar}")
    for name in incars:
        incar = _incar(name)
        incar["MAGMOM"] = moments
        incar.write_file(name)
    return len(moments)


def set_btp2_nbands(root: Path) -> dict:
    """NBANDS of the merged DOS/transport run = multiplier x SCF bands, rounded up to a multiple of 4."""
    root = Path(root)
    hits = re.findall(r"NBANDS\s*=\s*(\d+)", (root / "02_scf" / "OUTCAR").read_text(errors="ignore"))
    if not hits:
        raise RuntimeError("Could not read NBANDS from 02_scf/OUTCAR")
    base = int(hits[-1])
    cfg = load_settings(root)["btp2"]
    target = int(math.ceil(base * float(cfg["nbands_multiplier"]) / 4) * 4)
    stage = root / "03_dos"
    incar = _incar(stage / "INCAR")
    incar["NBANDS"] = target
    incar.write_file(stage / "INCAR")
    old = []
    if (stage / "OUTCAR").exists():
        old = re.findall(r"NBANDS\s*=\s*(\d+)", (stage / "OUTCAR").read_text(errors="ignore"))
    old_nbands = int(old[-1]) if old else None
    if old_nbands is not None and old_nbands != target:
        for name in ("OUTCAR", "OSZICAR", "vasprun.xml", "DOSCAR", "EIGENVAL", "PROCAR", "IBZKPT", "vasp.out"):
            (stage / name).unlink(missing_ok=True)
    return {"scf_NBANDS": base, "multiplier": cfg["nbands_multiplier"], "dos_transport_NBANDS": target,
            "previous_03_dos_NBANDS": old_nbands, "invalidated_old_result": old_nbands is not None and old_nbands != target}


# --------------------------------------------------------------------------- parallel settings
def _set_incar_lines(path: Path, values: dict) -> None:
    keep = [line for line in path.read_text().splitlines()
            if ("=" not in line) or line.split("=", 1)[0].strip().upper() not in values]
    write_text(path, "\n".join(keep + [f"{k} = {v}" for k, v in values.items()]) + "\n")


def tune_parallel(root: Path, stage: str, method: str, tasks: int | None = None) -> dict:
    """KPAR from ranks and irreducible k-points (capped per stage), NCORE from the cell size."""
    from pymatgen.io.vasp import Kpoints, Poscar
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    root = Path(root)
    cfg = load_settings(root)["parallel"]
    folder = root / stage
    tasks = tasks or int(os.environ.get("SLURM_NTASKS", cfg["fallback_tasks"]))
    if tasks < 1:
        raise ValueError("MPI task count must be positive")
    structure = Poscar.from_file(folder / "POSCAR").structure
    natoms = len(structure)
    kp = Kpoints.from_file(folder / "KPOINTS")
    style = str(kp.style).lower()
    if "line" in style:
        nk, grid, kind, cap = max(1, len(kp.kpts)), None, "line", cfg["max_kpar_band"]
    elif kp.num_kpts > 0 or "reciprocal" in style:
        nk, grid, kind, cap = max(1, len(kp.kpts)), None, "explicit_mesh", 1
    else:
        grid = tuple(int(x) for x in kp.kpts[0])
        try:
            nk = len(SpacegroupAnalyzer(structure, symprec=0.01).get_ir_reciprocal_mesh(grid))
        except Exception:
            nk = math.prod(grid)
        kind = "mesh"
        cap = cfg.get("max_kpar_dos", 1) if stage == "03_dos" else cfg["max_kpar"]
    if method == "hse06":
        cap = min(cap, cfg["max_kpar_hse"])
    kpar = max([d for d in range(1, tasks + 1) if tasks % d == 0 and d <= cap and nk % d == 0] or [1])
    group = tasks // kpar
    limit = 8 if natoms >= 40 else 4 if natoms >= 12 else 2
    ncore = next((x for x in (int(v) for v in cfg["preferred_ncore"]) if x <= limit and group % x == 0), 1)
    _set_incar_lines(folder / "INCAR", {"KPAR": kpar, "NCORE": ncore})
    report = {"stage": stage, "method": method, "tasks": tasks, "natoms": natoms, "kpoint_kind": kind, "mesh": grid,
              "irreducible_or_path_kpoints": nk, "KPAR": kpar, "NCORE": ncore, "ranks_per_kgroup": group,
              "rule": "memory-conservative KPAR for line-mode band calculations" if kind == "line"
                      else "heuristic; benchmark representative systems before production"}
    path = root / "parallel_report.json"
    reports = {}
    if path.exists():
        try:
            reports = json.loads(path.read_text())
        except json.JSONDecodeError:
            reports = {}
    reports[stage] = report
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    write_json(tmp, reports)
    os.replace(tmp, path)
    return report


# --------------------------------------------------------------------------- band structure + DOS figure
def plot_band_dos(root: Path, out_dir: Path | None = None) -> dict:
    """band_dos_elements.png, energy_reference.json and band_gap.json from 02_scf, 03_dos and 04_band.

    Both panels share one energy zero: the VBM when every k-point of 02_scf fills the same number of bands
    and the CBM lies above it (checked on the 02_scf, 03_dos and 04_band eigenvalues), else the 02_scf E-fermi.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from pymatgen.electronic_structure.core import Spin
    from pymatgen.io.vasp.outputs import Eigenval, Vasprun

    root = Path(root)
    out_dir = Path(out_dir) if out_dir else root
    out_dir.mkdir(parents=True, exist_ok=True)
    plot_cfg = load_settings(root).get("plot", {})
    emin, emax = [float(x) for x in plot_cfg.get("energy_window_eV", [-4, 4])]
    kpath_info = json.loads((root / "band_kpath.json").read_text()) if (root / "band_kpath.json").exists() else {}
    label_map = {str(k): str(v["display_label"]) for k, v in kpath_info.get("points", {}).items()}

    dos_run = Vasprun(root / "03_dos" / "vasprun.xml", parse_potcar_file=False)
    dos = dos_run.complete_dos
    band_run = Vasprun(root / "04_band" / "vasprun.xml", parse_potcar_file=False)
    bs = band_run.get_band_structure(root / "04_band" / "KPOINTS", line_mode=True)
    fig, (axb, axd) = plt.subplots(1, 2, figsize=(11, 5), gridspec_kw={"width_ratios": [1.5, 1]})

    # 03_dos and 04_band are non-self-consistent runs on the same 02_scf CHGCAR, so their eigenvalues share
    # the 02_scf potential zero; the E-fermi each prints can sit anywhere in an insulator's gap and is not used.
    scf = Eigenval(root / "02_scf" / "EIGENVAL").eigenvalues
    nocc = {spin: (a[:, :, 1] > 0.5).sum(axis=1) for spin, a in scf.items()}
    n_top = {spin: int(n.max()) for spin, n in nocc.items()}
    runs = [scf, dos_run.eigenvalues, band_run.eigenvalues]
    vbm = max(float(e[spin][:, n - 1, 0].max()) for e in runs for spin, n in n_top.items() if n)
    cbm = min(float(e[spin][:, n, 0].min()) for e in runs for spin, n in n_top.items())
    if all(n.min() == n.max() for n in nocc.values()) and cbm > vbm:
        e_ref, ref_name, ref_tex = vbm, "VBM", r"$E-E_{\mathrm{VBM}}$ (eV)"
    else:
        fermi = re.findall(r"E-fermi\s*:\s*(\S+)", (root / "02_scf" / "OUTCAR").read_text(errors="replace"))
        e_ref, ref_name, ref_tex = float(fermi[-1]), "E_F (02_scf)", r"$E-E_F$ (eV)"

    band_colors = {Spin.up: "tab:red", Spin.down: "tab:blue"}
    for spin, bands in bs.bands.items():
        for branch in bs.branches:
            start, end = branch["start_index"], branch["end_index"] + 1
            x = bs.distance[start:end]
            for band in bands[:, start:end]:
                axb.plot(x, band - e_ref, color=band_colors.get(spin, "tab:red"), lw=0.8)
    ticks = []
    for i, kpoint in enumerate(bs.kpoints):
        if kpoint.label:
            distance = float(bs.distance[i])
            raw = str(kpoint.label)
            label = label_map.get(raw, raw.replace("GAMMA", r"$\Gamma$"))
            if ticks and abs(ticks[-1][0] - distance) < 1e-8:
                if label not in ticks[-1][1].split("|"):
                    ticks[-1] = (distance, ticks[-1][1] + "|" + label)
            else:
                ticks.append((distance, label))
    if ticks:
        axb.set_xticks([x for x, _ in ticks], [label for _, label in ticks])
        for x, _ in ticks:
            axb.axvline(x, color="0.8", lw=0.6)
    axb.set_xlim(float(bs.distance[0]), float(bs.distance[-1]))
    axb.margins(x=0)
    axb.set_xlabel("Wave vector")
    axb.set_ylabel(ref_tex)
    axb.set_title(f"{kpath_info.get('scheme', 'high-symmetry')} path (see band_kpath.json)", fontsize=10)

    energies = dos.energies - e_ref
    for spin, values in dos.densities.items():
        signed = values if spin == Spin.up else -values
        axd.fill_betweenx(energies, 0, signed, color="black", alpha=0.10, lw=0)
        axd.plot(signed, energies, color="black", lw=1.4, label="Total" if spin == Spin.up else None)
    colors = plt.cm.tab10.colors
    for i, (element, element_dos) in enumerate(dos.get_element_dos().items()):
        color = colors[i % 10]
        for spin, values in element_dos.densities.items():
            signed = values if spin == Spin.up else -values
            axd.fill_betweenx(energies, 0, signed, color=color, alpha=0.16, lw=0)
            axd.plot(signed, energies, color=color, lw=1, label=str(element) if spin == Spin.up else None)
    for ax in (axb, axd):
        ax.axhline(0, color="0.5", lw=0.8)
        ax.set_ylim(emin, emax)
    # The DOS axis ends at a high percentile of the total DOS in the window so one spike does not flatten the rest.
    window = (energies >= emin) & (energies <= emax)
    samples = []
    for values in dos.densities.values():
        samples.extend(abs(values[window]))
    limit = max(1e-12, float(np.percentile(samples, float(plot_cfg.get("dos_percentile", 99.5)))) * float(plot_cfg.get("dos_margin", 1.1)))
    if Spin.down in dos.densities:
        axd.set_xlim(-limit, limit)
    else:
        axd.set_xlim(0, limit)
    axd.set_xlabel("DOS (states/eV)")
    axd.set_ylabel(ref_tex)
    axd.legend(frameon=False)
    fig.tight_layout()
    figure = out_dir / "band_dos_elements.png"
    fig.savefig(figure, dpi=300)
    plt.close(fig)

    write_json(out_dir / "energy_reference.json",
               {"reference": ref_name, "energy_eV": e_ref, "note": "Common zero of the band and DOS panels."})
    gap = bs.get_band_gap()
    write_json(out_dir / "band_gap.json", gap)
    return {"figure": str(figure), "energy_reference": ref_name, "energy_reference_eV": e_ref,
            "band_gap": gap, "kpath_scheme": kpath_info.get("scheme")}


# --------------------------------------------------------------------------- BoltzTraP2 transport
KB_J_K = 1.380649e-23
HBAR_J_S = 1.054571817e-34
HARTREE_J = 4.3597447222071e-18
ELEMENTARY_CHARGE_C = 1.602176634e-19


def btp2_temperatures(cfg: dict) -> list:
    r = cfg["temperature_range_K"]
    return list(range(int(r["start"]), int(r["stop"]) + 1, int(r["step"])))


def wang_relaxation_times(work: Path, trace, temperatures, dopings, x_factor, nworkers, npts) -> dict:
    """Relaxation time of Wang et al., Phys. Rev. B 107, 035118 (2023), Eq. (13), on the BoltzTraP2-interpolated DOS.

    n_eff = int D f(1-f), eps_bar = int D f(1-f) eps / n_eff, C_el = int D f(1-f) (eps - eps_bar)^2 / (kB T^2),
    tau = x hbar / (2T) sqrt(n_eff / (kB C_el)), S_Wang = -(eps_bar - mu) / (eT).
    The integrals are done in log space with a common scale factor, which cancels in tau.
    """
    import numpy as np
    from BoltzTraP2 import bandlib, fite, serialization
    from BoltzTraP2.units import BOLTZMANN

    data, equivalences, coeffs, _ = serialization.load_calculation(str(work / "interpolation.bt2"))
    eband, vvband, cband = fite.getBTPbands(equivalences, coeffs, data.get_lattvec(), True, nworkers)
    epsilon, dos, _, _ = bandlib.BTPDOS(eband, vvband, cband, npts=npts, Tmin=min(temperatures))
    de = float(epsilon[1] - epsilon[0])
    weight = float(data.dosweight)
    positive = np.isfinite(dos) & (dos > 0)
    if not np.any(positive):
        raise RuntimeError("Interpolated BoltzTraP2 DOS has no positive finite values")
    eps = epsilon[positive]
    log_dos = np.log(weight * dos[positive])
    tiny = np.log(np.finfo(float).tiny)
    out = {}
    for idx, row in enumerate(trace):
        mu = float(row[0]) * 0.5          # BoltzTraP2 writes Ef in Ry; its band energies are in Ha
        T = float(row[1])
        doping = dopings[idx // len(temperatures)]
        kbt = T * BOLTZMANN
        if kbt <= 0:
            raise RuntimeError(f"The Wang et al. model requires T > 0, got T={T}")
        u = np.abs((eps - mu) / (2 * kbt))
        log_window = -2 * u - 2 * np.log1p(np.exp(-2 * u))     # log f(1-f) = log 1/(4 cosh^2((eps-mu)/2kT))
        log_integrand = log_dos + log_window
        scale = float(np.max(log_integrand))
        w = np.exp(log_integrand - scale)
        neff_s = float(w.sum() * de)
        mean = float((w * eps).sum() * de / neff_s)
        cel_s = float((w * (eps - mean) ** 2).sum() * de) / (kbt * kbt)
        if neff_s <= 0 or cel_s <= 0 or not np.isfinite(neff_s + cel_s):
            raise RuntimeError(f"Unresolved DOS moments at T={T}, doping={doping}; increase btp2.tau_dos_bins")
        tau = x_factor * HBAR_J_S / (2 * T) * math.sqrt(neff_s / (KB_J_K * KB_J_K * cel_s))
        if tau <= 0 or not np.isfinite(tau):
            raise RuntimeError(f"Invalid relaxation time at T={T}, doping={doping}")
        log_neff = scale + math.log(neff_s)
        log_cel = math.log(KB_J_K) + scale + math.log(cel_s)
        out[f"T={T:g},doping={doping:.8e}"] = {
            "temperature_K": T, "doping_cm-3": doping, "tau_s": float(tau),
            "yi_wang_seebeck_V_K": float(-(mean - mu) * HARTREE_J / (ELEMENTARY_CHARGE_C * T)),
            "yi_wang_cel_J_K_cell": float(math.exp(log_cel)) if log_cel >= tiny else 0.0,
            "yi_wang_neff_per_cell": float(math.exp(log_neff)) if log_neff >= tiny else 0.0,
            "ln_yi_wang_cel_J_K_cell": float(log_cel), "ln_yi_wang_neff_per_cell": float(log_neff),
            "cel_over_neff_kB": cel_s / neff_s, "moment_evaluation": "log_scaled_fermi_window"}
    return out


def _doping_name(doping: float):
    if doping == 0:
        return "intrinsic", "Intrinsic"
    carrier = "n" if doping < 0 else "p"
    magnitude = f"{abs(doping):.6g}".replace("+", "").replace(".", "p")
    return f"{carrier}_{magnitude}_cm-3", f"{carrier}-type, {abs(doping):.0e} cm$^{{-3}}$"


def _smooth_low_t(values, temperatures, settings, logarithmic=False):
    import numpy as np
    raw = np.asarray(values, dtype=float)
    smoothed = raw.copy()
    if not settings.get("enabled", False):
        return smoothed
    from scipy.signal import savgol_filter
    idx = np.flatnonzero(np.asarray(temperatures) <= float(settings["max_temperature_K"]))
    polyorder = int(settings.get("polyorder", 2))
    window = min(int(settings.get("window_points", 7)), len(idx) if len(idx) % 2 else len(idx) - 1)
    if window < 3 or window <= polyorder:
        return smoothed
    if window % 2 == 0:
        window -= 1
    segment = raw[idx]
    if logarithmic:
        segment = np.log10(np.maximum(segment, np.finfo(float).tiny))
    filtered = savgol_filter(segment, window_length=window, polyorder=polyorder, mode="interp")
    smoothed[idx] = np.power(10.0, filtered) if logarithmic else filtered
    return smoothed


def btp2_postprocess(root: Path, out_dir: Path | None = None) -> dict:
    """Conductivity (S/cm) and Seebeck (BTE and Wang et al.) per doping level from a finished `btp2 dope` run."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    root = Path(root)
    work = root / "05_btp2"
    out_dir = Path(out_dir) if out_dir else work
    cfg = load_settings(root)["btp2"]
    r = cfg["temperature_range_K"]
    if int(r["start"]) <= 0 or int(r["step"]) <= 0 or int(r["stop"]) < int(r["start"]):
        raise ValueError("BTP2 temperature range must have 0 < start <= stop and step > 0")
    condtens = list(work.glob("*.dope.condtens"))
    traces = list(work.glob("*.dope.trace"))
    if len(condtens) != 1 or len(traces) != 1:
        raise RuntimeError(f"Expected one *.dope.condtens and one *.dope.trace in {work}")
    data = np.loadtxt(condtens[0], comments="#", ndmin=2)
    trace = np.loadtxt(traces[0], comments="#", ndmin=2)
    if data.shape[1] < 30:
        raise RuntimeError(f"Unexpected BTP2 condtens format with {data.shape[1]} columns")
    dopings = sorted(float(x) for x in cfg["doping_cm-3"])
    temperatures = [float(x) for x in btp2_temperatures(cfg)]
    if len(data) != len(dopings) * len(temperatures):
        raise RuntimeError("BTP2 row count does not match configured temperatures x doping levels")
    if len(trace) != len(data):
        raise RuntimeError("BoltzTraP2 trace and condtens row counts differ")
    model = cfg.get("relaxation_time_model", "uniform_tau0")
    if model not in ("wang_tau_modern_btp2", "uniform_tau0"):
        raise ValueError("relaxation_time_model must be wang_tau_modern_btp2 or uniform_tau0")
    tau_data = wang_relaxation_times(work, trace, temperatures, dopings, float(cfg.get("wang_x", 0.5)),
                                     int(cfg.get("nworkers", 1)), int(cfg.get("tau_dos_bins", 5000)))
    for entry in tau_data.values():
        if model == "uniform_tau0":
            entry["tau_s"] = float(cfg["uniform_relaxation_time_s"])
        entry["tau_source"] = model

    rows = []
    for idx, row in enumerate(data):
        T = float(row[1])
        doping = dopings[idx // len(temperatures)]      # BTP2 writes every temperature of one doping, then the next
        entry = tau_data[f"T={T:g},doping={doping:.8e}"]
        tau = entry["tau_s"]
        sigma = np.asarray(row[3:12]).reshape(3, 3) * tau / 100.0   # S/m -> S/cm
        seebeck = np.asarray(row[12:21]).reshape(3, 3)
        kappae = np.asarray(row[21:30]).reshape(3, 3) * tau
        rows.append({"temperature_K": T, "doping_cm-3": doping, "tau_s": tau,
                     "sigma_xx_S_cm": sigma[0, 0], "sigma_yy_S_cm": sigma[1, 1], "sigma_zz_S_cm": sigma[2, 2],
                     "sigma_avg_S_cm": np.trace(sigma) / 3,
                     "seebeck_xx_V_K": seebeck[0, 0], "seebeck_yy_V_K": seebeck[1, 1], "seebeck_zz_V_K": seebeck[2, 2],
                     "seebeck_yi_wang_V_K": entry.get("yi_wang_seebeck_V_K", float("nan")),
                     "kappae_xx_W_mK": kappae[0, 0], "kappae_yy_W_mK": kappae[1, 1], "kappae_zz_W_mK": kappae[2, 2]})

    colors = {"n": "tab:blue", "intrinsic": "tab:orange", "p": "tab:green"}
    base = out_dir / "by_doping"
    base.mkdir(parents=True, exist_ok=True)
    xmax = float(r["stop"])
    smoothing = cfg.get("smoothing", {"enabled": False})
    warning = ("C_el and n_eff use Yi Wang's DOS-moment definitions evaluated on modern BoltzTraP2 interpolation; "
               "x still requires validation for this material." if model == "wang_tau_modern_btp2"
               else "Absolute conductivity scales linearly with the user-supplied tau0.")
    manifest = {"output_mode": "one_directory_per_doping", "dopings": []}
    summary = {}
    for doping in dopings:
        sel = [item for item in rows if item["doping_cm-3"] == doping]
        folder_name, title = _doping_name(doping)
        folder = base / folder_name
        folder.mkdir(exist_ok=True)
        carrier = "intrinsic" if doping == 0 else ("n" if doping < 0 else "p")
        color = colors[carrier]
        temps = [item["temperature_K"] for item in sel]
        sigma = [item["sigma_avg_S_cm"] for item in sel]
        s_bte = [(item["seebeck_xx_V_K"] + item["seebeck_yy_V_K"] + item["seebeck_zz_V_K"]) / 3 * 1e6 for item in sel]
        s_wang = [item["seebeck_yi_wang_V_K"] * 1e6 for item in sel]
        sigma_s = _smooth_low_t(sigma, temps, smoothing, logarithmic=True)
        s_bte_s = _smooth_low_t(s_bte, temps, smoothing)
        s_wang_s = _smooth_low_t(s_wang, temps, smoothing)
        for item, a, b, c, d, e in zip(sel, sigma_s, s_bte, s_bte_s, s_wang, s_wang_s):
            item.update({"sigma_avg_smoothed_S_cm": float(a), "seebeck_bte_avg_uV_K": float(b),
                         "seebeck_bte_avg_smoothed_uV_K": float(c), "seebeck_yi_wang_uV_K": float(d),
                         "seebeck_yi_wang_smoothed_uV_K": float(e)})
        with open(folder / "transport_with_tau.csv", "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(sel[0]))
            writer.writeheader()
            writer.writerows(sel)
        write_json(folder / "tau_model.json", {
            "doping_cm-3": doping, "carrier_type": carrier, "tau_model": model,
            "wang_x": cfg.get("wang_x") if model == "wang_tau_modern_btp2" else None,
            "uniform_relaxation_time_s": cfg.get("uniform_relaxation_time_s") if model == "uniform_tau0" else None,
            "temperature_diagnostics": {k: v for k, v in tau_data.items() if v["doping_cm-3"] == doping},
            "smoothing": smoothing, "warning": warning})

        fig, ax = plt.subplots(figsize=(7, 5))
        ax.plot(temps, sigma_s, color=color)
        ax.set_title(title); ax.set_xlabel("Temperature (K)"); ax.set_ylabel("Average conductivity (S/cm)")
        ax.set_xlim(0, xmax); ax.set_yscale("log"); fig.tight_layout()
        fig.savefig(folder / "conductivity_vs_temperature.png", dpi=300); plt.close(fig)
        for values, method, filename in ((s_bte_s, "BTE", "seebeck_BTE_vs_temperature.png"),
                                         (s_wang_s, "Wang et al.", "seebeck_Wang_et_al_vs_temperature.png")):
            fig, ax = plt.subplots(figsize=(7, 5))
            ax.plot(temps, values, color=color); ax.axhline(0, color="0.6", lw=0.8)
            ax.set_title(f"{title} — {method}"); ax.set_xlabel("Temperature (K)")
            ax.set_ylabel(r"Seebeck coefficient ($\mu$V/K)"); ax.set_xlim(0, xmax); fig.tight_layout()
            fig.savefig(folder / filename, dpi=300); plt.close(fig)
        fig, ax = plt.subplots(figsize=(7, 5))
        ax.plot(temps, s_bte_s, color=color, label="BTE")
        ax.plot(temps, s_wang_s, color="0.25", label="Wang et al.")
        ax.axhline(0, color="0.6", lw=0.8); ax.set_title(title)
        ax.set_xlabel("Temperature (K)"); ax.set_ylabel(r"Seebeck coefficient ($\mu$V/K)")
        ax.set_xlim(0, xmax); ax.legend(frameon=False); fig.tight_layout()
        fig.savefig(folder / "seebeck_BTE_vs_Wang_et_al.png", dpi=300); plt.close(fig)
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
        ax1.plot(temps, sigma_s, color=color)
        ax1.set_xlabel("Temperature (K)"); ax1.set_ylabel("Average conductivity (S/cm)")
        ax1.set_xlim(0, xmax); ax1.set_yscale("log")
        ax2.plot(temps, s_bte_s, color=color, label="BTE")
        ax2.plot(temps, s_wang_s, color="0.25", label="Wang et al.")
        ax2.axhline(0, color="0.6", lw=0.8)
        ax2.set_xlabel("Temperature (K)"); ax2.set_ylabel(r"Average Seebeck coefficient ($\mu$V/K)")
        ax2.set_xlim(0, xmax); ax2.legend(frameon=False); fig.suptitle(title); fig.tight_layout()
        fig.savefig(folder / "transport_vs_temperature.png", dpi=300); plt.close(fig)

        manifest["dopings"].append({"doping_cm-3": doping, "carrier_type": carrier,
                                    "directory": folder.relative_to(out_dir).as_posix()})
        at300 = min(sel, key=lambda item: abs(item["temperature_K"] - 300))
        summary[folder_name] = {"T_K": at300["temperature_K"], "sigma_S_cm": float(at300["sigma_avg_S_cm"]),
                                "seebeck_bte_uV_K": at300["seebeck_bte_avg_uV_K"],
                                "seebeck_wang_uV_K": at300["seebeck_yi_wang_uV_K"], "tau_s": at300["tau_s"]}
    write_json(out_dir / "btp2_output_manifest.json", manifest)
    return summary


# --------------------------------------------------------------------------- job script
_RUN_BODY = r'''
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
'''


def run_script(settings: dict) -> str:
    slurm = settings.get("slurm", {})
    header = ["#!/bin/bash",
              f"#SBATCH --job-name={slurm.get('job_name', 'dos-band')}",
              f"#SBATCH --partition={slurm.get('partition', 'short')}",
              f"#SBATCH --nodes={slurm.get('nodes', 1)}",
              f"#SBATCH --ntasks={slurm.get('ntasks', 48)}",
              f"#SBATCH --time={slurm.get('time', '24:00:00')}",
              "#SBATCH --output=slurm-dos-band-%j.out"]
    if slurm.get("mem"):
        header.append(f"#SBATCH --mem={slurm['mem']}")
    if slurm.get("constraint"):
        header.append(f"#SBATCH --constraint={slurm['constraint']}")
    if slurm.get("account"):
        header.append(f"#SBATCH --account={slurm['account']}")
    return "\n".join(header) + "\n" + _RUN_BODY


# --------------------------------------------------------------------------- command line (used by RUN_ME.sh)
def main(argv=None) -> int:
    root = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="print a value of workflow_settings.json (or --file) by dotted key")
    g.add_argument("key"); g.add_argument("--file")
    f = sub.add_parser("flag", help="exit 0 when the value is true")
    f.add_argument("key"); f.add_argument("--file")
    ip = sub.add_parser("inputs", help="rewrite every stage INCAR (or --stage) and workflow_report.json")
    ip.add_argument("--stage")
    m = sub.add_parser("mesh"); m.add_argument("poscar"); m.add_argument("output"); m.add_argument("--kppa", type=int, required=True)
    e = sub.add_parser("expand-mesh"); e.add_argument("kpoints")
    b = sub.add_parser("band-kpoints"); b.add_argument("vasprun"); b.add_argument("output")
    sub.add_parser("probe")
    c = sub.add_parser("classify"); c.add_argument("vasprun"); c.add_argument("--source", required=True)
    sub.add_parser("mag-prepare")
    sub.add_parser("mag-candidates")
    sub.add_parser("mag-select")
    t = sub.add_parser("transfer-magmom"); t.add_argument("outcar"); t.add_argument("incars", nargs="+")
    sub.add_parser("btp2-nbands")
    sub.add_parser("btp2-temperatures")
    sub.add_parser("btp2-dopings")
    tp = sub.add_parser("tune"); tp.add_argument("stage"); tp.add_argument("--method", required=True); tp.add_argument("--tasks", type=int)
    s = sub.add_parser("incar-set"); s.add_argument("incar"); s.add_argument("pairs", nargs="+", help="KEY=VALUE")
    sub.add_parser("scf-stabilize")
    v = sub.add_parser("converged"); v.add_argument("vasprun")
    pl = sub.add_parser("plot"); pl.add_argument("calc_dir", nargs="?")
    sub.add_parser("btp2-post")
    a = p.parse_args(argv)

    if a.cmd in ("get", "flag"):
        data = json.loads((root / a.file).read_text()) if a.file else load_settings(root)
        value = _settings_value(data, a.key)
        if a.cmd == "flag":
            return 0 if value else 1
        print(value if isinstance(value, str) else json.dumps(value))
    elif a.cmd == "inputs":
        print(json.dumps(write_inputs(root, only=a.stage), indent=2))
    elif a.cmd == "mesh":
        mesh_kpoints(a.poscar, a.output, a.kppa)
    elif a.cmd == "expand-mesh":
        print(json.dumps(expand_mesh(a.kpoints), indent=2))
    elif a.cmd == "band-kpoints":
        print(band_kpoints(root, a.vasprun, a.output)["scheme"])
    elif a.cmd == "probe":
        prepare_probe(root)
    elif a.cmd == "classify":
        print(json.dumps(classify(root, a.vasprun, a.source), indent=2))
    elif a.cmd == "mag-prepare":
        print(f"Prepared {len(prepare_magnetic_screen(root))} magnetic candidates")
    elif a.cmd == "mag-candidates":
        print("\n".join(json.loads((root / "00_mag_screen" / "manifest.json").read_text())))
    elif a.cmd == "mag-select":
        summary = select_magnetic_state(root)
        print(json.dumps({"winner": summary["winner"], "energy_eV": summary["winner_energy_eV"]}, indent=2))
    elif a.cmd == "transfer-magmom":
        print(f"Transferred {transfer_magmom(a.outcar, a.incars)} site moments to {len(a.incars)} INCAR files")
    elif a.cmd == "btp2-nbands":
        print(json.dumps(set_btp2_nbands(root)))
    elif a.cmd == "btp2-temperatures":
        print(",".join(str(x) for x in btp2_temperatures(load_settings(root)["btp2"])))
    elif a.cmd == "btp2-dopings":
        print(",".join(str(x) for x in load_settings(root)["btp2"]["doping_cm-3"]))
    elif a.cmd == "tune":
        print(json.dumps(tune_parallel(root, a.stage, a.method, a.tasks), indent=2))
    elif a.cmd == "incar-set":
        from pymatgen.io.vasp import Incar
        incar = Incar.from_file(a.incar)
        for pair in a.pairs:
            key, value = pair.split("=", 1)
            incar[key.strip().upper()] = Incar.proc_val(key.strip().upper(), value.strip())
        incar.write_file(a.incar)
    elif a.cmd == "scf-stabilize":
        path = root / "02_scf" / "INCAR"
        incar = _incar(path)
        incar.pop("ISTART", None)
        incar.update({"ICHARG": 1, "ISMEAR": 0, "SIGMA": 0.05, "ALGO": "Normal", "NELM": 200,
                      **mixing_for(load_settings(root)), "LMAXMIX": 6, "LREAL": "Auto"})
        incar.write_file(path)
    elif a.cmd == "converged":
        from pymatgen.io.vasp.outputs import Vasprun
        try:
            run = Vasprun(a.vasprun, parse_dos=False, parse_eigen=False)
        except Exception:
            return 1
        return 0 if run.converged_electronic else 1
    elif a.cmd == "plot":
        target = Path(a.calc_dir).resolve() if a.calc_dir else root
        info = plot_band_dos(target)
        print(json.dumps({"energy_reference": info["energy_reference"], "band_gap": info["band_gap"]}, indent=2, default=str))
    elif a.cmd == "btp2-post":
        print(json.dumps(btp2_postprocess(root), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
