"""Create NEB jobs from the web form, in the same way as AIMD jobs.

A job is the Q_Infinite ``neb`` scripts and the shared ``common`` helpers, with the endpoints, ``neb_config.json``
and a per-job cluster profile written from the form. Submitting runs ``neb_job.sh --cluster wpi`` on the login
node: the two endpoint relaxations, then the CI-NEB band. When the band has converged, the NEB job itself starts
the frequency and transport stage (``frequency.auto_submit_after_neb``), or the user starts it from the job page.
"""
import json
import re
import shlex
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import cluster_env
from cluster import (NEB_SUBMIT_SCRIPT, NEB_TRANSPORT_SCRIPT, PROFILE, FormError, grouped_sites, number, poscar_text,
                     read_json, text, version_of, workflow_files)
from q_infinite import QInfiniteError

NONMETALS = {"H", "He", "B", "C", "N", "O", "F", "Ne", "Si", "P", "S", "Cl", "Ar", "Ge", "As", "Se", "Br", "Kr", "Sb", "Te",
             "I", "Xe", "At", "Rn"}
CHECK_SECONDS = 60


def neb_code(workflow):
    """``(folder, potcar module)`` for the newest commit, with its neb folder."""
    try:
        folder, potcar = workflow.load("common.potcar")
    except QInfiniteError as exc:
        raise FormError(str(exc)) from exc
    if not (folder / "neb" / "neb_tools.py").is_file():
        raise FormError("This Q_Infinite version has no neb workflow.")
    return folder, potcar


def neb_defaults(workflow):
    profile = read_json(workflow.folder() / "common" / "cluster_profiles.json")["profiles"][PROFILE]
    stages = profile["workflows"]["neb"]["resources"]
    endpoint, band = stages["endpoint"], stages["neb"]
    return {"partition": endpoint["partition"], "walltime": endpoint["time"], "neb_partition": band["partition"],
            "neb_walltime": band["time"], "nodes": band["nodes"], "ntasks": band["ntasks"], "memory": band.get("mem", ""),
            "constraint": band.get("constraint", ""), "account": profile.get("account", ""),
            "vasp_module": profile["vasp_module"]}


def common_cell(initial, final, bulk=None):
    """The endpoints on one lattice, as POSCAR text. NEB needs one cell and the same atom order in both."""
    from pymatgen.core import Structure

    first = [site.specie.symbol for site in initial]
    if [site.specie.symbol for site in final] != first:
        raise FormError("The two endpoints must list the same elements in the same atom order. "
                        "Build the final structure from the initial one by moving the migrating atom.")
    for name, other in (("final", final), ("perfect", bulk)):
        if other is not None:
            delta = abs(other.lattice.matrix - initial.lattice.matrix).max()
            if delta > 1e-3:
                raise FormError(f"The {name} structure has another cell (lattice differs by {delta:.3g} Å). "
                                "All structures of one NEB must share the initial cell.")
    same = [Structure(initial.lattice, other.species, other.frac_coords) if other is not None else None
            for other in (final, bulk)]
    return poscar_text(initial), poscar_text(same[0]), poscar_text(same[1]) if bulk is not None else None


