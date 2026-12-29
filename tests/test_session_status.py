"""The session-start status line for Claude Code sessions: whether the orchestrator can take delegated work right now.

Asked for by the owner on 15 September 2026: this and future Claude Code sessions, in both profiles, use the
orchestrator. The line must never break a session start, never start or reset anything, and in the work profile
must forbid every data class but local_only (the cloud tier runs on the personal Claude account)."""
import json

import pytest

from orchestrator import session_status as ss

UP = {"status": "ok", "interface_version": 0}
NORMAL = {"mode": "normal", "paused_tiers": []}
CLOSED = {"tripped": False}
URL = "http://127.0.0.1:4100"


def test_up_in_normal_mode_invites_delegation_with_local_only_by_default():
    text = ss.summarise(UP, NORMAL, CLOSED, "personal", URL)
    assert text.startswith("Local-First Orchestrator: UP")
    assert "local-first-orchestrator" in text and "local_only" in text
    assert "work profile" not in text


def test_down_says_not_to_start_it_and_not_to_delegate():
    text = ss.summarise(None, None, None, "personal", URL)
    assert text.startswith("Local-First Orchestrator: DOWN") and URL in text
    assert "do not start it unasked" in text and "Delegate" not in text


def test_a_tripped_breaker_and_a_paused_gpu_are_named():
    tripped = ss.summarise(UP, NORMAL, {"tripped": True, "reason": "429 from provider"}, "personal", URL)
    assert "breaker is TRIPPED (429 from provider)" in tripped and "do not reset it unasked" in tripped
    library = ss.summarise(UP, {"mode": "library", "paused_tiers": ["L0"]}, CLOSED, "personal", URL)
    assert "GPU mode library" in library and "L0" in library


def test_work_profile_allows_local_only_and_nothing_else():
    text = ss.summarise(UP, NORMAL, CLOSED, "work", URL)
    assert "work profile: local_only only" in text and "cloud_allowed" in text


def test_an_unknown_profile_is_refused():
    with pytest.raises(ValueError):
        ss.summarise(UP, NORMAL, CLOSED, "office", URL)


def test_api_url_reads_only_the_address_keys_from_env(tmp_path):
    (tmp_path / ".env").write_text("LFO_API_TOKEN=abc123secretvalue\nBIND_ADDR=192.0.2.9\nLFO_API_PORT=4999\n")
    assert ss.api_url(tmp_path) == "http://192.0.2.9:4999"
    empty = tmp_path / "none"
    empty.mkdir()
    assert ss.api_url(empty) == "http://127.0.0.1:4100"


def test_main_prints_valid_hook_json_and_exits_zero_when_everything_is_missing(tmp_path, capsys):
    def refuse(url, timeout):
        raise OSError("connection refused")
    assert ss.main(["--profile", "work", "--root", str(tmp_path)], fetch=refuse, in_container=False) == 0
    out = json.loads(capsys.readouterr().out)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert ctx.startswith("Local-First Orchestrator: DOWN") and "work profile" in ctx


def test_inside_a_container_the_hook_says_nothing(capsys):
    """Found 15 September 2026: the orchestrator's C2 tier runs `claude -p` in the control-plane container with the
    personal ~/.claude mounted, so this hook ran there too and told every C2 call the orchestrator was DOWN (loopback
    is the container). The orchestrator's own Claude calls must not be told to delegate to the orchestrator."""
    def must_not_ask(url, timeout):
        raise AssertionError("the API was asked from inside a container")
    assert ss.main(["--profile", "personal"], fetch=must_not_ask, in_container=True) == 0
    assert capsys.readouterr().out == ""
