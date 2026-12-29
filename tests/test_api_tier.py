"""The API tier without a key: the switch's edits, the C1 execution path, the judge, and the Batches client, all with
fakes. Live tests wait for the owner's key."""

import io
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
ENV = {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d", "LFO_KEY_CLOUD_ALLOWED": "sk-cloud", "LFO_KEY_LOCAL_ONLY": "sk-local",
       "ANTHROPIC_API_KEY": "sk-ant-test", "LITELLM_MASTER_KEY": "m"}


@pytest.fixture()
def root(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "docker" / "litellm").mkdir(parents=True)
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    for k in ("LFO_KEY_CLOUD_ALLOWED", "LFO_KEY_LOCAL_ONLY"):
        monkeypatch.setenv(k, ENV[k])
    return tmp_path


def test_switch_edits_models_profile_config_and_keys(root):
    from orchestrator import apitier
    from orchestrator.models import load_registry
    assert apitier.status(root, ENV)["models"]["anthropic-haiku-4-5"] == "dormant"
    posts, runs = [], []
    lines = apitier.switch(root, ENV, True, run=lambda *a, **k: runs.append(a) or SimpleNamespace(returncode=0, stdout="", stderr=""),
                           post=lambda base, path, tok, body: posts.append(body) or (200, {}), call=lambda *a, **k: {"text": "ok", "tokens_in": 9, "tokens_out": 1})
    reg = load_registry(root / "config" / "models.yaml")
    assert all(m.status == "active" for m in reg.models if m.provider == "anthropic") and all(m.status == "dormant" for m in reg.models if m.provider == "openai")
    assert "anthropic/claude-haiku-4-5-20251001" in (root / "docker" / "litellm" / "config.yaml").read_text()
    assert "status: active" in [l for l in (root / "config" / "hardware-profiles" / "dev-rtx2060.yaml").read_text().splitlines() if l.strip().startswith("C1:")][0]
    cloud = [p for p in posts if p["key"] == "sk-cloud"][0]
    local = [p for p in posts if p["key"] == "sk-local"][0]
    assert "anthropic-sonnet-5" in cloud["models"] and not any(m.startswith("anthropic") for m in local["models"])  # the privacy gate holds
    assert any("test call" in l for l in lines)
    # the config file is a bind mount: `up -d` keeps a running gateway on the old model list (found live 14 September 2026)
    assert any("litellm" in cmd[0] and "--force-recreate" in cmd[0] for cmd in runs)
    apitier.switch(root, ENV, False, run=lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""), post=lambda *a: (200, {}))
    assert all(m.status == "dormant" for m in load_registry(root / "config" / "models.yaml").models if m.provider == "anthropic")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        apitier.switch(root, {**ENV, "ANTHROPIC_API_KEY": ""}, True)


