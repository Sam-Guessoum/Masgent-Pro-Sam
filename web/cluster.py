"""Create AIMD jobs from the web form and submit them to the Slurm cluster over SSH.

A job is a folder built from ``Q_Infinite``: the AIMD scripts, the shared ``common`` helpers they
import, and the inputs written from the form. Masgent does not ship that code: ``q_infinite`` reads the newest
commit of its private repository, and each job records the commit it was built from. Submitting uploads that folder and runs
``AIMD.sh --cluster wpi`` on the login node, which prepares the supercell and calls ``sbatch``.

Passwords are used once to open a connection and are never stored or logged. Each connection
belongs to the browser session that opened it, because the workspace password is shared.
"""
import io
import json
import mimetypes
import os
import posixpath
import re
import secrets
import shlex
import shutil
import threading
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import quote

import paramiko
from flask import abort, request, send_file, session, stream_with_context
from paramiko.auth_strategy import AuthSource, AuthStrategy

import cluster_env
from cluster_queue import FIND_SLURM, QueueError, job_ids, job_live, neb_live, other_jobs, parse_probe, probe_script
from q_infinite import EXAMPLE_FILES, QInfiniteError, Workflow, remove as remove_tree

PROFILE = "wpi"
NEEDED = {"aimd": ("AIMD/AIMD.sh", "AIMD/submit_aimd.sh", "AIMD/prepare_aimd.py", "AIMD/workflow_config.json",
                   "common/cluster_profiles.json"),
          "neb": ("neb/neb_job.sh", "neb/transport_job.sh", "neb/neb_tools.py", "neb/neb_config.json",
                  "common/cluster_profiles.json")}
FOLDER = {"aimd": "AIMD", "neb": "neb"}
# Every committed file of AIMD/ and common/ is sent, so new helpers arrive with an update. Left out: the sample
# inputs the form replaces, files written on the cluster, and anything that could hold a credential.
GENERATED = {"AIMD/CONTCAR", "AIMD/KPOINTS", "AIMD/POSCAR", "AIMD/workflow_config.json", "AIMD/active_cluster.env",
             "common/cluster_profiles.json", "neb/POSCAR_ini", "neb/POSCAR_fin", "neb/POSCAR_bulk", "neb/neb_config.json"}
# The neb folder also holds a finished example run (neb.completed among it), which would stop a new job at once:
# only its top-level scripts and configuration are sent.
NEB_FILE = re.compile(r"neb/(?:[^/]+\.(?:py|sh)|ptcar_matpjct|neb_config\.json)")
PRIVATE = re.compile(r"(^|/)(\.secrets|\.env|mp_api_key(?!\.example$)[^/]*|[^/]*\.(key|pem))(/|$)", re.I)
EXECUTABLE = {"Ycell", "ptcar_matpjct"}
JOB_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
IDLE_SECONDS = 30 * 60
PREPARE_SECONDS = 30 * 60  # the first job also installs the Masgent Python environment
MAX_LOG = 60_000
QUEUE_SECONDS = 60  # time allowed for one queue request
QUEUE_CACHE = 10  # seconds one answer is reused, so many open tabs do not load the login node
MAX_WATCHED = 20
DELETABLE = {"draft", "failed"}  # never reached Slurm
RESULT_STATUSES = {"submitted", "unknown", "cancelled", "failed"}
VIEW_BYTES = 2_000_000  # text shown in the page; the whole file can be downloaded
MAX_FILES = 20_000
# VASP restart and charge files: large, and rarely wanted on a laptop. "Download everything" includes them.
BIG_FILES = ("WAVECAR", "WAVECAR.*", "CHG", "CHGCAR", "CHGCAR.*", "AECCAR*", "LOCPOT", "ELFCAR", "TMPCAR", "PROCAR")


class FormError(ValueError):
    """A form value the user has to correct."""


# ------------------------------------------------------------------ the job
def workflow_modules(workflow):
    """The workflow's own modules, so the page applies the same rules as the cluster."""
    try:
        return workflow.modules()
    except QInfiniteError as exc:
        raise FormError(str(exc)) from exc


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def workflow_files(folder, kind="aimd"):
    """The committed workflow and common files to upload, by bundle path."""
    files = {}
    for name in (FOLDER[kind], "common"):
        if not (folder / name).is_dir():
            continue
        for path in sorted((folder / name).rglob("*")):
            relative = path.relative_to(folder).as_posix()
            parts = relative.split("/")
            if (path.is_file() and relative not in GENERATED and "__pycache__" not in parts and "examples" not in parts
                    and "tests" not in parts and not PRIVATE.search(relative) and path.name != ".gitignore"
                    and not relative.endswith((".md", ".png")) and (name != "neb" or NEB_FILE.fullmatch(relative))):
                files[relative] = path.read_bytes()
    missing = [path for path in NEEDED[kind] if not (folder / path).is_file()]
    if missing:
        raise FormError(f"This Q_Infinite version has no {', '.join(missing)}, so Masgent cannot build the job.")
    return files


def version_of(folder):
    """The Q_Infinite commit a job is built from, or the local folder when one is configured."""
    try:
        version = read_json(folder / "version.json")
    except (OSError, ValueError):
        return {"source": "local", "folder": str(folder)}
    return {key: version.get(key) for key in ("commit", "short", "date", "subject")}


def cluster_defaults(workflow):
    profile = read_json(workflow.folder() / "common" / "cluster_profiles.json")["profiles"][PROFILE]
    resources = profile["workflows"]["AIMD"]["resources"]["default"]
    return {"partition": resources["partition"], "nodes": resources["nodes"], "ntasks": resources["ntasks"],
            "walltime": resources["time"], "memory": resources.get("mem", ""),
            "constraint": resources.get("constraint", ""), "account": profile.get("account", ""),
            "vasp_module": profile["vasp_module"]}


def number(form, key, label, low, high, whole=True):
    value = form.get(key)
    if type(value) not in ((int,) if whole else (int, float)) or not low <= value <= high:
        raise FormError(f"{label} must be a {'whole ' if whole else ''}number from {low:g} to {high:g}.")
    return value


def text(form, key, label, pattern, required=True):
    value = form.get(key)
    value = value.strip() if isinstance(value, str) else ""
    if not value and not required:
        return ""
    if not re.fullmatch(pattern, value):
        raise FormError(f"{label} is {'not valid' if value else 'required'}.")
    return value


def choice(form, key, label, options):
    if form.get(key) not in options:
        raise FormError(f"Choose a valid option for {label}.")
    return form[key]


def grouped_sites(structure):
    """Sites ordered so each element forms one block: VASP needs one POTCAR per block."""
    order = list(dict.fromkeys(site.specie.symbol for site in structure))
    sites = sorted(structure, key=lambda site: order.index(site.specie.symbol))
    return order, [sum(site.specie.symbol == el for site in sites) for el in order], sites


def poscar_text(structure):
    symbols, counts, sites = grouped_sites(structure)
    rows = [structure.composition.reduced_formula, "1.0"]
    rows += ["  " + " ".join(f"{x:21.16f}" for x in vector) for vector in structure.lattice.matrix]
    rows += ["  " + " ".join(symbols), "  " + " ".join(map(str, counts)), "Direct"]
    rows += ["  " + " ".join(f"{x % 1.0:19.16f}" for x in site.frac_coords) for site in sites]
    return "\n".join(rows) + "\n"


