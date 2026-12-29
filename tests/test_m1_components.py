"""M1 components: budget caps and virtual queue, cascade rule, Beta posterior, Adaptive-Consistency, verifier tables, plan_trace."""

import pytest

from orchestrator.budget import Admission, Caps, VirtualQueue
from orchestrator.cascade import AdaptiveConsistency, BetaPosterior, Verifier2x2, beta_prob_above_half, cheap_first
from orchestrator.plan_trace import DDL, PlanTrace


def test_caps_order_of_tests():
    caps = Caps(per_task=5, per_day=20, per_month=200, approval_threshold=2)
    assert caps.admit(0, 0, 0)[0] == Admission.ALLOW
    assert caps.admit(1.5, 0, 0)[0] == Admission.ALLOW
    assert caps.admit(3, 0, 0)[0] == Admission.NEEDS_APPROVAL
    assert caps.admit(6, 0, 0)[0] == Admission.NEEDS_APPROVAL
    assert caps.admit(3, 18, 0)[0] == Admission.DEFER
    assert caps.admit(3, 0, 199)[0] == Admission.REFUSE


def test_virtual_queue_prices_overspend_and_releases_with_time():
    q = VirtualQueue(budget_per_month=720.0, hours_in_month=720)  # 1 per hour
    assert q.worth_it(0.01, 100)  # Q = 0: any gain proceeds
    q.spend(50)
    assert q.price == 50 and not q.worth_it(0.5, 10)  # 1 x 0.5 < 50 x 10
    for _ in range(50):
        q.tick(1)
    assert q.price == pytest.approx(0.0, abs=1e-9)
    q.tick(1)
    assert q.price == 0.0  # never negative: idle time cannot bank credit


def test_cheap_first_rule():
    # cheap 0.001, verify 0.0005, p 0.9, f 0.05, C_bad 10, expensive 1.0 -> 0.0015 + 0.05 x 0.1 x 10 = 0.0515 < 0.9
    assert cheap_first(0.001, 0.0005, 0.9, 0.05, 10, 1.0)
    # a leaky verifier with a very costly wrong output flips it
    assert not cheap_first(0.001, 0.0005, 0.5, 0.5, 100, 1.0)


def test_beta_posterior_and_bound():
    b = BetaPosterior().update(passed=45, failed=5)
    assert b.mean == pytest.approx(46 / 52)
    assert 0.75 < b.lower_bound(0.95) < b.mean


def test_beta_prob_above_half_exact_values():
    assert beta_prob_above_half(1, 1) == pytest.approx(0.5)
    assert beta_prob_above_half(4, 1) == pytest.approx(0.9375)  # 1 - 0.5^4


def test_adaptive_consistency_stops_early_on_agreement_and_caps():
    ac = AdaptiveConsistency(delta=0.05, k_min=2, k_max=9)
    for a in ["x", "x", "x", "x"]:
        ac.add(a)
    assert ac.confidence() > 0.95 and ac.should_stop() and ac.k == 4
    ac2 = AdaptiveConsistency(delta=0.05, k_min=2, k_max=5)
    for a in ["x", "y", "x", "y", "x"]:
        ac2.add(a)
    assert ac2.should_stop() and ac2.k == 5 and ac2.leader()[0] == "x"


def test_verifier_2x2_and_n_max():
    v = Verifier2x2(pass_given_correct=95, reject_given_correct=5, pass_given_wrong=2, reject_given_wrong=98)
    assert v.sensitivity == pytest.approx(0.95) and v.false_accept_rate == pytest.approx(0.02)
    assert v.n_max(0.05) == 2  # 1 - 0.98^2 = 0.0396 <= 0.05 < 1 - 0.98^3
    assert Verifier2x2().false_accept_rate == 1.0 and Verifier2x2().n_max(0.05) == 0
    assert v.evpi(0.1, 10, 1) == pytest.approx(0.9)


def test_plan_trace_record_and_ratio():
    r = PlanTrace(task_id="t1", task_type="config_file", template_id="q", data_class="local_only", objective_primary="min_cost",
                  plan_id="p1", chain=["L0"], arm_taken="L0", arm_table_choice="L0", est_cost=0.01, act_cost=0.03, est_output_tokens=100, act_output_tokens=50)
    assert r.ratio("cost") == pytest.approx(3.0) and r.ratio("output_tokens") == pytest.approx(0.5) and r.ratio("latency_s") is None
    assert "CREATE TABLE IF NOT EXISTS plan_trace" in DDL
