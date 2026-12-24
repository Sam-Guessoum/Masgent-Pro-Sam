"""Read the Slurm queue and estimate when AIMD and NEB jobs will finish.

``probe_script`` is the one read-only shell script run on the cluster; everything else turns its
output into plain data. Finish times come from the measured time per MD step. Slurm itself only
knows the time limit, and an AIMD run that reaches it is requeued and carries on.
"""
import json
import math
import re
import shlex
from datetime import datetime, timedelta, timezone

STOP_EARLY = 20 * 60  # VASP is told to stop this long before the time limit (walltime_signal_seconds)
MIN_STEPS = 3  # fewer steps than this say little about the speed
FIELDS = ("id", "state", "partition", "nodes", "cpus", "elapsed", "left", "limit", "start", "reason", "name")
QUEUE_FORMAT = "%i|%T|%P|%D|%C|%M|%L|%l|%S|%r|%j"  # the name is last because it may contain "|"
IN_PROGRESS = {"RUNNING", "COMPLETING", "SUSPENDED", "STOPPED"}
REASONS = {
    "Resources": "Next in line, waiting for free nodes",
    "Priority": "Waiting behind higher-priority jobs",
    "Dependency": "Starts after an earlier job finishes",
    "BeginTime": "Restarting shortly",
    "JobArrayTaskLimit": "Waiting for another task of this job",
    "ReqNodeNotAvail": "The nodes it needs are not available",
    "PartitionDown": "The partition is down",
    "PartitionTimeLimit": "Wall time is longer than the partition allows",
    "DependencyNeverSatisfied": "Will not start: the job it depends on failed",
}


# Bash functions that find a Slurm client the cluster's controller accepts. Sites provide it in different
# ways (always in PATH, only in interactive shells, or as a module), and an old client can come first.
FIND_SLURM = r"""
slurm_works() { timeout 30 "$1/squeue" -h -u "$(id -un)" </dev/null >/dev/null 2>&1; }
try_slurm() {  # source, folder, SLURM_CONF
    [[ -x $2/sbatch && -x $2/squeue && $slurm_seen != *":$2|$3:"* ]] || return 1
    slurm_seen+="$2|$3:"
    if (if [[ -n $3 ]]; then export SLURM_CONF="$3"; fi; slurm_works "$2"); then
        slurm_bin=$2; slurm_conf=$3; return 0
    fi
    slurm_tried+="  $2 ($1): $("$2/sbatch" --version 2>&1 | tail -n 1)"$'\n'
    return 1
}
find_slurm() {  # sets slurm_bin and slurm_conf, or leaves slurm_bin empty; slurm_tried lists every attempt
    slurm_bin=""; slurm_conf=""; slurm_tried=""; slurm_seen=:
    local name found
    for name in $(type -aP sbatch); do try_slurm "login shell" "${name%/*}" "${SLURM_CONF:-}" && return 0; done
    for name in $(ps -eo args 2>/dev/null | sed -nE 's#^(/[^ ]*)/sbin/(slurmd|sackd|slurmctld)( .*)?$#\1/bin#p'); do
        try_slurm "Slurm service" "$name" "" && return 0; done
    for name in /usr/bin /usr/local/bin /opt/slurm/bin /opt/slurm/*/bin /usr/local/slurm/bin /usr/local/slurm/*/bin \
        /cm/shared/apps/slurm/*/bin /cm/local/apps/slurm/*/bin; do try_slurm "usual folder" "$name" "" && return 0; done
    # setsid: an interactive shell must not wait for a terminal.
    found=$(setsid -w timeout 30 bash -lic 'p=$(type -P sbatch) && echo "@slurm|${p%/*}|$SLURM_CONF"' </dev/null 2>/dev/null | grep '^@slurm|')
    IFS='|' read -r _ name found <<< "$found"
    [[ -n $name ]] && try_slurm "interactive shell" "$name" "$found" && return 0
    for name in $(module -t avail slurm 2>&1 | sed 's/(.*//' | grep -E '^slurm[^ :]*$' | sort -rV | head -n 10); do
        found=$(module load "$name" >/dev/null 2>&1; p=$(type -P sbatch) && echo "${p%/*}|${SLURM_CONF:-}")
        [[ -n $found ]] && try_slurm "module $name" "${found%%|*}" "${found#*|}" && return 0; done
    return 1
}
"""


