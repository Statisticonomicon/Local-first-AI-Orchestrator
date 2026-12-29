# Mapping Database Query Optimisation to AI Task Optimisation

**Status:** Research synthesis v1, 11 September 2026. Companion to `Local-First-Orchestrator-Plan.md`.
**Method:** nine literature lenses run as parallel research agents (Opus 5) with web retrieval, merged into 158 candidate mappings and 285 citations; every citation checked against arXiv, DOI or official pages (188 verified, 28 corrected, 67 uncertain, 2 not found); every mapping attacked by two adversarial lenses (structural soundness; actionability for this project). Raw material is in `research-notes/`.
**Evidence caveat:** the agents' general web search quota was exhausted early, so retrieval ran through the arXiv, OpenAlex and Crossref APIs plus official docs. Coverage of 2026 preprints is therefore weaker than a full web sweep, and every "not found" below is a medium-confidence negative, not proof of absence. All performance numbers are the authors' own reports on their own benchmarks.

---

## 0. Summary

Five findings, in order of consequence.

1. **The analogy breaks at its axiom, not at its weak link.** A query optimiser is free to rewrite because every plan returns the same rows. No AI plan rewrite is semantics-preserving: a different tier, sample count, prompt variant or decomposition returns a different answer distribution, and prompt formatting alone moves accuracy by up to 76 points (Sclar et al. 2024). What transfers is not the rewrite engine but the **measurement discipline** databases never needed.
2. **Quality is unobservable at runtime, so LEO-style self-correction does not transfer.** A cardinality error is counted after execution; a quality error needs a reference answer. Every system in this space converges on the same substitute: a versioned gold set used as optimiser input. **The golden set is `ANALYZE`, not QA.**
3. **Import the cost model and the statistics store, not the enumerators.** The per-task-type plan space is tens to low hundreds of plans, enumerable in microseconds. Selinger DP, DPhyp, IKKBZ, GEQO and a Cascades memo solve a combinatorial problem this project does not have. Build the estimator, the feedback loop and hard caps.
4. **Invest in verification over estimation.** In a database a bad estimate costs time; here it costs correctness. A cheap sound verifier makes a mediocre optimiser safe; a brilliant optimiser with a lenient verifier is unsafe at any price. Calibrate verifiers for zero false-accepts and tolerate false-rejects.
5. **The query optimiser for AI pipelines already exists, four times, and none of them models your hardware.** Palimpzest/Abacus, DocETL/MOAR, LOTUS and Aryn, benchmarked by SemBench (VLDB 2026), do logical/physical separation, cost-quality-latency models and rewrite catalogues. They call hosted APIs. Model residency in VRAM, prompt-cache warmth and batch eligibility as plan properties, plus a lease scheduler, are the parts nobody has published. That is where this project should expect to contribute rather than copy.

One arithmetic fact reshapes priorities: on the 3x3090 rig, electricity at about GBP 0.325/hour gives roughly GBP 3 per million output tokens at single-stream decode and GBP 0.15 when well batched. A **20x cost swing from scheduling alone**, larger than most model-choice decisions. The Scheduler is the highest-leverage cost component, above the Router.

---

## 1. The analogy, made precise

### 1.1 Correspondence table

| Database optimiser | AI task optimiser (this project) | Transfer |
|---|---|---|
| SQL text | TaskSpec: task type, inputs, objective (primary + constraints), data class, value class, deadline as a service level, effect type | Exact in spirit: declarative intake is what makes optimisation possible |
| Parser and binder | Intake: bind to a template by explicit tag, compute corpus statistics with zero LLM calls, assign a difficulty bucket | Exact |
| Logical plan of relational operators | Step DAG of semantic operators (filter, map/extract, reduce, verify, assemble) | Exact; the semantic-operator systems define the algebra |
| Rewriter with provably sound rules | Two rule classes: **sound** (fire always) and **empirical** (fire only with a paired golden-set delta, revalidated on model change) | Partial: the guarantee is replaced by measurement |
| Statistics catalog and `ANALYZE` | Statistics Store: per (task type, tier, size bucket) percentiles of cost, latency, output tokens, plus a Beta posterior on verifier pass rate; the golden set and the pilot populate it | Exact in role, far weaker in fidelity |
| Cardinality estimation | Two estimands: **output length** (a true size, compounds through steps, feeds leases and budgets) and **verifier-pass probability** (latent, only measurable against a reference) | Partial; see 1.2 |
| Cost model, one scalar | Vector (cost, latency, quality) handled as hard filters, then a single primary objective, then tiebreaks | Changed: quality is an objective, not a constraint |
| Plan enumeration (DP, memo) | Exhaustive enumeration of fewer than about 20 feasible plans per task type, then rank | Deliberately not transferred |
| Interesting orders, physical properties, enforcers | Output schema (enforcer: constrained decoding), data-class locality (a hard filter, not a property), model residency and prefix-cache warmth (scheduler state with priced enforcers: model load, cache warm) | Partial; the strongest unexploited transfer |
| Plan cache, parametric optimisation | Plan table keyed by (task type, difficulty bucket, objective); an LLM planner runs once per novel task shape and writes a row back | Exact (prepared statements) |
| Executor with adaptive re-optimisation | Re-plan at batch boundaries when actual exceeds estimate by a threshold; the pilot-to-ETA step | Exact at stage boundaries only |
| LEO feedback | `plan_trace` rows with estimated vs actual for the measurable quantities; running-median correction | Exact for cost and length, absent for quality |
| Bao (Thompson sampling over hint sets) | Beta-Bernoulli bandit over at most 8 plan hints per task type, only where a sound automatic verifier and volume exist | Exact, scoped to OCR at M6 |
| Workload management, resource governor | Budget Governor: LiteLLM budgets as the backstop, a virtual-queue price for cloud spend, an admission function (defer, degrade, refuse, ask) | Exact |
| `EXPLAIN` | Decision log with rules fired, estimates, chosen plan and one named alternative | Exact |

### 1.2 Where it breaks, and the principles that hold instead

Each principle carries its evidence or is marked as an inference.

