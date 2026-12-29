"""A task whose input file cannot be found is refused before any model call.

Found 15 September 2026 while wiring Claude Code sessions to the orchestrator: a TaskSpec naming a file outside the
container's view ran on its instruction alone and came back `RESULT: verified` with an answer about the instruction,
because intake recorded the path in `missing` and nothing read that list. Plausible, verified and wrong."""
from pathlib import Path

import pytest
import yaml

from orchestrator.intake import missing_inputs
from orchestrator.settings import Settings
from orchestrator.taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent


def _task(inputs: list[dict]) -> TaskSpec:
    return TaskSpec.model_validate({"task_type": "summary", "template_id": "quicktask_v0", "inputs": inputs,
                                    "data_class": "local_only", "value_class": "throwaway", "lane": "interactive",
                                    "overrides": {"tier": "local"}})


def test_present_files_and_text_are_not_missing(tmp_path):
    (tmp_path / "notes.txt").write_text("hello")
    task = _task([{"kind": "file", "path": "notes.txt"}, {"kind": "text", "content": "Summarise it."},
                  {"kind": "file", "path": str(tmp_path / "notes.txt")}])
    assert missing_inputs(task, tmp_path) == []


def test_missing_file_and_image_paths_are_listed_and_refs_are_ignored(tmp_path):
    task = _task([{"kind": "file", "path": "gone.txt"}, {"kind": "image", "path": "/nowhere/page.jpg"},
                  {"kind": "ref", "path": "resolved-by-a-template"}])
    assert missing_inputs(task, tmp_path) == [str(tmp_path / "gone.txt"), "/nowhere/page.jpg"]


def test_run_task_refuses_a_missing_input_before_calling_any_model(tmp_path, monkeypatch):
    from orchestrator.executor import run_task
    monkeypatch.setenv("LFO_KEY_LOCAL_ONLY", "sk-x")
    monkeypatch.setenv("POSTGRES_HOST_PORT", "1")
    calls = []

    def must_not_be_called(*a, **k):
        calls.append(a)
        raise AssertionError("a model was called for a task whose input is missing")

    task = _task([{"kind": "file", "path": "/nowhere/outside-the-container.txt"}, {"kind": "text", "content": "Rewrite the file above."}])
    with pytest.raises(ValueError, match="input not found: /nowhere/outside-the-container.txt") as exc:
        run_task(task, tmp_path, Settings.load(None, environ={}), call=must_not_be_called, cc_run=must_not_be_called)
    assert "LFO_ON_HOST=1" in str(exc.value) and calls == []
