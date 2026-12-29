"""Page-format parsing, a tool batch run through a fake command, and the engine pause/resume through a fake docker."""
import json

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator import residency
from orchestrator.toolrun import parse_page_format, run_tool_batch
from orchestrator.tools import Contract, ToolRow

ROOT = Path(__file__).resolve().parent.parent


def test_parse_page_format():
    pages = parse_page_format("# title\n\n## line-000.jpg\nthe quick brown fox\n\n## line-001\nsecond page\nmore\n")
    assert pages == {"line-000": "the quick brown fox", "line-001": "second page\nmore"}
    assert parse_page_format("<!-- page: line-000 -->\nassuredness Bella\n\n---\n\n<!-- page: line-001.jpg -->\nsecond\n") == {"line-000": "assuredness Bella", "line-001": "second"}  # the OCR tool's format
    assert parse_page_format("") == {}
    assert parse_page_format("no headings at all") == {}


def _fake_tool(tmp_path) -> ToolRow:
    script = tmp_path / "fake-ocr.sh"
    script.write_text("#!/usr/bin/env bash\nset -e\nin=$1; out=$2\n: > \"$out\"\nfor f in \"$in\"/*; do s=$(basename \"$f\"); echo \"## ${s%.*}\" >> \"$out\"; echo \"text of $s\" >> \"$out\"; done\n")
    script.chmod(0o755)
    return ToolRow(id="fake", project="fake", kind="script", task_types=["handwriting_line_ocr"], status="active",
                   contract=Contract(command=f"{script} {{input_dir}} {{output}}", inputs="images", outputs="page format", gpu="none", batch=True))


def test_run_tool_batch(tmp_path):
    imgs = []
    for i in range(3):
        p = tmp_path / f"line-{i}.jpg"; p.write_bytes(b"x"); imgs.append(str(p))
    pages, took = run_tool_batch(_fake_tool(tmp_path), tmp_path, imgs, tmp_path / "work")
    assert pages == {"line-0": "text of line-0.jpg", "line-1": "text of line-1.jpg", "line-2": "text of line-2.jpg"} and took >= 0
    bad = _fake_tool(tmp_path); bad.contract.command = "false {input_dir} {output}"
    with pytest.raises(RuntimeError, match="failed"):
        run_tool_batch(bad, tmp_path, imgs, tmp_path / "work")
    silent = _fake_tool(tmp_path); silent.contract.command = "true {input_dir} {output}"
    with pytest.raises(RuntimeError, match="no output"):
        run_tool_batch(silent, tmp_path, imgs, tmp_path / "work")


def test_pause_and_resume_engine(tmp_path):
    (tmp_path / ".env").write_text("VLLM_HOST_PORT=8999\n")
    calls = []
    def fake_run(cmd, **kw):
        calls.append(cmd); return SimpleNamespace(returncode=0, stdout="", stderr="")
    assert residency.pause_engine(tmp_path, run=fake_run) >= 0 and calls[-1][-2:] == ["stop", "vllm"]
    assert residency.resume_engine(tmp_path, run=fake_run, health=lambda: True) >= 0 and calls[-1][-3:] == ["up", "-d", "vllm"]
    assert residency.engine_health_url(tmp_path) == "http://127.0.0.1:8999/health"
    def failing(cmd, **kw):
        return SimpleNamespace(returncode=1, stdout="", stderr="Cannot connect to the Docker daemon")
    with pytest.raises(RuntimeError, match="LFO_ON_HOST"):
        residency.pause_engine(tmp_path, run=failing)
    with pytest.raises(RuntimeError, match="did not become healthy"):
        residency.resume_engine(tmp_path, run=fake_run, wait_s=0, health=lambda: False)


