# Masgent React workspace

The React workspace browses materials databases, prepares crystal structures and VASP inputs, and runs ML potential simulations through the Python job manager. The Results Library shows run status, plots, structures and downloadable files.

## Run locally

From the repository root, install `web/requirements.txt` in a Python 3.12 environment and build the frontend with `npm --prefix web ci` and `npm --prefix web run build`.

Set these environment variables before starting the server.

| Variable | Value |
| --- | --- |
| `MASGENT_WEB_PASSWORD` | Random shared password of at least 20 characters |
| `MASGENT_WEB_SESSION_KEY` | Separate random secret of at least 32 characters |
| `MASGENT_WEB_LOCAL_HTTP` | `1` for local HTTP development only |

Run `gunicorn --bind 127.0.0.1:8080 --workers 1 --threads 4 'web.server:create_app()'` and open http://127.0.0.1:8080.

## Host the workspace

Build from the repository root with `docker build -f web/Dockerfile -t masgent-web .`. Deploy the container to an HTTPS host with one replica, leaving `MASGENT_WEB_LOCAL_HTTP` unset. Configure the two secrets on the host and mount a writable persistent volume at `/data` for container UID 10001. The app listens on port 8080. Anyone with the password shares the same workspace and run history.

The GitHub repository stores the source. An HTTPS container host runs the server, authenticates requests and executes the simulation workers.

## All sources search

Choose **All sources** in the catalog list to search the bundled crystals, Materials Project, OQMD, AFLOW, Alexandria and NOMAD together. Results appear as each catalog answers; OQMD can take a minute. Records are combined when they have the same reduced formula and space group and pymatgen's `StructureMatcher` maps one onto the other with volumes per atom within 10%. Magnetic order is not compared. Each combined material keeps all its source records, and you choose which one to preview or simulate. Results are ordered closest first: fewest elements, then the simplest formula, then crystals found in the most sources.

Searching an element, by typing its symbol or selecting it in the periodic table, lists materials that contain it. Each catalog is read in order of element count, pure elements first, up to 200 records per element count. A search reads 100 records per catalog. **Load more records** raises this in steps to 500. Crystals with more than 200 sites, or with unreadable geometry, are listed without being compared. Without `MP_API_KEY` the search covers the other catalogs. Record IDs are looked up only in the catalog they belong to.

## AIMD jobs on the cluster

**DFT workflows → AIMD: generate** builds an AIMD job from a form, shows its files for review, then uploads it to the WPI Turing cluster and submits it to Slurm. It uses the scripts in `Q_Infinite/AIMD` and `Q_Infinite/common`; defaults come from the `wpi` profile in `Q_Infinite/common/cluster_profiles.json`. POTCARs are read from a library folder on the cluster, so none is needed on this server.

Each user connects with their own cluster username and password. The password is used once and not stored. The connection belongs to that browser session and closes on sign-out or after 30 idle minutes (an open job queue page counts as use). The server must be able to reach the cluster (campus network or VPN) and must already trust its host key: run `ssh turing.wpi.edu` once on the server, or point `MASGENT_HPC_KNOWN_HOSTS` at a `known_hosts` file.

**Job queue** (top bar) shows the status and expected completion of each cluster job, the user's other Slurm jobs and the runs on this server. While connected it runs `squeue`, `sacct` and reads each job's `state.json` and `OSZICAR` every 30 seconds; otherwise it shows the last saved progress. Expected completion comes from the measured time per MD step. Before any steps are measured the page shows Slurm's time limit instead, and labels it as a limit. Waiting time between segments is not predicted.

| Variable | Default |
| --- | --- |
| `MASGENT_HPC_HOST` | `turing.wpi.edu` |
| `MASGENT_HPC_PORT` | `22` |
| `MASGENT_HPC_KNOWN_HOSTS` | Optional extra `known_hosts` file, needed in Docker |

If the VASP module also loads another Slurm version, as on Turing, the job uses the first Slurm client it finds that the cluster's controller accepts. It looks in the login shell, the usual install folders, an interactive shell and the `slurm` modules.

## Materials Project and ML potentials

Set `MP_API_KEY` as a host secret to enable the authenticated Materials Project catalog. Browse by formula, material ID, or periodic-table elements. Result pages fetch crystal coordinates on demand.

The default container includes CHGNet and CPU PyTorch. To run CHGNet locally, install CPU PyTorch with `python -m pip install torch --index-url https://download.pytorch.org/whl/cpu`, then install the model with `python -m pip install -r web/requirements-mlp.txt`. A container built with `--build-arg INSTALL_CHGNET=0` omits the engine. Other engines require their corresponding Python packages and model weights.

To verify the setup, open **ML potentials**, choose the bundled **fcc Al (mp-134)** structure, select **CHGNet** and **Geometry relaxation**, and run the job. The Results Library shows the energy, optimization history, and the relaxed crystal. The same tab supports equation of state, elastic constants, and molecular dynamics.

## Institution-hosted workspaces

The **Compute connections** panel links to WPI Turing's Open OnDemand portal by
default. WPI users need an active Turing account and campus network or VPN access.
A portal link is only a starting point. To return users directly to MASGent after
institutional sign-in, the institution must provision MASGent and supply an
approved launch URL that preserves the destination through sign-in.

Configure the public launcher with `MASGENT_WEB_CLUSTER_OPTIONS`, a JSON array
of objects with `name`, `url` (HTTPS), and optional `portal_only`. Keep
`portal_only` true for a generic portal. Omit it for an approved MASGent
launch URL. Only operators configure these URLs.

On the institution's side, deploy one MASGent process per user inside an
allocated compute session, using a private persistent directory as that user.
The local worker runs inside that same allocation. Start with these settings.

| Setting | Value |
| --- | --- |
| `MASGENT_WEB_AUTH` | `remote-user` |
| `MASGENT_WEB_CLUSTER_NAME` | Display name, such as `WPI Turing` |
| `MASGENT_WEB_DATA` | Persistent directory owned by the current Unix user with mode `0700` |
| `MASGENT_WEB_DEVICE` | `auto` with a compatible GPU runtime, or `cpu` |

The institution's trusted WSGI integration must populate `REMOTE_USER` with
the mapped Unix username on every request. The app checks this against the
effective process owner. Do not populate it from a client header. Restrict
direct access and use a trusted proxy that strips untrusted identity headers.
Serve the workspace at a URL ending in a slash and route the workspace's
relative API and asset paths to the same process. The launch URL should open
the institution-managed session, which handles sign-in and sign-out.

For a personal GPU workspace or a cluster that supports SSH forwarding, run
the existing password-protected app on loopback, with `MASGENT_WEB_DEVICE=auto`
and a compatible GPU-enabled PyTorch installation. For HPC, start it inside
an approved scheduler allocation and use the institution's supported forwarding
procedure. Use a separate MASGent workspace password and a private data directory.
The default Docker image installs CPU PyTorch. Cluster jobs consume the current
allocation and stop when it ends. This mode does not create a fresh Slurm
allocation for each browser submission.
