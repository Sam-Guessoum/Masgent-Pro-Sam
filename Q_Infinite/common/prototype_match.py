#!/usr/bin/env python3
"""Match a (possibly disordered/SQS) structure against a catalog of ordered
aristotypes, recovering the parent prototype and its sublattices.

Extracted from Reaction_stability's Equilibrium_volume_est.py so that boards
other than the EOS/stability ones can identify a parent lattice without
depending on a board-local script. The catalog itself (sqs_prototypes.json)
covers single-sublattice parents (fcc_a1, bcc_a2, hcp_a3) and ordered
multi-sublattice ones (cscl_b2, aucu_l10, gamma_l12, fe3al_d03, heusler_l21,
sigma_d8b, Laves phases, ...), and matching is species-blind, so it works for
anion-free alloys/HEAs -- unlike Equilibrium_volume_est's
recover_sqs_parent_symmetry(), which requires exactly one framework anion and
returns None immediately for a pure intermetallic.

The behavior here is intentionally identical to the original functions; see
match_prototype_catalog's docstring for the geometric-degeneracy caveat.
"""
from __future__ import annotations

import json
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any

DEFAULT_PROTOTYPE_CATALOG = Path(__file__).resolve().with_name("sqs_prototypes.json")

CATALOG_ALIASES = {
    "fcc": "fcc_a1", "bcc": "bcc_a2", "hcp": "hcp_a3",
    "b2": "cscl_b2", "l10": "aucu_l10", "l12": "gamma_l12",
    "d03": "fe3al_d03", "l21": "heusler_l21", "heusler": "heusler_l21",
    "c14": "mgzn2_c14", "c15": "mgcu2_c15", "sigma": "sigma_d8b",
    "perovskite": "perovskite_e21",
}
_CATALOG_PLACEHOLDERS = [
    "H", "Li", "Be", "B", "C", "N", "O", "F", "Na", "Mg",
    "Al", "Si", "P", "S", "Cl",
]