class QueueError(Exception):
    """The cluster did not return a usable queue."""


# -------------------------------------------------------------- asking the cluster
# Stages of an NEB job: (key, label). Their Slurm IDs and completion markers are files in the job's neb folder.
NEB_STAGES = (("Initial", "Initial endpoint relaxation"), ("Final", "Final endpoint relaxation"),
              ("Bulk", "Perfect cell relaxation"), ("neb", "CI-NEB band"), ("htst-Initial", "Frequencies at the initial state"),
              ("htst-Saddle", "Frequencies at the saddle"), ("transport", "Transport analysis"))
NEB_PROBE = r"""
idf() { [ -s "$2" ] || return 0; local v; v=$(tr -dc '0-9' < "$2" | head -c 20); [ -n "$v" ] && { echo "$m id $1 $v"; acct+="$v,"; }; return 0; }
mark() { [ -e "$2" ] && echo "$m done $1"; return 0; }
ionic() { [ -r "$2" ] && echo "$m ionic $1 $(stat -c %Y "$2") $(grep -c ' F= ' "$2")"; return 0; }
nebjob() {
    local d="$2/neb" s
    for s in Initial Final Bulk; do idf "$1 $s" "$d/$s/job.id"; mark "$1 $s" "$d/$s/endpoint.completed"; ionic "$1 $s" "$d/$s/OSZICAR"; done
    idf "$1 neb" "$d/neb.job.id"; mark "$1 neb" "$d/neb.completed"; ionic "$1 neb" "$d/01/OSZICAR"
    for s in Initial Saddle; do idf "$1 htst-$s" "$d/HTST/$s/job.id"; mark "$1 htst-$s" "$d/HTST/$s/frequency.completed"; done
    idf "$1 transport" "$d/HTST/transport.job.id"; mark "$1 transport" "$d/transport.completed"
    show "$1 neb-summary" "$d/neb_summary.json"; show "$1 transport-summary" "$d/transport_summary.json"
}
"""


def job_ids(job):
    """Every Slurm ID Masgent knows for a job, as strings."""
    values = [job.get(key) for key in ("array_job_id", "analysis_job_id")]
    values += [(job.get("live") or {}).get(key) for key in ("array_job_id", "analysis_job_id")]
    values += list(job.get("slurm_ids") or [])
    values += [stage.get("job_id") for stage in (job.get("live") or {}).get("stages", [])]
    return list(dict.fromkeys(str(value) for value in values if re.fullmatch(r"\d+", str(value or ""))))


def probe_script(marker, jobs):
    """Shell script that prints the user's queue and the progress files of ``jobs``."""
    ids = [value for job in jobs if job.get("workflow", "aimd") == "aimd" for value in job_ids(job)]
    lines = [
        "export LC_ALL=C SLURM_TIME_FORMAT=standard",
        "type module >/dev/null 2>&1 || source /etc/profile",
        FIND_SLURM,
        'find_slurm && { export PATH="$slurm_bin:$PATH"; [ -n "$slurm_conf" ] && export SLURM_CONF="$slurm_conf"; }',
        f"m={shlex.quote(marker)}",
        'echo; echo "$m now"; date "+%s %z"',
        f'echo "$m queue"; squeue -h -r -u "$(id -un)" -o {shlex.quote(QUEUE_FORMAT)} 2>&1; echo "$m queue-status $?"',
        'show() { [ -r "$2" ] && { echo "$m file $1 $(stat -c %Y "$2")"; cat "$2"; echo; }; }',
        'steps() { [ -r "$2" ] && echo "$m steps $1 $(stat -c %Y "$2") $(grep -c "T= .*E=" "$2")"; }',
        'job() { show "$1 submission" "$2/AIMD/submission.json"; for r in "$2"/AIMD/runs/T*; do n=${r##*/}; '
        'show "$1 $n" "$r/state.json"; steps "$1 $n" "$r/OSZICAR"; done; }',
        NEB_PROBE,
        f"acct={shlex.quote(''.join(value + ',' for value in ids))}",
    ]
    lines += [f"{'nebjob' if job.get('workflow') == 'neb' else 'job'} {index} {shlex.quote(job['remote_dir'])}"
              for index, job in enumerate(jobs)]
    lines.append('[ -n "$acct" ] && { echo "$m accounting"; sacct -n -P -X -j "${acct%,}" -o JobID,State 2>/dev/null; }')
    return "\n".join([*lines, 'echo "$m end"'])


