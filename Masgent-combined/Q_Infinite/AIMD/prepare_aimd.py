#!/usr/bin/env python3
"""Prepare, restart, and finalize segmented VASP AIMD calculations."""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

try:  # optional: symmetry-based site classification; falls back to local environments
    import spglib
except ImportError:  # pragma: no cover - depends on the cluster Python
    spglib = None

from merge_xdatcar import compatible, merge_xdatcar_files, read_xdatcar

Q_INFINITE_ROOT = Path(__file__).resolve().parents[1]
if str(Q_INFINITE_ROOT) not in sys.path:
    sys.path.insert(0, str(Q_INFINITE_ROOT))
from common.mp_credentials import get_mp_api_key


MERGED_XDATCAR = "XDATCAR_merged"


SEGMENT_OUTPUT_FILES = (
    "XDATCAR", "CONTCAR", "OSZICAR", "OUTCAR", "REPORT", "vasp.out",
    "vasprun.xml", "vaspout.h5"
)

FATAL_PATTERNS = {
    "brmix": re.compile(r"BRMIX:\s*very serious problems", re.IGNORECASE),
    "edddav": re.compile(r"EDDDAV:|Call to ZHEGV failed", re.IGNORECASE),
    "zbrent": re.compile(r"ZBRENT:\s*fatal error", re.IGNORECASE),
    "vasp_internal_error": re.compile(r"VERY BAD NEWS|internal error in subroutine", re.IGNORECASE),
    "insufficient_bands": re.compile(r"TOO FEW BANDS|number of bands is not sufficient", re.IGNORECASE),
    "mpi_initialization": re.compile(
        r"pmix_init failed|PMIX ERROR|OMPI was not built with SLURM's PMI support", re.IGNORECASE
    ),
}


def _central_defaults(config: dict) -> None:
    """Fill what the config leaves out from the central parameter set (common/vasp_parameter_sets.json): the +U parameters
    and candidate cations, the magnetic elements and their initial moments. A key the config does write wins."""
    from common.vasp_provenance import hubbard_l, hubbard_u, initial_magmom, magnetic_elements, load_parameter_set
    import os
    u, l = hubbard_u(), hubbard_l()
    j = (load_parameter_set(os.environ.get("Q_INFINITE_VASP_PARAMETER_SET") or "mp_compat_pbe_u_2026") or {}).get("j_eV", {})
    setup = config.setdefault("pbe_u", {})
    setup.setdefault("parameters", {e: {"L": int(l.get(e, 2)), "U": float(v), "J": float(j.get(e, 0.0))} for e, v in u.items()})
    setup.setdefault("candidate_elements", list(u))
    mag = config.setdefault("magnetism", {})
    mag.setdefault("magnetic_elements", magnetic_elements("aimd"))
    mag.setdefault("initial_moments", initial_magmom("aimd"))


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        config = json.load(handle)
    if int(config["nblock"]) != 1:
        raise ValueError("This workflow currently requires nblock=1 so frames equal ionic steps.")
    if int(config["equilibration_steps"]) >= int(config["target_steps"]):
        raise ValueError("equilibration_steps must be smaller than target_steps.")
    defect_operations(config.get("defect", {"mode": "pristine"}))
    _central_defaults(config)
    scheduler = config.get("scheduler", {})
    if scheduler.get("auto_ncore", False):
        ntasks = int(scheduler["ntasks"])
        kpar = int(config["incar"].get("KPAR", 1))
        available = ntasks // kpar if kpar and ntasks % kpar == 0 else 0
        candidates = [
            int(value) for value in scheduler.get("ncore_candidates", [4, 6, 8, 12, 16])
            if int(value) > 0 and available and available % int(value) == 0
        ]
        if not candidates:
            raise ValueError(f"No configured NCORE candidate divides ntasks/KPAR={available}.")
        preferred = int(scheduler.get("preferred_ncore", 8))
        config["incar"]["NCORE"] = min(candidates, key=lambda value: (abs(value - preferred), -value))
    return config


def parse_poscar(path: Path) -> tuple[list[str], list[int]]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 7:
        raise ValueError(f"POSCAR is incomplete: {path}")
    symbols = lines[5].split()
    try:
        counts = [int(value) for value in lines[6].split()]
    except ValueError as exc:
        raise ValueError("VASP 5 POSCAR with element symbols on line 6 is required.") from exc
    if len(symbols) != len(counts):
        raise ValueError("POSCAR element/count columns do not match.")
    return symbols, counts


DEFECT_TYPES = ("vacancy", "interstitial")
DEFAULT_INTERSTITIAL_MIN_DISTANCE_A = 1.5
DEFAULT_SYMPREC = 0.01
DEFAULT_ENVIRONMENT_CUTOFF_A = 3.5
DEFAULT_ENVIRONMENT_TOLERANCE_A = 0.1
COUNT_KEYS = ("count", "fraction", "per_formula_unit")


class AmbiguousSiteError(ValueError):
    """Several inequivalent site types exist and the configuration did not pick one."""


def defect_operations(defect: dict) -> list[dict]:
    """Normalise a ``defect`` config block into an ordered, validated operation list.

    Accepted forms: ``{"mode": "pristine"}``; a single operation written inline
    (``{"mode": "vacancy"|"interstitial", ...}``); or
    ``{"mode": "custom", "operations": [{"type": ...}, ...]}`` for any combination.

    How many defects an operation makes: ``count`` (default 1), ``fraction`` (share
    of the atoms of ``element`` in the supercell) or ``per_formula_unit`` (e.g. the
    delta of La2NiO4+delta); at most one of them.
    Vacancy site: ``site_index`` | ``site_type`` | ``wyckoff``; interstitial site:
    ``frac_coords`` | ``between`` | ``site_type``.  Without any, the site type is
    chosen automatically when there is only one, otherwise the run stops and lists them.
    """
    mode = str(defect.get("mode", "pristine")).lower()
    if mode == "pristine":
        if defect.get("operations"):
            raise ValueError("defect.operations requires defect.mode=custom.")
        return []
    if mode == "custom":
        raw = defect.get("operations")
        if not isinstance(raw, list) or not raw:
            raise ValueError("defect.mode=custom requires a nonempty defect.operations list.")
        operations = [dict(item) for item in raw]
    elif mode in DEFECT_TYPES:
        operations = [{**defect, "type": mode}]
    else:
        raise ValueError(f"defect.mode must be pristine, custom, or one of {', '.join(DEFECT_TYPES)}.")
    for number, operation in enumerate(operations):
        kind = str(operation.get("type", "")).lower()
        operation["type"] = kind
        label = f"defect operation {number} ({kind or 'missing type'})"
        if kind not in DEFECT_TYPES:
            raise ValueError(f"{label}: type must be one of {', '.join(DEFECT_TYPES)}.")
        if not str(operation.get("element", "")).strip():
            raise ValueError(f"{label}: element is required.")
        counts = [key for key in COUNT_KEYS if key in operation]
        if len(counts) > 1:
            raise ValueError(f"{label}: give at most one of {', '.join(COUNT_KEYS)}.")
        if "count" in operation and int(operation["count"]) < 1:
            raise ValueError(f"{label}: count must be at least 1.")
        for key in ("fraction", "per_formula_unit"):
            if key in operation and float(operation[key]) <= 0:
                raise ValueError(f"{label}: {key} must be positive.")
        if kind == "vacancy":
            chosen = [key for key in ("site_index", "site_type", "wyckoff") if key in operation]
            if len(chosen) > 1:
                raise ValueError(f"{label}: give at most one of site_index, site_type, wyckoff.")
            if "site_index" in operation:
                if int(operation["site_index"]) < 0:
                    raise ValueError(f"{label}: site_index must be nonnegative.")
                if counts and int(operation.get("count", 0)) != 1:
                    raise ValueError(f"{label}: site_index selects one atom; use site_type for several.")
            if "site_type" in operation and int(operation["site_type"]) < 0:
                raise ValueError(f"{label}: site_type must be nonnegative.")
        else:
            explicit = [key for key in ("frac_coords", "between") if key in operation]
            if len(explicit) > 1:
                raise ValueError(f"{label}: give at most one of frac_coords or between.")
            if explicit and "site_type" in operation:
                raise ValueError(f"{label}: site_type cannot be combined with {explicit[0]}.")
            if explicit and counts and int(operation.get("count", 0)) != 1:
                raise ValueError(f"{label}: an explicit position places exactly one atom.")
            if "frac_coords" in operation and len(operation["frac_coords"]) != 3:
                raise ValueError(f"{label}: frac_coords needs three numbers.")
            if "between" in operation:
                pair = operation["between"]
                if len(pair) != 2 or any(len(site) != 2 for site in pair):
                    raise ValueError(f"{label}: between must be [[element, index], [element, index]].")
            if int(operation.get("site_type", 0)) < 0:
                raise ValueError(f"{label}: site_type must be nonnegative.")
    return operations


def defect_atom_delta(defect: dict) -> int:
    """Best-effort net change in atom count from the config alone.

    Operations sized by ``fraction``/``per_formula_unit`` need the structure and are
    not counted here; the exact figure is in ``defect_report.json``.
    """
    delta = 0
    for operation in defect_operations(defect):
        if "fraction" in operation or "per_formula_unit" in operation:
            continue
        delta += {"vacancy": -1, "interstitial": 1}[operation["type"]] * int(operation.get("count", 1))
    return delta


