"""Golden sets, bake-off, golden refresh, prompt optimisation (GEPA) and knob tuning (Optuna), with stand-in runners."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from orchestrator import evaluation
from orchestrator.planner import Plan
from orchestrator.settings import BY_KEY, Settings

ROOT = Path(__file__).resolve().parent.parent


def test_bounds_and_sign_test():
    assert evaluation.lower_bound([1.0] * 10) == pytest.approx(0.7225, abs=1e-3)  # Wilson, 10 of 10
    graded = [0.9, 0.8, 1.0, 0.7, 0.95, 0.85]
    assert evaluation.lower_bound(graded) == evaluation.lower_bound(graded) < sum(graded) / 6  # seeded bootstrap: repeatable
    with pytest.raises(ValueError):
        evaluation.lower_bound([])
    assert evaluation.sign_test([0.1] * 6) == pytest.approx(0.03125)
    assert evaluation.sign_test([0.0, 0.0]) == 1.0 and evaluation.sign_test([0.2, -0.2]) == 1.0


def test_scoring():
    it = evaluation.GoldenItem("a", "t", "tpl", "x", None, "text", "the quick brown fox", "cloud_allowed")
    s, fb = evaluation.score_output("cer", "the quick brwn fox", it, True, [])
    assert 0.9 < s < 1.0 and "character error rate" in fb
    assert evaluation.score_output("exact", " the quick  brown fox ", it, True, [])[0] == 1.0
    bad = SimpleNamespace(name="json_valid", passed=False, reason="not JSON")
    assert evaluation.score_output("verifiers", "x", it, False, [bad]) == (0.0, "failed checks: json_valid: not JSON")
    with pytest.raises(ValueError, match="expected"):
        evaluation.score_output("cer", "x", evaluation.GoldenItem("b", "t", "tpl", "x", None, "text", None, "cloud_allowed"), True, [])


def _root(tmp_path, n=12, score="exact", data_class="cloud_allowed"):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.rmtree(tmp_path / "config" / "golden")
    d = tmp_path / "config" / "golden" / "newsletter_summary"
    d.mkdir(parents=True)
    (d / "_golden.yaml").write_text(yaml.safe_dump({"template": "newsletter_v2", "score": score, "data_class": data_class}))
    for i in range(n):
        (d / f"i{i:02d}.yaml").write_text(yaml.safe_dump({"id": f"i{i:02d}", "input": f"source: The Neuron\nstory number {i}", "expected": f"answer {i}"}))
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\n")
    return tmp_path


def _plan(pid, tier="L0", model="local-l0-placeholder", cost=0.0, effort=None):
    return Plan(plan_id=pid, tier=tier, model_id=model, k=1, verifiers=[], effort=effort, est_cost=cost, est_latency_s=1, quality_mean=0.5, quality_lower=0.4)


def _n(ctx) -> str:
    import re
    return re.search(r"story number (\d+)", ctx.user_content).group(1)


def _attempt(plan, out, cost=0.0):
    return SimpleNamespace(output=out, passed=True, verdicts=[], cost=cost, latency_s=0.5)


def test_golden_loading_from_items_and_a_source_folder_and_its_refusals(tmp_path):
    root = _root(tmp_path)
    s = Settings.load(None, environ={})
    assert len(evaluation.load_golden(root, "newsletter_summary", s).items) == 12
    img = root / "runs" / "datasets" / "lines"
    img.mkdir(parents=True)
    for i in range(3):
        (img / f"l{i}.jpg").write_bytes(b"x"); (img / f"l{i}.txt").write_text(f"line {i}\n")
    d = root / "config" / "golden" / "handwriting_line_ocr"
    d.mkdir()
    (d / "_golden.yaml").write_text(yaml.safe_dump({"template": "ocr_line_v0", "score": "cer", "input_kind": "image",
                                                    "source": {"path": "runs/datasets/lines", "pattern": "*.jpg", "expected_suffix": ".txt"}}))
    gs = evaluation.load_golden(root, "handwriting_line_ocr", s)
    assert sorted(i.expected for i in gs.items) == ["line 0", "line 1", "line 2"] and all(i.kind == "image" for i in gs.items)
    (d / "_golden.yaml").write_text(yaml.safe_dump({"score": "vibes"}))
    with pytest.raises(ValueError, match="score"):
        evaluation.load_golden(root, "handwriting_line_ocr", s)
    with pytest.raises(FileNotFoundError):
        evaluation.load_golden(root, "no_such_type", s)


def test_winners_respect_the_floor():
    rows = lambda scores: [{"id": str(i), "score": x, "cost": c, "latency_s": l, "feedback": ""} for i, (x, c, l) in enumerate(scores)]
    cheap_bad = evaluation.summarise(_plan("cheap"), rows([(0.0, 0.0, 1)] * 5 + [(1.0, 0.0, 1)] * 5))
    good = evaluation.summarise(_plan("good", cost=0.1), rows([(1.0, 0.1, 9)] * 30))
    fast = evaluation.summarise(_plan("fast", cost=0.2), rows([(1.0, 0.2, 2)] * 30))
    w = evaluation.choose_winners([cheap_bad, good, fast], floor=0.8)
    assert w["min_cost"] == {"plan_id": "good", "below_floor": False} and w["max_speed"]["plan_id"] == "fast"
    only_bad = evaluation.choose_winners([cheap_bad], floor=0.8)
    assert only_bad["min_cost"] == {"plan_id": "cheap", "below_floor": True}
    with pytest.raises(ValueError):
        evaluation.choose_winners([], 0.8)


def test_bake_off_records_evidence_writes_winners_and_feeds_the_planner(tmp_path):
    root = _root(tmp_path)
    s = Settings.load(None, environ={BY_KEY["evaluation.quality_floor"].env_name(): "0.7"})  # 12 of 12 has a Wilson lower bound of 0.76
    plans = [_plan("L0:local-l0-placeholder:k1"), _plan("C2:claude-code-sonnet:medium:k1", "C2", "claude-code-sonnet", 0.15, "medium")]
    def runner(plan, ctx, settings, task_dir):
        n = _n(ctx)
        return _attempt(plan, f"answer {n}" if plan.tier == "C2" or int(n) % 2 else "wrong", plan.est_cost)
    table_before = (root / "config" / "plan-table.json").read_text() if (root / "config" / "plan-table.json").exists() else None
    rep = evaluation.bake_off(root, s, "newsletter_summary", plans=plans, runner=runner, approve=True)
    by = {x["plan_id"]: x for x in rep["summaries"]}
    assert by["C2:claude-code-sonnet:medium:k1"]["mean"] == 1.0 and by["L0:local-l0-placeholder:k1"]["mean"] == 0.5
    assert rep["winners"]["min_cost"]["plan_id"].startswith("C2")  # the free plan is below the floor, so cheapness does not win
    after = (root / "config" / "plan-table.json").read_text() if (root / "config" / "plan-table.json").exists() else None
    assert after == table_before  # the planner reads the golden cells; the bake-off no longer writes the plan table
    ledger = [json.loads(l) for l in (root / "runs" / "plan_trace.jsonl").read_text().splitlines()]
    assert len(ledger) == 12 and all(r["plan_id"].startswith("C2") and r["act_cost"] == 0.15 for r in ledger)  # cloud evaluation calls reach the spend ledger
    cells = evaluation.golden_cells(root)
    assert cells["golden|newsletter_summary|claude-code-sonnet|medium|newsletter_v2"]["n"] == 12
    from orchestrator.stats_store import load_snapshot_with_tables
    assert "golden|newsletter_summary|local-l0-placeholder|None|newsletter_v2" in load_snapshot_with_tables(root)
    with pytest.raises(PermissionError, match="max_spend"):
        evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("C2:x:k1", "C2", "claude-code-opus", 0.5)], runner=runner)


def test_planner_takes_quality_from_a_bake_off_but_an_audit_still_wins():
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import load_registry
    from orchestrator.planner import enumerate_plans
    from orchestrator.rewriter import rewrite
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    s = Settings.load(None, environ={})
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x"}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"tier": "cloud"}})
    ctx = rewrite(task, resolve(load_templates(ROOT / "config" / "templates.yaml"), "newsletter_v2", "newsletter_summary"), gather(task, ROOT), "small", s)
    args = (load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml"), s)
    stats = {"golden|newsletter_summary|claude-code-opus|high|newsletter_v2": {"n": 30, "mean": 0.97, "lower": 0.83, "score": "exact", "stamp": "t"}}
    plans = {p.plan_id: p for p in enumerate_plans(ctx, *args, stats, False)[0]}
    p = plans["C2:claude-code-opus:high:k1"]
    assert (p.quality_mean, p.quality_lower) == (0.97, 0.83) and "bake-off n=30" in p.notes[0]
    assert plans["C2:claude-code-opus:medium:k1"].quality_lower != 0.83  # another effort level is another measurement
    audited = {**stats, "audit|newsletter_summary|C2|newsletter_v2|w": {"n": 10, "pass_alpha": 3, "pass_beta": 9, "raters": ["owner"]}}
    q = {x.plan_id: x for x in enumerate_plans(ctx, *args, audited, False)[0]}["C2:claude-code-opus:high:k1"]
    assert q.quality_mean == pytest.approx(0.25) and q.notes[0].startswith("quality from audit")


def test_golden_refresh_flags_a_paired_regression(tmp_path):
    root = _root(tmp_path)
    s = Settings.load(None, environ={})
    good = lambda plan, ctx, settings, d: _attempt(plan, "answer " + _n(ctx))
    evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("L0:local-l0-placeholder:k1")], runner=good)
    worse = lambda plan, ctx, settings, d: _attempt(plan, "answer " + _n(ctx) if int(_n(ctx)) < 3 else "no")
    out = evaluation.golden_refresh(root, s, "newsletter_summary", runner=worse)
    r = out["plans"]["L0:local-l0-placeholder:k1"]
    assert r["verdict"] == "regressed" and r["mean_change"] == -0.75 and len(r["worse_items"]) == 9 and r["p_value"] < 0.01
    with pytest.raises(FileNotFoundError, match="bake-off"):
        evaluation.golden_refresh(root, s, "config_file", runner=worse)


def test_prompt_optimise_keeps_a_prompt_only_when_held_out_items_improve(tmp_path):
    from orchestrator import tuning
    root = _root(tmp_path)
    s = Settings.load(None, environ={})
    def runner(plan, ctx, settings, d):  # the stand-in model answers correctly only when told to be exact
        return _attempt(plan, "answer " + _n(ctx) if "BE EXACT" in ctx.static_prefix else "roughly")
    calls = []
    def reflect(prompt):
        calls.append(prompt)
        return "```\nSummarise the story. BE EXACT.\n```"
    rep = tuning.prompt_optimise(root, s, "newsletter_summary", max_metric_calls=40, runner=runner, reflect=reflect)
    assert calls and "BE EXACT" in rep["static_prefix"] and rep["test_means"]["gepa"] == 1.0 and rep["test_means"]["baseline"] == 0.0
    assert rep["recommendation"].startswith("adopt") and Path(rep["path"]).exists()
    assert rep["split"] == {"train": 8, "validation": 2, "test": 2}  # held-out items never seen during the search
    local = _root(tmp_path / "second", data_class="local_only")
    with pytest.raises(PermissionError, match="local_only"):
        tuning.prompt_optimise(local, s, "newsletter_summary", runner=runner, reflect=reflect)
    with pytest.raises(ValueError, match="at least 10"):
        tuning.split(list(range(9)))


def test_knob_tune_finds_a_better_value_and_refuses_circular_or_oversized_studies(tmp_path):
    from orchestrator import tuning
    root = _root(tmp_path, n=20)
    def runner(plan, ctx, settings, d):  # enough room for the answer only from 600 tokens
        return _attempt(plan, "answer " + _n(ctx) if ctx.max_output_tokens >= 600 else "cut off")
    study = root / "study.yaml"
    study.write_text(yaml.safe_dump({"name": "cap", "task_type": "newsletter_summary", "trials": 8, "holdout": 8,
                                     "knobs": [{"key": "template.max_output_tokens", "type": "int", "low": 300, "high": 900, "step": 50}]}))
    rep = tuning.knob_tune(root, root / "config" / "settings.yaml", study, runner=runner)
    assert rep["current"]["template.max_output_tokens"] == 450 and rep["best"]["template.max_output_tokens"] >= 600
    assert rep["held_out_mean"] == {"current": 0.0, "best": 1.0} and rep["recommendation"].startswith("change") and rep["p_value"] < 0.05
    (root / "config" / "golden" / "newsletter_summary" / "_golden.yaml").write_text(yaml.safe_dump({"template": "newsletter_v2", "score": "verifiers", "data_class": "cloud_allowed"}))
    study.write_text(yaml.safe_dump({"task_type": "newsletter_summary", "knobs": [{"key": "verification.title_match_min", "low": 0.3, "high": 0.9}]}))
    with pytest.raises(ValueError, match="does not change the output|produce the score"):
        tuning.knob_tune(root, root / "config" / "settings.yaml", study, runner=runner)
    study.write_text(yaml.safe_dump({"task_type": "newsletter_summary", "knobs": [{"key": "execution.local_temperature", "low": 0, "high": 1}] * 5}))
    with pytest.raises(ValueError, match="four"):
        tuning.load_study(study)


def test_evaluation_spend_respects_the_day_cap_even_with_approve(tmp_path):
    root = _root(tmp_path)
    (root / "runs").mkdir(exist_ok=True)
    (root / "runs" / "plan_trace.jsonl").write_text(json.dumps({"act_cost": 24.9, "recorded_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                                                                "task_id": "x", "plan_id": "C2:x:k1"}) + "\n")
    s = Settings.load(None, environ={BY_KEY["budget.per_day_gbp"].env_name(): "25", "LFO_TIMEZONE": "UTC", "POSTGRES_HOST": "127.0.0.1", "POSTGRES_HOST_PORT": "1"})
    with pytest.raises(PermissionError, match="day cap"):
        evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("C2:claude-code-sonnet:medium:k1", "C2", "claude-code-sonnet", 0.15, "medium")],
                            runner=lambda *a: pytest.fail("must not run"), approve=True)


def test_a_subscription_limit_trips_the_breaker_and_errored_plans_never_become_quality(tmp_path):
    from orchestrator.breaker import read_state
    from orchestrator.claude_code import ProviderLimit
    root = _root(tmp_path)
    s = Settings.load(None, environ={})
    def limited(plan, ctx, settings, d):
        raise ProviderLimit("You've hit your session limit")
    with pytest.raises(ProviderLimit):
        evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("L0:local-l0-placeholder:k1")], runner=limited)
    assert read_state(root)["tripped"] and list((root / "runs" / "bakeoff").glob("*.partial.json")) == []
    flaky = lambda plan, ctx, settings, d: (_ for _ in ()).throw(RuntimeError("engine down")) if _n(ctx) == "3" else _attempt(plan, "answer " + _n(ctx))
    evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("L0:local-l0-placeholder:k1")], runner=flaky)
    assert evaluation.golden_cells(root) == {}  # one errored call: the plan's figure is not used for routing
    (root / "runs" / "bakeoff" / "broken-latest.json").write_text("{half a fi")
    assert evaluation.golden_cells(root) == {}  # an unreadable file is skipped, not fatal


def test_golden_refresh_runs_tool_winners_with_the_tool_and_keeps_evidence_when_calls_error(tmp_path, monkeypatch):
    from orchestrator import executor
    root = _root(tmp_path)
    s = Settings.load(None, environ={})
    good = lambda plan, ctx, settings, d: _attempt(plan, "answer " + _n(ctx))
    evaluation.bake_off(root, s, "newsletter_summary", plans=[_plan("L-1:tool:fake:k1", "L-1", "tool:fake")], runner=good)
    seen = {}
    monkeypatch.setattr(executor, "tool_for_task_type", lambda tt, r, st: seen.setdefault("tool", "the-tool"))
    monkeypatch.setattr(evaluation, "default_runner", lambda r, tool=None: seen.update(runner_tool=tool) or good)
    out = evaluation.golden_refresh(root, s, "newsletter_summary")
    assert seen["runner_tool"] == "the-tool" and out["plans"]["L-1:tool:fake:k1"]["verdict"] == "no detectable change"
    before = json.loads((root / "runs" / "bakeoff" / "newsletter_summary-latest.json").read_text())["rows"]
    broken = lambda plan, ctx, settings, d: (_ for _ in ()).throw(RuntimeError("tool missing"))
    out = evaluation.golden_refresh(root, s, "newsletter_summary", runner=broken)
    assert out["plans"]["L-1:tool:fake:k1"]["verdict"].startswith("not comparable")
    assert json.loads((root / "runs" / "bakeoff" / "newsletter_summary-latest.json").read_text())["rows"] == before


def test_cloud_reflection_refuses_cloud_after_approval_items(tmp_path):
    from orchestrator import tuning
    root = _root(tmp_path, data_class="cloud_after_approval")
    with pytest.raises(PermissionError, match="not cloud_allowed"):
        tuning.prompt_optimise(root, Settings.load(None, environ={}), "newsletter_summary", runner=lambda *a: None, reflect=lambda p: "")


def test_knobs_without_effect_are_refused(tmp_path):
    from orchestrator import tuning
    for key in ("execution.local_temperature", "routing.max_model_steps_per_tier", "template.k_local"):
        study = tmp_path / "s.yaml"
        study.write_text(yaml.safe_dump({"task_type": "newsletter_summary", "knobs": [{"key": key, "low": 0, "high": 2}]}))
        with pytest.raises(ValueError, match="does not change the output|not tunable"):
            tuning.load_study(study)


def test_golden_source_names_its_tool_project_by_placeholder(tmp_path):
    # found 14 September 2026: the newsletter golden set named its tool's folder with the stage prefix, which changed that night
    root = _root(tmp_path)
    manifest = yaml.safe_load((Path(__file__).resolve().parent.parent / "config" / "golden" / "newsletter_summary" / "_golden.yaml").read_text())
    assert manifest["source"]["path"].startswith("{project:newsletter-extract}/")
    tools = tmp_path / "drive"
    clean = tools / "prodstable-newsletter-extract" / "data" / "clean" / "the-neuron"
    clean.mkdir(parents=True)
    for i in range(3):
        (clean / f"m{i}.txt").write_text(f"newsletter {i}")
    d = root / "config" / "golden" / "newsletter_summary"
    (d / "_golden.yaml").write_text(yaml.safe_dump({"template": "newsletter_v2", "score": "verifiers", "source": {"path": "{project:newsletter-extract}/data/clean", "pattern": "**/*.txt", "limit": 50}}))
    s = Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tools)})
    assert sum(1 for i in evaluation.load_golden(root, "newsletter_summary", s).items if i.path and "prodstable-newsletter-extract" in i.path) == 3
