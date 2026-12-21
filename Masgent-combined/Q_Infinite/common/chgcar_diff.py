#!/usr/bin/env python3
"""Charge-density arithmetic on a shared FFT grid: differences, planar averages,
and running integrals.

Workflow-agnostic. The consumer (Surface adsorption CDD, a NEB reaction-path
Delta_rho, an interface CDD, ...) decides *which* CHGCARs and *what* coefficients;
this module only does the mechanics and refuses to operate across mismatched
grids.

    from common.chgcar_diff import cdd, planar_average, running_integral
    d = cdd(full, slab, adsorbate)                 # full - slab - adsorbate
    x, rho = planar_average(d, axis=2)             # Angstrom, planar-avg Delta_rho(z)
    q = running_integral(x, rho)                   # arb. scale; zero-crossings matter
    d.write_file("CHGCAR_diff")                    # -> VESTA isosurface
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

try:  # pymatgen is a workflow-wide dependency; import lazily-friendly anyway
    from pymatgen.io.vasp.outputs import Chgcar
except Exception:  # noqa: BLE001  pragma: no cover
    Chgcar = None  # type: ignore


def _grid(c) -> tuple[int, int, int]:
    return tuple(c.dim)


def linear_combination(chgcars: Sequence, coeffs: Sequence[float]):
    """Return sum_i coeffs[i] * chgcars[i] as a new Chgcar. All must share a grid
    and a lattice; the structure/lattice of chgcars[0] is carried through."""
    if len(chgcars) != len(coeffs):
        raise ValueError("chgcars and coeffs differ in length")
    if not chgcars:
        raise ValueError("no CHGCARs given")
    g0 = _grid(chgcars[0])
    for k, c in enumerate(chgcars):
        if _grid(c) != g0:
            raise ValueError(
                f"FFT grid mismatch: chgcars[0] is {g0}, chgcars[{k}] is {_grid(c)} "
                f"-- the runs must share ENCUT / PREC / cell")
    acc = None
    for c, w in zip(chgcars, coeffs):
        term = {k: np.asarray(v) * w for k, v in c.data.items()}
        acc = term if acc is None else {k: acc[k] + term[k] for k in acc}
    return type(chgcars[0])(chgcars[0].poscar, acc)


def cdd(full, *fragments):
    """Charge-density difference: full - sum(fragments), on a shared grid."""
    return linear_combination([full, *fragments], [1.0, *([-1.0] * len(fragments))])


def planar_average(chgcar, axis: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """(coordinate in Angstrom, planar-averaged value) along a cell axis."""
    avg = chgcar.get_average_along_axis(axis)
    length = float(np.linalg.norm(chgcar.structure.lattice.matrix[axis]))
    x = np.linspace(0.0, length, len(avg), endpoint=False)
    return x, np.asarray(avg)


def running_integral(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Cumulative trapezoid of y(x), same length as x, starting at 0. Scale is
    arbitrary but consistent between curves; the sign and zero-crossings show
    where charge accumulates vs is depleted."""
    x, y = np.asarray(x), np.asarray(y)
    step = 0.5 * (y[1:] + y[:-1]) * np.diff(x)
    return np.concatenate([[0.0], np.cumsum(step)])[: len(x)]
