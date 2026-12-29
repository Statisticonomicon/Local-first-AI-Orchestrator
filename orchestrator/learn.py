"""Learning level 1 (M6, definition sections 7 and 11): predict cost, latency and output tokens with prediction
intervals from plan_trace, and use a learned model only where it beats the percentile table on held-out rows.

Candidates, as the definition names them: level 0 (empirical percentiles per cell, the baseline), gradient boosting
with quantile loss, Bayesian ridge regression (Gaussian predictive interval), k-nearest neighbours (neighbour quantiles),
random forest with split-conformal intervals. Split: the newest 20 % of rows (time order) are held out. Scores: mean
pinball loss over the 10th, 50th and 90th percentiles, and coverage and width of the 80 % interval. Deploy rule: per
target, the candidate with the lowest pinball loss is deployed only if it beats level 0 and its coverage is within
15 points of 80 %; otherwise level 0 stays. Artefacts: runs/learn/benchmark.json and runs/learn/model-<target>.pkl.
"""

from __future__ import annotations

import json
import math
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

TARGETS = ("act_cost", "act_latency_s", "act_output_tokens")
FAST = False  # tests set this: fewer trees and iterations, same code paths
CATS = ("task_type", "tier", "model", "template", "bucket")
QS = (0.1, 0.5, 0.9)


def row_features(r: dict, c2_overhead: int = 36000) -> Optional[dict]:
    """The features the planner also knows before a run: categories plus the size of the input it will send."""
    vv = r.get("version_vector") or {}
    if isinstance(vv, str):
        try:
            vv = json.loads(vv)
        except json.JSONDecodeError:
            vv = {}
    tier = r.get("arm_taken") or ""
    if tier in ("", "none"):
        return None
    plan = str(r.get("plan_id") or "")
    model = plan.split(":")[1] if plan.count(":") >= 2 and not plan.startswith("L-1:tool") else (plan.split(":")[2] if plan.startswith("L-1:tool") else "")
    if vv.get("input_est_tokens") is not None:
        size = float(vv["input_est_tokens"])
    else:  # older rows: the recorded prompt, minus the agent's own context on the cloud tier
        size = float(r.get("act_input_tokens") or 0)
        if tier.startswith("C"):
            size = max(0.0, size - c2_overhead)
    return {"task_type": r.get("task_type") or "", "tier": tier, "model": model or vv.get("model", ""), "template": r.get("template_id") or vv.get("template", ""),
            "bucket": r.get("difficulty_bucket") or "small", "log_size": math.log1p(size)}


def pinball(y: list[float], pred: list[float], q: float) -> float:
    return sum(max(q * (a - p), (q - 1) * (a - p)) for a, p in zip(y, pred)) / max(1, len(y))


@dataclass
class Scores:
    pinball: float
    coverage: float
    width: float
    n_test: int


def _encode(rows: list[dict], vocab: Optional[dict] = None):
    import numpy as np
    if vocab is None:
        vocab = {c: sorted({r[c] for r in rows}) for c in CATS}
    X = np.zeros((len(rows), sum(len(v) for v in vocab.values()) + 1))
    for i, r in enumerate(rows):
        off = 0
        for c in CATS:
            vals = vocab[c]
            if r[c] in vals:
                X[i, off + vals.index(r[c])] = 1.0
            off += len(vals)
        X[i, off] = r["log_size"]
    return X, vocab


class Level0:
    """Empirical percentiles per (task_type, tier, model, bucket); falls back to (task_type, tier), then to all rows."""
    name = "level0_percentiles"

    def fit(self, rows, y):
        from collections import defaultdict
        self.cells = defaultdict(list)
        for r, v in zip(rows, y):
            self.cells[(r["task_type"], r["tier"], r["model"], r["bucket"])].append(v)
            self.cells[(r["task_type"], r["tier"])].append(v)
            self.cells[()].append(v)
        return self

    @staticmethod
    def _q(vals, q):
        s = sorted(vals)
        return s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))]

    def predict(self, rows):
        out = []
        for r in rows:
            vals = self.cells.get((r["task_type"], r["tier"], r["model"], r["bucket"]))
            if not vals or len(vals) < 5:
                vals = self.cells.get((r["task_type"], r["tier"])) or self.cells[()]
            out.append(tuple(self._q(vals, q) for q in QS))
        return out


class GBMQuantile:
    name = "gradient_boosting_quantile"

    def fit(self, rows, y):
        from sklearn.ensemble import HistGradientBoostingRegressor
        X, self.vocab = _encode(rows)
        self.models = {q: HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=40 if FAST else 200, min_samples_leaf=10, random_state=0).fit(X, y) for q in QS}
        return self

    def predict(self, rows):
        X, _ = _encode(rows, self.vocab)
        preds = {q: self.models[q].predict(X) for q in QS}
        return [tuple(sorted(float(preds[q][i]) for q in QS)) for i in range(len(rows))]


class BayesRidge:
    name = "bayesian_ridge"

    def fit(self, rows, y):
        from sklearn.linear_model import BayesianRidge
        X, self.vocab = _encode(rows)
        self.m = BayesianRidge().fit(X, y)
        return self

    def predict(self, rows):
        X, _ = _encode(rows, self.vocab)
        mu, sd = self.m.predict(X, return_std=True)
        z = 1.2816  # 80 % two-sided
        return [(float(m - z * s), float(m), float(m + z * s)) for m, s in zip(mu, sd)]


