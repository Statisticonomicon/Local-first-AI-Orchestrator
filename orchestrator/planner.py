"""Planner v0 (M1): enumerate the few feasible plans, hard-filter, rank lexicographically on the primary objective,
explain the choice with one alternative, and persist the winner in the plan table (the prepared-statement cache)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .budget import Admission, Caps
from .capability_matrix import CapabilityMatrix, explain
from .cascade import BetaPosterior
from .hardware_profile import HardwareProfile
from .effort import band, output_multiplier, rank as rank_effort, resolve
from .models import ModelRegistry, call_estimate
from .rewriter import PlanContext
from .taskspec import TierOverride, ValueClass
from .tools import ToolRow
from .settings import Settings
from .taskspec import Primary

LOCAL_TIERS = ("L-1", "L0", "L1", "L2")


@dataclass
class Plan:
    plan_id: str
    tier: str
    model_id: str
    k: int
    verifiers: list[str]
    effort: Optional[str]
    est_cost: float
    est_latency_s: float
    quality_mean: float
    quality_lower: float
    admission: str = "allow"
    admission_reason: str = ""
    notes: list[str] = field(default_factory=list)


def _learned(predictor, ctx: PlanContext, tier: str, model_id: str, cell: dict) -> Optional[dict]:
    """Level 1 estimates, used only where the benchmark deployed a learned model for cost and latency and the cell has
    fewer than 20 observations (level 0 carries well-observed cells, definition section 7)."""
    if predictor is None or cell.get("n", 0) >= 20:
        return None
    if predictor.deployed.get("act_cost") in (None, "level0_percentiles") and predictor.deployed.get("act_latency_s") in (None, "level0_percentiles"):
        return None
    import math
    feats = {"task_type": ctx.task.task_type, "tier": tier, "model": model_id, "template": ctx.task.template_id, "bucket": ctx.bucket,
             "log_size": math.log1p((len(ctx.static_prefix) + len(ctx.user_content)) // 4)}
    c, l = predictor.predict("act_cost", feats), predictor.predict("act_latency_s", feats)
    if c is None or l is None:
        return None
    return {"cost": c, "lat": l, "method": f"{predictor.deployed.get('act_cost')} / {predictor.deployed.get('act_latency_s')}"}


def _effort_levels(ctx: PlanContext, row, model, settings: Settings, reasons: list[str]) -> list[Optional[str]]:
    """The effort levels one cloud model is offered at for this task, lowest first.
    A pinned level (TaskSpec overrides.effort or a chat tag) is the only level, resolved to the nearest the model has.
    Otherwise the band runs from the task type's effort_start (or routing.default_effort) to its effort_top (or
    routing.max_effort). ultracode is added above max only on Claude Code, only for a task type whose effort_top is
    ultracode, and only when the task is critical and routing.ultracode_auto is on."""
    supported = list(model.efforts) if model is not None else []
    plain = [e for e in supported if e != "ultracode"]
    def say(msg):
        if msg not in reasons:
            reasons.append(msg)
    pin = ctx.task.overrides.effort
    if pin:
        level = pin if pin in supported else resolve("max" if pin == "ultracode" else pin, plain)
        say(f"effort pinned to {pin}: {model.id if model else '?'} runs at {level or 'its only setting (no effort control)'}")
        return [level]
    start = (row.effort_start if row is not None and row.effort_start else None) or settings.get("routing.default_effort")
    top = (row.effort_top if row is not None and row.effort_top else None) or settings.get("routing.max_effort")
    wants_ultra = top == "ultracode"
    top_plain = "max" if wants_ultra else top
    if rank_effort(start) > rank_effort(top_plain):
        # a start above the top (for example routing.default_effort xhigh with routing.max_effort high) must not stop planning
        say(f"effort band inverted (start {start} above top {top_plain}): {model.id if model else '?'} offered at {top_plain} only")
        start = top_plain
    levels = band(start, top_plain, plain)
    if wants_ultra and "ultracode" in supported:
        if not settings.get("routing.ultracode_auto"):
            say("ultracode not offered: routing.ultracode_auto is off (a task can still pin it)")
        elif ctx.task.value_class != ValueClass.CRITICAL:
            say(f"ultracode not offered: the task type allows it for critical tasks and this one is {ctx.task.value_class.value}")
        else:
            levels.append("ultracode")
            say(f"ultracode offered above max on {model.id}: task type opts in and the task is critical")
    return levels


def _cell(stats: dict, task_type: str, tier: str, bucket: str) -> dict:
    return stats.get(f"{task_type}|{tier}|{bucket}") or {}


def enumerate_plans(ctx: PlanContext, matrix: CapabilityMatrix, profile: HardwareProfile, registry: ModelRegistry,
                    settings: Settings, stats: dict, allow_testing: bool = False, tool: Optional["ToolRow"] = None,
                    predictor=None) -> tuple[list[Plan], list[str]]:
    ex = explain(ctx.task, matrix, profile, registry, allow_testing_models=allow_testing, routes={"claude": settings.get("routing.claude_route"), "openai": settings.get("routing.openai_route")})
    plans: list[Plan] = []
    # the no-model tier: a registered, pinned tool that does this task type (the caller resolves routability)
    row = matrix.task_types.get(ctx.task.task_type)
    if tool is not None and row is not None and row.tool == tool.id and ctx.task.overrides.tier not in (TierOverride.CLOUD, TierOverride.OPUS, TierOverride.FABLE):
        cell = _cell(stats, ctx.task.task_type, "L-1", ctx.bucket)
        lat = cell.get("latency_s_p50") or 5.0
        cost = cell.get("cost_p50") or settings.get("cost.local_gpu_hour") / 3600.0 * lat
        q = tool.contract.quality_prior if tool.contract else 0.9
        post = BetaPosterior(alpha=cell.get("pass_alpha", 1.0), beta=cell.get("pass_beta", 1.0))
        plans.append(Plan(plan_id=f"L-1:tool:{tool.id}:k1", tier="L-1", model_id=f"tool:{tool.id}", k=1, verifiers=list(ctx.verifiers), effort=None,
                          est_cost=cost, est_latency_s=lat, quality_mean=post.mean if cell.get("n", 0) >= 3 else q,
                          quality_lower=post.lower_bound(0.95) if cell.get("n", 0) >= 3 else q * 0.9,
                          notes=[f"tool {tool.id} ({'GPU-exclusive: the local engine is paused around it' if tool.contract and tool.contract.gpu == 'exclusive' else 'no GPU conflict'})"]))
        ex.reasons.append(f"no-model tier: tool {tool.id} is registered for {ctx.task.task_type} and pinned; it is the cheapest plan")
    deterministic = any(v in ("compose_config", "json_valid", "yaml_valid", "no_fences") or v.startswith("regex:") for v in ctx.verifiers)
    # verifier tables (jobs run verifier-calibrate): the worst false-accept rate among the plan's verifiers caps the samples
    tables = (stats.get("__verifier_tables__") or {}).get(ctx.task.task_type, {})
    f_worst = (tables.get("__combined__") or {}).get("false_accept_rate", 0.0)  # the conjunction the executor decides on
    k_cap = None
    if f_worst > 0:
        import math
        budget = settings.get("verification.per_item_error_budget")
        k_cap = max(1, int(math.floor(math.log(1 - budget) / math.log(1 - f_worst)))) if f_worst < 1 else 1
        if k_cap < ctx.template.k_local:
            ex.reasons.append(f"verifier tables cap samples at k={k_cap}: measured false-accept rate {f_worst:.2f} of the verifier set against a per-item error budget of {budget} (more samples would leak more wrong answers)")
    for tier in ex.chain:
        cell = _cell(stats, ctx.task.task_type, tier, ctx.bucket)
        prior = float((matrix.tiers.get(tier) or {}).get("quality_prior", 0.5))
        post = BetaPosterior(alpha=cell.get("pass_alpha", 1.0), beta=cell.get("pass_beta", 1.0))
        q_mean = post.mean if cell.get("n", 0) >= 3 else prior
        q_lower = post.lower_bound(0.95) if cell.get("n", 0) >= 3 else prior * 0.9
        q_source = f"measured cell n={cell['n']}" if cell.get("n", 0) >= 3 else "capability-matrix prior"
        decomposed = "d" if (ctx.task.version_vector or {}).get("part_of") else "w"  # a model part of a decomposition
        audited = stats.get(f"audit|{ctx.task.task_type}|{tier}|{ctx.task.template_id}|{decomposed}") or stats.get(f"audit|{ctx.task.task_type}|{tier}|{ctx.task.template_id}|{'w' if decomposed == 'd' else 'd'}") or {}
        if audited.get("n", 0) >= 3:  # person-rated correctness beats verifier pass rates, which only prove the shape
            apost = BetaPosterior(alpha=audited["pass_alpha"], beta=audited["pass_beta"])
            q_mean, q_lower = apost.mean, apost.lower_bound(0.95)
            q_source = f"audit n={audited['n']} ({', '.join(audited.get('raters', []))})"
        k_local = ctx.template.k_local if k_cap is None else min(ctx.template.k_local, k_cap)
        ks = [1] + ([k_local] if tier in LOCAL_TIERS and deterministic and k_local > 1 else [])
        for model_id in ex.models.get(tier, []):
            row_m = registry.get(model_id)
            levels = [None] if tier in LOCAL_TIERS else _effort_levels(ctx, row, row_m, settings, ex.reasons)
            for level, k in [(lv, kk) for lv in levels for kk in ks]:
                q_m, q_l = q_mean, q_lower
                if tier in LOCAL_TIERS:
                    lat = cell.get("latency_s_p50") or {"L-1": 0.1, "L0": 3.0, "L1": 8.0, "L2": 30.0}[tier]
                    cost = cell.get("cost_p50") or settings.get("cost.local_gpu_hour") / 3600.0 * lat
                    ratio = 1.0
                else:
                    # measured cells and the learned model saw calls at the default effort; other levels scale from there
                    base_level = resolve(settings.get("routing.default_effort"), [e for e in row_m.efforts if e != "ultracode"]) if row_m and row_m.efforts else None
                    mult = output_multiplier("max" if level == "ultracode" else level, settings)
                    ratio = mult / output_multiplier(base_level, settings) * (settings.get("cost.effort_multiplier.ultracode") if level == "ultracode" else 1.0)
                    lat = (cell.get("latency_s_p50") or 60.0) * ratio
                    prompt_tokens = (len(ctx.static_prefix) + len(ctx.user_content)) // 4
                    # C2 writes the agent's own context first; C1 sends only the prompt and pays the input price for it.
                    # Thinking is billed as output, so the answer part grows with the effort level.
                    if row_m is None or row_m.pricing is None:
                        priced = None
                    elif tier == "C2":
                        overhead = settings.get("cost.codex_overhead_tokens") if row_m.provider == "codex_cli" else settings.get("cost.c2_overhead_tokens")
                        one = call_estimate(row_m, overhead, output_tokens=int(300 * mult))
                        priced = None if one is None else one * (settings.get("cost.effort_multiplier.ultracode") if level == "ultracode" else 1.0)
                    elif row_m.pricing.input_per_m is not None:
                        priced = prompt_tokens / 1e6 * row_m.pricing.input_per_m + ctx.max_output_tokens * mult / 1e6 * row_m.pricing.output_per_m
                    else:
                        priced = None
                    # measured cells win; then the row's list price (so the cheapest cloud model ranks first); then the flat estimate
                    cost = (cell["cost_p50"] * ratio if cell.get("cost_p50") else None) or priced or settings.get("cost.c2_call_estimate")
                    if q_source == "capability-matrix prior" and row_m is not None and row_m.quality_prior is not None:
                        q_m, q_l = row_m.quality_prior, row_m.quality_prior * 0.9
                    if q_source == "capability-matrix prior" and level is not None:
                        # unmeasured: a small step per level, only enough to order levels for accuracy objectives
                        step = settings.get("routing.effort_quality_step") * (rank_effort(level) - rank_effort("medium"))
                        q_m, q_l = min(0.99, max(0.0, q_m + step)), min(0.99, max(0.0, q_l + step))
                q_src = q_source
                golden = stats.get(f"golden|{ctx.task.task_type}|{model_id}|{level}|{ctx.task.template_id}")
                if golden and golden.get("n", 0) >= settings.get("evaluation.min_items_for_routing") and not q_source.startswith("audit"):
                    # measured on the golden set for this model at this effort on this template; a person's audit still wins
                    q_m, q_l, q_src = golden["mean"], golden["lower"], f"bake-off n={golden['n']} ({golden['score']}, {golden['stamp']})"
                notes = [f"quality from {q_src}"]
                learned = _learned(predictor, ctx, tier, model_id, cell)
                if learned:
                    cost, lat = learned["cost"][1] * ratio, learned["lat"][1] * ratio
                    notes.append(f"cost and time from the learned model ({learned['method']}): cost p50 {learned['cost'][1]:.4f}, p90 {learned['cost'][2]:.4f}; time p50 {learned['lat'][1]:.1f}s, p90 {learned['lat'][2]:.1f}s" + (f"; scaled x{ratio:.2f} for effort {level}" if ratio != 1.0 else ""))
                if level is not None:
                    notes.append(f"effort {level}")
                pid = f"{tier}:{model_id}:{level}:k{k}" if level else f"{tier}:{model_id}:k{k}"
                plans.append(Plan(plan_id=pid, tier=tier, model_id=model_id, k=k, verifiers=list(ctx.verifiers),
                                  effort=level, est_cost=cost * k, est_latency_s=lat * (1 + 0.3 * (k - 1)), quality_mean=q_m, quality_lower=q_l,
                                  notes=notes))
    return plans, ex.reasons


def apply_caps(plans: list[Plan], caps: Caps, spent_today: float, spent_month: float, data_class: Optional[str] = None) -> list[Plan]:
    """Admission per plan. Local plans are always allowed. A cloud plan is refused or deferred by the caps; otherwise it
    needs approval when the caps say so, when the task's data class is cloud_after_approval (the class is a promise to
    the owner, not a hint), or when it is an ultracode run (its cost is not bounded by one call)."""
    kept = []
    for p in plans:
        if p.tier in LOCAL_TIERS:
            p.admission, p.admission_reason = "allow", "local"
            kept.append(p)
            continue
        a, why = caps.admit(p.est_cost, spent_today, spent_month)
        if a == Admission.ALLOW and data_class == "cloud_after_approval":
            a, why = Admission.NEEDS_APPROVAL, "data class cloud_after_approval: every cloud step waits for the owner"
        if a == Admission.ALLOW and p.effort == "ultracode":
            a, why = Admission.NEEDS_APPROVAL, "ultracode: its cost is not bounded by one call, so it always waits for the owner"
        p.admission, p.admission_reason = a.value, why
        if a in (Admission.ALLOW, Admission.NEEDS_APPROVAL):
            kept.append(p)
    return kept


def rank(plans: list[Plan], primary: Primary) -> list[Plan]:
    if primary == Primary.MIN_COST:
        key = lambda p: (round(p.est_cost, 6), -p.quality_lower, p.est_latency_s)
    elif primary == Primary.MAX_SPEED:
        key = lambda p: (p.est_latency_s, round(p.est_cost, 6), -p.quality_lower)
    else:  # max_accuracy, max_factuality
        key = lambda p: (-p.quality_lower, round(p.est_cost, 6), p.est_latency_s)
    return sorted(plans, key=key)


def render_explain(ctx: PlanContext, ranked: list[Plan], reasons: list[str]) -> str:
    lines = [f"EXPLAIN task {ctx.task.task_id} ({ctx.task.task_type}, bucket {ctx.bucket}, objective {ctx.task.objective.primary.value})"]
    lines += [f"  rules fired: {', '.join(ctx.rules_fired)}", f"  verifiers: {', '.join(ctx.verifiers)}"]
    if not ranked:
        lines.append("  no feasible plan")
    else:
        c = ranked[0]
        lines.append(f"  chosen: {c.plan_id}  est cost {c.est_cost:.4f}, est latency {c.est_latency_s:.1f}s, quality {c.quality_mean:.2f} (lower {c.quality_lower:.2f}); admission {c.admission}: {c.admission_reason}")
        if len(ranked) > 1:
            a = ranked[1]
            lines.append(f"  alternative: {a.plan_id}  cost {a.est_cost - c.est_cost:+.4f}, latency {a.est_latency_s - c.est_latency_s:+.1f}s, quality {a.quality_mean - c.quality_mean:+.2f}")
    lines += [f"  - {r}" for r in reasons]
    return "\n".join(lines)


def plan_table_key(ctx: PlanContext) -> str:
    return f"{ctx.task.task_type}|{ctx.bucket}|{ctx.task.objective.primary.value}|{ctx.task.data_class.value}"


def load_plan_table(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_back(path: Path, key: str, plan: Plan, verified: bool) -> None:
    """Record the plan that last completed verified for this key; the table is the prepared-statement cache."""
    table = load_plan_table(path)
    table[key] = {"plan_id": plan.plan_id, "verified": verified, "est_cost": plan.est_cost}
    import os
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:  # replace, never rewrite in place: parallel workers read this file
        json.dump(table, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)