1. **No equivalence class.** Prompt rewrites change the product (Sclar et al. 2024; DocETL reports 25 to 80 percent accuracy changes from rewrites in either direction). *Principle:* every rewrite rule carries `soundness: sound | empirical`; empirical rules may not load without a paired measurement on the same golden items, a declared minimum detectable effect, and the model and prompt version they were measured under.
2. **Quality is unobservable at runtime.** LOTUS specifies each operator against a "gold algorithm"; Abacus estimates quality from validation examples and an LLM judge. *Principle:* the golden set is a versioned optimiser input, re-run when a model version changes, and the only quality signal the Router may trust is a verifier with a measured 2x2 table.
3. **Verifier fidelity is a second weak link with no database counterpart.** Best-of-N gains are limited by selection accuracy, not coverage (Brown et al. 2024; Zhao et al. 2025). *Principle:* store two Betas per verifier, P(pass | correct) and P(pass | wrong), estimated on labelled items; derive the maximum sample count from the verifier's false-accept rate, not from difficulty.
4. **The optimiser's own cost is not negligible.** A frontier planning call costs about a hundred times an OCR page. *Principle:* plan per template, not per item. A model may be called at planning time only if `expected_saving_per_item x n_items > plan_cost`. Interactive chat turns route from a table. (SemBaker's compile-once execution reports 4.8 to 6.3x speed and 5.4 to 10.7x cost improvement from exactly this move.)
5. **Estimates are wrong by factors, not percentages.** The Join Order Benchmark lesson (Leis et al. 2015) binds harder because there is no closed-world catalog. *Principle:* spend nothing on better point estimates; spend on hard caps. Carry three scenarios (x0.5, x1, x3 on output tokens and rework) once the pilot exists, and pick plans by minimum maximum regret.
6. **Retry and speculation are not free.** A C2 agent run edits files. *Principle:* every step declares an effect type (`no_external_effect | reads_fs | writes_fs | network | destructive`); only the first may be sampled, retried or hedged without a sandbox and an idempotency key.
7. **Human approval is a scheduling resource with unbounded service time.** *Principle (inference):* an approval gate releases the GPU lease, checkpoints, and re-acquires; budget envelopes are pre-authorised so the common case never blocks; the deferred set is excluded from ETA arithmetic.
8. **Everything cached or learned goes stale silently.** Model snapshots change under the same name (Chen, Zaharia and Zou 2023, uncertain citation). *Principle:* every cache key and statistic carries a version vector (model id and snapshot, prompt template hash, decoding parameters, verifier version, tool versions, data class) plus a time box; a nightly canary re-runs ten fixed golden items per tier under greedy decoding and diffs byte-for-byte.
9. **Logged routing decisions are off-policy.** A router trained on its own logs cannot learn what the untaken arm would have done. *Principle:* force a random arm on at least 2 percent of items from M1 and log, for every item, the arm taken, the arm the table would have chosen, and the audit-verifier outcome. This also doubles as the lenient-verifier detector.
10. **The worst catastrophes are cheap and fast.** A lenient verifier or a poisoned cache produces hundreds of wrong outputs at low cost, so cost-based guards cannot find them. *Principle:* per-run ceilings on cloud tokens and documents, one escalation per item, verification-gated cache writes, a no-progress detector for agent runs, and a one-sided CUSUM on the control arm's audit pass rate that trips a breaker.

### 1.3 When planning may use a model

| Situation | Planner | Cost of planning |
|---|---|---|
| Known task type, known bucket | Table lookup | zero tokens |
| Known task type, unseen input shape | Table lookup plus guard predicates; re-plan only outside the recorded feature range | zero tokens |
| Bulk job over N items, N large | One frontier planning call, output reviewed and committed as a template | amortised over N |
| Novel task type, N = 1 | Route to the conservative default in the Capability Matrix; log it | zero tokens |

A defensible budget rule (inference): total optimiser overhead below 5 percent of expected plan cost, asserted in code.

---

## 2. Technique mappings that survived review

Each row was attacked by a structural lens and an actionability lens. "Revised" means the original claim was narrowed; the revised form is what appears here. Milestones refer to the existing roadmap (M0 foundations, M1 quick-task loop, M2 scheduler and batching, M3 to M4 OCR, M5 context manager, M6 calibration).

### 2.1 Intake and binding

| Source technique | Mechanism here | Lands in | Milestone | Pre-built |
|---|---|---|---|---|
| Parse-and-bind to a prepared statement | Explicit user tag plus template id is the binding path; a 30-line tag and keyword table; embedding kNN only as a non-binding "did you mean" | Intake | M0 | none needed |
| `ANALYZE` | A statistics pass over every document with zero LLM calls: page count, bytes, text-layer characters and dictionary coverage, language, DPI, near-duplicate clusters, token estimate. Split into an immutable data half keyed by content hash and a model-relative half carrying the version vector | Intake, Statistics Store | M0 | pdfplumber, OCRmyPDF |
| Partition pruning | Born-digital pages skip the vision model: text-layer character count plus a word-statistics and dictionary-coverage score to catch invisible bad OCR layers | Intake, Planner | M1 | OCRmyPDF `--skip-text` |
| Strength reduction (compilers) | Add a no-model tier: pdftotext, regex, checksums, perceptual hashes, a small classifier, with a classical applicability guard and a sampled audit. Bigger token saving than any routing decision | Capability Matrix | M1 | none needed |
| Selinger's "the plan depends on the statistics" | Two difficulty buckets per task type from a hand-written table over pure data features; each (task type, bucket) row gives tier, sample count and effort; every cell needs about six golden observations behind it | Router, Capability Matrix | M1 | none |
| Output-length estimation (serving literature) | Two columns per (task type, tier, size bucket): empirical P50 output tokens for budgets, P90 for lease duration and deadline checks, from the pilot and running logs. Rank-based scheduling only if a real need appears (Fu et al. 2024) | Statistics Store | M2 | none |

### 2.2 Rewriter (sound rules only)

The honest list of almost-always-beneficial rewrites is short. Everything else is a cost-based choice or needs measurement per task type.

| Rule | Mechanism | Milestone |
|---|---|---|
| Loop-invariant hoisting | Every template puts the invariant block (system prompt, schema, few-shot) first and byte-identical, volatile content last; a linter asserts byte-identity and that the prefix exceeds the model's minimum cacheable length. This one artefact serves vLLM prefix caching and Anthropic prompt caching | M1 |
| Constrained decoding as an enforcer | vLLM guided JSON or Anthropic structured output whenever the output is structured; removes parse-failure retries; syntax only, so field verifiers still run | M1 |
| Output-length control | Explicit limits per route | M1 |
| Exact memoisation | Content-addressed cache keyed on input hash, model id, decoding parameters, template hash, tool versions; Prefect `INPUTS + TASK_SOURCE` minus trace id, attempt and seed; LiteLLM exact-match cache for leaf calls; no-cache on any call inside a k-sample set; cache writes gated on verifier pass | M1 |
| Batch tier by deadline | `deadline >= 1h` is a TaskSpec property; such work defaults to Message Batches through LiteLLM's Anthropic pass-through so spend tracking and the data-class key survive | M2 |
| Constraint checks in code | A `constraints[]` field in the TaskSpec from which the Verifier Library generates deterministic checks; derived fields computed in code, never asked of the model | M0 |

Explicitly **not** sound rewrites: prompt compression, context pruning, k-item batch prompting, fusion of steps, self-consistency, retrieval versus long context. Each needs a cost model or a measured delta.

### 2.3 Statistics and estimation

| Source technique | Mechanism here | Milestone |
|---|---|---|
| Statistics catalog | One materialised Postgres aggregate per (task type, tier, size bucket): P05/P50/P95 of cost, latency and output tokens, a Beta for verified pass rate, refreshed nightly from Langfuse traces; shared input for every estimator | M0 |
| Sampling-based estimation | The pilot is drawn at random, never as a prefix; stratified by difficulty bucket with over-sampling of the hard stratum; sized per estimand. Config selection needs about 200 items per arm for a 10-point difference and about 800 for 5 points, so the golden 50 is a regression tripwire, not a decision instrument | M3 |
| Stale statistics | Version vector on every artefact; lazy expiry; the golden set re-run on model change is the only scheduled revalidation | M0 |
| `EXPLAIN ANALYZE` and LEO | One `plan_trace` row per task joined to the LiteLLM spend log and the Langfuse trace: estimated vs actual tokens, latency, cost, GPU-seconds; plan id, bucket, rules fired, verifier outcome; running-median correction with at least 20 observations, clamped | M1 |
| Empirical hardness models (algorithm selection) | Log features, chosen arm and realised outcome for every run including successes; most systems log only failures and the data cannot be recovered later | M1 |

### 2.4 Plan selection and objectives

