"""Flow helpers that need no Prefect server: lease names, approval decision, limits per profile."""

from pathlib import Path

from orchestrator.flows import Approval, lease_names, limits_for_profile, needs_approval
from orchestrator.settings import Settings
from orchestrator.taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent


def spec(**kw):
    d = dict(task_type="config_file", template_id="quicktask_v0", data_class="cloud_allowed", value_class="useful",
             objective={"primary": "min_cost"}, lane="interactive",
             inputs=[{"kind": "text", "content": "Define one service named redis using image redis:7."}])
    d.update(kw)
    return TaskSpec(**d)


def test_lease_names_and_limits(monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    assert lease_names(spec(), ROOT) == ["lane-interactive", "gpu-0"]
    limits = limits_for_profile(ROOT, Settings.load(None, environ={}))
    assert limits["gpu-0"] == 1 and limits["lane-interactive"] == 4 and limits["lane-batch"] in (1, 4)  # 1 by day, the cap by night


def test_needs_approval_only_above_threshold(monkeypatch):
    monkeypatch.setenv("HARDWARE_PROFILE", "dev-rtx2060")
    s = Settings.load(ROOT / "config" / "settings.yaml", environ={})
    assert needs_approval(spec(), ROOT, s) is None  # min_cost picks the local plan
    tight = Settings.load(ROOT / "config" / "settings.yaml", environ={"LFO_BUDGET_APPROVAL_THRESHOLD_GBP": "0.1"})
    reason = needs_approval(spec(objective={"primary": "max_accuracy"}), ROOT, tight)
    assert reason and reason.startswith("C2:") and "approval threshold" in reason
    assert needs_approval(spec(data_class="local_only", overrides={"tier": "local"}), ROOT, tight) is None


def test_approval_input_model():
    a = Approval(approved=True, note="ok")
    assert a.approved and a.note == "ok"
