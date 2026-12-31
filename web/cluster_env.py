"""Set up what the Q_Infinite workflows need on the cluster, so nobody types setup commands.

The bash below is shared by every job's submit script and by the preparation Masgent starts in the
background when a browser connects:

* ``masgent_python`` makes ``python3`` the Masgent environment in ``~/.masgent/env``: a virtual
  environment with the packages the AIMD and NEB scripts import. It is created and filled the first
  time, from the newest Python 3 on the login node or in its module system. Jobs inherit it through
  ``sbatch --export=ALL``. Packages are only ever added, so running jobs are not disturbed.
* ``masgent_find_potcars`` lists the PBE POTCAR libraries in the user's own folders, so the POTCAR
  library folder need not be typed.
"""

import posixpath

# Imported at the top of the scripts the AIMD and NEB jobs run (spglib only by the supercell step).
PACKAGES = ("numpy", "scipy", "matplotlib", "spglib", "ase", "pymatgen")
IMPORTS = "numpy, scipy, matplotlib, spglib, ase, pymatgen.core"
HOME = "~/.masgent"
POTCAR_PLACEHOLDER = "@MASGENT_POTCAR_ROOT@"
POTCAR_LABELS = "masgent_potcars.txt"

FUNCTIONS = r"""
MASGENT_HOME="$HOME/.masgent"
MASGENT_PACKAGES="@PACKAGES@"
MASGENT_IMPORTS="@IMPORTS@"

# pip waits minutes on a node without internet: find that out in seconds.
masgent_online() {
    timeout 20 "$1" - <<'PY' >/dev/null 2>&1  # timeout: a name lookup ignores Python's own limit
import os, urllib.request
index = os.environ.get("PIP_INDEX_URL") or "https://pypi.org/simple/"
urllib.request.urlopen(index.rstrip("/") + "/pip/", timeout=15).read(64)
PY
}

masgent_version() { "$1" -c 'import sys; print("%d%02d" % sys.version_info[:2])' 2>/dev/null; }

# Every Python 3.8+ on the login node and in its module system, newest first: "version|command|module".
masgent_pythons() {
    local candidate version name
    {
    for candidate in python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3 /usr/bin/python3; do
        candidate=$(type -P "$candidate") || continue
        version=$(masgent_version "$candidate") && (( version >= 308 )) && printf '%s|%s|\n' "$version" "$candidate"
    done
    if type module >/dev/null 2>&1; then
        while IFS= read -r name; do
            version=$( (module load "$name" >/dev/null 2>&1 && masgent_version "$(type -P python3)") ) || continue
            (( version >= 308 )) && printf '%s|python3|%s\n' "$version" "$name"
        done < <(module -t avail 2>&1 | sed 's/(.*)//; s/[[:space:]]*$//' \
                 | grep -E '^(python|Python|anaconda3?|Anaconda3?|miniconda3?|miniforge3?)/[0-9]' | sort -u)
    fi
    } | sort -t'|' -k1,1nr -s | awk -F'|' '!seen[$2 "|" $3]++'
}

# Creates $1 as a virtual environment with pip. Python installs often lack venv or ensurepip,
# so each Python is tried in turn, and pip is fetched with get-pip.py when only it is missing.
masgent_create_env() {
    local env=$1 log=$2 version base module tried="" made=""
    while IFS='|' read -r version base module; do
        [[ -n $module ]] && { module load "$module" >/dev/null 2>&1 || continue; }
        local label="$("$base" --version 2>&1)${module:+ (module $module)}"
        rm -rf "$env"
        if "$base" -m venv "$env" >"$log" 2>&1; then
            made=$label
        elif rm -rf "$env" && "$base" -m venv --without-pip "$env" >>"$log" 2>&1 && masgent_online "$env/bin/python" \
                && timeout 300 "$env/bin/python" - >>"$log" 2>&1 <<'PY'
import os, runpy, sys, tempfile, urllib.request
path = tempfile.mktemp(suffix="-get-pip.py")
urllib.request.urlretrieve(os.environ.get("MASGENT_GET_PIP_URL") or "https://bootstrap.pypa.io/get-pip.py", path)
sys.argv = [path, "-q", "--no-cache-dir"]
runpy.run_path(path, run_name="__main__")
PY
        then
            made="$label, with pip from get-pip.py"
        fi
        if [[ -n $made ]] && "$env/bin/python" -m pip --version >/dev/null 2>&1; then
            [[ -n $module ]] && printf '%s\n' "$module" > "$env/masgent-module"
            echo "Created the Masgent Python environment in $env with $made."
            (( version >= 310 )) || echo "Python $((version / 100)).$((version % 100)) is older than pymatgen's newest releases need; an older pymatgen is installed."
            return 0
        fi
        made=""
        tried+="  $label: $(grep -v '^\s*$' "$log" | tail -n 1)"$'\n'
        rm -rf "$env"
        [[ -n $module ]] && module unload "$module" >/dev/null 2>&1
    done < <(masgent_pythons)
    if [[ -z $tried ]]; then
        echo "No Python 3.8 or newer was found on the login node or in its module system."
    else
        printf 'Could not create a Python environment with any Python on the cluster:\n%s' "$tried"
    fi
    return 1
}

# Makes python3 the Masgent environment, creating it or adding packages first when needed.
masgent_python() {
    local env="$MASGENT_HOME/env" log="$MASGENT_HOME/pip.log"
    mkdir -p "$MASGENT_HOME" || { echo "Could not create $MASGENT_HOME."; return 1; }
    exec 9>"$MASGENT_HOME/env.lock"
    if type flock >/dev/null 2>&1 && ! flock -n 9; then
        echo "Waiting for the Masgent Python environment that is being set up on the cluster..."
        flock -w 1500 9 || { echo "The Masgent Python environment is still being set up. Try again in a few minutes."; exec 9>&-; return 1; }
    fi
    if [[ -r $env/masgent-module ]]; then module load "$(cat "$env/masgent-module")" >/dev/null 2>&1; fi
    if ! "$env/bin/python" -c 'import sys' >/dev/null 2>&1; then
        masgent_create_env "$env" "$log" || { exec 9>&-; return 1; }
        masgent_online "$env/bin/python" && "$env/bin/python" -m pip install -q --no-cache-dir --disable-pip-version-check --timeout 30 --retries 3 --upgrade pip >/dev/null 2>&1
    fi
    if ! "$env/bin/python" -c "import $MASGENT_IMPORTS" >/dev/null 2>&1; then
        if ! masgent_online "$env/bin/python"; then
            echo "The cluster login node cannot reach pypi.org, so Masgent cannot install the Python packages the workflows use ($MASGENT_PACKAGES)."
            echo "Install them into $env yourself, or ask the cluster administrators for internet access from the login node."
            exec 9>&-; return 1
        fi
        echo "Installing the Python packages the workflows use ($MASGENT_PACKAGES). The first time takes a few minutes..."
        if ! "$env/bin/python" -m pip install -q --no-cache-dir --disable-pip-version-check --timeout 30 --retries 3 \
                --prefer-binary $MASGENT_PACKAGES >"$log" 2>&1 \
                || ! "$env/bin/python" -c "import $MASGENT_IMPORTS" >>"$log" 2>&1; then
            echo "Installing the Python packages on the cluster failed:"
            grep -v '^\s*$' "$log" | tail -n 6
            exec 9>&-; return 1
        fi
    fi
    exec 9>&-
    export VIRTUAL_ENV="$env" PATH="$env/bin:$PATH"
    hash -r
}

# PBE POTCAR libraries (folders holding O/POTCAR, H/POTCAR and so on) in the user's folders, one per line.
masgent_find_potcars() {
    local roots=() folder file
    for folder in "${VASP_PP_PATH:-}" "${PMG_VASP_PSP_DIR:-}"; do [[ -n $folder && -d $folder ]] && roots+=("$folder"); done
    for file in "$HOME/.pmgrc.yaml" "$HOME/.config/.pmgrc.yaml"; do
        [[ -r $file ]] || continue
        folder=$(sed -n "s/^[[:space:]]*PMG_VASP_PSP_DIR:[[:space:]]*['\"]\{0,1\}\([^'\"]*\).*/\1/p" "$file" | head -n 1)
        [[ -n $folder && -d $folder ]] && roots+=("$folder")
    done
    for folder in "$HOME" "/scratch/$USER" "/work/$USER" "/data/$USER" "/home/$USER"; do [[ -d $folder ]] && roots+=("$folder"); done
    for folder in "${roots[@]}"; do
        timeout 90 find "$folder" -maxdepth 6 \( -name '.*' -o -name 'masgent_*' -o -name 'slurm-bin' \) -prune \
            -o -path '*/O/POTCAR' -print 2>/dev/null
    done | while IFS= read -r file; do
        folder=${file%/O/POTCAR}
        [[ -r $folder/H/POTCAR ]] && head -n 1 "$file" | grep -q 'PAW_PBE' && printf '%s\n' "$folder"
    done | awk '!seen[$0]++'
}

# The first PBE library that has every POTCAR in masgent_potcars.txt.
masgent_potcar_root() {
    local labels library label ok
    labels=$(cat "$1")
    while IFS= read -r library; do
        ok=1
        for label in $labels; do [[ -r $library/$label/POTCAR ]] || { ok=0; break; }; done
        (( ok )) && { printf '%s\n' "$library"; return 0; }
    done < <(masgent_find_potcars)
    return 1
}
""".replace("@PACKAGES@", " ".join(PACKAGES)).replace("@IMPORTS@", IMPORTS)

