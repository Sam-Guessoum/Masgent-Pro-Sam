"""The Q_Infinite workflow code, read from its private git repository instead of being shipped with Masgent.

The server keeps a shallow, sparse clone holding only the workflow folders Masgent runs (``FOLDERS``) in
``<data>/q_infinite/repo``
and looks for a new commit on the branch at most every ``CHECK_SECONDS``. The check runs in the background
once a version is available, so a slow or offline GitHub never holds up a page. Each commit in use is copied
to ``<data>/q_infinite/<commit>/``: a job is built from one consistent version even while an update arrives,
and the job records which commit it used.

Settings, all optional (environment variables):

``MASGENT_Q_INFINITE_REPO``    git URL of the repository (default: ``DEFAULT_REPO``)
``MASGENT_Q_INFINITE_BRANCH``  branch to follow (default ``main``)
``MASGENT_Q_INFINITE_TOKEN``   read-only access token, for a server without a git login of its own.
                               It is passed to git in the environment and never written to disk.
``MASGENT_Q_INFINITE_DIR``     a local Q_Infinite folder to use as it is, without updates, to try changes
                               before they are pushed.
"""
import base64
import importlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

DEFAULT_REPO = "https://github.com/Songgy25/Q_Infinite.git"
CHECK_SECONDS = 120
GIT_SECONDS = 120
KEEP = 3  # copies of older commits kept on disk
# Only what the AIMD and NEB workflows use; tests and pictures are large and never needed. The neb folder
# also holds a finished example run, so only its top-level scripts and configuration are taken.
FOLDERS = ("AIMD", "common", "neb")
# The figures of the example runs that the AIMD and NEB pages show. They stay in the clone (not in the
# per-commit copies jobs are built from) and are served only to signed-in users.
EXAMPLE_FILES = tuple(
    [f"AIMD/examples/La-Ni-O/results/{name}.png" for name in ("MSD_comparison_O", "Arrhenius_Diffusion", "Arrhenius_Conductivity")]
    + [f"AIMD/examples/La-Ni-O/results/trajectory/trajectory_T{t}.{kind}" for t in (1000, 1200, 1400, 1600, 1800) for kind in ("png", "gif")]
    + [f"AIMD/examples/Li_In_Zr_Cl/results/{name}.png" for name in ("MSD_comparison_Li", "Arrhenius_Diffusion", "Arrhenius_Conductivity")]
    + [f"AIMD/examples/Li_In_Zr_Cl/results/trajectory/trajectory_T{t}.{kind}" for t in (500, 600, 700, 800, 900) for kind in ("png", "gif")]
    + [f"neb/examples/Al_vacancy_migration/{name}.png" for name in ("neb_energy_profile", "neb_atom_trajectory", "neb_structures",
                                                                  "transport_arrhenius", "transport_vs_experiment")]
    + [f"neb/examples/La16Ni8O33_O_migration/{name}.png" for name in ("neb_energy_profile", "neb_two_atom_trajectory",
                                                                    "neb_structures", "transport_arrhenius")])
SPARSE = ("/AIMD/", "/common/", "!/AIMD/examples/", "!/*/tests/", "!*.png", "!*.md",
          "/neb/*.py", "/neb/*.sh", "/neb/neb_config.json", "/neb/ptcar_matpjct", *("/" + path for path in EXAMPLE_FILES))
LAYOUT = "\n".join(SPARSE)
COMMIT = re.compile(r"[0-9a-f]{40}")
# Imported by the web page from the workflow folders; dropped when another commit is loaded.
MODULES = ("prepare_aimd", "merge_xdatcar", "adopt_orphan", "AIMD", "common")


class QInfiniteError(RuntimeError):
    """The workflow code could not be read."""


def remove(path):
    """Delete a folder, including the read-only files git writes on Windows."""
    def writable(function, name, _):
        os.chmod(name, stat.S_IWRITE)
        function(name)

    if os.path.isdir(path):
        try:
            shutil.rmtree(path, onexc=writable)
        except OSError as exc:
            raise QInfiniteError(f"Masgent could not clear {path}: {exc}") from exc


