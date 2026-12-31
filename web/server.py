"""Same-origin API for the Masgent React workspace."""
import base64
import csv
import hmac
from importlib.util import find_spec
import json
import math
import os
import re
import sys
from zipfile import BadZipFile
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit
from contextlib import ExitStack
from functools import partial
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, time

import requests

from flask import Flask, abort, jsonify, request, send_file, send_from_directory, session

WEB = Path(__file__).resolve().parent
sys.path[:0] = [str(WEB), str(WEB.parent / "streamlit_app")]

from cluster import register_cluster
from catalog_merge import CombinedSearch, Skipped, SourceError, make_record
from core import examples, parsers
from core.catalog import PAGES
from core.registry import form_fields, get_tool, validate
from core.runner import RunManager
from core.storage import Storage
from core.settings import get_secret, load_settings, mask, set_secret
from core.paths import UnsafePathError

MLP_TOOL = "run_simulation_using_mlps"
MLP_STEP_LIMIT = 2000
AIMD_TOOL = "generate_vasp_workflow_of_aimd"
CLUSTER_TOOLS = {AIMD_TOOL, "generate_vasp_workflow_of_neb"}
MLP_PACKAGES = {"CHGNet": "chgnet", "SevenNet": "sevenn", "Orb-v3": "orb_models", "MatterSim": "mattersim"}
TOOLS = (
    "convert_structure_format",
    "convert_poscar_coordinates",
    "generate_supercell_from_poscar",
    "generate_vasp_poscar_with_vacancy_defects",
    "generate_vasp_poscar_with_substitution_defects",
    "generate_vasp_poscar_with_interstitial_defects",
    "generate_surface_slab_from_poscar",
    "customize_vasp_kpoints_with_accuracy",
    "generate_interface_from_poscars",
    "generate_vasp_poscar",
    "generate_vasp_inputs_from_poscar:incar",
    "generate_vasp_inputs_from_poscar",
    "generate_vasp_workflow_of_convergence_tests",
    "generate_vasp_workflow_of_eos",
    "generate_vasp_workflow_of_elastic_constants",
    "generate_vasp_workflow_of_aimd",
    "generate_vasp_workflow_of_neb",
    "generate_vasp_workflow_of_dos_band",
    "analyze_vasp_workflow_of_convergence_tests",
    "analyze_vasp_workflow_of_eos",
    "analyze_vasp_workflow_of_elastic_constants",
    "analyze_vasp_workflow_of_aimd",
    "analyze_vasp_workflow_of_neb",
    "run_vasp_workflow_of_dos_band",
    "analyze_vasp_workflow_of_dos_band",
    "analyze_features_for_machine_learning",
    "reduce_dimensions_for_machine_learning",
    "generate_vasp_inputs_hpc_slurm_script",
    "generate_sqs_from_poscar",
    "augment_data_for_machine_learning",
    "design_model_for_machine_learning",
    "train_model_for_machine_learning",
    "retrain_model_for_machine_learning",
    "model_prediction_for_AlMgSiSc",
    "model_prediction_for_AlCoCrFeNi",
)
# Optional Python packages that individual tools need, keyed by the catalog's ``needs`` names.
OPTIONAL_PACKAGES = {"torch": ("torch", "PyTorch"), "icet": ("icet", "icet"), "optuna": ("optuna", "Optuna")}
EXAMPLE_FOLDER = "Masgent example outputs"
ACTIVE_STATUSES = {"queued", "running"}
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,120}")


_vasp_engine_cache = {"time": 0.0, "reason": None}


def local_vasp_reason():
    """Why the local VASP engine (Docker image) cannot run jobs, or '' when it can. Cached for a minute."""
    import shutil
    import subprocess

    if monotonic() - _vasp_engine_cache["time"] < 60 and _vasp_engine_cache["reason"] is not None:
        return _vasp_engine_cache["reason"]
    image = os.environ.get("MASGENT_VASP_IMAGE", "masgent-vasp-py:6.2.1")
    if not shutil.which("docker"):
        reason = "No local VASP engine: Docker is not installed. Run RUN_ME.sh on your cluster instead."
    else:
        try:
            probe = subprocess.run(["docker", "image", "inspect", image], capture_output=True, text=True, timeout=20,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if probe.returncode == 0:
                reason = ""
            elif "daemon" in probe.stderr.lower() or "pipe" in probe.stderr.lower():
                reason = "Docker is not running. Start Docker Desktop to run VASP locally."
            else:
                reason = f"The local VASP image {image} is not built on this machine. Run RUN_ME.sh on your cluster instead."
        except (OSError, subprocess.TimeoutExpired):
            reason = "Docker is not responding. Start Docker Desktop to run VASP locally."
    _vasp_engine_cache.update(time=monotonic(), reason=reason)
    return reason


def cluster_options():
    options = json.loads(os.environ.get("MASGENT_WEB_CLUSTER_OPTIONS", "null"))
    if options is None:
        return [{"name": "WPI Turing", "url": "https://ondemand.turing.wpi.edu/",
                 "portal_only": True}]
    if not isinstance(options, list):
        raise ValueError("MASGENT_WEB_CLUSTER_OPTIONS must be a JSON array.")
    for option in options:
        if (not isinstance(option, dict) or not isinstance(option.get("name"), str)
                or not option["name"].strip() or not isinstance(option.get("url"), str)
                or not isinstance(option.get("portal_only", False), bool)):
            raise ValueError("Each cluster needs a name, HTTPS URL, and optional portal_only flag.")
        url = urlsplit(option["url"])
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.fragment or any(ord(c) <= 32 or c == "\\" for c in option["url"])):
            raise ValueError("Cluster launch URLs must use HTTPS and contain no credentials or fragment.")
    return [{k: option[k] for k in ("name", "url", "portal_only") if k in option}
            for option in options]


Q_REV = "ce5360e82f1f3f7228bb749f0c2265d8c52544cf"
Q_RESULTS = [
    {
        "title": "Temperature and EOS",
        "label": "FeNi FCC",
        "x": "T",
        "y": "Fele_3.55",
        "description": "Compare electronic free energy across temperatures. The electronic table is separate from the FeNi plots.",
        "files": [
            "EOS_temperature/F_S_E_ele_1.csv",
            "EOS_temperature/examples/FeNi_FCC/EOS_temperature.png",
            "EOS_temperature/examples/FeNi_FCC/Thermal_properties.png",
            "EOS_temperature/examples/FeNi_FCC/Elastic_constants.png"
        ]
    },
    {
        "title": "Point defects",
        "label": "LaFeO₃ at 0 K",
        "x": "transition_level_above_VBM_eV",
        "y": "formation_energy_eV",
        "description": "Inspect charge transitions relative to the valence band maximum.",
        "files": [
            "Point_defect/examples/LaFeO3/0K/transition_levels.csv",
            "Point_defect/examples/LaFeO3/0K/defect_formation_energy.png",
            "Point_defect/examples/LaFeO3/0K/chemical_potential_region_2d.png"
        ]
    },
    {
        "title": "Reaction stability",
        "label": "Alloy oxidation",
        "x": "temperature_K",
        "y": "poisoning_driving_force_kJ",
        "description": "Compare oxygen reaction driving forces. These thermodynamic results are provisional.",
        "files": [
            "Reaction_stability/results/HEA_oxidation/HEA_oxidation_resistance.json",
            "Reaction_stability/results/HEA_oxidation/HEA_oxidation_resistance.png",
            "Reaction_stability/results/HEA_oxidation/phase_selection_probability_FeCrCoNi_O2_air.png"
        ]
    },
    {
        "title": "SQS quality",
        "label": "CeHfSnTiZr oxide",
        "x": "size",
        "y": "rmse",
        "description": "Compare correlation errors across candidate cells. Lower RMSE means a closer statistical match.",
        "files": [
            "SQS/examples/CeHfSnTiZr_O/sqs_quality_report.csv",
            "SQS/examples/CeHfSnTiZr_O/plots/candidate_comparison.png",
            "SQS/examples/CeHfSnTiZr_O/plots/mc_convergence.png",
            "SQS/examples/CeHfSnTiZr_O/plots/structure.png"
        ]
    },
    {
        "title": "Surface adsorption",
        "label": "O on FeCoCrNi (111)",
        "x": "theta",
        "y": "E_ads_avg_eV",
        "description": "Compare adsorption energy at different surface coverages.",
        "files": [
            "Surface/examples/FeCoCrNi_FCC_111_O/data/coverage_energies.csv",
            "Surface/examples/FeCoCrNi_FCC_111_O/figures/coverage.png",
            "Surface/examples/FeCoCrNi_FCC_111_O/figures/cdd_slice.png",
            "Surface/examples/FeCoCrNi_FCC_111_O/figures/screening.png"
        ]
    },
    {
        "title": "Battery voltage",
        "label": "LiCoO₂ · r²SCAN",
        "x": "x_to",
        "y": "voltage_V",
        "description": "Inspect voltage over lithium insertion intervals.",
        "files": [
            "Voltage_battery/examples/LiCoO2_r2scan/results/voltage_steps.csv",
            "Voltage_battery/examples/LiCoO2_r2scan/results/voltage_profile.png",
            "Voltage_battery/examples/LiCoO2_r2scan/results/voltage_capacity.png",
            "Voltage_battery/examples/LiCoO2_r2scan/results/convex_hull.png"
        ]
    },
    {
        "title": "Interface adhesion",
        "label": "Al / MgAl₂Cu",
        "x": "gap_A",
        "y": "work_of_adhesion_J_m2",
        "description": "Compare work of adhesion across candidate interface spacings.",
        "files": [
            "interface/examples/Al_MgAl2Cu/data/adhesion_results_final.csv",
            "interface/examples/Al_MgAl2Cu/figures/B1_gamma_surface.png",
            "interface/examples/Al_MgAl2Cu/figures/B7_interlayer_relaxation.png"
        ]
    }
]

def q_series(spec, text):
    import io
    text = text.lstrip("\ufeff")
    if spec["files"][0].endswith(".json"):
        groups = [(str(r["name"]), r["temperature_profile"]) for r in json.loads(text)]
    else:
        groups = [("Results", csv.DictReader(io.StringIO(text)))]
    series = []
    count = 0
    for name, rows in groups:
        points = []
        for row in rows:
            count += 1
            if count > 5000:
                raise ValueError()
            try:
                x, y = float(row[spec["x"]]), float(row[spec["y"]])
            except (ValueError, TypeError):
                continue
            if math.isfinite(x) and math.isfinite(y):
                label = row.get("candidate") or row.get("defect_name") or row.get("run") or row.get("x_from") or ""
                points.append([x, y, label])
        if points:
            series.append({"name": name, "points": sorted(points, key=lambda p: p[0])})
    if not series:
        raise ValueError()
    return {"series": series, "skipped": count - sum(len(s["points"]) for s in series)}


def calculate_series(index, values):
    if not isinstance(values, list) or len(values) != [3,3,2,2,4,4,3][index]:
        raise ValueError()
    if not all(type(v) in (float,int) and abs(v) <= 1e10 for v in values):
        raise ValueError()
    a,b,*rest = values
    c = rest[0] if rest else 0
    if index in (1,6) and c <= 0 and index != 3:
        raise ValueError()
    if index == 0:
        if a <= 0 or b <= 0: raise ValueError()
        return [[a*r, c + b*a*(r-1)**2/(2*160.2176634)] for r in [0.9+i/100 for i in range(21)]]
    if index == 1:
        if int(b) != b: raise ValueError()
        return [[c*i/20,a+b*c*i/20] for i in range(21)]
    if index == 2:
        return [[t,a-t*b/1000] for t in range(300,1501,50)]
    if index == 3:
        if not (0 <= a <= 1 and -1 <= b <= 1): raise ValueError()
        return [[i/20,abs((2*i/20-1)**2-b)] for i in range(21)] + [[a,abs((2*a-1)**2-b)]]
    if index == 4:
        n = values[3]
        if n < 1 or int(n) != n: raise ValueError()
        return [[n,(a-b)/n-c]]
    if index == 5:
        x = values[3]
        if x <= 0: raise ValueError()
        return [[x,-(b-a-x*c)/x]]
    return [[c,(a-b)*16.02176634/c]]


def static_script(poscar, elements, scan):
    if not elements or any(not re.fullmatch("[A-Z][a-z]?", e) for e in elements):
        raise ValueError("Invalid element label")
    return r"""#!/bin/bash -l
#SBATCH -J MASGent_PBE
#SBATCH -p short
#SBATCH --constraint=6767P|6254|EPYC-9654|H100|H200|V100|L40S
#SBATCH -N 1
#SBATCH -n 4
#SBATCH -t 00:30:00
set -eo pipefail
umask 077
runner=$(command -v srun)
module load vasp/6.2.1_yzhong/intel
root="${VASP_PP_PATH:-$HOME/PBE54}"
mkdir "pbe-$SLURM_JOB_ID"
cd "pbe-$SLURM_JOB_ID"
echo @DATA@ | base64 -d > input
for el in @LABELS@; do
  file="$root/$el/POTCAR"
  test -r "$file" && head -1 "$file" | grep -q PAW_PBE || { echo "Missing PBE potential for $el"; exit 1; }
  cat "$file" >> POTCAR
done
echo volume_A3,energy_eV > energies.csv
for ratio in @RATIOS@; do
  mkdir "$ratio"
  cd "$ratio"
  ln -s ../POTCAR .
  awk -v r="$ratio" 'NR==2 {$0=sprintf("%.14f",r^(1/3))} {print}' ../input > POSCAR
  cat > INCAR <<'PARAM'
PREC = Accurate
ENCUT = 520
EDIFF = 1E-6
NELM = 100
ISMEAR = 0
SIGMA = 0.05
KSPACING = 0.3
KGAMMA = .TRUE.
NSW = 0
LCHARG = .FALSE.
LWAVE = .FALSE.
PARAM
  "$runner" --mpi=pmi2 vasp_std > vasp.out
  grep -qi 'aborting loop because EDIFF is reached' OUTCAR || { echo "Check electronic convergence"; exit 2; }
  awk '/volume of cell :/{v=$NF} /energy  without entropy/{e=$NF} END {if(!v || e=="")exit 3; print v "," e}' OUTCAR >> ../energies.csv
  cd ..
done
cat energies.csv
""".replace("@DATA@", base64.b64encode(poscar.encode()).decode()).replace(
        "@LABELS@", " ".join(elements)).replace("@RATIOS@", "0.94 0.97 1 1.03 1.06" if scan else "1")


