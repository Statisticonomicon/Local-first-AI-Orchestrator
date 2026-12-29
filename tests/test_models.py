"""Model registry: statuses, routing eligibility, gateway config, simulated cost."""

from pathlib import Path

import pytest
import yaml

from orchestrator.models import ModelRegistry, load_registry, render_litellm_config, simulated_cost

ROOT = Path(__file__).resolve().parent.parent
REG = load_registry(ROOT / "config" / "models.yaml")


def test_testing_models_are_not_routable():
    t = [m for m in REG.models if m.status == "testing"]
    assert t and all(not m.routable() for m in t)


def test_testing_model_routable_only_when_deliberately_allowed():
    reg = ModelRegistry.model_validate({"version": 0, "models": [
        {"id": "x", "provider": "vllm", "base_model": "m", "tiers": ["L0"], "status": "testing", "allowed_for": ["tasks"]},
        {"id": "y", "provider": "vllm", "base_model": "m", "tiers": ["L0"], "status": "testing", "allowed_for": ["evaluation"]}]})
    assert not reg.get("x").routable() and reg.get("x").routable(allow_testing=True)
    assert not reg.get("y").routable(allow_testing=True)  # evaluation-only stays out even when allowed


def test_duplicate_ids_rejected():
    row = {"id": "x", "provider": "vllm", "base_model": "m", "tiers": ["L0"]}
    with pytest.raises(ValueError):
        ModelRegistry.model_validate({"version": 0, "models": [row, dict(row)]})


def test_candidates_filter_by_tier_and_engine():
    routable, excluded = REG.candidates("L0", "vllm")
    assert "local-l0-placeholder" in [m.id for m in routable]
    assert "example-testing-variant" in [m.id for m in excluded]
    routable, _ = REG.candidates("C1", "api")
    assert routable == []  # all C1 models are dormant by decision


def test_litellm_config_has_active_and_testing_gateway_models():
    # testing models are listed since 14 September 2026 so the research key can reach them; the keys are the gate
    # (tests/test_gpu_modes.py proves no data-class key lists one). Dormant models stay out.
    cfg = yaml.safe_load(render_litellm_config(REG).split("\n", 3)[3])
    names = [m["model_name"] for m in cfg["model_list"]]
    assert "local-l0-placeholder" in names and "example-testing-variant" in names
    assert "anthropic-sonnet-5" not in names and "openai-placeholder" not in names
    assert "claude-code-fable" not in names
    assert cfg["litellm_settings"]["drop_params"] is False


def test_unpriced_model_raises_instead_of_costing_zero():
    m = REG.get("claude-code-fable").model_copy(deep=True)
    m.pricing.input_per_m, m.pricing.output_per_m = None, None  # the rows are priced since 12 September 2026; strip them here
    with pytest.raises(ValueError):
        simulated_cost(m, 1000, 1000)


def test_priced_model_cost():
    m = REG.get("claude-code-fable").model_copy(deep=True)
    m.pricing.input_per_m, m.pricing.output_per_m = 3.0, 15.0
    assert simulated_cost(m, 1_000_000, 100_000) == pytest.approx(3.0 + 1.5)
