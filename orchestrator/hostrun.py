"""The host runner: how the web page runs `lfo` commands it cannot run itself.

The web container has no Docker socket, by design, and the commands that start or stop containers need one. So the
page never runs a command: it leaves a request file in `runs/host-queue/` (the repository's runs folder is mounted
writable into the container), and on the host a systemd path unit (`lfo-host-runner.path`) starts a short dispatcher
(`python -m orchestrator.hostrun dispatch`) whenever that folder is not empty. The dispatcher

1. re-validates every request against the command catalogue (`commands.build_argv`: the command must exist and be run
   from the page, every argument must match its kind, a named id must exist, a typed confirmation must match), and
   checks the command's lock (one GPU switch at a time);
2. starts each accepted request as its own transient user unit (`systemd-run --user --unit lfo-job-<id>`), running
   `bin/lfo-host-job.sh`, which runs `./lfo <argv>` and records the exit code;
3. removes the request, and exits.

Every command goes this way, the ones that run in the container too (./lfo sends them there): a long evaluation in
one of the page's four request threads would take a quarter of the page with it, and ./lfo already knows where each
command runs. Why a unit per job: a dispatcher that ran jobs itself would hold the queue for the length of a three-hour
bulk run (a stop request included), and one that started them in the background would lose them when its own oneshot
unit ended (systemd kills what is left in a unit's control group). Why a request folder rather than a host service:
a second listening port would need its own authentication kept right; a folder needs none.

Each job is files in `runs/host-jobs/`, so a restarted page (or dispatcher) still knows every job: `<id>.json` (what,
who, when; `rejected` with the reason when refused), `<id>.log` (everything the command printed, written by systemd),
`<id>.exit` (the exit code). The page reads them; only the dispatcher writes `<id>.json`.

Stopping: stopping a unit ends `docker compose exec`, but not the process it started inside the container (tested
14 September 2026), so ./lfo passes the job id into the container as LFO_JOB_ID and a stop also ends the processes
there that carry it.

This is a correctness boundary (argv from the catalogue, no shell), not the security boundary: the page is by function
a remote control for this machine, and its login is what keeps others out.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .commands import BY_ID, Refused, build_argv

MAX_REQUEST_BYTES = 64_000
KEEP_JOBS = 300
RUNNER_WAIT_S = 8  # a request still queued after this long means the dispatcher did not start
_JOB_ID = re.compile(r"\d{8}-\d{6}-\d{6}-[0-9a-f]{4}")


def queue_dir(root: Path) -> Path:
    return Path(root) / "runs" / "host-queue"


def jobs_dir(root: Path) -> Path:
    return Path(root) / "runs" / "host-jobs"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(now: Optional[datetime] = None) -> str:
    """Sortable by time to the microsecond (ids made in the same second once sorted by their random suffix)."""
    return (now or _now()).strftime("%Y%m%d-%H%M%S-%f-") + uuid.uuid4().hex[:4]


def _paths(root: Path, job_id: str) -> tuple[Path, Path, Path]:
    if not _JOB_ID.fullmatch(job_id or ""):
        raise KeyError(job_id)
    d = jobs_dir(root)
    return d / f"{job_id}.json", d / f"{job_id}.log", d / f"{job_id}.exit"


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def label(command_id: str, argv: list[str]) -> str:
    return "lfo " + " ".join(argv) if argv else BY_ID[command_id].usage()


# ---------------------------------------------------------------------------------------------------- the page's side

def _held(root: Path, lock: str) -> Optional[dict]:
    """A queued or running job holding a lock, if any."""
    for j in list_jobs(root, limit=KEEP_JOBS):
        if j["state"] in ("queued", "running", "stopping") and j.get("lock") == lock:
            return j
    return None


def check_confirmation(command_id: str, values: dict, confirm: Optional[str]) -> None:
    cmd = BY_ID[command_id]
    word = cmd.typed_word(values)
    if word is not None and (confirm or "").strip() != word:
        raise Refused(f"type {word!r} to confirm {cmd.usage()}")


def request(root: Path, command_id: str, values: dict, tools_root: Path, confirm: Optional[str] = None, requested_by: str = "web") -> dict:
    """Validate a request (so the page answers at once) and leave it for the dispatcher. Returns the queued job."""
    argv = build_argv(command_id, values, root, tools_root)
    check_confirmation(command_id, values, confirm)
    cmd = BY_ID[command_id]
    if cmd.lock and (busy := _held(root, cmd.lock)):
        raise Refused(f"{busy['label']} is still {busy['state']}; wait for it or stop it first")
    job_id = new_id()
    doc = {"id": job_id, "action": "run", "command": command_id, "values": values, "confirm": confirm, "requested_by": requested_by,
           "requested_at": _now().isoformat(timespec="seconds"), "label": label(command_id, argv), "lock": cmd.lock}
    tmp = jobs_dir(root) / f".{job_id}.request.tmp"  # written outside the queue: the path unit fires on any entry
    tmp.parent.mkdir(parents=True, exist_ok=True)
    queue_dir(root).mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    os.replace(tmp, queue_dir(root) / f"{job_id}.json")
    return get(root, job_id)


def request_stop(root: Path, job_id: str, requested_by: str = "web") -> None:
    job = get(root, job_id)
    if job["state"] not in ("running", "queued"):
        raise Refused(f"{job['label']} is {job['state']}, not running")
    stop_id = new_id()
    tmp = jobs_dir(root) / f".{stop_id}.request.tmp"
    tmp.write_text(json.dumps({"id": stop_id, "action": "stop", "job": job_id, "requested_by": requested_by,
                               "requested_at": _now().isoformat(timespec="seconds")}), encoding="utf-8")
    os.replace(tmp, queue_dir(root) / f"{stop_id}.json")


def get(root: Path, job_id: str, now: Optional[datetime] = None) -> dict:
    """A job's state from its files: queued, rejected, running, stopping, stopped, done, failed or lost."""
    meta_p, log_p, exit_p = _paths(root, job_id)
    if meta_p.exists():
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
    else:
        q = queue_dir(root) / f"{job_id}.json"
        if not q.exists():
            raise KeyError(job_id)
        try:
            req = json.loads(q.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            req = {}
        age = ((now or _now()) - datetime.fromisoformat(req["requested_at"])).total_seconds() if req.get("requested_at") else 0
        return {"id": job_id, "command": req.get("command"), "values": req.get("values") or {}, "label": req.get("label", job_id), "lock": req.get("lock"), "state": "queued",
                "requested_at": req.get("requested_at"), "runner_missing": age > RUNNER_WAIT_S, "exit_code": None, "log_bytes": 0}
    code = None
    if exit_p.exists() and exit_p.read_text(encoding="utf-8").strip():
        try:
            code = int(exit_p.read_text(encoding="utf-8").strip())
        except ValueError:
            code = -1
    if meta.get("rejected"):
        state = "rejected"
    elif meta.get("lost"):
        state = "lost"
    elif meta.get("stopped"):
        state = "stopped" if code is not None else "stopping"
    elif code is None:
        state = "running"
    else:
        state = "done" if code == 0 else "failed"
    finished = datetime.fromtimestamp(exit_p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds") if exit_p.exists() else None
    return {**meta, "state": state, "exit_code": code, "finished": finished, "runner_missing": False,
            "log_bytes": log_p.stat().st_size if log_p.exists() else 0}


def list_jobs(root: Path, limit: int = 50) -> list[dict]:
    ids = {p.stem for p in jobs_dir(root).glob("*.json") if _JOB_ID.fullmatch(p.stem)}
    for p in queue_dir(root).glob("*.json"):
        try:
            if _JOB_ID.fullmatch(p.stem) and json.loads(p.read_text(encoding="utf-8")).get("action") == "run":
                ids.add(p.stem)
        except (OSError, json.JSONDecodeError):
            continue
    out = []
    for i in sorted(ids, reverse=True)[:limit]:
        try:
            out.append(get(root, i))
        except (KeyError, OSError, json.JSONDecodeError):
            continue  # removed between the listing and the read
    return out


def read_log(root: Path, job_id: str, offset: int = 0, limit: int = 200_000) -> dict:
    _, log_p, _ = _paths(root, job_id)
    if not log_p.exists():
        return {"text": "", "next": max(0, offset)}
    with open(log_p, "rb") as fh:
        fh.seek(max(0, offset))
        data = fh.read(limit)
    # progress bars rewrite one line with carriage returns; the page wants lines
    return {"text": data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n"), "next": max(0, offset) + len(data)}


def runner_seen(root: Path) -> Optional[str]:
    p = jobs_dir(root) / "runner.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("at")
    except (OSError, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------------------------------------------- the host's side

def unit_name(job_id: str) -> str:
    return f"lfo-job-{job_id}"


def launch(root: Path, job_id: str, argv: list[str], on_host: bool, run: Callable = subprocess.run) -> None:
    """Start one job as its own transient user unit; raises RuntimeError when systemd refuses."""
    _, log_p, exit_p = _paths(root, job_id)
    env = ["-E", "PYTHONUNBUFFERED=1", "-E", f"LFO_JOB_ID={job_id}"] + (["-E", "LFO_ON_HOST=1"] if on_host else [])
    cmd = ["systemd-run", "--user", f"--unit={unit_name(job_id)}", "--collect", "--quiet", "-p", f"WorkingDirectory={root}",
           "-p", f"StandardOutput=append:{log_p}", "-p", f"StandardError=append:{log_p}", *env,
           str(Path(root) / "bin" / "lfo-host-job.sh"), str(exit_p), str(Path(root) / "lfo"), *argv]
    r = run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"systemd-run refused: {(r.stderr or r.stdout).strip()[-300:]}")


def unit_active(job_id: str, run: Callable = subprocess.run) -> bool:
    r = run(["systemctl", "--user", "is-active", unit_name(job_id)], capture_output=True, text=True, timeout=30)
    return r.stdout.strip() in ("active", "activating", "deactivating", "reloading")


def stop_job(root: Path, meta: dict, run: Callable = subprocess.run) -> None:
    """End the processes a container command started inside the container, then the unit (which ends everything on the host)."""
    if BY_ID.get(meta.get("command", ""), None) is not None and BY_ID[meta["command"]].runs_on == "container":
        run(["docker", "compose", "--env-file", str(Path(root) / ".env"), "-f", str(Path(root) / "docker" / "compose.yaml"), "exec", "-T",
             "control-plane", "python", "-m", "orchestrator.hostrun", "kill-marked", meta["id"]], capture_output=True, text=True, timeout=60)
    run(["systemctl", "--user", "stop", unit_name(meta["id"])], capture_output=True, text=True, timeout=120)


def kill_marked(job_id: str, sig: int = signal.SIGTERM, proc: Path = Path("/proc")) -> list[int]:
    """Signal every process whose environment carries LFO_JOB_ID=<job_id> (runs inside the container). Returns the pids."""
    if not _JOB_ID.fullmatch(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    marker, hit = f"LFO_JOB_ID={job_id}".encode(), []
    for d in proc.glob("[0-9]*"):
        try:
            if marker in (d / "environ").read_bytes().split(b"\0") and int(d.name) != os.getpid():
                os.kill(int(d.name), sig)
                hit.append(int(d.name))
        except (OSError, ValueError):
            continue  # gone, or not ours to read
    return hit


def _reject(root: Path, req_id: str, reason: str, req: Optional[dict] = None) -> None:
    req = req or {}
    cmd = BY_ID.get(str(req.get("command")))
    _write_json(_paths(root, req_id)[0], {"id": req_id, "command": req.get("command"), "label": req.get("label") or (cmd.usage() if cmd else str(req.get("command"))),
                                         "lock": None, "requested_by": req.get("requested_by"), "requested_at": req.get("requested_at"),
                                         "rejected": reason, "at": _now().isoformat(timespec="seconds")})


def _handle(root: Path, tools_root: Path, path: Path, launch_fn: Callable, stop_fn: Callable, active_fn: Callable) -> str:
    req_id = path.stem
    if not _JOB_ID.fullmatch(req_id):
        return f"ignored {path.name}: not a request name"
    if path.stat().st_size > MAX_REQUEST_BYTES:
        _reject(root, req_id, f"request larger than {MAX_REQUEST_BYTES} bytes")
        return f"rejected {req_id}: too large"
    try:
        req = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(req, dict):
            raise ValueError("not a mapping")
    except (ValueError, OSError) as e:
        _reject(root, req_id, f"unreadable request: {e}")
        return f"rejected {req_id}: unreadable"
    if req.get("id") != req_id:
        _reject(root, req_id, "the request's id does not match its file name", req)
        return f"rejected {req_id}: id mismatch"
    if req.get("action") == "stop":
        target = str(req.get("job", ""))
        try:
            job = get(root, target)
        except KeyError:
            return f"stop {target}: no such job"
        if job["state"] != "running":
            return f"stop {target}: {job['state']}, nothing to stop"
        meta_p = _paths(root, target)[0]
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        meta["stopped"] = _now().isoformat(timespec="seconds")
        _write_json(meta_p, meta)
        stop_fn(root, meta)
        return f"stopped {target}"
    if req.get("action") != "run":
        _reject(root, req_id, f"unknown action {req.get('action')!r}", req)
        return f"rejected {req_id}: unknown action"
    command_id, values = str(req.get("command")), req.get("values") or {}
    try:
        argv = build_argv(command_id, values, root, tools_root)
        check_confirmation(command_id, values, req.get("confirm"))
        cmd = BY_ID[command_id]
        if cmd.lock:
            for j in list_jobs(root, limit=KEEP_JOBS):
                if j["id"] != req_id and j["state"] in ("running", "stopping") and j.get("lock") == cmd.lock:
                    if active_fn(j["id"]):
                        raise Refused(f"{j['label']} is still running; wait for it or stop it first")
    except Refused as e:
        _reject(root, req_id, str(e), req)
        return f"rejected {req_id}: {e}"
    meta = {"id": req_id, "command": command_id, "values": values, "label": label(command_id, argv), "argv": argv, "runs_on": cmd.runs_on, "effect": cmd.effect,
            "lock": cmd.lock, "requested_by": req.get("requested_by"), "requested_at": req.get("requested_at"),
            "started": _now().isoformat(timespec="seconds"), "unit": unit_name(req_id)}
    _write_json(_paths(root, req_id)[0], meta)
    try:
        launch_fn(root, req_id, argv, cmd.runs_on == "host")
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        _reject(root, req_id, f"could not start: {e}", {**req, "label": meta["label"]})
        return f"rejected {req_id}: could not start"
    return f"started {req_id}: {meta['label']}"


def reconcile(root: Path, active_fn: Callable) -> list[str]:
    """Jobs that look running but whose unit is gone without an exit code (a reboot, a kill -9) are marked lost."""
    out = []
    for j in list_jobs(root, limit=KEEP_JOBS):
        if j["state"] in ("running", "stopping") and not active_fn(j["id"]):
            meta_p, _, exit_p = _paths(root, j["id"])
            if exit_p.exists():
                continue  # finished between the listing and this check
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            if meta.get("stopped"):
                exit_p.write_text("143\n", encoding="utf-8")
            else:
                meta["lost"] = _now().isoformat(timespec="seconds")
                _write_json(meta_p, meta)
            out.append(j["id"])
    return out


def prune(root: Path, keep: int = KEEP_JOBS) -> int:
    finished = [j for j in list_jobs(root, limit=100_000) if j["state"] not in ("queued", "running", "stopping")]
    removed = 0
    for j in finished[keep:]:
        for p in _paths(root, j["id"]):
            p.unlink(missing_ok=True)
        removed += 1
    return removed


def dispatch(root: Path, tools_root: Path, launch_fn: Callable = launch, stop_fn: Callable = stop_job, active_fn: Callable = unit_active) -> list[str]:
    """Handle every request in the queue, then exit. A request is always removed, whatever happened to it: one left
    behind would make the path unit start the dispatcher again and again."""
    jobs_dir(root).mkdir(parents=True, exist_ok=True)
    queue_dir(root).mkdir(parents=True, exist_ok=True)
    _write_json(jobs_dir(root) / "runner.json", {"at": _now().isoformat(timespec="seconds"), "pid": os.getpid()})
    lines = [f"reconciled {i}: lost" for i in reconcile(root, active_fn)]
    for path in sorted(queue_dir(root).iterdir()):
        try:
            if path.is_file() and path.suffix == ".json":
                lines.append(_handle(root, tools_root, path, launch_fn, stop_fn, active_fn))
            else:
                lines.append(f"ignored {path.name}")
        except Exception as e:  # noqa: BLE001 - one bad request must not strand the rest; recorded against the request
            if _JOB_ID.fullmatch(path.stem):
                _reject(root, path.stem, f"dispatcher error: {type(e).__name__}: {e}")
            lines.append(f"error {path.name}: {e}")
        finally:
            if path.is_dir():
                import shutil
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
    # again after the queue: a job stopped just now has no unit left, and the wrapper may not have recorded its code
    lines += [f"reconciled {i}" for i in reconcile(root, active_fn)]
    pruned = prune(root)
    if pruned:
        lines.append(f"pruned {pruned} old jobs")
    return lines


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parent.parent
    if argv[1:2] == ["dispatch"]:
        from .settings import Settings
        tools_root = Path(Settings.load(root / "config" / "settings.yaml").get("tools.root"))
        for line in dispatch(root, tools_root):
            print(line)
        return 0
    if argv[1:2] == ["kill-marked"] and len(argv) == 3:
        print("signalled:", kill_marked(argv[2]) or "none")
        return 0
    print("usage: python -m orchestrator.hostrun dispatch | kill-marked JOB_ID")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