def screen_cell(structure):
    from ase.calculators.emt import EMT
    from pymatgen.io.ase import AseAtomsAdaptor
    import numpy as np
    atoms = AseAtomsAdaptor.get_atoms(structure)
    if not set(atoms.get_chemical_symbols()) <= set("Al Cu Ag Au Ni Pd Pt".split()):
        return {"reason": "EMT supports Al, Cu, Ag, Au, Ni, Pd and Pt here."}
    if len(atoms) > 64 or atoms.get_volume()/len(atoms) < 4 or min(atoms.cell.lengths()) < 2:
        return {"reason": "Use up to 64 sites, at least 4 Å³ per atom and lattice lengths of 2 Å or more."}
    if min(atoms.get_volume()/np.linalg.norm(np.cross(atoms.cell[i-1],atoms.cell[i-2])) for i in range(3)) < 1.5:
        return {"reason": "Cell too narrow for screening."}
    if len(atoms)>1 and min(atoms.get_all_distances(mic=True)[np.triu_indices(len(atoms),1)]) < 1:
        return {"reason": "Check overlapping sites."}
    points = []
    for ratio in (0.94,0.97,1.,1.03,1.06):
        trial = atoms.copy()
        trial.set_cell(atoms.cell * ratio**(1/3), scale_atoms=True)
        trial.calc = EMT()
        energy = float(trial.get_potential_energy())
        if not math.isfinite(energy): raise ValueError()
        points.append([float(trial.get_volume()),energy])
    return {"points":points}