def describe_structure(structure, workflow):
    from pymatgen.core import Element

    _, _, potcar = workflow_modules(workflow)
    symbols, counts, _ = grouped_sites(structure)
    charges = {el: next(iter(Element(el).common_oxidation_states), 0) for el in symbols}
    return {"formula": structure.composition.reduced_formula, "sites": sum(counts), "elements": symbols,
            "counts": dict(zip(symbols, counts)), "charges": charges,
            "potcars": {el: potcar.legacy_label(el) for el in potcar.LEGACY_SUFFIX}}


def parse_defects(form, counts, multiplier):
    rows = form.get("defects")
    if not isinstance(rows, list) or len(rows) > 6:
        raise FormError("Use at most 6 defect rows.")
    operations = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise FormError(f"Check defect {index}.")
        kind = choice(row, "type", f"defect {index}", ("vacancy", "interstitial"))
        element = text(row, "element", f"The element of defect {index}", r"[A-Z][a-z]?")
        operation = {"type": kind, "element": element,
                     "count": number(row, "count", f"The number of sites for defect {index}", 1, 100)}
        # Interstitial numbering depends on the supercell shape, so only vacancies offer a choice here.
        if kind == "vacancy" and row.get("site_type") not in (None, ""):
            operation["site_type"] = number(row, "site_type", f"The site type of defect {index}", 0, 99)
        if kind == "vacancy" and element not in counts:
            raise FormError(f"Defect {index} removes {element}, which is not in this structure.")
        operations.append(operation)
    for element, sites in counts.items():
        removed = sum(op["count"] for op in operations if op["type"] == "vacancy" and op["element"] == element)
        if removed >= sites * multiplier:
            raise FormError(f"The vacancies would remove every {element} atom. Use fewer vacancies or a larger supercell.")
    return operations


def defect_sites(aimd, path, operations):
    """List the sites each defect can use: every vacancy type, or the largest void for interstitials."""
    structure = aimd.parse_poscar_structure(path)
    atoms, species, lattice = structure["frac_coords"], structure["species"], structure["lattice"]
    tables, voids = [], None
    for operation in operations:
        if operation["type"] == "vacancy":
            rows = aimd.describe_vacancy_types(
                aimd.vacancy_site_types(atoms, species, lattice, operation["element"]), operation["element"])
            sites = [{"site_type": row["site_type"], "label": " · ".join(filter(None, (row["wyckoff"], row["environment"])))}
                     for row in rows]
        else:
            voids = voids if voids is not None else aimd.interstitial_rows(
                aimd.interstitial_site_types(atoms, species, lattice))
            sites = [{"site_type": 0, "label": f"largest void, {row['void_distance_A']} Å from the nearest atom"} for row in voids[:1]]
        name = f"{operation['element']} {operation['type']}"
        if not sites:
            raise FormError(f"No open site is large enough for the {name}.")
        chosen = operation.get("site_type")
        if chosen is not None and chosen >= len(sites):
            raise FormError(f"Site type {chosen} does not exist for the {name}; use 0 to {len(sites) - 1}.")
        tables.append({"defect": f"{operation['count']} × {name}", "chosen": chosen or 0,
                       "automatic": chosen is None, "sites": sites[:20]})
    return tables


