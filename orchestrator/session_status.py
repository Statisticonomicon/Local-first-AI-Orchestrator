"""Session-start status for Claude Code: can the orchestrator take delegated work right now?

Why it exists: the owner asked (15 September 2026) that every Claude Code session, in both profiles, use the
orchestrator for work it can take. A session can only decide that well if it knows, at start, whether the stack
answers, whether the local tier is paused by a GPU mode, and whether the breaker is refusing tasks. This module
prints that as a SessionStart hook's `additionalContext`, next to the skill `local-first-orchestrator` that says how.

Deliberately read-only and fail-safe: it reads two state files under runs/ and the API's unauthenticated /health,
never the token or any other .env value, never starts, resets or switches anything, and always exits 0 so a
broken or stopped stack cannot block a session from starting. Standard library only, so the host's python3 runs it.

The work profile's rule is in the text on purpose: the orchestrator's cloud tier runs Claude Code on the personal
account, so work material sent with any data class but local_only would cross from one account to the other.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Optional

PROFILES = ("personal", "work")
ROOT = Path(__file__).resolve().parent.parent


def api_url(root: Path) -> str:
    """The API's base URL from .env, reading only BIND_ADDR and LFO_API_PORT (the defaults of .env.example otherwise)."""
    vals = {"BIND_ADDR": "127.0.0.1", "LFO_API_PORT": "4100"}
    env = root / ".env"
    if env.exists():
        for raw in env.read_text(errors="replace").splitlines():
            key, sep, value = raw.strip().partition("=")
            if sep and key in vals and value.strip():
                vals[key] = value.strip().strip("'\"")
    return f"http://{vals['BIND_ADDR']}:{vals['LFO_API_PORT']}"


def _read_json(path: Path) -> Optional[dict]:
    """A state file, or None when it is missing or unreadable (a fresh install has neither file)."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _urlopen_json(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def collect(root: Path, fetch: Callable[[str, float], dict] = _urlopen_json) -> tuple[Optional[dict], Optional[dict], Optional[dict], str]:
    """(health, gpu mode, breaker, API URL). Health is None when the API does not answer ok within two seconds."""
    url = api_url(root)
    try:
        health = fetch(url + "/health", 2.0)
        if not isinstance(health, dict) or health.get("status") != "ok":
            health = None
    except (OSError, ValueError):
        health = None
    return health, _read_json(root / "runs" / "gpu-mode.json"), _read_json(root / "runs" / "breaker.json"), url


def summarise(health: Optional[dict], gpu: Optional[dict], breaker: Optional[dict], profile: str, url: str) -> str:
    """One paragraph for the session's context. The instructions in it are the owner's standing rules for sessions."""
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {PROFILES}, not {profile!r}")
    if health is None:
        text = (f"Local-First Orchestrator: DOWN (its API at {url} does not answer). Do the work in this session, say "
                "that it was not delegated and why, and do not start it unasked.")
    else:
        notes = []
        mode = (gpu or {}).get("mode", "normal")
        if mode != "normal":
            paused = ", ".join((gpu or {}).get("paused_tiers") or []) or "none"
            notes.append(f"GPU mode {mode} (paused tiers: {paused}; local batch work waits and interactive work gets 503)")
        if (breaker or {}).get("tripped"):
            notes.append(f"breaker is TRIPPED ({breaker.get('reason', 'no reason recorded')}): new tasks are refused; "
                         "do not reset it unasked")
        state = "; ".join(notes) if notes else "GPU mode normal, breaker closed"
        text = (f"Local-First Orchestrator: UP ({state}). Delegate narrow, checkable work to it (bulk transforms, "
                "summaries, extraction, OCR, config files) with the skill local-first-orchestrator; data class "
                "local_only by default; read every output before using it, because its checks prove shape, not truth; "
                "say what was delegated and what was not.")
    if profile == "work":
        text += (" This is the work profile: local_only only. Never cloud_allowed, cloud_after_approval, #cloud, a cloud "
                 "tier or a cloud model: the orchestrator's cloud tier runs on the personal Claude account.")
    return text


def hook_json(text: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})


def main(argv: Optional[list[str]] = None, fetch: Callable[[str, float], dict] = _urlopen_json,
         in_container: Optional[bool] = None) -> int:
    """`python3 -m orchestrator.session_status --profile personal|work [--root DIR]`: print the hook JSON, exit 0.
    Inside a container it prints nothing: the one Claude Code that runs in a container here is the orchestrator's own
    C2 tier (control-plane, with ~/.claude mounted), which must not be told to delegate to itself."""
    p = argparse.ArgumentParser(prog="lfo-session-status", description=__doc__.splitlines()[0])
    p.add_argument("--profile", choices=PROFILES, required=True)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args(argv)
    inside = Path("/.dockerenv").exists() if in_container is None else in_container
    if inside:
        return 0
    health, gpu, breaker, url = collect(args.root, fetch)
    print(hook_json(summarise(health, gpu, breaker, args.profile, url)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
