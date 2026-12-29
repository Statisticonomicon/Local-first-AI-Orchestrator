"""A cheap model as a judge of audit samples (the API tier's main use; definition sections 13 and 7): it rates sampled
outputs against the work type's brief, its ratings are kept apart from people's (runs/bulk/<job>/judge.json), and its
agreement with people is measured before its ratings may stand in for them in an audit. Cloud-permitted jobs only;
local_only material never goes to a judge in the cloud."""

from __future__ import annotations
from .configdir import config_dir

import json
import os
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

JUDGE_PROMPT = """You check one output of an automated system against its brief. The BRIEF says what the output must be;
the INPUT is what the system was given; the OUTPUT is what it produced. Reply with exactly one JSON object and nothing
else: {"verdict": "pass" or "fail", "reason": "one short sentence"}. Fail it for any invented fact, any fact taken from
the wrong part of the input, a broken format, or a missed requirement of the brief. Pass it only if a careful person would."""


def judge_path(root: Path, job_id: str) -> Path:
    return root / "runs" / "bulk" / job_id / "judge.json"


def load_judged(root: Path, job_id: str) -> dict:
    p = judge_path(root, job_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"ratings": []}


def judge_one(root: Path, brief: str, input_text: str, output: str, model_id: str, key: str, call: Optional[Callable] = None) -> dict:
    from .executor import gateway_call
    from .models import load_registry, simulated_cost
    fn = call or gateway_call
    user = f"BRIEF:\n{brief.strip()}\n\nINPUT:\n{input_text[:9000]}\n\nOUTPUT:\n{output[:4000]}"
    r = fn(os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000"), key, model_id, JUDGE_PROMPT, user, 150, 0.0)
    text = r["text"].strip().strip("`")
    text = text[4:] if text.startswith("json") else text
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        obj = {}
    verdict = obj.get("verdict") if obj.get("verdict") in ("pass", "fail") else "unclear"
    row = load_registry(config_dir(root) / "models.yaml").get(model_id)
    cost = simulated_cost(row, r["tokens_in"], r["tokens_out"]) if row and row.pricing and row.pricing.input_per_m is not None else 0.0
    return {"verdict": verdict, "reason": str(obj.get("reason", text[:120]))[:200], "cost": cost, "tokens_in": r["tokens_in"], "tokens_out": r["tokens_out"]}


def _ledger(root: Path, env: dict, job_id: str, item_id: str, model_id: str, base: dict, res: dict) -> None:
    """One plan_trace row per judge call, so later runs' caps and `lfo spend` see the money (found 13 September 2026:
    the spend was tallied only inside one judge_job run). Its own task type, so the work type's cost cells are not
    mixed with the judge's."""
    from .executor import write_trace
    from .plan_trace import PlanTrace
    write_trace(root, env, PlanTrace(task_id=f"judge-{job_id}-{item_id}-{model_id}", task_type="audit_judge", template_id=base["template_id"],
                                     data_class=base.get("data_class", "cloud_allowed"), objective_primary="min_cost", plan_id=f"C1:{model_id}:judge",
                                     chain=["C1"], arm_taken="C1", arm_table_choice="C1", act_cost=res["cost"], act_input_tokens=res["tokens_in"],
                                     act_output_tokens=res["tokens_out"], version_vector={"judge_of": job_id, "model": model_id}))


def judge_job(root: Path, job_id: str, n: int, model_id: str, settings, env: dict, call: Optional[Callable] = None, seed: int = 5) -> dict:
    """Judge up to n verifier-accepted items not yet judged, oldest audit sample order first, within the spend caps."""
    import yaml
    from .audit import load_items, resolve_output
    from .budget import Caps
    from .stats_store import spend_so_far
    from .templates import load_templates, resolve
    job_file = root / "runs" / "bulk-jobs" / f"{job_id}.yaml"
    if not job_file.exists():
        raise FileNotFoundError(f"no job file for {job_id} under runs/bulk-jobs")
    base = yaml.safe_load(job_file.read_text(encoding="utf-8"))["base"]
    if base.get("data_class") == "local_only":
        raise PermissionError(f"{job_id} is local_only: its material may not be sent to a cloud judge")
    key = env.get("LFO_KEY_CLOUD_ALLOWED", "")
    if not key:
        raise RuntimeError("LFO_KEY_CLOUD_ALLOWED missing: run `lfo gateway keys`")
    brief = resolve(load_templates(config_dir(root) / "templates.yaml"), base["template_id"], base["task_type"]).static_prefix
    judged = load_judged(root, job_id)
    done = {r["item"] for r in judged["ratings"]}
    items = [i for i in load_items(root, job_id) if i.get("passed") and i["item_id"] not in done]
    random.Random(seed).shuffle(items)
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    spent = 0.0
    for it in items[:n]:
        today, month = spend_so_far(root, env)  # includes this run's earlier calls: each is in the ledger already
        admission, why = caps.admit(0.01, today, month)
        if admission.value not in ("allow", "needs_approval"):
            judged["stopped"] = f"budget: {why}"
            break
        src = Path(it.get("input") or "")
        out = resolve_output(root, it.get("output", ""))
        res = judge_one(root, brief, src.read_text(encoding="utf-8", errors="replace") if src.is_file() else "", out.read_text(encoding="utf-8", errors="replace") if out and out.is_file() else "", model_id, key, call)
        spent += res["cost"]
        _ledger(root, env, job_id, it["item_id"], model_id, base, res)
        judged["ratings"].append({"item": it["item_id"], "model": model_id, **res, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        judge_path(root, job_id).write_text(json.dumps(judged, indent=1), encoding="utf-8")
    return {"job_id": job_id, "judged_now": len(judged["ratings"]) - len(done), "total_judged": len(judged["ratings"]), "cost": round(spent, 5), "stopped": judged.get("stopped")}


def agreement(root: Path, job_ids: Optional[list[str]] = None) -> dict:
    """The judge against the audit's ratings (people's, or Claude's in this session's experiments) on the same items."""
    table = {"both_pass": 0, "both_fail": 0, "judge_pass_audit_fail": 0, "judge_fail_audit_pass": 0}
    for jp in sorted((root / "runs" / "bulk").glob("*/judge.json")):
        job = jp.parent.name
        if job_ids and job not in job_ids:
            continue
        ap = jp.parent / "audit.json"
        if not ap.exists():
            continue
        audit = {r["item"]: r["rating"] for r in json.loads(ap.read_text(encoding="utf-8"))["ratings"] if r["rating"] in ("pass", "fail")}
        for r in json.loads(jp.read_text(encoding="utf-8"))["ratings"]:
            a = audit.get(r["item"])
            if a is None or r["verdict"] not in ("pass", "fail"):
                continue
            key = "both_pass" if (r["verdict"], a) == ("pass", "pass") else "both_fail" if (r["verdict"], a) == ("fail", "fail") else \
                  "judge_pass_audit_fail" if r["verdict"] == "pass" else "judge_fail_audit_pass"
            table[key] += 1
    n = sum(table.values())
    table["n"] = n
    table["agreement"] = round((table["both_pass"] + table["both_fail"]) / n, 3) if n else None
    wrong = table["both_fail"] + table["judge_pass_audit_fail"]
    table["false_pass_rate"] = round(table["judge_pass_audit_fail"] / wrong, 3) if wrong else None
    return table