def build_job(form, structure, workflow):
    """Validate the form and return ``(files, summary)`` for one AIMD job."""
    code, aimd, _ = workflow_modules(workflow)
    info = describe_structure(structure, workflow)
    counts = info["counts"]
    name = text(form, "name", "Job name", r"[A-Za-z0-9][A-Za-z0-9 ._+-]{0,59}")

    temperatures = form.get("temperatures")
    if (not isinstance(temperatures, list) or not 1 <= len(temperatures) <= 12
            or any(type(t) is not int or not 50 <= t <= 5000 for t in temperatures)
            or len(set(temperatures)) != len(temperatures)):
        raise FormError("Temperatures must be 1 to 12 different whole numbers from 50 to 5000 K.")
    temperatures = sorted(temperatures)
    steps = number(form, "target_steps", "MD steps", 10, 1_000_000)
    equilibration = number(form, "equilibration_steps", "Equilibration steps", 0, 1_000_000)
    if equilibration >= steps:
        raise FormError("Equilibration steps must be smaller than MD steps.")
    timestep = number(form, "potim_fs", "Time step (fs)", 0.1, 10, whole=False)
    multiplier = number(form, "supercell_multiplier", "Supercell size", 1, 200)
    operations = parse_defects(form, counts, multiplier)
    charge = number(form, "defect_charge", "Cell charge", -10, 10)
    elements = list(dict.fromkeys([*info["elements"], *(op["element"] for op in operations)]))
    mobile = text(form, "mobile_element", "Mobile element", r"[A-Z][a-z]?")
    if mobile not in elements:
        raise FormError(f"The mobile element {mobile} is not in this structure.")
    mobile_charge = number(form, "mobile_charge", "Mobile ion charge", -8, 8)
    if not mobile_charge:
        raise FormError("The mobile ion charge cannot be 0; it sets the conductivity.")
    encut = number(form, "encut", "Plane-wave cutoff (ENCUT)", 100, 1500)
    mesh = form.get("kpoints")
    if not isinstance(mesh, list) or len(mesh) != 3 or any(type(k) is not int or not 1 <= k <= 12 for k in mesh):
        raise FormError("The k-point mesh needs three whole numbers from 1 to 12.")
    plus_u = choice(form, "pbe_u", "PBE+U", ("auto", "off"))
    spin = choice(form, "ispin", "spin", ("auto", "1", "2"))
    extrapolate = number(form, "extrapolate_temperature", "Extrapolation temperature (K)", 50, 5000)

    partition = text(form, "partition", "Partition", r"[\w-]{1,40}")
    nodes = number(form, "nodes", "Nodes", 1, 16)
    ntasks = number(form, "ntasks", "MPI tasks", 1, 1024)
    walltime = text(form, "walltime", "Wall time (HH:MM:SS)", r"(?:\d{1,2}-)?\d{1,3}:[0-5]\d:[0-5]\d")
    days, _, clock = walltime.rpartition("-")
    hours, minutes, seconds = map(int, clock.split(":"))
    if int(days or 0) * 86400 + hours * 3600 + minutes * 60 + seconds < 1800:
        raise FormError("Wall time must be at least 30 minutes: VASP is told to stop 20 minutes before the limit.")
    memory = text(form, "memory", "Memory (for example 128G)", r"\d{1,5}[KMGT]?", required=False)
    constraint = text(form, "constraint", "Node constraint", r"[\w|&*\[\]().,-]{1,200}", required=False)
    account = text(form, "account", "Slurm account", r"[\w.-]{1,60}", required=False)
    module = text(form, "vasp_module", "VASP module", r"[\w./+-]{1,120}")
    potcar_root = text(form, "potcar_root", "POTCAR library folder", r"(?:~/|/)[\w./+-]{1,300}", required=False)
    remote_base = text(form, "remote_base", "Cluster folder", r"(?:~/|/)[\w./+-]{1,300}")
    if ".." in remote_base.split("/"):
        raise FormError("Cluster folder is not valid.")
    setup = form.get("setup") or ""
    if not isinstance(setup, str) or len(setup) > 4000 or "\x00" in setup:
        raise FormError("The setup commands are too long or not valid.")
    labels = form.get("potcars") if isinstance(form.get("potcars"), dict) else {}
    for element in elements:
        if not re.fullmatch(element + r"(?:_[A-Za-z0-9_]{1,12}|\.\d{1,2})?", str(labels.get(element, ""))):
            raise FormError(f"Enter the POTCAR label for {element}, for example {element} or {element}_pv.")

    config = read_json(code / "AIMD" / "workflow_config.json")
    config.update(system=name, temperatures=temperatures, supercell_atom_multiplier=multiplier, target_steps=steps,
                  equilibration_steps=equilibration, potim_fs=timestep, mobile_element=mobile,
                  mobile_charge=mobile_charge)
    config["scheduler"]["ntasks"] = ntasks
    config["scheduler"].pop("exclude", None)  # the cluster profile's constraint selects the nodes instead
    config["incar"]["ENCUT"] = encut
    config["pbe_u"]["mode"] = plus_u
    config["magnetism"].update(ispin=spin, screening=False)
    config["analysis"].update(extrapolate_temperature=extrapolate, experiment={"enabled": False})
    config["defect"] = ({"mode": "custom", "charge": charge, "operations": operations} if operations
                        else {"mode": "pristine", "charge": charge})

    profile = read_json(code / "common" / "cluster_profiles.json")["profiles"][PROFILE]
    resources = {"partition": partition, "nodes": nodes, "ntasks": ntasks, "time": walltime}
    resources.update({key: value for key, value in (("mem", memory), ("constraint", constraint)) if value})
    utility = profile["workflows"]["AIMD"]["resources"]["utility"]
    profile.update(vasp_module=module, potcar_root=potcar_root or cluster_env.POTCAR_PLACEHOLDER, account=account,
                   workflows={"AIMD": {"resources": {"default": resources, "utility": utility}}})

    contcar = poscar_text(structure)
    with TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "CONTCAR").write_text(contcar, encoding="utf-8")
        (folder / "workflow_config.json").write_text(json.dumps(config), encoding="utf-8")
        try:
            sites = defect_sites(aimd, folder / "CONTCAR", operations)
            checked = aimd.load_config(folder / "workflow_config.json")
            estimate = Counter({el: n * multiplier for el, n in counts.items()})
            for op in operations:
                estimate[op["element"]] += op["count"] * (-1 if op["type"] == "vacancy" else 1)
            checked["defect"]["charge"] = 0  # NELECT needs the POTCAR, which stays on the cluster
            notes = aimd.write_incar(folder / "INCAR", checked, temperatures[0], steps,
                                     elements, [estimate[el] for el in elements])
            incar = (folder / "INCAR").read_text(encoding="utf-8")
        except FormError:
            raise
        except ValueError as exc:
            raise FormError(str(exc)) from exc

    atoms = sum(estimate.values())
    warnings = notes[1:]
    if atoms < 50:
        warnings.append(f"About {atoms} atoms is a small cell for diffusion; periodic images may interact. Consider a larger supercell.")
    if atoms > 400:
        warnings.append(f"About {atoms} atoms is a large AIMD cell and each step will be slow.")
    if len(temperatures) < 2:
        warnings.append("An activation energy needs at least two temperatures.")
    points = int((steps - equilibration) * 0.6) - max(1, int((steps - equilibration) * 0.2))
    if points < config["analysis"]["minimum_fit_points"]:
        warnings.append("Too few production steps to fit a diffusion coefficient. This is fine only for a short test run.")
    for table in sites:
        if table["automatic"] and len(table["sites"]) > 1:
            warnings.append(f"{table['defect']}: {len(table['sites'])} site types exist and type 0 will be used.")
    if charge:
        warnings.append("NELECT for the cell charge is added on the cluster, where the POTCAR is read.")

    files = workflow_files(code)
    # A Windows checkout may hold CRLF line endings, which break bash on the cluster.
    files = {path: data if path.endswith("/Ycell") else data.replace(b"\r\n", b"\n") for path, data in files.items()}
    generated = {
        "AIMD/CONTCAR": contcar,
        "AIMD/KPOINTS": "Gamma-centred mesh\n0\nGamma\n" + " ".join(map(str, mesh)) + "\n0 0 0\n",
        "AIMD/workflow_config.json": json.dumps(config, indent=2) + "\n",
        "AIMD/active_cluster.env": f"POTCAR_ROOT={potcar_root or cluster_env.POTCAR_PLACEHOLDER}\nPOTCAR_VARIANTS="
                                   + ",".join(f"{el}={labels[el]}" for el in elements) + "\n",
        "common/cluster_profiles.json": json.dumps({"schema_version": 1, "profiles": {PROFILE: profile}}, indent=2) + "\n",
        "environment.sh": (f"export SBATCH_MEM_PER_NODE={shlex.quote(memory)}  # memory for each Slurm job\n" if memory else "")
                          + f"module load {shlex.quote(module)}\n" + setup.replace("\r\n", "\n").strip() + "\n",
        "masgent_submit.sh": SUBMIT_SCRIPT,
        cluster_env.POTCAR_LABELS: "".join(f"{labels[el]}\n" for el in elements),
    }
    files.update({path: content.encode() for path, content in generated.items()})
    summary = {
        "formula": info["formula"], "elements": elements, "atoms": atoms, "temperatures": temperatures,
        "steps": steps, "picoseconds": round(steps * timestep / 1000, 3), "mobile": f"{mobile} ({mobile_charge:+d})",
        "resources": {"partition": partition, "nodes": nodes, "ntasks": ntasks, "walltime": walltime, "memory": memory,
                      "constraint": constraint},
        "potcars": [labels[el] for el in elements], "potcar_root": potcar_root, "vasp_module": module, "warnings": warnings, "sites": sites,
        "q_infinite": version_of(code),
        "preview": {"INCAR": incar, **{Path(path).name: generated[path] for path in (
            "AIMD/CONTCAR", "AIMD/KPOINTS", "AIMD/workflow_config.json", "environment.sh")}},
    }
    return name, remote_base, files, summary


