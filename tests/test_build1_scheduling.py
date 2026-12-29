"""Scheduling policy pieces that matter most on Build 1: leases per card group and for the cloud, model grouping,
the swap-time log. The hardware does not exist yet; these run against its profile."""

import json
from pathlib import Path

import pytest

from orchestrator import residency
from orchestrator.hardware_profile import load_profile
from orchestrator.scheduler import cloud_lease, group_by_model, lane_limits
from types import SimpleNamespace

from orchestrator.settings import Settings

ROOT = Path(__file__).resolve().parent.parent


def test_build1_leases():
    s = Settings.load(None, environ={})
    prof = load_profile(ROOT / "config" / "hardware-profiles" / "build1.yaml")
    night, day = lane_limits("night", prof, s), lane_limits("day", prof, s)
    assert night["gpu-2"] == 1 and night["gpu-0-1"] == 1  # the fast card and the NVLink pair are separate leases
    assert night["cloud-c2"] == 2 and night["cloud-c1"] == 4 and night["lane-batch"] == 4 and day["lane-batch"] == 1


def test_group_by_model_keeps_order_inside_groups():
    items = [{"id": i, "m": m} for i, m in enumerate(["a", "b", "a", None, "b", "a"])]
    out = group_by_model(items, lambda it: it["m"])
    assert [it["id"] for it in out] == [0, 2, 5, 1, 4, 3]
    assert group_by_model([], lambda it: None) == []


def test_cloud_lease_is_a_no_op_without_the_workflow_server(monkeypatch):
    monkeypatch.delenv("PREFECT_API_URL", raising=False)
    with cloud_lease("C2"):
        pass
    with cloud_lease("L0"):
        pass


def test_swap_log(tmp_path):
    import json
    for secs in (40.0, 80.0):
        residency.log_swap(tmp_path, "resume", secs, "m")
    residency.log_swap(tmp_path, "pause", 2.0)
    rows = [json.loads(l) for l in (tmp_path / "runs" / "residency-log.jsonl").read_text().splitlines()]
    assert [(r["action"], r["seconds"], r["model"]) for r in rows] == [("resume", 40.0, "m"), ("resume", 80.0, "m"), ("pause", 2.0, "")]


def test_a_flag_without_its_value_is_a_usage_error_not_a_stack_trace(capsys):
    from orchestrator.__main__ import flag, run_cli
    assert flag(["--provider", "openai"], "--provider") == "openai" and flag([], "--provider", "anthropic") == "anthropic"
    assert run_cli(["lfo", "release", "build", "--version"]) == 2 and "--version needs a value" in capsys.readouterr().out


