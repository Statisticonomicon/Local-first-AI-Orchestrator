"""The Evaluation Suite's golden-set jobs: bake-off and golden refresh (build plan section 9, items 5 and 6).

A golden set is a fixed list of inputs for one task type with a way to score an output: `verifiers` (the task's own
checks, which prove the shape and never the truth; the report says so), `cer` (1 minus the character error rate
against the expected text beside the input) or `exact`. It lives in config/golden/<task_type>/: item files
(`id`, `input` or `input_path`, optional `expected`) and an optional `_golden.yaml` manifest:

    template: newsletter_v2          # the template evaluated (default: the first template listing the task type)
    score: verifiers | cer | exact
    data_class: cloud_allowed        # of every item; local_only items never reach a cloud plan
    input_kind: text | image
    prepare: decomposition           # apply the task type's code steps first, so a model part sees what it sees in production
    source: {path: "{project:newsletter-extract}/data/clean", pattern: "**/*.txt", expected_suffix: ".txt", limit: 50}
                                     # {project:NAME} is that project's folder under tools.root, whatever its stage prefix; {tools_root} and {root} also work

A bake-off runs each candidate plan (tier, model, effort level, samples) over every item, summarises the score with a
lower confidence bound, picks a winner per objective and writes the evidence to runs/bakeoff/. The planner then uses the measured score of a model at an effort level on this template as its
quality figure, below a person's audit and above verifier pass rates and priors.
"""
from __future__ import annotations

import glob
import hashlib
import json
import math
import random
import subprocess
import time
import urllib.error
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import yaml

from .configdir import config_dir
from .settings import Settings

SCORES = ("verifiers", "cer", "exact")
OBJECTIVES = ("min_cost", "max_accuracy", "max_speed")


@dataclass
class GoldenItem:
    """One golden input: its text or file path, the input kind, and the expected answer when the scorer needs one."""
    id: str
    task_type: str
    template_id: str
    text: Optional[str]
    path: Optional[str]
    kind: str
    expected: Optional[str]
    data_class: str


@dataclass
class GoldenSet:
    """A task type's golden set: which template is evaluated, how outputs are scored, the default data class, and the items."""
    task_type: str
    template_id: str
    score: str
    data_class: str
    prepare: Optional[str]
    items: list = field(default_factory=list)


def _default_template(root: Path, task_type: str) -> str:
    from .templates import load_templates
    templates = load_templates(config_dir(root) / "templates.yaml")
    for tid, t in templates.items():
        if not tid.endswith("::per") and task_type in t.task_types:
            return tid
    raise ValueError(f"no template lists task type {task_type}")


def load_golden(root: Path, task_type: str, settings: Settings, limit: Optional[int] = None) -> GoldenSet:
    """Items in a stable order. A source folder is sampled by a hash of each file name, which spreads the sample
    across sub-folders (newsletter sources) without a random seed to remember."""
    d = config_dir(root) / "golden" / task_type
    if not d.is_dir():
        raise FileNotFoundError(f"no golden set for {task_type}: create {d} (see orchestrator/evaluation.py)")
    man = yaml.safe_load((d / "_golden.yaml").read_text(encoding="utf-8")) if (d / "_golden.yaml").exists() else {}
    score = man.get("score", "verifiers")
    if score not in SCORES:
        raise ValueError(f"golden set {task_type}: score must be one of {SCORES}, not {score!r}")
    gs = GoldenSet(task_type, man.get("template") or _default_template(root, task_type), score, man.get("data_class", "local_only"), man.get("prepare"))
    kind = man.get("input_kind", "text")
    for f in sorted(p for p in d.glob("*.yaml") if not p.name.startswith("_")):
        it = yaml.safe_load(f.read_text(encoding="utf-8"))
        path = it.get("input_path")
        gs.items.append(GoldenItem(str(it["id"]), task_type, gs.template_id, it.get("input"), str(root / path) if path and not Path(path).is_absolute() else path,
                                   "image" if path and kind == "image" else "text", it.get("expected"), it.get("data_class", gs.data_class)))
    src = man.get("source")
    if src:
        from .tools import expand_projects
        base = Path(expand_projects(str(src["path"]), settings.get("tools.root")).format(tools_root=settings.get("tools.root"), root=str(root)))
        base = base if base.is_absolute() else root / base
        if not base.is_dir():
            raise FileNotFoundError(f"golden source folder for {task_type} is missing: {base}")
        suffix = src.get("expected_suffix")
        files = [Path(p) for p in glob.glob(str(base / src.get("pattern", "*")), recursive=True)]
        files = [p for p in files if p.is_file() and not (suffix and kind == "image" and p.suffix == suffix)]
        files.sort(key=lambda p: hashlib.sha1(str(p.relative_to(base)).encode()).hexdigest())
        for p in files[: int(src.get("limit", 50))]:
            exp = p.with_suffix(suffix) if suffix and kind == "image" else None
            gs.items.append(GoldenItem(p.stem, task_type, gs.template_id, None, str(p), kind, exp.read_text(encoding="utf-8").strip() if exp and exp.exists() else None, gs.data_class))
    if limit is not None:
        gs.items = gs.items[:limit]
    if not gs.items:
        raise ValueError(f"golden set {task_type} has no items")
    return gs


