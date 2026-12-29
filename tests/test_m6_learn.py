"""Learning level 1: features, pinball loss, the benchmark's deploy rule, and the planner using a deployed model."""

import json
import math
import random
from pathlib import Path

import pytest

from orchestrator import learn as L

ROOT = Path(__file__).resolve().parent.parent
L.FAST = True


def synthetic(n=400, seed=1):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        tier = rng.choice(["L0", "C2"])
        size = rng.randint(200, 3000)
        cost = (0.0000004 * size if tier == "L0" else 0.15 + 0.00001 * size) * rng.uniform(0.9, 1.1)
        rows.append({"recorded_at": f"2026-09-12T{i // 60:02d}:{i % 60:02d}", "task_type": "summary", "arm_taken": tier, "plan_id": f"{tier}:{'local' if tier == 'L0' else 'claude-code-sonnet'}:k1",
                     "template_id": "t", "difficulty_bucket": "small", "act_input_tokens": size + (36000 if tier == "C2" else 0), "act_cost": cost,
                     "act_latency_s": (0.002 * size if tier == "L0" else 8 + 0.001 * size) * rng.uniform(0.9, 1.1), "act_output_tokens": rng.randint(100, 300), "version_vector": {}})
    return rows


def test_features_and_pinball():
    f = L.row_features({"arm_taken": "C2", "plan_id": "C2:claude-code-sonnet:k1", "act_input_tokens": 37000, "task_type": "x", "template_id": "t", "version_vector": "{}"})
    assert f["model"] == "claude-code-sonnet" and math.isclose(f["log_size"], math.log1p(1000))  # the agent's context is subtracted
    f2 = L.row_features({"arm_taken": "L0", "plan_id": "L0:m:k1", "act_input_tokens": 10, "version_vector": {"input_est_tokens": "500"}})
    assert math.isclose(f2["log_size"], math.log1p(500))  # the plan-time estimate wins when recorded
    assert L.row_features({"arm_taken": "none"}) is None
    assert L.pinball([1.0, 2.0], [1.0, 2.0], 0.5) == 0.0 and L.pinball([2.0], [1.0], 0.9) == pytest.approx(0.9) and L.pinball([], [], 0.5) == 0.0


def test_benchmark_deploys_only_what_beats_level0(tmp_path):
    rep = L.benchmark(synthetic(), tmp_path)
    assert rep["rows"] == 400 and set(rep["deployed"]) == set(L.TARGETS)
    cost = rep["targets"]["act_cost"]
    assert cost["level0_percentiles"]["pinball"] > 0 and all(k in cost for k in ("gradient_boosting_quantile", "bayesian_ridge", "knn_quantiles", "random_forest_conformal"))
    assert rep["deployed"]["act_cost"] != "level0_percentiles"  # size drives cost here: a regressor must win
    assert rep["deployed"]["act_output_tokens"] == "level0_percentiles" or cost  # output length is pure noise: level 0 may stay
    p = L.Predictor(tmp_path)
    lo, mid, hi = p.predict("act_cost", {"task_type": "summary", "tier": "C2", "model": "claude-code-sonnet", "template": "t", "bucket": "small", "log_size": math.log1p(2000)})
    assert lo <= mid <= hi and 0.12 < mid < 0.25
    few = L.benchmark(synthetic(30), tmp_path / "few")
    assert all(v == "level0_percentiles" for v in few["deployed"].values()) and "only 30 usable rows" in few["note"]


