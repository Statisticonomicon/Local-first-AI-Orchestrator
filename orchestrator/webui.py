"""Install the orchestrator's plug-ins into Open WebUI: sign in with the admin account from .env, create or update each
function from openwebui/*.py, set its valves (API address and token), switch it on and make it global. Idempotent."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

PLUGINS = {
    "lfo_context_filter": {"file": "lfo_context_filter.py", "name": "LFO Context Manager", "global": True},
    "lfo_topic_actions": {"file": "lfo_topic_actions.py", "name": "LFO Topic", "global": True},
    "lfo_tags_filter": {"file": "lfo_tags_filter.py", "name": "LFO Tags", "global": True},
}


def _req(base: str, method: str, path: str, token: Optional[str] = None, body: Optional[dict] = None) -> dict:
    req = urllib.request.Request(base.rstrip("/") + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode() or "null"
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:300]
        raise RuntimeError(f"Open WebUI {method} {path} -> HTTP {exc.code}: {detail}") from exc


def description_of(source: str) -> str:
    m = re.search(r"^description:\s*(.+?)(?:\n\S|\n\"\"\")", source, re.S | re.M)
    return " ".join(m.group(1).split()) if m else ""


def install(root: Path, env: dict, base: Optional[str] = None, only: Optional[list[str]] = None) -> list[str]:
    base = base or ("http://open-webui:8080" if os.path.exists("/.dockerenv") else "http://127.0.0.1:3000")
    email, password = env.get("WEBUI_ADMIN_EMAIL"), env.get("WEBUI_ADMIN_PASSWORD")
    if not email or not password:
        raise RuntimeError("WEBUI_ADMIN_EMAIL and WEBUI_ADMIN_PASSWORD are missing from .env: run install.sh, then `docker compose ... up -d open-webui`")
    token = _req(base, "POST", "/api/v1/auths/signin", body={"email": email, "password": password}).get("token")
    if not token:
        raise RuntimeError("sign-in to Open WebUI returned no token; is the admin account the one in .env?")
    api_url = "http://api:4100"
    valves = {"api_url": api_url, "api_token": env.get("LFO_API_TOKEN", "")}
    done = []
    existing = {f["id"]: f for f in (_req(base, "GET", "/api/v1/functions/", token) or [])}
    for fid, spec in PLUGINS.items():
        if only and fid not in only:
            continue
        path = root / "openwebui" / spec["file"]
        if not path.exists():
            continue
        source = path.read_text(encoding="utf-8")
        form = {"id": fid, "name": spec["name"], "content": source, "meta": {"description": description_of(source), "manifest": {}}}
        if fid in existing:
            _req(base, "POST", f"/api/v1/functions/id/{fid}/update", token, form)
        else:
            _req(base, "POST", "/api/v1/functions/create", token, form)
        spec_valves = _req(base, "GET", f"/api/v1/functions/id/{fid}/valves/spec", token) or {}
        wanted = {k: v for k, v in valves.items() if k in (spec_valves.get("properties") or {})}
        if wanted:
            _req(base, "POST", f"/api/v1/functions/id/{fid}/valves/update", token, wanted)
        f = _req(base, "GET", f"/api/v1/functions/id/{fid}", token)
        if not f.get("is_active"):
            _req(base, "POST", f"/api/v1/functions/id/{fid}/toggle", token)
        if spec["global"] and not f.get("is_global"):
            _req(base, "POST", f"/api/v1/functions/id/{fid}/toggle/global", token)
        done.append(fid)
    return done