def score_output(kind: str, output: str, item: GoldenItem, passed: bool, verdicts) -> tuple[float, str]:
    """(score in 0..1, feedback a reflection model can act on)."""
    failed = [f"{v.name}: {v.reason}" for v in (verdicts or []) if not v.passed]
    if kind == "verifiers":
        return (1.0 if passed else 0.0), ("all checks passed" if passed else "failed checks: " + "; ".join(failed))
    if item.expected is None:
        raise ValueError(f"golden item {item.id}: score {kind} needs an expected text")
    from .jobs_impl import _ocr_norm, levenshtein
    if kind == "cer":
        exp, got = _ocr_norm(item.expected), _ocr_norm(output)
        cer = levenshtein(got, exp) / max(1, len(exp))
        return max(0.0, 1.0 - cer), f"character error rate {cer:.3f}; expected: {item.expected!r}; got: {output.strip()!r}"
    same = " ".join(output.split()) == " ".join(item.expected.split())
    return (1.0 if same else 0.0), ("exact match" if same else f"expected: {item.expected!r}; got: {output.strip()!r}")


def lower_bound(scores: list[float], z: float = 1.96, resamples: int = 2000) -> float:
    """95% lower bound of the mean: Wilson for pass/fail scores, a seeded percentile bootstrap for graded ones."""
    n = len(scores)
    if n == 0:
        raise ValueError("no scores: a bound over nothing is not zero, it is undefined")
    if all(s in (0.0, 1.0) for s in scores):
        p = sum(scores) / n
        den = 1 + z * z / n
        centre = p + z * z / (2 * n)
        rad = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        return max(0.0, (centre - rad) / den)
    rng = random.Random(0)
    means = sorted(sum(rng.choice(scores) for _ in range(n)) / n for _ in range(resamples))
    return means[int(0.025 * resamples)]


def sign_test(diffs: list[float]) -> float:
    """Two-sided exact sign test on paired differences (zeros dropped). 1.0 when there is nothing to test."""
    pos, neg = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    n = pos + neg
    if n == 0:
        return 1.0
    k = min(pos, neg)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def _prepared_text(root: Path, gs: GoldenSet, text: str) -> str:
    """With `prepare: decomposition`, the text the first model step of the task type's decomposition would receive."""
    if gs.prepare != "decomposition":
        return text
    from .decompose import CODE_OPS, load_decompositions
    dec = load_decompositions(config_dir(root) / "decompositions.yaml").get(gs.task_type)
    if dec is None:
        raise ValueError(f"prepare: decomposition, but {gs.task_type} has no decomposition")
    outputs = {"task": text}
    for st in dec.steps:
        joined = "\n\n".join(outputs[r["ref"]] for r in st.inputs)
        if st.kind != "code":
            return joined
        outputs[st.id] = CODE_OPS[st.op](joined, st.params)[0]
    return outputs[dec.steps[-1].id]


def item_task(gs: GoldenSet, item: GoldenItem, run_id: str, root: Path, template_id: Optional[str] = None):
    """The TaskSpec for one golden item (decomposition off, objective min_cost), with the prepared text for text items."""
    from .taskspec import TaskSpec
    if item.kind == "image":
        inputs = [{"kind": "image", "path": item.path}]
    else:
        raw = item.text if item.text is not None else Path(item.path).read_text(encoding="utf-8", errors="replace")
        inputs = [{"kind": "text", "content": _prepared_text(root, gs, raw)}]
    return TaskSpec.model_validate({"task_id": f"golden-{run_id}-{item.id}"[:120], "task_type": gs.task_type, "template_id": template_id or gs.template_id,
                                    "inputs": inputs, "data_class": item.data_class, "value_class": "useful", "objective": {"primary": "min_cost"},
                                    "overrides": {"decompose": False}})


