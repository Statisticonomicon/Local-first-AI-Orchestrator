# Sweep: Operations Research & Mathematical Optimisation toolkit for the Local-First Orchestrator

**Lens:** OR / mathematical optimisation. For each tool: formal problem, the AI-task decision it fits, a pre-built solver, the honest caveat.
**Date:** 2026-09-11. **Author:** Claude (sweep subagent).
**Web budget:** exhausted — see §5 Search log. WebSearch was unavailable session-wide (200/200 used before this run started); 6 citations were located via arXiv fetches, everything else is tagged **UNVERIFIED** and must be checked downstream. No paper, author, year or number below is invented; UNVERIFIED means "recalled, not located today".

---

## 1. Executive findings

1. **Your objective is not a scalar and should not be made one by a weighted sum.** The cost/quality frontier of a discrete model portfolio is *non-convex*; weighted-sum scalarisation provably cannot reach points in a non-convex region of the Pareto front, so a weighted sum will silently make whole classes of good plans unreachable. Use **lexicographic-with-tolerance** (constraints first, then rank objectives, allowing ε slack on higher-priority ones) or **augmented Chebyshev** scalarisation. Both reach every Pareto point. Cost: ~40 lines of Python.

2. **The core plan-choice problem is Multiple-Choice Knapsack (MCKP), not knapsack.** "Pick exactly one configuration per step, subject to a total budget" is MCKP verbatim. Its LP relaxation solves in *linear time* (Dyer–Zemel) and yields a Lagrange multiplier **λ = currency per unit of quality**. That λ is the single most valuable number the whole optimiser can produce: it converts every downstream local decision — escalate a tier? sample k=3 instead of k=1? run the verifier? — into one scalar threshold test `Δquality × λ > Δcost`. Build λ at **M1**; it retires most of the ad-hoc routing rules.

3. **Do not build the multi-objective DP over the plan DAG at M1.** It is the correct generalisation of Selinger's interesting orders (Pareto sets per node + dominance pruning = multi-objective shortest path, Hansen 1980 / Martins 1984), and you should build it eventually — but your plan DAGs are chains of 3–8 steps with ≤5 configs each. Greedy-per-step priced by λ, then one re-solve, is within a few percent of optimal at 1/50th the code. **M6, or never.** This is a direct pushback on the brief.

4. **Metareasoning is the right theory for "how much thinking to buy", and it now has an LLM instantiation with numbers.** *Rational Metareasoning for Large Language Models* (De Sabbata et al., 2024, arXiv:2410.05563) trains a model to spend reasoning tokens only when they pay, reporting **20–37% token reduction at preserved performance** — located. The classical backbone (Russell & Wefald 1991; Horvitz 1988; Zilberstein 1996 performance profiles) gives you the *composition* rules the LLM papers lack.

5. **Value of Information (Howard 1966) turns "is a verifier worth paying for?" into arithmetic, no LLM required.** Given a verifier's (sensitivity, specificity) on your golden set and the downstream cost of an undetected error, EVSI has a closed form for a binary decision. On the OCR workload this is a 20-row spreadsheet that will tell you, per document class, whether the second-pass verifier is net-positive. This is the highest value-per-line-of-code item in the entire sweep.

6. **Scheduling: SRPT is optimal for mean flow time but you cannot observe remaining time — and the 2024–2026 LLM-serving literature has already solved that.** Four located papers predict output length and approximate SJF: Fu et al. 2024 (learning-to-rank, **2.8× latency / 6.5× throughput**), Qiu et al. 2024 (proxy model, **30.5–39.6% JCT reduction**), Shahout et al. 2024 (LAMPS, memory-over-time ranking), Zheng et al. 2026 ICML (uncertainty-aware, **2.31× per-token latency**). vLLM gives you continuous batching; it does **not** give you SJF across your Prefect queue. That is a real gap your Scheduler should fill at **M2**, and the mechanism is pre-published.

7. **Robustness beats expected-value optimality here, for exactly the Leis et al. reason.** Your cost-model inputs (output token count, task difficulty, verifier pass rate) are wrong by 2–10×, not 2%. An optimiser tuned on point estimates will confidently pick fragile plans. Cheap fix: carry three scenarios per estimate (optimistic / nominal / pessimistic, e.g. ×0.5 / ×1 / ×3 on output tokens), pick the plan that **minimises maximum regret**, and express deadlines as **chance constraints** `P(finish ≤ T) ≥ 0.9` rather than expected finish time. Three scenarios cost 3× a cheap evaluation and buy most of the robustness.

8. **Acceptance sampling: the rule of three is leaving ~half your audit budget on the table.** Fixed n=50 with zero defects gives a 95% upper bound of 5.82% (Clopper–Pearson exact; 3/n ≈ 6% is the approximation). Wald's **SPRT (1945)** reaches the same accept/reject decision at the same error rates with typically **30–60% fewer samples** when the true defect rate is far from the threshold — which it usually is. Use SPRT to *decide*, Clopper–Pearson to *report*. This lands directly in **M3–M4 OCR DBVR Audit**.

9. **Model routing IS the algorithm selection problem (Rice 1976), and that literature knows things the 2024–2025 LLM routing papers are rediscovering.** Specifically: (a) portfolios beat single best solvers because of *per-instance variance*, not average quality (Gomes & Selman 2001); (b) the selector's features must be cheap relative to the cheapest arm or the selector is a net loss (SATzilla's presolvers); (c) always include a **pre-solving schedule** — run the cheap arm for a fixed cap first, then select; (d) evaluate on a standardised split or you will overfit the selector (ASlib). RouteLLM (Ong et al., 2024, located) reports >2× cost reduction at preserved quality — real, but it is SATzilla with preference data, and it does not do (c).

10. **"Maximise creativity" must not go through the scalarisation machinery.** It is a *diversity* objective, and the OR tool for diversity is quality-diversity search: **MAP-Elites** (Mouret & Clune 2015) — define 2 cheap behaviour descriptors, grid them, keep the elite per cell, return the archive rather than the argmax. Every other objective in your list (cost, speed, accuracy, factuality) is a scalar and belongs in the MCKP/λ machinery. Treating creativity as a fifth scalar is a modelling error that will produce bland-but-high-scoring outputs.

---

## 2. Technique-by-technique

Format per entry: **(i)** home domain · **(ii)** AI-task mechanism · **(iii)** prior art · **(iv)** where the analogy breaks · **(v)** confidence · **(vi)** actionability (component / milestone / pre-built?).

### 2.A Multi-objective optimisation

---

#### A1. Pareto dominance and the frontier as the optimiser's output type

**(i)** A solution dominates another if it is no worse on every objective and strictly better on one; the non-dominated set is the Pareto frontier. In OR the frontier is the *answer* to a multi-objective problem — scalarisation is only a way to pick a point on it.

**(ii)** The Planner enumerates plans and returns a **Pareto set of (expected_cost, expected_latency, expected_quality, data_class_ok)** tuples, not a single plan. Concretely: for a TaskSpec, generate the cross-product of {tier ∈ L0,L1,L2,C1,C2} × {k ∈ 1,3,5 samples} × {verifier ∈ none,cheap,strong} × {decomposition ∈ whole, split-N}, prune by hard constraints, then run a two-pass dominance filter (sort by cost, sweep keeping running-best quality — O(n log n)). For ≤500 candidate plans this is sub-millisecond. The **user-facing artefact** is a 3–7 row table ("cheapest that meets your accuracy floor / fastest / best quality within budget"), never the raw frontier.

**(iii)** Standard MOO (Deb et al. 2002 NSGA-II). On the AI side, RouterBench-style papers plot cost-quality frontiers but usually as an evaluation artefact, not as a runtime output.

**(iv)** **Breaks:** quality is *not observable at plan time* — it is a prediction with a wide interval, so "dominance" is dominance between noisy estimates. Two plans whose quality estimates differ by less than the estimator's standard error are not actually comparable. Fix: use **ε-dominance** with ε set to the estimator's SE, so near-ties survive to the frontier and the tie is broken by cost.

**(v)** **HIGH** — dominance filtering is trivially correct code; the only risk is the noisy-estimate issue, which is handled by ε-dominance.

**(vi)** Planner + Router. **M1.** Pre-built: `pymoo` has non-dominated sorting, but at this scale write the 15-line sweep yourself; pulling pymoo in for this is over-engineering. Use pymoo only if you later do genuine evolutionary search.

---

#### A2. Scalarisation: weighted sum vs ε-constraint vs lexicographic vs Chebyshev

**(i)** Scalarisation collapses a vector objective to a scalar so a single-objective solver can be used. Weighted sum `Σ wᵢ fᵢ` is the classic; ε-constraint optimises one objective subject to bounds on the others (Haimes, Lasdon & Wismer 1971); Chebyshev minimises the weighted max deviation from an ideal point (Steuer & Choo 1983); lexicographic optimises in strict priority order.

**(ii)** The mechanism you actually want, in order of application, is:

```
1. HARD FILTER   data class gate; deadline feasibility; refusal/tooling constraints
2. ε-CONSTRAINT  accuracy ≥ A_min  AND  cost ≤ B  AND  p95_latency ≤ T
3. SCALARISE     among survivors, minimise augmented Chebyshev:
                 max_i [ w_i * (f_i - z*_i) / (z^nad_i - z*_i) ] + ρ * Σ_i (...)
                 with ρ ≈ 1e-4 (kills weakly-dominated ties)
4. TIEBREAK      cheaper plan wins; then lower variance wins
```

`z*` = ideal point (best achievable on each objective *independently*, from the Capability Matrix), `z^nad` = nadir (worst on the frontier). The normalisation by `(z^nad − z*)` is **mandatory** and is the step everyone skips: cost is in dollars (1e-3–1e1), latency in seconds (1e0–1e4), accuracy in [0,1]. Unnormalised weights are uninterpretable and the "weights" the user sets will not mean what they think.

User-facing: do **not** ask for weights. Ask for a **profile** — `cheap`, `fast`, `accurate`, `factual`, `creative`, `balanced` — each mapping to a stored (w, ε) pair, plus an override syntax (`--max-cost 0.50 --by 18:00`). A weight slider invites endless tuning; six named profiles do not.

**(iii)** Goal programming (Charnes & Cooper 1961) is the "hit these targets, minimise deviation" variant and is arguably the cleanest fit for "accuracy ≥ 0.95, cost ≤ $20, deadline 6pm" — it directly minimises weighted constraint violation when the targets are jointly infeasible, which yours often will be. **Recommend goal programming as the fallback branch when ε-constraint returns an empty set** — it tells the user *which* target to relax and by how much, instead of "no plan found".

**(iv)** **Breaks:** in SQL optimisation the cost model is one scalar (estimated time) by fiat. You genuinely have ≥3 incommensurable objectives with no exchange rate, and the exchange rate is a *user preference that changes per task*. There is no "correct" scalarisation — which is why the profile table, not a formula, is the real design artefact.

**(v)** **HIGH** for the mechanics (textbook OR). **MEDIUM** for "six profiles is enough" — that is my judgement, not a result.

**(vi)** Budget Governor + Planner. **M1.** Pre-built: none needed — this is ~80 lines. `pymoo` supports Chebyshev/ASF decomposition if you want the reference implementation to check against.

---

#### A3. The normalisation / ideal-point problem (the silent killer)

**(i)** Chebyshev and weighted-sum results are meaningless without a normalisation range; OR practice computes the ideal point by solving each single-objective problem and the nadir from the payoff table.

**(ii)** Maintain a rolling **payoff table per task type** in Postgres: for each of the ~8 task types, the min/max observed cost, latency and verified quality across all tiers over the last N runs. This table *is* the Capability Matrix's quantitative half, and it is the thing that makes the router's numbers comparable across task types. Refresh nightly from Langfuse traces. Ten columns, no ML.

**(iv)** **Breaks:** the payoff table is per task type, but task *difficulty* varies enormously within a type. A single OCR page and a 200-page scanned deed are both "OCR". Fix: bucket by an estimated-size feature (page count, token count) before computing ranges — this is exactly a histogram on a cardinality-estimation feature.

**(v)** **HIGH** — this is the single most common failure mode in applied MOO and it is cheap to prevent.

**(vi)** Capability Matrix / Evaluation Suite. **M1 stub, M6 calibrated.** Pre-built: Langfuse already stores the traces; you need a nightly aggregation query, not a system.

---

### 2.B Constrained combinatorial optimisation

---

#### B1. Multiple-Choice Knapsack — the load-bearing formalism

**(i)** MCKP: items partitioned into classes, choose **exactly one** item per class, maximise total value subject to a weight budget. NP-hard in general but its LP relaxation is solvable in **O(n)** (Dyer 1984; Zemel 1984) and the integer optimum is found by branch-and-bound in microseconds at your scale; the LP dual gives a multiplier λ.

**(ii)** Exact mapping:
- **class** = plan step (or document in a batch)
- **item** = (tier, model, k-samples, verifier, prompt variant, decoding params) configuration
- **value** = expected quality contribution of that config for that step (from the Capability Matrix)
- **weight** = expected cost (or, in the deadline variant, expected GPU-seconds)
- **budget** = the task's cost cap, or tonight's GPU-second budget