# Part of each job's submit script, run after environment.sh in the job folder.
SUBMIT_STEPS = r"""
masgent_python || exit 1
echo "Python: $(python3 --version 2>&1) from $VIRTUAL_ENV"
if grep -qs '@MASGENT_POTCAR_ROOT@' common/cluster_profiles.json; then
    echo "Looking for a PBE POTCAR library with $(tr '\n' ' ' < masgent_potcars.txt)in your folders..."
    if ! potcar_root=$(masgent_potcar_root masgent_potcars.txt); then
        echo "No PBE POTCAR library with $(tr '\n' ' ' < masgent_potcars.txt)was found in your home or scratch folders. Enter the POTCAR library folder in Masgent's form."
        exit 1
    fi
    echo "Using the POTCAR library in $potcar_root"
    for file in common/cluster_profiles.json AIMD/active_cluster.env; do
        [[ -f $file ]] && POTCAR_ROOT_FOUND=$potcar_root python3 - "$file" <<'PY'
import os, sys
path = sys.argv[1]
with open(path) as handle:
    text = handle.read()
with open(path, "w") as handle:
    handle.write(text.replace("@MASGENT_POTCAR_ROOT@", os.environ["POTCAR_ROOT_FOUND"]))
PY
    done
fi
""".replace("@MASGENT_POTCAR_ROOT@", POTCAR_PLACEHOLDER)