def _context(root: Path, settings: Settings, task, template=None, prefix: Optional[str] = None):
    from .intake import difficulty_bucket, gather
    from .rewriter import rewrite
    from .templates import load_templates, resolve
    tpl = template or resolve(load_templates(config_dir(root) / "templates.yaml"), task.template_id, task.task_type)
    g = gather(task, root)
    ctx = rewrite(task, tpl, g, difficulty_bucket(g, settings.get("intake.large_input_tokens")), settings)
    if prefix is not None:
        ctx.static_prefix = prefix
    return ctx


def default_runner(root: Path, tool=None) -> Callable:
    """run(plan, ctx, settings, task_dir) -> Attempt through the executor. Approval is given here because the job
    checked its whole estimate against the caps first (check_spend)."""
    from .executor import _env, run_plan
    env = _env(root)
    return lambda plan, ctx, settings, task_dir: run_plan(plan, ctx, settings, env, root, task_dir, approve_cloud=True, tool=tool)


def write_json_atomic(path: Path, obj) -> None:
    """Write to a temporary file beside the target, then replace it: a reader never sees half a file."""
    import os
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(tmp, path)


def check_spend(root: Path, settings: Settings, estimate: float, approve: bool, what: str) -> None:
    """An evaluation job's whole cloud estimate against the owner's caps, before anything runs. The day and month caps
    hold even with --approve (the same ledger as every other run); evaluation.max_spend and the per-task cap need --approve."""
    if estimate <= 0:
        return
    from .budget import Admission, Caps
    from .executor import _env
    from .stats_store import spend_so_far
    if estimate > settings.get("evaluation.max_spend") and not approve:
        raise PermissionError(f"{what}: estimated cloud spend {estimate:.2f} is above evaluation.max_spend {settings.get('evaluation.max_spend')}; "
                              "re-run with --approve or fewer items (--limit)")
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    today, month = spend_so_far(root, _env(root))
    adm, why = caps.admit(estimate, today, month)
    if adm in (Admission.REFUSE, Admission.DEFER) or (adm == Admission.NEEDS_APPROVAL and not approve):
        raise PermissionError(f"{what}: {why}")


def _ledger(root: Path, task, plan, attempt, run_id: str) -> None:
    """A cloud evaluation call costs the same money as any other: one plan_trace row so the caps and `lfo spend` see it."""
    from .executor import _env, write_trace
    from .plan_trace import PlanTrace
    from .planner import LOCAL_TIERS
    if plan.tier in LOCAL_TIERS:
        return
    write_trace(root, _env(root), PlanTrace(task_id=task.task_id, task_type=task.task_type, template_id=task.template_id, data_class=task.data_class.value,
                                            objective_primary="min_cost", plan_id=plan.plan_id, chain=[plan.tier], arm_taken=plan.tier, arm_table_choice=plan.tier,
                                            act_cost=attempt.cost, act_latency_s=attempt.latency_s, act_output_tokens=getattr(attempt, "tokens_out", None),
                                            act_input_tokens=getattr(attempt, "tokens_in", None), verifier_outcome="pass" if attempt.passed else "fail",
                                            version_vector={"evaluation": run_id}))


def evaluate(root: Path, settings: Settings, gs: GoldenSet, items: list, plan, run_id: str, runner: Callable,
             template=None, prefix: Optional[str] = None) -> list[dict]:
    """One row per item: score, feedback, cost, time, output. An ordinary failing call scores 0 with the error as
    feedback, so a broken plan loses instead of stopping the job. A subscription limit or an HTTP 429 is not a score:
    it trips the breaker and stops the job, because every later call would fail the same way and poison the figures."""
    from .breaker import write_state
    from .claude_code import ProviderLimit
    rows = []
    for it in items:
        t0 = time.time()
        try:
            task = item_task(gs, it, run_id, root)
            ctx = _context(root, settings, task, template, prefix)
            task_dir = root / "runs" / "golden-runs" / run_id / plan.plan_id.replace(":", "_") / it.id
            task_dir.mkdir(parents=True, exist_ok=True)
            a = runner(plan, ctx, settings, task_dir)
            _ledger(root, task, plan, a, run_id)
            score, feedback = score_output(gs.score, a.output or "", it, a.passed, a.verdicts)
            rows.append({"id": it.id, "score": round(score, 4), "passed": a.passed, "cost": a.cost, "latency_s": round(a.latency_s, 2),
                         "output": (a.output or "")[:4000], "feedback": feedback[:1500]})
        except ProviderLimit as e:
            write_state(root, True, f"subscription limit during evaluation {run_id} on {plan.plan_id}: {e}")
            raise
        except urllib.error.HTTPError as e:
            if e.code == 429:
                write_state(root, True, f"provider refused with 429 during evaluation {run_id} on {plan.plan_id}")
                raise
            rows.append(_error_row(it, t0, e))
        except (RuntimeError, ValueError, KeyError, PermissionError, OSError, urllib.error.URLError, subprocess.SubprocessError) as e:
            rows.append(_error_row(it, t0, e))
    return rows


