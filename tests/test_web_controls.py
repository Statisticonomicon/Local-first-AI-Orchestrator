"""The management page is exhaustive and uses the owner's controls (14 September 2026): every registered setting and every
catalogue command has its control and a legend, each kind of value gets its kind of control, destructive commands ask
for the name typed, secrets never show a value, and the page's JSON endpoints go through the host runner's checks."""

import json
import re
import shutil
from pathlib import Path

import pytest

from orchestrator import hostrun
from orchestrator.commands import CATALOGUE
from orchestrator.settings import BY_KEY, REGISTRY, Settings

ROOT = Path(__file__).resolve().parent.parent
ENV = {"LFO_WEB_USER": "owner", "LFO_WEB_PASSWORD": "pw-123", "LFO_WEB_SECRET": "s" * 32, "POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from orchestrator import web
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "docker", tmp_path / "docker", ignore=shutil.ignore_patterns("data"))
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n")
    (tmp_path / "runs" / "bulk" / "j1" / "items").mkdir(parents=True)
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    app = web.create_app(tmp_path, ENV)
    app.config.update(TESTING=True, LFO_PROBE=lambda service: service in ("postgres", "litellm", "web"))
    c = app.test_client()
    c.root = tmp_path
    c.post("/login", data={"user": "owner", "password": "pw-123"})
    c.csrf = re.search(r'name="csrf" content="([0-9a-f]+)"', c.get("/").get_data(as_text=True)).group(1)
    return c


def controls():
    from orchestrator.web.controls import setting_controls
    st = Settings.load(ROOT / "config" / "settings.yaml", environ={})
    return {c["key"]: c for c in setting_controls(st, {"ANTHROPIC_API_KEY": "sk-never-shown"}, ["local-l0", "claude-code-sonnet"])}


def test_every_setting_has_a_control_and_a_legend():
    cs = controls()
    assert set(cs) == {s.key for s in REGISTRY}
    for key, c in cs.items():
        assert c["kind"] in ("switch", "slider", "number", "radio", "dropdown", "text", "secret") and c["legend"] and c["takes_effect"], key


def test_each_kind_of_value_gets_its_kind_of_control():
    cs = controls()
    for spec in REGISTRY:
        kind = cs[spec.key]["kind"]
        if spec.type == "bool":
            assert kind == "switch", spec.key                                            # binary option: drag switch
        elif spec.type == "enum":
            assert kind == ("radio" if len(spec.options) <= 5 else "dropdown"), spec.key  # a choice: radio for a few, dropdown for many
        elif spec.type == "secret":
            assert kind == "secret", spec.key
        elif spec.gui == "dropdown (ids from config/models.yaml)":
            assert kind == "dropdown", spec.key                                          # a model id is a choice from the registry
        elif spec.type == "float" and spec.min is not None and spec.max is not None:
            assert kind == "slider", spec.key                                            # continuous and bounded: slider with its number
        elif spec.type in ("int", "float"):
            assert kind == "number", spec.key                                            # discrete number: number box
        else:
            assert kind == "text", spec.key
    assert cs["serving.local_model_l0"]["options"][:2] in (["local-l0", "claude-code-sonnet"], [cs["serving.local_model_l0"]["value"], "local-l0"])
    assert cs["audit.judge_model"]["kind"] == "dropdown"


def test_sliders_carry_their_bounds_and_selectors_their_choices():
    cs = controls()
    for key, c in cs.items():
        spec = BY_KEY[key]
        if c["kind"] in ("slider", "number"):
            assert c["min"] == spec.min and c["max"] == spec.max and c["step"], key
            if spec.min is not None and spec.max is not None:
                assert c["bounds"].startswith(f"{spec.min:g} to {spec.max:g}"), key
        if c["kind"] in ("radio", "dropdown") and spec.type == "enum":
            assert c["options"] == list(spec.options), key
        if spec.restart_required:
            assert "again (Status screen)" in c["takes_effect"], key


def test_secrets_show_set_or_unset_and_never_a_value():
    cs = controls()
    assert cs["secret.anthropic_api_key"]["set"] is True and cs["secret.anthropic_api_key"]["value"] is None
    assert cs["secret.openai_api_key"]["set"] is False and not cs["secret.openai_api_key"]["editable"]
    assert all(not c["editable"] for k, c in cs.items() if BY_KEY[k].source == "env")  # .env settings are read-only on the page


def test_every_command_in_the_catalogue_has_a_control_per_argument(client):
    from orchestrator.web.controls import command_forms
    forms = {f["id"]: f for f in command_forms(client.root)}
    assert set(forms) == {c.id for c in CATALOGUE}
    for cmd in CATALOGUE:
        f = forms[cmd.id]
        assert f["help"] and f["takes_effect"] and f["effect_legend"], cmd.id
        assert [a["name"] for a in f["args"]] == [a.name for a in cmd.args if not a.cli_only], cmd.id
        for a in f["args"]:
            assert a["kind"] in ("switch", "radio", "dropdown", "chips", "slider", "number", "text") and a["legend"], (cmd.id, a["name"])
    assert {a["name"]: a["kind"] for a in forms["bulk-export"]["args"]} == {"job_id": "dropdown", "dest": "text", "ext": "text", "include_deferred": "switch"}
    assert forms["jobs-run-canary"]["args"][0]["kind"] == "chips" and forms["api-tier-enable"]["args"][0]["kind"] == "radio"
    assert forms["stack-stop"]["typed"] == {"arg": "service"} and forms["gateway-keys"]["typed"] == {"word": "keys"}


