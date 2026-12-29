"""Ollama as a second local engine, the research gateway key, and GPU modes (normal, library, training).

Asked for on 13-14 September 2026 for a dependent RAG project: pulled and home-made models served on demand by
Ollama beside the always-on vLLM, research models reachable only with their own key, and the GPU handed between the
two by explicit modes rather than by memory contention."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from orchestrator import gateway, gpu_mode, residency
from orchestrator.hardware_profile import load_profile
from orchestrator.models import ModelRegistry, load_registry, render_litellm_config

ROOT = Path(__file__).resolve().parent.parent
DEV = load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml")
BUILD1 = load_profile(ROOT / "config" / "hardware-profiles" / "build1.yaml")
T0 = datetime(2026, 9, 14, 1, 0, tzinfo=timezone.utc)


def registry(*rows) -> ModelRegistry:
    return ModelRegistry.model_validate({"version": 1, "models": list(rows)})


LOCAL_VLLM = {"id": "l0", "provider": "vllm", "base_model": "Qwen/x", "tiers": ["L0"], "status": "active"}
LOCAL_OLLAMA = {"id": "lib-qwen", "provider": "ollama", "base_model": "qwen2.5:0.5b", "tiers": ["L0"], "status": "active"}
RESEARCH = {"id": "research-abliterated", "provider": "ollama", "base_model": "someone/abliterated:8b", "tiers": ["L0"], "status": "testing"}
CLOUD = {"id": "sonnet", "provider": "anthropic", "base_model": "claude-sonnet-5", "tiers": ["C1"], "status": "active"}


# ---- Ollama engine in the registry and the gateway configuration ----

def test_ollama_is_a_local_provider_with_its_own_engine():
    reg = registry(LOCAL_OLLAMA)
    assert reg.get("lib-qwen").engine == "ollama"


def test_gateway_config_serves_ollama_models_and_lists_testing_models():
    cfg = render_litellm_config(registry(LOCAL_VLLM, LOCAL_OLLAMA, RESEARCH, CLOUD), langfuse_callbacks=False, prometheus_metrics=False)
    import yaml
    rows = {r["model_name"]: r["litellm_params"] for r in yaml.safe_load(cfg.split("\n", 3)[-1])["model_list"]}
    assert rows["lib-qwen"] == {"model": "ollama_chat/qwen2.5:0.5b", "api_base": "http://ollama:11434"}
    # the gateway must know a testing model for the research key to reach it; the keys, not the list, are the gate
    assert "research-abliterated" in rows


def test_dormant_models_stay_out_of_the_gateway():
    dormant = {**LOCAL_OLLAMA, "id": "off", "status": "dormant"}
    assert "off" not in render_litellm_config(registry(dormant), langfuse_callbacks=False, prometheus_metrics=False)


# ---- the research key ----

def test_data_class_keys_never_include_testing_models():
    reg = registry(LOCAL_VLLM, LOCAL_OLLAMA, RESEARCH, CLOUD)
    assert gateway.models_for("local_only", reg) == ["l0", "lib-qwen"]
    assert "research-abliterated" not in gateway.models_for("cloud_allowed", reg)
    assert "research-abliterated" not in gateway.models_for("cloud_after_approval", reg)


def test_research_key_reaches_local_and_testing_models_but_never_the_cloud():
    reg = registry(LOCAL_VLLM, LOCAL_OLLAMA, RESEARCH, CLOUD)
    assert gateway.research_models(reg) == ["l0", "lib-qwen", "research-abliterated"]
    assert "sonnet" not in gateway.research_models(reg)


def test_ensure_keys_creates_the_research_key(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LITELLM_MASTER_KEY=m\n", encoding="utf-8")
    sent = []
    monkeypatch.setattr(gateway, "_post", lambda base, path, token, body: (sent.append(body) or (200, {"key": "sk-" + body["key_alias"]})))
    lines = gateway.ensure_keys("http://gw", "m", registry(LOCAL_VLLM, RESEARCH), env)
    research = [b for b in sent if b["key_alias"] == "lfo-research"]
    assert research and research[0]["models"] == ["l0", "research-abliterated"]
    assert "LFO_KEY_RESEARCH=sk-lfo-research" in env.read_text(encoding="utf-8")
    assert not any("sk-" in ln for ln in lines)  # key values are never printed


def test_ensure_keys_must_fail_on_a_refused_key_request(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    monkeypatch.setattr(gateway, "_post", lambda *a: (403, {"error": "no"}))
    with pytest.raises(RuntimeError, match="key generation failed"):
        gateway.ensure_keys("http://gw", "m", registry(LOCAL_VLLM), env)


def test_the_shipped_registry_keeps_research_models_out_of_the_everyday_key():
    reg = load_registry(ROOT / "config" / "models.yaml")
    testing = {m.id for m in reg.models if m.status == "testing"}
    assert testing and not testing & set(gateway.models_for("local_only", reg))


# ---- hardware profiles declare what each mode pauses ----

def test_dev_profile_modes_pause_the_one_engine():
    assert gpu_mode.plan(DEV, "library") == {"stop": ["vllm"], "start": ["ollama"], "paused_tiers": ["L0"]}
    assert gpu_mode.plan(DEV, "training") == {"stop": ["vllm"], "start": [], "paused_tiers": ["L0"]}
    assert gpu_mode.plan(DEV, "normal") == {"stop": [], "start": [], "paused_tiers": []}


def test_build1_keeps_the_small_card_serving_in_library_mode():
    assert BUILD1.gpus[2].vram_gb == 12  # the owner's 12 GB third card runs the always-on model
    assert gpu_mode.plan(BUILD1, "library") == {"stop": ["vllm-l1"], "start": ["ollama"], "paused_tiers": ["L1"]}
    assert BUILD1.tier_bindings["L0"].gpus == [2]


def test_unknown_mode_must_fail():
    with pytest.raises(ValueError, match="unknown GPU mode"):
        gpu_mode.plan(DEV, "turbo")


# ---- switching ----

@pytest.fixture(autouse=True)
def _ollama_folder(request, tmp_path):
    if "checks_ollamas_data_folder" not in request.node.name:
        (tmp_path / "docker" / "data" / "ollama").mkdir(parents=True)


class FakeDocker:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[cmd.index("-f") + 2:] if "-f" in cmd else cmd)
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def test_switch_to_library_stops_vllm_before_starting_ollama(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    assert docker.calls == [["stop", "vllm"], ["up", "-d", "ollama"]]
    st = gpu_mode.read_state(tmp_path)
    assert st["mode"] == "library" and st["paused_tiers"] == ["L0"] and st["idle_since"] == T0.isoformat()


def test_switch_back_to_normal_stops_ollama_and_waits_for_vllm(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    probed = []
    gpu_mode.switch(tmp_path, DEV, "normal", run=docker, now=T0, health=lambda url: probed.append(url) or True)
    assert docker.calls[2:] == [["stop", "ollama"], ["up", "-d", "vllm"]]
    assert probed and probed[0].endswith("/health")
    assert gpu_mode.read_state(tmp_path)["mode"] == "normal"


def test_switching_between_two_paused_modes_goes_through_normal_order(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    gpu_mode.switch(tmp_path, DEV, "training", run=docker, now=T0, health=lambda url: True)
    assert docker.calls[2:] == [["stop", "ollama"]]  # vLLM stays stopped; Ollama leaves the card to training
    assert gpu_mode.read_state(tmp_path)["mode"] == "training"


def test_same_mode_is_a_no_op(tmp_path):
    docker = FakeDocker()
    assert "already" in gpu_mode.switch(tmp_path, DEV, "normal", run=docker, now=T0, health=lambda url: True)[0]
    assert docker.calls == []


def test_a_failed_docker_command_must_fail_and_leave_the_state_alone(tmp_path):
    def broken(cmd, **kw):
        return type("R", (), {"returncode": 1, "stdout": "", "stderr": "no socket"})()
    with pytest.raises(RuntimeError, match="no socket"):
        gpu_mode.switch(tmp_path, DEV, "library", run=broken, now=T0, health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "normal"


def test_engine_that_never_becomes_healthy_must_fail(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    with pytest.raises(RuntimeError, match="did not become healthy"):
        gpu_mode.switch(tmp_path, DEV, "normal", run=docker, now=T0, health=lambda url: False, wait_s=0)


# ---- automatic return from library mode ----

def test_library_mode_returns_to_normal_after_the_idle_time(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    early = gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=lambda: [], run=docker, now=T0 + timedelta(minutes=10), health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "library" and "idle" in early
    late = gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=lambda: [], run=docker, now=T0 + timedelta(minutes=21), health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "normal" and "returned" in late


def test_a_loaded_model_resets_the_idle_clock(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=lambda: ["qwen2.5:0.5b"], run=docker, now=T0 + timedelta(minutes=30), health=lambda url: True)
    st = gpu_mode.read_state(tmp_path)
    assert st["mode"] == "library" and st["idle_since"] is None
    gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=lambda: [], run=docker, now=T0 + timedelta(minutes=35), health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["idle_since"] == (T0 + timedelta(minutes=35)).isoformat()


def test_training_mode_never_returns_by_itself(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "training", run=docker, now=T0, health=lambda url: True)
    gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=lambda: [], run=docker, now=T0 + timedelta(days=1), health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "training"


def test_unreachable_ollama_is_not_taken_for_idle(tmp_path):
    docker = FakeDocker()
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)

    def down():
        raise OSError("connection refused")
    out = gpu_mode.refresh(tmp_path, DEV, idle_minutes=20, loaded=down, run=docker, now=T0 + timedelta(hours=2), health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "library" and "could not ask Ollama" in out


# ---- work that needs a paused tier ----

def test_interactive_work_on_a_paused_tier_is_refused_with_the_way_back(tmp_path):
    gpu_mode.switch(tmp_path, DEV, "library", run=FakeDocker(), now=T0, health=lambda url: True)
    with pytest.raises(RuntimeError, match=r"GPU mode library.*lfo gpu-mode normal"):
        gpu_mode.hold_or_refuse(tmp_path, "L0", "interactive")


def test_batch_work_on_a_paused_tier_waits_until_the_mode_ends(tmp_path):
    gpu_mode.switch(tmp_path, DEV, "library", run=FakeDocker(), now=T0, health=lambda url: True)
    polls = []

    def sleep(s):
        polls.append(s)
        if len(polls) == 2:
            gpu_mode.write_state(tmp_path, {"mode": "normal", "paused_tiers": []})
    waited = gpu_mode.hold_or_refuse(tmp_path, "L0", "batch", sleep=sleep, poll_s=30)
    assert polls == [30, 30] and waited == 60


def test_work_on_a_tier_the_mode_does_not_pause_runs_at_once(tmp_path):
    gpu_mode.write_state(tmp_path, {"mode": "library", "paused_tiers": ["L1"]})
    assert gpu_mode.hold_or_refuse(tmp_path, "L0", "interactive") == 0


def test_a_corrupt_state_file_must_fail_loudly(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "gpu-mode.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="gpu-mode.json"):
        gpu_mode.read_state(tmp_path)


# ---- the tool swap must not undo a mode ----

def test_a_gpu_exclusive_tool_refuses_to_pause_the_engine_outside_normal_mode(tmp_path):
    gpu_mode.write_state(tmp_path, {"mode": "library", "paused_tiers": ["L0"]})
    with pytest.raises(RuntimeError, match="GPU mode library"):
        residency.pause_engine(tmp_path, run=FakeDocker())


# ---- defects found by the live check on 14 September 2026 ----

def test_a_refusal_from_the_run_is_answered_503_not_a_dropped_connection(monkeypatch):
    """The interactive refusal fired, but the API only caught ValueError: the handler thread died and curl saw HTTP 000."""
    import http.client, threading
    from http.server import ThreadingHTTPServer
    from orchestrator import api
    monkeypatch.setenv("LFO_API_TOKEN", "tok-1")
    def paused(body, headers):
        raise RuntimeError("local tier L0 is paused: GPU mode library. Return with `./lfo gpu-mode normal`")
    monkeypatch.setattr(api, "openai_chat", paused)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        body = json.dumps({"model": "lfo-local", "messages": [{"role": "user", "content": "hi"}]}).encode()
        c.request("POST", "/v1/chat/completions", body, {"Authorization": "Bearer tok-1", "Content-Length": str(len(body))})
        r = c.getresponse()
        assert r.status == 503 and "gpu-mode normal" in json.loads(r.read())["error"]
    finally:
        httpd.shutdown()


def test_gate_allowed_counts_an_unknown_model_as_not_allowed():
    """A 400 "Invalid model name" (the gateway never loaded the model) was reported as allowed."""
    assert gateway.gate_allowed(200) and gateway.gate_allowed(500)  # a backend error is the backend's, not the gate's
    assert not gateway.gate_allowed(400) and not gateway.gate_allowed(401) and not gateway.gate_allowed(403) and not gateway.gate_allowed(404)


def test_library_mode_checks_ollamas_data_folder_before_stopping_anything(tmp_path):
    """Docker creates a missing bind-mount folder as root; Ollama runs as the user and crash-looped while vLLM was
    already stopped. The check runs before the first stop."""
    docker = FakeDocker()
    with pytest.raises(RuntimeError, match="docker/data/ollama"):
        gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    assert docker.calls == []
    (tmp_path / "docker" / "data" / "ollama").mkdir(parents=True)
    gpu_mode.switch(tmp_path, DEV, "library", run=docker, now=T0, health=lambda url: True)
    assert gpu_mode.read_state(tmp_path)["mode"] == "library"


# ---- the nightly canary while a GPU mode holds the card ----

def _canary_root(tmp_path, mode=None, paused=()):
    import shutil
    root = tmp_path / "repo"
    (root / "config" / "golden" / "config_file").mkdir(parents=True)
    shutil.copy(ROOT / "config" / "templates.yaml", root / "config" / "templates.yaml")
    (root / "config" / "models.yaml").write_text(json.dumps({"version": 1, "models": [LOCAL_VLLM, LOCAL_OLLAMA]}))
    (root / "config" / "golden" / "config_file" / "a.yaml").write_text(json.dumps({"id": "a", "input": "one service", "reference": {"l0": "x", "lib-qwen": "y"}}))
    (root / ".env").write_text("LFO_KEY_LOCAL_ONLY=sk-test\n")
    if mode:
        gpu_mode.write_state(root, {"mode": mode, "since": T0.isoformat(), "set_by": "test", "paused_tiers": list(paused), "idle_since": None})
    return root


def test_canary_skips_a_model_whose_tier_a_gpu_mode_paused(tmp_path, monkeypatch):
    # found 14 September 2026: the 04:10 canary failed with HTTP 500 because library mode had stopped vLLM
    from orchestrator import jobs_impl
    calls = []
    monkeypatch.setattr(jobs_impl, "gateway_call", lambda base, key, model, *a, **k: calls.append(model) or {"text": "x" if model == "l0" else "y"})
    root = _canary_root(tmp_path, "library", ["L0"])
    lines = jobs_impl.canary(root, ["l0", "lib-qwen"])
    assert calls == ["lib-qwen"]  # Ollama serves library mode, so its model is still checked
    assert any(ln.startswith("skipped l0: tier L0 is paused by GPU mode library") for ln in lines) and "ok   a / lib-qwen" in lines
    only_vllm = jobs_impl.canary(root, ["l0"])
    assert only_vllm[-1].startswith("canary skipped: every model's tier is paused by GPU mode library") and calls == ["lib-qwen"]
    root2 = _canary_root(tmp_path / "t", "training", ["L0"])
    assert jobs_impl.canary(root2, ["lib-qwen"])[-1].startswith("canary skipped")  # training starts no engine at all


def test_canary_runs_every_model_in_normal_mode(tmp_path, monkeypatch):
    from orchestrator import jobs_impl
    calls = []
    monkeypatch.setattr(jobs_impl, "gateway_call", lambda base, key, model, *a, **k: calls.append(model) or {"text": "x"})
    root = _canary_root(tmp_path)
    assert jobs_impl.canary(root, ["l0"]) == ["ok   a / l0"] and calls == ["l0"]
    assert list((root / "runs").glob("canary-*.json"))
