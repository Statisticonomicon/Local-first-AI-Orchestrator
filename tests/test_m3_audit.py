"""Sequential audit bounds and verdicts, job generation from a folder, the json_keys verifier, the R7 window rule."""

import json
from pathlib import Path

import pytest

from orchestrator import audit as au
from orchestrator.bulk import item_key, make_job
from orchestrator.cascade import BetaPosterior
from orchestrator.verifiers import run_verifiers

ROOT = Path(__file__).resolve().parent.parent


def _job(tmp_path, n_pass=6, n_fail=2):
    d = tmp_path / "runs" / "bulk" / "j1" / "items"; d.mkdir(parents=True)
    for i in range(n_pass + n_fail):
        (d / f"item{i}.json").write_text(json.dumps({"passed": i < n_pass, "output": "/nonexistent", "input": "(text)", "verdicts": []}))
    return "j1"


def test_bounds_and_verdicts(tmp_path):
    job = _job(tmp_path)
    a = au.load_audit(tmp_path, job, 0.9, 0.95, 30)
    assert au.posterior(a)["verdict"] == "continue"  # nothing rated yet
    for i in range(25):
        a["ratings"].append({"item": f"x{i}", "rating": "pass"})
    p = au.posterior(a)
    assert p["verdict"] == "accept" and p["lower"] >= 0.9  # about 25 straight passes settle a 0.9 target
    a["ratings"] = [{"item": f"x{i}", "rating": "fail"} for i in range(3)]
    p = au.posterior(a)
    assert p["verdict"] == "reject" and p["upper"] < 0.9  # three early failures settle it the other way
    a["ratings"] = [{"item": f"x{i}", "rating": "pass"} for i in range(28)] + [{"item": "y", "rating": "fail"}, {"item": "z", "rating": "fail"}]
    assert au.posterior(a)["verdict"] == "undecided"  # hit max_items without a decision
    from orchestrator.cascade import wilson_interval
    assert wilson_interval(0, 0) == (0.0, 1.0)  # empty evidence: the full interval, never a number
    assert BetaPosterior().update(3, 1).upper_bound() > BetaPosterior().update(3, 1).lower_bound()


def test_rating_flow_and_resume(tmp_path):
    job = _job(tmp_path)
    a = au.load_audit(tmp_path, job, 0.9, 0.95, 30)
    items = au.load_items(tmp_path, job)
    assert len(au.review_list(items)) == 2 and all(not i["passed"] for i in au.review_list(items))
    first = au.next_item(a, items)["item_id"]
    assert first.startswith("item") and int(first[4:]) < 6  # only verifier-passed items are sampled
    au.rate(tmp_path, a, first, "pass", "fine")
    a2 = au.load_audit(tmp_path, job, 0.9, 0.95, 30)  # reload: same seed, the rated item is skipped
    assert a2["seed"] == a["seed"] and au.next_item(a2, items)["item_id"] != first and a2["posterior"]["rated"] == 1
    with pytest.raises(ValueError):
        au.rate(tmp_path, a2, first, "pass")  # already rated
    with pytest.raises(ValueError):
        au.rate(tmp_path, a2, "item1", "maybe")
    with pytest.raises(FileNotFoundError):
        au.load_items(tmp_path, "nope")


def test_make_job_from_folder(tmp_path):
    for i in range(3):
        (tmp_path / f"2026 Mail #{i}-The Neuron.txt").write_text(f"text {i}")
    job = make_job(tmp_path, "nl", "newsletter_summary", "newsletter_v0", "cloud_allowed", limit=2, tier="local")
    assert len(job["items"]) == 2 and job["base"]["overrides"] == {"tier": "local"} and job["items"][0]["path"].startswith("/")
    assert all(set(it["id"]) <= set("abcdefghijklmnopqrstuvwxyz0123456789-") for it in job["items"])
    k1 = item_key(job["items"][0], job["base"], "v0")
    Path(job["items"][0]["path"]).write_text("changed")
    assert item_key(job["items"][0], job["base"], "v0") != k1  # a changed input file re-runs
    with pytest.raises(ValueError):
        make_job(tmp_path, "nl", "newsletter_summary", "newsletter_v0", "cloud_allowed", pattern="*.none")


def test_json_keys_verifier():
    ok = run_verifiers(["json_keys:title,key_points"], '{"title": "t", "key_points": ["a"]}')
    assert ok[0].passed
    bad = run_verifiers(["json_keys:title,key_points"], '{"title": "", "key_points": []}')
    assert not bad[0].passed and "title" in bad[0].reason and "key_points" in bad[0].reason
    assert not run_verifiers(["json_keys:title"], "[1,2]")[0].passed
    assert not run_verifiers(["json_keys:title"], "not json")[0].passed


