"""Create AIMD jobs from the web form and submit them to the Slurm cluster over SSH.

A job is a folder built from ``Q_Infinite``: the AIMD scripts, the shared ``common`` helpers they
import, and the inputs written from the form. Submitting uploads that folder and runs
``AIMD.sh --cluster wpi`` on the login node, which prepares the supercell and calls ``sbatch``.

Passwords are used once to open a connection and are never stored or logged. Each connection
belongs to the browser session that opened it, because the workspace password is shared.
"""
import io
import json
import os
import posixpath
import re
import secrets
import shlex
import shutil
import sys
import threading
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import paramiko
from flask import abort, request, send_file, session
from paramiko.auth_strategy import AuthSource, AuthStrategy

from cluster_queue import FIND_SLURM, QueueError, job_live, other_jobs, parse_probe, probe_script

Q_INFINITE = Path(__file__).resolve().parent.parent / "Q_Infinite"
PROFILE = "wpi"
AIMD_FILES = ("AIMD.sh", "submit_aimd.sh", "launch_vasp.sh", "run_segment.slurm", "analysis.slurm",
              "magnetic_screen.slurm", "select_magnetism.slurm", "ptcar_matpjct", "Ycell",
              "prepare_aimd.py", "merge_xdatcar.py", "adopt_orphan.py", "AIMD.py")
# Explicit list, so a private key stored under common/.secrets can never be packaged.
COMMON_FILES = ("__init__.py", "mp_credentials.py", "cluster_profile.py", "cluster_profile_cli.py", "potcar.py",
                "potcar_config.json", "vasp_audit.sh", "vasp.py", "vasp_provenance.py",
                "vasp_parameter_sets.json", "workflow_parameter_sets.json")
EXECUTABLE = {"Ycell", "ptcar_matpjct"}
JOB_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
IDLE_SECONDS = 30 * 60
PREPARE_SECONDS = 15 * 60
MAX_LOG = 60_000
QUEUE_SECONDS = 60  # time allowed for one queue request
QUEUE_CACHE = 10  # seconds one answer is reused, so many open tabs do not load the login node
MAX_WATCHED = 20


class FormError(ValueError):
    """A form value the user has to correct."""


# ------------------------------------------------------------------ the job
def workflow_modules():
    """The workflow's own modules, so the page applies the same rules as the cluster."""
    for path in (str(Q_INFINITE / "AIMD"), str(Q_INFINITE)):
        if path not in sys.path:
            sys.path.append(path)
    import prepare_aimd
    from common import potcar

    return prepare_aimd, potcar


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cluster_defaults():
    profile = read_json(Q_INFINITE / "common" / "cluster_profiles.json")["profiles"][PROFILE]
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


def describe_structure(structure):
    from pymatgen.core import Element

    _, potcar = workflow_modules()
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


