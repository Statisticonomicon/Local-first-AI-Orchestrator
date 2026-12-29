"""Reasoning effort: one scale for every provider, and how each provider receives it.

Why one scale: Claude (API and Claude Code) and OpenAI both expose effort, with overlapping names and different
support per model. The planner reasons on a single ordered scale; each model row in config/models.yaml lists the
levels that model accepts, and this module turns a planned level into what the provider's request needs.

Verified 13 September 2026:
  - Claude API: `output_config.effort` in low, medium, high, xhigh, max; default high; supported on Sonnet 5, Opus 5
    and Fable 5.1, not on Haiku 4.5 (platform.claude.com/docs/en/build-with-claude/effort).
  - OpenAI: `reasoning_effort`; GPT-5.6 Luna, Terra and Sol accept none, low, medium (default), high, xhigh, max;
    GPT-6 Astra accepts low to max, not none (developers.openai.com/api/docs/models).
  - The pinned LiteLLM gateway maps `reasoning_effort` onto Claude's `output_config.effort` for these models and
    passes it through for OpenAI. It does not stop `none` reaching GPT-6, so the row's list is the guard.
  - Claude Code: `--effort low|medium|high|xhigh|max` (claude --help).
  - Codex CLI 0.154.0: `-c model_reasoning_effort="LEVEL"` (a config override; see orchestrator/codex_cli.py).
The ChatGPT names map onto the API names: instant is none, extra high is xhigh.

`ultracode` sits above max and exists only on Claude Code: max effort plus the ultracode keyword, which lets the
session orchestrate subagents. It is the most expensive level by far and is never offered unless the task pins it
or the task type opts in and the task is marked critical (see planner). Untested live as of 13 September 2026.
"""
from __future__ import annotations

from typing import Optional

LEVELS = ("none", "low", "medium", "high", "xhigh", "max", "ultracode")
ALIASES = {"instant": "none", "minimal": "low", "extra-high": "xhigh", "extra_high": "xhigh", "extra high": "xhigh",
           "x-high": "xhigh", "maximum": "max"}
ULTRACODE_PROVIDERS = {"claude_code"}


def normalise(name: Optional[str]) -> Optional[str]:
    """Canonical level for a level or alias; None stays None. An unknown name raises rather than guessing."""
    if name is None:
        return None
    key = str(name).strip().lower()
    key = ALIASES.get(key, key)
    if key not in LEVELS:
        raise ValueError(f"unknown effort level {name!r}; known: {', '.join(LEVELS)} (aliases: {', '.join(sorted(ALIASES))})")
    return key


def rank(level: str) -> int:
    """Position on the effort scale (none lowest, ultracode highest)."""
    return LEVELS.index(level)


def resolve(requested: str, supported: list[str]) -> Optional[str]:
    """The level a model will actually run for a request: the requested level if supported, else the nearest supported
    level above it, else the highest supported below it. None when the model has no effort control at all."""
    if not supported:
        return None
    r = rank(normalise(requested))
    ordered = sorted(supported, key=rank)
    above = [s for s in ordered if rank(s) >= r]
    return above[0] if above else ordered[-1]


def band(start: str, top: str, supported: list[str]) -> list[Optional[str]]:
    """Levels a model is offered at for one task, lowest first: supported levels from start to top. A model without
    effort control gets [None]; a band that misses every supported level collapses to the nearest one."""
    if not supported:
        return [None]
    lo, hi = rank(normalise(start)), rank(normalise(top))
    if hi < lo:
        raise ValueError(f"effort band inverted: start {start} is above top {top}")
    levels = [s for s in sorted(supported, key=rank) if lo <= rank(s) <= hi]
    return levels or [resolve(start, supported)]


def request_fields(provider: str, level: Optional[str]) -> dict:
    """What one call needs for this level. Gateway providers: a `reasoning_effort` body field. Claude Code: CLI flags
    and, for ultracode, a prompt prefix and the tools a session needs to orchestrate."""
    if level is None:
        return {}
    level = normalise(level)
    if level == "ultracode" and provider not in ULTRACODE_PROVIDERS:
        raise ValueError(f"ultracode exists only on Claude Code, not on provider {provider}")
    if provider == "codex_cli":
        return {"cli_effort": level}
    if provider == "claude_code":
        if level == "none":
            raise ValueError("Claude Code has no 'none' effort; the lowest is low")
        if level == "ultracode":
            return {"cli_effort": "max", "prompt_prefix": "ultracode\n\n", "ultracode": True}
        return {"cli_effort": level}
    if provider in ("anthropic", "openai", "openai_compatible"):
        return {"reasoning_effort": level}
    return {}


def output_multiplier(level: Optional[str], settings) -> float:
    """Expected output tokens relative to the template's cap at this level (thinking is billed as output). A prior
    until measured; the learned cost model replaces the whole estimate once a cell has enough rows."""
    if level is None:
        return 1.0
    return float(settings.get(f"cost.effort_multiplier.{normalise(level)}"))


def max_tokens_for(level: Optional[str], template_cap: int, settings) -> int:
    """max_tokens sent with a reasoning level. It bounds thinking plus answer together, so the template's short answer
    cap would cut thinking off and return an empty reply; the providers advise a large value at high and above."""
    if level is None or level == "none":
        return template_cap
    floor = settings.get("execution.effort_max_tokens_top") if rank(level) >= rank("xhigh") else settings.get("execution.effort_max_tokens")
    return max(int(template_cap), int(floor))
