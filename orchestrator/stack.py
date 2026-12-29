"""The Compose services: their state, starting and stopping one, and the probes the web page lights its lamps from.

Starting and stopping need the Docker CLI and so run on the host (`lfo stack start|stop SERVICE`, which `./lfo` sends
there; the web page reaches it through the host runner). The web container has no Docker socket, by design, so the page
reads a service's state another way: it asks the service itself over the Compose network (an HTTP health path, or a
TCP connection where there is none). That says "answers" or "does not answer", which is what matters to a person, and
needs nothing from the host. The control plane has no port; its lamp is the Prefect worker's heartbeat.

The engines that hold the GPUs (vLLM, Ollama) are not started or stopped here: a GPU mode decides who holds a card,
and starting one engine beside another fails both (orchestrator/gpu_mode.py).
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import yaml

ONE_SHOT = {"prefect-migrate"}  # runs once at start and exits; not a service with a state to switch
GPU_HELD = {"vllm", "vllm-l1", "ollama"}
# service: (probe, port inside the Compose network, health path, host port variable, host port default)
PROBES = {
    "postgres": ("tcp", 5432, None, "POSTGRES_HOST_PORT", "15432"),
    "prefect-server": ("http", 4200, "/api/health", None, "4200"),
    "control-plane": ("prefect-worker", None, None, None, None),
    "api": ("http", 4100, "/health", "LFO_API_PORT", "4100"),
    "web": ("http", 4101, "/login", "LFO_WEB_PORT", "4101"),
    "litellm": ("http", 4000, "/health/liveliness", None, "4000"),
    "vllm": ("http", 8000, "/health", "VLLM_HOST_PORT", "8002"),
    "vllm-l1": ("http", 8000, "/health", "VLLM_L1_HOST_PORT", "8003"),
    "ollama": ("http", 11434, "/api/version", "OLLAMA_HOST_PORT", "11435"),
    "open-webui": ("http", 8080, "/health", None, "3000"),
    "prometheus": ("http", 9090, "/-/healthy", None, "9090"),
    "grafana": ("http", 3000, "/api/health", "GRAFANA_HOST_PORT", "3004"),
    "gpu-exporter": ("tcp", 9835, None, None, "9835"),
    "langfuse-db": ("tcp", 5432, None, None, None),
    "clickhouse": ("http", 8123, "/ping", None, None),
    "minio": ("tcp", 9000, None, None, "9092"),
    "redis": ("tcp", 6379, None, None, None),
    "langfuse-worker": ("tcp", 3030, None, None, None),
    "langfuse-web": ("tcp", 3000, None, None, "3002"),
}
# what each service is for, for the lamp's legend
PURPOSE = {
    "postgres": "database for Prefect and the orchestrator's traces", "prefect-server": "workflow server (runs, approvals, lanes)",
    "control-plane": "the orchestrator and its Prefect worker", "api": "HTTP API and the OpenAI-compatible chat endpoint",
    "web": "this page", "litellm": "the gateway every model call goes through", "vllm": "local engine (GPU mode normal)",
    "vllm-l1": "second local engine (Build 1)", "ollama": "library engine (GPU mode library)", "open-webui": "the chat",
    "prometheus": "metrics (obs)", "grafana": "dashboards (obs)", "gpu-exporter": "GPU metrics (obs)", "langfuse-db": "Langfuse database (obs)",
    "clickhouse": "Langfuse analytics store (obs)", "minio": "Langfuse object store (obs)", "redis": "Langfuse queue (obs)",
    "langfuse-worker": "Langfuse worker (obs)", "langfuse-web": "Langfuse traces page (obs)",
}
# stopping these takes something else down with them; the page asks for the name typed for every stop anyway
CRITICAL = {"web": "this page stops answering; start it again from the host", "postgres": "Prefect and the traces stop",
            "litellm": "every model call fails", "prefect-server": "runs, approvals and bulk jobs stop"}


def compose_doc(root: Path) -> dict:
    with open(Path(root) / "docker" / "compose.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def services(root: Path) -> dict[str, list[str]]:
    """Service name -> its Compose profiles (empty for the core services), in file order."""
    return {name: list(body.get("profiles") or []) for name, body in (compose_doc(root).get("services") or {}).items() if name not in ONE_SHOT}


def compose_cmd(root: Path) -> list[str]:
    """docker compose with this deployment's files: the base file and the hardware profile's overlays."""
    from .gpu_mode import _compose
    from .hardware_profile import load_profile
    env = _read_env(root)
    name = os.environ.get("HARDWARE_PROFILE") or env.get("HARDWARE_PROFILE") or "dev-rtx2060"
    return _compose(Path(root), load_profile(Path(root) / "config" / "hardware-profiles" / f"{name}.yaml"))


def _read_env(root: Path) -> dict:
    p = Path(root) / ".env"
    out = {}
    for ln in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _known(root: Path, service: str) -> list[str]:
    svc = services(root)
    if service not in svc:
        raise ValueError(f"no Compose service {service!r}; known: {', '.join(svc)}")
    return svc[service]


def start(root: Path, service: str, run: Callable = subprocess.run) -> list[str]:
    """`up -d` one service (which also recreates it when its configuration or .env values changed)."""
    profiles = _known(root, service)
    if service in GPU_HELD:
        raise ValueError(f"{service} is started and stopped by the GPU mode, which decides who holds the cards: use `lfo gpu-mode`")
    cmd = compose_cmd(root) + [x for p in profiles for x in ("--profile", p)] + ["up", "-d", service]
    r = run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"could not start {service}: {(r.stderr or r.stdout).strip()[-400:]}")
    return [f"started {service}" + (f" (profile {', '.join(profiles)})" if profiles else ""), (r.stderr or r.stdout).strip()[-400:]]


def stop(root: Path, service: str, run: Callable = subprocess.run) -> list[str]:
    _known(root, service)
    if service in GPU_HELD:
        raise ValueError(f"{service} is started and stopped by the GPU mode, which decides who holds the cards: use `lfo gpu-mode`")
    r = run(compose_cmd(root) + ["stop", service], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"could not stop {service}: {(r.stderr or r.stdout).strip()[-400:]}")
    return [f"stopped {service}" + (f": {CRITICAL[service]}" if service in CRITICAL else "")]


# What a whole profile is for, and what a person should know before switching it (the lamp's legend).
PROFILE_PURPOSE = {
    "obs": "observability: Langfuse traces of every model call, Prometheus metrics, Grafana dashboards, GPU metrics. "
           "Nothing else needs it: planning, caps, the breaker and the orchestrator's own traces work without it. "
           "While it runs, the nightly project backup cannot archive ClickHouse's volume, so the Langfuse traces are in no "
           "backup until it is stopped again",
}


def switchable_profiles(root: Path) -> dict[str, list[str]]:
    """Profile -> its services, for the profiles a person may start and stop as a whole: every profile with no GPU
    engine in it. `gpu` and `library` hold the cards and are the GPU mode's to switch (orchestrator/gpu_mode.py)."""
    out: dict[str, list[str]] = {}
    for name, profiles in services(root).items():
        for p in profiles:
            out.setdefault(p, []).append(name)
    return {p: names for p, names in out.items() if not set(names) & GPU_HELD}