def seconds(text):
    """Slurm durations: ``days-hours:minutes:seconds`` with the leading parts optional. None if not a time."""
    match = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text)
    if not match:
        return None
    days, hours, minutes, secs = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + secs


def parse_probe(output, marker):
    """Split the script's output into the queue, accounting states and progress files."""
    sections = []
    for line in output.splitlines():
        if line.startswith(marker + " "):
            sections.append((line[len(marker) + 1:].split(), []))
        elif sections:
            sections[-1][1].append(line)
    data = {"now": None, "queue": {}, "accounting": {}, "files": {}, "steps": {}, "ids": {}, "done": set(), "ionic": {}}
    status, queue_lines = None, []
    zone = timezone.utc
    for head, lines in sections:
        kind, rest = head[0], head[1:]
        if kind == "now":
            match = re.fullmatch(r"(\d+) ([+-])(\d\d)(\d\d)", lines[0].strip()) if lines else None
            if match:
                offset = timedelta(hours=int(match[3]), minutes=int(match[4]))
                zone = timezone(offset if match[2] == "+" else -offset)
                data["now"] = int(match[1])
        elif kind == "queue":
            queue_lines = lines
        elif kind == "queue-status":
            status = rest[0]
        elif kind == "accounting":
            for line in lines:
                job_id, _, state = line.partition("|")
                if state:
                    data["accounting"][job_id] = state.split()[0]  # "CANCELLED by 1234"
        elif kind == "file" and len(rest) == 3 and rest[2].isdigit():
            try:
                content = json.loads("\n".join(lines))
            except ValueError:
                continue  # caught while being replaced; the next refresh reads it
            if isinstance(content, dict):
                data["files"][int(rest[0]), rest[1]] = (content, int(rest[2]))
        elif kind == "steps" and len(rest) == 4 and rest[2].isdigit() and rest[3].isdigit():
            data["steps"][int(rest[0]), rest[1]] = (int(rest[3]), int(rest[2]))
        elif kind == "id" and len(rest) == 3 and rest[0].isdigit() and rest[2].isdigit():
            data["ids"][int(rest[0]), rest[1]] = rest[2]
        elif kind == "done" and len(rest) == 2 and rest[0].isdigit():
            data["done"].add((int(rest[0]), rest[1]))
        elif kind == "ionic" and len(rest) == 4 and rest[0].isdigit() and rest[2].isdigit() and rest[3].isdigit():
            data["ionic"][int(rest[0]), rest[1]] = (int(rest[3]), int(rest[2]))
    if data["now"] is None or status is None or not sections or sections[-1][0] != ["end"]:
        raise QueueError("The cluster did not answer the queue request completely.")
    if status != "0":
        detail = next((line.strip() for line in queue_lines if line.strip()), "no details were given")
        raise QueueError(f"Slurm could not list the queue: {detail[:200]}")
    for line in queue_lines:
        values = line.split("|", len(FIELDS) - 1)
        if len(values) != len(FIELDS):
            continue
        row = dict(zip(FIELDS, (value.strip() for value in values)))
        for key in ("elapsed", "left", "limit"):
            row[key] = seconds(row[key])
        try:
            row["start"] = datetime.fromisoformat(row["start"]).replace(tzinfo=zone).timestamp()
        except ValueError:
            row["start"] = None  # "N/A" until Slurm has planned the job
        data["queue"][row["id"]] = row
    return data


# ------------------------------------------------------------------ estimates
def iso(moment):
    return None if moment is None else datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


def explain(reason):
    if not reason or reason in {"None", "(null)"}:
        return ""
    return REASONS.get(reason.split(",")[0].strip("()"), reason.replace("_", " "))


def count(value):
    return value if type(value) is int and value >= 0 else 0


