"""M1 pipeline: intake, rewriter, planner ranking, executor with a fake gateway, escalation, control arm, stats."""

import random
from pathlib import Path

import pytest

from orchestrator.executor import run_task
from orchestrator.intake import InputStats, difficulty_bucket, gather
from orchestrator.planner import Plan, rank
from orchestrator.settings import Settings
from orchestrator.stats_store import aggregate
from orchestrator.taskspec import Primary, TaskSpec
from orchestrator.templates import load_templates, resolve
from orchestrator.rewriter import rewrite

ROOT = Path(__file__).resolve().parent.parent


def spec(**kw):
    d = dict(task_type="config_file", template_id="quicktask_v0", data_class="local_only", value_class="useful",
             objective={"primary": "min_cost"}, lane="interactive", overrides={"tier": "local"},
             inputs=[{"kind": "text", "content": "Define one service named redis using image redis:7."}])
    d.update(kw)
    return TaskSpec(**d)


def test_intake_and_bucket():
    st = gather(spec(), ROOT)
    assert st.n_inputs == 1 and st.est_tokens > 0 and "redis" in st.content
    assert difficulty_bucket(InputStats(est_tokens=10), 2000) == "small" and difficulty_bucket(InputStats(est_tokens=5000), 2000) == "large"


def test_rewriter_rules_and_template_override():
    t = resolve(load_templates(ROOT / "config" / "templates.yaml"), "quicktask_v0", "config_file")
    assert "compose_config" in t.verifiers and t.k_local == 3
    ctx = rewrite(spec(constraints_checks=["a == b"]), t, gather(spec(), ROOT), "small", Settings.load(None, environ={}))
    assert "R1 constraints_to_code" in ctx.rules_fired and "R3 static_prefix_first" in ctx.rules_fired and ctx.static_prefix.endswith("\n")
    assert any(v.startswith("check:") for v in ctx.verifiers) and ctx.max_output_tokens == 400


def test_rank_by_objective():
    a = Plan("L0:m:k1", "L0", "m", 1, [], None, 0.001, 3.0, 0.6, 0.5)
    b = Plan("C2:c:k1", "C2", "c", 1, [], "medium", 0.2, 60.0, 0.92, 0.85)
    assert rank([b, a], Primary.MIN_COST)[0] is a
    assert rank([a, b], Primary.MAX_ACCURACY)[0] is b
    assert rank([b, a], Primary.MAX_SPEED)[0] is a


def fake_gateway(outputs):
    calls = {"n": 0}

    def call(base, key, model, system, user, max_tokens, temperature, timeout=180):
        o = outputs[min(calls["n"], len(outputs) - 1)]
        calls["n"] += 1
        return {"text": o, "tokens_in": 40, "tokens_out": 20}

    call.calls = calls
    return call