def test_c1_plans_run_through_the_gateway_and_cost_list_price(root):
    from orchestrator import apitier
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    apitier.set_status(root / "config" / "models.yaml", "anthropic", "active")
    apitier.set_profile_c1(root / "config" / "hardware-profiles" / "dev-rtx2060.yaml", "active")
    calls = []
    good = json.dumps({"title": "x words here", "date": "d", "source": "s", "key_points": ["a", "b", "c"]})
    def fake(base, key, model, system, user, max_tokens, temperature, **kw):
        calls.append((key, model, temperature))
        return {"text": good if model.startswith("anthropic") else "not json", "tokens_in": 1000, "tokens_out": 200}
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v2", "inputs": [{"kind": "text", "content": "x words here"}], "data_class": "cloud_allowed",
                                    "value_class": "useful", "objective": {"primary": "min_cost"}, "overrides": {"decompose": False}})
    s = Settings.load(root / "config" / "settings.yaml")
    res = run_task(task, root, s, rng=__import__("random").Random(1), call=fake, cc_run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("C2 must not run")), spent_today=0.0, spent_month=0.0)
    c1 = [a for a in res.attempts if a.plan.tier == "C1"]
    assert res.passed and c1 and c1[0].plan.model_id == "anthropic-haiku-4-5"  # after the local failures, the cheapest cloud call is the API's Haiku
    assert calls[-1][0] == "sk-cloud" and c1[0].cost == pytest.approx(1000 / 1e6 * 1 + 200 / 1e6 * 5)
    local = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id + "-l", "data_class": "local_only"})
    from orchestrator.capability_matrix import explain, load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.models import load_registry
    ex = explain(local, load_matrix(root / "config" / "capability-matrix.yaml"), load_profile(root / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(root / "config" / "models.yaml"))
    assert "C1" not in ex.chain  # the data-class gate removes the API tier for local_only


def test_judge_and_agreement(root):
    from orchestrator import judge
    from orchestrator.settings import Settings
    job = {"job_id": "jj", "version": "v0", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": []}
    (root / "runs" / "bulk-jobs").mkdir(parents=True); (root / "runs" / "bulk-jobs" / "jj.yaml").write_text(yaml.safe_dump(job))
    items = root / "runs" / "bulk" / "jj" / "items"; items.mkdir(parents=True)
    ratings = []
    for i in range(6):
        (root / f"in{i}.txt").write_text(f"input {i}")
        (root / "runs" / f"t{i}").mkdir(parents=True); (root / "runs" / f"t{i}" / "output.txt").write_text(f"output {i}")
        (items / f"i{i}.json").write_text(json.dumps({"passed": True, "output": f"runs/t{i}/output.txt", "input": str(root / f"in{i}.txt")}))
        ratings.append({"item": f"i{i}", "rating": "pass" if i < 4 else "fail"})
    (root / "runs" / "bulk" / "jj" / "audit.json").write_text(json.dumps({"ratings": ratings}))
    verdict = lambda base, key, model, system, user, mt, t, **k: {"text": json.dumps({"verdict": "fail" if "output 5" in user or "output 3" in user else "pass", "reason": "r"}), "tokens_in": 500, "tokens_out": 20}
    out = judge.judge_job(root, "jj", 10, "anthropic-haiku-4-5", Settings.load(root / "config" / "settings.yaml"), ENV, call=verdict)
    assert out["judged_now"] == 6 and out["cost"] > 0
    assert judge.judge_job(root, "jj", 10, "anthropic-haiku-4-5", Settings.load(root / "config" / "settings.yaml"), ENV, call=verdict)["judged_now"] == 0  # nothing judged twice
    ag = judge.agreement(root)
    assert ag["n"] == 6 and ag["both_pass"] == 3 and ag["both_fail"] == 1 and ag["judge_fail_audit_pass"] == 1 and ag["judge_pass_audit_fail"] == 1 and ag["agreement"] == pytest.approx(4 / 6, abs=1e-3) and ag["false_pass_rate"] == 0.5
    job["base"]["data_class"] = "local_only"; (root / "runs" / "bulk-jobs" / "jj.yaml").write_text(yaml.safe_dump(job))
    with pytest.raises(PermissionError):
        judge.judge_job(root, "jj", 1, "anthropic-haiku-4-5", Settings.load(root / "config" / "settings.yaml"), ENV, call=verdict)


def test_batches_submit_and_collect(root):
    from orchestrator import batches
    from orchestrator.settings import Settings
    for i in range(3):
        (root / f"n{i}.txt").write_text(f"source: The Neuron\ndate: d\nsubject: s\n\n😺 Heading {i}\nbody {i}")
    job = {"job_id": "bb", "version": "v0", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": [{"id": f"item.{i}", "path": str(root / f"n{i}.txt")} for i in range(3)]}
    (root / "runs" / "bulk-jobs").mkdir(parents=True); (root / "runs" / "bulk-jobs" / "bb.yaml").write_text(yaml.safe_dump(job))
    sent = {}
    def opener(req, timeout=0):
        url, method = req.full_url, req.get_method()
        assert req.headers["X-api-key"] == "sk-ant-test" and req.headers["Anthropic-version"] == "2023-06-01"
        if method == "POST":
            sent["body"] = json.loads(req.data)
            return io.BytesIO(json.dumps({"id": "msgbatch_1", "processing_status": "in_progress"}).encode())
        if url.endswith("/msgbatch_1"):
            return io.BytesIO(json.dumps({"id": "msgbatch_1", "processing_status": "ended", "request_counts": {"succeeded": 2, "errored": 1}, "results_url": "https://x/results"}).encode())
        lines = []
        for r in sent["body"]["requests"]:
            if r["custom_id"].endswith("2"):
                lines.append({"custom_id": r["custom_id"], "result": {"type": "errored", "error": {"type": "overloaded_error"}}})
            else:
                n = r["custom_id"][-1]
                text = json.dumps({"title": f"Heading {n}", "date": "d", "source": "The Neuron", "key_points": ["a", "b", "c"]})
                lines.append({"custom_id": r["custom_id"], "result": {"type": "succeeded", "message": {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 400, "output_tokens": 80}}}})
        return io.BytesIO("\n".join(json.dumps(l) for l in lines).encode())
    s = Settings.load(root / "config" / "settings.yaml")
    out = batches.submit(root, job, "anthropic-haiku-4-5", s, ENV, opener=opener)
    assert out["submitted"] == 3 and sent["body"]["requests"][0]["custom_id"] == "item-0" and sent["body"]["requests"][0]["params"]["model"] == "claude-haiku-4-5-20251001"
    res = batches.collect(root, "msgbatch_1", s, ENV, opener=opener)
    assert res == {"batch_id": "msgbatch_1", "passed": 2, "failed_checks": 0, "not_answered": 1}
    rec = json.loads((root / "runs" / "bulk" / "bb" / "items" / "item.0.json").read_text())
    assert rec["tier"] == "C1" and rec["cost"] == pytest.approx(0.5 * (400 / 1e6 * 1 + 80 / 1e6 * 5)) and rec["passed"]
    assert not (root / "runs" / "bulk" / "bb" / "items" / "item.2.json").exists()  # not answered: still pending, not billed
    assert batches.submit(root, job, "anthropic-haiku-4-5", s, ENV, opener=opener)["submitted"] == 1  # only the pending item is resubmitted
    job["base"]["data_class"] = "local_only"
    with pytest.raises(PermissionError):
        batches.submit(root, job, "anthropic-haiku-4-5", s, ENV, opener=opener)


def test_bare_mode_passes_the_key_by_name(monkeypatch, tmp_path):
    from orchestrator import claude_code
    seen = {}
    def fake_run(args, **kw):
        seen["args"], seen["env"] = args, kw.get("env")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "ok text", "is_error": False, "total_cost_usd": 0.01, "usage": {}}), stderr="")
    monkeypatch.setattr(claude_code.subprocess, "run", fake_run)
    (tmp_path / "runs").mkdir()
    claude_code.run_in_container(tmp_path)("p", cwd=tmp_path / "runs", api_key="sk-secret")
    assert "--bare" in seen["args"] and "sk-secret" not in " ".join(seen["args"]) and seen["env"]["ANTHROPIC_API_KEY"] == "sk-secret"
    assert seen["args"][seen["args"].index("exec") + 1: seen["args"].index("exec") + 3] == ["-e", "ANTHROPIC_API_KEY"]