class KNNQuantile:
    name = "knn_quantiles"

    def fit(self, rows, y):
        from sklearn.neighbors import NearestNeighbors
        X, self.vocab = _encode(rows)
        self.y = list(y)
        self.nn = NearestNeighbors(n_neighbors=min(15, len(rows))).fit(X)
        return self

    def predict(self, rows):
        X, _ = _encode(rows, self.vocab)
        _, idx = self.nn.kneighbors(X)
        return [tuple(Level0._q([self.y[j] for j in row], q) for q in QS) for row in idx]


class ForestConformal:
    name = "random_forest_conformal"

    def fit(self, rows, y):
        from sklearn.ensemble import RandomForestRegressor
        n = len(rows)
        cut = max(1, int(n * 0.75))
        X, self.vocab = _encode(rows)
        self.m = RandomForestRegressor(n_estimators=20 if FAST else 150, min_samples_leaf=3, random_state=0).fit(X[:cut], y[:cut])
        resid = sorted(abs(float(a) - float(p)) for a, p in zip(y[cut:], self.m.predict(X[cut:]))) or [0.0]
        self.band = resid[min(len(resid) - 1, int(math.ceil(0.8 * (len(resid) + 1))) - 1)]
        return self

    def predict(self, rows):
        X, _ = _encode(rows, self.vocab)
        return [(float(p - self.band), float(p), float(p + self.band)) for p in self.m.predict(X)]


CANDIDATES = (GBMQuantile, BayesRidge, KNNQuantile, ForestConformal)


def score(model, rows, y) -> Scores:
    preds = model.predict(rows)
    pin = sum(pinball(y, [p[k] for p in preds], q) for k, q in enumerate(QS)) / len(QS)
    cover = sum(1 for a, p in zip(y, preds) if p[0] <= a <= p[2]) / max(1, len(y))
    width = sum(p[2] - p[0] for p in preds) / max(1, len(preds))
    return Scores(round(pin, 6), round(cover, 3), round(width, 6), len(y))


def benchmark(rows_raw: list[dict], out_dir: Path, min_rows: int = 60, c2_overhead: int = 36000) -> dict:
    rows_raw = sorted(rows_raw, key=lambda r: str(r.get("recorded_at", "")))
    feats, ys = [], {t: [] for t in TARGETS}
    for r in rows_raw:
        f = row_features(r, c2_overhead)
        if f is None or any(r.get(t) is None for t in TARGETS):
            continue
        feats.append(f)
        for t in TARGETS:
            ys[t].append(float(r[t]))
    report = {"rows": len(feats), "targets": {}}
    out_dir.mkdir(parents=True, exist_ok=True)
    if len(feats) < min_rows:
        report["deployed"] = {t: "level0_percentiles" for t in TARGETS}
        report["note"] = f"only {len(feats)} usable rows (need {min_rows}); level 0 stays"
        (out_dir / "benchmark.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        return report
    cut = int(len(feats) * 0.8)
    deployed = {}
    for t in TARGETS:
        train, test, ytr, yte = feats[:cut], feats[cut:], ys[t][:cut], ys[t][cut:]
        results = {}
        base = Level0().fit(train, ytr)
        results[Level0.name] = score(base, test, yte).__dict__
        for cls in CANDIDATES:
            try:
                results[cls.name] = score(cls().fit(train, ytr), test, yte).__dict__
            except Exception as exc:  # noqa: BLE001 - one failing candidate must not stop the benchmark
                results[cls.name] = {"error": str(exc)[:200]}
        ok = {k: v for k, v in results.items() if "pinball" in v and k != Level0.name and abs(v["coverage"] - 0.8) <= 0.15}
        best = min(ok, key=lambda k: ok[k]["pinball"]) if ok else None
        winner = best if best and ok[best]["pinball"] < results[Level0.name]["pinball"] else Level0.name
        deployed[t] = winner
        cls = next((c for c in (Level0, *CANDIDATES) if c.name == winner), Level0)
        final = cls().fit(feats, ys[t])  # refit on all rows for use
        (out_dir / f"model-{t}.pkl").write_bytes(pickle.dumps(final))
        report["targets"][t] = results
    report["deployed"] = deployed
    (out_dir / "benchmark.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


class Predictor:
    """What the planner reads: p10, p50, p90 for a plan's features, or None when nothing is deployed."""

    def __init__(self, out_dir: Path):
        self.models = {}
        for t in TARGETS:
            p = out_dir / f"model-{t}.pkl"
            if p.exists():
                try:
                    self.models[t] = pickle.loads(p.read_bytes())
                except Exception:  # noqa: BLE001 - a stale pickle after a library upgrade: ignore it, the planner falls back
                    pass
        bench = out_dir / "benchmark.json"
        self.deployed = json.loads(bench.read_text(encoding="utf-8")).get("deployed", {}) if bench.exists() else {}

    def predict(self, target: str, features: dict) -> Optional[tuple[float, float, float]]:
        m = self.models.get(target)
        if m is None:
            return None
        lo, mid, hi = m.predict([features])[0]
        return max(0.0, lo), max(0.0, mid), max(0.0, hi)
