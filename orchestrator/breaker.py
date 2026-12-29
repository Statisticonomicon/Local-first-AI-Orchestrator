"""Circuit breaker (M1): a one-sided CUSUM on the control arm's audit outcomes, plus an immediate trip on a provider
spend-cap refusal. Tripped means no new task runs until reset; the state lives in runs/breaker.json.

Why CUSUM: a lenient verifier or a silently degraded model produces a slow drift of failures that a window threshold
misses; CUSUM accumulates evidence with a stated slack k and trips at h (research document 2.6).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional


def cusum(outcomes: Iterable[int], k: float, h: float) -> tuple[float, bool, Optional[int]]:
    """outcomes: 1 = fail, 0 = pass, in time order. Returns (final S, tripped, index of the first trip)."""
    s, tripped_at = 0.0, None
    for i, x in enumerate(outcomes):
        if x not in (0, 1):
            raise ValueError(f"outcome must be 0 or 1, got {x!r}")
        s = max(0.0, s + x - k)
        if s > h and tripped_at is None:
            tripped_at = i
    return s, tripped_at is not None, tripped_at


def state_path(root: Path) -> Path:
    return root / "runs" / "breaker.json"


def read_state(root: Path) -> dict:
    p = state_path(root)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"tripped": False}


def write_state(root: Path, tripped: bool, reason: str, s: float = 0.0, n: int = 0) -> dict:
    st = {"tripped": tripped, "reason": reason, "S": s, "n": n, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1), encoding="utf-8")
    return st


def check(root: Path, control_outcomes: list[int], k: float, h: float) -> dict:
    """Recompute from the control arm's outcomes; a manual reset is the only way back once tripped."""
    prior = read_state(root)
    if prior.get("tripped") and prior.get("reason", "").startswith("manual"):
        return prior
    s, tripped, at = cusum(control_outcomes, k, h)
    reason = f"CUSUM S={s:.2f} exceeded h={h} at control-arm sample {at} of {len(control_outcomes)}" if tripped else f"CUSUM S={s:.2f} below h={h} over {len(control_outcomes)} control-arm samples"
    if prior.get("tripped") and not tripped:
        return prior  # stays tripped until reset: the evidence that tripped it does not vanish by itself
    return write_state(root, tripped, reason, s, len(control_outcomes))
