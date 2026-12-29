"""Tool folder resolution across the drive's stage and mode prefixes.

On 14 September 2026 the drive's projects were renamed from prod-<name>/dev-<name> to <stage>-<mode>-<name>
(prodstable-tool-example and the like), and seven registered tools stopped resolving
because the lookup tried only prod- and dev-. These tests pin the widened lookup and its limits.
"""

from pathlib import Path

import pytest

from orchestrator.tools import ToolRow, find_project, pin, resolve


def _tool(project: str) -> ToolRow:
    return ToolRow(id=project, project=project, kind="script")


def test_stage_and_mode_prefix_resolves(tmp_path: Path):
    (tmp_path / "prodstable-tool-example").mkdir()
    assert resolve(_tool("example"), tmp_path) == (tmp_path / "prodstable-tool-example", "prodstable")


def test_stage_without_mode_and_legacy_names_still_resolve(tmp_path: Path):
    (tmp_path / "prodactive-example").mkdir()
    (tmp_path / "dev-sample").mkdir()
    assert find_project(tmp_path, "example") == (tmp_path / "prodactive-example", "prodactive")
    assert find_project(tmp_path, "sample") == (tmp_path / "dev-sample", "dev")


def test_production_copy_wins_over_dev_copy(tmp_path: Path):
    (tmp_path / "dev-tool-sample").mkdir()
    (tmp_path / "prodstable-tool-sample").mkdir()
    assert find_project(tmp_path, "sample") == (tmp_path / "prodstable-tool-sample", "prodstable")


def test_lookalike_folders_are_not_matched(tmp_path: Path):
    (tmp_path / "prod-other-sample").mkdir()   # "other" is not a mode: a different project
    (tmp_path / "xprod-sample").mkdir()        # not a stage
    (tmp_path / "prod-sample.txt").write_text("a file, not a folder")
    (tmp_path / "prodstable-oneshot-sample").mkdir()   # oneshot was dropped as a mode on 15 September 2026 (drive standards §1)
    assert find_project(tmp_path, "sample") == (None, None)


def test_missing_project_resolves_to_none(tmp_path: Path):
    assert resolve(_tool("absent"), tmp_path) == (None, None)


def test_pin_refuses_a_tool_whose_folder_is_missing(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="absent"):
        pin(_tool("absent"), tmp_path, {})


def test_project_placeholders_expand_to_the_folder_found(tmp_path: Path):
    # config that names another project's folder says {project:NAME}, so the next rename of that folder breaks nothing
    from orchestrator.tools import expand_projects
    (tmp_path / "dev-tool-example" / "data").mkdir(parents=True)
    assert expand_projects("{project:example}/data/clean", tmp_path) == f"{tmp_path}/dev-tool-example/data/clean"
    assert expand_projects("runs/datasets/lines", tmp_path) == "runs/datasets/lines"  # nothing to expand
    with pytest.raises(FileNotFoundError, match="my-licensing"):
        expand_projects("{project:my-licensing}/LICENSE-TEMPLATE.txt", tmp_path)