def test_the_pages_draw_every_setting_and_every_command(client):
    settings = client.get("/settings").get_data(as_text=True)
    for spec in REGISTRY:
        assert f'data-setting="{spec.key}"' in settings, spec.key
    assert "sk-never-shown" not in settings
    commands = client.get("/commands").get_data(as_text=True)
    for cmd in CATALOGUE:
        assert f'data-command-entry="{cmd.id}"' in commands, cmd.id
        assert (f'data-command="{cmd.id}"' in commands) == (cmd.page == "run"), cmd.id  # a run form exactly when the page runs it
    assert "Not run from this page: the page itself" in commands and "Approvals screen" in commands


def test_status_screen_lamps(client):
    page = client.get("/status").get_data(as_text=True)
    assert page.count('data-command="gpu-mode-') == 3 and 'data-command="breaker-reset"' in page
    assert 'data-command="stack-stop" data-values=\'{"service": "litellm"}\'' in page and 'data-typed="litellm"' in page  # lit: stop, name typed
    assert 'data-command="stack-start" data-values=\'{"service": "api"}\'' in page                                    # unlit: start
    state = client.get("/api/state").get_json()["lamps"]
    assert state["gpu"]["mode"] == "normal" and [m["on"] for m in state["gpu"]["modes"]] == [True, False, False]
    assert {p["provider"] for p in state["api_tier"]} == {"anthropic", "openai"}
    held = {s["service"]: s["gpu_held"] for s in state["services"]}
    assert held["vllm"] is True and held["web"] is False and "prefect-migrate" not in held


def test_run_goes_through_the_host_runners_checks(client):
    h = {"X-CSRF": client.csrf}
    assert client.post("/api/run/gpu-mode-library", json={"values": {}}).status_code == 400  # no CSRF header
    r = client.post("/api/run/gpu-mode-library", json={"values": {}}, headers=h)
    job = r.get_json()["job"]
    assert r.status_code == 200 and job["state"] == "queued" and (client.root / "runs" / "host-queue" / f"{job['id']}.json").exists()
    assert "still queued" in client.post("/api/run/gpu-mode-normal", json={"values": {}}, headers=h).get_json()["error"]
    assert "type 'keys'" in client.post("/api/run/gateway-keys", json={"values": {}}, headers=h).get_json()["error"]
    assert "not accepted" in client.post("/api/run/breaker-reset", json={"values": {"reason": "ok; reboot"}}, headers=h).get_json()["error"]
    assert "not run from the page" in client.post("/api/run/settings-set", json={"values": {"key": "a", "value": "b"}}, headers=h).get_json()["error"]
    latest = client.get("/api/actions?limit=1").get_json()["latest"]
    assert latest["id"] == job["id"] and client.get(f"/api/actions/{job['id']}").get_json()["job"]["label"] == "lfo gpu-mode library"
    log = client.get(f"/api/actions/{job['id']}/log").get_json()
    assert log["text"] == "" and log["next"] == 0 and log["job"]["state"] == "queued"
    assert client.get("/api/actions/../../etc").status_code == 404
    for path in ("/actions", f"/actions/{job['id']}", "/jobs"):
        assert client.get(path).status_code == 200, path
    assert client.post(f"/api/actions/{job['id']}/stop", headers=h).get_json() == {"ok": True}


def test_signed_out_api_calls_get_json_not_a_login_page(client):
    client.post("/logout", data={"csrf": client.csrf})
    r = client.get("/api/state")
    assert r.status_code == 401 and "log in" in r.get_json()["error"]


def test_settings_save_as_json_and_reset_to_default(client):
    h = {"X-CSRF": client.csrf, "Accept": "application/json"}
    f = client.root / "config" / "settings.yaml"
    r = client.post("/settings/budget.per_day_gbp", data={"value": "31"}, headers=h).get_json()
    assert r["ok"] and r["changed"] and "budget.per_day_gbp: 31.0" in f.read_text()
    bad = client.post("/settings/budget.per_day_gbp", data={"value": "-1"}, headers=h)
    assert bad.status_code == 400 and "below the minimum" in bad.get_json()["error"]
    r = client.post("/settings/budget.per_day_gbp/reset", headers=h).get_json()
    assert r["ok"] and r["value"] == 20.0 and "budget.per_day_gbp" not in f.read_text()
    assert Settings.load(f, environ={}).origins["budget.per_day_gbp"] == "default"
    assert client.post("/settings/env.bind_addr/reset", headers=h).status_code == 400


def test_status_screen_switches_the_obs_profile_as_a_whole(client):
    """Owner, 15 September 2026: starting and stopping obs belongs on the page. One lamp for the profile: lit when every
    service in it answers, partial when some do, and never offered for a profile that holds a GPU engine."""
    from orchestrator.web.controls import lamps
    page = client.get("/status").get_data(as_text=True)
    assert 'data-command="stack-profile-start" data-values=\'{"profile": "obs"}\'' in page  # obs is down in the fixture: start
    state = client.get("/api/state").get_json()["lamps"]
    profiles = {p["profile"]: p for p in state["profiles"]}
    assert set(profiles) == {"obs"}  # gpu and library belong to the GPU mode
    obs = profiles["obs"]
    assert obs["on"] is False and obs["answering"] == 0 and obs["total"] == 9 and "clickhouse" in obs["services"] and obs["legend"]
    part = {p["profile"]: p for p in lamps(client.root, ENV, [], probe=lambda s: s in ("grafana", "prometheus"))["profiles"]}["obs"]
    assert part["on"] is False and part["partial"] is True and part["answering"] == 2
    full = {p["profile"]: p for p in lamps(client.root, ENV, [], probe=lambda s: True)["profiles"]}["obs"]
    assert full["on"] is True and full["partial"] is False and full["command"] == "stack-profile-stop"
