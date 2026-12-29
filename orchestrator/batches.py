"""The Message Batches client (C1 overnight work at half price): build one request per pending item of a bulk job,
submit, poll, and reconcile the results into the job's item records, envelopes and traces exactly as a normal run
would, with the checks run on every answer. Items the API did not answer (errored, expired, canceled) stay pending
and are not billed. Refuses local_only jobs and checks the spend caps against the estimate before submitting.
API shape verified against the platform documentation on 13 September 2026."""

from __future__ import annotations
from .configdir import config_dir

import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

API = "https://api.anthropic.com/v1/messages/batches"
VERSION = "2023-06-01"


def _http(method: str, url: str, api_key: str, body: Optional[dict] = None, opener: Optional[Callable] = None) -> bytes:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"x-api-key": api_key, "anthropic-version": VERSION, "content-type": "application/json"})
    with (opener or urllib.request.urlopen)(req, timeout=120) as r:
        return r.read()


def custom_id(item_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", item_id)[-64:]


def build_requests(root: Path, job: dict, model_id: str, settings, effort: Optional[str] = None) -> tuple[list[dict], dict, float]:
    """(requests, custom_id -> item id, estimated cost at the batch price). Pending items only. effort, when given, is
    sent as output_config.effort (the Batches API takes Messages parameters as they are) with a max_tokens large enough
    for thinking, and must be one of the model row's efforts."""
    from .effort import max_tokens_for, normalise, output_multiplier
    from .bulk import item_key, item_task
    from .intake import gather
    from .models import load_registry
    from .templates import load_templates, resolve
    try:
        row = load_registry(config_dir(root) / "models.yaml").get(model_id)
    except KeyError:
        raise ValueError(f"{model_id} is not a registered model")
    if row.provider != "anthropic":
        raise ValueError(f"{model_id} is not a registered Anthropic API model")
    effort = normalise(effort)
    if effort is not None and effort not in row.efforts:
        raise ValueError(f"{model_id} does not accept effort {effort}; its levels: {row.efforts or 'none (no effort control)'}")
    templates = load_templates(config_dir(root) / "templates.yaml")
    requests, mapping, est = [], {}, 0.0
    jdir = root / "runs" / "bulk" / job["job_id"] / "items"
    for item in job["items"]:
        rec = jdir / f"{item['id']}.json"
        if rec.exists() and json.loads(rec.read_text(encoding="utf-8")).get("passed") and json.loads(rec.read_text(encoding="utf-8")).get("key") == item_key(item, job["base"], job.get("version", "v0")):
            continue
        task = item_task(job, item)
        tpl = resolve(templates, task.template_id, task.task_type)
        content = tpl.user_format.format(content=gather(task, root).content, image_path="")
        cap = tpl.max_output_tokens or settings.get("execution.max_output_tokens")
        max_tokens = max_tokens_for(effort, cap, settings)
        cid = custom_id(item["id"])
        mapping[cid] = item["id"]
        params = {"model": row.base_model, "max_tokens": max_tokens, "system": tpl.static_prefix.strip(), "messages": [{"role": "user", "content": content}]}
        if effort is not None:
            params["output_config"] = {"effort": effort}
        requests.append({"custom_id": cid, "params": params})
        # expected, not maximum, output: the answer cap scaled for the effort level
        est += 0.5 * ((len(tpl.static_prefix) + len(content)) / 4 / 1e6 * row.pricing.input_per_m + cap * output_multiplier(effort, settings) / 1e6 * row.pricing.output_per_m)
    return requests, mapping, est


def submit(root: Path, job: dict, model_id: str, settings, env: dict, limit: Optional[int] = None, opener: Optional[Callable] = None, effort: Optional[str] = None) -> dict:
    """Send a cloud-permitted job's pending items as one Message Batch after checking the estimate against the caps; records the batch under runs/batches/."""
    from .budget import Caps
    from .stats_store import spend_so_far
    if job["base"].get("data_class") == "local_only":
        raise PermissionError(f"{job['job_id']} is local_only: its material may not go to a cloud batch")
    key = env.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY is empty in .env")
    requests, mapping, est = build_requests(root, job, model_id, settings, effort=effort)
    if limit is not None:
        requests = requests[:limit]
        mapping = {r["custom_id"]: mapping[r["custom_id"]] for r in requests}
    if not requests:
        return {"submitted": 0, "note": "nothing pending"}
    today, month = spend_so_far(root, env)
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    # the estimate is the cost being admitted: an estimate of 0 is allowed without looking at the caps at all
    admission, why = caps.admit(est, today, month)
    if admission.value not in ("allow", "needs_approval"):
        raise PermissionError(f"the batch's estimated cost {est:.2f} does not fit the caps: {why}")
    batch = json.loads(_http("POST", API, key, {"requests": requests}, opener))
    record = {"batch_id": batch["id"], "job_id": job["job_id"], "model": model_id, "mapping": mapping, "estimate": round(est, 4),
              "submitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": batch.get("processing_status")}
    out = root / "runs" / "batches" / f"{batch['id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return {"submitted": len(requests), "batch_id": batch["id"], "estimate": round(est, 4)}


def status(root: Path, batch_id: str, env: dict, opener: Optional[Callable] = None) -> dict:
    b = json.loads(_http("GET", f"{API}/{batch_id}", env.get("ANTHROPIC_API_KEY", ""), None, opener))
    return {"batch_id": batch_id, "processing_status": b.get("processing_status"), "request_counts": b.get("request_counts"), "results_url": b.get("results_url")}


def collect(root: Path, batch_id: str, settings, env: dict, opener: Optional[Callable] = None) -> dict:
    from .bulk import item_key, item_task, load_job
    from .executor import _env as envf, write_trace
    from .models import load_registry, simulated_cost
    from .plan_trace import PlanTrace
    from .templates import load_templates, resolve
    from .verifiers import normalise, postprocess, run_verifiers
    rec = json.loads((root / "runs" / "batches" / f"{batch_id}.json").read_text(encoding="utf-8"))
    st = status(root, batch_id, env, opener)
    if st["processing_status"] != "ended":
        return {"batch_id": batch_id, "not_ready": st["processing_status"], "request_counts": st["request_counts"]}
    job = load_job(root / "runs" / "bulk-jobs" / f"{rec['job_id']}.yaml")
    items = {it["id"]: it for it in job["items"]}
    row = load_registry(config_dir(root) / "models.yaml").get(rec["model"])
    templates = load_templates(config_dir(root) / "templates.yaml")
    counts = {"passed": 0, "failed_checks": 0, "not_answered": 0}
    raw = _http("GET", st["results_url"], env.get("ANTHROPIC_API_KEY", ""), None, opener).decode()
    jdir = root / "runs" / "bulk" / job["job_id"] / "items"
    jdir.mkdir(parents=True, exist_ok=True)
    for line in raw.splitlines():
        if not line.strip():
            continue
        res = json.loads(line)
        item_id = rec["mapping"].get(res.get("custom_id"))
        if item_id is None:
            continue
        result = res.get("result") or {}
        if result.get("type") != "succeeded":
            counts["not_answered"] += 1
            continue
        msg = result["message"]
        text = "".join(b.get("text", "") for b in msg.get("content", []) if b.get("type") == "text")
        task = item_task(job, items[item_id])
        tpl = resolve(templates, task.template_id, task.task_type)
        out = postprocess(normalise(text), tpl.postprocess)
        src_text = Path(items[item_id]["path"]).read_text(encoding="utf-8", errors="replace") if items[item_id].get("path") else items[item_id].get("content", "")
        verdicts = run_verifiers([v for v in tpl.verifiers if v != "no_fences"], out, {"input": src_text, "title_match_min": settings.get("verification.title_match_min"),
                                                                                       "dictionary_rate_min": settings.get("verification.dictionary_rate_min")})
        passed = all(v.passed for v in verdicts)
        usage = msg.get("usage") or {}
        cost = 0.5 * simulated_cost(row, usage.get("input_tokens", 0), usage.get("output_tokens", 0))
        tdir = root / "runs" / task.task_id
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / "output.txt").write_text(out, encoding="utf-8")
        (tdir / "result.json").write_text(json.dumps({"interface_version": 0, "task_id": task.task_id, "status": "done" if passed else "deferred_for_review",
                                                      "first_plan": f"C1:{rec['model']}:batch", "outputs": [{"kind": "file", "path": f"runs/{task.task_id}/output.txt"}],
                                                      "explain": {"text": f"EXPLAIN task {task.task_id} ({task.task_type}, Message Batch {batch_id})", "tier": "C1", "model_id": rec["model"], "attempts": 1},
                                                      "cost": {"simulated": False, "currency": settings.get("budget.currency"), "amount": cost, "tokens_in": usage.get("input_tokens", 0), "tokens_out": usage.get("output_tokens", 0)},
                                                      "verification": {"passed": passed, "verifiers": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in verdicts]}}, indent=1), encoding="utf-8")
        (jdir / f"{item_id}.json").write_text(json.dumps({"key": item_key(items[item_id], job["base"], job.get("version", "v0")), "passed": passed, "duration_s": 0.0,
                                                          "output": f"runs/{task.task_id}/output.txt", "task_id": task.task_id, "input": items[item_id].get("path"), "tier": "C1", "cost": cost,
                                                          "verdicts": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in verdicts], "batch": batch_id,
                                                          "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
        write_trace(root, envf(root), PlanTrace(task_id=task.task_id, task_type=task.task_type, template_id=task.template_id, data_class=task.data_class.value,
                                                 objective_primary=task.objective.primary.value, difficulty_bucket="small", plan_id=f"C1:{rec['model']}:batch", chain=["C1"], arm_taken="C1",
                                                 arm_table_choice="C1", control_arm=False, rules_fired=["R6 batch_tier"], est_cost=rec["estimate"] / max(1, len(rec["mapping"])), act_cost=cost,
                                                 est_latency_s=0.0, act_latency_s=0.0, act_output_tokens=usage.get("output_tokens", 0), act_input_tokens=usage.get("input_tokens", 0),
                                                 verifier_outcome="pass" if passed else "fail", escalations=0, version_vector={"template": task.template_id, "model": rec["model"], "batch": batch_id}))
        counts["passed" if passed else "failed_checks"] += 1
    rec["collected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rec["collected"] = counts
    (root / "runs" / "batches" / f"{batch_id}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return {"batch_id": batch_id, **counts}
