"""Prefect flows (M1): a task runs as a flow with the approval gate, lane and GPU-lease limits, and suspend/resume.

Shape: plan first (no model calls), then if the chosen plan needs approval, suspend for typed input (the process is
released, the run survives a restart, as the spike proved), then execute under the lane and lease concurrency limits.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Optional

from prefect import flow, get_run_logger, task
from prefect.concurrency.sync import concurrency
from prefect.flow_runs import suspend_flow_run
from prefect.input import RunInput

from .executor import run_task
from .settings import Settings
from .taskspec import TaskSpec
from .configdir import config_dir

ROOT = Path(os.environ.get("LFO_ROOT", Path(__file__).resolve().parent.parent))


class Approval(RunInput):
    approved: bool
    note: str = ""


def lease_names(task: TaskSpec, root: Path) -> list[str]:
    """Concurrency limits a run must hold: its lane, and the GPU lease of the lane's cards on this profile."""
    from .hardware_profile import load_profile

    profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    names = [f"lane-{task.lane.value}"]
    gpus = profile.lanes.get(task.lane.value) or []
    if gpus:
        names.append("gpu-" + "-".join(str(g) for g in gpus))
    return names


def needs_approval(task: TaskSpec, root: Path, settings: Settings) -> Optional[str]:
    """Plan only (no execution) and report the reason if the chosen plan needs approval, else None."""
    from .planner import apply_caps, enumerate_plans, rank
    from .budget import Caps
    from .capability_matrix import load_matrix
    from .hardware_profile import load_profile
    from .intake import difficulty_bucket, gather
    from .models import load_registry
    from .rewriter import rewrite
    from .stats_store import load_snapshot_with_tables
    from .templates import load_templates, resolve

    matrix = load_matrix(config_dir(root) / "capability-matrix.yaml")
    profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    registry = load_registry(config_dir(root) / "models.yaml")
    template = resolve(load_templates(config_dir(root) / "templates.yaml"), task.template_id, task.task_type)
    st = gather(task, root)
    ctx = rewrite(task, template, st, difficulty_bucket(st, settings.get("intake.large_input_tokens")), settings)
    from .executor import tool_for_task_type
    plans, _ = enumerate_plans(ctx, matrix, profile, registry, settings, load_snapshot_with_tables(root), settings.get("routing.allow_testing_models"),
                               tool=tool_for_task_type(task.task_type, root, settings))
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    ranked = rank(apply_caps(plans, caps, 0.0, 0.0, task.data_class.value), task.objective.primary)
    # any step that would need approval pauses the run before it starts, not half-way through at an escalation
    pending = [p for p in ranked if p.admission == "needs_approval"]
    if pending:
        return f"{pending[0].plan_id}: {pending[0].admission_reason}"
    return None


@task(name="execute")
def execute(task_dict: dict, approve_cloud: bool) -> dict:
    task = TaskSpec.model_validate(task_dict)
    settings = Settings.load(config_dir(ROOT) / "settings.yaml")
    res = run_task(task, ROOT, settings, approve_cloud=approve_cloud)
    return {"passed": res.passed, "tier": res.final.plan.tier if res.final else None, "plan": res.final.plan.plan_id if res.final else None,
            "attempts": len(res.attempts), "cost": sum(a.cost for a in res.attempts), "output": str(res.output_path), "trace": res.trace_written_to, "explain": res.explain}


@flow(name="orchestrate", log_prints=True)
def orchestrate(taskspec: dict) -> dict:
    """Run one TaskSpec as a flow: plan, approval gate, execute under lane and lease limits."""
    logger = get_run_logger()
    task = TaskSpec.model_validate(taskspec)
    settings = Settings.load(config_dir(ROOT) / "settings.yaml")
    approve = False
    reason = needs_approval(task, ROOT, settings)
    if reason:
        logger.info("cloud step needs approval: %s; suspending", reason)
        decision = suspend_flow_run(wait_for_input=Approval, timeout=7 * 24 * 3600)
        if not decision.approved:
            logger.info("rejected: %s", decision.note)
            return {"passed": False, "rejected": True, "note": decision.note}
        approve = True
    names = lease_names(task, ROOT)
    logger.info("holding %s", ", ".join(names))
    with concurrency(names, occupy=1):
        result = execute(task.model_dump(mode="json"), approve)
    logger.info("result: %s on %s, attempts %s, cost %.4f", "verified" if result["passed"] else "NOT verified", result["tier"], result["attempts"], result["cost"])
    return result


