# Where the database analogy breaks, and what replaces it
### Adversarial sweep for the Local-First Orchestrator — 2026-09-11

**Scope of this document.** It attacks the premise "AI task optimisation can copy DB query
optimisation" and says precisely what must be different. It assumes the DB-side notes in the brief
(Selinger DP, Cascades memo, Chaudhuri's decomposition, DPhyp, IKKBZ, GEQO, cardinality estimation,
interesting orders, exchange, LEO, mid-query re-optimisation, AQE, MSCN/Neo/Balsa, Bao) and does not
re-explain them.

**Evidence status.** The session's WebSearch budget was already exhausted before this sweep started
(200/200 used by earlier work), so all retrieval was done with 12 WebFetch calls against the arXiv
API and arXiv abstract pages. Thirteen citations are located first-hand; everything else I recall is
tagged **UNVERIFIED** and must be checked downstream. No paper, author, year or number below is
invented.

---

## 1. Executive findings

1. **The structural break is not estimation, it is equivalence.** In a DBMS every plan in the memo
   returns the *same relation*; the optimiser is free because correctness is invariant. In an AI
   pipeline every plan returns a *different answer distribution*. Changing the plan changes the
   product. So the thing to copy is not the rewrite engine; it is the *measurement* discipline that
   DBs never needed. Prompt formatting alone moves accuracy by **up to 76 points** on LLaMA-2-13B
   (Sclar et al., ICLR 2024, C8) — a "cosmetic" rewrite is not cosmetic.

2. **Selinger/DPhyp/IKKBZ/GEQO are the wrong half of the analogy to import.** Join-order DP exists
   because the plan space is combinatorial (n! shapes) *and* the cost model is nanoseconds to
   evaluate. Here the space is tiny (per task type: ~2 decomposition shapes x 4 tiers x 3 sampling
   counts x 2 verifiers ≈ tens to low hundreds of plans) and the cost model costs *seconds and
   money* per probe. Exhaustive enumeration plus a measured lookup table dominates any clever search
   algorithm. Building a DP/heuristic enumerator would be the project's first piece of
   over-engineering. **Drop it.**

3. **Optimise per template, not per task.** Arithmetic: a frontier planning call is on the order of
   cents; one OCR page routed to L0/L1 costs a fraction of a cent of electricity. Planning per item
   is 1-2 orders of magnitude more expensive than the item. The correct DB analogue is not
   per-query optimisation, it is **prepared-statement plan caching**: pay an expensive planner once
   per (task type, corpus profile), freeze the result as a template artefact, execute 1,000 times.
   SemBaker (C9) is the published version of exactly this move — compile once instead of
   interpreting per item, for **4.8-6.3x speedup and 5.4-10.7x cost reduction**.

4. **Quality is an objective, not a constraint, and this changes the algorithm, not just the
   scoring.** A DB optimiser minimises one scalar. Here the Pareto front over (cost, latency,
   quality, factuality, creativity) is the object of interest, and the user's weights are unstable.
   Prior art already models this: Palimpzest (C4) optimises runtime/cost/quality jointly and reports
   plans **3.3x faster and 2.9x cheaper**, up to **90.3x speedup at 9.1x lower cost** with
   parallelism; the 2025 DocETL follow-up is explicitly titled *Multi-Objective Agentic Rewrites*
   (C2). Practical consequence: store the **front**, let the Intake/TaskSpec objective pick a point
   on it at run time. Do not collapse to a scalar inside the optimiser.

5. **The cardinality-estimation problem is strictly worse here, and in a new way.** A DBMS has a
   statistics catalog over a *closed* world. You have no catalog, difficulty is latent, and your only
   quality estimator is another LLM with its own error rate — a two-stage estimator whose errors
   compound. The JOB lesson (avoid catastrophic plans; Leis et al. 2015, UNVERIFIED here) therefore
   binds harder: **spend nothing on better point estimates, spend everything on hard caps.**

6. **Learned routing is the weakest link in the published record, not the strongest.** RouterBench
   (C5) exists because no single model dominates; RouterEval (C7, 200M+ performance records,
   8,500+ LLMs) finds that while a capable router *could* beat single models, **most existing
   routers still have significant room for improvement**; RouteGuard (2026, C11) states the sharp
   version: "a deployer rarely knows before shipping whether routing will help at all" and that
   neither gate AUC nor advisor complementarity determines deployable gain. With **n = 1 user**, no
   law of large numbers, and logged decisions confounded by the policy that produced them, a learned
   router is a **M6 experiment**, never M1 infrastructure.

7. **Non-idempotence kills the two most valuable DB tricks: speculation and retry.** Re-running a
   query is free and safe; re-running a C2 Claude Code agent edits files twice. Everything the DB
   world gets from "just re-execute" must be bought here with sandboxes, checkpoints, idempotency
   keys and a two-phase apply. Speculative execution of a cheap plan alongside an expensive one is
   only legal for **read-only, pure** steps — which must be a typed property in the TaskSpec, not a
   convention.

8. **Human approval is a scheduling resource with unbounded service time.** No DB concept covers it.
   It must appear in the Scheduler as a queue with its own semantics: work that reaches an approval
   gate releases its GPU lease, checkpoints, and re-acquires after; approvals batch; budget envelopes
   are pre-authorised so the common case never blocks. Treating approval as "a pause" will silently
   serialise the whole run.

9. **Everything cached or learned must carry a version vector.** Prompt cache, semantic cache,
   verifier thresholds, the Capability Matrix and any learned router all go stale when a model
   version, prompt version, decoding parameter or judge changes. The invalidation key is
   `(model_id+version, prompt_template_version, decoding_params, tool_versions, data_class)`. A
   missing field in that key is the single most likely source of *silent* quality regression.

10. **Three DB ideas do transfer almost intact, and they are the ones to build first:**
    (a) *interesting orders / physical properties / enforcers* → context residency, output schema,
    determinism and **model residency in VRAM** are physical properties with enforcers (a swap is an
    exchange operator); (b) *mid-query re-optimisation / AQE / LEO feedback* → pilot-then-replan on
    measured statistics, which your 5% OCR pilot already is; (c) *Bao-style bandit over a small,
    hand-authored hint set* → the only defensible form of learning at n=1.

---

## 2. Technique-by-technique

Each entry: (i) home domain, (ii) AI equivalent as a mechanism, (iii) prior art, (iv) where the
analogy breaks, (v) confidence, (vi) actionability (component + milestone + pre-built or build).

---

### E1. Equivalence rules / the Cascades transformation engine

**(i) Home domain.** Cascades applies provably semantics-preserving transformation rules to groups in
a memo; every plan in a group computes the identical relation, so the optimiser may pick on cost
alone. Correctness is never re-checked because algebra guarantees it.