| Source technique | Mechanism here | Milestone |
|---|---|---|
| Two-phase optimiser (System R) | Phase 1: an ordered, bounded pass of sound rules over the TaskSpec DAG, no fixpoint. Phase 2: enumerate the post-gate plan set (under 20), hard-filter on data class, deadline feasibility and budget, then rank. About 100 lines, no memo, no DP | M1 |
| Skyline / Pareto set | Keep the non-dominated set internally with epsilon-dominance sized to the estimator's standard error; surface one recommended plan plus, only when a real trade-off exists, one named alternative in a single line | M1 |
| Scalarisation | The TaskSpec carries `objective: {primary, constraints[]}`, never weights. Weighted sums cannot reach non-convex parts of a discrete model portfolio's frontier. Selection is lexicographic: hard filters, then the primary, then cost, then estimated variance | M0 |
| Multiple-choice knapsack and its dual | One price per objective family, lambda in currency per unit quality, produced by the budget virtual queue (below); used only where cost is non-negligible: cloud escalation, sample count, Batches versus synchronous | M1 |
| Least-expected-cost cascade rule | Run the cheap tier first iff `c_cheap + c_verify + f x (1-p) x C_bad < p x C_expensive`, with p from a Beta posterior per (task type, bucket) and f the verifier's measured false-accept rate. Evaluate at design time as a spreadsheet; hard-code the result per route. With local electricity near GBP 0.0001 per GPU-second the cost objective almost always says "local first"; the binding constraints are deadline and quality risk | M1 |
| Value of information (Howard 1966) | `EVPI = p x max(0, C_bad - C_redo)`; if below the verifier's cost, no verifier of any quality pays. A one-page design-time spreadsheet, only for verifiers costing more than about GBP 0.001 per item; C_bad stated per data class | M1 |
| Robust optimisation, min-max regret | From M3, once the pilot gives pass-rate quantiles per bucket, evaluate each plan under three scenarios and choose by minimum maximum regret on cost with the quality floor as a hard constraint | M3 |
| Chance constraints | Deadline stored as `P(finish <= T) >= 0.9`; satisfied by resampling whole logged pilot trajectories (a hard document is hard at every step) to read an empirical P90; one function serves ETA, progress interval and the deadline check | M2 |
| Value class (from revenue management, heavily reduced) | A four-value enum (throwaway, useful, important, critical) that selects the objective preset rather than scaling it; no bid-price control, which needs a demand forecast one user cannot supply | M0 |
| Amortised planning (System R's discipline, inverted) | Planning may call a model only if `C_plan < alpha x S x N` (alpha about 0.2, flagged as unmeasured); guard predicates on plan-cache rows record the feature ranges they were compiled for | M1 |

### 2.5 Verification and sampling

| Source technique | Mechanism here | Milestone |
|---|---|---|
| Predicate ordering by cost over selectivity | A screener-then-adjudicator cascade: screeners are one-sided by construction (recall near 1 on defects, may only flag, never reject); only the adjudicator rejects. For OCR the screeners are near free: dual-engine character agreement, lexicon hit rate, layout consistency, field regex and checksums | M1 |
| Online aggregation's stopping rule | Adaptive-Consistency (Aggarwal et al. 2023) as the sampling controller: Beta or Dirichlet posterior over answer classes, stop when the modal class is near-certain; reported up to 7.9x fewer samples for under 0.1 percent accuracy loss; about 150 lines; only for exchangeable draws (same model, same prompt, temperature above zero) | M1 |
| Redundant execution with a cheap arbiter | N_max derived from the verifier's false-accept rate against a stated per-item error budget, not from a fixed N | M1 |
| Verifier fidelity | Negative examples by construction: inject the defect classes you care about into the correct golden outputs (O/0, l/1, rn/m, digit transposition, decimal shift, dropped line, truncated row, swapped date fields), yielding hundreds of labelled negatives from 50 pages | M1 |
| Mid-query re-optimisation on the critique edge | The refinement-loop constructor refuses any loop whose critique signal comes from the generator's own forward pass over the same context; requires a deterministic checker, a different model family, a different modality or retrieval, plus a bounded round count (self-correction without external signal does not work: Huang et al. 2024, uncertain citation) | M1 |
| Judge as an instrument | Order-swap every pairwise judgment and treat disagreement as abstention; normalise for verbosity; never let a model judge its own family; track judge-human agreement (Zheng et al. 2023) | M5 (free-text routes only) |
| Sequential probability ratio test (Wald 1945) | Audit sequentially with the document (not the page) as the observation unit; one SPRT per stratum where strata are large enough; truncate at n = 100; report with Clopper-Pearson. Fixed n = 50 with zero defects accepts a 2 percent defective lot 36 percent of the time; SPRT typically needs 30 to 60 percent fewer samples | M3 |
| Stratified sampling | Never pool audit results across plan versions; cluster at document level; document-level bootstrap intervals | M3 |

### 2.6 Execution: scheduling, caching, batching

| Source technique | Mechanism here | Milestone |
|---|---|---|
| Admission control (resource governor) | Cap in-flight requests with Prefect concurrency limits and LiteLLM per-key rpm/tpm at the measured knee of the throughput curve, keeping vLLM's internal queue at one or two requests so ordering happens in your queue, not the engine's. vLLM V1 preempts by recompute, so a deep engine queue wastes paid prefill. Cheapest, highest-leverage move in the whole study | M2 |
| Multilevel feedback queues | Two static lanes (interactive, batch) in Prefect; lane separation by card (chat on the standalone GPU, OCR on the NVLink pair) removes interference without chunk tuning; the day/night switch drains to a boundary instead of preempting | M2 |
| Shared scans and multi-query optimisation | Queue sort key (model id, template hash, difficulty rank) so a resident model's work runs contiguously and prefix-identical items run adjacently | M2 |
| Buffer-pool replacement with variable miss costs | Residency as lookahead over the Prefect queue (group by model, evict by furthest next use) with load seconds over VRAM bytes as tiebreak. Measure cold vLLM start, sleep-level-1 wake and NVMe throughput first; sleep level 1 needs CPU RAM at least the weight size, so 128 GB is a precondition for cheap model switching, not only for the L2 tier | M2 |
| Exchange operator, partition versus replicate | Two named deployment profiles: night (one engine per card, documents partitioned) and day (tensor parallel over the NVLink pair for latency or oversized models, third card standalone); never tensor-parallel across the PCIe-only card | M2 |
| Job shop (reduced from CP-SAT to greedy) | Night dispatcher: admit in (model, template) groups until VRAM-derived concurrency is reached, size to about 70 percent of the window from bootstrapped pilot durations, defer the rest by value class | M2 |
| Batch-service queue | Accumulate cloud-eligible work and dispatch a Message Batch when the queue reaches a minimum size or the oldest item's deadline slack runs out | M2 |
| Pipelining (prefetch, reduced) | Preprocessing (rasterise, split, text statistics) as its own lane held two or three documents ahead of the GPU lane; no weight prefetch | M2 |
| Hedged requests, straggler backup tasks | Reduced to a per-item wall-clock timeout at P95 that cancels and re-queues once at the next permitted tier; no race, no double spend. True duplication only on the interactive lane. No published LLM-side hedging implementation was found | M2 |
| Speculative decoding as a load-conditional operator | Enable vLLM n-gram prompt-lookup speculation on copy-heavy text-in text-out routes (refinement, dual-engine adjudication, born-digital extraction); leave it off the image-to-text OCR route and the saturated night batch (EAGLE-3 reports 6.5x at batch 1 collapsing to 1.38x at batch 64) | M2 |
| Prompt caching as an interesting order | A warm prefix is a physical property produced by one request and destroyed by any upstream byte change. Anthropic mechanics that constrain the plan space: caches are model-scoped (every escalation pays a cold cache); minimum cacheable prefix is model-dependent and non-monotonic (512 tokens on Opus 5 and Fable 5.x, 4096 on Haiku 4.5); writes cost 1.25x (5-minute) or 2x (1-hour), reads about 0.1x; break-even is 2 requests at 5 minutes, 3 at 1 hour. Alarm on `cache_read_input_tokens == 0` from day one | M1 |
| Batches versus cache | The 50 percent batch discount stacks with cache reads, but cache hits inside a concurrent batch are best-effort, and the `max_tokens: 0` pre-warm call is rejected inside a batch. A measured fork for the OCR audit, not two free wins | M1 test, M3 decision |
| Circuit breaker | One breaker on two inputs: a one-sided CUSUM on the audit verifier's pass stream from the control arm, with a stated in-control run length; and an immediate trip on the provider's spend-cap 429 | M1 |
| Effect typing (transactions, replaced) | Effect type per step; idempotency keys at the Assembler so a Prefect retry cannot double-apply; git-worktree sandbox and two-phase apply deferred to the first C2 write workload | M0 |
| Label-based access control (not semantic query optimisation) | The Data Class Gate deletes every cloud-containing plan before costing, propagates the label to derived artefacts, and is enforced at a LiteLLM virtual key that cannot reach cloud models | M0 |
| Budget as a rate (Snowflake resource monitors as prior art) | LiteLLM `budget_duration`, `soft_budget`, `tpm/rpm` as mechanism and backstop; an admission function at the soft threshold returning defer, degrade, refuse or ask | M1 |
| Lyapunov drift-plus-penalty (Neely 2010) | A virtual queue Q for the monthly budget, decremented by `budget / hours_remaining` every hour whether or not work ran, incremented by observed spend; each decision minimises `V x (-quality) + Q x cost`, so Q is the price lambda and needs no forecast of an unforecastable workload | M1 |

### 2.7 Feedback and learning

| Source technique | Mechanism here | Milestone |
|---|---|---|
| Bao | Thompson sampling over at most 8 plan hints per task type, Beta posterior on audit-verifier pass per (task type, bucket, hint), cost-aware elimination; restricted to task types with both a sound automatic verifier and at least 500 items per quarter, which at M1 to M6 means OCR only; everything else reads the frozen Capability Matrix | M6 |
| Learned optimisers (Neo, Balsa) as a warning | No learned router before M6; the evidence that learned routers beat rules for one user with a narrow task distribution is absent (RouterEval finds most routers have significant room for improvement; RouteGuard: a deployer rarely knows before shipping whether routing will help) | never before M6 |
| MLFQ demotion | The Capability Matrix minimum tier is a revisable prior; downward revision only on sampled-audit evidence; consecutive-success counters from M1, epsilon-demotion trials at M6 | M6 |
| Tiered JIT (HotSpot) as a design note | Hot path, specialise, guard, deoptimise. At about 3,000 OCR pages a month local inference costs about GBP 3, so a distilled specialist cannot pay for itself; keep the counter table, build no distillation job | none |
| Algorithm portfolios | On the golden 50 run through 2 or 3 tiers, compute the failure-overlap matrix P(arm j fails | arm i fails); if the off-diagonal is near 1 the tiers fail on the same documents and escalation buys nothing for those | M1 |
| ASlib reporting | A private outcome grid: golden 50 x every tier with outcome, cost, latency and plan id; report every policy as the fraction of the gap between single-best and virtual-best closed, with a paired confidence interval | M0 |
| Algorithm configuration (SMAC, irace) reduced to Optuna | One Optuna study per route over at most four numeric knobs that move quality (chunk size, overlap, retrieval k, reranker cut-off), scored by a deterministic verifier, three seeds, 15 sequestered documents opened once; vLLM engine parameters tuned separately for throughput | M3 |
| Successive halving | Optuna's pruner, armed only when an evaluation costs real money or variants exceed about 20 | M3 |
| Profile-guided optimisation | GEPA (Agrawal et al. 2025) via `dspy.GEPA` for the highest-volume task type only (OCR field extraction), after a BootstrapFewShot baseline, on a 30/10/10 split of the golden 50, accepted on the held-out 10 only. Reported 6 to 20 percent over GRPO with up to 35x fewer rollouts and over 10 percent over MIPROv2; its README states 100 to 500 metric evaluations | M3 |
| Nightly canary (control charts, reduced) | Ten fixed golden items per tier under greedy decoding, byte-for-byte diff against the stored reference; a regression test, not a chart. Two Grafana thresholds only | M1 |

---

## 3. The operations-research toolkit that survives

| Decision | Formal problem | Chosen tool | Library | Caveat |
|---|---|---|---|---|
| Represent the user's objective | Multi-objective with a non-convex discrete frontier | Lexicographic with tolerance: hard filters, primary objective, tiebreaks | plain Python | Weighted sums silently lose plans; augmented Chebyshev only if measured payoff justifies it |
| Price quality against money | Multiple-choice knapsack, LP dual | One lambda per objective family from the budget virtual queue | plain Python | Never one global lambda across incommensurable quality metrics |
| Long-run budget cap without a forecast | Lyapunov drift-plus-penalty | Virtual queue driven by wall-clock ticks | plain Python | LiteLLM hard cap stays as backstop |
| Pay for a verifier? | Value of information | EVPI arithmetic at design time | spreadsheet | Only for verifiers costing more than about GBP 0.001 per item |
| How many samples | Sequential Bayesian stopping | Adaptive-Consistency | about 150 lines | Exchangeable draws only; a compute saver, never an accuracy gain |
| Is the lot acceptable | Sequential hypothesis test | Wald's SPRT to decide, Clopper-Pearson to report | scipy | Document is the observation unit; truncate at 100 |
| ETA and deadline risk | Chance constraint | Bootstrap of whole pilot trajectories | numpy | Replaces M/G/1 analytics, which single-user burstiness violates |
| Choose among plans under wrong estimates | Robust discrete optimisation | Min-max regret over three scenarios | plain Python | From M3, when scenario quantiles exist |
| Learn which hint set works | Bernoulli bandit | Thompson sampling, at most 8 arms | about 50 lines or MABWiser | Only with a sound verifier and volume; M6 |
| Tune numeric knobs | Bayesian optimisation | Optuna (TPE, Hyperband pruner) | Optuna | At most four knobs per route; sequestered hold-out |
| Creativity | Quality-diversity search | Generate 20 to 40 local candidates varying persona, constraint and seed; embed; cluster to about 5; quality floor; return one per cluster | sentence-transformers, scikit-learn | The `max_creativity` preset is reserved in the TaskSpec and rejected with an explicit unimplemented error until a workload exists |
| Evaluate a routing policy | Algorithm selection (Rice 1976) | Offline replay on the outcome grid; single-best and virtual-best baselines | plain Python | Only observed trajectories can be scored |

**Rejected OR tools, with the reason each fails here** (so they are not re-proposed): HEFT and list scheduling (chains of 3 to 8 steps with 4 slots; one rule suffices), Hungarian assignment (four slots, nothing to discover), CP-SAT job shop (maintenance surface exceeds saving on three GPUs), Luby restart schedules (LLM retries at fixed prompt are light-tailed Bernoulli trials, not heavy-tailed Las Vegas runs), bid-price revenue management (needs a demand forecast), bandits with knapsacks (regret bounds meaningless at hundreds of decisions a month), Plan Bouquets' worst-case bound (the abort test is a fallible verifier; only the cost half of the bound survives, never the quality half), Eddies (steps do not commute), AIMD (single tenant; obey the provider's rate-limit headers), stream watermarks (submitted tasks have no event-time skew), M/G/1 with priorities (bootstrap instead), multi-objective label-setting DP over the DAG (step quality does not compose along edges; enumerate instead).