# Started in the background when a browser connects, so the first job does not wait for the installation.
PREPARE = r"""#!/usr/bin/env bash
# Generated by Masgent: prepares the cluster for Masgent jobs. Safe to run again.
if ! type module >/dev/null 2>&1; then source /etc/profile >/dev/null 2>&1; fi
""" + FUNCTIONS + r"""
status="$MASGENT_HOME/status"
mkdir -p "$MASGENT_HOME"
printf 'state=running\nstarted=%s\n' "$(date -Is)" > "$status.tmp" && mv "$status.tmp" "$status"
if output=$(masgent_python 2>&1); then
    state=ready
    python_version=$("$MASGENT_HOME/env/bin/python" --version 2>&1)
else
    state=failed
fi
masgent_find_potcars > "$MASGENT_HOME/potcars.tmp" && mv "$MASGENT_HOME/potcars.tmp" "$MASGENT_HOME/potcars"
modules=$(module -t avail vasp 2>&1 | sed 's/(.*)//; s/[[:space:]]*$//' | grep -iE '^vasp[^/]*/' | tr '\n' ' ')
{
    printf 'state=%s\nfinished=%s\npython=%s\npackages=%s\nmodules=%s\n' "$state" "$(date -Is)" "${python_version:-}" "$MASGENT_PACKAGES" "$modules"
    printf '%s\n' "$output" | tail -n 8 | sed 's/^/message=/'
} > "$status.tmp" && mv "$status.tmp" "$status"
"""


def prepare_command():
    """Shell command that runs the uploaded preparation script detached from the SSH session."""
    script = posixpath.join(HOME, "prepare.sh")
    return (f"cd ~ && (command -v setsid >/dev/null && exec setsid nohup bash -l {script} || exec nohup bash -l {script}) "
            f"> {HOME}/prepare.log 2>&1 < /dev/null &")


def read_status(text, potcars):
    """The preparation state as the browser sees it."""
    fields, messages = {}, []
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key == "message":
            messages.append(value)
        elif key:
            fields[key] = value.strip()
    return {
        "state": fields.get("state") or "unknown",
        "python": fields.get("python", ""),
        "packages": fields.get("packages", " ".join(PACKAGES)).split(),
        "vasp_modules": fields.get("modules", "").split(),
        "potcar_roots": [line.strip() for line in potcars.splitlines() if line.strip().startswith("/")][:20],
        "message": "\n".join(messages).strip(),
        "finished": fields.get("finished", ""),
    }

