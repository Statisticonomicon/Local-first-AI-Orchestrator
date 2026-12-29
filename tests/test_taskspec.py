"""TaskSpec v0 validation rules."""

import pytest

from orchestrator.taskspec import Primary, TaskSpec


def base(**kw):
    d = dict(task_type="chat_turn", template_id="chat", data_class="cloud_allowed", value_class="useful",
             objective={"primary": "min_cost"})
    d.update(kw)
    return d


def test_throwaway_forces_min_cost():
    t = TaskSpec(**base(value_class="throwaway", objective=None))
    assert t.objective.primary == Primary.MIN_COST


def test_conflicting_preset_is_an_error():
    with pytest.raises(ValueError):
        TaskSpec(**base(value_class="critical", objective={"primary": "min_cost"}))


def test_useful_requires_explicit_objective():
    with pytest.raises(ValueError):
        TaskSpec(**base(objective=None))


def test_cloud_override_outside_local_only_is_an_error():
    with pytest.raises(ValueError):
        TaskSpec(**base(data_class="local_only", overrides={"tier": "fable"}))


def test_creativity_reserved_but_refused():
    t = TaskSpec(**base(objective={"primary": "max_creativity"}))
    with pytest.raises(NotImplementedError):
        t.check_supported()


def test_step_retry_safety():
    t = TaskSpec(**base(steps=[{"id": "a"}, {"id": "b", "effect": "writes_fs"}]))
    assert t.steps[0].retry_safe and not t.steps[1].retry_safe


def test_frontier_on_local_only_material_is_refused_like_a_named_model():
    """Found by the 13 September 2026 review: tier=cloud (#frontier) was missing from the check, so `summarise this
    #frontier` validated and then failed later as "task cannot run on this profile", hiding the real conflict."""
    from orchestrator.tags import taskspec_from_text
    with pytest.raises(ValueError, match="tier=cloud is outside data_class=local_only.*#cloud"):
        TaskSpec(**base(data_class="local_only", overrides={"tier": "cloud"}))
    with pytest.raises(ValueError, match="#cloud"):
        taskspec_from_text("summarise this #frontier")
    assert taskspec_from_text("summarise this #frontier #cloud").overrides.tier.value == "cloud"
    assert TaskSpec(**base(data_class="local_only", overrides={"tier": "local"})).overrides.tier.value == "local"