def _ocr_job(tmp_path, n=3, garbage_at=None):
    imgs = tmp_path / "imgs"; imgs.mkdir()
    items = []
    for i in range(n):
        (imgs / f"line-{i}.jpg").write_bytes(b"\xff\xd8"); (imgs / f"line-{i}.txt").write_text("the quick brown fox\n")
        items.append({"id": f"line-{i}", "path": str(imgs / f"line-{i}.jpg")})
    script = tmp_path / "fake-ocr.sh"
    script.write_text("#!/usr/bin/env bash\nin=$1; out=$2; : > \"$out\"\nfor f in \"$in\"/*; do s=$(basename \"$f\"); echo \"## ${s%.*}\" >> \"$out\"; "
                      + (f"if [ \"${{s%.*}}\" = \"line-{garbage_at}\" ]; then echo 'xqzv brrk plom' >> \"$out\"; else " if garbage_at is not None else "")
                      + "echo 'the quick brown fox' >> \"$out\"" + ("; fi" if garbage_at is not None else "") + "\ndone\n")
    script.chmod(0o755)
    # the tool's project folder lives under tools.root; a fake one here, so the test does not depend on this machine's drive
    (tmp_path / "tools" / "prodstable-ocr-handwriting").mkdir(parents=True, exist_ok=True)
    tool = ToolRow(id="ocr-handwriting", project="ocr-handwriting", kind="script", task_types=["handwriting_line_ocr"], status="active",
                   contract=Contract(command=f"{script} {{input_dir}} {{output}}", inputs="images", outputs="page format", gpu="exclusive", batch=True))
    job = {"job_id": "ocr-test", "version": "v0", "base": {"task_type": "handwriting_line_ocr", "template_id": "ocr_line_v0", "data_class": "cloud_allowed",
                                                            "value_class": "useful", "objective": {"primary": "min_cost"}, "lane": "batch"}, "items": items}
    return job, tool


def _tmp_root(tmp_path):
    import shutil
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nPOSTGRES_HOST_PORT=1\n")
    return tmp_path


def test_planner_offers_the_tool_plan_first(tmp_path):
    from orchestrator.capability_matrix import load_matrix
    from orchestrator.hardware_profile import load_profile
    from orchestrator.intake import gather
    from orchestrator.models import load_registry
    from orchestrator.planner import enumerate_plans, rank
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    job, tool = _ocr_job(tmp_path, 1)
    s = Settings.load(None, environ={})
    task = TaskSpec.model_validate({**job["base"], "inputs": [{"kind": "image", "path": job["items"][0]["path"]}]})
    tpl = resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type)
    ctx = rewrite(task, tpl, gather(task, ROOT), "small", s)
    args = (load_matrix(ROOT / "config" / "capability-matrix.yaml"), load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml"), load_registry(ROOT / "config" / "models.yaml"), s, {})
    plans, reasons = enumerate_plans(ctx, *args, False, tool=tool)
    ranked = rank(plans, task.objective.primary)
    assert ranked[0].tier == "L-1" and ranked[0].model_id == "tool:ocr-handwriting" and any(t.tier == "C2" for t in ranked)
    assert any("no-model tier" in r for r in reasons)
    assert not any(p.tier == "L-1" for p in enumerate_plans(ctx, *args, False, tool=None)[0])  # unresolved tool: no plan
    cloud = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id, "overrides": {"tier": "fable"}})
    ctx2 = rewrite(cloud, tpl, gather(cloud, ROOT), "small", s)
    assert not any(p.tier == "L-1" for p in enumerate_plans(ctx2, *args, False, tool=tool)[0])  # a cloud override skips the tool


def test_bulk_tool_batch_runs_once_and_escalates_failures(tmp_path):
    from orchestrator.bulk import run_bulk
    from orchestrator.settings import Settings
    root = _tmp_root(tmp_path)
    job, tool = _ocr_job(tmp_path, 3, garbage_at=1)
    s = Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tmp_path / "tools")})
    swaps = []
    escalated = []
    escalated_tasks = []
    def run_one(task):
        escalated.append(task.overrides.tier.value); escalated_tasks.append(task)
        return SimpleNamespace(passed=True, final=SimpleNamespace(plan=SimpleNamespace(tier="C2", model_id="claude-code-fable"), output="the quick brown fox", verdicts=[]), attempts=[SimpleNamespace(cost=0.17)])
    job["base"]["escalation_template"] = "ocr_line_v1"
    st = run_bulk(job, root, s, run_one, tool=tool, pause=lambda r: swaps.append("pause") or 2.0, resume=lambda r: swaps.append("resume") or 30.0, engine_up=lambda: True)
    assert swaps == ["pause", "resume"] and st["residency"]["pause_s"] == 2.0 and st["residency"]["resume_s"] == 30.0  # one swap for the whole batch
    esc_task = escalated_tasks[0]
    assert esc_task.template_id == "ocr_line_v1" and any(i.kind == "text" and "xqzv" in (i.content or "") for i in esc_task.inputs)  # the cloud part gets the local draft
    assert esc_task.task_id.endswith("-c2")  # its own records, never the item's
    assert st["done"] == 3 and st["failed"] == 0 and st["escalated"] == 1 and escalated == ["cloud"]  # the garbage line went to the cloud
    recs = {p.stem: __import__("json").loads(p.read_text()) for p in (root / "runs" / "bulk" / "ocr-test" / "items").glob("*.json")}
    assert recs["line-1"]["tier"] == "C2" and recs["line-0"]["tier"] == "L-1" and recs["line-0"]["cost"] > 0
    env = __import__("json").loads((root / "runs" / recs["line-0"]["task_id"] / "result.json").read_text())
    assert env["status"] == "done" and env["explain"]["tier"] == "L-1"
    st2 = run_bulk(job, root, s, run_one, tool=tool, pause=lambda r: 1.0, resume=lambda r: 1.0, engine_up=lambda: True)
    assert st2["skipped_cached"] == 3 and st2["residency"]["pause_s"] == 0.0  # resume: nothing to run, no swap


