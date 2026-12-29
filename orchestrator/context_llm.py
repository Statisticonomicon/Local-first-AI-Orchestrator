"""The two local-model calls of the Context Manager: summarising a finished topic into handover sections, and the
boundary check that may veto a drift signal. Both go through the gateway with the local-only key: chat content never
leaves the machine for context management."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Optional

SUMMARY_PROMPT = """You write a handover for a finished topic of a conversation. Reply with exactly one JSON object and
nothing else. Keys: "title" (a short name for the topic, at most eight words), "scope" (one sentence: what the topic was
about), "established" (up to eight short sentences: decisions made and facts settled in the conversation), "open_questions"
(up to five short questions still unanswered). Use only what the conversation says."""

BOUNDARY_PROMPT = """Two parts of one conversation follow: EARLIER (the current topic) and LATEST (the newest messages).
Classify LATEST. Reply with exactly one JSON object: {"label": "same" | "subtopic" | "new" | "aside"}. same: continues the
topic; subtopic: a detail of the same topic; new: a different subject; aside: a short tangent that will return."""


def _gateway(root: Path) -> tuple[str, str]:
    from .executor import _env
    env = _env(root)
    key = os.environ.get("LFO_KEY_LOCAL_ONLY") or env.get("LFO_KEY_LOCAL_ONLY", "")
    if not key:
        raise RuntimeError("LFO_KEY_LOCAL_ONLY missing: run `lfo gateway keys`")
    return os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000"), key


def _json_call(root: Path, model: str, system: str, user: str, max_tokens: int, call: Optional[Callable] = None) -> dict:
    from .executor import gateway_call
    base, key = _gateway(root)
    fn = call or gateway_call
    r = fn(base, key, model, system, user, max_tokens, 0.0, response_format={"type": "json_object"}, wait_s=120)
    text = r["text"].strip().strip("`")
    if text.startswith("json"):
        text = text[4:]
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return obj if isinstance(obj, dict) else {}


def summariser(root: Path, model: str, call: Optional[Callable] = None) -> Callable[[str], dict]:
    def _summarise(text: str) -> dict:
        obj = _json_call(root, model, SUMMARY_PROMPT, text[-9000:], 500, call)
        if not obj.get("title"):
            first = next((ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.startswith("user:")), "Untitled topic")
            obj.setdefault("title", " ".join(first.split()[:8]) or "Untitled topic")  # the model failed: a title from the first question
        return obj
    return _summarise


def boundary_check(root: Path, model: str, earlier: str, latest: str, call: Optional[Callable] = None) -> str:
    obj = _json_call(root, model, BOUNDARY_PROMPT, f"EARLIER:\n{earlier[-4000:]}\n\nLATEST:\n{latest[-2000:]}", 20, call)
    label = str(obj.get("label", "")).lower()
    return label if label in ("same", "subtopic", "new", "aside") else "unknown"
