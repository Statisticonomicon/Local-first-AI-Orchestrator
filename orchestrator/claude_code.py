"""Claude Code Adapter (tier C2): run `claude -p` and capture usage for simulated cost.

Verified 11 September 2026: `claude -p PROMPT --output-format json` returns a JSON
object with `result`, `usage` (input_tokens, output_tokens,
cache_creation_input_tokens, cache_read_input_tokens), `total_cost_usd`,
`modelUsage` (per model: inputTokens, outputTokens, cacheReadInputTokens,
costUSD), `duration_ms`, `num_turns`, `session_id`, `is_error`.

Finding worth remembering: a one-word prompt cost about 0.20 USD at list price
because every invocation writes roughly 20,000 tokens of context (system prompt,
CLAUDE.md files) into the prompt cache. That fixed per-call overhead is an
estimator input; it makes many tiny C2 calls far dearer than one batched call.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class ModelUsage(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cost_usd_reported: Optional[float] = None


class ClaudeCodeResult(BaseModel):
    """What the Budget Governor and plan_trace need from one C2 run. Never carries the prompt."""

    text: str
    is_error: bool
    session_id: Optional[str] = None
    duration_ms: Optional[int] = None
    num_turns: Optional[int] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    total_cost_usd_reported: Optional[float] = Field(None, description="Claude Code's own list-price figure; the subscription is not billed per token")
    per_model: list[ModelUsage] = Field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens


LIMIT_PATTERNS = ("hit your session limit", "hit your usage limit", "usage limit reached", "rate limit", "resets at", "· resets")
LIMIT_RE = __import__("re").compile(r"\b(?:reached|hit|exceeded)\b.{0,40}\blimit\b|manage usage credits?|switch to another model", __import__("re").I)
# For error events the broad patterns above are safe: the call has failed anyway. A normal-looking answer needs the CLI's
# own wording, addressed to the user at the start, or an answer that merely talks about limits opens the breaker (found
# 13 September 2026: "The usage limit is 100 requests per minute." was taken for a refusal).
REFUSAL_RE = __import__("re").compile(
    r"^\W*(?:you(?:'|\u2019)ve|you have)\s+(?:hit|reached|exceeded|run out of|used up)\b.{0,40}\blimit\b"
    r"|^\W*(?:claude ai )?usage limit reached|\u00b7\s*resets\b|manage usage credits?", __import__("re").I)


def looks_like_refusal(text: str, max_len: int) -> bool:
    """True when a short final answer is really the subscription's refusal (session, usage or model limit). Seen wordings:
    "You've hit your session limit \u00b7 resets 5:50pm", "You've reached your Fable limit. Switch to another model, or
    manage usage credits", "You've hit your usage limit. Try again later." A long text is always an answer."""
    t = (text or "").strip()
    return bool(t) and len(t) < max_len and bool(REFUSAL_RE.search(t))


class ProviderLimit(RuntimeError):
    """The subscription refused the call (session or usage limit). Never a result: the executor trips the breaker."""