def test_bulk_tool_batch_local_only_defers_instead_of_escalating(tmp_path):
    from orchestrator.bulk import run_bulk
    from orchestrator.settings import Settings
    root = _tmp_root(tmp_path)
    job, tool = _ocr_job(tmp_path, 2, garbage_at=0)
    job["base"]["data_class"] = "local_only"
    st = run_bulk(job, root, Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tmp_path / "tools")}), lambda t: (_ for _ in ()).throw(AssertionError("must not escalate")), tool=tool,
                  pause=lambda r: 0.0, resume=lambda r: 0.0, engine_up=lambda: False)
    assert st["done"] == 1 and st["failed"] == 1 and st["escalated"] == 0 and st["residency"]["pause_s"] == 0.0  # engine down: no swap
    rec = __import__("json").loads(next((root / "runs" / "bulk" / "ocr-test" / "items").glob("line-0.json")).read_text())
    env = __import__("json").loads((root / "runs" / rec["task_id"] / "result.json").read_text())
    assert env["status"] == "deferred_for_review"


def test_ocr_eval(tmp_path):
    from orchestrator.jobs_impl import levenshtein, ocr_eval
    assert levenshtein("kitten", "sitting") == 3 and levenshtein("", "abc") == 3 and levenshtein("same", "same") == 0
    from orchestrator.jobs_impl import _ocr_norm
    assert _ocr_norm("( B B C , 10.15 ) .") == _ocr_norm("(BBC, 10.15).")  # tokenised truth and a perfect reading agree
    assert _ocr_norm('" McNamara\'s Band , "') != _ocr_norm('"Mc Namara\'s band,"')  # real errors still count
    root = _tmp_root(tmp_path)
    d = root / "runs" / "bulk" / "j" / "items"; d.mkdir(parents=True)
    img = tmp_path / "l.jpg"; img.write_bytes(b"x"); (tmp_path / "l.txt").write_text("hello world\n")
    (root / "runs" / "t1").mkdir(parents=True); (root / "runs" / "t1" / "output.txt").write_text("hello wor1d")
    (d / "l.json").write_text(__import__("json").dumps({"input": str(img), "output": "runs/t1/output.txt", "tier": "L-1", "passed": True}))
    (d / "m.json").write_text(__import__("json").dumps({"input": str(tmp_path / "missing.jpg"), "output": "runs/t1/output.txt", "tier": "L-1", "passed": True}))
    s = ocr_eval(root, "j")
    assert s["items"] == 1 and s["missing_ground_truth_or_output"] == 1 and abs(s["mean_cer"] - 1 / 11) < 1e-3 and s["per_tier"]["L-1"]["n"] == 1
    with pytest.raises(FileNotFoundError):
        ocr_eval(root, "nope")


def test_gateway_call_waits_for_a_paused_engine(monkeypatch):
    import urllib.error
    from orchestrator import executor
    attempts = []
    class Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}'
    def fake_urlopen(req, timeout=0):
        attempts.append(1)
        if len(attempts) < 3:
            raise urllib.error.URLError("connection refused")
        return Resp()
    monkeypatch.setattr(executor.urllib.request, "urlopen", fake_urlopen)
    slept = []
    r = executor.gateway_call("http://x", "k", "m", "s", "u", 10, 0.0, wait_s=600, sleep=slept.append)
    assert r["text"] == "ok" and len(attempts) == 3 and slept == [5, 10]  # two retries with backoff, then the answer
    attempts.clear()
    with pytest.raises(urllib.error.URLError):
        executor.gateway_call("http://x", "k", "m", "s", "u", 10, 0.0, wait_s=0, sleep=slept.append)  # no waiting allowed: fail at once
    assert len(attempts) == 1