def _profile_services(root: Path, profile: str) -> list[str]:
    everything = {p for ps in services(root).values() for p in ps}
    if profile not in everything:
        raise ValueError(f"no Compose profile {profile!r}; known: {', '.join(sorted(everything))}")
    names = switchable_profiles(root).get(profile)
    if names is None:
        raise ValueError(f"profile {profile} holds a GPU engine, which the GPU mode starts and stops: use `lfo gpu-mode`")
    return names


def start_profile(root: Path, profile: str, run: Callable = subprocess.run) -> list[str]:
    """`up -d` every service of a profile (Compose starts what they depend on, and recreates any whose configuration changed)."""
    names = _profile_services(root, profile)
    r = run(compose_cmd(root) + ["--profile", profile, "up", "-d", *names], capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"could not start profile {profile}: {(r.stderr or r.stdout).strip()[-400:]}")
    return [f"started profile {profile}: {', '.join(names)}", (r.stderr or r.stdout).strip()[-400:]]


def stop_profile(root: Path, profile: str, run: Callable = subprocess.run) -> list[str]:
    """`stop` every service of a profile; containers and volumes stay, so starting it again resumes where it was."""
    names = _profile_services(root, profile)
    r = run(compose_cmd(root) + ["--profile", profile, "stop", *names], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"could not stop profile {profile}: {(r.stderr or r.stdout).strip()[-400:]}")
    return [f"stopped profile {profile}: {', '.join(names)}"]


