#!/usr/bin/env python3
"""Build and validate a concatenated VASP POTCAR in POSCAR species order."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping

HERE = Path(__file__).resolve().parent
PARAMETER_SETS = HERE / "vasp_parameter_sets.json"
POTCAR_CONFIG = HERE / "potcar_config.json"

LEGACY_SUFFIX = {
    'Ac': '',
    'Ag': '',
    'Al': '',
    'Am': '',
    'Ar': '',
    'As': '',
    'At': '',
    'Au': '',
    'B': '',
    'Ba': '_sv',
    'Be': '_sv',
    'Bi': '',
    'Br': '',
    'C': '',
    'Ca': '_sv',
    'Cd': '',
    'Ce': '',
    'Cl': '',
    'Cm': '',
    'Co': '_pv',
    'Cr': '_pv',
    'Cs': '_sv',
    'Cu': '_pv',
    'Dy': '_3',
    'Er': '_3',
    'Eu': '',
    'F': '',
    'Fe': '_pv',
    'Fr': '_sv',
    'Ga': '_d',
    'Gd': '',
    'Ge': '_d',
    'H': '',
    'He': '',
    'Hf': '_pv',
    'Hg': '',
    'Ho': '_3',
    'I': '',
    'In': '_d',
    'Ir': '',
    'K': '_sv',
    'Kr': '',
    'La': '',
    'Li': '_sv',
    'Lu': '_3',
    'Mg': '_pv',
    'Mn': '_pv',
    'Mo': '_pv',
    'N': '',
    'Na': '_pv',
    'Nb': '_pv',
    'Nd': '_3',
    'Ne': '',
    'Ni': '_pv',
    'Np': '',
    'O': '',
    'Os': '_pv',
    'P': '',
    'Pa': '',
    'Pb': '_d',
    'Pd': '',
    'Pm': '_3',
    'Po': '_d',
    'Pr': '_3',
    'Pt': '',
    'Pu': '',
    'Ra': '_sv',
    'Rb': '_sv',
    'Re': '_pv',
    'Rh': '_pv',
    'Rn': '',
    'Ru': '_pv',
    'S': '',
    'Sb': '',
    'Sc': '_sv',
    'Se': '',
    'Si': '',
    'Sm': '_3',
    'Sn': '_d',
    'Sr': '_sv',
    'Ta': '_pv',
    'Tb': '_3',
    'Tc': '_pv',
    'Te': '',
    'Th': '',
    'Ti': '_pv',
    'Tl': '_d',
    'Tm': '_3',
    'U': '',
    'V': '_pv',
    'W': '_pv',
    'Xe': '',
    'Y': '_sv',
    'Yb': '_2',
    'Zn': '',
    'Zr': '_sv',
}
TITLE_RE = re.compile(r"^\s*TITEL\s*=\s*\S+\s+(\S+)", re.MULTILINE)
ENMAX_RE = re.compile(r"ENMAX\s*=\s*([0-9.+\-Ee]+)")


class PotcarError(RuntimeError):
    pass


def read_poscar_elements(path: str | Path) -> list[str]:
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 7:
        raise PotcarError(f"POSCAR is too short: {path}")
    elements = lines[5].split()
    counts = lines[6].split()
    if not elements or not all(re.fullmatch(r"[A-Z][a-z]?", item) for item in elements):
        raise PotcarError(f"POSCAR line 6 must contain VASP-5 element symbols: {path}")
    if len(elements) != len(counts):
        raise PotcarError(f"POSCAR element/count length mismatch: {path}")
    return elements


def legacy_label(symbol: str) -> str:
    """Element -> POTCAR label for the `legacy` scheme.

    2026-08-25: this used to be four hand-maintained sets (LEGACY_SV/PV/D/3)
    that could not express suffixes like Yb_2, and that disagreed with the
    Materials Project on ~30 elements. It is now the same explicit table as
    mp_compat (MP's own mapping, with Co kept at Co_pv).

    CONSEQUENCE, stated plainly: `legacy` no longer reproduces this project's
    historical POTCAR choices. The clearest case is V -- the script that
    produced HEA_project/Peter_Liaw/MoNbTaVW used V_sv (which is also what the
    VASP Wiki recommends), while MP uses V_pv, so re-running an old input
    through this scheme will NOT rebuild its original POTCAR. Energies from
    before and after this change are not comparable; `vasp.py compare` flags it.
    """
    return symbol + LEGACY_SUFFIX.get(symbol, "")


def _parameter_set_suffixes(name: str) -> dict[str, str]:
    data = json.loads(PARAMETER_SETS.read_text(encoding="utf-8"))
    try:
        return dict(data["parameter_sets"][name].get("potcar_suffix", {}))
    except KeyError as exc:
        raise PotcarError(f"unknown POTCAR parameter set: {name}") from exc


def resolve_labels(elements: Iterable[str], scheme: str = "legacy",
                   variants: Mapping[str, str] | None = None) -> list[str]:
    variants = dict(variants or {})
    suffixes = _parameter_set_suffixes("mp_compat_pbe_u_2026") if scheme == "mp_compat" else {}
    labels = []
    for symbol in elements:
        if symbol in variants:
            value = str(variants[symbol])
            label = value if value.startswith(symbol) else symbol + value
        elif scheme == "legacy":
            label = legacy_label(symbol)
        elif scheme == "standard":
            label = symbol
        elif scheme == "mp_compat":
            label = symbol + suffixes.get(symbol, "")
        else:
            raise PotcarError(f"unknown POTCAR scheme: {scheme}")
        labels.append(label)
    return labels


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def resolve_potcar_root(value: str | Path | None = None,
                        env_file: str | Path | None = None) -> Path:
    candidates = [str(value) if value else None, os.environ.get("POTCAR_ROOT"),
                  os.environ.get("VASP_PP_ROOT")]
    if env_file:
        candidates.append(_parse_env_file(Path(env_file)).get("POTCAR_ROOT"))
    if POTCAR_CONFIG.is_file():
        candidates.append(json.loads(POTCAR_CONFIG.read_text(encoding="utf-8")).get("default_root"))
    for candidate in candidates:
        if candidate:
            root = Path(os.path.expandvars(os.path.expanduser(candidate))).resolve()
            if not root.is_dir():
                raise PotcarError(f"POTCAR root is not a directory: {root}")
            return root
    raise PotcarError("POTCAR root is unset; use --potcar-root, POTCAR_ROOT, VASP_PP_ROOT, or --env-file")


def _dataset_info(path: Path, expected_element: str, requested_label: str) -> dict:
    data = path.read_bytes()
    text = data.decode("latin-1", errors="replace")
    match = TITLE_RE.search(text)
    if not match:
        raise PotcarError(f"POTCAR dataset has no parseable TITEL: {path}")
    title_label = match.group(1)
    title_element = title_label.split("_")[0]
    if title_element != expected_element:
        raise PotcarError(
            f"POTCAR element mismatch for {expected_element}: TITEL contains {title_label} in {path}"
        )
    enmax = ENMAX_RE.search(text)
    return {
        "element": expected_element,
        "requested_label": requested_label,
        "titel_label": title_label,
        "path": str(path.resolve()),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "enmax_eV": float(enmax.group(1)) if enmax else None,
        "data": data,
    }


def build_potcar(*, elements: Iterable[str], potcar_root: str | Path,
                 output: str | Path | None = "POTCAR", scheme: str = "legacy",
                 variants: Mapping[str, str] | None = None, family: str | None = None,
                 provenance: str | Path | None = None, workflow: str | None = None) -> dict:
    elements = list(elements)
    if len(elements) != len(set(elements)):
        raise PotcarError(f"POSCAR species line contains duplicate element blocks: {elements}")
    root = Path(potcar_root).resolve()
    labels = resolve_labels(elements, scheme, variants)
    rows = []
    for element, label in zip(elements, labels):
        candidates = []
        if family:
            candidates.append(root / family / label / "POTCAR")
        candidates.append(root / label / "POTCAR")
        source = next((path for path in candidates if path.is_file()), None)
        if source is None:
            raise PotcarError(f"missing POTCAR dataset for {element} ({label}); tried: {', '.join(map(str, candidates))}")
        rows.append(_dataset_info(source, element, label))

    combined = b"".join(row.pop("data") for row in rows)
    record = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "workflow": workflow,
        "potcar_root": str(root),
        "family": family,
        "scheme": scheme,
        "elements": elements,
        "labels": labels,
        "datasets": rows,
        "combined_sha256": hashlib.sha256(combined).hexdigest(),
        "size_bytes": len(combined),
        "max_enmax_eV": max((row["enmax_eV"] for row in rows if row["enmax_eV"] is not None), default=None),
    }
    if output is not None and Path(output) != Path(os.devnull):
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".build.", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(combined)
        try:
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        record["output"] = str(destination.resolve())
        provenance_path = Path(provenance) if provenance else destination.with_name(destination.name + ".provenance.json")
        provenance_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        record["provenance"] = str(provenance_path.resolve())
    return record


def _variant(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("variant must be ELEMENT=LABEL_OR_SUFFIX")
    element, label = value.split("=", 1)
    return element.strip(), label.strip()


def _env_variants(values: Mapping[str, str]) -> dict[str, str]:
    """Parse POTCAR_VARIANTS="Gd=Gd_3,Fe=Fe_pv" from a workflow env file."""
    raw = values.get("POTCAR_VARIANTS", "")
    variants: dict[str, str] = {}
    for item in re.split(r"[,\s]+", raw.strip()):
        if item:
            element, label = _variant(item)
            variants[element] = label
    return variants


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poscar", default="POSCAR")
    parser.add_argument("--output", default="POTCAR")
    parser.add_argument("--potcar-root")
    parser.add_argument("--env-file", default="active_cluster.env")
    parser.add_argument("--scheme", choices=("legacy", "standard", "mp_compat"), default="legacy")
    parser.add_argument("--variant", action="append", type=_variant, default=[], metavar="ELEMENT=LABEL")
    parser.add_argument("--family")
    parser.add_argument("--provenance")
    parser.add_argument("--workflow")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    try:
        env_values = _parse_env_file(Path(args.env_file))
        variants = _env_variants(env_values)
        variants.update(dict(args.variant))
        elements = read_poscar_elements(args.poscar)
        root = resolve_potcar_root(args.potcar_root, args.env_file)
        record = build_potcar(
            elements=elements, potcar_root=root,
            output=None if args.validate_only or Path(args.output) == Path(os.devnull) else args.output,
            scheme=args.scheme, variants=variants, family=args.family,
            provenance=args.provenance, workflow=args.workflow,
        )
    except (OSError, ValueError, PotcarError) as exc:
        parser.exit(2, f"ERROR: {exc}\n")
    action = "Validated" if args.validate_only or Path(args.output) == Path(os.devnull) else "Wrote"
    print(f"{action} POTCAR for {' '.join(record['elements'])}: {record['combined_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
