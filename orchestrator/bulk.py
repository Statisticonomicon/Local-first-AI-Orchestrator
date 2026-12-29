"""Bulk jobs (M2): many items through one template with per-item checkpointing, so a crashed or interrupted job
resumes without redoing finished items (BR-07), plus a running ETA and the day/night batch policy.

A job file: {job_id, base: <TaskSpec fields without inputs>, items: [{id, content}]}. Each item becomes a TaskSpec
whose inputs are that item; its result is cached at runs/bulk/<job_id>/items/<id>.json keyed by a content and version
hash, and skipped on the next run when the hash matches.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import yaml

from .scheduler import eta_seconds, group_by_model
from .settings import Settings
from .taskspec import TaskSpec
from .configdir import config_dir
from .claude_code import ProviderLimit


def load_job(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        job = yaml.safe_load(fh)
    for k in ("job_id", "base", "items"):
        if k not in job:
            raise ValueError(f"bulk job file needs {k}")
    ids = [it["id"] for it in job["items"]]
    if len(ids) != len(set(ids)):
        raise ValueError("item ids must be unique")
    return job


def item_key(item: dict, base: dict, version: str) -> str:
    """Cache key: the item's content (or its file's bytes), the template and the version; a changed input re-runs."""
    digest = None
    if item.get("path"):
        p = Path(item["path"])
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps({"c": item.get("content"), "p": item.get("path"), "h": digest, "t": base.get("template_id"), "v": version}, sort_keys=True).encode()).hexdigest()[:16]


def make_job(folder: Path, job_id: str, task_type: str, template_id: str, data_class: str, value_class: str = "useful",
             objective: str = "min_cost", limit: Optional[int] = None, pattern: str = "*.txt", tier: Optional[str] = None,
             escalation_template: Optional[str] = None) -> dict:
    """A bulk job file from a folder of input files (absolute paths, so host and container agree)."""
    files = sorted(p for p in folder.glob(pattern) if p.is_file())
    if not files:
        raise ValueError(f"no {pattern} files in {folder}")
    if limit is not None:
        files = files[:limit]
    base = {"task_type": task_type, "template_id": template_id, "data_class": data_class, "value_class": value_class,
            "objective": {"primary": objective}, "lane": "batch"}
    if tier:
        base["overrides"] = {"tier": tier}
    if escalation_template:
        base["escalation_template"] = escalation_template  # the template the cloud part uses when a batch tool's output is rejected
    items, seen = [], set()
    for f in files:
        stem = re.sub(r"[^a-z0-9]+", "-", f.stem.lower()).strip("-")[:48]
        iid = f"{stem}-{hashlib.sha256(f.name.encode()).hexdigest()[:6]}"
        if iid in seen:
            raise ValueError(f"duplicate item id {iid}")
        seen.add(iid)
        items.append({"id": iid, "path": str(f.resolve())})
    return {"job_id": job_id, "version": "v0", "base": base, "items": items}


IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp")
BINARY_SUFFIXES = (".epub", ".pdf", ".zip", ".mp3", ".wav", ".m4a", ".m4b", ".mp4")


def item_task(job: dict, item: dict) -> TaskSpec:
    spec = {k: v for k, v in job["base"].items() if k != "escalation_template"}
    if item.get("path"):
        suffix = Path(item["path"]).suffix.lower()
        kind = item.get("kind") or ("image" if suffix in IMAGE_SUFFIXES else "binary" if suffix in BINARY_SUFFIXES else "file")
        spec["inputs"] = [{"kind": kind, "path": item["path"]}]
    else:
        spec["inputs"] = [{"kind": "text", "content": item["content"]}]
    spec["task_id"] = f"{job['job_id']}-{item['id']}"
    return TaskSpec.model_validate(spec)


def tool_for_job(job: dict, root: Path, settings: Settings):
    """The batch tool a job runs through, or None: the matrix names one for the task type, it is routable, the tool is
    a batch tool, and the job does not force a cloud tier."""
    from .executor import tool_for_task_type
    if (job["base"].get("overrides") or {}).get("tier") in ("cloud", "opus", "fable"):
        return None
    tool = tool_for_task_type(job["base"]["task_type"], root, settings)
    return tool if tool is not None and tool.contract is not None and tool.contract.batch else None


def run_bulk_tool_batch(job: dict, root: Path, settings: Settings, run_one: Callable, tool, version: str = "v0", max_items: Optional[int] = None,
                        runner: Optional[Callable] = None, pause: Optional[Callable] = None, resume: Optional[Callable] = None,
                        engine_up: Optional[Callable] = None) -> dict:
    """Batch eligibility as a plan property: every pending item goes through the tool in ONE invocation (one model load,
    one GPU swap), then each output is verified, checkpointed and, when it fails, escalated on its own."""
    from . import residency
    from .capability_matrix import load_matrix
    from .executor import _env, write_trace
    from .intake import gather
    from .plan_trace import PlanTrace
    from .templates import load_templates, resolve
    from .toolrun import run_tool_batch
    from .tools import resolve as tool_resolve
    from .verifiers import normalise, run_verifiers

    copies: list[int] = []
    if runner is None:
        # night copies (policy section 8, item 5): a small model runs once per batch-lane GPU, inputs split between them
        import os
        from datetime import datetime
        from .hardware_profile import load_profile
        from .scheduler import copy_gpus, current_mode
        from .toolrun import run_tool_batch_copies
        profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
        mode = current_mode(datetime.now(), settings.get("scheduler.day_start"), settings.get("scheduler.day_end"))
        copies = copy_gpus(mode, profile, tool.contract.vram_gb if tool.contract else None, settings)
        from .gpu_mode import read_state
        if read_state(root)["mode"] != "normal":
            copies = []  # a GPU mode has given the batch cards to Ollama or a training run
        runner = (lambda t, pdir, paths, wd: run_tool_batch_copies(t, pdir, paths, wd, copies)) if copies else run_tool_batch
    pause = pause or residency.pause_engine
    resume = resume or residency.resume_engine
    up = engine_up if engine_up is not None else (lambda: residency.engine_up(residency.engine_health_url(root)))
    jdir = root / "runs" / "bulk" / job["job_id"]
    (jdir / "items").mkdir(parents=True, exist_ok=True)
    started = time.time()
    items = job["items"] if max_items is None else job["items"][:max_items]
    total = len(job["items"])
    done = skipped = failed = escalated = 0
    durations: list[float] = []
    pending = []
    for item in items:
        key = item_key(item, job["base"], version)
        rec = jdir / "items" / f"{item['id']}.json"
        if rec.exists():
            prev = json.loads(rec.read_text(encoding="utf-8"))
            if prev.get("key") == key and prev.get("passed"):
                skipped += 1; durations.append(prev.get("duration_s", 0.0)); continue
        pending.append((item, key))
    extra = {"tool": tool.id, "residency": {"pause_s": 0.0, "resume_s": 0.0, "tool_s": 0.0}, "escalated": 0, "copies_on_gpus": copies}
    if not pending:
        return _status(jdir, job, len(items), done, skipped, failed, durations, started, extra)
    tasks = {item["id"]: item_task(job, item) for item, _ in pending}
    paths, by_stem = [], {}
    for item, _ in pending:
        st = gather(tasks[item["id"]], root)
        if not st.image_paths:
            raise ValueError(f"item {item['id']} has no image input; a batch tool needs kind image")
        paths.append(st.image_paths[0]); by_stem[Path(st.image_paths[0]).stem] = item
    project_dir, _ = tool_resolve(tool, settings.get("tools.root"))
    if project_dir is None:
        raise RuntimeError(f"tool {tool.id}: project folder not found under {settings.get('tools.root')}")
    exclusive = tool.contract.gpu == "exclusive"
    paused = False
    if exclusive and up():
        extra["residency"]["pause_s"] = pause(root); paused = True
    try:
        pages, took = runner(tool, project_dir, paths, root / "runs" / "tool-work" / tool.id)
    finally:
        if paused:
            extra["residency"]["resume_s"] = resume(root)
    extra["residency"]["tool_s"] = took
    per_item_s = (took + extra["residency"]["pause_s"] + extra["residency"]["resume_s"]) / len(pending)
    rate = settings.get("cost.local_gpu_hour") / 3600.0
    templates = load_templates(config_dir(root) / "templates.yaml")
    matrix = load_matrix(config_dir(root) / "capability-matrix.yaml")
    row = matrix.task_types[job["base"]["task_type"]]
    env = _env(root)
    vctx = {"title_match_min": settings.get("verification.title_match_min"), "dictionary_rate_min": settings.get("verification.dictionary_rate_min")}
    processed = skipped
    escalation_stopped = None  # set after a provider limit: the rest of the batch keeps its local drafts
    for item, key in pending:
        task = tasks[item["id"]]
        template = resolve(templates, task.template_id, task.task_type)
        text = normalise(pages.get(Path(paths[[i for i, _ in pending].index(item)]).stem, ""))
        verdicts = run_verifiers([v for v in template.verifiers if v != "no_fences"], text, vctx)
        passed = all(v.passed for v in verdicts)
        task_dir = root / "runs" / task.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "output.txt").write_text(text, encoding="utf-8")
        plan_id = f"L-1:tool:{tool.id}:k1"
        (task_dir / "explain.txt").write_text(f"EXPLAIN task {task.task_id} ({task.task_type}, batch tool)\n  chosen: {plan_id} in one batch of {len(pending)} items\n"
                                              f"  verifiers: {', '.join(v.name + ('' if v.passed else ' FAIL ' + v.reason) for v in verdicts)}\n", encoding="utf-8")
        tool_cost = cost = rate * per_item_s
        tool_passed = passed
        tier, escal, model_id, escalation_error = "L-1", 0, f"tool:{tool.id}", None
        if (not passed and row.escalate_to == "C2" and task.data_class.value != "local_only" and (job["base"].get("overrides") or {}).get("tier") != "local"
                and escalation_stopped is None):
            # the cloud part corrects the local draft rather than transcribing from scratch (BR-02: local first, cloud refines)
            spec = task.model_dump(mode="json"); spec["overrides"] = {"tier": "cloud"}  # cheapest cloud model first
            spec["task_id"] = f"{task.task_id}-c2"  # its own records; found 12 September 2026: the same id overwrote the item's envelope
            if text.strip():
                spec["inputs"] = spec["inputs"] + [{"kind": "text", "content": text.strip()}]
                if job["base"].get("escalation_template"):
                    spec["template_id"] = job["base"]["escalation_template"]
            try:
                res = run_one(TaskSpec.model_validate(spec))
            except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
                # the tool has already transcribed every pending item: an error here must not cost their checkpoints (found
                # 13 September 2026: one failed escalation lost the rest of the batch and a resume reran the tool)
                res, escalation_error = None, f"{type(e).__name__}: {str(e)[:300]}"
                if isinstance(e, ProviderLimit) or (isinstance(e, urllib.error.HTTPError) and e.code == 429):
                    escalation_stopped = extra["escalation_stopped"] = f"at {item['id']}: {escalation_error}"
            if res is not None:
                escal, escalated = 1, escalated + 1
                cost += sum(a.cost for a in res.attempts)  # the cloud was paid whatever it said
            if res is not None and res.final is not None and res.final.output.strip():
                # the higher tier's answer is the candidate from now on, passed or not: when it fails the same screen
                # that rejected the draft, a person reviews the better of the two, never the worse (found 12 September
                # 2026: six paid corrections were discarded because the dictionary screen is strict on proper names)
                passed, tier, model_id = bool(res.passed), res.final.plan.tier, res.final.plan.model_id
                text = res.final.output; verdicts = res.final.verdicts
                (task_dir / "output.txt").write_text(text, encoding="utf-8")
        status = "done" if passed else ("deferred_for_review" if text.strip() else "failed")
        envelope = {"interface_version": 0, "task_id": task.task_id, "status": status, "input_truncated": None,
                    "outputs": [{"kind": "file", "path": f"runs/{task.task_id}/output.txt"}],
                    "explain": {"text": (task_dir / "explain.txt").read_text(encoding="utf-8"), "chosen_plan": plan_id if tier == "L-1" else f"{tier}:{model_id}:k1", "tier": tier, "model_id": model_id, "attempts": 1 + escal},
                    "cost": {"simulated": bool(settings.get("budget.simulate_cloud_costs")), "currency": settings.get("budget.currency"), "amount": cost, "tokens_in": 0, "tokens_out": 0},
                    "verification": {"passed": passed, "verifiers": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in verdicts]},
                    "control_arm": False, "trace": ""}
        # this row is the tool's attempt only (tier, cost, verdict); an escalation's cloud attempt has its own <item>-c2 row
        # from run_task, so no money or outcome is counted twice (found 13 September 2026)
        trace = PlanTrace(task_id=task.task_id, task_type=task.task_type, template_id=task.template_id, data_class=task.data_class.value,
                          objective_primary=task.objective.primary.value, difficulty_bucket="small", plan_id=plan_id, chain=["L-1"] + (["C2"] if row.escalate_to == "C2" else []),
                          arm_taken="L-1", arm_table_choice="L-1", control_arm=False, rules_fired=["R2 strength_reduction(tool batch)"], est_cost=rate * 5.0, act_cost=tool_cost,
                          est_latency_s=5.0, act_latency_s=per_item_s, act_output_tokens=0, act_input_tokens=0,
                          verifier_outcome="pass" if tool_passed else "fail", escalations=escal, version_vector={"template": task.template_id, "model": f"tool:{tool.id}", "tool": tool.id})
        envelope["trace"] = write_trace(root, env, trace)
        (task_dir / "result.json").write_text(json.dumps(envelope, indent=1), encoding="utf-8")
        done += passed; failed += not passed
        durations.append(per_item_s)
        (jdir / "items" / f"{item['id']}.json").write_text(json.dumps({"key": key, "passed": passed, "duration_s": per_item_s, "output": f"runs/{task.task_id}/output.txt", "task_id": task.task_id,
                                                                     "input": item.get("path"), "verdicts": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in verdicts],
                                                                     "tier": tier, "cost": cost, "escalated": escal, "escalation_error": escalation_error,
                                                                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
        processed += 1
        extra["escalated"] = escalated
        _status(jdir, job, processed, done, skipped, failed, durations, started, extra)
    return _status(jdir, job, len(items), done, skipped, failed, durations, started, extra)


def run_bulk(job: dict, root: Path, settings: Settings, run_one: Callable, version: str = "v0", max_items: Optional[int] = None,
             before_item: Optional[Callable] = None, tool=None, **hooks) -> dict:
    """Run the job's items in order; skip cached ones; write status.json after every item. Returns the status.
    With a batch tool, the whole pending set goes through the tool once (run_bulk_tool_batch)."""
    if tool is not None:
        return run_bulk_tool_batch(job, root, settings, run_one, tool, version, max_items, **{k: v for k, v in hooks.items() if k != "model_of"})
    jdir = root / "runs" / "bulk" / job["job_id"]
    (jdir / "items").mkdir(parents=True, exist_ok=True)
    if settings.get("scheduler.group_by_model") and hooks.get("model_of") is not None:
        job = {**job, "items": group_by_model(job["items"], hooks["model_of"])}
    done, skipped, failed, durations = 0, 0, 0, []
    started = time.time()
    total = len(job["items"])
    for n, item in enumerate(job["items"]):
        if max_items is not None and n >= max_items:
            break
        key = item_key(item, job["base"], version)
        p = jdir / "items" / f"{item['id']}.json"
        if p.exists():
            prev = json.loads(p.read_text(encoding="utf-8"))
            if prev.get("key") == key and prev.get("passed"):
                skipped += 1
                durations.append(prev.get("duration_s", 0.0))
                _status(jdir, job, n + 1, done, skipped, failed, durations, started)
                continue
        if before_item:
            before_item(n, item)
        t0 = time.time()
        res = run_one(item_task(job, item))
        dur = time.time() - t0
        durations.append(dur)
        passed = bool(res.passed)
        done += passed
        failed += not passed
        out_path = res.output_path
        try:  # relative to the project root, so host and container read the same record
            out_path = Path(out_path).resolve().relative_to(root.resolve())
        except (ValueError, TypeError):
            pass
        p.write_text(json.dumps({"key": key, "passed": passed, "duration_s": dur, "output": str(out_path), "task_id": res.task.task_id,
                                 "input": item.get("path") or "(text)", "verdicts": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in (res.final.verdicts if res.final else [])],
                                 "parts": [p["id"] + "@" + p["tier"] for p in json.loads((root / "runs" / res.task.task_id / "result.json").read_text(encoding="utf-8")).get("parts", [])] if (root / "runs" / res.task.task_id / "result.json").exists() else [],
                                 "tier": res.final.plan.tier if res.final else None, "cost": sum(a.cost for a in res.attempts),
                                 "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
        _status(jdir, job, n + 1, done, skipped, failed, durations, started)
    return _status(jdir, job, min(total, max_items or total), done, skipped, failed, durations, started)


def _status(jdir: Path, job: dict, processed: int, done: int, skipped: int, failed: int, durations: list[float], started: float, extra: Optional[dict] = None) -> dict:
    total = len(job["items"])
    st = {"job_id": job["job_id"], "total": total, "processed": processed, "done": done, "skipped_cached": skipped, "failed": failed,
          "remaining": total - processed, "elapsed_s": round(time.time() - started, 1),
          "eta_s": eta_seconds([d for d in durations if d > 0], total - processed), "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), **(extra or {})}
    (jdir / "status.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    return st


def export_results(root: Path, job_id: str, dest: Path, ext: str = ".txt", include_deferred: bool = False) -> dict:
    """Copy a bulk job's outputs into another project's folder, one file per input named after the input, plus
    _lfo-export.json listing every item with its status, tier and cost. Deferred items are left out unless asked for
    (they failed a check and need a person); the manifest lists them either way. Never overwrites a file it did not write."""
    jdir = root / "runs" / "bulk" / job_id / "items"
    if not jdir.is_dir():
        raise FileNotFoundError(f"no bulk job {job_id!r} under runs/bulk")
    dest.mkdir(parents=True, exist_ok=True)
    manifest_path = dest / "_lfo-export.json"
    previous = {r["file"] for r in json.loads(manifest_path.read_text(encoding="utf-8")).get("items", []) if r.get("file")} if manifest_path.exists() else set()
    rows, copied, skipped = [], 0, 0
    for rec_path in sorted(jdir.glob("*.json")):
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        out = rec.get("output") or ""
        src = root / out[out.index("runs/"):] if "runs/" in out else Path(out)
        stem = Path(rec.get("input") or rec_path.stem).stem
        row = {"item": rec_path.stem, "input": rec.get("input"), "passed": bool(rec.get("passed")), "tier": rec.get("tier"), "cost": rec.get("cost"), "file": None}
        if (rec.get("passed") or include_deferred) and src.is_file():
            target = dest / f"{stem}{ext}"
            if target.exists() and target.name not in previous:
                raise FileExistsError(f"{target} exists and was not written by an earlier export; move it or choose another folder")
            target.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
            row["file"] = target.name
            copied += 1
        else:
            skipped += 1
        rows.append(row)
    manifest = {"job_id": job_id, "exported": copied, "left_out": skipped, "items": rows}
    manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return {k: manifest[k] for k in ("job_id", "exported", "left_out")}


def first_model_chooser(job: dict, root: Path, settings: Settings) -> Callable:
    """model_of(item) for model grouping: the planner's first choice for the item, planned without running anything.
    Loaded once per job; an item that cannot be planned groups with the unplannable ones at the end."""
    import os
    from .budget import Caps
    from .capability_matrix import load_matrix
    from .executor import tool_for_task_type
    from .hardware_profile import load_profile
    from .intake import difficulty_bucket, gather
    from .models import load_registry
    from .planner import apply_caps, enumerate_plans, rank
    from .rewriter import rewrite
    from .stats_store import load_snapshot_with_tables
    from .templates import load_templates, resolve
    matrix = load_matrix(config_dir(root) / "capability-matrix.yaml")
    profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    registry = load_registry(config_dir(root) / "models.yaml")
    templates = load_templates(config_dir(root) / "templates.yaml")
    stats = load_snapshot_with_tables(root)
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    tool = tool_for_task_type(job["base"]["task_type"], root, settings)

    def model_of(item: dict) -> Optional[str]:
        try:
            task = item_task(job, item)
            g = gather(task, root)
            ctx = rewrite(task, resolve(templates, task.template_id, task.task_type), g, difficulty_bucket(g, settings.get("intake.large_input_tokens")), settings)
            plans, _ = enumerate_plans(ctx, matrix, profile, registry, settings, stats, settings.get("routing.allow_testing_models"), tool=tool)
            ranked = rank(apply_caps(plans, caps, 0.0, 0.0, task.data_class.value), task.objective.primary)
            return ranked[0].model_id if ranked else None
        except (ValueError, KeyError, OSError):
            return None
    return model_of