def run_tool(code, folder, *args):
    """Run ``neb_tools.py`` from this Q_Infinite version in ``folder``. Returns the completed process."""
    try:
        return subprocess.run([sys.executable, str(code / "neb" / "neb_tools.py"), *args], cwd=folder, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=CHECK_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise FormError("Checking the endpoints took too long.") from exc


def check_endpoints(code, contcars, config):
    """The workflow's own endpoint check, and INCAR previews: ``(check, incars)``."""
    with TemporaryDirectory() as folder:
        folder = Path(folder)
        for name, content in contcars.items():
            if content:
                (folder / name).write_text(content, encoding="utf-8")
        preview = deepcopy(config)
        preview["charge_state"] = 0  # NELECT needs the POTCAR, which stays on the cluster
        (folder / "neb_config.json").write_text(json.dumps(config), encoding="utf-8")
        (folder / "preview.json").write_text(json.dumps(preview), encoding="utf-8")
        result = run_tool(code, folder, "validate", "--config", "neb_config.json")
        try:
            check = json.loads((folder / "path_validation.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            detail = (result.stderr.strip() or result.stdout.strip() or "no output").splitlines()[-1]
            raise FormError(f"The endpoint check failed: {detail[:300]}") from exc
        check["notes"] = [line.split(":", 1)[1].strip() for line in result.stdout.splitlines()
                          if line.startswith(("NOTE:", "WARNING:"))]
        incars = {}
        for mode, label in (("endpoint", "INCAR (endpoints)"), ("neb", "INCAR (NEB)")):
            run = run_tool(code, folder, "incar", "--config", "preview.json", "--poscar", "POSCAR_ini", "--mode", mode,
                           "--output", f"INCAR.{mode}")
            if run.returncode == 0:
                incars[label] = (folder / f"INCAR.{mode}").read_text(encoding="utf-8")
    return check, incars


def describe_endpoints(initial, final, bulk, workflow):
    """What the form shows once the structures are chosen: atoms, POTCAR defaults and the endpoint check."""
    from pymatgen.core import Element

    code, potcar = neb_code(workflow)
    symbols, counts, _ = grouped_sites(initial)
    info = {"formula": initial.composition.reduced_formula, "sites": sum(counts), "elements": symbols,
            "counts": dict(zip(symbols, counts)), "metal": not set(symbols) & NONMETALS,
            "charges": {el: next(iter(Element(el).common_oxidation_states), 0) for el in symbols},
            "potcars": {el: potcar.legacy_label(el) for el in symbols}}
    try:
        contcars = dict(zip(("POSCAR_ini", "POSCAR_fin", "POSCAR_bulk"), common_cell(initial, final, bulk)))
    except FormError as exc:
        return {**info, "check": {"valid": False, "errors": [str(exc)], "warnings": [], "notes": []}}
    check, _ = check_endpoints(code, contcars, read_json(code / "neb" / "neb_config.json"))
    return {**info, "check": check}


def build_neb_job(form, initial, final, bulk, workflow):
    """Validate the form and return ``(name, remote_base, files, summary)`` for one NEB job."""
    code, potcar = neb_code(workflow)
    name = text(form, "name", "Job name", r"[A-Za-z0-9][A-Za-z0-9 ._+-]{0,59}")
    images = number(form, "images", "Number of images", 1, 16)
    charge = number(form, "charge_state", "Cell charge", -10, 10)
    kppa = number(form, "kpoint_kppa", "k-points per reciprocal atom", 10, 200000)
    encut = number(form, "encut", "ENCUT", 100, 1500)
    start = number(form, "temperature_start", "Lowest temperature", 50, 5000)
    stop = number(form, "temperature_stop", "Highest temperature", 50, 5000)
    if stop <= start:
        raise FormError("The highest temperature must be above the lowest.")
    auto = form.get("auto_transport") is not False
    partition = text(form, "partition", "Partition", r"[\w.,-]{1,64}")
    walltime = text(form, "walltime", "Wall time", r"(?:\d{1,3}-)?\d{1,3}:\d{2}(?::\d{2})?")
    neb_partition = text(form, "neb_partition", "NEB partition", r"[\w.,-]{1,64}")
    neb_walltime = text(form, "neb_walltime", "NEB wall time", r"(?:\d{1,3}-)?\d{1,3}:\d{2}(?::\d{2})?")
    nodes = number(form, "nodes", "Nodes", 1, 64)
    ntasks = number(form, "ntasks", "MPI tasks", 1, 4096)
    if ntasks % images:
        raise FormError(f"VASP splits the MPI tasks evenly over the images: use a multiple of {images} tasks.")
    memory = text(form, "memory", "Memory (for example 128G)", r"\d{1,5}[KMGT]?", required=False)
    constraint = text(form, "constraint", "Node constraint", r"[\w|&,.()-]{1,200}", required=False)
    account = text(form, "account", "Slurm account", r"[\w.-]{1,64}", required=False)
    module = text(form, "vasp_module", "VASP module", r"[\w./+-]{1,120}")
    potcar_root = text(form, "potcar_root", "POTCAR library folder", r"(?:~/|/)[\w./+-]{1,300}", required=False)
    remote_base = text(form, "remote_base", "Cluster folder", r"(?:~/|/)[\w./+-]{1,300}")
    if ".." in remote_base.split("/"):
        raise FormError("Cluster folder is not valid.")
    mace = text(form, "mace_python", "MACE Python", r"(?:~/|/)[\w./+-]{1,300}", required=False)
    setup = form.get("setup") or ""
    if not isinstance(setup, str) or len(setup) > 4000 or "\x00" in setup:
        raise FormError("The setup commands are too long or not valid.")

    poscar_ini, poscar_fin, poscar_bulk = common_cell(initial, final, bulk)
    elements, counts, _ = grouped_sites(initial)
    labels = form.get("potcars") if isinstance(form.get("potcars"), dict) else {}
    for element in elements:
        if not re.fullmatch(element + r"(?:_[A-Za-z0-9_]{1,12}|\.\d{1,2})?", str(labels.get(element, ""))):
            raise FormError(f"Enter the POTCAR label for {element}, for example {element} or {element}_pv.")

    config = read_json(code / "neb" / "neb_config.json")
    config.update(images=images, charge_state=charge, kpoint_kppa=kppa,
                  potcar_variants={el: labels[el] for el in elements if labels[el] != potcar.legacy_label(el)})
    config.pop("potcar_root", None)  # the per-job cluster profile gives it
    for section in ("endpoint", "neb", "frequency", "static"):
        config[section]["encut"] = encut
    config["frequency"]["auto_submit_after_neb"] = auto
    config["transport"].update(temperature_start_K=start, temperature_stop_K=stop)
    metal = not set(elements) & NONMETALS
    warnings = []
    if bulk is not None and metal and not mace:
        config["transport"]["vacancy"]["formation_entropy_kB"] = 0.0
        warnings.append("No MACE Python was given, so the vacancy formation entropy is set to 0. "
                        "D* then comes out lower by a factor of exp(S_f/k_B): about 12 for vacancies in Al (S_f = 2.47 k_B).")
    if bulk is not None and metal and len(elements) > 1:
        warnings.append("A multi-element alloy needs transport.vacancy.formation_energy_eV, which depends on the "
                        "chemical potential of the removed element. Without it the transport stage stops with a message.")
    if metal and bulk is None:
        warnings.append("A pure metal or alloy needs the perfect cell for vacancy diffusion. Without it the result "
                        "is only a hop rate.")

    profile = read_json(code / "common" / "cluster_profiles.json")["profiles"][PROFILE]
    stages = deepcopy(profile["workflows"]["neb"]["resources"])
    extra = {key: value for key, value in (("mem", memory), ("constraint", constraint)) if value}
    for stage, (part, time) in {"default": (partition, walltime), "endpoint": (partition, walltime),
                                "static": (partition, walltime), "neb": (neb_partition, neb_walltime),
                                "frequency": (neb_partition, neb_walltime)}.items():
        stages[stage] = {"partition": part, "nodes": nodes, "ntasks": ntasks, "time": time, **extra}
    software = dict(profile["workflows"]["neb"].get("software", {}))
    if mace:
        software["mace_python"] = mace
    profile.update(vasp_module=module, potcar_root=potcar_root or cluster_env.POTCAR_PLACEHOLDER, account=account,
                   workflows={"neb": {"resources": stages, "software": software}})

    contcars = {"POSCAR_ini": poscar_ini, "POSCAR_fin": poscar_fin, "POSCAR_bulk": poscar_bulk}
    check, incars = check_endpoints(code, contcars, config)
    if not check.get("valid"):
        raise FormError(" ".join(check.get("errors") or ["The endpoints are not a valid NEB path."]))
    warnings += check.get("warnings", []) + check.get("notes", [])
    if charge:
        warnings.append("NELECT for the cell charge is added on the cluster, where the POTCAR is read.")
    if not auto:
        warnings.append("The frequency and transport stage will not start by itself. Start it from the job page "
                        "once the NEB has converged.")

    files = workflow_files(code, "neb")
    files = {path: data if path.endswith("/Ycell") else data.replace(b"\r\n", b"\n") for path, data in files.items()}
    environment = f"module load {shlex.quote(module)}\n" + setup.replace("\r\n", "\n").strip() + "\n"
    generated = {
        "neb/POSCAR_ini": poscar_ini, "neb/POSCAR_fin": poscar_fin,
        "neb/neb_config.json": json.dumps(config, indent=2) + "\n",
        "common/cluster_profiles.json": json.dumps({"schema_version": 1, "profiles": {PROFILE: profile}}, indent=2) + "\n",
        "environment.sh": environment, "masgent_submit.sh": NEB_SUBMIT_SCRIPT, "masgent_transport.sh": NEB_TRANSPORT_SCRIPT,
        cluster_env.POTCAR_LABELS: "".join(f"{labels[el]}\n" for el in elements),
    }
    if poscar_bulk:
        generated["neb/POSCAR_bulk"] = poscar_bulk
    files.update({path: content.encode() for path, content in generated.items()})
    preview = {"POSCAR_ini": poscar_ini, "POSCAR_fin": poscar_fin, **({"POSCAR_bulk": poscar_bulk} if poscar_bulk else {}),
               **incars, "neb_config.json": generated["neb/neb_config.json"], "environment.sh": environment}
    summary = {
        "workflow": "neb", "formula": initial.composition.reduced_formula, "elements": elements, "atoms": sum(counts),
        "images": images, "encut": encut, "kpoint_kppa": kppa, "charge_state": charge, "auto_transport": auto,
        "temperature_range": [start, stop], "bulk": poscar_bulk is not None,
        "endpoint_nsw": config["endpoint"]["nsw"], "neb_nsw": config["neb"]["nsw"],
        "resources": {"endpoint": {"partition": partition, "walltime": walltime}, "neb": {"partition": neb_partition,
                      "walltime": neb_walltime}, "nodes": nodes, "ntasks": ntasks, "memory": memory, "constraint": constraint},
        "potcars": [labels[el] for el in elements], "potcar_root": potcar_root, "vasp_module": module, "warnings": warnings,
        "displacements": check.get("largest_displacements", [])[:5], "preview": preview, "q_infinite": version_of(code),
    }
    return name, remote_base, files, summary
