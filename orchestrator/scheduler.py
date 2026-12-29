"""Scheduler v0 (M2, one GPU): day and night modes and the lane limits they imply; ETA from measured durations.

On a single card the batch lane cannot be pre-empted; instead its concurrency limit is small by day and full by night,
and a bulk job checkpoints per item so an interactive request only ever waits one item. Build 1 adds real leases.
"""

from __future__ import annotations

import random
from datetime import datetime, time
from typing import Optional

from .hardware_profile import HardwareProfile
from .settings import Settings


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def current_mode(now: datetime, day_start: str, day_end: str) -> str:
    t = now.time()
    start, end = _hm(day_start), _hm(day_end)
    inside = start <= t < end if start <= end else not (end <= t < start)
    return "day" if inside else "night"


def lane_limits(mode: str, profile: HardwareProfile, settings: Settings) -> dict[str, int]:
    cap = settings.get("scheduler.in_flight_cap")
    limits = {"lane-interactive": cap, "lane-batch": cap if mode == "night" else settings.get("scheduler.day_batch_slots")}
    for lane, gpus in profile.lanes.items():
        if gpus:
            limits["gpu-" + "-".join(str(g) for g in gpus)] = 1
    # scheduling policy section 8: Claude Code calls at once, and the API tier as a slot count (a rate limit in Prefect)
    limits["cloud-c2"] = settings.get("scheduler.c2_slots")
    limits["cloud-c1"] = settings.get("scheduler.c1_slots")
    return limits


def copy_gpus(mode: str, profile: HardwareProfile, vram_gb, settings: Settings) -> list[int]:
    """GPUs that each run one copy of a small batch tool (scheduling policy section 8, item 5). Empty means no copies:
    by day, when the setting is off, when the tool does not declare its memory need, when the model is not small, or
    when fewer than two cards qualify. A card qualifies when it is in the batch lane (or the interactive lane, if
    allowed) and holds the model with 20% headroom."""
    if mode != "night" or not settings.get("scheduler.night_copies") or vram_gb is None or vram_gb > settings.get("scheduler.small_model_max_gb"):
        return []
    lanes = list(profile.lanes.get("batch", []))
    if settings.get("scheduler.night_copies_use_interactive_gpu"):
        lanes += [g for g in profile.lanes.get("interactive", []) if g not in lanes]
    size = {g.index: g.vram_gb for g in profile.gpus}
    gpus = [g for g in lanes if size.get(g, 0) >= vram_gb * 1.2]
    return gpus if len(gpus) >= 2 else []


def cloud_lease(tier: str):
    """Hold the cloud lease of a tier around one call when running under Prefect; a no-op elsewhere (tests, host runs
    without the workflow server). The GPU lease is held for the whole run by the flow; a cloud lease only for the call."""
    from contextlib import nullcontext
    import os
    if tier not in ("C1", "C2") or not os.environ.get("PREFECT_API_URL") or os.environ.get("LFO_NO_CLOUD_LEASE"):
        return nullcontext()
    try:
        from prefect.concurrency.sync import concurrency
        return concurrency(f"cloud-{tier.lower()}", occupy=1, timeout_seconds=1800)
    except ImportError:
        return nullcontext()


def group_by_model(items: list[dict], model_of) -> list[dict]:
    """Model grouping (policy section 8): order items so those needing the same model run together, keeping the
    original order inside each group and the groups in order of first appearance. model_of(item) -> model id or None."""
    order: dict = {}
    keyed = []
    for i, it in enumerate(items):
        m = model_of(it) or ""
        order.setdefault(m, len(order))
        keyed.append((order[m], i, it))
    return [it for _, _, it in sorted(keyed)]


def eta_seconds(durations: list[float], remaining: int, samples: int = 300, rng: Optional[random.Random] = None) -> dict:
    """Bootstrap the remaining time from measured item durations: P50 and P90 of the sum of `remaining` resampled items."""
    if remaining <= 0:
        return {"p50": 0.0, "p90": 0.0, "basis": len(durations)}
    if not durations:
        return {"p50": None, "p90": None, "basis": 0}
    rng = rng or random.Random(0)
    sums = sorted(sum(rng.choice(durations) for _ in range(remaining)) for _ in range(samples))
    return {"p50": sums[len(sums) // 2], "p90": sums[int(0.9 * (len(sums) - 1))], "basis": len(durations)}
