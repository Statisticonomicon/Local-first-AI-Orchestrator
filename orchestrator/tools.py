"""Tools registry: separate tool projects on the drive, referenced in place.

Why this shape (decided 11 September 2026): tools are mini-projects with their
own lifecycles under `tools.root` as `<stage>-<name>` or `<stage>-<mode>-<name>`
(for example `prod-example`, `prodstable-tool-example`; the
stage and mode names are those of /opt/projects/CLAUDE.md §1). The registry
names each tool, states its contract, and pins its version in a lockfile
(`config/tools.lock.yaml`, generated) so that a tool changing under the
orchestrator is detected rather than silently absorbed. A tool is routable only
when it is active, has a stated contract, and its pin matches.

Pins: the git commit for projects with their own repository; otherwise a
manifest hash (sorted relative paths and sizes, two levels deep, heavy
directories excluded), which is cheap and detects most changes but not an
edit that keeps a file's size. Give such tools a git repository.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, model_validator

STATUSES = ("inventory", "suggested", "building", "active", "retired")
KINDS = ("ml_model", "cli", "script", "mcp", "service")
HEAVY_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "data", "models", "corpus", "cache", "results", "runs"}
# Folder-name prefixes, searched in this order. Production stages come before dev so a tool that exists as both a
# release and a working copy resolves to the release, as the original prod-then-dev search did. Until 14 September
# 2026 only prod- and dev- existed; that day the drive's projects were renamed to <stage>-<mode>-<name> and seven
# registered tools stopped resolving.
STAGES = ("prodactive", "prodstable", "prod", "dev", "deprecated", "abandoned")
MODES = ("infra", "tool", "lib", "content")  # drive standards §1; oneshot was dropped as unused on 15 September 2026


class Contract(BaseModel):
    command: str = Field(..., description="how the orchestrator invokes the tool, with placeholders")
    inputs: str
    outputs: str
    exit_codes: str = "0 success, non-zero failure"
    smoke_test: Optional[str] = Field(None, description="a cheap command the self-test may run")
    gpu: str = Field("none", description="none | shared | exclusive: exclusive means the local engine must release the card first")
    batch: bool = Field(False, description="the command takes a folder of inputs and writes one page-format output; bulk jobs call it once")
    quality_prior: float = Field(0.9, ge=0.0, le=1.0, description="ordering prior for the planner until the Statistics Store has data")
    per_input: bool = Field(False, description="the command takes one input ({input}) and an output folder ({output_dir}) and is run once per input")
    output_mode: str = Field("page", description="page: one page-format text file; files: the produced file (output_glob) is the output")
    output_glob: str = Field("*", description="with output_mode files: which produced file is the result, e.g. *.m4b")
    vram_gb: Optional[float] = Field(None, gt=0, description="GPU memory one copy needs; a small batch tool runs one copy per GPU at night (scheduler.night_copies)")


class ToolRow(BaseModel):
    id: str
    project: str = Field(..., description="folder name without its stage prefix and optional mode, e.g. book-valuation")
    kind: str
    task_types: list[str] = Field(default_factory=list)
    status: str = "inventory"
    contract: Optional[Contract] = None
    note: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "ToolRow":
        if self.kind not in KINDS:
            raise ValueError(f"tool {self.id}: unknown kind {self.kind}; known {KINDS}")
        if self.status not in STATUSES:
            raise ValueError(f"tool {self.id}: unknown status {self.status}; known {STATUSES}")
        if self.status == "active" and self.contract is None:
            raise ValueError(f"tool {self.id}: active tools must state a contract")
        return self


class ToolRegistry(BaseModel):
    version: int
    tools: list[ToolRow]

    @model_validator(mode="after")
    def _unique(self) -> "ToolRegistry":
        ids = [t.id for t in self.tools]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate tool ids: {sorted(dupes)}")
        return self

    def get(self, tool_id: str) -> ToolRow:
        for t in self.tools:
            if t.id == tool_id:
                return t
        raise KeyError(f"unknown tool id {tool_id}; see config/tools.yaml")


def load_tools(path: str | Path) -> ToolRegistry:
    with open(path, encoding="utf-8") as fh:
        return ToolRegistry.model_validate(yaml.safe_load(fh))


def find_project(root: str | Path, name: str) -> tuple[Optional[Path], Optional[str]]:
    """(path, stage) of the folder for project `name` under root, or (None, None) if absent.

    Matches `<stage>-<name>` and `<stage>-<mode>-<name>` only, for the known stages (in STAGES order) and modes, so
    a folder that merely ends in the name (`prod-other-name`, `xprod-name`) is never mistaken for the project.
    """
    for stage in STAGES:
        for candidate in (f"{stage}-{name}", *(f"{stage}-{mode}-{name}" for mode in MODES)):
            p = Path(root) / candidate
            if p.is_dir():
                return p, stage
    return None, None


_PROJECT_PLACEHOLDER = re.compile(r"\{project:([a-z0-9][a-z0-9-]*)\}")


def expand_projects(text: str, root: str | Path) -> str:
    """Replace each `{project:NAME}` in a configured path with that project's folder under root (find_project).

    Configuration that points into another project names it this way rather than by folder name, because folder names
    carry the project's stage and change with it (the drive's renames of 14 September 2026 broke two such paths)."""
    def one(m: re.Match) -> str:
        path, _ = find_project(root, m.group(1))
        if path is None:
            raise FileNotFoundError(f"no project folder for {m.group(1)!r} under {root} (looked for <stage>-{m.group(1)} and <stage>-<mode>-{m.group(1)})")
        return str(path)
    return _PROJECT_PLACEHOLDER.sub(one, text)


def resolve(tool: ToolRow, root: str | Path) -> tuple[Optional[Path], Optional[str]]:
    """(path, lifecycle) for the tool's project folder; the lifecycle is the folder's stage prefix."""
    return find_project(root, tool.project)


def current_pin(path: Path) -> dict:
    if (path / ".git").is_dir():
        try:
            out = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            return {"type": "git", "value": out}
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass  # a repository with no commits yet falls through to the manifest
    h = hashlib.sha256()
    for f in sorted(_manifest_files(path)):
        rel = f.relative_to(path).as_posix()
        h.update(f"{rel}\t{f.stat().st_size}\n".encode())
    return {"type": "manifest", "value": h.hexdigest()}


def _manifest_files(path: Path, depth: int = 2):
    for f in path.rglob("*"):
        rel = f.relative_to(path)
        if len(rel.parts) > depth or any(part in HEAVY_DIRS for part in rel.parts):
            continue
        if f.is_file():
            yield f


def load_lock(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def write_lock(path: str | Path, lock: dict) -> None:
    header = "# GENERATED by `python -m orchestrator tools pin`; do not hand-edit. Pins for config/tools.yaml.\n"
    Path(path).write_text(header + yaml.safe_dump(lock, sort_keys=True), encoding="utf-8")


def pin(tool: ToolRow, root: str | Path, lock: dict, today: Optional[date] = None) -> dict:
    path, lifecycle = resolve(tool, root)
    if path is None:
        raise FileNotFoundError(f"tool {tool.id}: no <stage>-{tool.project} or <stage>-<mode>-{tool.project} folder under {root}")
    entry = current_pin(path)
    entry.update({"lifecycle": lifecycle, "path": str(path), "pinned_on": str(today or date.today())})
    lock[tool.id] = entry
    return entry


def check(tool: ToolRow, root: str | Path, lock: dict) -> dict:
    """Status of one tool: path, lifecycle, pin drift, routability, problems (for the self-test and `tools list`)."""
    path, lifecycle = resolve(tool, root)
    result = {"id": tool.id, "status": tool.status, "path": str(path) if path else None, "lifecycle": lifecycle,
              "pinned": tool.id in lock, "drift": False, "lifecycle_changed": False, "routable": False, "problems": []}
    if path is None:
        result["problems"].append("project folder not found")
        return result
    entry = lock.get(tool.id)
    if entry:
        now = current_pin(path)
        if now["type"] != entry.get("type") or now["value"] != entry.get("value"):
            result["drift"] = True
            result["problems"].append(f"pin drift ({entry.get('type')} -> {now['type']}); review the tool, then `tools pin {tool.id}`")
        if lifecycle != entry.get("lifecycle"):
            result["lifecycle_changed"] = True
            result["problems"].append(f"lifecycle changed {entry.get('lifecycle')} -> {lifecycle}")
    else:
        result["problems"].append("unpinned; run `tools pin " + tool.id + "`")
    result["routable"] = tool.status == "active" and tool.contract is not None and result["pinned"] and not result["drift"]
    return result