---

## 4. Techniques from other software domains

| Origin | Transfer | Verdict |
|---|---|---|
| Content-addressed caching (Bazel, Nix, ccache) | Result cache keyed by input hash and version vector; Prefect cache policies with subtraction | Exact; adopt |
| Tiered JIT with counters (HotSpot) | Hot task types earn specialists; guard and deoptimise | Right shape, wrong scale for this workload; design note only |
| Loop-invariant code motion | Static prefix first, linted | Exact; adopt |
| Strength reduction | Replace model calls with classical code | Exact; the largest saving in the study |
| Multilevel feedback queues (CTSS) | Lanes, demotion of the tier floor on audit evidence | Partial; adopt the schema decision |
| Hedged and tied requests (Dean and Barroso 2013) | Timeout-then-escalate on the interactive lane | Partial: replicas are not interchangeable and the hedge costs money |
| Circuit breakers, bulkheads (Nygard) | LiteLLM budgets and Prefect limits as bulkheads; one CUSUM breaker | Exact |
| Empirical autotuning with wisdom (FFTW, ATLAS, OpenTuner) | Bake off at most 8 candidate plans on the golden 50 per (task type, objective); persist the winner; re-bake on version change | Exact; the correct ancestor of the whole optimiser (unreviewed by the adversarial pass) |
| Incremental computation (Adapton, Salsa) | Key each step on its own artefacts so editing the verifier prompt invalidates verify nodes only; no propagation engine | Partial; adopt the keying rule |
| Concurrent garbage collection | Context compaction off the critical path, uncompacted trajectory kept authoritative, summary validated before swap (Slipstream and Parallel Context Compaction, both 2026, make the same move) | Exact framing for M5 |
| Speculation (branch prediction) | n-gram speculative decoding, load-conditional | Exact at the decode level; speculative planning of agents deferred |
| Dead-code elimination to context pruning | Dropped: liveness is decidable, relevance is a guess with silent failure | Decorative |
| Common-subexpression elimination on free text | Dropped: no equality relation on natural language; exact memoisation on hashes is plain caching | Decorative |
| Kernel fusion to prompt fusion | Dropped as a default: DocETL gains accuracy by decomposing, the opposite direction; fusion is a latency lever on interactive routes only | Often a pessimisation |
| CDN admission (TinyLFU) for a semantic cache | Dropped for M0 to M6: nothing in the workload generates the repeated near-duplicate query stream a semantic cache needs; keep exact-hash caching with verifier-gated writes (Biton and Friedman 2026 argue semantic caching breaks classic cache assumptions) | Not now |

