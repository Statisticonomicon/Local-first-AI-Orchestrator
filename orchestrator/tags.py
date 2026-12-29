"""Chat tags: a free-text instruction with #tags becomes a TaskSpec (the chat entry point's mapping, docs/INTERFACE.md).

Tags set fields; anything not tagged takes the defaults. Data class defaults to local_only and only #cloud or
#cloud-approval widen it, so a chat message never reaches a cloud model by omission. A level tag never widens it:
#frontier, #opus or #fable without #cloud or #cloud-approval is refused.
"""

from __future__ import annotations

import re

from .taskspec import TaskSpec

TAGS = {
    "#local": ("overrides", "local"), "#frontier": ("overrides", "cloud"), "#opus": ("overrides", "opus"), "#fable": ("overrides", "fable"),
    "#cheap": ("objective", "min_cost"), "#fast": ("objective", "max_speed"), "#accurate": ("objective", "max_accuracy"), "#factual": ("objective", "max_factuality"),
    "#throwaway": ("value", "throwaway"), "#useful": ("value", "useful"), "#important": ("value", "important"), "#critical": ("value", "critical"),
    "#instant": ("effort", "none"), "#effort-low": ("effort", "low"), "#effort-medium": ("effort", "medium"), "#effort-high": ("effort", "high"),
    "#extra-high": ("effort", "xhigh"), "#xhigh": ("effort", "xhigh"), "#effort-max": ("effort", "max"), "#ultracode": ("effort", "ultracode"),
    "#batch": ("lane", "batch"), "#interactive": ("lane", "interactive"),
    "#cloud": ("data_class", "cloud_allowed"), "#cloud-approval": ("data_class", "cloud_after_approval"), "#localonly": ("data_class", "local_only"),
}
_TAG_RE = re.compile(r"(?<!\w)(#[a-z-]+)")


def parse(text: str) -> tuple[str, dict]:
    """Return (clean text, fields). Unknown tags are left in the text untouched."""
    fields: dict = {}
    def repl(m):
        tag = m.group(1).lower()
        if tag in TAGS:
            kind, value = TAGS[tag]
            fields[kind] = value
            return ""
        return m.group(0)
    clean = _TAG_RE.sub(repl, text)
    return re.sub(r"[ \t]{2,}", " ", clean).strip(), fields


def taskspec_from_text(text: str, task_type: str = "chat_turn", template_id: str = "quicktask_v0") -> TaskSpec:
    clean, f = parse(text)
    if not clean:
        raise ValueError("no instruction left after removing tags")
    value = f.get("value", "useful")
    spec = {"task_type": task_type, "template_id": template_id, "inputs": [{"kind": "text", "content": clean}],
            "data_class": f.get("data_class", "local_only"), "value_class": value, "lane": f.get("lane", "interactive")}
    if "objective" in f:
        spec["objective"] = {"primary": f["objective"]}
    elif value in ("useful", "important"):
        spec["objective"] = {"primary": "min_cost"}
    if "overrides" in f or "effort" in f:
        spec["overrides"] = {k: v for k, v in (("tier", f.get("overrides")), ("effort", f.get("effort"))) if v}
    return TaskSpec.model_validate(spec)
