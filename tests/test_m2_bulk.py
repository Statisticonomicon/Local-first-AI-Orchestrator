"""Scheduler modes and limits, bulk checkpoint and resume, ETA."""

import random
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace

import pytest

from orchestrator.bulk import item_key, item_task, load_job, run_bulk
from orchestrator.hardware_profile import load_profile
from orchestrator.scheduler import current_mode, eta_seconds, lane_limits
from orchestrator.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
S = Settings.load(None, environ={})
DEV = load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml")


def test_modes_and_limits():
    assert current_mode(datetime(2026, 9, 12, 12, 0), "07:00", "23:00") == "day"
    assert current_mode(datetime(2026, 9, 12, 23, 30), "07:00", "23:00") == "night"
    assert current_mode(datetime(2026, 9, 12, 2, 0), "22:00", "06:00") == "day"  # a window across midnight
    assert lane_limits("day", DEV, S)["lane-batch"] == 1 and lane_limits("night", DEV, S)["lane-batch"] == 4 and lane_limits("day", DEV, S)["gpu-0"] == 1


def test_eta_bootstrap():
    assert eta_seconds([], 3) == {"p50": None, "p90": None, "basis": 0}
    assert eta_seconds([2.0, 3.0], 0)["p50"] == 0.0
    e = eta_seconds([2.0, 2.0, 2.0], 5, rng=random.Random(1))
    assert e["p50"] == pytest.approx(10.0) and e["p90"] == pytest.approx(10.0)


def _fake_result(passed):
    return SimpleNamespace(passed=passed, output_path=Path("/tmp/x"), task=SimpleNamespace(task_id="t"),
                           final=SimpleNamespace(plan=SimpleNamespace(tier="L0"), verdicts=[]) if passed else None, attempts=[SimpleNamespace(cost=0.001)])


def test_bulk_checkpoint_and_resume(tmp_path):
    job = load_job(ROOT / "config" / "examples" / "bulk-redis-variants.yaml")
    calls = []

    def run_one(task):
        calls.append(task.task_id)
        return _fake_result(True)

    st = run_bulk(job, tmp_path, S, run_one, max_items=3)
    assert st["done"] == 3 and st["remaining"] == 3 and len(calls) == 3
    st = run_bulk(job, tmp_path, S, run_one)  # resume: the first three are cached
    assert st["skipped_cached"] == 3 and st["done"] == 3 and st["remaining"] == 0 and len(calls) == 6 and st["eta_s"]["p50"] == 0.0
    st = run_bulk(job, tmp_path, S, run_one, version="v1")  # a version change invalidates the cache
    assert st["skipped_cached"] == 0 and len(calls) == 12


def test_bulk_failed_item_is_retried_next_run(tmp_path):
    job = load_job(ROOT / "config" / "examples" / "bulk-redis-variants.yaml")
    outcomes = iter([False, True])
    st = run_bulk(job, tmp_path, S, lambda t: _fake_result(next(outcomes)), max_items=1)
    assert st["failed"] == 1
    st = run_bulk(job, tmp_path, S, lambda t: _fake_result(next(outcomes)), max_items=1)
    assert st["done"] == 1 and st["skipped_cached"] == 0


def test_job_file_validation(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("job_id: x\nbase: {}\nitems: [{id: a, content: 1}, {id: a, content: 2}]\n")
    with pytest.raises(ValueError):
        load_job(bad)
    assert item_key({"content": "a"}, {"template_id": "t"}, "v0") != item_key({"content": "a"}, {"template_id": "t"}, "v1")
    assert item_task(load_job(ROOT / "config" / "examples" / "bulk-redis-variants.yaml"), {"id": "z", "content": "hi"}).task_id == "redis-variants-demo-z"


def test_export_results(tmp_path):
    import json
    from orchestrator.bulk import export_results
    items = tmp_path / "runs" / "bulk" / "j" / "items"; items.mkdir(parents=True)
    for name, passed in (("a", True), ("b", False)):
        (tmp_path / "runs" / f"t-{name}").mkdir(parents=True)
        (tmp_path / "runs" / f"t-{name}" / "output.txt").write_text(f"out {name}")
        (items / f"{name}.json").write_text(json.dumps({"passed": passed, "output": f"/app/runs/t-{name}/output.txt", "input": f"/data/{name}.pdf", "tier": "L0", "cost": 0.001}))
    dest = tmp_path / "project" / "summaries"
    assert export_results(tmp_path, "j", dest, ".json") == {"job_id": "j", "exported": 1, "left_out": 1}
    assert (dest / "a.json").read_text() == "out a" and not (dest / "b.json").exists()
    assert export_results(tmp_path, "j", dest, ".json", include_deferred=True)["exported"] == 2  # a second export may overwrite its own files
    (dest / "c.json").write_text("mine")
    (items / "c.json").write_text(json.dumps({"passed": True, "output": "runs/t-a/output.txt", "input": "/data/c.pdf"}))
    with pytest.raises(FileExistsError):
        export_results(tmp_path, "j", dest, ".json")  # never overwrite a file an export did not write
    with pytest.raises(FileNotFoundError):
        export_results(tmp_path, "nope", dest)
