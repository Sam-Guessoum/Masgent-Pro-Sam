"""Written analysis of the graphs of a finished DOS & band structure workflow.

Reads only the result files of the workflow (band_gap.json, energy_reference.json, band_kpath.json,
electronic_classification.json, magnetic_selection.json, workflow_report.json, dos_edge_character.json and
05_btp2/by_doping/*/transport_with_tau.csv) and states what the band/DOS figure and the transport figures show.
Every number in the text is read from those files; nothing is fitted or estimated here.
"""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

ANALYSIS_JSON = "graph_analysis.json"
ANALYSIS_MD = "graph_analysis.md"
EDGE_JSON = "dos_edge_character.json"


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _num(value, digits=3):
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "n/a"
    if value == 0:
        return "0"
    if abs(value) >= 1e5 or abs(value) < 1e-3:
        return f"{value:.2e}"
    text = f"{value:.{digits}g}"
    return f"{value:.0f}" if "e" in text else text


def _label(raw: str) -> str:
    text = str(raw).replace("$", "").replace("\\Gamma", "Γ").replace("GAMMA", "Γ").replace("\\mathrm", "")
    return text.replace("{", "").replace("}", "").replace("_", "")


def _transition(text) -> str:
    if not text:
        return ""
    # Split on the dash between the two k-points only, not on minus signs inside "(0.179,1.000,-0.000)".
    parts = re.split(r"-(?![^()]*\))", str(text))
    return " → ".join(_label(p).replace("-0.000", "0.000") for p in parts)


# ----------------------------------------------------------------------------- DOS edge character
def edge_character(root: Path, e_ref: float, gap_eV: float, window_eV: float = 1.0) -> dict:
    """Share of each element and element-orbital in the DOS just below the energy zero and just above the
    conduction-band minimum (gapped systems), or around E_F (metals). Integrates the 03_dos projected DOS."""
    import numpy as np
    from pymatgen.io.vasp.outputs import Vasprun

    trapezoid = getattr(np, "trapezoid", None) or np.trapz
    dos = Vasprun(Path(root) / "03_dos" / "vasprun.xml", parse_potcar_file=False).complete_dos
    energies = dos.energies - e_ref
    if gap_eV > 0:
        windows = {"valence": (-window_eV, 0.0), "conduction": (gap_eV, gap_eV + window_eV)}
    else:
        windows = {"fermi": (-window_eV / 2, window_eV / 2)}

    def weight(densities, lo, hi):
        mask = (energies >= lo - 1e-9) & (energies <= hi + 1e-9)
        if mask.sum() < 2:
            return 0.0
        return float(sum(trapezoid(values[mask], energies[mask]) for values in densities.values()))

    element_dos = dos.get_element_dos()
    result = {"energy_zero_eV": e_ref, "window_eV": window_eV, "windows": {}}
    for name, (lo, hi) in windows.items():
        elements, orbitals = {}, {}
        for element in dos.structure.composition.elements:
            el = str(element)
            elements[el] = weight(element_dos[element].densities, lo, hi)
            for orbital, odos in dos.get_element_spd_dos(element).items():
                orbitals[f"{el} {str(orbital).split('.')[-1]}"] = weight(odos.densities, lo, hi)
        total = sum(elements.values()) or 1.0
        otot = sum(orbitals.values()) or 1.0
        result["windows"][name] = {
            "range_eV": [lo, hi],
            "elements_percent": {k: round(100 * v / total, 1) for k, v in sorted(elements.items(), key=lambda kv: -kv[1])},
            "orbitals_percent": {k: round(100 * v / otot, 1) for k, v in sorted(orbitals.items(), key=lambda kv: -kv[1]) if v > 0},
        }
    return result


def _describe_window(entry: dict) -> str:
    orbitals = [(k, v) for k, v in entry.get("orbitals_percent", {}).items() if v >= 10][:3]
    if not orbitals:
        orbitals = list(entry.get("elements_percent", {}).items())[:2]
    return ", ".join(f"{k} {v:.0f} %" for k, v in orbitals)


# ----------------------------------------------------------------------------- transport tables
def _read_transport(table: Path) -> list[dict]:
    rows = []
    with open(table, newline="") as handle:
        for row in csv.DictReader(handle):
            parsed = {}
            for key, value in row.items():
                try:
                    parsed[key] = float(value)
                except (TypeError, ValueError):
                    parsed[key] = float("nan")
            rows.append(parsed)
    return [r for r in rows if math.isfinite(r.get("temperature_K", float("nan")))]


