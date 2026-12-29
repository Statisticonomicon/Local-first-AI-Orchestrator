"""Template registry: plan skeletons per task type with a byte-stable static prefix (rewriter rule 3)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field


class TemplateSpec(BaseModel):
    id: str
    task_types: list[str]
    static_prefix: str
    user_format: str = "{content}"
    output: str = "text"  # text | json
    max_output_tokens: Optional[int] = None
    verifiers: list[str] = Field(default_factory=lambda: ["nonempty"])
    k_local: int = Field(1, ge=1, description="samples on local tiers when a deterministic verifier exists")
    keep: str = Field("start", description="start | end: which end of an over-long input survives the window cut (R7); chats keep the end")
    postprocess: list[dict] = Field(default_factory=list, description="deterministic fix-ups applied to every output before verification (R2), e.g. {op: json_drop_keys, keys: [links]}")

    def for_task_type(self, task_type: str, overrides: dict) -> "TemplateSpec":
        o = overrides.get(task_type) or {}
        return self.model_copy(update={k: v for k, v in o.items() if k in type(self).model_fields})


def load_templates(path: str | Path) -> dict[str, TemplateSpec]:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    out = {}
    for tid, body in raw["templates"].items():
        per = body.pop("per_task_type", {}) or {}
        t = TemplateSpec(id=tid, **body)
        out[tid] = (t, per)
    return {tid: t for tid, (t, _) in out.items()} | {f"{tid}::per": per for tid, (_, per) in out.items()}


def resolve(templates: dict, template_id: str, task_type: str) -> TemplateSpec:
    if template_id not in templates:
        raise KeyError(f"unknown template {template_id}; see config/templates.yaml")
    t: TemplateSpec = templates[template_id]
    if task_type not in t.task_types:
        raise ValueError(f"template {template_id} does not serve task type {task_type}")
    return t.for_task_type(task_type, templates.get(f"{template_id}::per", {}))
