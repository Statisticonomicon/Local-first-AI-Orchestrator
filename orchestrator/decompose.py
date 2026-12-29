"""Decomposition (BR-02): one task split into parts that run on different tiers, decided once per task type in
config/decompositions.yaml rather than per item. Code steps are deterministic and free; model steps go through the
normal cascade, so escalation to the cloud still happens only where a check fails. The per-item record shows every part
and where it ran, which is what "which parts ran locally and which in the cloud" means in this system.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import yaml
from pydantic import BaseModel, Field, model_validator

from .taskspec import TaskSpec


class StepRow(BaseModel):
    id: str
    kind: str = Field(..., description="code | model")
    inputs: list[dict] = Field(default_factory=lambda: [{"ref": "task"}])
    op: Optional[str] = None
    params: dict = Field(default_factory=dict)
    task_type: Optional[str] = None
    template_id: Optional[str] = Field(None, description="None: the task's own template (so a job's --template applies to the model part)")
    cloud: str = Field("allowed", description="allowed | never: never pins a model step to the local tiers")

    @model_validator(mode="after")
    def _shape(self) -> "StepRow":
        if self.kind == "code" and self.op not in CODE_OPS:
            raise ValueError(f"step {self.id}: unknown code op {self.op!r}; known {sorted(CODE_OPS)}")
        if self.kind == "model" and not self.task_type:
            raise ValueError(f"step {self.id}: a model step needs a task_type")
        if self.kind not in ("code", "model"):
            raise ValueError(f"step {self.id}: kind must be code or model")
        if self.cloud not in ("allowed", "never"):
            raise ValueError(f"step {self.id}: cloud must be allowed or never")
        if self.kind == "code" and self.op == "select_section":
            rules = list((self.params.get("by_source") or {}).values()) or [self.params]
            try:
                for rule in rules:
                    if rule.get("mode", "heading") not in ("heading", "range", "whole"):
                        raise ValueError(f"unknown mode {rule.get('mode')!r}")
                    for key in ("list_end", "section_end", "heading_exclude", "start", "end"):
                        for pat in rule.get(key, []):
                            re.compile(pat)
                    re.compile(rule.get("heading", "^$"))
            except re.error as exc:
                raise ValueError(f"step {self.id}: bad pattern in params: {exc}") from exc
        return self


class Decomposition(BaseModel):
    description: str = ""
    steps: list[StepRow]

    @model_validator(mode="after")
    def _refs(self) -> "Decomposition":
        seen = {"task"}
        for st in self.steps:
            for ref in st.inputs:
                if ref.get("ref") not in seen:
                    raise ValueError(f"step {st.id}: input ref {ref.get('ref')!r} is not the task or an earlier step")
            seen.add(st.id)
        if not self.steps or self.steps[-1].kind != "model":
            raise ValueError("a decomposition ends with a model step (its output is the task's output)")
        return self


class DecompositionFile(BaseModel):
    version: int
    decompositions: dict[str, Decomposition]


def load_decompositions(path: str | Path) -> dict[str, Decomposition]:
    p = Path(path)
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as fh:
        return DecompositionFile.model_validate(yaml.safe_load(fh)).decompositions


# ---- code ops ----------------------------------------------------------------------------------------------------

def _source_of(lines: list[str]) -> Optional[str]:
    for ln in lines[:5]:
        if ln.lower().startswith("source:"):
            return ln.split(":", 1)[1].strip()
    return None


def select_section(text: str, params: dict) -> tuple[str, dict]:
    """Keep the header lines and the part of the body worth summarising. With `by_source`, the header's `source:` line
    picks a rule; `default` (or the top-level params) covers the rest. Modes:
      heading  the first heading after the headline list, up to the next section marker (The Neuron)
      range    from the first `start` match to the first `end` match after it (a lead story, a letter, an essay)
      whole    the whole body (link roundups have no main story)
    Every mode is cut at max_chars. A rule that finds nothing returns the whole text and says so, never a silent cut."""
    lines = text.splitlines()
    keep_header = int(params.get("keep_header_lines", 0))
    header, body = lines[:keep_header], lines[keep_header:]
    rules = params.get("by_source")
    source = _source_of(lines)
    rule = (rules.get(source) or rules.get("default") or {"mode": "whole"}) if rules else params
    mode = rule.get("mode", "heading")
    max_chars = int(rule.get("max_chars", params.get("max_chars", 7000)))
    info: dict = {"source": source, "mode": mode}
    start = end = None
    if mode == "heading":
        list_end = [re.compile(p) for p in rule.get("list_end", [])]
        heading = re.compile(rule.get("heading", r"^\S.{11,}$"))
        heading_exclude = [re.compile(p) for p in rule.get("heading_exclude", [])]
        section_end = [re.compile(p) for p in rule.get("section_end", [])]
        window = int(rule.get("list_window", 40))  # the headline list sits near the top; later "P.S" lines must not move it
        list_hits = [i for i, ln in enumerate(body[:window]) if any(p.search(ln) for p in list_end)]
        after_list = list_hits[-1] + 1 if list_hits else 0
        for i in range(after_list, min(len(body), after_list + 80)):
            if heading.match(body[i]) and not any(p.search(body[i]) for p in heading_exclude):
                start = i
                break
        if start is None and list_hits and after_list < len(body):
            start = after_list  # a story heading without an emoji: the story begins right after the headline list
            info["heading_fallback"] = True
        if start is not None:
            end = next((i for i in range(start + 1, len(body)) if any(p.search(body[i]) for p in section_end)), len(body))
            info["heading"] = body[start][:80]
    elif mode == "range":
        starts = [re.compile(p) for p in rule.get("start", [])]
        ends = [re.compile(p) for p in rule.get("end", [])]
        hit = next((i for i, ln in enumerate(body) if any(p.search(ln) for p in starts)), None)
        if hit is not None:
            start = hit if rule.get("include_start", True) else hit + 1
            end = next((i for i in range(start + 1, len(body)) if any(p.search(body[i]) for p in ends)), len(body))
            if rule.get("include_end") and end < len(body):
                end += 1
            info["heading"] = body[start][:80] if start < len(body) else ""
    elif mode == "whole":
        start, end = 0, len(body)
        ends = [re.compile(p) for p in rule.get("end", [])]
        end = next((i for i in range(len(body)) if any(p.search(body[i]) for p in ends)), len(body))
    else:
        raise ValueError(f"unknown select_section mode {mode!r}")
    if start is None:
        return text, {**info, "selected": False, "reason": f"no match for mode {mode}", "chars": len(text)}
    section = "\n".join(body[start:end])
    cut = False
    if len(section) > max_chars:
        section, cut = section[:max_chars].rsplit("\n", 1)[0], True
    out = "\n".join(header) + ("\n\n" if header else "") + section
    return out, {**info, "selected": True, "chars": len(out), "of": len(text), "cut_at_max_chars": cut}


def passthrough(text: str, params: dict) -> tuple[str, dict]:
    return text, {"chars": len(text)}


CODE_OPS: dict[str, Callable] = {"select_section": select_section, "passthrough": passthrough}


# ---- running -----------------------------------------------------------------------------------------------------

@dataclass
class Part:
    id: str
    kind: str
    tier: str
    cost: float
    latency_s: float
    passed: bool
    info: dict = field(default_factory=dict)


def run_decomposed(task: TaskSpec, decomposition: Decomposition, root: Path, run_model: Callable, gather_text: Callable) -> tuple[list[Part], object, str]:
    """Run the steps in order. run_model(TaskSpec) -> RunResult for model steps; gather_text(task) -> the task's own
    input text. Returns (parts, the last model step's RunResult, the final output text)."""
    outputs: dict[str, str] = {"task": gather_text(task)}
    parts: list[Part] = []
    last = None
    step_dir = root / "runs" / task.task_id / "steps"
    step_dir.mkdir(parents=True, exist_ok=True)
    for st in decomposition.steps:
        text_in = "\n\n".join(outputs[ref["ref"]] for ref in st.inputs)
        t0 = time.time()
        if st.kind == "code":
            out, info = CODE_OPS[st.op](text_in, st.params)
            part = Part(st.id, "code", "L-1", 0.0, round(time.time() - t0, 3), True, info)
        else:
            spec = {"task_type": st.task_type, "template_id": st.template_id or task.template_id, "inputs": [{"kind": "text", "content": text_in}],
                    "data_class": "local_only" if st.cloud == "never" else task.data_class.value, "value_class": task.value_class.value,
                    "objective": task.objective.model_dump(mode="json"), "lane": task.lane.value,
                    "overrides": {**task.overrides.model_dump(mode="json"), "decompose": False}, "task_id": f"{task.task_id}-{st.id}",
                    "version_vector": {**(task.version_vector or {}), "part_of": task.task_id, "part": st.id}}
            res = run_model(TaskSpec.model_validate(spec))
            last = res
            out = res.final.output if res.final is not None else ""
            tier = res.final.plan.tier if res.final is not None else "none"
            part = Part(st.id, "model", tier, sum(a.cost for a in res.attempts), round(sum(a.latency_s for a in res.attempts), 1), bool(res.passed),
                        {"plan": res.final.plan.plan_id if res.final else None, "attempts": len(res.attempts), "task_id": res.task.task_id})
        outputs[st.id] = out
        parts.append(part)
        (step_dir / f"{st.id}.json").write_text(json.dumps({"id": part.id, "kind": part.kind, "tier": part.tier, "cost": part.cost, "latency_s": part.latency_s,
                                                          "passed": part.passed, "info": part.info, "chars_in": len(text_in), "chars_out": len(out)}, indent=1), encoding="utf-8")
        if st.kind == "model" and not res.passed:
            break  # the task's outcome is this step's outcome; later steps would only dress a failure
    return parts, last, outputs[parts[-1].id] if parts else ""
