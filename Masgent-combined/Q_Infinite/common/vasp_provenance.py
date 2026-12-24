#!/usr/bin/env python3
"""Canonical VASP provenance parsing, validation, and energy comparison.

This module reads calculations; it never rewrites VASP inputs.  It deliberately
uses only the Python standard library so every Q_Infinite workflow can import it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PARAMETER_FILE = HERE / "vasp_parameter_sets.json"
FLOAT_TAGS = {"ENCUT", "EDIFF", "EDIFFG", "SIGMA", "POTIM", "HFSCREEN", "AEXX"}
INT_TAGS = {"ISPIN", "ISMEAR", "NELM", "NSW", "IBRION", "ISIF", "LDAUTYPE", "KPAR", "NCORE", "NPAR", "NBANDS"}
BOOL_TAGS = {"LDAU", "LASPH", "LHFCALC", "LUSE_VDW", "LSORBIT", "LNONCOLLINEAR"}
ENERGY_TAGS = ("ENCUT", "PREC", "LASPH", "ISMEAR", "SIGMA", "LDAU", "LDAUTYPE", "LDAUL", "LDAUU", "LDAUJ", "METAGGA", "GGA", "LHFCALC", "HFSCREEN", "AEXX", "LUSE_VDW", "IVDW")


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _scalar(value: str) -> Any:
    value = value.strip()
    upper = value.upper()
    if upper in {"T", ".TRUE.", "TRUE"}:
        return True
    if upper in {"F", ".FALSE.", "FALSE"}:
        return False
    try:
        return float(value.replace("D", "E")) if any(c in value for c in ".EeDd") else int(value)
    except ValueError:
        return value


def parse_incar(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    tags: dict[str, Any] = {}
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.split("!", 1)[0].split("#", 1)[0]
        for statement in line.split(";"):
            if "=" not in statement:
                continue
            key, value = statement.split("=", 1)
            key = key.strip().upper()
            value = value.strip()
            if not key or not value:
                continue
            parts = value.split()
            tags[key] = _scalar(value) if len(parts) == 1 else [_scalar(part) for part in parts]
    return tags


def parse_poscar(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"elements": [], "counts": [], "natoms": None, "formula": None}
    lines = path.read_text(errors="replace").splitlines()
    if len(lines) < 7:
        raise ValueError("POSCAR has fewer than seven lines")
    elements = lines[5].split()
    try:
        counts = [int(float(value)) for value in lines[6].split()]
    except ValueError as exc:
        raise ValueError("VASP 5 POSCAR with element names on line 6 is required") from exc
    if len(elements) != len(counts):
        raise ValueError("POSCAR element/count length mismatch")
    formula = "".join(element + (str(count) if count != 1 else "") for element, count in zip(elements, counts))
    return {"elements": elements, "counts": counts, "natoms": sum(counts), "formula": formula}


def _potcar_blocks(text: str) -> list[str]:
    blocks = re.findall(r"(?s)(.*?End of Dataset)", text)
    if blocks:
        return blocks
    starts = [match.start() for match in re.finditer(r"(?m)^\s*TITEL\s*=", text)]
    return [text[start:(starts[i + 1] if i + 1 < len(starts) else len(text))] for i, start in enumerate(starts)]


def _potcar_element(title: str, vrhfin: str | None) -> str | None:
    if vrhfin:
        return vrhfin.strip().split(":", 1)[0].strip()
    tokens = title.split()
    candidate = tokens[1] if len(tokens) > 1 and tokens[0].upper().startswith("PAW") else (tokens[0] if tokens else "")
    return re.split(r"[_0-9]", candidate)[0] or None


def parse_potcar(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"sha256": None, "specs": [], "max_enmax_eV": None}
    text = path.read_text(errors="replace")
    specs = []
    for block in _potcar_blocks(text):
        title_match = re.search(r"(?m)^\s*TITEL\s*=\s*(.+?)\s*$", block)
        vrh_match = re.search(r"VRHFIN\s*=\s*([^\n]+)", block)
        zval_match = re.search(r"ZVAL\s*=\s*([-+0-9.EeDd]+)", block)
        enmax_match = re.search(r"ENMAX\s*=\s*([-+0-9.EeDd]+)", block)
        title = title_match.group(1).strip() if title_match else "UNKNOWN"
        specs.append({
            "element": _potcar_element(title, vrh_match.group(1) if vrh_match else None),
            "title": title,
            "zval": float(zval_match.group(1).replace("D", "E")) if zval_match else None,
            "enmax_eV": float(enmax_match.group(1).replace("D", "E")) if enmax_match else None,
            "sha256": hashlib.sha256(block.encode(errors="replace")).hexdigest(),
        })
    enmax = [spec["enmax_eV"] for spec in specs if spec["enmax_eV"] is not None]
    return {"sha256": sha256(path), "specs": specs, "max_enmax_eV": max(enmax) if enmax else None}


def parse_kpoints(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"sha256": sha256(path), "mode": None, "mesh": None, "declared_points": None}
    if not path.is_file():
        return result
    lines = [line.strip() for line in path.read_text(errors="replace").splitlines() if line.strip()]
    if len(lines) < 3:
        return result
    try:
        result["declared_points"] = int(lines[1].split()[0])
    except (ValueError, IndexError):
        pass
    mode = lines[2].lower()
    result["mode"] = "line" if mode.startswith("l") else ("automatic" if mode[0:1] in {"g", "m", "a"} else mode)
    if result["declared_points"] == 0 and len(lines) > 3:
        try:
            result["mesh"] = [int(x) for x in lines[3].split()[:3]]
        except ValueError:
            pass
    return result


def functional_family(tags: dict[str, Any]) -> str:
    if bool(tags.get("LHFCALC", False)):
        return "HSE/hybrid"
    if str(tags.get("METAGGA", "")).strip().upper() not in {"", "NONE", "FALSE"}:
        return f"meta-GGA:{tags['METAGGA']}"
    base = "PBE" if str(tags.get("GGA", "PE")).upper() in {"PE", "PBE", ""} else f"GGA:{tags.get('GGA')}"
    return base + "+U" if bool(tags.get("LDAU", False)) else base


def hubbard_by_element(tags: dict[str, Any], elements: list[str]) -> dict[str, dict[str, float | int]]:
    if not bool(tags.get("LDAU", False)):
        return {}
    def values(key: str, default: float) -> list[Any]:
        value = tags.get(key, [default] * len(elements))
        value = value if isinstance(value, list) else [value]
        return value
    ls, us, js = values("LDAUL", -1), values("LDAUU", 0.0), values("LDAUJ", 0.0)
    if not (len(ls) == len(us) == len(js) == len(elements)):
        return {"__parse_error__": {"L": len(ls), "U_eV": len(us), "J_eV": len(js)}}
    return {element: {"L": int(ls[i]), "U_eV": float(us[i]), "J_eV": float(js[i])} for i, element in enumerate(elements)}


def _vasp_version(directory: Path) -> str | None:
    for name in ("OUTCAR", "vasp.out", "stdout"):
        path = directory / name
        if not path.is_file():
            continue
        with path.open(errors="replace") as handle:
            chunk = handle.read(300_000)
        match = re.search(r"\bvasp[._ ]?([0-9]+(?:\.[0-9]+){1,3})", chunk, re.I)
        if match:
            return match.group(1)
    return None


def _final_magnetization(directory: Path) -> float | None:
    """Return the last scalar magnetization reported by VASP, when present."""
    path = directory / "OUTCAR"
    if not path.is_file():
        return None
    value = None
    pattern = re.compile(
        r"number\s+of\s+electron\s+[-+0-9.EeDd]+\s+magnetization\s+([-+0-9.EeDd]+)",
        re.I,
    )
    with path.open(errors="replace") as handle:
        for line in handle:
            match = pattern.search(line)
            if match:
                value = float(match.group(1).replace("D", "E"))
    return value


def _job_id(directory: Path) -> str | None:
    if os.environ.get("SLURM_JOB_ID"):
        return os.environ["SLURM_JOB_ID"]
    ids = []
    for path in directory.glob("slurm-*.out"):
        match = re.search(r"slurm-(\d+)", path.name)
        if match:
            ids.append((path.stat().st_mtime, match.group(1)))
    return max(ids)[1] if ids else None


def _external_reference(directory: Path, mp_task_id: str | None, mp_parameters: Path | None) -> dict[str, Any]:
    result: dict[str, Any] = {"mp_task_id": mp_task_id, "mp_original_parameters": None}
    if mp_parameters:
        result["mp_original_parameters"] = json.loads(mp_parameters.read_text())
        result["mp_parameters_sha256"] = sha256(mp_parameters)
    for name in ("mp_metadata.json", "calculation_metadata.json", "metadata.json"):
        path = directory / name
        if not path.is_file() or path.stat().st_size > 10_000_000:
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if result["mp_task_id"] is None and isinstance(data, dict):
            result["mp_task_id"] = data.get("mp_task_id") or data.get("task_id") or data.get("material_id")
        result.setdefault("metadata_files", []).append({"path": name, "sha256": sha256(path)})
    return result


def load_parameter_set(name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    sets = json.loads(PARAMETER_FILE.read_text())["parameter_sets"]
    if name not in sets:
        raise ValueError(f"unknown VASP parameter set: {name}")
    return sets[name]


def magnetic_mixing(override: dict | None = None, profile: str = "default", parameter_set: str | None = None) -> dict:
    """SCF mixing tags of `profile` from the parameter set's `magnetic_mixing` section (a fresh copy, `override`
    applied on top with upper-cased keys). The parameter set is `parameter_set`, else $Q_INFINITE_VASP_PARAMETER_SET,
    else the standard one."""
    name = parameter_set or os.environ.get("Q_INFINITE_VASP_PARAMETER_SET") or "mp_compat_pbe_u_2026"
    section = (load_parameter_set(name) or {}).get("magnetic_mixing")
    if not section:
        raise ValueError(f"parameter set {name!r} has no magnetic_mixing section")
    profiles = {k: v for k, v in section.items() if not k.startswith("_")}
    if profile not in profiles:
        raise KeyError(f"unknown magnetic-mixing profile {profile!r}; known: {sorted(profiles)}")
    out = dict(profiles[profile])
    if override:
        out.update({str(k).upper(): v for k, v in override.items()})
    return out


def _central(parameter_set: str | None) -> dict[str, Any]:
    name = parameter_set or os.environ.get("Q_INFINITE_VASP_PARAMETER_SET") or "mp_compat_pbe_u_2026"
    return load_parameter_set(name) or {}


def hubbard_u(parameter_set: str | None = None) -> dict[str, float]:
    """Hubbard U (eV) per element of the parameter set (a fresh copy)."""
    return {k: float(v) for k, v in _central(parameter_set).get("u_eV", {}).items()}


def hubbard_l(parameter_set: str | None = None) -> dict[str, int]:
    """LDAUL (angular momentum of the +U shell) per element of the parameter set (a fresh copy)."""
    return {k: int(v) for k, v in _central(parameter_set).get("l", {}).items()}


def initial_magmom(table: str = "custom", parameter_set: str | None = None) -> dict[str, float]:
    """Initial moments (muB) per element from the parameter set's `magnetism.initial_magmom` table `table`
    ('custom', 'metal' or 'mp'), a fresh copy."""
    tables = (_central(parameter_set).get("magnetism") or {}).get("initial_magmom")
    if not tables:
        raise ValueError("the parameter set has no magnetism.initial_magmom section")
    if table not in tables:
        raise KeyError(f"unknown initial-magmom table {table!r}; known: {sorted(tables)}")
    return {k: float(v) for k, v in tables[table].items()}


def magnetic_elements(name: str = "alloy", parameter_set: str | None = None) -> list[str]:
    """Magnetic elements of the parameter set's `magnetism.magnetic_elements` list `name` ('alloy' or 'aimd'), a fresh copy."""
    lists = (_central(parameter_set).get("magnetism") or {}).get("magnetic_elements")
    if not lists:
        raise ValueError("the parameter set has no magnetism.magnetic_elements section")
    if name not in lists:
        raise KeyError(f"unknown magnetic-elements list {name!r}; known: {sorted(lists)}")
    return list(lists[name])