def _error_row(it, t0: float, e: Exception) -> dict:
    return {"id": it.id, "score": 0.0, "passed": False, "cost": 0.0, "latency_s": round(time.time() - t0, 2), "output": "",
            "feedback": f"error: {type(e).__name__}: {str(e)[:300]}"}


def summarise(plan, rows: list[dict]) -> dict:
    """Mean score, its 95% lower bound, mean cost, median time and the number of calls that errored, for one plan."""
    scores = [r["score"] for r in rows]
    lat = sorted(r["latency_s"] for r in rows)
    return {"plan_id": plan.plan_id, "tier": plan.tier, "model_id": plan.model_id, "effort": plan.effort, "k": plan.k, "n": len(rows),
            "mean": round(sum(scores) / len(scores), 4), "lower": round(lower_bound(scores), 4),
            "cost_mean": round(sum(r["cost"] for r in rows) / len(rows), 6), "latency_p50": lat[len(lat) // 2],
            "errors": sum(r["feedback"].startswith("error:") for r in rows)}


def choose_winners(summaries: list[dict], floor: float) -> dict:
    """Per objective. min_cost and max_speed only among plans whose lower bound clears the floor; when none does, the
    plan with the best lower bound wins and the winner is marked below_floor so nobody mistakes it for a pass."""
    if not summaries:
        raise ValueError("no plans were evaluated")
    eligible = [s for s in summaries if s["lower"] >= floor]
    best_lower = max(summaries, key=lambda s: (s["lower"], -s["cost_mean"]))
    pick = {
        "max_accuracy": best_lower,
        "min_cost": min(eligible, key=lambda s: (s["cost_mean"], -s["lower"])) if eligible else best_lower,
        "max_speed": min(eligible, key=lambda s: (s["latency_p50"], s["cost_mean"])) if eligible else best_lower,
    }
    return {obj: {"plan_id": s["plan_id"], "below_floor": s["lower"] < floor} for obj, s in pick.items()}


def candidate_plans(root: Path, settings: Settings, gs: GoldenSet, include_cloud: bool, tool=None) -> list:
    """Every plan the planner would consider for the first item, one per plan id; cloud plans only when asked."""
    from .capability_matrix import load_matrix
    from .hardware_profile import load_profile
    from .models import load_registry
    from .planner import LOCAL_TIERS, enumerate_plans
    import os
    task = item_task(gs, gs.items[0], "probe", root)
    ctx = _context(root, settings, task)
    plans, _ = enumerate_plans(ctx, load_matrix(config_dir(root) / "capability-matrix.yaml"),
                               load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml"),
                               load_registry(config_dir(root) / "models.yaml"), settings, {}, False, tool=tool)
    seen, out = set(), []
    for p in plans:
        if p.plan_id in seen or (p.tier not in LOCAL_TIERS and not include_cloud):
            continue
        seen.add(p.plan_id)
        out.append(p)
    return out


def bake_off(root: Path, settings: Settings, task_type: str, include_cloud: bool = False, approve: bool = False, limit: Optional[int] = None,
             runner: Optional[Callable] = None, plans: Optional[list] = None, now: Optional[datetime] = None) -> dict:
    """Run every candidate plan over the golden set and pick a winner per objective. Writes the evidence to
    runs/bakeoff/<type>-<stamp>.json (a .partial.json after each plan, so a crash keeps what was measured) and
    <type>-latest.json, which the planner reads as quality cells. Refuses when the cloud estimate breaks a cap."""
    from .executor import tool_for_task_type
    from .planner import LOCAL_TIERS
    gs = load_golden(root, task_type, settings, limit)
    tool = tool_for_task_type(task_type, root, settings)
    plans = plans if plans is not None else candidate_plans(root, settings, gs, include_cloud, tool)
    if not plans:
        raise ValueError(f"no candidate plans for {task_type} (add --include-cloud for cloud plans)")
    check_spend(root, settings, sum(p.est_cost for p in plans if p.tier not in LOCAL_TIERS) * len(gs.items), approve, f"bake-off {task_type}")
    runner = runner or default_runner(root, tool)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    out = root / "runs" / "bakeoff"
    results, summaries = {}, []
    base = {"task_type": task_type, "template": gs.template_id, "score": gs.score, "items": len(gs.items), "stamp": stamp,
            "quality_floor": settings.get("evaluation.quality_floor"), "plans": {p.plan_id: asdict(p) for p in plans},
            "note": "score 'verifiers' proves the output's shape, not its truth" if gs.score == "verifiers" else ""}
    for p in plans:
        rows = evaluate(root, settings, gs, gs.items, p, f"bakeoff-{stamp}", runner)
        results[p.plan_id] = rows
        summaries.append(summarise(p, rows))
        write_json_atomic(out / f"{task_type}-{stamp}.partial.json", {**base, "summaries": summaries, "rows": results})
    report = {**base, "summaries": summaries, "winners": choose_winners(summaries, settings.get("evaluation.quality_floor")), "rows": results}
    write_json_atomic(out / f"{task_type}-{stamp}.json", report)
    write_json_atomic(out / f"{task_type}-latest.json", report)
    (out / f"{task_type}-{stamp}.partial.json").unlink(missing_ok=True)
    return report


def golden_cells(root: Path) -> dict:
    """Planner cells from the latest bake-off per task type: golden|task_type|model_id|effort|template -> n, mean, lower.
    A plan with any errored call is left out: an outage or a limit is not a quality figure. An unreadable file is skipped."""
    import sys
    cells = {}
    d = root / "runs" / "bakeoff"
    for f in sorted(d.glob("*-latest.json")) if d.is_dir() else []:
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"warning: skipped unreadable bake-off file {f.name}: {e}", file=sys.stderr)
            continue
        for s in rep.get("summaries", []):
            if s.get("errors"):
                continue
            key = f"golden|{rep['task_type']}|{s['model_id']}|{s['effort']}|{rep['template']}"
            if key not in cells or s["lower"] > cells[key]["lower"]:  # of k variants, the better one speaks for the model
                cells[key] = {"n": s["n"], "mean": s["mean"], "lower": s["lower"], "score": rep["score"], "stamp": rep["stamp"]}
    return cells