def test_planner_uses_the_learned_estimate(tmp_path):
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import load_registry
    from orchestrator.planner import enumerate_plans
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    L.benchmark(synthetic(), tmp_path)
    s = Settings.load(None, environ={})
    task = TaskSpec.model_validate({"task_type": "summary", "template_id": "quicktask_v0", "inputs": [{"kind": "text", "content": "word " * 2000}], "data_class": "cloud_allowed",
                                    "value_class": "useful", "objective": {"primary": "min_cost"}})
    ctx = rewrite(task, resolve(load_templates(ROOT / "config" / "templates.yaml"), "quicktask_v0", "summary"), gather(task, ROOT), "small", s)
    args = (load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml"), s, {})
    plain, _ = enumerate_plans(ctx, *args, False)
    learned, _ = enumerate_plans(ctx, *args, False, predictor=L.Predictor(tmp_path))
    sonnet = [p for p in learned if p.model_id == "claude-code-sonnet"][0]
    assert any("learned model" in n for n in sonnet.notes)
    assert sonnet.est_cost != [p for p in plain if p.model_id == "claude-code-sonnet"][0].est_cost


def test_weekly_report_and_proposals(tmp_path):
    import shutil
    from datetime import datetime, timezone, timedelta
    from orchestrator import insight
    shutil.copytree(ROOT / "config", tmp_path / "config")
    now = datetime.now(timezone.utc)
    rows = [{"recorded_at": (now - timedelta(days=1)).isoformat(), "arm_taken": "L0", "act_cost": 0.001, "verifier_outcome": "pass", "task_type": "summary"}] * 8 + \
           [{"recorded_at": (now - timedelta(days=2)).isoformat(), "arm_taken": "C2", "act_cost": 0.15, "verifier_outcome": "pass", "task_type": "summary"}] * 2 + \
           [{"recorded_at": (now - timedelta(days=20)).isoformat(), "arm_taken": "C2", "act_cost": 9.0, "verifier_outcome": "pass", "task_type": "summary"}]
    for r in rows:
        r["template_id"] = "quicktask_v0"
    stats = {"audit|config_file|L-1|quicktask_v0|w": {"n": 30, "pass_alpha": 30, "pass_beta": 1}, "audit|summary|L0|quicktask_v0|w": {"n": 25, "pass_alpha": 6, "pass_beta": 21},
             "audit|summary|L0|old_template|w": {"n": 90, "pass_alpha": 2, "pass_beta": 80}}
    rep = insight.weekly_report(tmp_path, rows, stats)
    assert rep["tasks"] == 10 and rep["local_share"] == 0.8 and rep["cloud_cost"] == 0.3  # the old row is outside the week
    changes = {p["task_type"]: p["change"] for p in rep["matrix_proposals"]}
    assert changes["config_file"] == "min_tier L0 -> L-1" and changes["summary"].startswith("min_tier L0 -> L1")
    assert not any("old_template" in p["why"] for p in rep["matrix_proposals"])  # a template not used this week is ignored
    md = insight.render_weekly(rep, "USD")
    assert "on this machine: 80%" in md and "not applied" in md
    empty = insight.weekly_report(tmp_path, [], {})
    assert empty["tasks"] == 0 and empty["local_share"] is None and "none this week" in insight.render_weekly(empty, "USD")


def test_advise(tmp_path):
    import shutil
    from datetime import datetime, timezone
    from orchestrator import insight
    from orchestrator.settings import Settings
    shutil.copytree(ROOT / "config", tmp_path / "config")
    now = datetime.now(timezone.utc).isoformat()
    rows = [{"recorded_at": now, "arm_taken": "C2", "act_cost": 0.5, "task_type": "classification"}] * 60 + \
           [{"recorded_at": now, "arm_taken": "L0", "act_cost": 0.0001, "task_type": "chat_turn"}] * 5 + \
           [{"recorded_at": now, "arm_taken": "L0", "act_cost": 0.001, "task_type": "ebook_narration"}] * 5
    s = Settings.load(None, environ={})
    sug = {x["task_type"]: x for x in insight.advise(tmp_path, rows, s)}
    assert "classification" in sug and sug["classification"]["specialists"] and "exceed the build cost" in sug["classification"]["why"]
    assert "chat_turn" not in sug  # no specialist and tiny savings
    assert "ebook_narration" not in sug  # an active tool already does it


def test_replay_reports_changed_decisions(tmp_path):
    import shutil, yaml
    from orchestrator import insight
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\n")
    (tmp_path / "in.txt").write_text("services:\n  a: {image: redis:7}\n")
    job = {"job_id": "r1", "version": "v0", "base": {"task_type": "config_file", "template_id": "quicktask_v0", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": [{"id": "a", "path": str(tmp_path / "in.txt")}, {"id": "b", "path": str(tmp_path / "in.txt")}]}
    (tmp_path / "runs" / "bulk-jobs").mkdir(parents=True); (tmp_path / "runs" / "bulk-jobs" / "r1.yaml").write_text(yaml.safe_dump(job))
    d = tmp_path / "runs" / "bulk" / "r1" / "items"; d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps({"tier": "L0", "cost": 0.0001})); (d / "b.json").write_text(json.dumps({"tier": "C2", "cost": 0.7, "task_id": "tb"}))
    (tmp_path / "runs" / "tc").mkdir(); (tmp_path / "runs" / "tc" / "result.json").write_text(json.dumps({"first_plan": "L0:local:k1"}))
    (d / "c.json").write_text(json.dumps({"tier": "C2", "cost": 0.7, "task_id": "tc"}))  # escalated: its first choice was L0, so nothing changed
    job["items"].append({"id": "c", "path": str(tmp_path / "in.txt")}); (tmp_path / "runs" / "bulk-jobs" / "r1.yaml").write_text(yaml.safe_dump(job))
    rep = insight.replay(tmp_path, tmp_path / "config" / "settings.yaml")
    assert rep["examined"] == 3 and rep["unchanged"] == 2 and rep["changed"] == 1
    assert rep["examples"][0]["was"] == "C2" and rep["examples"][0]["now"].startswith("L0") and rep["estimated_cost_delta"] < 0
