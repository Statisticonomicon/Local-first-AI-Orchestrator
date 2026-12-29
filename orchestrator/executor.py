"""Executor v0 (M1): run a task end to end with a plan tier chain, the sampling controller, verification, one
escalation, the control arm, and a plan_trace row (Postgres when reachable, JSONL fallback otherwise)."""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import claude_code, gpu_mode
from .budget import Caps
from .capability_matrix import load_matrix
from .cascade import AdaptiveConsistency
from .hardware_profile import load_profile
from .intake import difficulty_bucket, gather
from .models import load_registry
from . import residency
from .plan_trace import PlanTrace
from .toolrun import run_tool_batch
from .tools import ToolRow, check as tools_check, load_lock, load_tools, resolve as tool_resolve
from .planner import LOCAL_TIERS, Plan, apply_caps, enumerate_plans, plan_table_key, rank, render_explain, write_back
from .rewriter import PlanContext, rewrite
from .settings import Settings
from .stats_store import load_snapshot_with_tables, postgres_dsn, spend_so_far
from .taskspec import DataClass, TaskSpec
from .templates import load_templates, resolve
from .verifiers import Verdict, normalise, postprocess, run_verifiers
from .configdir import config_dir

KEY_ENV = {"local_only": "LFO_KEY_LOCAL_ONLY", "cloud_allowed": "LFO_KEY_CLOUD_ALLOWED", "cloud_after_approval": "LFO_KEY_CLOUD_AFTER_APPROVAL"}


@dataclass
class Attempt:
    plan: Plan
    output: str
    verdicts: list[Verdict]
    passed: bool
    latency_s: float
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    samples: int = 1


@dataclass
class RunResult:
    task: TaskSpec
    explain: str
    attempts: list[Attempt] = field(default_factory=list)
    final: Optional[Attempt] = None
    control_arm: bool = False
    table_choice: str = ""
    output_path: Optional[Path] = None
    trace_written_to: str = ""

    @property
    def passed(self) -> bool:
        return self.final is not None and self.final.passed


def _env(root: Path) -> dict:
    env = {}
    for line in (root / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k] = v.strip()
    return env


def _codex_run(*args, **kwargs):
    from . import codex_cli
    return codex_cli.run(*args, **kwargs)


# The runner for OpenAI models on the subscription route; a module attribute so tests can replace it.
CODEX_RUN: Callable = _codex_run


