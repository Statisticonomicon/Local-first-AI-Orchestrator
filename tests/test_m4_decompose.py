"""Decomposition (BR-02): config validation, the section selector, running parts with fakes, the envelope's parts."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator.decompose import Decomposition, load_decompositions, run_decomposed, select_section
from orchestrator.taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent
NEURON = ROOT / "config" / "labelled"  # not used; a synthetic e-mail below

MAIL = """source: The Neuron
date: 2026-06-11T12:08
subject: 😸 Real-time translation is finally real

Welcome, humans.
Some intro about gadgets.
Here’s what happened in AI today:
😸 Google launched real-time voice translation in 70+ languages
📰 OpenAI is reportedly planning major price cuts.
…and a whole lot more that you can read about here.
Hey: Want to reach 700,000+ AI-hungry readers? Advertise with us!
😸Google Just Made Real-Time Translation Actually Work
You've been living the translator nightmare. Google just ended it.
Here's what happened:
Google opened the Gemini 3.5 Live Translate model to developers.
FROM OUR PARTNERS
Buy our thing.
🎓 AI Skill of the Day: Interview Anyone
Skill text.
"""


def test_config_loads_and_validates(tmp_path):
    decs = load_decompositions(ROOT / "config" / "decompositions.yaml")
    assert "newsletter_summary" in decs and decs["newsletter_summary"].steps[-1].kind == "model"
    assert load_decompositions(tmp_path / "missing.yaml") == {}
    with pytest.raises(ValueError, match="not the task or an earlier step"):
        Decomposition.model_validate({"steps": [{"id": "s", "kind": "model", "task_type": "x", "template_id": "y", "inputs": [{"ref": "later"}]}]})
    with pytest.raises(ValueError, match="needs a task_type"):
        Decomposition.model_validate({"steps": [{"id": "m", "kind": "model", "template_id": "y"}]})
    with pytest.raises(ValueError, match="ends with a model step"):
        Decomposition.model_validate({"steps": [{"id": "s", "kind": "code", "op": "passthrough"}]})
    with pytest.raises(ValueError):
        Decomposition.model_validate({"steps": [{"id": "s", "kind": "code", "op": "select_section", "params": {"heading": "(["}}, {"id": "m", "kind": "model", "task_type": "x"}]})


def test_select_section():
    params = load_decompositions(ROOT / "config" / "decompositions.yaml")["newsletter_summary"].steps[0].params
    out, info = select_section(MAIL, params)
    assert info["selected"] and info["heading"].startswith("😸Google Just Made")
    assert out.startswith("source: The Neuron\ndate:") and "Google opened the Gemini" in out
    assert "Welcome, humans" not in out and "FROM OUR PARTNERS" not in out and "Skill text" not in out
    whole, info2 = select_section("source: The Neuron\ndate: y\nsubject: z\n\nno markers at all\njust text", params)
    assert info2["selected"] is False and whole.endswith("just text")  # the rule found nothing: the whole text, said so
    other, info5 = select_section("source: Some Other Letter\ndate: y\nsubject: z\n\nbody", params)
    assert info5["mode"] == "whole" and info5["selected"] and other.endswith("body")  # an unknown source uses the default rule
    no_emoji = MAIL.replace("😸Google Just Made Real-Time Translation Actually Work", "Google Just Made Real-Time Translation Actually Work")
    out6, info6 = select_section(no_emoji, params)
    assert info6["selected"] and "Google opened the Gemini" in out6 and "Welcome, humans" not in out6  # a heading without an emoji
    skill_first = MAIL.replace("😸Google Just Made Real-Time Translation Actually Work", "😺 Main Story\nDEEP DIVE: Everything to know").replace("Hey: Want to reach 700,000+ AI-hungry readers? Advertise with us!\n", "Hey: Want to reach 700,000+ AI-hungry readers? Advertise with us!\n🎓 AI Skill of the Day: Not the story\n")
    out4, info4 = select_section(skill_first, params)
    assert info4["heading"] == "😺 Main Story" and "Not the story" not in out4  # a short heading is accepted; the skill section never is
    short, info3 = select_section(MAIL, {**params, "max_chars": 120})
    assert info3["cut_at_max_chars"] and len(short) < len(MAIL)


def test_run_decomposed_threads_outputs_and_records_parts(tmp_path):
    dec = load_decompositions(ROOT / "config" / "decompositions.yaml")["newsletter_summary"]
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v1", "inputs": [{"kind": "text", "content": MAIL}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}})
    seen = {}
    def fake_model(t):
        seen["task"] = t
        att = SimpleNamespace(cost=0.001, latency_s=2.0, tokens_in=10, tokens_out=5)
        return SimpleNamespace(passed=True, final=SimpleNamespace(output='{"title": "x"}', plan=SimpleNamespace(tier="L0", plan_id="L0:m:k1", model_id="m"), verdicts=[]),
                               attempts=[att], task=t, explain="e", control_arm=False, trace_written_to="jsonl")
    parts, last, text = run_decomposed(task, dec, tmp_path, fake_model, lambda t: MAIL)
    assert [p.id for p in parts] == ["story", "summary"] and parts[0].tier == "L-1" and parts[1].tier == "L0" and text == '{"title": "x"}'
    assert seen["task"].overrides.decompose is False and seen["task"].task_id.endswith("-summary")  # no recursion, traceable id
    assert seen["task"].template_id == task.template_id  # the model part inherits the task's template (found 12 September: a hard-coded v1 hid a v2 run)
    assert "Welcome, humans" not in seen["task"].inputs[0].content  # the model saw the story, not the intro
    assert (tmp_path / "runs" / task.task_id / "steps" / "story.json").exists()
    pinned = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id})
    dec2 = Decomposition.model_validate({**dec.model_dump(), "steps": [dec.steps[0].model_dump(), {**dec.steps[1].model_dump(), "cloud": "never"}]})
    run_decomposed(pinned, dec2, tmp_path, fake_model, lambda t: MAIL)
    assert seen["task"].data_class.value == "local_only"  # cloud: never pins the part


def test_run_task_uses_the_decomposition(tmp_path, monkeypatch):
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_LOCAL_ONLY=sk-x\nLFO_KEY_CLOUD_ALLOWED=sk-y\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1"); monkeypatch.setenv("LFO_KEY_LOCAL_ONLY", "sk-x"); monkeypatch.setenv("LFO_KEY_CLOUD_ALLOWED", "sk-y")
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v1", "inputs": [{"kind": "text", "content": MAIL}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"tier": "local"}})
    prompts = []
    def fake_call(base, key, model, system, user, max_tokens, temperature, **kw):
        prompts.append(user)
        return {"text": json.dumps({"title": "Google Just Made Real-Time Translation Actually Work", "date": "2026-06-11", "source": "The Neuron",
                                    "key_points": ["a", "b", "c"], "links": []}), "tokens_in": 100, "tokens_out": 40}
    res = run_task(task, tmp_path, Settings.load(None, environ={}), call=fake_call, rng=__import__("random").Random(1))
    assert res.passed and "Welcome, humans" not in prompts[0] and "Google opened the Gemini" in prompts[0]
    env = json.loads((tmp_path / "runs" / task.task_id / "result.json").read_text())
    assert [p["id"] + "@" + p["tier"] for p in env["parts"]] == ["story@L-1", "summary@L0"] and env["status"] == "done"
    assert "decomposed into 2 parts" in env["explain"]["text"]
    off = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id + "-off", "overrides": {"tier": "local", "decompose": False}})
    run_task(off, tmp_path, Settings.load(None, environ={}), call=fake_call, rng=__import__("random").Random(1))
    assert "Welcome, humans" in prompts[-1]  # decompose: False runs the whole e-mail as before


def test_decompose_propose_writes_a_reviewable_draft(tmp_path):
    from orchestrator.jobs_impl import decompose_propose
    from orchestrator.settings import Settings
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "runs").mkdir()
    ex = tmp_path / "ex.txt"; ex.write_text(MAIL)
    calls, models = [], []
    def fake_cc(prompt, cwd, **kw):
        calls.append(prompt); models.append(kw.get("model"))
        return SimpleNamespace(text="```yaml\ndecompositions:\n  newsletter_summary:\n    description: d\n    steps: []\n```", cost_usd=0.7)
    p = decompose_propose(tmp_path, "newsletter_summary", [ex], cc_run=fake_cc)
    assert p.exists() and "decompositions:" in p.read_text() and "```" not in p.read_text()
    assert "select_section|passthrough" in calls[0] and "example ex.txt" in calls[0]
    # 15 September 2026: the model is named explicitly, so the owner's Claude Code default (which /model can change) never decides it
    assert models == ["claude-opus-5"]
    with pytest.raises(ValueError):
        decompose_propose(tmp_path, "no_such_type", [ex], cc_run=fake_cc)
    local = Settings.load(None, environ={"LFO_EVALUATION_DECOMPOSE_MODEL": "local-l0-placeholder"})
    with pytest.raises(ValueError, match="evaluation.decompose_model"):
        decompose_propose(tmp_path, "newsletter_summary", [ex], cc_run=fake_cc, settings=local)
    assert len(models) == 1  # refused before any call


def test_postprocess_drops_keys_before_verification(tmp_path, monkeypatch):
    from orchestrator.verifiers import json_drop_keys, postprocess
    assert json.loads(json_drop_keys('{"title": "t", "links": ["x"]}', ["links"])) == {"title": "t"}
    assert json_drop_keys("not json", ["links"]) == "not json" and json_drop_keys("[1]", ["links"]) == "[1]"
    with pytest.raises(ValueError, match="unknown postprocess op"):
        postprocess("{}", [{"op": "nope"}])
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_LOCAL_ONLY=sk-x\nLFO_KEY_CLOUD_ALLOWED=sk-y\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1"); monkeypatch.setenv("LFO_KEY_LOCAL_ONLY", "sk-x"); monkeypatch.setenv("LFO_KEY_CLOUD_ALLOWED", "sk-y")
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": MAIL}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"tier": "local"}})
    def fake_call(base, key, model, system, user, max_tokens, temperature, **kw):
        return {"text": json.dumps({"title": "Google Just Made Real-Time Translation Actually Work", "date": "d", "source": "s", "key_points": ["a", "b", "c"],
                                    "links": ["https://invented.example/x"]}), "tokens_in": 100, "tokens_out": 40}
    res = run_task(task, tmp_path, Settings.load(None, environ={}), call=fake_call, rng=__import__("random").Random(1))
    assert res.passed, [v for v in res.final.verdicts if not v.passed]  # the invented link was removed before the links check ran
    assert "links" not in json.loads((tmp_path / "runs" / task.task_id / "output.txt").read_text())


def test_cloud_models_rank_by_price_and_step_before_escalating(tmp_path, monkeypatch):
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import call_estimate, load_registry
    from orchestrator.planner import enumerate_plans, rank
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.templates import load_templates, resolve
    reg = load_registry(ROOT / "config" / "models.yaml")
    s = Settings.load(None, environ={})
    est = {m: call_estimate(reg.get(m), 36000) for m in ("claude-code-sonnet", "claude-code-opus", "claude-code-fable")}
    assert est["claude-code-sonnet"] < est["claude-code-opus"] < est["claude-code-fable"]
    assert 0.13 < est["claude-code-sonnet"] < 0.18 and 0.65 < est["claude-code-fable"] < 0.75  # the measured 0.15-0.17 (Sonnet) and 0.69 (Fable)
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x"}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"tier": "cloud"}})
    ctx = rewrite(task, resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type), gather(task, ROOT), "small", s)
    plans, _ = enumerate_plans(ctx, load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), reg, s, {}, False)
    ranked_plans = [p for p in rank(plans, task.objective.primary) if p.tier == "C2"]
    ranked = list(dict.fromkeys(p.model_id for p in ranked_plans))
    assert ranked == ["claude-code-haiku", "claude-code-sonnet", "claude-code-opus", "claude-code-fable"]
    # each model with effort control is offered across the band (routing.default_effort medium to routing.max_effort high)
    assert [p.plan_id for p in ranked_plans[:3]] == ["C2:claude-code-haiku:k1", "C2:claude-code-sonnet:medium:k1", "C2:claude-code-sonnet:high:k1"]
    # the cascade: Haiku fails a check, the next plan on the same tier (Sonnet at medium) is tried, Opus and Fable are never reached
    from orchestrator.executor import run_task
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_CLOUD_ALLOWED=sk-y\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1"); monkeypatch.setenv("LFO_KEY_CLOUD_ALLOWED", "sk-y")
    seen = []
    def fake_cc(prompt, cwd, model=None, effort=None, **kw):
        seen.append((model, effort))
        good = json.dumps({"title": "x", "date": "d", "source": "s", "key_points": ["a", "b", "c"]})
        return SimpleNamespace(text="" if model == "claude-haiku-4-5-20251001" else good, is_error=False, input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                               cache_read_input_tokens=0, total_cost_usd_reported=0.1, duration_ms=10, num_turns=1, session_id="s", model=model)
    t2 = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id, "overrides": {"tier": "cloud", "decompose": False}})
    # a seeded rng: an unseeded one sends about 2 runs in 100 to a random plan (the control arm), which made this test flaky
    res = run_task(t2, tmp_path, Settings.load(None, environ={}), approve_cloud=True, cc_run=fake_cc, rng=__import__("random").Random(1))
    assert seen == [("claude-haiku-4-5-20251001", None), ("claude-sonnet-5", "medium")] and res.passed and res.final.plan.model_id == "claude-code-sonnet"


def test_named_cloud_overrides_pin_the_model():
    from orchestrator.capability_matrix import explain, load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.models import load_registry
    args = (load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml"))
    base = {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x"}], "data_class": "cloud_allowed",
            "value_class": "useful", "objective": {"primary": "min_cost"}}
    models = lambda tier: explain(TaskSpec.model_validate({**base, "overrides": {"tier": tier}}), *args).models.get("C2")
    assert models("opus") == ["claude-code-opus"] and models("fable") == ["claude-code-fable"]
    assert set(models("cloud")) == {"claude-code-haiku", "claude-code-sonnet", "claude-code-opus", "claude-code-fable"}
    from orchestrator.tags import parse
    assert parse("summarise this #frontier")[1] == {"overrides": "cloud"}


def test_cap_refusal_is_recorded_and_second_limit_wording_detected(tmp_path, monkeypatch):
    from orchestrator.claude_code import ProviderLimit, parse_result
    with pytest.raises(ProviderLimit):
        parse_result(json.dumps({"result": "You've reached your Fable limit. Switch to another model, or manage usage credits", "total_cost_usd": 0.0, "usage": {}}))
    ok = parse_result(json.dumps({"result": "Tolch, as he is known in Tin Pan Alley, likes songs", "is_error": False, "total_cost_usd": 0.1, "usage": {}}))
    assert ok.text.startswith("Tolch")  # an ordinary answer is not mistaken for a refusal
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_CLOUD_ALLOWED=sk-y\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1"); monkeypatch.setenv("LFO_KEY_CLOUD_ALLOWED", "sk-y")
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x"}], "data_class": "cloud_allowed",
                                    "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"tier": "cloud", "decompose": False}})
    res = run_task(task, tmp_path, Settings.load(None, environ={}), rng=__import__("random").Random(1), spent_today=24.99, spent_month=10.0, cc_run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call")))
    env = json.loads((tmp_path / "runs" / task.task_id / "result.json").read_text())
    assert not res.passed and env["status"] == "deferred_budget" and "defer" in env["reason"] or "refuse" in env["reason"]
    assert "NOT RUN" in (tmp_path / "runs" / task.task_id / "explain.txt").read_text()


def test_audit_ratings_become_the_planners_quality(tmp_path):
    import yaml as _yaml
    from orchestrator.stats_store import audit_cells
    job = tmp_path / "runs" / "bulk" / "j1"; (job / "items").mkdir(parents=True)
    (tmp_path / "runs" / "bulk-jobs").mkdir(parents=True)
    (tmp_path / "runs" / "bulk-jobs" / "j1.yaml").write_text(_yaml.safe_dump({"job_id": "j1", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2"}, "items": []}))
    ratings = []
    for i in range(10):
        (job / "items" / f"i{i}.json").write_text(json.dumps({"tier": "L0", "parts": ["story@L-1", "summary@L0"]}))
        ratings.append({"item": f"i{i}", "rating": "pass" if i < 8 else "fail", "note": "[rated by Claude]"})
    ratings.append({"item": "missing", "rating": "pass"})  # no record: skipped
    (job / "audit.json").write_text(json.dumps({"ratings": ratings}))
    cells = audit_cells(tmp_path)
    c = cells["audit|newsletter_summary|L0|newsletter_v2|d"]
    assert c["n"] == 10 and c["pass_alpha"] == 9 and c["pass_beta"] == 3 and c["raters"] == ["claude"]
    sup = json.loads((job / "audit.json").read_text()); sup["superseded"] = "ran the wrong template"; (job / "audit.json").write_text(json.dumps(sup))
    assert audit_cells(tmp_path) == {}  # a superseded audit is not evidence
    (job / "audit.json").write_text(json.dumps({"ratings": ratings}))
    (tmp_path / "runs" / "bulk-jobs" / "j1.yaml").unlink()
    assert audit_cells(tmp_path) == {}  # no job file, no template: skipped, never guessed
    # the planner reads it for a decomposed part
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import load_registry
    from orchestrator.planner import enumerate_plans
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.templates import load_templates, resolve
    s = Settings.load(None, environ={})
    part = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x"}], "data_class": "cloud_allowed",
                                    "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"decompose": False}, "version_vector": {"part_of": "t", "part": "summary"}})
    ctx = rewrite(part, resolve(load_templates(ROOT / "config" / "templates.yaml"), part.template_id, part.task_type), gather(part, ROOT), "small", s)
    args = (load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml"), s)
    plans, _ = enumerate_plans(ctx, *args, {"audit|newsletter_summary|L0|newsletter_v2|d": c}, False)
    l0 = [p for p in plans if p.tier == "L0"][0]
    assert abs(l0.quality_mean - 9 / 12) < 1e-9 and "audit n=10 (claude)" in l0.notes[0]


def test_container_runner_maps_paths(monkeypatch, tmp_path):
    from orchestrator import claude_code
    calls = {}
    def fake_run(args, **kw):
        calls["args"] = args
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "ok text", "is_error": False, "total_cost_usd": 0.15, "usage": {}}), stderr="")
    monkeypatch.setattr(claude_code.subprocess, "run", fake_run)
    runner = claude_code.run_in_container(tmp_path)
    (tmp_path / "runs" / "t1").mkdir(parents=True)
    res = runner("p", cwd=tmp_path / "runs" / "t1", model="claude-sonnet-5", max_turns=3, extra_args=["--add-dir", "/opt/projects/x"])
    a = calls["args"]
    assert res.text == "ok text" and a[a.index("-w") + 1] == "/app/runs/t1" and "control-plane" in a and a[a.index("--model") + 1] == "claude-sonnet-5" and "/opt/projects/x" in a