def default_magmom(parameter_set: str | None = None) -> float:
    """Initial moment of an element that no table lists."""
    return float((_central(parameter_set).get("magnetism") or {}).get("default_magmom", 0.0))


def mixing_for(config: dict | None, parameter_set: str | None = None) -> dict:
    """The SCF mixing tags a module writes, from the module's own config section (its `vasp` section, or the settings dict).
    Priority, the same in every module: explicit tags in `magnetic_mixing` (a dict, replaces the profile) > the profile
    named by `mixing_profile` > the "default" profile of common/vasp_parameter_sets.json."""
    config = config or {}
    explicit = config.get("magnetic_mixing")
    if isinstance(explicit, dict) and explicit:
        return {str(k).upper(): v for k, v in explicit.items()}
    return magnetic_mixing(profile=config.get("mixing_profile") or "default", parameter_set=parameter_set)


def _tag_values_equal(key: str, left: Any, right: Any) -> bool:
    """Compare VASP values while accepting documented short enum spellings."""
    if key == "PREC":
        aliases = {
            "a": "accurate", "acc": "accurate", "accurate": "accurate",
            "n": "normal", "norm": "normal", "normal": "normal",
            "l": "low", "low": "low", "m": "medium", "med": "medium", "medium": "medium",
        }
        return aliases.get(str(left).strip().lower(), str(left).strip().lower()) == aliases.get(
            str(right).strip().lower(), str(right).strip().lower()
        )
    if isinstance(right, float):
        try:
            return abs(float(left) - right) < 1e-8
        except (TypeError, ValueError):
            return False
    return str(left).lower() == str(right).lower()


