"""M6 reporting and advice, all read-only over what the system recorded:

- weekly_report: the KPIs (local share, cloud spend, utilisation, pass rates by level, audit verdicts) and proposed
  Capability Matrix changes from audited quality. Proposals are never applied by themselves.
- advise: the tool adviser (definition section 15). Suggest building a tool when a catalogue specialist exists for a
  kind of work that models are doing, or when frequency x saving per call x horizon exceeds the build cost.
- replay: re-plan recorded bulk items under candidate settings without running anything, and show which decisions
  would change and the estimated cost and quality effect, before a change goes live.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import yaml

LOCAL = ("L-1", "L0", "L1", "L2")


def _when(r: dict) -> Optional[datetime]:
    v = r.get("recorded_at")
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def weekly_report(root: Path, rows: list[dict], stats: dict, week_end: Optional[datetime] = None, gpu_util: Optional[float] = None) -> dict:
    end = week_end or datetime.now(timezone.utc)
    start = end - timedelta(days=7)
    week = [r for r in rows if (w := _when(r)) is not None and start <= w < end and r.get("arm_taken") not in (None, "none")]
    n = len(week)
    local = sum(1 for r in week if r.get("arm_taken") in LOCAL)
    cloud_cost = sum(float(r.get("act_cost") or 0) for r in week if str(r.get("arm_taken", "")).startswith("C"))
    local_cost = sum(float(r.get("act_cost") or 0) for r in week if r.get("arm_taken") in LOCAL)
    by_tier: dict = defaultdict(lambda: {"n": 0, "pass": 0, "cost": 0.0})
    for r in week:
        t = by_tier[r["arm_taken"]]
        t["n"] += 1; t["pass"] += r.get("verifier_outcome") == "pass"; t["cost"] += float(r.get("act_cost") or 0)
    proposals = []
    in_use = defaultdict(set)  # evidence about a template nobody runs any more is history, not a reason to change routing
    latest: dict = {}
    for r in sorted(week, key=lambda r: str(r.get("recorded_at", ""))):
        if r.get("template_id"):
            latest[r.get("task_type")] = r["template_id"]  # the template in use now is the one used last
    for tt, tpl in latest.items():
        in_use[tt].add(tpl)
    matrix = yaml.safe_load((root / "config" / "capability-matrix.yaml").read_text(encoding="utf-8"))["task_types"]
    order = ["L-1", "L0", "L1", "L2", "C1", "C2"]
    for key, cell in stats.items():
        if not key.startswith("audit|") or cell.get("n", 0) < 20:
            continue
        _, task_type, tier, template, decomposed = key.split("|")
        if in_use.get(task_type) and template not in in_use[task_type]:
            continue
        q = cell["pass_alpha"] / (cell["pass_alpha"] + cell["pass_beta"])
        row = matrix.get(task_type)
        if not row or tier not in order:
            continue
        cur = row.get("min_tier")
        if q >= 0.9 and cur in order and order.index(tier) < order.index(cur):
            proposals.append({"task_type": task_type, "change": f"min_tier {cur} -> {tier}", "why": f"audited quality {q:.2f} on {tier} over {cell['n']} ratings ({template}, {'split' if decomposed == 'd' else 'whole'})"})
        if q < 0.5 and cur == tier and order.index(tier) + 1 < len(order):
            proposals.append({"task_type": task_type, "change": f"min_tier {cur} -> {order[order.index(tier) + 1]} (or improve the template)", "why": f"audited quality only {q:.2f} on {tier} over {cell['n']} ratings ({template})"})
    verdicts = {}
    for a in sorted((root / "runs" / "bulk").glob("*/audit.json")):
        post = json.loads(a.read_text(encoding="utf-8")).get("posterior")
        if post:
            verdicts[a.parent.name] = post.get("verdict")
    return {"week": f"{start.date()} to {end.date()}", "tasks": n, "local_share": round(local / n, 3) if n else None, "cloud_cost": round(cloud_cost, 4),
            "local_cost": round(local_cost, 4), "gpu_utilisation": gpu_util, "by_tier": {k: {**v, "pass_rate": round(v["pass"] / v["n"], 3)} for k, v in by_tier.items()},
            "audits": verdicts, "matrix_proposals": proposals}


def render_weekly(rep: dict, currency: str) -> str:
    lines = [f"# Weekly report: {rep['week']}", "",
             f"- Tasks finished: {rep['tasks']}; on this machine: {'-' if rep['local_share'] is None else f'{rep['local_share']:.0%}'}",
             f"- Cloud spend: {rep['cloud_cost']:.2f} {currency} (simulated list prices); local electricity estimate: {rep['local_cost']:.2f} {currency}",
             f"- GPU busy: {'not measured' if rep['gpu_utilisation'] is None else f'{rep['gpu_utilisation']:.0%} of the week'}", "", "## By level", "",
             "| Level | Tasks | Passed the checks | Cost |", "|---|---|---|---|"]
    lines += [f"| {k} | {v['n']} | {v['pass_rate']:.0%} | {v['cost']:.2f} |" for k, v in sorted(rep["by_tier"].items())]
    lines += ["", "## Audits", ""] + ([f"- {j}: {v}" for j, v in rep["audits"].items()] or ["- none"])
    lines += ["", "## Proposed routing-table changes (not applied)", ""] + ([f"- {p['task_type']}: {p['change']}. {p['why']}." for p in rep["matrix_proposals"]] or ["- none this week"])
    return "\n".join(lines) + "\n"


def advise(root: Path, rows: list[dict], settings, days: int = 30) -> list[dict]:
    """Suggestions only; nothing is built without the owner."""
    from .tools import load_tools
    catalogue = (yaml.safe_load((root / "config" / "tool-catalogue.yaml").read_text(encoding="utf-8")) or {}).get("catalogue", {})
    active = defaultdict(list)
    for t in load_tools(root / "config" / "tools.yaml").tools:
        if t.status == "active":
            for tt in t.task_types:
                active[tt].append(t.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    per_type: dict = defaultdict(lambda: {"calls": 0, "model_cost": 0.0})
    for r in rows:
        w = _when(r)
        if w is None or w < since or r.get("arm_taken") in (None, "none", "L-1"):
            continue
        c = per_type[r.get("task_type")]
        c["calls"] += 1; c["model_cost"] += float(r.get("act_cost") or 0)
    horizon = settings.get("advisor.horizon_days")
    build_cost = settings.get("advisor.build_cost")
    tool_call_cost = settings.get("cost.local_gpu_hour") / 3600.0 * 5
    out = []
    for task_type, c in sorted(per_type.items(), key=lambda kv: -kv[1]["model_cost"]):
        if active.get(task_type):
            continue
        per_call = c["model_cost"] / c["calls"]
        saving = max(0.0, per_call - tool_call_cost)
        value = (c["calls"] / days) * saving * horizon
        specialist = catalogue.get(task_type)
        if specialist or value > build_cost:
            out.append({"task_type": task_type, "calls_per_day": round(c["calls"] / days, 2), "model_cost_per_call": round(per_call, 5),
                        "value_over_horizon": round(value, 2), "build_cost": build_cost, "specialists": specialist or [],
                        "why": ("a known specialist exists" if specialist else "") + (" and " if specialist and value > build_cost else "") + (f"{horizon} days of savings ({value:.2f}) exceed the build cost ({build_cost})" if value > build_cost else "")})
    return out


def first_choice(root: Path, rec: dict, table_choices: dict) -> Optional[str]:
    """The level the planner chose first for a recorded item (plan_trace.arm_table_choice, or the envelope's
    first_plan), which escalation may have changed; replay compares first choices, not the level an item finished on."""
    tid = rec.get("task_id")
    for key in (tid, f"{tid}-summary") if tid else ():
        if key in table_choices:
            return table_choices[key]
    env = root / "runs" / str(tid) / "result.json"
    if tid and env.exists():
        fp = json.loads(env.read_text(encoding="utf-8")).get("first_plan")
        if fp:
            return fp.split(":")[0]
    return rec.get("tier")


def replay(root: Path, settings_path: Path, jobs: Optional[list[str]] = None, limit: int = 200) -> dict:
    """Plan recorded bulk items again under the candidate settings, without executing. The estimate for a changed
    decision uses the new plan's estimated cost and the audited quality cell of its level, labelled as an estimate."""
    from .bulk import item_task, load_job
    from .capability_matrix import load_matrix
    from .executor import tool_for_task_type
    from .hardware_profile import load_profile
    from .intake import difficulty_bucket, gather
    from .learn import Predictor
    from .models import load_registry
    from .planner import apply_caps, enumerate_plans, rank
    from .budget import Caps
    from .rewriter import rewrite
    from .settings import Settings
    from .stats_store import load_snapshot_with_tables
    from .templates import load_templates, resolve
    import os
    st = Settings.load(settings_path)
    matrix = load_matrix(root / "config" / "capability-matrix.yaml")
    profile = load_profile(root / "config" / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    registry = load_registry(root / "config" / "models.yaml")
    templates = load_templates(root / "config" / "templates.yaml")
    stats = load_snapshot_with_tables(root)
    predictor = Predictor(root / "runs" / "learn") if (root / "runs" / "learn" / "benchmark.json").exists() else None
    caps = Caps(st.get("budget.per_task_gbp"), st.get("budget.per_day_gbp"), st.get("budget.per_month_gbp"), st.get("budget.approval_threshold_gbp"))
    from .jobs_impl import trace_rows
    table_choices = {r["task_id"]: r.get("arm_table_choice") for r in trace_rows(root) if r.get("task_id") and r.get("arm_table_choice")}
    changed, same, examined, est_delta = [], 0, 0, 0.0
    for job_file in sorted((root / "runs" / "bulk-jobs").glob("*.yaml")):
        job = load_job(job_file)
        if jobs and job["job_id"] not in jobs:
            continue
        for item in job["items"]:
            rec_path = root / "runs" / "bulk" / job["job_id"] / "items" / f"{item['id']}.json"
            if not rec_path.exists() or examined >= limit:
                continue
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            task = item_task(job, item)
            try:
                tpl = resolve(templates, task.template_id, task.task_type)
            except (KeyError, ValueError):
                continue
            g = gather(task, root)
            ctx = rewrite(task, tpl, g, difficulty_bucket(g, st.get("intake.large_input_tokens")), st)
            plans, _ = enumerate_plans(ctx, matrix, profile, registry, st, stats, st.get("routing.allow_testing_models"), tool=tool_for_task_type(task.task_type, root, st), predictor=predictor)
            ranked = rank(apply_caps(plans, caps, 0.0, 0.0, task.data_class.value), task.objective.primary)
            examined += 1
            if not ranked:
                continue
            new = ranked[0]
            then = first_choice(root, rec, table_choices)
            if new.tier == then:
                same += 1
                continue
            delta = new.est_cost - float(rec.get("cost") or 0)
            est_delta += delta
            changed.append({"job": job["job_id"], "item": item["id"], "was": then, "finished_on": rec.get("tier"), "now": f"{new.tier}:{new.model_id}", "cost_delta_estimate": round(delta, 5)})
    return {"examined": examined, "unchanged": same, "changed": len(changed), "estimated_cost_delta": round(est_delta, 4), "examples": changed[:20]}