def build_job(form, structure):
    """Validate the form and return ``(files, summary)`` for one AIMD job."""
    aimd, _ = workflow_modules()
    info = describe_structure(structure)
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
    potcar_root = text(form, "potcar_root", "POTCAR library folder", r"(?:~/|/)[\w./+-]{1,300}")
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

    config = read_json(Q_INFINITE / "AIMD" / "workflow_config.json")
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

    profile = read_json(Q_INFINITE / "common" / "cluster_profiles.json")["profiles"][PROFILE]
    resources = {"partition": partition, "nodes": nodes, "ntasks": ntasks, "time": walltime}
    resources.update({key: value for key, value in (("mem", memory), ("constraint", constraint)) if value})
    utility = profile["workflows"]["AIMD"]["resources"]["utility"]
    profile.update(vasp_module=module, potcar_root=potcar_root, account=account,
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

    files = {f"AIMD/{item}": (Q_INFINITE / "AIMD" / item).read_bytes() for item in AIMD_FILES}
    files.update({f"common/{item}": (Q_INFINITE / "common" / item).read_bytes() for item in COMMON_FILES})
    # A Windows checkout may hold CRLF line endings, which break bash on the cluster.
    files = {path: data if path.endswith("/Ycell") else data.replace(b"\r\n", b"\n") for path, data in files.items()}
    generated = {
        "AIMD/CONTCAR": contcar,
        "AIMD/KPOINTS": "Gamma-centred mesh\n0\nGamma\n" + " ".join(map(str, mesh)) + "\n0 0 0\n",
        "AIMD/workflow_config.json": json.dumps(config, indent=2) + "\n",
        "AIMD/active_cluster.env": f"POTCAR_ROOT={potcar_root}\nPOTCAR_VARIANTS="
                                   + ",".join(f"{el}={labels[el]}" for el in elements) + "\n",
        "common/cluster_profiles.json": json.dumps({"schema_version": 1, "profiles": {PROFILE: profile}}, indent=2) + "\n",
        "environment.sh": f"module load {shlex.quote(module)}\n" + setup.replace("\r\n", "\n").strip() + "\n",
        "masgent_submit.sh": SUBMIT_SCRIPT,
    }
    files.update({path: content.encode() for path, content in generated.items()})
    summary = {
        "formula": info["formula"], "elements": elements, "atoms": atoms, "temperatures": temperatures,
        "steps": steps, "picoseconds": round(steps * timestep / 1000, 3), "mobile": f"{mobile} ({mobile_charge:+d})",
        "resources": {"partition": partition, "nodes": nodes, "ntasks": ntasks, "walltime": walltime, "memory": memory,
                      "constraint": constraint},
        "potcars": [labels[el] for el in elements], "potcar_root": potcar_root, "warnings": warnings, "sites": sites,
        "preview": {"INCAR": incar, **{Path(path).name: generated[path] for path in (
            "AIMD/CONTCAR", "AIMD/KPOINTS", "AIMD/workflow_config.json", "environment.sh")}},
    }
    return name, remote_base, files, summary


SUBMIT_SCRIPT = r"""#!/usr/bin/env bash
# Generated by Masgent. Run on the cluster login node: bash masgent_submit.sh
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
export Q_INFINITE_ROOT="$PWD"
if ! type module >/dev/null 2>&1; then source /etc/profile >/dev/null 2>&1; fi
""" + FIND_SLURM + r"""
find_slurm
source ./environment.sh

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
    echo "Using $(sbatch --version 2>&1) from $slurm_bin instead of the Slurm loaded with the VASP module."
fi
exec bash AIMD/AIMD.sh --cluster wpi
"""


class JobStore:
    """Jobs on disk: ``<workspace>/cluster_jobs/<id>/job.json`` and the ``bundle`` folder that is uploaded."""

    def __init__(self, root):
        self.root = Path(root) / "cluster_jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active = set()

    def create(self, name, remote_base, files, summary):
        self.prune_drafts()
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "aimd"
        job_id = f"{slug}-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        folder = self.root / job_id
        for path, data in files.items():
            target = folder / "bundle" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        job = {"id": job_id, "name": name, "status": "draft", "created": datetime.now().astimezone().isoformat(),
               "remote_base": remote_base, "summary": summary}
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


def read_command(client, script, timeout, limit=4_000_000):
    """Run a read-only script in a login shell and return what it printed."""
    _, stdout, _ = client.exec_command("bash -l -c " + shlex.quote(script) + " 2>/dev/null </dev/null", timeout=timeout)
    channel, deadline, parts, size = stdout.channel, monotonic() + timeout, [], 0
    try:
        while data := channel.recv(65536):
            parts.append(data)
            size += len(data)
            if size > limit or monotonic() > deadline:
                raise QueueError("The cluster took too long to list the queue.")
    except TimeoutError as exc:
        raise QueueError("The cluster took too long to list the queue.") from exc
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
        if job.get("array_job_id") or (index, "submission") in data["files"]:
            store.update(job["id"], live=job_live(job, index, data))
    known = {str(value) for job in store.all() for source in (job, job.get("live") or {})
             for value in (source.get("array_job_id"), source.get("analysis_job_id")) if value}
    return other_jobs(data, known)


def submit_job(client, store, job):
    """Upload the bundle and run the submission script, recording each stage on the job."""
    def stage(**changes):
        job.update(changes)
        store.save(job)

    started = False
    try:
        with client.open_sftp() as sftp:
            base = job["remote_base"]
            if base.startswith("~/"):
                base = posixpath.join(sftp.normalize("."), base[2:])
            remote = posixpath.join(base, job["id"])
            stage(message="Uploading files…", remote_dir=remote)
            folders = " ".join(shlex.quote(posixpath.join(remote, name)) for name in ("AIMD", "common"))
            if run_remote(client, f"mkdir -p {folders}", 60) != 0:
                stage(status="failed", message=f"Could not create {remote} on the cluster. Check the cluster folder.")
                return
            for path, source in store.files(job["id"]).items():
                target = posixpath.join(remote, path)
                sftp.put(str(source), target)
                sftp.chmod(target, 0o755 if is_executable(path) else 0o644)
            stage(message="Preparing the supercell and submitting to Slurm…")
            script = f"cd {shlex.quote(remote)} && bash ./masgent_submit.sh > submit.log 2>&1 < /dev/null"
            started = True
            status = run_remote(client, "bash -l -c " + shlex.quote(script), PREPARE_SECONDS)

            def read_remote(name):
                try:
                    with sftp.open(posixpath.join(remote, name)) as handle:
                        return handle.read().decode("utf-8", "replace")
                except OSError:
                    return ""

            stage(log=read_remote("submit.log")[-MAX_LOG:])
            try:
                record = json.loads(read_remote("AIMD/submission.json"))
            except ValueError:
                record = {}
            ids = {key: record[key] for key in ("array_job_id", "analysis_job_id") if record.get(key)}
            # "pending" is the script's placeholder between its two sbatch calls.
            complete = ids.get("analysis_job_id", "pending") != "pending"
            if status is None:
                stage(status="unknown", message="Lost track of the submission. Check squeue on the cluster before trying again.", **ids)
            elif status == 0 and complete:
                stage(status="submitted", message="", submitted=datetime.now().astimezone().isoformat(), **ids)
            elif ids:
                stage(status="unknown", message="The AIMD job was submitted, but a later step failed. See the log.", **ids)
            else:
                last = next((line for line in reversed(job["log"].splitlines()) if line.strip()), "No output was written.")
                stage(status="failed", message=f"Nothing was submitted. {last[:500]}")
    except Exception as exc:  # a dropped connection can surface as many exception types
        detail = f"{type(exc).__name__}: {exc}"[:300]
        if started:
            stage(status="unknown", message=f"The connection failed after the submission started. Check squeue on the cluster before trying again. ({detail})")
        else:
            stage(status="failed", message=f"The upload failed and nothing was submitted. ({detail})")


# -------------------------------------------------------------------- routes
def register_cluster(app, storage, load_structure):
    """Add the cluster routes. Returns a function that closes the current browser's connection."""
    store, cluster = JobStore(storage.root), Cluster()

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

    @app.get("/api/cluster")
    def cluster_state():
        return {**state(), "defaults": cluster_defaults()}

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
        return state()

    @app.post("/api/cluster/disconnect")
    def cluster_disconnect():
        disconnect()
        return state()

    @app.post("/api/cluster/aimd/inspect")
    def aimd_inspect():
        structure, error = load_structure(body().get("structure"))
        return error or describe_structure(structure)

    def listed_jobs():
        keys = ("id", "name", "status", "message", "created", "submitted", "username", "array_job_id", "analysis_job_id", "live")
        return [{key: job.get(key) for key in keys} for job in store.all() if job["status"] != "draft"]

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
        return {"items": listed_jobs()}

    @app.post("/api/cluster/aimd/jobs")
    def aimd_create():
        form = body()
        structure, error = load_structure(form.get("structure"))
        if error:
            return error
        try:
            return store.create(*build_job(form, structure)), 201
        except FormError as exc:
            return {"error": str(exc)}, 400

    @app.get("/api/cluster/aimd/jobs/<job_id>")
    def aimd_job(job_id):
        return find(job_id)

    @app.get("/api/cluster/aimd/jobs/<job_id>/archive")
    def aimd_archive(job_id):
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

    @app.post("/api/cluster/aimd/jobs/<job_id>/submit")
    def aimd_submit(job_id):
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

    return disconnect