def validate_record(record: dict[str, Any], parameter_set: dict[str, Any] | None = None, stage: str | None = None) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    structure, potcar = record["structure"], record["potcar"]
    tags = record["method"]["incar"]
    for name in ("POSCAR", "INCAR", "POTCAR", "KPOINTS"):
        if record["files"][name]["sha256"] is None:
            errors.append(f"missing required file: {name}")
    observed = [spec["element"] for spec in potcar["specs"]]
    if observed and observed != structure["elements"]:
        errors.append(f"POTCAR element order {observed} != POSCAR order {structure['elements']}")
    if not potcar["specs"] and record["files"]["POTCAR"]["sha256"]:
        errors.append("POTCAR contains no parseable TITEL blocks")
    hubbard = record["method"]["hubbard_by_element"]
    if "__parse_error__" in hubbard:
        errors.append(f"LDAU arrays do not match POSCAR element count: {hubbard['__parse_error__']}")
    encut = tags.get("ENCUT")
    max_enmax = potcar.get("max_enmax_eV")
    energy_stage = (stage or "").lower() in {"static", "scf", "dos", "band", "energy", "neb", "frequency", "elastic", "aimd"}
    if energy_stage and encut is None:
        errors.append(f"{stage} requires explicit ENCUT for reproducible energy comparison")
    if encut is not None and max_enmax is not None and float(encut) + 1e-8 < float(max_enmax):
        errors.append(f"ENCUT={encut} eV is below POTCAR max ENMAX={max_enmax} eV")
    if tags.get("KPAR") and record["parallel"].get("slurm_ntasks"):
        if int(record["parallel"]["slurm_ntasks"]) % int(tags["KPAR"]):
            errors.append("SLURM_NTASKS is not divisible by KPAR")
    if tags.get("KPAR") and tags.get("NCORE") and record["parallel"].get("slurm_ntasks"):
        group = int(record["parallel"]["slurm_ntasks"]) // int(tags["KPAR"])
        if group % int(tags["NCORE"]):
            errors.append("SLURM_NTASKS/KPAR is not divisible by NCORE")
    parameter_match = None
    if parameter_set:
        parameter_match = True
        expected_family = parameter_set.get("functional_family")
        actual_family = record["method"]["functional_family"]
        # Plain PBE is allowed when none of the configured U elements is active.
        expected_u = parameter_set.get("u_eV", {})
        scope = (record.get("method", {}) or {}).get("u_trigger_scope")
        decision_elements = set(scope["elements"]) if scope else set(structure["elements"])
        active = decision_elements & set(expected_u)
        triggered = bool(decision_elements & set(parameter_set.get("anion_triggers", [])))
        if scope:
            warnings.append(
                f"+U trigger evaluated on declared scope {sorted(decision_elements)} "
                f"instead of this structure's {sorted(set(structure['elements']))}: "
                f"{scope['reason']}")
        expected_actual_family = expected_family if active and triggered else "PBE"
        if actual_family != expected_actual_family:
            errors.append(f"functional {actual_family} != parameter-set expectation {expected_actual_family}")
            parameter_match = False
        if active and triggered and tags.get("LDAUTYPE") != parameter_set.get("ldautype"):
            errors.append(f"LDAUTYPE={tags.get('LDAUTYPE')!r} != parameter-set value {parameter_set.get('ldautype')!r}")
            parameter_match = False
        expected_l = parameter_set.get("l", {})
        expected_j = parameter_set.get("j_eV", {})
        for element in active if triggered else []:
            actual = hubbard.get(element)
            expected = {"L": int(expected_l.get(element, 2)), "U_eV": float(expected_u[element]), "J_eV": float(expected_j.get(element, 0.0))}
            if actual != expected:
                errors.append(f"{element} Hubbard parameters do not match parameter set ({actual} vs {expected})")
                parameter_match = False
        if energy_stage:
            for key, expected in parameter_set.get("energy_static", {}).items():
                actual = tags.get(key)
                same = actual is not None and _tag_values_equal(key, actual, expected)
                if not same:
                    errors.append(f"{key}={actual!r} != parameter-set energy value {expected!r}")
                    parameter_match = False
        expected_suffix = parameter_set.get("potcar_suffix", {})
        for element, spec in zip(structure["elements"], potcar["specs"]):
            suffix = expected_suffix.get(element)
            if suffix is not None and spec["title"] != "UNKNOWN":
                token = next((part for part in spec["title"].split() if part.startswith(element)), "")
                if token and token != element + suffix:
                    warnings.append(f"POTCAR {token} differs from parameter-set label {element + suffix}; exact block hash is still recorded and enforced during energy comparison")
    if record["runtime"]["vasp_version"] is None:
        warnings.append("VASP version unavailable until OUTCAR/vasp.out exists")
    if record["external_reference"]["mp_task_id"] and record["external_reference"]["mp_original_parameters"] is None:
        warnings.append("MP task_id is recorded but MP original calculation parameters are not attached")
    return {"valid": not errors, "parameter_set_match": parameter_match, "errors": errors, "warnings": warnings}