---

## 5. Objectives to levers, with the evidence

Two facts from the current Claude API change the brief. First, `temperature`, `top_p` and `top_k` are removed and return HTTP 400 on Fable 5.x, Opus 5, Opus 4.7/4.8 and Sonnet 5 (they survive on Haiku 4.5 and the 4.6 generation). Second, `thinking.budget_tokens` is rejected; the live lever is `output_config.effort` with five levels, default high. Consequences: decoding parameters are a **local-tier lever only** and belong in a per-model `accepts_sampling_params` field, and the C1 tier is built against `effort`, which also participates in the cache key. Set LiteLLM `drop_params=false` so an unsupported parameter fails loudly instead of silently turning a creative route into a greedy one.

| Objective | Levers that help | Levers that do not, or hurt | Measurement |
|---|---|---|---|
| Minimise cost | Local first by the cascade rule; strength reduction; exact memoisation; static-prefix caching; Batches for `deadline >= 1h`; effort low or medium by default with escalation earned by a failed verification; Adaptive-Consistency; batch occupancy on local GPUs (the 20x swing) | k-item batch prompting (prefix caching gets the shared-prefix saving without the accuracy risk); prompt compression on local tiers (marginal token cost near zero there); a learned router | cost per verified item per (task type, tier) |
| Maximise speed | Lane separation by card; tensor parallel over the NVLink pair for interactive latency; n-gram speculation on copy-heavy text routes at low batch; chunked prefill (on by default); shallow engine queue; timeout-then-escalate | Disaggregated prefill/decode (needs a fleet); Skeleton-of-Thought (costs more tokens on a GPU-bound box already saturated by continuous batching); speculation under a saturated batch (sign flips) | P95 time to first token on the interactive lane; items per second on the batch lane |
| Maximise accuracy | Higher tier; more samples only up to the verifier-derived N_max; effort high or above on reasoning-heavy routes; decomposition (context rot makes input length an accuracy variable: Hong, Troynikov and Huber 2025); GEPA-optimised prompts; screener-then-adjudicator verification | Self-refine loops without an external signal; process reward models (per-stage acceptance tests in the DBVR template do the same job for free); Mixture-of-Agents (6 to 9x cost, no instrument to measure gain here); Tree-of-Thoughts (value models are neither admissible nor calibrated) | audit pass rate with document-level interval; Snell et al. 2024 report 4x efficiency from difficulty-adaptive allocation, uncertain citation |
| Maximise factuality | Retrieval on local tiers by default with a deterministic coverage check (required anchors present) before escalating to long context; document citations with `cited_text` and locations as a free fabricated-quote prefilter (incompatible with structured output format, a hard plan-space constraint); semantic entropy (Farquhar et al. 2024) at M5 with a sample floor of about 5 and the threshold recalibrated per model snapshot; abstention as a plan terminal into a review queue | Chain-of-Verification as a build (1 + k calls, cache reuse disabled by design; keep only its rule that a checker must not see the draft); atomic-fact scoring by an LLM judge as the primary signal | fabricated-quote rate; judge-human agreement |
| Maximise creativity | Generate many locally at raised temperature or min-p (Nguyen et al. 2024), cluster, return representatives above a quality floor | Temperature as "the creativity knob" (Peeperkorn et al. 2024: weak correlation with novelty, none with cohesion or typicality); any scalarised creativity score inside the optimiser (no calibrated verifier exists; proxies such as distinct-n and homogenisation metrics are not verifiers) | none yet; reserve the enum, implement nothing |

Difficulty estimation is weaker and less important than the cardinality analogy implies: errors do not compound over 3 to 8 sequential steps the way join estimates do, and a pilot measures what a predictor would guess. Cascades beat routers whenever verification is cheap relative to generation, and OCR has cheap non-LLM verifiers, so **the OCR workload is a cascade, not a router** (AutoMix is the canonical ex-post design; FrugalGPT the canonical cascade with scorer).

---

## 6. Pre-built components

Verdicts are from the inventory lens and corrected by the refutation pass. "Verified" means read from the official page in this study; "unverified" means recalled and to be checked before use.