def test_claude_error_results_are_named(tmp_path):
    import json
    from orchestrator.claude_code import parse_result
    err = {"is_error": True, "subtype": "error_max_turns", "errors": ["Reached maximum number of turns (1)"], "num_turns": 2, "total_cost_usd": 0.74,
           "permission_denials": [{"tool_name": "Read", "tool_input": {"file_path": "/x/line.jpg"}}], "duration_ms": 1, "modelUsage": {}}
    with pytest.raises(RuntimeError, match="tools denied: Read"):
        parse_result(json.dumps(err))


def test_c2_image_tasks_get_read_access(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from orchestrator import executor
    from orchestrator.planner import Plan
    from orchestrator.settings import Settings
    calls = []
    def fake_cc(prompt, cwd, effort=None, max_turns=1, extra_args=None, **kw):
        calls.append({"max_turns": max_turns, "extra_args": extra_args})
        return SimpleNamespace(text="the quick brown fox", cost_usd=0.5, tokens_in=10, tokens_out=5, duration_s=1.0, model="m", session_id="s")
    img = tmp_path / "imgs" / "line.jpg"; img.parent.mkdir(); img.write_bytes(b"x")
    ctx = SimpleNamespace(static_prefix="p", user_content=f"Image file: {img}", image_paths=[str(img)], max_output_tokens=50, verifiers=["nonempty"], task=SimpleNamespace(data_class=SimpleNamespace(value="cloud_allowed")), response_format=None)
    plan = Plan(plan_id="C2:claude-code-fable:k1", tier="C2", model_id="claude-code-fable", k=1, verifiers=["nonempty", "dictionary_rate"], effort="medium", est_cost=0.2, est_latency_s=30, quality_mean=0.9, quality_lower=0.8)
    s = Settings.load(None, environ={})
    try:
        executor.run_plan(plan, ctx, s, {}, tmp_path, tmp_path / "task", cc_run=fake_cc, approve_cloud=True)
    except Exception as exc:  # the fake context is minimal; what matters is how Claude Code was invoked
        assert calls, f"claude was not invoked: {exc}"
    assert calls and calls[0]["max_turns"] == 3 and "--add-dir" in calls[0]["extra_args"] and str(img.parent) in calls[0]["extra_args"] and "Read" in calls[0]["extra_args"]


def test_session_limit_message_is_a_refusal_not_a_result(tmp_path, monkeypatch):
    import json, shutil, yaml
    from orchestrator.claude_code import ProviderLimit, parse_result
    from orchestrator.breaker import read_state
    from orchestrator.executor import run_task
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    limit = {"result": "You've hit your session limit · resets 5:50pm (Europe/London)", "total_cost_usd": 0.2, "usage": {}, "num_turns": 1, "duration_ms": 10, "session_id": "s", "modelUsage": {}}
    with pytest.raises(ProviderLimit, match="session limit"):
        parse_result(json.dumps(limit))
    root = _tmp_root(tmp_path)
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    task = TaskSpec.model_validate({**yaml.safe_load((ROOT / "config" / "examples" / "taskspec-redis-service-accurate.yaml").read_text()), "overrides": {"tier": "fable"}})
    def fake_cc(prompt, cwd, **kw):
        return parse_result(json.dumps(limit))
    with pytest.raises(ProviderLimit):
        run_task(task, root, Settings.load(None, environ={}), approve_cloud=True, cc_run=fake_cc, rng=__import__("random").Random(1))
    assert read_state(root)["tripped"] and "subscription limit" in read_state(root)["reason"]  # the breaker opens


def test_escalation_output_is_kept_even_when_the_screen_rejects_it(tmp_path):
    from orchestrator.bulk import run_bulk
    from orchestrator.settings import Settings
    root = _tmp_root(tmp_path)
    job, tool = _ocr_job(tmp_path, 2, garbage_at=0)
    def run_one(task):  # the cloud answers, the strict screen still says no
        return SimpleNamespace(passed=False, final=SimpleNamespace(plan=SimpleNamespace(tier="C2", model_id="claude-code-fable"), output="(BBC, 10.15).",
                               verdicts=[SimpleNamespace(name="dictionary_rate", passed=False, reason="0% of 1 words")]), attempts=[SimpleNamespace(cost=0.7)])
    st = run_bulk(job, root, Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tmp_path / "tools")}), run_one, tool=tool, pause=lambda r: 0.0, resume=lambda r: 0.0, engine_up=lambda: False)
    rec = json.loads(next((root / "runs" / "bulk" / "ocr-test" / "items").glob("line-0.json")).read_text())
    assert rec["tier"] == "C2" and rec["cost"] >= 0.7 and not rec["passed"]  # the cloud's answer is the candidate, and its cost is charged
    env = json.loads((root / "runs" / rec["task_id"] / "result.json").read_text())
    assert env["status"] == "deferred_for_review" and (root / "runs" / rec["task_id"] / "output.txt").read_text() == "(BBC, 10.15)."