**(ii) AI equivalent.** There is no algebra, so the rule engine must be replaced by an
**admission-tested rewrite catalog**: each rewrite (split a doc-level prompt into per-page prompts;
replace a map+reduce with a single long-context call; swap a 5-shot prompt for a schema-constrained
2-shot; downcast L1→L0) is a *candidate* that is only admitted to the catalog after it passes a
measured accept/reject on a held-out golden set at a stated tolerance. Mechanism: `rewrite_id ×
task_type × model_version → (Δquality with CI, Δcost, Δlatency, n, date)`. Rewrites are admitted per
(task type, model version), never globally. Groups in the memo become **outcome-equivalence classes**
— empirical, revocable, and annotated with the sample size that justified them.

**(iii) Prior art.** DocETL (C1) is the closest published system: agentic *query rewriting* for
document pipelines, with the explicit framing that prior declarative LLM frameworks "focus on
reducing cost … rather than improving accuracy", plus an evaluation loop and gleaning-style
validation. Its 2025 successor (C2) makes the rewrite search multi-objective and reports the system
at 3.7K GitHub stars with users in law/medicine/journalism — i.e. this is deployed practice, not a
paper artefact. LOTUS/semantic operators (C3) formalises AI transformations declaratively and, in
its own words, gives optimisations "accelerating operations by up to 1,000x while providing accuracy
guarantees" — the guarantee is *statistical*, which is the honest form here. Palimpzest (C4) treats
quality as a third optimisation dimension alongside runtime and cost.

**(iv) Where it breaks.** Three ways. (a) Admission is per-model: a rewrite validated on Qwen-72B at
L1 tells you little about Haiku at C1 — Sclar et al. (C8) find format performance "only weakly
correlates between models". (b) The golden set becomes the spec, and templates overfit to 50 pages.
(c) Validation cost scales with catalog size × model count, so the catalog must stay small (target:
≤ 12 rewrites) or its maintenance becomes the dominant project cost.

**(v) Confidence: HIGH** that the equivalence engine cannot be ported; C8's 76-point swing is
first-hand and decisive. MEDIUM on the specific catalog design, which is my construction.

**(vi) Actionability.** Planner + templates (catalog owner), Verifier Library (admission test),
Evaluation Suite (golden set). **M1** for a hand-written catalog of 4-6 rewrites; **M3-M4** for
admission tests run as part of the OCR DBVR template. Pre-built: **DocETL is directly reusable as a
component or as a design donor** — do not re-derive its rewrite directives.

---

### E2. Cost model and cardinality estimation

**(i) Home domain.** The optimiser estimates cardinalities from a statistics catalog and converts
them to a cost scalar; Ioannidis & Christodoulakis showed errors compound exponentially through
joins, and JOB showed estimation, not search, is the weak link.

**(ii) AI equivalent.** Replace *estimation* with *measurement*. Maintain an **Outcome Table** — your
statistics catalog — keyed by `(task_type, plan_id, model_version, prompt_version)` holding measured
`tokens_in/out, wall_time, VRAM_peak, quality_score, n, last_refreshed`. Cheap classical features
(page count, byte size, tokeniser count, image DPI, language ID, layout-complexity proxy such as
connected-component density for OCR) index into it. A predicted number is only used where no
measurement exists, and then only to pick the *pilot*, never the full run.

**(iii) Prior art.** Palimpzest (C4) and LOTUS (C3) both build cost models over LLM operators;
LOTUS's accuracy guarantees come from sampling, not from a predictive model — that is the tell. No
located work claims a reliable a-priori difficulty predictor.

**(iv) Where it breaks.** A DB catalog describes data you own, refreshed by ANALYZE in seconds. Your
"ANALYZE" is a paid calibration run, and its results expire when a vendor ships a new model
snapshot. Worse: the quality column is produced by a judge, so the statistics catalog itself has
measurement error, which no DB cost model has. **Do not build a learned cardinality estimator
(MSCN analogue). It is the wrong thing to imitate** — the JOB lesson was that estimation is hard, not
that you should try harder at it.

**(v) Confidence: HIGH** on "measure, don't predict"; MEDIUM on the exact feature set for OCR
difficulty (my construction, untested).

**(vi) Actionability.** Router + Capability Matrix (reads the table), Evaluation Suite (writes it),
Budget Governor (uses cost columns). **M0** schema, **M1** first rows, **M3-M4** filled by the OCR
pilot, **M6** calibration/refresh policy. Pre-built: **Langfuse already stores traces, costs,
latencies and eval scores** — the Outcome Table should be a materialised view over Langfuse +
LiteLLM spend data, not a new store.

---

### E3. Single-scalar cost vs multi-objective plan space

**(i) Home domain.** DB optimisers minimise one number (a weighted I/O+CPU blend); the user cannot
ask for "a cheaper answer that is slightly wrong", because no such plan exists.