def _pick(row: dict, *keys):
    for key in keys:
        value = row.get(key)
        if value is not None and math.isfinite(value):
            return value
    return float("nan")


def _doping_title(doping: float) -> tuple[str, str]:
    if doping > 0:
        return "p", f"p-type, {doping:.0e} cm⁻³".replace("e+", "e")
    if doping < 0:
        return "n", f"n-type, {abs(doping):.0e} cm⁻³".replace("e+", "e")
    return "intrinsic", "intrinsic (undoped)"


def _ranges(temperatures: list[float]) -> str:
    """'10–40 K, 90 K' from a sorted temperature list."""
    if not temperatures:
        return ""
    step = min((b - a for a, b in zip(temperatures, temperatures[1:])), default=10) or 10
    spans, start, prev = [], temperatures[0], temperatures[0]
    for t in temperatures[1:]:
        if t - prev > step * 1.01:
            spans.append((start, prev))
            start = t
        prev = t
    spans.append((start, prev))
    return ", ".join(f"{a:g} K" if a == b else f"{a:g}–{b:g} K" for a, b in spans)


def transport_analysis(folder: Path, base: Path) -> dict | None:
    table = folder / "transport_with_tau.csv"
    rows = _read_transport(table) if table.is_file() else []
    if not rows:
        return None
    rows.sort(key=lambda r: r["temperature_K"])
    temps = [r["temperature_K"] for r in rows]
    doping = rows[0].get("doping_cm-3", 0.0)
    kind, title = _doping_title(doping if math.isfinite(doping) else 0.0)
    sigma = [_pick(r, "sigma_avg_smoothed_S_cm", "sigma_avg_S_cm") for r in rows]
    s_bte = [_pick(r, "seebeck_bte_avg_smoothed_uV_K", "seebeck_bte_avg_uV_K") for r in rows]
    s_wang = [_pick(r, "seebeck_yi_wang_smoothed_uV_K", "seebeck_yi_wang_uV_K") for r in rows]
    i300 = min(range(len(rows)), key=lambda i: abs(temps[i] - 300))
    t300 = temps[i300]
    points, facts, warnings = [], [], []

    zero = [t for t, s in zip(temps, sigma) if not (s > 0)]
    if len(zero) >= len(rows) / 2:
        warnings.append(f"{len(zero)} of {len(rows)} temperatures have zero conductivity: the intrinsic carrier "
                        "concentration of this gap is below what the double-precision calculation resolves, so these "
                        "curves carry no information.")
    elif zero:
        warnings.append(f"Zero conductivity at {_ranges(zero)}; those points are not meaningful.")

    finite = [(t, s) for t, s in zip(temps, sigma) if s > 0]
    if finite:
        tmax_s, smax = max(finite, key=lambda p: p[1])
        first, last = finite[0], finite[-1]
        if smax == first[1]:
            trend = f"falls with temperature, from {_num(first[1])} S/cm at {first[0]:g} K to {_num(last[1])} S/cm at {last[0]:g} K"
        elif smax == last[1]:
            trend = f"rises with temperature, from {_num(first[1])} S/cm at {first[0]:g} K to {_num(last[1])} S/cm at {last[0]:g} K"
        else:
            trend = (f"peaks at {_num(smax)} S/cm near {tmax_s:g} K and is {_num(last[1])} S/cm at {last[0]:g} K "
                     f"({_num(first[1])} S/cm at {first[0]:g} K)")
        # Recovery at high T after a minimum: carriers excited across the gap.
        tmin_s, smin = min(finite, key=lambda p: p[1])
        if smin < last[1] * 0.9 and tmin_s < last[0] and smin != first[1]:
            trend += (f"; it has a minimum of {_num(smin)} S/cm near {tmin_s:g} K and rises again above it as carriers "
                      "are excited across the gap")
        points.append(f"Conductivity {trend}.")
        if sigma[i300] > 0 and first[0] < 100 and first[1] > 1e3 * sigma[i300]:
            warnings.append(f"σ at the lowest temperatures ({_num(first[1])} S/cm at {first[0]:g} K) is unphysically large: "
                            "the relaxation-time model and the rigid-band carrier statistics are not reliable as T → 0. "
                            "Read the conductivity curve from about 100 K upward.")
        facts.append([f"σ at {t300:g} K", f"{_num(sigma[i300])} S/cm"])

    conducting = sigma[i300] > 0
    if not conducting:
        points.append(f"At {t300:g} K the conductivity is zero within numerical precision, so the BTE Seebeck coefficient "
                      f"there is not defined; the Wang et al. value is {_num(s_wang[i300])} μV/K.")
    elif math.isfinite(s_bte[i300]):
        text = f"At {t300:g} K the Seebeck coefficient is {_num(s_bte[i300])} μV/K (BTE) and {_num(s_wang[i300])} μV/K (Wang et al.)"
        if math.isfinite(s_wang[i300]):
            diff = abs(s_bte[i300]) - abs(s_wang[i300])
            if abs(diff) > 1:
                text += f"; the BTE magnitude is {_num(abs(diff))} μV/K {'above' if diff > 0 else 'below'} the Wang et al. value"
        points.append(text + ".")
        facts.append([f"S (BTE) at {t300:g} K", f"{_num(s_bte[i300])} μV/K"])
        facts.append([f"S (Wang et al.) at {t300:g} K", f"{_num(s_wang[i300])} μV/K"])

    expected = 1 if kind == "p" else -1 if kind == "n" else 0
    if expected:
        wrong = [t for t, s in zip(temps, s_bte) if math.isfinite(s) and s * expected < 0]
        if wrong:
            low_only = all(t <= 100 for t in wrong)
            warnings.append(f"The BTE Seebeck coefficient has the wrong sign for {kind}-type carriers at {_ranges(wrong)}"
                            + ("; values at these low temperatures should not be interpreted." if low_only else "."))
        good = [(t, s) for t, s in zip(temps, s_bte) if math.isfinite(s) and s * expected > 0]
        if good:
            tpk, spk = max(good, key=lambda p: abs(p[1]))
            if tpk < good[-1][0] - 50 and abs(good[-1][1]) < abs(spk) * 0.9:
                points.append(f"|S| (BTE) peaks at {_num(abs(spk))} μV/K near {tpk:g} K and falls to {_num(abs(good[-1][1]))} μV/K "
                              f"at {good[-1][0]:g} K: above the peak, minority carriers excited across the gap cancel part of "
                              "the thermopower (bipolar conduction).")
            else:
                points.append(f"|S| (BTE) rises with temperature and reaches {_num(abs(good[-1][1]))} μV/K at {good[-1][0]:g} K; "
                              "no bipolar turnover within the computed range.")
    else:
        signs = [t for t, a, b, s in zip(temps, s_bte, s_bte[1:], sigma)
                 if s > 0 and math.isfinite(a) and math.isfinite(b) and a * b < 0]
        if len(signs) == 1:
            points.append(f"The BTE Seebeck coefficient changes sign near {signs[0]:g} K, where the dominant carrier type "
                          "of the undoped material switches between electrons and holes.")
        elif signs:
            points.append(f"The BTE Seebeck coefficient changes sign {len(signs)} times between {signs[0]:g} and {signs[-1]:g} K: "
                          "electrons and holes nearly compensate in the undoped material, so its sign there is not robust.")
        opposite = [t for t, a, b, s in zip(temps, s_bte, s_wang, sigma)
                    if s > 0 and math.isfinite(a) and math.isfinite(b) and a * b < 0]
        if opposite:
            warnings.append(f"BTE and Wang et al. Seebeck coefficients have opposite signs at {_ranges(opposite)}.")

    if conducting and math.isfinite(s_bte[i300]):
        # S in V/K and σ in S/m give W/(m·K²); ×1e4 converts to μW/(cm·K²).
        pf = (s_bte[i300] * 1e-6) ** 2 * (sigma[i300] * 100) * 1e4
        facts.append([f"Power factor S²σ at {t300:g} K", f"{_num(pf)} μW cm⁻¹ K⁻²"])
    tau = rows[i300].get("tau_s")
    if tau is not None and math.isfinite(tau):
        facts.append([f"τ at {t300:g} K", f"{_num(tau)} s"])

    figures = [p.relative_to(base).as_posix() for p in sorted(folder.glob("*.png"))]
    main = folder / "transport_vs_temperature.png"
    return {
        "id": f"transport-{folder.name}",
        "title": f"Transport: {title}",
        "figure": main.relative_to(base).as_posix() if main.is_file() else (figures[0] if figures else None),
        "figures": figures,
        "points": points,
        "facts": facts,
        "warnings": warnings,
        "data_file": table.relative_to(base).as_posix(),
        "summary": {"carrier_type": kind, "label": title, "doping_cm-3": doping, "T_K": t300, "sigma_S_cm": sigma[i300],
                    "seebeck_bte_uV_K": s_bte[i300], "seebeck_wang_uV_K": s_wang[i300]},
    }


