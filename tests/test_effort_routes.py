"""Effort levels, the two routes per provider (API and subscription CLI), ultracode, and the Codex adapter."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator import effort
from orchestrator.capability_matrix import load_matrix
from orchestrator.hardware_profile import load_profile
from orchestrator.models import ModelRow, load_registry
from orchestrator.settings import Settings
from orchestrator.taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent
BASE = {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x words here"}],
        "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}}


def test_scale_aliases_resolution_and_bands():
    assert effort.normalise("instant") == "none" and effort.normalise("Extra High") == "xhigh" and effort.normalise(None) is None
    with pytest.raises(ValueError):
        effort.normalise("turbo")
    assert effort.resolve("instant", ["low", "medium", "high"]) == "low"  # GPT-6 has no 'none': the nearest level above
    assert effort.resolve("max", ["low", "medium"]) == "medium"  # above the model's top: its highest
    assert effort.resolve("high", []) is None  # Haiku: no effort control at all
    assert effort.band("medium", "high", ["low", "medium", "high", "xhigh"]) == ["medium", "high"]
    assert effort.band("medium", "high", []) == [None]
    with pytest.raises(ValueError):
        effort.band("max", "low", ["low", "max"])


def test_request_fields_per_provider_and_refusals():
    assert effort.request_fields("anthropic", "xhigh") == {"reasoning_effort": "xhigh"}
    assert effort.request_fields("codex_cli", "none") == {"cli_effort": "none"}
    assert effort.request_fields("claude_code", "ultracode") == {"cli_effort": "max", "prompt_prefix": "ultracode\n\n", "ultracode": True}
    with pytest.raises(ValueError):
        effort.request_fields("openai", "ultracode")
    with pytest.raises(ValueError):
        effort.request_fields("claude_code", "none")


def test_model_rows_reject_impossible_effort_lists():
    with pytest.raises(ValueError, match="ultracode"):
        ModelRow(id="x", provider="anthropic", base_model="m", tiers=["C1"], efforts=["high", "ultracode"])
    with pytest.raises(ValueError, match="effort_default"):
        ModelRow(id="y", provider="openai", base_model="m", tiers=["C1"], efforts=["low"], effort_default="high")
    reg = load_registry(ROOT / "config" / "models.yaml")
    assert "none" not in reg.get("openai-gpt-6-astra").efforts and reg.get("anthropic-haiku-4-5").efforts == []


def _plan(task_fields: dict, active=("anthropic",), settings: dict = None, matrix_edit=None):
    """Plans with the given providers switched on in memory (config files untouched)."""
    from orchestrator.intake import gather
    from orchestrator.planner import enumerate_plans, rank
    from orchestrator.rewriter import rewrite
    from orchestrator.templates import load_templates, resolve
    reg = load_registry(ROOT / "config" / "models.yaml")
    for m in reg.models:
        if m.provider in active:
            m.status = "active"
    prof = load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml")
    if {"anthropic", "openai"} & set(active):
        prof.tier_bindings["C1"].status = "active"
    matrix = load_matrix(ROOT / "config" / "capability-matrix.yaml")
    if matrix_edit:
        matrix_edit(matrix)
    from orchestrator.settings import BY_KEY
    s = Settings.load(None, environ={BY_KEY[k].env_name(): v for k, v in (settings or {}).items()})
    task = TaskSpec.model_validate({**BASE, **task_fields})
    ctx = rewrite(task, resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type), gather(task, ROOT), "small", s)
    plans, reasons = enumerate_plans(ctx, matrix, prof, reg, s, {}, False)
    return rank(plans, task.objective.primary), reasons


def test_api_and_cli_routes_both_ranked_with_effort_bands():
    ranked, _ = _plan({"overrides": {"tier": "cloud"}})
    ids = [p.plan_id for p in ranked if p.tier in ("C1", "C2")]
    assert "C1:anthropic-haiku-4-5:k1" in ids and "C1:anthropic-sonnet-5:medium:k1" in ids and "C1:anthropic-sonnet-5:high:k1" in ids
    assert "C2:claude-code-sonnet:medium:k1" in ids and not any(":xhigh:" in i or ":max:" in i or "ultracode" in i for i in ids)
    by = {p.plan_id: p for p in ranked}
    assert by["C1:anthropic-sonnet-5:high:k1"].est_cost > by["C1:anthropic-sonnet-5:medium:k1"].est_cost  # thinking is billed as output
    assert ranked[0].plan_id.startswith("C1:anthropic-haiku")  # a bare prompt on the API is cheaper than an agent call


def test_route_settings_remove_one_route():
    ranked, reasons = _plan({"overrides": {"tier": "cloud"}}, settings={"routing.claude_route": "cli"})
    assert not any(p.model_id.startswith("anthropic-") for p in ranked) and any("claude_route cli" in r for r in reasons)
    ranked, reasons = _plan({"overrides": {"tier": "cloud"}}, settings={"routing.claude_route": "api"})
    assert not any(p.model_id.startswith("claude-code-") for p in ranked) and any("claude_route api" in r for r in reasons)
    ranked, _ = _plan({"overrides": {"tier": "cloud"}}, active=("anthropic", "openai", "codex_cli"), settings={"routing.openai_route": "cli"})
    models = {p.model_id for p in ranked}
    assert "codex-gpt-5-6-luna" in models and not any(m.startswith("openai-") for m in models)


def test_ultracode_only_for_critical_tasks_of_an_opted_in_type_or_when_pinned():
    def opt_in(matrix):
        matrix.task_types["newsletter_summary"].effort_top = "ultracode"
    ranked, reasons = _plan({"overrides": {"tier": "cloud"}}, matrix_edit=opt_in)
    assert not any(p.effort == "ultracode" for p in ranked) and any("this one is useful" in r for r in reasons)
    ranked, _ = _plan({"overrides": {"tier": "cloud"}, "value_class": "critical", "objective": {"primary": "max_accuracy"}}, matrix_edit=opt_in)
    ultra = [p for p in ranked if p.effort == "ultracode"]
    assert ultra and all(p.tier == "C2" and p.model_id.startswith("claude-code-") and p.model_id != "claude-code-haiku" for p in ultra)
    maxp = {p.model_id: p for p in ranked if p.effort == "max" and p.tier == "C2"}
    assert ultra[0].est_cost == pytest.approx(maxp[ultra[0].model_id].est_cost * 40)
    ranked, _ = _plan({"overrides": {"tier": "cloud", "effort": "ultracode"}})
    assert {p.effort for p in ranked if p.model_id == "claude-code-opus"} == {"ultracode"}
    assert {p.effort for p in ranked if p.model_id == "anthropic-opus-5"} == {"max"}  # the API cannot run ultracode: its highest level
    assert {p.effort for p in ranked if p.model_id == "anthropic-haiku-4-5"} == {None}


def test_tags_set_effort():
    from orchestrator.tags import taskspec_from_text
    t = taskspec_from_text("design the storage layer #cloud #ultracode")
    assert t.overrides.effort == "ultracode" and t.data_class.value == "cloud_allowed"
    assert taskspec_from_text("quick answer #instant").overrides.effort == "none"
    assert taskspec_from_text("plain text").overrides.effort is None


@pytest.fixture()
def root(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_CLOUD_ALLOWED=sk-cloud\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1"); monkeypatch.setenv("LFO_KEY_CLOUD_ALLOWED", "sk-cloud")
    return tmp_path


def _ctx(root, task):
    from orchestrator.intake import gather
    from orchestrator.rewriter import rewrite
    from orchestrator.templates import load_templates, resolve
    return rewrite(task, resolve(load_templates(root / "config" / "templates.yaml"), task.template_id, task.task_type), gather(task, root), "small", Settings.load(None, environ={}))


def test_api_call_sends_effort_large_max_tokens_no_temperature_and_refuses_unlisted_levels(root):
    from orchestrator.executor import run_api_plan
    from orchestrator.planner import Plan
    task = TaskSpec.model_validate(BASE)
    ctx, s = _ctx(root, task), Settings.load(None, environ={})
    got = {}
    def fake(base, key, model, system, user, max_tokens, temperature, reasoning_effort=None, **kw):
        got.update(model=model, max_tokens=max_tokens, temperature=temperature, effort=reasoning_effort)
        return {"text": "{}", "tokens_in": 100, "tokens_out": 3000}
    mk = lambda mid, lv: Plan(plan_id=f"C1:{mid}:{lv}:k1", tier="C1", model_id=mid, k=1, verifiers=[], effort=lv, est_cost=0.01, est_latency_s=1, quality_mean=0.9, quality_lower=0.8)
    a = run_api_plan(mk("anthropic-sonnet-5", "high"), ctx, s, {"LFO_KEY_CLOUD_ALLOWED": "sk-cloud"}, root, call=fake)
    assert got == {"model": "anthropic-sonnet-5", "max_tokens": 16000, "temperature": None, "effort": "high"}
    assert a.cost == pytest.approx(100 / 1e6 * 2 + 3000 / 1e6 * 10)
    run_api_plan(mk("openai-gpt-5-6-sol", "xhigh"), ctx, s, {"LFO_KEY_CLOUD_ALLOWED": "sk-cloud"}, root, call=fake)
    assert got["max_tokens"] == 64000 and got["effort"] == "xhigh"
    with pytest.raises(ValueError, match="not in the efforts"):
        run_api_plan(mk("openai-gpt-6-astra", "none"), ctx, s, {"LFO_KEY_CLOUD_ALLOWED": "sk-cloud"}, root, call=fake)


def test_ultracode_run_gets_keyword_max_effort_turns_and_tools(root):
    from orchestrator.executor import _run_c2
    from orchestrator.planner import Plan
    task = TaskSpec.model_validate({**BASE, "value_class": "critical", "objective": {"primary": "max_accuracy"}})
    ctx, s = _ctx(root, task), Settings.load(None, environ={})
    seen = {}
    def fake_cc(prompt, cwd, model=None, effort=None, max_turns=1, timeout_s=600, extra_args=None, **kw):
        seen.update(prompt=prompt, effort=effort, max_turns=max_turns, timeout_s=timeout_s, extra=extra_args)
        return SimpleNamespace(text="{}", input_tokens=1, output_tokens=1, cache_creation_input_tokens=0, cache_read_input_tokens=0, total_cost_usd_reported=2.0)
    plan = Plan(plan_id="C2:claude-code-opus:ultracode:k1", tier="C2", model_id="claude-code-opus", k=1, verifiers=[], effort="ultracode", est_cost=14, est_latency_s=1, quality_mean=0.9, quality_lower=0.8)
    _run_c2(plan, ctx, s, root, fake_cc, "PROMPT", "claude-opus-5", {}, 0.0)
    assert seen["prompt"].startswith("ultracode\n\nPROMPT") and seen["effort"] == "max" and seen["max_turns"] == 60 and seen["timeout_s"] == 3600
    assert "Workflow" in seen["extra"][seen["extra"].index("--allowedTools") + 1]


def test_codex_events_parse_and_failures_raise():
    from orchestrator import codex_cli
    from orchestrator.claude_code import ProviderLimit
    out = "\n".join(json.dumps(e) for e in [
        {"type": "thread.started", "thread_id": "t"}, {"type": "error", "message": "Reconnecting... 1/5"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "first"}},
        {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "final answer"}},
        {"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 40}}])
    r = codex_cli.parse_events(out)
    assert r.text == "final answer" and r.input_tokens == 200 and r.cache_read_input_tokens == 1000 and r.output_tokens == 40
    assert codex_cli.parse_events(json.dumps({"type": "turn.completed", "usage": {}}), last_message_text="from -o").text == "from -o"
    with pytest.raises(RuntimeError, match="401"):
        codex_cli.parse_events(json.dumps({"type": "turn.failed", "error": {"message": "unexpected status 401 Unauthorized"}}))
    with pytest.raises(ProviderLimit):
        codex_cli.parse_events(json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again later."}}))
    with pytest.raises(RuntimeError, match="no JSON events"):
        codex_cli.parse_events("plain text\n")
    args = codex_cli.build_args("gpt-5.6-luna", "none", Path("/w"), Path("/w/last.txt"))
    assert args[:2] == ["codex", "exec"] and args[-1] == "-" and "read-only" in args
    assert args[args.index("-m") + 1] == "gpt-5.6-luna" and 'model_reasoning_effort="none"' in args


def test_codex_rows_run_through_codex_and_switch_needs_a_login(root, monkeypatch):
    from orchestrator import apitier, executor
    from orchestrator.planner import Plan
    seen = {}
    def fake_codex(prompt, cwd, model=None, effort=None, **kw):
        seen.update(model=model, effort=effort)
        return SimpleNamespace(text="{}", input_tokens=10, output_tokens=2, cache_creation_input_tokens=0, cache_read_input_tokens=0, total_cost_usd_reported=None)
    monkeypatch.setattr(executor, "CODEX_RUN", fake_codex)
    apitier.set_status(root / "config" / "models.yaml", "codex_cli", "active")
    task = TaskSpec.model_validate(BASE)
    ctx = _ctx(root, task)
    plan = Plan(plan_id="C2:codex-gpt-5-6-terra:low:k1", tier="C2", model_id="codex-gpt-5-6-terra", k=1, verifiers=[], effort="low", est_cost=0.01, est_latency_s=1, quality_mean=0.9, quality_lower=0.8)
    claude_must_not_run = lambda *a, **k: (_ for _ in ()).throw(AssertionError("claude -p must not run for a Codex row"))
    executor.run_plan(plan, ctx, Settings.load(None, environ={}), {}, root, root / "runs" / "t", cc_run=claude_must_not_run)
    assert seen == {"model": "gpt-5.6-terra", "effort": "low"}
    with pytest.raises(RuntimeError, match="not logged in"):
        apitier.codex_switch(root, True, places={"host": (False, "Not logged in"), "control-plane": (False, "Not logged in")})
    lines = apitier.codex_switch(root, True, places={"host": (True, "Logged in using ChatGPT"), "control-plane": (False, "Not logged in")},
                                 call=lambda *a, **k: SimpleNamespace(text="ok", input_tokens=5, output_tokens=1))
    assert any("queued jobs run in the control plane" in l for l in lines) and any("codex-gpt-5-6-luna at effort none" in l for l in lines)
    apitier.codex_switch(root, False)
    assert all(m.status == "dormant" for m in load_registry(root / "config" / "models.yaml").models if m.provider == "codex_cli")


def test_batch_requests_carry_effort_and_refuse_unsupported_levels(root):
    from orchestrator import batches
    (root / "n0.txt").write_text("source: The Neuron\ndate: d\nsubject: s\n\nHeading\nbody")
    job = {"job_id": "be", "version": "v0", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": [{"id": "item.0", "path": str(root / "n0.txt")}]}
    s = Settings.load(None, environ={})
    reqs, _, est_x = batches.build_requests(root, job, "anthropic-opus-5", s, effort="extra high")
    assert reqs[0]["params"]["output_config"] == {"effort": "xhigh"} and reqs[0]["params"]["max_tokens"] == 64000
    plain, _, est_plain = batches.build_requests(root, job, "anthropic-opus-5", s)
    assert "output_config" not in plain[0]["params"] and est_x > est_plain
    with pytest.raises(ValueError, match="does not accept effort"):
        batches.build_requests(root, job, "anthropic-haiku-4-5", s, effort="high")


def test_cloud_after_approval_and_ultracode_always_wait_for_the_owner():
    from orchestrator.budget import Caps
    from orchestrator.planner import Plan, apply_caps
    caps = Caps(5, 25, 200, 1)
    mk = lambda pid, tier, effort=None: Plan(plan_id=pid, tier=tier, model_id="m", k=1, verifiers=[], effort=effort, est_cost=0.1, est_latency_s=1, quality_mean=0.9, quality_lower=0.8)
    plans = apply_caps([mk("L0:a:k1", "L0"), mk("C1:b:k1", "C1"), mk("C2:c:ultracode:k1", "C2", "ultracode")], caps, 0, 0, "cloud_after_approval")
    assert [p.admission for p in plans] == ["allow", "needs_approval", "needs_approval"]
    plans = apply_caps([mk("C1:b:k1", "C1"), mk("C2:c:ultracode:k1", "C2", "ultracode")], caps, 0, 0, "cloud_allowed")
    assert [p.admission for p in plans] == ["allow", "needs_approval"]


def test_image_tasks_are_never_offered_to_the_text_only_api():
    ranked, reasons = _plan({"task_type": "handwriting_line_ocr", "template_id": "ocr_line_v0", "inputs": [{"kind": "image", "path": str(ROOT / "README.md")}]})
    assert not any(p.tier == "C1" for p in ranked) and any("sends text only" in r for r in reasons)
    ranked, _ = _plan({"overrides": {"tier": "cloud"}})
    assert any(p.tier == "C1" for p in ranked)  # text tasks still get it


def test_an_inverted_effort_band_does_not_stop_planning():
    ranked, reasons = _plan({"overrides": {"tier": "cloud"}}, settings={"routing.default_effort": "xhigh", "routing.max_effort": "high"})
    assert {p.effort for p in ranked if p.model_id == "claude-code-sonnet"} == {"high"} and any("inverted" in r for r in reasons)
    from orchestrator.capability_matrix import TaskTypeRow
    with pytest.raises(ValueError, match="above effort_top"):
        TaskTypeRow(min_tier="L0", effort_start="max", effort_top="low")


def test_codex_error_events_and_failed_exits_are_errors_not_empty_answers(monkeypatch, tmp_path):
    from orchestrator import codex_cli
    from orchestrator.claude_code import ProviderLimit
    with pytest.raises(RuntimeError, match="stream disconnected"):
        codex_cli.parse_events(json.dumps({"type": "error", "message": "stream disconnected before completion"}))
    with pytest.raises(ProviderLimit):
        codex_cli.parse_events(json.dumps({"type": "error", "message": "You've hit your usage limit"}))
    events = json.dumps({"type": "thread.started"})
    monkeypatch.setattr(codex_cli.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=events, stderr="auth"))
    with pytest.raises(RuntimeError, match="without an answer"):
        codex_cli.run("hi", tmp_path)


def test_a_failed_codex_test_call_leaves_the_route_switched_off(root):
    from orchestrator import apitier
    def failing(*a, **k):
        raise RuntimeError("not logged in here")
    with pytest.raises(RuntimeError):
        apitier.codex_switch(root, True, places={"host": (False, "no"), "control-plane": (True, "Logged in")}, call=failing)
    assert all(m.status == "dormant" for m in load_registry(root / "config" / "models.yaml").models if m.provider == "codex_cli")


def test_an_answer_about_limits_is_not_a_refusal():
    """Found by the 13 September 2026 review: any short Codex answer containing "usage limit" was taken for the
    subscription's refusal and opened the breaker; the Claude adapter matched "rate limit" and "resets at" the same way."""
    from orchestrator import codex_cli
    from orchestrator.claude_code import ProviderLimit, looks_like_refusal, parse_result
    refusals = ["You've hit your session limit · resets 5:50pm (Europe/London)", "You've reached your Fable limit. Switch to another model, or manage usage credits",
                "You've hit your usage limit. Try again later.", "Claude AI usage limit reached|1757000000", "You have exceeded your weekly limit."]
    answers = ["The usage limit is 100 requests per minute.", "The rate limit resets at midnight UTC.", "If you've hit your limit, wait an hour.",
               "Set max_tokens below the model's output limit.", ""]
    assert all(looks_like_refusal(t, 300) for t in refusals), [t for t in refusals if not looks_like_refusal(t, 300)]
    assert not any(looks_like_refusal(t, 300) for t in answers), [t for t in answers if looks_like_refusal(t, 300)]
    assert not looks_like_refusal("You've hit your usage limit. " + "x" * 300, 300)  # a long text is an answer, whatever it opens with
    msg = lambda t: json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": t}})
    assert codex_cli.parse_events(msg("The usage limit is 100 requests per minute.")).text.startswith("The usage limit")
    with pytest.raises(ProviderLimit):
        codex_cli.parse_events(msg("You've hit your usage limit. Try again later."))
    result = lambda t: json.dumps({"result": t, "total_cost_usd": 0.0, "usage": {}, "num_turns": 1, "duration_ms": 1, "session_id": "s", "modelUsage": {}})
    assert parse_result(result("The rate limit resets at midnight UTC.")).text.startswith("The rate limit")
