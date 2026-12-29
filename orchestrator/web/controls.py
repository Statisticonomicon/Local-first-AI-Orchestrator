"""What the management page shows, derived from the software's own registries rather than written by hand.

- setting_control(): one control per registered setting (orchestrator/settings.py REGISTRY);
- command_forms(): one form per command in the catalogue (orchestrator/commands.py), one control per argument;
- lamps(): the on/off states of the system with the action behind each (GPU mode, breaker, API tier, Codex, services).

The owner's rules for the kind of control (14 September 2026): a binary option is a drag switch; an on/off state of
something running is a lit button (lit when on, click to change); a continuous value with bounds is a slider with its
number shown and editable; a discrete number is a number box; a choice is a selector (radio for a few, dropdown for
many); a set of names is chips; anything that deletes, spends money or writes .env is confirmed, the most dangerous
with the name typed. Every control carries a legend: what it does, its unit, its bounds, and when a change takes effect.
tests/test_web_controls.py checks each of these against the registries, so a new setting or command without a control
fails a test.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from .. import commands as K
from ..settings import REGISTRY, SettingSpec

MODEL_ID_HINT = "dropdown (ids from config/models.yaml)"
RADIO_MAX = 5


def _number(v: float) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def setting_control(spec: SettingSpec, value, origin: str, model_ids: list[str], env_set: Optional[bool] = None) -> dict:
    """The control for one setting: kind, bounds or choices, and the legend parts."""
    c = {"key": spec.key, "component": spec.component, "legend": spec.description, "unit": spec.unit, "origin": origin, "value": value,
         "default": spec.default, "restart": spec.restart_required, "editable": spec.source == "settings" and spec.type != "secret",
         "env_name": spec.env_name() if spec.source == "env" else None}
    if spec.type == "secret":
        return {**c, "kind": "secret", "value": None, "set": bool(env_set), "editable": False,
                "takes_effect": "edit .env, then start the services that read it again (Status screen)"}
    if spec.type == "bool":
        c["kind"] = "switch"
    elif spec.type == "enum":
        c.update(kind="radio" if len(spec.options) <= RADIO_MAX else "dropdown", options=list(spec.options))
    elif spec.gui == MODEL_ID_HINT:
        options = list(model_ids)
        if value not in (None, "") and value not in options:
            options.insert(0, value)  # keep a value the registry no longer lists visible, so it can be seen and changed
        if spec.default == "" and "" not in options:
            options.insert(0, "")
        c.update(kind="dropdown", options=options)
    elif spec.type == "float" and spec.min is not None and spec.max is not None:
        c.update(kind="slider", min=spec.min, max=spec.max, step=spec.step or "any")
    elif spec.type in ("int", "float"):
        c.update(kind="number", min=spec.min, max=spec.max, step=spec.step or (1 if spec.type == "int" else "any"))
    else:
        c["kind"] = "text"
    bounds = f"{_number(spec.min)} to {_number(spec.max)}" + (f", step {_number(spec.step)}" if spec.step else "") if spec.min is not None and spec.max is not None else ""
    c["bounds"] = bounds
    if spec.source == "env":
        c["takes_effect"] = f"edit .env ({spec.env_name()}), then start the services that read it again (Status screen)"
    elif spec.restart_required:
        c["takes_effect"] = "after the services that read it are started again (Status screen)"
    else:
        c["takes_effect"] = "the next run or request; a bulk job already running keeps its configuration snapshot"
    c["changed"] = origin == "file" and value != spec.validate(spec.default) if spec.type != "secret" else False
    c["env_override"] = origin == "env" and spec.source == "settings"
    return c


def setting_controls(settings, env: dict, model_ids: list[str]) -> list[dict]:
    return [setting_control(s, settings.values.get(s.key), settings.origins.get(s.key, "default"), model_ids,
                            env_set=bool(env.get(s.env_name())) if s.type == "secret" else None) for s in REGISTRY]


# ---------------------------------------------------------------------------------------------------- commands

def arg_control(arg: K.Arg, root: Path) -> dict:
    c = {"name": arg.name, "label": arg.name.replace("_", " "), "legend": arg.help, "required": arg.required, "flag": arg.flag}
    if arg.kind == "flag":
        return {**c, "kind": "switch"}
    if arg.kind == "choice":
        return {**c, "kind": "radio" if len(arg.options) <= RADIO_MAX else "dropdown", "options": list(arg.options)}
    if arg.kind == "ref":
        return {**c, "kind": "dropdown", "options": K.options_for(arg, root), "ref": arg.ref}
    if arg.kind == "refs":
        return {**c, "kind": "chips", "options": K.options_for(arg, root), "ref": arg.ref}
    if arg.kind in ("int", "float"):
        bounds = f"{_number(arg.min)} to {_number(arg.max)}" if arg.min is not None and arg.max is not None else ""
        if arg.kind == "float" and arg.min is not None and arg.max is not None:
            return {**c, "kind": "slider", "min": arg.min, "max": arg.max, "step": "any", "bounds": bounds}
        return {**c, "kind": "number", "min": arg.min, "max": arg.max, "step": 1 if arg.kind == "int" else "any", "bounds": bounds}
    if arg.kind == "path":
        where = "a full path under tools.root" if arg.base == "tools" else "a path in this repository"
        return {**c, "kind": "text", "legend": f"{arg.help} ({where})"}
    return {**c, "kind": "text", "pattern": arg.pattern}


def command_forms(root: Path) -> list[dict]:
    """Every catalogue entry as the page draws it, in catalogue order."""
    out = []
    for cmd in K.CATALOGUE:
        typed = None
        if cmd.confirmation == "typed":
            typed = {"arg": cmd.confirm_arg} if cmd.confirm_arg else {"word": cmd.typed_word({})}
        out.append({"id": cmd.id, "group": cmd.group, "usage": cmd.usage(), "path": " ".join(cmd.path + cmd.fixed), "help": cmd.help, "runs_on": cmd.runs_on, "effect": cmd.effect,
                    "effect_legend": K.EFFECT_LEGEND[cmd.effect], "confirmation": cmd.confirmation, "typed": typed, "takes_effect": cmd.takes_effect,
                    "lock": cmd.lock, "page": cmd.page, "screen": cmd.page.split(":", 1)[1] if cmd.page.startswith("screen:") else None,
                    "reason": cmd.reason, "args": [arg_control(a, root) for a in cmd.args if not a.cli_only],
                    "cli_only": [{"name": a.name, "reason": a.cli_only} for a in cmd.args if a.cli_only]})
    return out


# ---------------------------------------------------------------------------------------------------- lamps

def _busy(jobs: list[dict]) -> list[dict]:
    return [j for j in jobs if j["state"] in ("queued", "running", "stopping")]


def lamps(root: Path, env: dict, jobs: list[dict], probe: Optional[Callable[[str], Optional[bool]]] = None) -> dict:
    """The on/off states the page draws as lit buttons, each with what clicking it would run."""
    from .. import apitier, stack
    from ..breaker import read_state as breaker_state
    from ..gpu_mode import MODES, read_state as gpu_state
    from ..hardware_profile import load_profile
    from ..models import load_registry

    busy = _busy(jobs)
    out: dict = {}
    # GPU mode: three lit buttons, one lit
    try:
        g = gpu_state(root)
        error = None
    except RuntimeError as e:
        g, error = {"mode": None}, str(e)
    try:
        prof = load_profile(root / "config" / "hardware-profiles" / f"{env.get('HARDWARE_PROFILE') or 'dev-rtx2060'}.yaml")
        available = [m for m in MODES if m == "normal" or m in prof.gpu_modes]
    except (OSError, ValueError):
        available = ["normal"]
    switching = next((j for j in busy if j.get("lock") == "gpu"), None)
    out["gpu"] = {"mode": g.get("mode"), "since": g.get("since"), "set_by": g.get("set_by"), "paused_tiers": g.get("paused_tiers") or [],
                  "error": error, "modes": [{"mode": m, "on": g.get("mode") == m, "available": m in available, "command": f"gpu-mode-{m}",
                                              "legend": K.BY_ID[f"gpu-mode-{m}"].help, "takes_effect": K.BY_ID[f"gpu-mode-{m}"].takes_effect} for m in MODES],
                  "switching": switching and {"id": switching["id"], "label": switching["label"], "state": switching["state"]}}
    # circuit breaker: lit when tripped (the state that needs a person)
    b = breaker_state(root)
    out["breaker"] = {"on": bool(b.get("tripped")), "reason": b.get("reason"), "command": "breaker-reset",
                      "busy": next((j["label"] for j in busy if j.get("command") == "breaker-reset"), None)}
    # API tier per provider, and Codex: lit when their models are active
    reg = load_registry(root / "config" / "models.yaml")
    st = apitier.status(root, env)
    out["api_tier"] = []
    for provider, (key_name, where) in apitier.PROVIDER_KEYS.items():
        rows = [m for m in reg.models if m.provider == provider]
        out["api_tier"].append({"provider": provider, "on": any(m.status == "active" for m in rows), "key_set": st["keys_set"].get(provider, False),
                                "key_name": key_name, "where": where, "models": len(rows),
                                "busy": next((j["label"] for j in busy if (j.get("command") or "").startswith("api-tier-")), None)})
    codex_rows = [m for m in reg.models if m.provider == "codex_cli"]
    out["codex"] = {"on": any(m.status == "active" for m in codex_rows), "models": len(codex_rows),
                    "busy": next((j["label"] for j in busy if (j.get("command") or "").startswith("codex-")), None)}
    # services: probed over the Compose network, all at once so the page waits for the slowest, not the sum
    names = list(stack.services(root).items())
    ask = probe or (lambda s: stack.probe(root, s))
    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        answers = dict(zip([n for n, _ in names], pool.map(ask, [n for n, _ in names])))
    out["services"] = []
    for name, profiles in names:
        job = next((j for j in busy if (j.get("command") or "") in ("stack-start", "stack-stop") and (j.get("values") or {}).get("service") == name), None)
        out["services"].append({"service": name, "on": answers.get(name), "profiles": profiles, "purpose": stack.PURPOSE.get(name, ""),
                                "gpu_held": name in stack.GPU_HELD, "critical": stack.CRITICAL.get(name), "busy": job and job["label"]})
    # whole profiles (obs): lit only when every service in it answers; partial when some do, which a start completes
    out["profiles"] = []
    for profile, members in stack.switchable_profiles(root).items():
        answering = sum(1 for m in members if answers.get(m))
        on = answering == len(members)
        job = next((j for j in busy if (j.get("command") or "") in ("stack-profile-start", "stack-profile-stop")
                    and (j.get("values") or {}).get("profile") == profile), None)
        out["profiles"].append({"profile": profile, "services": members, "total": len(members), "answering": answering,
                                "on": on, "partial": 0 < answering < len(members),
                                "command": "stack-profile-stop" if on else "stack-profile-start",
                                "legend": stack.PROFILE_PURPOSE.get(profile, f"the services of the Compose profile {profile}"),
                                "busy": job and job["label"]})
    return out