| Component | Role | Verdict | Notes |
|---|---|---|---|
| LiteLLM Proxy and Router | Gateway mechanics | ADOPT | Verified: strategies `simple-shuffle`, `least-busy`, `latency-based-routing`, `cost-based-routing`, `rate-limit-aware`, `usage-based-routing`, `custom`; ordered fallbacks; cooldowns; retries per error type; per-deployment rpm/tpm; `enable_pre_call_checks` filters by context window (the "decompose if over local context" guard, already built); `deployment_affinity_ttl_seconds` (prefix-cache affinity); Redis cache; `budget_duration` and `soft_budget`; tag routing; Anthropic pass-through for Message Batches. `custom` is the integration point: your optimiser decides, LiteLLM executes |
| Prefect 3 | Orchestration and result cache | ADOPT | Verified: cache policies `INPUTS`, `TASK_SOURCE`, `FLOW_PARAMETERS`, composable with `+` and subtraction; global concurrency limits. Unverified and load-bearing: `pause_flow_run` with `wait_for_input` for approvals |
| vLLM | Local serving | ADOPT | Prefix caching and chunked prefill on by default (knowledge to May 2026; verify with `vllm serve --help`); n-gram speculation; sleep mode level 1 needs CPU RAM at least the weight size; priority scheduling UNVERIFIED and load-bearing for M2 |
| vllm-project/semantic-router | Classifier and policy front-end, semantic cache | TRIAL | Verified: v0.3 "Themis" released 2026-06-05, Apache-2.0, 5.7k stars. Risk: an Envoy ext-proc shaped deployment beside, not behind, LiteLLM |
| TensorZero | Gateway, evaluation, optimisation flywheel | AVOID as dependency, MINE as design | Verified: archived read-only 2026-06-12 |
| Palimpzest with Abacus | Cost-based optimiser for semantic operator pipelines | MINE, TRIAL at M3 | pip `palimpzest`; Abacus optimises quality, cost or latency subject to constraints and estimates from validation examples, priors and a judge; reports 10.8x cheaper, 3.4x faster than the next best |
| DocETL with MOAR | Agentic rewrites for document pipelines | MINE, TRIAL at M3 | pip `docetl`; MOAR searches 30+ rewrite directives with bandits; reports 27 percent accuracy gain or parity at 55 percent cost |
| LOTUS | Semantic operators with accuracy guarantees against a gold algorithm | MINE | pip `lotus-ai`; calibrated cascades |
| DSPy and GEPA | Prompt compilation | ADOPT at M3 | `dspy.GEPA`, `dspy.Evaluate`; BootstrapFewShot as baseline; MIPROv2 free fallback |
| Optuna | Numeric knob tuning | ADOPT at M3 | TPE plus Hyperband pruner |
| OCRmyPDF, pdfplumber | Born-digital skip, text statistics | ADOPT at M1 | OCRmyPDF admits it cannot detect an invisible bad OCR layer; add the dictionary-coverage score |
| Langfuse | Traces, scores, datasets, experiments | ADOPT | Unresolved whether its evaluators serve as a Verifier Library or only as a score sink |
| MABWiser or 50 lines of Python | Thompson sampling | LATER (M6) | Maintenance status unchecked |
| OR-Tools CP-SAT, HiGHS, pymoo, BoTorch | Heavy optimisation | AVOID for now | No decision in M1 to M6 needs them |
| GPTCache, semantic caches | Near-duplicate caching | AVOID for now | No repeated near-duplicate stream exists in this workload |
| SetFit, embedding classifiers | Intent classification | NOT NEEDED | Explicit tag plus keyword table binds; kNN only as a suggestion |
| Anthropic platform | Batches (50 percent, stacks with cache reads), prompt caching (5-minute and 1-hour), `effort`, structured outputs, citations | ADOPT | Prices from a vendor reference dated 2026-06-24; re-read the pricing page before quoting numbers |

**Net build list** after adopting the above: TaskSpec and Data Class Gate; Intake statistics and difficulty buckets; the sound-rule rewriter and template linter; the plan table with enumerate-and-rank; the Statistics Store and `plan_trace`; the Verifier Library with 2x2 tables and defect injection; the cascade and sampling controllers; the Budget Governor's virtual queue and admission function; the two-lane Scheduler with residency lookahead and deployment profiles; the audit (SPRT) and canary jobs; the EXPLAIN view. Everything else is glue.

---

## 7. Dropped mappings

So they are not re-proposed. Reasons are the adversarial lenses' reasons, condensed.

| Dropped | Why |
|---|---|
| Cole and Graefe choose-plan operators | Compilation is a free table lookup; nothing to amortise; would create a second place where routing lives |
| Decorrelation as batch prompting | Batching changes semantics; prefix caching beats prompt-level batching for every batch under ten, exactly |
| Materialised views with incremental maintenance | No delta rule exists; what remains is memoisation with dependency keys |
| Multi-objective DAG dynamic programming | Quality does not compose along edges; enumerate instead |
| Hungarian assignment, HEFT, CP-SAT job shop | Four slots and short chains; greedy suffices |
| Lagrangian dual prices as a separate mechanism | The virtual queue already produces the price |
| Bandits with knapsacks, WISERouter adoption | Volume three orders of magnitude below where regret bounds mean anything |
| Plan Bouquets bound | The abort test is a fallible verifier; the quality half of the bound is gone |
| Eddies | Steps do not commute; the guard chain is microseconds per filter, so ordering cannot matter |
| Luby restarts | Retries at a fixed prompt are light-tailed |
| Index advisor for distillation | The answer is "no" at this scale; one spreadsheet cell |
| Hybrid LLM quality-gap encoder | Needs thousands of in-distribution paired labels that expire on each model release |
| Chain-of-Verification as a build | 1 + k uncached calls; citations API is a cheaper signal |
| Mixture-of-Agents | 6 to 9x cost with no instrument to measure the benefit |
| Semantic-cache admission (TinyLFU) | No near-duplicate stream in the workload |
| Llumnix migration, disaggregated prefill/decode | Cluster mechanisms with no form on three cards |
| Energy as a plan objective | A GPU-second costs three orders of magnitude less than one cloud call; fix one measured power cap and report a flat rate |
| Dataflow watermarks | Submitted tasks have no event-time skew |
| AIMD | Single tenant; obey provider headers |
| Audit sample size as a plan variable | Subsumed by value of information and the SPRT; charge audit spend to the same budget line |
| TextGrad, OPRO, PromptBreeder, ProTeGi as builds | Superseded by GEPA on cost structure; OPRO replaced by null and degraded controls in the harness |
| Skeleton-of-Thought | No latency to buy on a GPU-bound box saturated by continuous batching |

**Not found in the literature** (medium-confidence negatives given the degraded search): an optimiser that searches the joint plan space (decomposition x tier x samples x verifier x batching x caching x prompt variant x decoding) under a user-stated objective; a cost model that composes through decomposition; a physical-property and enforcer formalism for AI plans including GPU residency; a published Bao-style bandit over LLM plan hints; an LLM-side hedged-request implementation; a semantic-operator system that re-plans mid-run on observed statistics; a clean ablation showing hand-written rules match learned routers. Under the novelty protocol these are **NEEDS MORE RESEARCH**, not "novel", until a full web sweep confirms them.

---

## 8. Consolidated citations

Only works cited above. Status: V = verified this study, C = corrected (fields below are the corrected ones), U = uncertain (exists but a field unconfirmed), R = recalled and not located.

