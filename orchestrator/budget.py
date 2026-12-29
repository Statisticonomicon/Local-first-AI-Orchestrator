"""Budget Governor (M1): caps as settings, a virtual-queue price for cloud spend, and an admission decision.

Caps are read from the settings registry (budget.*), never hard-coded. The virtual
queue is Lyapunov drift-plus-penalty (Neely 2010) reduced to what one user needs:
Q falls by budget / hours_remaining every hour whether or not work ran, rises by
observed spend, and acts as the price lambda: a cloud step is worth taking when
V x quality_gain >= Q x cost. No forecast of the workload is needed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Admission(str, Enum):
    ALLOW = "allow"
    NEEDS_APPROVAL = "needs_approval"
    DEFER = "defer"
    REFUSE = "refuse"


@dataclass
class Caps:
    per_task: float
    per_day: float
    per_month: float
    approval_threshold: float

    def admit(self, estimated_cost: float, spent_today: float, spent_month: float) -> tuple[Admission, str]:
        """Order of tests: month cap (refuse), day cap (defer to tomorrow), task cap and approval threshold (approve)."""
        if estimated_cost <= 0:
            return Admission.ALLOW, "no cloud cost"
        if spent_month + estimated_cost > self.per_month:
            return Admission.REFUSE, f"month cap {self.per_month}: spent {spent_month:.2f} + {estimated_cost:.2f} would exceed it"
        if spent_today + estimated_cost > self.per_day:
            return Admission.DEFER, f"day cap {self.per_day}: spent {spent_today:.2f} + {estimated_cost:.2f} would exceed it; defer to the next day"
        if estimated_cost > self.per_task:
            return Admission.NEEDS_APPROVAL, f"estimate {estimated_cost:.2f} exceeds the per-task cap {self.per_task}"
        if estimated_cost > self.approval_threshold:
            return Admission.NEEDS_APPROVAL, f"estimate {estimated_cost:.2f} exceeds the approval threshold {self.approval_threshold}"
        return Admission.ALLOW, "within caps"


@dataclass
class VirtualQueue:
    """Q is the running budget deficit; lambda = Q. V scales quality into currency units (settings, M032 payoff table)."""

    budget_per_month: float
    hours_in_month: float = 30 * 24
    V: float = 1.0
    Q: float = 0.0
    hours_elapsed: float = field(default=0.0)

    def tick(self, hours: float = 1.0) -> float:
        """Advance wall-clock: release the pro-rata allowance whether or not work ran (an idle week cannot bank a licence to overspend)."""
        remaining = max(self.hours_in_month - self.hours_elapsed, 1e-9)
        allowance = self.budget_per_month * hours / remaining
        self.Q = max(0.0, self.Q - allowance)
        self.hours_elapsed = min(self.hours_in_month, self.hours_elapsed + hours)
        return self.Q

    def spend(self, amount: float) -> float:
        self.Q += max(0.0, amount)
        return self.Q

    @property
    def price(self) -> float:
        return self.Q

    def worth_it(self, quality_gain: float, cost: float) -> bool:
        """Drift-plus-penalty decision: proceed when V x gain >= Q x cost. With Q = 0 (under budget) any positive gain proceeds."""
        return self.V * quality_gain >= self.Q * cost