def status(root: Path, run: Callable = subprocess.run) -> dict[str, str]:
    """Service -> Compose state (running, exited, ...; absent when it has no container)."""
    r = run(compose_cmd(root) + ["ps", "--all", "--format", "json"], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"docker compose ps failed: {(r.stderr or r.stdout).strip()[-300:]}")
    text = r.stdout.strip()
    rows = json.loads(text) if text.startswith("[") else [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    found = {row.get("Service"): (row.get("State") or "").lower() for row in rows}
    return {name: found.get(name, "absent") for name in services(root)}


# ---------------------------------------------------------------------------------------------------- probes (web page)

def in_container() -> bool:
    return os.path.exists("/.dockerenv")


def probe(root: Path, service: str, timeout: float = 1.5, worker_online: Optional[Callable[[], bool]] = None) -> Optional[bool]:
    """True when the service answers, False when it does not, None when there is no way to ask it from here."""
    spec = PROBES.get(service)
    if spec is None:
        return None
    kind, port, path, var, default = spec
    if kind == "prefect-worker":
        try:
            return bool((worker_online or prefect_worker_online)())
        except Exception:  # noqa: BLE001 - an unreachable Prefect means "no worker seen", not a broken page
            return False
    if in_container():
        host = service
    else:
        if default is None:
            return None  # not published on the host; only the Compose network can reach it
        host, port = "127.0.0.1", int(_read_env(root).get(var, default) if var else default)
    try:
        if kind == "tcp":
            with socket.create_connection((host, port), timeout=timeout):
                return True
        with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=timeout) as resp:
            return resp.status < 500
    except urllib.error.HTTPError as e:  # an error status still means the service is up and answering (HTTPError is an OSError, so first)
        return e.code < 500
    except OSError:
        return False


_WORKER_SEEN: dict = {}
WORKER_CACHE_S = 20  # asking Prefect takes about 2 seconds (measured 14 September 2026); the heartbeat itself is no fresher


def prefect_worker_online(now: Optional[float] = None, ask: Optional[Callable[[], bool]] = None) -> bool:
    """A worker of the `local` pool has sent a heartbeat recently (the control plane runs it). Cached for WORKER_CACHE_S,
    so a page polling its lamps does not hold one of its four request threads for two seconds each time."""
    import time
    now = time.monotonic() if now is None else now
    if "at" in _WORKER_SEEN and now - _WORKER_SEEN["at"] < WORKER_CACHE_S:
        return _WORKER_SEEN["online"]
    online = (ask or _ask_prefect_for_workers)()
    _WORKER_SEEN.update(at=now, online=online)
    return online


def _ask_prefect_for_workers() -> bool:
    import asyncio
    from prefect.client.orchestration import get_client

    async def _q():
        async with get_client() as c:
            workers = await c.read_workers_for_work_pool("local")
            return any(str(getattr(w, "status", "")).upper().endswith("ONLINE") for w in workers)
    return asyncio.run(_q())