def nearest_atom_distances(points: np.ndarray, atoms: np.ndarray, lattice: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return periodic distance (A) and atom index of the nearest atom for each fractional point."""
    points = np.atleast_2d(points)
    if len(atoms) == 0:
        return np.full(len(points), np.inf), np.full(len(points), -1)
    shifts = np.array(list(itertools.product((-1.0, 0.0, 1.0), repeat=3)))
    distances = np.empty(len(points))
    nearest = np.empty(len(points), dtype=int)
    chunk = max(1, int(4_000_000 // (len(atoms) * 27)))
    for start in range(0, len(points), chunk):
        delta = points[start:start + chunk, None, :] - atoms[None, :, :]
        delta -= np.round(delta)
        images = (delta[:, :, None, :] + shifts[None, None, :, :]) @ lattice
        norms = np.linalg.norm(images, axis=-1).min(axis=2)
        nearest[start:start + chunk] = norms.argmin(axis=1)
        distances[start:start + chunk] = norms.min(axis=1)
    return distances, nearest


def neighbour_symbols(
    point: np.ndarray, atoms: np.ndarray, symbols: list[str], lattice: np.ndarray, cutoff: float
) -> list[str]:
    shifts = np.array(list(itertools.product((-1.0, 0.0, 1.0), repeat=3)))
    delta = point[None, :] - atoms
    delta -= np.round(delta)
    norms = np.linalg.norm((delta[:, None, :] + shifts[None, :, :]) @ lattice, axis=-1).min(axis=1)
    return sorted(symbol for symbol, value in zip(symbols, norms) if value <= cutoff)


_IMAGE_SHIFTS = np.array(list(itertools.product((-1.0, 0.0, 1.0), repeat=3)))


def refine_void(
    point: np.ndarray, atoms: np.ndarray, lattice: np.ndarray, start_step: float = 0.25,
    final_step: float = 1e-3, max_travel: float = 1.0,
) -> tuple[np.ndarray, float]:
    """Polish a grid peak to the local maximum of the nearest-atom distance (compass search).

    The point never moves more than ``max_travel`` from where it started, so only
    atoms within ``value + 2 * max_travel`` of the start can ever be its nearest
    neighbour (the distance field is 1-Lipschitz); the rest are dropped for speed.
    """
    directions = np.array([d for d in itertools.product((-1.0, 0.0, 1.0), repeat=3) if any(d)])
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    inverse = np.linalg.inv(lattice)
    origin = np.asarray(point, dtype=float) % 1.0
    best = origin.copy()
    value = float(nearest_atom_distances(best, atoms, lattice)[0][0])
    separation = atoms - origin
    separation -= np.round(separation)
    reach = np.linalg.norm(
        (separation[:, None, :] + _IMAGE_SHIFTS[None, :, :]) @ lattice, axis=-1
    ).min(axis=1)
    atoms = atoms[reach <= value + 2 * max_travel + 0.1]
    step = start_step
    while step > final_step:
        trials = (best + step * directions @ inverse) % 1.0
        offset = trials - origin
        offset -= np.round(offset)
        trials = trials[np.linalg.norm(offset @ lattice, axis=1) <= max_travel]
        if len(trials):
            distances, _ = nearest_atom_distances(trials, atoms, lattice)
            top = int(distances.argmax())
            if distances[top] > value + 1e-9:
                best, value = trials[top], float(distances[top])
                continue
        step *= 0.5
    return best, value


def interstitial_site_types(
    atoms: np.ndarray, symbols: list[str], lattice: np.ndarray, spacing: float = 0.5,
    min_distance: float = DEFAULT_INTERSTITIAL_MIN_DISTANCE_A, merge_radius: float = 1.0,
    shell: float = 0.3, tolerance: float = 0.08,
) -> list[dict]:
    """Find interstitial voids without any user coordinates.

    Voids are the periodic local maxima of the distance-to-nearest-atom map on a
    grid.  They are grouped into site types by (void radius, surrounding species),
    so symmetry-equivalent voids share a type.  Types are sorted by void radius,
    largest first; a type is ``{"distance", "neighbours", "sites": [frac, ...]}``.
    """
    mesh = [max(2, int(math.ceil(np.linalg.norm(vector) / spacing))) for vector in lattice]
    axes = [np.arange(count) / count for count in mesh]
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    distances, _ = nearest_atom_distances(grid, atoms, lattice)
    field = distances.reshape(mesh)
    is_peak = np.ones(mesh, dtype=bool)
    for shift in itertools.product((-1, 0, 1), repeat=3):
        if any(shift):
            is_peak &= field >= np.roll(field, shift, axis=(0, 1, 2))
    is_peak &= field >= min_distance
    flat = np.flatnonzero(is_peak.ravel())
    flat = flat[np.argsort(-distances[flat], kind="stable")]
    kept: list[int] = []
    for index in flat:
        if kept and nearest_atom_distances(grid[index], grid[kept], lattice)[0][0] < merge_radius:
            continue
        kept.append(int(index))
    types: list[dict] = []
    refined: list[np.ndarray] = []
    for index in kept:
        position, distance = refine_void(grid[index], atoms, lattice)
        if refined and nearest_atom_distances(position, np.array(refined), lattice)[0][0] < 0.1:
            continue  # two grid peaks converged onto the same void
        refined.append(position)
        neighbours = neighbour_symbols(position, atoms, symbols, lattice, distance + shell)
        for entry in types:
            if entry["neighbours"] == neighbours and abs(entry["distance"] - distance) <= tolerance:
                entry["sites"].append(position)
                break
        else:
            types.append({"distance": distance, "neighbours": neighbours, "sites": [position]})
    types.sort(key=lambda entry: -entry["distance"])
    return types


def describe_site_types(types: list[dict]) -> list[dict]:
    rows = []
    for number, entry in enumerate(types):
        counts: dict[str, int] = {}
        for symbol in entry["neighbours"]:
            counts[symbol] = counts.get(symbol, 0) + 1
        rows.append({
            "site_type": number, "void_distance_A": round(entry["distance"], 3),
            "coordination": counts, "site_count": len(entry["sites"]),
            "example_frac_coords": [round(float(v), 4) for v in entry["sites"][0]],
        })
    return rows


def atom_environment(
    frac: np.ndarray, species: list[str], lattice: np.ndarray, index: int, cutoff: float
) -> dict[str, np.ndarray]:
    """Sorted periodic distances to each species within ``cutoff`` of atom ``index``."""
    delta = frac - frac[index]
    delta -= np.round(delta)
    distances = np.linalg.norm((delta[:, None, :] + _IMAGE_SHIFTS[None, :, :]) @ lattice, axis=-1).ravel()
    owners = np.repeat(np.asarray(species), len(_IMAGE_SHIFTS))
    keep = (distances > 1e-6) & (distances <= cutoff)
    return {
        str(symbol): np.sort(distances[keep][owners[keep] == symbol])
        for symbol in sorted(set(owners[keep]))
    }


def same_environment(first: dict, second: dict, tolerance: float) -> bool:
    if first.keys() != second.keys():
        return False
    return all(
        len(first[key]) == len(second[key]) and np.allclose(first[key], second[key], atol=tolerance)
        for key in first
    )


def format_environment(environment: dict[str, np.ndarray]) -> str:
    parts = []
    for symbol, values in environment.items():
        low, high = float(values.min()), float(values.max())
        span = f"{low:.2f}" if high - low < 0.02 else f"{low:.2f}-{high:.2f}"
        parts.append(f"{symbol}x{len(values)} @{span}A")
    return ", ".join(parts)


def vacancy_site_types(
    frac: np.ndarray, species: list[str], lattice: np.ndarray, element: str,
    symprec: float = DEFAULT_SYMPREC, cutoff: float = DEFAULT_ENVIRONMENT_CUTOFF_A,
    tolerance: float = DEFAULT_ENVIRONMENT_TOLERANCE_A,
) -> dict:
    """Group the atoms of ``element`` into physically distinct site types.

    With spglib the exact symmetry orbits are used.  A supercell can split one
    physical site into several orbits (same Wyckoff letter, identical surroundings),
    so orbits with the same letter *and* the same local environment are merged;
    different environments never merge even if the letter is the same.  Without
    spglib, or for a distorted P1 structure, the local environment alone decides.
    Types are ordered by population (largest first), then Wyckoff letter.
    """
    members = [index for index, symbol in enumerate(species) if symbol == element]
    if not members:
        raise ValueError(f"element {element} is absent from the structure.")
    method, spacegroup, letters, orbits, ratio = "environment", None, {}, {i: i for i in members}, None
    if spglib is not None:
        order = sorted(set(species))
        numbers = [order.index(symbol) + 1 for symbol in species]
        try:
            dataset = spglib.get_symmetry_dataset((np.asarray(lattice), np.asarray(frac), numbers), symprec=symprec)
        except Exception:  # spglib failures must never block the workflow
            dataset = None
        if dataset is not None:
            read = (lambda key: getattr(dataset, key)) if hasattr(dataset, "wyckoffs") else (lambda key: dataset[key])
            wyckoffs, equivalent = read("wyckoffs"), read("equivalent_atoms")
            method = "symmetry"
            spacegroup = f"{read('international')} (#{read('number')})"
            letters = {i: str(wyckoffs[i]) for i in members}
            orbits = {i: int(equivalent[i]) for i in members}
            ratio = len(read("std_types")) / len(species)
    grouped: dict[int, list[int]] = {}
    for index in members:
        grouped.setdefault(orbits[index], []).append(index)
    types: list[dict] = []
    for orbit in grouped.values():
        environment = atom_environment(frac, species, lattice, orbit[0], cutoff)
        letter = letters.get(orbit[0])
        for entry in types:
            if entry["wyckoff"] == letter and same_environment(entry["environment"], environment, tolerance):
                entry["members"].extend(orbit)
                break
        else:
            types.append({"wyckoff": letter, "environment": environment, "members": list(orbit)})
    for entry in types:
        entry["members"].sort()
        entry["multiplicity"] = int(round(len(entry["members"]) * ratio)) if ratio else None
        values = np.concatenate(list(entry["environment"].values())) if entry["environment"] else np.array([np.nan])
        entry["nearest_A"] = float(values.min())
    types.sort(key=lambda entry: (-len(entry["members"]), entry["wyckoff"] or "~", entry["nearest_A"]))
    return {"method": method, "spacegroup": spacegroup, "types": types}


def describe_vacancy_types(catalogue: dict, element: str) -> list[dict]:
    return [
        {
            "site_type": number, "element": element,
            "wyckoff": (f"{entry['multiplicity']}{entry['wyckoff']}" if entry["multiplicity"] else entry["wyckoff"]),
            "site_count": len(entry["members"]),
            "environment": format_environment(entry["environment"]),
            "example_site_index": None,
        }
        for number, entry in enumerate(catalogue["types"])
    ]


def format_site_table(rows: list[dict], title: str, columns: list[tuple[str, str]]) -> str:
    widths = [max(len(header), *(len(str(row.get(key, ""))) for row in rows)) for key, header in columns]
    lines = [title, "  ".join(header.ljust(width) for (_, header), width in zip(columns, widths))]
    lines += ["  ".join(str(row.get(key, "")).ljust(width) for (key, _), width in zip(columns, widths)) for row in rows]
    return "\n".join(lines)


VACANCY_COLUMNS = [
    ("site_type", "site_type"), ("wyckoff", "wyckoff"), ("site_count", "sites"), ("environment", "environment"),
]
INTERSTITIAL_COLUMNS = [
    ("site_type", "site_type"), ("void_distance_A", "void_A"), ("site_count", "sites"),
    ("coordination_text", "environment"),
]


def interstitial_rows(types: list[dict]) -> list[dict]:
    rows = describe_site_types(types)
    for row in rows:
        row["coordination_text"] = ", ".join(f"{k}x{v}" for k, v in row["coordination"].items())
    return rows


def defect_count(operation: dict, element_atoms: int, formula_units: int, label: str) -> int:
    if "fraction" in operation:
        count = int(round(float(operation["fraction"]) * element_atoms))
    elif "per_formula_unit" in operation:
        count = int(round(float(operation["per_formula_unit"]) * formula_units))
    else:
        count = int(operation.get("count", 1))
    if count < 1:
        raise ValueError(
            f"{label}: the requested concentration rounds to zero defects in this supercell "
            f"({element_atoms} {operation['element']} atoms, {formula_units} formula units); "
            "use a larger supercell or a larger value."
        )
    return count


def apply_defect(path: Path, config: dict) -> dict:
    """Apply the configured defect operations to a generated VASP 5 POSCAR in place.

    Site types are classified on the *unmodified* POSCAR, and ``site_index`` always
    refers to it (index within the element's block), so operations never shift each
    other's targets.  Several defects of one operation are spread as far apart as the
    chosen site type allows.
    """
    defect = config.get("defect", {"mode": "pristine"})
    operations = defect_operations(defect)
    charge = int(defect.get("charge", 0))
    if not operations:
        return {"mode": "pristine", "removed_atoms": 0, "added_atoms": 0, "charge": charge, "operations": []}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    structure = parse_poscar_structure(path)
    lattice = structure["lattice"]
    species = list(structure["species"])
    frac = structure["frac_coords"]
    coordinate_line = 8 if lines[7].strip().lower().startswith("s") else 7
    selective = coordinate_line == 8
    tails = [
        " ".join(lines[coordinate_line + 1 + index].split()[3:]) for index in range(len(species))
    ]
    if selective:
        tails = [tail or "T T T" for tail in tails]
    original = {symbol: [i for i, item in enumerate(species) if item == symbol] for symbol in structure["symbols"]}
    formula_units = math.gcd(*structure["counts"]) if len(structure["counts"]) > 1 else structure["counts"][0]
    removed: set[int] = set()
    added: list[tuple[str, np.ndarray, str]] = []
    records: list[dict] = []
    concentration: list[dict] = []
    interstitial_catalogue: list[dict] | None = None
    vacancy_catalogues: dict[tuple, dict] = {}
    strict = bool(defect.get("require_site_choice", False))
    warnings: list[str] = []

    def site(element: str, index: int, label: str) -> int:
        members = original.get(element)
        if not members:
            raise ValueError(f"{label}: element {element} is absent from {path}.")
        if index >= len(members):
            raise ValueError(f"{label}: site_index={index} exceeds {element} count={len(members)}.")
        return members[index]

    def current_positions() -> np.ndarray:
        kept = [frac[i] for i in range(len(species)) if i not in removed]
        return np.array(kept + [position for _, position, _ in added]).reshape(-1, 3)

    for number, operation in enumerate(operations):
        kind, element = operation["type"], operation["element"]
        label = f"defect operation {number} ({kind} {element})"
        element_atoms = len(original.get(element, []))
        copies = defect_count(operation, element_atoms, formula_units, label)
        concentration.append({
            "type": kind, "element": element, "count": copies,
            "fraction_of_element_atoms": round(copies / element_atoms, 5) if element_atoms else None,
            "per_formula_unit": round(copies / formula_units, 5),
            "requested": {key: operation[key] for key in COUNT_KEYS if key in operation} or {"count": 1},
        })
        for copy_number in range(copies):
            record = {"type": kind, "element": element}
            if kind == "vacancy":
                if "site_index" in operation:
                    index = int(operation["site_index"])
                    target = site(element, index, label)
                else:
                    options = (
                        float(operation.get("symprec", DEFAULT_SYMPREC)),
                        float(operation.get("neighbour_cutoff", DEFAULT_ENVIRONMENT_CUTOFF_A)),
                        float(operation.get("tolerance", DEFAULT_ENVIRONMENT_TOLERANCE_A)),
                    )
                    key = (element, *options)
                    if key not in vacancy_catalogues:
                        vacancy_catalogues[key] = vacancy_site_types(frac, species, lattice, element, *options)
                    catalogue = vacancy_catalogues[key]
                    types = catalogue["types"]
                    table = format_site_table(
                        describe_vacancy_types(catalogue, element),
                        f"{element} has {len(types)} inequivalent site types ({catalogue['method']} classification):",
                        VACANCY_COLUMNS,
                    )
                    if "wyckoff" in operation:
                        wanted = str(operation["wyckoff"]).strip().lower()
                        matches = [
                            t for t, entry in enumerate(types)
                            if entry["wyckoff"] and wanted in (
                                entry["wyckoff"].lower(), f"{entry['multiplicity']}{entry['wyckoff']}".lower()
                            )
                        ]
                        if not matches:
                            raise ValueError(f"{label}: no site with wyckoff={operation['wyckoff']!r}.\n{table}")
                        if len(matches) > 1:
                            raise AmbiguousSiteError(
                                f"{label}: wyckoff={operation['wyckoff']!r} matches {len(matches)} distinct "
                                f"environments; choose with site_type.\n{table}"
                            )
                        site_type = matches[0]
                    elif "site_type" in operation:
                        site_type = int(operation["site_type"])
                        if site_type >= len(types):
                            raise ValueError(f"{label}: site_type={site_type} does not exist.\n{table}")
                    elif len(types) == 1:
                        site_type = 0
                    else:
                        if strict:
                            raise AmbiguousSiteError(
                                f"{label}: {element} has several inequivalent sites; set site_type "
                                f"(or wyckoff) to choose one.\n{table}"
                            )
                        site_type = 0
                        note = (
                            f"{label}: {element} has {len(types)} inequivalent site types and none was "
                            f"chosen, so the most populous one (site_type 0) was used. Set site_type or "
                            f"wyckoff to choose another.\n{table}"
                        )
                        if note not in warnings:
                            warnings.append(note)
                        record["site_selection"] = "automatic"
                    entry = types[site_type]
                    free = [member for member in entry["members"] if member not in removed]
                    if not free:
                        raise ValueError(f"{label}: every site of site_type={site_type} is already removed.")
                    others = [frac[i] for i in sorted(removed)]
                    if others:
                        gaps, _ = nearest_atom_distances(frac[free], np.array(others), lattice)
                        target = free[int(gaps.argmax())]
                        record["distance_to_nearest_other_vacancy_A"] = round(float(gaps.max()), 3)
                    else:
                        target = free[0]
                    index = original[element].index(target)
                    record.update({
                        "site_type": site_type, "wyckoff": entry["wyckoff"], "multiplicity": entry["multiplicity"],
                        "environment": format_environment(entry["environment"]),
                        "site_type_population": len(entry["members"]), "classification": catalogue["method"],
                    })
                if target in removed:
                    raise ValueError(f"{label}: {element} site {index} was already removed.")
                removed.add(target)
                record.update({"site_index": index, "position_frac": [round(float(v), 6) for v in frac[target]]})
            else:
                minimum = float(operation.get("min_distance", DEFAULT_INTERSTITIAL_MIN_DISTANCE_A))
                if "between" not in operation and "frac_coords" not in operation:
                    if interstitial_catalogue is None:
                        # Classified on the pristine structure, like vacancies: a vacancy made in
                        # this run must not show up as the "largest void".
                        interstitial_catalogue = interstitial_site_types(
                            frac, species, lattice, float(operation.get("grid_spacing", 0.5)), minimum,
                        )
                    catalogue = interstitial_catalogue
                    table = format_site_table(
                        interstitial_rows(catalogue),
                        f"{len(catalogue)} interstitial site types (void radius >= {minimum:g} A):",
                        INTERSTITIAL_COLUMNS,
                    )
                    if not catalogue:
                        raise ValueError(f"{label}: no void with radius >= {minimum:g} A exists; lower min_distance.")
                    if "site_type" in operation:
                        site_type = int(operation["site_type"])
                        if site_type >= len(catalogue):
                            raise ValueError(f"{label}: site_type={site_type} does not exist.\n{table}")
                    elif len(catalogue) == 1:
                        site_type = 0
                    else:
                        if strict:
                            raise AmbiguousSiteError(
                                f"{label}: several interstitial site types exist; set site_type to choose "
                                f"one (0 = largest void).\n{table}"
                            )
                        site_type = 0
                        note = (
                            f"{label}: {len(catalogue)} interstitial site types exist and none was chosen, "
                            f"so the largest void (site_type 0) was used. Set site_type to choose another."
                            f"\n{table}"
                        )
                        if note not in warnings:
                            warnings.append(note)
                        record["site_selection"] = "automatic"
                    occupied = current_positions()
                    sites = np.array(catalogue[site_type]["sites"])
                    free, _ = nearest_atom_distances(sites, occupied, lattice)
                    usable = np.flatnonzero(free >= minimum)
                    if not len(usable):
                        raise ValueError(f"{label}: every site of site_type={site_type} is already occupied.")
                    if added:
                        gaps, _ = nearest_atom_distances(
                            sites[usable], np.array([position for _, position, _ in added]), lattice
                        )
                        choice = int(usable[int(gaps.argmax())])
                        record["distance_to_nearest_other_interstitial_A"] = round(float(gaps.max()), 3)
                    else:
                        choice = int(usable[int(free[usable].argmax())])
                    position = sites[choice]
                    record["site_type"] = site_type
                    record["site_type_coordination"] = describe_site_types([catalogue[site_type]])[0]["coordination"]
                elif "between" in operation:
                    ends = [frac[site(el, int(idx), label)] for el, idx in operation["between"]]
                    delta = ends[1] - ends[0]
                    position = ends[0] + (delta - np.round(delta)) / 2
                else:
                    position = np.asarray([float(v) for v in operation["frac_coords"]])
                position = position % 1.0
                distance, _ = nearest_atom_distances(position, current_positions(), lattice)
                if distance[0] < minimum:
                    raise ValueError(
                        f"{label}: nearest atom is {distance[0]:.2f} A away, below min_distance={minimum:g} A "
                        f"at fractional position {np.round(position, 4).tolist()}."
                    )
                added.append((element, position, "T T T" if selective else ""))
                record.update({
                    "position_frac": [round(float(v), 6) for v in position],
                    "nearest_atom_distance_A": round(float(distance[0]), 3),
                })
            records.append(record)

    symbols = list(structure["symbols"])
    for symbol, _, _ in added:
        if symbol not in symbols:
            symbols.append(symbol)
    body: list[tuple[str, str]] = []
    counts: list[int] = []
    for symbol in symbols:
        rows = [
            (" ".join(f"{value:.10f}" for value in frac[i]), tails[i])
            for i in original.get(symbol, []) if i not in removed
        ]
        rows += [
            (" ".join(f"{value:.10f}" for value in position), tail)
            for name, position, tail in added if name == symbol
        ]
        if rows:
            counts.append(len(rows))
            body.extend((symbol, f"{row} {tail}".rstrip()) for row, tail in rows)
    kept_symbols = [symbol for symbol in symbols if symbol in {name for name, _ in body}]
    output = lines[:5] + [" ".join(kept_symbols), " ".join(map(str, counts))]
    output += (["Selective dynamics"] if selective else []) + ["Direct"] + [row for _, row in body]
    path.write_text("\n".join(output) + "\n", encoding="utf-8")
    return {
        "mode": str(defect.get("mode")).lower(), "charge": charge,
        "removed_atoms": len(removed), "added_atoms": len(added),
        "formula_units": formula_units,
        "counts": dict(zip(kept_symbols, counts)), "concentration": concentration, "operations": records,
        "warnings": warnings,
    }


def potcar_zvals(path: Path) -> list[float]:
    return [float(value) for value in re.findall(r"ZVAL\s*=\s*([-+0-9.Ee]+)", path.read_text(errors="replace"))]


def charged_nelect(potcar: Path, counts: list[int], charge: int) -> int:
    """NELECT for a cell of net ``charge`` (+1 removes one electron) from POTCAR ZVALs."""
    zvals = potcar_zvals(potcar)
    if len(zvals) != len(counts):
        raise ValueError(f"{potcar} lists {len(zvals)} ZVAL entries but POSCAR has {len(counts)} species.")
    return int(round(sum(z * n for z, n in zip(zvals, counts)))) - int(charge)


def apply_defect_charge(tags: dict, path: Path, config: dict, counts: list[int]) -> None:
    """Set NELECT in ``tags`` for ``defect.charge`` using the POTCAR next to ``path``."""
    charge = int(config.get("defect", {}).get("charge", 0))
    if not charge:
        return
    if "NELECT" in config["incar"]:
        raise ValueError("Set either defect.charge or incar.NELECT, not both.")
    tags["NELECT"] = charged_nelect(path.parent / "POTCAR", counts, charge)


def parse_poscar_structure(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    symbols, counts = parse_poscar(path)
    scale = float(lines[1].split()[0])
    lattice = np.asarray([[float(value) for value in lines[i].split()[:3]] for i in range(2, 5)]) * scale
    index = 7
    if lines[index].strip().lower().startswith("s"):
        index += 1
    coordinate_type = lines[index].strip().lower()
    index += 1
    total = sum(counts)
    coordinates = np.asarray([
        [float(value) for value in lines[index + i].split()[:3]] for i in range(total)
    ])
    if coordinate_type.startswith("c") or coordinate_type.startswith("k"):
        coordinates = coordinates * scale @ np.linalg.inv(lattice)
    species = [symbol for symbol, count in zip(symbols, counts) for _ in range(count)]
    return {
        "symbols": symbols, "counts": counts, "species": species,
        "lattice": lattice, "frac_coords": coordinates,
    }


def map_site_moments(source_path: Path, target_path: Path, source_moments: list[float]) -> list[float]:
    source = parse_poscar_structure(source_path)
    target = parse_poscar_structure(target_path)
    if len(source_moments) != len(source["species"]):
        raise ValueError("Source magnetic moment count does not match source structure.")
    inverse_source = np.linalg.inv(source["lattice"])
    mapped: list[float] = []
    for symbol, frac in zip(target["species"], target["frac_coords"]):
        cart = frac @ target["lattice"]
        source_frac = cart @ inverse_source
        best_index = None
        best_distance = float("inf")
        for index, (candidate_symbol, candidate_frac) in enumerate(
            zip(source["species"], source["frac_coords"])
        ):
            if candidate_symbol != symbol:
                continue
            delta = source_frac - candidate_frac
            delta -= np.rint(delta)
            distance = float(np.linalg.norm(delta @ source["lattice"]))
            if distance < best_distance:
                best_index, best_distance = index, distance
        if best_index is None or best_distance > 0.25:
            raise ValueError(
                f"Could not map {symbol} target site to the source cell; nearest distance={best_distance:.3f} A"
            )
        mapped.append(float(source_moments[best_index]))
    return mapped


def write_density_kpoints(path: Path, structure_path: Path, kppa: int) -> tuple[int, int, int]:
    structure = parse_poscar_structure(structure_path)
    reciprocal = 2.0 * np.pi * np.linalg.inv(structure["lattice"]).T
    lengths = np.linalg.norm(reciprocal, axis=1)
    target = max(1.0, float(kppa) / len(structure["species"]))
    scale = (target / max(float(np.prod(lengths)), 1e-12)) ** (1.0 / 3.0)
    mesh = tuple(max(1, int(round(scale * value))) for value in lengths)
    path.write_text(
        f"Automatic Gamma mesh, target KPPRA={int(kppa)}\n0\nGamma\n"
        + " ".join(map(str, mesh)) + "\n0 0 0\n",
        encoding="utf-8",
    )
    return mesh


def parallelization_for_kpoints(config: dict, kpoint_count: int, max_kpar: int | None = None) -> dict:
    """Choose KPAR/NCORE for a known mesh; NPAR is reported, never written with NCORE."""
    scheduler = config["scheduler"]
    ntasks = int(scheduler["ntasks"])
    if not scheduler.get("auto_ncore", False):
        kpar = int(config["incar"].get("KPAR", 1))
        ncore = int(config["incar"].get("NCORE", 1))
    else:
        limit = max(1, int(max_kpar if max_kpar is not None else kpoint_count))
        kpar_options = [
            int(value) for value in scheduler.get("kpar_candidates", [1, 2, 3, 4, 6, 8])
            if int(value) > 0 and int(value) <= kpoint_count and int(value) <= limit
            and ntasks % int(value) == 0
        ]
        kpar = max(kpar_options, default=1)
        ranks_per_kgroup = ntasks // kpar
        ncore_options = [
            int(value) for value in scheduler.get("ncore_candidates", [4, 6, 8, 12, 16])
            if int(value) > 0 and ranks_per_kgroup % int(value) == 0
        ]
        if not ncore_options:
            raise ValueError(f"No configured NCORE candidate divides ntasks/KPAR={ranks_per_kgroup}.")
        preferred = int(scheduler.get("preferred_ncore", 8))
        ncore = min(ncore_options, key=lambda value: (abs(value - preferred), -value))
    if ntasks % kpar or (ntasks // kpar) % ncore:
        raise ValueError(f"Invalid parallel layout: ntasks={ntasks}, KPAR={kpar}, NCORE={ncore}.")
    return {
        "ntasks": ntasks,
        "kpoint_count": int(kpoint_count),
        "KPAR": kpar,
        "NCORE": ncore,
        "effective_NPAR": (ntasks // kpar) // ncore,
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_inputs(root: Path, config: dict, symbols: list[str], counts: list[int]) -> dict:
    issues: list[dict] = []
    _, input_counts = parse_poscar(root / "CONTCAR")
    multiplier = int(config["supercell_atom_multiplier"])
    defect_delta = defect_atom_delta(config.get("defect", {"mode": "pristine"}))
    defect_report = root / "defect_report.json"
    if defect_report.exists():
        try:
            recorded = json.loads(defect_report.read_text())
            defect_delta = int(recorded["added_atoms"]) - int(recorded["removed_atoms"])
        except (ValueError, KeyError, TypeError):
            pass
    requested_atoms = sum(input_counts) * multiplier + defect_delta
    actual_atoms = sum(counts)
    if actual_atoms != requested_atoms:
        issues.append({
            "severity": "WARNING", "check": "supercell_size",
            "message": (
                f"Ycell -SN requested {requested_atoms} atoms "
                f"({sum(input_counts)} x {multiplier}) but generated {actual_atoms}; "
                "the actual POSCAR size will be used downstream"
            ),
        })
    potcar = root / "POTCAR"
    potcar_text = potcar.read_text(encoding="utf-8", errors="replace")
    potcar_elements = re.findall(r"VRHFIN\s*=\s*([A-Z][a-z]?)\s*:", potcar_text)
    if potcar_elements and potcar_elements != symbols:
        issues.append({
            "severity": "FAILED", "check": "potcar_order",
            "message": f"POTCAR order {potcar_elements} does not match POSCAR order {symbols}",
        })
    elif not potcar_elements:
        issues.append({
            "severity": "WARNING", "check": "potcar_order",
            "message": "Could not read VRHFIN element labels from POTCAR; order was not verified",
        })
    enmax_values = [float(value) for value in re.findall(r"ENMAX\s*=\s*([-+0-9.Ee]+)", potcar_text)]
    encut = float(config["incar"]["ENCUT"])
    if enmax_values and encut < max(enmax_values):
        issues.append({
            "severity": "FAILED", "check": "encut",
            "message": f"ENCUT={encut:g} eV is below POTCAR max ENMAX={max(enmax_values):g} eV",
        })

    lines = [line.strip() for line in (root / "KPOINTS").read_text(encoding="utf-8").splitlines() if line.strip()]
    mesh_points = None
    if len(lines) >= 4 and lines[1].split()[0] == "0":
        try:
            mesh = [int(value) for value in lines[3].split()[:3]]
            mesh_points = mesh[0] * mesh[1] * mesh[2]
        except (ValueError, IndexError):
            issues.append({"severity": "FAILED", "check": "kpoints", "message": "Cannot parse automatic KPOINTS mesh"})
    kpar = int(config["incar"].get("KPAR", 1))
    ntasks = int(config["scheduler"]["ntasks"])
    ncore = int(config["incar"].get("NCORE", 1))
    if kpar <= 0:
        issues.append({"severity": "FAILED", "check": "kpar", "message": "KPAR must be positive"})
    elif ntasks % kpar:
        issues.append({"severity": "FAILED", "check": "kpar", "message": f"ntasks={ntasks} is not divisible by KPAR={kpar}"})
    if mesh_points is not None and kpar > mesh_points:
        issues.append({"severity": "FAILED", "check": "kpar", "message": f"KPAR={kpar} exceeds the {mesh_points} full-mesh k points"})
    available = ntasks // kpar if kpar else 0
    if ncore <= 0 or not available or available % ncore:
        issues.append({
            "severity": "FAILED", "check": "ncore",
            "message": f"NCORE={ncore} does not divide ntasks/KPAR={available}",
        })
    free_gb = shutil.disk_usage(root).free / 1024 ** 3
    if free_gb < 10:
        issues.append({"severity": "WARNING", "check": "disk", "message": f"Only {free_gb:.1f} GiB free"})
    status = "FAILED" if any(item["severity"] == "FAILED" for item in issues) else (
        "WARNING" if issues else "PASS"
    )
    report = {
        "status": status, "symbols": symbols, "counts": counts, "total_atoms": actual_atoms,
        "supercell": {
            "input_atoms": sum(input_counts), "atom_multiplier": multiplier,
            "requested_atoms": requested_atoms, "actual_atoms": actual_atoms,
        },
        "potcar_sha256": sha256(potcar), "poscar_sha256": sha256(root / "POSCAR"),
        "kpoints_sha256": sha256(root / "KPOINTS"), "free_disk_GiB": round(free_gb, 2),
        "parallelization": {"ntasks": ntasks, "KPAR": kpar, "NCORE": ncore, "effective_NPAR": available // ncore if ncore else None},
        "issues": issues,
    }
    temporary = root / "preflight_report.json.tmp"
    temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    temporary.replace(root / "preflight_report.json")
    if status == "FAILED":
        messages = "; ".join(item["message"] for item in issues if item["severity"] == "FAILED")
        raise ValueError(f"Preflight failed: {messages}")
    return report


def reduced_composition(symbols: list[str], counts: list[int]) -> dict[str, int]:
    divisor = 0
    for count in counts:
        divisor = math.gcd(divisor, int(count))
    divisor = divisor or 1
    return {symbol: int(count) // divisor for symbol, count in zip(symbols, counts)}


def matching_mp_reference(
    config: dict, symbols: list[str], counts: list[int] | None
) -> dict | None:
    if counts is None:
        return None
    mag = config["magnetism"]
    references = mag.get("materials_project_references", [])
    legacy = mag.get("materials_project_reference")
    if legacy:
        references = [legacy, *references]
    composition = reduced_composition(symbols, counts)
    for reference in references:
        expected = {
            str(key): int(value) for key, value in reference.get("composition", {}).items()
        }
        if expected and composition == expected:
            return reference
    return None


def composition_formula(composition: dict[str, int], order: list[str]) -> str:
    """Render a reduced composition in POSCAR element order."""
    parts = []
    for symbol in order:
        count = int(composition.get(symbol, 0))
        if count:
            parts.append(symbol + (str(count) if count != 1 else ""))
    return "".join(parts)


def system_label(config: dict, symbols: list[str], counts: list[int]) -> str:
    """Use the matched reference formula instead of an unrelated active-project label."""
    reference = matching_mp_reference(config, symbols, counts)
    if reference:
        label = composition_formula(reduced_composition(symbols, counts), symbols)
        if label:
            return label
    return str(config["system"])


def magnetic_ordering_details(
    config: dict, symbols: list[str], counts: list[int] | None = None
) -> tuple[str, list[str], str]:
    mag = config["magnetism"]
    candidates = [e for e in symbols if e in set(mag["magnetic_elements"])]
    requested = str(mag["mode"]).upper()
    if requested == "AUTO":
        ordering = "NM"
        source = "no configured magnetic element"
        if candidates:
            reference = matching_mp_reference(config, symbols, counts) if mag.get("screening", True) else None
            if reference:
                ordering = str(reference.get("ordering", "")).upper()
                source = f"Materials Project {reference.get('material_id', 'reference')}"
            else:
                ordering = str(mag["auto_ordering"]).upper()
                source = "configured auto_ordering fallback"
    else:
        ordering = requested
        source = "explicit magnetism.mode"
    if ordering not in {"NM", "FM", "AFM"}:
        raise ValueError("Magnetic ordering must be NM, FM, or AFM.")
    if ordering in {"FM", "AFM"} and not candidates:
        raise ValueError(f"{ordering} requested but no configured magnetic element is present.")
    return ordering, candidates, source


def determine_ordering(
    config: dict, symbols: list[str], counts: list[int] | None = None
) -> tuple[str, list[str]]:
    ordering, candidates, _ = magnetic_ordering_details(config, symbols, counts)
    return ordering, candidates


def compress_magmoms(values: list[float]) -> str:
    """Run-length encode consecutive MAGMOM values using VASP's n*value syntax."""
    if not values:
        return ""
    tokens: list[str] = []
    run_value = float(values[0])
    run_length = 1
    for raw_value in values[1:]:
        value = float(raw_value)
        if value == run_value:
            run_length += 1
            continue
        formatted = f"{run_value:g}"
        tokens.append(f"{run_length}*{formatted}" if run_length > 1 else formatted)
        run_value = value
        run_length = 1
    formatted = f"{run_value:g}"
    tokens.append(f"{run_length}*{formatted}" if run_length > 1 else formatted)
    return " ".join(tokens)


def magnetic_tags(config: dict, symbols: list[str], counts: list[int]) -> tuple[dict, list[str]]:
    ordering, candidates = determine_ordering(config, symbols, counts)
    warnings: list[str] = []
    forced = str(config["magnetism"].get("ispin", "auto")).lower()
    if forced not in {"auto", "1", "2"}:
        raise ValueError("magnetism.ispin must be auto, 1, or 2.")
    if forced == "1":
        return {"ISPIN": 1}, warnings
    if forced == "2" and not candidates:
        warnings.append("magnetism.ispin=2 with no configured magnetic element: using VASP default MAGMOM.")
        return {"ISPIN": 2}, warnings
    if ordering == "NM":
        return {"ISPIN": 1}, warnings

    mag = config["magnetism"]
    moments = mag["initial_moments"]
    site_override = mag.get("site_moments", [])
    total_atoms = sum(counts)
    if site_override:
        if len(site_override) != total_atoms:
            raise ValueError(f"site_moments has {len(site_override)} entries; expected {total_atoms}.")
        values = [float(value) for value in site_override]
    else:
        values = []
        for symbol, count in zip(symbols, counts):
            magnitude = float(moments.get(symbol, 0.0))
            if ordering == "AFM" and magnitude:
                if mag.get("afm_pattern", "alternating") != "alternating":
                    raise ValueError("Only afm_pattern=alternating or explicit site_moments is supported.")
                values.extend(magnitude if index % 2 == 0 else -magnitude for index in range(count))
                if count % 2:
                    warnings.append(
                        f"{symbol} has an odd site count; alternating AFM has a nonzero initial net moment. "
                        "Provide magnetism.site_moments for a crystallographic AFM pattern."
                    )
            else:
                values.extend([magnitude] * count)
        if ordering == "AFM":
            warnings.append(
                "Alternating AFM is only a screening pattern inferred from atom order, not a determined magnetic ground state."
            )
            reference = matching_mp_reference(config, symbols, counts)
            if reference and reference.get("afm_subtype"):
                warnings.append(
                    f"{reference.get('material_id', 'MP reference')} specifies "
                    f"{reference['afm_subtype']}; an explicit crystallographic site_moments map "
                    "is required to guarantee that this subtype is preserved after supercell generation."
                )
    return {"ISPIN": 2, "MAGMOM": compress_magmoms(values)}, warnings


def pbe_u_tags(config: dict, symbols: list[str], magnetic_candidates: list[str]) -> tuple[dict, list[str]]:
    setup = config["pbe_u"]
    mode = str(setup["mode"]).lower()
    if mode not in {"off", "on", "auto"}:
        raise ValueError("pbe_u.mode must be off, on, or auto.")
    params = setup.get("parameters", {})
    warnings: list[str] = []
    if mode == "off":
        return {}, warnings
    active = [symbol for symbol in symbols if symbol in params]
    if mode == "on":
        if not active:
            raise ValueError("PBE+U is on, but no POSCAR element has an entry in pbe_u.parameters.")
    else:
        policy = str(setup.get("auto_policy", "configured_elements")).lower()
        if policy == "oxygen_and_configured_cation":
            triggers = set(setup.get("anion_triggers", ["O"]))
            if not triggers.intersection(symbols):
                return {}, warnings
            candidate_set = set(setup.get("candidate_elements", []))
            candidates = [symbol for symbol in symbols if symbol in candidate_set]
            if not candidates:
                return {}, warnings
            missing = [symbol for symbol in candidates if symbol not in params]
            if missing:
                detected = sorted(triggers.intersection(symbols))
                message = (
                    "Configured anion trigger detected ("
                    + ", ".join(detected)
                    + "), but no validated PBE+U parameters were supplied for: "
                    + ", ".join(missing)
                )
                action = str(setup.get("missing_parameter_action", "error")).lower()
                if action == "error":
                    raise ValueError(message)
                if action == "warn_and_disable":
                    warnings.append(message + "; PBE+U remains off.")
                    return {}, warnings
                raise ValueError("pbe_u.missing_parameter_action must be error or warn_and_disable.")
            active = [symbol for symbol in symbols if symbol in params and symbol in candidate_set]
        elif policy == "configured_elements":
            if not active:
                missing = [e for e in magnetic_candidates if e not in params]
                if missing:
                    warnings.append(
                        "PBE+U was not enabled because no validated U values were supplied for: "
                        + ", ".join(missing)
                    )
                return {}, warnings
        else:
            raise ValueError(
                "pbe_u.auto_policy must be configured_elements or oxygen_and_configured_cation."
            )

    ldaul, ldauu, ldauj = [], [], []
    for symbol in symbols:
        entry = params.get(symbol)
        if entry is None:
            ldaul.append(-1)
            ldauu.append(0.0)
            ldauj.append(0.0)
        else:
            ldaul.append(int(entry["L"]))
            ldauu.append(float(entry["U"]))
            ldauj.append(float(entry.get("J", 0.0)))
    has_f_shell = any(int(params[symbol]["L"]) == 3 for symbol in active)
    tags = {
        "LDAU": ".TRUE.", "LDAUTYPE": 2,
        "LDAUL": " ".join(map(str, ldaul)),
        "LDAUU": " ".join(f"{value:g}" for value in ldauu),
        "LDAUJ": " ".join(f"{value:g}" for value in ldauj),
        "LDAUPRINT": 1, "LMAXMIX": 6 if has_f_shell else 4,
    }
    return tags, warnings


def bool_or_value(value) -> str:
    if isinstance(value, bool):
        return ".TRUE." if value else ".FALSE."
    return str(value)


def write_incar(
    path: Path, config: dict, temperature: int, nsw: int, symbols: list[str], counts: list[int]
) -> list[str]:
    ordering, candidates, ordering_source = magnetic_ordering_details(config, symbols, counts)
    mag_tags, mag_warnings = magnetic_tags(config, symbols, counts)
    u_tags, u_warnings = pbe_u_tags(config, symbols, candidates)
    tags = dict(config["incar"])
    # Temperature-specific overrides permit conservative recovery settings for
    # an unstable trajectory without changing the other AIMD temperatures.
    tags.update(config.get("temperature_incar_overrides", {}).get(str(int(temperature)), {}))
    tags.update({
        "SYSTEM": f"{system_label(config, symbols, counts)} T={temperature}K {ordering}",
        "NSW": int(nsw), "POTIM": config["potim_fs"], "NBLOCK": config["nblock"],
        "TEBEG": int(temperature), "TEEND": int(temperature),
    })
    tags.update(mag_tags)
    tags.update(u_tags)
    apply_defect_charge(tags, path, config, counts)
    preferred = [
        "SYSTEM", "PREC", "ENCUT", "EDIFF", "NELM", "ALGO", "ISMEAR", "SIGMA",
        "IBRION", "NSW", "POTIM", "NBLOCK", "MDALGO", "SMASS", "TEBEG", "TEEND",
        "ISIF", "ISYM", "ISPIN", "MAGMOM", "AMIX", "BMIX", "AMIX_MAG", "BMIX_MAG", "MAXMIX",
        "LREAL", "LWAVE", "LCHARG", "KPAR", "NCORE",
        "LDAU", "LDAUTYPE", "LDAUL", "LDAUU", "LDAUJ", "LDAUPRINT", "LMAXMIX"
    ]
    lines = [f"{key} = {bool_or_value(tags[key])}" for key in preferred if key in tags]
    lines.extend(f"{key} = {bool_or_value(value)}" for key, value in tags.items() if key not in preferred)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary = (
        f"ordering={ordering}; ordering_source={ordering_source}; "
        f"magnetic_elements={','.join(candidates) or 'none'}; PBE+U={'on' if u_tags else 'off'}"
    )
    return [summary, *mag_warnings, *u_warnings]


def write_screen_incar(
    path: Path, config: dict, symbols: list[str], counts: list[int], site_moments: list[float],
    label: str, ediff: str | float | None = None, parallelization: dict | None = None,
) -> None:
    screen_config = copy.deepcopy(config)
    screen_config["magnetism"]["mode"] = "NM" if not any(site_moments) else (
        "FM" if all(value >= 0 for value in site_moments) else "AFM"
    )
    screen_config["magnetism"]["site_moments"] = site_moments
    ordering, candidates = determine_ordering(screen_config, symbols, counts)
    mag_tags, _ = magnetic_tags(screen_config, symbols, counts)
    u_tags, _ = pbe_u_tags(screen_config, symbols, candidates)
    tags = dict(config["incar"])
    if ediff is not None:
        tags["EDIFF"] = ediff
    if parallelization is not None:
        tags["KPAR"] = int(parallelization["KPAR"])
        tags["NCORE"] = int(parallelization["NCORE"])
    tags.pop("NPAR", None)
    tags.update({
        "SYSTEM": f"{config['system']} magnetic-screen {label}", "IBRION": -1, "NSW": 0,
        "ISIF": 2, "LWAVE": False, "LCHARG": False,
    })
    tags.update(mag_tags)
    tags.update(u_tags)
    apply_defect_charge(tags, path, config, counts)
    preferred = [
        "SYSTEM", "PREC", "ENCUT", "EDIFF", "NELM", "ALGO", "ISMEAR", "SIGMA",
        "IBRION", "NSW", "ISIF", "ISYM", "ISPIN", "MAGMOM", "LREAL", "LWAVE",
        "LCHARG", "KPAR", "NCORE", "LDAU", "LDAUTYPE", "LDAUL", "LDAUU",
        "LDAUJ", "LDAUPRINT", "LMAXMIX",
    ]
    lines = [f"{key} = {bool_or_value(tags[key])}" for key in preferred if key in tags]
    lines.extend(f"{key} = {bool_or_value(value)}" for key, value in tags.items() if key not in preferred)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def query_mp_ordering(config: dict, source_path: Path) -> dict | None:
    lookup = config["magnetism"].get("database_lookup", {})
    if not lookup.get("enabled", False):
        return None
    api_key, _credential_source = get_mp_api_key(required=False)
    if not api_key:
        return None
    try:
        from mp_api.client import MPRester
        from pymatgen.analysis.structure_matcher import StructureMatcher
        from pymatgen.core import Structure

        source = Structure.from_file(str(source_path))
        material_id = lookup.get("material_id")
        formula = source.composition.reduced_formula
        with MPRester(api_key) as mpr:
            docs = mpr.materials.summary.search(
                material_ids=[material_id] if material_id else None,
                formula=None if material_id else formula,
                fields=["material_id", "structure", "ordering", "energy_above_hull"],
            )
            database_version = mpr.get_database_version()
        matcher = StructureMatcher(
            ltol=float(lookup.get("structure_match_ltol", 0.2)),
            stol=float(lookup.get("structure_match_stol", 0.3)),
            angle_tol=float(lookup.get("structure_match_angle_tol", 5.0)),
        )
        matches = [
            doc for doc in docs if doc.structure is not None and matcher.fit(source, doc.structure)
        ]
        if not matches:
            return None
        matched_orderings = {str(doc.ordering or "").upper() for doc in matches}
        if len(matched_orderings) > 1:
            print(
                "WARNING: Multiple MP structures match but report different magnetic orderings; "
                "using local magnetic screening.",
                file=sys.stderr,
            )
            return None
        matches.sort(key=lambda doc: float(doc.energy_above_hull or 0.0))
        chosen = matches[0]
        ordering = str(chosen.ordering or "").upper()
        if ordering not in {"NM", "FM", "AFM", "FIM"}:
            return None
        return {
            "material_id": str(chosen.material_id),
            "ordering": "AFM" if ordering == "FIM" else ordering,
            "reported_ordering": ordering, "database_version": str(database_version),
            "formula": formula, "structure_matches": len(matches),
        }
    except Exception as exc:
        print(f"WARNING: Materials Project lookup failed; using local magnetic screening: {exc}", file=sys.stderr)
        return None


def enumerate_magnetic_candidates(config: dict, source_path: Path, recommendation: dict | None) -> list[dict]:
    structure = parse_poscar_structure(source_path)
    mag = config["magnetism"]
    magnetic_set = set(mag["magnetic_elements"])
    magnetic_indices = [i for i, symbol in enumerate(structure["species"]) if symbol in magnetic_set]
    if not magnetic_indices:
        return [{"label": "NM", "ordering": "NM", "moments": [0.0] * len(structure["species"])}]
    maximum = int(mag.get("fallback_screening", {}).get("maximum_orderings", 8))
    candidates: list[dict] = []
    base = [float(mag["initial_moments"].get(symbol, 0.0)) for symbol in structure["species"]]

    fm = [abs(value) for value in base]
    seen: set[tuple[int, ...]] = set()

    def add_candidate(label: str, signs: tuple[int, ...]) -> None:
        canonical = signs if signs[0] >= 0 else tuple(-value for value in signs)
        if canonical in seen or len(candidates) >= maximum:
            return
        seen.add(canonical)
        moments = list(fm)
        for atom_index, sign in zip(magnetic_indices, canonical):
            moments[atom_index] = abs(moments[atom_index]) * sign
        ordering = "FM" if len(set(canonical)) == 1 else "AFM"
        candidates.append({"label": label, "ordering": ordering, "moments": moments})

    nmag = len(magnetic_indices)
    add_candidate("FM", tuple([1] * nmag))
    add_candidate("AFM_alternating", tuple(1 if index % 2 == 0 else -1 for index in range(nmag)))
    add_candidate("AFM_block", tuple(1 if index < nmag / 2 else -1 for index in range(nmag)))
    magnetic_frac = structure["frac_coords"][magnetic_indices]
    for axis, axis_name in enumerate("abc"):
        coordinate = magnetic_frac[:, axis] % 1.0
        median = float(np.median(coordinate))
        signs = tuple(1 if value <= median else -1 for value in coordinate)
        if len(set(signs)) > 1:
            add_candidate(f"AFM_layer_{axis_name}", signs)
    for number, signs_tail in enumerate(itertools.product((1, -1), repeat=max(nmag - 1, 0)), start=1):
        signs = (1, *signs_tail)
        if all(sign > 0 for sign in signs):
            continue
        add_candidate(f"AFM_enum_{number:02d}", signs)
        if len(candidates) >= maximum:
            break
    if mag.get("fallback_screening", {}).get("include_nm", False) and len(candidates) < maximum:
        candidates.append({"label": "NM", "ordering": "NM", "moments": [0.0] * len(base)})
    if recommendation and recommendation.get("ordering") == "AFM":
        candidates.sort(key=lambda item: item["ordering"] != "AFM")
    return candidates[:maximum]


def screening_source(root: Path, config: dict) -> Path:
    """The structure the magnetic candidates are built on.

    With any defect the candidates are screened on the defect supercell itself
    (POSCAR); otherwise on the parent CONTCAR and mapped onto the supercell.
    prepare_magnetism and select_magnetism must agree on this.
    """
    has_defect = bool(defect_operations(config.get("defect", {"mode": "pristine"})))
    return root / "POSCAR" if has_defect else root / "CONTCAR"


def prepare_magnetism(root: Path, config: dict) -> int:
    target = root / "POSCAR"
    source = screening_source(root, config)
    symbols, counts = parse_poscar(target)
    validate_inputs(root, config, symbols, counts)
    requested = str(config["magnetism"]["mode"]).upper()
    if requested != "AUTO":
        return 0
    if not config["magnetism"].get("screening", True):
        print("Magnetic screening disabled (magnetism.screening=false): FM if a magnetic element is present, else NM.")
        return 0
    if not any(symbol in set(config["magnetism"]["magnetic_elements"]) for symbol in symbols):
        return 0
    recommendation = query_mp_ordering(config, source)
    cached = matching_mp_reference(config, *parse_poscar(source))
    if recommendation is None and cached:
        recommendation = {
            "material_id": cached.get("material_id"), "ordering": cached.get("ordering"),
            "reported_ordering": cached.get("ordering"), "database_version": "cached-reference",
        }
    if recommendation and recommendation.get("ordering") in {"FM", "NM"}:
        source_structure = parse_poscar_structure(source)
        if recommendation["ordering"] == "NM":
            source_moments = [0.0] * len(source_structure["species"])
        else:
            source_moments = [
                abs(float(config["magnetism"]["initial_moments"].get(symbol, 0.0)))
                for symbol in source_structure["species"]
            ]
        selection = {
            "label": recommendation["ordering"], "ordering": recommendation["ordering"],
            "source": "Materials Project structure match", "materials_project": recommendation,
            "site_moments": map_site_moments(source, target, source_moments),
        }
        (root / "magnetic_selection.json").write_text(json.dumps(selection, indent=2) + "\n")
        return 0
    screening = config["magnetism"].get("fallback_screening", {})
    if not screening.get("enabled", True):
        return 0
    candidates = enumerate_magnetic_candidates(config, source, recommendation)
    screen_root = root / "magnetic_screen"
    if screen_root.exists():
        backup = root / f"magnetic_screen.bak_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        screen_root.rename(backup)
        print(f"Previous magnetic_screen moved to {backup}", file=sys.stderr)
    screen_root.mkdir()
    source_symbols, source_counts = parse_poscar(source)
    for index, candidate in enumerate(candidates):
        directory = screen_root / f"candidate_{index:02d}"
        directory.mkdir()
        shutil.copy2(root / "POTCAR", directory / "POTCAR")
        shutil.copy2(source, directory / "POSCAR")
        screening_config = config["magnetism"].get("fallback_screening", {})
        fixed_mesh = screening_config.get("screen_kpoint_mesh")
        if fixed_mesh is None:
            mesh = write_density_kpoints(
                directory / "KPOINTS", source, int(screening_config.get("screen_kppa", 5000))
            )
        else:
            mesh = tuple(int(value) for value in fixed_mesh)
            if len(mesh) != 3 or any(value < 1 for value in mesh):
                raise ValueError("screen_kpoint_mesh must contain three positive integers.")
            (directory / "KPOINTS").write_text(
                "Explicit magnetic-screen mesh\n0\nGamma\n" + " ".join(map(str, mesh)) + "\n0 0 0\n",
                encoding="utf-8",
            )
        parallelization = parallelization_for_kpoints(
            config, int(np.prod(mesh)), int(screening_config.get("screen_max_kpar", 4))
        )
        write_screen_incar(
            directory / "INCAR", config, source_symbols, source_counts,
            candidate["moments"], candidate["label"], screening_config.get("screen_ediff", "1E-6"),
            parallelization,
        )
        candidate["kpoint_mesh"] = mesh
        candidate["parallelization"] = parallelization
        (directory / "candidate.json").write_text(json.dumps(candidate, indent=2) + "\n")
    manifest = {
        "recommendation": recommendation, "candidate_count": len(candidates),
        "screen_kppa": int(screening_config.get("screen_kppa", 5000)),
        "screen_ediff": screening_config.get("screen_ediff", "1E-6"),
        "kpoint_mesh": list(mesh), "parallelization": parallelization,
    }
    (screen_root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(len(candidates))
    return 10


def completed_screen_candidates(root: Path, config: dict) -> list[dict]:
    base = root / "magnetic_screen"
    candidates = []
    energy_pattern = re.compile(r"free\s+energy\s+TOTEN\s*=\s*([-+0-9.Ee]+)")
    for directory in sorted(base.glob("candidate_*")):
        exit_path, outcar = directory / "exit_code", directory / "OUTCAR"
        if not exit_path.exists() or exit_path.read_text().strip() != "0" or not outcar.exists():
            continue
        outcar_text = outcar.read_text(encoding="utf-8", errors="replace")
        vasp_text = (directory / "vasp.out").read_text(encoding="utf-8", errors="replace") if (directory / "vasp.out").exists() else ""
        if any(pattern.search(outcar_text + "\n" + vasp_text) for pattern in FATAL_PATTERNS.values()):
            continue
        oszicar = (directory / "OSZICAR").read_text(encoding="utf-8", errors="replace") if (directory / "OSZICAR").exists() else ""
        electronic = [int(value) for value in re.findall(r"^\s*[A-Z]+:\s*(\d+)", oszicar, re.MULTILINE)]
        if electronic and electronic[-1] >= int(config["incar"].get("NELM", 150)):
            continue
        energies = energy_pattern.findall(outcar_text)
        if energies:
            data = json.loads((directory / "candidate.json").read_text())
            data.update(energy_eV=float(energies[-1]), directory=directory.name, stage="screen")
            candidates.append(data)
    return sorted(candidates, key=lambda item: item["energy_eV"])


def select_magnetism(root: Path, config: dict) -> None:
    stage = "screen"
    candidates = completed_screen_candidates(root, config)
    if not candidates:
        raise RuntimeError("No magnetic screening candidate completed with a readable TOTEN.")
    selected = candidates[0]
    source = screening_source(root, config)
    selected["site_moments"] = map_site_moments(
        source, root / "POSCAR", selected.pop("moments")
    )
    selected["source"] = f"local DFT magnetic screening ({stage})"
    selected["all_energies_eV"] = {
        item["label"]: item["energy_eV"] for item in candidates
    }
    tolerance = float(
        config["magnetism"].get("fallback_screening", {}).get("energy_tolerance_meV_per_atom", 1.0)
    )
    atom_count = sum(parse_poscar(source)[1])  # candidate energies are for the screened cell
    selected["energy_gap_to_next_meV_per_atom"] = (
        (candidates[1]["energy_eV"] - candidates[0]["energy_eV"]) * 1000.0 / atom_count
        if len(candidates) > 1 else None
    )
    selected["near_degenerate"] = bool(
        selected["energy_gap_to_next_meV_per_atom"] is not None
        and selected["energy_gap_to_next_meV_per_atom"] < tolerance
    )
    manifest = json.loads((root / "magnetic_screen" / "manifest.json").read_text())
    selected["materials_project_recommendation"] = manifest.get("recommendation")
    (root / "magnetic_selection.json").write_text(json.dumps(selected, indent=2) + "\n")


def apply_magnetic_selection(config: dict, selection_path: Path) -> dict:
    if not selection_path.exists():
        return config
    selected = json.loads(selection_path.read_text())
    updated = copy.deepcopy(config)
    updated["magnetism"]["mode"] = selected["ordering"]
    updated["magnetism"]["site_moments"] = selected.get("site_moments", [])
    return updated


def environment_report(root: Path, config: dict) -> dict:
    scheduler = config["scheduler"]
    launcher = str(scheduler.get("mpi_launcher", "mpirun"))
    vasp_command = str(config["vasp_command"])
    vasp_path = shutil.which(vasp_command)
    launcher_path = shutil.which(launcher)

    def capture(command: list[str]) -> dict:
        try:
            result = subprocess.run(command, text=True, capture_output=True, timeout=15, check=False)
            return {"command": command, "returncode": result.returncode, "stdout": result.stdout[-8000:], "stderr": result.stderr[-8000:]}
        except Exception as exc:
            return {"command": command, "error": str(exc)}

    checks = {
        "vasp": {"path": vasp_path} if vasp_path else {"error": "not found in PATH"},
        "launcher": capture([launcher, "--version"]) if launcher_path else {"error": "not found in PATH"},
        "srun_mpi_list": capture(["srun", "--mpi=list"]) if shutil.which("srun") else {"error": "srun not found"},
        "ldd_vasp": capture(["ldd", vasp_path]) if vasp_path and shutil.which("ldd") else {"error": "unavailable"},
    }
    issues = []
    if not vasp_path:
        issues.append(f"VASP executable is not in PATH: {vasp_command}")
    if not launcher_path:
        issues.append(f"MPI launcher is not in PATH: {launcher}")
    report = {
        "status": "FAILED" if issues else "PASS", "issues": issues,
        "vasp_command": vasp_command, "vasp_path": vasp_path,
        "mpi_launcher": launcher, "launcher_path": launcher_path,
        "ntasks": int(scheduler["ntasks"]),
        "exclude": str(scheduler.get("exclude", "")),
        "loaded_modules": os.environ.get("LOADEDMODULES", ""),
        "KPAR": int(config["incar"].get("KPAR", 1)),
        "NCORE": int(config["incar"].get("NCORE", 1)),
        "auto_ncore": bool(scheduler.get("auto_ncore", False)),
        "checks": checks,
    }
    (root / "environment_report.json").write_text(json.dumps(report, indent=2) + "\n")
    if issues:
        raise RuntimeError("Environment preflight failed: " + "; ".join(issues))
    return report


def state_path(run_dir: Path) -> Path:
    return run_dir / "state.json"


def read_state(run_dir: Path, temperature: int) -> dict:
    path = state_path(run_dir)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "temperature": temperature, "completed_steps": 0, "next_segment": 1, "status": "ready",
        "attempts_total": 0, "failures_total": 0, "consecutive_failures": 0,
        "walltime_restarts": 0,
    }


def write_state(run_dir: Path, state: dict) -> None:
    temporary = state_path(run_dir).with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temporary.replace(state_path(run_dir))


def read_tail(path: Path, maximum_bytes: int = 16 * 1024 * 1024) -> str:
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - maximum_bytes))
        return handle.read().decode("utf-8", errors="replace")