PRELUDE = r"""#!/usr/bin/env bash
# Generated by Masgent. Run on the cluster login node: bash masgent_submit.sh
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
export Q_INFINITE_ROOT="$PWD"
[[ -d AIMD ]] && mkdir -p AIMD/runs  # submit_aimd.sh searches this folder, and a missing one stops it under set -e
if ! type module >/dev/null 2>&1; then source /etc/profile >/dev/null 2>&1; fi
""" + FIND_SLURM + r"""
find_slurm
source ./environment.sh
""" + cluster_env.FUNCTIONS + cluster_env.SUBMIT_STEPS + r"""

# A VASP module can bring an old Slurm client that the controller rejects. Links to the working commands
# then stay first in PATH, here and (through sbatch --export=ALL) in the jobs.
current=$(type -P sbatch)
if [[ -z $current ]] || ! slurm_works "${current%/*}"; then
    if [[ -z $slurm_bin ]]; then
        [[ -n $current ]] && slurm_tried+="  ${current%/*} (after the setup commands): $(sbatch --version 2>&1 | tail -n 1)"$'\n'
        printf 'Slurm commands tried:\n%s' "${slurm_tried:-  none found$'\n'}"
        echo "No Slurm command on this login node works with the cluster's scheduler. The submission log lists what was tried."
        exit 1
    fi
    export Q_INFINITE_SLURM_BIN="$PWD/slurm-bin"
    mkdir -p "$Q_INFINITE_SLURM_BIN"
    for name in sbatch srun squeue scontrol sacct scancel sinfo; do
        [[ -x $slurm_bin/$name ]] && ln -sfn "$slurm_bin/$name" "$Q_INFINITE_SLURM_BIN/$name"
    done
    export PATH="$Q_INFINITE_SLURM_BIN:$PATH"
    if [[ -n $slurm_conf ]]; then export SLURM_CONF="$slurm_conf"; else unset SLURM_CONF; fi
    if ! slurm_works "$Q_INFINITE_SLURM_BIN"; then
        # The module's library path also replaced Slurm's own libraries: drop those folders.
        kept=""
        IFS=: read -ra folders <<< "${LD_LIBRARY_PATH:-}"
        for folder in "${folders[@]}"; do
            compgen -G "$folder/libslurm*" >/dev/null || kept+="${kept:+:}$folder"
        done
        export LD_LIBRARY_PATH="$kept"
    fi
    if [[ -x $Q_INFINITE_SLURM_BIN/srun ]]; then
        # The jobs load the VASP module again and start VASP with the profile's launcher: name the working srun.
        python3 - "$Q_INFINITE_SLURM_BIN/srun" <<'PY' || exit 1
import json, sys
path = "common/cluster_profiles.json"
with open(path) as handle:
    data = json.load(handle)
for profile in data["profiles"].values():
    if profile.get("launcher") and profile["launcher"][0] == "srun":
        profile["launcher"][0] = sys.argv[1]
with open(path, "w") as handle:
    json.dump(data, handle, indent=2)
PY
    fi
    echo "Using $(sbatch --version 2>&1) from $slurm_bin instead of the Slurm loaded with the VASP module."
fi
"""


def submit_script(command):
    """The environment set-up every Masgent job script shares, then ``command``."""
    return PRELUDE + command + "\n"


SUBMIT_SCRIPT = submit_script("exec bash AIMD/AIMD.sh --cluster wpi")
NEB_SUBMIT_SCRIPT = submit_script("cd neb && exec bash neb_job.sh --cluster wpi")
NEB_TRANSPORT_SCRIPT = submit_script("cd neb && exec bash transport_job.sh --cluster wpi").replace(
    "bash masgent_submit.sh", "bash masgent_transport.sh")


class JobStore:
    """Jobs on disk: ``<workspace>/cluster_jobs/<id>/job.json`` and the ``bundle`` folder that is uploaded."""

    def __init__(self, root):
        self.root = Path(root) / "cluster_jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active = set()

    def create(self, name, remote_base, files, summary):
        self.prune_drafts()
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or summary.get("workflow", "aimd")
        job_id = f"{slug}-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        folder = self.root / job_id
        for path, data in files.items():
            target = folder / "bundle" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        job = {"id": job_id, "name": name, "status": "draft", "created": datetime.now().astimezone().isoformat(),
               "remote_base": remote_base, "workflow": summary.get("workflow", "aimd"), "summary": summary}
        self.save(job)
        return job

    def prune_drafts(self):
        limit = datetime.now().astimezone() - timedelta(days=1)
        for job in self.all():
            if job["status"] == "draft" and datetime.fromisoformat(job["created"]) < limit:
                shutil.rmtree(self.root / job["id"], ignore_errors=True)

    def save(self, job):
        with self.lock:
            path = self.root / job["id"] / "job.json"
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(job, indent=2), encoding="utf-8")
            temporary.replace(path)

    def update(self, job_id, **changes):
        with self.lock:
            job = self.get(job_id)
            if job:
                self.save({**job, **changes})

    def get(self, job_id):
        if not JOB_ID.fullmatch(job_id):
            return None
        with self.lock:
            try:
                job = read_json(self.root / job_id / "job.json")
            except (OSError, ValueError):
                return None
            if job["status"] == "submitting" and job_id not in self.active:
                job.update(status="unknown", message="Masgent stopped during this submission. Check squeue on the cluster "
                                                     "before submitting this job again.")
            return job

    def all(self):
        jobs = [self.get(path.parent.name) for path in self.root.glob("*/job.json")]
        return sorted(filter(None, jobs), key=lambda job: job["created"], reverse=True)

    def delete(self, job_id):
        with self.lock:
            if JOB_ID.fullmatch(job_id) and job_id not in self.active:
                remove_tree(self.root / job_id)

    def files(self, job_id):
        bundle = self.root / job_id / "bundle"
        return {path.relative_to(bundle).as_posix(): path for path in sorted(bundle.rglob("*")) if path.is_file()}


def is_executable(path):
    return path.endswith((".sh", ".slurm")) or posixpath.basename(path) in EXECUTABLE


# ----------------------------------------------------------------------- SSH
class CodeNeeded(Exception):
    """The cluster asked for a second factor that the user has not supplied."""


class Login(AuthStrategy):
    """Password login that also answers keyboard-interactive prompts, as PAM and Duo use."""

    def __init__(self, username, password, code):
        super().__init__(ssh_config=None)
        self.username, self.password, self.code, self.prompt = username, password, code, None

    def get_sources(self):
        login = self

        class Source(AuthSource):
            def authenticate(self, transport):
                try:
                    remaining = transport.auth_password(login.username, login.password, fallback=False)
                except paramiko.BadAuthenticationType as exc:
                    if "keyboard-interactive" not in exc.allowed_types:
                        raise
                    remaining = exc.allowed_types
                if "keyboard-interactive" in remaining:
                    remaining = transport.auth_interactive(login.username, login.answer)
                if not transport.is_authenticated():
                    raise paramiko.AuthenticationException(f"More authentication is required: {remaining}")
                return remaining

        yield Source(self.username)

    def answer(self, title, instructions, prompts):
        answers = []
        for prompt, _ in prompts:
            if "password" in prompt.lower():
                answers.append(self.password)
            elif self.code:
                answers.append(self.code)
            else:
                self.prompt = " ".join(filter(None, (instructions.strip(), prompt.strip())))[:400]
                raise CodeNeeded(self.prompt)
        return answers


class Connection:
    def __init__(self, client, username):
        self.client, self.username = client, username
        self.used, self.busy, self.closing = monotonic(), 0, False
        self.queue_lock, self.queue_read, self.queue_others = threading.Lock(), None, []

    @property
    def alive(self):
        transport = self.client.get_transport()
        return bool(transport and transport.is_active())