def test_per_input_files_mode_and_audio_duration(tmp_path, monkeypatch):
    import subprocess, zipfile
    from orchestrator import verifiers as V
    from orchestrator.toolrun import run_tool_batch
    book = tmp_path / "book.epub"
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("ch1.xhtml", "<html><body><p>" + "word " * 1500 + "</p></body></html>")
    assert V.epub_word_count(str(book)) == 1500
    script = tmp_path / "narrate.sh"
    script.write_text("#!/usr/bin/env bash\nin=$1; out=$2; b=$(basename \"$in\" .epub)\nffmpeg -v error -f lavfi -i anullsrc=r=8000:cl=mono -t \"$SECS\" \"$out/$b.m4b\"\n")
    script.chmod(0o755)
    tool = ToolRow(id="narr", project="narr", kind="script", task_types=["ebook_narration"], status="active",
                   contract=Contract(command=f"{script} {{input}} {{output_dir}}", inputs="epub", outputs="m4b", per_input=True, output_mode="files", output_glob="*.m4b"))
    monkeypatch.setenv("SECS", "600")  # 10 minutes for 1,500 words: exactly 150 words a minute
    out, took = run_tool_batch(tool, tmp_path, [str(book)], tmp_path / "work")
    assert out["book"].endswith("book.m4b") and Path(out["book"]).is_file()
    ctx = {"input_paths": [str(book)], "narration_wpm": 150}
    assert V.run_verifiers(["audio_duration"], out["book"], ctx)[0].passed
    monkeypatch.setenv("SECS", "60")  # a narration cut off after one minute
    short, _ = run_tool_batch(tool, tmp_path, [str(book)], tmp_path / "work2")
    v = V.run_verifiers(["audio_duration"], short["book"], ctx)[0]
    assert not v.passed and "ratio 0.10" in v.reason
    assert not V.run_verifiers(["audio_duration"], str(tmp_path / "missing.m4b"), ctx)[0].passed
    silent = ToolRow(**{**tool.model_dump(), "contract": {**tool.contract.model_dump(), "command": "true {input} {output_dir}"}})
    with pytest.raises(RuntimeError, match="produced no"):
        run_tool_batch(silent, tmp_path, [str(book)], tmp_path / "work3")


def test_rewrite_tolerates_a_template_without_an_output_cap():
    from orchestrator.intake import gather
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    task = TaskSpec.model_validate({"task_type": "ebook_narration", "template_id": "narration_v0", "inputs": [{"kind": "text", "content": "x"}],
                                    "data_class": "local_only", "value_class": "useful", "objective": {"primary": "min_cost"}})
    tpl = resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type)
    assert tpl.max_output_tokens is None
    assert rewrite(task, tpl, gather(task, ROOT), "small", Settings.load(None, environ={})).truncated is None  # found 12 September 2026: a TypeError