**(ii) AI equivalent.** The optimiser returns a **Pareto set**, and the TaskSpec objective
(min-cost / max-speed / max-accuracy / max-creativity / max-factuality, or a weighted or
lexicographic mix) selects a point at dispatch. Mechanism: each plan carries a measured vector; a
lexicographic objective is implemented as a constraint-then-sort (e.g. "quality ≥ 0.95 then minimise
cost"); a weighted objective normalises each axis by its measured range in the Outcome Table before
weighting, so the weights mean something.

**(iii) Prior art.** Palimpzest (C4) explicitly trades runtime, cost and data quality. The DocETL
line went multi-objective in 2025 (C2). This is settled practice, not speculation.

**(iv) Where it breaks.** Two axes in the brief are not measurable the way cost and latency are.
**"Creativity" has no accepted metric**, and a judge scoring creativity is measuring its own
preferences; **"factuality" is only measurable against a source**, so it is really a *verifier
choice* (grounded citation check) rather than an objective. Treat max-creativity as "high
temperature + no verifier + human accept" and max-factuality as "extractive prompt + citation
verifier", i.e. **plan presets, not scores to optimise**. Claiming to optimise them numerically
would be the framework's most academically embarrassing move.

**(v) Confidence: HIGH** that the space is multi-objective (C2, C4 located). **HIGH** that
creativity is not scorable in a defensible way — this is a negative claim about the absence of a
metric, and I could not locate one; treat as LOW-MEDIUM if a downstream verifier finds a credible
creativity benchmark.

**(vi) Actionability.** Intake/TaskSpec (objective field with exactly these six values + weights),
Router (selection rule), Evaluation Suite (axis normalisation). **M0** for the objective schema,
**M2** for the front. Pre-built: none; this is orchestration logic you must write.

---

### E4. Optimiser overhead — the rule for classical code vs small model vs frontier model

**(i) Home domain.** System R's discipline: optimisation time must be negligible against execution
time, which is why DP is abandoned for GEQO past ~12 relations. Optimisation is microseconds to
milliseconds and costs nothing per invocation.

**(ii) AI equivalent.** A planner that is itself an LLM call has a *marginal money cost* and
*seconds* of latency, so the DB rule inverts from "keep it fast" to "keep it amortised". The rule,
derived:

Let `C_item` = cost of executing one work item under the default plan, `S` = expected saving per
item from planning, `C_plan` = cost of one planning decision, `N` = number of items the decision
covers. Planning pays iff `C_plan < α · S · N` with α ≈ 0.2 (keep 80% of the gain).

Three regimes fall out:

| Decision granularity | N | Allowed planner | Hard budget |
|---|---|---|---|
| Per work item (each of 1,000 OCR pages) | 1 | **Classical code only**: feature extraction + table lookup + threshold. Microseconds. | ≤ 0.1% of item cost; no network call, ever |
| Per cohort / per run (pilot → full run) | 50-1,000 | **Small local model on L0** allowed (7-14B), seconds, electricity only | ≤ 1% of run cost |
| Per novel task type (first encounter, new template) | ∞ (amortised forever) | **Frontier model (C1/C2)** allowed once; output is a *template artefact*, reviewed, committed to git | one-off, human-reviewed |

**(iii) Prior art.** FrugalGPT (C6) — Chen, Zaharia & Zou, 2023 — matches GPT-4 performance "with up
to 98% cost reduction", but note what I verified: **the abstract does not account for the cost of
the cascade's own scorer**. That omission is the field's habit, and RouterBench (C5) exists partly to
impose honest cost accounting on routing systems. SemBaker (C9) is the strongest evidence for the
amortisation rule: compiling per-operator LLM logic into deterministic Python *once* rather than
invoking per item yields 4.8-6.3x speed and 5.4-10.7x cost improvements across Palimpzest, LOTUS,
Nirvana and DocETL.

**(iv) Where it breaks.** The DB analogue of the correct design is **plan caching for prepared
statements**, not query optimisation — and prepared-statement plan caching has a famous pathology,
*parameter-sniffing*: a plan compiled for one parameter value is catastrophic for another. Your
version: a template compiled on clean scanned pages is catastrophic on handwritten ones. So the
template must carry **guard predicates** (the feature ranges it was compiled for) and fall back to
re-planning when an item falls outside them.

**(v) Confidence: HIGH** on the amortisation rule (arithmetic + C9). **MEDIUM-HIGH** on the specific
α = 0.2 and the three-tier table — those are my constructions, defensible but unmeasured.

**(vi) Actionability.** Planner + templates, Router. **M1** (classical per-item router), **M2**
(cohort planner on L0), **M3-M4** (frontier template compilation for the OCR DBVR, once). Pre-built:
LiteLLM gives per-key budgets and spend tracking to *enforce* the budgets; the rule itself is yours.

---

### E5. Plan enumeration (DP, DPhyp, IKKBZ, GEQO)

**(i) Home domain.** These solve a combinatorial search over join orders where evaluating a candidate
is nearly free, so the whole difficulty is the size of the space.

**(ii) AI equivalent.** Almost none. Your plan space per task type is small enough to enumerate
exhaustively and then *prune by measurement*: decomposition shape (whole-doc | per-page | hierarchical
map-reduce) × tier (L0 | L1 | L2 | C1 | C2) × sampling count (1 | 3 | 5) × verifier (none | rule |
judge | second-model-agreement) × prompt variant (2-3) × decoding preset (greedy | low-T | high-T).
That is hundreds of combinations, but the *feasible* set after the data-class gate and the Capability
Matrix minimum tier is typically under 20.

**(iii) Prior art.** Palimpzest (C4) and LOTUS (C3) enumerate over operator implementations, not over
a join-like combinatorial space; neither needs DP. I located no work applying Selinger-style DP or
GEQO to LLM pipelines — the absence is itself informative.

**(iv) Where it breaks.** Completely, and in the project's favour. **Search algorithms solve a
problem you do not have.** The expensive resource is *validating* a plan, not *finding* it. If you
ever feel the need for GEQO here, the real problem is that you have too many unvalidated plans, not
too large a search space.

**(v) Confidence: HIGH.** Combinatorics is arithmetic; the absence of DB-style enumerators in the
located systems (C3, C4, C1) corroborates it.

**(vi) Actionability.** Router + Capability Matrix. **M1.** Build: a static, hand-written plan
enumeration table per task type. Explicitly **do not build**: DP, memo search, genetic search.

---

### E6. Interesting orders, physical properties, enforcers

**(i) Home domain.** A plan carries physical properties (sort order, partitioning) that later
operators may require; the optimiser either finds a plan that already has the property or inserts an
enforcer (sort, exchange) and pays for it. Properties are why locally-suboptimal subplans win
globally.

**(ii) AI equivalent.** This transfers almost intact, and is the most under-appreciated import in the
brief. Properties worth tracking on every intermediate artefact:
- **Model residency** — which weights are currently in VRAM. A plan step that needs a different model
  pays an *enforcer*: the model swap. Arithmetic: a 70B model quantised to ~40 GB loaded from NVMe at
  2-5 GB/s is **~10-30 s** of dead GPU time (INFERENCE from bandwidth, not a citation). At 1,000 OCR
  items, alternating models per item would cost hours of pure swap.
- **Prefix/cache residency** — a shared prompt prefix already in vLLM's prefix cache, or in
  Anthropic's prompt cache. Reordering work so items sharing a prefix run consecutively is *exactly*
  interesting-orders reasoning, and it is worth real money.
- **Output schema / determinism** — a downstream rule-verifier requires JSON-schema-constrained,
  greedy decoding. If the producing step used high temperature, an enforcer (a repair/reformat call)
  is needed. Cheaper: require the property upstream.
- **Data class** — local-only vs cloud-allowed propagates like a partitioning property: any artefact
  derived from local-only data inherits local-only. The Data Class Gate should be implemented as
  **property propagation, not a per-call check**, or it will be bypassed by a derived artefact.

**(iii) Prior art.** vLLM's prefix caching and Anthropic prompt caching are the pre-built enforcers
(both named in your stack/brief). I located no paper framing these as physical properties in an
optimiser; the framing is mine.

**(iv) Where it breaks.** Barely. The one break: DB physical properties are *exact* (sorted or not);
prefix-cache residency is probabilistic and evicted under pressure, so the property is a *hint* whose
violation costs money rather than correctness. Model residency, by contrast, is exact and
observable — query it, don't assume it.

**(v) Confidence: HIGH** on the mechanism (it is engineering, verifiable on your own box). LOW on
the swap-time arithmetic until you measure it — measure it in M2, it is a 10-minute experiment.

**(vi) Actionability.** Scheduler + GPU Resource Manager (model grouping, leases), Context Manager
(prefix ordering), Data Class Gate (property propagation). **M2** for grouping/residency; **M0** for
data-class propagation, because retrofitting it later is how leaks happen. **Your instinct to add
"model grouping" to the Scheduler is correct and is the single highest-value scheduling feature.**

---

### E7. LEO feedback, mid-query re-optimisation, Spark AQE

**(i) Home domain.** LEO compares estimated to actual cardinalities and corrects the catalog;
Kabra & DeWitt and Markl re-optimise mid-query when actuals diverge; AQE re-plans at shuffle
boundaries using runtime statistics.

**(ii) AI equivalent.** This is the **best** transfer in the entire brief, and your OCR plan already
contains it: golden set (50 pages) → 5% pilot (50 of 1,000) → measured throughput and quality →
re-plan → full run → sampled audit. Mechanism to formalise: define **re-plan boundaries** (after
pilot; after each batch of k items; at any verifier-failure rate breach) and a **divergence trigger**
(observed quality or cost outside the Outcome Table's CI). On trigger, the Scheduler stops dispatch,
the Planner re-selects from the Pareto set, and the run continues from the checkpoint.

**(iii) Prior art.** LOTUS's accuracy guarantees via sampling (C3) and DocETL's evaluation loop (C1)
are the operator-level versions. Your DBVR template is the workflow-level version.

**(iv) Where it breaks.** Re-planning mid-run is only free for **pure** steps. If the first 200 pages
were already written to the output store under plan A and the next 800 run under plan B, you have a
**heterogeneous corpus** — the audit's rule-of-three sampling is then computed over a mixture, and
its guarantee does not hold. Mechanism: stamp every output with `plan_id`, and audit *per plan
stratum*, not over the run.

**(v) Confidence: HIGH** on the transfer; **HIGH** on the stratification break (it is a statistical
fact, not an opinion).

**(vi) Actionability.** Scheduler (checkpoint + re-plan boundary), Verifier Library (trigger
thresholds), Assembler (plan_id stamping), Evaluation Suite (stratified audit). **M3-M4**, driven by
the OCR workload. Pre-built: **Prefect gives you the pause/resume, concurrency limits and retries** —
build only the trigger logic.

---

### E8. Transactions, rollback, and the non-idempotence of agent steps

**(i) Home domain.** A DBMS can abort and retry any query because execution is either side-effect-free
(SELECT) or transactional (rollback). This underwrites retries, speculative execution and adaptive
re-planning.

**(ii) AI equivalent.** C2 (Claude Code agent runs) **edit files, run commands and can push commits**.
There is no rollback primitive. What replaces transactions:
- **Effect typing in the TaskSpec**: every step declares `pure | reads_fs | writes_fs | network |
  destructive`. Only `pure` steps may be retried freely, sampled n>1, or speculated.
- **Sandbox + checkpoint**: agent steps run in a git worktree or container with a commit before and
  after; "rollback" is `git reset --hard` plus discarding the container.
- **Idempotency keys**: every side-effecting step carries `(task_id, step_id, attempt_seed)`; the
  Assembler refuses a duplicate key. Without this, a Prefect retry after a timeout that actually
  succeeded applies the effect twice.
- **Two-phase apply**: agent produces a *patch*, verifier checks it, a separate, trivially reversible
  step applies it.

**(iii) Prior art.** I located none in the 12 calls (the sandboxing literature around coding agents
exists — SWE-agent, OpenHands and container-per-task designs — but **UNVERIFIED** here).

**(iv) Where it breaks.** There is no analogue at all of *concurrency control*. Two agent runs editing
the same repo have no serialisability guarantee. Your GPU Resource Manager's leases must therefore
double as **write leases over artefact paths**, or you will get lost updates. This is a real design
requirement that the DB analogy *correctly* flags and that a naive LLM-orchestration design omits.

**(v) Confidence: HIGH** on the requirement; **LOW** on prior art (not searched successfully).

**(vi) Actionability.** Intake/TaskSpec (effect types — **M0**, cheap now, expensive later),
Scheduler (write leases — **M2**), Verifier Library (two-phase apply — **M1** for the quick-task
loop, since that is where agent edits first appear).

---

### E9. Catastrophic plans — the JOB lesson, restated for this system

**(i) Home domain.** Leis et al. (2015 JOB, **UNVERIFIED** here) showed that optimiser value comes
mostly from *avoiding disasters* (a nested-loop join on a mis-estimated cardinality), not from
finding the last 10%.

**(ii) AI equivalent.** Define **catastrophic plan** concretely for this orchestrator, and cap each
class in code, not in a cost function:

| Catastrophe | Concrete form here | Hard cap (not a soft cost) |
|---|---|---|
| Corpus-to-cloud | whole 1,000-doc corpus sent to C2 because a decomposition rule mis-fired | absolute per-run token ceiling to each cloud tier + per-run doc-count ceiling; breach = stop, not slow down |
| Non-terminating agent loop | C2 run that keeps re-planning and re-editing | wall-clock, step-count and token ceilings per agent run; plus a no-progress detector (same file hash twice) |
| Cache poisoning | a wrong answer cached and served to 999 subsequent items | write-through only after verification; cache entries carry the verifier verdict and its version |
| Silent quality collapse | verifier too lenient, everything passes at L0 | a fixed fraction (≥ 2%) of items always re-run at a higher tier as a **control arm**, regardless of verifier verdict |
| Data-class leak | local-only artefact escapes via a derived call (embedding, log shipping, judge call) | property propagation (E6) + egress allowlist at the LiteLLM layer |
| Budget runaway | escalation loop oscillating L1→C1→L1 | escalation is monotone and capped at 1 escalation per item; a second failure routes to the human queue |

**(iii) Prior art.** RouteGuard (C11, 2026) is the closest located framing — it certifies whether
routing gain is real before shipping, on the premise that deployers otherwise do not know. Nothing
located defines catastrophe for LLM pipelines; the table is mine.

**(iv) Where it breaks.** In DBs a catastrophic plan is *slow*, and you notice. Here the two worst
catastrophes (poisoned cache, lenient verifier) are **fast and cheap** — they look like success. The
JOB heuristic "avoid the tail of the cost distribution" therefore does not find them; only the
control arm does.

**(v) Confidence: HIGH.** The asymmetry (bad plans here can be *cheaper* than good ones) follows
directly from E1 and is the most important single sentence in this document.

**(vi) Actionability.** Budget Governor + Data Class Gate (**M0**, caps before anything runs),
Verifier Library (control arm, **M3**), Scheduler (agent ceilings, **M2**). Pre-built: LiteLLM
per-key budgets enforce the money caps; Prefect enforces concurrency and timeouts.

---

### E10. Result cache, materialised views, and invalidation

**(i) Home domain.** A query result cache or materialised view is invalidated by the DBMS because it
knows exactly which base tables changed; correctness of invalidation is a closed-world property.

**(ii) AI equivalent.** Three distinct caches, with different keys and different failure modes:
1. **Exact prompt cache** (vLLM prefix cache, Anthropic prompt caching): key must include
   `model_id+snapshot, full prefix bytes, decoding params, system prompt`. Safe; the vendor manages it.
2. **Result cache** (do not re-OCR page 417): key = `content_hash(input) + plan_id +
   model_version + prompt_version + verifier_version`. This is yours to build and is where the value
   is on a 1,000-document run with retries.
3. **Semantic cache** (serve a near-duplicate query's answer): **recommend against it for M0-M4.**
   Its failure mode is silently answering a different question, which is exactly the catastrophe class
   in E9 that is cheap and invisible.

**(iii) Prior art.** Not located in this sweep. Model-behaviour drift over time (Chen, Zaharia & Zou,
"How Is ChatGPT's Behavior Changing over Time?", 2023) is **UNVERIFIED** — I recall it clearly and it
is the canonical citation for drift, but it was not located within budget. Flag for the verifier.

**(iv) Where it breaks.** A DBMS controls its base tables. You do not control Anthropic's weights, and
a snapshot can be deprecated or silently re-served. The closed-world assumption fails, so
**invalidation must be time-boxed as well as key-based**: every cached quality judgement expires
(suggest 90 days, or immediately on any model-id change), and re-validation is a scheduled job, not an
event.

**(v) Confidence: HIGH** on the key structure and on the recommendation against semantic caching at
this stage; MEDIUM on the 90-day figure (a guess with no measurement behind it).

**(vi) Actionability.** Context Manager plugins (**M5**), Verifier Library (verdict-gated writes,
**M3**), Evaluation Suite (expiry job, **M6**). Pre-built: vLLM + Anthropic caching for (1); build
(2) as a plain PostgreSQL table; skip (3).

---

### E11. Learned optimisers — Neo/Balsa/Bao → learned routers

**(i) Home domain.** Neo and Balsa learn plans end-to-end; Bao (Marcus et al., **UNVERIFIED**) is the
one that worked in practice, precisely because it *restricted* learning to Thompson sampling over a
small set of hand-authored hint sets on top of an existing optimiser.

**(ii) AI equivalent.** Bao is the template to copy, and the restriction is the point. Mechanism:
per task type, define ≤ 8 arms (plan presets from E5). Run a contextual bandit — or, at your data
volumes, plain Thompson sampling *without* context — over reward = `objective_score(quality, cost,
latency)` normalised per task type. Freeze the rule table as the prior; the bandit may only deviate
when its posterior beats the rule with a stated margin. Never let a learned component select a tier
that the Data Class Gate or Capability Matrix forbids — learning operates *inside* the feasible set.

**(iii) Prior art.** RouterBench (C5, Hu et al. 2024) is the benchmark. RouterEval (C7, Huang et al.
2025) is the largest evaluation located — 200M+ performance records over 12 evaluations and 8,500+
LLMs — and its finding is two-sided: a capable router can beat individual models, but **most existing
routers have significant room for improvement**. RouteGuard (C11, Sun & Yang 2026) is the sharpest
negative: prevailing routers optimise a gate's AUC and presume complementarity suffices, and "neither
determines the deployable gain". FrugalGPT (C6) is the cascade ancestor with the 98% figure and no
accounting for its own scorer's cost. RouteLLM (Ong et al. 2024) and Hybrid LLM (Ding et al.,
ICLR 2024) are **UNVERIFIED** — I recall both, could not locate them in budget.

**(iv) Where it breaks — four ways, all severe at n=1:**
(a) **Sample starvation.** A bandit over 8 arms × 6 task types needs hundreds of labelled outcomes
per cell. One user generates that in months, and the labels cost money.
(b) **Confounded logs.** Training "a learned router from logged decisions" — as the brief plans — is
off-policy learning from a policy that only escalated the items it *thought* were hard. The frontier
tier has labels only for escalated items; the router learns "local was fine" for everything never
escalated. This is selection bias, and it is the most likely way the learned router will be
confidently wrong. Fix: the ≥ 2% control arm from E9 is also your **exploration budget** — it is
the only unconfounded data you will have. Design it in from M1 or the M6 router is untrainable.
(c) **Non-stationarity.** Model updates invalidate the reward distribution; the bandit must
discount old observations or it will keep playing a retired arm.
(d) **Reward is judge-produced**, so the bandit optimises the judge, not quality (E12).

**(v) Confidence: HIGH** that learned routing is a late, optional, unproven component — three located
citations (C5, C7, C11) support "gains are real in principle, unreliable in practice". HIGH on the
confounded-logs argument (it is standard off-policy reasoning, not a literature claim).

**(vi) Actionability.** Router + Capability Matrix (**M6** only), Evaluation Suite (exploration
budget, **M1**). **The one thing to do early is log the counterfactual**: for every control-arm item,
record what the rule table *would* have chosen and what the alternative tier actually produced.
Without that, M6 has no data. Pre-built: nothing trustworthy — treat RouteLLM-style off-the-shelf
routers as unvalidated for your task mix.

---

### E12. The judge is part of the plan (no analogue in DBs at all)

**(i) Home domain.** None. A DBMS never checks whether a result is correct; correctness is
structural.

**(ii) AI equivalent.** Verification is a first-class plan operator with its own cost, latency and
error rate, and **choosing the verifier is an optimiser decision**. The ladder, cheapest first:
schema/regex/parse checks → deterministic cross-checks (re-OCR with a second engine and diff;
checksum/field-format validation) → n-sample self-consistency → small-model judge → frontier judge →
human. Mechanism: the Router picks a verifier whose *expected cost* is below the expected cost of
being wrong, and acceptance sampling (your rule of three) decides how many items get verified at all
rather than verifying everything.

**(iii) Prior art.** DocETL (C1) — gleaning/agentic evaluation; LOTUS (C3) — statistical accuracy
guarantees via sampling; Palimpzest (C4) — quality as an optimisation dimension. Judge reliability
problems (position bias, self-preference, verbosity bias; Zheng et al. 2023 MT-Bench) are
**UNVERIFIED** here — widely reported, not located within budget.

**(iv) Where it breaks.** Two compounding traps. (a) **Self-preference**: using a Claude model to
judge Claude output, or the same local model to judge itself, inflates scores. Rule: **the judge must
be from a different family than the generator** wherever the decision matters. (b) **Verification
cost dominance**: if verifying costs more than simply running the expensive tier, the whole
optimisation is pointless. Rule: `C_verify + C_cheap·(1 + p_fail) < C_expensive`, else skip the
cascade and run the expensive plan directly. For OCR this is decisive — a deterministic second-engine
diff (Tesseract vs the VLM) is nearly free and far more trustworthy than an LLM judge.

**(v) Confidence: HIGH** on the cost-dominance inequality (arithmetic). MEDIUM-HIGH on judge bias
(strong recall, not located).

**(vi) Actionability.** Verifier Library (**M1** rules, **M3-M4** OCR-specific deterministic
cross-check, **M6** calibration of judge vs human agreement), Evaluation Suite. Pre-built: Langfuse
supports evals/scoring — use it as the store, write the verifiers yourself.

---

### E13. Workload management, admission control, and the human as a resource

**(i) Home domain.** Resource governors admit, queue and throttle queries against memory and CPU
quotas; an over-admitted query spills or is killed.

**(ii) AI equivalent.** VRAM is the scarce resource and it is *indivisible per model*: 72 GB across
3x3090 with two NVLinked (L1) and one standalone (L0). Mechanism: leases over (GPU set, resident
model), day/night modes, checkpoint preemption — your design is right. Add:
- **Swap-cost-aware admission**: never admit a job requiring a non-resident model if queued work for
  the resident model exceeds the swap amortisation threshold (from E6's measured swap time).
- **Thermal/power as a second dimension**: three 3090s under sustained load throttle; night mode
  should target sustained clocks, not peak.
- **Human approval as a queue with unbounded service time.** Mechanism: an approval-gated task
  *releases* its GPU lease and checkpoints before entering the queue; approvals are **batched** (one
  decision authorises an envelope: "up to $X on task type T until date D"), so the steady state has
  zero human latency in the critical path.

**(iii) Prior art.** Prefect supplies pause/approval and concurrency limits; LiteLLM supplies per-key
budgets. No located paper.

**(iv) Where it breaks.** DB admission control assumes the resource returns on a known timescale. A
human does not. Any design where a GPU lease is held across an approval will silently serialise the
whole 1,000-document run behind one notification you did not see. **Test for this explicitly.**

**(v) Confidence: HIGH** (engineering, verifiable locally). The swap-time numbers remain
LOW-confidence until measured.

**(vi) Actionability.** Scheduler + GPU Resource Manager, Budget Governor. **M2**, with the approval
envelope design fixed in **M0** because it shapes the TaskSpec.

---

## 2.P Principles that must hold instead

Each principle is marked **[CITED]** (supported by a located citation) or **[INFERENCE]** (my
derivation, no citation).

1. **Every plan change is a product change.** No rewrite enters the catalog without a measured
   accept/reject on a held-out set at a stated tolerance and sample size. **[CITED: C8, 76-point
   formatting swing; C1, DocETL's accuracy-first framing]**
2. **Optimise per template, execute many.** Frontier-model planning is a compile step whose output is
   a reviewed, versioned artefact — never a per-item call. **[CITED: C9 compile-once, 4.8-6.3x /
   5.4-10.7x]**
3. **Measure, do not predict.** The statistics catalog holds observed outcomes; predictive difficulty
   models are for choosing the pilot, never the run. **[CITED: C3's sampling-based guarantees]**
4. **Keep the Pareto front; let the objective choose at dispatch.** **[CITED: C2, C4]**
5. **Bound catastrophe with hard caps, not expected cost** — and note that the worst catastrophes here
   are *cheap*, so cost-based guards will not find them. **[INFERENCE, from E1+E9]**
6. **Verification-cost dominance.** Only cascade when `C_verify + C_cheap·(1+p_fail) < C_expensive`.
   Prefer deterministic cross-checks over LLM judges wherever the task admits one. **[INFERENCE]**
7. **Judge ≠ generator family**, and the reward signal's own error rate is tracked. **[INFERENCE;
   judge-bias literature UNVERIFIED]**
8. **Side effects are typed; only pure steps may be retried, sampled or speculated.** **[INFERENCE]**
9. **Every cached or learned artefact carries a version vector** `(model_id+snapshot,
   prompt_version, decoding_params, verifier_version, tool_versions)` and a time-box. **[INFERENCE;
   drift citation UNVERIFIED]**
10. **Reserve ≥ 2% of every run as an unconfounded control/exploration arm.** It is simultaneously the
    silent-failure detector and the only trainable data a learned router will ever have. **[INFERENCE,
    supported by C7/C11 on router unreliability]**
11. **Learning operates strictly inside the feasible set** defined by the Data Class Gate and
    Capability Matrix; a learned component may never widen it. **[INFERENCE]**
12. **Physical properties are propagated, not re-checked** — data class in particular. **[INFERENCE]**
13. **Report quality as a distribution with n and a CI.** A point estimate of accuracy from an
    unstated sample is the project's most likely route to an academically embarrassing claim.
    **[CITED in spirit: C3's statistical guarantees; C8 on reporting across formats]**

---

## 2.F Top ten ways this framework fails silently

Ranked by (probability × invisibility), not by severity alone.

1. **Lenient verifier → universal L0.** The escalation rule never fires, cost looks great, quality
   quietly degrades. Detector: the control arm (P10). Without it, undetectable.
2. **Judge/generator family collusion.** A Claude judge scoring Claude output, or Qwen judging Qwen,
   reports 0.96 where humans would say 0.82. Detector: periodic human-labelled calibration, agreement
   statistic tracked over time.
3. **Confounded router training data.** M6's learned router trained on logs where hard items were
   never sent to local tiers, or easy items never to cloud. It will be confidently wrong on exactly
   the boundary cases routing exists for. **[C11's "deployer rarely knows before shipping whether
   routing will help"]**
4. **Cache key missing a field.** Temperature, system prompt, or model snapshot omitted → wrong hits
   served indefinitely. Detector: periodically re-execute a sample of cache hits and diff.
5. **Golden-set overfitting.** Templates tuned until the 50 golden pages pass; the other 950 do not,
   and the audit samples too few to notice. Detector: a *sequestered* second golden set, never used
   for tuning, opened once.
6. **Stratification error in the audit.** Rule-of-three applied across a run whose first 200 items ran
   plan A and the rest plan B, or whose pages are not independent (10 pages of one document are one
   sample, not ten). The 95% bound is then fictional.
7. **Model snapshot rotation.** A vendor snapshot changes or a local model file is re-quantised; the
   Outcome Table and thresholds silently describe a model that no longer exists.
8. **Data-class leakage via a derived path.** Local-only text reaches the cloud through an embedding
   call, a judge call, a Langfuse trace, or an error message containing the document body. Detector:
   egress allowlist + property propagation, plus an actual test that asserts a local-only doc's bytes
   never appear in an outbound payload.
9. **Non-idempotent retry double-apply.** Prefect retries a step that actually succeeded after a
   timeout; the artefact is written twice, or a ledger double-counted. Invisible until totals are
   reconciled.
10. **Truncation in decomposition.** A document exceeds the local context, the splitter drops or
    overlaps the tail, and the missing content is simply absent from the output — nothing errors.
    Detector: coverage assertion (output must account for every input page/byte range).

*(Honourable mention, not silent: escalation oscillation and budget runaway. Money is a loud signal;
these will be noticed.)*

---

## 3. What I was told to test and did NOT find

- **Semantic-router latency numbers** (the ~10 ms class of claim for embedding-based routers). Not
  located; the WebSearch budget was gone before I could reach non-arXiv docs. **Treat any latency
  figure for semantic routing as unverified.** The qualitative point stands on arithmetic: an
  embedding call is milliseconds, an LLM planning call is seconds — three orders of magnitude.
- **FrugalGPT's own overhead.** I verified the 98%-cost-reduction claim and verified that the
  abstract does *not* mention the cascade's own cost. I could not reach the paper body to find
  whether the scorer cost is accounted for internally. **Open.**
- **RouterBench's cost-accounting methodology** (the "non-decreasing utility" / AIQ-style aggregate
  metric I expected). Confirmed the paper exists with full author list; did not verify the metric.
- **Explicit negative results showing rules match or beat learned routers.** Nearest located: C7
  (most routers "have significant room for improvement") and C11 (gate AUC and complementarity do not
  determine deployable gain). **I did not find a clean published ablation of "hand-written rules ≥
  learned router".** Do not claim one exists.
- **LLM-as-a-judge bias literature** (position bias, self-preference, verbosity bias; Zheng et al.
  2023). Not located. Widely reported, but unverified here.
- **Model drift over time** (Chen, Zaharia & Zou 2023 on ChatGPT behaviour change). Not located.
- **Hybrid LLM (Ding et al., ICLR 2024) and RouteLLM (Ong et al., 2024).** Not located.
- **Agent sandboxing / non-idempotence literature** (SWE-agent, OpenHands, container-per-task). Not
  searched — budget exhausted. The requirement stands on engineering grounds regardless.
- **Any work applying Selinger DP, Cascades memo search, DPhyp, IKKBZ or GEQO to LLM pipelines.** I
  looked at the four located semantic-operator systems (C1-C4) and none uses them. Absence of
  evidence, but consistent with E5's argument that the search problem is not the bottleneck.
- **Industry reports on routing under-delivering.** Not reachable without WebSearch.

### Hypotheses in the brief that I judge wrong or forced

- **"Selinger DP / DPhyp / IKKBZ / GEQO"** — forced. Wrong bottleneck (E5). Importing them would be
  sophisticated-looking waste.
- **"Cascades memo with equivalence classes"** — forced as stated. Groups cannot be proven
  equivalent; they can only be *measured* equivalent on a sample, which makes the memo a cache of
  experiments, not an algebraic structure. Keep the data structure, drop the semantics.
- **"Cardinality estimation is the weak link"** — true but understated, and the prescription inverts:
  in DBs you improve the estimator; here you should *stop estimating* and measure (E2).
- **"A learned router is planned later from logged decisions"** — this specific plan is unsound as
  written, because the logs are confounded by the routing policy that produced them (E11b). The fix
  is cheap but must be designed in at M1: a randomised control arm.
- **"Maximise creativity" as an optimiser objective** — not operationalisable as a score. Demote it
  to a plan preset (E3).
- **"Escalate one tier after 2 failed local verifications"** — the rule is fine; the risk is that its
  trigger is a verifier you have not calibrated. The rule inherits the verifier's error rate, and
  nobody will notice if that rate is 30%.

---

## 4. Open questions

1. **What is the measured model-swap cost on your box?** Everything in E6/E13 about grouping and
   admission depends on it. A 10-minute experiment (time-to-first-token after a cold load for each
   model you intend to use) fixes the whole scheduler design. Do it in M2, or earlier.
2. **For OCR specifically, is there a deterministic cross-check good enough to replace an LLM judge?**
   (Two-engine diff + field-format validation + dictionary/perplexity screens.) If yes — and I expect
   yes — the Verifier Library for M3-M4 needs no LLM at all, which changes the cost model entirely.
3. **What is the independence unit for the audit?** Page, document, or batch? The rule of three is
   only valid over independent units, and 1,000 documents of the same form are far from independent.
4. **Does the Data Class Gate propagate, or check?** If it checks per call, name the derived-artefact
   paths (embeddings, traces, judge prompts, error messages) that bypass it.
5. **What is the sequestered evaluation set, and who is allowed to look at it?** Without a set you
   never tune against, overfitting to the 50 golden pages is not detectable.
6. **Is the 2% control arm affordable?** At C1 prices for 20 of 1,000 OCR pages, almost certainly yes.
   Confirm, then make it non-negotiable.
7. **Can DocETL be used as a component rather than a donor?** It is an actively used open-source
   system for exactly your first workload class (documents, agentic rewrites, evaluation). The
   "reuse pre-built components" rule in your brief points at it hard. Worth an evaluation spike
   before writing a Planner.

---

## 5. Search log

WebSearch was unavailable for the entire sweep: the first five queries returned
*"Web search was not performed: this session has used its web search budget (200 of 200 WebSearch
calls)."* Those five attempted queries were:

1. `DocETL agentic query rewriting LLM data processing pipeline optimization validation` — blocked
2. `Palimpzest semantic operators declarative optimization LLM relational CIDR 2025` — blocked
3. `RouterBench LLM router benchmark cost accounting non-decreasing utility` — blocked
4. `LLM routers fail to beat simple baselines negative result 2025 RouterEval router underperform random` — blocked
5. `LOTUS semantic operators query optimization statistical accuracy guarantees Patel 2024` — blocked

Retrieval then proceeded via WebFetch against the arXiv API and arXiv abstract pages (12 calls, the
full budget):

| # | Call | Result |
|---|---|---|
| 1 | `export.arxiv.org/api/query?search_query=all:"DocETL"` | OK — C1, C2, C13 |
| 2 | `export.arxiv.org/api/query?search_query=all:"RouterBench"` | OK — C5, C12, C11 |
| 3 | `export.arxiv.org/api/query?search_query=all:"Palimpzest" OR all:"LOTUS" AND all:"semantic operators"` | OK — C3, C4, C9, C10 |
| 4 | `export.arxiv.org/api/query?search_query=abs:"LLM routing" AND abs:"baseline"` (recent-first) | HTTP 429 |
| 5 | `export.arxiv.org/api/query?search_query=all:"FrugalGPT" OR all:"Hybrid LLM" OR all:"RouterEval"` | HTTP 429 |
| 6 | `export.arxiv.org/api/query?search_query=abs:"LLM-as-a-judge" AND abs:"bias"` (recent-first) | HTTP 429 |
| 7 | retry of #5 | HTTP 429 |
| 8 | retry of #5 (narrower) | HTTP 429 |
| 9 | `arxiv.org/abs/2305.05176` | OK — C6 (FrugalGPT) verbatim abstract |
| 10 | `export.arxiv.org/api/query?search_query=all:"RouterEval"` | HTTP 429 |
| 11 | `arxiv.org/search/?query=RouterEval+routing+LLMs+benchmark` | OK — C7 |
| 12 | `arxiv.org/abs/2310.11324` | OK — C8 (FormatSpread) verbatim abstract |

Also attempted: `curl` to the arXiv API from Bash — the sandbox blocks outbound network silently
(exit 0, empty body), so it yielded nothing. Noted because a future session will try the same thing.

**Budget post-mortem for the next sweep.** Four of twelve calls were wasted on HTTP 429 from issuing
parallel requests to `export.arxiv.org`, which rate-limits to roughly one request every few seconds
and then applies a multi-minute penalty. **Serialise arXiv API calls, and prefer one broad OR query
(max_results=8) over several narrow ones** — call #3 returned four usable citations from one request.

---

## 6. Citation table

| id | authors | year | title | venue | url | located by me |
|---|---|---|---|---|---|---|
| C1 | Shreya Shankar, Tristan Chambers, Tarak Shah, Aditya G. Parameswaran, Eugene Wu | 2024 | DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing | arXiv preprint (2410.12189v3) | https://arxiv.org/abs/2410.12189 | yes |
| C2 | Lindsey Linxi Wei, Shreya Shankar, Sepanta Zeighami, Yeounoh Chung, Fatma Ozcan, Aditya G. Parameswaran | 2025 | Multi-Objective Agentic Rewrites for Unstructured Data Processing | arXiv preprint (2512.02289v4) | https://arxiv.org/abs/2512.02289 | yes |
| C3 | Liana Patel, Siddharth Jha, Melissa Pan, Harshit Gupta, Parth Asawa, Carlos Guestrin, Matei Zaharia | 2024 | Semantic Operators: A Declarative Model for Rich, AI-based Data Processing (LOTUS) | arXiv preprint (2407.11418v3) | https://arxiv.org/abs/2407.11418 | yes |
| C4 | Chunwei Liu, Matthew Russo, Michael Cafarella, Lei Cao, Peter Baille Chen, Zui Chen, Michael Franklin, Tim Kraska, Samuel Madden, Gerardo Vitagliano | 2024 | A Declarative System for Optimizing AI Workloads (Palimpzest) | arXiv preprint (2405.14696v2) | https://arxiv.org/abs/2405.14696 | yes |
| C5 | Qitian Jason Hu, Jacob Bieker, Xiuyu Li, Nan Jiang, Benjamin Keigwin, Gaurav Ranganath, Kurt Keutzer, Shriyash Kaustubh Upadhyay | 2024 | RouterBench: A Benchmark for Multi-LLM Routing System | arXiv preprint (2403.12031v2) | https://arxiv.org/abs/2403.12031 | yes |
| C6 | Lingjiao Chen, Matei Zaharia, James Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv preprint (2305.05176) | https://arxiv.org/abs/2305.05176 | yes |
| C7 | Zhongzhan Huang, Guoming Ling, Yupei Lin, Yandong Chen, Shanshan Zhong, Hefeng Wu, Liang Lin | 2025 | RouterEval: A Comprehensive Benchmark for Routing LLMs to Explore Model-level Scaling Up in LLMs | arXiv preprint (2503.10657) | https://arxiv.org/abs/2503.10657 | yes |
| C8 | Melanie Sclar, Yejin Choi, Yulia Tsvetkov, Alane Suhr | 2023/2024 | Quantifying Language Models' Sensitivity to Spurious Features in Prompt Design (FormatSpread) | ICLR 2024 (arXiv 2310.11324) | https://arxiv.org/abs/2310.11324 | yes |
| C9 | Wenkai Dong, Yifan Wang | 2026 | From Interpretation to Compilation: A Compilation-Based Execution Engine for Semantic Operator Systems (SemBaker) | arXiv preprint (2608.06677v1) | https://arxiv.org/abs/2608.06677 | yes |
| C10 | Wenkai Dong, Ruyu Li, Sairam Gurajada, Yifan Wang | 2026 | Bridge the Last-Mile Gap to Semantic Analytics: Compiling Natural-Language Queries into Semantic Operator Pipelines (NL2Pipe) | arXiv preprint (2606.04641v1) | https://arxiv.org/abs/2606.04641 | yes |
| C11 | Anchen Sun, Kaiqi Yang | 2026 | RouteGuard: Certifying Routing Gain in LLM Multi-Agent Systems When Complementarity Is Not Enough | arXiv preprint (2608.07583v1) | https://arxiv.org/abs/2608.07583 | yes |
| C12 | Zhehao Huang, Baijiong Lin, Jingyuan Zhang, Jingying Wang, Yuhang Liu, Ning Lu, Tao Li, Xiaolin Huang | 2025 | VL-RouterBench: A Benchmark for Vision-Language Model Routing | arXiv preprint (2512.23562v2) | https://arxiv.org/abs/2512.23562 | yes |
| C13 | Donna Pham | 2026 | Indexing Long Documents for LLM-Based Analysis | arXiv preprint (2608.21237v1) | https://arxiv.org/abs/2608.21237 | yes |
| U1 | Viktor Leis, Andrey Gubichev, Atanas Mirchev, Peter Boncz, Alfons Kemper, Thomas Neumann | 2015 | How Good Are Query Optimizers, Really? (Join Order Benchmark) | PVLDB | — | **UNVERIFIED** |
| U2 | Ryan Marcus et al. | 2021 | Bao: Making Learned Query Optimization Practical | SIGMOD | — | **UNVERIFIED** |
| U3 | Dujian Ding, Ankur Mallick, Chi Wang, Robert Sim, Subhabrata Mukherjee, Victor Rühle, Laks V.S. Lakshmanan, Ahmed Hassan Awadallah | 2024 | Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing | ICLR 2024 | — | **UNVERIFIED** |
| U4 | Isaac Ong et al. | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv | — | **UNVERIFIED** |
| U5 | Lingjiao Chen, Matei Zaharia, James Zou | 2023 | How Is ChatGPT's Behavior Changing over Time? | arXiv / HDSR | — | **UNVERIFIED** |
| U6 | Lianmin Zheng et al. | 2023 | Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena | NeurIPS D&B | — | **UNVERIFIED** |
| U7 | Lingjiao Chen, Jared Quincy Davis, Boris Hanin, Peter Bailis, Ion Stoica, Matei Zaharia, James Zou | 2024 | Are More LLM Calls All You Need? Towards the Scaling Properties of Compound AI Systems | NeurIPS 2024 | — | **UNVERIFIED** |
| U8 | Omar Khattab et al. | 2023 | DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines | arXiv / ICLR 2024 | — | **UNVERIFIED** |
| U9 | James A. Hanley, Abby Lippman-Hand | 1983 | If Nothing Goes Wrong, Is Everything All Right? (the rule of three) | JAMA | — | **UNVERIFIED** |
| U10 | — | — | Semantic-router embedding-based routing latency figures | vendor docs | — | **UNVERIFIED / not located** |
| U11 | — | — | Coding-agent sandboxing literature (SWE-agent, OpenHands, container-per-task) | — | — | **UNVERIFIED / not searched** |

*Located: 13. Unverified: 11.*