def load_prototype_catalog(path: Path = DEFAULT_PROTOTYPE_CATALOG) -> dict[str, dict[str, Any]]:
    """Load the static prototype catalog (never ATAT at runtime)."""
    if not path.is_file():
        raise ValueError(f"prototype catalog not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("prototypes"), dict):
        raise ValueError(f"unsupported prototype catalog schema: {path}")
    return data["prototypes"]


def catalog_reference(record: dict[str, Any]) -> tuple[Any, dict[str, str]]:
    from pymatgen.core import Lattice, Structure

    roles = list(record["site_roles"])
    unique_roles = list(dict.fromkeys(roles))
    if len(unique_roles) > len(_CATALOG_PLACEHOLDERS):
        raise ValueError("prototype has more sublattices than available placeholders")
    role_to_species = dict(zip(unique_roles, _CATALOG_PLACEHOLDERS))
    species_to_role = {species: role for role, species in role_to_species.items()}
    reference = Structure(
        Lattice(record["lattice_matrix"]),
        [role_to_species[role] for role in roles],
        record["frac_coords"],
    )
    return reference, species_to_role


def match_catalog_record(structure: Any, record: dict[str, Any], ltol: float = 0.2,
                         stol: float = 0.3, angle_tol: float = 5.0) -> list[dict[str, Any]] | None:
    """Map a real SQS onto one JSON parent and recover its sublattices."""
    from pymatgen.analysis.structure_matcher import FrameworkComparator, StructureMatcher

    reference, species_to_role = catalog_reference(record)
    matcher = StructureMatcher(ltol=ltol, stol=stol, angle_tol=angle_tol,
        primitive_cell=False, attempt_supercell=True, allow_subset=False,
        comparator=FrameworkComparator())
    if not matcher.fit(reference, structure):
        return None
    expanded = reference.copy()
    if len(reference) != len(structure):
        try:
            matrix = matcher.get_supercell_matrix(structure, reference)
        except ValueError:
            return None
        if matrix is None:
            return None
        expanded.make_supercell(matrix)
    if len(expanded) != len(structure):
        return None
    expanded.scale_lattice(structure.volume)
    site_matcher = StructureMatcher(ltol=ltol, stol=stol, angle_tol=angle_tol,
        primitive_cell=False, attempt_supercell=False, allow_subset=False,
        comparator=FrameworkComparator())
    try:
        mapping = site_matcher.get_mapping(structure, expanded)
    except ValueError:
        mapping = None
    if mapping is None:
        return None
    indices_by_role: dict[str, list[int]] = {}
    for reference_index, structure_index in enumerate(mapping):
        symbol = expanded[reference_index].specie.symbol
        indices_by_role.setdefault(species_to_role[symbol], []).append(int(structure_index))
    return [{
        "wyckoff": f"catalog:{role}", "multiplicity": len(indices),
        "composition": dict(Counter(structure[index].specie.symbol for index in indices)),
    } for role, indices in indices_by_role.items()]


def sublattice_separation(groups: list[dict[str, Any]]) -> float:
    """Mean total-variation distance between normalized site compositions."""
    distributions = []
    for group in groups:
        total = sum(group["composition"].values())
        distributions.append({el: count / total for el, count in group["composition"].items()})
    distances = []
    for left, right in combinations(distributions, 2):
        elements = set(left) | set(right)
        distances.append(0.5 * sum(abs(left.get(el, 0.0) - right.get(el, 0.0)) for el in elements))
    return sum(distances) / len(distances) if distances else 0.0


def match_prototype_catalog(structure: Any, catalog_path: Path = DEFAULT_PROTOTYPE_CATALOG,
                            requested: str = "auto", symmetry_hint: int | None = None,
                            role_count_hint: int | None = None
                            ) -> tuple[str, list[dict[str, Any]], int, list[dict[str, Any]]] | None:
    """Select a prototype using geometry, symmetry and site chemistry.

    Returns (name, sublattice_groups, space_group_number, ranking) or None.

    CAVEAT carried over from the original implementation: FrameworkComparator
    ignores species entirely, so a plain disordered solid solution sits on
    exactly the same point set as an ordered decoration of the same parent
    (random fcc vs. L1_2) and WILL fit the ordered prototype. Geometry alone
    cannot separate "genuinely ordered" from "same point lattice". The
    separation/role-count scoring below prefers the simpler description unless
    site compositions are actually chemically distinct, but an explicit
    `requested` prototype (the caller asserting "this really is B2") remains
    the trustworthy path; `auto` is best-effort and should be verified.
    """
    catalog = load_prototype_catalog(catalog_path)
    if requested.lower() not in {"auto", "none"}:
        requested_name = CATALOG_ALIASES.get(requested.lower(), requested)
        selected = [name for name in catalog if name.upper() == requested_name.upper()]
        if not selected:
            raise ValueError(f"prototype catalog contains no family named {requested!r}")
    else:
        selected = sorted(name for name in catalog if name != "liquid")
    candidates = []
    for name in selected:
        record = catalog[name]
        groups = match_catalog_record(structure, record)
        if groups is None:
            continue
        separation = sublattice_separation(groups)
        role_count = len(groups)
        symmetry_bonus = 0.15 if symmetry_hint and int(record["space_group_number"]) == symmetry_hint else 0.0
        wyckoff_bonus = 0.10 if role_count_hint and role_count == role_count_hint else 0.0
        # A more complex decoration must be justified by chemically distinct
        # site populations. This resolves disordered FCC vs L1_1/L1_2 without
        # blindly preferring the prototype with the most sublattices.
        score = separation + symmetry_bonus + wyckoff_bonus - 0.04 * max(0, role_count - 1)
        candidates.append({
            "name": name, "groups": groups, "score": score,
            "separation": separation, "role_count": role_count,
            "space_group_number": int(record["space_group_number"]),
        })
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["score"], -item["role_count"], item["name"]), reverse=True)
    best = candidates[0]
    ranking = [{key: value for key, value in item.items() if key != "groups"} for item in candidates]
    return best["name"], best["groups"], best["space_group_number"], ranking