def build_record(directory: str | Path, *, workflow: str | None = None, stage: str | None = None,
                 parameter_set_name: str | None = None, mp_task_id: str | None = None,
                 mp_parameters: str | Path | None = None) -> dict[str, Any]:
    directory = Path(directory).expanduser().resolve()
    structure = parse_poscar(directory / "POSCAR")
    tags = parse_incar(directory / "INCAR")
    potcar = parse_potcar(directory / "POTCAR")
    kpoints = parse_kpoints(directory / "KPOINTS")
    hubbard = hubbard_by_element(tags, structure["elements"])
    family = functional_family(tags)
    # LDAU=.TRUE. with all-zero arrays is energetically plain PBE.
    active_hubbard = [
        value for element, value in hubbard.items()
        if element != "__parse_error__" and value.get("L", -1) >= 0
        and abs(float(value.get("U_eV", 0.0)) - float(value.get("J_eV", 0.0))) > 1e-12
    ]
    if family == "PBE+U" and not active_hubbard:
        family = "PBE"
    files = {name: {"sha256": sha256(directory / name), "size_bytes": (directory / name).stat().st_size if (directory / name).is_file() else None}
             for name in ("POSCAR", "INCAR", "POTCAR", "KPOINTS")}
    # A calculation may declare that the +U trigger rule should be evaluated on
    # a composition OTHER than its own. The rule ("a transition metal inside an
    # oxide/fluoride gets U") is a BULK-chemistry rule, and there are legitimate
    # systems where the structure's own element list answers the wrong question:
    # a metal slab carrying one adsorbed O is not an oxide, and neither half of
    # a metal/oxide interface should force U onto the other. Rather than exempt
    # such cases silently, the workflow writes u_trigger_scope.json next to the
    # inputs, stating which elements the decision was made on and why; it is
    # recorded verbatim so the choice stays auditable.
    scope_path = directory / "u_trigger_scope.json"
    u_trigger_scope = None
    if scope_path.is_file():
        try:
            loaded = json.loads(scope_path.read_text())
            if isinstance(loaded.get("elements"), list) and loaded.get("reason"):
                u_trigger_scope = {"elements": [str(e) for e in loaded["elements"]],
                                   "reason": str(loaded["reason"])}
        except (json.JSONDecodeError, OSError, AttributeError):
            u_trigger_scope = None
    parameter_set = load_parameter_set(parameter_set_name)
    record: dict[str, Any] = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "directory": str(directory), "workflow": workflow, "stage": stage,
        "parameter_set": parameter_set_name,
        "files": files, "structure": structure,
        "method": {
            "functional_family": family,
            "incar": {key: tags.get(key) for key in ENERGY_TAGS if key in tags},
            "hubbard_by_element": hubbard,
            "u_trigger_scope": u_trigger_scope,
            "electronic_convergence": {key: tags.get(key) for key in ("EDIFF", "NELM", "ALGO") if key in tags},
            "magnetism": {key: tags.get(key) for key in ("ISPIN", "MAGMOM", "LNONCOLLINEAR", "LSORBIT") if key in tags},
        },
        "potcar": potcar,
        "sampling": {"kpoints": kpoints, "ISMEAR": tags.get("ISMEAR"), "SIGMA_eV": tags.get("SIGMA")},
        "parallel": {"KPAR": tags.get("KPAR"), "NCORE": tags.get("NCORE"), "NPAR": tags.get("NPAR"), "NBANDS": tags.get("NBANDS"),
                     "slurm_job_id": os.environ.get("SLURM_JOB_ID"), "slurm_ntasks": int(os.environ["SLURM_NTASKS"]) if os.environ.get("SLURM_NTASKS", "").isdigit() else None,
                     "slurm_nodes": int(os.environ["SLURM_JOB_NUM_NODES"]) if os.environ.get("SLURM_JOB_NUM_NODES", "").isdigit() else None},
        "runtime": {
            "vasp_version": _vasp_version(directory),
            "job_id": _job_id(directory),
            "final_total_magnetization_muB": _final_magnetization(directory),
        },
        "external_reference": _external_reference(directory, mp_task_id, Path(mp_parameters).resolve() if mp_parameters else None),
    }
    record["validation"] = validate_record(record, parameter_set, stage)
    return record


