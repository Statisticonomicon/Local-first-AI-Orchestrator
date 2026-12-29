"""The web page: login and CSRF, every page renders, a setting is validated and saved, rating and correcting an item."""

import json
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENV = {"LFO_WEB_USER": "owner", "LFO_WEB_PASSWORD": "pw-123", "LFO_WEB_SECRET": "s" * 32, "POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from orchestrator import web
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    jdir = tmp_path / "runs" / "bulk" / "j1" / "items"; jdir.mkdir(parents=True)
    (tmp_path / "in.txt").write_text("the input text")
    for i in range(3):
        (tmp_path / "runs" / f"t{i}").mkdir(parents=True)
        (tmp_path / "runs" / f"t{i}" / "output.txt").write_text(f"output {i}")
        (tmp_path / "runs" / f"t{i}" / "result.json").write_text(json.dumps({"status": "done", "explain": {"text": "EXPLAIN task t (newsletter_summary, bucket small)", "tier": "L0"},
                                                                          "cost": {"amount": 0.001, "currency": "USD", "simulated": True}, "verification": {"verifiers": []}}))
        (jdir / f"i{i}.json").write_text(json.dumps({"passed": i < 2, "output": f"runs/t{i}/output.txt", "input": str(tmp_path / "in.txt"), "task_id": f"t{i}", "tier": "L0",
                                                    "verdicts": [] if i < 2 else [{"name": "json_valid", "passed": False, "reason": "invalid JSON"}]}))
    (tmp_path / "runs" / "bulk" / "j1" / "status.json").write_text(json.dumps({"total": 3, "processed": 3, "done": 2, "failed": 1, "remaining": 0, "eta_s": {"p50": 0}}))
    app = web.create_app(tmp_path, ENV)
    app.config["TESTING"] = True
    c = app.test_client()
    c.root = tmp_path
    return c


def login(c):
    r = c.post("/login", data={"user": "owner", "password": "pw-123"})
    assert r.status_code == 302
    page = c.get("/settings").get_data(as_text=True)
    return re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)