| Ref | Status | Citation |
|---|---|---|
| Sclar et al. 2024 | V | Sclar, Choi, Tsvetkov, Suhr. Quantifying Language Models' Sensitivity to Spurious Features in Prompt Design. ICLR 2024. arxiv.org/abs/2310.11324 |
| Leis et al. 2015 | V | Leis, Gubichev, Mirchev, Boncz, Kemper, Neumann. How Good Are Query Optimizers, Really? PVLDB 2015. doi:10.14778/2850583.2850594 |
| Palimpzest 2024 | V | Liu, Russo, Cafarella et al. A Declarative System for Optimizing AI Workloads. arXiv 2405.14696; Palimpzest, CIDR 2025 |
| Abacus 2025 | V | Russo, Liu, Sudhir, Vitagliano, Cafarella, Kraska. Abacus: A Cost-Based Optimizer for Semantic Operator Systems. arXiv 2505.14661; VLDB 2026 stated on arXiv |
| LOTUS 2024 | V | Patel, Jha, Pan, Guestrin, Zaharia et al. Semantic Operators: A Declarative Model for Rich, AI-based Data Processing. arXiv 2407.11418 |
| DocETL 2024 | V | Shankar, Chambers, Shah, Parameswaran, Wu. DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing. arXiv 2410.12189; VLDB 2025 stated on repo |
| MOAR 2025 | V | Wei, Shankar, Zeighami et al. Multi-Objective Agentic Rewrites for Unstructured Data Processing. arXiv 2512.02289; VLDB 2026 stated on repo |
| SemBench 2025 | V | Lao, Zimmerer, Ovcharenko et al. SemBench: A Benchmark for Semantic Query Processing Engines. arXiv 2511.01716; VLDB 2026 |
| Larch 2026 | V | Zhao, Liskowski, Li et al. Larch: Learned Query Optimization for Semantic Predicates. arXiv 2606.07923 |
| SemBaker 2026 | V | Dong, Wang. From Interpretation to Compilation: A Compilation-Based Execution Engine for Semantic Operators. arXiv 2608.06677 |
| Kalypso 2026 | V | Son, Islam, Cao et al. Kalypso: Relational LLM Serving. arXiv 2607.23815 |
| Aryn 2024 | C | Anderson, Fritz, Lee, Li, Lindblad, Lindeman, Meyer, Parmar et al. The Design of an LLM-powered Unstructured Analytics System. arXiv 2409.00847 |
| ZenDB 2024 | V | Lin, Hulsebos, Ma, Shankar et al. Towards Accurate and Efficient Document Analytics with Large Language Models. arXiv 2405.04674 |
| Liu et al. 2024 (relational) | C | Liu, Biswal, Kamsetty, Cheng, Schroeder, Patel, Cao, Mo et al. Optimizing LLM Queries in Relational Data Analytics Workloads. arXiv 2403.05821 |
| FrugalGPT 2023 | V | Chen, Zaharia, Zou. FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance. arXiv 2305.05176 |
| AutoMix 2023 | V | Aggarwal, Madaan, Anand et al. AutoMix: Automatically Mixing Language Models. arXiv 2310.12963 |
| RouteLLM 2024 | V | Ong, Almahairi, Wu, Chiang et al. RouteLLM: Learning to Route LLMs with Preference Data. arXiv 2406.18665 |
| Hybrid LLM 2024 | V | Ding, Mallick, Wang et al. Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing. ICLR 2024. arxiv.org/abs/2404.14618 |
| RouterBench 2024 | V | Hu, Bieker, Li et al. RouterBench: A Benchmark for Multi-LLM Routing System. arXiv 2403.12031 |
| RouterEval 2025 | V | Huang, Ling, Lin et al. RouterEval: A Comprehensive Benchmark for Routing LLMs. arXiv 2503.10657 |
| RouteGuard 2026 | V | Sun, Yang. RouteGuard: Certifying Routing Gain in LLM Multi-Agent Systems. arXiv 2608.07583 |
| Moslem and Kelleher 2026 | V | Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey. arXiv 2603.04445 |
| WISERouter 2026 | V | Li, Gao, Lakshmanan. WISERouter: LLM Routing with Workload Budget Constraint. arXiv 2607.23765 |
| UniScale 2026 | C | Huang, Wang, Kong, Shi, Hou, Xu, Dai, Yu et al. UniScale: Adaptive Unified Inference Scaling. arXiv 2605.30898 |
| Streaming Model Cascades 2026 | V | Liskowski, Schmaus. Streaming Model Cascades for Semantic SQL. arXiv 2604.00660 |
| Snell et al. 2024 | U | Snell, Lee, Xu, Kumar. Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters. arXiv 2408.03314 |
| Brown et al. 2024 | U | Brown, Juravsky, Ehrlich et al. Large Language Monkeys: Scaling Inference Compute with Repeated Sampling. arXiv 2407.21787 |
| Aggarwal et al. 2023 | U | Aggarwal, Madaan, Yang, Mausam. Let's Sample Step by Step: Adaptive-Consistency for Efficient Reasoning and Coding with LLMs. EMNLP 2023. arxiv.org/abs/2305.11860 |
| Zhao et al. 2025 | U | Zhao, Awasthi, Gollapudi. Sample, Scrutinize and Scale: Effective Inference-Time Search by Scaling Verification. arXiv 2502.01839 |
| Huang et al. 2024 | U | Huang et al. Large Language Models Cannot Self-Correct Reasoning Yet. ICLR 2024. arxiv.org/abs/2310.01798 |
| Zheng et al. 2023 | V | Zheng, Chiang, Sheng et al. Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena. arXiv 2306.05685 |
| Farquhar et al. 2024 | V | Farquhar, Kossen, Kuhn, Gal. Detecting hallucinations in large language models using semantic entropy. Nature 630, 625-630. doi:10.1038/s41586-024-07421-0 |
| Dhuliawala et al. 2023 | V | Chain-of-Verification Reduces Hallucination in Large Language Models. arXiv 2309.11495 |
| Wang et al. 2024 (MoA) | V | Wang, Wang, Athiwaratkun et al. Mixture-of-Agents Enhances Large Language Model Capabilities. arXiv 2406.04692 |
| Yao et al. 2023 | V | Tree of Thoughts: Deliberate Problem Solving with Large Language Models. NeurIPS 2023. arxiv.org/abs/2305.10601 |
| Peeperkorn et al. 2024 | V | Peeperkorn, Kouwenhoven, Brown, Jordanous. Is Temperature the Creativity Parameter of Large Language Models? arXiv 2405.00492 |
| Nguyen et al. 2024 | V | Nguyen, Baker, Neo et al. Turning Up the Heat: Min-p Sampling for Creative and Coherent LLM Outputs. arXiv 2407.01082 |
| De Sabbata et al. 2024 | V | Rational Metareasoning for Large Language Models. arXiv 2410.05563 |
| Hong, Troynikov, Huber 2025 | V | Context Rot: How Increasing Input Tokens Impacts LLM Performance. Chroma technical report. trychroma.com/research/context-rot |
| Chen, Zaharia, Zou 2023 | C | How Is ChatGPT's Behavior Changing over Time? arXiv 2307.09009 |
| Kwon et al. 2023 | V | Efficient Memory Management for Large Language Model Serving with PagedAttention. SOSP 2023. arxiv.org/abs/2309.06180 |
| Zheng et al. 2024 (SGLang) | V | SGLang: Efficient Execution of Structured Language Model Programs. arXiv 2312.07104 |
| Agrawal et al. 2024 (Sarathi-Serve) | V | Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve. arXiv 2403.02310 |
| Agrawal et al. 2024 (Vidur) | V | Vidur: A Large-Scale Simulation Framework for LLM Inference. arXiv 2405.05465 |
| Fu et al. 2024 | V | Fu, Zhu, Su, Qiao, Stoica, Zhang. Efficient LLM Scheduling by Learning to Rank. arXiv 2408.15792 |
| Zhong et al. 2024 (DistServe) | V | DistServe: Disaggregating Prefill and Decoding for Goodput-optimized LLM Serving. arXiv 2401.09670 |
| Qin et al. 2024 (Mooncake) | V | Mooncake: A KVCache-centric Disaggregated Architecture for LLM Serving. arXiv 2407.00079 |
| Li et al. 2025 (EAGLE-3) | V | EAGLE-3: Scaling up Inference Acceleration of Large Language Models via Training-Time Test. arXiv 2503.01840 |
| Leviathan et al. 2023 | V | Fast Inference from Transformers via Speculative Decoding. ICML 2023. arxiv.org/abs/2211.17192 |
| Lin et al. 2024 (Parrot) | V | Parrot: Efficient Serving of LLM-based Applications with Semantic Variable. OSDI 2024. arxiv.org/abs/2405.19888 |
| Luo et al. 2025 (Autellix) | V | Autellix: An Efficient Serving Engine for LLM Agents as General Programs. arXiv 2502.13965 |
| Stojkovic et al. 2024 | V | DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency. arXiv 2408.00741 |
| Chen et al. 2026 (Slipstream) | V | Slipstream: Trajectory-Grounded Compaction Validation for Long-Horizon Agents. arXiv 2605.08580 |
| Cim et al. 2026 | V | Parallel Context Compaction for Long-Horizon LLM Agent Serving. arXiv 2605.23296 |
| Biton and Friedman 2026 | V | From Exact Hits to Close Enough: Semantic Caching for LLM Embeddings. arXiv 2603.03301 |
| Agrawal et al. 2025 (GEPA) | V | GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning. arXiv 2507.19457; ICLR 2026 |
| Khattab et al. 2023 (DSPy) | V | DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines. arXiv 2310.03714 |
| Opsahl-Ong et al. 2024 (MIPROv2) | V | Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs. arXiv 2406.11695 |
| Pan et al. 2024 (LLMLingua-2) | V | LLMLingua-2: Data Distillation for Efficient and Faithful Task-Agnostic Prompt Compression. arXiv 2403.12968 |
| Cheng, Kasai, Yu 2023 | V | Batch Prompting: Efficient Inference with Large Language Model APIs. arXiv 2301.08721 |
| Ning et al. 2023 | V | Skeleton-of-Thought: Prompting LLMs for Efficient Parallel Generation. arXiv 2307.15337 |
| Jeong et al. 2024 | V | Adaptive-RAG: Learning to Adapt Retrieval-Augmented LLMs through Question Complexity. arXiv 2403.14403 |
| Yan et al. 2024 (CRAG) | C | Yan, Gu, Zhu, Ling. Corrective Retrieval Augmented Generation. arXiv 2401.15884 |
| Sellis 1988 | V | Multiple-query optimization. ACM TODS. doi:10.1145/42201.42203 |
| Cao and Irani 1997 | V | Cost-aware WWW proxy caching algorithms (GreedyDual-Size). USENIX |
| Dutt and Haritsa 2014 | V | Plan bouquets: query processing without selectivity estimation. SIGMOD. doi:10.1145/2588555.2588566 |
| Avnur and Hellerstein 2000 | V | Eddies: continuously adaptive query processing. SIGMOD. doi:10.1145/342009.335420 |
| Kabra and DeWitt 1998 | V | Efficient mid-query re-optimization of sub-optimal query execution plans. SIGMOD |
| Markl et al. 2004 | V | Robust query processing through progressive optimization. SIGMOD |
| Stillger et al. 2001 | V | LEO: DB2's LEarning Optimizer. VLDB |
| Marcus et al. 2021 | V | Bao: Making Learned Query Optimization Practical. SIGMOD. doi:10.1145/3448016.3452838 |
| Hellerstein, Haas, Wang 1997 | V | Online aggregation. SIGMOD |
| Doshi et al. 2023 (Kepler) | V | Kepler: Robust Learning for Parametric Query Optimization. SIGMOD 2023 |
| Borzsonyi, Kossmann, Stocker 2001 | V | The Skyline Operator. ICDE |
| Chaudhuri and Narasayya 1997 | V | An Efficient Cost-Driven Index Selection Tool for Microsoft SQL Server. VLDB |
| Luo et al. 2004 | V | Toward a progress indicator for database queries. SIGMOD |
| Howard 1966 | V | Information Value Theory. IEEE Trans. Systems Science and Cybernetics. doi:10.1109/tssc.1966.300074 |
| Wald 1945 | V | Sequential Tests of Statistical Hypotheses. Annals of Mathematical Statistics |
| Clopper and Pearson 1934 | V | The Use of Confidence or Fiducial Limits Illustrated in the Case of the Binomial. Biometrika |
| Hanley and Lippman-Hand 1983 | V | If Nothing Goes Wrong, Is Everything All Right? (the rule of three). JAMA |
| Neely 2010 | V | Stochastic Network Optimization with Application to Communication and Queueing Systems. Morgan and Claypool |
| Talluri and van Ryzin 1998 | V | An Analysis of Bid-Price Controls for Network Revenue Management. Management Science |
| Luby, Sinclair, Zuckerman 1993 | V | Optimal Speedup of Las Vegas Algorithms. Information Processing Letters |
| Kouvelis and Yu 1997 | V | Robust Discrete Optimization and Its Applications. Kluwer |
| Mouret and Clune 2015 | V | Illuminating Search Spaces by Mapping Elites. arXiv 1504.04909 |
| Jamieson and Talwalkar 2016 | V | Non-stochastic Best Arm Identification and Hyperparameter Optimization. AISTATS |
| Akiba et al. 2019 | V | Optuna: A Next-generation Hyperparameter Optimization Framework. KDD |
| Rice 1976 | R | The Algorithm Selection Problem. Advances in Computers 15 |
| Xu et al. 2008 | R | SATzilla: Portfolio-based Algorithm Selection for SAT. JAIR |
| Gomes and Selman 2001 | R | Algorithm Portfolios. Artificial Intelligence |
| Russell and Wefald 1991 | R | Principles of Metareasoning. Artificial Intelligence |
| Zilberstein 1996 | R | Using Anytime Algorithms in Intelligent Systems. AI Magazine |
| Topcuoglu et al. 2002 | R | Performance-Effective and Low-Complexity Task Scheduling for Heterogeneous Computing (HEFT). IEEE TPDS |
| Badanidiyuru et al. 2013 | R | Bandits with Knapsacks. FOCS |
| Dyer 1984 | R | An O(n) Algorithm for the Multiple-Choice Knapsack Linear Program. Mathematical Programming |
| Dean and Barroso 2013 | V | The Tail at Scale. CACM. doi:10.1145/2408776.2408794 |
| Dean and Ghemawat 2004 | V | MapReduce: Simplified Data Processing on Large Clusters. OSDI |
| Corbato et al. 1962 | V | An Experimental Time-Sharing System (CTSS). AIEE-IRE Spring Joint Computer Conference |
| Frigo and Johnson 1998 | V | FFTW: An Adaptive Software Architecture for the FFT. ICASSP |
| Ansel et al. 2014 | V | OpenTuner: An Extensible Framework for Program Autotuning. PACT |
| Hammer et al. 2014 | V | Adapton: Composable, Demand-Driven Incremental Computation. PLDI |
| Einziger and Friedman 2014 | V | TinyLFU: A Highly Efficient Cache Admission Policy. IEEE PDP |
| Nygard 2007 | V | Release It! Pragmatic Bookshelf |
| Paleczny, Vick, Click 2001 | V | The Java HotSpot Server Compiler. USENIX JVM Symposium |
| LiteLLM docs 2026 | V | docs.litellm.ai/docs/routing |
| Prefect 3 caching docs 2026 | V | docs.prefect.io/v3/concepts/caching |
| vllm-project/semantic-router | V | github.com/vllm-project/semantic-router (v0.3, 2026-06-05) |
| TensorZero | V | github.com/tensorzero/tensorzero (archived 2026-06-12) |
| gepa-ai/gepa | V | github.com/gepa-ai/gepa |
| Anthropic pricing and API reference | V | platform.claude.com/docs/en/about-claude/pricing (vendor reference dated 2026-06-24 in this study) |
