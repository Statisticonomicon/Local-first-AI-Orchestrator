"""Switching a provider on the API tier (C1) on and off: model statuses, the hardware profile's C1 binding, the generated
gateway configuration, the gateway container, and the model lists of the cloud-permitted virtual keys. Providers are
switched independently (Claude and OpenAI each need their own key). `status` never needs a key; `enable` refuses
without it and ends with a one-token test call on that provider's cheapest model so a wrong key is found at once.
The C1 binding stays active while any provider is on."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

PROVIDER_KEYS = {"anthropic": ("ANTHROPIC_API_KEY", "https://platform.claude.com"), "openai": ("OPENAI_API_KEY", "https://platform.openai.com/api-keys")}


def set_status(models_yaml: Path, provider: str, status: str) -> list[str]:
    """Line edit that keeps comments: every row of `provider` gets `status: <status>`. Returns the ids changed."""
    lines = models_yaml.read_text(encoding="utf-8").splitlines()
    changed, current_id, current_provider = [], None, None
    for i, ln in enumerate(lines):
        m = re.match(r"^\s*- id:\s*(\S+)", ln)
        if m:
            current_id, current_provider = m.group(1), None
            continue
        p = re.match(r"^\s+provider:\s*(\S+)", ln)
        if p:
            current_provider = p.group(1)
            continue
        s = re.match(r"^(\s+status:\s*)(\S+)(.*)$", ln)
        if s and current_provider == provider and s.group(2) != status:
            lines[i] = f"{s.group(1)}{status}{s.group(3)}"
            changed.append(current_id)
    models_yaml.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def set_profile_c1(profile_yaml: Path, status: str) -> bool:
    text = profile_yaml.read_text(encoding="utf-8")
    new = re.sub(r"(^\s*C1:\s*\{[^}]*status:\s*)(active|dormant)", rf"\g<1>{status}", text, flags=re.M)
    profile_yaml.write_text(new, encoding="utf-8")
    return new != text


def status(root: Path, env: dict) -> dict:
    from .hardware_profile import load_profile
    from .models import load_registry
    prof = os.environ.get("HARDWARE_PROFILE", env.get("HARDWARE_PROFILE", "dev-rtx2060"))
    reg = load_registry(root / "config" / "models.yaml")
    return {"key_set": bool(env.get("ANTHROPIC_API_KEY")), "profile": prof,
            "c1_bound": load_profile(root / "config" / "hardware-profiles" / f"{prof}.yaml").tier_bindings["C1"].available,
            "keys_set": {p: bool(env.get(k)) for p, (k, _) in PROVIDER_KEYS.items()},
            "models": {m.id: m.status for m in reg.models if m.provider in PROVIDER_KEYS}}


def switch(root: Path, env: dict, on: bool, run: Callable = subprocess.run, post: Optional[Callable] = None, call: Optional[Callable] = None,
           provider: str = "anthropic") -> list[str]:
    """Switch one API provider on or off: model statuses, the C1 binding, the gateway configuration and container, the cloud keys' model lists, and a test call when switching on.
    A failure while switching on switches the provider off again before the error is raised."""
    if provider not in PROVIDER_KEYS:
        raise ValueError(f"unknown API provider {provider!r}; known: {', '.join(PROVIDER_KEYS)}")
    key_name, where = PROVIDER_KEYS[provider]
    if on and not env.get(key_name):
        raise RuntimeError(f"{key_name} is empty in .env: create a key at {where}, put it in .env, then run this again")
    try:
        return _apply(root, env, on, run, post, call, provider)
    except Exception as exc:  # noqa: BLE001 - whatever failed, the rows must not stay active behind the error; re-raised
        if not on:
            raise
        # found 13 September 2026: a bad key left the models and C1 active, so every C1 task failed afterwards
        try:
            _apply(root, env, False, run, post, None, provider)
        except Exception as undo:  # noqa: BLE001 - both failures are named; neither is hidden
            raise RuntimeError(f"switching {provider} on failed ({exc}); the rollback also failed ({undo}): fix the cause, then run "
                               f"`lfo api-tier disable --provider {provider}`") from exc
        raise


def _apply(root: Path, env: dict, on: bool, run: Callable, post: Optional[Callable], call: Optional[Callable], provider: str) -> list[str]:
    """The switch's edits, restart, key updates and (switching on) test call, in that order; `switch` rolls it back."""
    from . import gateway
    from .models import load_registry, render_litellm_config
    lines = []
    changed = set_status(root / "config" / "models.yaml", provider, "active" if on else "dormant")
    lines.append(f"{provider} models {'activated' if on else 'made dormant'}: {', '.join(changed) or 'none changed'}")
    prof = os.environ.get("HARDWARE_PROFILE", env.get("HARDWARE_PROFILE", "dev-rtx2060"))
    registry = load_registry(root / "config" / "models.yaml")
    any_on = any(m.status == "active" for m in registry.models if m.provider in PROVIDER_KEYS)
    set_profile_c1(root / "config" / "hardware-profiles" / f"{prof}.yaml", "active" if any_on else "dormant")
    lines.append(f"profile {prof}: C1 {'active' if any_on else 'dormant'}" + ("" if on or not any_on else " (another provider is still on)"))
    (root / "docker" / "litellm" / "config.yaml").write_text(render_litellm_config(registry), encoding="utf-8")
    r = run(["docker", "compose", "--env-file", str(root / ".env"), "-f", str(root / "docker" / "compose.yaml"), "up", "-d", "--force-recreate", "litellm"], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"could not restart the gateway: {(r.stderr or r.stdout).strip()[-200:]}")
    # --force-recreate: the config is a bind-mounted file, and `up -d` leaves a running gateway on the old model list
    lines.append("gateway restarted with the new model list")
    base = os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000")
    post = post or gateway._post
    master = env.get("LITELLM_MASTER_KEY", "")
    lines += gateway.sync_keys(base, master, registry, env, post=post)
    if on:
        from .executor import gateway_call
        fn = call or gateway_call
        rows = [m for m in registry.models if m.provider == provider and m.status == "active" and m.pricing and m.pricing.output_per_m is not None]
        cheapest = min(rows, key=lambda m: m.pricing.output_per_m)
        # the lowest effort the model has keeps the test to a few tokens; sampling parameters only where accepted
        from .effort import rank
        low = sorted((e for e in cheapest.efforts if e != "ultracode"), key=rank)[:1]
        kw = {"reasoning_effort": low[0]} if low else {}
        test = fn(base, env.get("LFO_KEY_CLOUD_ALLOWED", ""), cheapest.id, "Reply with the word ok.", "ok?", 16 if low else 5,
                  0.0 if cheapest.accepts_sampling_params and not low else None, wait_s=60, **kw)
        lines.append(f"test call through the gateway: {test['text'].strip()[:20]!r} ({test['tokens_in']} tokens in, {test['tokens_out']} out)")
    return lines