def test_escalated_cloud_cost_is_in_the_ledger_once(tmp_path):
    """Found by the 13 September 2026 review: run_task writes the cloud part's own trace row (<item>-c2), and the item's
    row carried the same cloud cost again, so `lfo spend` and the caps counted it twice."""
    from orchestrator.bulk import run_bulk
    from orchestrator.settings import Settings
    from orchestrator.stats_store import read_traces_jsonl
    root = _tmp_root(tmp_path)
    job, tool = _ocr_job(tmp_path, 2, garbage_at=1)
    def run_one(task):  # stands in for run_task, which writes the escalation's own row
        from orchestrator.executor import write_trace
        from orchestrator.plan_trace import PlanTrace
        write_trace(root, {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d", "POSTGRES_HOST_PORT": "1"},
                    PlanTrace(task_id=task.task_id, task_type=task.task_type, template_id=task.template_id, data_class="cloud_allowed", objective_primary="min_cost",
                              plan_id="C2:claude-code-fable:k1", chain=["C2"], arm_taken="C2", arm_table_choice="C2", act_cost=0.5))
        return SimpleNamespace(passed=True, final=SimpleNamespace(plan=SimpleNamespace(tier="C2", model_id="claude-code-fable"), output="the quick brown fox", verdicts=[]), attempts=[SimpleNamespace(cost=0.5)])
    run_bulk(job, root, Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tmp_path / "tools")}), run_one, tool=tool, pause=lambda r: 0.0, resume=lambda r: 0.0, engine_up=lambda: False)
    rows = {r["task_id"]: r for r in read_traces_jsonl(root / "runs" / "plan_trace.jsonl")}
    item0, item1 = (json.loads((root / "runs" / "bulk" / "ocr-test" / "items" / f"line-{i}.json").read_text()) for i in (0, 1))
    assert sum(r["act_cost"] for r in rows.values()) == pytest.approx(item0["cost"] + item1["cost"])  # every unit of money once
    assert rows[item1["task_id"]]["act_cost"] == pytest.approx(rows[item0["task_id"]]["act_cost"])  # the item's own row: the tool's share only
    assert item1["cost"] == pytest.approx(item0["cost"] + 0.5)  # the item record still shows what the item cost in all
    assert rows[item1["task_id"]]["arm_taken"] == "L-1" and rows[item1["task_id"]]["verifier_outcome"] == "fail"  # the tool's attempt, as it was


def test_a_failed_escalation_does_not_lose_the_rest_of_the_batch(tmp_path):
    """Found by the 13 September 2026 review: an error from the cloud part left the loop, so that item and every later
    one had no checkpoint although the tool had already transcribed them, and a resume ran the tool (and a GPU swap) again."""
    from orchestrator.bulk import run_bulk
    from orchestrator.claude_code import ProviderLimit
    from orchestrator.settings import Settings
    root = _tmp_root(tmp_path)
    job, tool = _ocr_job(tmp_path, 4)
    job["base"]["escalation_template"] = "ocr_line_v1"
    script = tmp_path / "fake-ocr.sh"  # two unreadable lines, 0 and 2
    script.write_text("#!/usr/bin/env bash\nin=$1; out=$2; : > \"$out\"\nfor f in \"$in\"/*; do s=$(basename \"$f\"); echo \"## ${s%.*}\" >> \"$out\"; "
                      "case \"${s%.*}\" in line-0|line-2) echo 'xqzv brrk plom' >> \"$out\";; *) echo 'the quick brown fox' >> \"$out\";; esac\ndone\n")
    calls = []
    def run_one(task):
        calls.append(task.task_id)
        raise ProviderLimit("You've hit your usage limit")
    st = run_bulk(job, root, Settings.load(None, environ={"LFO_TOOLS_ROOT": str(tmp_path / "tools")}), run_one, tool=tool, pause=lambda r: 0.0, resume=lambda r: 0.0, engine_up=lambda: False)
    recs = {p.stem: json.loads(p.read_text()) for p in (root / "runs" / "bulk" / "ocr-test" / "items").glob("*.json")}
    assert sorted(recs) == ["line-0", "line-1", "line-2", "line-3"]  # every item checkpointed
    assert len(calls) == 1 and "usage limit" in st["escalation_stopped"]  # after a limit, no more cloud calls in this batch
    assert not recs["line-0"]["passed"] and recs["line-0"]["tier"] == "L-1" and "usage limit" in recs["line-0"]["escalation_error"]
    assert json.loads((root / "runs" / recs["line-2"]["task_id"] / "result.json").read_text())["status"] == "deferred_for_review"  # the local draft waits for a person
    assert recs["line-1"]["passed"] and st["processed"] == 4


def test_a_failed_swap_log_does_not_strand_the_engine(tmp_path, capsys):
    """Found by the 13 September 2026 review: the swap log is written after vLLM has stopped; if that write raised, the
    caller never learnt the engine was paused and never resumed it."""
    (tmp_path / ".env").write_text("VLLM_HOST_PORT=8999\n")
    (tmp_path / "runs").write_text("a file where the runs folder should be")  # any write under runs/ now fails
    ok = lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
    assert residency.pause_engine(tmp_path, run=ok) >= 0
    assert residency.resume_engine(tmp_path, run=ok, health=lambda: True) >= 0
    assert "swap log not written" in capsys.readouterr().err  # said, not hidden
