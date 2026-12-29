"""Codex CLI (`codex exec`) as a subscription route to OpenAI models, the counterpart of `claude -p` for Claude.

Why: with a ChatGPT subscription, OpenAI models can run without an API key, the way C2 runs Claude on the Claude
subscription. The paid API (C1) then stays optional for both providers.

Verified 13 September 2026 against @openai/codex 0.154.0 (run in a throwaway container):
  - `codex exec [OPTIONS] -` reads the prompt from stdin, which keeps prompts off the process list and out of argv limits;
  - `-m MODEL`, `-c model_reasoning_effort=LEVEL` (a config override parsed as TOML), `-C DIR`, `-s read-only`,
    `--skip-git-repo-check`, `--ephemeral`, `--json` (JSONL events on stdout), `-o FILE` (the last agent message);
  - events: `item.completed` carries `item` with type `agent_message` and `text`; `turn.completed` carries `usage` with
    input_tokens, cached_input_tokens, output_tokens; `turn.failed` carries `error.message`; `error` events with
    "Reconnecting..." are transient retries (codex-rs/exec/src/exec_events.rs);
  - `codex login status` prints "Not logged in" and still exits 0, so the check reads the text.
Not verified: a logged-in run (no subscription on this machine), and which levels the CLI accepts beyond the API's list.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .claude_code import LIMIT_PATTERNS, LIMIT_RE, ClaudeCodeResult, ProviderLimit, looks_like_refusal


def build_args(model: Optional[str], effort: Optional[str], cwd: Path, last_message: Path, binary: str = "codex") -> list[str]:
    """The exec command line. Read-only sandbox: a routed task produces text; it never edits files or runs commands
    with write access. Ephemeral: no session files pile up per item."""
    args = [binary, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", str(cwd), "-o", str(last_message)]
    if model:
        args += ["-m", model]
    if effort:
        args += ["-c", f'model_reasoning_effort="{effort}"']
    return args + ["-"]


def parse_events(stdout: str, last_message_text: str = "") -> ClaudeCodeResult:
    """JSONL events to a result. The final agent message wins; the -o file is the fallback. A failed turn raises, and a
    subscription limit raises ProviderLimit so the breaker trips instead of the refusal being taken as an answer."""
    events, bad = [], 0
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            bad += 1
    if not events:
        raise RuntimeError(f"codex printed no JSON events ({bad} unparsable lines); is `codex exec --json` supported by this version?")
    text, tin, tout, cached, turns, failure, last_error = None, 0, 0, 0, 0, None, None
    for ev in events:
        kind = ev.get("type")
        if kind == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
            text = ev["item"].get("text", "")
        elif kind == "turn.completed":
            u = ev.get("usage") or {}
            tin += int(u.get("input_tokens", 0)); tout += int(u.get("output_tokens", 0)); cached += int(u.get("cached_input_tokens", 0))
            turns += 1
        elif kind == "turn.failed":
            failure = ((ev.get("error") or {}).get("message") or "turn failed").strip()
        elif kind == "error" and not str(ev.get("message", "")).startswith("Reconnecting"):
            last_error = str(ev.get("message") or "error").strip()  # a final error event, not a retry notice
    if failure:
        if any(p in failure.lower() for p in LIMIT_PATTERNS) or LIMIT_RE.search(failure):
            raise ProviderLimit(f"codex refused: {failure[:160]}")
        raise RuntimeError(f"codex turn failed: {failure[:300]}")
    if text is None:
        text = last_message_text
    if not text and last_error:
        if any(p in last_error.lower() for p in LIMIT_PATTERNS) or LIMIT_RE.search(last_error):
            raise ProviderLimit(f"codex refused: {last_error[:160]}")
        raise RuntimeError(f"codex failed: {last_error[:300]}")
    if text and looks_like_refusal(text, 300):
        raise ProviderLimit(f"codex refused: {text.strip()[:160]}")
    # cached input is part of input_tokens in the Responses API usage; report it separately for costing
    return ClaudeCodeResult(text=text or "", is_error=not bool(text), num_turns=turns, input_tokens=max(0, tin - cached),
                            output_tokens=tout, cache_read_input_tokens=cached, total_cost_usd_reported=None)


def run(prompt: str, cwd: Path, model: Optional[str] = None, effort: Optional[str] = None, max_turns: int = 1,
        timeout_s: int = 600, extra_args: Optional[list[str]] = None, api_key: Optional[str] = None) -> ClaudeCodeResult:
    """One `codex exec` call, prompt on stdin. max_turns and extra_args exist so the signature matches claude_code.run;
    Codex has no turn flag. api_key, when given, is passed by name as CODEX_API_KEY (billed to the API, not the plan)."""
    cwd = Path(cwd)
    cwd.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lfo-codex-") as tmp:
        last = Path(tmp) / "last-message.txt"
        base = build_args(model, effort, cwd, last)
        args = base[:-1] + list(extra_args or []) + base[-1:]  # options before the stdin marker
        env = {**os.environ, "CODEX_API_KEY": api_key} if api_key else None
        try:
            proc = subprocess.run(args, input=prompt, capture_output=True, text=True, timeout=timeout_s, env=env)
        except FileNotFoundError:
            raise RuntimeError("codex is not installed here: npm install -g @openai/codex@0.154.0, then `codex login`")
        last_text = last.read_text() if last.exists() else ""
        if proc.returncode != 0 and not proc.stdout.strip():
            raise RuntimeError(f"codex exited {proc.returncode}: {proc.stderr.strip()[:300]}")
        res = parse_events(proc.stdout, last_text)
        if proc.returncode != 0 and not res.text:
            raise RuntimeError(f"codex exited {proc.returncode} without an answer: {proc.stderr.strip()[:300]}")
        return res


def login_state(run_cmd=subprocess.run) -> tuple[bool, str]:
    """(logged in, what the CLI said). Reads the text: 'Not logged in' exits 0."""
    try:
        p = run_cmd(["codex", "login", "status"], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return False, "codex is not installed (npm install -g @openai/codex@0.154.0)"
    said = (p.stdout + p.stderr).strip()
    return (p.returncode == 0 and "not logged in" not in said.lower() and bool(said)), said[:200]
