"""Capability Matrix v0 and the table-lookup EXPLAIN.

The matrix is configuration, not code: task types, their minimum tier, their
verifiers and their escalation path live in `config/capability-matrix.yaml`.
`explain()` is Routing Policy v0 as a pure table lookup with a logged reason for
every decision (BR-03). It does not execute anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .hardware_profile import TIER_ORDER, HardwareProfile
from .models import ModelRegistry
from .taskspec import DataClass, TaskSpec, TierOverride

CLOUD_TIERS = {"C1", "C2"}


class TaskTypeRow(BaseModel):
    min_tier: str
    tool: Optional[str] = Field(None, description="id of a registered tool that does this task type on the no-model tier (L-1)")
    verifiers: list[str] = Field(default_factory=list)
    escalate_to: Optional[str] = None
    after_failures: int = Field(2, ge=1)
    effort_start: Optional[str] = Field(None, description="lowest reasoning effort for this task type; routing.default_effort when absent")
    effort_top: Optional[str] = Field(None, description="highest effort offered automatically; routing.max_effort when absent; ultracode opts the type in for critical tasks")
    note: Optional[str] = None

    @field_validator("effort_start", "effort_top")
    @classmethod
    def _effort(cls, v):
        from .effort import normalise
        return normalise(v)

    @model_validator(mode="after")
    def _band(self) -> "TaskTypeRow":
        from .effort import rank
        if self.effort_start and self.effort_top and rank(self.effort_start) > rank(self.effort_top):
            raise ValueError(f"effort_start {self.effort_start} is above effort_top {self.effort_top}")
        return self


class ModelRow(BaseModel):
    id: str
    tier: str
    base_model: str
    adapter: Optional[str] = None
    quantisation: Optional[str] = None
    accepts_sampling_params: bool
    effort_default: Optional[str] = None
    cost_model: str = Field(..., description="list_price | simulated_list_price | electricity")
    status: str = "active"


class CapabilityMatrix(BaseModel):
    version: int
    tiers: dict[str, dict]
    task_types: dict[str, TaskTypeRow]
    models: list[ModelRow] = Field(default_factory=list, description="DEPRECATED 0.0.1: model rows live in config/models.yaml")

    @model_validator(mode="after")
    def _check(self) -> "CapabilityMatrix":
        for t in self.tiers:
            if t not in TIER_ORDER:
                raise ValueError(f"unknown tier {t}")
        for name, row in self.task_types.items():
            if row.min_tier not in TIER_ORDER:
                raise ValueError(f"task type {name}: unknown min_tier {row.min_tier}")
            if row.escalate_to is not None and row.escalate_to not in TIER_ORDER:
                raise ValueError(f"task type {name}: unknown escalate_to {row.escalate_to}")
            if row.escalate_to is not None and TIER_ORDER.index(row.escalate_to) <= TIER_ORDER.index(row.min_tier):
                raise ValueError(f"task type {name}: escalate_to must be above min_tier")
        for m in self.models:
            if m.tier not in TIER_ORDER:
                raise ValueError(f"model {m.id}: unknown tier {m.tier}")
        return self


def load_matrix(path: str | Path) -> CapabilityMatrix:
    with open(path, encoding="utf-8") as fh:
        return CapabilityMatrix.model_validate(yaml.safe_load(fh))


@dataclass
class Explain:
    """EXPLAIN v0: the permitted tier chain and the reason for each decision."""

    task_id: str
    task_type: str
    chain: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    needs_approval: bool = False
    models: dict[str, list[str]] = field(default_factory=dict)

    def render(self) -> str:
        lines = [f"EXPLAIN task {self.task_id} ({self.task_type})"]
        lines.append("  tier chain: " + (" -> ".join(self.chain) if self.chain else "(none: task cannot run on this profile)"))
        for tier, ids in self.models.items():
            lines.append(f"  models on {tier}: {', '.join(ids)}")
        if self.needs_approval:
            lines.append("  cloud steps require approval (data_class=cloud_after_approval)")
        for r in self.reasons:
            lines.append(f"  - {r}")
        return "\n".join(lines)


def _first_available(tier: str, profile: HardwareProfile, reasons: list[str]) -> Optional[str]:
    seen: set[str] = set()
    while tier and tier not in seen:
        seen.add(tier)
        b = profile.tier_bindings[tier]
        if b.available:
            return tier
        reasons.append(f"tier {tier} absent on profile {profile.name} ({b.note or 'engine null or dormant'})"
                       + (f"; falling through to {b.fallback}" if b.fallback else ""))
        tier = b.fallback or ""
    return None


# Each provider reachable two ways: (API provider on C1, subscription CLI provider on C2, the setting that chooses)
ROUTE_PAIRS = (("anthropic", "claude_code", "claude"), ("openai", "codex_cli", "openai"))


def _apply_routes(chain: list[str], ex: "Explain", registry: ModelRegistry, routes: dict) -> list[str]:
    """routing.claude_route and routing.openai_route: which of the two routes to a provider's models stays a candidate.
    auto keeps both for the planner to rank; cli removes the provider from the API tier; api removes its subscription
    CLI whenever the API tier offers one of its models."""
    provider = lambda mid: getattr(registry.get(mid), "provider", "")
    for api_p, cli_p, name in ROUTE_PAIRS:
        route = routes.get(name, "auto")
        if route not in ("auto", "api", "cli"):
            raise ValueError(f"routing.{name}_route must be auto, api or cli, not {route!r}")
        if route == "cli" and "C1" in ex.models:
            dropped = [m for m in ex.models["C1"] if provider(m) == api_p]
            ex.models["C1"] = [m for m in ex.models["C1"] if provider(m) != api_p]
            if dropped:
                ex.reasons.append(f"routing.{name}_route cli: {name} models run through the subscription CLI only; {', '.join(dropped)} not offered on C1")
        if route == "api" and any(provider(m) == api_p for m in ex.models.get("C1", [])) and "C2" in ex.models:
            dropped = [m for m in ex.models["C2"] if provider(m) == cli_p]
            ex.models["C2"] = [m for m in ex.models["C2"] if provider(m) != cli_p]
            if dropped:
                ex.reasons.append(f"routing.{name}_route api: the API tier is on, so {name} models run through the API; {', '.join(dropped)} not offered on C2")
    kept = []
    for t in chain:
        if t in ex.models and not ex.models[t]:
            ex.models.pop(t)
            ex.reasons.append(f"tier {t} dropped: the route settings left it no model")
            continue
        kept.append(t)
    return kept


def explain(task: TaskSpec, matrix: CapabilityMatrix, profile: HardwareProfile,
            registry: Optional[ModelRegistry] = None, allow_testing_models: bool = False, routes: Optional[dict] = None) -> Explain:
    """Routing Policy v0 as a table lookup. Order: data-class gate, override,
    matrix minimum tier, profile availability, escalation, then (with a model
    registry) routable models per tier; a tier with no routable model is dropped."""
    ex = Explain(task_id=task.task_id, task_type=task.task_type)
    task.check_supported()
    row = matrix.task_types.get(task.task_type)
    if row is None:
        ex.reasons.append(f"task_type {task.task_type} is not in the Capability Matrix; refusing")
        return ex

    def allowed(tier: str) -> bool:
        if tier in CLOUD_TIERS and task.data_class == DataClass.LOCAL_ONLY:
            ex.reasons.append(f"data-class gate: {tier} deleted from the plan space (local_only)")
            return False
        return True

    start = row.min_tier
    ex.reasons.append(f"Capability Matrix: minimum tier for {task.task_type} is {start}")
    if row.tool:
        ex.reasons.append(f"tool {row.tool} is named for this work type: when it is active and pinned the planner runs it on L-1 (`lfo run` shows the plan)")
    if task.overrides.tier == TierOverride.LOCAL:
        ex.reasons.append("user override #local: escalation to cloud disabled")
    elif task.overrides.tier in (TierOverride.CLOUD, TierOverride.OPUS, TierOverride.FABLE):
        start = "C2"
        ex.reasons.append(f"user override #{task.overrides.tier.value}: starting at C2"
                          + ("" if task.overrides.tier == TierOverride.CLOUD else f", pinned to the {task.overrides.tier.value} model"))

    chain: list[str] = []
    tier = _first_available(start, profile, ex.reasons)
    if tier and allowed(tier):
        chain.append(tier)
    esc = row.escalate_to
    if esc and task.overrides.tier != TierOverride.LOCAL:
        e = _first_available(esc, profile, ex.reasons)
        if e and e not in chain and allowed(e):
            chain.append(e)
            ex.reasons.append(f"escalation to {e} after {row.after_failures} failed verifications; one escalation per item")
    # a reachable cloud level also offers the API tier when it is switched on: the planner then ranks the cheaper API
    # call against Claude Code, unless the task pins a named Claude Code model
    text_only = not any(i.kind in ("image", "binary") for i in task.inputs)
    if not text_only and ("C1" in chain or (profile.tier_bindings.get("C1") is not None and profile.tier_bindings["C1"].available)):
        ex.reasons.append("API tier C1 not offered: the API call sends text only, and this task has image or binary inputs")
        chain = [t for t in chain if t != "C1"]
    if text_only and any(t in CLOUD_TIERS for t in chain) and "C1" not in chain and task.overrides.tier not in (TierOverride.OPUS, TierOverride.FABLE):
        c1 = profile.tier_bindings.get("C1")
        if c1 is not None and c1.available and allowed("C1"):
            chain.insert(next(i for i, t in enumerate(chain) if t in CLOUD_TIERS), "C1")
            ex.reasons.append("API tier C1 is switched on: offered beside Claude Code at each cloud step")
    if registry is not None:
        allow = allow_testing_models or task.overrides.allow_testing_models
        if allow:
            ex.reasons.append("testing models permitted deliberately ("
                              + ("TaskSpec overrides.allow_testing_models" if task.overrides.allow_testing_models else "setting routing.allow_testing_models") + ")")
        kept: list[str] = []
        for t in chain:
            engine = profile.tier_bindings[t].engine
            routable, excluded = registry.candidates(t, profile.tier_bindings[t].all_engines or engine, allow)
            if t in CLOUD_TIERS and task.overrides.tier in (TierOverride.OPUS, TierOverride.FABLE):
                family = task.overrides.tier.value  # a named model is a pin: the other cloud models are not candidates
                routable = [m for m in routable if family in (m.base_model or m.id)]
            for m in excluded:
                ex.reasons.append(f"model {m.id} excluded on {t} (status {m.status}, allowed_for {m.allowed_for})")
            for m in routable:
                if m.status == "testing":
                    ex.reasons.append(f"model {m.id} included on {t} although status testing: deliberate")
            if routable:
                kept.append(t)
                ex.models[t] = [m.id for m in routable]
            else:
                ex.reasons.append(f"tier {t} dropped: no active model registered for engine {engine} in config/models.yaml")
        chain = kept
        chain = _apply_routes(chain, ex, registry, routes or {})
    ex.chain = chain
    ex.needs_approval = task.data_class == DataClass.CLOUD_AFTER_APPROVAL and any(t in CLOUD_TIERS for t in chain)
    ex.reasons.append(f"verifiers: {', '.join(row.verifiers) or 'none declared'}")
    return ex
