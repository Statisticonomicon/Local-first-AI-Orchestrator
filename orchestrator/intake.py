"""Intake (M1): input statistics with zero model calls, and the difficulty bucket from a hand-written table."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .taskspec import TaskSpec


@dataclass
class InputStats:
    n_inputs: int = 0
    bytes_total: int = 0
    chars_total: int = 0
    lines_total: int = 0
    est_tokens: int = 0
    image_paths: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    content: str = ""  # concatenated text of the inputs, in order, for the prompt


def missing_inputs(task: TaskSpec, root: Path) -> list[str]:
    """Paths of file, image and binary inputs that do not exist, checked without reading them. A task with any is
    refused before planning: run without its material, a model answers the instruction alone and the checks, which
    prove shape, pass it (found 15 September 2026). References are resolved by templates and are not checked here."""
    missing = []
    for ref in task.inputs:
        if ref.kind in ("file", "image", "binary") and ref.path:
            p = Path(ref.path) if Path(ref.path).is_absolute() else root / ref.path
            if not p.is_file():
                missing.append(str(p))
    return missing


def gather(task: TaskSpec, root: Path) -> InputStats:
    st = InputStats()
    parts = []
    for ref in task.inputs:
        text = None
        if ref.kind in ("image", "binary") and ref.path:  # never read as text; the path is the content
            p = Path(ref.path) if Path(ref.path).is_absolute() else root / ref.path
            if not p.is_file():
                st.missing.append(str(p)); continue
            st.n_inputs += 1; st.bytes_total += p.stat().st_size; st.image_paths.append(str(p))
            continue
        if ref.kind == "text":
            text = ref.content or ""
        elif ref.kind == "file" and ref.path:
            p = Path(ref.path) if Path(ref.path).is_absolute() else root / ref.path
            if p.is_file():
                text = p.read_text(encoding="utf-8", errors="replace")
            else:
                st.missing.append(str(p))
                continue
        elif ref.kind == "ref":
            continue  # references are resolved by templates that know them (M3)
        if text is None:
            continue
        st.n_inputs += 1
        st.bytes_total += len(text.encode("utf-8"))
        st.chars_total += len(text)
        st.lines_total += text.count("\n") + 1
        parts.append(text)
    st.content = "\n\n".join(parts)
    st.est_tokens = max(1, st.chars_total // 4) if st.chars_total else 0
    return st


def difficulty_bucket(stats: InputStats, large_input_tokens: int) -> str:
    """Two buckets by pure data features (build plan: a hand-written table at M1; learned only if replay says so at M6)."""
    return "large" if stats.est_tokens > large_input_tokens else "small"
