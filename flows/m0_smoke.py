"""M0 smoke flow: one prompt to the local model through the LiteLLM gateway, from a Prefect flow, traced in Langfuse.

Run from the host venv with PREFECT_API_URL set:
  PREFECT_API_URL=http://127.0.0.1:4200/api .venv/bin/python flows/m0_smoke.py
Acceptance (master plan M0): a Prefect flow sends a prompt through LiteLLM; the call appears in Langfuse. The Claude API
half of that acceptance is deferred because tier C1 is dormant by decision (11 September 2026).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

from prefect import flow, task

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    raise LookupError(f"{name} not in .env")


@task(retries=1)
def ask_gateway(model: str, prompt: str, data_class: str = "cloud_allowed", trace_name: str = "m0-smoke") -> dict:
    """One chat completion through LiteLLM with the key of the given data class; metadata names the Langfuse trace."""
    key = _env({"local_only": "LFO_KEY_LOCAL_ONLY", "cloud_allowed": "LFO_KEY_CLOUD_ALLOWED", "cloud_after_approval": "LFO_KEY_CLOUD_AFTER_APPROVAL"}[data_class])
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 80,
            "metadata": {"trace_name": trace_name, "tags": ["m0", data_class], "generation_name": "smoke"}}
    req = urllib.request.Request(os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000") + "/v1/chat/completions",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        d = json.loads(resp.read().decode())
    return {"reply": d["choices"][0]["message"]["content"].strip(), "usage": d.get("usage"), "model": d.get("model")}


@flow(name="m0-smoke", log_prints=True)
def m0_smoke(model: str = "local-l0-placeholder") -> dict:
    result = ask_gateway(model, "Reply with one short sentence: what does a task optimiser do?")
    print(f"model={result['model']} usage={result['usage']}")
    print(f"reply={result['reply'][:160]}")
    return result


if __name__ == "__main__":
    out = m0_smoke()
    sys.exit(0 if out.get("reply") else 1)
