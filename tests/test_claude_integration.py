"""bin/install-claude-integration.sh: the skill is rendered with this project's path, the SessionStart hook is added
once, and every other setting and hook in the profile survives, however often it is re-run."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "install-claude-integration.sh"
pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed; the installer needs it")


def _install(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True)


def _lfo_hooks(settings: dict) -> list[dict]:
    return [h for group in settings["hooks"]["SessionStart"] for h in group["hooks"] if "lfo-session-status" in h["command"]]


def test_fresh_profile_gets_a_rendered_skill_and_one_hook(tmp_path):
    r = _install("--profile", "personal", str(tmp_path))
    assert r.returncode == 0, r.stderr
    skill = (tmp_path / "skills" / "local-first-orchestrator" / "SKILL.md").read_text()
    assert "@LFO_ROOT@" not in skill and str(ROOT) in skill and skill.startswith("---\nname: local-first-orchestrator\n")
    hooks = _lfo_hooks(json.loads((tmp_path / "settings.json").read_text()))
    assert len(hooks) == 1 and hooks[0]["command"].endswith("--profile personal 2>/dev/null || true")


def test_rerun_keeps_other_settings_and_hooks_and_never_duplicates(tmp_path):
    existing = {"model": "opus", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo usage", "timeout": 20}]}],
                                           "Notification": [{"hooks": [{"type": "command", "command": "paplay x"}]}]}}
    (tmp_path / "settings.json").write_text(json.dumps(existing))
    assert _install("--profile", "work", str(tmp_path)).returncode == 0
    assert _install("--profile", "work", str(tmp_path)).returncode == 0
    s = json.loads((tmp_path / "settings.json").read_text())
    assert s["model"] == "opus" and s["hooks"]["Notification"] == existing["hooks"]["Notification"]
    assert s["hooks"]["SessionStart"][0] == existing["hooks"]["SessionStart"][0]
    hooks = _lfo_hooks(s)
    assert len(hooks) == 1 and "--profile work" in hooks[0]["command"]
    assert list(tmp_path.glob("settings.json.bak-lfo-*"))  # a backup before every change


def test_bad_arguments_and_broken_settings_change_nothing(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    assert _install("--profile", "office", str(tmp_path)).returncode == 2
    r = _install("--profile", "personal", str(tmp_path))
    assert r.returncode == 1 and "not valid JSON" in r.stderr
    assert (tmp_path / "settings.json").read_text() == "{not json"
    assert _install("--profile", "personal", str(tmp_path / "absent")).returncode == 1