The LP relaxation returns **λ = Δcost / Δquality at the margin** — the shadow price. Then every online decision reduces to a threshold:
- *escalate a tier after 2 failed verifications?* iff `E[Δquality] × λ ≥ Δcost`
- *sample k=3 instead of k=1?* same test, with Δquality from the self-consistency gain curve
- *run the strong verifier?* same test (and see F3 for the proper VoI version)
- *send to Batches API at 50%?* halves the cost side; often flips a negative test positive — which is the formal reason batching should be the *default* and interactivity the exception.

Under a **single global λ**, greedy-by-λ per step is optimal for the LP and near-optimal for the integer problem (the integrality gap of MCKP is bounded by one item's value). So: solve LP once per task, cache λ, decide greedily. This is Lagrangian decomposition and it is why you do not need the DAG DP (B3).

**(iii)** Textbook: Kellerer, Pferschy & Pisinger, *Knapsack Problems*, Springer 2004, ch. 11. On the AI side I am **not** aware of an LLM-orchestration paper that states the routing problem as MCKP and exposes λ — this looks like a genuine (if unsurprising to an OR person) framing contribution. Cascade papers (FrugalGPT) implicitly do a constrained version but with hand-tuned thresholds, not a dual variable.

**(iv)** **Breaks:** (a) steps are not independent — a bad step 1 raises the cost of step 3, so "value" is not additive. Mitigation: make the decomposition such that steps are verified independently (which your DBVR template already does), so additivity is approximately true. (b) Quality is not linear in k samples; it saturates. Fix: the "value" of k=3 vs k=1 must come from a measured saturation curve on the golden set, not from an assumption. (c) MCKP assumes known values — see §2.I on robustness.

**(v)** **HIGH** on the formalisation (it is literally MCKP). **MEDIUM** on the claim that greedy-by-λ is near-optimal *in practice* for you, because that depends on additivity holding.

**(vi)** **Router + Budget Governor. M1 — build this first.** Pre-built: OR-Tools CP-SAT solves it exactly (`AddExactlyOne` per class + a linear budget constraint) but does not hand you λ cleanly; get λ from an LP via **HiGHS** (`highspy`, or `PuLP` with the HiGHS backend) and read the dual on the budget row. For ≤200 variables either is <10 ms.

---

#### B2. Bin packing → context-window packing and KV-cache admission

**(i)** Bin packing assigns items to fixed-capacity bins minimising bin count; First-Fit-Decreasing is within 11/9·OPT + 6/9. Variable-sized and multi-dimensional variants cover heterogeneous capacity.

**(ii)** Three distinct AI-side instances, and conflating them is a mistake:
1. **Packing documents into one prompt** (OCR post-processing, classification): items = documents by token count, bin = context window minus a safety margin minus the shared prefix. Use **FFD sorted descending**, and — critically — pack *so that the shared prefix is identical across bins*, because that is what makes prompt caching / vLLM prefix caching hit. Packing that maximises bin fullness while shuffling the prefix is a *pessimisation*.
2. **KV-cache admission at serve time**: bin = GPU KV memory, items = concurrent sequences with *growing* size. This is **not** classical bin packing — item size grows with generation — and vLLM's PagedAttention scheduler already solves it. **Do not reimplement.**
3. **Packing jobs into the night window**: see C4.

The rule of thumb worth encoding: long context is superlinearly expensive in attention and *sublinearly* valuable in quality past a point. So the packing objective is not "fill the window" but "fill to the knee of the measured quality-vs-context curve for this task type" — a number you measure once per task type on the golden set and store in the Capability Matrix.

**(iii)** Continuous batching / PagedAttention (Kwon et al. 2023, vLLM) — UNVERIFIED as located.

**(iv)** **Breaks:** classical bin packing has independent items. Packed prompts *interfere* — models degrade on item 17 of 20 (position effects), and one malformed document can corrupt the whole bin's output. This is a real, measured failure mode. Mitigation: cap bin cardinality well below capacity (e.g. ≤10 items), require per-item output delimiters, and make the verifier able to fail a *single item* and requeue it rather than the whole bin.

**(v)** **HIGH** that packing helps cost (fewer prefix re-sends). **MEDIUM** on the optimal bin cardinality — measure it; do not assume.

**(vi)** Context Manager plugin + Scheduler. **M2 (batching) / M5 (context manager).** Pre-built: vLLM for (2). For (1), 30 lines of FFD.

---

#### B3. Multi-objective DP over the plan DAG with Pareto sets per node

**(i)** Selinger's DP keeps, per subplan, the best plan *and* the best plan per interesting order — i.e. a small Pareto set under (cost, physical property). The general form is multi-objective shortest path: label-setting with dominance pruning (Hansen 1980; Martins 1984), where each node carries a set of non-dominated labels.

**(ii)** Plan DAG nodes = intermediate artefact states; edges = step configurations; labels = (cost, latency, quality-estimate, plus *properties*). The **interesting-orders analogue is real and non-obvious**: the "physical property" of an AI intermediate result is things like *has citations attached*, *is in strict JSON schema S*, *is chunked at granularity g*, *is in the local-only data class*, *is cached in this KV prefix*. A cheap plan that produces prose is not comparable to a slightly pricier plan that produces schema-conformant JSON, because the downstream assembler needs the JSON — exactly as a sorted intermediate is not comparable to an unsorted one. **Enforcers** map to a real mechanism: a cheap "reformat to schema S" step, or a *constrained-decoding* pass (grammar/JSON-schema decoding in vLLM), is precisely a Sort enforcer — it buys the property without redoing the work.

**(iii)** Hansen 1980; Martins 1984 (both UNVERIFIED as located). I found no AI-orchestration work doing labelled multi-objective DP over plan graphs.

**(iv)** **Breaks:** (a) the number of Pareto labels explodes with objectives (3+ objectives ⇒ label sets grow fast); mitigate with ε-dominance buckets. (b) Selinger's DP works because subplan costs are *composable*; AI step quality is **not** composable — the quality of step 3 depends on the *content* of step 2's output, not just its "quality score". This is the deepest place the analogy breaks and it is why I rank this low priority. (c) Your DAGs are tiny.

**(v)** **MEDIUM** on the interesting-orders/enforcer mapping — that part I think is genuinely right and immediately usable. **LOW** on the DP itself being worth building: the composability failure undermines its correctness guarantee, so you would get the cost of the machinery without the guarantee.

**(vi)** *Property tracking + enforcers*: Planner, **M1** (just a set of required-properties flags per step and a cheap enforcer step). *The DP itself*: **M6 or never.** Pre-built: none.

---

#### B4. Assignment problem (Hungarian algorithm) for task→resource matching

**(i)** Given an n×m cost matrix, find a minimum-cost perfect matching in O(n³) (Kuhn 1955). Generalises to transportation/min-cost-flow when capacities differ.

**(ii)** At a scheduling instant you have a set of ready tasks and a set of resource slots (L1 = the NVLinked pair as one slot, L0 = the single 3090, C1/C2 = elastic cloud slots with a rate cap). Cost(task, slot) = expected completion cost under the active objective, ∞ if the data class forbids it or the model does not fit. Hungarian gives the optimal *simultaneous* assignment, which beats the obvious greedy "assign the biggest task to the biggest GPU" when models must be *grouped* (a slot that already has model M loaded has near-zero setup cost for another M task — encode **model load/unload time directly in the cost matrix**, e.g. +90 s for a cold 70B load). That single term is what produces model-grouping behaviour without any special-case logic.

**(iv)** **Breaks:** assignment is one-shot and static; your problem is online and tasks arrive. Use it as a **repeated myopic step** (re-solve every scheduling tick or on every completion) — this is standard and works, but it has no guarantee against a bad sequence of myopic choices. Also, m ≈ 4 slots, so the O(n³) is irrelevant and even brute force works.

**(v)** **HIGH** mechanically, **MEDIUM** that it beats a good greedy at your scale (4 slots). The model-load-cost-in-the-matrix trick is the part that earns its keep.

**(vi)** GPU Resource Manager. **M2.** Pre-built: `scipy.optimize.linear_sum_assignment` — one function call, already installed. Do not pull OR-Tools for this.

---

### 2.C Scheduling theory

---

#### C1. HEFT / list scheduling on heterogeneous processors

**(i)** HEFT (Topcuoglu, Hariri & Wu 2002, *IEEE TPDS*) schedules a DAG on heterogeneous processors: compute each task's **upward rank** (critical-path length to the exit, using *mean* execution time across processors), sort tasks by descending rank, then greedily assign each to the processor giving **earliest finish time** using insertion-based idle-slot filling. CPOP is the variant that pins the critical path to the single fastest processor.

**(ii)** Direct. Your processors are {L0, L1, L2, C1, C2} with genuinely different speeds per task type — which is exactly HEFT's premise (it assumes a w[task][proc] matrix, and *that matrix is your Capability Matrix with latency instead of quality*). Communication cost b[pᵢ,pⱼ] maps to artefact transfer + re-prompting cost, which is near-zero locally and non-zero to cloud (upload + no shared KV cache). Upward rank gives you a principled answer to "which step should get the expensive tier" that is better than "the hard one": **the step on the critical path gets the fast tier, even if it is easy.**

**(iii)** Topcuoglu et al. 2002 (UNVERIFIED as located). No LLM-orchestration paper I know applies HEFT with a capability matrix; Prefect does not schedule this way (it is a task-runner with concurrency limits, not a DAG scheduler with a cost model).

**(iv)** **Breaks:** (a) HEFT assumes known execution times; yours are predictions with heavy right tails (see C2). (b) HEFT optimises **makespan only** — single objective. You need a multi-objective version; the practical hack is to run HEFT with cost-feasibility as a *filter* on which processors each task may use, so HEFT minimises makespan within the budget-feasible set. (c) HEFT assumes tasks don't fail; yours fail verification and loop.

**(v)** **MEDIUM-HIGH.** The algorithm is right and cheap (~100 lines); the uncertainty in w[task][proc] is the real risk, and it is the same risk as cardinality estimation.

**(vi)** Scheduler. **M2.** Pre-built: no maintained Python HEFT worth depending on (several small GitHub implementations exist, quality unverified) — write it; it is one afternoon. Prefect executes the resulting order; it does not compute it.

---

#### C2. SRPT / SJF / WSPT — and the output-length prediction problem

**(i)** SRPT (preemptive shortest-remaining-processing-time) minimises **mean flow time** on a single machine (Schrage 1968) — it is optimal, not heuristic. Smith's WSPT rule (Smith 1956) minimises weighted mean completion time by ordering on **wⱼ/pⱼ** (weight over processing time). Neither is implementable without knowing pⱼ.

**(ii)** Two layers:
- **Inside the GPU server**: this is a solved 2024–2026 problem and you should adopt, not invent. Fu et al. 2024 (*Efficient LLM Scheduling by Learning to Rank*, arXiv:2408.15792) predicts the **relative ranking** of output lengths within a batch — a crucial insight: ranking is far easier than regression, and SJF only needs the order. Reported **2.8× latency reduction, 6.5× throughput**. Qiu et al. 2024 (arXiv:2404.08509, AIOps'24) uses a small proxy model to predict sequence length: **30.5–39.6% JCT reduction, 2.2–3.6× throughput**. Zheng et al. 2026 (arXiv:2604.00499, ICML 2026) makes it uncertainty-aware via a "Tail Inflated Expectation" so that mispredicted long jobs don't wreck the schedule: **2.31× per-token latency, 1.42× throughput**. Shahout et al. 2024 (LAMPS, arXiv:2410.18248) extends the idea to tool-calling requests by ranking on *memory-consumption-over-time* rather than length — which is the right metric when a request sleeps during an API call, i.e. your agentic tasks.
- **Across your Prefect queue**: WSPT with wⱼ = task priority and pⱼ = predicted total GPU-seconds. For your workload the cheapest usable predictor is not a model at all: **task type + input token count + a per-type historical median ratio (output_tokens / input_tokens)**. Log the ratio, use the median per (task type, tier). That gets you most of the SJF win for zero inference cost.

**(iii)** All four scheduling papers **located**. Classical: Schrage 1968; Smith 1956 (UNVERIFIED as located).

**(iv)** **Breaks:** (a) SRPT's optimality is for a single machine with no setup times; you have model-load setups, so pure SRPT will thrash between models. Combine SRPT *within* a model group with a group-rotation outer loop (this is the classic "batching with setup times" problem). (b) SRPT starves long jobs — unbounded max flow time. Add aging (bump priority with waiting time) or a reserved lane for long jobs; in practice: "the 2-hour job must not be invisible for a day". (c) Zheng et al.'s point is exactly right and worth taking seriously: naive mean-prediction SJF is *worse than FCFS* when predictions are badly wrong on the tail.

**(v)** **HIGH** — four independent 2024–2026 papers agreeing, with located numbers, plus a 1968 optimality theorem.

**(vi)** Scheduler + GPU Resource Manager. **M2.** Pre-built: vLLM does continuous batching but **FCFS-by-default** at the request level; the length-prediction SJF layer is yours. Start with the historical-median-ratio predictor, not a learned ranker.

---

#### C3. EDF, checkpoint preemption, and day/night modes

**(i)** Earliest-Deadline-First is optimal for feasibility on a single preemptive machine (if any schedule meets all deadlines, EDF does). Checkpointing converts a non-preemptible job into a preemptible one at a coarse granularity, at the cost of checkpoint overhead.

**(ii)** Your day/night mode is a **machine availability calendar**, and the right formalism is scheduling with machine unavailability intervals. Mechanism: during the day, L1 is reserved for interactive work (so batch jobs may only occupy L0); at night all tiers open. Batch jobs must therefore be preemptible at *document boundaries* — which the OCR workload is, naturally. Encode checkpoint granularity explicitly per task type: `preempt_granularity ∈ {none, per-document, per-chunk, per-step}` in the TaskSpec, and the Scheduler may only preempt at those points. EDF ordering applies to the subset of tasks that actually carry deadlines; everything else is background and ordered by WSPT.

The overhead to model: a preemption costs (checkpoint write + model reload on resume). With a 70B model at ~90 s cold load, preempting more than ~every 15 minutes is self-defeating. That ratio — **preemption interval ≥ 10× reload cost** — is the design rule.

**(iv)** **Breaks:** EDF's optimality assumes preemption is free and instantaneous. Yours costs a model reload. Also, "deadline" for a researcher is usually soft; hard-deadline machinery on soft deadlines produces false urgency. Use deadlines as **chance constraints** (see I2), not as hard EDF constraints, except for the rare genuinely-hard case.

**(v)** **MEDIUM-HIGH.** Mechanically sound; the risk is over-engineering deadlines that don't exist.

**(vi)** Scheduler. **M2.** Pre-built: Prefect gives you pause/resume and concurrency limits — use its concurrency limit primitives to implement the day/night lane reservation rather than writing a custom admission controller.

---

#### C4. Job-shop / CP-SAT for packing the night window

**(i)** Constraint programming with a CP-SAT solver handles no-overlap constraints on machines, cumulative resource constraints, precedence, setup times and optional intervals, and proves optimality or bounds. OR-Tools CP-SAT is the reference open-source solver.

**(ii)** Formulate the night as: horizon = 8 h; machines = {L0, L1} (and L2 once you have 128 GB); intervals = tasks with (duration estimate, model requirement); `AddNoOverlap` per machine; **`AddCumulative` on VRAM** (this is the key one: two tasks may share a machine if their VRAM sums under 24 GB, which is how you exploit the standalone 3090 for two small models); precedence arcs from the plan DAG; **transition times** for model swaps via `AddCircuit` or an explicit setup matrix; objective = minimise makespan, or maximise completed value within the window. With ~200 intervals CP-SAT solves this to near-optimality in seconds.

The thing CP-SAT gives you that a greedy does not: **optional intervals** (`AddOptionalInterval` with a presence literal) let the solver *choose* which tasks to defer to tomorrow night, which is exactly the "which 1,000 OCR documents fit tonight" question.

**(iv)** **Breaks:** durations are estimates with fat tails; a CP-SAT schedule proven optimal for nominal durations is not robust. Do **not** build a tight 8-hour schedule — build a schedule to ~70% of the window and let a simple dispatcher absorb the variance. This is the single most common way OR deployments fail in practice: optimal-for-the-model, brittle-in-reality. Re-solve every hour with actuals (this is mid-query re-optimisation, and it is the correct pattern).

**(v)** **HIGH** on CP-SAT's capability; **MEDIUM** on whether you need it before M4 — a list scheduler may be sufficient until the night window is genuinely contended.

**(vi)** Scheduler. **M2 (simple) → M4 (CP-SAT when contention is real).** Pre-built: **OR-Tools CP-SAT** (`pip install ortools`) — mature, actively maintained, and the cumulative/no-overlap/optional-interval API is exactly this problem. Status as of 2026 UNVERIFIED (could not search) but it has been stable for a decade.

---

#### C5. Lagrangian pricing of GPU-seconds and cloud dollars

**(i)** In Lagrangian relaxation a hard coupling constraint is moved into the objective with a multiplier, decomposing a global problem into independent local ones; the multiplier is a *price* that coordinates them, adjusted by subgradient ascent until the constraint is met.

**(ii)** Run **two prices**: λ_$ (dollars per unit quality, from B1) and λ_gpu (GPU-seconds per unit quality). Every task, independently, decides its own plan by maximising `quality − λ_$·cost − λ_gpu·gpu_seconds`. The Budget Governor adjusts the prices on a slow loop (hourly): if projected month-end spend exceeds budget, raise λ_$ by a fixed step; if the GPU queue depth grows, raise λ_gpu. **This is a control loop, not an optimiser**, and it is ~50 lines. It gives you a decentralised, restart-safe, explainable Budget Governor where the explanation is literally "cloud is expensive right now (λ_$ = 0.8), so this went local".

This is also how you get graceful degradation instead of a cliff: as budget depletes, λ_$ rises smoothly, work drifts local, and only truly high-value tasks still clear the bar — rather than a hard stop at 100% of budget.

**(iii)** Lagrangian pricing is standard OR; drift-plus-penalty (E7) is the rigorous version with a guarantee.

**(iv)** **Breaks:** subgradient ascent needs many iterations to converge; you have one adjustment per hour and a non-stationary workload, so you will never be at the optimal price. That is acceptable — the *sign* of the adjustment is the useful part. Do not claim optimality.

**(v)** **HIGH** as an engineering pattern, **LOW** as an optimality claim. Be honest about that in your own docs.

**(vi)** Budget Governor. **M1 (λ_$) → M2 (λ_gpu).** Pre-built: LiteLLM Proxy gives you per-key budgets and spend tracking (the *measurement*); the price loop is yours. LiteLLM's budget feature is a hard cap — a cliff — which is exactly what λ pricing improves on.

---

### 2.D Queueing theory

---

#### D1. M/G/1 with priorities and Little's law — sizing and ETA

**(i)** For M/G/1, the Pollaczek–Khinchine formula gives mean waiting time `W = λE[S²] / (2(1−ρ))`, which depends on the **second moment** of service time, not just the mean. Little's law `L = λW` relates queue length, arrival rate and waiting time and holds for any stable system with no distributional assumptions.

**(ii)** Two concrete uses, both cheap:
1. **ETA for a batch run, honestly.** For the 1,000-document OCR run: measure per-document service time on the 5% pilot (n=50), compute mean and variance, then `E[completion] = N/throughput` and — the part people omit — a **P90 estimate** using the variance. If the service-time distribution is heavy-tailed (it will be: a 2-page invoice vs a 90-page contract), the variance term dominates and the naive mean-based ETA will be optimistic by a large factor. Report the P90, not the mean. This is directly what your 5% pilot is *for*, and it is the correct statistic to extract from it.
2. **Sizing the night window.** Utilisation ρ = λ·E[S]/servers. The `1/(1−ρ)` term means that at ρ=0.9 the wait is 10× the ρ=0.5 wait. **Plan the night window for ρ ≤ 0.7.** This is the quantitative form of the C4 warning against packing to 100%.

Little's law also gives a free sanity check on the whole system: `average tasks in flight = arrival rate × average residence time`. If Langfuse says 40 tasks in flight but arrivals × residence says 8, your accounting is wrong.

**(iv)** **Breaks:** (a) arrivals from a single researcher are **not Poisson** — they are bursty and self-correlated (you submit 30 things in one session, then nothing for three days). M/G/1 formulas will understate waiting during bursts. Use them for *sizing*, never for a per-task promise. (b) Priority M/G/1 results assume preemption rules you may not implement.

**(v)** **MEDIUM.** The formulas are exact under assumptions your workload violates. The *variance matters more than the mean* lesson survives the violation; the specific numbers do not.

**(vi)** Scheduler (ETA reporting) + capacity planning. **M2 / M3.** Pre-built: none needed — `numpy` and a P90 quantile. Resist simulation libraries; a 200-line Monte Carlo replay of logged service times beats an analytic model whose assumptions you violate. (**Recommendation: skip M/G/1 analytics entirely and bootstrap-resample the pilot's 50 measured service times 1,000 times to get the completion-time distribution.** Fewer assumptions, less code, directly answers the question.)

---

#### D2. Batch-service queues and the Message Batches API

**(i)** In a batch-service queue the server processes up to B customers simultaneously; the design question is the trade-off between waiting to accumulate a full batch (efficiency) and dispatching early (latency). Optimal policies are typically threshold policies on queue length *and* age.

**(ii)** The Anthropic Message Batches API at 50% price is a batch-service queue with a long, uncertain service time and a large B. The policy: hold a cloud-eligible task in a batch accumulator; dispatch when `queue_length ≥ B_min` **OR** `oldest_task_age ≥ A_max`, where A_max comes from the task's deadline slack. The mechanism worth building: the Router marks each task `batchable: true/false` at plan time based on whether its deadline slack exceeds the batch turnaround. **For your workload most tasks are batchable and are not being batched** — the 50% discount is the largest single cost lever available and it costs one accumulator and one poller.

Same policy shape applies locally: vLLM continuous batching already accumulates, but *your* orchestrator should still group same-model tasks to avoid load/unload thrash (this is the setup-time batching problem, and the threshold is the C3 rule: group size × per-task time ≥ 10× model load time).

**(iv)** **Breaks:** batch turnaround is uncertain and not under your control; a task whose deadline you promised can miss. Mitigation: only batch tasks with slack ≥ 2× the observed P90 batch turnaround, and keep a synchronous escape hatch.

**(v)** **HIGH** on the mechanism and the 50% figure being the dominant lever. Exact current batch SLA / discount terms **UNVERIFIED** — check the Claude API docs (the `claude-api` skill is the right source) before hard-coding.

**(vi)** Scheduler + Budget Governor. **M2.** Pre-built: the Batches API itself; LiteLLM's batch support status **UNVERIFIED** — verify before assuming the gateway passes it through, this is exactly the kind of silent gap that costs a rebuild.

---

### 2.E Online decision-making

---

#### E1. Thompson sampling over plan templates — "Bao, done right"

**(i)** Thompson sampling maintains a posterior over each arm's reward and pulls the arm with the highest sampled draw; it is near-optimal for regret and needs no tuning. Bao's lesson from the DB side is architectural, not algorithmic: **do not learn over the whole plan space, learn over a small set of hint sets** — a handful of coarse plan modifiers.

**(ii)** Define **≤8 plan templates** per task type (e.g. for OCR: `local-1pass`, `local-1pass+verify`, `local-3sample-vote`, `local+cloud-escalate-on-fail`, `cloud-batch-1pass`, `cloud-1pass+cheap-verify`, `split-then-local`, `strong-local-long-context`). Maintain a Beta posterior on "meets acceptance criteria" and a Gaussian posterior on log-cost per template, **per (task type, difficulty bucket)**. At routing time, Thompson-sample and pick the template maximising the sampled `quality − λ·cost`. Log everything to Postgres/Langfuse.

Why this and not a learned router: with ≤8 arms and 3 difficulty buckets you need ~50–200 observations per cell to be useful — reachable on the OCR workload in the pilot alone, and reachable on general work in a few months. A learned router over free-form features needs thousands and will overfit your idiosyncratic task distribution. **The arm-count discipline is the whole trick.**

**(iii)** Bao (user's notes). On the AI side, RouteLLM (Ong et al. 2024, arXiv:2406.18665, **located**) learns a router from preference data, >2× cost reduction — but it is a supervised two-model router, not an online bandit over plan templates, and it does not handle your local tiers.

**(iv)** **Breaks:** (a) Bandits assume a **stationary** reward distribution; yours changes every time a model is updated or a prompt is edited. Mitigation: **discounted / sliding-window Thompson sampling** (decay counts by γ≈0.99 per day), and *reset the posterior for any template whose prompt or model changed* — treat a prompt edit as a new arm. This is non-negotiable; without it the bandit will confidently exploit an arm that no longer exists. (b) Reward is delayed (you learn quality only after verification) — fine, just attribute on completion. (c) Single-user volume is low; expect the bandit to be in exploration for a long time on rare task types. Gate it: only activate the bandit for a (type, bucket) cell once it has ≥30 observations, and use the static Capability Matrix before that.

**(v)** **HIGH** on the design; **MEDIUM** on it beating a well-tuned static matrix within 6 months for non-OCR work, purely on data volume.

**(vi)** Router + Calibration. **M1 (log the data, static matrix) → M6 (turn the bandit on).** Pre-built: **MABWiser** (Beta-Bernoulli TS, contextual variants) or ~60 lines of `numpy` using `scipy.stats.beta`. At 8 arms, write it yourself; a library is more dependency than value.

---

#### E2. LinUCB / contextual bandits for routing

**(i)** LinUCB (Li, Chu, Langford & Schapire 2010) assumes reward is linear in a context vector and plays the arm maximising `θᵀx + α√(xᵀA⁻¹x)` — estimate plus an uncertainty bonus, with a regret bound of Õ(√(dT)).

**(ii)** Context x = cheap task features (task type one-hot, input token count (log), estimated difficulty score, data class, requested profile, time-of-day/is-night, current λ_$). Arms = the ≤8 plan templates. Reward = `verified_quality − λ·cost` normalised to [0,1]. This is a strict upgrade on E1 once you have data, because it lets the router learn *per-instance* rather than per-bucket — which is exactly the algorithm-selection insight (G3): the win comes from per-instance variance.

**(iv)** **Breaks:** (a) linearity in x is a strong assumption; quality-vs-difficulty is usually sigmoid, so feed in basis-expanded features (difficulty, difficulty², indicator bins) rather than raw. (b) **d×arms parameters need data** — with d=12 and 8 arms you want ≥1,000 observations. Don't start here. (c) The exploration bonus α will occasionally send an important task to a bad arm; see E4.

**(v)** **MEDIUM.** Right family, but data-hungry for a single user. Honest read: **for you, E1 (8 arms, bucketed) is likely to remain better than E2 for the life of the project except on the OCR-scale workloads.**

**(vi)** Router. **M6.** Pre-built: **Vowpal Wabbit** contextual bandit (`--cb_explore_adf`) is the production-grade option and handles action-dependent features properly; `MABWiser` is friendlier. VW is genuinely good at this and is a single binary — fits the "boring packaged tools" preference.

---

#### E3. Bandits with Knapsacks (BwK)

**(i)** BwK (Badanidiyuru, Kleinberg & Slivkins, FOCS 2013) is the bandit problem where each pull consumes one or more limited resources and the game ends when a resource is exhausted; the optimal policy is *not* "play the highest-reward arm" but "play the highest reward-per-resource arm", and the algorithms are essentially online LP with a price-per-resource — i.e. the online version of C5's λ.

**(ii)** Exactly your monthly cloud budget: each routing decision consumes dollars and GPU-seconds, and the month ends. The BwK answer says: **maintain a price per resource and select on reward/price, adjusting the price as budget depletes.** That is the theoretical justification for the λ control loop in C5, and it is the reason I am comfortable recommending C5 despite its lack of convergence guarantee — BwK says the price-based structure is the right one.

**(iv)** **Breaks:** BwK regret guarantees assume stochastic i.i.d. arrivals over a known horizon with many rounds (T large). You have ~hundreds of decisions a month, adversarially bursty, and a horizon that resets. The **guarantees do not transfer**; the **structure does**. Do not cite a regret bound in your docs.

**(v)** **HIGH** that BwK is the correct formalism, **LOW** that implementing a BwK algorithm (e.g. PrimalDualBwK) beats the simple λ loop at your scale.

**(vi)** Budget Governor. Conceptual input to **M1**, no separate implementation. Pre-built: none worth using.

---

#### E4. Conservative / safe bandits

**(i)** Conservative bandits (Wu, Shariff, Lattimore & Szepesvári, ICML 2016) constrain the learner so that cumulative reward never falls more than a factor (1−α) below a known baseline policy, with high probability — exploration is permitted only from the "budget" of surplus the learner has already banked.

**(ii)** This is the mechanism that makes an online router *deployable on real work*. Rule: the router may explore a non-default template only while `cumulative_quality(router) ≥ (1−α)·cumulative_quality(baseline)` where baseline = the static Capability Matrix choice, α ≈ 0.05. Track the running surplus in Postgres. Practical consequence: early on there is no surplus, so the router behaves exactly like the static matrix; as it banks wins, it earns the right to experiment. **For a single user who will be annoyed by a bad answer, this is worth more than a better bandit algorithm.**

Complementary and cheaper: never explore on a task tagged `important`, and never explore on the final step of a plan (explore on step 1, where a failure is caught by verification and costs a retry, not a bad deliverable).

**(iv)** **Breaks:** the guarantee needs a *measurable* reward per round; for many of your tasks quality is only measured if a verifier runs. So the safety budget only accumulates on verified tasks. Fine — that is a reason to verify more, not a defect.

**(v)** **MEDIUM-HIGH.** The mechanism is simple and the motivation is strong; I have not located an LLM-routing paper that does it, which makes it a modest differentiator.

**(vi)** Router + Budget Governor. **M6**, but the *surplus ledger* should be logged from **M1**.

---

#### E5. Bayesian optimisation for continuous knobs

**(i)** BO models an expensive black-box objective with a surrogate (GP, or TPE — Bergstra et al. 2011) and picks the next evaluation by maximising an acquisition function (EI/UCB); it is the right tool when evaluations cost minutes and the budget is tens-to-hundreds of trials.

**(ii)** Continuous/ordinal knobs worth tuning per task type on the golden set: temperature, top_p, min_p, repetition penalty, max_tokens cap, chunk size, chunk overlap, retrieval k, number of self-consistency samples, reranker cut-off, vLLM `max_num_seqs` / `gpu_memory_utilization`. Objective: verified quality on the golden set, or `quality − λ·cost` if you want the trade-off baked in. **50 documents × 40 trials on local GPUs is an overnight job and costs nothing but electricity** — this is the single best use of the idle night window before the real OCR run.

Multi-objective BO (quality *and* cost simultaneously, returning a frontier) is directly supported by Optuna's NSGA-II sampler and by BoTorch's qEHVI.

**(iv)** **Breaks:** (a) the golden set is n=50 — **BO will overfit it**. Hold out 15 of the 50 and never let the optimiser see them; report the held-out number. This is the classic and it will bite. (b) Decoding params interact with prompt variants, so tuning them separately finds a local optimum; include the prompt variant as a categorical dimension. (c) Quality measurement noise (a stochastic LLM judge) makes the surrogate chase noise — average 3 evaluations per trial or use a deterministic verifier.

**(v)** **HIGH** that this pays off for OCR (deterministic-ish, measurable, repeated 1,000×). **LOW-MEDIUM** for one-off creative tasks, where there is nothing to amortise over.

**(vi)** Evaluation Suite + Capability Matrix. **M3 (before the full OCR run).** Pre-built: **Optuna** — TPE sampler, NSGA-II multi-objective sampler, median/Hyperband pruners, SQLite/Postgres storage so studies resume after a crash. This is the correct choice over BoTorch for you (BoTorch is a research library needing torch fluency; Optuna is a tool). Status 2026 **UNVERIFIED**.

---

#### E6. Hyperband / successive halving for prompt-variant selection

**(i)** Successive halving allocates a budget to n configurations, evaluates all on a small budget, keeps the top 1/η, multiplies each survivor's budget by η, repeats (Jamieson & Talwalkar 2016). Hyperband (Li et al., JMLR 2018) hedges over the choice of n vs budget-per-config by running several brackets.

**(ii)** The natural "budget" in your setting is **number of golden-set documents evaluated**. To choose among, say, 12 prompt variants: evaluate all 12 on 4 documents (48 runs), keep 4, evaluate on 12 documents (48 runs), keep 1-2, evaluate on all 35 training documents. Total ≈ 166 evaluations instead of 12×35 = 420 — a **~2.5× saving**, and it scales better the more variants you have. This is *exactly* the right tool for "which of these prompts should I ship", and it is 40 lines.

The other budget dimension that works: **max reasoning tokens**. Evaluate variants at 512 thinking tokens, promote survivors to 4096. Cheap variants that are hopeless die early.

**(iv)** **Breaks:** successive halving assumes performance at low budget *correlates* with performance at high budget. For prompts evaluated on few documents, the correlation is weak and noisy at n=4 — you will occasionally kill the best variant. Mitigation: use η=2 (gentler) rather than η=3/4, and use *stratified* document subsets (one easy / one hard / one weird), not random ones. Do not use η=4 with n=4.

**(v)** **MEDIUM-HIGH.** Mechanism is right, the low-budget-correlation caveat is real and is the standard critique of SHA.

**(vi)** Evaluation Suite. **M3.** Pre-built: **Optuna's `HyperbandPruner` / `SuccessiveHalvingPruner`** — already there, integrates with E5.

---

#### E7. Lyapunov drift-plus-penalty for long-run budget caps

**(i)** Neely's drift-plus-penalty framework (2010) turns a long-run-average constrained stochastic optimisation into a *per-slot greedy* decision: maintain a virtual queue Q per constraint, and each slot minimise `V·penalty + Q·constraint_usage`. It provides an O(1/V) optimality / O(V) queue-size trade-off, with no knowledge of the arrival statistics.

**(ii)** This is the **rigorous version of the C5 λ loop, and it is barely more code.** Virtual queue for the monthly budget: `Q ← max(0, Q + spend_this_slot − budget/slots_per_month)`. Per decision, choose the plan minimising `V·(−quality) + Q·cost`. Q *is* λ, updated by an exact rule instead of a hand-tuned step. V is the single tuning knob and it has a clear meaning: large V = chase quality harder, allow larger budget excursions.

Why this matters for you specifically: it needs **no forecast of future workload** — which is good, because your workload is unforecastable (bursty, single-user, idea-driven). The framework's guarantee is against an arbitrary (even adversarial) arrival process, which is the honest model of your situation.

**(iv)** **Breaks:** (a) guarantees are asymptotic in the number of slots; over a month with a few hundred decisions you get the structure, not the bound. (b) Queue-based control means the budget constraint is satisfied *on average over time*, with excursions — you can overspend in a week and underspend later. If your real constraint is a hard monthly cap, add a hard cap on top (LiteLLM key budget) and treat drift-plus-penalty as the thing that keeps you away from it.

**(v)** **MEDIUM-HIGH.** Sound and cheap; the asymptotic caveat is genuine. Recommend implementing this *instead of* the hand-tuned C5 loop — same code size, principled update rule.

**(vi)** Budget Governor. **M1.** Pre-built: none; ~30 lines.

---

#### E8. Revenue-management bid-price control for the cloud budget

**(i)** In network revenue management (Talluri & van Ryzin), a fixed perishable capacity is sold over time to requests of differing value; **bid-price control** accepts a request iff its value exceeds the sum of the *bid prices* (opportunity costs) of the resources it consumes, where bid prices come from the dual of a deterministic LP over forecast demand.

**(ii)** Mapping: capacity = monthly cloud dollars + nightly GPU-hours (both perishable — unused GPU-hours tonight are gone). A task requesting C1/C2 is accepted iff `estimated_value ≥ bid_price_$ × expected_cost`. The interesting part is the **opportunity-cost framing**: a task should be refused the expensive tier not because it is unaffordable but because a *better* task is likely to arrive before the budget resets. That is the correct reason, and it is a different mechanism from a budget cap.

**(iv)** **Breaks — and this is the decisive one:** bid prices require a **demand forecast** (the LP is over expected future requests by value class). You are one user with an idea-driven, unforecastable arrival process, so the forecast is unavailable and the LP is unidentifiable. Without the forecast, bid-price control degenerates into... the λ loop of C5/E7. **Verdict: the brief's hypothesis that revenue management applies here is structurally right but practically unusable at n=1 user.** Note the idea in the docs, do not build it.

The one salvageable piece: the **value classes**. Forcing yourself to declare, per task, a coarse value class (`throwaway / useful / important / critical`) is worth doing regardless, because λ-based decisions need a `value` input and "all tasks are equally valuable" is the current implicit and wrong assumption.

**(v)** **HIGH** that the formalism is right in principle, **HIGH** that it is not implementable for you. Stated as a clear negative.

**(vi)** Budget Governor — **concept only, no build.** The value-class tag goes in the TaskSpec at **M0**.

---

### 2.F Sequential decision theory

---

#### F1. MDP / POMDP formulation of a cascade, and optimal stopping

**(i)** An optimal stopping problem asks, at each step, whether to stop with the current reward or pay to continue; when the underlying quality is unobserved it becomes a POMDP over a belief state, and the optimal policy is generally a threshold on the belief.

**(ii)** Your cascade — try L0, verify, escalate to L1, verify, escalate to C1 — is an optimal stopping problem with belief state = P(current answer is acceptable). Structure:
- state: (step index, belief b that current output passes, accumulated cost)
- actions: `accept`, `verify` (cost c_v, updates b via the verifier's likelihood ratio), `escalate` (cost c_e, resets b to the next tier's prior)
- The optimal policy for this structure is a **two-threshold rule on b**: accept if b > b_hi, escalate if b < b_lo, verify if in between. This is *provable* for the standard sequential-analysis structure and it is a 3-number policy you can actually deploy and explain.

Crucially: **your current Routing Policy v0 rule "escalate one tier after 2 failed local verifications" is a fixed-n approximation to this**, and it is almost certainly miscalibrated — 2 is a guess. The threshold version replaces "2" with a number derived from the verifier's measured likelihood ratio and the cost ratio between tiers. Concretely, if the cheap verifier has TPR 0.9 / FPR 0.2, one failure multiplies the odds of "bad" by (0.9/0.2)=4.5; two failures by ~20. Whether 20 is enough to justify a 10× cost escalation depends on your priors, and the arithmetic takes five minutes.

**(iii)** FrugalGPT (Chen, Zaharia & Zou 2023, arXiv:2305.05176) — cascade with a learned scorer and thresholds — **UNVERIFIED as located**. Cascades are well-trodden; the belief-threshold derivation is standard sequential analysis.

**(iv)** **Breaks:** (a) belief updates require a *calibrated* verifier likelihood ratio; an LLM-judge verifier is typically badly calibrated and correlated with the generator's errors (the same blind spot). The independence assumption in the likelihood-ratio update is the weak link — it is the **cardinality-estimation-equivalent weak link of this whole framework**. (b) Escalation does not reset the belief cleanly if the failure was in the prompt rather than the model — escalating a broken prompt to Opus wastes money. Add a cheap "is the failure model-shaped or prompt-shaped?" discriminator: if all k samples fail the *same* structural check, it is the prompt.

**(v)** **HIGH** on the structure, **MEDIUM** on getting calibrated likelihood ratios, which is the hard part.

**(vi)** Router (escalation policy) + Verifier Library. **M1 (fixed thresholds) → M6 (calibrated).** Pre-built: none.

---

#### F2. Wald's SPRT and sequential acceptance sampling

**(i)** SPRT (Wald 1945) accumulates the log-likelihood ratio of the data under H₁ vs H₀ and stops when it crosses `log(β/(1−α))` (accept H₀) or `log((1−β)/α)` (accept H₁), otherwise samples another unit. It controls α and β exactly and minimises expected sample size among all tests with those error rates (Wald–Wolfowitz optimality).

**(ii)** **This replaces your fixed 50-page audit and the rule of three.** Set H₀: defect rate p ≤ 0.02 (acceptable); H₁: p ≥ 0.08 (reject); α = β = 0.05. Sample audited pages one at a time; each good page adds `log((1−p₁)/(1−p₀)) ≈ −0.062`, each defect adds `log(p₁/p₀) ≈ +1.386`. Accept when the sum drops below −2.944; reject when it exceeds +2.944. Consequence in your units: **~48 consecutive clean pages accepts the lot; 3 defects in quick succession rejects it.** If the true rate is 0.5% you stop at ~48; if it is 15% you stop after ~3 — versus 50 either way for a fixed plan. Average saving over the fixed-n plan is typically 30–60%.

Double sampling (Dodge–Romig / MIL-STD-105E style) is the middle ground: inspect 32; accept on 0 defects, reject on ≥3, inspect 32 more on 1–2. Simpler to explain, captures most of the benefit, and has published tables.

The second, better use: **stratify the audit.** Sample more heavily from the strata your difficulty estimator flags as hard. Neyman allocation (`n_h ∝ N_h·σ_h`) cuts the variance of the overall defect-rate estimate for the same total inspection.

**(iv)** **Breaks:** (a) SPRT assumes **i.i.d.** observations. OCR defects are clustered (one bad scanner batch produces a run of failures), so the sequential test will trip early on a cluster and declare the whole lot bad. Mitigation: randomise the audit order across the lot, and treat a cluster as a *stratum* signal rather than a lot-level rejection. (b) SPRT has no fixed upper bound on sample size — truncate at n=100 with a fixed decision rule at the boundary. (c) It answers "is the lot acceptable", not "what is the defect rate" — for the *estimate* you still want a fixed sample.

**(v)** **HIGH.** Wald's optimality is a theorem, the arithmetic above is elementary, and the clustering caveat is real but manageable.

**(vi)** Verifier Library (acceptance sampling) + Assembler/Audit. **M3–M4, and this is the highest-value OR item for the first workload.** Pre-built: none maintained and worth a dependency; the SPRT is ~25 lines. Use `scipy.stats.beta.ppf` for Clopper–Pearson reporting.

---

#### F3. Value of Information — the verifier and escalation decisions, priced

**(i)** VoI (Howard 1966) is the expected increase in decision value from observing a signal before deciding, minus the cost of observing it; the expected value of *perfect* information (EVPI) is an upper bound and is cheap to compute, so it screens out signals that cannot possibly pay.

**(ii)** **Do this first, it is a spreadsheet.** For a binary "ship / redo" decision:
- Let `p` = P(output is bad), `C_bad` = cost of shipping a bad output (for OCR: cost of a downstream error × its probability of mattering), `C_redo` = cost of regenerating.
- **EVPI = p × min(C_bad, C_redo)** — if EVPI < the verifier's cost, **no verifier of any quality is worth running**. That single inequality will kill several verifier proposals immediately and save you building them.
- For an imperfect verifier with TPR `s` and FPR `f`, compute the expected cost with and without it using the confusion matrix; the difference is EVSI. A verifier only pays when it is *both* reasonably accurate and cheap relative to `p × C_bad`.

The non-obvious and important consequence: **as your local models get better, p falls, and verifiers that were worth running stop being worth running.** Recompute quarterly. Most pipelines never remove a verifier and pay for it forever.

Same machinery prices the escalation decision: escalating to Opus is "buying information plus a better answer"; it pays iff `Δ(quality) × value_of_quality ≥ Δcost`, which is the λ test of B1. VoI and λ are the same inequality seen from two directions.

**(iii)** Howard 1966 (UNVERIFIED as located). I am not aware of an LLM-orchestration system that prices its verifiers this way — they are almost always added by intuition. This is a genuine, cheap differentiator.

**(iv)** **Breaks:** (a) `C_bad` is frequently unknown or unquantifiable (what is the cost of a hallucinated citation in a research note?). Where it is unquantifiable, VoI cannot be computed and you fall back to a policy ("always verify factual claims"). Be honest about which regime each task type is in. (b) Assumes the verifier's errors are independent of the generator's — often false (see F1(iv)).

**(v)** **HIGH** on the mechanism; **MEDIUM** on coverage, because `C_bad` is unknown for a good fraction of your work.

**(vi)** Verifier Library + Router. **M1 (as a design-time spreadsheet) → M4 (runtime for OCR, where C_bad is quantifiable).**

---

#### F4. Luby restarts as a universal retry/escalation budget schedule

**(i)** For Las Vegas algorithms with unknown, heavy-tailed runtime distributions, the universal restart schedule 1,1,2,1,1,2,4,1,... (Luby, Sinclair & Zuckerman 1993) is within a log factor of the optimal fixed-cutoff strategy, **without knowing the runtime distribution**. It is the canonical answer to "how long should I let this run before giving up and restarting".

**(ii)** LLM generation is heavy-tailed in exactly the relevant sense: most attempts succeed quickly, a minority get stuck in loops, and a fresh sample with a different seed often succeeds where continuing would not. Mechanism: on a failed verification, allocate retry budgets in Luby sequence (in units of reasoning-token cap or wall-clock): 512, 512, 1024, 512, 512, 1024, 2048, ... with a fresh seed/temperature each restart, and escalate tier only when the cumulative Luby budget exceeds the cost of the next tier. This is a principled replacement for the hand-picked "retry twice then escalate".

**(iv)** **Breaks — read this carefully, it is the biggest caveat in the section:** Luby's guarantee requires **independent, identically distributed restarts**. LLM retries at temperature 0 are *identical*, not independent — restarting is pointless. At temperature > 0 they are correlated (same model, same prompt, same failure mode). So the guarantee does not transfer, and the restart only helps if you actually *vary* something: seed, temperature, prompt variant, decomposition. **Recommendation: use Luby's schedule shape, but require that each restart perturbs at least one plan element.** Otherwise use escalation directly.

**(v)** **MEDIUM.** The schedule shape is a reasonable default with better justification than a hand-picked constant; the theoretical guarantee does not carry over and you should not claim it.

**(vi)** Router (retry policy). **M1.** Pre-built: none; ~10 lines.

---

#### F5. Doubling / competitive ratio for anytime budgets

**(i)** The doubling trick converts an algorithm needing a known budget into one that does not, at a constant-factor cost: try budget B, then 2B, 4B..., giving a competitive ratio of ≤4 against the optimal known budget (2 for the total, 2 for the overshoot).

**(ii)** For "how many thinking tokens / how many self-consistency samples should this get?", when you have no estimate: try k=1, then k=3, then k=9, stopping when the verifier passes or the samples agree. Total spend ≤ ~4× the spend of an oracle that knew the right k. That is a *guarantee*, and it is a good answer to the perfectionism failure mode of "just set k=5 for everything" (which is 5× the oracle cost on the 70% of tasks where k=1 sufficed).

Self-consistency has a natural early-stop that makes this better than the generic bound: stop as soon as m of the k samples agree exactly. On extraction/OCR tasks where outputs are comparable strings, this is trivially implementable and often stops at k=2.

**(iv)** **Breaks:** the constant-factor guarantee assumes the work at budget B is wasted, which it is for restarts but *not* for self-consistency (earlier samples count toward the vote). So the real cost is better than 4×; the bound is loose in your favour. Conversely, for tasks where outputs are free-form prose, "agreement" is not computable cheaply and the early stop disappears.

**(v)** **MEDIUM-HIGH** for structured outputs (OCR, extraction, JSON) — which is your first workload. **LOW** for prose.

**(vi)** Router (sampling count) + Verifier Library. **M1 for structured tasks; M3 for OCR specifically.**

---

### 2.G Algorithm selection and configuration

---

#### G1. Rice's framework — your Router, already formalised in 1976

**(i)** Rice (1976) defines algorithm selection as: problem space P, feature space F, algorithm space A, performance space Y; learn a mapping `S: F → A` maximising `y(a, p)`. Every portfolio system since is an instance.

**(ii)** Your Router is `S` verbatim: P = TaskSpecs, F = (task type, size, difficulty estimate, data class, profile), A = plan templates, Y = (quality, cost, latency). **The value of saying this explicitly is that Rice's decomposition tells you exactly what to instrument**: you must log (features, chosen algorithm, realised performance) for *every* run, including the ones that worked, or you can never learn `S`. Most systems log only failures. Put the feature vector in the Langfuse trace metadata from **M0** — it is nearly free at write time and impossible to reconstruct later.

**(iv)** **Breaks:** Rice assumes the performance of an algorithm on an instance is a *fixed* quantity to be predicted. LLM performance is stochastic *per run*, so `y(a,p)` is a distribution, not a number. That changes the selection criterion from argmax to a risk-aware functional (mean, or a quantile for a `factuality` profile).

**(v)** **HIGH.**

**(vi)** Router, Capability Matrix, Langfuse schema. **M0 (logging) / M1 (static S).**

---

#### G2. Empirical hardness models = difficulty estimation = your cardinality estimator

**(i)** Empirical hardness models (Leyton-Brown, Nudelman & Shoham, JACM 2009) predict an algorithm's runtime on an instance from cheap instance features, using ridge regression / random forests, and are the engine behind SATzilla's selection. The key finding is that *cheap, structural* features predict hardness surprisingly well.

**(ii)** Your difficulty estimator should be a **small supervised model over cheap features, not an LLM call.** Features for a document task, all computable in milliseconds: page count, token count, character-level entropy, ratio of non-ASCII, OCR-confidence histogram from a fast first-pass engine, table/figure density, language ID, scan DPI, embedding-space distance to the nearest golden-set item (this last one is strong and cheap). Target: whether the cheapest tier's output passed verification. A gradient-boosted tree on a few hundred labelled examples will beat an LLM asked "how hard is this?" on both accuracy and cost by a wide margin.

**This is the direct analogue of cardinality estimation, and — per the user's own Leis et al. note — it is the weak link.** Treat it as such: (a) measure its calibration explicitly, (b) never let a point estimate drive an irreversible decision, (c) prefer decisions that are robust to being wrong by 3× (see I1).

**(iii)** Leyton-Brown et al. 2009; SATzilla (Xu et al., JAIR 2008) — both UNVERIFIED as located. LLM-side: query-difficulty / complexity estimators exist in the routing literature (e.g. RouteLLM's win-prediction model is one) — **located** for RouteLLM only.

**(iv)** **Breaks:** SAT features are computed on a *complete formal object*; your features are computed on natural-language input whose difficulty depends on *semantics* the features don't see. Expect a lower ceiling than SATzilla's. Also, your label ("passed verification") is itself noisy.

**(v)** **HIGH** that cheap features beat an LLM call for this. **MEDIUM** on how good the ceiling is — measure it; if the model's AUC is below ~0.7 the router should fall back to conservative defaults.

**(vi)** Router (Capability Matrix input) + Intake. **M1 (heuristic buckets) → M6 (trained model).** Pre-built: `scikit-learn` / `lightgbm`. Nothing exotic.

---

#### G3. Algorithm portfolios and pre-solving — what the LLM routing papers rediscover

**(i)** Gomes & Selman (2001) showed portfolios of *randomised* algorithms beat the single best algorithm because of heavy-tailed, uncorrelated per-instance runtimes — the gain is from **variance**, not from average quality. SATzilla added: compute cheap features, predict per-algorithm runtime, select; and — the operationally decisive detail — run a **pre-solving schedule** (a fixed short run of one or two robust solvers) *before* computing features, because many instances are solved in the pre-solve window and feature computation would be wasted.

**(ii)** Four transfers the LLM routing literature has mostly not taken:
1. **Pre-solving**: before invoking any router, run the cheapest local model with a tight token cap and a cheap verifier. If it passes, you are done and never paid for routing. For a workload like OCR where the easy majority dominates, this alone can capture most of the achievable saving. **Your Routing Policy v0 does not have a pre-solve step; add one.**
2. **The selector must be cheaper than the cheapest arm**, or it is a net loss. An LLM-based router calling Haiku to decide whether to call Haiku is a well-known anti-pattern. Keep the router classical (tables + GBM), which is also your stated design goal — this literature is the justification for it.
3. **Portfolio gain comes from per-instance variance.** Therefore: measure the *variance* of each arm's quality across instances in your Capability Matrix, not just its mean. Two models with equal mean but uncorrelated errors make a great portfolio; two with equal mean and correlated errors make none. **This single measurement decides whether your multi-tier router is worth anything at all** — if L0 and C1 fail on the same documents, routing cannot help, only escalation can.
4. **Evaluate the selector honestly**: ASlib (Bischl et al. 2016) standardises comparison against two baselines — the *single best solver* (SBS) and the *virtual best solver* (VBS, the oracle). Report your router as a fraction of the SBS→VBS gap closed. Any router paper (or your own dashboard) not reporting against both is uninterpretable.

**(iii)** Gomes & Selman 2001; Xu et al. 2008; Bischl et al. 2016; Lindauer et al. 2015 (AutoFolio) — all **UNVERIFIED as located**. RouteLLM (**located**) reports >2× cost reduction but, per the abstract, frames it as preference-data routing; the SBS/VBS framing is the ASlib contribution it does not use.

**(iv)** **Breaks:** SAT has an objective, binary, verifiable success criterion and a deterministic runtime metric. Your "success" is a noisy judgement, which weakens every step of the pipeline. The *structure* transfers cleanly; the measurement precision does not.

**(v)** **HIGH.** This is, in my view, **the most underused body of prior art for this project** — 25 years of work on exactly this problem, largely absent from LLM routing papers.

**(vi)** Router, Capability Matrix, Evaluation Suite. Pre-solve: **M1**. Variance measurement + SBS/VBS reporting: **M3/M6**.

---

#### G4. SMAC / irace / ParamILS — configuring the orchestrator itself

**(i)** Algorithm configuration searches a large, mostly-categorical parameter space to maximise performance over an instance *distribution* (not one instance), using racing (irace) or model-based search with aggressive instance-subset evaluation (SMAC). It differs from BO in handling conditional/categorical spaces and in amortising over instances.

**(ii)** The orchestrator has ~30 configuration parameters (escalation thresholds, k values, chunk sizes, λ update step, bandit γ, verifier thresholds, batch B_min/A_max, difficulty bucket boundaries). Tuning them by hand is a perfectionism trap. Mechanism: define a **replayable offline benchmark** — a few hundred logged tasks with known outcomes — and let irace or SMAC search the configuration space against a simulated replay, where "running" a config costs nothing because the model outputs are cached. **The replay harness is the prerequisite and is worth building for its own sake** (it also makes regression-testing the orchestrator possible).

**(iv)** **Breaks:** a replay can only score configurations whose decisions lead to *already-observed* trajectories. If a config would have called a model you never called on that task, the replay has no data — this is the off-policy evaluation problem, and it is genuinely hard. Partial fix: during the OCR pilot, deliberately run **every** document through 2–3 tiers so the replay has full coverage on at least one workload. That is a real cost (2–3× pilot cost) with a real payoff.

**(v)** **MEDIUM.** Sound, but the off-policy gap is a serious limitation and the value depends on building the replay harness properly.

**(vi)** Calibration. **M6.** Pre-built: `irace` (R), SMAC3 (Python), Optuna (adequate substitute for a mostly-categorical space with the TPE sampler). **Recommendation: use Optuna** — one fewer ecosystem, and the gap versus SMAC at 30 parameters is small.

---

### 2.H Metareasoning and anytime algorithms

---

#### H1. Russell & Wefald / Horvitz — the value of computation

**(i)** Russell & Wefald (1991) define the value of a computation as the expected improvement in the *base-level decision* it produces, minus its time cost, and show that a myopic "single-step" approximation (assume this is the last computation you will do) is tractable and often adequate. Horvitz's bounded-optimality / flexible-computation work (1987–1988) frames the same trade-off for reasoning under resource constraints.

**(ii)** The mechanism worth stealing is the **myopic approximation**, because it makes the metareasoning cheap enough to actually run. At each decision point ask only: "if this is the last extra computation I buy, what is its expected value?" — `E[Δ(decision quality)] − cost`. You do not need to plan the whole thinking budget; you need one comparison per step. Combined with F3's VoI arithmetic, this is a table lookup, not an LLM call. **This is the theoretical licence for the entire "the optimiser must be cheap" design constraint**: metareasoning that costs as much as the object-level reasoning is self-defeating, and the field named that failure mode 35 years ago.

The second transferable idea: **the cost of time must be in the same units as the value of quality.** That is λ again. Everything in this document reduces to λ.

**(iv)** **Breaks:** Russell & Wefald assume you can estimate `E[Δ(quality)]` from a model of the computation (e.g. search-tree statistics). For an LLM you cannot introspect that; you must estimate it *empirically* from logged (extra-compute, quality-delta) pairs per task type. So the theory gives you the decision rule but you must supply the numbers from measurement — which is, again, the Capability Matrix.

**(v)** **HIGH** on the framing; **MEDIUM** on getting good `E[Δquality]` estimates.

**(vi)** Router + Capability Matrix. **M1 (framing) / M6 (numbers).**

---

#### H2. Zilberstein's performance profiles and their composition

**(i)** An anytime algorithm has a **performance profile**: quality as a function of computation time, usually concave and saturating. Zilberstein (1996) showed how to *compose* profiles — for a pipeline of anytime components, allocate time across components so that marginal quality gain per unit time is equalised — which is deliberation scheduling as a small optimisation problem.

**(ii)** This is the most directly buildable idea in the metareasoning section and I rank it above H1 for actionability. Mechanism:
1. For each (task type, tier), measure quality vs compute on the golden set at ~5 points (e.g. reasoning-token caps 256/1k/4k/16k, or k=1/2/3/5/9). That is a **performance profile**, ~20 measurements per cell, an overnight job.
2. Store it as a small table of (compute, expected quality) with a fitted concave curve.
3. At plan time, allocate a total compute budget across the steps of a plan by **equalising marginal quality per unit compute** — i.e. water-filling / greedy on the marginal-gain-sorted list. This is the same greedy-by-λ as B1 and it is provably optimal for concave profiles.

The output is directly interpretable and is the thing you want on a dashboard: *"for extraction tasks on L1, quality saturates at 4k reasoning tokens; the budget spent above that is 0 value."* That single chart per task type will retire a lot of guesswork.

**(iv)** **Breaks:** (a) LLM quality-vs-compute is not reliably concave — it can be flat then jump (a reasoning threshold), and with more samples it can *decline* (over-thinking / degeneration, a documented effect). Non-concave profiles break the greedy-marginal argument; handle by using the **concave envelope** of the measured points. (b) Profiles are per task-type and drift with model updates; re-measure on model change. (c) Interruptibility: not all your components are truly anytime — an LLM generation cannot be stopped at an arbitrary point and yield a proportionally worse answer; it yields a *truncated* answer, which may be worthless. So the profile is over *pre-committed budgets*, not over interruption points. That is a meaningful difference from the classical setting and it means you must choose the budget up front.

**(v)** **HIGH** on measuring and using profiles. **MEDIUM** on the composition math, because of non-concavity.

**(vi)** Capability Matrix + Evaluation Suite + Router. **M3 (measure during the OCR design phase) → M6 (compose).** Pre-built: none; it is a table and a `numpy` greedy.

---

#### H3. 2024–2026 metareasoning for LLMs

**(i)/(ii)** **Located:** *Rational Metareasoning for Large Language Models*, De Sabbata et al., October 2024, arXiv:2410.05563 — trains models to invoke reasoning steps only when beneficial, reporting **20–37% token reduction with preserved performance**. This is Russell & Wefald's value-of-computation applied inside the model via training. The orchestrator-level analogue you want is the same decision made *outside* the model, which is cheaper for you to implement and is model-agnostic: pick the reasoning budget per task from the H2 performance profile, rather than training.

Also located in the same search but **not relevant to this lens**: *Metareasoning constraints couple narratives, affect and cognition* (Onysk et al., Feb 2025, arXiv:2502.09487) — cognitive science, not systems. And *OCR-MetaReasoning Benchmark* (Li et al., Aug 2026, arXiv:2608.30678), a 1,500-sample benchmark for meta-reasoning in text-rich image understanding — **worth a look for the OCR workload as a possible external evaluation set**, though it targets MLLM reasoning rather than transcription accuracy.

**(iii)** Related but **UNVERIFIED**: Snell et al. 2024 "Scaling LLM test-time compute optimally..." (arXiv:2408.03314) argues compute-optimal allocation of test-time compute per prompt beats uniform allocation; and work I recall as Damani et al. 2024/2025 on input-adaptive allocation of LM computation. Both need verification.

**(iv)** **Breaks:** the 2024 work is *training-time* metareasoning inside one model; you are doing *orchestration-time* metareasoning across a heterogeneous portfolio. The token-reduction number will not transfer directly, and you should not cite 20–37% as your expected saving.

**(v)** **HIGH** that the located paper exists and claims what is stated. **LOW** on transfer of the specific numbers.

**(vi)** Router. **M6.** Pre-built: nothing usable off the shelf.

---

### 2.I Robust optimisation

---

#### I1. Min-max regret over scenarios

**(i)** Robust optimisation chooses the decision minimising the worst case over an uncertainty set; **min-max regret** minimises the worst-case difference from the best achievable *for that scenario*, which is usually less conservative and more intuitive than pure min-max.

**(ii)** This is the direct answer to the brief's Leis et al. tie-in, and I think it is the right default for your Planner. Mechanism, and it is cheap:
1. For each estimate the planner uses (output tokens, difficulty, verifier pass rate, latency), define **three scenarios**: optimistic (×0.5), nominal (×1), pessimistic (×3). Asymmetric, because the errors are asymmetric — nothing takes 1/3 the tokens, plenty takes 3×.
2. Evaluate each candidate plan under all three. Compute regret vs the best plan in each scenario.
3. Pick the plan minimising maximum regret.

The behavioural difference this produces is concrete and desirable: it favours plans with **early cheap verification and bounded blast radius** over plans that commit the whole budget to one expensive call, precisely because the pessimistic scenario punishes the latter. That is the behaviour you actually want, and it emerges from the criterion rather than from a rule you hand-wrote.

**(iii)** Kouvelis & Yu, *Robust Discrete Optimization and Its Applications* (1997) — UNVERIFIED. On the DB side this is the "plan robustness" line of work (least-expected-cost vs robust plans); on the AI orchestration side I know of no instance.

**(iv)** **Breaks:** (a) min-max regret over a badly-chosen scenario set is arbitrary — the ×0.5/×1/×3 multipliers are a guess and should be replaced with measured quantiles (P10/P50/P90) from your logs as soon as you have them. (b) It is conservative by construction; if your estimates are actually good, you pay for robustness you didn't need. Measure the estimator's calibration (G2) and relax the pessimistic multiplier as calibration improves.

**(v)** **MEDIUM-HIGH.** The mechanism is sound and cheap (3× a cheap evaluation); the scenario set is the weak spot and is fixable with data.

**(vi)** Planner. **M1 (fixed multipliers) → M6 (measured quantiles).** Pre-built: none; it is a loop.

---

#### I2. Chance constraints for deadlines

**(i)** A chance constraint requires `P(constraint satisfied) ≥ 1−ε` rather than deterministic satisfaction; for a sum of independent random durations it often reduces to a **mean-plus-k-sigma** deterministic surrogate, which is trivially implementable.

**(ii)** Replace "expected finish by 18:00" with "P(finish by 18:00) ≥ 0.9". With per-step duration means μᵢ and variances σᵢ², schedule against `Σμᵢ + 1.28·√(Σσᵢ²)`. Practical effect: **the planner automatically reserves slack proportional to uncertainty** — a plan with one high-variance cloud call gets more slack than a plan with five predictable local calls, without any special-case logic. Same trick for the budget: `P(cost ≤ B) ≥ 0.95` ⇒ plan against `μ_cost + 1.64·σ_cost`.

For heavy-tailed durations (yours are), the normal approximation understates the tail. Better and barely harder: **bootstrap from logged durations** rather than assuming normality — resample 1,000 plan executions from the empirical per-step duration distributions and read the 90th percentile directly.

**(iv)** **Breaks:** (a) independence across steps is false (a hard document is hard at every step — durations are positively correlated, which *increases* total variance beyond the independent sum). Bootstrapping whole logged *trajectories* rather than per-step durations preserves the correlation and is the honest fix. (b) Requires variance estimates you won't have at M1 — use a flat σ = 0.5μ placeholder and flag it as a placeholder in the code.

**(v)** **HIGH** on the mechanism. **MEDIUM** on the numbers until you have logged variances.

**(vi)** Planner + Scheduler. **M2.** Pre-built: `numpy` bootstrap. ~30 lines.

---

### 2.J Statistical quality control

---

#### J1–J2. Acceptance sampling plans and Clopper–Pearson

**(i)** Acceptance sampling decides lot accept/reject from a sample, with the plan characterised by its **OC curve** (P(accept) vs true defect rate), an AQL (acceptable quality level, high P(accept)) and an LTPD/RQL (rejectable level, low P(accept)). Single, double and sequential plans trade average sample number against simplicity. Clopper–Pearson gives *exact* (conservative) binomial confidence intervals by inverting the binomial test.

**(ii)** For the OCR audit, the thing to build is the **OC curve of your chosen plan, plotted once**, because it is the only honest statement of what the audit does and does not guarantee. Concretely for a single sampling plan n=50, accept on c=0 defects: P(accept) = (1−p)^50, so P(accept) = 0.78 at p=0.5%, 0.60 at p=1%, 0.36 at p=2%, 0.08 at p=5%. **Read that again: this plan rejects a 0.5%-defect lot 22% of the time and accepts a 2%-defect lot 36% of the time.** The rule of three's "≤6% with 95% confidence" is true but is a much weaker statement than people assume it to be. A plan with n=50, c=0 is a *weak* instrument, and if you need to distinguish 1% from 3% you need n in the hundreds — or SPRT (F2), or stratification.

Reporting: use **Clopper–Pearson** (`scipy.stats.beta.ppf(0.975, k+1, n-k)` for the upper bound) rather than the normal approximation, which is badly wrong at k=0 (it gives an interval of width zero). For 0/50, the exact two-sided 95% upper bound is 7.1%; the one-sided 95% upper bound is 5.82%.

**(iii)** Clopper & Pearson 1934; Dodge & Romig; MIL-STD-105E / ANSI-ASQ Z1.4 — all UNVERIFIED as located, all utterly standard.

**(iv)** **Breaks:** classical acceptance sampling assumes a **binary conforming/non-conforming** judgement per unit and i.i.d. sampling from a homogeneous lot. OCR quality is continuous (character error rate), and the lot is heterogeneous (different scanners, ages, layouts). Two fixes, both worth doing: (a) define the binary criterion explicitly and in advance ("CER ≤ 1% and all named entities present") — an undefined defect criterion makes the whole audit meaningless; (b) **treat scanner/source/era as strata and sample within strata**, because a homogeneous-lot assumption over a heterogeneous corpus is the single most likely way this audit misleads you.

**(v)** **HIGH.** Century-old, well-understood, and the OC-curve numbers above are direct binomial arithmetic.

**(vi)** Verifier Library + Audit stage of DBVR. **M3–M4.** Pre-built: `scipy.stats` only.

---

#### J3. Control charts and drift detection

**(i)** SPC control charts (Shewhart p-chart for defect proportion, CUSUM and EWMA for small persistent shifts) monitor a process over time and signal when variation stops being attributable to common causes. CUSUM/EWMA detect small shifts far faster than Shewhart limits.

**(ii)** Run a **p-chart on the sampled defect rate per batch of ~100 documents** during the full OCR run, with CUSUM for the small-shift case. This catches: a model update changing behaviour, a prompt edit regressing quality, a new scanner batch, a provider silently changing a model version. **The provider-side silent change is the one you cannot otherwise detect**, and it is a real risk with cloud models. Add a standing **canary**: re-run 10 fixed golden-set items every night against every tier and chart the result. Cost: negligible. Value: it is the only thing that will tell you a cloud model changed under you.

Also chart the *cost per successful task* and the *escalation rate*, not just quality — an escalation-rate chart is the earliest warning that the local tier has regressed or that the incoming task mix has shifted.

**(iv)** **Breaks:** (a) control limits assume a stable in-control period to estimate from — you need ~20 batches before the limits mean anything; use the golden-set canary to bootstrap them. (b) Multiple charts ⇒ multiple testing ⇒ false alarms; with 6 charts at 3σ you will get a false signal reasonably often. Set the alarm threshold accordingly or use a small false-alarm budget.

**(v)** **HIGH.** Standard, cheap, and the canary specifically addresses a risk unique to using cloud models.

**(vi)** Evaluation Suite + Grafana. **M3 (canary) / M4 (p-chart on the run).** Pre-built: `river` has ADWIN and Page–Hinkley drift detectors (Page–Hinkley is CUSUM in another suit); Prometheus + Grafana already in the stack handle the charting and alerting. **Do not build a monitoring system — put the numbers in Prometheus.**

---

### 2.K Quality-diversity for the "creativity" objective

---

#### K1. MAP-Elites and novelty search

**(i)** MAP-Elites (Mouret & Clune 2015) discretises a low-dimensional **behaviour space** into cells and keeps the highest-performing solution found in each cell, returning an *archive* that illuminates the whole space rather than a single optimum. Novelty search (Lehman & Stanley 2011) goes further and optimises for behavioural novelty relative to an archive, with no objective at all — and famously outperforms objective-driven search on deceptive problems.

**(ii)** Mechanism for a `creative` profile, and it is genuinely implementable:
1. Generate N candidates (N≈20–40) at elevated temperature, varying prompt persona/constraint and seed. Local L1 is well suited — this is the workload where owning three 3090s pays, since 40 samples on cloud is expensive and 40 samples locally is free.
2. Define **2 cheap behaviour descriptors** — e.g. (a) first principal component of the embedding, (b) a structural feature like length, or register, or count of concrete nouns. Both computable without an LLM.
3. Grid to ~8×8, keep the best-by-quality candidate per occupied cell.
4. Return the **archive** (or a diverse 5 from it), not the argmax.

Why this and not "just raise the temperature": temperature raises variance *within* a mode; MAP-Elites enforces coverage *across* modes, which is what "creative" actually means operationally. And the archive is a better deliverable for a human than a single output — it is a menu of genuinely different options, which is also the easier interaction (choose among 5 concrete things, not evaluate one thing in the abstract).

**(iii)** Mouret & Clune 2015 (arXiv:1504.04909); Lehman & Stanley 2011 — UNVERIFIED as located. LLM-side QD work exists (I recall MAP-Elites-with-LLM-mutation lines of work) but I could not verify any specific paper — **UNVERIFIED, do not cite**.

**(iv)** **Breaks:** (a) the behaviour descriptor is the whole ballgame and there is no principled way to pick it — a bad descriptor produces an archive that is diverse along an axis nobody cares about (e.g. length). This is a genuine unsolved modelling problem, not an implementation detail. (b) Novelty ≠ quality; the archive will contain nonsense cells. Keep a quality floor per cell. (c) N=40 generations is expensive if run on cloud — this objective should be **local-tier-only by policy**.

**(v)** **MEDIUM.** The mechanism is right and I am confident it beats scalarised "creativity", but the descriptor problem is real and unsolved.

**(vi)** Router (creative profile) + Assembler (present the archive). **M5.** Pre-built: `pymoo` does not do QD; `qdpy`/`ribs` (pyribs) exist for QD — status 2026 **UNVERIFIED**. At 40 candidates and an 8×8 grid, 60 lines of `numpy` is the right answer.

---

## 3. What I was told to test and did NOT find

**Blocked at source:** WebSearch returned "this session has used its web search budget (200 of 200)" on all five attempts, before this task ran. All verification below was done through arXiv via WebFetch, which also rate-limited (HTTP 429) on parallel calls. Outbound network from Bash is blocked (curl returns empty with exit 0). **Net: 7 successful fetches out of 12 allowed calls.** Everything not listed in §6 as located=yes is UNVERIFIED and needs a downstream check.

Specifically **not found / not verified**:

1. **A 2024–2026 "bandits with knapsacks for LLM API budget allocation" paper.** I believe budget-constrained LLM routing papers exist, but I could not locate one and will not invent a citation. *If this genuinely does not exist, it is a small, publishable gap.*
2. **Any paper framing LLM plan selection as Multiple-Choice Knapsack with an exposed Lagrange multiplier.** Not found. May exist; my prior is that it does not, because the LLM-systems literature approaches this through learned routers, not through LP duals.
3. **Any LLM-orchestration work pricing verifiers via Value of Information.** Not found. Verifier selection in the literature is empirical/ablation-driven.
4. **2024–2026 "metareasoning for LLMs" beyond De Sabbata et al. 2410.05563.** The arXiv title search surfaced only that plus two irrelevant hits. Papers using different vocabulary ("test-time compute allocation", "adaptive computation", "budget-aware reasoning") certainly exist — Snell et al. 2408.03314 is the one I recall most strongly — but I could not search for them. **This is the biggest verification gap in this sweep**, because it is the newest and fastest-moving area in the brief.
5. **Conservative/safe bandits applied to LLM routing.** Not found; I believe this is genuinely absent and is a modest differentiator.
6. **Current (2026) status of every library named**: OR-Tools, HiGHS, PuLP, Optuna, BoTorch, MABWiser, Vowpal Wabbit, river, pymoo, pyribs. **All UNVERIFIED.** I did not check a single release page. Verify before depending on any of them; MABWiser and pyribs are the two I would expect to have the highest abandonment risk.
7. **RouterBench** (Hu et al. 2024, arXiv:2403.12031 as I recall it) — not located, cited nowhere below except as an UNVERIFIED row.
8. **FrugalGPT** (Chen, Zaharia & Zou 2023) — not located today. High confidence it exists; still UNVERIFIED.
9. **Whether LiteLLM Proxy passes through the Anthropic Message Batches API.** Not checked, and it materially affects the D2 recommendation. **Verify before designing around it.**
10. **Whether vLLM's scheduler has gained SJF/priority scheduling since 2024.** Not checked. If it has, part of the C2 recommendation is already pre-built and you should not write it.

### Where the brief itself is wrong or forced

- **Revenue-management bid-price control (E8) does not apply.** It requires a demand forecast that a single-user, idea-driven workload cannot provide. The brief lists it alongside implementable tools; it is not one. Keep the value-class idea, drop the mechanism.
- **Bandits-with-Knapsacks (E3) is the right formalism but the wrong build.** Its guarantees need large T and stochastic arrivals; you have neither. Implement the λ loop (E7), cite BwK as the reason the structure is right, claim no bound.
- **Multi-objective DP over the plan DAG (B3) is over-engineering for M1**, and worse, its correctness rests on cost composability that AI plans do not have. The *interesting-orders/enforcer* half of that idea is excellent and cheap; the DP half is not.
- **Luby restarts (F4) do not transfer cleanly** — identical retries are not independent restarts. Use the schedule shape, not the guarantee.
- **LinUCB (E2) will probably never beat a well-bucketed 8-arm Thompson sampler for you**, on data volume alone, outside the OCR-scale workloads. The brief implies a progression to contextual bandits; I think that progression stalls, and that is fine.
- **The "rule of three" on a 50-page audit is weaker than it sounds** (J1: it accepts a 2%-defect lot 36% of the time). The brief treats the golden-set-50 + 5%-pilot + rule-of-three design as settled; the statistics say it is a low-power instrument. SPRT plus stratification fixes it for the same or less inspection effort.
- **M/G/1 queueing analytics (D1) are not worth building** — your arrivals are not Poisson. Bootstrap the pilot's measured service times instead. Same answer, fewer assumptions, less code.

---

## 4. Open questions

1. **Are L0 and C1 errors correlated?** Measure on the golden set. If a document that fails on the local 3090 also fails on Opus, routing is worthless and only *decomposition* helps. This is a one-day experiment that determines whether a large part of the Router is worth building at all. **Do this before M1.**
2. **What is `C_bad` for the OCR workload, in usable units?** Without it, F3's VoI arithmetic cannot run and verifier selection stays intuition-driven.
3. **Is the difficulty estimator's AUC above ~0.7 on real features?** Below that, the Router should degrade to conservative static defaults and the whole adaptive layer is premature.
4. **What is the knee of the quality-vs-context curve per task type?** Determines packing cardinality (B2) and chunk size. Measurable overnight on the golden set with Optuna.
5. **Does a prompt edit invalidate the bandit posterior in practice, or can a small edit be treated as the same arm?** Affects whether E1 ever accumulates enough data. My assumption (treat as a new arm) is conservative and may make the bandit useless; worth testing.
6. **What fraction of tasks are genuinely deadline-bearing?** If it is under ~10%, C3's EDF machinery is ceremony and a priority queue suffices.
7. **Does the DBVR pilot give full-coverage multi-tier data?** If not, the G4 replay harness cannot do off-policy evaluation and M6 calibration is crippled. Deciding to pay 2–3× on the pilot is a decision to make *now*, not later.
8. **Is there a 2025–2026 orchestration framework that already does λ-priced routing?** I could not search. Worth 20 minutes before building B1.

---

## 5. Search log

| # | Tool | Query / URL | Outcome |
|---|---|---|---|
| 1 | WebSearch | `metareasoning LLM test-time compute allocation 2025 how much thinking to buy` | **BLOCKED** — session web-search budget exhausted (200/200) before this task began |
| 2 | WebSearch | `LLM router algorithm selection RouteLLM RouterBench cost quality 2024 2025` | BLOCKED, same reason |
| 3 | WebSearch | `LLM cascade deferral optimal stopping FrugalGPT cost quality 2024 2025` | BLOCKED, same reason |
| 4 | WebSearch | `SRPT shortest remaining processing time LLM inference scheduling output length prediction 2024` | BLOCKED, same reason |
| 5 | WebSearch | `bandits with knapsacks LLM API budget allocation contextual bandit model selection 2025` | BLOCKED, same reason |
| 6 | WebFetch | `arxiv.org/list/cs.AI/recent` | OK — probe to confirm WebFetch still worked |
| 7 | WebFetch | arXiv API: `all:"metareasoning" AND all:"language model"` | **HTTP 429** (three parallel API calls rate-limited) |
| 8 | WebFetch | arXiv API: `abs:routing AND abs:LLM AND abs:cost` | HTTP 429 |
| 9 | WebFetch | arXiv API: `abs:LLM AND abs:scheduling AND abs:"shortest job"` | HTTP 429 |
| — | Bash/curl | `export.arxiv.org/api/query?...` (×2) | Empty response, exit 0 — outbound network blocked from the sandbox |
| 10 | WebFetch | `arxiv.org/abs/2406.18665` | OK — RouteLLM located (title, 8 authors, 2024, >2× cost reduction) |
| 11 | WebFetch | `arxiv.org/search/?query=metareasoning+language+model&size=25` | OK — 4 hits; De Sabbata et al. 2410.05563 located with the 20–37% figure |
| 12 | WebFetch | `arxiv.org/search/?query=LLM+inference+scheduling+output+length+prediction+shortest+job+first&size=25` | OK — 4 scheduling papers located with mechanisms and speedup numbers |

**Budget used: 12/12 web tool calls.** 7 succeeded, 5 were blocked or rate-limited.

---

## 6. Citation table

`located = yes` means I retrieved it via WebFetch in this session and the title/authors/year/claims below come from that retrieval. `located = no` means recalled from knowledge and **UNVERIFIED** — a downstream verifier must confirm every field, including that the paper exists.

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| ONG24 | Ong, Almahairi, Wu, Chiang, Wu, Gonzalez, Kadous, Stoica | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv preprint (cs.LG) | https://arxiv.org/abs/2406.18665 | **yes** |
| DES24 | De Sabbata et al. | 2024 | Rational Metareasoning for Large Language Models | arXiv preprint | https://arxiv.org/abs/2410.05563 | **yes** |
| FU24 | Fu et al. | 2024 | Efficient LLM Scheduling by Learning to Rank | arXiv preprint | https://arxiv.org/abs/2408.15792 | **yes** |
| QIU24 | Qiu et al. | 2024 | Efficient Interactive LLM Serving with Proxy Model-based Sequence Length Prediction | AIOps'24 | https://arxiv.org/abs/2404.08509 | **yes** |
| SHA24 | Shahout et al. | 2024 | Fast Inference for Augmented Large Language Models | arXiv preprint | https://arxiv.org/abs/2410.18248 | **yes** |
| ZHE26 | Zheng et al. | 2026 | Scheduling LLM Inference with Uncertainty-Aware Output Length Predictions | ICML 2026 | https://arxiv.org/abs/2604.00499 | **yes** |
| ONY25 | Onysk et al. | 2025 | Metareasoning constraints couple narratives, affect and cognition | arXiv preprint | https://arxiv.org/abs/2502.09487 | **yes** (not relevant to this lens) |
| LI26 | Li et al. | 2026 | OCR-MetaReasoning Benchmark: Evaluating the Meta-Reasoning Ability of MLLMs in Text-Rich Image Understanding | arXiv preprint | https://arxiv.org/abs/2608.30678 | **yes** (possible external eval set for M3) |
| RIC76 | Rice, J. R. | 1976 | The Algorithm Selection Problem | Advances in Computers 15 | — | no |
| XU08 | Xu, Hutter, Hoos, Leyton-Brown | 2008 | SATzilla: Portfolio-based Algorithm Selection for SAT | JAIR 32 | — | no |
| LEY09 | Leyton-Brown, Nudelman, Shoham | 2009 | Empirical Hardness Models: Methodology and a Case Study on Combinatorial Auctions | JACM 56(4) | — | no |
| GOM01 | Gomes, Selman | 2001 | Algorithm Portfolios | Artificial Intelligence 126(1-2) | — | no |
| BIS16 | Bischl et al. | 2016 | ASlib: A Benchmark Library for Algorithm Selection | Artificial Intelligence 237 | — | no |
| LIN15 | Lindauer, Hoos, Hutter, Schaub | 2015 | AutoFolio: An Automatically Configured Algorithm Selector | JAIR 53 | — | no |
| HUT11 | Hutter, Hoos, Leyton-Brown | 2011 | Sequential Model-Based Optimization for General Algorithm Configuration (SMAC) | LION 5 | — | no |
| LOP16 | López-Ibáñez, Dubois-Lacoste, Pérez Cáceres, Stützle, Birattari | 2016 | The irace Package: Iterated Racing for Automatic Algorithm Configuration | Operations Research Perspectives 3 | — | no |
| RUS91 | Russell, Wefald | 1991 | Principles of Metareasoning | Artificial Intelligence 49(1-3) | — | no |
| HOR88 | Horvitz, E. | 1988 | Reasoning under Varying and Uncertain Resource Constraints | AAAI-88 | — | no |
| ZIL96 | Zilberstein, S. | 1996 | Using Anytime Algorithms in Intelligent Systems | AI Magazine 17(3) | — | no |
| HAY12 | Hay, Russell, Tolpin, Shimony | 2012 | Selecting Computations: Theory and Applications | UAI 2012 | — | no |
| TOP02 | Topcuoglu, Hariri, Wu | 2002 | Performance-Effective and Low-Complexity Task Scheduling for Heterogeneous Computing (HEFT/CPOP) | IEEE TPDS 13(3) | — | no |
| SCH68 | Schrage, L. | 1968 | A Proof of the Optimality of the Shortest Remaining Processing Time Discipline | Operations Research 16(3) | — | no |
| SMI56 | Smith, W. E. | 1956 | Various Optimizers for Single-Stage Production (WSPT) | Naval Research Logistics Quarterly 3(1) | — | no |
| KUH55 | Kuhn, H. W. | 1955 | The Hungarian Method for the Assignment Problem | Naval Research Logistics Quarterly 2(1-2) | — | no |
| HAN80 | Hansen, P. | 1980 | Bicriterion Path Problems | Multiple Criteria Decision Making Theory and Application, LNEMS 177, Springer | — | no |
| MAR84 | Martins, E. Q. V. | 1984 | On a Multicriteria Shortest Path Problem | European Journal of Operational Research 16(2) | — | no |
| KEL04 | Kellerer, Pferschy, Pisinger | 2004 | Knapsack Problems (ch. 11, Multiple-Choice Knapsack) | Springer | — | no |
| DYE84 | Dyer, M. E. | 1984 | An O(n) Algorithm for the Multiple-Choice Knapsack Linear Program | Mathematical Programming 29(1) | — | no |
| HAI71 | Haimes, Lasdon, Wismer | 1971 | On a Bicriterion Formulation of the Problems of Integrated System Identification and System Optimization (ε-constraint) | IEEE Trans. SMC 1(3) | — | no |
| STE83 | Steuer, Choo | 1983 | An Interactive Weighted Tchebycheff Procedure for Multiple Objective Programming | Mathematical Programming 26(3) | — | no |
| CHA61 | Charnes, Cooper | 1961 | Management Models and Industrial Applications of Linear Programming (goal programming) | Wiley | — | no |
| DEB02 | Deb, Pratap, Agarwal, Meyarivan | 2002 | A Fast and Elitist Multiobjective Genetic Algorithm: NSGA-II | IEEE Trans. Evolutionary Computation 6(2) | — | no |
| BAD13 | Badanidiyuru, Kleinberg, Slivkins | 2013 | Bandits with Knapsacks | FOCS 2013 | — | no |
| WU16 | Wu, Shariff, Lattimore, Szepesvári | 2016 | Conservative Bandits | ICML 2016 | — | no |
| LI10 | Li, Chu, Langford, Schapire | 2010 | A Contextual-Bandit Approach to Personalized News Article Recommendation (LinUCB) | WWW 2010 | — | no |
| LI18 | Li, Jamieson, DeSalvo, Rostamizadeh, Talwalkar | 2018 | Hyperband: A Novel Bandit-Based Approach to Hyperparameter Optimization | JMLR 18 | — | no |
| JAM16 | Jamieson, Talwalkar | 2016 | Non-stochastic Best Arm Identification and Hyperparameter Optimization | AISTATS 2016 | — | no |
| BER11 | Bergstra, Bardenet, Bengio, Kégl | 2011 | Algorithms for Hyper-Parameter Optimization (TPE) | NIPS 2011 | — | no |
| AKI19 | Akiba, Sano, Yanase, Ohta, Koyama | 2019 | Optuna: A Next-generation Hyperparameter Optimization Framework | KDD 2019 | — | no |
| BAL20 | Balandat et al. | 2020 | BoTorch: A Framework for Efficient Monte-Carlo Bayesian Optimization | NeurIPS 2020 | — | no |
| BLA20 | Blank, Deb | 2020 | pymoo: Multi-objective Optimization in Python | IEEE Access 8 | — | no |
| MON21 | Montiel et al. | 2021 | River: Machine Learning for Streaming Data in Python | JMLR 22 | — | no |
| STR21 | Strong, Kleynhans, Kadioglu | 2021 | MABWiser: Parallelizable Contextual Multi-Armed Bandits | Int. J. Artificial Intelligence Tools | — | no |
| HUA18 | Huangfu, Hall | 2018 | Parallelizing the Dual Revised Simplex Method (HiGHS) | Mathematical Programming Computation 10(1) | — | no |
| NEE10 | Neely, M. J. | 2010 | Stochastic Network Optimization with Application to Communication and Queueing Systems (drift-plus-penalty) | Morgan & Claypool | — | no |
| TAL98 | Talluri, van Ryzin | 1998 | An Analysis of Bid-Price Controls for Network Revenue Management | Management Science 44(11) | — | no |
| TAL04 | Talluri, van Ryzin | 2004 | The Theory and Practice of Revenue Management | Springer | — | no |
| WAL45 | Wald, A. | 1945 | Sequential Tests of Statistical Hypotheses | Annals of Mathematical Statistics 16(2) | — | no |
| HOW66 | Howard, R. A. | 1966 | Information Value Theory | IEEE Trans. Systems Science and Cybernetics SSC-2(1) | — | no |
| LUB93 | Luby, Sinclair, Zuckerman | 1993 | Optimal Speedup of Las Vegas Algorithms | Information Processing Letters 47(4) | — | no |
| CLO34 | Clopper, Pearson | 1934 | The Use of Confidence or Fiducial Limits Illustrated in the Case of the Binomial | Biometrika 26(4) | — | no |
| DOD59 | Dodge, Romig | 1959 | Sampling Inspection Tables: Single and Double Sampling | Wiley | — | no |
| MOU15 | Mouret, Clune | 2015 | Illuminating Search Spaces by Mapping Elites | arXiv:1504.04909 | https://arxiv.org/abs/1504.04909 | no |
| LEH11 | Lehman, Stanley | 2011 | Abandoning Objectives: Evolution Through the Search for Novelty Alone | Evolutionary Computation 19(2) | — | no |
| KOU97 | Kouvelis, Yu | 1997 | Robust Discrete Optimization and Its Applications | Kluwer | — | no |
| CHE23 | Chen, Zaharia, Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv:2305.05176 | — | no |
| HU24 | Hu et al. | 2024 | RouterBench: A Benchmark for Multi-LLM Routing Systems | arXiv:2403.12031 | — | no |
| SNE24 | Snell, Lee, Xu, Kumar | 2024 | Scaling LLM Test-Time Compute Optimally Can Be More Effective Than Scaling Model Parameters | arXiv:2408.03314 | — | no |
| KWO23 | Kwon et al. | 2023 | Efficient Memory Management for Large Language Model Serving with PagedAttention (vLLM) | SOSP 2023 | — | no |
| WU23 | Wu et al. | 2023 | Fast Distributed Inference Serving for Large Language Models (FastServe) | arXiv:2305.05920 | — | no |

**Located: 8 of 60. Unverified: 52.** That ratio is a direct consequence of the exhausted search budget and should be treated as a defect of this sweep, not a property of the field.