def write_record(record: dict[str, Any], output: str | Path) -> None:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(output)


def _load_or_build(value: str | Path) -> dict[str, Any]:
    path = Path(value).expanduser().resolve()
    if path.is_dir():
        existing = path / "calculation_provenance.json"
        return json.loads(existing.read_text()) if existing.is_file() else build_record(path)
    return json.loads(path.read_text())


def compare_records(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    info: list[str] = []
    lm, rm = left["method"], right["method"]
    if lm["functional_family"] != rm["functional_family"]:
        errors.append(f"functional_family: {lm['functional_family']} != {rm['functional_family']}")
    if left.get("parameter_set") and right.get("parameter_set") and left["parameter_set"] != right["parameter_set"]:
        errors.append(f"parameter_set: {left['parameter_set']} != {right['parameter_set']}")
    common_elements = sorted(set(left["structure"]["elements"]) & set(right["structure"]["elements"]))
    lh, rh = lm.get("hubbard_by_element", {}), rm.get("hubbard_by_element", {})
    for element in common_elements:
        if lh.get(element) != rh.get(element):
            errors.append(f"Hubbard parameters for {element}: {lh.get(element)} != {rh.get(element)}")
    lp = {spec.get("element"): spec for spec in left["potcar"]["specs"]}
    rp = {spec.get("element"): spec for spec in right["potcar"]["specs"]}
    for element in common_elements:
        if element in lp and element in rp and lp[element].get("sha256") != rp[element].get("sha256"):
            errors.append(f"POTCAR block differs for {element}: {lp[element].get('title')} != {rp[element].get('title')}")
    li, ri = lm.get("incar", {}), rm.get("incar", {})
    for key in ("ENCUT", "PREC", "LASPH", "LDAUTYPE", "LHFCALC", "METAGGA", "GGA", "LUSE_VDW", "IVDW"):
        if not _tag_values_equal(key, li.get(key), ri.get(key)):
            errors.append(f"{key}: {li.get(key)!r} != {ri.get(key)!r}")
    for key in ("ISMEAR", "SIGMA"):
        if li.get(key) != ri.get(key):
            errors.append(f"{key}: {li.get(key)!r} != {ri.get(key)!r}")
    lmag, rmag = lm.get("magnetism", {}), rm.get("magnetism", {})
    if lmag.get("ISPIN") != rmag.get("ISPIN"):
        errors.append(f"ISPIN: {lmag.get('ISPIN')!r} != {rmag.get('ISPIN')!r}")
    if left["structure"].get("formula") == right["structure"].get("formula") and lmag.get("MAGMOM") != rmag.get("MAGMOM"):
        warnings.append("initial MAGMOM differs for the same composition; verify the converged magnetic branch")
    for key in ("EDIFF", "NELM", "ALGO"):
        lv, rv = lm.get("electronic_convergence", {}).get(key), rm.get("electronic_convergence", {}).get(key)
        if lv != rv:
            warnings.append(f"{key}: {lv!r} != {rv!r}")
    lk, rk = left["sampling"]["kpoints"], right["sampling"]["kpoints"]
    if lk.get("sha256") != rk.get("sha256"):
        info.append("KPOINTS hashes differ; expected for different cells, but convergence must be established")
    if left["parallel"] != right["parallel"]:
        info.append("parallel settings differ; recorded but not an energy-comparability failure")
    lv, rv = left["runtime"].get("vasp_version"), right["runtime"].get("vasp_version")
    if lv and rv and lv != rv:
        warnings.append(f"VASP version: {lv} != {rv}")
    lfinal = left["runtime"].get("final_total_magnetization_muB")
    rfinal = right["runtime"].get("final_total_magnetization_muB")
    if (left["structure"].get("formula") == right["structure"].get("formula") and
            lfinal is not None and rfinal is not None and abs(float(lfinal) - float(rfinal)) > 0.05):
        warnings.append(f"final total magnetization: {lfinal} != {rfinal} muB; energies may represent different magnetic branches")
    return {
        "schema_version": 1,
        "energy_comparable": not errors,
        "left": left.get("directory"), "right": right.get("directory"),
        "common_elements": common_elements,
        "errors": errors, "warnings": warnings, "information": info,
    }


def compare(left: str | Path, right: str | Path) -> dict[str, Any]:
    return compare_records(_load_or_build(left), _load_or_build(right))

