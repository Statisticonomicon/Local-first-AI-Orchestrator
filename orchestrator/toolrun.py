"""Running a registered tool (the no-model tier, L-1) on inputs: the contract's command with placeholders filled, the
page-format output parsed back per input. Batch tools take a folder and are called once for many items."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from .tools import ToolRow

PAGE_HEADING = re.compile(r"^(?:## +(.+?)|<!-- *page: *(.+?) *-->)\s*$")  # `## stem` or the OCR tool's `<!-- page: stem -->`


def parse_page_format(text: str) -> dict[str, str]:
    """Page markers (`## <stem>` or `<!-- page: <stem> -->`) each followed by that page's text; `---` lines between
    pages are separators. Returns stem -> text (stripped)."""
    pages: dict[str, str] = {}
    current = None
    buf: list[str] = []
    for ln in text.splitlines():
        m = PAGE_HEADING.match(ln)
        if m:
            if current is not None:
                pages[current] = "\n".join(buf).strip()
            current, buf = Path((m.group(1) or m.group(2)).strip()).stem, []
        elif current is not None and ln.strip() != "---":
            buf.append(ln)
    if current is not None:
        pages[current] = "\n".join(buf).strip()
    return pages


def run_tool_batch(tool: ToolRow, project_dir: Path, image_paths: list[str], workdir: Path, run: Callable = subprocess.run,
                   timeout_s: int = 3600) -> tuple[dict[str, str], float]:
    """Link the inputs into one folder, run the contract command once, return (stem -> text, seconds)."""
    if tool.contract is None:
        raise ValueError(f"tool {tool.id} has no contract")
    workdir.mkdir(parents=True, exist_ok=True)
    if tool.contract.per_input:
        return _run_per_input(tool, project_dir, image_paths, workdir, run, timeout_s)
    with tempfile.TemporaryDirectory(prefix="lfo-tool-", dir=str(workdir)) as d:
        inp = Path(d) / "inputs"
        inp.mkdir()
        for p in image_paths:
            src = Path(p)
            (inp / src.name).symlink_to(src.resolve())
        out = Path(d) / "output.md"
        cmd = tool.contract.command.format(input_dir=str(inp), output=str(out), workdir=str(workdir / "cache"))
        t0 = time.time()
        r = run(shlex.split(cmd), cwd=str(project_dir), capture_output=True, text=True, timeout=timeout_s)
        took = round(time.time() - t0, 1)
        if r.returncode != 0:
            raise RuntimeError(f"tool {tool.id} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")
        if not out.is_file():
            raise RuntimeError(f"tool {tool.id} exited 0 but wrote no output at {out}")
        return parse_page_format(out.read_text(encoding="utf-8")), took


def run_tool_batch_copies(tool: ToolRow, project_dir: Path, image_paths: list[str], workdir: Path, gpus: list[int],
                          run: Callable = subprocess.run, timeout_s: int = 3600) -> tuple[dict[str, str], float]:
    """Night copies: split the inputs round-robin across GPUs and run one copy of the batch command per GPU at the same
    time, each seeing only its card (CUDA_VISIBLE_DEVICES). Returns the merged pages and the wall time. With fewer than
    two GPUs, or a per-input tool, it is the ordinary single run. One failed copy fails the batch, naming the card."""
    import os
    from concurrent.futures import ThreadPoolExecutor
    if len(gpus) < 2 or (tool.contract is not None and tool.contract.per_input):
        return run_tool_batch(tool, project_dir, image_paths, workdir, run=run, timeout_s=timeout_s)
    shards = {g: image_paths[i::len(gpus)] for i, g in enumerate(gpus)}
    shards = {g: s for g, s in shards.items() if s}
    def one(gpu: int):
        env = {**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu)}
        pinned = lambda args, **kw: run(args, env=env, **kw)
        try:
            return run_tool_batch(tool, project_dir, shards[gpu], workdir / f"gpu{gpu}", run=pinned, timeout_s=timeout_s)
        except RuntimeError as e:
            raise RuntimeError(f"copy on GPU {gpu}: {e}") from e
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=len(shards)) as pool:
        results = list(pool.map(one, list(shards)))
    pages: dict[str, str] = {}
    for part, _ in results:
        pages.update(part)
    return pages, round(time.time() - t0, 1)


def _run_per_input(tool: ToolRow, project_dir: Path, paths: list[str], workdir: Path, run: Callable, timeout_s: int) -> tuple[dict[str, str], float]:
    """One command per input ({input}, {output_dir}); with output_mode files the newest file matching output_glob in that
    folder is the result, reported as its path. A run that exits 0 without producing the file is an error."""
    results: dict[str, str] = {}
    t0 = time.time()
    for p in paths:
        src = Path(p).resolve()
        out_dir = workdir / src.stem
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = os.path.expandvars(tool.contract.command).format(input=str(src), output_dir=str(out_dir), workdir=str(workdir))
        r = run(shlex.split(cmd), cwd=str(project_dir), capture_output=True, text=True, timeout=timeout_s)
        if r.returncode != 0:
            raise RuntimeError(f"tool {tool.id} failed on {src.name} (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")
        if tool.contract.output_mode == "files":
            produced = sorted(out_dir.rglob(tool.contract.output_glob), key=lambda f: f.stat().st_mtime)
            if not produced:
                raise RuntimeError(f"tool {tool.id} exited 0 but produced no {tool.contract.output_glob} for {src.name} in {out_dir}")
            results[src.stem] = str(produced[-1])
        else:
            texts = sorted(out_dir.glob("*"), key=lambda f: f.stat().st_mtime)
            results[src.stem] = texts[-1].read_text(encoding="utf-8", errors="replace") if texts else ""
    return results, round(time.time() - t0, 1)