def test_run_local_verified(tmp_path, monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    good = "  redis:\n    image: redis:7\n    restart: unless-stopped\n"
    settings = Settings.load(ROOT / "config" / "settings.yaml", environ={"LFO_ROUTING_CONTROL_ARM_FRACTION": "0"})
    root = _fixture_root(tmp_path)
    res = run_task(spec(), root, settings, call=fake_gateway([good]), rng=random.Random(1))
    assert res.passed and res.final.plan.tier == "L0" and res.final.samples == 1
    assert res.trace_written_to.endswith("plan_trace.jsonl") and (root / "config" / "plan-table.json").exists()
    assert "chosen: L0:local-l0-placeholder:k1" in res.explain


def test_run_local_fails_then_no_cloud_for_local_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    bad = "```yaml\nnot: [valid\n```"
    settings = Settings.load(ROOT / "config" / "settings.yaml", environ={"LFO_ROUTING_CONTROL_ARM_FRACTION": "0"})
    root = _fixture_root(tmp_path)
    res = run_task(spec(), root, settings, call=fake_gateway([bad]), rng=random.Random(1))
    assert not res.passed and all(a.plan.tier == "L0" for a in res.attempts)  # local_only: no C2 in the chain


def test_run_escalates_once_to_c2_with_logged_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    bad = "not yaml: [oops"
    good = "  redis:\n    image: redis:7\n"
    settings = Settings.load(ROOT / "config" / "settings.yaml", environ={"LFO_ROUTING_CONTROL_ARM_FRACTION": "0"})
    root = _fixture_root(tmp_path)
    from orchestrator.claude_code import parse_result
    fixture = (ROOT / "tests" / "fixtures" / "claude_code_result.json").read_text().replace('"result":"pong"', '"result":"  redis:\\n    image: redis:7\\n"')

    def fake_cc(prompt, cwd, model=None, effort=None, max_turns=1, timeout_s=600, extra_args=None):
        return parse_result(fixture)

    task = spec(data_class="cloud_allowed", overrides={}, objective={"primary": "max_accuracy"}, value_class="useful")
    # max_accuracy ranks C2 first; force local first by min_cost to exercise the escalation path
    task = spec(data_class="cloud_allowed", overrides={}, objective={"primary": "min_cost"})
    res = run_task(task, root, settings, call=fake_gateway([bad]), cc_run=fake_cc, rng=random.Random(1), approve_cloud=True)
    # single-sample failure, one same-tier resample with k=3, then one escalation to C2
    assert res.passed and [a.plan.tier for a in res.attempts] == ["L0", "L0", "C2"] and [a.plan.k for a in res.attempts][:2] == [1, 3]
    assert res.attempts[2].cost == pytest.approx(0.202368) and res.attempts[2].tokens_in > 0


def test_control_arm_records_table_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    good = "  redis:\n    image: redis:7\n"
    settings = Settings.load(ROOT / "config" / "settings.yaml", environ={"LFO_ROUTING_CONTROL_ARM_FRACTION": "0.2"})
    root = _fixture_root(tmp_path)
    task = spec(data_class="cloud_allowed", overrides={}, objective={"primary": "min_cost"})

    class AlwaysExplore:  # rng stub: the control arm fires and picks the last-ranked plan
        def random(self):
            return 0.0

        def choice(self, seq):
            return seq[-1]

    from orchestrator.claude_code import parse_result
    fixture = (ROOT / "tests" / "fixtures" / "claude_code_result.json").read_text().replace('"result":"pong"', '"result":"  redis:\\n    image: redis:7\\n"')
    res = run_task(task, root, settings, call=fake_gateway([good]), cc_run=lambda *a, **k: parse_result(fixture), rng=AlwaysExplore(), approve_cloud=True)
    assert res.control_arm and res.table_choice.startswith("L0") and res.final.plan.tier == "C2" and res.passed


def test_stats_aggregate():
    rows = [{"task_type": "config_file", "arm_taken": "L0", "difficulty_bucket": "small", "act_cost": 0.001, "act_latency_s": 2.0, "act_output_tokens": 30, "verifier_outcome": "pass"},
            {"task_type": "config_file", "arm_taken": "L0", "difficulty_bucket": "small", "act_cost": 0.003, "act_latency_s": 4.0, "act_output_tokens": 50, "verifier_outcome": "fail"}]
    st = aggregate(rows)["config_file|L0|small"]
    assert st["n"] == 2 and st["pass_alpha"] == 2 and st["pass_beta"] == 2 and st["cost_p50"] in (0.001, 0.003)


def _fixture_root(tmp_path: Path) -> Path:
    import shutil
    for d in ("config",):
        shutil.copytree(ROOT / d, tmp_path / d)
    (tmp_path / ".env").write_text("LFO_KEY_LOCAL_ONLY=sk-x\nLFO_KEY_CLOUD_ALLOWED=sk-y\nLFO_KEY_CLOUD_AFTER_APPROVAL=sk-z\nPOSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nPOSTGRES_HOST_PORT=1\n")
    return tmp_path
