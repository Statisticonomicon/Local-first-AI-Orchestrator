#!/usr/bin/env python3
"""Paired comparison of bulk-job arms on the same items: quality from the audit ratings, cost and time from the item
records, escalations from the envelopes, exact McNemar p-values between arms. Usage: bin/paired-arms.py [--cer 0.1] JOB_ID[=label] ...
The first job is the reference the others are compared against. With --cer T, an item passes when its character error
rate in the job's ocr-eval.json is at most T (an objective truth) instead of a person's rating. Run with the project venv."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orchestrator.cascade import mcnemar_exact, wilson_interval  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def arm(job: str, cer: float | None = None) -> dict:
    d = ROOT / "runs" / "bulk" / job
    recs = {p.stem: json.loads(p.read_text()) for p in (d / "items").glob("*.json")}
    if cer is not None:
        ev = json.loads((d / "ocr-eval.json").read_text())["items"]
        ratings = {x["item"]: ("pass" if x["cer"] <= cer else "fail") for x in ev}
        for x in ev:
            recs.setdefault(x["item"], {})["cer"] = x["cer"]
    else:
        ratings = {r["item"]: r["rating"] for r in json.loads((d / "audit.json").read_text())["ratings"]} if (d / "audit.json").exists() else {}
    envs = {}
    for k, r in recs.items():
        p = ROOT / "runs" / r["task_id"] / "result.json"
        envs[k] = json.loads(p.read_text()) if p.exists() else {}
    return {"recs": recs, "ratings": ratings, "envs": envs}


def main(argv):
    if not argv:
        print(__doc__); return 2
    cer = None
    if argv[0] == "--cer":
        cer = float(argv[1]); argv = argv[2:]
    jobs = [a.split("=")[0] for a in argv]
    labels = {a.split("=")[0]: (a.split("=")[1] if "=" in a else a) for a in argv}
    arms = {j: arm(j, cer) for j in jobs}
    items = sorted(set.intersection(*(set(a["ratings"]) for a in arms.values())))
    print(f"{len(items)} items " + (f"scored in every arm (pass = CER <= {cer})" if cer is not None else "rated in every arm") + "\n")
    print(f"{'arm':<28} {'pass':>5} {'95% interval':>14} {'cost':>9} {'time s':>7} {'s/item':>7} {'tiers':<22} {'escal.':>6} {'p vs ' + labels[jobs[0]][:10]:>16}")
    ref = arms[jobs[0]]
    for j in jobs:
        a = arms[j]
        passed = sum(a["ratings"][i] == "pass" for i in items)
        lo, hi = wilson_interval(passed, len(items) - passed)
        cost = sum(a["recs"][i]["cost"] for i in items if i in a["recs"])
        secs = sum(a["recs"][i]["duration_s"] for i in items if i in a["recs"])
        tiers = {}
        for i in items:
            t = a["recs"].get(i, {}).get("tier", "?"); tiers[t] = tiers.get(t, 0) + 1
        esc = sum(1 for i in items if a["recs"].get(i, {}).get("tier") == "C2" or a["recs"].get(i, {}).get("escalated"))  # items the cloud actually took
        b = sum(1 for i in items if ref["ratings"][i] == "pass" and a["ratings"][i] == "fail")
        c = sum(1 for i in items if ref["ratings"][i] == "fail" and a["ratings"][i] == "pass")
        p = mcnemar_exact(b, c)
        mean_cer = f"  mean CER {sum(a['recs'][i].get('cer', 0.0) for i in items) / len(items):.3f}" if cer is not None else ""
        print(f"{labels[j]:<28} {passed:>2}/{len(items):<2} {lo:>6.2f}-{hi:<6.2f} {cost:>9.4f} {secs:>7.0f} {secs/len(items):>7.1f} {str(tiers):<22} {esc:>6} {('-' if j == jobs[0] else f'{p:.4f} (b={b}, c={c})'):>16}{mean_cer}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
