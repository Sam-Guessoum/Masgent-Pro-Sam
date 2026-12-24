#!/usr/bin/env python3
"""Analyze segmented VASP AIMD trajectories and estimate Li transport."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import warnings
from pathlib import Path

import numpy as np

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ModuleNotFoundError:  # Core numerical functions remain testable without plotting.
    plt = None

from merge_xdatcar import read_xdatcar


K_B_J = 1.380649e-23
K_B_EV = 8.617333262145e-5
ELEMENTARY_CHARGE = 1.602176634e-19


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def element_indices(symbols: list[str], counts: list[int], target: str) -> np.ndarray:
    if target not in symbols:
        raise ValueError(f"Element {target} is absent; available elements: {', '.join(symbols)}")
    species = symbols.index(target)
    start = sum(counts[:species])
    return np.arange(start, start + counts[species], dtype=int)


def unwrap_to_cartesian(fractional: np.ndarray, lattice: np.ndarray) -> np.ndarray:
    if fractional.ndim != 3 or fractional.shape[0] < 2:
        raise ValueError("At least two complete trajectory frames are required")
    increments = np.diff(fractional, axis=0)
    increments -= np.rint(increments)
    unwrapped = np.empty_like(fractional)
    unwrapped[0] = fractional[0]
    unwrapped[1:] = fractional[0] + np.cumsum(increments, axis=0)
    return unwrapped @ lattice


def remove_drift(cartesian: np.ndarray, mobile: np.ndarray, mode: str) -> np.ndarray:
    if mode.lower() == "none":
        return cartesian
    all_indices = np.arange(cartesian.shape[1])
    if mode.lower() == "framework":
        reference = np.setdiff1d(all_indices, mobile)
        if reference.size == 0:
            warnings.warn("No framework atoms are available; using all-atom center-of-mass drift.")
            reference = all_indices
    elif mode.lower() == "all":
        reference = all_indices
    else:
        raise ValueError("analysis.drift_correction must be none, framework, or all")
    displacement = cartesian[:, reference] - cartesian[0, reference]
    drift = displacement.mean(axis=1)
    return cartesian - drift[:, None, :]


def time_origin_msd(positions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return total and xyz time-origin-averaged MSD using FFT autocorrelation."""
    n_steps, n_particles, _ = positions.shape
    lags = np.arange(n_steps)
    directional = np.zeros((n_steps, 3), dtype=float)
    fft_size = 2 * n_steps
    for axis in range(3):
        values = positions[:, :, axis]
        squared = values * values
        prefix = np.vstack((np.zeros((1, n_particles)), np.cumsum(squared, axis=0)))
        first = prefix[n_steps - lags]
        second = prefix[n_steps] - prefix[lags]
        transformed = np.fft.rfft(values, n=fft_size, axis=0)
        autocorrelation = np.fft.irfft(
            np.conjugate(transformed) * transformed, n=fft_size, axis=0
        )[:n_steps]
        numerator = np.sum(first + second, axis=1) - 2.0 * np.sum(autocorrelation, axis=1)
        directional[:, axis] = numerator / ((n_steps - lags) * n_particles)
    directional[np.abs(directional) < 1e-12] = 0.0
    directional = np.maximum(directional, 0.0)
    return directional.sum(axis=1), directional


