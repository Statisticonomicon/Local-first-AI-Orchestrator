"""GPU modes: which engine holds the cards.

normal    every engine as the hardware profile binds it (vLLM serves the orchestrator's local tiers).
library   the engine of the profile's `pause_tiers` is stopped and Ollama is started on its cards, so pulled and
          home-made models (from other projects) load on demand. Entered explicitly; returns to normal
          by itself once Ollama has had no model loaded for `gpu_modes.library_idle_minutes`.
training  the same engines stopped and nothing started, so a training run has the cards. Entered and left
          explicitly (the training command does both); never returns by itself, because resuming vLLM under a
          running training job would fail one of them.

Why modes rather than letting the engines share: vLLM claims its memory at start whether or not requests arrive, so
two engines on one card do not share, they fail. A mode says in advance who holds the card, and the switch stops one
service before it starts the other. The state lives in runs/gpu-mode.json, which the containers can read, while the
switch itself needs the Docker CLI and so runs on the host (`./lfo gpu-mode` goes there by itself).

Work that needs a paused tier: batch work waits until the mode ends; interactive work is refused at once with the
way back, rather than hanging for the length of a library session. Nothing is re-routed to the cloud because a
tier is paused; that would spend money and move data the owner did not decide to move.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import residency
from .hardware_profile import GPU_MODES, HardwareProfile

MODES = ("normal",) + GPU_MODES
# host port variable, its default and the health path of each service a mode may start, for the wait after starting
HEALTH = {"vllm": ("VLLM_HOST_PORT", "8002", "/health"), "vllm-l1": ("VLLM_L1_HOST_PORT", "8003", "/health"),
          "ollama": ("OLLAMA_HOST_PORT", "11435", "/api/version")}


def state_path(root: Path) -> Path:
    return root / "runs" / "gpu-mode.json"


def read_state(root: Path) -> dict:
    """The current mode; normal when no state was ever written. A damaged file raises: guessing the mode could start
    an engine on a card that is in use."""
    p = state_path(root)
    if not p.exists():
        return {"mode": "normal", "since": None, "set_by": None, "paused_tiers": [], "idle_since": None}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        raise RuntimeError(f"{p} is unreadable ({e}); check which engines run (`docker compose ps`), then fix or delete it") from e
    if not isinstance(d, dict) or d.get("mode") not in MODES:
        raise RuntimeError(f"{p}: unknown GPU mode {d.get('mode') if isinstance(d, dict) else d!r}; expected one of {MODES}")
    for k, v in (("since", None), ("set_by", None), ("paused_tiers", []), ("idle_since", None)):
        d.setdefault(k, v)
    return d


def write_state(root: Path, state: dict) -> None:
    """Atomic replace, so a reader in a container never sees half a file."""
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def plan(profile: HardwareProfile, mode: str) -> dict:
    """The services a mode stops and starts, and the tiers it pauses, from the hardware profile."""
    if mode not in MODES:
        raise ValueError(f"unknown GPU mode {mode}; expected one of {MODES}")
    if mode == "normal":
        return {"stop": [], "start": [], "paused_tiers": []}
    spec = profile.gpu_modes.get(mode)
    if spec is None:
        raise ValueError(f"profile {profile.name} declares no GPU mode {mode} (gpu_modes in config/hardware-profiles/{profile.name}.yaml)")
    return {"stop": [profile.tier_bindings[t].service for t in spec.pause_tiers], "start": list(spec.start), "paused_tiers": list(spec.pause_tiers)}


def _port(root: Path, var: str, default: str) -> str:
    port = os.environ.get(var, default)
    env = root / ".env"
    for ln in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if ln.startswith(var + "="):
            port = ln.split("=", 1)[1].strip() or port
    return port


def health_url(root: Path, service: str) -> Optional[str]:
    if service not in HEALTH:
        return None
    var, default, path = HEALTH[service]
    return f"http://127.0.0.1:{_port(root, var, default)}{path}"


def _compose(root: Path, profile: HardwareProfile) -> list[str]:
    return residency._compose(root) + [x for f in profile.compose_files for x in ("-f", str(root / f))]


def _docker(run: Callable, cmd: list[str], what: str) -> None:
    r = run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"could not {what}: {(r.stderr or r.stdout).strip()[-300:]}; the GPU mode was not changed "
                           "(check `docker compose ps`: a service stopped before the failure stays stopped)")


def _precheck(root: Path, service: str) -> None:
    """Ollama runs as the user and writes docker/data/ollama. Docker creates a missing bind-mount folder as root, and
    Ollama then crash-loops (found live 14 September 2026, with vLLM already stopped)."""
    if service != "ollama":
        return
    d = root / "docker" / "data" / "ollama"
    if not d.is_dir() or not os.access(d, os.W_OK):
        raise RuntimeError(f"{d} must exist and be writable by you before library mode (Docker would create it as root, and Ollama, "
                           "running as you, could not write it). Create it: `mkdir -p docker/data/ollama`; if docker/data is root-owned: "
                           "`docker run --rm --entrypoint chown -v \"$PWD/docker/data:/d\" ollama/ollama:0.17.4 $(id -u):$(id -g) /d/ollama`. "
                           "Nothing was stopped")


def switch(root: Path, profile: HardwareProfile, target: str, run: Callable = subprocess.run, now: Optional[datetime] = None,
           health: Optional[Callable] = None, wait_s: int = 300, set_by: str = "lfo gpu-mode", sleep: Callable = time.sleep) -> list[str]:
    """Move from the current mode to `target`: stop what the new mode does not run, then start what it does, waiting
    for each started service to answer. The state is written only when every step succeeded."""
    now = now or datetime.now(timezone.utc)
    cur = read_state(root)
    if cur["mode"] == target:
        plan(profile, target)  # still refuse an unknown mode
        return [f"already in GPU mode {target}"]
    a, b = plan(profile, cur["mode"]), plan(profile, target)
    for svc in b["start"]:
        _precheck(root, svc)  # before the first stop: a service that cannot start must not cost the running engine
    stops = [s for s in a["start"] if s not in b["start"]] + [s for s in b["stop"] if s not in a["stop"]]
    starts = [s for s in a["stop"] if s not in b["stop"]] + [s for s in b["start"] if s not in a["start"]]
    probe = health or (lambda url: residency.engine_up(url))
    lines = []
    for svc in stops:
        t0 = time.time()
        _docker(run, _compose(root, profile) + ["stop", svc], f"stop {svc}")
        took = round(time.time() - t0, 1)
        residency.log_swap(root, f"gpu-mode {target}: stop {svc}", took)
        lines.append(f"stopped {svc} ({took} s)")
    for svc in starts:
        t0 = time.time()
        _docker(run, _compose(root, profile) + ["up", "-d", svc], f"start {svc}")
        url = health_url(root, svc)
        deadline = t0 + wait_s
        while url is not None and not probe(url):
            if time.time() >= deadline:
                raise RuntimeError(f"{svc} did not become healthy within {wait_s} s at {url}; check "
                                   f"`docker compose logs {svc}`. The GPU mode was not changed")
            sleep(3)
        took = round(time.time() - t0, 1)
        residency.log_swap(root, f"gpu-mode {target}: start {svc}", took)
        lines.append(f"started {svc} ({took} s)")
    write_state(root, {"mode": target, "since": now.isoformat(), "set_by": set_by, "paused_tiers": b["paused_tiers"],
                       "idle_since": now.isoformat() if target == "library" else None})
    lines.append(f"GPU mode {target}" + (f": tiers {', '.join(b['paused_tiers'])} paused" if b["paused_tiers"] else ""))
    return lines


def ollama_loaded(root: Path, timeout: float = 5.0) -> list[str]:
    """Names of the models Ollama holds in memory now (its /api/ps). Raises OSError when Ollama does not answer."""
    url = f"http://127.0.0.1:{_port(root, 'OLLAMA_HOST_PORT', '11435')}/api/ps"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return [m.get("name", "?") for m in json.loads(r.read().decode()).get("models", [])]


def refresh(root: Path, profile: HardwareProfile, idle_minutes: int, loaded: Optional[Callable] = None, run: Callable = subprocess.run,
            now: Optional[datetime] = None, health: Optional[Callable] = None) -> str:
    """The automatic return from library mode, run every 15 minutes by the lfo-mode-refresh timer. Idle means Ollama
    holds no model (it unloads one OLLAMA_KEEP_ALIVE after its last request), for `idle_minutes` in a row."""
    now = now or datetime.now(timezone.utc)
    st = read_state(root)
    if st["mode"] == "training":
        return "GPU mode training: it ends with the training run or `./lfo gpu-mode normal`, never by itself"
    if st["mode"] != "library":
        return f"GPU mode {st['mode']}: nothing to refresh"
    try:
        models = (loaded or (lambda: ollama_loaded(root)))()
    except (OSError, ValueError) as e:
        return f"could not ask Ollama which models are loaded ({e}); staying in library mode"
    if models:
        st["idle_since"] = None
        write_state(root, st)
        return f"library mode in use: {', '.join(models)}"
    if st["idle_since"] is None:
        st["idle_since"] = now.isoformat()
        write_state(root, st)
        return "library mode idle since now"
    idle = now - datetime.fromisoformat(st["idle_since"])
    if idle >= timedelta(minutes=idle_minutes):
        lines = switch(root, profile, "normal", run=run, now=now, health=health, set_by=f"automatic return after {idle_minutes} idle minutes")
        return f"returned to normal after {int(idle.total_seconds() // 60)} idle minutes: " + "; ".join(lines)
    return f"library mode idle for {int(idle.total_seconds() // 60)} of {idle_minutes} minutes"


def hold_or_refuse(root: Path, tier: str, lane: str, sleep: Callable = time.sleep, poll_s: int = 30) -> float:
    """Called before a local call. Returns the seconds batch work waited for a paused tier (0 when not paused);
    interactive work on a paused tier raises with the way back."""
    st = read_state(root)
    if tier not in st["paused_tiers"]:
        return 0
    if lane != "batch":
        back = "`./lfo gpu-mode normal`" + (", or wait for the automatic return once the library is idle" if st["mode"] == "library" else "")
        raise RuntimeError(f"local tier {tier} is paused: GPU mode {st['mode']} since {st['since'] or '?'} ({st['set_by'] or 'lfo gpu-mode'}). "
                           f"Return with {back}")
    print(f"waiting: local tier {tier} is paused by GPU mode {st['mode']}; batch work resumes when the mode ends", file=sys.stderr)
    waited = 0
    while True:
        sleep(poll_s)
        waited += poll_s
        if tier not in read_state(root)["paused_tiers"]:
            return waited