def create_app():
    password = os.environ.get("MASGENT_WEB_PASSWORD", "")
    secret = os.environ.get("MASGENT_WEB_SESSION_KEY", "")
    upstream_auth = os.environ.get("MASGENT_WEB_AUTH") == "remote-user"
    cluster_name = os.environ.get("MASGENT_WEB_CLUSTER_NAME", "").strip()
    clusters = cluster_options()
    device = os.environ.get("MASGENT_WEB_DEVICE", "cpu")
    if device not in {"cpu", "auto"}:
        raise ValueError("MASGENT_WEB_DEVICE must be cpu or auto.")
    if not upstream_auth and (len(password) < 20 or len(secret) < 32 or password == secret):
        raise RuntimeError("Set a shared password of at least 20 characters and a separate 32-character session key.")

    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_NAME="masgent_web",
        SESSION_COOKIE_SECURE=os.environ.get("MASGENT_WEB_LOCAL_HTTP") != "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
    )
    data_root = Path(os.environ.get("MASGENT_WEB_DATA", "masgent_projects/web"))
    username = None
    if upstream_auth:
        if not cluster_name or not os.geteuid() or "MASGENT_WEB_DATA" not in os.environ:
            raise RuntimeError("Upstream authentication requires a named cluster, non-root user and private data directory.")
        import pwd  # Unix-only; institution-hosted mode runs on the cluster's Linux nodes.
        username = pwd.getpwuid(os.geteuid()).pw_name
        data_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        stat = data_root.stat()
        if stat.st_uid != os.geteuid() or stat.st_mode & 0o077:
            raise RuntimeError("The workspace data directory must be owned by the current user and private.")
    storage = Storage(data_root)
    # Keys pasted in the UI live in <data folder>/.env, which persists with the runs and is writable in Docker.
    os.environ.setdefault("MASGENT_UI_CONFIG_DIR", str(storage.root))
    manager = RunManager(storage, max_concurrent=1, warm_spares=0)
    examples_list = [name for name in examples.STRUCTURES if examples.structure_path(name)]
    model_options = [name for name, package in MLP_PACKAGES.items() if find_spec("torch") and find_spec(package)]
    fields_by_tool = {tool: [f for f in form_fields(tool) if f.name != "input_format"]
                      for tool in (*TOOLS, MLP_TOOL)}

    def unavailable_reason(tool):
        ui, _ = get_tool(tool)
        if tool == MLP_TOOL and not model_options:
            return "No ML-potential engine is installed. Deploy the Masgent server with CPU PyTorch and CHGNet enabled."
        if tool == "run_vasp_workflow_of_dos_band":
            reason = local_vasp_reason()
            if reason:
                return reason
        if tool == "generate_vasp_poscar" and not get_secret("MP_API_KEY"):
            return "Add your Materials Project API key to enable this tool."
        missing = [label for need, (package, label) in OPTIONAL_PACKAGES.items()
                   if need in ui.needs and not find_spec(package)]
        if missing:
            return f"Install {' and '.join(missing)} on the server to enable this tool."
        if "PSP" in ui.needs:
            psp_dir = load_settings().psp_dir or os.environ.get("PMG_VASP_PSP_DIR")
            if not psp_dir or not Path(psp_dir).is_dir():
                return "This workflow requires a licensed VASP pseudopotential library configured on the host."
        return None

    def page_locked(tool):
        """AIMD and NEB stay open without local POTCARs: their pages can also submit to the cluster, which has its own."""
        return None if tool in CLUSTER_TOOLS else unavailable_reason(tool)

    def field_options(field):
        if field.ui.kind == "csv":
            return [name for name in examples.ML_FILES if name.endswith(("compositions)", "properties)")) and examples.ml_path(name)]
        if field.ui.kind == "file":
            suffixes = tuple("." + ext for ext in (field.ui.extensions or []))
            return [name for name in examples.ML_FILES
                    if examples.ml_path(name) and examples.ml_path(name).name.endswith(suffixes)]
        if field.ui.kind == "folder":
            return [EXAMPLE_FOLDER] if field.ui.folder_kind and examples.analysis_example(field.ui.folder_kind) else None
        if field.name == "mlps_type":
            return model_options
        if field.name == "vasp_input_sets":
            return ["MPMetalRelaxSet", "MPRelaxSet", "MPStaticSet", "MPNonSCFBandSet", "MPNonSCFDOSSet", "MPMDSet"]
        return field.ui.options or field.spec.literal_options

    def field_bounds(tool, field):
        if tool == "generate_interface_from_poscars" and field.name in {"min_area", "max_area"}:
            return 0, 500
        if tool == MLP_TOOL and field.name in {"max_steps", "md_steps"}:
            return 1, MLP_STEP_LIMIT
        if tool == MLP_TOOL and field.name == "temperature":
            return 1, field.ui.max
        return field.ui.min, field.ui.max

    def field_default(field):
        if field.name == "mlps_type" and model_options and field.default() not in model_options:
            return model_options[0]
        return field.default()
    attempt_lock = Lock()
    key_lock = Lock()
    key_attempts = []
    submit_lock = Lock()
    failures = []

    def authenticated():
        if upstream_auth:
            return request.environ.get("REMOTE_USER") == username
        return bool(session.get("authenticated"))

    @app.before_request
    def require_session():
        if upstream_auth and not authenticated():
            abort(401)
        if request.method == "POST" and request.headers.get("X-Masgent-Request") != "1":
            abort(403)
        if request.path.startswith("/api/") and request.path != "/api/session":
            if not authenticated():
                abort(401)

    @app.after_request
    def protect_response(response):
        # Everything is private and changes, except figures a route marks as fixed (still only for this browser).
        response.headers["Cache-Control"] = response.headers.pop("X-Masgent-Cache", None) or "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # A route may set a stricter policy (cluster result files are served sandboxed).
        response.headers.setdefault("Content-Security-Policy",
                                    "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    lifetime = app.config["PERMANENT_SESSION_LIFETIME"]

    @app.get("/api/session")
    def session_status():
        connection = {"upstream_auth": upstream_auth, "cluster_name": cluster_name, "clusters": clusters}
        if not authenticated():
            return {"authenticated": False, **connection}
        if upstream_auth:
            return {"authenticated": True, "signed_in_at": None, "expires_at": None,
                    "access": "Institution sign-in (" + username + ")", "workspace": storage.root.name or "web",
                    "version": masgent_version(), **connection}
        signed_in = session.get("signed_in_at")
        return {"authenticated": True, "signed_in_at": signed_in,
                "expires_at": signed_in + int(lifetime.total_seconds()) if signed_in else None,
                "access": "Shared workspace password", "workspace": storage.root.name or "web",
                "version": masgent_version(), **connection}

    @app.post("/api/session")
    def sign_in():
        if upstream_auth:
            abort(405)
        supplied = (request.get_json(silent=True) or {})
        supplied = supplied.get("password") if isinstance(supplied, dict) else None
        if not isinstance(supplied, str):
            abort(400)
        with attempt_lock:
            now = monotonic()
            failures[:] = [when for when in failures if now - when < 60]
            if len(failures) >= 10:
                return {"error": "Too many attempts. Try again in a minute."}, 429
            if not hmac.compare_digest(supplied.encode(), password.encode()):
                failures.append(now)
                return {"error": "Incorrect password."}, 401
        session.clear()
        session.permanent = True
        session["authenticated"] = True
        session["signed_in_at"] = int(time())
        return {"authenticated": True}

    @app.post("/api/logout")
    def sign_out():
        if upstream_auth:
            abort(405)
        close_cluster_connection()
        with sync_lock:
            channels.pop(session.get("result_channel"), None)
        session.clear()
        return {"authenticated": False}

    # A browser owns one temporary channel. Its separate upload key grants no read access.
    import secrets
    channels = {}
    sync_lock = Lock()

    def prune_sync():
        for key in list(channels):
            if channels[key]["expires"] <= monotonic():
                del channels[key]

    @app.post("/api/turing/pair")
    def pair_results():
        with sync_lock:
            prune_sync()
            channels.pop(session.pop("result_channel", None), None)
            if request.get_json().get("stop"):
                return {}
            if len(channels) >= 16:
                abort(429)
            key = session["result_channel"] = secrets.token_hex(24)
            token = secrets.token_hex(24)
            channels[key] = dict(token=token, expires=monotonic()+3600, files={}, revision=0)
            return {"token": token}

    @app.post("/api/turing/link")
    def link_worker():
        token = str((request.get_json() or {}).get("key","")).strip()
        if not re.fullmatch("[a-f0-9]{48}",token):
            return {"error":"Enter the active worker pairing key."},400
        with sync_lock:
            prune_sync()
            if session.get("result_channel") in channels:
                return {"error":"End the current Turing session before pairing a new one."},409
            if len(channels)>=16 or any(v["token"]==token for v in channels.values()):
                abort(409)
            key=session["result_channel"]=secrets.token_hex(24)
            channels[key]=dict(token=token,expires=monotonic()+3600,files={},revision=0,
                               worker="waiting",last=0,task=None)
        return {"paired":True}

    @app.post("/api/turing/sqs")
    def run_sqs():
        preset=(request.get_json() or {}).get("preset")
        if preset not in ("short","standard"):
            abort(400)
        with sync_lock:
            prune_sync()
            item=channels.get(session.get("result_channel"),{})
            if item.get("material") or item.get("worker")!="ready" or monotonic()-item["last"]>45:
                return {"error":"No available worker. Check the Turing session."},409
            item.update(task=preset,worker="queued")
        return {"accepted":True}

    @app.post("/turing-sqs-worker")
    def sqs_worker():
        token=request.headers.get("X-Result-Key","")
        status=(request.get_json() or {}).get("status")
        if status not in ("ready","running","complete","failed"):
            abort(400)
        with sync_lock:
            prune_sync()
            item=next((v for v in channels.values() if "worker" in v and v["token"]==token),None)
            if not item or item.get("material"):
                return {"paired":False}
            item["last"]=monotonic()
            if status=="ready" and item["worker"]=="queued":
                task=item["task"]
                item.update(task=None,worker="running")
                return {"paired":True,"task":task}
            if item["worker"]=="waiting" and status=="ready":
                item["worker"]="ready"
            if item["worker"]=="running" and status in ("complete","failed"):
                item["worker"]=status
            return {"paired":True}

    @app.post("/turing-output")
    def receive_result():
        token = request.headers.get("X-Result-Key", "")
        with sync_lock:
            prune_sync()
            item = next((v for v in channels.values() if v["token"] == token), None)
            if not item:
                abort(403)
        upload = request.files.get("file")
        name = upload.filename if upload else ""
        if not re.fullmatch(r"(?i)(?!.*POTCAR)(?:OSZICAR(?:\.\d+)?|[\w .+-]{1,120}\.(?:csv|tsv|json|png|jpe?g|webp|txt|log|out))", name):
            abort(400)
        data = upload.read(10000001)
        if not data:
            abort(400)
        with sync_lock:
            files = item["files"]
            if (len(files) >= (120 if item.get("material") else 25) and name not in files) or len(data)>10000000 or sum(
                    len(blob) for channel in channels.values() for blob in channel["files"].values()
                    ) + len(data) - len(files.get(name,b"")) > 64000000:
                abort(413)
            if files.get(name) != data:
                files[name] = data
                item["revision"] += 1
        return "Received\n"

    @app.get("/api/turing/results")
    def synced_results():
        with sync_lock:
            prune_sync()
            item = channels.get(session.get("result_channel"))
            if not item:
                return {"active": False}
            name = request.args.get("name")
            if name is None:
                return dict(active=True, names=list(item["files"]), revision=item["revision"],
                            material=item.get('material',False),native=item.get('native',False),draft=item.get('draft'),kind=item.get('kind'),run=item.get('run'),report=item.get('report',''),
                            checked=item.get('checked',False),started=item.get('started',False),
                            worker=item.get("worker"),online=monotonic()-item.get("last",-100)<45,
                            remaining=int(item["expires"]-monotonic()))
            if name not in item["files"]:
                abort(404)
            return app.response_class(item["files"][name], mimetype="application/octet-stream",
                                      headers={"Content-Disposition":"attachment"})

    def preset_value(field, value):
        """Translate catalog preset references into the values the web form offers."""
        if isinstance(value, str):
            prefix, _, name = value.partition(":")
            if prefix in {"example", "example_ml"}:
                return name
            if prefix == "example_folder":
                return EXAMPLE_FOLDER
        return value

    def tool_presets(tool, fields):
        ui, _ = get_tool(tool)
        names = {f.name: f for f in fields}
        presets = []
        for title, values in (ui.presets or {}).items():
            converted = {key: preset_value(names[key], value) for key, value in values.items() if key in names}
            if any((names[k].ui.kind == "structure" and v not in examples_list)
                   or (names[k].ui.kind in {"folder", "csv", "file"} and v not in (field_options(names[k]) or []))
                   or (k == "mlps_type" and v not in model_options) for k, v in converted.items()):
                continue
            presets.append({"name": title, "values": converted})
        return presets

    @app.post("/api/q-calculate/<int:index>")
    def q_calculate(index):
        if index >= len(Q_RESULTS):
            abort(404)
        data = request.get_json()
        if not isinstance(data, dict): abort(400)
        try:
            points = calculate_series(index, data.get("values"))
            if not all(math.isfinite(x) and math.isfinite(y) for x,y in points): raise ValueError()
            return {"points": sorted(points)}
        except (ValueError, ArithmeticError, TypeError):
            return {"error":"Check the units, ranges and positive denominators in the inputs."},400

    @app.post("/api/cell-energy")
    def cell_energy():
        from pymatgen.io.vasp import Poscar
        data = request.get_json()
        if not isinstance(data,dict) or not isinstance(data.get("filename"),str) or not isinstance(data.get("upload"),str):
            abort(400)
        structure,error = load_structure(data)
        if error: return error
        if not structure.is_ordered or len(structure)>128 or structure.volume <= 0:
            return {"error":"Use an ordered periodic cell of up to 128 sites."},400
        try:
            if data.get("mode") == "emt":
                return screen_cell(structure)
            if data.get("mode") not in ("static","scan"): abort(400)
            pos = Poscar(structure.get_sorted_structure())
            return {"script": static_script(pos.get_str(direct=True), pos.site_symbols, data["mode"]=="scan")}
        except (ValueError,ArithmeticError,RuntimeError,KeyError):
            return {"error":"Check the crystal geometry and element labels."},422

    @app.post("/api/q-cell")
    def q_cell():
        data = request.get_json()
        if not isinstance(data, dict) or not isinstance(data.get("upload"), str): abort(400)
        structure, error = load_structure(data)
        if error: return error
        import numpy as np
        a,b,_ = structure.lattice.matrix
        return {"formula":structure.composition.formula, "volume":float(structure.volume),
                "area":float(np.linalg.norm(np.cross(a,b))), "sites":len(structure),
                "fractions":structure.composition.fractional_composition.get_el_amt_dict()}

    def q_examples_enabled():
        return os.environ.get("MASGENT_Q_EXAMPLES_AUTHORIZED", "1") == "1" and bool(os.environ.get("MASGENT_Q_INFINITE_TOKEN"))

    # Only published example visuals are served. Never proxy arbitrary repository paths.
    from functools import lru_cache
    figure_rev = "e1ae9be56aa73e4e1ceb4c60d5628cdbe0cd9882"
    figure_modules = ("AIMD","DOS_Band","EOS_temperature","Point_defect","Reaction_stability",
                      "SQS","Surface","Voltage_battery","interface","neb")
    figure_root = "https://api.github.com/repos/Songgy25/Q_Infinite/"

    def figure_fetch(endpoint, accept):
        res = requests.get(figure_root + endpoint, timeout=18, allow_redirects=False,
                           headers={"Authorization":"Bearer "+os.environ["MASGENT_Q_INFINITE_TOKEN"],
                                    "Accept":accept})
        if res.status_code != 200:
            raise ValueError()
        return res

    @lru_cache(maxsize=1)
    def figure_index():
        tree = figure_fetch("git/trees/"+figure_rev+"?recursive=1","application/vnd.github+json").json()
        if tree.get("truncated"):
            raise ValueError()
        return [(figure_modules.index(p.split("/")[0]),p,obj["sha"])
                for obj in tree["tree"] if obj["type"]=="blob" and obj["size"]<=3000000
                and (p:=obj["path"]).split("/")[0] in figure_modules
                and p.endswith((".png",".gif",".svg")) and not p.endswith("/workflow.png")]

    @lru_cache(maxsize=12)
    def figure_content(sha):
        return figure_fetch("git/blobs/"+sha,"application/vnd.github.raw+json").content

    # Editable numeric fields only. Files, commands, accounts and paths stay under cluster control.
    limits={
     'vasp.encut':(100,1500),'vasp.ediff':(1e-10,.01),'vasp.ediffg':(-1,-1e-5),
     'vasp.kpoint_spacing':(.03,1),'vasp.sigma':(.001,1),'vasp.dipole_correction':None,
     'slab.min_vacuum_size':(5,60),'slab.carry_cells_per_facet':(1,10),
     'sqs_cells.n_steps':(100,1000000),'sqs_cells.seed':(1,2147483647),
     'adsorption.height':(.3,8),'adsorption.min_adsorbate_distance':(.3,10),
     'adsorption.relax_top_n':(1,50),'adsorption.gas_box_size':(8,40),
     'constraints.freeze_bottom_thickness_A':(0,30),'coverage.max_n':(1,100),
     'coverage.min_OO_distance_A':(.3,20),'thickness.extra_steps':(1,12),
     'thickness.auto_after_collect':None,'thickness.static':None,
     'matching.max_hkl':(1,5),'matching.min_slab_thickness':(2,30),'matching.vacuum':(5,60),
     'matching.max_area':(10,1000),'matching.max_inplane_strain':(.001,.15),
     'matching.max_angle_misfit_deg':(.01,10),'matching.max_base_interfaces':(1,20),
     'matching.vector_misfit_tolerance':(.001,.2),'matching.angle_tolerance_deg':(.01,15),
     'variants.gaps':(.5,10),'variants.registry_grid':(1,12),'variants.max_variants_per_match':(1,128),
     'variants.dedup_equivalent':None,'constraints.freeze_bulk_center_thickness_A':(0,30),
     'controller.top_per_match':(1,32),'controller.parallel_absolute':None,
     'controller.chgdiff':None,'controller.dense_dos':None,'dense_dos.kpoint_spacing':(.02,1),
     'dense_dos.nedos':(301,30001),'controller.max_retries':(0,5)}
    adsorbates="H O O_ox O2 OH OOH H2O CO CO2 COOH CHO N NH NH2 NH3 CrO3 CrO2(OH)2 S SH SO2 SO3".split()
    def defaults(cfg):
        return {key:cfg[g][f] for key in limits for g,f in [key.split('.')] if f in cfg.get(g,{})}
    def validate_material(cfg,settings):
        valid=defaults(cfg)
        if not isinstance(settings,dict) or set(settings)-valid.keys():raise ValueError("Unknown settings. Reset the form.")
        for key,value in settings.items():
            bounds=limits[key]
            if bounds is None:
                if type(value)!=bool:raise ValueError(key)
                continue
            original=valid[key]
            if isinstance(original,list):
                if not isinstance(value,list) or not 1<=len(value)<=8 or (key!='variants.gaps' and len(value)!=len(original)):raise ValueError(key)
                items=value
            else:items=[value]
            for x in items:
                if type(x) not in (int,float) or not bounds[0]<=x<=bounds[1]:raise ValueError(key)
                if all(type(b)==int for b in bounds) and key not in ('vasp.encut','slab.min_vacuum_size','matching.min_slab_thickness','matching.vacuum','matching.max_area','adsorption.gas_box_size','constraints.freeze_bottom_thickness_A','constraints.freeze_bulk_center_thickness_A') and type(x)!=int:raise ValueError(key)
        return {**valid,**settings}
    @lru_cache(maxsize=2)
    def material_defaults(kind):
        file="Surface/workflow_config.json.template" if kind=="Surface" else "interface/workflow_config.json"
        return json.loads(figure_fetch("contents/"+file+"?ref="+figure_rev,"application/vnd.github.raw+json").content)

    @app.get('/api/material-defaults/<kind>')
    def workflow_settings(kind):
        if kind not in ('Surface','interface') or not q_examples_enabled():abort(404)
        try:
            cfg=material_defaults(kind)
            return dict(values=defaults(cfg),adsorbates=adsorbates if kind=='Surface' else [],
                        bounds=limits,version=figure_rev,defaultAds=cfg.get('adsorption',{}).get('adsorbates',[''])[0])
        except (requests.RequestException,ValueError):
            return {"error":"Cannot load the workflow defaults."},503

    # Only drafts created in this signed browser session can enter its worker.
    @app.after_request
    def remember_cluster_draft(response):
        if response.status_code == 201 and request.path in ('/api/cluster/aimd/jobs','/api/cluster/neb/jobs'):
            session['worker_drafts'] = (session.get('worker_drafts', []) + [response.get_json()['id']])[-12:]
        return response

    @app.post('/api/worker-draft')
    def worker_draft():
        from cluster import JobStore
        data=request.get_json()
        jid=data.get('id')
        if not isinstance(jid,str) or jid not in session.get('worker_drafts',[]):
            return {'error':'Create a new draft in this signed-in browser before pairing it.'},403
        draft=JobStore(storage.root).get(jid)
        if not draft or draft['status']!='draft':
            return {'error':'Only an unsubmitted draft can be prepared.'},409
        kind=draft['workflow']
        if kind not in ('aimd','neb'):abort(400)
        summary=draft['summary']
        if summary.get('potcar_root') or summary.get('vasp_module')!='vasp/6.2.1_yzhong/intel':
            return {'error':'Use the default WPI VASP module and leave the potential folder blank.'},400
        preview=summary['preview']
        fields=('CONTCAR','KPOINTS','workflow_config.json') if kind=='aimd' else ('POSCAR_ini','POSCAR_fin','POSCAR_bulk','neb_config.json')
        payload={k:preview[k] for k in fields if k in preview}
        if sum(map(len,payload.values()))>600000:abort(413)
        with sync_lock:
            prune_sync()
            c=channels.get(session.get('result_channel'),{})
            if not c.get('native') or not c.get('material') or c['worker']!='ready' or monotonic()-c['last']>45:
                return {'error':'Pair an updated AIMD/NEB worker first.'},409
            if c['files'] and not data.get('replace'):
                return {'error':'Download session files before switching runs.'},409
            run=secrets.token_hex(12)
            task=dict(action='preflight',kind=kind,run=run,inputs=payload,resources=summary['resources'],
                      labels=dict(zip(summary['elements'],summary['potcars'])),draft=jid)
            c.update(kind=kind,run=run,task=task,worker='queued',checked=False,started=False,
                     revision=c['revision']+1,files={},report='',draft=jid)
            return {'run':run}

    stage_options={'aimd':[], 'neb':[],
        'Surface':'migration screen promote coverage coverage_static coverage_analysis electronic charge charge_analysis thickness figures'.split(),
        'interface':['postprocess','figures']}
    @app.post('/api/material-action')
    def material_action():
        req=request.get_json()
        with sync_lock:
            prune_sync()
            c=channels.get(session.get('result_channel'),{})
            if not c.get('material') or monotonic()-c['last']>60 or c['worker']!='ready':
                return {"error":"Pair an available materials worker first."},409
            action=req.get('action')
            kind=c.get('kind')
            if req.get('kind') in ('aimd','neb') and not c.get('native'):abort(409)
            if action=='attach':
                if req.get('kind') in ('aimd','neb') and c.get('files') and not req.get('replace'):abort(409)
                c.update(draft=None,report='')
                if not re.fullmatch(r'[a-f0-9]{24}',str(req.get('id',''))) or req.get('kind') not in stage_options:abort(400)
                c.update(kind=req['kind'],run=req['id'],checked=False,started=False,files={},revision=c['revision']+1)
            elif req.get('kind')!=kind or req.get('run')!=c.get('run'):abort(409)
            elif action not in ['status','collect']:
                if not kind or action not in ['start','resume']+stage_options[kind] or req.get('run')!=c.get('run') or req.get('approve') is not True:abort(409)
                if action=='start':
                    if not c.get('checked') or c.get('started'):abort(409)
                    c['started']=True
                elif not c.get('started'):abort(409)
            if not c.get('run'):abort(409)
            c.update(worker='queued',task=dict(action=action,run=c['run'],kind=c['kind']))
        return {"accepted":True}

    @app.post('/material-worker')
    def material_poll():
        token=request.headers.get("X-Result-Key","")
        body=request.get_json()
        with sync_lock:
            prune_sync()
            c=next((v for v in channels.values() if "worker" in v and v["token"]==token),None)
            if not c:return {"paired":False}
            if not c.get('material'):
                if c['worker']!='waiting':abort(409)
                c.update(material=True,worker='ready',native=body.get('native')==1)
            c['last']=monotonic()
            if body.get('done') and c['worker']=='running' and c.get('run')==body.get('run'):
                c.update(worker='ready',report=str(body.get('report',''))[-12000:],
                         checked=body.get('checked') is True,started=body.get('started') is True)
            if c['worker']=='queued' and body.get('idle') is True:
                c['worker']='running'
                return dict(paired=True,task=c.pop('task'))
            return {"paired":True}
    @app.post("/api/material-review/<kind>")
    def material_review(kind):
        from pymatgen.io.vasp import Poscar
        import io,zipfile
        data=request.get_json()
        if kind not in ("Surface","interface") or not isinstance(data,dict):abort(400)
        names=["bulk"] if kind=="Surface" else ["lower","upper"]
        inputs=data.get("inputs")
        if not isinstance(inputs,list) or len(inputs)!=len(names):abort(400)
        structures={}
        details=[]
        for role,value in zip(names,inputs):
            if not isinstance(value,dict) or not isinstance(value.get("upload"),str) or not isinstance(value.get("filename"),str):abort(400)
            crystal,error=load_structure(value)
            if error:return error
            if not crystal.is_ordered or not 1<=len(crystal)<=128 or not math.isfinite(crystal.volume) or crystal.volume<=0:
                return {"error":"Use a finite ordered periodic cell with 1–128 sites."},422
            structures[role]=Poscar(crystal.get_sorted_structure(),comment=role).get_str(direct=True)
            details.append(dict(role=role,formula=crystal.composition.reduced_formula,sites=len(crystal),
                                volume=round(crystal.volume,3),elements=sorted(e.symbol for e in crystal.composition.elements)))
        ads=data.get("adsorbate") if kind=="Surface" else None
        if kind=="Surface" and ads not in adsorbates:abort(400)
        if not q_examples_enabled():abort(503)
        try: settings=validate_material(material_defaults(kind),data.get('settings',{}))
        except ValueError as exc:return {"error":"Invalid setting: "+str(exc)},400
        except requests.RequestException:return {"error":"Preset unavailable."},503
        magnet=data.get('magnet','auto')
        if magnet not in ('auto','fm','afm','nm'):abort(400)
        cell=data.get('cell')
        if cell is not None:
            if kind!='Surface' or not isinstance(cell,list) or len(cell)!=6 or not any(cell[:3]) or not all(type(v)==int and (-5<=v<=5 if i<3 else 1<=v<=12) for i,v in enumerate(cell)):
                return {"error":"Specify a nonzero facet and three positive repeats."},400
        settings['vasp.magnetic_order']=magnet
        plan=dict(module=kind,settings=settings,cell=cell,version=figure_rev,structures=details,adsorbate=ads,cluster="wpi",
                  stages=(["Bulk and facet checks","SQS slabs and clean surfaces","Migration review","Screening","Relaxation and static energies","Coverage, electronic structure and charge density","Thickness convergence"] if kind=="Surface" else
                  ["Lattice matching and strain","Registry screening","Relaxation and adhesion","Absolute interface energies","Charge density and projected DOS"]),
                  status="Input review only. No Slurm submission.")
        if data.get('preflight') is True:
            with sync_lock:
                prune_sync()
                c=channels.get(session.get('result_channel'),{})
                if not c.get('material') or c['worker']!='ready' or monotonic()-c['last']>60:
                    return {"error":"Pair a materials worker before preflight."},409
                run=secrets.token_hex(12)
                c.update(run=run,kind=kind,worker='queued',task=dict(action='preflight',kind=kind,run=run,
                         structures=structures,plan=plan),started=False,checked=False,report='',files={},revision=c['revision']+1)
                plan['run']=run
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
            for role,content in structures.items():z.writestr('input/'+role+'.vasp',content)
            z.writestr('review.json',json.dumps(plan,indent=2))
        return dict(plan=plan,archive=base64.b64encode(buf.getvalue()).decode())

    plot_lock=Lock()
    plot_assets={"Surface/examples/FeCoCrNi_FCC_111_O/data/adsorption_energies.csv":"1b4d734b03bb0e402efc7544770b592535e8ce96","Surface/examples/FeCoCrNi_FCC_111_O/data/coverage_energies.csv":"2366e6e4646ed63adf238ebbe070719f1bfd07f7","Surface/examples/FeCoCrNi_FCC_111_O/data/coverage_manifest.csv":"ea5b42791b5c9b17063e4311825c14c87fb2684d","Surface/examples/FeCoCrNi_FCC_111_O/data/coverage_structure.csv":"9ba8ffce5ab53b0edf9329f68d1bd58e60c0df44","Surface/examples/FeCoCrNi_FCC_111_O/data/electronic_structure.csv":"f9ad06c45e7e0a42f0acfe1c36f5e54862314fe7","Surface/examples/FeCoCrNi_FCC_111_O/data/electronic_structure_adsorbate.csv":"f75f4794524ffec56b92af53143b49c05c521f46","Surface/examples/FeCoCrNi_FCC_111_O/data/migration_results.csv":"9bc7d53354bf7f7960092569d7b34c339dadfbf5","Surface/examples/FeCoCrNi_FCC_111_O/data/screen_energies.csv":"18046e9c048797052602554088a505a7bbeedcd6","Surface/examples/FeCoCrNi_FCC_111_O/data/surface_energies.csv":"c1fe38511d7df69aab32b5b4e4f61514df3f1b01","Surface/examples/FeCoCrNi_FCC_111_O/data/thickness_convergence.csv":"4fff34ede4c90ebba4c6abd3200b73738bbf247d","Surface/examples/MoNbTaVW_BCC_110_O/data/adsorption_energies.csv":"a6f997822eeae3235fb335e7952210670c7c4ebf","Surface/examples/MoNbTaVW_BCC_110_O/data/coverage_energies.csv":"45158054969a57ff7a9b528f2a2379f53790a412","Surface/examples/MoNbTaVW_BCC_110_O/data/electronic_structure.csv":"a6509a56c01ef0f59587f40af173bcd1f55fc7bd","Surface/examples/MoNbTaVW_BCC_110_O/data/electronic_structure_adsorbate.csv":"aaf431fe1e500fd04dd8bcafc54a80eeb4af5906","Surface/examples/MoNbTaVW_BCC_110_O/data/migration_results.csv":"6637a5f73f6a6b34b90ed52e56597d94caf16ed6","Surface/examples/MoNbTaVW_BCC_110_O/data/screen_energies.csv":"0e7479e30f28377b4214585f4053f231cebe30d7","Surface/examples/MoNbTaVW_BCC_110_O/data/surface_energies.csv":"eecd6dd3cad30d31b01328553cf57d794c7bd59a","Surface/examples/MoNbTaVW_BCC_110_O/data/thickness_convergence.csv":"29ed3bd0657c4166370af968258712006d87147e","Surface/plot_coverage.py":"6449d36161796ab3796b7d356b19d8f7b12ec266","Surface/plot_electronic.py":"97ee0b7b561ba2ef3b9038c8826803f9ec12fca5","Surface/plot_palette.py":"78f6cd90956ed41a38b8dddbf552bcf379840223","interface/examples/Al_MgAl2Cu/figures/B1_gamma_surface.csv":"66b98aeb44d33092a2c093918d8a468e52f44e27","interface/examples/Al_MgAl2Cu/figures/B7_interlayer_relaxation.csv":"99a359d65dfe51894a1943fdc44d439c1a13a16b","interface/examples/Al_MgAl2Cu/figures/B8_charge_density_difference_candidate_00003.csv":"7387cd7e67742e670b9fe05176abf11e20f4b7e8","interface/examples/Al_MgAl2Cu/figures/B9_interface_pdos_candidate_00003.csv":"dd7a4c383efc8eea97ffd766d4e8edafbc5ff6ae","interface/examples/Al_MgO/B1_gamma_surface.csv":"bcbc2204895e1f16a69481b1314126526bc9e3e9","interface/examples/Al_MgO/B7_interlayer_relaxation.csv":"54e4ba0c159c0af09a33ff16cd54949bae28f92b","interface/examples/Al_MgO/B8_charge_density_difference_candidate_00007.csv":"fb95145f168d271cb20908c037685301418a4325","interface/examples/Al_MgO/B9_interface_pdos_candidate_00007.csv":"f0251f212d1083bd878808432b1f4a9ed8885e86","interface/plot_results.py":"9808f8c568ad90b917053bc96cf721b33d5918f3"}
    plot_runner="from pathlib import Path\nimport pandas as pd\nimport numpy as np\nimport matplotlib.pyplot as plt\nimport sys, json\nroot=Path.cwd()\nsys.path.insert(0,str(root))\nsrc=root/'calculations'\nout=root/'generated'\nout.mkdir()\nerrors=[]\ndef attempt(label,fn):\n    try: fn()\n    except (Exception,SystemExit) as exc:\n        errors.append(label+' · check the required columns and converged rows')\n    finally: plt.close('all')\ndef read(name):\n    return pd.read_csv(src/name,nrows=50000)\ndef registry():\n    import plot_results as interface\n    interface.mpl.rcParams['savefig.dpi']=175\n    if (src/'B1_gamma_surface.csv').exists():\n        df=read('B1_gamma_surface.csv')\n        screen=df.rename(columns={'screen_W_ad_J_m2':interface.W_COL})\n        final=df.rename(columns={'final_W_ad_J_m2':interface.W_COL})\n    else:\n        screen=read('adhesion_results_screen.csv')\n        if 'termination' not in screen:screen['termination']=screen.apply(interface._termination_label,axis=1)\n        final=read('adhesion_results_final.csv') if (src/'adhesion_results_final.csv').exists() else pd.DataFrame()\n    if len(screen)>1500 or screen.groupby(['base_match','termination']).ngroups>12 or not screen[interface.W_COL].notna().any():raise ValueError()\n    for col in ['flip_lower','flip_upper']:\n        if col not in screen:screen[col]=''\n    interface.fig_b1_gamma_surface({'screen':screen,'final':final},out)\ndef native(name):\n    mod=__import__('plot_'+name)\n    mod.draw(mod.load(),out/(name+'.png'))\ndef chart(file,title,x,ys,group=None):\n    df=read(file)\n    if 'status' in df and (df.status=='converged').any():df=df[df.status=='converged']\n    if file.startswith('B7_'):df['Displacement_A']=df.z_final_A-df.z_initial_A\n    if file.startswith('B9_'):ys=list(df.columns[1:13])\n    if x=='Row':df[x]=np.arange(1,len(df)+1)\n    ys=[y for y in ys if y in df and pd.to_numeric(df[y],errors='coerce').notna().any()]\n    if not ys:raise ValueError()\n    fig,axes=plt.subplots(len(ys),1,figsize=(8,2.7*len(ys)+.7),squeeze=False,layout='tight')\n    groups=list(df.groupby(group)) if group and group in df else [('',df)]\n    if len(groups)>30:raise ValueError()\n    fig.suptitle(title,fontsize=14)\n    for ax,y in zip(axes[:,0],ys):\n        for label,g in groups:\n            d=g[[x,y]].apply(pd.to_numeric,errors='coerce').replace([np.inf,-np.inf],np.nan).dropna().sort_values(x)\n            if len(d):ax.plot(d[x],d[y],'.' if x in ['Row','lateral_A'] else ('-' if len(d)>100 else 'o-'),label=str(label),lw=1.4)\n        if not ax.lines:raise ValueError()\n        ax.set_xlabel(x.replace('_',' '));ax.set_ylabel(y.replace('_',' '),fontsize=8)\n        ax.grid(alpha=.22)\n        if 1<len(groups)<=10:ax.legend(fontsize=8)\n    fig.savefig(out/(Path(file).stem+'.png'),dpi=125)\n    from PIL import Image\n    with Image.open(out/(Path(file).stem+'.png')) as im:im.convert('RGB').save(out/(Path(file).stem+'.pdf'),resolution=125)\nif (src/'B1_gamma_surface.csv').exists() or (src/'adhesion_results_screen.csv').exists():attempt('Registry',registry)\nfor file,name in [('coverage_energies.csv','coverage'),('electronic_structure.csv','electronic')]:\n    if (src/file).exists():attempt(name,lambda:native(name))\nspecs=[\n('B7_interlayer','Interlayer relaxation','z_initial_A',['Displacement_A'],'slab'),\n('B8_charge','Charge density difference','z_A',['drho_e_per_A3','cum_charge_e'],None),\n('B9_interface','Projected density of states','E_minus_Ef_eV',[],None),\n('screen_energies','Site screening','Row',['E_ads_screen_eV'],'site_type'),\n('adsorption_energies','Adsorption energies','Row',['E_ads_eV'],'slab'),\n('coverage_structure','Coverage and geometry','theta',['ads_height_A','d12_A','nn_mean_A'],None),\n('migration_results','Migration and coordination','lateral_A',['cn','site_offset_A'],'slab'),\n('surface_energies','Surface energies','Row',['E_surf_eV_per_A2'],None),\n('thickness_convergence','Slab thickness convergence','n_planes',['E_ads_eV','top_interlayer_A','dE_ads_vs_thinner_meV'],'stage')]\nfor prefix,*rest in specs:\n    for p in sorted(src.glob(prefix+'*.csv')):\n        attempt(p.stem,lambda:chart(p.name,*rest))\n(root/'notes.json').write_text(json.dumps(errors))\n"
    @app.post('/api/material-panels/<int:case>')
    def material_panels(case):
        import subprocess
        if case>3 or not q_examples_enabled():
            return {"error":"Plotting resources unavailable."},503
        folder=('FeCoCrNi_FCC_111_O','MoNbTaVW_BCC_110_O','Al_MgAl2Cu','Al_MgO')[case]
        base='Surface/' if case<2 else 'interface/'
        body=request.get_json()
        if not isinstance(body,dict):abort(400)
        supplied=body.get('tables')
        if supplied is not None and (not isinstance(supplied,dict) or not supplied or len(supplied)>24):abort(400)
        if not plot_lock.acquire(blocking=False):return {"error":"Another plot is rendering. Please retry shortly."},429
        try:
            with TemporaryDirectory() as tmp:
                root=Path(tmp)
                calc=root/'calculations'
                calc.mkdir()
                for path,sha in plot_assets.items():
                    if not path.startswith(base):continue
                    if path.endswith('.py'):
                        (root/Path(path).name).write_bytes(figure_content(sha))
                    elif supplied is None and path.startswith(base+'examples/'+folder+'/'):
                        (calc/Path(path).name).write_bytes(figure_content(sha))
                if supplied is not None:
                    surface=r'(?:coverage_energies|coverage_manifest|electronic_structure(?:_adsorbate)?|migration_results|screen_energies|adsorption_energies|thickness_convergence|surface_energies|coverage_structure)'
                    interface=r'(?:B1_gamma_surface|B7_interlayer_relaxation|B8_charge_density_difference_candidate_[0-9]+|B9_interface_pdos_candidate_[0-9]+|adhesion_results_(?:screen|final))'
                    for name,data in supplied.items():
                        if not re.fullmatch((surface if case<2 else interface)+r'\.csv',name) or not isinstance(data,str) or len(data)>3000000:abort(400)
                        (calc/name).write_text(data,encoding='utf-8')
                env=dict(HOME=tmp,MPLBACKEND='Agg',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',PATH=os.defpath)
                result=subprocess.run([sys.executable,'-I','-c',plot_runner],cwd=tmp,env=env,
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=205)
                if result.returncode:return {"error":"Rendering stopped. Try fewer tables."},422
                files=[]
                total=0
                for p in sorted((root/'generated').iterdir()):
                    if p.suffix not in ('.png','.pdf','.csv'):continue
                    total+=p.stat().st_size
                    if total>16000000:return {"error":"Select fewer tables to stay under 16 MB."},413
                    files.append(dict(name=p.name,content=base64.b64encode(p.read_bytes()).decode()))
                import io,zipfile
                bundle=io.BytesIO()
                with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
                    for f in files:
                        z.writestr(f["name"],base64.b64decode(f["content"]))
                    z.write(root/'notes.json','notes.json')
                return dict(files=files,archive=base64.b64encode(bundle.getvalue()).decode(),notes=json.loads((root/'notes.json').read_text()))
        except subprocess.TimeoutExpired:
            return {"error":"The calculation tables took too long to plot. Try one table at a time."},504
        except (requests.RequestException,ValueError):
            return {"error":"The plot service timed out or could not load the required files."},502
        finally:
            plot_lock.release()

    @app.get("/api/example-figures")
    @app.get("/api/example-figures/<int:number>")
    def example_figures(number=None):
        if not q_examples_enabled():
            return {"error":"Example access is disabled."},503
        try:
            figures=figure_index()
            if number is None:
                return {"items":[dict(id=i,module=m,path=p.split("/",1)[1]) for i,(m,p,_) in enumerate(figures)]}
            if number>=len(figures):
                abort(404)
            _,path,sha=figures[number]
            data=figure_content(sha)
            mime={".png":"image/png",".gif":"image/gif",".svg":"image/svg+xml"}[Path(path).suffix]
            return app.response_class(data,mimetype=mime,headers={
                "Content-Security-Policy":"sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                "Cross-Origin-Resource-Policy":"same-origin"})
        except (requests.RequestException,KeyError,ValueError):
            return {"error":"Could not retrieve the example. Retry later."},502

    @app.get("/api/q-results/<int:index>/<int:item>")
    def q_results(index, item):
        from flask import Response
        try:
            path = Q_RESULTS[index]["files"][item]
        except IndexError:
            abort(404)
        token = os.environ.get("MASGENT_Q_INFINITE_TOKEN")
        if not q_examples_enabled():
            return {"error": "Example data is unavailable. You can still open your own results."}, 503
        try:
            res = requests.get("https://api.github.com/repos/Songgy25/Q_Infinite/contents/" + path,
                               params={"ref": Q_REV}, timeout=15, allow_redirects=False,
                               headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github.raw+json"})
            if res.status_code == 200 and (not item or res.content.startswith(b"\x89PNG\r\n\x1a\n")):
                return Response(res.content, mimetype="image/png" if item else "text/plain")
        except requests.RequestException:
            pass
        return {"error": "Example unavailable. Retry later."}, 502

    @app.post("/api/q-results/<int:index>")
    def q_analyze(index):
        if index >= len(Q_RESULTS):
            abort(404)
        data = request.get_json()
        if not isinstance(data, dict) or not isinstance(data.get("text"), str) or len(data["text"]) > 2000000:
            abort(400)
        try:
            return q_series(Q_RESULTS[index], data["text"])
        except (ValueError, TypeError, AttributeError, KeyError, csv.Error, RecursionError):
            return {"error": "No usable rows. Check the file format and required column names."}, 400

    @app.get("/api/catalog")
    def catalog():
        tools = []
        for tool, fields in fields_by_tool.items():
            ui, _ = get_tool(tool)
            tools.append(dict(id=tool, title=ui.title, group=PAGES[ui.page][0], page=ui.page, section=ui.section,
                              description=ui.summary, help=ui.help, runtime=ui.runtime, cli=ui.cli,
                              keywords=ui.keywords, presets=tool_presets(tool, fields),
                              unavailable=page_locked(tool), local_unavailable=unavailable_reason(tool), fields=[
                dict(name=f.name, label=f.ui.label or f.name, kind=f.ui.kind, type=f.spec.base_type,
                     default=field_default(f), options=field_options(f), labels=f.ui.option_labels,
                     help=f.ui.help, placeholder=f.ui.placeholder, step=f.ui.step,
                     structure_field=f.ui.structure_field,
                     min=field_bounds(tool, f)[0], max=field_bounds(tool, f)[1], required=f.spec.required)
                for f in fields
            ]))
        for i, spec in enumerate(Q_RESULTS):
            tools.append(dict(**spec, qIndex=i, examplesEnabled=q_examples_enabled(), rev=Q_REV, id=f"q_result_{i}", group="Workflow results",
                              page="qresults", section="Analyze outputs", runtime="Analysis", keywords=[],
                              fields=[], presets=[], help="", cli=None, unavailable=None, local_unavailable=None))
        return {"tools": tools, "examples": examples_list}

    run_columns = ("run_id", "tool", "tool_title", "status", "created", "started", "ended",
                   "duration_s", "label", "starred", "origin")

    @app.get("/api/runs")
    def list_runs():
        search = request.args.get("search", "").strip()[:80]
        status = request.args.get("status", "")
        statuses = [s for s in status.split(",") if s in {"queued", "running", "succeeded", "failed", "cancelled"}]
        starred = True if request.args.get("starred") == "1" else None
        trashed = request.args.get("trashed") == "1"
        limit = min(max(request.args.get("limit", default=200, type=int), 1), 500)
        rows, total = storage.query_runs(search=search, statuses=statuses or None, starred=starred,
                                         trashed=trashed, limit=limit)
        return jsonify({"items": [{key: row.get(key) for key in run_columns} for row in rows], "total": total})

    @app.post("/api/runs")
    def submit():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("tool"), str) or not isinstance(body.get("params"), dict):
            abort(400)
        tool, raw = body["tool"], body["params"]
        if tool not in fields_by_tool:
            abort(404)
        reason = unavailable_reason(tool)
        if reason:
            return {"error": reason}, 503
        params = {"input_format": "POSCAR"} if tool == "convert_structure_format" else {}
        for field in fields_by_tool[tool]:
            if field.name == "custom_kppa" and raw.get("accuracy_level") != "Custom":
                continue
            if field.ui.visible_if and not field.ui.visible_if({**raw, **params}):
                continue
            value = raw.get(field.name, field_default(field))
            try:
                params[field.name] = validated_value(
                    field, value, examples_list, field_options(field), field_bounds(tool, field)
                )
            except ValueError:
                return {"error": f"Check {field.ui.label or field.name}."}, 400
        with ExitStack() as inputs:
            for name, value in params.items():
                if isinstance(value, dict) and "run" in value:
                    # The output folder of an earlier run (e.g. a generated workflow to run on local VASP).
                    source = storage.get_run(value["run"]) if RUN_ID.fullmatch(value["run"]) else None
                    if source is None or source.path.parent.name == ".trash" or source.status != "succeeded":
                        return {"error": "The selected run is not available."}, 404
                    folder = source.files_dir / "dos_band_calculations"
                    params[name] = str(folder if folder.is_dir() else source.files_dir)
                    continue
                if isinstance(value, dict) and "upload" in value:
                    folder = Path(inputs.enter_context(TemporaryDirectory(dir=storage.root / "uploads")))
                    spec = next(field for field in fields_by_tool[tool] if field.name == name)
                    try:
                        params[name] = str(stage_upload(value, spec.ui.kind, folder))
                    except (ValueError, TypeError, OSError, BadZipFile, UnsafePathError):
                        return {"error": f"Could not read the file supplied for {spec.ui.label or name}."}, 422
                    continue
                spec = next(field for field in fields_by_tool[tool] if field.name == name) if name != "input_format" else None
                if not isinstance(value, str) or spec is None or spec.ui.kind != "structure":
                    continue
                provider, _, entry = value.partition(":")
                if provider != "mp" and provider not in PUBLIC_CATALOGS:
                    continue
                from pymatgen.io.vasp import Poscar

                structure, error = mp_structure(entry) if provider == "mp" else public_structure(provider, entry)
                if error:
                    return error
                if not structure.is_ordered or len(structure) > 128:
                    return {"error": "Simulation inputs require ordered crystals with at most 128 sites."}, 422
                folder = inputs.enter_context(TemporaryDirectory(dir=storage.root / "uploads"))
                path = Path(folder) / "POSCAR"
                Poscar(structure).write_file(path)
                params[name] = str(path)
            with submit_lock:
                if len(manager.active_ids()) >= 5:
                    return {"error": "The run queue is full. Try again after a run finishes."}, 429
                errors = validate(tool, examples.resolve_params(params))
                if errors:
                    return {"error": " ".join(errors)}, 400
                run_id = manager.submit(tool, params, device=device, origin="web")
        # Keep the form values (never file contents) so the run can be repeated from the library.
        form = {key: value for key, value in raw.items()
                if key in {f.name for f in fields_by_tool[tool]} and not isinstance(value, dict)}
        label = body.get("label") if isinstance(body.get("label"), str) else ""
        try:
            storage.update_meta(run_id, web_params=form, label=label.strip()[:120])
        except (KeyError, OSError):
            pass
        return {"run_id": run_id}, 201

    def find_run(run_id):
        if not RUN_ID.fullmatch(run_id):
            abort(404)
        try:
            run = storage.get_run(run_id)
        except (UnsafePathError, ValueError):
            abort(404)
        if run is None:
            abort(404)
        return run

    @app.get("/api/runs/<run_id>")
    def run_detail(run_id):
        run = find_run(run_id)
        result = run.result() or {}
        meta = run.meta
        message = result.get("message") or meta.get("error")
        if isinstance(message, str):
            message = clean_paths(message)
        return {"run_id": run.run_id, "tool": meta.get("tool"), "title": meta["tool_title"], "status": run.status,
                "message": message, "error": meta.get("error"),
                "created": meta.get("created"), "started": meta.get("started"), "ended": meta.get("ended"),
                "duration_s": meta.get("duration_s"), "label": meta.get("label") or "",
                "notes": meta.get("notes") or "", "starred": bool(meta.get("starred")),
                "trashed": run.path.parent.name == ".trash", "params": meta.get("web_params"),
                "queue_position": manager.queue_position(run.run_id),
                "metrics": {key: value for key, value in result.items()
                            if type(value) in (float, int) and math.isfinite(value) and not key.startswith("_")},
                "files": [p.relative_to(run.files_dir).as_posix() for p in run.output_files()]}

    @app.get("/api/runs/<run_id>/log")
    def run_log(run_id):
        text = find_run(run_id).log_text(max_bytes=60_000)
        return {"log": clean_paths(text)}

    @app.post("/api/runs/<run_id>/cancel")
    def cancel(run_id):
        find_run(run_id)
        if not manager.cancel(run_id):
            abort(409)
        return {"cancelled": True}

    @app.post("/api/runs/<run_id>/meta")
    def update_run(run_id):
        run = find_run(run_id)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            abort(400)
        fields = {}
        if isinstance(body.get("starred"), bool):
            fields["starred"] = body["starred"]
        for key, limit in (("label", 120), ("notes", 4000)):
            if isinstance(body.get(key), str):
                fields[key] = body[key].strip()[:limit]
        if not fields:
            abort(400)
        storage.update_meta(run.run_id, **fields)
        return {"updated": True}

    @app.post("/api/runs/<run_id>/trash")
    def trash(run_id):
        run = find_run(run_id)
        if run.status in ACTIVE_STATUSES:
            return {"error": "Cancel the run before deleting it."}, 409
        storage.trash_run(run.run_id)
        return {"trashed": True}

    @app.post("/api/runs/<run_id>/restore")
    def restore(run_id):
        storage.restore_run(find_run(run_id).run_id)
        return {"restored": True}

    @app.post("/api/trash/empty")
    def empty_trash():
        return {"deleted": storage.purge_trash()}

    @app.get("/api/runs/<run_id>/archive")
    def archive(run_id):
        run = find_run(run_id)
        if run.status in ACTIVE_STATUSES:
            return {"error": "The run is still in progress."}, 409
        path, _ = storage.export_run_zip(run.run_id)
        return send_file(path, as_attachment=True, download_name=f"{run.run_id}.zip", mimetype="application/zip")

    @app.get("/api/system")
    def system():
        from core.runner import package_versions

        psp_dir = load_settings().psp_dir or os.environ.get("PMG_VASP_PSP_DIR")
        try:
            usage = storage.usage_bytes()
        except OSError:
            usage = None
        counts = {}
        for row in storage.query_runs(limit=500)[0]:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
        return {
            "engines": model_options,
            "packages": {label: bool(find_spec(package)) for package, label in OPTIONAL_PACKAGES.values()},
            "materials_project": bool(get_secret("MP_API_KEY")),
            "materials_project_key": key_state(),
            "pseudopotentials": bool(psp_dir and Path(psp_dir).is_dir()),
            "assistant": find_spec("pydantic_ai") is not None,
            "versions": package_versions(),
            "python": sys.version.split()[0],
            "storage_bytes": usage,
            "active_runs": len(manager.active_ids()),
            "run_counts": counts,
            "tools_total": len(fields_by_tool) + len(Q_RESULTS),
            "tools_available": len(Q_RESULTS) + sum(1 for tool in fields_by_tool if not page_locked(tool)),
        }

    register_assistant(app, manager, storage)

    def load_structure(value):
        """Read a structure chosen or uploaded on the AIMD page as ``(structure, error response)``."""
        from pymatgen.io.vasp import Poscar

        field = next(f for f in fields_by_tool[AIMD_TOOL] if f.ui.kind == "structure")
        try:
            value = validated_value(field, value, examples_list, None, (None, None))
        except ValueError:
            return None, ({"error": "Choose or upload a structure."}, 400)
        if isinstance(value, dict):
            with TemporaryDirectory(dir=storage.root / "uploads") as folder:
                try:
                    path = stage_upload(value, "structure", Path(folder))
                    structure = Poscar.from_file(path, check_for_potcar=False).structure
                except (ValueError, TypeError, OSError, IndexError):
                    return None, ({"error": "Could not read this structure. Use an ordered POSCAR or CIF with at most 128 sites."}, 422)
        elif value.startswith("example:"):
            path = examples.structure_path(value.removeprefix("example:"))
            structure = Poscar.from_file(path, check_for_potcar=False).structure
        else:
            provider, _, entry = value.partition(":")
            structure, error = mp_structure(entry) if provider == "mp" else public_structure(provider, entry)
            if error:
                return None, error
            if not structure.is_ordered or len(structure) > 128:
                return None, ({"error": "AIMD needs an ordered crystal with at most 128 sites."}, 422)
        structure.remove_oxidation_states()
        return structure, None

    close_cluster_connection = register_cluster(app, storage, load_structure)

    def result_path(run_id, name):
        run = find_run(run_id)
        for path in run.output_files():
            if not path.is_symlink() and path.relative_to(run.files_dir).as_posix() == name:
                if path.resolve().is_relative_to(run.files_dir.resolve()):
                    return path
        abort(404)

    @app.get("/api/runs/<run_id>/files/<path:name>")
    def download(run_id, name):
        return send_file(result_path(run_id, name), as_attachment=True, mimetype="application/octet-stream")

    @app.get("/api/runs/<run_id>/plot/<path:name>")
    def result_plot(run_id, name):
        path = result_path(run_id, name)
        if path.suffix.lower() != ".png":
            abort(415)
        with path.open("rb") as file:
            if file.read(8) != b"\x89PNG\r\n\x1a\n":
                abort(415)
        return send_file(path, mimetype="image/png")

    @app.get("/api/runs/<run_id>/data/<path:name>")
    def result_data(run_id, name):
        path = result_path(run_id, name)
        if path.stat().st_size > 10_000_000:
            return {"error": "This file exceeds the preview limit. Download it to view all values."}, 413
        try:
            return run_data(path)
        except (ValueError, OSError, csv.Error):
            return {"error": "Could not read the calculation data."}, 422

    @app.get("/api/runs/<run_id>/analysis")
    def result_analysis(run_id):
        """Written analysis of the DOS & band graphs of a run, computed from its result files."""
        from masgent.utils import dos_band_analysis

        run = find_run(run_id)
        files_dir = run.files_dir.resolve()
        gaps = sorted((p for p in run.output_files() if p.name == "band_gap.json" and not p.is_symlink()),
                      key=lambda p: len(p.relative_to(run.files_dir).parts))
        if not gaps:
            return {"error": "This run has no DOS & band results to analyze."}, 404
        base = gaps[0].parent
        if not base.resolve().is_relative_to(files_dir):
            abort(404)
        try:
            analysis = dos_band_analysis.analyze(base)
        except (OSError, ValueError, KeyError, TypeError) as error:
            return {"error": f"Could not analyze the graphs: {clean_paths(str(error))}"}, 422
        prefix = base.relative_to(run.files_dir).as_posix()
        prefix = "" if prefix == "." else prefix + "/"
        for section in analysis["sections"]:
            if section.get("figure"):
                section["figure"] = prefix + section["figure"]
            section["figures"] = [prefix + name for name in section.get("figures", [])]
            if section.get("data_file"):
                section["data_file"] = prefix + section["data_file"]
        report = prefix + dos_band_analysis.ANALYSIS_MD
        analysis["report_file"] = report if (base / dos_band_analysis.ANALYSIS_MD).is_file() else None
        analysis["markdown"] = dos_band_analysis.to_markdown(analysis)
        return analysis
    def search_bundled(query, symbols, cursor):
        from pymatgen.io.vasp import Poscar

        composition = query_composition(query)
        records = []
        for index, name in enumerate(examples_list):
            structure = Poscar.from_file(examples.structure_path(name), check_for_potcar=False).structure
            formula = structure.composition.reduced_formula
            if composition is not None and formula != composition.reduced_formula:
                continue
            if composition is None and query.lower() not in name.lower():
                continue
            if set(symbols) <= {element.symbol for element in structure.composition.elements}:
                records.append(make_record("bundled", name, formula, structure, index=index))
        return records, ""

    combined = CombinedSearch({"bundled": search_bundled, "mp": closest_first(search_mp), **{
        provider: closest_first(partial(search_optimade, provider)) for provider in PUBLIC_CATALOGS}})

    @app.get("/api/catalogs/all/search")
    def combined_search():
        from pymatgen.core import Element

        query = request.args.get("query", "").strip()
        symbols = request.args.get("elements", "").split(",") if request.args.get("elements") else []
        pages = request.args.get("pages", default=1, type=int)
        if (not 1 <= pages <= CombinedSearch.MAX_PAGES or len(symbols) > 18
                or any(not Element.is_valid_symbol(symbol) for symbol in symbols)
                or (query and not COMBINED_QUERY.fullmatch(query))):
            abort(400)
        if not query and not symbols:
            return {"error": "Enter a formula, record ID, or select an element."}, 400
        if Element.is_valid_symbol(query):
            symbols, query = [*{*symbols, query}], ""
        return combined.poll(query, symbols, pages, request.args.get("retry") == "1")

    @app.get("/api/catalogs/<provider>/search")
    def public_search(provider):
        from pymatgen.core import Element

        if provider not in PUBLIC_CATALOGS:
            abort(404)
        query = request.args.get("query", "").strip()
        symbols = request.args.get("elements", "").split(",") if request.args.get("elements") else []
        page = request.args.get("page", default=0, type=int)
        cursor = request.args.get("cursor", "")
        if (not 0 <= page <= 10000 or len(symbols) > 18
                or any(not Element.is_valid_symbol(symbol) for symbol in symbols)
                or (query and not PUBLIC_ID.fullmatch(query)) or (cursor and not PUBLIC_ID.fullmatch(cursor))):
            abort(400)
        expression = optimade_filter(provider, query, symbols)
        if not expression:
            return {"error": "Enter a formula, record ID, or select an element."}, 400
        data, error = optimade_query(provider, expression, 25, page * 25, cursor)
        if error:
            return error
        items = [{"material_id": doc["id"], "formula_pretty": doc["attributes"].get("chemical_formula_reduced") or doc["id"]}
                 for doc in data["data"]]
        meta = data.get("meta") or {}
        next_link = (data.get("links") or {}).get("next")
        if isinstance(next_link, dict):
            next_link = next_link.get("href")
        paging = parse_qs(urlsplit(next_link).query) if isinstance(next_link, str) else {}
        more = meta.get("more_data_available")
        if provider != "aflow":  # AFLOW supplies a next link even after its last page
            more = next_link or more
        return {"items": items, "more": bool(more),
                "cursor": paging.get("page_after", [""])[0]}

    @app.get("/api/catalogs/<provider>/structure")
    def public_preview(provider):
        if provider not in PUBLIC_CATALOGS:
            abort(404)
        structure, error = public_structure(provider, request.args.get("id", ""))
        return error or geometry_payload(structure)

    def key_state():
        from core.settings import read_env_file

        key = get_secret("MP_API_KEY")
        saved = bool(read_env_file().get("MP_API_KEY"))
        return {"configured": bool(key), "masked": mask(key) if key else None,
                "source": ("saved" if saved else "environment") if key else None}

    @app.get("/api/materials-project/status")
    def materials_project_status():
        return key_state()

    @app.post("/api/materials-project/key")
    def materials_project_set_key():
        body = request.get_json(silent=True)
        key = body.get("key") if isinstance(body, dict) else None
        if not isinstance(key, str):
            abort(400)
        key = key.strip()
        if not MP_KEY.fullmatch(key):
            return {"error": "That does not look like a Materials Project API key. Copy it from materialsproject.org/api."}, 400
        with key_lock:
            now = monotonic()
            key_attempts[:] = [when for when in key_attempts if now - when < 60]
            if len(key_attempts) >= 6:
                return {"error": "Too many attempts. Try again in a minute."}, 429
            key_attempts.append(now)
        try:
            response = requests.get("https://api.materialsproject.org/materials/summary/",
                                    params={"_limit": 1, "_fields": "material_id"}, headers={"X-API-KEY": key},
                                    timeout=(4, 12), allow_redirects=False)
        except requests.RequestException:
            return {"error": "Could not reach Materials Project to check the key. Try again shortly."}, 502
        if response.status_code in (401, 403):
            return {"error": "Materials Project rejected this key. Check it and try again."}, 400
        if response.status_code != 200:
            return {"error": "Materials Project could not verify the key right now. Try again shortly."}, 502
        set_secret("MP_API_KEY", key)
        return key_state()

    @app.post("/api/materials-project/key/remove")
    def materials_project_remove_key():
        set_secret("MP_API_KEY", None)
        return key_state()

    @app.get("/api/materials-project/search")
    def materials_project_search():
        from pymatgen.core import Element

        formula = request.args.get("query", "").strip()
        symbols = request.args.get("elements", "").split(",") if request.args.get("elements") else []
        page = request.args.get("page", default=0, type=int)
        if (not 0 <= page <= 10_000 or len(symbols) > 18
                or any(not Element.is_valid_symbol(symbol) for symbol in symbols)
                or (formula and not re.fullmatch(r"[A-Za-z0-9.()\-]{1,80}", formula))):
            abort(400)
        if not formula and not symbols:
            return {"error": "Enter a formula, material ID, or select an element."}, 400
        params = {"_fields": "material_id,formula_pretty,elements,energy_above_hull",
                  "_limit": 25, "_skip": 25 * page, "_sort_fields": "material_id"}
        if formula:
            params["material_ids" if MP_ID.fullmatch(formula) else "formula"] = formula
        if symbols:
            params["elements"] = ",".join(symbols)
        data, error = mp_summary(params)
        if error:
            return error
        return {"items": data["data"], "total": data.get("meta", {}).get("total_doc", len(data["data"]))}

    @app.get("/api/materials-project/structure/<material_id>")
    def materials_project_structure(material_id):
        structure, error = mp_structure(material_id)
        return error or geometry_payload(structure)

    @app.get("/api/structures")
    def structures():
        from pymatgen.io.vasp import Poscar

        entries = []
        for name in examples_list:
            structure = Poscar.from_file(examples.structure_path(name), check_for_potcar=False).structure
            entries.append(dict(name=name, formula=structure.composition.reduced_formula,
                                elements=[element.symbol for element in structure.composition.elements]))
        return jsonify(entries)

    @app.get("/api/structures/<int:index>")
    def example_structure(index):
        if not 0 <= index < len(examples_list):
            abort(404)
        return crystal_geometry(examples.structure_path(examples_list[index]), "poscar")

    @app.get("/api/runs/<run_id>/structure/<path:name>")
    def result_structure(run_id, name):
        path = result_path(run_id, name)
        suffix = path.suffix.lower()
        if re.fullmatch(r"(?:POSCAR|CONTCAR)(?:_.+)?", path.name, re.IGNORECASE) or suffix in {".vasp", ".poscar"}:
            return crystal_geometry(path, "poscar")
        if suffix == ".cif":
            return crystal_geometry(path, "cif")
        abort(415)

    @app.get("/")
    def homepage():
        return send_from_directory(WEB / "dist", "index.html")

    @app.get("/favicon.svg")
    def favicon():
        return send_from_directory(WEB / "dist", "favicon.svg", mimetype="image/svg+xml")

    @app.get("/assets/<path:name>")
    def asset(name):
        return send_from_directory(WEB / "dist" / "assets", name)

    return app


ABSOLUTE_RUN_PATH = re.compile(r"""(?:[A-Za-z]:)?[^\s"']*?[\\/]files[\\/]""")


def clean_paths(text):
    """Hide server directories so messages show only paths relative to the run's output folder."""
    return ABSOLUTE_RUN_PATH.sub("", text.replace("{RUN}/files/", "").replace("{RUN}/", ""))


def register_assistant(app, manager, storage):
    """Chat endpoints around ``core.agent.ChatSession``; every tool call becomes a normal run."""
    sessions = {}
    lock = Lock()

    def provider_table():
        from core.agent import all_providers

        return all_providers()

    def configured(spec):
        return not spec["key"] or bool(get_secret(spec["key"]))

    def chat_or_404(chat_id):
        with lock:
            chat = sessions.get(chat_id)
        if chat is None:
            abort(404)
        return chat

    def serialize(chat):
        with chat._lock:
            turns = [{"role": turn.role, "text": turn.text, "error": turn.error, "plan": turn.plan, "ts": turn.ts,
                      "guide": getattr(turn, "guide", False),
                      "tools": [{"run_id": run.get("run_id"), "tool": run.get("tool"), "status": run.get("status")}
                                for run in turn.tool_runs]} for turn in chat.turns]
        return {"id": chat.id, "provider": chat.provider, "busy": chat.busy, "approved": chat.approved,
                "guide_mode": bool(getattr(chat, "_no_quota", False)), "turns": turns}

    @app.get("/api/assistant/providers")
    def assistant_providers():
        if find_spec("pydantic_ai") is None:
            return {"available": False, "providers": []}
        from core.agent import provider_out_of_credits

        return {"available": True, "providers": [
            {"name": name, "configured": configured(spec), "key": spec["key"], "note": spec.get("note"),
             "out_of_credits": provider_out_of_credits(name)}
            for name, spec in provider_table().items()]}

    @app.post("/api/assistant/sessions")
    def assistant_start():
        if find_spec("pydantic_ai") is None:
            return {"error": "Install pydantic-ai on the server to enable the assistant."}, 503
        from core.agent import ChatSession

        body = request.get_json(silent=True) or {}
        provider = body.get("provider") if isinstance(body, dict) else None
        table = provider_table()
        if provider not in table:
            abort(400)
        if not configured(table[provider]):
            return {"error": f"Set {table[provider]['key']} on the server to use {provider}."}, 503
        chat = ChatSession(manager, storage, "default", provider)
        with lock:
            idle = [key for key, value in sessions.items() if not value.busy]
            while len(sessions) >= 20 and idle:
                sessions.pop(idle.pop(0))
            if len(sessions) >= 20:
                return {"error": "Too many active conversations. Try again shortly."}, 429
            sessions[chat.id] = chat
        return serialize(chat), 201

    @app.get("/api/assistant/sessions/<chat_id>")
    def assistant_state(chat_id):
        return serialize(chat_or_404(chat_id))

    @app.post("/api/assistant/sessions/<chat_id>/messages")
    def assistant_send(chat_id):
        chat = chat_or_404(chat_id)
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            abort(400)
        text = body["text"].strip()[:8000]
        if not text:
            return {"error": "Write a message first."}, 400
        try:
            chat.submit(text, approve=body.get("approve") is True)
        except RuntimeError as error:
            return {"error": str(error)}, 409
        return serialize(chat), 202

    @app.post("/api/assistant/sessions/<chat_id>/cancel")
    def assistant_cancel(chat_id):
        chat_or_404(chat_id).cancel()
        return {"cancelled": True}

    # ---- AI provider keys, entered in the browser and stored in the workspace .env like MP_API_KEY ----
    key_attempts = []
    key_lock = Lock()

    custom_entries = []  # filled in by register_ai_keys below

    def key_entries():
        return {**builtin_entries(), "custom": custom_entries[0]() if custom_entries else []}

    def builtin_entries():
        from core.settings import read_env_file

        saved_env = read_env_file()
        out, seen = [], set()
        for name, spec in provider_table().items():
            env = spec["key"]
            if not env or env in seen or env not in AI_KEY_CHECKS:
                continue
            seen.add(env)
            value = get_secret(env)
            out.append({"key": env, "provider": name.split(" · ")[0], "models": [n for n, s in provider_table().items() if s["key"] == env],
                        "configured": bool(value), "masked": mask(value) if value else None,
                        "source": ("saved" if saved_env.get(env) else "environment") if value else None,
                        "url": AI_KEY_CHECKS[env]["url"]})
        return {"keys": out}

    def known_key(body):
        name = body.get("key_name") if isinstance(body, dict) else None
        if name not in {spec["key"] for spec in provider_table().values()} or name not in AI_KEY_CHECKS:
            abort(400)
        return name

    @app.get("/api/assistant/keys")
    def assistant_keys():
        return key_entries()

    @app.post("/api/assistant/keys")
    def assistant_set_key():
        body = request.get_json(silent=True)
        name = known_key(body)
        value = body.get("value")
        if not isinstance(value, str) or not AI_KEY_FORMAT.fullmatch(value.strip()):
            return {"error": "That does not look like an API key. Copy the whole key from your provider's dashboard."}, 400
        value = value.strip()
        with key_lock:
            now = monotonic()
            key_attempts[:] = [when for when in key_attempts if now - when < 60]
            if len(key_attempts) >= 8:
                return {"error": "Too many attempts. Try again in a minute."}, 429
            key_attempts.append(now)
        check = AI_KEY_CHECKS[name]
        try:
            response = requests.get(check["verify"], headers=check["headers"](value), timeout=(4, 12), allow_redirects=False)
        except requests.RequestException:
            return {"error": "Could not reach the provider to check the key. Try again shortly."}, 502
        # Google reports an invalid key as 400 API_KEY_INVALID; the others use 401/403.
        if response.status_code in (401, 403) or (response.status_code == 400 and name == "GOOGLE_API_KEY"):
            return {"error": "The provider rejected this key. Check that it was copied in full and is still active."}, 400
        set_secret(name, value)
        result = key_entries()
        # A valid key can still be rate-limited or out of credit; it is saved, but say it was not confirmed.
        result["verified"] = response.status_code == 200
        return result

    @app.post("/api/assistant/keys/remove")
    def assistant_remove_key():
        set_secret(known_key(request.get_json(silent=True)), None)
        return key_entries()

    from ai_keys import register_ai_keys

    custom_entries.append(register_ai_keys(app, checks=AI_KEY_CHECKS, builtin_entries=builtin_entries,
                                           provider_table=provider_table))


def validated_value(field, value, example_names, options, bounds):
    kind = field.ui.kind
    if kind == "folder" and isinstance(value, dict) and isinstance(value.get("run"), str) and RUN_ID.fullmatch(value["run"]):
        return {"run": value["run"]}
    if kind in {"structure", "folder", "csv"} and isinstance(value, dict):
        if isinstance(value.get("upload"), str) and isinstance(value.get("filename"), str):
            return value
    if kind in {"csv", "file"} and isinstance(value, str) and options and value in options:
        return "example_ml:" + value
    if kind == "folder" and value == EXAMPLE_FOLDER and options and field.ui.folder_kind:
        return "example_folder:" + field.ui.folder_kind
    if kind == "sqs" and isinstance(value, dict) and 1 <= len(value) <= 12:
        for site, mix in value.items():
            if not (isinstance(site, str) and re.fullmatch(r"[A-Z][a-z]?", site) and isinstance(mix, dict)
                    and 1 <= len(mix) <= 8):
                raise ValueError(field.name)
            if not all(isinstance(el, str) and re.fullmatch(r"[A-Z][a-z]?", el) and type(x) in (int, float)
                       and math.isfinite(x) and 0 <= x <= 1 for el, x in mix.items()):
                raise ValueError(field.name)
            if abs(sum(mix.values()) - 1) > 1e-6:
                raise ValueError(field.name)
        return {site: {el: float(x) for el, x in mix.items()} for site, mix in value.items()}
    if kind == "textarea" and isinstance(value, str) and 0 < len(value) <= 4000 and "\x00" not in value:
        return value
    if (kind is None and field.spec.base_type == "str" and not options and isinstance(value, str)
            and re.fullmatch(r"[\w .:/@+=,()\-]{1,200}", value)):
        return value
    if field.name == "formula" and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9.()\-]{1,80}", value):
        return value
    if kind == "list_int" and isinstance(value, list) and 1 <= len(value) <= 24:
        if all(type(n) is int and 1 <= n <= 100000 for n in value):
            return value
    if kind == "structure" and isinstance(value, str) and value in example_names:
        return f"example:{value}"
    if kind == "structure" and isinstance(value, str) and value.startswith("mp:") and MP_ID.fullmatch(value[3:]):
        return value
    if kind == "structure" and isinstance(value, str):
        provider, _, entry = value.partition(":")
        if provider in PUBLIC_CATALOGS and PUBLIC_ID.fullmatch(entry):
            return value
    if kind == "matrix3" and isinstance(value, str) and re.fullmatch(r"[1-4] 0 0; 0 [1-4] 0; 0 0 [1-4]", value):
        return value
    if kind == "miller" and isinstance(value, list) and len(value) == 3:
        if all(type(n) is int and abs(n) <= 3 for n in value) and any(value):
            return value
    if kind in {"element", "element_in_structure"} and isinstance(value, str) and re.fullmatch(r"[A-Z][a-z]?", value):
        return value
    if options and isinstance(value, str) and value in options:
        return value
    if field.spec.base_type == "bool" and type(value) is bool:
        return value
    if field.name == "cutoffs" and isinstance(value, list) and 1 <= len(value) <= 4:
        if all(type(n) in (float, int) and math.isfinite(n) and 1 <= n <= 20 for n in value):
            return [float(n) for n in value]
        raise ValueError(field.name)
    if kind == "list_float" and isinstance(value, list) and 4 <= len(value) <= 15:
        if all(type(n) in (float, int) and .7 <= n <= 1.3 for n in value) and len({f"{n:.3f}" for n in value}) == len(value):
            return value
    if type(value) in (float, int) and field.spec.base_type in {"int", "float", "number"}:
        low, high = bounds
        low = 0 if low is None else low
        high = 1_000_000 if high is None else high
        if math.isfinite(value) and low <= value <= high and (field.spec.base_type != "int" or type(value) is int):
            return value
    raise ValueError(field.name)


def crystal_geometry(path, file_format):
    from pymatgen.core import Structure
    from pymatgen.io.vasp import Poscar

    if path.stat().st_size > 2_000_000:
        return {"error": "This structure is too large to preview."}, 413
    try:
        if file_format == "poscar":
            structure = Poscar.from_file(path, check_for_potcar=False).structure
        else:
            structure = Structure.from_file(path)
    except (ValueError, TypeError, OSError, IndexError):
        return {"error": "Could not read this crystal structure."}, 422
    return geometry_payload(structure)


def geometry_payload(structure):
    if len(structure) > 4000:
        return {"error": "The 3D viewer supports structures with up to 4,000 sites."}, 413
    return {
        "formula": structure.composition.reduced_formula,
        "lattice": structure.lattice.matrix.tolist(),
        "lengths": list(structure.lattice.abc),
        "angles": list(structure.lattice.angles),
        "sites": [{"element": max(site.species, key=site.species.get).symbol, "position": site.coords.tolist()}
                  for site in structure],
    }


MP_ID = re.compile(r"(?:mp|mvc)-[A-Za-z0-9]{1,32}")
MP_KEY = re.compile(r"[A-Za-z0-9_\-]{16,64}")


def mp_summary(params, timeout=16):
    key = get_secret("MP_API_KEY")
    if not key:
        return None, ({"error": "Set MP_API_KEY on the server to enable Materials Project search."}, 503)
    try:
        response = requests.get("https://api.materialsproject.org/materials/summary/",
                                params=params, headers={"X-API-KEY": key},
                                timeout=(4, timeout), allow_redirects=False)
        if response.status_code in (401, 403):
            return None, ({"error": "Materials Project rejected the server API key."}, 502)
        if response.status_code == 429:
            return None, ({"error": "Materials Project is rate-limiting requests. Try again shortly."}, 503)
        response.raise_for_status()
        return response.json(), None
    except (requests.RequestException, ValueError):
        return None, ({"error": "Materials Project search is temporarily unavailable."}, 502)


def mp_structure(material_id):
    from pymatgen.core import Structure

    if not MP_ID.fullmatch(material_id):
        return None, ({"error": "Invalid material ID."}, 400)
    data, error = mp_summary({"material_ids": material_id, "_fields": "structure", "_limit": 1})
    if error:
        return None, error
    if not data.get("data"):
        return None, ({"error": "No structure was found for that material."}, 404)
    try:
        return Structure.from_dict(data["data"][0]["structure"]), None
    except (KeyError, ValueError, TypeError, IndexError):
        return None, ({"error": "Materials Project returned an unreadable structure."}, 502)


def stage_upload(value, kind, folder):
    from pymatgen.core import Structure
    from pymatgen.io.vasp import Poscar

    data = base64.b64decode(value["upload"], validate=True)
    filename = value["filename"].lower()
    if kind == "folder":
        if not filename.endswith(".zip") or len(data) > 10 * 1024 * 1024:
            raise ValueError("Expected a ZIP archive of at most 10 MB.")
        files = Storage.safe_extract_zip(data, folder, max_total_mb=80, max_files=800)
        candidates = [path for path in files if path.name in examples.ANALYSIS_WHITELIST]
        if not candidates:
            raise ValueError("No VASP outputs found.")
        root = folder
        first_parts = {p.relative_to(root).parts[0] for p in candidates}
        if len(first_parts) == 1 and not any(p.parent == root for p in candidates):
            child = root / next(iter(first_parts))
            if child.is_dir() and not any(p.parent == child for p in candidates):
                root = child
        return root
    if kind == "csv":
        import csv
        import io

        if not filename.endswith(".csv") or len(data) > 2_000_000:
            raise ValueError("Expected a CSV of at most 2 MB.")
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
        header = next(rows, [])
        if not 1 <= len(header) <= 100:
            raise ValueError("Invalid CSV width.")
        for i, row in enumerate(rows):
            if i >= 20000 or len(row) != len(header):
                raise ValueError("Invalid CSV dimensions.")
        path = folder / "data.csv"
        path.write_bytes(data)
        return path
    if len(data) > 1_000_000:
        raise ValueError("Crystal input is too large.")
    contents = data.decode("utf-8-sig")
    if filename.endswith(".cif"):
        structure = Structure.from_str(contents, fmt="cif")
    else:
        structure = Poscar.from_str(contents).structure
    if not structure.is_ordered or not 1 <= len(structure) <= 128:
        raise ValueError("Expected an ordered crystal with at most 128 sites.")
    path = folder / "POSCAR"
    Poscar(structure).write_file(path)
    return path


def run_data(path):
    if path.name.lower() == "elastic_constants.txt":
        parsed = parsers.parse_elastic_txt(path)
        return {"headers": ["Component", "C1", "C2", "C3", "C4", "C5", "C6"],
                "rows": [[f"C{i}", *row] for i, row in enumerate(parsed.get("C") or [], 1)],
                "metrics": parsed.get("moduli", {}), "matrix": True}
    if path.name.lower() == "masgent_mlps_md.log":
        rows = parsers.parse_md_log(path)
        columns = ["time_ps", "T", "etot", "epot", "ekin"]
        return {"headers": ["Time (ps)", "Temperature (K)", "Total energy (eV/atom)",
                            "Potential energy (eV/atom)", "Kinetic energy (eV/atom)"],
                "rows": [[row[key] for key in columns] for row in rows[:2000]], "truncated": len(rows) > 2000}
    if re.fullmatch(r"masgent_mlps_(?:single|eos_[^.]+(?:\.[0-9]+)?|elastic_.+)\.log", path.name, re.IGNORECASE):
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if len(fields) >= 5 and fields[0].rstrip(":") == "LBFGS" and fields[1].isdigit():
                rows.append([int(fields[1]), numeric_cell(fields[3]), numeric_cell(fields[4])])
        return {"headers": ["Optimizer step", "Energy (eV)", "Maximum force (eV/Å)"],
                "rows": rows[:2000], "truncated": len(rows) > 2000}
    if path.suffix.lower() != ".csv":
        return {"error": "This file format has no calculation preview."}, 415
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        headers = next(reader, [])[:40]
        rows = []
        for row in reader:
            if len(rows) == 2000:
                return {"headers": headers, "rows": rows, "truncated": True}
            rows.append([numeric_cell(cell) for cell in row[:len(headers)]])
    return {"headers": headers, "rows": rows}


def numeric_cell(cell):
    try:
        number = float(cell)
        if math.isfinite(number):
            return number
    except ValueError:
        pass
    return cell[:160]


def masgent_version():
    try:
        from importlib.metadata import version

        return version("masgent")
    except Exception:  # noqa: BLE001 - not installed as a package; read the source tree instead
        match = re.search(r'^version\s*=\s*"([^"]+)"', (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8"), re.M)
        return match.group(1) if match else None


AI_KEY_FORMAT = re.compile(r"[A-Za-z0-9_\-.:]{16,256}")
_bearer = lambda key: {"Authorization": "Bearer " + key}  # noqa: E731
# One cheap, read-only "list models" request per provider confirms a key before it is saved.
AI_KEY_CHECKS = {
    "OPENAI_API_KEY": {"verify": "https://api.openai.com/v1/models", "headers": _bearer,
                       "url": "https://platform.openai.com/api-keys"},
    "ANTHROPIC_API_KEY": {"verify": "https://api.anthropic.com/v1/models",
                          "headers": lambda key: {"x-api-key": key, "anthropic-version": "2023-06-01"},
                          "url": "https://console.anthropic.com/settings/keys"},
    "GOOGLE_API_KEY": {"verify": "https://generativelanguage.googleapis.com/v1beta/models",
                       "headers": lambda key: {"x-goog-api-key": key}, "url": "https://aistudio.google.com/apikey"},
    "GROK_API_KEY": {"verify": "https://api.x.ai/v1/models", "headers": _bearer, "url": "https://console.x.ai/"},
    "DEEPSEEK_API_KEY": {"verify": "https://api.deepseek.com/models", "headers": _bearer,
                         "url": "https://platform.deepseek.com/api_keys"},
    "DASHSCOPE_API_KEY": {"verify": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models", "headers": _bearer,
                          "url": "https://modelstudio.console.alibabacloud.com/"},
}

PUBLIC_CATALOGS = {
    "oqmd": "https://oqmd.org/optimade/v1",
    "aflow": "https://aflow.org/API/optimade/v1",
    "alexandria": "https://alexandria.icams.rub.de/pbe/v1",
    "nomad": "https://nomad-lab.eu/prod/v1/optimade/v1",
}
PUBLIC_ID = re.compile(r"[A-Za-z0-9_.:+-]{1,180}")


COMBINED_QUERY = re.compile(r"[A-Za-z0-9_.:+() -]{1,180}")
COMBINED_PAGE = 100
GEOMETRY_FIELDS = "chemical_formula_reduced,lattice_vectors,cartesian_site_positions,species_at_sites,species"


def query_composition(query):
    """Return the composition a search names, or None when it is a record ID or a name."""
    from pymatgen.core import Composition

    if not query or ":" in query or "-" in query or query.isdigit():
        return None
    try:
        return Composition(query, strict=True).reduced_composition
    except (ValueError, TypeError):
        return None


def optimade_filter(provider, query, symbols, tier=None):
    filters = []
    composition = query_composition(query)
    if composition is not None:
        aflow = provider == "aflow"
        formula = "".join(symbol + (f"{amount:g}" if aflow or amount != 1 else "")
                          for symbol, amount in sorted(composition.get_el_amt_dict().items()))
        property_name = "chemical_formula_descriptive" if aflow else "chemical_formula_reduced"
        filters.append(f'{property_name}="{formula}"')
    elif query:
        filters.append(f'id="{query}"')
    if symbols:
        filters.append("elements HAS ALL " + ",".join(f'"{symbol}"' for symbol in symbols))
    if tier is not None:
        filters.append(f"nelements>={tier}" if tier == LAST_TIER else f"nelements={tier}")
    if filters and provider == "nomad":
        filters.append("nperiodic_dimensions=3")
    return " AND ".join(filters)


def id_source(query):
    """Guess which catalog a record ID belongs to, so other catalogs are not asked for it."""
    if MP_ID.fullmatch(query):
        return "mp"
    if query.startswith("aflow:"):
        return "aflow"
    if re.fullmatch(r"agm\d+", query):
        return "alexandria"
    if query.isdigit():
        return "oqmd"
    return "nomad"


# Element searches fetch pure elements first, then two-element compounds and so on,
# reading up to TIER_PAGES pages of each; LAST_TIER holds everything larger. One batch
# moves on through the tiers until it holds a page of records or has made MAX_CALLS requests.
TIER_PAGES = 2
LAST_TIER = 6
MAX_CALLS = 4


def closest_first(search_page):
    """Wrap ``search_page(query, symbols, paging, tier)``, which returns (records, next paging or None)."""
    def search(query, symbols, cursor):
        state = dict(parse_qsl(cursor))
        if query:
            records, paging = search_page(query, symbols, state, None)
            return records, urlencode(paging or {})
        tier = int(state.pop("tier", max(1, len(symbols))))
        tier_pages = int(state.pop("tier_pages", 0))
        found = []
        for _ in range(MAX_CALLS):
            records, paging = search_page(query, symbols, state, tier)
            found += records
            tier_pages += 1
            if paging and tier_pages < TIER_PAGES:
                state = paging
            elif tier >= LAST_TIER:
                return found, ""
            else:
                tier, tier_pages, state = tier + 1, 0, {}
            if len(found) >= COMBINED_PAGE:
                break
        return found, urlencode({"tier": tier, "tier_pages": tier_pages, **state})
    return search


def search_mp(query, symbols, paging, tier):
    from pymatgen.core import Structure

    if not get_secret("MP_API_KEY"):
        raise Skipped("No API key is configured on the server.")
    composition = query_composition(query)
    if query and composition is None and id_source(query) != "mp":
        raise Skipped("Not searched: this is not a Materials Project ID.")
    skip = int(paging.get("skip", 0))
    params = {"_fields": "material_id,formula_pretty,structure", "_limit": COMBINED_PAGE, "_skip": skip,
              "_sort_fields": "material_id"}
    if composition is not None:
        params["formula"] = composition.reduced_formula
    elif query:
        params["material_ids"] = query
    if symbols:
        params["elements"] = ",".join(symbols)
    if tier is not None:
        params["nelements_min"] = tier
        if tier < LAST_TIER:
            params["nelements_max"] = tier
    data, error = mp_summary(params, timeout=60)
    if error:
        raise SourceError(error[0]["error"])
    records = []
    for doc in data["data"]:
        try:
            structure = Structure.from_dict(doc["structure"])
        except (KeyError, ValueError, TypeError, IndexError):
            structure = None
        records.append(make_record("mp", doc["material_id"], doc.get("formula_pretty"), structure))
    end = skip + len(records)
    total = (data.get("meta") or {}).get("total_doc", end)
    return records, {"skip": end} if records and end < total else None


def search_optimade(provider, query, symbols, paging, tier):
    if query and query_composition(query) is None and (id_source(query) != provider or not PUBLIC_ID.fullmatch(query)):
        raise Skipped("Not searched: this is not a record ID from this catalog.")
    # OQMD routinely takes 40 seconds to answer.
    data, error = optimade_query(provider, optimade_filter(provider, query, symbols, tier), COMBINED_PAGE,
                                 fields=GEOMETRY_FIELDS, paging=paging, timeout=90)
    if error:
        raise SourceError("This catalog did not answer the search.")
    records = []
    for doc in data["data"]:
        structure, _ = structure_from_record(provider, doc)
        formula = (doc.get("attributes") or {}).get("chemical_formula_reduced")
        records.append(make_record(provider, str(doc["id"]), formula, structure))
    next_link = (data.get("links") or {}).get("next")
    if isinstance(next_link, dict):
        next_link = next_link.get("href")
    # AFLOW supplies a next link even after its last page.
    if isinstance(next_link, str) and records and (data.get("meta") or {}).get("more_data_available") is not False:
        return records, {key: value for key, value in parse_qsl(urlsplit(next_link).query)
                         if key in {"page_offset", "page_number", "page_after", "page_cursor", "page_above"}}
    return records, None


def optimade_query(provider, filter_expression, limit, offset=0, cursor="",
                   fields="chemical_formula_reduced", paging=None, timeout=15):
    params = {"filter": filter_expression, "page_limit": limit, **(paging or {})}
    if cursor:
        params["page_after"] = cursor
    elif offset and provider == "aflow":
        params["page_number"] = offset // limit + 1
    elif offset:
        params["page_offset"] = offset
    if limit > 1:
        params["response_fields"] = fields
    try:
        response = requests.get(PUBLIC_CATALOGS[provider] + "/structures", params=params,
                                timeout=(4, timeout), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError("Provider returned an unsuccessful response.")
        data = response.json()
        if not isinstance(data.get("data"), list):
            raise ValueError("Malformed provider response.")
        return data, None
    except (requests.RequestException, ValueError, AttributeError):
        return None, ({"error": "This catalog could not complete the query. Try again or choose another source."}, 502)


def public_structure(provider, entry):
    if entry in {".", ".."} or not PUBLIC_ID.fullmatch(entry):
        return None, ({"error": "Invalid catalog record ID."}, 400)
    try:
        response = requests.get(PUBLIC_CATALOGS[provider] + "/structures/" + quote(entry, safe=":"),
                                params={"response_fields": GEOMETRY_FIELDS}, timeout=(4, 15), allow_redirects=False)
        if response.status_code == 404:
            return None, ({"error": "This catalog record was not found."}, 404)
        if response.status_code != 200:
            raise ValueError("Provider returned an unsuccessful response.")
        record = response.json()["data"]
    except (requests.RequestException, ValueError, KeyError):
        return None, ({"error": "This catalog could not load the requested crystal."}, 502)
    return structure_from_record(provider, record)


def structure_from_record(provider, record):
    from pymatgen.core import Structure

    try:
        attributes = record["attributes"]
        lattice = attributes["lattice_vectors"]
        positions = attributes["cartesian_site_positions"]
        names = attributes["species_at_sites"]
        if not 0 < len(positions) <= 4000 or len(positions) != len(names):
            raise ValueError("Unsupported site count.")
        species = {item["name"]: {element: concentration for element, concentration in
                                  zip(item["chemical_symbols"], item["concentration"])
                                  if element != "vacancy" and concentration > 0}
                   for item in (attributes.get("species") or [])}
        if provider == "aflow":
            # AFLOW reports each element's share of the whole crystal here, not its site occupancy.
            species = {name: next(iter(contents)) if len(contents) == 1 else contents
                       for name, contents in species.items()}
        occupancies = [species.get(name, name) for name in names]
        structure = Structure(lattice, occupancies, positions, coords_are_cartesian=True)
        return structure, None
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None, ({"error": "This record has no supported periodic crystal geometry."}, 422)