def test_build1_overlay_is_valid_compose():
    import subprocess
    r = subprocess.run(["docker", "compose", "--env-file", str(ROOT / ".env.example"), "-f", str(ROOT / "docker" / "compose.yaml"), "-f", str(ROOT / "docker" / "compose.build1.yaml"),
                        "--profile", "gpu", "config", "--quiet"], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 and "Cannot connect" in r.stderr:
        pytest.skip("docker unavailable")
    assert r.returncode == 0, r.stderr[-400:]


def test_bulk_run_groups_items_by_the_planned_model(tmp_path):
    from types import SimpleNamespace
    from orchestrator.bulk import run_bulk
    job = {"job_id": "g", "version": "v0", "base": {"task_type": "summary", "template_id": "quicktask_v0"}, "items": [{"id": f"i{k}", "content": f"c{k}"} for k in range(5)]}
    ran = []
    def run_one(task):
        ran.append(task.task_id.split("-")[-1])
        return SimpleNamespace(passed=True, output_path=Path("/tmp/x"), task=task, final=SimpleNamespace(plan=SimpleNamespace(tier="L0"), verdicts=[]), attempts=[SimpleNamespace(cost=0.0)])
    s = Settings.load(None, environ={})
    run_bulk({**job, "base": {**job["base"], "data_class": "local_only", "value_class": "useful", "objective": {"primary": "min_cost"}}}, tmp_path, s, run_one,
             model_of=lambda item: "m1" if item["id"] in ("i1", "i3") else "m0")
    assert ran == ["i0", "i2", "i4", "i1", "i3"]


def test_a_job_snapshot_isolates_it_from_config_edits(tmp_path, monkeypatch):
    import shutil
    from orchestrator import configdir
    shutil.copytree(Path(__file__).resolve().parent.parent / "config", tmp_path / "config")
    # setenv (not delenv) so pytest removes the variable afterwards: snapshot_for_job sets it for the whole process,
    # and delenv of an unset variable records nothing to undo, which leaked the snapshot into later tests
    monkeypatch.setenv(configdir.ENV, "")
    assert configdir.config_dir(tmp_path) == tmp_path / "config"
    snap = configdir.snapshot_for_job(tmp_path, "job-a")
    (tmp_path / "config" / "models.yaml").write_text("version: 0\nmodels: [{id: broken, provider: nobody}]\n")  # an edit mid-job
    from orchestrator.models import load_registry
    assert load_registry(configdir.config_dir(tmp_path) / "models.yaml").get("claude-code-sonnet")  # the job still reads its copy
    (snap / "marker").write_text("first run still reads this folder")
    again = configdir.snapshot_for_job(tmp_path, "job-a")  # a resubmit takes a fresh copy, including the edit
    assert again != snap and "broken" in (again / "models.yaml").read_text()
    assert (snap / "marker").exists() and "broken" not in (snap / "models.yaml").read_text()  # the first run's copy is untouched
    with pytest.raises(ValueError):
        configdir.snapshot_for_job(tmp_path, "../escape")
    with pytest.raises(FileNotFoundError):
        configdir.snapshot_for_job(tmp_path / "nowhere", "job-b")


def test_night_copies_policy():
    from orchestrator.hardware_profile import load_profile
    from orchestrator.scheduler import copy_gpus
    root = Path(__file__).resolve().parent.parent / "config" / "hardware-profiles"
    build1, dev = load_profile(root / "build1.yaml"), load_profile(root / "dev-rtx2060.yaml")
    s = Settings.load(None, environ={})
    assert copy_gpus("night", build1, 3.0, s) == [0, 1]  # the batch lane's cards; the interactive card stays free
    assert copy_gpus("day", build1, 3.0, s) == []
    assert copy_gpus("night", build1, 12.0, s) == []  # not a small model
    assert copy_gpus("night", build1, None, s) == []  # memory need not declared: no guessing
    assert copy_gpus("night", dev, 3.0, s) == []  # one card: nothing to copy onto
    both = Settings.load(None, environ={"LFO_SCHEDULER_NIGHT_COPIES_USE_INTERACTIVE_GPU": "true"})
    assert copy_gpus("night", build1, 3.0, both) == [0, 1, 2]


def test_night_copies_split_inputs_pin_each_card_and_merge(tmp_path):
    import threading
    from orchestrator.toolrun import run_tool_batch_copies
    from orchestrator.tools import Contract, ToolRow
    tool = ToolRow(id="ocr", project="ocr", kind="script", task_types=["x"], status="active",
                   contract=Contract(command="fake {input_dir} {output}", inputs="images", outputs="page format", gpu="exclusive", batch=True, vram_gb=3))
    imgs = []
    for i in range(5):
        (tmp_path / f"l{i}.jpg").write_bytes(b"x"); imgs.append(str(tmp_path / f"l{i}.jpg"))
    seen, lock = {}, threading.Lock()
    def fake_run(args, cwd=None, env=None, **kw):
        inp, out = Path(args[1]), Path(args[2])
        stems = sorted(p.stem for p in inp.iterdir())
        with lock:
            seen[env["CUDA_VISIBLE_DEVICES"]] = stems
        out.write_text("".join(f"## {s}\ntext of {s}\n" for s in stems))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    pages, _ = run_tool_batch_copies(tool, tmp_path, imgs, tmp_path / "work", [0, 1], run=fake_run)
    assert seen == {"0": ["l0", "l2", "l4"], "1": ["l1", "l3"]} and sorted(pages) == [f"l{i}" for i in range(5)]
    def failing(args, cwd=None, env=None, **kw):
        if env["CUDA_VISIBLE_DEVICES"] == "1":
            return SimpleNamespace(returncode=3, stdout="", stderr="out of memory")
        return fake_run(args, cwd=cwd, env=env)
    with pytest.raises(RuntimeError, match="GPU 1"):
        run_tool_batch_copies(tool, tmp_path, imgs, tmp_path / "work2", [0, 1], run=failing)


def test_run_with_only_flags_is_a_usage_error(capsys):
    """Found by the 13 September 2026 review: `lfo run --approve` (the file forgotten) stopped with an IndexError."""
    from orchestrator.__main__ import run_cli
    assert run_cli(["lfo", "run", "--approve"]) == 2 and "run needs a TaskSpec file" in capsys.readouterr().out


def test_install_refuses_a_python_older_than_3_12(tmp_path):
    """Found by the 13 September 2026 review: the code needs Python 3.12 (insight.py's nested f-strings), the docs say so,
    but install.sh did not check, so an older Python failed later with a SyntaxError in the self-test. A copy of the
    script runs in an empty folder with a fake python3 that reports 3.10, so nothing here is touched."""
    import os, shutil, subprocess
    shutil.copy(ROOT / "install.sh", tmp_path / "install.sh")
    fake = tmp_path / "bin"; fake.mkdir()
    (fake / "python3").write_text('#!/bin/sh\n[ "$1" = "--version" ] && { echo "Python 3.10.12"; exit 0; }\n'
                                  '[ "$1" = "-c" ] && exit 1\nexit 0\n')
    (fake / "python3").chmod(0o755)
    r = subprocess.run(["bash", str(tmp_path / "install.sh")], capture_output=True, text=True, timeout=60, env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"})
    assert r.returncode != 0 and "3.12" in r.stderr and "Python 3.10.12" in r.stderr, r.stderr
    assert not (tmp_path / ".venv").exists() and not (tmp_path / ".env").exists()  # refused before anything was made