def gateway_call(base_url: str, key: str, model: str, system: str, user: str, max_tokens: int, temperature: float, timeout: int = 180,
                 response_format: Optional[dict] = None, wait_s: int = 0, sleep: Callable = time.sleep, reasoning_effort: Optional[str] = None) -> dict:
    """One chat completion through the gateway. When the engine is down or paused (a GPU-exclusive tool may hold the
    card: found 12 September 2026 when a host tool run paused vLLM under a running container job), a connection error or
    a 5xx is retried with backoff for up to wait_s seconds instead of failing the item at once."""
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "metadata": {"trace_name": "orchestrator-run"}}
    if temperature is not None:  # some API models refuse sampling parameters (accepts_sampling_params: false)
        body["temperature"] = temperature
    if response_format:  # R4: the engine constrains decoding to the requested shape (vLLM guided decoding via the gateway)
        body["response_format"] = response_format
    if reasoning_effort:  # the gateway maps it to Claude's output_config.effort and passes it through to OpenAI
        body["reasoning_effort"] = reasoning_effort
    req = urllib.request.Request(base_url.rstrip("/") + "/v1/chat/completions", data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    deadline = time.time() + wait_s
    delay = 5
    while True:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                d = json.loads(resp.read().decode())
            break
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or time.time() + delay > deadline:
                raise
        except urllib.error.URLError:
            if time.time() + delay > deadline:
                raise
        sleep(delay)
        delay = min(delay * 2, 60)
    u = d.get("usage") or {}
    return {"text": d["choices"][0]["message"]["content"], "tokens_in": u.get("prompt_tokens", 0), "tokens_out": u.get("completion_tokens", 0)}


def _vctx(ctx: PlanContext, settings: Settings) -> dict:
    return {"input": ctx.user_content, "title_match_min": settings.get("verification.title_match_min"),
            "dictionary_rate_min": settings.get("verification.dictionary_rate_min"), "input_paths": list(getattr(ctx, "image_paths", []) or []),
            "narration_wpm": settings.get("verification.narration_wpm")}


def tool_for_task_type(task_type: str, root: Path, settings: Settings) -> Optional[ToolRow]:
    """The routable tool the Capability Matrix names for a task type, or None (not named, not active, not pinned, drifted)."""
    row = load_matrix(config_dir(root) / "capability-matrix.yaml").task_types.get(task_type)
    if row is None or not row.tool:
        return None
    reg = load_tools(config_dir(root) / "tools.yaml")
    tool = next((t for t in reg.tools if t.id == row.tool), None)
    if tool is None:
        return None
    lock = load_lock(config_dir(root) / "tools.lock.yaml") if (config_dir(root) / "tools.lock.yaml").exists() else {}
    return tool if tools_check(tool, settings.get("tools.root"), lock)["routable"] else None


def run_tool_single(plan: Plan, ctx: PlanContext, settings: Settings, root: Path, tool: ToolRow,
                    runner: Callable = run_tool_batch, pause: Callable = residency.pause_engine, resume: Callable = residency.resume_engine,
                    engine_up: Optional[Callable] = None) -> Attempt:
    """One item through a tool. A GPU-exclusive tool pauses the local engine first and resumes it after; both durations
    count as latency and are noted, because on one card that swap is the real price of the plan."""
    project_dir, _ = tool_resolve(tool, settings.get("tools.root"))
    if project_dir is None:
        raise RuntimeError(f"tool {tool.id}: project folder not found under {settings.get('tools.root')}")
    if not ctx.image_paths:
        raise ValueError(f"tool {tool.id} needs a path input (kind image or binary); the task has none")
    up = engine_up if engine_up is not None else (lambda: residency.engine_up(residency.engine_health_url(root)))
    swap = {"pause_s": 0.0, "resume_s": 0.0}
    exclusive = tool.contract is not None and tool.contract.gpu == "exclusive"
    paused = False
    if exclusive and up():
        swap["pause_s"] = pause(root); paused = True
    try:
        pages, took = runner(tool, project_dir, ctx.image_paths, root / "runs" / "tool-work" / tool.id)
    finally:
        if paused:
            swap["resume_s"] = resume(root)
    stem = Path(ctx.image_paths[0]).stem
    text = pages.get(stem, "")
    verdicts = run_verifiers([v for v in plan.verifiers if v != "no_fences"], normalise(text), _vctx(ctx, settings))
    cost = settings.get("cost.local_gpu_hour") / 3600.0 * (took + swap["pause_s"] + swap["resume_s"])
    return Attempt(plan=plan, output=normalise(text), verdicts=verdicts, passed=all(v.passed for v in verdicts),
                   latency_s=took + swap["pause_s"] + swap["resume_s"], cost=cost, samples=1)


def _clean(ctx: PlanContext, text: str) -> str:
    """normalise (fences off) then the template's deterministic fix-ups, before any verifier sees the output."""
    return postprocess(normalise(text), getattr(ctx, "postprocess", []) or [])


def run_api_plan(plan: Plan, ctx: PlanContext, settings: Settings, env: dict, root: Path, call: Callable = gateway_call, approve_cloud: bool = False) -> Attempt:
    """C1: one call to a provider API through the gateway with the key of the task's data class (the gateway refuses a
    local_only key a cloud model), costed from the model row's list prices on the tokens actually used."""
    from .models import simulated_cost
    if ctx.task.data_class == DataClass.LOCAL_ONLY:
        raise RuntimeError("C1 requested for a local_only task; the gate should have removed it")
    if ctx.image_paths:
        raise ValueError("C1 sends text only and this task has image inputs; the planner should not have offered it")
    if plan.admission == "needs_approval" and not approve_cloud:
        raise PermissionError(f"cloud step needs approval ({plan.admission_reason}); re-run with --approve")
    key = env.get(KEY_ENV[ctx.task.data_class.value], "")
    if not key:
        raise RuntimeError(f"gateway key {KEY_ENV[ctx.task.data_class.value]} missing; run `lfo api-tier enable`")
    row = load_registry(config_dir(root) / "models.yaml").get(plan.model_id)
    t0 = time.time()
    extra = {}
    if ctx.response_format:
        extra["response_format"] = ctx.response_format
    max_tokens = ctx.max_output_tokens
    temp = 0.0 if (row is None or row.accepts_sampling_params) else None
    if plan.effort:
        from .effort import max_tokens_for, request_fields
        if plan.effort not in row.efforts:
            # the gateway would pass an unsupported level through (it lets 'none' reach GPT-6), so the row is the guard
            raise ValueError(f"plan {plan.plan_id}: effort {plan.effort} is not in the efforts of model {plan.model_id} in config/models.yaml")
        extra.update(request_fields(row.provider, plan.effort))
        max_tokens = max_tokens_for(plan.effort, ctx.max_output_tokens, settings)
        temp = None  # with reasoning on, the providers refuse sampling parameters
    import inspect
    accepted = inspect.signature(call).parameters
    kwargs = {k: v for k, v in extra.items() if k in accepted or any(p.kind == p.VAR_KEYWORD for p in accepted.values())}
    r = call(os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000"), key, plan.model_id, ctx.static_prefix, ctx.user_content, max_tokens, temp, **kwargs)
    out = _clean(ctx, r["text"])
    verdicts = run_verifiers([v for v in plan.verifiers if v != "no_fences"], out, _vctx(ctx, settings))
    cost = simulated_cost(row, r["tokens_in"], r["tokens_out"]) if row is not None and row.pricing and row.pricing.input_per_m is not None else settings.get("cost.c2_call_estimate")
    return Attempt(plan, out, verdicts, all(v.passed for v in verdicts), time.time() - t0, r["tokens_in"], r["tokens_out"], cost, 1)


def run_plan(plan: Plan, ctx: PlanContext, settings: Settings, env: dict, root: Path, task_dir: Path,
             call: Callable = gateway_call, cc_run: Callable = claude_code.run, approve_cloud: bool = False,
             tool: Optional[ToolRow] = None) -> Attempt:
    if plan.model_id.startswith("tool:"):
        if tool is None or f"tool:{tool.id}" != plan.model_id:
            raise RuntimeError(f"plan {plan.plan_id} names a tool that is not resolved for this run")
        return run_tool_single(plan, ctx, settings, root, tool)
    t0 = time.time()
    if plan.tier in LOCAL_TIERS:
        # a GPU mode (library, training) may have stopped this tier's engine: batch work waits, interactive is refused
        gpu_mode.hold_or_refuse(root, plan.tier, ctx.task.lane.value)
        key = env.get(KEY_ENV[ctx.task.data_class.value], "")
        if not key:
            raise RuntimeError(f"gateway key {KEY_ENV[ctx.task.data_class.value]} missing; run `python -m orchestrator gateway keys`")
        base = os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000")
        temp = settings.get("execution.local_temperature") if plan.k > 1 else 0.0
        vctx = _vctx(ctx, settings)
        ac = AdaptiveConsistency(k_min=2, k_max=plan.k)
        outputs, tin, tout = [], 0, 0
        for _ in range(plan.k):
            extra = {"wait_s": settings.get("execution.engine_wait_s")}
            if ctx.response_format:
                extra["response_format"] = ctx.response_format
            r = call(base, key, plan.model_id, ctx.static_prefix, ctx.user_content, ctx.max_output_tokens, temp, **extra) if call is gateway_call \
                else call(base, key, plan.model_id, ctx.static_prefix, ctx.user_content, ctx.max_output_tokens, temp)
            outputs.append(r["text"]); tin += r["tokens_in"]; tout += r["tokens_out"]
            if plan.k > 1:
                verdicts = run_verifiers([v for v in plan.verifiers if v != "no_fences"], _clean(ctx, r["text"]), vctx)
                ac.add("pass" if all(v.passed for v in verdicts) else "fail:" + ";".join(v.name for v in verdicts if not v.passed))
                if ac.should_stop():
                    break
        # pick the first output that passes every verifier; else the last one (its verdicts explain the failure)
        chosen, verdicts = _clean(ctx, outputs[-1]), run_verifiers([v for v in plan.verifiers if v != "no_fences"], _clean(ctx, outputs[-1]), vctx)
        for o in outputs:
            vs = run_verifiers([v for v in plan.verifiers if v != "no_fences"], _clean(ctx, o), vctx)
            if all(v.passed for v in vs):
                chosen, verdicts = _clean(ctx, o), vs
                break
        lat = time.time() - t0
        cost = settings.get("cost.local_gpu_hour") / 3600.0 * lat
        return Attempt(plan, chosen, verdicts, all(v.passed for v in verdicts), lat, tin, tout, cost, len(outputs))
    from .scheduler import cloud_lease
    if plan.tier == "C1":
        with cloud_lease("C1"):
            return run_api_plan(plan, ctx, settings, env, root, call=call, approve_cloud=approve_cloud)
    # C2: Claude Code on the subscription; data class must permit it and the caller must have approved the spend
    if ctx.task.data_class == DataClass.LOCAL_ONLY:
        raise RuntimeError("C2 requested for a local_only task; the gate should have removed it")
    if plan.admission == "needs_approval" and not approve_cloud:
        raise PermissionError(f"cloud step needs approval ({plan.admission_reason}); re-run with --approve")
    prompt = ctx.static_prefix + "\n" + ctx.user_content
    reg_path = config_dir(root) / "models.yaml"
    row_m = load_registry(reg_path).get(plan.model_id) if reg_path.exists() else None
    model_arg = row_m.base_model if row_m is not None else None  # the plan's model is the one that runs, never the CLI's default
    bare = {"api_key": env.get("ANTHROPIC_API_KEY")} if settings.get("execution.c2_bare_with_api_key") and env.get("ANTHROPIC_API_KEY") else {}
    if row_m is not None and row_m.provider == "codex_cli":
        # OpenAI on the ChatGPT subscription through `codex exec`; the same data-class gate, approval and lease as Claude Code
        cc_run, bare = CODEX_RUN, {}
    lease = cloud_lease("C2")
    lease.__enter__()
    try:
        return _run_c2(plan, ctx, settings, task_dir, cc_run, prompt, model_arg, bare, t0)
    finally:
        lease.__exit__(None, None, None)


def _run_c2(plan, ctx, settings, task_dir, cc_run, prompt, model_arg, bare, t0) -> Attempt:
    from .effort import request_fields
    fields = request_fields("codex_cli" if cc_run is CODEX_RUN else "claude_code", plan.effort)
    if fields.get("ultracode"):
        # max effort plus the keyword that lets the session orchestrate subagents; it needs turns, time and the tools to do it.
        # Untested live as of 13 September 2026: the first real use should be a small critical task, watched.
        dirs = sorted({str(Path(p).resolve().parent) for p in ctx.image_paths})
        tools = ["--allowedTools", "Workflow,Agent,Read,Grep,Glob"] + (["--add-dir", *dirs] if dirs else [])
        res = cc_run(fields["prompt_prefix"] + prompt, cwd=task_dir, model=model_arg, effort=fields["cli_effort"], max_turns=settings.get("execution.ultracode_max_turns"),
                     timeout_s=settings.get("execution.ultracode_timeout_s"), extra_args=tools, **bare)
    elif ctx.image_paths and cc_run is CODEX_RUN:  # Codex attaches images to the prompt itself
        res = cc_run(prompt, cwd=task_dir, model=model_arg, effort=fields.get("cli_effort"), extra_args=[f"--image={Path(p).resolve()}" for p in ctx.image_paths])
    elif ctx.image_paths:  # the image lives outside the task folder: allow Read there, and the turns a read-then-answer needs
        dirs = sorted({str(Path(p).resolve().parent) for p in ctx.image_paths})
        res = cc_run(prompt, cwd=task_dir, model=model_arg, effort=fields.get("cli_effort"), max_turns=3, extra_args=["--allowedTools", "Read", "--add-dir", *dirs], **bare)
    else:
        res = cc_run(prompt, cwd=task_dir, model=model_arg, effort=fields.get("cli_effort"), max_turns=1, **bare)
    vctx = _vctx(ctx, settings)
    verdicts = run_verifiers([v for v in plan.verifiers if v != "no_fences"], _clean(ctx, res.text), vctx)
    lat = time.time() - t0
    cost = float(res.total_cost_usd_reported or settings.get("cost.c2_call_estimate"))
    return Attempt(plan, _clean(ctx, res.text), verdicts, all(v.passed for v in verdicts), lat, res.input_tokens + res.cache_creation_input_tokens + res.cache_read_input_tokens, res.output_tokens, cost, 1)


def run_task_decomposed(task: TaskSpec, dec, root: Path, settings: Settings, approve_cloud: bool = False, rng: Optional[random.Random] = None,
                        call: Callable = gateway_call, cc_run: Callable = claude_code.run, force: bool = False) -> RunResult:
    """BR-02: run the task as its parts. Code parts are free and local; each model part goes through run_task itself
    (plan, verify, resample, escalate) with decompose=False so it cannot recurse. The envelope lists the parts."""
    from .decompose import run_decomposed

    task_dir = root / "runs" / task.task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    parts, last, final_text = run_decomposed(
        task, dec, root,
        run_model=lambda t: run_task(t, root, settings, approve_cloud=approve_cloud, rng=rng, call=call, cc_run=cc_run, force=force),
        gather_text=lambda t: gather(t, root).content)
    explain = [f"EXPLAIN task {task.task_id} ({task.task_type}, decomposed into {len(parts)} parts)"]
    for p in parts:
        explain.append(f"  part {p.id} [{p.kind}] on {p.tier}: {'PASS' if p.passed else 'FAIL'} in {p.latency_s}s, cost {p.cost:.5f}" + (f"; {p.info.get('heading')!r}" if p.info.get("heading") else "") + (" (no section found: whole text)" if p.info.get("selected") is False else ""))
    if last is not None:
        explain.append("  --- last model part ---")
        explain.append(last.explain)
    result = RunResult(task=task, explain="\n".join(explain))
    if last is not None:
        result.attempts = list(last.attempts)
        result.final = last.final
        result.control_arm = last.control_arm
    (task_dir / "output.txt").write_text(final_text, encoding="utf-8")
    (task_dir / "explain.txt").write_text(result.explain + "\n", encoding="utf-8")
    result.output_path = task_dir / "output.txt"
    total_cost = sum(p.cost for p in parts)
    status = "done" if result.passed else ("deferred_for_review" if final_text.strip() else "failed")
    envelope = {"interface_version": 0, "task_id": task.task_id, "status": status, "input_truncated": None,
                "outputs": [{"kind": "file", "path": f"runs/{task.task_id}/output.txt"}],
                "explain": {"text": result.explain, "chosen_plan": f"decomposed:{task.task_type}", "tier": parts[-1].tier if parts else None,
                            "model_id": result.final.plan.model_id if result.final else None, "attempts": sum(p.info.get("attempts", 1) for p in parts)},
                "parts": [{"id": p.id, "kind": p.kind, "tier": p.tier, "cost": p.cost, "latency_s": p.latency_s, "passed": p.passed, "info": p.info} for p in parts],
                "cost": {"simulated": bool(settings.get("budget.simulate_cloud_costs")), "currency": settings.get("budget.currency"), "amount": total_cost,
                         "tokens_in": sum(a.tokens_in for a in result.attempts), "tokens_out": sum(a.tokens_out for a in result.attempts)},
                "verification": {"passed": result.passed, "verifiers": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in (result.final.verdicts if result.final else [])]},
                "control_arm": result.control_arm, "trace": last.trace_written_to if last is not None else ""}
    (task_dir / "result.json").write_text(json.dumps(envelope, indent=1), encoding="utf-8")
    result.trace_written_to = envelope["trace"]
    return result


def run_task(task: TaskSpec, root: Path, settings: Settings, approve_cloud: bool = False, rng: Optional[random.Random] = None,
             call: Callable = gateway_call, cc_run: Callable = claude_code.run, spent_today: Optional[float] = None, spent_month: Optional[float] = None,
             force: bool = False) -> RunResult:
    rng = rng or random.Random()
    task.check_supported()
    from .intake import missing_inputs
    missing = missing_inputs(task, root)
    if missing:  # before decomposition too: its code parts read the same inputs
        raise ValueError(f"input not found: {', '.join(missing)} (the control-plane container sees only this project and "
                         "tools.root; for a file elsewhere run on the host with LFO_ON_HOST=1)")
    if task.overrides.decompose is not False:
        from .decompose import load_decompositions
        dec = load_decompositions(config_dir(root) / "decompositions.yaml").get(task.task_type)
        if dec is not None:
            return run_task_decomposed(task, dec, root, settings, approve_cloud=approve_cloud, rng=rng, call=call, cc_run=cc_run, force=force)
    from .breaker import read_state
    br = read_state(root)
    if br.get("tripped") and not force:
        raise RuntimeError(f"breaker is open: {br.get('reason')}; fix the cause, then `lfo breaker reset` (or pass force)")
    matrix = load_matrix(config_dir(root) / "capability-matrix.yaml")
    profile = load_profile(config_dir(root) / "hardware-profiles" / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml")
    registry = load_registry(config_dir(root) / "models.yaml")
    templates = load_templates(config_dir(root) / "templates.yaml")
    stats = load_snapshot_with_tables(root)
    template = resolve(templates, task.template_id, task.task_type)
    st = gather(task, root)
    bucket = difficulty_bucket(st, settings.get("intake.large_input_tokens"))
    ctx = rewrite(task, template, st, bucket, settings)
    tool = tool_for_task_type(task.task_type, root, settings)
    from .learn import Predictor
    predictor = Predictor(root / "runs" / "learn") if (root / "runs" / "learn" / "benchmark.json").exists() else None
    plans, reasons = enumerate_plans(ctx, matrix, profile, registry, settings, stats, settings.get("routing.allow_testing_models"), tool=tool, predictor=predictor)
    caps = Caps(settings.get("budget.per_task_gbp"), settings.get("budget.per_day_gbp"), settings.get("budget.per_month_gbp"), settings.get("budget.approval_threshold_gbp"))
    env = _env(root)
    if spent_today is None or spent_month is None:  # charge this run against the real ledger (found missing 12 September 2026: bulk runs never fed the caps)
        d, m = spend_so_far(root, env)
        spent_today, spent_month = d if spent_today is None else spent_today, m if spent_month is None else spent_month
    all_plans = list(plans)
    plans = apply_caps(plans, caps, spent_today, spent_month, task.data_class.value)
    ranked = rank(plans, task.objective.primary)
    result = RunResult(task=task, explain=render_explain(ctx, ranked, reasons))
    if not ranked:
        # every plan was refused by the budget caps (or none existed): say so in the explanation and the envelope, so a
        # bulk job's refused items are visible and resumable, not blank (found 12 September 2026: six items vanished)
        refused = [p for p in all_plans if p.admission not in ("allow", "needs_approval")]
        why = "; ".join(sorted({f"{p.plan_id}: {p.admission} ({p.admission_reason})" for p in refused})) or "no plan for this task on this machine"
        result.explain += "\n  NOT RUN: " + why
        task_dir = root / "runs" / task.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "explain.txt").write_text(result.explain + "\n", encoding="utf-8")
        (task_dir / "result.json").write_text(json.dumps({"interface_version": 0, "task_id": task.task_id, "status": "deferred_budget" if refused else "failed",
                                                          "reason": why, "outputs": [], "explain": {"text": result.explain, "chosen_plan": None, "tier": None, "model_id": None, "attempts": 0},
                                                          "cost": {"simulated": bool(settings.get("budget.simulate_cloud_costs")), "currency": settings.get("budget.currency"), "amount": 0.0, "tokens_in": 0, "tokens_out": 0},
                                                          "verification": {"passed": False, "verifiers": []}, "control_arm": False, "trace": ""}, indent=1), encoding="utf-8")
        return result
    table_choice = ranked[0].plan_id
    order = list(ranked)
    if rng.random() < settings.get("routing.control_arm_fraction") and len(ranked) > 1:
        pick = rng.choice(ranked[1:])
        order = [pick] + [p for p in ranked if p is not pick]
        result.control_arm = True
    result.table_choice = table_choice
    task_dir = root / "runs" / task.task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    env.setdefault("LFO_GATEWAY_URL", os.environ.get("LFO_GATEWAY_URL", ""))
    max_esc = settings.get("routing.max_escalations_per_item")
    max_model_steps = settings.get("routing.max_model_steps_per_tier")
    tried_tiers: list[str] = []
    resampled = False
    model_steps: dict[str, int] = {}
    for plan in order:
        if tried_tiers and plan.tier in tried_tiers:
            last = result.attempts[-1]
            if (plan.model_id, plan.effort) == (last.plan.model_id, last.plan.effort):
                # one resample per item: a plan on the same tier with more samples may follow a single-sample failure
                if resampled or plan.tier != last.plan.tier or plan.k <= last.plan.k or last.passed:
                    continue
                resampled = True
            else:
                # the next model or effort level on the same tier, cheapest first (Haiku, Sonnet, Opus, Fable; a higher effort
                # counts as a step too), before leaving the tier
                if last.passed or plan.tier != last.plan.tier or model_steps.get(plan.tier, 0) >= max_model_steps \
                        or (plan.model_id, plan.effort) in {(a.plan.model_id, a.plan.effort) for a in result.attempts}:
                    continue
                model_steps[plan.tier] = model_steps.get(plan.tier, 0) + 1
        elif len(tried_tiers) > max_esc:
            break
        try:
            attempt = run_plan(plan, ctx, settings, env, root, task_dir, call=call, cc_run=cc_run, approve_cloud=approve_cloud, tool=tool)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                from .breaker import write_state
                write_state(root, True, f"provider refused with 429 (rate or spend cap) on {plan.plan_id}")
            raise
        except claude_code.ProviderLimit as exc:
            from .breaker import write_state
            write_state(root, True, f"subscription limit on {plan.plan_id}: {exc}")
            raise
        result.attempts.append(attempt)
        if plan.tier not in tried_tiers:
            tried_tiers.append(plan.tier)
        if attempt.passed:
            result.final = attempt
            break
        result.final = attempt
    (task_dir / "output.txt").write_text(result.final.output if result.final else "", encoding="utf-8")
    (task_dir / "explain.txt").write_text(result.explain, encoding="utf-8")
    result.output_path = task_dir / "output.txt"
    trace = PlanTrace(task_id=task.task_id, task_type=task.task_type, template_id=task.template_id, data_class=task.data_class.value,
                      objective_primary=task.objective.primary.value, difficulty_bucket=bucket, plan_id=result.final.plan.plan_id if result.final else "none",
                      chain=[p.tier for p in order], arm_taken=result.final.plan.tier if result.final else "none", arm_table_choice=table_choice.split(":")[0],
                      control_arm=result.control_arm, rules_fired=ctx.rules_fired, est_cost=order[0].est_cost, act_cost=sum(a.cost for a in result.attempts),
                      est_latency_s=order[0].est_latency_s, act_latency_s=sum(a.latency_s for a in result.attempts),
                      act_output_tokens=sum(a.tokens_out for a in result.attempts), act_input_tokens=sum(a.tokens_in for a in result.attempts),
                      verifier_outcome="pass" if result.passed else "fail", escalations=max(0, len(tried_tiers) - 1),
                      version_vector={"template": task.template_id, "model": result.final.plan.model_id if result.final else "",
                                      "input_est_tokens": str((len(ctx.static_prefix) + len(ctx.user_content)) // 4)})
    result.trace_written_to = write_trace(root, env, trace)
    if result.passed:
        write_back(root / "config" / "plan-table.json", plan_table_key(ctx), result.final.plan, True)
    # deferred_for_review: an output exists but did not pass; a person decides (the audit shows these first)
    status = "done" if result.passed else ("deferred_for_review" if result.final and result.final.output.strip() else "failed")
    envelope = {"interface_version": 0, "task_id": task.task_id, "status": status, "input_truncated": ctx.truncated,
                "first_plan": result.attempts[0].plan.plan_id if result.attempts else None,
                "outputs": [{"kind": "file", "path": str(Path(result.output_path).resolve().relative_to(root.resolve())) if result.output_path else None}],
                "explain": {"text": result.explain, "chosen_plan": result.final.plan.plan_id if result.final else None,
                            "tier": result.final.plan.tier if result.final else None, "model_id": result.final.plan.model_id if result.final else None,
                            "attempts": len(result.attempts)},
                "cost": {"simulated": bool(settings.get("budget.simulate_cloud_costs")), "currency": settings.get("budget.currency"),
                         "amount": sum(a.cost for a in result.attempts), "tokens_in": sum(a.tokens_in for a in result.attempts), "tokens_out": sum(a.tokens_out for a in result.attempts)},
                "verification": {"passed": result.passed, "verifiers": [{"name": v.name, "passed": v.passed, "reason": v.reason} for v in (result.final.verdicts if result.final else [])]},
                "control_arm": result.control_arm, "trace": result.trace_written_to}
    (task_dir / "result.json").write_text(json.dumps(envelope, indent=1), encoding="utf-8")
    return result


def write_trace(root: Path, env: dict, trace: PlanTrace) -> str:
    """Postgres when reachable on the host (published port), else the JSONL fallback; the nightly refresh reads either."""
    try:
        import psycopg

        dsn = postgres_dsn(env)
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            from .plan_trace import write

            write(conn, trace)
            return "postgres"
    except Exception:  # noqa: BLE001 - any failure to reach the database falls back to the file, and says so
        p = root / "runs" / "plan_trace.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(trace.model_dump(mode="json")) + "\n")
        return str(p)
