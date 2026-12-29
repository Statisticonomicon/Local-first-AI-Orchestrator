"""Cascade and sampling controllers (M1): the least-expected-cost rule, Beta posteriors, Adaptive-Consistency stopping,
and verifier two-by-two tables with the sample-count bound they imply. Pure arithmetic, no model calls.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


def cheap_first(c_cheap: float, c_verify: float, p_accept: float, f_false_accept: float, c_bad: float, c_expensive: float) -> bool:
    """Run the cheap tier first iff c_cheap + c_verify + f x (1 - p) x C_bad < p x C_expensive (research document, 2.4)."""
    return c_cheap + c_verify + f_false_accept * (1.0 - p_accept) * c_bad < p_accept * c_expensive


def binomial_cdf(k: int, n: int, p: float = 0.5) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(0, k + 1))


def beta_prob_above_half(a: int, b: int) -> float:
    """P(X > 0.5) for X ~ Beta(a, b) with integer parameters: equals P(Binomial(a+b-1, 0.5) <= a-1). Exact."""
    n = a + b - 1
    return binomial_cdf(a - 1, n, 0.5) if a >= 1 else 0.0


def wilson_interval(passed: int, failed: int, confidence: float = 0.95) -> tuple[float, float]:
    """The classic Wilson score interval on raw counts (no prior), for the sequential audit: with no ratings it is the
    whole [0, 1]; 25 straight passes put the lower bound just above 0.9 at 95 %; three straight failures put the upper
    bound below 0.5."""
    n = passed + failed
    if n == 0:
        return 0.0, 1.0
    z = {0.90: 1.2816, 0.95: 1.6449, 0.99: 2.3263}.get(round(confidence, 2), 1.6449)
    p = passed / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - spread) / denom), min(1.0, (centre + spread) / denom)


@dataclass
class BetaPosterior:
    """Verified pass rate per (task type, tier, bucket): Beta(alpha, beta) with a weak prior; updated only from audit outcomes."""

    alpha: float = 1.0
    beta: float = 1.0

    def update(self, passed: int, failed: int) -> "BetaPosterior":
        self.alpha += passed
        self.beta += failed
        return self

    @property
    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta)

    @property
    def n(self) -> float:
        return self.alpha + self.beta - 2.0

    def _wilson(self, confidence: float) -> tuple[float, float]:
        n = max(self.n, 1e-9)
        p = self.mean
        z = {0.90: 1.2816, 0.95: 1.6449, 0.99: 2.3263}.get(round(confidence, 2), 1.6449)
        denom = 1 + z * z / n
        centre = p + z * z / (2 * n)
        spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        return max(0.0, (centre - spread) / denom), min(1.0, (centre + spread) / denom)

    def lower_bound(self, confidence: float = 0.95) -> float:
        """Wilson-style lower bound on the mean (an approximation to the Beta quantile, adequate for ranking plans)."""
        return self._wilson(confidence)[0]

    def upper_bound(self, confidence: float = 0.95) -> float:
        """The matching upper bound; the sequential audit rejects when it falls below the target."""
        return self._wilson(confidence)[1]


@dataclass
class AdaptiveConsistency:
    """Sample answers one at a time; stop when the modal answer class is near-certain to be the true mode
    (Aggarwal et al. 2023, reduced to a Beta rule on top count versus the rest). Compute saver at fixed quality;
    only for exchangeable draws (same model, same prompt, temperature above zero)."""

    delta: float = 0.05
    k_min: int = 2
    k_max: int = 9
    counts: dict[str, int] = field(default_factory=dict)

    def add(self, answer_class: str) -> None:
        self.counts[answer_class] = self.counts.get(answer_class, 0) + 1

    @property
    def k(self) -> int:
        return sum(self.counts.values())

    def leader(self) -> tuple[str, int]:
        return max(self.counts.items(), key=lambda kv: kv[1]) if self.counts else ("", 0)

    def confidence(self) -> float:
        if not self.counts:
            return 0.0
        _, top = self.leader()
        rest = self.k - top
        return beta_prob_above_half(top + 1, rest + 1)

    def should_stop(self) -> bool:
        if self.k >= self.k_max:
            return True
        if self.k < self.k_min:
            return False
        return self.confidence() >= 1.0 - self.delta


@dataclass
class Verifier2x2:
    """Measured behaviour of a verifier on labelled items: pass|correct and pass|wrong."""

    pass_given_correct: int = 0
    reject_given_correct: int = 0
    pass_given_wrong: int = 0
    reject_given_wrong: int = 0

    @property
    def sensitivity(self) -> float:
        n = self.pass_given_correct + self.reject_given_correct
        return self.pass_given_correct / n if n else 0.0

    @property
    def false_accept_rate(self) -> float:
        n = self.pass_given_wrong + self.reject_given_wrong
        return self.pass_given_wrong / n if n else 1.0  # unmeasured verifiers are treated as accepting everything wrong

    def n_max(self, per_item_error_budget: float) -> int:
        """Largest sample count N such that the chance of at least one false accept stays within the error budget.
        Best-of-N is verifier-limited: with a leaky verifier, more samples means more accepted wrong answers."""
        f = self.false_accept_rate
        if f <= 0:
            return 10**6
        if f >= 1 or per_item_error_budget <= 0:
            return 0
        return max(0, int(math.floor(math.log(1 - per_item_error_budget) / math.log(1 - f))))

    def evpi(self, p_wrong: float, c_bad: float, c_redo: float) -> float:
        """Value of information of a perfect verifier: p x max(0, C_bad - C_redo) (Howard 1966, reduced)."""
        return p_wrong * max(0.0, c_bad - c_redo)


def mcnemar_exact(b: int, c: int) -> float:
    """Exact McNemar test for paired pass/fail outcomes: b = pairs where arm 1 passed and arm 2 failed, c = the reverse.
    Two-sided p-value from Binomial(b + c, 0.5); 1.0 when there are no discordant pairs (nothing to test)."""
    from math import comb
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, p)