def golden_refresh(root: Path, settings: Settings, task_type: str, runner: Optional[Callable] = None, approve: bool = False,
                   now: Optional[datetime] = None) -> dict:
    """Re-run the latest bake-off's winning plans after a model or prompt change and compare item by item (exact sign
    test). The latest file takes the new scores only for plans that ran without errors. Writes runs/golden/<type>-<stamp>.json."""
    from .executor import tool_for_task_type
    from .planner import LOCAL_TIERS, Plan
    latest = root / "runs" / "bakeoff" / f"{task_type}-latest.json"
    if not latest.exists():
        raise FileNotFoundError(f"no bake-off for {task_type} yet: run `jobs run bake-off {task_type}` first")
    rep = json.loads(latest.read_text(encoding="utf-8"))
    gs = load_golden(root, task_type, settings)
    ids = sorted({w["plan_id"] for w in rep["winners"].values()})
    plans = {pid: Plan(**rep["plans"][pid]) for pid in ids}
    check_spend(root, settings, sum(p.est_cost for p in plans.values() if p.tier not in LOCAL_TIERS) * len(gs.items), approve, f"golden refresh {task_type}")
    runner = runner or default_runner(root, tool_for_task_type(task_type, root, settings))
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    out = {"task_type": task_type, "stamp": stamp, "baseline": rep["stamp"], "plans": {}}
    for pid, plan in plans.items():
        rows = evaluate(root, settings, gs, gs.items, plan, f"refresh-{stamp}", runner)
        now_summary = summarise(plan, rows)
        if now_summary["errors"]:
            out["plans"][pid] = {"verdict": f"not comparable: {now_summary['errors']} of {len(rows)} calls errored", "now": now_summary}
            continue  # the saved evidence stays as it was
        before = {r["id"]: r["score"] for r in rep["rows"][pid]}
        diffs = [r["score"] - before[r["id"]] for r in rows if r["id"] in before]
        mean_diff = sum(diffs) / len(diffs) if diffs else 0.0
        p = sign_test(diffs)
        verdict = "regressed" if mean_diff < 0 and p < 0.05 else "improved" if mean_diff > 0 and p < 0.05 else "no detectable change"
        out["plans"][pid] = {"paired_items": len(diffs), "mean_change": round(mean_diff, 4), "p_value": round(p, 4), "verdict": verdict,
                             "worse_items": [r["id"] for r in rows if r["id"] in before and r["score"] < before[r["id"]]], "now": now_summary}
        rep["rows"][pid] = rows  # the current versions' scores are what the planner should see
        rep["summaries"] = [s for s in rep["summaries"] if s["plan_id"] != pid] + [now_summary]
    rep["refreshed"] = stamp
    write_json_atomic(latest, rep)
    write_json_atomic(root / "runs" / "golden" / f"{task_type}-{stamp}.json", out)
    return out
