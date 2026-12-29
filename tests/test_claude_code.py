"""Claude Code adapter: parsing the JSON result (captured 11 September 2026)."""

from pathlib import Path

import pytest

from orchestrator.claude_code import parse_result

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_result.json"


def test_parse_captures_usage_and_cost():
    r = parse_result(FIXTURE.read_text())
    assert r.text == "pong" and not r.is_error and r.session_id == "abc-123"
    assert r.input_tokens == 2 and r.output_tokens == 4 and r.cache_creation_input_tokens == 19624 and r.cache_read_input_tokens == 10126
    assert r.total_tokens == 29756
    assert r.total_cost_usd_reported == pytest.approx(0.202368)
    assert {m.model for m in r.per_model} == {"claude-haiku-4-5-20251001", "claude-opus-5[1m]"}


def test_parse_rejects_non_json_and_wrong_shape():
    with pytest.raises(ValueError):
        parse_result("not json")
    with pytest.raises(ValueError):
        parse_result('{"foo": 1}')
