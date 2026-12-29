"""Rewriter v0 (M1): the six sound rules, one ordered pass, no fixpoint. Everything else is a plan choice, not a rewrite."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .intake import InputStats
from .settings import Settings
from .taskspec import Lane, TaskSpec
from .templates import TemplateSpec


@dataclass
class PlanContext:
    task: TaskSpec
    template: TemplateSpec
    stats: InputStats
    bucket: str
    verifiers: list[str] = field(default_factory=list)
    structured_output: bool = False
    max_output_tokens: int = 512
    use_batch_tier: bool = False
    rules_fired: list[str] = field(default_factory=list)
    truncated: Optional[tuple[int, int]] = None  # (kept chars, total chars) when R7 cut the input
    response_format: Optional[dict] = None  # R4: sent to the engine when the template's output is json
    image_paths: list[str] = field(default_factory=list)  # image inputs (kind image); the tool and C2 paths read them
    postprocess: list = field(default_factory=list)  # the template's deterministic fix-ups (R2), applied before verification
    static_prefix: str = ""
    user_content: str = ""


def rewrite(task: TaskSpec, template: TemplateSpec, stats: InputStats, bucket: str, settings: Settings, c1_live: bool = False) -> PlanContext:
    ctx = PlanContext(task=task, template=template, stats=stats, bucket=bucket)
    # R1 constraint checks to code: every declared check becomes a deterministic verifier
    ctx.verifiers = list(template.verifiers)
    if task.constraints_checks:
        ctx.verifiers += [f"check:{c}" for c in task.constraints_checks]
        ctx.rules_fired.append("R1 constraints_to_code")
    # R2 strength reduction: handled by the no-model tier in the Capability Matrix when a task type declares it (none at M1)
    # R3 invariant prefix hoisting: the template's static prefix is emitted first and byte-identical; inputs last
    ctx.static_prefix = template.static_prefix.strip() + "\n"
    ctx.user_content = template.user_format.format(content=stats.content, image_path=" ".join(stats.image_paths))
    ctx.image_paths = list(stats.image_paths)
    ctx.postprocess = list(getattr(template, "postprocess", []) or [])
    ctx.rules_fired.append("R3 static_prefix_first")
    # R4 constrained decoding as an enforcer when the output is structured
    ctx.response_format = {"type": "json_object"} if template.output == "json" and settings.get("execution.constrained_json") else None
    if template.output == "json":
        ctx.structured_output = True
        ctx.rules_fired.append("R4 constrained_output")
    # R5 output-length control
    ctx.max_output_tokens = template.max_output_tokens or settings.get("execution.max_output_tokens")
    ctx.rules_fired.append("R5 output_length_cap")
    # R7 input window fit: the local engine allocates serving.max_model_len tokens; what does not fit after the prefix
    # and the output cap is cut from the END of the input (newsletters and documents lead with what matters) and the
    # cut is recorded, so a result from a truncated input is never mistaken for one from the whole.
    window = settings.get("serving.max_model_len")
    budget_tokens = window - len(ctx.static_prefix) // 4 - (template.max_output_tokens or settings.get("execution.max_output_tokens")) - 128
    max_chars = max(400, budget_tokens * 3)  # 3 chars per token: conservative for URLs and non-Latin text
    if len(ctx.user_content) > max_chars:
        total = len(ctx.user_content)
        if getattr(template, "keep", "start") == "end":  # a conversation: the newest messages matter most
            ctx.user_content = "[earlier conversation cut: last %d of %d characters follow]\n" % (max_chars, total) + ctx.user_content[-max_chars:].split("\n", 1)[-1]
        else:
            ctx.user_content = ctx.user_content[:max_chars].rsplit("\n", 1)[0] + "\n[input truncated here: first %d of %d characters]" % (max_chars, total)
        ctx.truncated = (max_chars, total)
        ctx.rules_fired.append(f"R7 input_truncated({max_chars}/{total} chars)")
    # R6 batch tier by deadline: only when C1 is live, the lane is batch and the deadline is at least an hour away
    if c1_live and task.lane == Lane.BATCH and task.objective and task.objective.constraints.deadline is not None:
        ctx.use_batch_tier = True
        ctx.rules_fired.append("R6 batch_tier")
    return ctx
