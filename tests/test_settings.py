"""Settings registry: precedence, validation, documentation."""

from pathlib import Path

import pytest

from orchestrator.settings import BY_KEY, REGISTRY, Settings, render_doc


def test_defaults_load_without_file():
    s = Settings.load(None, environ={})
    assert s.get("budget.per_day_gbp") == 20.0 and s.origins["budget.per_day_gbp"] == "default"


def test_file_then_env_precedence(tmp_path: Path):
    f = tmp_path / "settings.yaml"
    f.write_text("budget.per_day_gbp: 30\n", encoding="utf-8")
    s = Settings.load(f, environ={})
    assert s.get("budget.per_day_gbp") == 30.0 and s.origins["budget.per_day_gbp"] == "file"
    s = Settings.load(f, environ={"LFO_BUDGET_PER_DAY_GBP": "45.5"})
    assert s.get("budget.per_day_gbp") == 45.5 and s.origins["budget.per_day_gbp"] == "env"


def test_range_and_enum_validation(tmp_path: Path):
    with pytest.raises(ValueError):
        Settings.load(None, environ={"LFO_ROUTING_CONTROL_ARM_FRACTION": "0.5"})
    with pytest.raises(ValueError):
        Settings.load(None, environ={"LFO_ROUTING_DEFAULT_EFFORT": "turbo"})
    f = tmp_path / "settings.yaml"
    f.write_text("not.a.setting: 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        Settings.load(f, environ={})


def test_set_in_file_roundtrip(tmp_path: Path):
    f = tmp_path / "settings.yaml"
    f.write_text("# comment\nbudget.per_task_gbp: 5.0\n", encoding="utf-8")
    Settings.set_in_file(f, "budget.per_task_gbp", "7.5")
    Settings.set_in_file(f, "routing.default_effort", "high")
    text = f.read_text(encoding="utf-8")
    assert "# comment" in text and "budget.per_task_gbp: 7.5" in text and "routing.default_effort: high" in text
    with pytest.raises(ValueError):
        Settings.set_in_file(f, "env.bind_addr", "0.0.0.0")


def test_secrets_never_printed():
    s = Settings.load(None, environ={"ANTHROPIC_API_KEY": "sk-secret"})
    assert s.get("secret.anthropic_api_key") == "(set)" and "sk-secret" not in s.render_show()


def test_doc_lists_every_key_and_controls():
    doc = render_doc()
    for spec in REGISTRY:
        assert f"`{spec.key}`" in doc
    assert BY_KEY["budget.currency"].control() == "text box"
    assert BY_KEY["routing.default_effort"].control() == "dropdown"  # six effort levels since 0.9.0
    assert BY_KEY["budget.per_day_gbp"].control() == "slider with number box"
    assert BY_KEY["budget.simulate_cloud_costs"].control() == "toggle"


def test_secret_accessor_follows_registry_pointer():
    s = Settings.load(None, environ={"ANTHROPIC_API_KEY": "sk-x"})
    assert s.secret("secret.anthropic_api_key") == "sk-x"
    with pytest.raises(LookupError):
        s.secret("secret.openai_api_key")
    with pytest.raises(KeyError):
        s.secret("budget.per_day_gbp")


def test_every_setting_has_role_and_scope():
    from orchestrator.settings import ROLES, SCOPES
    for spec in REGISTRY:
        assert spec.role in ROLES and spec.scope in SCOPES, spec.key
    assert BY_KEY["budget.per_day_gbp"].role == "constraint" and BY_KEY["serving.max_model_len"].scope == "machine"
    assert "budget.usd_to_gbp" not in BY_KEY and BY_KEY["budget.currency"].type == "str"


def test_every_setting_type_is_a_known_type():
    # found 14 September 2026: three specs said "string", which no control mapping or validator knows
    from orchestrator.settings import TYPES
    for spec in REGISTRY:
        assert spec.type in TYPES, spec.key


def test_set_in_file_keeps_a_trailing_comment_and_writes_one_line(tmp_path: Path):
    f = tmp_path / "settings.yaml"
    f.write_text("budget.per_day_gbp: 20.0   # from the ledger, 12 September\nrelease.licence.project_name: 'a # b'  # quoted hash\nbudget.currency: USD\n", encoding="utf-8")
    Settings.set_in_file(f, "budget.per_day_gbp", "30")
    Settings.set_in_file(f, "release.licence.project_name", "word " * 40)
    lines = f.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "budget.per_day_gbp: 30.0   # from the ledger, 12 September"
    assert lines[1].startswith("release.licence.project_name: ") and lines[1].endswith("  # quoted hash") and len(lines) == 3  # a long value is not wrapped
    assert Settings.load(f, environ={}).get("release.licence.project_name") == "word " * 40
    assert Settings.load(f, environ={}).get("budget.currency") == "USD"


def test_set_in_file_drops_the_old_values_continuation_lines(tmp_path: Path):
    f = tmp_path / "settings.yaml"
    f.write_text("release.licence.project_name: a very long name\n  that a person wrapped\nbudget.currency: USD\n", encoding="utf-8")
    Settings.set_in_file(f, "release.licence.project_name", "short")
    assert f.read_text(encoding="utf-8") == "release.licence.project_name: short\nbudget.currency: USD\n"


def test_set_in_file_replaces_the_file_atomically(tmp_path: Path, monkeypatch):
    f = tmp_path / "settings.yaml"
    f.write_text("budget.per_day_gbp: 20.0\n", encoding="utf-8")
    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr("orchestrator.settings.os.replace", boom)
    with pytest.raises(OSError):
        Settings.set_in_file(f, "budget.per_day_gbp", "30")
    assert f.read_text(encoding="utf-8") == "budget.per_day_gbp: 20.0\n" and list(tmp_path.iterdir()) == [f]  # untouched, no temporary file left


def test_unset_in_file_returns_a_setting_to_its_default(tmp_path: Path):
    f = tmp_path / "settings.yaml"
    f.write_text("# head\nbudget.per_day_gbp: 30.0  # why\nbudget.currency: USD\n", encoding="utf-8")
    assert Settings.unset_in_file(f, "budget.per_day_gbp") is True
    assert f.read_text(encoding="utf-8") == "# head\nbudget.currency: USD\n"
    s = Settings.load(f, environ={})
    assert s.get("budget.per_day_gbp") == 20.0 and s.origins["budget.per_day_gbp"] == "default"
    assert Settings.unset_in_file(f, "budget.per_day_gbp") is False  # already at its default: nothing written
    with pytest.raises(ValueError):
        Settings.unset_in_file(f, "env.bind_addr")