def describe_run(index, temperature, target, array_id, data, job_index, previous):
    """State, completed steps and measured speed of one temperature."""
    name = f"T{temperature:04d}"
    state, state_written = data["files"].get((job_index, name), ({}, None))
    row = data["queue"].get(f"{array_id}_{index}")
    run = {"temperature": temperature, "steps": min(count(state.get("completed_steps")), target), "target": target,
           "seconds_per_step": previous.get("seconds_per_step"), "note": "", "row": row}
    if state.get("status") == "complete":
        return {**run, "state": "complete", "steps": target}
    if state.get("status") == "failed":
        return {**run, "state": "failed", "note": str(state.get("error") or "The run failed.")[:300]}
    if row is None:
        ended = data["accounting"].get(f"{array_id}_{index}")
        note = {None: "It is no longer in the Slurm queue.", "COMPLETED": "It ended before reaching the target steps."}
        return {**run, "state": "stopped", "note": note.get(ended, f"Slurm ended it: {str(ended).lower().replace('_', ' ')}.")}
    if row["state"] not in IN_PROGRESS:
        return {**run, "state": "pending", "note": explain(row["reason"])}
    steps, last_step = data["steps"].get((job_index, name), (0, None))
    # state.json is rewritten as each segment starts, so its time is when VASP was launched.
    if state.get("status") == "running" and steps:
        run["steps"] = min(run["steps"] + steps, target)
        if steps >= MIN_STEPS and last_step > state_written:
            run["seconds_per_step"] = round((last_step - state_written) / steps, 2)
    return {**run, "state": "running"}


def add_finish(run, rate, now):
    """Set ``finish`` and what it is based on: the measured speed, or only Slurm's time limit."""
    run.update(finish=None, basis=None, start=None, restarts=0)
    row = run.pop("row")
    if run["state"] not in {"running", "pending"}:
        return
    running = run["state"] == "running"
    run["start"] = row["start"]
    limit, left = row["limit"], row["left"] if running else row["limit"]
    begin = now if running else row["start"] and max(row["start"], now)
    if rate:
        need = (run["target"] - run["steps"]) * rate
        run["remaining_seconds"] = round(need)
        usable = None if left is None else max(0, left - STOP_EARLY)
        if usable is not None and need > usable:
            run["restarts"] = math.ceil((need - usable) / max(60, limit - STOP_EARLY)) if limit else 1
        if begin:
            run.update(finish=begin + need, basis="measured")
    elif begin and left is not None:
        run.update(finish=begin + left, basis="limit")


def job_live(job, job_index, data):
    """Progress of one submitted job, ready to store and send to the browser."""
    record, _ = data["files"].get((job_index, "submission"), ({}, None))
    # A job resumed by hand on the cluster gets new Slurm IDs, which submission.json records.
    ids = [str(record.get(key) or job.get(key) or "") for key in ("array_job_id", "analysis_job_id")]
    summary, now = job["summary"], data["now"]
    before = {run["temperature"]: run for run in (job.get("live") or {}).get("runs", [])}
    runs = [describe_run(index, temperature, summary["steps"], ids[0], data, job_index, before.get(temperature, {}))
            for index, temperature in enumerate(summary["temperatures"])]
    rates = [run["seconds_per_step"] for run in runs if run["seconds_per_step"]]
    typical = sum(rates) / len(rates) if rates else None  # every temperature has the same cell
    for run in runs:
        add_finish(run, run["seconds_per_step"] or typical, now)

    states = {run["state"] for run in runs}
    analysis = data["queue"].get(ids[1])
    analysis_ended = data["accounting"].get(ids[1])
    problems = states & {"failed", "stopped"}
    note = ""
    if "running" in states:
        state = "running"
    elif "pending" in states:
        state = "pending"
    elif analysis and analysis["reason"] != "DependencyNeverSatisfied":
        state = "analysing"
    elif problems:
        state, note = "failed", "Some temperatures did not finish."
    elif analysis_ended and analysis_ended not in {"COMPLETED", "PENDING", "RUNNING", "COMPLETING", "REQUEUED"}:
        state, note = "failed", f"The MD runs finished but the analysis job ended as {analysis_ended.lower().replace('_', ' ')}."
    else:
        state = "finished"

    waiting = [run for run in runs if run["state"] in {"running", "pending"}]
    known = bool(waiting) and all(run["finish"] for run in waiting)
    finish = max(run["finish"] for run in waiting) if known else None
    basis = ("measured" if all(run["basis"] == "measured" for run in waiting) else "limit") if known else None
    for run in runs:
        run.update(finish=iso(run["finish"]), start=iso(run["start"]))
    return {"checked": iso(now), "state": state, "note": note, "finish": iso(finish), "basis": basis,
            "restarts": max((run["restarts"] for run in waiting), default=0), "runs": runs,
            "array_job_id": ids[0], "analysis_job_id": ids[1]}


