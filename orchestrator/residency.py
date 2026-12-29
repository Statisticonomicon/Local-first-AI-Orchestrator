"""GPU residency (M3): on one card a GPU-exclusive tool cannot run beside the local engine, so the engine is paused
around it and resumed after, and both durations are recorded. This is the plan property the research document
singles out for this project (residency and warm cache as costs the planner must see, not hide).

Pausing is a Compose stop of the vLLM service; resuming is `up -d` and a wait on its health endpoint. It needs the
Docker CLI with a socket, which the control plane container deliberately lacks, so a job that swaps runs on the host
(`LFO_ON_HOST=1`). A cheaper swap (vLLM sleep mode) is a later step; it was not enabled on the installed engine.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional


def _compose(root: Path) -> list[str]:
    return ["docker", "compose", "--env-file", str(root / ".env"), "-f", str(root / "docker" / "compose.yaml")]


def engine_health_url(root: Path) -> str:
    port = os.environ.get("VLLM_HOST_PORT", "8002")
    for ln in (root / ".env").read_text(encoding="utf-8").splitlines() if (root / ".env").exists() else []:
        if ln.startswith("VLLM_HOST_PORT="):
            port = ln.split("=", 1)[1].strip()
    return f"http://127.0.0.1:{port}/health"


def engine_up(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def log_swap(root: Path, action: str, seconds: float, model: str = "") -> None:
    """Every engine pause and resume with its duration (policy section 8: model load times are logged so the scheduler
    can avoid constant swapping); runs/residency-log.jsonl."""
    import json
    from datetime import datetime, timezone
    p = root / "runs" / "residency-log.jsonl"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": action, "seconds": seconds, "model": model}) + "\n")
    except OSError as e:
        # the engine has already stopped or started when this runs: a raise here would hide that from the caller, which
        # then never resumes a paused engine (found 13 September 2026). The log is a statistic; the engine state is not.
        print(f"warning: swap log not written ({p}: {e}); the engine {action} itself succeeded", file=sys.stderr)


def pause_engine(root: Path, run: Callable = subprocess.run) -> float:
    """Stop the local engine; returns the seconds it took. Raises with instructions when Docker is unreachable, and when a
    GPU mode other than normal holds the card: the tool's resume would restart vLLM beside Ollama or a training run."""
    from .gpu_mode import read_state  # imported here: gpu_mode imports this module
    mode = read_state(root)["mode"]
    if mode != "normal":
        raise RuntimeError(f"GPU mode {mode} holds the card, so a GPU-exclusive tool cannot pause the engine now; "
                           "run it after `./lfo gpu-mode normal`")
    t0 = time.time()
    r = run(_compose(root) + ["stop", "vllm"], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("could not pause the local engine (docker compose stop vllm failed): " + (r.stderr or r.stdout).strip()[-200:]
                           + "; GPU-exclusive tools need the Docker CLI with a socket, so run this job on the host (LFO_ON_HOST=1)")
    took = round(time.time() - t0, 1)
    log_swap(root, "pause", took)
    return took


def resume_engine(root: Path, run: Callable = subprocess.run, wait_s: int = 300, health: Optional[Callable] = None) -> float:
    """Start the local engine again and wait until its health endpoint answers; returns the seconds it took."""
    t0 = time.time()
    r = run(_compose(root) + ["up", "-d", "vllm"], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("could not resume the local engine (docker compose up -d vllm failed): " + (r.stderr or r.stdout).strip()[-200:])
    url = engine_health_url(root)
    probe = health or (lambda: engine_up(url))
    while time.time() - t0 < wait_s:
        if probe():
            took = round(time.time() - t0, 1)
            log_swap(root, "resume", took, os.environ.get("VLLM_MODEL", ""))
            return took
        time.sleep(3)
    raise RuntimeError(f"the local engine did not become healthy within {wait_s}s after resuming; check `docker compose logs vllm`")