class Cluster:
    """Open SSH connections, keyed by a random token held in each browser's session cookie."""

    def __init__(self):
        self.host = os.environ.get("MASGENT_HPC_HOST", "turing.wpi.edu")
        self.port = int(os.environ.get("MASGENT_HPC_PORT", "22"))
        self.known_hosts = os.environ.get("MASGENT_HPC_KNOWN_HOSTS")
        self.connections, self.lock, self.attempts = {}, threading.RLock(), []

    def allow_attempt(self):
        with self.lock:
            now = monotonic()
            self.attempts = [when for when in self.attempts if now - when < 60]
            self.attempts.append(now)
            return len(self.attempts) <= 5  # wrong guesses could lock the user's cluster account

    def connect(self, username, password, code=""):
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        if self.known_hosts:
            client.load_system_host_keys(self.known_hosts)
        login = Login(username, password, code)
        try:
            # Unknown host keys are rejected, so a password never reaches an unverified server.
            client.connect(self.host, port=self.port, username=username, timeout=15, banner_timeout=20,
                           auth_timeout=90, auth_strategy=login)
        except Exception as exc:
            client.close()
            if login.prompt:
                raise CodeNeeded(login.prompt) from exc
            raise
        client.get_transport().set_keepalive(30)
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.connections[token] = Connection(client, username)
        return token

    def get(self, token):
        with self.lock:
            for key, item in list(self.connections.items()):
                if not item.busy and (not item.alive or monotonic() - item.used > IDLE_SECONDS):
                    self.connections.pop(key).client.close()
            item = self.connections.get(token)
            if item and item.alive and not item.closing:
                item.used = monotonic()
                return item
        return None

    def acquire(self, token):
        with self.lock:
            item = self.get(token)
            if item:
                item.busy += 1
            return item

    def release(self, item):
        with self.lock:
            item.busy -= 1
            item.used = monotonic()
            if item.closing and not item.busy:
                item.client.close()

    def disconnect(self, token):
        """Close now, or as soon as a running submission has finished."""
        with self.lock:
            item = self.connections.pop(token, None)
            if item:
                item.closing = True
                if not item.busy:
                    item.client.close()


def run_remote(client, command, timeout):
    """Run one command and return its exit status, or None when the outcome is not known."""
    _, stdout, _ = client.exec_command(command, timeout=60)
    deadline = monotonic() + timeout
    while not stdout.channel.exit_status_ready():
        if monotonic() > deadline or not client.get_transport().is_active():
            return None
        sleep(0.2)
    status = stdout.channel.recv_exit_status()
    return None if status < 0 else status


def list_remote_files(client, folder):
    """Every file under a job folder: path, size and modification time."""
    script = (f"cd {shlex.quote(folder)} || exit 3\nfind . -path ./slurm-bin -prune -o -type f -printf '%s\\t%T@\\t%P\\n' "
              f"| head -n {MAX_FILES + 1}")
    output = read_command(client, script, QUEUE_SECONDS, limit=8_000_000, what="list the job files")
    files = []
    for line in output.splitlines():
        size, mtime, path = (line.split("\t", 2) + ["", ""])[:3]
        if size.isdigit() and path:
            try:
                files.append({"path": path, "size": int(size), "modified": datetime.fromtimestamp(float(mtime)).astimezone().isoformat()})
            except ValueError:
                continue
    truncated = len(files) > MAX_FILES
    return {"folder": folder, "files": sorted(files[:MAX_FILES], key=lambda row: row["path"]), "truncated": truncated}


def read_command(client, script, timeout, limit=4_000_000, what="list the queue"):
    """Run a read-only script in a login shell and return what it printed."""
    _, stdout, _ = client.exec_command("bash -l -c " + shlex.quote(script) + " 2>/dev/null </dev/null", timeout=timeout)
    channel, deadline, parts, size = stdout.channel, monotonic() + timeout, [], 0
    try:
        while data := channel.recv(65536):
            parts.append(data)
            size += len(data)
            if size > limit or monotonic() > deadline:
                raise QueueError(f"The cluster took too long to {what}.")
    except TimeoutError as exc:
        raise QueueError(f"The cluster took too long to {what}.") from exc
    finally:
        channel.close()
    return b"".join(parts).decode("utf-8", "replace")


def refresh_queue(item, store):
    """Read the queue once, store the progress of this user's jobs and return their other Slurm jobs."""
    jobs = [job for job in store.all() if job["status"] in {"submitted", "unknown"} and job.get("remote_dir")
            and job.get("username") == item.username and (job.get("live") or {}).get("state") != "finished"][:MAX_WATCHED]
    marker = "@@" + secrets.token_hex(8)
    data = parse_probe(read_command(item.client, probe_script(marker, jobs), QUEUE_SECONDS), marker)
    for index, job in enumerate(jobs):
        if job.get("workflow") == "neb":
            store.update(job["id"], live=neb_live(job, index, data))
        elif job.get("array_job_id") or (index, "submission") in data["files"]:
            store.update(job["id"], live=job_live(job, index, data))
    known = {value for job in store.all() for value in job_ids(job)}
    return other_jobs(data, known)


def remote_folder(sftp, job):
    base = job["remote_base"]
    if base.startswith("~/"):
        base = posixpath.join(sftp.normalize("."), base[2:])
    return posixpath.join(base, job["id"])


def read_remote_text(sftp, path):
    try:
        with sftp.open(path) as handle:
            return handle.read(MAX_LOG * 4).decode("utf-8", "replace")
    except OSError:
        return ""


def slurm_number(text):
    match = re.search(r"\d+", text or "")
    return match[0] if match else None


def submission_ids(sftp, job, remote):
    """``(ids, complete)`` from the files the workflow's submit script writes."""
    if job.get("workflow") == "neb":
        ids = {key: slurm_number(read_remote_text(sftp, posixpath.join(remote, "neb", path)))
               for key, path in (("initial_job_id", "Initial/job.id"), ("final_job_id", "Final/job.id"),
                                 ("neb_job_id", "neb.job.id"))}
        ids = {key: value for key, value in ids.items() if value}
        return ids, bool(ids.get("neb_job_id"))
    try:
        record = json.loads(read_remote_text(sftp, posixpath.join(remote, "AIMD/submission.json")))
    except ValueError:
        record = {}
    ids = {key: str(record[key]) for key in ("array_job_id", "analysis_job_id") if record.get(key)}
    # "pending" is the script's placeholder between its two sbatch calls.
    return ids, ids.get("analysis_job_id", "pending") != "pending"


def submit_job(client, store, job):
    """Upload the bundle and run the submission script, recording each stage on the job."""
    def stage(**changes):
        job.update(changes)
        store.save(job)

    started = False
    try:
        with client.open_sftp() as sftp:
            remote = remote_folder(sftp, job)
            stage(message="Uploading files…", remote_dir=remote)
            files = store.files(job["id"])
            parents = sorted({posixpath.dirname(path) for path in files} - {""})
            folders = " ".join(shlex.quote(posixpath.join(remote, name)) for name in parents)
            if run_remote(client, f"mkdir -p {folders}", 60) != 0:
                stage(status="failed", message=f"Could not create {remote} on the cluster. Check the cluster folder.")
                return
            for path, source in files.items():
                target = posixpath.join(remote, path)
                sftp.put(str(source), target)
                sftp.chmod(target, 0o755 if is_executable(path) else 0o644)
            stage(message="Preparing the inputs and submitting to Slurm…")
            script = f"cd {shlex.quote(remote)} && bash ./masgent_submit.sh > submit.log 2>&1 < /dev/null"
            started = True
            status = run_remote(client, "bash -l -c " + shlex.quote(script), PREPARE_SECONDS)
            stage(log=read_remote_text(sftp, posixpath.join(remote, "submit.log"))[-MAX_LOG:])
            found = re.search(r"^Using the POTCAR library in (/\S+)$", job["log"], re.M)
            if found and not job["summary"].get("potcar_root"):
                stage(summary={**job["summary"], "potcar_root": found[1]})
            ids, complete = submission_ids(sftp, job, remote)
            ids["slurm_ids"] = [value for key, value in ids.items() if key.endswith("job_id")]
            if status is None:
                stage(status="unknown", message="Lost track of the submission. Check squeue on the cluster before trying again.", **ids)
            elif status == 0 and complete:
                stage(status="submitted", message="", submitted=datetime.now().astimezone().isoformat(), **ids)
            elif ids["slurm_ids"]:
                stage(status="unknown", message="Part of the job was submitted, but a later step failed. See the log.", **ids)
            else:
                last = next((line for line in reversed(job["log"].splitlines()) if line.strip()), "No output was written.")
                stage(status="failed", message=f"Nothing was submitted. {last[:500]}")
    except Exception as exc:  # a dropped connection can surface as many exception types
        detail = f"{type(exc).__name__}: {exc}"[:300]
        if started:
            stage(status="unknown", message=f"The connection failed after the submission started. Check squeue on the cluster before trying again. ({detail})")
        else:
            stage(status="failed", message=f"The upload failed and nothing was submitted. ({detail})")


