"""Where configuration is read from, and a per-job snapshot so a long job is not changed under its feet.

Why: on 13 September 2026 the full newsletter run (1,716 items, hours long) crashed at item 741 because config/models.yaml
was edited while it ran. The running process had imported the old code, re-read the new file for the next item, and
refused a provider its code did not know. A bulk job therefore copies config/ into a new folder under its run folder when it starts,
reads only that copy, and imports every orchestrator module up front, so code and configuration are both fixed for the
job's lifetime. Resubmitting takes a fresh snapshot, which is how an intended change reaches a job.
Writes (the plan table, model statuses) always go to the real config/, never the snapshot.
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import shutil
from pathlib import Path

ENV = "LFO_CONFIG_SNAPSHOT"


def config_dir(root) -> Path:
    """The folder configuration is read from: the job's snapshot when one is active in this process, else root/config."""
    snap = os.environ.get(ENV)
    return Path(snap) if snap else Path(root) / "config"


def snapshot_for_job(root, job_id: str) -> Path:
    """Copy config/ to a new runs/bulk/<job_id>/config-snapshot-<time>-<random>/ folder, point this process at it, and
    preload the package. Returns the snapshot path. Old snapshots are left for the owner to prune: deleting one could
    pull the configuration from under a job that is still running."""
    src = Path(root) / "config"
    if not src.is_dir():
        raise FileNotFoundError(f"{src} is missing; nothing to snapshot")
    if not job_id or "/" in job_id or job_id.startswith("."):
        raise ValueError(f"unsafe job id for a snapshot folder: {job_id!r}")
    import tempfile
    from datetime import datetime
    jobdir = Path(root) / "runs" / "bulk" / job_id
    jobdir.mkdir(parents=True, exist_ok=True)
    # one folder per start: a second start (a resubmit, a retry) must never delete the copy a first process still reads
    dest = Path(tempfile.mkdtemp(prefix=f"config-snapshot-{datetime.now().strftime('%Y%m%d-%H%M%S')}-", dir=str(jobdir)))
    shutil.copytree(src, dest, dirs_exist_ok=True)
    os.environ[ENV] = str(dest)
    preload()
    return dest


def preload() -> list[str]:
    """Import every orchestrator module now, so a function-level import later cannot pick up code edited mid-job."""
    import orchestrator
    loaded = []
    for m in pkgutil.walk_packages(orchestrator.__path__, "orchestrator."):
        if m.name.endswith("__main__"):
            continue
        importlib.import_module(m.name)
        loaded.append(m.name)
    return loaded