async def ensure_limits(limits: dict[str, int]) -> list[str]:
    """Create or update global concurrency limits (idempotent)."""
    from prefect.client.orchestration import get_client

    out = []
    async with get_client() as client:
        existing = {l.name: l for l in await client.read_global_concurrency_limits(limit=200)}
        for name, limit in limits.items():
            if name in existing:
                if existing[name].limit != limit:
                    await client.update_global_concurrency_limit(name=name, concurrency_limit=__import__("prefect.client.schemas.actions", fromlist=["GlobalConcurrencyLimitUpdate"]).GlobalConcurrencyLimitUpdate(limit=limit))
                    out.append(f"updated {name}={limit}")
                else:
                    out.append(f"ok {name}={limit}")
            else:
                await client.create_global_concurrency_limit(concurrency_limit=__import__("prefect.client.schemas.actions", fromlist=["GlobalConcurrencyLimitCreate"]).GlobalConcurrencyLimitCreate(name=name, limit=limit))
                out.append(f"created {name}={limit}")
    return out


def limits_for_profile(root: Path, settings: Settings) -> dict[str, int]:
    from datetime import datetime
    from .hardware_profile import load_profile
    from .scheduler import current_mode, lane_limits

    profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    mode = current_mode(datetime.now(), settings.get("scheduler.day_start"), settings.get("scheduler.day_end"))
    return lane_limits(mode, profile, settings)


@flow(name="bulk-orchestrate", log_prints=True)
def bulk_orchestrate(job: dict, max_items: Optional[int] = None) -> dict:
    """Run a bulk job item by item under the batch lane, checkpointing each item; by day, throttle or hold per settings."""
    import time as _time
    from datetime import datetime
    from .bulk import run_bulk, tool_for_job
    from .scheduler import current_mode

    logger = get_run_logger()
    from .configdir import snapshot_for_job
    snap = snapshot_for_job(ROOT, job["job_id"])  # code and config fixed for this job's lifetime; resubmit to change them
    logger.info("configuration snapshot for this job: %s", snap)
    settings = Settings.load(config_dir(ROOT) / "settings.yaml")

    def before_item(n, item):
        if settings.get("scheduler.batch_in_day") == "hold":
            while current_mode(datetime.now(), settings.get("scheduler.day_start"), settings.get("scheduler.day_end")) == "day":
                logger.info("day mode and batch_in_day=hold: waiting for night before item %s", item.get("id"))
                _time.sleep(60)

    def run_one(task: TaskSpec):
        with concurrency(["lane-batch"] + lease_names(task, ROOT)[1:], occupy=1):
            return run_task(task, ROOT, settings)

    from .bulk import first_model_chooser
    tool = tool_for_job(job, ROOT, settings)
    grouping = {"model_of": first_model_chooser(job, ROOT, settings)} if settings.get("scheduler.group_by_model") and tool is None else {}
    st = run_bulk(job, ROOT, settings, run_one, version=job.get("version", "v0"), max_items=max_items, before_item=before_item, tool=tool, **grouping)
    logger.info("bulk %s: done %s, skipped %s, failed %s of %s", st["job_id"], st["done"], st["skipped_cached"], st["failed"], st["total"])
    return st


def deploy(root: Path) -> str:
    """Register the orchestrate flow as a deployment on the 'local' process pool, with the project directory as its
    source so the worker runs it from there (run inside the control plane, where the project is at /app)."""
    from prefect import flow as flow_decorator  # noqa: F401 - keeps the import explicit for readers

    source_flow = orchestrate.from_source(source=str(root), entrypoint="orchestrator/flows.py:orchestrate")
    ident = source_flow.deploy(name="default", work_pool_name="local", tags=["lfo"], build=False, push=False, print_next_steps=False)
    bulk_flow = bulk_orchestrate.from_source(source=str(root), entrypoint="orchestrator/flows.py:bulk_orchestrate")
    bulk_flow.deploy(name="default", work_pool_name="local", tags=["lfo", "bulk"], build=False, push=False, print_next_steps=False)
    return str(ident)


def setup(root: Path, settings: Settings) -> list[str]:
    lines = asyncio.run(ensure_limits(limits_for_profile(root, settings)))
    lines.append("deployment orchestrate/default " + deploy(root))
    return lines
