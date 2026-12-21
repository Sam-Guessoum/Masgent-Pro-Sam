#!/usr/bin/env python3
"""Validate and merge complete XDATCAR frames without modifying coordinates."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


MARKER = re.compile(r"^\s*(Direct|Cartesian)\s+configuration\s*=\s*(\d+)\s*$", re.IGNORECASE)


@dataclass
class Xdatcar:
    header: list[str]
    symbols: list[str]
    counts: list[int]
    lattice: np.ndarray
    coordinate_type: str
    frames: list[np.ndarray]

    @property
    def atom_count(self) -> int:
        return sum(self.counts)

    def write(self, path: Path) -> None:
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(self.header)
            for index, frame in enumerate(self.frames, start=1):
                handle.write(f"{self.coordinate_type} configuration= {index:8d}\n")
                for xyz in frame:
                    handle.write(" ".join(f"{value:20.12f}" for value in xyz) + "\n")


def read_xdatcar(path: Path | str) -> Xdatcar:
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    if len(lines) < 8:
        raise ValueError(f"XDATCAR is too short: {path}")
    scale = float(lines[1].strip())
    raw_lattice = np.array([[float(value) for value in lines[i].split()[:3]] for i in range(2, 5)])
    if scale < 0:
        target_volume = abs(scale)
        raw_volume = abs(np.linalg.det(raw_lattice))
        scale = (target_volume / raw_volume) ** (1.0 / 3.0)
    lattice = raw_lattice * scale
    try:
        counts = [int(value) for value in lines[5].split()]
        symbols = [f"X{i + 1}" for i in range(len(counts))]
        header_end = 6
    except ValueError:
        symbols = lines[5].split()
        counts = [int(value) for value in lines[6].split()]
        header_end = 7
    if len(symbols) != len(counts):
        raise ValueError(f"Element/count mismatch in {path}")
    atom_count = sum(counts)
    frames: list[np.ndarray] = []
    coordinate_type = "Direct"
    index = header_end
    while index < len(lines):
        match = MARKER.match(lines[index].strip())
        if not match:
            index += 1
            continue
        coordinate_type = match.group(1).capitalize()
        start = index + 1
        end = start + atom_count
        if end > len(lines):
            break
        rows = []
        complete = True
        for line in lines[start:end]:
            fields = line.split()
            if len(fields) < 3:
                complete = False
                break
            try:
                rows.append([float(fields[0]), float(fields[1]), float(fields[2])])
            except ValueError:
                complete = False
                break
        if not complete:
            break
        frames.append(np.asarray(rows, dtype=float))
        index = end
    return Xdatcar(lines[:header_end], symbols, counts, lattice, coordinate_type, frames)


def compatible(reference: Xdatcar, candidate: Xdatcar, path: Path) -> None:
    if reference.symbols != candidate.symbols or reference.counts != candidate.counts:
        raise ValueError(f"Element order or atom counts differ in {path}")
    if reference.coordinate_type.lower() != candidate.coordinate_type.lower():
        raise ValueError(f"Coordinate types differ in {path}")
    if not np.allclose(reference.lattice, candidate.lattice, rtol=1e-8, atol=1e-8):
        raise ValueError(f"Lattice vectors differ in {path}; fixed-cell merging is unsafe")


def merge_xdatcar_files(output: Path | str, inputs: Iterable[Path | str]) -> int:
    paths = [Path(path) for path in inputs]
    if not paths:
        raise ValueError("No XDATCAR segments were supplied")
    merged = read_xdatcar(paths[0])
    if not merged.frames:
        raise ValueError(f"No complete frames in {paths[0]}")
    for path in paths[1:]:
        current = read_xdatcar(path)
        compatible(merged, current, path)
        if not current.frames:
            raise ValueError(f"No complete frames in {path}")
        merged.frames.extend(current.frames)
    merged.write(Path(output))
    return len(merged.frames)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    count = merge_xdatcar_files(args.output, args.inputs)
    print(f"Wrote {count} complete frames to {args.output}")


if __name__ == "__main__":
    main()