def start_transport(client, store, job):
    """Submit the NEB job's frequency and transport stage. Returns an error message, or None."""
    remote = job["remote_dir"]
    script = f"cd {shlex.quote(remote)} && bash ./masgent_transport.sh > transport_submit.log 2>&1 < /dev/null"
    status = run_remote(client, "bash -l -c " + shlex.quote(script), PREPARE_SECONDS)
    with client.open_sftp() as sftp:
        log = read_remote_text(sftp, posixpath.join(remote, "transport_submit.log"))[-MAX_LOG:]
        transport = slurm_number(read_remote_text(sftp, posixpath.join(remote, "neb/HTST/transport.job.id")))
    store.update(job["id"], log=(job.get("log") or "") + "\n\n--- Frequency and transport stage ---\n" + log)
    if status == 0 and transport:
        return None
    last = next((line for line in reversed(log.splitlines()) if line.strip()), "No output was written.")
    return f"The frequency and transport stage was not submitted. {last[:400]}"


CANCEL_SCRIPT = r"""
cd "$1" || { echo "The job folder no longer exists on the cluster."; exit 3; }
ids=$2
for f in neb/Initial/job.id neb/Final/job.id neb/Bulk/job.id neb/neb.job.id neb/HTST/Initial/job.id neb/HTST/Saddle/job.id \
         neb/HTST/transport.job.id neb/Static/*/job.id neb/VacancyThermo/job.id; do
    [[ -s $f ]] && ids+=" $(tr -dc '0-9' < "$f")"
done
if [[ -r AIMD/submission.json ]]; then
    ids+=" $(grep -oE '"(array|analysis)_job_id": *"?[0-9]+' AIMD/submission.json | grep -oE '[0-9]+$' | tr '\n' ' ')"
fi
ids=$(tr ' ' '\n' <<< "$ids" | grep -E '^[0-9]+$' | sort -u | tr '\n' ' ')
[[ -n ${ids// } ]] || { echo "No Slurm job IDs were found for this job."; exit 4; }
if ! type module >/dev/null 2>&1; then source /etc/profile >/dev/null 2>&1; fi
""" + FIND_SLURM + r"""
find_slurm && { export PATH="$slurm_bin:$PATH"; [[ -n $slurm_conf ]] && export SLURM_CONF="$slurm_conf"; }
echo "Cancelling Slurm jobs: $ids"
scancel $ids 2>&1 | grep -v 'already completing or completed' | grep -vi 'invalid job id'
date -Is > masgent.cancelled
exit 0
"""


def prepare_cluster(cluster, token):
    """Start the background set-up of the Masgent Python environment, so the first job need not wait for it."""
    item = cluster.acquire(token)
    if not item:
        return
    try:
        with item.client.open_sftp() as sftp:
            home = sftp.normalize(".")
            folder = posixpath.join(home, ".masgent")
            try:
                sftp.mkdir(folder, 0o700)
            except OSError:
                pass  # it exists
            with sftp.open(posixpath.join(folder, "prepare.sh"), "w") as handle:
                handle.write(cluster_env.PREPARE)
        run_remote(item.client, cluster_env.prepare_command(), 30)
    except Exception:  # the status shows "unknown"; each job's submit script sets up the environment anyway
        pass
    finally:
        cluster.release(item)


def environment_status(client):
    """What the background preparation found: Python, VASP modules and POTCAR libraries."""
    with client.open_sftp() as sftp:
        folder = posixpath.join(sftp.normalize("."), ".masgent")
        status = read_remote_text(sftp, posixpath.join(folder, "status"))
        potcars = read_remote_text(sftp, posixpath.join(folder, "potcars"))
    return cluster_env.read_status(status, potcars)


def cancel_job(client, job):
    """Cancel every Slurm job of a submitted job. Returns ``(ok, output)``."""
    known = " ".join(job_ids(job))
    command = "bash -l -s -- " + shlex.quote(job["remote_dir"]) + " " + shlex.quote(known)
    stdin, stdout, _ = client.exec_command(command, timeout=120)
    stdin.write(CANCEL_SCRIPT)
    stdin.channel.shutdown_write()
    output = stdout.read(MAX_LOG).decode("utf-8", "replace")
    return stdout.channel.recv_exit_status() == 0, output.strip()