def read_output_text(run_dir: Path) -> str:
    parts = []
    for filename in ("vasp.out", "OUTCAR", "REPORT"):
        path = run_dir / filename
        parts.append(read_tail(path))
    return "\n".join(parts)


def scan_oszicar(path: Path) -> tuple[int, list[float], str | None]:
    maximum_iteration = 0
    temperatures: list[float] = []
    fatal_reason = None
    if not path.exists():
        return maximum_iteration, temperatures, fatal_reason
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            match = re.match(r"^\s*(?:DAV|RMM|CG)\s*:\s*(\d+)", line)
            if match:
                maximum_iteration = max(maximum_iteration, int(match.group(1)))
            match = re.search(r"\bT=\s*([-+0-9.Ee]+)", line)
            if match:
                temperatures.append(float(match.group(1)))
            if fatal_reason is None:
                for reason, pattern in FATAL_PATTERNS.items():
                    if pattern.search(line):
                        fatal_reason = reason
                        break
    return maximum_iteration, temperatures, fatal_reason


def assess_segment(run_dir: Path, config: dict, temperature: int, trajectory, vasp_exit_code: int) -> dict:
    text = read_output_text(run_dir)
    issues: list[dict] = []
    max_electronic_iterations, temperatures, oszicar_fatal = scan_oszicar(run_dir / "OSZICAR")
    for filename in ("OUTCAR", "OSZICAR"):
        if not (run_dir / filename).exists():
            issues.append({
                "severity": "WARNING", "check": "output_presence",
                "message": f"{filename} is missing; some quality checks are unavailable",
            })
    fatal_reason = oszicar_fatal
    for reason, pattern in FATAL_PATTERNS.items():
        if pattern.search(text):
            fatal_reason = reason
            break
    if fatal_reason:
        issues.append({
            "severity": "FAILED", "check": fatal_reason,
            "message": f"Detected fatal VASP pattern: {fatal_reason}",
        })

    frames = len(trajectory.frames) if trajectory is not None else 0
    stop_requested = (run_dir / "STOPCAR").exists()
    if frames == 0:
        issues.append({"severity": "FAILED", "check": "trajectory", "message": "No complete XDATCAR frames were produced"})
    if vasp_exit_code != 0 and not stop_requested:
        issues.append({
            "severity": "FAILED", "check": "exit_code",
            "message": f"VASP/srun exited with code {vasp_exit_code} without a STOPCAR request",
        })

    nelm = int(config["incar"].get("NELM", 60))
    if max_electronic_iterations >= nelm:
        issues.append({
            "severity": "FAILED", "check": "electronic_convergence",
            "message": f"At least one ionic step reached NELM={nelm}",
        })

    mean_temperature = None
    if temperatures:
        latter = temperatures[len(temperatures) // 2:]
        mean_temperature = sum(latter) / len(latter)
        tolerance = float(config["reliability"]["maximum_temperature_deviation_fraction"])
        if len(temperatures) >= 20 and abs(mean_temperature - temperature) / temperature > tolerance:
            issues.append({
                "severity": "WARNING", "check": "temperature",
                "message": f"Late-segment mean temperature {mean_temperature:.1f} K differs from target {temperature} K",
            })

    maximum_displacement = None
    if trajectory is not None and frames >= 2:
        coordinates = trajectory.frames
        maximum_displacement = 0.0
        for previous, current in zip(coordinates[:-1], coordinates[1:]):
            delta = current - previous
            if trajectory.coordinate_type.lower() == "direct":
                delta -= np.rint(delta)
                delta = delta @ trajectory.lattice
            norms = np.sqrt(np.sum(delta * delta, axis=1))
            maximum_displacement = max(maximum_displacement, float(np.max(norms)))
        threshold = float(config["reliability"]["maximum_single_step_displacement_A"])
        if maximum_displacement > threshold:
            issues.append({
                "severity": "FAILED", "check": "ionic_displacement",
                "message": f"Maximum one-frame displacement {maximum_displacement:.3f} A exceeds {threshold:.3f} A",
            })

    severities = {item["severity"] for item in issues}
    status = "FAILED" if "FAILED" in severities else ("WARNING" if "WARNING" in severities else "PASS")
    hard_quality_failure = any(
        item["severity"] == "FAILED" and item["check"] in {"electronic_convergence", "ionic_displacement"}
        for item in issues
    )
    if fatal_reason:
        exit_reason, retryable = fatal_reason, False
    elif hard_quality_failure:
        exit_reason, retryable = "quality_failure", False
    elif stop_requested:
        exit_reason, retryable = "walltime_stop", frames == 0
    elif vasp_exit_code != 0:
        exit_reason, retryable = "execution_failure", True
    elif frames == 0:
        exit_reason, retryable = "missing_trajectory", True
    elif status == "FAILED":
        exit_reason, retryable = "quality_failure", False
    else:
        exit_reason, retryable = "normal_completion", False
    return {
        "status": status, "exit_reason": exit_reason, "retryable": retryable,
        "vasp_exit_code": vasp_exit_code, "complete_frames": frames,
        "metrics": {
            "maximum_electronic_iterations": max_electronic_iterations,
            "temperature_samples": len(temperatures), "late_mean_temperature_K": mean_temperature,
            "maximum_single_step_displacement_A": maximum_displacement,
        },
        "issues": issues,
    }


def archive_attempt(run_dir: Path, destination: Path, quality: dict, trajectory=None) -> None:
    """Archive an attempt atomically: build it in a hidden temp dir, then rename."""
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing archive: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = run_dir / f".archive_tmp_{destination.parent.name}_{destination.name}"
    if temporary.exists():
        shutil.rmtree(temporary)
    temporary.mkdir()
    for filename in SEGMENT_OUTPUT_FILES:
        source = run_dir / filename
        if source.exists():
            shutil.copy2(source, temporary / filename)
    if trajectory is not None:
        trajectory.write(temporary / "XDATCAR")
    (temporary / "quality.json").write_text(json.dumps(quality, indent=2) + "\n", encoding="utf-8")
    temporary.rename(destination)


def initialize(root: Path, config: dict) -> None:
    config = apply_magnetic_selection(config, root / "magnetic_selection.json")
    source_poscar = root / "POSCAR"
    for required in (source_poscar, root / "KPOINTS", root / "POTCAR"):
        if not required.is_file() or required.stat().st_size == 0:
            raise FileNotFoundError(f"Required input is missing or empty: {required}")
    symbols, counts = parse_poscar(source_poscar)
    preflight = validate_inputs(root, config, symbols, counts)
    print(f"Preflight: {preflight['status']} (report: {root / 'preflight_report.json'})")
    for issue in preflight["issues"]:
        print(f"{issue['severity']} preflight: {issue['message']}", file=sys.stderr)
    runs = root / "runs"
    runs.mkdir(exist_ok=True)
    for temperature in config["temperatures"]:
        run_dir = runs / f"T{int(temperature):04d}"
        run_dir.mkdir(exist_ok=True)
        (run_dir / "segments").mkdir(exist_ok=True)
        for filename in ("KPOINTS", "POTCAR"):
            shutil.copy2(root / filename, run_dir / filename)
        if (root / "magnetic_selection.json").exists():
            shutil.copy2(root / "magnetic_selection.json", run_dir / "magnetic_selection.json")
        if not (run_dir / "POSCAR").exists():
            shutil.copy2(source_poscar, run_dir / "POSCAR")
        write_state(run_dir, read_state(run_dir, int(temperature)))
        notes = write_incar(
            run_dir / "INCAR", config, int(temperature), config["target_steps"], symbols, counts
        )
        (run_dir / "setup_notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
        print(f"Prepared {run_dir.relative_to(runs)}: {notes[0]}")
        for warning in notes[1:]:
            print(f"WARNING {run_dir.relative_to(runs)}: {warning}", file=sys.stderr)


FINGERPRINT_KEYS = ("potim_fs", "nblock", "supercell_atom_multiplier", "equilibration_steps", "magnetism")


def config_fingerprint(config: dict) -> str:
    subset = {key: config.get(key) for key in FINGERPRINT_KEYS}
    return hashlib.sha256(json.dumps(subset, sort_keys=True, default=str).encode()).hexdigest()


def other_active_job(run_dir: Path) -> str | None:
    """Return the id of a different, still-queued/running job holding this run dir."""
    lock = run_dir / "ACTIVE_JOB"
    mine = os.environ.get("SLURM_JOB_ID", "")
    if not lock.is_file():
        return None
    holder = lock.read_text(encoding="utf-8").strip()
    if not holder or holder == mine:
        return None
    try:
        out = subprocess.run(["squeue", "-h", "-j", holder], capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    return holder if out.returncode == 0 and out.stdout.strip() else None


def prepare_segment(run_dir: Path, config: dict, temperature: int) -> int:
    fingerprint = config_fingerprint(config)
    config = apply_magnetic_selection(config, run_dir / "magnetic_selection.json")
    state = read_state(run_dir, temperature)
    holder = other_active_job(run_dir)
    if holder is not None:
        print(f"ERROR: {run_dir} is in use by active Slurm job {holder}; refusing to touch it.", file=sys.stderr)
        return 20
    if int(state.get("temperature", temperature)) != temperature:
        print(f"ERROR: state.json temperature {state.get('temperature')} != requested {temperature} K "
              f"({run_dir}); the temperature list in the config changed.", file=sys.stderr)
        return 20
    previous = state.get("config_fingerprint")
    if previous and previous != fingerprint and int(state.get("completed_steps", 0)) > 0:
        print(f"ERROR: workflow settings ({', '.join(FINGERPRINT_KEYS)}) changed since this trajectory started "
              f"({run_dir}). Revert the config, or delete 'config_fingerprint' from state.json if intentional.",
              file=sys.stderr)
        return 20
    state["config_fingerprint"] = fingerprint
    reliability = config["reliability"]
    if int(state.get("consecutive_failures", 0)) >= int(reliability["max_consecutive_failures"]):
        state.update(status="failed", error="Maximum consecutive failure count reached")
        write_state(run_dir, state)
        return 20
    if int(state["next_segment"]) > int(reliability["max_segments"]):
        state.update(status="failed", error="Maximum successful segment count reached")
        write_state(run_dir, state)
        return 20
    remaining = int(config["target_steps"]) - int(state["completed_steps"])
    if remaining <= 0:
        state["status"] = "complete"
        write_state(run_dir, state)
        (run_dir / "DONE").touch()
        return 3
    symbols, counts = parse_poscar(run_dir / "POSCAR")
    notes = write_incar(run_dir / "INCAR", config, temperature, remaining, symbols, counts)
    if state.get("status") == "running" and (run_dir / "XDATCAR").is_file() and (run_dir / "XDATCAR").stat().st_size > 0:
        # Previous attempt was never finalized (job killed/requeued before
        # finalize-segment wrote state). Keep its output instead of deleting it.
        orphan_dir = run_dir / "orphaned_attempts" / (
            f"attempt_{int(state.get('attempts_total', 0)):04d}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        orphan_dir.mkdir(parents=True, exist_ok=True)
        for filename in SEGMENT_OUTPUT_FILES:
            candidate = run_dir / filename
            if candidate.exists():
                shutil.move(str(candidate), str(orphan_dir / filename))
        print(f"WARNING: previous attempt was not finalized; moved its output to {orphan_dir}", file=sys.stderr)
    for filename in SEGMENT_OUTPUT_FILES:
        candidate = run_dir / filename
        if candidate.exists():
            candidate.unlink()
    stopcar = run_dir / "STOPCAR"
    if stopcar.exists():
        stopcar.unlink()
    (run_dir / "ACTIVE_JOB").write_text(os.environ.get("SLURM_JOB_ID", f"local-{os.getpid()}") + "\n", encoding="utf-8")
    state["status"] = "running"
    state["attempts_total"] = int(state.get("attempts_total", 0)) + 1
    state["requested_steps_this_segment"] = remaining
    state["setup"] = notes
    write_state(run_dir, state)
    print(f"segment={state['next_segment']} remaining={remaining} {notes[0]}")
    return 0


def finalize_segment(run_dir: Path, config: dict, temperature: int, vasp_exit_code: int) -> int:
    state = read_state(run_dir, temperature)
    xdatcar = run_dir / "XDATCAR"
    trajectory = None
    trajectory_parse_error = None
    if xdatcar.exists():
        try:
            trajectory = read_xdatcar(xdatcar)
        except Exception as exc:
            trajectory_parse_error = str(exc)
    quality = assess_segment(run_dir, config, temperature, trajectory, vasp_exit_code)
    if trajectory_parse_error:
        quality["issues"].append({
            "severity": "FAILED", "check": "trajectory_parse",
            "message": trajectory_parse_error,
        })
        quality["status"] = "FAILED"
        if quality["exit_reason"] not in FATAL_PATTERNS:
            quality["exit_reason"] = "trajectory_parse_failure"
            quality["retryable"] = True
    previous_segments = sorted((run_dir / "segments").glob("*/XDATCAR"))
    if trajectory is not None and trajectory.frames and previous_segments:
        try:
            previous = read_xdatcar(previous_segments[-1])
            compatible(previous, trajectory, xdatcar)
            boundary_delta = trajectory.frames[0] - previous.frames[-1]
            if trajectory.coordinate_type.lower() == "direct":
                boundary_delta -= np.rint(boundary_delta)
                boundary_delta = boundary_delta @ trajectory.lattice
            boundary_jump = float(np.max(np.sqrt(np.sum(boundary_delta * boundary_delta, axis=1))))
            quality["metrics"]["restart_boundary_displacement_A"] = boundary_jump
            threshold = float(config["reliability"]["maximum_single_step_displacement_A"])
            if boundary_jump > threshold:
                raise ValueError(f"Restart boundary displacement {boundary_jump:.3f} A exceeds {threshold:.3f} A")
        except Exception as exc:
            quality["status"] = "FAILED"
            quality["exit_reason"] = "restart_continuity_failure"
            quality["retryable"] = False
            quality["issues"].append({
                "severity": "FAILED", "check": "restart_continuity", "message": str(exc),
            })
    frames = quality["complete_frames"]
    target = int(config["target_steps"])
    projected_completed = int(state["completed_steps"]) + frames
    contcar = run_dir / "CONTCAR"
    if quality["status"] != "FAILED" and projected_completed < target and (
        not contcar.exists() or contcar.stat().st_size == 0
    ):
        quality["status"] = "FAILED"
        quality["exit_reason"] = "missing_restart_structure"
        quality["retryable"] = False
        quality["issues"].append({
            "severity": "FAILED", "check": "contcar", "message": "CONTCAR is missing or empty for restart",
        })

    if quality["status"] == "FAILED":
        attempt_number = int(state.get("attempts_total", 1))
        failed_dir = run_dir / "failed_attempts" / f"attempt_{attempt_number:04d}"
        archive_attempt(run_dir, failed_dir, quality)
        state["failures_total"] = int(state.get("failures_total", 0)) + 1
        state["consecutive_failures"] = int(state.get("consecutive_failures", 0)) + 1
        state.update(
            last_exit_reason=quality["exit_reason"], last_quality=quality["status"],
            vasp_exit_code=vasp_exit_code,
        )
        wavcar = run_dir / "WAVECAR"
        if wavcar.exists():
            shutil.move(str(wavcar), str(failed_dir / "WAVECAR"))
        retry_limit = int(config["reliability"]["max_consecutive_failures"])
        if quality["retryable"] and state["consecutive_failures"] < retry_limit:
            state["status"] = "ready"
            write_state(run_dir, state)
            print(
                f"Retryable {quality['exit_reason']}; failure {state['consecutive_failures']}/{retry_limit}. Requeue required.",
                file=sys.stderr,
            )
            return 11
        state.update(status="failed", error=f"Quality check failed: {quality['exit_reason']}")
        write_state(run_dir, state)
        print(f"Non-retryable or exhausted failure: {quality['exit_reason']}", file=sys.stderr)
        return 20

    segment_number = int(state["next_segment"])
    segment_dir = run_dir / "segments" / f"{segment_number:04d}"
    archive_attempt(run_dir, segment_dir, quality, trajectory=trajectory)
    segment_files = sorted((run_dir / "segments").glob("*/XDATCAR"))
    merge_xdatcar_files(run_dir / f"{MERGED_XDATCAR}.tmp", segment_files)
    (run_dir / f"{MERGED_XDATCAR}.tmp").replace(run_dir / MERGED_XDATCAR)

    completed = int(state["completed_steps"]) + frames
    if completed > target:
        state.update(status="failed", error=f"Completed {completed} frames, exceeding target {target}")
        write_state(run_dir, state)
        return 20
    if contcar.exists():
        shutil.copy2(contcar, run_dir / "POSCAR")
    state.update(
        completed_steps=completed, next_segment=segment_number + 1,
        last_segment_frames=frames, vasp_exit_code=vasp_exit_code,
        consecutive_failures=0, last_exit_reason=quality["exit_reason"], last_quality=quality["status"],
        status="complete" if completed == target else "ready",
    )
    if quality["exit_reason"] == "walltime_stop":
        state["walltime_restarts"] = int(state.get("walltime_restarts", 0)) + 1
    write_state(run_dir, state)
    if completed == target:
        (run_dir / "DONE").touch()
        print(f"Completed target: {completed}/{target} frames")
        return 0
    print(f"Segment archived: {completed}/{target} frames; requeue required")
    return 10


def build_resume_plan(root: Path, config: dict, reset_failures: bool = False) -> dict:
    """Validate archived progress and return a sparse Slurm array for unfinished temperatures."""
    target = int(config["target_steps"])
    resumable: list[int] = []
    rows: list[dict] = []
    errors: list[str] = []
    repaired: list[str] = []
    pending_done_repairs: list[tuple[Path, int]] = []
    pending_failure_resets: list[tuple[Path, dict, int, int]] = []
    retry_limit = int(config["reliability"]["max_consecutive_failures"])

    for index, raw_temperature in enumerate(config["temperatures"]):
        temperature = int(raw_temperature)
        run_dir = root / "runs" / f"T{temperature:04d}"
        row = {"array_index": index, "temperature_K": temperature, "run_dir": str(run_dir)}
        rows.append(row)
        required = [run_dir / name for name in ("state.json", "POSCAR", "KPOINTS", "POTCAR")]
        missing = [str(path) for path in required if not path.is_file() or path.stat().st_size == 0]
        if missing:
            errors.append(f"T={temperature} K is missing resume files: {', '.join(missing)}")
            row.update(status="invalid", error="missing resume files")
            continue

        try:
            state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
            completed = int(state["completed_steps"])
            next_segment = int(state["next_segment"])
        except Exception as exc:
            errors.append(f"T={temperature} K has an invalid state.json: {exc}")
            row.update(status="invalid", error="invalid state.json")
            continue

        segment_root = run_dir / "segments"
        segment_dirs = sorted(path for path in segment_root.glob("*") if path.is_dir()) if segment_root.exists() else []
        numbers: list[int] = []
        frame_total = 0
        segment_error = None
        for segment_dir in segment_dirs:
            if not re.fullmatch(r"\d{4}", segment_dir.name):
                segment_error = f"segment directory must use four digits: {segment_dir}"
                break
            numbers.append(int(segment_dir.name))
            trajectory_path = segment_dir / "XDATCAR"
            if not trajectory_path.is_file():
                segment_error = f"archived segment is missing XDATCAR: {trajectory_path}"
                break
            try:
                frame_total += len(read_xdatcar(trajectory_path).frames)
            except Exception as exc:
                segment_error = f"cannot read {trajectory_path}: {exc}"
                break
        expected_numbers = list(range(1, len(numbers) + 1))
        if segment_error is None and numbers != expected_numbers:
            segment_error = f"segment numbering is not contiguous: found {numbers}, expected {expected_numbers}"
        if segment_error is not None:
            errors.append(f"T={temperature} K: {segment_error}")
            row.update(status="invalid", error=segment_error)
            continue
        if completed != frame_total:
            message = f"state completed_steps={completed}, but archived segments contain {frame_total} frames"
            errors.append(f"T={temperature} K: {message}")
            row.update(status="invalid", error=message)
            continue
        expected_next = len(segment_dirs) + 1
        if next_segment != expected_next:
            message = f"state next_segment={next_segment}, expected {expected_next} from archived segments"
            errors.append(f"T={temperature} K: {message}")
            row.update(status="invalid", error=message)
            continue
        if completed < 0 or completed > target:
            message = f"completed_steps={completed} is outside 0..{target}"
            errors.append(f"T={temperature} K: {message}")
            row.update(status="invalid", error=message)
            continue
        if segment_dirs:
            last_contcar = segment_dirs[-1] / "CONTCAR"
            if not last_contcar.is_file() or last_contcar.stat().st_size == 0:
                message = f"last segment is missing restart CONTCAR: {last_contcar}"
                errors.append(f"T={temperature} K: {message}")
                row.update(status="invalid", error=message)
                continue
            if sha256(last_contcar) != sha256(run_dir / "POSCAR"):
                message = "run POSCAR does not match the latest archived segment CONTCAR"
                errors.append(f"T={temperature} K: {message}")
                row.update(status="invalid", error=message)
                continue

        done = run_dir / "DONE"
        if completed == target:
            if not done.exists():
                pending_done_repairs.append((done, temperature))
            row.update(status="complete", completed_steps=completed, next_segment=next_segment)
            continue
        if done.exists():
            message = f"DONE exists but only {completed}/{target} frames are archived"
            errors.append(f"T={temperature} K: {message}")
            row.update(status="invalid", error=message)
            continue
        failures = int(state.get("consecutive_failures", 0))
        if failures >= retry_limit:
            if not reset_failures:
                row.update(
                    status="blocked", completed_steps=completed, next_segment=next_segment,
                    error=f"consecutive_failures={failures} reached limit {retry_limit}",
                )
                continue
            pending_failure_resets.append((run_dir, state, temperature, failures))
        resumable.append(index)
        row.update(status="resumable", completed_steps=completed, next_segment=next_segment)

    if True:
        for done, temperature in pending_done_repairs:
            done.touch()
            repaired.append(f"T={temperature} K: restored missing DONE marker")
        reset_time = dt.datetime.now(dt.timezone.utc).isoformat()
        for run_dir, state, temperature, failures in pending_failure_resets:
            state.setdefault("manual_resume_resets", []).append({
                "reset_at_utc": reset_time,
                "previous_consecutive_failures": failures,
                "previous_status": state.get("status"),
                "previous_error": state.get("error", ""),
                "previous_exit_reason": state.get("last_exit_reason", ""),
            })
            state["consecutive_failures"] = 0
            state["status"] = "ready"
            state.pop("error", None)
            write_state(run_dir, state)
            repaired.append(
                f"T={temperature} K: reset consecutive_failures {failures}->0 for explicit manual resume"
            )

    report = {
        "status": "FAILED" if errors else "PASS",
        "target_steps": target,
        "array_indices": resumable,
        "array_spec": ",".join(map(str, resumable)),
        "all_complete": not resumable and all(row.get("status") == "complete" for row in rows),
        "repaired": repaired,
        "errors": errors,
        "temperatures": rows,
    }
    (root / "resume_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if errors and not resumable:
        raise ValueError("Resume validation failed: " + "; ".join(errors))
    if errors:
        report["status"] = "PARTIAL"
        (root / "resume_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for message in errors:
            print(f"WARNING resume skipped: {message}", file=sys.stderr)
    if not resumable and not report["all_complete"]:
        blocked = [row["temperature_K"] for row in rows if row.get("status") == "blocked"]
        report["status"] = "BLOCKED"
        (root / "resume_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"No temperature is resumable; blocked temperatures: {blocked}")
    return report


def record_submission(root: Path, config_path: Path, array_job: str, analysis_job: str) -> None:
    record = {
        "submitted_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "array_job_id": array_job, "analysis_job_id": analysis_job,
        "config_path": str(config_path), "config_sha256": sha256(config_path),
    }
    temporary = root / "submission.json.tmp"
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    temporary.replace(root / "submission.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=(
            "temperatures", "environment-report", "initialize", "resume-plan", "prepare-magnetism", "select-magnetism",
            "prepare-segment", "finalize-segment", "record-submission", "apply-defect",
            "find-interstitials", "find-vacancies",
        ),
    )
    parser.add_argument("--config", type=Path, default=Path("workflow_config.json"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--temperature", type=int)
    parser.add_argument("--vasp-exit-code", type=int, default=0)
    parser.add_argument("--array-job")
    parser.add_argument("--analysis-job")
    parser.add_argument("--reset-failures", action="store_true")
    parser.add_argument("--element", help="find-vacancies: restrict to one element")
    parser.add_argument("--structure", type=Path, help="find-*: POSCAR/CONTCAR to analyse (default: root POSCAR, else CONTCAR)")
    parser.add_argument("--json", action="store_true", help="find-*: print JSON instead of a table")
    args = parser.parse_args()
    config = load_config(args.config.resolve())
    if args.command == "temperatures":
        print(",".join(str(int(value)) for value in config["temperatures"]))
        return 0
    if args.command == "environment-report":
        environment_report(args.root.resolve(), config)
        return 0
    if args.command == "initialize":
        initialize(args.root.resolve(), config)
        return 0
    if args.command == "resume-plan":
        report = build_resume_plan(args.root.resolve(), config, reset_failures=args.reset_failures)
        print("COMPLETE" if report["all_complete"] else report["array_spec"])
        return 0
    if args.command == "prepare-magnetism":
        return prepare_magnetism(args.root.resolve(), config)
    if args.command == "select-magnetism":
        select_magnetism(args.root.resolve(), config)
        return 0
    if args.command in {"find-interstitials", "find-vacancies"}:
        root = args.root.resolve()
        source = args.structure or (root / "POSCAR" if (root / "POSCAR").exists() else root / "CONTCAR")
        structure = parse_poscar_structure(Path(source))
        header = f"structure: {source} ({sum(structure['counts'])} atoms)"
        if args.command == "find-interstitials":
            types = interstitial_site_types(structure["frac_coords"], structure["species"], structure["lattice"])
            rows = interstitial_rows(types)
            if args.json:
                print(json.dumps([{k: v for k, v in row.items() if k != "coordination_text"} for row in rows], indent=2))
            else:
                print(header)
                print(format_site_table(rows, f"{len(rows)} interstitial site types (0 = largest void):", INTERSTITIAL_COLUMNS))
            return 0
        elements = [args.element] if args.element else structure["symbols"]
        output = {}
        for element in elements:
            catalogue = vacancy_site_types(
                structure["frac_coords"], structure["species"], structure["lattice"], element
            )
            rows = describe_vacancy_types(catalogue, element)
            for row, entry in zip(rows, catalogue["types"]):
                row["example_site_index"] = [
                    i for i, sym in enumerate(structure["species"]) if sym == element
                ].index(entry["members"][0])
            output[element] = {"method": catalogue["method"], "spacegroup": catalogue["spacegroup"], "types": rows}
        if args.json:
            print(json.dumps(output, indent=2))
        else:
            print(header)
            for element, item in output.items():
                title = f"{element}: {len(item['types'])} site type(s), {item['method']} classification"
                if item["spacegroup"]:
                    title += f", {item['spacegroup']}"
                print(format_site_table(
                    item["types"], title,
                    VACANCY_COLUMNS + [("example_site_index", "example_index")],
                ))
        return 0
    if args.command == "apply-defect":
        try:
            report = apply_defect(args.root.resolve() / "POSCAR", config)
        except ValueError as exc:  # bad defect settings or an ambiguous site: show the message, not a traceback
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        (args.root.resolve() / "defect_report.json").write_text(json.dumps(report, indent=2) + "\n")
        for warning in report.get("warnings", []):
            print(f"WARNING: {warning}", file=sys.stderr)
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.command == "record-submission":
        if not args.array_job or not args.analysis_job:
            parser.error("--array-job and --analysis-job are required")
        record_submission(args.root.resolve(), args.config.resolve(), args.array_job, args.analysis_job)
        return 0
    if args.run_dir is None or args.temperature is None:
        parser.error("--run-dir and --temperature are required for segment commands")
    if args.command == "prepare-segment":
        return prepare_segment(args.run_dir.resolve(), config, args.temperature)
    return finalize_segment(args.run_dir.resolve(), config, args.temperature, args.vasp_exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