def linear_fit(x: np.ndarray, y: np.ndarray) -> dict:
    slope, intercept = np.polyfit(x, y, 1)
    fitted = slope * x + intercept
    residual = y - fitted
    ss_res = float(np.sum(residual ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    denominator = float(np.sum((x - np.mean(x)) ** 2))
    if len(x) > 2 and denominator > 0:
        slope_stderr = math.sqrt((ss_res / (len(x) - 2)) / denominator)
    else:
        slope_stderr = float("nan")
    return {
        "slope": float(slope), "intercept": float(intercept),
        "r_squared": r_squared, "slope_stderr": slope_stderr,
    }


def predicted_value_stderr(x: np.ndarray, y: np.ndarray, fit: dict, x0: float) -> float:
    """Standard error of the fitted line's value at x0 (propagates slope+intercept uncertainty)."""
    n = len(x)
    denominator = float(np.sum((x - np.mean(x)) ** 2))
    if n <= 2 or denominator <= 0:
        return float("nan")
    residual = y - (fit["slope"] * x + fit["intercept"])
    residual_stderr = math.sqrt(float(np.sum(residual ** 2)) / (n - 2))
    return residual_stderr * math.sqrt(1.0 / n + (x0 - np.mean(x)) ** 2 / denominator)


def activation_energy_from_slope(slope: float, base10: bool) -> float:
    """Convert a slope versus 1000/T to an activation energy in eV."""
    factor = np.log(10.0) if base10 else 1.0
    return -float(slope) * 1000.0 * K_B_EV * factor


def analyze_temperature(root: Path, config: dict, temperature: int, results_dir: Path) -> dict:
    if plt is None:
        raise RuntimeError("matplotlib is required for AIMD analysis plots")
    run_dir = root / "runs" / f"T{temperature:04d}"
    state_file = run_dir / "state.json"
    if not (run_dir / "DONE").exists():
        raise RuntimeError(f"{run_dir.name} is not marked DONE")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if int(state["completed_steps"]) != int(config["target_steps"]):
        raise RuntimeError(f"{run_dir.name} has {state['completed_steps']} steps, expected {config['target_steps']}")
    trajectory = read_xdatcar(run_dir / "XDATCAR_merged")
    if trajectory.coordinate_type.lower() != "direct":
        raise ValueError("Only Direct-coordinate XDATCAR trajectories are supported")
    fractional = np.asarray(trajectory.frames)
    mobile = element_indices(trajectory.symbols, trajectory.counts, config["mobile_element"])
    equilibration_frames = int(config["equilibration_steps"]) // int(config["nblock"])
    if equilibration_frames >= len(fractional) - 2:
        raise ValueError("Too few production frames remain after equilibration")
    cartesian = unwrap_to_cartesian(fractional, trajectory.lattice)
    cartesian = remove_drift(cartesian, mobile, config["analysis"]["drift_correction"])
    production = cartesian[equilibration_frames:, mobile, :]
    msd, directional = time_origin_msd(production)
    time_ps = np.arange(len(msd)) * float(config["potim_fs"]) * int(config["nblock"]) / 1000.0

    analysis = config["analysis"]
    fit_start = max(1, int(len(time_ps) * float(analysis["fit_start_fraction"])))
    fit_end = min(len(time_ps), int(len(time_ps) * float(analysis["fit_end_fraction"])))
    if fit_end - fit_start < int(analysis["minimum_fit_points"]):
        raise ValueError("Configured diffusion fit window is too short")
    fit = linear_fit(time_ps[fit_start:fit_end], msd[fit_start:fit_end])
    slope = fit["slope"]
    diffusion_m2_s = slope / 6.0 * 1e-8
    diffusion_stderr_m2_s = fit["slope_stderr"] / 6.0 * 1e-8
    diffusion_cm2_s = diffusion_m2_s * 1e4
    diffusion_stderr_cm2_s = diffusion_stderr_m2_s * 1e4

    volume_m3 = abs(float(np.linalg.det(trajectory.lattice))) * 1e-30
    number_density = len(mobile) / volume_m3
    charge = float(config["mobile_charge"]) * ELEMENTARY_CHARGE
    sigma_s_m = number_density * charge ** 2 * diffusion_m2_s / (K_B_J * temperature)
    sigma_s_cm = sigma_s_m * 1e-2
    sigma_stderr_s_cm = abs(sigma_s_cm * diffusion_stderr_m2_s / diffusion_m2_s) if diffusion_m2_s else float("nan")

    plt.figure(figsize=(6.4, 4.8))
    plt.plot(time_ps, msd, label="total MSD")
    plt.plot(time_ps, fit["intercept"] + fit["slope"] * time_ps, "--", label="linear fit")
    plt.axvspan(time_ps[fit_start], time_ps[fit_end - 1], color="grey", alpha=0.15, label="fit window")
    plt.xlabel("Lag time (ps)")
    plt.ylabel(r"MSD ($\mathrm{\AA^2}$)")
    plt.title(f"{config['mobile_element']} MSD at {temperature} K")
    plt.legend()
    plt.tight_layout()
    plt.savefig(results_dir / f"MSD_{config['mobile_element']}_T{temperature}.png", dpi=330)
    plt.close()

    plt.figure(figsize=(6.4, 4.8))
    for axis, label in enumerate(("x", "y", "z")):
        plt.plot(time_ps, directional[:, axis], label=f"MSD {label}")
    plt.xlabel("Lag time (ps)")
    plt.ylabel(r"Directional MSD ($\mathrm{\AA^2}$)")
    plt.title(f"Directional {config['mobile_element']} MSD at {temperature} K")
    plt.legend()
    plt.tight_layout()
    plt.savefig(results_dir / f"MSD_directional_{config['mobile_element']}_T{temperature}.png", dpi=330)
    plt.close()

    record = {
        "temperature_K": temperature,
        "frames_total": len(fractional), "frames_production": len(production),
        "production_time_ps": float((len(production) - 1) * config["potim_fs"] * config["nblock"] / 1000.0),
        "fit_start_ps": float(time_ps[fit_start]), "fit_end_ps": float(time_ps[fit_end - 1]),
        "fit_r_squared": fit["r_squared"], "msd_slope_A2_ps": slope,
        "diffusion_cm2_s": diffusion_cm2_s,
        "diffusion_stderr_cm2_s": diffusion_stderr_cm2_s,
        "sigma_NE_S_cm": sigma_s_cm, "sigma_NE_stderr_S_cm": sigma_stderr_s_cm,
        "quality": "pass" if slope > 0 and fit["r_squared"] >= float(analysis["minimum_r_squared"]) else "review",
    }
    return record, time_ps, msd


def plot_msd_comparison(curves: list[tuple[int, np.ndarray, np.ndarray]], element: str, results_dir: Path) -> None:
    """Overlay total MSD vs. lag time for every completed temperature on one figure."""
    if plt is None:
        raise RuntimeError("matplotlib is required for AIMD analysis plots")
    if not curves:
        return
    curves = sorted(curves, key=lambda item: item[0])
    cmap = plt.get_cmap("viridis")
    n = len(curves)
    plt.figure(figsize=(6.4, 4.8))
    for i, (temperature, time_ps, msd) in enumerate(curves):
        color = cmap(i / max(n - 1, 1))
        plt.plot(time_ps, msd, label=f"{temperature} K", color=color)
    plt.xlabel("Lag time (ps)")
    plt.ylabel(r"Total MSD ($\mathrm{\AA^2}$)")
    plt.title(f"{element} total MSD vs. temperature")
    plt.legend()
    plt.tight_layout()
    plt.savefig(results_dir / f"MSD_comparison_{element}.png", dpi=330)
    plt.close()


EXP_MARKERS = ["o", "s", "^", "D", "v", "p", "*", "X"]
EXP_COLORS = ["crimson", "darkorange", "seagreen", "royalblue", "purple", "saddlebrown", "magenta", "teal"]


def load_experiment(path: Path) -> list[dict]:
    """Read an exp.csv shared with the NEB/HTST workflow.

    Column pairs ``T<i>`` + ``D<i>`` / ``C<i>``: T is 1000/T (K^-1); D is the diffusion
    coefficient in cm^2/s (linear); C is log10(sigma*T) with sigma in S/cm and T in K.
    Series are returned with y already in log10 units. Empty cells are skipped.
    """
    try:  # optional exp_meta.json next to the csv: legend labels / sources per series
        meta = json.loads(path.with_name("exp_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        names = [name.strip() for name in (reader.fieldnames or [])]
        rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]
    series = []
    for name in names:
        match = re.fullmatch(r"([CD])(\d+)", name)
        if not match or f"T{match.group(2)}" not in names:
            continue
        kind, index = match.groups()
        points = []
        for row in rows:
            try:
                x, y = float(row[f"T{index}"]), float(row[name])
            except (KeyError, ValueError):
                continue
            if kind == "D":
                if y <= 0:
                    continue
                y = math.log10(y)
            points.append((x, y))
        if points:
            points.sort()
            series.append({
                "name": name, "kind": kind,
                "label": f"{name}: {meta[name]['label']}" if isinstance(meta.get(name), dict) and meta[name].get("label") else f"Exp. {name}",
                "x": np.array([p[0] for p in points]), "y": np.array([p[1] for p in points]),
            })
        if series and not 0.3 < float(np.median(series[-1]["x"])) < 5.0:
            warnings.warn(f"{name}: x values look unlike 1000/T (K^-1); check {path}")
    return series


def select_experiment(series: list[dict], wanted) -> list[dict]:
    """``wanted``: None/'all' for everything, or names such as ['D2', 'D4', 'C1']."""
    if wanted in (None, "all", ["all"]):
        return series
    if isinstance(wanted, str):
        wanted = [item.strip() for item in wanted.split(",") if item.strip()]
    available = {item["name"] for item in series}
    missing = [name for name in wanted if name not in available]
    if missing:
        warnings.warn(f"experimental series not found in csv and skipped: {missing}")
    return [item for item in series if item["name"] in set(wanted)]


def _plot_arrhenius(path: Path, *, x, y, yerr, fit, x_extra, ylabel, extrapolate, kind, experiment, scale=1.0,
                    x_range=None):
    """One Arrhenius panel. ``fit``/``y`` are in the units of the fit; ``scale`` converts them
    to the displayed log10 units (1/ln10 when the fit was done on ln)."""
    fig, ax = plt.subplots(figsize=(6.4, 4.8))
    exp_series = [item for item in experiment if item["kind"] == kind]
    # With an experimental overlay, zoom on the simulated + measured range; a far-away
    # extrapolation point (e.g. 300 K) would otherwise squash all the data into a corner.
    x_all = [x] + [item["x"] for item in exp_series] + ([] if exp_series else [[x_extra]])
    lo, hi = min(float(np.min(v)) for v in x_all), max(float(np.max(v)) for v in x_all)
    if x_range:
        lo, hi = x_range
    else:
        pad = 0.05 * (hi - lo)
        lo, hi = lo - pad, hi + pad
    xline = np.linspace(lo, hi, 200)
    ax.plot(xline, (fit["intercept"] + fit["slope"] * xline) * scale, "r--", lw=1.4, label="AIMD fit", zorder=2)
    ax.errorbar(x, y * scale, yerr=None if yerr is None else yerr * scale, fmt="o", mfc="none", color="black",
                capsize=3, label="AIMD", zorder=4)
    y_extra = (fit["intercept"] + fit["slope"] * x_extra) * scale
    if lo <= x_extra <= hi:
        ax.errorbar([x_extra], [y_extra], yerr=[extrapolate[1] * scale], fmt="s", color="tab:blue", capsize=4,
                    label=f"{extrapolate[0]:g} K extrapolation", zorder=3)
    else:  # off-scale: report the value in the legend instead of stretching the axis
        ax.plot([], [], "s", color="tab:blue",
                label=f"{extrapolate[0]:g} K extrap.: {y_extra:.2f} $\\pm$ {extrapolate[1] * scale:.2f}")
    for k, item in enumerate(exp_series):
        ax.plot(item["x"], item["y"], EXP_MARKERS[k % len(EXP_MARKERS)], mfc="none", mew=1.4, ms=6,
                mec=EXP_COLORS[k % len(EXP_COLORS)], linestyle="none", label=item.get("label", f"Exp. {item['name']}"), zorder=5)
    ax.set_xlim(lo, hi)
    ax.set_xlabel(r"1000/T ($\mathrm{K^{-1}}$)")
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.22)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=330)
    plt.close(fig)


def experiment_summary(experiment: list[dict], fit_d: dict) -> list[dict]:
    """Activation energy of each experimental series and its offset from the AIMD fit line.

    ``log10_offset_vs_AIMD_fit`` = mean(log10 exp - log10 AIMD-fit) over the series' own 1000/T
    values; only meaningful for D series (conductivity series use a different carrier model).
    """
    out = []
    for item in experiment:
        row = {"series": item["name"], "points": int(len(item["x"])),
               "x_min": float(item["x"].min()), "x_max": float(item["x"].max())}
        if len(item["x"]) >= 2:
            fit = linear_fit(item["x"], item["y"])
            row["Ea_eV"] = activation_energy_from_slope(fit["slope"], base10=True)
        if item["kind"] == "D":
            aimd_log = fit_d["intercept"] + fit_d["slope"] * item["x"]
            row["log10_offset_vs_AIMD_fit"] = float(np.mean(item["y"] - aimd_log))
        out.append(row)
    return out


def arrhenius_analysis(records: list[dict], config: dict, results_dir: Path, experiment: list[dict] | None = None) -> dict:
    if plt is None:
        raise RuntimeError("matplotlib is required for Arrhenius plots")
    experiment = experiment or []
    valid = [record for record in records if record["diffusion_cm2_s"] > 0 and record["sigma_NE_S_cm"] > 0]
    if len(valid) < 2:
        return {"status": "insufficient positive diffusion points"}
    temperatures = np.array([record["temperature_K"] for record in valid], dtype=float)
    inverse = 1000.0 / temperatures
    diffusion = np.array([record["diffusion_cm2_s"] for record in valid])
    d_stderr = np.array([record.get("diffusion_stderr_cm2_s", float("nan")) for record in valid])
    log_d = np.log10(diffusion)
    log_d_err = d_stderr / (diffusion * math.log(10.0))          # MSD-fit error, per point
    ln_sigma_t = np.log(np.array([record["sigma_NE_S_cm"] for record in valid]) * temperatures)
    fit_d = linear_fit(inverse, log_d)
    fit_s = linear_fit(inverse, ln_sigma_t)
    ea_d = activation_energy_from_slope(fit_d["slope"], base10=True)
    ea_d_stderr = fit_d["slope_stderr"] * 1000.0 * K_B_EV * np.log(10.0)
    ea_s = activation_energy_from_slope(fit_s["slope"], base10=False)
    ea_s_stderr = fit_s["slope_stderr"] * 1000.0 * K_B_EV
    extrapolate = float(config["analysis"]["extrapolate_temperature"])
    x_extra = 1000.0 / extrapolate
    d_extra = 10.0 ** (fit_d["intercept"] + fit_d["slope"] * x_extra)
    sigma_extra = np.exp(fit_s["intercept"] + fit_s["slope"] * x_extra) / extrapolate
    # Propagate the OLS fit-line uncertainty at x_extra through the log/exp transform.
    log_d_extra_stderr = predicted_value_stderr(inverse, log_d, fit_d, x_extra)
    d_extra_stderr = d_extra * math.log(10.0) * log_d_extra_stderr
    ln_sigma_extra_stderr = predicted_value_stderr(inverse, ln_sigma_t, fit_s, x_extra)
    sigma_extra_stderr = sigma_extra * ln_sigma_extra_stderr

    _plot_arrhenius(
        results_dir / "Arrhenius_Diffusion.png", x=inverse, y=log_d, yerr=log_d_err, fit=fit_d, x_extra=x_extra,
        ylabel=r"$\log_{10}D$ ($\mathrm{cm^2\,s^{-1}}$)", extrapolate=(extrapolate, log_d_extra_stderr),
        kind="D", experiment=experiment, x_range=config["analysis"].get("plot_x_range"),
    )
    # Conductivity is fitted on ln(sigma*T) but shown as log10(sigma*T), the convention of exp.csv and the NEB plots.
    to_log10 = 1.0 / math.log(10.0)
    _plot_arrhenius(
        results_dir / "Arrhenius_Conductivity.png", x=inverse, y=ln_sigma_t, yerr=None, fit=fit_s, x_extra=x_extra,
        ylabel=r"$\log_{10}(\sigma_{NE}T)$ ($\mathrm{S\,cm^{-1}\,K}$)",
        extrapolate=(extrapolate, ln_sigma_extra_stderr), kind="C", experiment=experiment, scale=to_log10,
        x_range=config["analysis"].get("plot_x_range"),
    )
    result = {
        "status": "ok", "points": len(valid),
        "Ea_diffusion_eV": float(ea_d), "Ea_diffusion_stderr_eV": float(ea_d_stderr),
        "Ea_conductivity_eV": float(ea_s), "Ea_conductivity_stderr_eV": float(ea_s_stderr),
        "D0_cm2_s": float(10.0 ** fit_d["intercept"]),
        "sigmaT_prefactor_S_cm_K": float(np.exp(fit_s["intercept"])),
        f"D_at_{extrapolate:g}K_cm2_s": float(d_extra),
        f"D_at_{extrapolate:g}K_stderr_cm2_s": float(d_extra_stderr),
        f"sigma_NE_at_{extrapolate:g}K_S_cm": float(sigma_extra),
        f"sigma_NE_at_{extrapolate:g}K_stderr_S_cm": float(sigma_extra_stderr),
        "diffusion_fit_r_squared": fit_d["r_squared"],
        "conductivity_fit_r_squared": fit_s["r_squared"],
    }
    if experiment:
        result["experiment"] = experiment_summary(experiment, fit_d)
    return result


def workflow_status(root: Path, config: dict) -> list[dict]:
    rows = []
    for temperature in config["temperatures"]:
        run_dir = root / "runs" / f"T{int(temperature):04d}"
        state_file = run_dir / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
        rows.append({
            "temperature_K": int(temperature),
            "status": state.get("status", "not_started"),
            "completed_steps": int(state.get("completed_steps", 0)),
            "target_steps": int(config["target_steps"]),
            "attempts_total": int(state.get("attempts_total", 0)),
            "failures_total": int(state.get("failures_total", 0)),
            "walltime_restarts": int(state.get("walltime_restarts", 0)),
            "last_exit_reason": state.get("last_exit_reason", ""),
            "last_quality": state.get("last_quality", ""),
            "error": state.get("error", ""),
            "done_marker": (run_dir / "DONE").exists(),
        })
    return rows


def write_workflow_report(results_dir: Path, statuses: list[dict], errors: list[dict]) -> None:
    with (results_dir / "workflow_status.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(statuses[0]))
        writer.writeheader(); writer.writerows(statuses)
    error_map = {item["temperature_K"]: item["error"] for item in errors}
    lines = [
        "# AIMD workflow status", "",
        "| T (K) | Status | Steps | Attempts | Failures | Quality | Exit reason | Analysis |",
        "|---:|---|---:|---:|---:|---|---|---|",
    ]
    for row in statuses:
        analysis = error_map.get(row["temperature_K"], "completed" if row["done_marker"] else "not analyzed")
        lines.append(
            f"| {row['temperature_K']} | {row['status']} | {row['completed_steps']}/{row['target_steps']} | "
            f"{row['attempts_total']} | {row['failures_total']} | {row['last_quality']} | "
            f"{row['last_exit_reason']} | {analysis} |"
        )
    (results_dir / "workflow_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_extrapolation_report(results_dir: Path, config: dict, arrhenius: dict) -> None:
    """Write a small CSV/markdown summary of the Arrhenius extrapolation to the target temperature."""
    extrapolate = float(config["analysis"]["extrapolate_temperature"])
    d_key = f"D_at_{extrapolate:g}K_cm2_s"
    d_stderr_key = f"D_at_{extrapolate:g}K_stderr_cm2_s"
    s_key = f"sigma_NE_at_{extrapolate:g}K_S_cm"
    s_stderr_key = f"sigma_NE_at_{extrapolate:g}K_stderr_S_cm"
    rows = [{
        "temperature_K": extrapolate,
        "status": arrhenius.get("status", "unavailable"),
        "Ea_diffusion_eV": arrhenius.get("Ea_diffusion_eV", ""),
        "Ea_diffusion_stderr_eV": arrhenius.get("Ea_diffusion_stderr_eV", ""),
        "Ea_conductivity_eV": arrhenius.get("Ea_conductivity_eV", ""),
        "Ea_conductivity_stderr_eV": arrhenius.get("Ea_conductivity_stderr_eV", ""),
        "diffusion_cm2_s": arrhenius.get(d_key, ""),
        "diffusion_stderr_cm2_s": arrhenius.get(d_stderr_key, ""),
        "sigma_NE_S_cm": arrhenius.get(s_key, ""),
        "sigma_NE_stderr_S_cm": arrhenius.get(s_stderr_key, ""),
        "diffusion_fit_r_squared": arrhenius.get("diffusion_fit_r_squared", ""),
        "conductivity_fit_r_squared": arrhenius.get("conductivity_fit_r_squared", ""),
    }]
    with (results_dir / "extrapolation_300K.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)

    lines = [f"# Extrapolated transport properties at {extrapolate:g} K", ""]
    if arrhenius.get("status") == "ok":
        lines += [
            f"- Diffusion coefficient D({extrapolate:g} K) = {arrhenius[d_key]:.3e} +/- {arrhenius[d_stderr_key]:.3e} cm^2/s",
            f"- Ionic conductivity sigma_NE({extrapolate:g} K) = {arrhenius[s_key]:.3e} +/- {arrhenius[s_stderr_key]:.3e} S/cm",
            f"- Activation energy (diffusion) Ea = {arrhenius['Ea_diffusion_eV']:.4f} +/- {arrhenius['Ea_diffusion_stderr_eV']:.4f} eV",
            f"- Activation energy (conductivity) Ea = {arrhenius['Ea_conductivity_eV']:.4f} +/- {arrhenius['Ea_conductivity_stderr_eV']:.4f} eV",
            f"- Diffusion Arrhenius fit R^2 = {arrhenius['diffusion_fit_r_squared']:.4f}",
            f"- Conductivity Arrhenius fit R^2 = {arrhenius['conductivity_fit_r_squared']:.4f}",
            "",
            "Error bars are the standard error of the Arrhenius fit line at the extrapolated "
            "1000/T, propagated through the log/exp transform (fit-line uncertainty only; "
            "does not include AIMD sampling error in each temperature's D and sigma_NE). "
            "Values obtained by extrapolating the Arrhenius fit over the simulated AIMD "
            f"temperatures down to {extrapolate:g} K; they are not a direct AIMD measurement.",
        ]
    else:
        lines.append(f"Extrapolation unavailable: {arrhenius.get('status', 'unknown reason')}")
    (results_dir / "extrapolation_300K.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("workflow_config.json"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--exp", nargs="?", const="", default=None, metavar="CSV",
                        help="overlay experimental points from CSV (default: <root>/exp.csv)")
    parser.add_argument("--exp-series", default=None, metavar="D2,D4,C1",
                        help="comma-separated series to overlay (default: all in the csv)")
    parser.add_argument("--no-exp", action="store_true", help="disable the experimental overlay")
    args = parser.parse_args()
    root = args.root.resolve()
    config = load_config(args.config.resolve())
    experiment = []
    exp_cfg = config.get("analysis", {}).get("experiment", {})
    if not args.no_exp and (args.exp is not None or exp_cfg.get("enabled", False)):
        exp_path = Path(args.exp) if args.exp else Path(exp_cfg.get("csv", "exp.csv"))
        exp_path = exp_path if exp_path.is_absolute() else root / exp_path
        try:
            experiment = select_experiment(load_experiment(exp_path), args.exp_series or exp_cfg.get("series", "all"))
            print(f"Experimental overlay: {[item['name'] for item in experiment]} from {exp_path}")
        except OSError as exc:
            print(f"Experimental overlay skipped: {exc}")
    results_dir = root / "results"
    results_dir.mkdir(exist_ok=True)
    statuses = workflow_status(root, config)
    records = []
    curves = []
    errors = []
    for temperature in config["temperatures"]:
        try:
            record, time_ps, msd = analyze_temperature(root, config, int(temperature), results_dir)
            records.append(record)
            curves.append((int(temperature), time_ps, msd))
            print(f"T={temperature} K: D={record['diffusion_cm2_s']:.3e} cm^2/s, sigma_NE={record['sigma_NE_S_cm']:.3e} S/cm, R2={record['fit_r_squared']:.4f}")
        except Exception as exc:
            errors.append({"temperature_K": int(temperature), "error": str(exc)})
            print(f"T={temperature} K failed: {exc}")

    if curves:
        plot_msd_comparison(curves, config["mobile_element"], results_dir)

    write_workflow_report(results_dir, statuses, errors)
    if records:
        fieldnames = list(records[0])
        with (results_dir / "diffusion_conductivity_data.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader(); writer.writerows(records)
        arrhenius = arrhenius_analysis(records, config, results_dir, experiment)
    else:
        arrhenius = {"status": "no completed temperatures"}
    summary = {"workflow": statuses, "temperatures": records, "arrhenius": arrhenius, "errors": errors}
    (results_dir / "analysis_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    write_extrapolation_report(results_dir, config, arrhenius)
    extrapolation_md = (results_dir / "extrapolation_300K.md").read_text(encoding="utf-8")
    with (results_dir / "workflow_report.md").open("a", encoding="utf-8") as handle:
        handle.write("\n" + extrapolation_md)
    print(json.dumps(arrhenius, indent=2))
    if not records:
        raise SystemExit("No completed temperature could be analyzed; workflow report was still generated")


if __name__ == "__main__":
    main()
