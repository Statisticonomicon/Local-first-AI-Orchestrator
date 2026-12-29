"""Reminders: due logic."""

from datetime import date

from orchestrator.reminders import Reminders, due, mark_done, snooze, trigger

REG = Reminders.model_validate({"version": 0, "reminders": [
    {"id": "p", "text": "prices", "every_days": 30},
    {"id": "g", "text": "golden", "every_days": None}]})


def test_periodic_due_when_never_done_then_not_after_done():
    state = {}
    assert [r.id for r in due(REG, state, date(2026, 9, 11))] == ["p"]
    mark_done(state, "p", date(2026, 9, 11))
    assert due(REG, state, date(2026, 10, 1)) == []
    assert [r.id for r in due(REG, state, date(2026, 10, 12))] == ["p"]


def test_snooze_and_event_driven():
    state = {}
    snooze(state, "p", 10, date(2026, 9, 11))
    assert due(REG, state, date(2026, 9, 15)) == []
    trigger(state, "g")
    assert [r.id for r in due(REG, state, date(2026, 9, 15))] == ["g"]
    mark_done(state, "g", date(2026, 9, 15))
    assert due(REG, state, date(2026, 9, 16)) == []