class Workflow:
    def __init__(self, data_root):
        self.base = Path(data_root) / "q_infinite"
        self.repo = self.base / "repo"
        self.url = os.environ.get("MASGENT_Q_INFINITE_REPO") or DEFAULT_REPO
        self.branch = os.environ.get("MASGENT_Q_INFINITE_BRANCH") or "main"
        self.local = os.environ.get("MASGENT_Q_INFINITE_DIR")
        self.lock = threading.Lock()  # guards the fields below
        self.git_lock = threading.Lock()  # one git command sequence at a time
        self.import_lock = threading.Lock()
        self.version = None
        self.error = None
        self.checked = None  # monotonic time of the last check
        self.checked_at = None
        self.checking = False
        self.loaded = None  # folder whose modules are imported

    # ------------------------------------------------------------- public
    def folder(self):
        """The folder holding ``AIMD/`` and ``common/`` for the newest available commit."""
        if self.local:
            folder = Path(self.local).expanduser()
            if not (folder / "common").is_dir():
                raise QInfiniteError(f"MASGENT_Q_INFINITE_DIR ({folder}) has no common folder.")
            return folder
        with self.lock:
            stale = self.checked is None or monotonic() - self.checked > CHECK_SECONDS
            version = self.version
        if version is None:
            saved = self._saved()  # outside self.lock: it may wait for git_lock, which a check holds
            with self.lock:
                if self.version is None:
                    self.version = saved
                version = self.version
        if version is None:
            self.check()  # nothing to fall back on: wait for the first download
        elif stale:
            self.check(background=True)
        with self.lock:
            if self.version is None:
                raise QInfiniteError(self.error or "The Q_Infinite workflow code is not available yet.")
            return self.version["path"]

    def check(self, background=False):
        """Fetch the branch and switch to its newest commit."""
        with self.lock:
            if background and self.checking:
                return
            self.checking = True
        if background:
            threading.Thread(target=self._check, daemon=True, name="q-infinite-check").start()
        else:
            self._check()

    def info(self):
        """What the page shows: the version in use and any problem with the last check."""
        if self.local:
            return {"source": "local", "folder": str(Path(self.local).expanduser()), "error": None}
        with self.lock:
            version = {key: value for key, value in (self.version or {}).items() if key != "path"}
            return {"source": "git", "branch": self.branch, **version, "checked": self.checked_at, "error": self.error}

    def modules(self):
        """``(folder, prepare_aimd, common.potcar)`` imported from the newest commit."""
        folder, prepare_aimd, potcar = self.load("prepare_aimd", "common.potcar")
        return folder, prepare_aimd, potcar

    def load(self, *names):
        """``(folder, *modules)``: the named workflow modules, imported from the newest commit."""
        folder = self.folder()
        with self.import_lock:
            if self.loaded != folder:
                self._forget(self.loaded)
                for path in (str(folder / "AIMD"), str(folder)):
                    if path not in sys.path:
                        sys.path.append(path)
                importlib.invalidate_caches()
                self.loaded = folder
            try:
                modules = [importlib.import_module(name) for name in names]
            except Exception as exc:
                self._forget(folder)
                self.loaded = None
                raise QInfiniteError(f"This Q_Infinite version could not be loaded: {exc}") from exc
        return (folder, *modules)

    def example(self, relative):
        """The file of an example figure (one of ``EXAMPLE_FILES``), or None when this server does not have it."""
        if relative not in EXAMPLE_FILES:
            return None
        if self.local:
            root = Path(self.local).expanduser()
        else:
            self.folder()  # downloads the repository the first time
            root = self.repo
        path = root / relative
        return path if path.is_file() else None

    # ------------------------------------------------------------- update
    def _check(self):
        error = None
        try:
            with self.git_lock:
                version = self._update()
        except QInfiniteError as exc:
            version, error = None, str(exc)
        with self.lock:
            if version:
                self.version = version
            self.error = error
            self.checked = monotonic()
            self.checked_at = datetime.now(timezone.utc).isoformat()
            self.checking = False

    def _update(self):
        self.base.mkdir(parents=True, exist_ok=True)
        ready = self.repo / ".git" / "masgent-ready"
        if not ready.is_file():
            remove(self.repo)  # an earlier setup stopped part way
            self.repo.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q")
            self._git("config", "core.autocrlf", "false")  # the scripts run on Linux: keep LF endings
            self._git("remote", "add", "origin", self.url)
            self._git("config", "remote.origin.promisor", "true")
            self._git("config", "remote.origin.partialclonefilter", "blob:none")
            self._git("sparse-checkout", "set", "--no-cone", *SPARSE)
            ready.write_text(LAYOUT, encoding="utf-8")
        elif ready.read_text(encoding="utf-8") != LAYOUT:  # Masgent now uses other folders
            self._git("sparse-checkout", "set", "--no-cone", *SPARSE, network=True)
            ready.write_text(LAYOUT, encoding="utf-8")
        self._git("remote", "set-url", "origin", self.url)
        tracking = f"refs/remotes/origin/{self.branch}"
        self._git("fetch", "-q", "--depth", "1", "--no-tags", "--filter=blob:none", "origin",
                  f"+refs/heads/{self.branch}:{tracking}", network=True)
        commit = self._git("rev-parse", tracking).strip()
        if self._head() != commit:
            self._git("-c", "advice.detachedHead=false", "checkout", "-q", "--force", "--detach", commit, network=True)
        return self._copy(commit)

    def _saved(self):
        """The commit downloaded before this server started, used until a check succeeds."""
        try:
            commit = self._head()
        except QInfiniteError:
            return None
        if not commit:
            return None
        folder = self.base / commit
        try:
            version = json.loads((folder / "version.json").read_text(encoding="utf-8"))
            if version.pop("layout", None) != LAYOUT:
                return None  # copied before Masgent used the current folders: wait for a check
            return {**version, "path": folder}
        except (OSError, ValueError):
            if (self.repo / ".git" / "masgent-ready").read_text(encoding="utf-8") != LAYOUT:
                return None
            with self.git_lock:
                try:
                    return self._copy(commit)
                except QInfiniteError:
                    return None

    def _head(self):
        if not (self.repo / ".git" / "masgent-ready").is_file():
            return None
        result = self._run("rev-parse", "--verify", "-q", "HEAD")
        return result.stdout.strip() if result.returncode == 0 else None

    def _copy(self, commit):
        """Copy the checked-out commit to its own folder, once."""
        target = self.base / commit
        try:
            current = json.loads((target / "version.json").read_text(encoding="utf-8")).get("layout") == LAYOUT
        except (OSError, ValueError):
            current = False
        if not current:
            date, subject = self._git("log", "-1", "--format=%cI%x00%s", commit).rstrip("\n").split("\x00", 1)
            partial = self.base / f"{commit}.partial"
            remove(partial)
            for name in FOLDERS:
                if (self.repo / name).is_dir():  # a workflow missing from this commit is reported when it is used
                    shutil.copytree(self.repo / name, partial / name, ignore=shutil.ignore_patterns("__pycache__", "examples"))
            if not (partial / "common").is_dir():
                raise QInfiniteError(f"Q_Infinite commit {commit[:7]} has no common folder.")
            version = {"commit": commit, "short": commit[:7], "date": date, "subject": subject, "layout": LAYOUT}
            (partial / "version.json").write_text(json.dumps(version, indent=2), encoding="utf-8")
            remove(target)
            partial.rename(target)
        self._prune(keep=commit)
        version = json.loads((target / "version.json").read_text(encoding="utf-8"))
        version.pop("layout", None)
        return {**version, "path": target}

    def _prune(self, keep):
        """Remove copies of older commits. Jobs hold their own copy of the files, so none needs them."""
        copies = [path for path in self.base.iterdir() if path.is_dir() and COMMIT.fullmatch(path.name)
                  and path.name != keep and path != self.loaded]
        copies.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        for path in copies[KEEP - 1:]:
            remove(path)

    def _forget(self, folder):
        """Drop the modules imported from another commit, so the next import reads the new files."""
        if folder is None:
            return
        roots = {str(folder / "AIMD"), str(folder)}
        sys.path[:] = [path for path in sys.path if path not in roots]
        for name in list(sys.modules):
            if name.split(".")[0] in MODULES:
                del sys.modules[name]

    # ---------------------------------------------------------------- git
    def _environment(self):
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
               "SSH_ASKPASS": "", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
        token = os.environ.get("MASGENT_Q_INFINITE_TOKEN")
        if token:
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader",
                       GIT_CONFIG_VALUE_0=f"Authorization: Basic {basic}")
        return env

    def _run(self, *args, network=False):
        try:
            return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", env=self._environment(),
                                  timeout=GIT_SECONDS if network else 30, stdin=subprocess.DEVNULL)
        except FileNotFoundError as exc:
            raise QInfiniteError("Git is not installed on the Masgent server, so the Q_Infinite workflow code "
                                 "cannot be downloaded.") from exc
        except subprocess.TimeoutExpired as exc:
            raise QInfiniteError(f"GitHub did not answer within {GIT_SECONDS} s while Masgent was checking for "
                                 "Q_Infinite updates.") from exc

    def _git(self, *args, network=False):
        result = self._run(*args, network=network)
        if result.returncode == 0:
            return result.stdout
        message = result.stderr.strip()
        if network and re.search(r"authenticat|could not read (username|password)|repository not found|"
                                 r"permission denied|403|terminal prompts disabled", message, re.I):
            raise QInfiniteError("Masgent could not read the private Q_Infinite repository. Sign in to GitHub with "
                                 "git on the Masgent server (an account that can open the repository), or set "
                                 "MASGENT_Q_INFINITE_TOKEN to a read-only token.")
        if network and re.search(r"could not resolve|unable to access|timed out|connection", message, re.I):
            raise QInfiniteError("Masgent could not reach GitHub to check for Q_Infinite updates.")
        if "couldn't find remote ref" in message.lower():
            raise QInfiniteError(f"The Q_Infinite repository has no branch named {self.branch}.")
        if network and "does not appear to be a git repository" in message:
            raise QInfiniteError(f"There is no Q_Infinite repository at {self.url}. Check MASGENT_Q_INFINITE_REPO.")
        first = next((line for line in message.splitlines() if line.strip()), f"exit status {result.returncode}")
        raise QInfiniteError(f"git {args[0]} failed while reading Q_Infinite: {first[:300]}")
