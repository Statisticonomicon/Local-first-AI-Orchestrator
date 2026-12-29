"""LiteLLM gateway administration: one virtual key per data class.

This is the gateway half of the Data Class Gate (BR-10): a key for local_only
tasks lists only local models, so a misrouted local-only request cannot reach a
cloud model even if the Router is wrong. Keys are created once per machine
through the proxy's own API, stored in .env under the names the settings
registry indexes, and never printed.

A fourth key, the research key, is not a data class: it reaches the local models plus the models with status
`testing` (abliterated or home-made variants), and never a cloud model. It exists so research models cannot be used
by accident: no data-class key, and so neither the chat nor any routed task, can call them.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from .models import ModelRegistry

LOCAL_PROVIDERS = ("vllm", "llama_cpp", "ollama")
DATA_CLASS_KEYS = {
    "local_only": {"alias": "lfo-local-only", "env": "LFO_KEY_LOCAL_ONLY"},
    "cloud_allowed": {"alias": "lfo-cloud-allowed", "env": "LFO_KEY_CLOUD_ALLOWED"},
    "cloud_after_approval": {"alias": "lfo-cloud-after-approval", "env": "LFO_KEY_CLOUD_AFTER_APPROVAL"},
}
RESEARCH_KEY = {"alias": "lfo-research", "env": "LFO_KEY_RESEARCH"}


def models_for(data_class: str, registry: ModelRegistry) -> list[str]:
    """Gateway model ids a key may call: local models for local_only; local plus active API models otherwise."""
    local = [m.id for m in registry.models if m.status == "active" and m.provider in LOCAL_PROVIDERS]
    if data_class == "local_only":
        return local
    cloud = [m.id for m in registry.models if m.status == "active" and m.engine == "api"]
    return local + cloud


def research_models(registry: ModelRegistry) -> list[str]:
    """Gateway model ids the research key may call: the active local models, then the local testing models. No cloud."""
    local = models_for("local_only", registry)
    return local + [m.id for m in registry.models if m.status == "testing" and m.provider in LOCAL_PROVIDERS]


def key_specs(registry: ModelRegistry) -> list[tuple[str, dict, list[str]]]:
    """(name, alias and env name, allowed models) for every key the orchestrator manages, data classes first."""
    return [(dc, spec, models_for(dc, registry)) for dc, spec in DATA_CLASS_KEYS.items()] + [("research", RESEARCH_KEY, research_models(registry))]


def _post(base_url: str, path: str, token: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(base_url.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode() or "{}")
        except json.JSONDecodeError:
            return exc.code, {}


def env_has(env_path: Path, name: str) -> bool:
    if not env_path.exists():
        return False
    return re.search(rf"^{re.escape(name)}=\S+", env_path.read_text(encoding="utf-8"), re.M) is not None


def ensure_keys(base_url: str, master_key: str, registry: ModelRegistry, env_path: Path) -> list[str]:
    """Create the missing per-data-class keys and append them to .env. Returns one status line per class; no key values."""
    lines = []
    for data_class, spec, allowed in key_specs(registry):
        if env_has(env_path, spec["env"]):
            lines.append(f"{data_class}: {spec['env']} already set in .env")
            continue
        status, body = _post(base_url, "/key/generate", master_key,
                             {"key_alias": spec["alias"], "models": allowed, "metadata": {"data_class": data_class, "created_by": "orchestrator gateway keys"}})
        if status != 200 or "key" not in body:
            raise RuntimeError(f"{data_class}: key generation failed (HTTP {status}): {str(body)[:200]}")
        with open(env_path, "a", encoding="utf-8") as fh:
            fh.write(f"{spec['env']}={body['key']}\n")
        lines.append(f"{data_class}: created key alias {spec['alias']} for models {allowed}; stored as {spec['env']}")
    return lines


def sync_keys(base_url: str, master_key: str, registry: ModelRegistry, env: dict, post=None) -> list[str]:
    """Push the current model lists to the keys that exist, after config/models.yaml changed. One line per key."""
    post = post or _post
    lines = []
    for _name, spec, allowed in key_specs(registry):
        key = env.get(spec["env"])
        if not key:
            continue
        code, _body = post(base_url, "/key/update", master_key, {"key": key, "models": allowed})
        lines.append(f"key {spec['alias']}: models updated (HTTP {code})")
    return lines


def gate_allowed(status: int) -> bool:
    """Whether a gate check's HTTP status shows the key may use the model. 401/403: refused by the key; 400/404: the
    gateway does not know the model (for example a changed config it never reloaded), which proves nothing either way.
    Anything else, a backend error included, got past the gate."""
    return status not in (400, 401, 403, 404)


def gate_check(base_url: str, key: str, model: str) -> int:
    """HTTP status of a minimal chat request; 401 means the key is not allowed to use the model (the gate held)."""
    status, _ = _post(base_url, "/v1/chat/completions", key, {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1})
    return status