def test_r7_truncates_to_window():
    from orchestrator.intake import gather
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    s = Settings.load(None, environ={"LFO_SERVING_MAX_MODEL_LEN": "1024"})
    long = "line of newsletter text\n" * 400
    task = TaskSpec.model_validate({"task_type": "newsletter_summary", "template_id": "newsletter_v0", "inputs": [{"kind": "text", "content": long}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}})
    tpl = resolve(load_templates(ROOT / "config" / "templates.yaml"), task.template_id, task.task_type)
    ctx = rewrite(task, tpl, gather(task, ROOT), "large", s)
    assert ctx.truncated and ctx.truncated[1] == len(long) and len(ctx.user_content) < len(long)
    assert ctx.user_content.endswith(f"characters]") and any(r.startswith("R7") for r in ctx.rules_fired)
    d = task.model_dump(mode="json"); d.pop("task_id", None); d["inputs"] = [{"kind": "text", "content": "short"}]
    short = TaskSpec.model_validate(d)
    assert rewrite(short, tpl, gather(short, ROOT), "small", s).truncated is None


def test_cli_audit_commands(tmp_path, monkeypatch, capsys):
    from orchestrator import __main__ as cli
    job = _job(tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    assert cli.cmd_audit([job, "--review"]) == 0 and "2 of 8 items need a person" in capsys.readouterr().out
    assert cli.cmd_audit([job, "--status"]) == 0 and '"verdict": "continue"' in capsys.readouterr().out
    assert cli.cmd_audit([job, "--next", "2"]) == 0 and capsys.readouterr().out.count("--- item ") == 2
    assert cli.cmd_audit([job, "--rate", "item0", "pass", "fine"]) == 0 and '"rated": 1' in capsys.readouterr().out
    with pytest.raises(ValueError):
        cli.cmd_audit([job, "--rate", "item0", "pass"])  # rated twice


def test_output_path_resolves_on_host_and_in_container(tmp_path):
    (tmp_path / "runs" / "t1").mkdir(parents=True)
    (tmp_path / "runs" / "t1" / "output.txt").write_text("{}")
    assert au.resolve_output(tmp_path, "/app/runs/t1/output.txt") == tmp_path / "runs/t1/output.txt"  # a container path, read on the host
    assert au.resolve_output(tmp_path, "runs/t1/output.txt").is_file()
    assert au.resolve_output(tmp_path, "") is None
    assert "output file not found" in au.show({"item_id": "x", "output": "runs/nope/output.txt"}, tmp_path)


def test_json_count_verifier():
    assert run_verifiers(["json_count:key_points,3,5"], '{"key_points": ["a", "b", "c"]}')[0].passed
    v = run_verifiers(["json_count:key_points,3,5"], '{"key_points": ["a", "b"]}')[0]
    assert not v.passed and "2 items" in v.reason
    assert not run_verifiers(["json_count:key_points,3,5"], '{"key_points": "a b c"}')[0].passed
    assert not run_verifiers(["json_count:key_points,3,5"], "nope")[0].passed


def test_title_in_input_verifier():
    ctx = {"input": "subject: 😺 Fable 5 is back baby\n\nWelcome, humans.\n😼 Claude Sonnet 5 brings Anthropic’s agent push to the default model\nbody"}
    assert run_verifiers(["title_in_input"], '{"title": "Claude Sonnet 5 brings Anthropic\'s agent push to the default model"}', ctx)[0].passed
    v = run_verifiers(["title_in_input"], '{"title": "Fable 5 Returns After Early Release"}', ctx)[0]
    assert not v.passed and "shares" in v.reason
    assert run_verifiers(["title_in_input"], '{"title": "Sonnet 5 brings the agent push to the default model"}', ctx)[0].passed  # a near-copy passes
    assert not run_verifiers(["title_in_input"], '{"title": "Sonnet 5 brings the agent push to the standard model"}', {**ctx, "title_match_min": 1.0})[0].passed  # one foreign word fails at 1.0
    assert not run_verifiers(["title_in_input"], '{"title": ""}', ctx)[0].passed
    assert run_verifiers(["title_in_input"], '{"title": "anything"}', None)[0].passed  # no context: skipped, and says so
    assert "skipped" in run_verifiers(["title_in_input"], '{"title": "anything"}', None)[0].reason


def test_dictionary_rate_and_image_inputs(tmp_path):
    ok = run_verifiers(["dictionary_rate"], "the quick brown fox jumps over the lazy dog", None)[0]
    assert ok.passed
    bad = run_verifiers(["dictionary_rate"], "xqzv brrk plom wxxt gghh", None)[0]
    assert not bad.passed and "0%" in bad.reason
    assert not run_verifiers(["dictionary_rate"], "42 17", None)[0].passed  # no words: fail, never a division by zero
    from orchestrator.intake import gather
    from orchestrator.taskspec import TaskSpec
    img = tmp_path / "line.jpg"; img.write_bytes(b"\xff\xd8\xff" + b"\x00" * 50)
    task = TaskSpec.model_validate({"task_type": "handwriting_line_ocr", "template_id": "ocr_line_v0", "inputs": [{"kind": "image", "path": str(img)}],
                                    "data_class": "cloud_allowed", "value_class": "useful", "objective": {"primary": "min_cost"}})
    st = gather(task, tmp_path)
    assert st.image_paths == [str(img)] and st.content == "" and st.n_inputs == 1  # binary never read as text
    missing = TaskSpec.model_validate({**task.model_dump(mode="json"), "task_id": task.task_id, "inputs": [{"kind": "image", "path": str(tmp_path / "nope.jpg")}]})
    assert gather(missing, tmp_path).missing


def test_urls_verifier_and_spend_ledger(tmp_path, monkeypatch):
    ctx = {"input": "see https://a.example/x and more"}
    assert run_verifiers(["json_urls_in_input"], '{"links": []}', ctx)[0].passed
    assert run_verifiers(["json_urls_in_input"], '{"links": ["https://a.example/x"]}', ctx)[0].passed
    v = run_verifiers(["json_urls_in_input"], '{"links": ["https://www.the-neuron.com/made-up"]}', ctx)[0]
    assert not v.passed and "not in the input" in v.reason
    assert not run_verifiers(["json_urls_in_input"], '{"links": "x"}', ctx)[0].passed
    from datetime import datetime, timezone, timedelta
    from orchestrator.stats_store import spend_so_far
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    (tmp_path / "runs").mkdir()
    now = datetime.now(timezone.utc)
    rows = [{"recorded_at": now.isoformat(), "act_cost": 1.5}, {"recorded_at": (now - timedelta(days=40)).isoformat(), "act_cost": 9.0}, {"recorded_at": "garbage", "act_cost": 3.0}]
    (tmp_path / "runs" / "plan_trace.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    monkeypatch.setenv("LFO_TIMEZONE", "UTC")
    d, m = spend_so_far(tmp_path, {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"})
    assert d == 1.5 and 1.5 <= m <= 10.5  # today counted, an old month excluded, a garbage row ignored
    assert spend_so_far(tmp_path / "nowhere", {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}) == (0.0, 0.0)


def test_mcnemar_exact():
    from orchestrator.cascade import mcnemar_exact
    assert mcnemar_exact(0, 0) == 1.0
    assert abs(mcnemar_exact(0, 7) - 2 / 128) < 1e-9  # seven discordant pairs all one way
    assert mcnemar_exact(3, 3) == 1.0 and 0 < mcnemar_exact(1, 9) < 0.05


def test_budget_day_follows_the_owners_time_zone():
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from orchestrator.stats_store import budget_day_bounds
    just_after_midnight_london = datetime(2026, 9, 13, 0, 5, tzinfo=ZoneInfo("Europe/London"))  # 23:05 UTC the day before
    day, month = budget_day_bounds("Europe/London", just_after_midnight_london)
    assert day.astimezone(timezone.utc) == datetime(2026, 9, 12, 23, 0, tzinfo=timezone.utc) and month.day == 1 and month.month == 9
    utc_day, _ = budget_day_bounds("UTC", just_after_midnight_london)
    assert utc_day == datetime(2026, 9, 12, 0, 0, tzinfo=ZoneInfo("UTC"))
    row_time = datetime(2026, 9, 12, 23, 30, tzinfo=timezone.utc)  # 00:30 on the 13th in London
    assert row_time >= day  # counted in the London day that has just begun


def test_spend_counts_the_database_and_the_file_together(tmp_path, monkeypatch):
    """Found by the 13 September 2026 review: with Postgres up, rows that write_trace had put in the JSONL file (while the
    database was down) were not counted against the caps."""
    import sys
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from orchestrator.stats_store import spend_so_far
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return self
        def execute(self, *a): pass
        def fetchone(self): return (2.0, 5.0)
    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=lambda dsn, **k: Conn()))
    monkeypatch.setenv("LFO_TIMEZONE", "UTC")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "plan_trace.jsonl").write_text(json.dumps({"recorded_at": datetime.now(timezone.utc).isoformat(), "act_cost": 0.25}) + "\n")
    env = {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}
    assert spend_so_far(tmp_path, env) == (2.25, 5.25)
    assert spend_so_far(tmp_path / "nowhere", env) == (2.0, 5.0)  # no file: the database alone


def test_postgres_dsn_is_built_once_and_escapes_the_password(monkeypatch):
    from orchestrator.stats_store import postgres_dsn
    monkeypatch.delenv("POSTGRES_HOST", raising=False); monkeypatch.delenv("POSTGRES_HOST_PORT", raising=False)
    assert postgres_dsn({"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}) == "postgresql://u:p@127.0.0.1:15432/d"
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    assert postgres_dsn({"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "a@b:c/d", "POSTGRES_DB": "d", "POSTGRES_HOST_PORT": "5432"}) == "postgresql://u:a%40b%3Ac%2Fd@postgres:5432/d"
    with pytest.raises(KeyError):
        postgres_dsn({"POSTGRES_USER": "u", "POSTGRES_DB": "d"})