# -------------------------------------------------------------------- routes
def register_cluster(app, storage, load_structure):
    """Add the cluster routes. Returns a function that closes the current browser's connection."""
    store, cluster, workflow = JobStore(storage.root), Cluster(), Workflow(storage.root)
    threading.Thread(target=workflow.check, daemon=True, name="q-infinite-first-check").start()

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
        return data

    def find(job_id):
        job = store.get(job_id)
        if job is None:
            abort(404)
        return job

    def state():
        item = cluster.get(session.get("cluster"))
        return {"host": cluster.host, "connected": bool(item), "username": item.username if item else None}

    def disconnect():
        cluster.disconnect(session.pop("cluster", None))

    from cluster_neb import build_neb_job, describe_endpoints, neb_defaults  # it imports this module

    @app.get("/api/cluster")
    def cluster_state():
        try:
            defaults = cluster_defaults(workflow)
        except (QInfiniteError, OSError, ValueError, KeyError):
            defaults = {}  # workflow.info() says why
        return {**state(), "defaults": defaults, "workflow": workflow.info()}

    @app.get("/api/cluster/examples")
    def cluster_examples():
        """Which example figures this server can show (they come from the private Q_Infinite repository)."""
        try:
            found = [path for path in EXAMPLE_FILES if workflow.example(path)]
        except QInfiniteError as exc:
            return {"available": [], "error": str(exc)}
        return {"available": found, "error": None if found else "The example figures are not available on this server."}

    @app.get("/api/cluster/examples/<path:relative>")
    def cluster_example(relative):
        try:
            path = workflow.example(relative)
        except QInfiniteError:
            path = None
        if path is None:
            abort(404)
        response = send_file(path, mimetype=mimetypes.guess_type(path.name)[0] or "application/octet-stream", max_age=0)
        response.headers["X-Masgent-Cache"] = "private, max-age=86400"  # fixed figures: see protect_response
        return response

    @app.post("/api/cluster/connect")
    def cluster_connect():
        data = body()
        username, password, code = (data.get(key) or "" for key in ("username", "password", "code"))
        if not all(isinstance(value, str) and len(value) <= 500 for value in (username, password, code)):
            abort(400)
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", username) or not password:
            return {"error": "Enter your cluster username and password."}, 400
        if not cluster.allow_attempt():
            return {"error": "Too many attempts. Wait a minute so your cluster account is not locked."}, 429
        try:
            token = cluster.connect(username, password, code.strip())
        except CodeNeeded as exc:
            return {"error": "The cluster asked for a second step.", "prompt": str(exc)}, 400
        except paramiko.BadHostKeyException:
            return {"error": f"The identity of {cluster.host} has changed since this server last saw it. Do not continue "
                             "until you have confirmed the new host key with the cluster administrators."}, 502
        except paramiko.AuthenticationException:
            return {"error": "The cluster rejected this username or password."}, 400
        except paramiko.SSHException as exc:
            if "known_hosts" in str(exc):
                return {"error": f"This server has not verified {cluster.host} yet. Run “ssh {cluster.host}” once in a "
                                 "terminal on the Masgent server, accept the host key, then try again."}, 502
            return {"error": f"The SSH connection to {cluster.host} failed. Try again."}, 502
        except OSError:
            return {"error": f"Could not reach {cluster.host}. Connect to the campus network or VPN, then try again."}, 502
        disconnect()
        session["cluster"] = token
        threading.Thread(target=prepare_cluster, args=(cluster, token), daemon=True, name="cluster-prepare").start()
        return state()

    @app.get("/api/cluster/environment")
    def cluster_environment():
        item = cluster.acquire(session.get("cluster"))
        if not item:
            return {"state": "disconnected"}
        try:
            return environment_status(item.client)
        except Exception:  # a dropped connection can surface as many exception types
            return {"state": "unknown"}
        finally:
            cluster.release(item)

    @app.post("/api/cluster/disconnect")
    def cluster_disconnect():
        disconnect()
        return state()

    @app.post("/api/cluster/aimd/inspect")
    def aimd_inspect():
        structure, error = load_structure(body().get("structure"))
        if error:
            return error
        try:
            return describe_structure(structure, workflow)
        except FormError as exc:
            return {"error": str(exc)}, 503

    def listed_jobs(kind=None):
        keys = ("id", "name", "status", "message", "created", "submitted", "username", "array_job_id", "analysis_job_id",
                "slurm_ids", "live", "workflow", "remote_dir")
        return [{key: job.get(key) for key in keys} | {"workflow": job.get("workflow", "aimd")} for job in store.all()
                if job["status"] != "draft" and (kind is None or job.get("workflow", "aimd") == kind)]

    @app.get("/api/cluster/queue")
    def cluster_queue():
        """Live queue for a connected browser; otherwise the progress saved by the last refresh."""
        others, error = [], None
        item = cluster.acquire(session.get("cluster"))
        if item:
            try:
                with item.queue_lock:
                    if item.queue_read is None or monotonic() - item.queue_read > QUEUE_CACHE:
                        item.queue_others = refresh_queue(item, store)
                        item.queue_read = monotonic()
                    others = item.queue_others
            except QueueError as exc:
                error = str(exc)
            except (paramiko.SSHException, OSError, EOFError):
                error = f"The connection to {cluster.host} was interrupted. Refresh, or connect again."
            finally:
                cluster.release(item)
        return {**state(), "error": error, "items": listed_jobs(), "others": others}

    @app.get("/api/cluster/aimd/jobs")
    def aimd_jobs():
        return {"items": listed_jobs("aimd")}

    @app.get("/api/cluster/neb/jobs")
    def neb_jobs():
        return {"items": listed_jobs("neb")}

    @app.post("/api/cluster/aimd/jobs")
    def aimd_create():
        form = body()
        structure, error = load_structure(form.get("structure"))
        if error:
            return error
        try:
            return store.create(*build_job(form, structure, workflow)), 201
        except FormError as exc:
            return {"error": str(exc)}, 400

    def neb_structures(data):
        """The initial, final and optional perfect structures, or an error response."""
        found = []
        for key, label in (("initial", "initial"), ("final", "final"), ("bulk", "perfect")):
            if key == "bulk" and not data.get(key):
                found.append(None)
                continue
            structure, error = load_structure(data.get(key))
            if error:
                return None, ({"error": f"Choose or upload the {label} structure."}, 400)
            found.append(structure)
        return found, None

    @app.get("/api/cluster/neb")
    def neb_state():
        try:
            defaults = neb_defaults(workflow)
        except (QInfiniteError, OSError, ValueError, KeyError):
            defaults = {}
        return {**state(), "defaults": defaults, "workflow": workflow.info()}

    @app.post("/api/cluster/neb/inspect")
    def neb_inspect():
        structures, error = neb_structures(body())
        if error:
            return error
        try:
            return describe_endpoints(*structures, workflow)
        except FormError as exc:
            return {"error": str(exc)}, 503

    @app.post("/api/cluster/neb/jobs")
    def neb_create():
        form = body()
        structures, error = neb_structures(form)
        if error:
            return error
        try:
            return store.create(*build_neb_job(form, *structures, workflow)), 201
        except FormError as exc:
            return {"error": str(exc)}, 400

    @app.get("/api/cluster/jobs/<job_id>")
    @app.get("/api/cluster/aimd/jobs/<job_id>")
    def cluster_job(job_id):
        return find(job_id)

    @app.get("/api/cluster/jobs/<job_id>/archive")
    @app.get("/api/cluster/aimd/jobs/<job_id>/archive")
    def job_archive(job_id):
        find(job_id)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, source in store.files(job_id).items():
                entry = zipfile.ZipInfo(f"{job_id}/{path}")
                entry.create_system = 3  # Unix, so unzip restores the execute permission
                entry.external_attr = (0o755 if is_executable(path) else 0o644) << 16
                archive.writestr(entry, source.read_bytes(), zipfile.ZIP_DEFLATED)
        buffer.seek(0)
        return send_file(buffer, as_attachment=True, download_name=f"{job_id}.zip", mimetype="application/zip")

    @app.post("/api/cluster/jobs/<job_id>/submit")
    @app.post("/api/cluster/aimd/jobs/<job_id>/submit")
    def job_submit(job_id):
        with store.lock:
            job = find(job_id)
            if job["status"] not in {"draft", "failed"}:
                return {"error": "This job has already been sent to the cluster."}, 409
            item = cluster.acquire(session.get("cluster"))
            if item is None:
                return {"error": f"Connect to {cluster.host} first."}, 409
            store.active.add(job_id)
            job.update(status="submitting", message="Connecting…", log="", username=item.username)
            store.save(job)

        def work():
            try:
                submit_job(item.client, store, job)
            finally:
                item.queue_read = None  # show the new job on the next queue request
                store.active.discard(job_id)
                cluster.release(item)

        threading.Thread(target=work, name=f"submit-{job_id}", daemon=True).start()
        return store.get(job_id), 202

    @app.post("/api/cluster/jobs/<job_id>/delete")
    def job_delete(job_id):
        """Remove a job that never reached Slurm, with its uploaded folder when this browser is connected."""
        with store.lock:
            job = find(job_id)
            if job["status"] not in DELETABLE or job_ids(job) or job_id in store.active:
                return {"error": "Only a job that was never submitted to Slurm can be deleted."}, 409
            store.active.add(job_id)  # no submission can start while the folder is removed
        note = ""
        try:
            remote = job.get("remote_dir")
            if remote and posixpath.basename(remote) == job_id:
                item = cluster.acquire(session.get("cluster"))
                if item is None:
                    note = f"Its folder on {cluster.host} ({remote}) was kept, because this browser is not connected."
                else:
                    try:
                        if run_remote(item.client, "rm -rf -- " + shlex.quote(remote), 120) != 0:
                            note = f"Its folder on {cluster.host} ({remote}) could not be removed."
                    except (paramiko.SSHException, OSError, EOFError):
                        note = f"Its folder on {cluster.host} ({remote}) could not be removed: the connection failed."
                    finally:
                        cluster.release(item)
        finally:
            store.active.discard(job_id)
            store.delete(job_id)
        return {"deleted": job_id, "note": note}

    def connected_job(job_id, statuses):
        """``(job, connection)`` for an action that runs on the cluster; aborts with a JSON error otherwise."""
        job = find(job_id)
        if job["status"] == "cancelled" and "cancelled" not in statuses:
            abort(409, description="This job has already been cancelled.")
        if job["status"] not in statuses or not job.get("remote_dir"):
            abort(409, description="This job is not on the cluster.")
        item = cluster.acquire(session.get("cluster"))
        if item is None:
            abort(409, description=f"Connect to {cluster.host} first.")
        if job.get("username") and job["username"] != item.username:
            cluster.release(item)
            abort(409, description=f"This job was submitted by {job['username']}. Connect as that user.")
        return job, item

    @app.post("/api/cluster/jobs/<job_id>/cancel")
    def job_cancel(job_id):
        job, item = connected_job(job_id, {"submitted", "unknown"})
        try:
            ok, output = cancel_job(item.client, job)
        except (paramiko.SSHException, OSError, EOFError):
            return {"error": f"The connection to {cluster.host} failed. Check squeue before trying again."}, 502
        finally:
            item.queue_read = None
            cluster.release(item)
        if not ok:
            return {"error": output or "Slurm did not cancel the job."}, 502
        store.update(job_id, status="cancelled", cancelled=datetime.now().astimezone().isoformat(),
                     message=f"Cancelled. {output.splitlines()[0] if output else ''}".strip(),
                     log=(job.get("log") or "") + "\n\n--- Cancelled ---\n" + output)
        return store.get(job_id)

    @app.post("/api/cluster/jobs/<job_id>/transport")
    def job_transport(job_id):
        job, item = connected_job(job_id, {"submitted", "unknown"})
        if job.get("workflow") != "neb":
            cluster.release(item)
            return {"error": "Only NEB jobs have a transport stage."}, 409
        try:
            error = start_transport(item.client, store, job)
        except (paramiko.SSHException, OSError, EOFError):
            error = f"The connection to {cluster.host} failed. Check squeue before trying again."
        finally:
            item.queue_read = None
            cluster.release(item)
        return ({"error": error}, 502) if error else store.get(job_id)

    def remote_path(job, relative):
        if (not isinstance(relative, str) or not relative or len(relative) > 1000 or "\x00" in relative
                or "\\" in relative or relative.startswith("/")):
            abort(400)
        clean = posixpath.normpath(relative)
        if clean == ".." or clean.startswith("../"):
            abort(400)
        return posixpath.join(job["remote_dir"], clean)

    @app.get("/api/cluster/jobs/<job_id>/files")
    def job_files(job_id):
        job, item = connected_job(job_id, RESULT_STATUSES)
        try:
            return list_remote_files(item.client, job["remote_dir"])
        except QueueError as exc:
            return {"error": str(exc)}, 502
        except (paramiko.SSHException, OSError, EOFError):
            return {"error": f"The connection to {cluster.host} was interrupted."}, 502
        finally:
            cluster.release(item)

    @app.get("/api/cluster/jobs/<job_id>/file")
    def job_file(job_id):
        """One result file: shown in the page (``view=1``, text up to VIEW_BYTES) or downloaded."""
        job, item = connected_job(job_id, RESULT_STATUSES)
        path = remote_path(job, request.args.get("path"))
        view = request.args.get("view") == "1"
        try:
            sftp = item.client.open_sftp()
            handle = sftp.open(path)
            size = handle.stat().st_size
        except OSError:
            cluster.release(item)
            return {"error": "That file is not on the cluster any more."}, 404
        except (paramiko.SSHException, EOFError):
            cluster.release(item)
            return {"error": f"The connection to {cluster.host} was interrupted."}, 502
        name = posixpath.basename(path)
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if view and not kind.startswith("image/") and kind != "application/pdf":
            try:
                data = handle.read(VIEW_BYTES)
            finally:
                handle.close(), sftp.close(), cluster.release(item)
            if b"\x00" in data[:8192]:
                return {"error": "This is a binary file. Download it to open it."}, 415
            response = app.response_class(data, mimetype="text/plain")
            response.headers["X-Masgent-Truncated"] = "1" if size > len(data) else "0"
        else:
            def chunks():
                try:
                    while block := handle.read(1 << 18):
                        yield block
                finally:
                    handle.close(), sftp.close(), cluster.release(item)

            safe = kind if kind.startswith("image/") or kind == "application/pdf" else "application/octet-stream"
            response = app.response_class(stream_with_context(chunks()), mimetype=safe)
            response.headers["Content-Length"] = str(size)
            disposition = "inline" if view else "attachment"
            response.headers["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(name)}"
        response.headers["Content-Security-Policy"] = ("default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
                                                       "frame-ancestors 'none'; sandbox")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/api/cluster/jobs/<job_id>/results.tar.gz")
    def job_results(job_id):
        """Every file of the job folder in one archive, without the large VASP restart files unless ``all=1``."""
        job, item = connected_job(job_id, RESULT_STATUSES)
        skip = [] if request.args.get("all") == "1" else [f"--exclude={shlex.quote(name)}" for name in BIG_FILES]
        folder, base = posixpath.split(job["remote_dir"].rstrip("/"))
        command = f"tar -czf - -C {shlex.quote(folder)} {' '.join(skip)} --exclude=slurm-bin {shlex.quote(base)}"
        try:
            _, stdout, _ = item.client.exec_command(command, timeout=600)
        except (paramiko.SSHException, OSError, EOFError):
            cluster.release(item)
            return {"error": f"The connection to {cluster.host} was interrupted."}, 502

        def chunks():
            try:
                while block := stdout.channel.recv(1 << 18):
                    yield block
            finally:
                stdout.channel.close()
                cluster.release(item)

        suffix = "" if skip else "-all"
        response = app.response_class(stream_with_context(chunks()), mimetype="application/gzip")
        response.headers["Content-Disposition"] = f"attachment; filename={job_id}-results{suffix}.tar.gz"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.errorhandler(409)
    def conflict(error):
        if request.path.startswith("/api/cluster/"):
            return {"error": error.description}, 409
        return error

    return disconnect
