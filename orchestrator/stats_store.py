"""Statistics Store (M1): per (task type, tier, size bucket) percentiles and pass counts, rebuilt from plan_trace rows.

Kept as a JSON snapshot the planner can read without a database, plus an optional Postgres table.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Optional


def _pct(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    v = sorted(values)
    i = min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))
    return v[i]


def aggregate(rows: Iterable[dict]) -> dict:
    """rows: plan_trace dicts (from the DB or the JSONL fallback). Returns {"task_type|tier|bucket": {...}}."""
    cells: dict[str, dict] = defaultdict(lambda: {"cost": [], "latency_s": [], "output_tokens": [], "passed": 0, "failed": 0, "n": 0})
    for r in rows:
        key = f"{r.get('task_type')}|{r.get('arm_taken')}|{r.get('difficulty_bucket') or 'small'}"
        c = cells[key]
        c["n"] += 1
        for f in ("cost", "latency_s", "output_tokens"):
            v = r.get(f"act_{f}")
            if v is not None:
                c[f].append(float(v))
        if r.get("verifier_outcome") == "pass":
            c["passed"] += 1
        elif r.get("verifier_outcome") == "fail":
            c["failed"] += 1
    out = {}
    for key, c in cells.items():
        out[key] = {"n": c["n"], "pass_alpha": 1 + c["passed"], "pass_beta": 1 + c["failed"],
                    **{f"{f}_p{p}": _pct(c[f], p / 100) for f in ("cost", "latency_s", "output_tokens") for p in (5, 50, 95)}}
    return out


def load_snapshot(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_snapshot(path: Path, stats: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")


def read_traces_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_snapshot_with_tables(root: Path) -> dict:
    """The stats snapshot plus verifier tables under the reserved key __verifier_tables__ (read by the planner)."""
    stats = load_snapshot(root / "runs" / "stats.json")
    tp = root / "runs" / "verifier-tables.json"
    if tp.exists():
        stats = dict(stats)
        stats["__verifier_tables__"] = json.loads(tp.read_text(encoding="utf-8"))
    from .evaluation import golden_cells
    cells = golden_cells(root)
    if cells:
        stats = {**stats, **cells}
    return stats


def postgres_dsn(env: dict) -> str:
    """The trace store's connection string, built in one place. The process environment wins over .env for host and
    port (the containers reach the database by service name, the host venv by the published port). User and password
    are percent-escaped, so a hand-set password containing @, : or / does not break the address."""
    import os
    from urllib.parse import quote
    host = os.environ.get("POSTGRES_HOST", env.get("POSTGRES_HOST", "127.0.0.1"))
    port = os.environ.get("POSTGRES_HOST_PORT", env.get("POSTGRES_HOST_PORT", "15432"))
    return f"postgresql://{quote(env['POSTGRES_USER'], safe='')}:{quote(env['POSTGRES_PASSWORD'], safe='')}@{host}:{port}/{env['POSTGRES_DB']}"


def spend_so_far(root: Path, env: dict) -> tuple[float, float]:
    """(today, this month) actual cost from the trace store: Postgres when reachable plus the JSONL file. write_trace
    puts each row in one or the other, so both are summed (found 13 September 2026: rows written to the file while the
    database was down were invisible to the caps once it came back). The Budget Governor's day and month caps mean
    nothing unless every run is charged against the same ledger."""
    import os
    day_start, month_start = budget_day_bounds(os.environ.get("LFO_TIMEZONE") or env.get("LFO_TIMEZONE") or "UTC")
    d = m = 0.0
    try:
        import psycopg
        with psycopg.connect(postgres_dsn(env), connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute("SELECT COALESCE(SUM(act_cost) FILTER (WHERE recorded_at >= %s), 0), COALESCE(SUM(act_cost) FILTER (WHERE recorded_at >= %s), 0) FROM plan_trace", (day_start, month_start))
            pd, pm = cur.fetchone()
            d, m = float(pd), float(pm)
    except Exception:  # noqa: BLE001 - no database: the JSONL file alone
        pass
    from datetime import datetime, timezone
    for r in read_traces_jsonl(root / "runs" / "plan_trace.jsonl"):
        try:
            at = datetime.fromisoformat(str(r.get("recorded_at", "")).replace("Z", "+00:00"))
        except ValueError:
            continue
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if at >= month_start:
            m += float(r.get("act_cost") or 0.0)
            if at >= day_start:
                d += float(r.get("act_cost") or 0.0)
    return d, m


def budget_day_bounds(tz_name: str, now=None):
    """(start of today, start of this month) as aware datetimes, in the owner's time zone. Found 13 September 2026: the
    ledger compared UTC dates with the local date, so for an hour after midnight in summer time today's spend read as
    zero and the daily cap stopped protecting."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(tz_name)
    local_now = (now or datetime.now(tz)).astimezone(tz)
    day = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day.replace(day=1)


def audit_cells(root: Path) -> dict:
    """Audited quality per (task type, tier, template, decomposed or whole): person-rated pass and fail counts from every
    bulk job's audit.json, joined to the tier each item finished on. Verifier pass rates say an output has the right
    shape; these say it is right. Keys: "audit|<task_type>|<tier>|<template>|<d|w>"."""
    import yaml
    cells: dict[str, dict] = {}
    for audit_path in sorted((root / "runs" / "bulk").glob("*/audit.json")):
        job_id = audit_path.parent.name
        job_file = root / "runs" / "bulk-jobs" / f"{job_id}.yaml"
        if not job_file.exists():
            continue  # a job without its file cannot name its template; skipped, never guessed
        base = (yaml.safe_load(job_file.read_text(encoding="utf-8")) or {}).get("base", {})
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if audit.get("superseded"):
            continue  # a run known to be wrong (e.g. it ran a different template than its job file says) is not evidence
        raters = set()
        for r in audit.get("ratings", []):
            if r.get("rating") not in ("pass", "fail"):
                continue
            rec_path = audit_path.parent / "items" / f"{r['item']}.json"
            if not rec_path.exists():
                continue
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            tier = rec.get("tier") or "none"
            decomposed = "d" if rec.get("parts") else "w"
            key = f"audit|{base.get('task_type')}|{tier}|{base.get('template_id')}|{decomposed}"
            c = cells.setdefault(key, {"passed": 0, "failed": 0, "jobs": [], "raters": []})
            c["passed" if r["rating"] == "pass" else "failed"] += 1
            if job_id not in c["jobs"]:
                c["jobs"].append(job_id)
            rater = "claude" if "rated by Claude" in (r.get("note") or "") or "unchanged from" in (r.get("note") or "") or "identical to" in (r.get("note") or "") else "person"
            if rater not in c["raters"]:
                c["raters"].append(rater)
    return {k: {"n": v["passed"] + v["failed"], "pass_alpha": 1 + v["passed"], "pass_beta": 1 + v["failed"], "jobs": v["jobs"], "raters": v["raters"]} for k, v in cells.items()}