def test_batch_submit_is_held_to_the_spend_caps(root):
    """Found by the 13 September 2026 review: the estimate went in as 0.0, and Caps.admit allows any estimate of 0 at once."""
    from orchestrator import batches
    from orchestrator.settings import Settings
    (root / "n0.txt").write_text("source: The Neuron\ndate: d\nsubject: s\n\n😺 Heading\nbody")
    job = {"job_id": "bc", "version": "v0", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": [{"id": "item.0", "path": str(root / "n0.txt")}]}
    s = Settings.load(root / "config" / "settings.yaml")
    s.values["budget.per_day_gbp"] = 1e-9
    opener = lambda req, timeout=0: (_ for _ in ()).throw(AssertionError("nothing may be sent over the day cap"))
    with pytest.raises(PermissionError, match="day cap"):
        batches.submit(root, job, "anthropic-haiku-4-5", s, ENV, opener=opener)


def test_judge_spend_reaches_the_ledger(root, monkeypatch):
    """Found by the 13 September 2026 review: judge calls were tallied only inside one judge_job run, so the next run's
    caps and `lfo spend` did not see them."""
    from orchestrator import judge
    from orchestrator.settings import Settings
    from orchestrator.stats_store import read_traces_jsonl, spend_so_far
    monkeypatch.setenv("LFO_TIMEZONE", "UTC")
    job = {"job_id": "jl", "version": "v0", "base": {"task_type": "newsletter_summary", "template_id": "newsletter_v2", "data_class": "cloud_allowed", "value_class": "useful",
           "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": []}
    (root / "runs" / "bulk-jobs").mkdir(parents=True); (root / "runs" / "bulk-jobs" / "jl.yaml").write_text(yaml.safe_dump(job))
    items = root / "runs" / "bulk" / "jl" / "items"; items.mkdir(parents=True)
    for i in range(2):
        (items / f"i{i}.json").write_text(json.dumps({"passed": True, "output": "", "input": ""}))
    call = lambda *a, **k: {"text": json.dumps({"verdict": "pass", "reason": "r"}), "tokens_in": 500, "tokens_out": 20}
    out = judge.judge_job(root, "jl", 10, "anthropic-haiku-4-5", Settings.load(root / "config" / "settings.yaml"), ENV, call=call)
    rows = read_traces_jsonl(root / "runs" / "plan_trace.jsonl")
    assert len(rows) == 2 and {r["task_type"] for r in rows} == {"audit_judge"} and rows[0]["act_input_tokens"] == 500
    assert sum(r["act_cost"] for r in rows) == pytest.approx(out["cost"]) and out["cost"] > 0
    assert spend_so_far(root, ENV)[0] == pytest.approx(out["cost"])


def test_switch_on_rolls_back_when_the_test_call_fails(root):
    """Found by the 13 September 2026 review: a bad key left the models and C1 active behind the error, so every C1 task
    failed afterwards. codex_switch already rolled back; switch did not."""
    from orchestrator import apitier
    from orchestrator.models import load_registry
    ok = lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr="")
    def refused(*a, **k):
        raise RuntimeError("HTTP 401 invalid x-api-key")
    with pytest.raises(RuntimeError, match="401"):
        apitier.switch(root, ENV, True, run=ok, post=lambda *a: (200, {}), call=refused)
    assert all(m.status == "dormant" for m in load_registry(root / "config" / "models.yaml").models if m.provider == "anthropic")
    assert "status: dormant" in [l for l in (root / "config" / "hardware-profiles" / "dev-rtx2060.yaml").read_text().splitlines() if l.strip().startswith("C1:")][0]
    assert "anthropic/" not in (root / "docker" / "litellm" / "config.yaml").read_text()
    def gateway_down(args, **k):
        return SimpleNamespace(returncode=1, stdout="", stderr="cannot connect to the Docker daemon")
    with pytest.raises(RuntimeError, match="rollback also failed"):  # both failures named, nothing hidden
        apitier.switch(root, ENV, True, run=gateway_down, post=lambda *a: (200, {}), call=refused)
