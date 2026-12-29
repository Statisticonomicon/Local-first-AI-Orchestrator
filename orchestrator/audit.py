"""Sequential acceptance audit of a finished bulk job (M3, BR-08). A person rates a random sample of the outputs the
verifiers accepted; after every rating the Beta posterior of "correct given verifier-passed" is updated and the audit
stops as soon as its lower bound clears the target (accept) or its upper bound cannot reach it (reject). The interval
is the Wilson score interval on the raw counts, with no prior: an audit must not start from an assumed pass rate. The
verifier-rejected items are listed for review separately: they are known failures, not part of the estimate.

Why sequential: with a 0.9 target at 95 % confidence about 25 consecutive passes settle it, while three early
failures settle it the other way; a fixed sample of 100 would cost four times the human attention for the same answer.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .cascade import wilson_interval

RATINGS = ("pass", "fail")


def job_dir(root: Path, job_id: str) -> Path:
    return root / "runs" / "bulk" / job_id


def load_items(root: Path, job_id: str) -> list[dict]:
    d = job_dir(root, job_id) / "items"
    if not d.is_dir():
        raise FileNotFoundError(f"no bulk job {job_id!r} under runs/bulk")
    items = []
    for p in sorted(d.glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["item_id"] = p.stem
        items.append(rec)
    if not items:
        raise ValueError(f"bulk job {job_id!r} has no processed items")
    return items


def load_audit(root: Path, job_id: str, target: float, confidence: float, max_items: int) -> dict:
    p = job_dir(root, job_id) / "audit.json"
    if p.exists():
        a = json.loads(p.read_text(encoding="utf-8"))
    else:
        a = {"job_id": job_id, "ratings": [], "seed": random.randint(0, 2**31 - 1)}
    a.update({"target": target, "confidence": confidence, "max_items": max_items})
    return a


def sample_order(items: list[dict], seed: int) -> list[str]:
    """A seeded random order over the verifier-passed items, so an interrupted audit resumes on the same sequence."""
    ids = sorted(i["item_id"] for i in items if i.get("passed"))
    random.Random(seed).shuffle(ids)
    return ids


def next_item(a: dict, items: list[dict], exclude: Optional[set] = None) -> Optional[dict]:
    rated = {r["item"] for r in a["ratings"]} | (exclude or set())
    by_id = {i["item_id"]: i for i in items}
    for item_id in sample_order(items, a["seed"]):
        if item_id not in rated:
            return by_id[item_id]
    return None


def posterior(a: dict) -> dict:
    passed = sum(1 for r in a["ratings"] if r["rating"] == "pass")
    failed = sum(1 for r in a["ratings"] if r["rating"] == "fail")
    lower, upper = wilson_interval(passed, failed, a["confidence"])
    mean = passed / (passed + failed) if passed + failed else None
    if a["ratings"] and lower >= a["target"]:
        verdict = "accept"
    elif a["ratings"] and upper < a["target"]:
        verdict = "reject"
    elif len(a["ratings"]) >= a["max_items"]:
        verdict = "undecided"
    else:
        verdict = "continue"
    return {"rated": len(a["ratings"]), "passed": passed, "failed": failed, "mean": round(mean, 4) if mean is not None else None,
            "lower": round(lower, 4), "upper": round(upper, 4), "verdict": verdict}


def rate(root: Path, a: dict, item_id: str, rating: str, note: str = "") -> dict:
    if rating not in RATINGS:
        raise ValueError(f"rating must be one of {RATINGS}, got {rating!r}")
    if any(r["item"] == item_id for r in a["ratings"]):
        raise ValueError(f"item {item_id} is already rated")
    a["ratings"].append({"item": item_id, "rating": rating, "note": note, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    a["posterior"] = posterior(a)
    save(root, a)
    return a["posterior"]


def save(root: Path, a: dict) -> None:
    p = job_dir(root, a["job_id"]) / "audit.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(a, indent=1), encoding="utf-8")


def review_list(items: list[dict]) -> list[dict]:
    """The verifier-rejected items (envelope status deferred_for_review or failed): every one needs a person."""
    return [i for i in items if not i.get("passed")]


def resolve_output(root: Path, path: str) -> Optional[Path]:
    """Item records written before 12 September 2026 carry the container's absolute path (/app/runs/...); newer ones are
    relative to the project root. Both resolve on host and in the container."""
    if not path:
        return None
    p = Path(path)
    if p.is_file():
        return p
    if "runs/" in path:
        return root / path[path.index("runs/"):]
    return root / p


def show(item: dict, root: Path, max_chars: int = 1200, input_chars: int = 600) -> str:
    """What a rater sees: the input's header and first lines, then the output."""
    src = item.get("input", "")
    head = ""
    p = Path(src)
    if p.is_file():
        head = p.read_text(encoding="utf-8", errors="replace")[:input_chars]
    out = ""
    op = resolve_output(root, item.get("output", ""))
    if op and op.is_file():
        out = op.read_text(encoding="utf-8", errors="replace")[:max_chars]
    else:
        out = f"(output file not found: {item.get('output')})"
    return f"--- item {item['item_id']} (tier {item.get('tier')}, {item.get('duration_s', 0):.1f}s)\n--- input: {src}\n{head}\n...\n--- output:\n{out}\n"