def parse_result(raw: str) -> ClaudeCodeResult:
    """Parse the JSON object `claude -p --output-format json` prints. Raises ValueError on anything else."""
    try:
        d = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"claude output is not JSON: {raw[:200]!r}") from exc
    if isinstance(d, dict) and isinstance(d.get("result"), str) and looks_like_refusal(d["result"], 200):
        # second wording found 12 September 2026: "You've reached your Fable limit. Switch to another model, or manage usage credits"
        # Found 12 September 2026: the CLI returned "You've hit your session limit · resets 5:50pm" as a normal result,
        # the adapter took it for a transcription and a dictionary check passed it.
        raise ProviderLimit(f"claude refused: {d['result'].strip()[:120]} (cost reported {d.get('total_cost_usd')})")
    if not isinstance(d, dict) or "result" not in d:
        if isinstance(d, dict) and d.get("is_error"):
            # a real, billed failure (a denied tool, the turn limit): name it, never "unexpected shape"
            denials = [x.get("tool_name") for x in d.get("permission_denials", []) if isinstance(x, dict)]
            raise RuntimeError(f"claude reported an error ({d.get('subtype')}): {'; '.join(map(str, d.get('errors', [])))[:200]}"
                               + (f"; tools denied: {', '.join(denials)}" if denials else "") + f"; cost {d.get('total_cost_usd')}")
        raise ValueError(f"unexpected claude output shape: keys {sorted(d) if isinstance(d, dict) else type(d)}")
    u = d.get("usage") or {}
    per_model = [ModelUsage(model=m, input_tokens=v.get("inputTokens", 0), output_tokens=v.get("outputTokens", 0),
                            cache_read_input_tokens=v.get("cacheReadInputTokens", 0), cost_usd_reported=v.get("costUSD"))
                 for m, v in (d.get("modelUsage") or {}).items()]
    return ClaudeCodeResult(
        text=str(d.get("result", "")), is_error=bool(d.get("is_error", False)), session_id=d.get("session_id"),
        duration_ms=d.get("duration_ms"), num_turns=d.get("num_turns"),
        input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
        cache_creation_input_tokens=u.get("cache_creation_input_tokens", 0), cache_read_input_tokens=u.get("cache_read_input_tokens", 0),
        total_cost_usd_reported=d.get("total_cost_usd"), per_model=per_model,
    )


def run(prompt: str, cwd: Path, model: Optional[str] = None, effort: Optional[str] = None,
        max_turns: int = 1, timeout_s: int = 600, extra_args: Optional[list[str]] = None, api_key: Optional[str] = None) -> ClaudeCodeResult:
    """Run one non-interactive Claude Code invocation and return its parsed result.

    The caller enforces the data class (only cloud_allowed and cloud_after_approval may reach here), the budget
    caps and the effect type; this function only executes and measures. Timeouts and non-zero exits are errors.
    """
    args = ["claude", "-p", prompt, "--output-format", "json", "--max-turns", str(max_turns)]
    if model:
        args += ["--model", model]
    if effort:
        args += ["--effort", effort]
    if extra_args:
        args += extra_args
    env = None
    if api_key:  # minimal mode: no hooks, memory or CLAUDE.md discovery, billed to the API key (it refuses the subscription)
        args.append("--bare")
        env = {**os.environ, "ANTHROPIC_API_KEY": api_key}
    proc = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, env=env)
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:300]}")
    return parse_result(proc.stdout)


def run_in_container(root: Path, container_root: str = "/app"):
    """A runner with run()'s signature that executes Claude Code inside the control-plane container. Host-side jobs
    use it because a host call loads the drive's CLAUDE.md files into context (about 94,000 tokens against 36,000 in the
    container, measured 12 September 2026). Paths under the project root are mapped to the container's mount; the
    drive itself is mounted read-only at the same path, so image paths need no mapping."""
    def _run(prompt: str, cwd: Path, model: Optional[str] = None, effort: Optional[str] = None,
             max_turns: int = 1, timeout_s: int = 600, extra_args: Optional[list[str]] = None, api_key: Optional[str] = None) -> ClaudeCodeResult:
        cwd = Path(cwd).resolve()
        try:
            inner = container_root + "/" + str(cwd.relative_to(Path(root).resolve()))
        except ValueError:
            inner = container_root
        args = ["docker", "compose", "--env-file", str(Path(root) / ".env"), "-f", str(Path(root) / "docker" / "compose.yaml"),
                "exec", "-T", "-w", inner, "control-plane", "claude", "-p", prompt, "--output-format", "json", "--max-turns", str(max_turns)]
        if model:
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]
        if extra_args:
            args += extra_args
        env = None
        if api_key:  # passed by name so the key never appears on a command line
            args[args.index("exec") + 1:args.index("exec") + 1] = ["-e", "ANTHROPIC_API_KEY"]
            args.append("--bare")
            env = {**os.environ, "ANTHROPIC_API_KEY": api_key}
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout_s, env=env)
        if proc.returncode != 0 and not proc.stdout.strip():
            raise RuntimeError(f"claude in the control plane exited {proc.returncode}: {proc.stderr.strip()[:300]}")
        return parse_result(proc.stdout)
    return _run