def other_jobs(data, known):
    """The user's Slurm jobs that Masgent did not submit; waiting tasks of one array share a row."""
    rows = {}
    for row in data["queue"].values():
        base = row["id"].split("_")[0]
        if base in known:
            continue
        waiting = row["state"] == "PENDING"
        key = (base, "PENDING") if waiting else row["id"]
        if key in rows:
            rows[key]["tasks"] += 1
            continue
        begin = row["start"] if waiting else data["now"]
        left = row["limit"] if waiting else row["left"]
        rows[key] = {"id": base if waiting else row["id"], "name": row["name"], "state": row["state"].lower(), "tasks": 1,
                     "partition": row["partition"], "nodes": row["nodes"], "cpus": row["cpus"], "elapsed": row["elapsed"],
                     "start": iso(row["start"]), "reason": explain(row["reason"]),
                     "limit_end": iso(begin + left) if begin and left is not None else None}
    return list(rows.values())[:200]


def neb_live(job, job_index, data):
    """Progress of one NEB job: each stage's Slurm state, and the barrier once the band has converged."""
    summary, now = job["summary"], data["now"]
    limits = {"Initial": summary.get("endpoint_nsw"), "Final": summary.get("endpoint_nsw"),
              "Bulk": summary.get("endpoint_nsw"), "neb": summary.get("neb_nsw")}
    stages = []
    for key, label in NEB_STAGES:
        if key == "Bulk" and not summary.get("bulk"):
            continue
        job_id = data["ids"].get((job_index, key))
        row = data["queue"].get(job_id) if job_id else None
        ended = data["accounting"].get(job_id) if job_id else None
        steps, _ = data["ionic"].get((job_index, key), (None, None))
        stage = {"key": key, "label": label, "job_id": job_id, "steps": steps, "limit_steps": limits.get(key),
                 "note": "", "finish": None, "start": None}
        if (job_index, key) in data["done"]:
            stage["state"] = "complete"
        elif row and row["state"] in IN_PROGRESS:
            stage["state"] = "running"
            if row["left"] is not None:
                stage["finish"] = iso(now + row["left"])
        elif row:
            stage.update(state="pending", note=explain(row["reason"]), start=iso(row["start"]))
            if row["start"] and row["limit"]:
                stage["finish"] = iso(max(row["start"], now) + row["limit"])
        elif job_id and ended in {None, "COMPLETED"}:
            stage.update(state="stopped", note="It ended before converging. Rerun the stage to continue from its last structure."
                         if ended else "It is no longer in the Slurm queue.")
        elif job_id:
            stage.update(state="failed", note=f"Slurm ended it: {ended.lower().replace('_', ' ')}.")
        else:
            stage["state"] = "waiting"
        stages.append(stage)

    by_key = {stage["key"]: stage for stage in stages}
    states = {stage["state"] for stage in stages}
    note = ""
    if by_key["transport"]["state"] == "complete":
        state = "finished"
    elif "running" in states:
        state = "running"
    elif "pending" in states:
        state = "pending"
    elif states & {"failed", "stopped"}:
        state, note = "failed", "A stage did not finish. Its note says why."
    elif by_key["neb"]["state"] == "complete":
        state, note = "paused", "The NEB band has converged. Start the frequency and transport stage to get the rates."
    else:
        state = "pending"
    current = next((stage for stage in stages if stage["state"] in {"running", "pending"}), None)
    results = {}
    neb_summary, _ = data["files"].get((job_index, "neb-summary"), ({}, None))
    transport, _ = data["files"].get((job_index, "transport-summary"), ({}, None))
    for key in ("forward_barrier_eV", "reverse_barrier_eV", "endpoint_delta_eV", "highest_image"):
        if isinstance(neb_summary.get(key), (int, float)):
            results[key] = neb_summary[key]
    for key in ("vineyard_prefactor_Hz", "saddle_imaginary_frequency_THz", "equivalent_hops", "charge_number"):
        if isinstance(transport.get(key), (int, float)):
            results[key] = transport[key]
    return {"checked": iso(now), "state": state, "note": note, "workflow": "neb", "stages": stages, "results": results,
            "current": current and current["label"], "finish": current and current["finish"], "basis": "limit" if current else None}