# ----------------------------------------------------------------------------- whole analysis
def _primitive_ratio(base: Path):
    path = base / "CONTCAR.relaxed"
    if not path.is_file():
        return None
    try:
        from pymatgen.core import Structure
        from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

        structure = Structure.from_file(path)
        primitive = SpacegroupAnalyzer(structure, symprec=1e-3).find_primitive()
        return round(len(structure) / len(primitive)) if primitive else None
    except Exception:
        return None


def analyze(base: Path) -> dict:
    """Analysis of the graphs in a DOS/band result folder (the analyzer's output or the calculation root)."""
    base = Path(base)
    gap = _load(base / "band_gap.json")
    if gap is None:
        raise FileNotFoundError("band_gap.json is missing: run the DOS & band analysis first.")
    reference = _load(base / "energy_reference.json") or {}
    kpath = _load(base / "band_kpath.json") or {}
    probe = _load(base / "electronic_classification.json") or {}
    magnetic = _load(base / "magnetic_selection.json")
    report = _load(base / "workflow_report.json") or {}
    edges = _load(base / EDGE_JSON) or {}

    gap_eV = float(gap.get("energy") or 0.0)
    direct = bool(gap.get("direct"))
    transition = _transition(gap.get("transition"))
    method = {"pbe": "PBE", "pbeu": "PBE+U", "hse06": "HSE06"}.get(report.get("method"), report.get("method") or "")
    elements = report.get("elements") or []
    counts = report.get("counts") or []
    formula = "".join(f"{e}{c if c != 1 else ''}" for e, c in zip(elements, counts))

    if gap_eV <= 0:
        kind = "metal"
        headline = "Metallic: bands cross the Fermi level, so there is no band gap."
    else:
        kind = "semiconductor" if gap_eV < 3 else "wide-gap semiconductor / insulator"
        if direct:
            at = transition.split(" → ")[0] if transition else ""
            headline = f"Direct band gap of {gap_eV:.3f} eV{f' at {at}' if at else ''}: {kind}."
        else:
            headline = f"Indirect band gap of {gap_eV:.3f} eV{f' ({transition})' if transition else ''}: {kind}."

    points, facts, warnings = [], [], []
    facts.append(["Band gap", f"{gap_eV:.3f} eV" if gap_eV > 0 else "0 (metal)"])
    if gap_eV > 0:
        facts.append(["Gap type", "direct" if direct else "indirect"])
        if transition:
            facts.append(["Band edges (VBM → CBM)", transition])
    if method:
        u_text = ", ".join(f"{k} {v.get('u')} eV" for k, v in (report.get("u_values") or {}).items())
        facts.append(["Method", method + (f" (U: {u_text})" if u_text else "")])
    if kpath.get("scheme"):
        facts.append(["Band path", kpath["scheme"]])
    if reference.get("reference"):
        facts.append(["Energy zero", f"{reference['reference']} ({_num(reference.get('energy_eV'), 5)} eV)"])

    if gap_eV > 0:
        points.append(f"The left panel shows the band structure along the {kpath.get('scheme', 'high-symmetry')} path; "
                      + ("the valence-band maximum and conduction-band minimum are at the same k-point"
                         if direct else "the top of the valence band and the bottom of the conduction band lie at different k-points")
                      + (f" ({transition})." if transition else "."))
        points.append("Both panels share the energy zero at the valence-band maximum, so the empty region between 0 and "
                      f"{gap_eV:.2f} eV in the DOS panel is the gap.")
    else:
        points.append("Both panels use the 02_scf Fermi level as zero; bands cross 0 eV and the DOS is finite there, "
                      "which is the signature of a metal.")

    windows = edges.get("windows", {})
    width = edges.get("window_eV", 1)
    if "valence" in windows and "conduction" in windows:
        points.append(f"Top of the valence band (0 to −{width:g} eV): {_describe_window(windows['valence'])}.")
        points.append(f"Bottom of the conduction band ({gap_eV:.2f} to {gap_eV + width:.2f} eV): "
                      f"{_describe_window(windows['conduction'])}.")
        top_v = next(iter(windows["valence"]["elements_percent"]), None)
        top_c = next(iter(windows["conduction"]["elements_percent"]), None)
        if top_v and top_c and top_v != top_c:
            points.append(f"The gap therefore separates {top_v}-derived occupied states from {top_c}-derived empty states "
                          f"(charge-transfer-type edges, {top_v} → {top_c}).")
    elif "fermi" in windows:
        points.append(f"States at the Fermi level (±{width / 2:g} eV): {_describe_window(windows['fermi'])}.")

    if magnetic or report.get("magnetic"):
        points.append("Spin-up states are drawn in red and spin-down in blue in the band panel; in the DOS panel spin-down "
                      "is plotted to the left (negative).")

    probe_metal = probe.get("classification") == "metal"
    if probe and probe_metal != (gap_eV <= 0):
        warnings.append(f"The coarse probe before relaxation classified the system as "
                        f"{'a metal' if probe_metal else 'gapped'} (probe gap {_num(probe.get('calculated_gap_eV'))} eV), "
                        f"but the final band structure is {'metallic' if gap_eV <= 0 else 'gapped'}. The relaxation therefore "
                        f"used ISMEAR={probe.get('relax_ISMEAR')}, σ={probe.get('relax_SIGMA')} eV; check the relaxed structure "
                        "if this matters.")
    ratio = _primitive_ratio(base)
    if ratio and ratio > 1:
        warnings.append(f"The cell holds {ratio}× the atoms of the primitive cell, so the bands are folded: more bands appear "
                        "than in a primitive-cell plot. The gap and the DOS are unaffected; use a primitive POSCAR for the "
                        "textbook band picture.")
    if gap_eV > 0 and method in ("PBE", "PBE+U"):
        warnings.append(f"{method} band gaps are typically underestimated compared with experiment.")
    if gap_eV <= 0:
        warnings.append("02_scf and 03_dos use the tetrahedron method (ISMEAR=−5) for every system; for a metal, check the "
                        "DOS against a smeared calculation.")

    has_figure = (base / "band_dos_elements.png").is_file()
    sections = [{
        "id": "electronic",
        "title": "Band structure and density of states",
        "figure": "band_dos_elements.png" if has_figure else None,
        "figures": ["band_dos_elements.png"] if has_figure else [],
        "points": points, "facts": facts, "warnings": warnings,
    }]

    if magnetic and magnetic.get("candidates"):
        cands = magnetic["candidates"]
        winner = magnetic.get("winner")
        done = {k: v for k, v in cands.items() if v.get("status") == "completed"}
        others = sorted(((k, v.get("delta_meV_per_atom")) for k, v in done.items() if k != winner), key=lambda kv: kv[1] or 0)
        mpoints, mfacts, mwarn = [], [["Ground state chosen", winner or "n/a"]], []
        win = cands.get(winner, {})
        if others:
            mpoints.append(f"{winner} has the lowest energy of the {len(done)} completed candidates; the next is "
                           f"{others[0][0]} at +{_num(others[0][1])} meV/atom.")
            for name, delta in others:
                mfacts.append([f"ΔE {name}", f"+{_num(delta)} meV/atom"])
            if others[0][1] is not None and others[0][1] < 5:
                mwarn.append(f"The energy difference to {others[0][0]} is only {_num(others[0][1])} meV/atom, close to the "
                             "accuracy of DFT for magnetic orderings: treat the ground-state assignment with care.")
        moments = win.get("final_magmom") or []
        if moments and elements and sum(counts) == len(moments):
            i = 0
            for element, count in zip(elements, counts):
                values = [abs(m) for m in moments[i:i + count]]
                i += count
                if values and max(values) > 0.1:
                    mfacts.append([f"|m| on {element}", f"{sum(values) / len(values):.2f} μB"])
        if "total_moment" in win:
            mfacts.append(["Total moment per cell", f"{_num(win['total_moment'])} μB"])
            mpoints.append("The winner is " + (f"ferromagnetic-like (net moment {_num(win['total_moment'])} μB per cell)."
                                               if abs(win["total_moment"]) > 0.1 else "compensated (zero net moment)."))
        failed = [k for k, v in cands.items() if v.get("status") != "completed"]
        if failed:
            mwarn.append(f"Candidates that did not complete: {', '.join(failed)}.")
        mwarn.append("Only a few collinear orders on the unrelaxed structure are compared; the true ground state may be "
                     "a different order (for example a (111)-layered AFM in rock-salt oxides) that is not in the list.")
        sections.append({"id": "magnetism", "title": "Magnetic screening", "figure": None, "figures": [],
                         "points": mpoints, "facts": mfacts, "warnings": mwarn})

    by_doping = base / "05_btp2" / "by_doping"
    transport = []
    if by_doping.is_dir():
        transport = [t for t in (transport_analysis(f, base) for f in sorted(by_doping.iterdir()) if f.is_dir()) if t]
    order = {"p": 0, "n": 1, "intrinsic": 2}
    transport.sort(key=lambda t: order.get(t["summary"]["carrier_type"], 3))
    sections.extend(transport)

    doped = {t["summary"]["carrier_type"]: t for t in transport if t["summary"]["carrier_type"] in ("n", "p")}
    if len(doped) == 2:
        n, p = doped["n"]["summary"], doped["p"]["summary"]
        if n["sigma_S_cm"] > 0 and p["sigma_S_cm"] > 0:
            better = "n" if n["sigma_S_cm"] > p["sigma_S_cm"] else "p"
            factor = max(n["sigma_S_cm"], p["sigma_S_cm"]) / min(n["sigma_S_cm"], p["sigma_S_cm"])
            doped[better]["points"].append(
                f"At the same concentration and {n['T_K']:g} K, {better}-type doping gives {_num(factor, 2)}× the "
                f"conductivity of {'p' if better == 'n' else 'n'}-type: the {'conduction' if better == 'n' else 'valence'} "
                "band edge carries charge more easily (lighter, more dispersive bands).")

    caveats = []
    if transport:
        caveats.append("Transport uses one relaxation time for all states (Wang et al., PRB 107, 035118 (2023), Eq. 13, "
                       "x = 0.5, not validated for this material) and a rigid band shift for doping: absolute conductivities "
                       "are not validated; trends and Seebeck coefficients are more robust.")
        caveats.append("Phonon drag, polarons and other scattering mechanisms are not included.")
    caveats.append("Magnetism is collinear without spin–orbit coupling.")

    summary = [headline]
    if magnetic and magnetic.get("winner"):
        summary.append(f"Magnetic ground state among the candidates: {magnetic['winner']}.")
    for t in transport:
        s = t["summary"]
        if s["sigma_S_cm"] > 0 and s["carrier_type"] != "intrinsic":
            summary.append(f"{s['label']}: σ {_num(s['sigma_S_cm'])} S/cm, S {_num(s['seebeck_bte_uV_K'])} μV/K at {s['T_K']:g} K.")

    return {"formula": formula, "kind": kind, "headline": headline, "summary": summary,
            "sections": sections, "caveats": caveats,
            "source": "Computed from the workflow result files (Q_Infinite DOS_Band methodology)."}


def to_markdown(analysis: dict) -> str:
    lines = [f"# Graph analysis{': ' + analysis['formula'] if analysis.get('formula') else ''}", ""]
    lines += [f"- {s}" for s in analysis["summary"]] + [""]
    for section in analysis["sections"]:
        lines += [f"## {section['title']}", ""]
        if section.get("figure"):
            lines += [f"![{section['title']}]({section['figure']})", ""]
        lines += [f"- {p}" for p in section["points"]]
        if section["facts"]:
            lines += ["", "| Quantity | Value |", "|---|---|"] + [f"| {k} | {v} |" for k, v in section["facts"]]
        if section["warnings"]:
            lines += [""] + [f"> **Note:** {w}" for w in section["warnings"]]
        lines.append("")
    lines += ["## Limits", ""] + [f"- {c}" for c in analysis["caveats"]] + ["", f"_{analysis['source']}_", ""]
    return "\n".join(lines)


def write(base: Path) -> dict:
    analysis = analyze(base)
    with open(Path(base, ANALYSIS_JSON), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(analysis, handle, indent=2, ensure_ascii=False)
    with open(Path(base, ANALYSIS_MD), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(to_markdown(analysis))
    return analysis
