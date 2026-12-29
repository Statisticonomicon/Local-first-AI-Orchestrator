"""Chat tags, breaker CUSUM, verifier calibration, result envelope, API auth."""

import json
from pathlib import Path

import pytest

from orchestrator.breaker import check, cusum, read_state, write_state
from orchestrator.tags import parse, taskspec_from_text

ROOT = Path(__file__).resolve().parent.parent


def test_tags_parse_and_defaults():
    clean, f = parse("Write a compose service #local #cheap #critical please")
    assert clean == "Write a compose service please" and f == {"overrides": "local", "objective": "min_cost", "value": "critical"}
    t = taskspec_from_text("Summarise this #fast")
    assert t.data_class.value == "local_only" and t.objective.primary.value == "max_speed" and t.lane.value == "interactive"


def test_tags_edge_and_failure():
    clean, f = parse("no tags here, and #unknown stays")
    assert "#unknown" in clean and f == {}
    with pytest.raises(ValueError):
        taskspec_from_text("#cheap #local")  # nothing left
    with pytest.raises(ValueError):
        taskspec_from_text("x #localonly #opus")  # cloud override outside local_only


def test_cusum_math():
    assert cusum([0, 0, 0, 0], k=0.1, h=3.0) == (0.0, False, None)
    s, tripped, at = cusum([1, 1, 1, 1], k=0.1, h=3.0)
    assert tripped and at == 3 and s == pytest.approx(3.6)
    s, tripped, _ = cusum([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], k=0.1, h=3.0)
    assert not tripped and s == pytest.approx(0.0)
    with pytest.raises(ValueError):
        cusum([2], 0.1, 3.0)


def test_breaker_stays_tripped_until_reset(tmp_path):
    st = check(tmp_path, [1, 1, 1, 1], 0.1, 3.0)
    assert st["tripped"]
    st = check(tmp_path, [0, 0, 0], 0.1, 3.0)
    assert st["tripped"]  # evidence does not vanish
    write_state(tmp_path, False, "manual reset: verifier fixed")
    assert not read_state(tmp_path)["tripped"]


def test_verifier_calibration_on_labelled_items(tmp_path):
    import shutil
    from orchestrator.jobs_impl import verifier_calibrate
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\n")
    tables = verifier_calibrate(tmp_path, "config_file")
    assert tables["compose_config"]["false_accept_rate"] < 0.5 and tables["compose_config"]["sensitivity"] == 1.0
    assert tables["nonempty"]["false_accept_rate"] > 0.5  # nonempty accepts almost every wrong output: a screener, never an adjudicator
    assert (tmp_path / "runs" / "verifier-tables.json").exists()


def test_api_requires_token(monkeypatch):
    from orchestrator import api
    monkeypatch.setenv("LFO_API_TOKEN", "")
    with pytest.raises(SystemExit):
        api.serve("127.0.0.1", 0)


def test_provider_429_trips_breaker(tmp_path, monkeypatch):
    import shutil, urllib.error
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    import yaml
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nLFO_KEY_LOCAL_ONLY=sk-x\n")
    monkeypatch.setenv("LFO_KEY_LOCAL_ONLY", "sk-x")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")  # no database: the trace falls back to JSONL
    task = TaskSpec.model_validate(yaml.safe_load((ROOT / "config" / "examples" / "taskspec-redis-service.yaml").read_text()))

    def refuse(*a, **k):
        raise urllib.error.HTTPError("http://x", 429, "Too Many Requests", {}, None)

    with pytest.raises(urllib.error.HTTPError):
        run_task(task, tmp_path, Settings.load(None, environ={}), call=refuse, rng=__import__("random").Random(1))
    assert read_state(tmp_path)["tripped"] and "429" in read_state(tmp_path)["reason"]
    with pytest.raises(RuntimeError, match="breaker is open"):
        run_task(task, tmp_path, Settings.load(None, environ={}), call=refuse, rng=__import__("random").Random(1))
    assert run_task.__defaults__ is not None  # force= exists as an escape hatch


def test_verifier_tables_cap_samples():
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import load_registry
    from orchestrator.planner import enumerate_plans
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    import yaml
    s = Settings.load(None, environ={})
    task = TaskSpec.model_validate(yaml.safe_load((ROOT / "config" / "examples" / "taskspec-redis-service.yaml").read_text()))
    tpl = resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type)
    ctx = rewrite(task, tpl, gather(task, ROOT), "small", s)
    matrix, profile, registry = load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml")
    plans, _ = enumerate_plans(ctx, matrix, profile, registry, s, {}, False)
    assert max(p.k for p in plans) == tpl.k_local  # no tables: the template's sample count stands
    leaky = {"__verifier_tables__": {"config_file": {"__combined__": {"false_accept_rate": 0.2}}}}
    plans, reasons = enumerate_plans(ctx, matrix, profile, registry, s, leaky, False)
    assert max(p.k for p in plans) == 1 and any("cap samples at k=1" in r for r in reasons)
    tight = {"__verifier_tables__": {"config_file": {"__combined__": {"false_accept_rate": 0.0}}}}
    plans, _ = enumerate_plans(ctx, matrix, profile, registry, s, tight, False)
    assert max(p.k for p in plans) == tpl.k_local
