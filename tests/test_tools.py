"""Tools registry: resolution, pins, drift, routability."""

from datetime import date
from pathlib import Path

import pytest

from orchestrator.tools import Contract, ToolRegistry, ToolRow, check, current_pin, load_tools, pin, resolve

ROOT = Path(__file__).resolve().parent.parent


def make_root(tmp_path: Path) -> Path:
    (tmp_path / "prod-alpha").mkdir()
    (tmp_path / "prod-alpha" / "run.py").write_text("print(1)\n")
    (tmp_path / "dev-beta").mkdir()
    (tmp_path / "dev-beta" / "run.py").write_text("print(2)\n")
    return tmp_path


def test_resolve_prefers_prod_then_dev(tmp_path):
    root = make_root(tmp_path)
    assert resolve(ToolRow(id="a", project="alpha", kind="cli"), root)[1] == "prod"
    assert resolve(ToolRow(id="b", project="beta", kind="cli"), root)[1] == "dev"
    assert resolve(ToolRow(id="c", project="gamma", kind="cli"), root) == (None, None)


def test_manifest_pin_detects_size_change(tmp_path):
    root = make_root(tmp_path)
    p = root / "prod-alpha"
    before = current_pin(p)
    assert before["type"] == "manifest"
    (p / "run.py").write_text("print(11)\n")
    assert current_pin(p)["value"] != before["value"]


def test_pin_check_and_drift(tmp_path):
    root = make_root(tmp_path)
    t = ToolRow(id="a", project="alpha", kind="cli", status="active",
                contract=Contract(command="python run.py", inputs="none", outputs="stdout"))
    lock = {}
    assert check(t, root, lock)["routable"] is False
    pin(t, root, lock, date(2026, 9, 11))
    c = check(t, root, lock)
    assert c["routable"] and not c["drift"] and c["lifecycle"] == "prod"
    (root / "prod-alpha" / "run.py").write_text("print(111)\n")
    c = check(t, root, lock)
    assert c["drift"] and not c["routable"]


def test_active_requires_contract():
    with pytest.raises(ValueError):
        ToolRegistry.model_validate({"version": 0, "tools": [{"id": "x", "project": "x", "kind": "cli", "status": "active"}]})


def test_registry_file_loads():
    reg = load_tools(ROOT / "config" / "tools.yaml")
    assert any(t.id == "audio-transcriber" for t in reg.tools)