def codex_login_places(root: Path, run: Callable = subprocess.run) -> dict:
    """Where `codex` is logged in: the control-plane container (where queued jobs run) and this host. Each value is
    (logged_in, what the CLI said)."""
    from .codex_cli import login_state
    compose = ["docker", "compose", "--env-file", str(root / ".env"), "-f", str(root / "docker" / "compose.yaml"), "exec", "-T", "control-plane"]
    def in_container(args, **kw):
        return run(compose + args, **kw)
    places = {"host": login_state(run)}
    try:
        ok, said = login_state(in_container)
        if not ok and ("executable file not found" in said or "not found" in said.lower() and "codex" in said.lower()):
            said = "codex is not in the control-plane image yet: rebuild it (docker compose build control-plane, then up -d)"
        places["control-plane"] = (ok, said)
    except (OSError, subprocess.SubprocessError) as e:
        places["control-plane"] = (False, f"could not reach the control plane: {e}")
    return places


def codex_switch(root: Path, on: bool, run: Callable = subprocess.run, places: Optional[dict] = None, call: Optional[Callable] = None) -> list[str]:
    """Switch the OpenAI subscription route (`codex exec`, provider codex_cli) on or off. Enabling needs a Codex login
    somewhere and ends with a one-line test call on the cheapest model at its lowest effort."""
    from .models import load_registry
    lines = []
    if on:
        places = places if places is not None else codex_login_places(root, run)
        for where, (ok, said) in places.items():
            lines.append(f"codex login on {where}: {'yes' if ok else 'no'} ({said})")
        if not any(ok for ok, _ in places.values()):
            raise RuntimeError("codex is not logged in anywhere: run `codex login` (ChatGPT subscription) on the host and "
                               "`docker compose exec control-plane codex login` for queued jobs, then run this again")
        if not places.get("control-plane", (False, ""))[0]:
            lines.append("note: queued jobs run in the control plane, which is not logged in; only host runs can use Codex until it is")
    changed = set_status(root / "config" / "models.yaml", "codex_cli", "active" if on else "dormant")
    lines.append(f"codex models {'activated' if on else 'made dormant'}: {', '.join(changed) or 'none changed'}")
    if on:
        from .codex_cli import run as codex_run
        from .effort import rank
        try:
            reg = load_registry(root / "config" / "models.yaml")
            cheapest = min((m for m in reg.models if m.provider == "codex_cli" and m.pricing), key=lambda m: m.pricing.output_per_m)
            low = next(iter(sorted((e for e in cheapest.efforts if e != "ultracode"), key=rank)), None)
            test_dir = root / "runs" / "codex-enable-test"
            res = (call or codex_run)("Reply with the word ok.", cwd=test_dir, model=cheapest.base_model, effort=low, timeout_s=180)
        except Exception:  # noqa: BLE001 - whatever failed, the rows must not stay active behind a refusal; re-raised
            set_status(root / "config" / "models.yaml", "codex_cli", "dormant")
            raise
        lines.append(f"test call here ({'container' if os.path.exists('/.dockerenv') else 'host'}) with {cheapest.id} at effort {low}: "
                     f"{res.text.strip()[:20]!r} ({res.input_tokens} tokens in, {res.output_tokens} out)")
    return lines
