"""Capability Matrix, hardware profiles and EXPLAIN v0."""

from pathlib import Path

import pytest

from orchestrator.capability_matrix import explain, load_matrix
from orchestrator.hardware_profile import load_profile
from orchestrator.models import load_registry
from orchestrator.taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent
MATRIX = load_matrix(ROOT / "config" / "capability-matrix.yaml")
DEV = load_profile(ROOT / "config" / "hardware-profiles" / "dev-rtx2060.yaml")
BUILD1 = load_profile(ROOT / "config" / "hardware-profiles" / "build1.yaml")
REG = load_registry(ROOT / "config" / "models.yaml")


def spec(**kw):
    d = dict(task_type="small_code_change", template_id="t", data_class="cloud_allowed", value_class="useful",
             objective={"primary": "max_accuracy"})
    d.update(kw)
    return TaskSpec(**d)


def test_l1_falls_through_to_c2_on_dev_profile():
    ex = explain(spec(), MATRIX, DEV)
    assert ex.chain == ["C2"]
    assert any("absent on profile dev-rtx2060" in r for r in ex.reasons)


def test_l1_available_on_build1():
    ex = explain(spec(), MATRIX, BUILD1)
    assert ex.chain == ["L1", "C2"]


def test_local_only_never_reaches_cloud():
    for prof in (DEV, BUILD1):
        ex = explain(spec(data_class="local_only"), MATRIX, prof)
        assert not any(t in ("C1", "C2") for t in ex.chain)


def test_cloud_after_approval_flags_approval():
    ex = explain(spec(data_class="cloud_after_approval"), MATRIX, BUILD1)
    assert ex.needs_approval


def test_unknown_task_type_refused():
    ex = explain(spec(task_type="nonexistent"), MATRIX, DEV)
    assert ex.chain == [] and any("not in the Capability Matrix" in r for r in ex.reasons)


def test_every_reason_logged_for_local_override():
    ex = explain(spec(overrides={"tier": "local"}), MATRIX, BUILD1)
    assert ex.chain == ["L1"]
    assert any("#local" in r for r in ex.reasons)


def test_registry_drops_tier_without_active_model():
    # L1 on Build 1 has no active model registered yet, so with the registry the chain is C2 only
    ex = explain(spec(), MATRIX, BUILD1, REG)
    assert ex.chain == ["C2"] and ex.models["C2"] == ["claude-code-haiku", "claude-code-sonnet", "claude-code-opus", "claude-code-fable"]
    assert any("tier L1 dropped" in r for r in ex.reasons)


def test_registry_excludes_testing_model_with_reason():
    ex = explain(spec(task_type="config_file", objective={"primary": "min_cost"}), MATRIX, DEV, REG)
    assert ex.models["L0"] == ["local-l0-placeholder"]
    assert any("example-testing-variant excluded" in r for r in ex.reasons)


def test_testing_model_included_by_taskspec_override_with_reason():
    from orchestrator.models import ModelRegistry
    reg = ModelRegistry.model_validate({"version": 0, "models": [
        {"id": "t", "provider": "vllm", "base_model": "x", "tiers": ["L0"], "status": "testing", "allowed_for": ["tasks"]}]})
    task = spec(task_type="config_file", objective={"primary": "min_cost"}, overrides={"allow_testing_models": True})
    ex = explain(task, MATRIX, DEV, reg)
    assert ex.models["L0"] == ["t"] and any("deliberate" in r for r in ex.reasons)
    assert explain(spec(task_type="config_file", objective={"primary": "min_cost"}), MATRIX, DEV, reg).chain == []


def test_web_mounts_the_code_read_only_and_no_service_mounts_the_docker_socket():
    """Decided 14 September 2026: the page is a remote control, so it must not be able to rewrite the code the host
    runner and the timers execute. It writes only run records and config (settings, reminder state)."""
    import yaml
    compose = yaml.safe_load((ROOT / "docker" / "compose.yaml").read_text(encoding="utf-8"))
    vols = compose["services"]["web"]["volumes"]
    assert "..:/app:ro" in vols
    assert sorted(v for v in vols if v.startswith("..") and not v.endswith(":ro")) == ["../config:/app/config", "../runs:/app/runs"]
    assert not any("docker.sock" in str(v) for s in compose["services"].values() for v in s.get("volumes", []))
