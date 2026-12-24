"""Composition-based smearing selection (same rules as EOS_temperature).

Standard library only, so it also runs inside Slurm jobs without pymatgen.
"""
from __future__ import annotations

from typing import Iterable, Mapping

# Elements for which pymatgen's Element.is_metal is False.
NONMETALS = frozenset(
    "H He B C N O F Ne Si P S Cl Ar Ge As Se Br Kr Sb Te I Xe Po At Rn".split()
)
DEFAULTS = {
    "mode": "auto",
    "metal_ismear": 1, "metal_sigma": 0.2,
    "oxide_ismear": 0, "oxide_sigma": 0.05,
    "nonmetal_ismear": 0, "nonmetal_sigma": 0.05,
}


def select_smearing(elements: Iterable[str],
                    settings: Mapping | None = None) -> tuple[int, float, str, str]:
    """Return (ISMEAR, SIGMA, character, reason)."""
    options = {**DEFAULTS, **(settings or {})}
    symbols = set(elements)
    mode = options["mode"]
    if mode in ("metal", "oxide", "nonmetal"):
        character, reason = mode, "manual override"
    elif mode != "auto":
        raise ValueError(f"smearing mode must be auto, metal, oxide or nonmetal, not {mode!r}")
    elif "O" in symbols and len(symbols) > 1:
        character, reason = "oxide", "POSCAR contains oxygen"
    elif symbols and not symbols & NONMETALS:
        character, reason = "metal", "all POSCAR elements are metallic"
    else:
        character, reason = "nonmetal", "safe default; metallicity not established"
    return (int(options[f"{character}_ismear"]), float(options[f"{character}_sigma"]),
            character, reason)