def test_login_required_and_wrong_password(client, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert client.get("/").status_code == 302 and "/login" in client.get("/").headers["Location"]
    assert "wrong user or password" in client.post("/login", data={"user": "owner", "password": "nope"}, follow_redirects=True).get_data(as_text=True)
    assert client.get("/settings").status_code == 302
    with pytest.raises(RuntimeError):
        from orchestrator import web
        web.create_app(client.root, {**ENV, "LFO_WEB_PASSWORD": ""})


def test_every_page_renders(client):
    login(client)
    for path in ("/", "/settings", "/models", "/tools", "/jobs", "/jobs/j1", "/task/t0", "/topics", "/reports"):
        r = client.get(path)
        assert r.status_code == 200, path
    assert "claude-code-sonnet" in client.get("/models").get_data(as_text=True)
    assert "set aside for you (1)" in client.get("/jobs/j1").get_data(as_text=True).lower()
    assert client.get("/task/../etc").status_code == 404 and client.get("/jobs/nope").status_code == 404


def test_setting_is_validated_and_saved(client):
    csrf = login(client)
    assert client.post("/settings/budget.per_day_gbp", data={"value": "30", "csrf": "forged"}).status_code == 400  # CSRF
    r = client.post("/settings/budget.per_day_gbp", data={"value": "30", "csrf": csrf}, follow_redirects=True)
    assert "budget.per_day_gbp = 30" in r.get_data(as_text=True) and "budget.per_day_gbp: 30" in (client.root / "config" / "settings.yaml").read_text()
    r = client.post("/settings/budget.per_day_gbp", data={"value": "-5", "csrf": csrf}, follow_redirects=True)
    assert "budget.per_day_gbp:" in r.get_data(as_text=True) and "budget.per_day_gbp: 30" in (client.root / "config" / "settings.yaml").read_text()  # refused, unchanged
    client.post("/settings/context.boundary_check", data={"csrf": csrf})  # an unticked toggle
    assert "context.boundary_check: false" in (client.root / "config" / "settings.yaml").read_text()


def test_rating_and_correction(client):
    csrf = login(client)
    page = client.get("/jobs/j1").get_data(as_text=True)
    item = re.search(r'/jobs/j1/rate/(i\d)', page).group(1)
    client.post(f"/jobs/j1/rate/{item}", data={"rating": "pass", "csrf": csrf})
    audit = json.loads((client.root / "runs" / "bulk" / "j1" / "audit.json").read_text())
    assert audit["ratings"][0]["item"] == item and audit["ratings"][0]["rating"] == "pass" and "web page" in audit["ratings"][0]["note"]
    r = client.post("/task/t2/correct", data={"corrected": '{"title": "fixed"}', "job_id": "j1", "item_id": "i2", "csrf": csrf}, follow_redirects=True)
    assert "correction saved" in r.get_data(as_text=True)
    rec = json.loads((client.root / "runs" / "corrections" / "newsletter_summary.jsonl").read_text().splitlines()[0])
    assert rec["original"] == "output 2" and rec["corrected"] == '{"title": "fixed"}'
    audit = json.loads((client.root / "runs" / "bulk" / "j1" / "audit.json").read_text())
    assert any(x["item"] == "i2" and x["rating"] == "fail" for x in audit["ratings"])  # the corrected original counts as a failure
    assert "the correction is empty" in client.post("/task/t1/correct", data={"corrected": "  ", "csrf": csrf}, follow_redirects=True).get_data(as_text=True)


def test_openai_compatible_chat(tmp_path):
    from types import SimpleNamespace
    from orchestrator.api import openai_chat, openai_stream_chunks
    shutil.copytree(ROOT / "config", tmp_path / "config")
    seen = {}
    def fake_run(task, root, settings):
        seen["task"] = task
        att = SimpleNamespace(tokens_in=50, tokens_out=12, cost=0.0001)
        return SimpleNamespace(final=SimpleNamespace(output="Paris.", plan=SimpleNamespace(tier="L0", model_id="local-l0-placeholder")), attempts=[att], passed=True, explain="e")
    out = openai_chat({"model": "lfo-local", "messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "Capital of France?"}]}, {}, tmp_path, fake_run)
    assert out["choices"][0]["message"]["content"] == "Paris." and out["usage"]["total_tokens"] == 62 and out["lfo"]["tier"] == "L0"
    t = seen["task"]
    assert t.data_class.value == "local_only" and t.template_id == "chat_v0" and t.inputs[0].content.endswith("user: Capital of France?")
    out2 = openai_chat({"model": "lfo-cloud", "messages": [{"role": "user", "content": "x"}]}, {"x-lfo-objective": "max_accuracy"}, tmp_path, fake_run)
    assert seen["task"].data_class.value == "cloud_allowed" and seen["task"].objective.primary.value == "max_accuracy"
    chunks = openai_stream_chunks(out)
    assert chunks[0]["choices"][0]["delta"]["content"] == "Paris." and chunks[-1]["choices"][0]["finish_reason"] == "stop"
    with pytest.raises(ValueError):
        openai_chat({"model": "gpt-4", "messages": [{"role": "user", "content": "x"}]}, {}, tmp_path, fake_run)
    with pytest.raises(ValueError):
        openai_chat({"model": "lfo-local", "messages": []}, {}, tmp_path, fake_run)


def test_chat_template_keeps_the_newest_messages():
    from orchestrator.intake import gather
    from orchestrator.rewriter import rewrite
    from orchestrator.settings import Settings
    from orchestrator.taskspec import TaskSpec
    from orchestrator.templates import load_templates, resolve
    convo = "\n\n".join(f"user: old message {i} " + "filler " * 40 for i in range(200)) + "\n\nuser: THE NEWEST QUESTION"
    task = TaskSpec.model_validate({"task_type": "chat_turn", "template_id": "chat_v0", "inputs": [{"kind": "text", "content": convo}], "data_class": "local_only",
                                    "value_class": "useful", "objective": {"primary": "min_cost"}})
    ctx = rewrite(task, resolve(load_templates(ROOT / "config" / "templates.yaml"), "chat_v0", "chat_turn"), gather(task, ROOT), "large", Settings.load(None, environ={}))
    assert ctx.truncated and ctx.user_content.endswith("THE NEWEST QUESTION") and ctx.user_content.startswith("[earlier conversation cut")


def test_correction_keeps_the_audit_settings_and_checks_the_item(client):
    """Found by the 13 September 2026 review: a correction rewrote the job's audit with a hard-coded maximum of 1000 items
    (the setting says 30), and accepted any job and item id, creating audit files for jobs that do not exist."""
    csrf = login(client)
    client.post("/jobs/j1/rate/i0", data={"rating": "pass", "csrf": csrf})
    audit_path = client.root / "runs" / "bulk" / "j1" / "audit.json"
    assert json.loads(audit_path.read_text())["max_items"] == 30
    client.post("/task/t2/correct", data={"corrected": "fixed", "job_id": "j1", "item_id": "i2", "csrf": csrf})
    audit = json.loads(audit_path.read_text())
    assert audit["max_items"] == 30 and any(x["item"] == "i2" and x["rating"] == "fail" for x in audit["ratings"])
    for job_id, item_id, task in (("nope", "i1", "t1"), ("j1", "i9", "t1"), ("j1", "i0", "t1"), ("../j1", "i1", "t1")):  # no job; no item; another task's item; a path
        r = client.post(f"/task/{task}/correct", data={"corrected": "fixed", "job_id": job_id, "item_id": item_id, "csrf": csrf}, follow_redirects=True)
        assert "not an item of this task" in r.get_data(as_text=True), (job_id, item_id)
    assert not (client.root / "runs" / "bulk" / "nope").exists()
    assert [x["item"] for x in json.loads(audit_path.read_text())["ratings"]] == ["i0", "i2"]  # nothing added by the refused ones
    assert not (client.root / "runs" / "t1" / "correction.txt").exists()  # refused before anything was written


def test_api_token_check_and_body_limit(monkeypatch):
    """Found by the 13 September 2026 review: the bearer token was compared with == (not constant-time, unlike the web
    page), and a request body was read at whatever length the client declared."""
    import http.client, threading
    from http.server import ThreadingHTTPServer
    from orchestrator import api
    monkeypatch.setenv("LFO_API_TOKEN", "tok-123")
    compared = []
    real = api.hmac.compare_digest
    monkeypatch.setattr(api.hmac, "compare_digest", lambda a, b: compared.append(1) or real(a, b))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    def post(headers, body=b""):
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        c.putrequest("POST", "/context/nowhere"); [c.putheader(k, v) for k, v in headers.items()]; c.endheaders(); c.send(body)
        r = c.getresponse(); out = (r.status, json.loads(r.read() or b"{}")); c.close(); return out
    try:
        assert post({"Authorization": "Bearer wrong", "Content-Length": "0"})[0] == 401 and compared
        status, body = post({"Authorization": "Bearer tok-123", "Content-Length": str(api.MAX_BODY_BYTES + 1)})
        assert status == 413 and "too large" in body["error"]  # refused from the header, nothing read
        assert post({"Authorization": "Bearer tok-123", "Content-Length": "banana"})[0] == 400
        assert post({"Authorization": "Bearer tok-123", "Content-Length": "2"}, b"{}")[0] == 400  # within the limit: reaches the route
    finally:
        httpd.shutdown()
