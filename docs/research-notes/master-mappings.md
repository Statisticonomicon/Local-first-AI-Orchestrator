# Master mapping table — DB / OR / systems / serving / LLM techniques → Local-First Orchestrator

Merge editor's consolidation of nine research sweeps. Date: 2026-09-11.

Source files (all in this folder): `sweep-db-optimiser-internals.md`,
`sweep-db-community-llm-query-optimisers.md`, `sweep-llm-routing-cascades.md`,
`sweep-llm-serving-systems.md`, `sweep-or-math-optimisation.md`,
`sweep-test-time-compute.md`, `sweep-general-software-optimisation.md`,
`sweep-prompt-program-optimisation.md`, `sweep-analogy-breakpoints.md`.

**How to read this.** Section A is the headline table, one row per distinct mapping, ids
`M001`.. Section B carries the full note for every row, including where the analogy breaks,
the confidence, and any **DISAGREEMENT** between lenses, flagged inline. Section C collects
every open question and every "searched for, did not find" item from all nine lenses.
Section D is the deduplicated citation table, ids `C001`..

**Global caveat carried from every lens.** This session's WebSearch quota (200/200) was
already spent before any sweep ran. All verification went through the arXiv Atom API,
OpenAlex, Crossref, GitHub, vendor docs, and the bundled first-party `claude-api` skill
(cached 2026-06-24). `located = no` means "recalled, not confirmed this session" — not
"wrong". One lens (db-community) exceeded its 12-call cap by 3 and says so; five of those
calls were empty HTTP 429s.

**Component names used throughout:** Intake/TaskSpec · Planner+templates · Router+Capability
Matrix · Scheduler+GPU Resource Manager · Budget Governor · Data Class Gate · Verifier
Library · Assembler/Handover · Context Manager · Evaluation Suite · Statistics Store.

**The five statements every lens converged on, restated once so they are not lost in the table:**

1. **Plan equivalence fails.** Every SQL plan in a group returns the same relation; every AI
   plan returns a different answer distribution. Plan changes are product changes.
2. **Therefore invest in verification, not estimation.** A bad DB estimate costs time; a bad
   estimate here costs correctness. Calibrate verifiers for zero false-accepts.
3. **Quality is unobservable at runtime.** Cardinality self-corrects (LEO); quality needs a
   reference answer. The golden set is an **optimiser input**, not QA.
4. **The search machinery is the wrong half to import.** The plan space is tens to low
   hundreds; plan *validation* is the expensive step. Drop Selinger DP, DPhyp, IKKBZ, GEQO
   and the Cascades memo; build the cost model, the statistics store and the feedback loop.
5. **Model residency and cache warmth are your interesting orders,** with `LoadModel` and
   `WarmPrefix` as enforcers, and the published literature ignores them because it calls
   APIs. That is the moat.

---

## A. Mapping table

Columns: id · domain · source technique · AI equivalent (mechanism) · prior art (citation ids)
· breaks where (one line; full note in §B) · confidence · component · milestone.

| id | domain | source technique | AI equivalent | prior art | breaks where | conf | component | milestone |
|---|---|---|---|---|---|---|---|---|
| M001 | db | System R two-phase (rewrite → cost) vs Cascades/Volcano unified memo | Fixpoint rewriter over the TaskSpec DAG with a closed typed rule set, then greedy physical selection plus a small DP over interesting properties; ~300 lines, no memo | C026 C028 C029 C030 | Cascades pruning needs a lower bound on plan cost; the binding quantity here is expected quality (a Beta posterior at n≈50), not a bound | HIGH (no memo) / MEDIUM (DP shape) | Planner + Router | M1 |
| M002 | db | Algebraic plan equivalence | Split rewrite rules into **sound** (fire always) and **empirical** (require a measured golden-set delta with CI, revalidated on model change) | C030 C028 C215 | Nothing — this is the correction. The cost is governance: empirical rules go stale on model upgrade | HIGH | Planner + Evaluation Suite | M0 taxonomy / M6 revalidation |
| M003 | db | Scalar cost model, argmin | Vector cost handled by hard filter → ε-constraint → augmented Chebyshev → tiebreak; TaskSpec carries `objective:{primary, constraints[]}`, never `weights{}` | C028 C026 C263 C264 C265 C266 | Weighted sums need a £/accuracy exchange rate no user states consistently, and the frontier is non-convex so a weighted sum cannot reach whole regions | HIGH | Intake + Planner + Budget Governor | M0 schema / M1 |
| M004 | or | Skyline operator / Pareto dominance as the answer type | Non-dominated set over `(E[cost], E[latency], E[quality])` by an O(n log n) sweep; user sees a 3–7 row table, never the raw frontier | C023 C026 C031 C266 | Quality is unobservable at plan time, so dominance is between noisy estimates — use ε-dominance with ε = the estimator's SE | HIGH | Planner + Router | M1 |
| M005 | db | Parametric query optimisation / prepared-statement plan caching | Four-layer planner: gate (0 tokens) → decision table → bandit → LLM planner on novel shapes only, with **write-back**. A task shape costs one planning call, ever | C017 C069 C074 C034 | Difficulty is not measurable pre-execution the way selectivity is; and the plan-cache key must include model ids or an upgrade silently reuses a stale plan | HIGH | Planner + Capability Matrix | M0/M1 table, M1 write-back, M6 bandit |
| M006 | db | Cole & Graefe `choose-plan` / dynamic plans | Templates name a `choose-tier` operator whose predicate reads runtime values; one compiled plan, decided per item at dispatch by table lookup | C016 | Their deferred choice is between equivalent subplans so deferring is free; yours is not, so it is still an empirical rule | HIGH | Planner + Router | M1 |
| M007 | db | Interesting orders / physical properties / enforcers | Carry model residency, prefix-cache warmth, output schema, data-class locality, chunking, embedded-in-Qdrant; enforcers `LoadModel`, `WarmPrefix`, `ToJSON`, `Summarise`, `Rehydrate`, `ToCloud` | C039 C050 C026 C129 C130 C226 | Sort order is exact and free to check; cache warmth is probabilistic and decaying; `Summarise` is lossy where Sort is not; `ToCloud` is irreversible so it is a constraint, not a cost; residency is a property of the **schedule** | HIGH (six lenses) | Scheduler+GPU RM + Planner + Context Manager + Data Class Gate | M0 data-class propagation / M2 residency |
| M008 | db | Cascades transformation-rule catalogue over a memo | The 16 rewrite directives the 2024–2026 semantic-operator systems converged on (model substitution, code synthesis, cascade insertion, input reduction, predicate reordering, split–map–gather, chaining, fusion, gleaning, batching, dedup, prefix sharing, caching, sampling count, hierarchical aggregation) | C030 C031 C034 C044 C040 C028 | Cascades rules are provably semantics-preserving; almost none of these are, so the memo cannot prune on cost alone, and there is no analogue of rule completeness | HIGH | Planner + templates | M1 six rules / M3–M4 the rest |
| M009 | db | Picasso plan diagrams / plan reduction | Sweep difficulty × item size on a 6×6 grid, colour by chosen plan, then **deliberately smooth** — collapse regions differing <20% in expected cost, because plan stability buys cache affinity and residency | C025 | DB plan diagrams are free; yours need real measurements, so the sweep is coarse | MEDIUM | Evaluation Suite | M6 |
| M010 | db | Predicate pushdown | A guard chain of classical filters ahead of every LLM operator, ordered by `cost_i / (1 − selectivity_i)` estimated from corpus statistics | C029 C028 C042 C031 | A DB predicate is exact; a cheap classifier has a false-negative rate that silently drops work | HIGH | Planner + Verifier Library | M1 / M3 OCR |
| M011 | db | Projection pushdown | Prune the JSON schema to requested fields and prune retrieved context by declared dependency, not similarity rank; prompt compression is the published lossy version | C199 C200 C201 C202 C219 | Relational projection is lossless *for the query*; context pruning is lossy and fails silently. One lens calls the DCE framing outright **decorative**. Compression also destroys cache prefixes | HIGH schema / MEDIUM context | Context Manager | M5 |
| M012 | db | Common-subexpression elimination | Content-address every LLM call by `hash(model, prompt_bytes, decode_params, tool_set, pipeline_version)`; exact-hash tier is sound, near-duplicate tier is not | C088 C228 C191 | Reuse preserves the distribution only at temperature 0 with a fixed seed. **Never serve a cached response into a self-consistency sample set** | HIGH | Router/Executor + Assembler | M0/M1 |
| M013 | db | Constant folding + semantic optimisation under integrity constraints | Never ask a model for anything computable; declared functional dependencies both shrink output tokens and become free verifiers | — | Constraints come from the TaskSpec author and a wrong one silently corrupts output — every constraint must double as an audit assertion | HIGH mechanism / MEDIUM "no prior art" | Intake + Verifier Library | M0–M1 |
| M014 | db | Partition pruning | Per **page**: if the text layer has >N chars with sane word statistics and ≥x% dictionary coverage, the page is born-digital and skips the VLM entirely; route the rest into difficulty buckets by cheap image statistics | C226 | A *bad* pre-existing text layer passes a char-count test and yields garbage — hence the dictionary check | HIGH | Planner + Intake | M0/M3 |
| M015 | db | Subquery decorrelation | Proposed as k-item batch prompting. **Largely rejected**: prefix caching beats batching for all B<10 exactly; batching wins only above B≈10, where semantic risk is worst | C214 C031 | Decorrelation is provably equivalent; batching is not. The cost case is weaker than assumed, and **vLLM continuous batching already gives the throughput win with zero semantic risk** | HIGH on the arithmetic | Router/Executor | M2, default B=1 |
| M016 | db | Join elimination | Graph reachability over the DAG: delete operators whose outputs nothing reads. ~30 lines, sound | — | Side-effecting steps are not dead even when unread — mark `pure: true\|false` | HIGH | Planner | M1 |
| M017 | db | Group-by pushdown / partial aggregation | Per-document partial aggregates at L0 then reduce; **the partial aggregate must be algebraic (counts, sets, ranges, typed digests), not prose** | C029 C030 | Most interesting summarisation targets are non-associative, where this is an approximation. No located paper states associativity as the correctness condition | HIGH typed / MEDIUM prose | Assembler + Planner | M3/M5 |
| M018 | systems | Strength reduction | Ask whether the step needs a model at all: `pdftotext`, perceptual hashing, regex/date parsers, a logreg classifier for intake; matured as **code synthesis** (one LLM call generates a deterministic function, then zero per-item inference) | C034 C044 C030 C026 C029 | None — same optimisation. Classical code fails differently (silently wrong on odd layouts), so it still needs the verifier. **Missing from the brief entirely** | HIGH | Intake + Capability Matrix (add tier L-1) | M0 |
| M019 | systems | Loop-invariant code motion | Invariant block strictly first and byte-identical, volatile content strictly last; then prefix caching locally and prompt caching on C1 | C226 C129 C130 | None structurally — but any per-item content before the invariant block destroys the match. Enforce with a template linter | HIGH | Planner templates + Assembler | M0/M1 |
| M020 | systems | Inlining/outlining; kernel fusion | Fuse iff `tokens(shared_context) > tokens(step1_output)` **and** same tier **and** one verifier checks both; otherwise decompose | C030 C026 C029 | Inlining is semantics-preserving; fusing prompts is not. **DocETL's measured evidence runs the other way: decomposition gives 25–80% accuracy gains.** Fusion is a latency/cost lever only | HIGH decision point / MEDIUM the rule | Planner + templates | M1, revisit M3 |
| M021 | db | Materialised views + incremental view maintenance | Digests, embeddings, entity tables and rollups as views with a declared definition and a **staleness key**; Adapton-style dirty propagation over `(step, input-hash)` nodes gives early cut-off | C182 C188 C228 C192 | IVM is exact for relational aggregates; prose digests are nondeterministic so "incremental" means cheaper, not identical. And you do not control the vendor's weights, so invalidation must be **time-boxed as well as key-based** | HIGH OCR / MEDIUM creative | Context Manager + Assembler | M3/M5 |
| M022 | db | Multiple-query optimisation (Sellis) and QPipe shared scans | Shared byte-identical prefix across the batch, plus **model grouping**: the Scheduler sorts the pending queue by model then prefix so all work for one resident model runs contiguously | C001 C002 C129 C226 | MQO shares *results*; prefix caching shares *computation state* and dies on one byte, silently. The discipline is byte-stability; assert on `cache_read_input_tokens` | HIGH | Scheduler + Context Manager | M2 |
| M023 | db | Broadcast vs shuffle, chosen by a size threshold | Cache-once `1.25S + N(0.1S+U)` vs re-send `N(S+U)` → **break-even at N=2** (5-min TTL), N=3 (1-hour). There is no interesting threshold: cache whenever the prefix is reused inside the TTL | C226 C129 | A broadcast has no correctness risk; a prefix cache dies silently at ~2.5× cost with nothing in the logs. **Add the `cache_read_input_tokens == 0` alarm on day one** | HIGH | Context Manager + Executor + Budget Governor | M2 |
| M024 | db | Sideways information passing / Bloom filters / dynamic filters | A cheap model emits **constraints, not answers** — doc type, language, layout class, present/absent fields, page ranges, candidate entities — so the expensive call does verification-shaped rather than generation-shaped work. For OCR: re-read only low-confidence regions | C029 C028 C042 | A Bloom filter has **one-sided error by construction**; a small model's "field absent" has two-sided error. **Recover soundness by designing the cheap extractor as a Bloom filter: recall ≈ 1, precision low** — and audit the regions you did not re-read | HIGH (two lenses call it the sharpest item) | Planner + Context Manager + Verifier Library | M3/M5 |
| M025 | db | Sampling-based cardinality estimation | The pilot, sized statistically: `n ≈ (1.96·CV/0.1)²`; at CV=0.5 that is 96 pages and 50 gives ±13.9%, at CV=0.8 ±22%. Stratify by difficulty bucket | C014 C022 C029 C098 | Every sample costs a real inference, so sample size is a budget decision and the instrument should be sequential (M088). **A 5% prefix of a corpus is biased** — difficulty is heavy-tailed *and ordered on disk* | HIGH | Planner + Evaluation Suite | M3 |
| M026 | db | `ANALYZE` / sketches | An Intake statistics pass with zero LLM calls: page count, bytes, text-layer chars and dictionary coverage, language, DPI/colour depth, MinHash clusters, estimated tokens. That table plus the golden set **is** the catalogue | — | DB statistics describe data; half of yours describes a *model* and expires on a schedule you do not control — version every statistic with the model id | HIGH — cheapest high-value component | Intake | M0 |
| M027 | db | Cardinality estimation as the dominant error source | The analogue is **per-item verifier-pass probability `p`**, estimated from cheap classical features via a gradient-boosted tree, never an LLM call | C014 C022 C033 C209 C245 C244 | Five failure modes (§B). **DISAGREEMENT:** routing lens says errors do *not* compound like join cardinalities so the estimator matters less; test-time and prebuilt lenses say compounding is real and it is the weak link. Both prescribe the same fix: **measure on a pilot, do not predict** | HIGH on the split / LOW that features predict accuracy pre-measurement | Router + Intake + Statistics Store | M1 buckets / M6 model |
| M028 | db | Cardinality estimation (the other half) | **Semantic-predicate selectivity** is a true cardinality analogue: it drives operator ordering and *is* observable after execution, so it is learnable and LEO-able and cheap | C033 C026 | Nothing structural — this is the half that transfers. The brief conflates it with quality estimation, which behaves oppositely | HIGH | Router | log M1 / model M6 |
| M029 | serving | Cardinality as a *size* that compounds | **Output-length estimation**: predict **rank, not magnitude**; use per-`(task_type, input_size)` empirical quantiles, not point estimates | C133 C134 C135 C136 C137 | Length is bimodal, so point estimates mislead. **DISAGREEMENT:** serving lens says OCR lengths are near-uniform so SJF buys nothing there and only the epistemics transfer; OR and routing lenses rank it a top M2 build because it feeds leases, batching and budget | MEDIUM-HIGH value; LOW prior art per routing lens, HIGH per OR/serving (four located papers) | Scheduler+GPU RM + Budget Governor + Router | M2 |
| M030 | db | Stale statistics as a silent bug | Every cached or learned artefact carries a version vector `(model_id+snapshot, prompt_version, decode_params, verifier_version, tool_versions, data_class)` **and** a time-box; revalidation is a scheduled job | C225 C226 | A DBMS controls its base tables; a vendor snapshot can be deprecated or silently re-served. A missing field in that key is the likeliest source of *silent* quality regression | HIGH structure / MEDIUM the 90-day figure | all; Statistics Store owns it | M0 schema / M6 expiry job |
| M031 | or | Zilberstein anytime performance profiles and their composition | Measure quality vs compute at ~5 points per `(task_type, tier)`, fit a concave curve, allocate by **equalising marginal quality per unit compute** (water-filling) — the same greedy-by-λ as M033 | C253 C254 C116 | LLM quality-vs-compute is not reliably concave (flat then jump; can decline with more samples) — use the concave envelope. And generation is not truly interruptible, so profiles are over **pre-committed budgets** | HIGH to measure / MEDIUM composition maths | Capability Matrix + Evaluation Suite + Router | M3 measure / M6 compose |
| M032 | or | Ideal-point and nadir normalisation from a payoff table | A rolling per-task-type payoff table (min/max cost, latency, verified quality across tiers, bucketed by size), refreshed nightly from Langfuse — the Capability Matrix's quantitative half | C226 | Difficulty varies enormously *within* a task type, so bucket by size first. **Unnormalised weights are uninterpretable — the commonest applied-MOO failure, and cheap to prevent** | HIGH | Capability Matrix + Evaluation Suite | M1 stub / M6 calibrated |
| M033 | or | Multiple-Choice Knapsack + its LP dual | Class = plan step, item = a config, value = expected quality, weight = expected cost. The LP is O(n) and yields **λ = currency per unit quality**, collapsing every online decision into `E[Δquality]·λ ≥ Δcost` | C261 C262 C242 | Steps are not independent, quality is not linear in k (it saturates), and MCKP assumes known values | HIGH formalisation / MEDIUM that greedy-by-λ is near-optimal | Router + Budget Governor | **M1 — build first** |
| M034 | or | Multi-objective DP over the plan DAG (Hansen/Martins labels) | Pareto labels per node with dominance pruning — the correct generalisation of interesting orders | C259 C260 | **Explicit pushback on the brief.** Labels explode with ≥3 objectives; Selinger's DP works because subplan costs *compose* and **AI step quality does not**; and your DAGs are 3–8 steps with ≤5 configs. Greedy priced by λ is within a few percent at 1/50th the code | MEDIUM on the property half / **LOW on the DP** | Planner | properties M1; **DP M6 or never** |
| M035 | or | Bin packing (FFD, variable-sized, multi-dimensional) | Three instances not to conflate: prompt packing (FFD **with a byte-identical shared prefix across bins**), KV admission (vLLM already solves it — do not reimplement), night-window packing (M040) | C129 | Packed prompts *interfere*; cap bin cardinality ≤10, use per-item delimiters, let the verifier fail one item and requeue it. The objective is not "fill the window" but "fill to the knee of the measured quality-vs-context curve" | HIGH that packing helps / MEDIUM optimal cardinality | Context Manager + Scheduler | M2 / M5 |
| M036 | or | Assignment problem / Hungarian | Min-cost matching of ready tasks to `{L1, L0, C1, C2}` slots, `∞` where data class forbids. **Put model load/unload time in the cost matrix (+90 s for a cold 70B) and model-grouping behaviour emerges with no special-case logic** | C258 | One-shot and static; use it as a repeated myopic step with no guarantee against a bad sequence. At 4 slots the O(n³) is irrelevant | HIGH mechanically / MEDIUM vs a good greedy | GPU Resource Manager | M2 |
| M037 | or | HEFT / CPOP list scheduling on heterogeneous processors | Upward rank → descending sort → earliest-finish-time assignment with idle-slot filling. **HEFT's `w[task][proc]` matrix *is* your Capability Matrix with latency instead of quality**, and it answers "which step gets the expensive tier": the one on the critical path, even if easy | C255 | Assumes known times, optimises makespan only (use cost-feasibility as a filter), and assumes tasks do not fail — yours fail verification and loop | MEDIUM-HIGH | Scheduler | M2 |
| M038 | or | SRPT / SJF / WSPT | Inside the server: adopt the located 2024–2026 length-prediction work. Across the Prefect queue: WSPT with `p` = predicted GPU-seconds, where the cheapest predictor is `task type + input tokens + a per-type historical median output/input ratio` | C256 C257 C133 C134 C135 C136 | Setup times make pure SRPT thrash (group by model, rotate groups); SRPT starves the long expensive jobs (add aging); **naive mean-prediction SJF is worse than FCFS when tail predictions are bad**; and vLLM gives continuous batching, **not** SJF — that layer is your gap | HIGH (four papers + a 1968 theorem) | Scheduler + GPU RM | M2 |
| M039 | or | EDF + checkpointing | Day/night is a **machine availability calendar**; declare `preempt_granularity` in the TaskSpec. Design rule: **preemption interval ≥ 10× reload cost** | C226 C163 | EDF assumes free instantaneous preemption; yours costs a model reload. And soft deadlines given hard-deadline machinery manufacture false urgency — use chance constraints (M049) | MEDIUM-HIGH | Scheduler | M2 |
| M040 | or | Job-shop / CP-SAT with cumulative resources and setup times | Horizon 8 h, `AddNoOverlap` per machine, **`AddCumulative` on VRAM**, precedence from the DAG, transition times for swaps, and **`AddOptionalInterval`** so the solver chooses what to defer to tomorrow | C234 | Durations are fat-tailed, so an optimal-for-nominal schedule is brittle. **Build to ~70% of the window and re-solve hourly** — packing to 100% is the commonest way OR deployments fail | HIGH capability / MEDIUM need before M4 | Scheduler | M2 simple → M4 CP-SAT |
| M041 | or | Lagrangian relaxation: a coupling constraint becomes a price | Two prices `λ_$` and `λ_gpu`; every task maximises `quality − λ_$·cost − λ_gpu·gpu_seconds`; the Governor adjusts them hourly. ~50 lines, restart-safe, explainable, and it degrades gracefully instead of hitting a budget cliff | C267 C273 | Subgradient ascent needs many iterations; one adjustment an hour against a non-stationary workload never reaches the optimal price. **The sign of the adjustment is the useful part — do not claim optimality** | HIGH as a pattern / LOW as an optimality claim | Budget Governor | M1 λ_$ → M2 λ_gpu |
| M042 | or | Lyapunov drift-plus-penalty (Neely) | The rigorous version of M041 at the same code size: `Q ← max(0, Q + spend − budget/slots)`, then minimise `V·(−quality) + Q·cost`. **`Q` is λ with an exact update rule, and it needs no workload forecast** | C273 | Asymptotic in slot count, and the constraint holds *on average with excursions* — put a hard LiteLLM key cap on top | MEDIUM-HIGH — **recommended instead of the hand-tuned M041 loop** | Budget Governor | M1 |
| M043 | or | Bandits with Knapsacks | "Maintain a price per resource and select on reward/price as budget depletes" — the theoretical justification that M041/M042's structure is right. WISERouter is the 2026 LLM instantiation with O(√T) regret | C267 C072 | Guarantees need large T and stochastic arrivals; you have hundreds of bursty decisions a month. **The structure transfers, the guarantees do not — do not cite a regret bound.** And the data-class gate must pre-filter the arm set, since it is feasibility, not cost | HIGH formalism / LOW that a BwK algorithm beats the λ loop | Budget Governor | concept for M1, no build |
| M044 | or | Revenue-management bid-price control | Accept an expensive-tier request iff its value exceeds the bid price of the resources it consumes — the right *reason* to refuse being that a better task will likely arrive first | C274 C275 | **Decisive: bid prices require a demand forecast, and one idea-driven user has none, so the LP is unidentifiable and it degenerates into the λ loop. Structurally right, practically unusable at n=1.** Salvage the **value class** tag (`throwaway/useful/important/critical`) because λ needs a value input | HIGH right / HIGH unusable | Budget Governor (concept); value-class tag in TaskSpec | M0 tag, **no build** |
| M045 | or | M/G/1, Pollaczek–Khinchine, Little's law | Honest ETA via a **P90** from measured pilot variance; size the night window for **ρ ≤ 0.7**; Little's law as a free accounting check | — | Single-user arrivals are **not Poisson** — bursty and self-correlated. **Recommendation: skip M/G/1 entirely and bootstrap-resample the pilot's 50 measured service times.** Fewer assumptions, less code | MEDIUM (the variance-matters lesson survives; the numbers do not) | Scheduler (ETA) | M2/M3 |
| M046 | db | Query progress indicators | Work unit = pages completed; estimate from a running rate with a **stratified denominator** per difficulty bucket; report an interval, not a point | C006 C024 | DB progress is monotone in tuples; yours **regresses** when escalation re-runs items. Model escalation as extra work with its own rate or the ETA is systematically optimistic | HIGH | Scheduler + Assembler | M2/M4 |
| M047 | or | Batch-service queues (threshold on length *and* age) | Hold cloud-eligible tasks in an accumulator; dispatch when `queue_length ≥ B_min` **OR** `oldest_age ≥ A_max` from deadline slack. **Make "deadline ≥ 1h" a routable TaskSpec property at M0** | C226 | Turnaround is uncertain and not yours to control — batch only with slack ≥ 2× observed P90 and keep a synchronous escape hatch. Evaluate the Data Class Gate **before** submission; key results by `custom_id`. **Cache hits inside a concurrent batch are best-effort, so batch-vs-cache is a genuine fork** | HIGH — the single largest cost lever, and it is pure scheduling | Scheduler + Budget Governor | M2, M3–M4 |
| M048 | or | Robust optimisation / min-max regret | Three scenarios per estimate (×0.5 / ×1 / ×3, asymmetric), evaluate all plans under all three, pick min-max-regret. **It favours early cheap verification and bounded blast radius, and that behaviour emerges from the criterion rather than a hand-written rule** | C283 C014 | The multipliers are a guess — replace with measured P10/P50/P90; and it is conservative by construction, so relax as calibration improves | MEDIUM-HIGH | Planner | M1 fixed / M6 measured |
| M049 | or | Chance constraints | `P(finish ≤ T) ≥ 0.9` scheduled against `Σμ + 1.28·√(Σσ²)`; **the planner then automatically reserves slack proportional to uncertainty** with no special-case logic | — | Independence across steps is false (a hard document is hard at every step) — **bootstrap whole logged trajectories, not per-step durations**; the normal approximation understates heavy tails; and at M1 use σ = 0.5μ flagged in code as a placeholder | HIGH mechanism / MEDIUM numbers | Planner + Scheduler | M2 |
| M050 | db | Mid-query re-optimisation (Kabra & DeWitt; Markl; Spark AQE) | Every batch boundary is a re-optimisation point; trigger when `actual > λ·estimated` (λ≈2) **and** remaining work > re-planning cost. Add **ABORT/PAUSE** at a Prefect approval when the pilot shows a budget or deadline breach | C010 C011 C038 | DB re-optimisation is safe because the partial result is still correct; here it changes the **output distribution**, so the corpus becomes heterogeneous. **Stamp every output with `plan_id` and stratify the audit by plan version, or the rule-of-three bound is fictional** | HIGH (four lenses call it the best transfer in the brief) | Scheduler + Planner + Evaluation Suite | M3/M4 |
| M051 | db | LEO feedback + `EXPLAIN ANALYZE` | One `plan_trace` row per task with estimated *and* actual for every quantity; the correction is deliberately **not ML** — a running median of `actual/estimated` per bucket, n ≥ 20, clamped to [0.5, 2] | C012 C074 C227 C229 | LEO's target is measured exactly; `p_accept` is seen only through the verifier, so the loop inherits its bias and can converge confidently to a wrong `p`. **Break it by auditing a sample of *accepted* items — the loop needs an unbiased anchor.** Langfuse is a log, not a statistics server: build a materialised summary table | HIGH | Statistics Store | M0 schema / M6 loop |
| M052 | db | Plan Bouquets: geometric cost-doubling with an abort test | A cascade with geometrically increasing tier costs; **the doubling argument transfers exactly on cost** — stop at tier j and total spend ≤ 2× the cheapest sufficient tier without knowing difficulty | C007 C008 C062 C082 | The bouquet guarantee rests on an **exact** abort test; yours is a verifier with false accepts, and a false accept stops the cascade with a wrong answer. Quality is also not monotone in model size. **Net: you inherit a cost regret bound, never a quality bound.** Do not quote the MSO constant — it was not verified | HIGH that the mapping is inexact | Router + Verifier Library | M1 |
| M053 | db | Least-expected-cost optimisation | **`c + v < p·C`** — the one rule to hard-code, with `p` from a Beta posterior (Jeffreys prior; 47/50 → 0.936, CI [0.84, 0.98]); use the CI **lower** bound for max-accuracy, the mean for min-cost | C021 | Assumes the accept event *is* "the answer is good"; with false-accept rate `f`, `f(1−p)` is silent damage. **Consequence: with local electricity at ~£0.0001/GPU-s the inequality nearly always holds, so under a cost objective the cascade collapses to "always local first" — the Router's real job is deadline and quality-risk scheduling, not price arbitrage** | HIGH arithmetic / LOW citation | Router + Capability Matrix | M1 |
| M054 | db | Eddies / adaptive query processing | Per-item routing learning from observed per-bucket accept rates | C009 C064 C081 | **Breaks harder than the brief assumes:** eddies exploit *commutativity*, and LLM steps rarely commute. **The mapping survives only for the commutative guard/filter prefix (M010)**, where it reduces to learning `cost/(1−sel)` online. For the body it is a bandit, not an eddy. RouteLLM's weights are Arena-preference-trained — use its harness, not its weights | HIGH | Router | M1 filter order / M6 bandit |
| M055 | db | Bao: Thompson sampling over a small hint set | **The learned component to build.** ≤8 plan hints per task type, Beta posterior on verifier pass per `(task_type, difficulty_bucket, hint)`, pick `E[quality] − λ·cost` from the **data-class-filtered** arm set. ~50–200 lines, zero LLM tokens, degrades to the Capability Matrix | C013 C031 C062 | Bao's reward is free and exact; yours costs money, so exploration is expensive — run it only where automatic verifiers exist, seed posteriors from the golden set, share arms via hierarchical priors. **Non-stationarity is severe: discount at γ≈0.99/day and treat a prompt edit as a new arm.** **DISAGREEMENT:** two lenses report finding no Bao-shaped bandit-over-hint-sets in the AI literature (possible novelty); MOAR's directive bandit is the closest, one level up | HIGH right component / MEDIUM beats a frozen table within a year | Router | **log arms M1**, switch on M6 |
| M056 | db | Learned optimisers (MSCN / Neo / Balsa) | The brief's "learned router from logged decisions" | C033 C067 C068 C064 | **Unsound as written.** Logs are off-policy and confounded — the policy chose the arm *because* of features that also predict the outcome, so a supervised router reproduces and validates its blind spots. **Two fixes, the first unretrofittable: (a) force a random arm on ≥2% of tasks from M1 and log the counterfactual; (b) prefer a bandit.** RouterEval (200M+ records) finds most routers have "significant room for improvement"; RouteGuard says a deployer rarely knows before shipping whether routing helps. **No lens located evidence that learned routers beat rules for a single user with a narrow task distribution** | HIGH | Router + Evaluation Suite | **ε-logging M1**; router M6 at the earliest |
| M057 | llm-research | Contextual bandits (LinUCB) | Context = cheap features, arms = plan templates, reward = `verified_quality − λ·cost`. 2026 work is close: **UniScale** makes model choice × sample count a single arm; **OrcaRouter** is offline prior + online LinUCB; **TRACE-ROUTER** routes once per *task* with delayed feedback | C073 C074 C075 C076 C077 C078 C079 C269 | Linearity is strong (quality-vs-difficulty is sigmoid); `d × arms` needs ≥1,000 observations; **honest read: an 8-arm bucketed Thompson sampler likely stays better than LinUCB for the life of the project outside OCR-scale work.** Extending to 7 plan dimensions explodes the arm count — **factorise**: rules decide decomposition and data class, the executor decides caching and batching, and only `(tier × k × prompt variant)` reaches the bandit. TRACE-ROUTER argues for **per-task, not per-call** routing in agentic runs | HIGH papers exist / MEDIUM they beat a fixed table at your volume | Router | M6 (prototype M2) |
| M058 | or | Conservative / safe bandits | Explore only while `cumulative_quality(router) ≥ (1−α)·cumulative_quality(baseline)`, α≈0.05, surplus ledger in Postgres; never explore on `important` tasks or on the final step | C268 | The guarantee needs a measurable reward per round, so surplus accrues only on verified tasks — a reason to verify more. No LLM-routing paper doing this was located, so it is a modest differentiator | MEDIUM-HIGH | Router + Budget Governor | ledger M1 / bandit M6 |
| M059 | or | Luby restarts | Retry budgets in Luby sequence (512, 512, 1024, 512, 512, 1024, 2048…), escalating tier only when the cumulative budget exceeds the next tier's cost | C278 | **The guarantee requires i.i.d. restarts. LLM retries at t=0 are *identical*, not independent; at t>0 they are correlated. Use the schedule shape but require every restart to perturb a plan element** (seed, temperature, variant, decomposition) — otherwise escalate directly. Do not claim the bound | MEDIUM | Router (retry policy) | M1 |
| M060 | or | The doubling trick / competitive ratio | k = 1, 3, 9, stopping on verifier pass or sample agreement; total spend ≤ ~4× an oracle that knew k — a guarantee, and the answer to "just set k=5 for everything" | C278 C103 | The 4× bound assumes work at budget B is wasted, true for restarts but **not** for self-consistency (earlier samples count) — so the real cost is better and the bound is loose in your favour. For free-form prose the early stop disappears | MEDIUM-HIGH for structured (your first workload) / LOW for prose | Router + Verifier Library | M1 / M3 |
| M061 | systems | Multilevel feedback queues **with demotion and aging** (Corbató, CTSS) | Your ladder is the promotion half only, so spend ratchets up monotonically. Add: per task type keep `consecutive_successes`; at N≈20 route ε≈10% of that type one tier **down** and record the outcome; if the cheap tier passes, drop the Capability Matrix minimum permanently. **That ε-demotion trial doubles as the exploration arm M056 needs** | C181 C013 | CTSS's quantum is a hard cheap unambiguous signal; your "failure" is a verifier with its own FN rate, so demoting on a noisy verifier quietly degrades output. **Demotion must use the *audit* verifier (expensive, sampled), not the inline one.** No LLM system demoting a task type after success was located | HIGH — the omission in Routing Policy v0 is real | Router | M1 counters / M2 ε-trial / M6 loop |
| M062 | systems | Tiered JIT with invocation counters (HotSpot) | A counter table per `(task_type, data_class, prompt_template_hash)`; a nightly job enqueues a LoRA distillation on the idle 3090s for any row crossing an **evidence** gate (≥500 examples, ≥95% pass rate on the C1 outputs used as labels, ≥10% of spend), using outputs you already paid for. Deoptimisation is the mirror | C184 C005 | C2's output is semantically identical to the interpreter's; a distilled specialist is not, so "deopt" needs a verifier and a holdout. HotSpot re-profiles continuously; a LoRA retrain has a day of latency. **The binding constraint is human maintenance, not GPU time — expect at most one or two specialists ever** | HIGH mechanism / MEDIUM that it pays at 3,000 pages/month | Router + Capability Matrix + specialist registry | counters M1 / trigger M6 |
| M063 | db | AutoAdmin index advisor and the optimiser's *what-if* interface | Build a distilled model iff `F × Δc × H > B` **and** the golden-set quality delta ≥ 0 within CI. **The transferable insight is the what-if part: evaluate a candidate small model offline by replay against logged `(prompt, accepted-output)` pairs at zero production risk — your trace store *is* the what-if interface** | C005 | An index never changes results; a distilled model does, so the space budget becomes a **quality floor** and every base-model change forces revalidation — a maintenance cost indexes do not have. `H` is short. **Honest prior: this advisor will mostly say "no", and that is a useful answer** | MEDIUM-HIGH | Evaluation Suite + Router | M6 |
| M064 | llm-research | Cascade classifier / cheap-predicate-first; FrugalGPT's learned deferral scorer | Cheapest→dearest with a scorer, where **τ is calibrated, not guessed** — to a stated ε/δ against an oracle plan, or to a precision *and* recall target (SUPG-IT refines two thresholds as labels accumulate). The optimal-stopping form is a provable **two-threshold rule on the belief `b`**: accept if `b > b_hi`, escalate if `b < b_lo`, verify in between | C062 C083 C084 C029 C082 | **This retires "escalate one tier after 2 failed local verifications" — an uncalibrated constant with no error budget; keep it only as a hard loop guard.** Breaks: calibration is per task type *and* data distribution and drifts silently; logprobs are unavailable on hosted reasoning models so C1 needs agreement-based signals costing k×; the guarantee is relative to the **oracle plan, not truth**; belief updates need a calibrated verifier likelihood ratio; and **escalating a broken *prompt* to Opus wastes money — add a "model-shaped or prompt-shaped failure?" discriminator (all k samples failing the same structural check ⇒ prompt)** | HIGH | Router + Verifier Library | M1 heuristic / M6 calibrated |
| M065 | llm-research | Ex-post self-verification (AutoMix) — mid-query re-optimisation with quality as the "actual" | The small model answers **then** few-shot self-verifies; a **meta-verifier framed as a POMDP over latent correctness** decides escalate/accept rather than thresholding the raw score. >50% cost reduction at comparable performance | C063 | Self-assessment is systematically overconfident; the POMDP is a patch needing labelled data for its observation model. **For OCR you have a better signal, so the POMDP is unnecessary — use it only in the non-OCR quick-task loop.** Reusable idea: never threshold a raw self-confidence score; calibrate against observed outcomes. **Brief correction: AutoMix's first author is Aggarwal, not Madaan** | HIGH architectural / MEDIUM the meta-verifier's complexity | Verifier Library + Router | M1 quick-task loop |
| M066 | llm-research | Ex-ante quality-gap prediction (Hybrid LLM) | A small encoder predicts the small-vs-large quality gap; route small when the gap is below a sliding threshold, producing a Pareto curve | C081 | Needs thousands of paired quality labels on in-distribution data, and they go stale on every model release. **The analogue of statistics going stale after a bulk load, except your bulk load is a monthly model release.** Located-status disagreement: db-internals located Ding et al. via OpenAlex; routing and breakpoints could not (routing's title search matched a *different* 2025 paper — do not conflate) | MEDIUM mechanism / HIGH bad fit now | Router / Capability Matrix | M6 at the earliest, probably never |
| M067 | llm-research | Preference-data routing with a calibrated traffic fraction (RouteLLM) | **The transferable piece is the threshold-calibration trick, not the router**: express the policy as "send ≤ X% of traffic to C1" and solve for the threshold on your own logged scores. ~20 lines, and it makes the dial interpretable | C064 | It routes between exactly two model classes on Chatbot Arena chat preferences; you have six tiers and a mostly-OCR workload, so the checkpoints are out of distribution. The %-to-cloud dial is a **budget** control, not a routing control | HIGH trick / HIGH checkpoints do not transfer | Budget Governor | M2, refined M6 |
| M068 | llm-research | Query hints / session `SET`: the user declares intent and the optimiser honours it | Arch-Router matches queries to **user-declared domains or action types in natural language**, mapped to models by an operator-edited policy — the routing policy is **editable text, not learned weights**. **This validates your existing Capability Matrix design** | C069 C087 | It swaps a hard estimation problem for a taxonomy-maintenance problem, and taxonomies rot. Intent says nothing about *difficulty*. A YAML table plus `sentence-transformers` kNN gets the same thing at zero VRAM | HIGH philosophy / MEDIUM a 1.5B router earning its VRAM | Capability Matrix + Intake | M0/M1 |
| M069 | llm-research | TPC-H / JOB: a fixed workload with ground-truth costs so optimisers compare without running | Build a **private RouterBench**: run the golden 50 against every tier once, store outcome/cost/latency in Postgres, then evaluate candidate policies by **offline replay, for free**. SemBench is the public JOB-equivalent. ASlib supplies the reporting discipline: always report against **SBS** and **VBS** as the fraction of the gap closed | C065 C066 C032 C247 C037 | Replay assumes `(query, model)` outcomes are deterministic and plan-independent; with t>0, self-consistency or agent loops they are not — fine for tier comparison, wrong for sampling-count choices. And replay only scores already-observed trajectories, so **during the pilot deliberately run every document through 2–3 tiers** (a real 2–3× pilot cost, a real payoff) | HIGH | Evaluation Suite | **M0** — the golden 50 *is* your RouterBench |
| M070 | llm-research | Selinger's core claim: the right plan depends on the statistics of the input | Compute-optimal test-time allocation: bucket difficulty first, then look up the plan — **including which *axis* of test-time compute to spend on**, because Snell et al. find the axis flips with difficulty (easy ⇒ sequential revision; hard ⇒ parallel search against a verifier). 4× over best-of-N; a small model + TTC beats a 14× larger one at matched FLOPs on easy/medium | C098 C099 | Snell's bins are cleanest when oracle-derived and a *predicted* bin loses some gain by an unverifiable amount; difficulty here is a property of a task not yet performed. **And both results are maths/coding benchmarks with clean verifiers and high reasoning content — OCR+extraction is perception with an excellent verifier and near-zero reasoning, so expect the mechanism to transfer and the numbers not to** | HIGH adaptive > uniform / MEDIUM the size of the gain here | Router + Capability Matrix + Planner | M1 two buckets / M6 calibrated |
| M071 | llm-research | Online aggregation's stopping rule | **Adaptive-Consistency already *is* the beta-binomial machinery the brief asks for**: sample one at a time, maintain counts over answer-equivalence classes, stop when the posterior that the modal class wins exceeds `1−δ`. **Up to 7.9× fewer samples for <0.1% mean accuracy loss.** For OCR the equivalence function is free | C103 C102 C015 | Needs an equivalence relation, so it degrades to uselessness on open-ended generation. Worse, self-consistency's *premise* fails on systematically biased tasks where the model is confidently and consistently wrong — silently. **Agreement is a cheap proxy verifier with a known failure mode, not a verifier.** Majority voting is invalid for creative tasks | HIGH — two lenses call it the highest value-per-line item (~150 lines) | Verifier Library + Scheduler (sampling controller) | **M1** |
| M072 | llm-research | Redundant execution with a cheap arbiter | Best-of-N = **coverage** `C(N)` × **selection accuracy** `S`. Coverage rises ~log-linearly in log N; `S` is flat and set by the verifier. **So N has a ceiling determined entirely by `S` — N scales with verifier fidelity, not with difficulty.** Deterministic verifier ⇒ spend on N; LLM judge ⇒ spend on the judge | C100 C101 C114 C104 | The gap between a paper's `pass@k` and what you can ship is exactly `S`, and papers report coverage because it flatters. Brown's 15.9%→56% works **because SWE-bench ships unit tests**. At 80% judge–human agreement, `S ≲ 0.8` regardless of N. And N costs N× generation *plus* N× verification | HIGH (Brown and Zhao state it explicitly) | Verifier Library + Router — make `N_max` **derived** from `S` | M1 plumbing / M3–M4 verifiers |
| M073 | llm-research | (no DB analogue) Verification scaling and pairwise scrutiny | (a) **Comparative verification** — "which of these two is better, and where do they diverge?" localises the error; (b) **rewrite-to-verify** — transform to a mechanically checkable form first. For OCR: diff two engines and adjudicate only divergent spans; the DBVR field schema *is* the verifiable form | C104 | Their gains use a frontier scrutiniser; a 3090-class judge is weaker, pairwise doubles judge calls, and position bias must be cancelled by order-swapping | MEDIUM-HIGH (paper located; the OCR transfer is a lens's inference) | Verifier Library + Assembler | M3–M4 |
| M074 | llm-research | The optimiser's own time budget; rate control in video coding | **Two brief premises are dead on C1.** `thinking:{budget_tokens}` is **rejected with HTTP 400** on Opus 5 / Sonnet 5 / Fable 5–5.1 / Opus 4.7–4.8. The live lever is `output_config:{effort: low..max}`, GA, default `high`, with adaptive thinking; a beta `output_config.task_budget` (min 20,000) gives an **advisory** ceiling an agent can pace against, unlike `max_tokens` which is an invisible hard cut | C226 | **No published cost-quality curve per effort level exists** — vendor guidance is explicitly directional (strong on coding/agentic, weak on chat/classification; "lower effort on the newest models often matches prior-generation at high effort"). **The local tiers have no equivalent knob at all, so the effort column is not commensurable across tiers and must not be one scalar.** A mid-conversation effort change **invalidates the message cache**, and caches are model-scoped. **Judge cost per completed task, not per request.** Two lenses recommend measuring **Opus 5 at `effort:"low"` against the whole within-C1 cascade before building the cascade** | HIGH API surface (first-party) / LOW any quality-per-effort number | Router + Budget Governor (per-*route* column) | M0 get the parameter right / M6 tune |
| M075 | llm-research | An optimiser that spends 30 s planning a 200 ms query | Overthinking is measurable and there is a **wide flat region**: ThinkPrune halves reasoning length for ~2% on AIME24; L1 shows a 1.5B length-controlled model matching GPT-4o at equal short lengths. Operationally: **start every task type at low/medium effort or a short reasoning budget and *earn* escalation** | C105 C106 C107 | L1 and ThinkPrune are *training-time* interventions on open weights and land on L0/L1 only if you run RL on 3090s, which you will not. Only the empirical *shape* transfers, and ~50%-for-2% is one 30-item benchmark with one model — do not quote it as your expected saving | HIGH the flat region exists (three located papers) / MEDIUM generalisation | Router default policy | M1 |
| M076 | llm-research | Mid-query re-optimisation applied to the *critique* edge | Generate → critique → revise, where **the load-bearing question is where the critique's information comes from**. External signal (compiler, tests, schema validator, retrieval hit, second OCR engine) ⇒ genuine feedback control; the same model's unaided judgment ⇒ tokens spent and frequently a *worse* answer. DocETL's **gleaning** is the bounded measured form with synthesised validation prompts | C113 C119 C125 C030 | **Design rule enforced as a type constraint, not a guideline: the Verifier Library must refuse to build a refinement loop with no external signal on its critique edge.** Self-Refine's own tasks include several with an implicit external signal. Judges from the generator's family share its blind spots | MEDIUM (positive paper located, negative literature not) / HIGH confidence in the gate | Verifier Library + Scheduler | M1 generic / M3–M4 dual-engine OCR |
| M077 | llm-research | (closest: a constraint check on the result) Chain-of-Verification | Draft → generate verification questions → **answer each independently, without the draft in context** → revise. **The independence is the whole trick**: conditioning the check on the draft makes the model repeat its own hallucination | C111 | ~1+k calls, and the answers cannot reuse the draft's cache *by design* — genuinely expensive per item, so it is a **factuality** lever, not a general one, and it cannot fix what the questions do not probe | HIGH existence and mechanism / MEDIUM magnitude | Assembler + Context Manager | M5 |
| M078 | llm-research | The cost model: systematically wrong in known directions | LLM-as-judge with mandatory corrections: **order-swap every pairwise judgment and treat disagreement as *abstention*, not a coin flip**; normalise for verbosity; never let a model judge its own output where it matters (free on your box); and treat the judge as an **instrument** with a permanent human-labelled calibration set, tracking judge–human agreement — **that number *is* the `S` of M072** | C110 C123 C128 | The ">80% agreement, matching inter-human" headline is over-read: preference between two chat answers on MT-Bench with a 2023 model, and 80% is a hard ceiling on anything depending on it. **Worse: train a learned router on judge scores and you hill-climb into judge-pleasing outputs — the LEO analogue is actively dangerous here, because actual cardinality is ground truth and a judge's opinion is not** | HIGH on the biases and on the Goodhart warning | Verifier Library + Evaluation Suite | M1 wrappers / M6 calibration |
| M079 | llm-research | Predicate pushdown below a join; pruning a partial plan before full expansion | Process reward models score partial work and kill branches early, paying only for the prefix | C114 C124 | A PRM needs step-level labels you do not have and cannot cheaply get. **The substitute you already have is better: the DBVR template's per-stage acceptance tests are step-level deterministic verifiers — five prune points at r ≈ 0 cost. Do not train a PRM; instrument the template** | HIGH on both the paper and the substitution | Verifier Library + Planner templates | M3–M4 |
| M080 | llm-research | (closest: a consistency check across replicas) Semantic entropy | Sample K, cluster by **bidirectional entailment** with a small NLI model, take entropy over meaning clusters; high entropy ⇒ confabulation. The same K samples already paid for self-consistency serve both, and O(K²) small-NLI calls are negligible on a 3090. No ground truth needed | C115 | It detects **confabulations**, not systematic error — and a mis-read font or a mangled table produces *low*-entropy wrong OCR. **So it is a poor verifier for OCR itself and a good one for downstream free-text extraction and summarisation. Put it on the right routes only** | HIGH (Nature; the failure mode is stated by the authors) | Verifier Library + Router | M1 extraction routes / M6 threshold |
| M081 | llm-research | Parallel plans with different physical properties, merged — except the merge is generative | Mixture-of-Agents: heterogeneous proposers, refining layers, a final aggregator. **On 3×3090 you can run three genuinely different open-weights models concurrently — exactly the heterogeneity the method needs, and cheap only because you own the hardware** | C112 | Be suspicious of the 65.1-vs-57.5 AlpacaEval headline: that benchmark is **LLM-judged and length-biased**, and MoA outputs are long by construction — the exact failure mode that manufactures the result. Cost is ~6–9× a single call. **Treat MoA as a creativity/diversity lever, not an accuracy lever.** It also wants three *different* models on three cards, conflicting with the NVLinked L1 pairing | MEDIUM paper / **LOW that the number reflects real quality gain** | Planner template + GPU Resource Manager | M2 scheduler / M5 |
| M082 | llm-research | A physical-operator parameter — except here it changes semantics | **`temperature`, `top_p`, `top_k` are removed and return HTTP 400** on Fable 5/5.1, Opus 5, Opus 4.7/4.8, Sonnet 5; they survive only on Haiku 4.5 and the 4.6 generation and older. **Min-p** sets a dynamic floor proportional to the top token's probability, decoupling adventurousness from incoherence. Defaults: min-p ≈0.05–0.1 with t≈1.0 on creative routes, greedy on extraction routes | C108 C109 C226 | **Decoding params are a LOCAL-TIER-ONLY column — and with them, the whole "temperature as the creativity knob" question.** Even locally, temperature correlates only weakly with novelty and not at all with cohesion or typicality. Min-p's evaluation is partly LLM-judged creative writing, inheriting M078's biases — a well-motivated default, not a proven win | HIGH on both papers and the API restriction / MEDIUM min-p magnitude | Router / Capability Matrix (tier-scoped column) | M0 config / M1 |
| M083 | llm-research | (no DB analogue, and its absence is telling — a DB never declines to answer) | **Abstain / route to human as a first-class plan terminal** with its own cost (human minutes) and quality; the optimiser then *chooses* it when the marginal machine cost exceeds the human cost. Triggers: semantic entropy, order-swap judge disagreement, Adaptive-Consistency non-convergence, two failed verifications | C115 C110 | The human is a **tier with capacity 1, a very low rate limit and a very high unit cost** — a clean fit for the lease abstraction, and `cloud-after-approval` is already an abstention with a human resolver, so generalise it rather than build a second one. **Critical: an approval-gated task must *release* its GPU lease and checkpoint before queueing, or one unseen notification silently serialises the entire 1,000-document run** | MEDIUM-HIGH (no single paper anchors it) | Router + Budget Governor + Data Class Gate + Scheduler | M1, extended M3–M4 |
| M084 | or | Value of Information (Howard 1966) — EVPI / EVSI | **Prices verifiers arithmetically, and it is a spreadsheet.** `EVPI = p × min(C_bad, C_redo)` — **if EVPI is below the verifier's cost, no verifier of any quality is worth running.** For an imperfect verifier, EVSI comes from the confusion matrix. Non-obvious consequence: **as local models improve, `p` falls and verifiers that were worth running stop being worth running — recompute quarterly**, because most pipelines never remove a verifier and pay for it forever | C277 | `C_bad` is frequently unquantifiable (the cost of a hallucinated citation in a research note?), and it assumes verifier errors are independent of generator errors. VoI and λ (M033) are the same inequality from two directions. **No lens located an LLM-orchestration system pricing verifiers this way — a genuine, cheap differentiator** | HIGH mechanism / MEDIUM coverage | Verifier Library + Router | M1 design-time sheet / M4 runtime |
| M085 | or | Russell & Wefald's value of computation; Horvitz's bounded optimality | The **myopic approximation** makes metareasoning cheap enough to run: ask only "if this is the last computation I buy, what is its expected value?". With M084 it is a table lookup. **This is the theoretical licence for the whole "the optimiser must be cheap" constraint — metareasoning that costs as much as the object-level reasoning is self-defeating, and the field named that failure mode 35 years ago** | C251 C252 C116 C254 | You cannot introspect an LLM the way Russell & Wefald introspect a search tree, so `E[Δquality]` must come from logged `(extra-compute, quality-delta)` pairs per task type — the Capability Matrix again. And De Sabbata's 20–37% is *training-time* metareasoning inside one model; **do not cite it as your expected saving** | HIGH framing / MEDIUM the numbers | Router + Capability Matrix | M1 framing / M6 numbers |
| M086 | llm-research | Predicate ordering by cost/selectivity — one of the cleanest transfers in the sweep | **Order the Verifier Library by fidelity ÷ cost, cheapest first.** For OCR the near-free verifiers (dual-engine character agreement, lexicon hit-rate, layout consistency, field regex + checksum on dates/totals/VAT/IBAN) have r ≈ 0 and fidelity ≈ 1; **an LLM judge should only ever see the residue they flag as ambiguous** | C029 C062 | **Verification-cost dominance is a hard gate: only cascade when `C_verify + C_cheap·(1+p_fail) < C_expensive`**, else run the expensive plan directly. And a verifier's errors correlate with the generator's when they share a family | HIGH (arithmetic) | Verifier Library + Router | M1 rules / M3–M4 OCR |
| M087 | llm-research | (no DB counterpart at all) Verifier fidelity `S` as a second weak link | Store two Betas per verifier — `P(pass\|correct)` and `P(pass\|wrong)` — estimated only on the human-labelled set. **It bounds everything: M072's N ceiling, M052's quality bound, M053's `f`, M064's likelihood ratio, and the audit's validity.** Report the bound *and* the miss rate, or report neither | C110 C072 | A DB cost-model error costs *time*; a verifier-fidelity error costs *correctness*, because plans are not semantics-preserving. **Calibrate verifiers for zero false-accepts and tolerate false-rejects — a false reject costs money, a false accept costs correctness. This inverts the DB priority order: a DB spends on the cost model because it has no verifier; you should spend on cheap sound verifiers. A cheap sound verifier makes a mediocre optimiser safe; a brilliant optimiser with a weak verifier is not safe at any price** | HIGH | Verifier Library + Statistics Store | M0 define / M3–M4 measure |
| M088 | db | Online aggregation → Wald's SPRT | **Improves on the brief's audit.** At `p0=2%`, `p1=8%`, α=β=0.05: each clean page adds ≈ −0.062, each defect ≈ +1.386, accept below −2.944, reject above +2.944 — so **~48 consecutive clean pages accepts the lot and ~3 quick defects rejects it**. At `p0=1%, p1=5%`, E[N] ≈ 107 if the true rate is 1% and ≈ 64 if it is 5%, against 300 for fixed-n rule-of-three evidence. **30–60% cheaper for the same decision quality, and it stops early on a bad run** | C015 C276 C279 | SPRT assumes **i.i.d.** observations and OCR defects cluster by scanner/font/form — randomise the audit order and treat a cluster as a *stratum* signal. It has no fixed upper bound (truncate at n=100). It answers "is the lot acceptable", not "what is the rate". **And the audit sample must be drawn independently of the verifier's output, including from the accepted set.** Use SPRT to *decide*, Clopper–Pearson to *report* | HIGH (Wald–Wolfowitz optimality is a theorem) | Verifier Library + Assembler | M3–M4 — **highest-value OR item for workload 1** |
| M089 | or | Acceptance sampling: OC curves, AQL/LTPD, Clopper–Pearson | **The arithmetic the brief has not confronted.** `n=50, c=0`: P(accept) = 0.78 at p=0.5%, 0.605 at 1%, 0.36 at 2%, 0.077 at 5% — **it rejects a genuinely-0.5% lot 22% of the time and accepts a 2% lot 36% of the time. Not well-calibrated, just small.** `n=125, c=3` passes a 1% run 96% of the time and catches a 5% run 88%. Rule of three: n=50→6%, n=100→3%, n=300→1%, and **n is independent of corpus size** | C279 C280 C284 C029 C045 | "Defect" must be a crisp per-item predicate, and OCR quality is continuous — **define the binary criterion in advance or the audit is meaningless**. The lot is heterogeneous, which is the likeliest way it misleads you. The rule of three bounds the rate **only at zero defects** — switch to exact binomial on the first one (exact one-sided 95% upper bound for 0/50 is 5.82%; the normal approximation gives a zero-width interval and is simply wrong). And the bound is on "defects the verifier catches" | HIGH (direct binomial arithmetic) | Verifier Library + Evaluation Suite | M4 |
| M090 | or | SPC control charts: Shewhart p-chart, CUSUM, EWMA | A p-chart on the sampled defect rate per ~100-document batch with CUSUM for small shifts; also chart **cost per successful task** and **escalation rate** (the earliest warning that the local tier regressed or the mix shifted). Add a standing **canary**: 10 fixed golden items re-run nightly against every tier. **The provider-side silent model change is the one thing you cannot otherwise detect, and the canary is the only thing that will tell you** | C240 | Control limits need ~20 in-control batches — bootstrap them from the canary. Six charts at 3σ produce false alarms reasonably often; set a false-alarm budget. **Do not build a monitoring system — put the numbers in Prometheus/Grafana, which you already have** | HIGH | Evaluation Suite + Grafana | M3 canary / M4 p-chart |
| M091 | llm-research | (no DB analogue) The audit sample size as a decision variable | **Make `n_audit` a plan variable the optimiser chooses**: a tighter guarantee costs more audit, and that trade-off belongs in the objective alongside model choice. Most systems fix `n` arbitrarily | — | Presupposes M087 (measured verifier fidelity) and M089 (a defined defect predicate); without both, choosing `n` is choosing the width of an unknown | MEDIUM-HIGH | Verifier Library + Assembler + Router | M3–M4 |
| M092 | db | Stratified sampling and the independence unit | Stratify by **plan version** (M050 stamps `plan_id`), by source/scanner/era/language and by difficulty bucket; use **Neyman allocation** `n_h ∝ N_h·σ_h`, sampling more heavily from strata the estimator flags as hard | C276 C279 | **The independence unit is the live question: ten pages of one document are one sample, not ten.** Rule-of-three across a run whose first 200 items used plan A and the rest plan B, or across non-independent pages, gives a **fictional** 95% bound. Cluster sampling, not simple random sampling | HIGH (statistical fact) | Evaluation Suite + Assembler | M3–M4 |
| M093 | serving | Orca: iteration-granularity (continuous) batching | Not something you build — it is why your cost model must be **concurrency-dependent**. Store latency as a table keyed by `(model, quant, approximate concurrency)`, and store **service rate (items/s at a given batch occupancy)**, never a per-item scalar, because local tiers are queueing systems | C149 C129 | No DB analogue for a plan whose cost changes because *other* queries joined mid-execution; the closest is admission control, which DB optimisers deliberately keep outside the optimiser. **Copy that separation: concurrency stays out of the plan search** | HIGH mechanism / MEDIUM citation | Capability Matrix schema + Scheduler | M1 schema / M2 |
| M094 | serving | PagedAttention: block-allocated KV with a per-sequence block table | Reason in **KV blocks**, not "a model fits": usable concurrency = `(24GB − weights − activations) / (bytes per token per layer × context length)`, computed once per `(model, quant, max_model_len)`. Block-level copy-on-write also gives **KV-cache fork** free: k samples from a shared context cost divergence, not the prefix | C129 | A storage-manager technique, not an optimiser one — map it to buffer-pool management, not query optimisation. Forking works only inside one serving process; across the C1 boundary the equivalent is prompt caching, which is a cache, not a fork | HIGH | GPU Resource Manager | M2 |
| M095 | serving | Sarathi-Serve chunked prefill / stall-free scheduling | Split prefill into token chunks and piggyback decodes so the batch lane's 4k-token prompts do not freeze the interactive chat; set the chunk size from a measured worst-case inter-token latency and **stop thinking about separate engines for latency reasons** | C131 | The DB analogue is pipelined execution with a bounded morsel size — genuinely the same idea, and it holds. Already default in vLLM V1 | HIGH | Scheduler (tuning knob) | M2 |
| M096 | serving | RadixAttention / automatic prefix caching with cache-aware scheduling | (a) **Prompt layout as a physical property** — invariant prefix frozen byte-for-byte, no per-request interpolation ("page 417 of 1000" is a cache killer); (b) **cache-aware batch ordering** — sort the 1,000 documents by template then by predicted difficulty rank before dispatch. **Sorting work by a property a downstream operator can exploit is precisely interesting orders, and this is the one place the analogy is exact rather than decorative** | C130 C129 | DB result caching matches a *normalised* query; this matches a raw token prefix, so semantically identical prompts differing in whitespace miss entirely — no view matching, no subsumption. And local prefix caching saves **compute and TTFT, not money**, and is evicted under pressure, so the planner cannot rely on it like a paid cache with a stated TTL | HIGH — **the cheap win: sort the queue by prompt prefix; one `sort` captures much of RadixAttention's benefit** | Planner templates + Assembler linter + Scheduler | M1 layout / M2 ordering |
| M097 | serving | Prompt Cache: position-independent modular KV reuse from a declared schema | Declare reusable context modules with stable ids, assemble prompts from them, let the cache serve whichever repeat — a stronger property than prefix caching because it survives reordering | C150 | Attention is position-dependent, so reuse at a different position is an approximation whose degradation is model-dependent, and unlike a materialised view it is **not guaranteed to produce the same answer**. Neither vLLM nor SGLang ships it. **Do not build it — note it as the design target the Context Manager should not preclude** | MEDIUM (paper not located) | Context Manager | M5, do not build |
| M098 | serving | CacheBlend: per-chunk KV plus selective recompute to repair cross-chunk attention | **Partial recomputation as a tunable knob** — a physical operator with a continuous cost/quality parameter, exactly what the Router should expose to a weighted objective | C145 C151 | No DB equivalent of "recompute 15% of the join and it is approximately right" outside AQP, and the quality claim is benchmark-specific. **LOW relevance for six months: your OCR workload has a fixed template, not variable retrieved chunks** | HIGH that it exists / LOW relevance now | Context Manager | M5, only with a RAG path |
| M099 | serving | Second-level buffer pool: spill KV to CPU RAM and NVMe | Offload wins when `(KV bytes / PCIe bandwidth) < (prefill tokens / prefill throughput)`. For a 4k prompt on a 7B model that is tens of milliseconds against a similar-order prefill on a 3090 — **so offload is marginal for short prompts and clearly wins only for long ones** | C151 C145 | Your constraint is **64 GB of system RAM now**, shared with Postgres, Qdrant, Prefect and the OS, so a CPU KV pool competes with your scarcest resource. **Skip until 128 GB** | MEDIUM mechanism / LOW integration status | Context Manager + GPU RM | M5, deferred |
| M100 | serving | Disaggregated prefill/decode (DistServe 7.4×, Mooncake +525%, Splitwise) | Phase-specific resource allocation with an explicit transfer cost | C140 C139 C152 | **Correction to the brief: not applicable, and the brief over-weights it.** Those are *elasticity* gains needing enough GPUs to specialise; on 3 cards a dedicated prefill node idles its decode capacity all night and adds a PCIe KV transfer. **Chunked prefill (M095) fixes the same interference locally and is already on by default.** Revisit only with a second machine | HIGH (numbers located; the non-transfer is structural) | none | do not use |
| M101 | serving | FastServe skip-join MLFQ; vLLM priority scheduling and preemption | (a) **Coarse priority classes** per lane, not per request, understanding that vLLM preemption *recomputes or swaps* the victim's KV so thrashing wastes prefill; (b) **checkpoint preemption at the orchestrator level** — a preempted *task* re-enters your queue with partial results durable in Postgres, strictly better than a preempted *request*; (c) skip-join MLFQ itself: do not build | C153 C163 | MLFQ assumes many tenants and an unknown mix; you have one user and two known lanes, so static two-class priority plus admission control gets most of it. **vLLM priority scheduling is UNVERIFIED — the sleep-mode docs page does not mention it, and two lenses flag it as load-bearing for M2 and unconfirmed** | MEDIUM citation / HIGH recommendation | Scheduler + GPU RM | M2 |
| M102 | serving | Llumnix: live migration of running requests across engine instances | **You do not need it: your unit of work is a *task*, it is checkpointed, and moving it between engines is a queue operation, not a memory transfer. Task-level mobility dominates request-level migration when tasks are idempotent and checkpointed** — a genuine advantage of orchestrating above the serving layer | C141 | Migration presumes requests you cannot restart cheaply; yours you can. The one part that transfers is the 1.5× figure for high-priority requests — the value of having a priority mechanism at all, which vLLM gives you without migration machinery | HIGH | Scheduler (rules something *out*) | M2 |
| M103 | serving | Vidur: a profiled CPU simulator replacing empirical GPU-hours of configuration search | A tiny analytic simulator from **three measured constants** per `(model, quant, TP)` — prefill tok/s, decode tok/s at batch 1, decode tok/s at saturation — plus the KV-block calculation. Predicts wall-clock and energy for any plan in microseconds of CPU with no LLM call. **Calibrate it on the 5% pilot; that is the pilot's real purpose** | C132 | Vidur simulates a cluster; you need three numbers and a spreadsheet — copy the idea, not the artefact, and cloud queueing stays a measured rate. **The number to quote when asked why the Router should not simply try things: 9% latency error from a CPU simulator replacing an estimated 42,000 GPU-hours of search — and 9% is good enough for *ranking* plans even though it is poor as an absolute prediction** | HIGH | Router cost model + Scheduler | M1 (~200 lines), calibrated M3–M4 |
| M104 | serving | Speculative decoding (draft–verify with a distribution-preserving correction) | **A plan operator whose sign flips with load.** (a) **Load-conditional**: on at low batch (interactive, daytime), off for the saturated overnight batch — EAGLE-3 shows up to 6.5× at batch 1 collapsing to **1.38×** at batch 64. (b) **Prefer n-gram / prompt-lookup speculation for OCR**: when output copies from input, the draft is a string match against the prompt — zero extra VRAM, no draft model, unusually high acceptance, one flag. (c) **VRAM accounting**: a draft head takes memory that would be KV blocks, so it belongs in the lease arithmetic | C143 C144 C155 C154 | Structurally nested-loop-vs-hash: same logical operator, physical choice governed by an estimate that exists only at runtime. But there is no DB analogue of a speculative execution that is *provably* distribution-preserving. **Realistic 3090 numbers are well below headlines: expect 1.5–2.5× single-stream for a 7–14B model, not 6.5×** (an estimate; published figures are H100-class at t=0). A clean **day/night boolean** | HIGH mechanism and rule / MEDIUM Ampere magnitude | Router + Scheduler | M1 rule / M2 switch / M3 flag |
| M105 | serving | S-LoRA / Punica: many adapters batched against one resident base | **How the Capability Matrix gets more rows without more VRAM** — one base plus task-specific adapters served concurrently, converting "which model" from a *scheduling* decision needing a swap into a *routing* decision costing nothing | C156 C157 | You have no adapters and no training loop, and adapter kernels on quantised bases are fussier. **The actionable part now is the schema: a Capability Matrix row is `(base, adapter, quant)`, not `(model)`** | MEDIUM citations / HIGH architectural consequence | Capability Matrix design | M1 schema, use post-M6 |
| M106 | serving | Physical-operator alternatives with distinct costs | A `(model, quant)` pair is a plan alternative with a distinct cost **and a distinct quality**, so each needs an accuracy number on the golden 50 before the Router may pick it. **Hardware fact: RTX 3090 is Ampere SM86 with no FP8 tensor cores**, so the FP8 paths dominating 2024–2026 benchmarks are unavailable — your options are W4A16 (AWQ/GPTQ+Marlin), W8A8-INT8 and FP16/BF16 | C158 C159 | **Where the analogy genuinely strains: a query optimiser may only choose among plans producing identical results, and every interesting choice here changes the answer. So you need something a DB optimiser does not have — a per-plan accuracy estimate with a confidence interval. Say it explicitly in the design docs; it is the load-bearing difference** | HIGH architectural / MEDIUM citations and 2026 kernel status | Capability Matrix + Verifier Library | M1 / M3–M4 / M6 |
| M107 | serving + db | Buffer-pool replacement with **variable miss costs**: GreedyDual-Size, Landlord; vLLM sleep mode as the eviction primitive | **A near-exact transfer and, per one lens, the highest-value custom component.** VRAM is a buffer pool of 72 GB in unequal frames; models differ in *size* (4–48 GB) and *miss cost* (NVMe read plus engine startup and CUDA-graph capture — tens of seconds). **LRU is wrong because miss costs vary by an order of magnitude.** GreedyDual-Size with `cost = measured_load_seconds`, `size = vram_bytes`, credit `H = cost/size + L`, evict min H and raise `L`. ~40 lines. Grouping rule: a cold load T amortises to T/n over n grouped tasks | C003 C004 C163 C164 C039 | (a) A model swap **drains in-flight requests and destroys the prefix cache**, so the true miss cost is `load_time + lost_KV_value + drain_time` — state-dependent, which GreedyDual tolerates and LRU cannot express. (b) Day/night changes the objective at a boundary — flush credits. (c) **Sleep level 1 needs CPU RAM ≥ weights; at 64 GB you will be on level 2, re-reading from disk. So the 128 GB upgrade is not just the L2 enabler the brief says — it is the precondition for cheap model switching at all.** (d) **Nothing pre-built does multi-model residency planning: vLLM does not, LiteLLM routes but does not own VRAM. Two lenses independently call this your moat** | HIGH algorithm fit / MEDIUM-LOW the load-time numbers — **measure them; a 10-minute experiment that fixes the whole scheduler design** | Scheduler + GPU Resource Manager | M2 |
| M108 | serving | The exchange operator: partition vs replicate | **Replicate (DP=2, one engine per card) and partition the documents** for the overnight throughput run — no collective on the critical path, near-linear scaling. **Partition the model (TP=2 over NVLink)** when it does not fit or when single-request latency is the objective — expect sublinear decode gains (~1.3–1.6× on a pair, an estimate). **Never TP across the non-NVLinked card.** Two named deployment shapes, switched at the day/night boundary | C162 | DB shuffles move rows once per operator; TP all-reduces once or twice per *layer*, so interconnect sensitivity is far higher. **The decision rule transfers; the cost constants do not** | HIGH rule / MEDIUM magnitude | GPU Resource Manager | M2 |
| M109 | serving | DynamoLLM / Zeus / Perseus: energy as a first-class objective under SLOs | (a) **Power cap as a plan parameter** and electricity priced in the cost model, **because without it local looks free and the Budget Governor is systematically biased toward L0/L1**; (b) **Perseus's critical-path insight** — off-critical-path work runs at lower clocks or on the slow card for free, and you own the DAG, so this is one of the few things your orchestrator can do that the serving layer cannot | C142 C160 C161 | DynamoLLM's 53% comes from re-provisioning a fleet; with three fixed cards the realistic figure is the frequency component alone, and **the honest reason to cap at 280 W is thermal and PSU headroom** (~1050 W of GPU plus a Threadripper PRO). No citable 3090 throughput-vs-power benchmark was found — **measure it by running the pilot twice, at 350 W and 280 W** | HIGH DynamoLLM / LOW Zeus and Perseus | Scheduler day/night + Budget Governor | M2, measured M3 |
| M110 | serving | Program-level serving: Parrot's Semantic Variables, Teola's dataflow, Autellix's program scheduling | **The architectural conclusion inverts the brief: do NOT push the Step DAG down into vLLM — pull the scheduling decision UP into Prefect and keep vLLM's queue shallow.** Honest magnitudes for one user: program-level fairness (Autellix 4–15×) is a many-tenant effect and mostly does not apply; cross-stage overlap (Teola 2.09×) you get **free by construction** from Prefect; data-flow-aware caching is partly free because a chained step is a prefix-extension — **the part you must build is not thrashing the cache.** Four cheap moves: shallow server queue + deep orchestrator queue; two lanes on two engines for cache isolation; cache-aware dispatch order; critical-path awareness | C146 C147 C148 C130 | The tempting "exposing the DAG to vLLM is like pushing a predicate into the storage engine" is **false**: a DBMS optimiser and executor share a cost model and a schema, and vLLM has no notion of your objective. What you cannot get without patching vLLM: Autellix-style preemption on accumulated program service, and Parrot-style KV hand-off avoiding transcript re-send. **Do not patch — those are many-tenant gains and you are one tenant** | HIGH (three papers located; the one-tenant discount is structural) | Scheduler + Planner/TaskSpec schema (template id, difficulty rank, lane, critical-path flag — **add at M0**, retrofitting after 1,000 documents is the expensive version) | M1 schema / M2 scheduler |
| M111 | db + serving | Workload management / resource governor: classify, admit, queue, abort | **The single highest-leverage, cheapest move in the serving sweep.** Any scheduling policy can live in *your* queue — but only if vLLM's own running queue stays shallow, because a deep server queue re-derives its own order from what it has admitted and silently overrides yours. Cap in-flight requests (Prefect concurrency + LiteLLM rpm/tpm per key) at roughly the number that saturates the batch and hold the rest. Three parts: **admission**, **classification** (the Data Class Gate as an admission filter), **abort** (hard ceiling with a Prefect approval pause) | C088 C228 | DB governors control a closed pool; your C1/C2 spend is an *external* cost with provider-side rate limits you do not control, so admission must model **two independent scarcities** (local GPU-seconds, cloud £ and RPM). Costs nothing to build and is a prerequisite for M2 | HIGH | Budget Governor + Data Class Gate + Scheduler | M0/M1 |
| M112 | systems | Content-addressed caching (Bazel, Nix, ccache); hermeticity is what makes reuse sound | `key = sha256(input) ‖ model_id ‖ decode_params ‖ prompt_template_hash ‖ tool_versions ‖ pipeline_version`. **On a 1,000-page run where you will certainly change the prompt at page 300, this is the difference between re-running 300 pages and re-running zero.** Prefect 3 gives most of it: keys hash inputs + the task's *code definition* + flow-run id, policies compose with `+`, and `INPUTS` supports **subtraction** — `INPUTS + TASK_SOURCE − "trace_id" − "attempt" − "seed"` gives memoisation where a retry hits the same entry but **editing the prompt-building code invalidates it** | C228 C088 C191 | Almost nothing — the cleanest exact transfer in the sweep. **Temperature > 0 breaks hermeticity** — pin to 0 or record the seed. Agentic steps are not hermetic (wall-clock, tool responses, retrieved docs), so **cache the leaf LLM calls, not the agent loop**. And Prefect's `DEFAULT` includes the flow-run id, so it **does not share across runs** — use `INPUTS + TASK_SOURCE` explicitly or the pilot's work is discarded before the full run | HIGH | Assembler/Intake + a Postgres table | M0 |
| M113 | systems | Demand-driven incremental computation with dirty propagation (Adapton, Salsa) | A DAG of `(step, input-hash)` nodes: editing the *verifier* prompt dirties only verify nodes, not the expensive extract nodes; editing the extraction prompt dirties everything downstream. Salsa's **early cut-off** applies when a re-run is byte-identical | C182 C188 C228 | Nondeterministic steps never reach early cut-off unless t=0. Prefect gives task caching but **not semantic dependency tracking between prompt artefacts and results — you declare those edges.** No LLM-orchestration system doing dirty propagation over a prompt/pipeline graph was located | HIGH OCR / MEDIUM creative | Prefect flow design + the M112 table | M3 |
| M114 | systems | CDN cache admission and eviction (TinyLFU, ARC) | Semantic-cache **admission** only when a count-min sketch shows the normalised key ≥2 times **and** the verifier score exceeded θ (never cache an unverified answer); **eviction** LRU within `pipeline_version` plus hard invalidation on model/template supersession; **lookup** cosine ≥ τ **and** a cheap equivalence check | C178 C185 C192 C193 C194 | **A CDN miss costs latency; a semantic-cache false hit costs correctness** — τ must give a near-zero false-hit rate, which usually leaves hit rates too low to pay. **Three lenses recommend against semantic caching for M0–M4**: OCR pages are near-unique, near-duplicate pages are *not* interchangeable, and a false hit is exactly the cheap-and-invisible catastrophe of M156. The 2026 paper arguing semantic caching "breaks classic cache assumptions" is co-authored by TinyLFU's co-author — read it before designing admission | MEDIUM-HIGH mechanism / MEDIUM that it earns its place | Context Manager / Assembler | M5, only if measured |
| M115 | systems | Hardware/OS prefetching | (a) **Weight prefetch** — stage the next lease's weights into host RAM while task i decodes (the real argument for 128 GB+: a page-cache-resident model library); (b) **context prefetch** — start retrieval/preprocessing for document i+1 while i is in the LLM step | C139 | **Prefetching the wrong model *evicts* the right one from 24 GB — pollution is far more expensive than a CPU cache line.** Only prefetch when the queue is known (batch mode), never speculatively in interactive mode. No orchestration-level model-weight prefetcher was located | HIGH (b) / MEDIUM (a) at 64 GB | Scheduler + GPU Resource Manager | M2 |
| M116 | systems | Micro-batching, windowing and watermarks (Dataflow) | The night queue is a window: emit when it fills or when `earliest_deadline − expected_service` arrives. The durable contribution is the **late-data discipline** — say explicitly what happens to a task arriving after its batch was submitted | C183 C186 | Watermarks solve *event-time skew*, which you do not have — your tasks are submitted, not observed. **Only the windowing/trigger/late-data vocabulary transfers; the watermark machinery is decorative here** | MEDIUM (partial; vocabulary not mechanism) | Scheduler day/night | M2 |
| M117 | systems | MapReduce backup tasks for stragglers | The tail is documents that loop. Detect a straggler as "still running at p95 of the observed per-item distribution", re-issue on a different tier, take whichever finishes **and verifies** first | C177 | MapReduce's backup is *identical* work on idle capacity, so duplication is free and results are interchangeable. Yours costs money and produces a *different answer of different quality*. **So the rule is "first to pass the verifier", ties broken by tier — not "first to finish"** | HIGH diagnosis (tails will dominate wall-clock) / MEDIUM transfer | Scheduler + Router | M4, after M3 measures the distribution |
| M118 | systems | Hedged and tied requests (Dean & Barroso, "The Tail at Scale") | L1 starts; a timer at the measured p95 fires a C1 request with the same TaskSpec; the first result that **passes the verifier** wins, the loser is cancelled with its partial spend recorded. The 5%-duplication arithmetic makes it affordable: ≈ 0.05 × C1 price per hedged step, cappable in the Governor. ~60 lines with asyncio + LiteLLM | C176 | (a) Replicas are **not interchangeable** — "first wins" can *lower* quality under a factuality objective; (b) it costs money, not idle capacity; (c) **the data-class gate may forbid the hedge entirely — local-only data must never be hedged to C1, a hard precondition checked before the timer is armed.** **No LLM-side implementation was located**, so this is a real, small, cheap thing to build and a publishable-adjacent result if measured | MEDIUM-HIGH (mechanism HIGH; "no prior art" only as strong as a crippled search) | Router + Scheduler + Data Class Gate | M4 |
| M119 | systems | Circuit breakers, bulkheads, load shedding, backpressure (Nygard) | Mostly pre-built: LiteLLM gives retries, fallbacks and per-key budgets (bulkhead by key); Prefect gives concurrency limits (bulkhead by resource). **Add one custom breaker: if the verifier pass rate for a task type drops below a floor over a sliding window, *trip* — stop the run and page the human, rather than spending 700 more documents' worth of budget producing garbage. That breaker is the difference between a bad afternoon and a bad invoice** | C190 C088 C228 | Essentially nowhere — straight reuse. The one twist: **your most important failure mode is silent quality collapse, not an exception, so the breaker must trip on a quality metric, not on error counts** | HIGH | Budget Governor + Verifier Library | M0 bulkheads / M1 breaker |
| M120 | systems | AIMD congestion control; token buckets | On HTTP 429 halve in-flight concurrency and retry with jittered exponential backoff; on sustained success add one. Keep a local token bucket sized to your published limits so you shape *before* the provider does | C189 C088 | AIMD assumes a shared bottleneck with flows seeking fairness; **you are a single tenant against a quota, so there is no fairness game — a plain token bucket plus backoff suffices and AIMD is over-engineering.** LiteLLM already implements retries/backoff and per-key rate limits | HIGH (the simpler half is the right half) | LiteLLM config | M0 |
| M121 | systems | Anytime algorithms with a meta-level stopping controller | Every task has a cheap answer immediately (L0, k=1) and refinement is optional; stop when marginal expected quality per pound falls below λ, or at the deadline | C098 C100 C253 | **Anytime algorithms assume *monotone* improvement, and LLM refinement is not monotone** — more samples under a majority vote can converge on a confident wrong answer, and self-refinement can degrade a correct one. **The verifier must make the profile monotone by construction: keep the best *verified* answer so far and never replace it with an unverified newer one** | HIGH framing | Router (sampling count) + Verifier Library | M3–M4, calibrated M6 |
| M122 | systems | A* / beam search with an admissible heuristic | Tree-of-Thoughts-style search over reasoning branches with a value model pruning the frontier | C285 C098 | A* needs an **admissible** heuristic; LLM value models are neither admissible nor calibrated, so you get an expensive beam search with no guarantee at a cost of branching × depth × tokens. **Honest verdict: skip for M1–M4** — OCR has a cheap ground-truth check and search buys nothing. Wu et al. independently find reward-guided tree search Pareto-dominates MCTS *and* best-of-N, so **if you ever do search, do not build MCTS** | MEDIUM | Planner | defer / do not build |
| M123 | systems | Calling conventions and ABI compatibility: track value properties and insert conversions | Each step declares required **input properties** and delivered **output properties**; the Planner inserts an enforcer only on mismatch and prefers plans delivering the property natively. **Constrained decoding is the strength-reduced enforcer — it makes the property free instead of adding a step, and converts a whole class of verification from LLM-judge cost to zero cost** | C220 C221 C130 C226 | An ABI mismatch is a hard static type error; a format mismatch here is probabilistic, so **the enforcer is also a validator and must be able to fail**. Constrained decoding guarantees *syntax*, never *semantics* — schema-valid JSON with hallucinated values passes. **Forcing a schema can suppress reasoning tokens, so put a free-form reasoning field *before* the constrained fields.** And Anthropic structured outputs are **incompatible with citations** — a genuine physical-property conflict the planner must encode | HIGH mechanism / MEDIUM the quality effect | Planner + Capability Matrix + Assembler + Verifier Library | M1 |
| M124 | systems | Empirical autotuning: FFTW's planner and persisted "wisdom", ATLAS, OpenTuner | **The correct spine for your optimiser, and it dissolves the cardinality-estimation problem.** Per `(task_type, objective)` enumerate ≤8 candidate plans, **run every one on the golden 50 / 5% pilot**, record `(cost, wall-clock, verifier score)`, store the Pareto winner as `wisdom[task_type][objective]`. At run time the Planner does a dict lookup, not a search. Re-bake on pipeline-version change | C180 C179 C187 C026 C030 | FFTW's measurements are near-deterministic; yours are noisy samples, so **a 4-point difference in pass rate on n=50 is noise** — use paired comparisons on the same items and exact intervals. No lens located a system persisting an FFTW-style *wisdom file keyed by task type and objective* | HIGH — one lens calls it the highest-value entry in its sweep for M3–M4 | Planner + Evaluation Suite | M3 (it **is** the Design–Build half of DBVR) |
| M125 | systems | Profile-guided optimisation | Langfuse traces are your `.gcda` files: feed `(input, plan, output, verifier score, cost)` to an offline optimiser that rewrites prompts and few-shot sets | C195 C196 C198 C216 | PGO's profile is a frequency distribution over a *fixed* program; yours changes the program's semantics. **PGO cannot overfit into incorrectness; GEPA can.** Overfitting to the golden 50 is live | HIGH mapping / MEDIUM GEPA magnitudes | Evaluation Suite + Planner templates | M6, seeded by M3–M4 traces |
| M126 | systems | Tracing GC and compacting collectors; stop-the-world → incremental → **concurrent** | Agent context compaction is the same shape and three 2026 papers say so. Design rule: run compaction on the **idle** tier concurrently with the L1 step; keep the uncompacted trajectory on disk as authoritative (**compaction is a view, not a delete**); and **validate the summary against the original trajectory before swapping it in** — Slipstream's write-barrier step is the part to copy | C171 C172 C173 C174 | GC's reachability is exact; "what the agent still needs" is not. And **GC never *changes* the surviving objects — compaction rewrites them**, so the closer analogy is a lossy-compacting collector mutating survivors, which no GC would tolerate. Hence the mandatory validation | HIGH — best-evidenced 2024–2026 cluster in that sweep | Context Manager | M5 |
| M127 | systems | SAT/CP portfolios and rapid restarts on heavy-tailed runtimes | (a) **Restart** on verifier failure with a different seed/temperature before escalating — coverage grows ~log-linearly, so k samples at L0 can beat 1 at C1 when the answer is checkable; (b) **portfolio** — run 2–3 prompt variants concurrently on the idle 3090 and take the first the verifier accepts | C100 C101 C127 | **SAT verification is free and exact. Yours is neither, so repeated sampling amplifies whatever bias the verifier has — pass@k with a weak verifier is self-deception.** Only restart where the check is cheap and near-exact | HIGH, and a strong fit for OCR | Router + Verifier Library | M1/M3 |
| M128 | or | Rice's algorithm-selection framework (1976) | **Your Router is `S: F → A` verbatim.** The value of saying so: **Rice's decomposition tells you exactly what to instrument — log `(features, chosen algorithm, realised performance)` for *every* run, including the ones that worked, or you can never learn `S`. Most systems log only failures.** Put the feature vector in Langfuse metadata from M0: nearly free at write time, impossible to reconstruct later | C243 | Rice assumes performance on an instance is a *fixed* quantity; LLM performance is stochastic per run, so `y(a,p)` is a distribution — the criterion becomes a risk-aware functional (mean, or a quantile for `factuality`) | HIGH | Router + Capability Matrix + Langfuse schema | M0 logging / M1 static S |
| M129 | or | Algorithm portfolios (Gomes & Selman), SATzilla's pre-solving, ASlib's reporting standard | **Four transfers the LLM routing literature has mostly not taken.** (1) **Pre-solving: run the cheapest local model with a tight cap and a cheap verifier *before* invoking any router; if it passes you never paid for routing. Routing Policy v0 has no pre-solve step — add one.** (2) The selector must be cheaper than the cheapest arm (an LLM router calling Haiku to decide whether to call Haiku is the known anti-pattern) — the justification for keeping the router classical. (3) **Portfolio gain comes from per-instance *variance*, not average quality, so measure each arm's quality *variance* across instances. This single measurement decides whether the multi-tier router is worth anything: if L0 and C1 fail on the same documents, routing cannot help, only escalation can.** (4) Report against **SBS and VBS** | C246 C244 C247 C248 C245 | SAT has an objective binary success criterion and a deterministic runtime metric; your success is a noisy judgement, weakening every step. The structure transfers; the measurement precision does not | HIGH — one lens calls it **the most underused body of prior art for this project** (25 years on exactly this problem, largely absent from LLM routing papers) | Router + Capability Matrix + Evaluation Suite | pre-solve M1 / variance + SBS/VBS M3, M6 |
| M130 | or | Algorithm configuration over an instance distribution (SMAC, irace, ParamILS) | The orchestrator has ~30 parameters (escalation thresholds, k, chunk sizes, λ step, bandit γ, verifier thresholds, `B_min`/`A_max`, bucket boundaries). Define a **replayable offline benchmark** of logged tasks with cached outputs and let irace/SMAC/Optuna search against it, where "running" a config costs nothing. **The replay harness is the prerequisite and is worth building for its own sake — it also makes regression-testing the orchestrator possible** | C249 C250 C235 | A replay can only score configs whose decisions lead to *already-observed* trajectories — the off-policy evaluation problem. **Partial fix: during the pilot run every document through 2–3 tiers so the replay has full coverage on at least one workload.** A real 2–3× pilot cost and a decision to take *now* | MEDIUM (sound; the off-policy gap is serious) | Calibration / Evaluation Suite | M6 |
| M131 | or | Bayesian optimisation with a surrogate and an acquisition function | Tune the continuous knobs per task type on the golden set: temperature, top_p, min_p, repetition penalty, max_tokens, chunk size and overlap, retrieval k, self-consistency samples, reranker cut-off, `max_num_seqs`, `gpu_memory_utilization`. **50 documents × 40 trials on local GPUs is an overnight job costing nothing but electricity — the single best use of the idle night window before the real run** | C272 C235 C241 | **n=50 means BO will overfit** — hold out 15 and never let the optimiser see them. Decoding params interact with prompt variants, so include the variant as a categorical dimension. A stochastic judge makes the surrogate chase noise — average 3 evaluations or use a deterministic verifier. TPE assumes a smooth surface, so use BO for numeric knobs and enumerate the categoricals | HIGH for OCR / LOW-MEDIUM for one-off creative | Evaluation Suite + Capability Matrix | M3, before the full run |
| M132 | or | Successive halving / Hyperband | Budget = **golden-set documents evaluated**. 12 variants × 4 docs → keep 4 → × 12 → keep 1–2 → all 35: **≈166 evaluations instead of 420, a ~2.5× saving that scales with the number of variants.** Max reasoning tokens works as a second budget dimension. ProTeGi's durable contribution is the same: bandit budget allocation over prompt variants — **the same machinery as M055, one implementation for two purposes** | C270 C271 C206 C235 | SHA assumes low-budget performance *correlates* with high-budget performance, and at n=4 documents the correlation is weak and noisy, so you will occasionally kill the best variant. **Use η=2 (gentler), not 3 or 4, and stratified subsets (one easy / one hard / one weird), never random ones** | MEDIUM-HIGH | Evaluation Suite | M3 |
| M133 | or | Quality-diversity: MAP-Elites and novelty search | **The right tool for a `creative` profile, and implementable:** N≈20–40 candidates at elevated temperature varying persona/constraint/seed (local L1 — **this is the workload where owning three 3090s pays**); **2 cheap behaviour descriptors** (first PC of the embedding; a structural feature like length or register), both computable without an LLM; grid to ~8×8; keep the best-by-quality per occupied cell; **return the archive, not the argmax**. Why not just raise the temperature: temperature raises variance *within* a mode, MAP-Elites enforces coverage *across* modes. The archive is also the deliverable that is easier to choose from — choose among 5 concrete things rather than evaluate one in the abstract | C281 C282 | **The behaviour descriptor is the whole ballgame and there is no principled way to pick it** — a bad one gives an archive diverse along an axis nobody cares about. A genuine unsolved modelling problem. Novelty ≠ quality, so keep a quality floor per cell. **This objective should be local-tier-only by policy** | MEDIUM | Router (creative profile) + Assembler | M5 |
| M134 | prompt | The compiler abstraction: a declarative program separated from the strings implementing it | DSPy: typed `Signature`s and `Module`s; a teleprompter searches instructions and demonstrations against your metric and emits a compiled program with prompts frozen in | C216 C195 | The artefact is **model-specific and silently stale** on model change, with no "re-plan on new statistics"; the abstraction fights bespoke control flow; and **DSPy owns the call path, colliding with LiteLLM budget and spend attribution unless you point its LM at the LiteLLM proxy.** **Adopt it as a compiler for individual task templates, not for the whole orchestrator** | HIGH (the located optimiser papers are all built on it) | Planner + templates | M1 one task type / M3 OCR |
| M135 | prompt | Building a histogram from samples | BootstrapFewShot: run the teacher on training inputs, keep traces where the metric passes, install them as demonstrations; random search sweeps subsets | C216 | **Demonstrations consume prefix tokens forever — a "statistic" you pay for on every query** (0.1× cached, 1× not). And demos can teach a *style* that does not generalise across a heterogeneous corpus. **The cheapest optimiser and the correct first one to run — it needs no meta-LLM** | HIGH | Planner / templates | M1 |
| M136 | prompt | Cascades-style rule-driven search with a surrogate rather than exhaustive enumeration | MIPROv2: an LLM proposes instructions conditioned on data and program summaries, demo sets are bootstrapped, and a TPE surrogate allocates minibatch evaluations over the joint space **without module-level labels or gradients** — the property that makes it usable on a pipeline you cannot differentiate | C198 | The surrogate is fit on a tiny noisy sample: minibatch scores on 20–35 examples have enormous variance and it will overfit. With 50 golden pages a held-out split leaves ~30 examples — thin. **Run it only after BootstrapFewShot establishes a baseline, and only where a metric exists** | HIGH that it works / MEDIUM worth the rollouts at your data scale | Planner / templates | M3 OCR / M6 |
| M137 | prompt | Genetic search with a Pareto frontier — but the mutation operator is **natural-language reflection on execution traces** | **GEPA, and the highest-leverage single 2025 result for this project.** Sample trajectories; an LLM diagnoses in natural language what went wrong; propose targeted prompt edits; keep a Pareto frontier over **per-instance** scores so a candidate best on some instances survives a worse average; recombine complementary lessons. **Beats GRPO by 6% average / up to 20% with up to 35× fewer rollouts, and MIPROv2 by >10% (+12% on AIME-2025). The repo states 100–500 metric evaluations (vs 5,000–25,000+ for RL) and "as few as 3 examples" — an overnight job per task type** | C195 C196 | (a) It needs **rich traces** — on a task whose only output is a scalar label, reflection has nothing to read and it degenerates toward a worse MIPROv2. (b) The reflection LLM must be strong, so **you will spend C1 tokens to optimise prompts for L0/L1 models** — the optimiser is cheaper, not cheap. (c) With 50 golden pages the frontier is small and overfitting risk is high | HIGH existence and claims / MEDIUM transfer (the six reported tasks are not document extraction) | Planner/templates + Evaluation Suite | M3–M4 OCR / M6 standing loop |
| M138 | prompt | Backpropagation, textualised | TextGrad: an LLM critique is the "gradient", propagated backwards through a DAG of LLM calls | C203 | The gradient has **no metric structure**: no step size, no convergence, and no way to compose critiques except by asking an LLM to merge them. A local-search heuristic with an expensive per-step cost. **Superseded by GEPA for prompt optimisation. Skip M0–M4**; revisit only for non-prompt artefacts | MEDIUM-HIGH the paper / HIGH not your tool | — | skip |
| M139 | prompt | Hill-climbing with a learned proposal distribution | OPRO: a meta-prompt carrying `(solution, score)` history; ask the LLM to write a better instruction; evaluate; repeat | C204 | Score-only feedback is exactly what GEPA attacks; it optimises one instruction, not a multi-stage program; and the magic-phrase results have not replicated well on modern instruction-tuned models. **Use as a ~30-line baseline to sanity-check the harness. Do not ship it as the optimiser** | MEDIUM | Evaluation Suite (baseline) | M1 |
| M140 | prompt | Genetic programming with self-referential mutation | PromptBreeder evolves task-prompts *and* the mutation-prompts that edit them, with the operators under selection | C205 | Rollout-hungry (thousands of evaluations) with no Pareto structure — precisely the cost GEPA removes. On 50 golden pages neither affordable nor statistically meaningful. **Skip; recorded so it is not re-litigated** | MEDIUM | — | skip |
| M141 | prompt | Beam search with a textual gradient and bandit candidate selection | ProTeGi/APO: minibatch errors → an LLM summarises *why* the prompt failed → edit in the opposite semantic direction → expand a beam → a best-arm-identification bandit allocates evaluation budget | C206 | Same single-module limitation as OPRO. **Steal the bandit, not the system**: the Evaluation Suite should allocate budget across prompt variants by successive halving, not round-robin — the same machinery as M055 and M132 | MEDIUM-HIGH | Evaluation Suite | M6 |
| M142 | prompt | Generalising textual gradients to heterogeneous parameters via an execution trace | Trace/OPTO: the optimiser receives a trace plus feedback and returns updated parameters; OptoPrime reads the trace as a pseudo-program | C207 | TextGrad's problems plus a heavier framework commitment — **it wants to own your control flow. Skip.** Keep the *idea* — the trace is the feedback signal, not the score — which GEPA delivers more cheaply | LOW-MEDIUM details / HIGH not a priority | — | skip |
| M143 | prompt | (no DB analogue; the closest is a cost model where operator correctness depends on input cardinality, which does not exist in SQL) | **Context rot: input length is an accuracy variable, not just a cost variable.** Across 18 models, accuracy degrades non-uniformly with length even on a trivial replication task; **lower needle–question similarity degrades faster; one distractor hurts and four compound; focused prompts significantly beat full prompts on ~113k-token histories; shuffled haystacks outperformed logically-ordered ones.** Claude models hallucinate least and abstain most; GPT hallucinates most with distractors | C197 C223 | It is a benchmark result, not a law — model- and task-specific, with no predictive length→accuracy function for your documents. **Actionable form: store per-(model, task-type) an *effective* context limit measured at your accuracy bar, not the advertised window.** This justifies keeping `decompose` a first-class operator even when the context fits — **and it is the single biggest place the DB analogy breaks, since no SQL cost model has input size change the answer** | HIGH (report fetched) | Context Manager + Capability Matrix + Evaluation Suite | M5 / M6 measure |
| M144 | prompt | Full scan vs index lookup — the oldest cost-based decision in databases, and the analogy is unusually good | Stuffing N tokens costs N input tokens (0.1× cached) with accuracy falling per M143; retrieval costs an embedding call plus k×chunk tokens plus recall risk. The practical answer is a **router: try retrieval first, escalate to long-context only when the model says the context is insufficient (Self-Route)** | C211 C210 C209 | The escalation decision is made by the same model that is failing, so it is not a calibrated estimator. **And with prompt caching, "stuff the whole document" is far cheaper on the second and later queries, which flips the crossover — your OCR workload is one-query-per-document so caching does not save you there, while multi-turn analysis over one document is the opposite** | MEDIUM-HIGH | Router + Capability Matrix | M2/M5 |
| M145 | prompt | Choosing which histogram buckets / which sample to estimate from | Few-shot example selection: kNN-retrieved demonstrations, or a fixed diverse set by clustering | C216 | **The single most expensive thing you can do to your prompt cache**: per-query demo selection means a per-query prefix, losing the 0.1× read rate on the largest static span. **For a 1,000-document homogeneous task a fixed optimised demo set is almost certainly better economics even if dynamic wins a point of accuracy.** Make it a cost-based choice whose cost model includes the forgone cache reads | HIGH cache interaction / MEDIUM accuracy delta | Planner | M3 |
| M146 | prompt | A schema/type system enforced by the executor rather than checked afterwards | vLLM `guided_json`; Anthropic `output_config.format` plus `strict: true`; Outlines/XGrammar/Instructor. **Always use it when the output is structured — a verifier that costs zero extra tokens, the AI analogue of a CHECK constraint enforced by the storage engine** | C220 C221 C226 C130 | See M123: reasoning suppression (put the free-form field first) and the **citations incompatibility** | HIGH | Assembler + Verifier Library | M1 |
| M147 | prompt | Interesting orders plus materialised-view matching (a cache entry is a materialised prefix) | **First-party caching mechanics that constrain the plan space:** render order `tools → system → messages`; one byte invalidates everything after it; **max 4 breakpoints**; minimum cacheable prefix is model-dependent and **not monotonic** — 512 (Opus 5 / Fable 5 / 5.1), 1024 (Opus 4.8 / Sonnet 5 / 4.6), 2048 (Opus 4.7 / Haiku 3.5), **4096 (Opus 4.6, 4.5, Haiku 4.5)**; reads ~0.1× (0.025× on Fable 5.1), writes 1.25× (5-min) / 2× (1-hour); break-even 2 or 3 requests; a read refreshes the timer free; **lifetime runs from the *start* of the writing request**, so a 4-minute generation leaves ~1 minute of a 5-minute entry; caches are workspace-isolated and **model-scoped**. **Batch discounts stack with caching (50% off every token including cache reads and writes)** | C226 | **Two traps that bite this project.** (a) **Haiku 4.5's 4096-token minimum** — a short per-page prompt silently does not cache (no error, just `cache_creation_input_tokens: 0`), so **the cheap tier you reach for to save money is the tier where the money-saving mechanism is off**. (b) **Cache hits inside a concurrent Message Batch are best-effort**, conflicting directly with the 1,000-document plan — a real fork whose crossover you must measure. (c) Model-scoped caches mean **every step of a within-C1 cascade pays a cold cache**, which can erase the cheap-model-first saving. **Build the `cache_read_input_tokens == 0` alarm on day one — the commonest silent cost leak** | HIGH (first-party, dated 2026-06-24 — re-verify before freezing a budget) | Assembler + Budget Governor + Router | M0–M1 layout / M2 TTL and batch choice |
| M148 | prompt | Intra-query parallelism | Skeleton-of-Thought: a skeleton call produces headings, then one parallel call per point | C208 | Assumes the points are independent — false for reasoning, false for narrative, irrelevant for extraction — and it costs *more total tokens*, trading cost for latency. On GPU-bounded hardware the speedup is smaller than on an API. **Skip.** The general operator you want, parallelise independent subtasks, belongs in the Planner as map-reduce | MEDIUM-HIGH | — | skip |
| M149 | prompt | Adaptive query processing: choose the access path at runtime and re-optimise on a bad estimate | **Self-RAG** (reflection tokens decide per segment whether to retrieve and whether text is supported); **CRAG** (a retrieval evaluator scores documents Correct/Incorrect/Ambiguous and triggers a corrective action); **Adaptive-RAG** (a small classifier predicts query complexity and routes to no-/single-/multi-step retrieval). **Adaptive-RAG is the closest published analogue of your Router, and its classifier the closest analogue of your difficulty estimator** | C210 C217 C209 | All three learn on QA benchmarks, and the complexity classifier's labels come from "which strategy happened to succeed" — a noisy self-referential target, the same weakness as learned cardinality estimators trained on their own optimiser's plans. CRAG assumes a web fallback your data-class gate may forbid. **Read it as a design precedent, not a component — but the *shape* (small classifier → strategy, not model) is right** | MEDIUM-HIGH | Router + Context Manager | M2/M5 |
| M150 | prompt | Constraint checking plus sampling-based auditing | **FActScore** scores atomic facts against a knowledge source; **SAFE** replaces the human step with a per-fact search agent (72% agreement with crowd annotators, winning 76% of 100 sampled disagreements, **>20× cheaper**); **citation grounding** is a first-party API feature returning `cited_text` with char/page locations — **which converts "is it grounded?" from an LLM-judge question into a programmatic one, because you can verify the cited span exists** | C212 C218 C226 | Atomic-fact decomposition costs ~one extra call per claim, so a full-corpus factuality audit costs more than the generation — **it must be sampled, which the acceptance-sampling verifier already does**. And for OCR the "knowledge source" is the page image, so your verifier is a **re-read, not a search**. **Prefer citation-based grounding over LLM-judge factuality wherever the task permits — the one factuality lever that is programmatically checkable and therefore nearly free. Note the incompatibility with `output_config.format`** | MEDIUM-HIGH papers / HIGH citations mechanics | Verifier Library | M3–M4 / M6 |
| M151 | prompt | Query/workload classification before admission; parse-and-bind resolving a statement to a known template | Task-type recognition in three tiers: **(a) embeddings + kNN** over past TaskSpecs (one embedding call, no training, and the *distance* doubles as an out-of-distribution signal); **(b) SetFit** (contrastive fine-tuning plus a logistic head, no prompts or verbalizers); **(c) a small instruct model zero-shot** with a constrained label set. **Start with (a) plus an explicit user tag; add SetFit at M6 once ≥50 real examples per type exist. Do not use an LLM for intake classification — that is the optimiser being more expensive than the query** | C213 C087 | All three classify the *request text* and none can see the difficulty of the underlying data. A single user generates an idiosyncratic, non-stationary label distribution, so the classifier needs a retraining path from day one. (The commonly quoted "8–64 examples per class" for SetFit is **not** in the abstract and is unverified.) Deployment note: `vllm-project/semantic-router` gives exactly this classifier + policy table but as an **Envoy ExtProc** filter — an awkward second data plane beside LiteLLM on one workstation; **lift the classifier in-process, skip the proxy** | HIGH mechanisms / LOW the example-count figure | Intake/TaskSpec | M0–M1 |
| M152 | prompt | Mid-query re-optimisation on a violated assumption: run, check, fix the operator | **Gleaning**: a cheap validator after each operator; on failure feed the critique back with the original input for up to k rounds, so cost is bounded and predictable at `(1 + failure_rate × k)` extra calls. DocETL's distinctive move is **synthesising task-specific validation prompts for intermediate results rather than assuming a metric exists** | C030 C113 | Self-critique without an external signal has a known ceiling, and a judge from the generator's family shares its failure modes — **use a different tier as judge (L1 generates, C1 judges on a sample) or a programmatic check**. This is how you validate a non-semantics-preserving rewrite at runtime, and it is cheaper than a held-out eval because it is sampled | HIGH mechanism / MEDIUM effect size | Verifier Library | M1 generic / M3–M4 OCR |
| M153 | db | Semantic query optimisation under integrity constraints: constraints eliminate plans **soundly, before costing** | **The Data Class Gate is exactly this.** `data_class = local_only` **deletes** every C1/C2 plan before any costing; a deadline deletes Batches plans; a budget cap deletes plan sets over it. **Prune first, cost second — never implement a data-class rule as a cost penalty, because any penalty can be outvoted by a large enough predicted quality gain, and then your privacy rule has a price.** Implement as **property propagation, not a per-call check**: anything derived from local-only data inherits local-only. Defence in depth: decide in Intake, enforce with LiteLLM tags or a virtual key that physically cannot reach Anthropic, assert in the Verifier | C028 C088 | Barely — the cleanest transfer in the sweep. One subtlety: SQL constraints are declared once on a schema; **data class is per item and often inferred**, so a classifier sits in front of the gate and **that classifier's false-negative rate is a *security* property, not a quality property** — default to the restrictive class when uncertain and measure that rate separately. **No lens located any system treating privacy or data residency as an optimiser constraint.** Routing Policy v0 already orders the gate first; **that is correct — defend it against future "but the quality gain" arguments** | HIGH mechanism / MEDIUM absence of prior art | Data Class Gate + Router + Intake | **M0 — before the first cloud call** |
| M154 | db | Workload management as a *rate* rather than a per-query cap | Budget-over-time is a **rate constraint** needing a controller — a token bucket with per-key budgets plus an admission decision that can **defer** work (to Batches, to night mode) rather than only refuse. The policy ladder is defer → degrade → refuse → ask | C088 C273 | A monthly allowance or a rolling 5-hour window has no DB analogue. LiteLLM's budget feature is a **hard cap — a cliff** — which is exactly what λ pricing improves on. **No prior art located for budget-as-a-rate; the policy is yours** | HIGH | Budget Governor | M1/M2 |
| M155 | db | Transactions and rollback, which underwrite retries, speculation and adaptive re-planning | **There is no rollback primitive for a C2 agent run that edits files and can push commits.** What replaces transactions: **(a) effect typing** — every step declares `pure \| reads_fs \| writes_fs \| network \| destructive`, and only `pure` steps may be retried freely, sampled n>1 or speculated; **(b) sandbox + checkpoint** — a git worktree or container with commits either side, so rollback is `git reset --hard`; **(c) idempotency keys** `(task_id, step_id, attempt_seed)` the Assembler refuses to duplicate, without which a Prefect retry after a timeout that actually succeeded applies the effect twice; **(d) two-phase apply** — the agent produces a *patch*, the verifier checks it, a separate reversible step applies it | C175 | **There is no analogue of concurrency control at all.** Two agent runs editing the same repo have no serialisability guarantee, so **your GPU leases must double as write leases over artefact paths or you will get lost updates.** A real requirement the DB analogy correctly flags and a naive design omits. Related hazard: speculatively issued tool calls **leak intent to external services before the agent commits** — speculate only on cloud-allowed data | HIGH requirement / LOW prior art | Intake/TaskSpec (effect types) + Scheduler (write leases) + Verifier Library | **M0 effect types** / M1 / M2 |
| M156 | db | The JOB lesson: an optimiser's value is mostly in *avoiding disasters* | Define **catastrophic plan** concretely and cap each class in code, not in a cost function: corpus-to-cloud (per-run token and doc-count ceilings; breach = stop, not slow); non-terminating agent loop (wall-clock, step-count, token ceilings plus a no-progress detector on repeated file hashes); cache poisoning (write-through only after verification, entries carrying the verdict and its version); silent quality collapse (**a fixed ≥2% of items always re-run at a higher tier as a control arm, regardless of the verifier's verdict**); data-class leak (property propagation plus an egress allowlist); budget runaway (escalation monotone and capped at one per item, second failure to the human queue) | C014 C068 | **The most important single sentence in the breakpoints sweep: in DBs a catastrophic plan is *slow* and you notice; here the two worst catastrophes — a poisoned cache and a lenient verifier — are *fast and cheap* and look like success.** The JOB heuristic "avoid the tail of the cost distribution" cannot find them. **Only the control arm can** | HIGH | Budget Governor + Data Class Gate + Verifier Library + Scheduler | **M0 caps** / M2 ceilings / M3 control arm |
| M157 | llm-research | (no home-domain technique — do not force a DB analogy) "Maximise creativity" as an optimiser objective | **No operational metric exists in any system any lens located, and this is the weakest hypothesis in the brief.** What is defensible: name the *proxies* in the TaskSpec (pairwise embedding distinctness across k samples, distinct-n, novelty against a retrieved nearest-neighbour corpus) with temperature/top-p/min-p as the control surface, and implement as **generate k at raised temperature, score with a cheap diversity metric plus a quality-floor verifier, return the most distinct candidate above the floor** — or as the MAP-Elites archive of M133. **Demote it from a score to a plan preset**: `max_creativity` = "high temperature + no verifier + human accept"; `max_factuality` = "extractive prompt + citation verifier", i.e. a *verifier choice*, not an objective | C108 C281 | Entirely — there is no home-domain technique. A judge scoring creativity measures its own preferences, and creativity has no verifier, so the whole feedback loop is inoperative. **Do not let an unverifiable objective sit inside machinery justified by verification. Claiming to optimise creativity numerically would be the framework's most academically embarrassing move.** Three lenses agree: **reserve the enum slot at M0 so the TaskSpec never needs a breaking change, and implement nothing until a workload demands it** | HIGH that no metric exists in this literature / MEDIUM that none exists anywhere | Intake/TaskSpec (enum slot only) | M0 slot, no build |
| M158 | db | System R's discipline: optimisation time must be negligible against execution time | **The rule inverts from "keep it fast" to "keep it amortised", with an arithmetic form.** Planning pays iff `C_plan < α · S · N`, α ≈ 0.2. Three regimes: **per item (N=1) → classical code only** (features, table lookup, threshold; ≤0.1% of item cost; no network call ever); **per cohort (N=50–1,000) → a small local model on L0** (seconds, electricity only; ≤1% of run cost); **per novel task type (N=∞) → a frontier model once**, its output a reviewed, git-committed template artefact. Cross-check from the cost anchors: a Sonnet-5 planning call at ~3k in / 1k out is **$0.016**, while the whole 3,000-page cloud job is **$12–$60** — so **an LLM planning call per document would be ~200% of the Haiku execution cost. Table-driven planning is not a preference, it is forced** | C034 C062 C065 C226 | **The correct DB analogue is prepared-statement plan caching, and that has a famous pathology — parameter sniffing: a plan compiled for one parameter value is catastrophic for another. Your version: a template compiled on clean scanned pages is catastrophic on handwritten ones. So every template carries *guard predicates* (the feature ranges it was compiled for) and falls back to re-planning outside them.** Note also that FrugalGPT's 98% headline **does not account for the cost of the cascade's own scorer** — the field's habit, and part of why RouterBench exists. **DISAGREEMENT: α = 0.2 and the three-tier table are one lens's constructions, defensible but unmeasured** | HIGH amortisation rule / MEDIUM-HIGH the constants | Planner + Router + Budget Governor | M1 classical / M2 cohort on L0 / M3–M4 frontier once |

---

## B. Full per-mapping notes

The table in §A already carries each mapping's mechanism, prior art, breaks-where, confidence,
component and milestone. This section adds what the table could not hold: **lens provenance**
(which sweeps covered each mapping and whether they agreed), **the worked arithmetic** several
mappings depend on, and **the cross-lens disagreement register**. Every id M001–M158 appears
below, grouped by cluster.

### B.0 Lens provenance map

| lens file | domain tag | mappings it contributed |
|---|---|---|
| `sweep-db-optimiser-internals` | db | M001–M003, M005–M007, M009–M017, M021–M026, M046, M050–M055, M063, M071, M088, M089, M107, M111, M153 |
| `sweep-db-community-llm-query-optimisers` | db | M001–M004, M007, M008, M010, M017, M020, M021, M025, M027, M028, M047, M050, M055–M057, M064, M069, M153, M154, M157, M158 |
| `sweep-llm-routing-cascades` | llm-research | M005, M007, M024, M027, M029, M043, M050, M054–M057, M064–M069, M091, M143, M158 |
| `sweep-llm-serving-systems` | serving | M029, M038, M093–M111 |
| `sweep-or-math-optimisation` | or | M003, M004, M029, M031–M049, M055, M057–M060, M084, M085, M088–M090, M128–M133 |
| `sweep-test-time-compute` | llm-research | M007, M031, M050, M060, M070–M087, M147, M157 |
| `sweep-general-software-optimisation` | systems | M011, M012, M018–M020, M061, M062, M112–M127 |
| `sweep-prompt-program-optimisation` | prompt | M011, M015, M019, M020, M123, M134–M152 |
| `sweep-analogy-breakpoints` | db | M001, M002, M005, M007, M021, M030, M034, M050, M052, M056, M078, M086, M087, M092, M153, M155–M158 |

**Mappings covered by four or more independent lenses** (highest confidence that they are real and
not an artefact of one reading): M002 (sound/empirical rule split), M007 (interesting orders and
enforcers), M027 (difficulty estimation as the weak link), M050 (pilot-then-replan), M055 (Bao-style
bandit), M147 + M023 (prompt-cache economics), M153 (data-class gate as a hard constraint).

### B.1 Architecture and the plan model — M001–M009, M034, M158

The four architecture lenses converge without contradiction on: **two-phase, not a memo**. The
reasons stack rather than repeat. (i) Cascades' branch-and-bound needs a *lower bound* on plan cost
to prune a group, and the binding quantity here is expected quality held as a Beta posterior at
n≈50, which is not a bound (M001). (ii) Half the rules are not semantics-preserving, so groups are
**outcome-equivalence classes** — empirical, revocable, annotated with the sample size that
justified them — which makes the memo "a cache of experiments, not an algebraic structure"
(M002, M008). (iii) The plan space per task type is roughly
`decomposition(2–3) × tier(4–6) × k(1,3,5) × verifier(2–4) × prompt variant(2–3) × decoding(2)`
≈ **100–300 plans, exhaustively enumerable offline**, and typically **under 20 after the data-class
gate and the Capability Matrix minimum tier prune it** (M005, M034). (iv) The expensive resource is
*validating* a plan, not *finding* one — "if you ever feel the need for GEQO here, the real problem
is that you have too many unvalidated plans, not too large a search space".

**The one Cascades idea worth stealing even without a memo is M007**, the physical-property and
enforcer formalism, which six lenses reached independently and which no located paper formalises for
AI plans. Keep the property vector in the planner state, retain non-dominated plans *per property
vector*, and cost the enforcer explicitly rather than folding it into the operator.

**M003/M004 arithmetic.** The ε-constraint ordering is: hard filter (data class, deadline
feasibility, refusal/tooling) → `accuracy ≥ A_min AND cost ≤ B AND p95_latency ≤ T` → augmented
Chebyshev `max_i [w_i·(f_i − z*_i)/(z^nad_i − z*_i)] + ρ·Σ_i(...)` with ρ ≈ 1e-4 → tiebreak on
cheaper, then lower variance. **Normalisation by `(z^nad − z*)` is mandatory** — cost is 1e-3–1e1
pounds, latency 1e0–1e4 seconds, accuracy in [0,1], and unnormalised weights mean nothing. Do not
ask the user for weights: ask for a **profile** (`cheap`, `fast`, `accurate`, `factual`, `creative`,
`balanced`) mapping to a stored `(w, ε)` pair plus an override syntax (`--max-cost 0.50 --by 18:00`).
When ε-constraint returns an empty set, fall back to **goal programming**, which tells the user
*which* target to relax and by how much instead of "no plan found".

**M158's cost anchors, which make the amortisation rule concrete.** Assuming 3 pages/doc = 3,000
pages, ~4,000 input tokens per page image (the image-token formula is **UNVERIFIED** — measure with
`count_tokens`), 800 output tokens/page, and prices Opus 5 $5/$25, Sonnet 5 $2/$10, Haiku 4.5 $1/$5,
Fable 5.1 $10/$50 per MTok with Batches at −50%:

| plan | per page | 3,000 pages | with Batches |
|---|---|---|---|
| Haiku 4.5 | $0.008 | $24 | $12 |
| Sonnet 5 | $0.016 | $48 | $24 |
| Opus 5 | $0.040 | $120 | $60 |
| Local VLM on L0, well batched (~600 tok/s aggregate) | ~£0.0003 | **~£1 electricity** | n/a |
| Local VLM, batch-1 (~30 tok/s) | ~£0.006 | ~£18 | n/a |

Three things fall out and they shape the whole design. **(1) Local batched is 10–100× cheaper than
any cloud tier, but local *unbatched* is roughly Haiku-priced.** The 3×3090 rig at ~1.3 kW and
£0.25/kWh costs £0.325/hour: at single-stream decode that is **£3.01 per 1M output tokens**; at a
well-batched ~600 tok/s aggregate it is **£0.15/1M** — **a 20× swing from scheduling alone, larger
than most model-choice decisions.** That is why M107 (VRAM residency) and M111 (admission control)
outrank the Router as cost levers. (2) The whole cloud job is $12–$60, so the optimiser must not
cost more than it saves. (3) **Partition pruning (M014) that removes 50% of pages saves more than
any model-choice optimisation available.**

### B.2 The rewriter — M010–M024, M153

**M002 is the governing constraint for this whole cluster**: implement `rule.soundness:
sound|empirical` as a field and **refuse to load an empirical rule with no attached golden-set
measurement**. Sound rules (M012 exact-hash tier, M013, M014 with the dictionary check, M016, M019,
M022, M023, M112) fire unconditionally. Everything else needs a measured delta with a CI recorded
against a model version.

**M015's arithmetic in full**, because it is the clearest refutation in the sweeps. With shared
context `S`, per-item `U`, `N` items: re-send = `N(S+U)`; prefix-cache = `1.25S + N(0.1S+U)`;
batch-of-B = `(N/B)S + NU`. Setting them equal, **prefix caching beats prompt-level batching for all
B < 10, exactly.** Worked at S=8,000, U=800, N=1,000: re-send 8.80M input tokens, prefix-cache 1.61M,
batch-B=10 1.60M, batch-B=50 0.96M. So batching only wins above B≈10 — where cross-item
contamination, positional bias, and one malformed output losing all B are worst. **Recommendation:
default B=1 with prefix caching on; allow B ≤ 10 only for short, independent, schema-constrained
items, with per-item ids and automatic single-item re-run on any parse failure.** And note the
conflation the brief makes: **vLLM continuous batching is not prompt-level batching** — you already
have the throughput win at the server, free, with no semantic risk.

**M024 is flagged by two lenses as the sharpest single item in their sweeps** and is worth restating
because the design rule is counter-intuitive: **to make a cheap-model prefilter *sound*, deliberately
make it imprecise.** A Bloom filter is sound because its error is one-sided — false positives only.
A small model's "field X is absent" has two-sided error, and OCR's silent failures are the
confident-but-wrong ones. So **bias the cheap extractor toward over-inclusion (recall ≈ 1, precision
low)**, i.e. design it *as* a Bloom filter, and back the narrowing with a sampled audit of the
regions you did **not** re-read. Two compounding wins follow: fewer input tokens, and — more
importantly — **verification-shaped rather than generation-shaped work**, which is both cheaper and
more reliable.

**M013 is the least-exploited mapping any lens found.** Semantic-operator systems do not do
constraint-driven elimination, and no AI-side paper doing it was located. Functional dependencies in
the output schema are exactly integrity constraints and they both shrink output tokens and become
free verifiers. `jsonschema` + `pydantic` do the validation half for nothing. **Treat it as NEEDS
MORE RESEARCH rather than novel** — "I could not find it in one constrained session" is weak
evidence, per the project's own §3 novelty protocol.

**M014 is the cheapest experiment available this week** and on a typical mixed corpus removes the
largest single slice of the 3,000 pages at zero token cost.

### B.3 Statistics, estimation and the weak link — M025–M032, M051, M103

**The disagreement to record explicitly (M027).** The routing lens argues the cardinality analogy
*overstates* the importance of difficulty estimation, on three structural grounds: (a) errors do not
compound the way join cardinalities do, because pipelines are 3–8 sequential text transforms rather
than a 5-way join chain — "remove the compounding and the estimator matters much less"; (b) **you can
afford to just run it** — a DB cannot execute a plan to learn its cost, you can execute the cheap
model on 50 pages for a few cents, and when measurement is affordable, estimation is premature
optimisation; (c) the estimand is fuzzy until the acceptance criterion is fixed. The test-time and
prebuilt lenses argue the opposite — compounding is real (5 steps at p=0.9 → 0.59; at a true 0.85 →
0.44) and difficulty estimation is the weak link deserving disproportionate effort. **Resolution: the
two camps prescribe the same action.** Fix the acceptance criterion first, then difficulty becomes
"P(this item passes verifier V under plan P)", a well-posed Bernoulli parameter a Beta posterior
handles with ~30 observations — and **measure it on a pilot rather than predicting it**. The
practical consequence of the routing lens's position is only this: *do not over-invest in a learned
difficulty model before M6*, and only then if replay on your private RouterBench (M069) shows it
beats the bucketed table.

**One place the AI case is genuinely easier than the DB case, and no lens but one says it out loud:**
**input size is exactly known before execution** (`messages.count_tokens`), whereas a DB must estimate
intermediate cardinalities it cannot see. A large part of your cost model is not estimated at all, it
is measured. **Only the output side and the quality side are uncertain.** Exploit that.

**M031's arithmetic, and the brutal part (shared with M089).** With Beta(1,1) and 9/10 successes the
posterior mean is 0.83 with a 90% credible interval ≈ [0.61, 0.96]. To distinguish two configs
differing by δ in true pass rate at 80% power and α=0.05 you need roughly `n ≈ 16·p(1−p)/δ²` per arm:
at p=0.85, **δ=0.10 needs ~205 items per arm and δ=0.05 needs ~815.** Two lenses state the
consequence independently and it should not be softened: **the golden 50 is a regression tripwire
that will catch a 20-point break, not an instrument for choosing between prompt variants; the 5%
pilot should fit priors and detect gross mis-specification, not select a config; and actual config
selection is an M6 activity using full-run logs, not an M3 one.** Mitigate with **hierarchical
shrinkage** — fit `task_type` → `(task_type, tier)` → `(task_type, tier, config)` by empirical Bayes
so a cell with 8 observations inherits a sensible prior instead of a flat Beta(1,1). That is exactly
the DB move of falling back to a coarser histogram when the fine one is empty.

**The performance-profile schema (M031, M051) that the test-time lens specified as a deliverable:**
key `(task_type, difficulty_bucket, tier, config_hash)` where `config = (model_id,
effort_or_reasoning_budget, template_id, n_samples, verifier_id, decoding_params,
prompt_variant_id)`. Fields: quality as `Beta(α,β)` storing `(successes, trials)`; **verifier
fidelity as two Betas, `P(pass|correct)` and `P(pass|wrong)`, estimated only on the human-labelled
set** (M087 — the field nobody instruments); input tokens measured exactly ahead of time; output
tokens as empirical p50/p90 plus a Gamma posterior on the mean (heavy-tailed, a mean alone misleads
the Budget Governor); latency as **service rate at a given batch occupancy**, not per-item latency
(M093); refusal/error rate as a Beta (`stop_reason: "refusal"` is a real C1 failure mode with a
fallback path); and provenance (model_id, prompt hash, date) **without which non-stationarity
invalidates everything above it**.

**M051's discipline is deliberately not ML**, and that is the point: a running median of
`actual/estimated` per bucket, n ≥ 20 before trusting it, clamped to [0.5, 2]. That captures most of
LEO's value at a cost consistent with "the optimiser must be cheap".

### B.4 Allocation, scheduling and budget — M033–M049, M093–M096, M099–M111, M115–M121

**M033 is the load-bearing formalism and the single recommended M1 build.** λ retires most
hand-written routing rules by collapsing them into one threshold test. Concretely, under a single
global λ, greedy-by-λ per step is optimal for the LP and near-optimal for the integer problem (MCKP's
integrality gap is bounded by one item's value), so: solve the LP once per task, cache λ, decide
greedily. Get λ from an LP via HiGHS (`highspy`, or PuLP with the HiGHS backend) and read the dual on
the budget row; OR-Tools CP-SAT solves the integer problem exactly but does not hand you λ cleanly.
At ≤200 variables either is <10 ms. **The "send to Batches at 50%?" decision is the clearest
illustration: halving the cost side often flips a negative λ test positive, which is the formal reason
batching should be the *default* and interactivity the exception.**

**The four objective-to-defaults rows to encode in the Capability Matrix** (M070, M082, M086, M121):
*maximise factuality* → temperature 0, constrained decoding, k ≥ 3 with an agreement check, a sound
verifier mandatory; *maximise creativity* → temperature 0.9–1.0 (local only), best-of-n with an
explicit scorer, **no majority vote** (there is no modal answer); *minimise cost* → k=1, local tier,
classical verifier only; *maximise speed* → k=1, resident model only (**never trigger a swap**),
smallest tier meeting the quality floor.

**M045/M049 recommendation, stated once because two lenses reached it independently:** replace
analytic queueing and normal-approximation chance constraints with **bootstrapping**. Resample the
pilot's 50 measured service times 1,000 times for the completion-time distribution, and resample whole
logged *trajectories* rather than per-step durations so the positive correlation between steps
(a hard document is hard at every step) is preserved. Fewer assumptions, less code, and it answers the
question directly.

**M107's measurement list, which gates the whole Scheduler design.** Three numbers to measure early
because guessing them wrongly by 3× misdesigns everything downstream: cold vLLM start (estimated
30–90 s end-to-end including safetensors load, CUDA context and graph capture — **MEDIUM-LOW
confidence, measure it**), sleep-level-1 wake (a few seconds), and NVMe read throughput. Reference
sizes: FP16 7B ≈ 14 GB, AWQ-4bit 32B ≈ 19 GB; a PCIe 4.0 NVMe at 5–7 GB/s reads 14 GB in 2–3 s, so
**engine startup, not disk, dominates**.

**M111 in one line, because it is the cheapest thing in the whole document:** cap in-flight requests
so vLLM's queue stays shallow, and every other scheduling decision you make actually takes effect.
Without it, nothing else in M038, M096, M101, M110 or M117 works.

### B.5 Robustness, adaptivity and feedback — M050–M063, M117, M118, M124–M130

**M050 is called the single best transfer in the brief by four lenses,** and the addition they all
make is the same: **the λ trigger plus plan-version stratification of the audit.** The re-planning
mechanism is already in the DBVR template; what is missing is (a) an explicit `actual > 2× estimated`
condition gated on `remaining work > re-planning cost`, (b) an **ABORT/PAUSE** branch surfacing the
budget/deadline trade-off at a Prefect approval rather than burning the budget, and (c) `plan_id`
stamped on every output so the audit can stratify. **Two lenses note the pilot must be *stratified*
across source, era, page count, file size and language, because document difficulty is heavy-tailed
*and typically ordered on disk* — a 5% prefix is a biased sample in a way a 5% sample of SQL
partitions is not. This matters more to the project than any optimiser subtlety in the document.**

**M056's ε-control-arm decision is the one thing in the entire merge that cannot be retrofitted.**
Three lenses say it independently. Forcing a random arm on ≥2% of tasks from M1 onward, and logging
what the rule table *would* have chosen alongside what the alternative tier actually produced, is
simultaneously: the only unconfounded training data a learned router will ever have (M056), the
silent-failure detector for a lenient verifier (M156), the exploration arm for the ε-demotion trial
(M061), and the coverage that makes off-policy replay work (M069, M130). At C1 prices for 20 of 1,000
OCR pages it is almost certainly affordable. **Confirm the cost, then make it non-negotiable.**

**M055 vs M057 — the honest ordering.** Build the 8-arm bucketed Thompson sampler. The OR lens's
verdict is that **LinUCB will probably never beat it for a single user outside OCR-scale workloads,
on data volume alone**, and that the brief's implied progression to contextual bandits stalls — "and
that is fine". The routing lens agrees on the factorisation fix: rules decide decomposition and data
class, the executor decides caching and batching, and only `(tier × k × prompt variant)` — 8 to 12
arms — reaches the bandit. **UniScale is the closest published work to the whole ask** and it unifies
exactly two of your seven plan dimensions, which is the empirical argument for factorising rather
than extending.

**M062/M063 together answer "when do I distil?"** and both lenses arrive at a sceptical prior: at
≈3,000 OCR pages a month, `F × Δc × H` is unlikely to beat `B` for anything but a very hot, very
narrow task, and the binding constraint is human maintenance (eval set, drift monitoring, retraining),
not GPU time. **Expect the advisor to say "no", and treat that as a useful answer.** The AutoAdmin
*what-if* insight is the durable part: evaluate a candidate specialist offline by replay against
logged `(prompt, accepted-output)` pairs, at zero production risk.

**M118 and M117 are the two mechanisms with no located AI-side implementation at all.** Both are
small, cheap, and constrained by the same three breaks: replicas are not interchangeable, duplication
costs money rather than idle capacity, and **the data-class gate must be checked before the hedge
timer is even armed**. Treat "no prior art" as MEDIUM confidence — it rests on a search budget that
was crippled before any sweep began.

### B.6 Cascades, test-time compute and verification — M064–M087, M091, M121, M127, M152

**M064 in full, because it is the mapping that retires a rule in Routing Policy v0.** "Escalate one
tier after 2 failed local verifications" is a fixed-threshold cascade with an arbitrary uncalibrated
constant and **no stated error budget**. It is a defensible v0 default and a necessary loop guard, but
it cannot be tuned and it cannot be reported on. Two independent replacements exist and they agree:
calibrate τ per task type to a stated ε/δ against a gold/oracle plan (LOTUS), or refine **two**
thresholds against a precision *and* recall target as oracle labels accumulate (SUPG-IT, in Streaming
Model Cascades, whose setting — streaming execution with independent parallel workers — is almost
exactly your scheduler's shape, and which notes that prior SUPG-style cascades require a *global proxy
pass that is itself an LLM workload and blocks output in a pipelined engine*, a failure mode your
scheduler would hit). The optimal-stopping derivation gives the same object from first principles: a
**three-number two-threshold policy on the belief `b`**. Keep "2 failures" only as the hard stop.

**The cascade-versus-router decision rule, which one lens calls the single most actionable statement
in its sweep, and which decides your first workload's design:** **cascades beat routers whenever
verification is cheap relative to generation; routers beat cascades when generation is expensive and
verification is unreliable.** A router must predict difficulty *ex ante*; a cascade *runs the cheap
model and measures*. **OCR has a cheap, strong, non-LLM verifier — confidence scores, dictionary and
regex and checksum validation, re-OCR agreement — so the OCR workload should be a cascade
(AutoMix-shaped), not a router.**

**M053's consequence deserves repeating because it reframes the Router's purpose.** With local
electricity at ~£0.0001/GPU-second, `c + v < p·C` is almost always satisfied, so under a pure *cost*
objective the cascade collapses to "always try local first". **The interesting constraints are
therefore deadline and quality risk, not cost — which means the Router's real job is admission and
deadline scheduling, not price arbitrage.**

**M052's honest bound.** Geometric budget escalation gives total spend ≤ 2× the spend of the tier that
would have sufficed, *provided the abort test is exact*. Dutt & Haritsa's guarantee rests on an exact
cost-budget-exceeded test; an LLM verifier has false accepts, and a false accept breaks the quality
side of the bound completely while leaving the cost side intact. **You inherit a cost regret bound,
never a quality bound.** The design consequence: **spend effort making the accept test sound — schema
validation, checksums, second-engine agreement — rather than tuning the budget ladder.** And check
whether your tiers actually form a doubling ladder: L0→L1 is maybe 2×, **L1→C1-Haiku may be
*cheaper*,** and C1-Sonnet→Opus is 2.5×. **Escalation order should be by measured cost, and cost order
is not tier order.**

**M074 and M082 together are the largest factual correction to the brief.** Both `budget_tokens` and
the decoding parameters are gone on the current C1 models, verified against the first-party reference.
The design consequences are structural, not cosmetic: the effort column is **not commensurable across
tiers** (local tiers have no equivalent knob, and their nearest analogue — prompt-level length control
or a length-controlled checkpoint — is a different mechanism with different failure modes), so store
tier-native units and convert only at display time; and **decoding parameters become a local-tier-only
column**, which also settles the "temperature as the creativity dial" question by removing the dial
from C1 entirely.

**The vendor's own guidance contains a recommendation two lenses independently amplify:** *before
building a multi-model cost cascade, measure the simpler alternative — the most capable model at lower
effort* — **because caches are model-scoped, so a cascade forfeits cache reuse across its models.**
Add **Opus 5 at `effort:"low"`** as an arm in the bandit at M6, and treat it as a two-hour experiment
on the golden 50 that could delete a whole branch of Routing Policy v0.

**M072's decomposition is the discipline that stops best-of-N being cargo cult.** Store `S` per
verifier in the profile table and make `N_max` a **derived** field, never a tunable. The rule reads:
with a deterministic verifier, spend on N; with an LLM judge, spend on the judge.

**M086's ordering, made concrete for the first workload.** For OCR the near-free verifiers
(dual-engine character agreement, lexicon hit-rate, layout consistency, field regex + checksum on
dates/totals/VAT/IBAN) have `r ≈ 0` and fidelity ≈ 1, so **the Verifier Library for M3–M4 may need no
LLM at all** — which changes the cost model entirely. That is the single highest-leverage unresolved
design question in the project, and **it is not a DB-analogy question**.

**M087, restated as the priority inversion it implies.** A DB spends its optimiser effort on the cost
model *because it has no verifier*. You have one, and a bad estimate here costs correctness rather
than time, so **the effort goes into cheap sound verifiers calibrated for zero false-accepts.** A
cheap sound verifier makes a mediocre optimiser safe; a brilliant optimiser with a weak verifier is
not safe at any price.

**The free-lunch reading of the lever matrix (M071, M074, M082, M104, M147, M147/M047).** Three levers
have **no quality cost at all** — prompt caching, the Message Batches API, and Adaptive-Consistency
stopping. **Do those first and completely before touching any lever that trades quality.** Two levers
are traps — **fixed-N best-of-N behind an LLM judge**, and **unsignalled self-refine** — both burning
tokens for a gain the evidence does not support.

### B.7 Prompt, context and program optimisation — M011, M019, M123, M134–M152

**The three-bucket taxonomy the prompt lens produced, which is the operational form of M002:**
**R — rewriter, apply unconditionally** (static-prefix-first layout; grammar/guided decoding for
structured output; explicit max-output-length and format control; verbatim-duplicate removal;
the batch tier for non-interactive work; deterministic serialisation of tools and JSON for cache
safety; and — for long inputs — repeating the question both before and after the document).
**C — cost-based choice, needs a cost model** (tier/model; decompose vs single-shot; map-reduce vs
refine vs split-gather; RAG vs long-context; compression ratio; sampling count; which verifier; 5-min
vs 1-hour TTL; batch vs interactive; speculative decoding on/off; prompt-variant choice).
**M — needs measurement per task type** (whether an optimised prompt beats the hand-written one; how
far compression can go; k for batch prompting; the accuracy/temperature curve; whether CoT helps at
all for this task type on this local model; the abstention threshold; chunk size and overlap).
**The instruction: R is code, C is the Router, M is the Evaluation Suite — and if a technique is
tagged M and you have no measurement, the correct default is do not apply it.**

**Only five transformations are unconditional rewrites.** That number is worth holding onto against
the pull of the rewrite-catalogue literature.

**M143 is where the analogy most clearly breaks and the finding is empirical, not structural.**
Because input length changes the *answer*, `decompose` must be a first-class plan operator even when
the context would fit — and the Capability Matrix must store an **effective** context limit measured
at your accuracy bar, not the advertised window. No SQL cost model has ever had to model this.

**M147's two project-specific traps, restated because they are silent.** (a) Haiku 4.5's 4096-token
minimum means **the tier you reach for to save money is the tier where the money-saving mechanism is
off**, with no error — just `cache_creation_input_tokens: 0`. Either design the shared prefix to clear
4096 tokens or accept that Haiku caching is off, and make the cost model per-model rather than global.
(b) **Cache hits inside a concurrent Message Batch are best-effort**, so batch-vs-cache is a genuine
fork in the 1,000-document plan with a crossover you must measure on the pilot. The vendor
documentation states the best-effort behaviour and gives no crossover point.

**M137 is the single optimiser worth learning**, and the practical shape is: one overnight job per
task type, ~100–500 local L1 inferences plus ~10–50 reflection calls on C1. Run BootstrapFewShot
(M135) first as a baseline, then GEPA; treat MIPROv2 (M136) as the fallback; and skip TextGrad,
PromptBreeder and Trace (M138, M140, M142), keeping only ProTeGi's bandit budget allocation (M141)
and OPRO as a harness sanity check (M139).

**M151's recommendation is the Intake counterpart of "the optimiser must be cheap":** embeddings +
kNN plus an explicit user tag, and **never an LLM for intake classification** — that is precisely the
optimiser costing more than the query.

### B.8 Constraints, governance and the things with no DB analogue — M153–M158, M083, M091, M157

**M153 is the cleanest transfer in the entire merge and the most important to get right structurally.**
The mechanism is *prune first, cost second*, implemented as **property propagation rather than a
per-call check**, because a derived artefact (an embedding, a judge prompt, a Langfuse trace, an error
message containing the document body) will otherwise bypass a per-call gate. Defence in depth matters
here more than anywhere else in the system: decide in Intake, enforce at the LiteLLM virtual-key level
(a local-only key that *physically cannot* reach Anthropic), and assert in the Verifier — **because a
routing bug that leaks local-only data is the one failure mode with no rollback**.

**M155 and M156 are the two requirements the DB analogy flags correctly and a naive LLM-orchestration
design omits.** M155 because there is no rollback and no concurrency control for agent runs, so
**GPU leases must double as write leases over artefact paths**. M156 because the cost-distribution
heuristic that works in a DBMS cannot find the failures that matter here — **the two worst
catastrophes, a poisoned cache and a lenient verifier, are fast and cheap and look like success.**

**The top-ten silent-failure list, ranked by (probability × invisibility) rather than severity, with
its detector for each** — this is the list to put in `HANDOVER.md` gotchas:

1. **Lenient verifier → universal L0.** The escalation rule never fires, cost looks excellent, quality
   quietly degrades. Detector: **the ≥2% control arm. Without it, undetectable.**
2. **Judge/generator family collusion.** A Claude judge scoring Claude output reports 0.96 where humans
   would say 0.82. Detector: periodic human-labelled calibration with the agreement statistic tracked.
3. **Confounded router training data.** The M6 router trained on logs where hard items were never sent
   local and easy items never to cloud — confidently wrong on exactly the boundary cases routing
   exists for.
4. **Cache key missing a field** (temperature, system prompt, model snapshot) → wrong hits served
   indefinitely. Detector: periodically re-execute a sample of cache hits and diff.
5. **Golden-set overfitting.** Templates tuned until the 50 pass; the other 950 do not, and the audit
   samples too few to notice. Detector: **a sequestered second golden set, never used for tuning,
   opened once.**
6. **Stratification error in the audit** — plan A for the first 200 items and plan B thereafter, or ten
   pages of one document counted as ten samples. The 95% bound is then fictional.
7. **Model snapshot rotation.** A vendor snapshot changes or a local model is re-quantised, and the
   Outcome Table and thresholds silently describe a model that no longer exists.
8. **Data-class leakage via a derived path** — an embedding call, a judge call, a trace, or an error
   message containing the document body. Detector: egress allowlist plus property propagation plus an
   actual test asserting a local-only document's bytes never appear in an outbound payload.
9. **Non-idempotent retry double-apply.** Prefect retries a step that actually succeeded after a
   timeout; the artefact is written twice. Invisible until totals are reconciled.
10. **Truncation in decomposition.** A document exceeds the local context, the splitter drops the tail,
    and the missing content is simply absent — nothing errors. Detector: a **coverage assertion** that
    the output accounts for every input page or byte range.

*(Not silent, and therefore lower priority: escalation oscillation and budget runaway. Money is a loud
signal.)*

**The thirteen principles that must hold instead of the DB axioms** (`[CITED]` = supported by a located
citation; `[INFERENCE]` = derived, no citation):

1. **Every plan change is a product change.** No rewrite enters the catalogue without a measured
   accept/reject on a held-out set at a stated tolerance and sample size. `[CITED — the 76-point
   formatting swing; DocETL's accuracy-first framing]`
2. **Optimise per template, execute many.** Frontier planning is a compile step whose output is a
   reviewed, versioned artefact — never a per-item call. `[CITED — compile-once, 4.8–6.3× faster,
   5.4–10.7× cheaper]`
3. **Measure, do not predict.** The statistics catalogue holds observed outcomes; predictive difficulty
   models choose the pilot, never the run. `[CITED — sampling-based accuracy guarantees]`
4. **Keep the Pareto front; let the objective choose at dispatch.** `[CITED]`
5. **Bound catastrophe with hard caps, not expected cost** — and note the worst catastrophes here are
   *cheap*, so cost-based guards will not find them. `[INFERENCE]`
6. **Verification-cost dominance:** only cascade when `C_verify + C_cheap·(1+p_fail) < C_expensive`;
   prefer deterministic cross-checks over LLM judges wherever the task admits one. `[INFERENCE]`
7. **Judge ≠ generator family**, and the reward signal's own error rate is tracked. `[INFERENCE]`
8. **Side effects are typed; only pure steps may be retried, sampled or speculated.** `[INFERENCE]`
9. **Every cached or learned artefact carries a version vector and a time-box.** `[INFERENCE]`
10. **Reserve ≥2% of every run as an unconfounded control/exploration arm.** `[INFERENCE, supported by
    the router-unreliability results]`
11. **Learning operates strictly inside the feasible set** defined by the Data Class Gate and Capability
    Matrix; a learned component may never widen it. `[INFERENCE]`
12. **Physical properties are propagated, not re-checked** — data class in particular. `[INFERENCE]`
13. **Report quality as a distribution with n and a CI.** A point estimate from an unstated sample is
    the project's most likely route to an academically embarrassing claim. `[CITED in spirit]`

**What this literature gives you nothing for, and where the custom code is genuinely custom** (five
items, from the db-community lens, corroborated by the prebuilt and OR lenses): agent loops whose plan
space is unbounded and revealed at runtime; **budget as a rate over time** rather than a per-query cap
(M154); **"maximise creativity"** (M157 — no operational metric anywhere); interactive chat where p95
latency is the constraint and there is no corpus to sample; **data class / privacy as an optimiser
constraint** (M153); and **multi-tier local GPU scheduling** (M107, M108). **Do not expect prior art
for these. Expect to define the metric first, then optimise.**

**The net build list on which the prebuilt, db-community and general-software lenses agree:** four
things are genuinely yours — **TaskSpec + data-class gate**, **difficulty estimator + statistics
catalogue**, **GPU lease manager**, **Verifier Library**. Everything else is configuration, a table,
or ≤200 lines of glue. **If you find yourself writing a plan enumerator or a UI before M6, stop.**

---

## C. Open questions and the not-found list

### C.1 Open questions, merged and deduplicated across all nine lenses

Grouped by what answering them would unblock. Duplicates across lenses are merged and the lens
agreement is noted where it strengthens the question.

**Measure-this-week (cheap experiments that fix downstream design):**

1. **What is the measured model-swap cost on this box?** Three numbers: cold vLLM start per model,
   sleep-level-1 wake, NVMe read throughput. *Raised by three lenses.* Everything in M036, M039, M107,
   M108 and M115 depends on them, and guessing wrong by 3× misdesigns the Scheduler. A 10-minute
   experiment. **Do it before writing scheduler code.**
2. **Are L0 and C1 errors correlated?** Measure on the golden set. **If a document that fails locally
   also fails on Opus, routing is worthless and only *decomposition* helps.** A one-day experiment that
   determines whether a large part of the Router is worth building at all. **Do this before M1.**
3. **What is the verifier false-accept rate for OCR?** Everything in the cascade cluster (M052, M053,
   M064, M072, M087) depends on it and nothing in the current plan measures it. Proposal: on the golden
   50, record accept/reject against ground truth and **publish the 2×2 table, not a single accuracy
   number**.
4. **Does the OCR prompt actually share a long prefix?** If page images are sent as base64 in a
   multimodal prompt, the invariant *text* prefix may be short and prefix caching may buy little.
   **Measure the hit rate before designing around it** (M096, M147).
5. **Is the within-C1 escalation cascade actually cheaper than Opus 5 at `effort:"low"`?** Model-scoped
   caches argue against the cascade and the vendor's own guidance says measure first. **A two-hour
   experiment that could delete a whole branch of Routing Policy v0.**
6. **What is the throughput cost of a 280 W power cap on a 3090 for inference?** No citable benchmark
   was found. Run the 5% pilot twice, at 350 W and 280 W. That also answers whether three cards at full
   power are thermally sustainable overnight, which is the real question.
7. **What is the knee of the quality-vs-context curve per task type?** Determines packing cardinality
   (M035) and chunk size. Measurable overnight on the golden set with Optuna.
8. **Is the difficulty estimator's AUC above ~0.7 on real features?** Below that, the Router should
   degrade to conservative static defaults and the whole adaptive layer is premature (M027).

**Architecture decisions that shape M0 schemas (expensive to retrofit):**

9. **Where does the plan cache live and what is its key?** It must include model ids and prompt hashes,
   or a model upgrade silently reuses a stale plan (M005, M030). And how will a new Anthropic model id
   automatically mark Capability Matrix rows stale and trigger a golden-set re-run?
10. **Where does the data-class gate physically live — decision, enforcement and assertion?**
    *Recommendation from two lenses:* decide in Intake, enforce with LiteLLM tags or a virtual key that
    cannot reach Anthropic, assert in the Verifier. **Name the derived-artefact paths (embeddings,
    traces, judge prompts, error messages) that would bypass a per-call check** (M153).
11. **Accuracy-per-plan is the missing primitive — where does it live?** A Capability Matrix row, or a
    separate calibration table the Verifier Library writes to? *An M0/M1 architecture decision that one
    lens rates more important than any technique in its own §2* (M106).
12. **Should the planner be a Prefect flow or a library?** A library called by flows keeps the optimiser
    testable offline against the trace store (the AutoAdmin what-if property); a flow does not.
    *Recommendation: a library.* Affects M0 layout.
13. **Per-call or per-task routing?** TRACE-ROUTER argues for per-task consistency in agentic runs, and
    your C2 "ultracode" runs are agentic. **Decide and record it** (M057).
14. **Is `effort` commensurable enough across tiers to be one Capability Matrix column?** One lens argues
    no. At minimum store tier-native units and convert only at display time (M074).
15. **What is the independence unit for the audit — page, document, or batch?** The rule of three is only
    valid over independent units, and 1,000 documents of the same form are far from independent (M092).
16. **What exactly is the quality metric for the OCR run?** CER/WER against the golden set is measurable
    but is *not* what you care about (downstream extraction correctness is). **If the golden set is
    labelled for CER only, the optimiser will happily trade downstream utility for character accuracy —
    a textbook proxy-metric failure. Define this before M3, not during it.**
17. **What is the sequestered evaluation set, and who may look at it?** Without a set you never tune
    against, overfitting to the 50 golden pages is undetectable.
18. **What is `C_bad` for the OCR workload, in usable units?** Without it the Value-of-Information
    arithmetic (M084) cannot run and verifier selection stays intuition-driven.
19. **What is the human-labelled holdout budget?** Everything in M078 and M087 depends on having one and
    keeping it fresh. **If the answer is "none", the Router will Goodhart and you will not see it happen
    — one lens calls this the single biggest unaddressed risk in the plan as briefed.**

**Build-vs-buy and scope:**

20. **Should you build a rewrite engine at all, or run the OCR workload inside DocETL or Palimpzest?**
    *Two lenses recommend not building one*: their catalogues are two years and thirty directives ahead
    of a standing start, both are open source (MIT), and your genuine differentiator — L0/L1/L2 tiers,
    GPU leases, day/night modes, budget-over-time, data-class gating — sits **below** their operator
    layer, where it can plug in as an execution backend (SemBaker's "external plugin rather than
    replacing a backend's native execution" is the integration shape to copy). The counter-argument is
    integration cost and inheriting an abstraction that fights Prefect. **Decide at M3 and prototype the
    integration before committing.** One lens's prior: **DocETL wins on OCR specifically, because
    code-substitution rewrites matter more than cost-based model selection when one model is clearly
    best.**
21. **Deploy `vllm-project/semantic-router` as a proxy, or lift its classifier in-process?** Running
    Envoy ExtProc beside LiteLLM on one workstation is a real ops cost. *Recommendation: lift the
    classifier, keep the category taxonomy, skip the proxy — unless the semantic cache earns its place
    on its own.* Related: **two routers in series is a debugging hazard** — decide one owner for the
    dispatch decision. *Recommendation: LiteLLM owns dispatch.*
22. **Does the Planner need to be an agent?** RUBICON's SemBench result is a direct argument that a
    constrained, table-centric interface beats open-ended agentic pipelines on accuracy, latency **and**
    cost simultaneously. **Weigh it before making the Planner an LLM loop.**
23. **Fuse or decompose for the OCR extract step?** DocETL's evidence favours decomposition for accuracy;
    your cost objective favours fusion. **This is exactly what the M124 bake-off should settle
    empirically on the golden 50 — do not settle it by argument.**
24. **Does the semantic cache earn its place at all for OCR?** Pages are near-unique, so exact
    content-addressed caching plus prefix caching may capture essentially all available reuse. **Measure
    the hit rate on the pilot before building an admission policy.**
25. **Does the Prefect 3 approval pause (`pause_flow_run` / `suspend_flow_run` with `wait_for_input`)
    actually support the budget-approval pattern** — typed input, resumable after a process restart,
    visible in the UI? **A hard dependency of the Budget Governor, and UNVERIFIED. Verify before M1.**
    Fallback: a Prefect automation plus an external approval table, which is more code.
26. **Is there a 2025–2026 orchestration framework that already does λ-priced routing?** Worth 20 minutes
    before building M033.

**Hardware, capacity and tier design:**

27. **Does the NVLinked pair (L1) earn its complexity over two independent L0 workers?** Measure at M2.
    If L1 is only, say, 1.3× better on the golden set, the tier may be better spent as extra L0
    throughput — **and that answer would simplify residency planning considerably.**
28. **Two engines or one?** Lane separation buys cache isolation and simple priority at the cost of split
    KV capacity; with chunked prefill, one engine with priority scheduling might suffice. **One A/B run
    at the M3 pilot.**
29. **Is the standalone card the right home for the interactive lane?** It is the smaller resource but
    the latency-sensitive lane. Depends on whether the interactive model fits in 24 GB.
30. **Does the 128 GB RAM upgrade move ahead of the L2 tier in priority?** Two lenses say the upgrade is
    the precondition for cheap model switching, which is an **M2** concern, not an M5 one. **If M2's
    scheduler is spending 30 s per model switch, the upgrade is the cheapest possible optimisation and
    should be bought before any code is written.**
31. **Is 64 GB of *system* RAM, not VRAM, the binding constraint for the OCR job?** 1,000 documents of
    page images plus a KV cache plus Prefect, Postgres, Qdrant and Langfuse on 64 GB is tight, and the
    cost model should include host RAM as a resource.
32. **Where does L2 (llama.cpp MoE offload) change the plan space — is it a tier or a *mode*?** High
    latency, low cost, mostly relevant to deadline-relaxed night batches. And if it is much slower per
    token it may be dominated by C1-batch for anything non-sensitive, **in which case it is a
    *data-class* tier, not a performance tier, and should be labelled as such.**
33. **Does the Mixture-of-Agents workload conflict with the L1 NVLink pairing?** MoA wants three
    *different* models on three cards; the tier design wants two fused. A real architectural decision.
34. **Does the Budget Governor price electricity?** If not, local is systematically under-costed and
    every routing comparison with C1/C2 is biased. **A decision, not research.**

**Statistics, learning and calibration:**

35. **Is `p_accept` stable across document strata?** If not (near certain), one Capability Matrix row per
    task type is the wrong granularity and the matrix needs a difficulty dimension.
36. **Calibrate cascades per task type, or per (task type × source)?** Per-source is where quality
    actually varies in a document corpus, but it multiplies labelling cost by the number of sources.
    **Decide with pilot data.**
37. **Is a quality score cheap enough to be a bandit reward?** If scoring costs as much as the task, the
    bandit cannot afford exploration. Candidate: use *free* proxies (schema validity, second-engine
    agreement, self-consistency variance) as the reward and audit periodically.
38. **Does a prompt edit invalidate the bandit posterior in practice, or can a small edit be treated as
    the same arm?** The conservative assumption (new arm) may make the bandit useless at your volume.
    **Worth testing.**
39. **What discount factor γ for the Beta store?** Default γ ≈ 0.99 per update, or a changepoint rule
    keyed to model id. Revisit at M6.
40. **Does the DBVR pilot give full-coverage multi-tier data?** If not, the replay harness cannot do
    off-policy evaluation and M6 calibration is crippled. **Paying 2–3× on the pilot is a decision to
    make now, not later.**
41. **What fraction of tasks are genuinely deadline-bearing?** If under ~10%, the EDF machinery is
    ceremony and a priority queue suffices.
42. **Is the ≥2% control arm affordable?** At C1 prices for 20 of 1,000 pages, almost certainly yes.
    **Confirm, then make it non-negotiable.**
43. **Is the OCR workload actually reasoning-limited?** Almost every number in the test-time sweep comes
    from maths/coding benchmarks with clean verifiers and high reasoning content. **Honest expectation:
    test-time-compute scaling will buy much *less* than the papers suggest here, while verifier ordering
    and the free levers will buy much *more*. If so, the OCR DBVR run is the wrong first workload for
    exercising the *optimiser* and the right first workload for exercising the *plumbing* — consider a
    second, reasoning-heavy pilot task to actually test the Router.**
44. **Who judges the judge?** If gleaning and verification both use judges from the generator's family,
    the entire quality signal is correlated. **Budget for a small human-labelled set per task type — the
    only uncorrelated signal you will have.**
45. **What is the unit of the cost model?** **Cost per *completed, verified task*, not per request.** A
    cheaper model needing two verification rounds and an escalation is not cheaper. **Decide before M1;
    it changes which plans win.**

### C.2 Not found — searched for and not located

**Cause, stated once.** WebSearch was unavailable session-wide (200/200 already spent before the first
sweep). Retrieval ran through the arXiv Atom API, OpenAlex, Crossref, GitHub, vendor docs and the
bundled `claude-api` skill. arXiv rate-limits parallel requests aggressively (HTTP 429) and several
calls were wasted discovering this. Semantic Scholar returned 429 unauthenticated; DBLP was unreachable
or bot-blocked; outbound `curl` from the sandbox returns empty with exit 0 in some lenses and worked in
others. **"Not found" below therefore means "not located in a crippled session", never "does not
exist".** Method note for the next session, from three lenses independently: **one arXiv Atom API call
with `id_list=` verifies up to ~8 papers at low token cost, and one broad `OR` query with
`max_results=8` beats several narrow ones — but serialise the calls and do not mix a distinctive title
with a common word in an `OR` chain** (one lens's "Perseus" query returned ten astrophysics papers).

**A. Claimed gaps — mechanisms with no located AI-side implementation.** Each is a candidate
contribution *and* a candidate for the novelty-verification protocol. **None should be claimed as novel
on this evidence.**

1. **Hedged / tied requests across tiers** — nothing found that duplicates a step from local to cloud at
   p95 and takes the first *verified* answer (M118).
2. **Straggler duplication at the orchestration level** (MapReduce backup tasks for slow *tasks*, not
   slow tokens) (M117).
3. **TinyLFU-style admission control for a semantic cache** gated on both a frequency sketch *and* a
   verifier score (M114).
4. **Demotion / aging in an LLM escalation ladder** — plenty on routing and cascades, nothing that sends
   a task type back *down* after sustained success (M061).
5. **FFTW-style persisted "wisdom"** — a per-`(task type, objective)` plan cache built by timed
   bake-offs (M124).
6. **Bao-style bandit over plan-rewrite hint sets for LLM pipelines** — Bao itself located; no LLM-side
   analogue. Two lenses report this independently; MOAR's directive bandit is the closest, one level up
   (M055).
7. **Orchestration-level model-weight prefetching** driven by a known queue (M115).
8. **A physical-property / enforcer formalism for AI plans** (M007).
9. **Constraint-driven semantic optimisation of LLM pipelines** using declared integrity constraints
   (M013).
10. **A workload-driven "when to distil" physical-design advisor** (M062, M063).
11. **Privacy / data class as an optimiser constraint** — not found anywhere (M153).
12. **Multi-tier local GPU hardware as a plan-space dimension** — Kalypso is closest (memory-aware
    scheduling within one serving system); nothing else (M107).
13. **Mid-run re-planning on observed statistics** in a semantic-operator system — Carnot re-plans
    *interactively, with a human*, not statistics-driven. **Two queries is weak evidence; treat "this is
    a gap" as a hypothesis** (M050).
14. **Conservative / safe bandits applied to LLM routing** (M058).
15. **LLM plan selection framed as Multiple-Choice Knapsack with an exposed Lagrange multiplier** (M033).
16. **Verifier selection priced by Value of Information** — verifier choice in the literature is
    empirical and ablation-driven (M084).
17. **A published optimiser searching the *joint* plan space in the brief** (decomposition × tier ×
    sampling × verifier × batching × caching × prompt variant × decoding params) under a user-stated
    objective. The closest are DocETL (document pipelines, LLM-judge-validated rewrites), Adaptive-RAG
    (three-way routing) and the model-router literature (model choice only). **One lens states without
    hedging: "I looked for it and it is not there in the form you want."**
18. **Any principled cost model for LLM plan cost that *composes* through decomposition.** Everyone
    measures end-to-end; nobody composes. There is no Selinger-style formula.
19. **Any paper evaluating learned vs rule-based routing for a single user with a narrow task
    distribution.** None located, and one lens states it does not believe one exists. **State this as an
    open research gap and as a reason not to build a learned router at M1.**
20. **A clean published ablation showing hand-written rules ≥ learned routers.** Nearest located:
    RouterEval ("most routers have significant room for improvement") and RouteGuard (gate AUC and
    complementarity do not determine deployable gain). **Do not claim one exists.**
21. **Any work applying Selinger DP, a Cascades memo, DPhyp, IKKBZ or GEQO to LLM pipelines.** Absence of
    evidence, but consistent with the structural argument that the search problem is not the bottleneck.

**B. Numbers and curves that do not exist and must be generated locally.**

22. **Published cost–quality curves for Claude's `effort` levels** (or Gemini / Qwen3 thinking budgets).
    The parameter surface is first-party and current; the guidance is explicitly directional. **You must
    generate your own — and §B.3's arithmetic says the golden 50 resolves only ≳10-point differences, so
    run ~200 items per arm if you intend to act on the result.**
23. **Quantitative generation–verification gap results** — no paper measuring `c_verify / c_generate`
    across task families. **A gap in the literature, not just in the search, and exactly the number the
    Verifier Library wants. Log verify-tokens and generate-tokens per route from day one.**
24. **Empirical batch-API vs prompt-caching crossover.** The vendor states cache hits in a concurrent
    batch are best-effort and gives no crossover point. **Measure on the pilot 5%.**
25. **A citable 3090 inference throughput-vs-power-cap benchmark.** Not found.
26. **Realistic 3090-class speculative-decoding speedups.** No located source; the 1.5–2.5× figure is an
    estimate.
27. **Numbers for how much prompt compression costs in accuracy on document-extraction tasks
    specifically.** The compression papers evaluate on QA, summarisation and reasoning.
28. **The exact MSO constant in Plan Bouquets.** The papers are located; the numeric worst-case bound was
    not verified. **Do not quote a number for it.**
29. **The Anthropic image-token formula** (recalled as width×height/750). Not in the bundled reference.
    **Measure with `count_tokens` before trusting any per-page cost estimate.**
30. **Semantic-router latency figures** (the "~10 ms" class of claim). Not located. The qualitative point
    stands on arithmetic: an embedding call is milliseconds, an LLM planning call is seconds.
31. **FrugalGPT's own scorer overhead.** The 98% claim is verified; the abstract verifiably does **not**
    mention the cascade's own cost, and the paper body was unreachable. **Open.**
32. **HotSpot's actual counter thresholds** (order of thousands of invocations, recalled).
33. **Independent confirmation of any reported number in any sweep.** Every figure quoted (3.3×, 2.9×,
    10.8×, 4.57×, 3.4×, 32%, 27%, 55%, 4.8–6.3×, 5.4–10.7×, 14.7%, 62.6%, 98.6%, 3×–19×, 6.7–39.4%,
    7.9×, 20–37%, 25–80%, 35×) comes from the paper's own abstract. **These are authors' self-reported
    numbers on their own benchmarks. SemBench exists precisely because such numbers were not comparable.
    Do not put any of them in a design document as established fact.**

**C. Tooling and status not verified.**

34. **vLLM priority scheduling** (`--scheduling-policy priority` plus a per-request `priority` field,
    recalled). **The sleep-mode docs page does not mention it, and it is load-bearing for M2. Verify
    first thing next session.**
35. **Current vLLM/SGLang 2026 feature status generally** — the compatibility-matrix docs URL 404'd.
    Everything asserted about vLLM defaults (V1 engine, prefix caching on, chunked prefill on, priority
    policy, sleep mode, n-gram speculation) is from knowledge to May 2026. **Cheap to close locally:
    `vllm --version`, `vllm serve --help | grep -E 'prefix|chunked|priority|speculative|sleep'`.**
36. **Whether LiteLLM Proxy passes through the Anthropic Message Batches API.** Not checked, and it
    materially affects the M047 recommendation. **Verify before designing around it — exactly the kind of
    silent gap that costs a rebuild.**
37. **Langfuse evaluators** — whether the built-in evaluator/score API suffices for the Verifier Library
    or is only a score *sink*. Unresolved.
38. **2026 status and maintenance of:** MABWiser, Vowpal Wabbit, pyribs/qdpy, river, pymoo, BoTorch,
    Optuna, OR-Tools, HiGHS, PuLP, GPTCache, LMCache, llama-swap, outlines, Instructor, promptfoo,
    inspect-ai, SetFit/BGE-M3. **MABWiser and pyribs are flagged as highest abandonment risk.**
39. **Licences for LiteLLM, Prefect, vLLM and Langfuse current releases** — asserted from memory, not read
    off the repos.
40. **Gateway/router status in 2026:** Not Diamond, Martian, OpenRouter auto, Portkey, TensorZero (known
    archived), Arch (katanemo), llm-d, NVIDIA Dynamo, AIBrix. **Not verified at all. Do not act on any
    recalled status.** One lens's stated prior: llm-d, Dynamo and AIBrix are Kubernetes-scale serving
    control planes and are **overkill and wrong-shaped for one workstation**; LiteLLM + vLLM + Prefect is
    the right weight class.
41. **Anthropic prices and model ids as of 2026-09-11** — the figures come from a vendor-maintained cache
    dated **2026-06-24**, nearly three months stale. **Re-verify before the Budget Governor's cost table
    is frozen.**

**D. Individual citations recalled but not located.** These are enumerated with their fields in §D,
flagged `located = no`. The ones a downstream verifier should prioritise, in order: **Adaptive-RAG,
Self-Route and Hybrid LLM** (the three the routing lens most wants checked); **Huang et al. "LLMs Cannot
Self-Correct Reasoning Yet"** (it is the justification for the signal-gate in M076); **DSPy** (the
framework unquestionably exists — GEPA ships a `dspy.GEPA` integration — it is the paper metadata that
is unconfirmed); **s1 / budget forcing** (if verified it belongs in M075 as the L0/L1 substitute for
`effort`); **ThalamusDB and QUEST** (the two academic systems named as baselines by located papers);
and **LOTUS's accuracy-guarantee details** (the part most directly relevant to the sampled audit).

**E. A correction to the brief's own citation set, worth recording.** Several titles in the brief are
the *system* name, not the *paper* title: Palimpzest's paper is "A Declarative System for Optimizing AI
Workloads"; ZenDB's is "Towards Accurate and Efficient Document Analytics with Large Language Models";
FlockMTL's is "Beyond Quacking: Deep Integration of Language Models and RAG into DuckDB". **If you cite
by paper title, the brief's titles are wrong.** Also: **AutoMix's first author is Aggarwal, not Madaan**;
the arXiv title is "Optimizing LLM Queries in Relational **Data Analytics** Workloads"; Trace's title is
"Trace is the Next AutoDiff…"; and Skeleton-of-Thought's current title drops the v1 subtitle. Venues
asserted in the brief for Palimpzest (CIDR 2025), DocETL (VLDB 2025), LOTUS, CAESURA (CIDR 2024),
Evaporate (VLDB 2024), UQE (NeurIPS 2024), SUQL (NAACL 2024) and LLMREL (SIGMOD 2025) are **unconfirmed
by arXiv metadata**, which carries no journal-ref for them — though the DocETL and Palimpzest repo pages
do state VLDB 2025 and CIDR 2025 respectively.

---

## D. Citation table

Deduplicated across all nine sweeps. `located` = **yes** if *at least one* lens retrieved the record
this session (arXiv Atom API, arXiv search UI, OpenAlex, Crossref, GitHub, a vendor docs page, or the
bundled first-party `claude-api` skill). Where lenses disagreed on located status, the note says so.
Fields are reproduced as the sweeps wrote them; nothing has been "fixed" from memory. `†` marks a venue
supplied from a lens's own knowledge rather than from the retrieved record — arXiv metadata carries no
venue, so every `†` is the weakest part of its row.

### D.1 Classical database optimisation

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C001 | Sellis | 1988 | Multiple-query optimization | ACM TODS | doi.org/10.1145/42201.42203 | yes |
| C002 | Harizopoulos, Shkapenyuk, Ailamaki | 2005 | QPipe: a simultaneously pipelined relational query engine | SIGMOD | doi.org/10.1145/1066157.1066201 | yes |
| C003 | Cao, Irani | 1997 | Cost-aware WWW proxy caching algorithms (GreedyDual-Size) | USENIX Symp. Internet Tech. & Systems | OpenAlex record | yes |
| C004 | Young | 2002 | On-line file caching / Landlord | Algorithmica | — | no |
| C005 | Chaudhuri, Narasayya | 1997 | An Efficient Cost-Driven Index Selection Tool for Microsoft SQL Server (AutoAdmin) | VLDB | OpenAlex record, no DOI | yes |
| C006 | Luo, Naughton, Ellmann, Watzke | 2004 | Toward a progress indicator for database queries | SIGMOD | doi.org/10.1145/1007568.1007658 | yes |
| C007 | Dutt, Haritsa | 2014 | Plan bouquets: query processing without selectivity estimation | SIGMOD | doi.org/10.1145/2588555.2588566 | yes |
| C008 | Dutt, Haritsa | 2016 | Plan Bouquets | ACM TODS | doi.org/10.1145/2901738 | yes |
| C009 | Avnur, Hellerstein | 2000 | Eddies: continuously adaptive query processing | SIGMOD | doi.org/10.1145/342009.335420 | yes |
| C010 | Kabra, DeWitt | 1998 | Efficient mid-query re-optimization of sub-optimal query execution plans | SIGMOD | doi.org/10.1145/276305.276315 | yes |
| C011 | Markl, Raman, Simmen, Lohman, Pirahesh | 2004 | Robust query processing through progressive optimization | SIGMOD | doi.org/10.1145/1007568.1007642 | yes |
| C012 | Stillger, Lohman, Markl, Kandil | 2001 | LEO — DB2's LEarning Optimizer | VLDB | OpenAlex record | yes |
| C013 | Marcus, Negi, Mao, Tatbul, Alizadeh, Kraska | 2021 | Bao: Making Learned Query Optimization Practical | SIGMOD | doi.org/10.1145/3448016.3452838 | yes (two lenses; a third tagged it UNVERIFIED as "in the user's notes") |
| C014 | Leis, Gubichev, Mirchev, Boncz, Kemper, Neumann | 2015 | How good are query optimizers, really? (Join Order Benchmark) | PVLDB | doi.org/10.14778/2850583.2850594 | yes (one lens located it; two others tagged it UNVERIFIED) |
| C015 | Hellerstein, Haas, Wang | 1997 | Online aggregation | SIGMOD | doi.org/10.1145/253260.253291 | yes |
| C016 | Cole, Graefe | 1994 | Optimization of dynamic query evaluation plans | SIGMOD | doi.org/10.1145/191839.191872 | yes |
| C017 | Doshi, Zhuang, Jain, Marcus, Huang, Altınbüken et al. | 2023 | Kepler: Robust Learning for Parametric Query Optimization | PACMMOD (SIGMOD) | doi.org/10.1145/3588963 | yes |
| C018 | Negi, Interlandi, Marcus, Alizadeh, Kraska, Friedman, Jindal | 2021 | Steering Query Optimizers: A Practical Take on Big Data Workloads | SIGMOD | doi.org/10.1145/3448016.3457568 | yes |
| C019 | Satriani, Veltri, Santoro, Rosato, Varriale, Papotti | 2025 | Logical and Physical Optimizations for SQL Query Execution over Large Language Models | PACMMOD | doi.org/10.1145/3725411 | yes |
| C020 | Babcock, Chaudhuri | 2005 | Towards a robust query optimizer: a principled and practical approach | SIGMOD | — | no |
| C021 | Chu, Halpern, Seshadri | 1999 | Least expected cost query optimization | PODS | — | no (the M053 arithmetic does not depend on it) |
| C022 | Ioannidis, Christodoulakis | 1991 | On the propagation of errors in the size of join results | SIGMOD | — | no (C014 carries the same argument and *is* located) |
| C023 | Börzsönyi, Kossmann, Stocker | 2001 | The Skyline Operator | ICDE | — | no (searched twice; the lens is confident it exists) |
| C024 | Chaudhuri, Narasayya, Ramamurthy | 2004 | Estimating progress of execution for SQL queries | SIGMOD | — | no (C006 located instead) |
| C025 | Haritsa et al. | 2010 | The Picasso database query optimizer visualizer | VLDB (demo) | — | no |

### D.2 Semantic operators, LLM query processing, declarative AI systems

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C026 | Chunwei Liu, Matthew Russo, Michael Cafarella, Lei Cao, Peter Baille Chen, Zui Chen, Michael Franklin, Tim Kraska, Samuel Madden, Gerardo Vitagliano | 2024 | A Declarative System for Optimizing AI Workloads (system: Palimpzest) | arXiv preprint; brief's "CIDR 2025" unconfirmed by arXiv | arxiv.org/abs/2405.14696 | yes |
| C027 | Liu, Russo, Cafarella, Cao, Chen P.B., Chen Z., Franklin, Kraska, Madden, Shahout, Vitagliano | 2025 | Palimpzest: Optimizing AI-Powered Analytics with Declarative Query Processing | CIDR 2025 (stated on the repo page) | github.com/mitdbg/palimpzest | yes (title/authors/venue read off the repo page; paper not read) |
| C028 | Matthew Russo, Chunwei Liu, Sivaprasad Sudhir, Gerardo Vitagliano, Michael Cafarella, Tim Kraska, Samuel Madden | 2025/2026 | Abacus: A Cost-Based Optimizer for Semantic Operator Systems | **VLDB 2026** (stated on arXiv); also PVLDB doi 10.14778/3796195.3796215 | arxiv.org/abs/2505.14661 | yes |
| C029 | Liana Patel, Siddharth Jha, Melissa Pan, Harshit Gupta, Parth Asawa, Carlos Guestrin, Matei Zaharia | 2024 | Semantic Operators: A Declarative Model for Rich, AI-based Data Processing (system: LOTUS) | arXiv preprint (2407.11418) | arxiv.org/abs/2407.11418 | yes (three lenses; one tagged it UNVERIFIED) |
| C030 | Shreya Shankar, Tristan Chambers, Tarak Shah, Aditya G. Parameswaran, Eugene Wu | 2024/2025 | DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing | arXiv 2410.12189; VLDB 2025 (stated on the repo page) | arxiv.org/abs/2410.12189 | yes |
| C031 | Lindsey Linxi Wei, Shreya Shankar, Sepanta Zeighami, Yeounoh Chung, Fatma Ozcan, Aditya G. Parameswaran | 2025/2026 | Multi-Objective Agentic Rewrites for Unstructured Data Processing (MOAR) | arXiv 2512.02289; VLDB 2026 (repo page) | arxiv.org/abs/2512.02289 | yes |
| C032 | Jiale Lao, Andreas Zimmerer, Olga Ovcharenko, Tianji Cong, Matthew Russo, Gerardo Vitagliano, Michael Cochez, Fatma Özcan, Gautam Gupta, Thibaud Hottelier, H. V. Jagadish, Kris Kissel, Sebastian Schelter, Andreas Kipf, Immanuel Trummer | 2025/2026 | SemBench: A Benchmark for Semantic Query Processing Engines | **VLDB 2026** (stated on arXiv); PVLDB doi 10.14778/3811243.3811249 | arxiv.org/abs/2511.01716 | yes |
| C033 | Fuheng Zhao, Pawel Liskowski, Zihan Li, Benjamin Han, Puxuan Yu, Varich Boonsanong, Dimitris Tsirogiannis, Anupam Datta | 2026 | Larch: Learned Query Optimization for Semantic Predicates | arXiv preprint | arxiv.org/abs/2606.07923 | yes |
| C034 | Wenkai Dong, Yifan Wang | 2026 | From Interpretation to Compilation: A Compilation-Based Execution Engine for Semantic Operator Systems (SemBaker) | arXiv preprint | arxiv.org/abs/2608.06677 | yes |
| C035 | Wenkai Dong, Yifan Wang | 2026 | From Interpretation to Compilation: Compilation-Based Execution of Semantic Operators [Vision] | arXiv preprint | arxiv.org/abs/2607.13407 | yes |
| C036 | Wenkai Dong, Ruyu Li, Sairam Gurajada, Yifan Wang | 2026 | Bridge the Last-Mile Gap to Semantic Analytics: Compiling Natural-Language Queries into Semantic Operator Pipelines (NL2Pipe) | arXiv preprint | arxiv.org/abs/2606.04641 | yes |
| C037 | Fabian Wenz, Felix Treutwein, Çagatay Demiralp, Michael Stonebraker | 2026 | RUBICON: Agentic AI for Messy Enterprise Data | arXiv preprint | arxiv.org/abs/2604.21413 | yes |
| C038 | Matthew Russo, Yash Agarwal, Tianyu Li, Zhuohan Gu, Michael Cafarella, Omar Khattab, Tim Kraska, Samuel Madden | 2026 | Carnot: Interpretable, Interactive, and Optimized Execution of Deep Research Queries | arXiv preprint | arxiv.org/abs/2608.09532 | yes |
| C039 | Hojae Son, Md Ashraful Islam, Huy Gia Cao, Hui Guan, Marco Serafini | 2026 | Kalypso: Relational LLM Serving | arXiv preprint | arxiv.org/abs/2607.23815 | yes |
| C040 | Sunny Yasser, Anas Dorbani, Amine Mhedhbi | 2026 | Factorized and Vectorized Execution: Optimizing Analytical and Semantic Queries over Relations (FFX) | arXiv preprint | arxiv.org/abs/2609.09002 | yes |
| C041 | Chunwei Liu, Gerardo Vitagliano, Brandon Rose, Matt Prinz, David Andrew Samson, Michael Cafarella | 2025 | PalimpChat: Declarative and Interactive AI analytics | arXiv preprint | arxiv.org/abs/2502.03368 | yes |
| C042 | Yiming Lin, Madelon Hulsebos, Ruiying Ma, Shreya Shankar, Sepanta Zeigham, Aditya G. Parameswaran, Eugene Wu | 2024 | Towards Accurate and Efficient Document Analytics with Large Language Models (system: ZenDB) | arXiv preprint | arxiv.org/abs/2405.04674 | yes |
| C043 | Matthias Urban, Carsten Binnig | 2023 | CAESURA: Language Models as Multi-Modal Query Planners | arXiv preprint; brief's "CIDR 2024" unconfirmed | arxiv.org/abs/2308.03424 | yes |
| C044 | Simran Arora, Brandon Yang, Sabri Eyuboglu, Avanika Narayan, Andrew Hojel, Immanuel Trummer, Christopher Ré | 2023 | Language Models Enable Simple Systems for Generating Structured Views of Heterogeneous Data Lakes (Evaporate) | arXiv preprint; brief's "VLDB 2024" unconfirmed | arxiv.org/abs/2304.09433 | yes |
| C045 | Hanjun Dai, Bethany Yixin Wang, Xingchen Wan, Bo Dai, Sherry Yang, Azade Nova, Pengcheng Yin, Phitchaya Mangpo Phothilimthana, Charles Sutton, Dale Schuurmans | 2024 | UQE: A Query Engine for Unstructured Databases | arXiv preprint; brief's "NeurIPS 2024" unconfirmed | arxiv.org/abs/2407.09522 | yes |
| C046 | Anas Dorbani, Sunny Yasser, Jimmy Lin, Amine Mhedhbi | 2025 | Beyond Quacking: Deep Integration of Language Models and RAG into DuckDB (system: FlockMTL) | arXiv preprint | arxiv.org/abs/2504.01157 | yes |
| C047 | Shicheng Liu, Jialiang Xu, Wesley Tjangnaka, Sina J. Semnani, Chen Jie Yu, Monica S. Lam | 2023 | SUQL: Conversational Search over Structured and Unstructured Data with Large Language Models | arXiv preprint; brief's "NAACL 2024" unconfirmed | arxiv.org/abs/2311.09818 | yes |
| C048 | Donna Pham | 2026 | Indexing Long Documents for LLM-Based Analysis | **VLDB 2026 PhD Workshop** (stated on arXiv) | arxiv.org/abs/2608.21237 | yes |
| C049 | Eric Anderson, Jonathan Fritz, Austin Lee, Bohou Li, Mark Lindblad, Henry Lindeman, Alex Meyer, Parth Parmar et al. | 2024 | The Design of an LLM-powered Unstructured Analytics System (Aryn) | arXiv preprint | doi.org/10.48550/arxiv.2409.00847 | yes |
| C050 | Shu Liu, Asim Biswal, Amog Kamsetty, Audrey Cheng, Luis Gaspar Schroeder, Liana Patel, Shiyi Cao, Xiangxi Mo, Ion Stoica, Joseph E. Gonzalez, Matei Zaharia | 2024 | Optimizing LLM Queries in Relational Data Analytics Workloads | arXiv preprint (v2 2025-04-09); brief's "SIGMOD 2025" unconfirmed | arxiv.org/abs/2403.05821 | yes |
| C051 | Shankar, Chopra, Hasan, Lee, Hartmann, Hellerstein, Parameswaran, Wu | 2025 | DocWrangler (Best Paper Honorable Mention) | UIST 2025 (stated on the repo page) | github.com/ucbepic/docetl | yes |
| C052 | Jo, Trummer (UNVERIFIED) | 2024 | ThalamusDB | SIGMOD 2024 (UNVERIFIED) | — | no (not on arXiv; corroborated only by SemBench evaluating it by name) |
| C053 | unknown | unknown | QUEST — named as a Larch baseline; no citation obtained | unknown | — | no |
| C054 | UNVERIFIED (recalled: Glenn et al.) | 2024 | BlendSQL | ACL Findings 2024 (UNVERIFIED) | — | no |
| C055 | UNVERIFIED (recalled: Saeed, De Cao, Papotti) | 2024 | Galois / Querying Large Language Models with SQL | EDBT 2024 (UNVERIFIED) | — | no |
| C056 | UNVERIFIED (recalled: Urban, Binnig) | 2024 | ELEET | VLDB 2024 (UNVERIFIED) | — | no |
| C057 | UNVERIFIED (recalled: Kayali et al.) | 2024 | CHORUS | VLDB 2024 (UNVERIFIED) | — | no |
| C058 | Aryn (vendor) | — | Aryn Sycamore | product | — | no |
| C059 | Databricks (vendor) | — | `ai_query` | product | — | no |
| C060 | Snowflake (vendor) | — | Cortex AI SQL functions (`AI_COMPLETE` / `AI_FILTER` / `AI_AGG`) | product | — | no |
| C061 | Kang et al. (UNVERIFIED) | ~2020 | SUPG — proxy-model cascades with precision/recall targets | UNVERIFIED; referenced by name inside C083's abstract | — | no |

### D.3 Routing, cascades and model selection

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C062 | Lingjiao Chen, Matei Zaharia, James Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv preprint (venue unconfirmed) | arxiv.org/abs/2305.05176 | yes (four lenses located it; two others tagged it UNVERIFIED) |
| C063 | Pranjal Aggarwal, Aman Madaan, Ankit Anand, Srividya Pranavi Potharaju, Swaroop Mishra, Pei Zhou, Aditya Gupta, Dheeraj Rajagopal, Karthik Kappaganthu, Yiming Yang, Shyam Upadhyay, Manaal Faruqui, Mausam | 2023 | AutoMix: Automatically Mixing Language Models | arXiv (NeurIPS 2024 UNVERIFIED) | arxiv.org/abs/2310.12963 | yes — **note: first author is Aggarwal, not Madaan as the brief states** |
| C064 | Isaac Ong, Amjad Almahairi, Vincent Wu, Wei-Lin Chiang, Tianhao Wu, Joseph E. Gonzalez, M Waleed Kadous, Ion Stoica | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv (ICLR 2025 UNVERIFIED) | arxiv.org/abs/2406.18665 | yes (five lenses; two others could not locate it) |
| C065 | Qitian Jason Hu, Jacob Bieker, Xiuyu Li, Nan Jiang, Benjamin Keigwin, Gaurav Ranganath, Kurt Keutzer, Shriyash Kaustubh Upadhyay | 2024 | RouterBench: A Benchmark for Multi-LLM Routing System (405k precomputed inference outcomes) | arXiv preprint | arxiv.org/abs/2403.12031 | yes (two lenses; one could not) |
| C066 | Zhehao Huang, Baijiong Lin, Jingyuan Zhang, Jingying Wang, Yuhang Liu, Ning Lu, Tao Li, Xiaolin Huang | 2025 | VL-RouterBench: A Benchmark for Vision-Language Model Routing (30,540 samples × 17 models) | arXiv preprint | arxiv.org/abs/2512.23562 | yes |
| C067 | Zhongzhan Huang, Guoming Ling, Yupei Lin, Yandong Chen, Shanshan Zhong, Hefeng Wu, Liang Lin | 2025 | RouterEval: A Comprehensive Benchmark for Routing LLMs (200M+ performance records, 8,500+ LLMs) | arXiv preprint | arxiv.org/abs/2503.10657 | yes |
| C068 | Anchen Sun, Kaiqi Yang | 2026 | RouteGuard: Certifying Routing Gain in LLM Multi-Agent Systems When Complementarity Is Not Enough | arXiv preprint | arxiv.org/abs/2608.07583 | yes |
| C069 | Co Tran, Salman Paracha, Adil Hafeez, Shuguang Chen | 2025 | Arch-Router: Aligning LLM Routing with Human Preferences | arXiv preprint | arxiv.org/abs/2506.16655 | yes |
| C070 | Yasmin Moslem, John D. Kelleher | 2026 | Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey | arXiv preprint | arxiv.org/abs/2603.04445 | yes — **the recommended entry point; supersedes the brief's 2025 survey** |
| C071 | Adarsh Prasad Behera, Jaya Prakash Champati, Roberto Morabito, Sasu Tarkoma, James Gross | 2025 | Towards Efficient Multi-LLM Inference: Characterization and Analysis of LLM Routing and Hierarchical Techniques | arXiv preprint | arxiv.org/abs/2506.06579 | yes |
| C072 | Yifei Li, Zihui Gao, Laks V. S. Lakshmanan | 2026 | WISERouter: LLM Routing with Workload Budget Constraint (constrained contextual bandit, O(√T) regret) | arXiv preprint | arxiv.org/abs/2607.23765 | yes |
| C073 | Kaiyu Huang, Xingyu Wang, Mingze Kong, Zhubo Shi, Yuqian Hou, Hong Xu, Zhongxiang Dai, Minchen Yu, Qingjiang Shi | 2026 | UniScale: Adaptive Unified Inference Scaling (LinUCB over model × sample count) | arXiv preprint | arxiv.org/abs/2605.30898 | yes — **the closest published work to the whole ask** |
| C074 | Zhenghua Bao, Fengya Tian, Chris Zhang, Zhenjun Chen, Xile Ma, Yi Shi | 2026 | OrcaRouter: Production-Oriented LLM Router (hybrid offline/online LinUCB) | arXiv preprint | arxiv.org/abs/2605.30736 | yes |
| C075 | Ritik Raj, Souvik Kundu, Sarbartha Banerjee, Dheemanth Joshi, Ishita Vohra, Tushar Krishna | 2026 | TRACE-ROUTER: Task-Consistent and Adaptive Online Routing for Agentic AI | arXiv preprint | arxiv.org/abs/2607.22465 | yes |
| C076 | Ajay Narayanan Sridhar, Ronak Singh, Mehrdad Mahdavi, Vijaykrishnan Narayanan | 2026 | Correlation-Aware Contextual Bandits with Surrogate Rewards for LLM Routing | arXiv preprint | arxiv.org/abs/2607.09015 | yes |
| C077 | Jiahao Zeng, Ming Tang, Ningning Ding | 2026 | Learning to Route LLMs from Implicit Cost-Performance Preferences via Meta-Learning | arXiv preprint | arxiv.org/abs/2606.06178 | yes |
| C078 | Wang Wei, Soumyabrata Pal, Koyel Mukherjee, Franck Dernoncourt, Ryan A. Rossi, Branislav Kveton, Hoda Eldardiry | 2026 | Online Learning with LLM Experts from Limited Feedback | arXiv preprint | arxiv.org/abs/2609.05820 | yes |
| C079 | Yingfeng Luo, Hongyu Liu, Dingyang Lin, Kaiyan Chang, Chenglong Wang, Bei Li, Quan Du, Tong Xiao, Jingbo Zhu | 2026 | RouteLMT: Learned Sample Routing for Hybrid LLM Translation Deployment | arXiv preprint | arxiv.org/abs/2604.22520 | yes |
| C080 | Yasaman Abedini, Abbas Heydarnoori | 2025 | Hybrid LLM Routing for Efficient App Feedback Classification | arXiv preprint | arxiv.org/abs/2507.08250 | yes — **NOT the Ding et al. paper; do not conflate** |
| C081 | Ding, Mallick, Wang, Sim, Mukherjee, Ruhle (full list uncertain in two lenses; one lens gives Dujian Ding, Ankur Mallick, Chi Wang, Robert Sim, Subhabrata Mukherjee, Victor Rühle, Laks V.S. Lakshmanan, Ahmed Hassan Awadallah) | 2024 | Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing | arXiv (ICLR 2024) | doi.org/10.48550/arxiv.2404.14618 | yes — **located by one lens via OpenAlex; two other lenses could not locate it and tag it UNVERIFIED** |
| C082 | Gupta, Narasimhan, Jitkrittum, Rawat, Menon, Kumar | 2024 | Language Model Cascades: Token-level uncertainty and beyond | arXiv | doi.org/10.48550/arxiv.2404.10136 | yes |
| C083 | Paweł Liskowski, Kyle Schmaus | 2026 | Streaming Model Cascades for Semantic SQL (SUPG-IT, two thresholds, streaming parallel workers) | arXiv preprint | arxiv.org/abs/2604.00660 | yes |
| C084 | Varun Kotte | 2026 | UCCI: Calibrated Uncertainty for Cost-Optimal LLM Cascade Routing | arXiv preprint | arxiv.org/abs/2605.18796 | yes |
| C085 | Heming Fu, Shan Lin, Qianqian Xie, Guojun Xiong | 2026 | Not All Tokens Are Equal: Inflation-Aware Routing for Agentic LLM Systems | arXiv preprint | arxiv.org/abs/2608.13571 | yes |
| C086 | Shanyv Liu, Xuyang Yuan, Tao Chen, Zijun Zhan, Zhu Han, Danyang Zheng, Weishan Zhang, Shaohua Cao | 2026 | CASTER: Breaking the Cost-Performance Barrier in Multi-Agent Orchestration via Context-Aware Strategy for Task Efficient Routing | arXiv preprint | arxiv.org/abs/2601.19793 | yes |
| C087 | vLLM project contributors | 2026 | vllm-project/semantic-router — v0.3 "Themis: From Signals to Stateful Production Routing", released 2026-06-05; Apache-2.0; 5.7k stars, 933 forks; ONNX/candle/OpenVINO/NLP bindings, semantic cache, tool selection, dashboard | GitHub | github.com/vllm-project/semantic-router | yes (two lenses) |
| C088 | BerriAI / LiteLLM contributors | 2026 | LiteLLM Router documentation — strategies (`simple-shuffle`, `least-busy`, `latency-based-routing`, `usage-based-routing`, `rate-limit-aware` / `-v2`, `cost-based-routing`, `custom`), ordered fallbacks, cooldowns (3 fails/min → 1 min; a second lens read 3/min → 5 s), retries with backoff, weighted failover, session affinity (`deployment_affinity_ttl_seconds`), tag routing, budget routing, traffic mirroring, `enable_pre_call_checks` (context-window and EU-region filtering) | official docs | docs.litellm.ai/docs/routing | yes (two lenses) |
| C089 | — | 2026 | RouterArena (routing leaderboard) | UNVERIFIED | — | no — attested only inside C074's abstract |
| C090 | Murong Yue et al. (uncertain) | 2023 | Large Language Model Cascades with Mixture of Thought Representations for Cost-efficient Reasoning | ICLR 2024 (UNVERIFIED) | arXiv:2310.03094 (UNVERIFIED) | no |
| C091 | Marija Šakota, Maxime Peyrard, Robert West (uncertain) | 2023/2024 | Fly-Swat or Cannon? Cost-Effective Language Model Choice via Meta-Modeling | WSDM 2024 (UNVERIFIED) | arXiv:2308.06077 (UNVERIFIED) | no |
| C092 | uncertain | 2024 | Online Cascade Learning for Efficient Inference over Streams | ICML 2024 (UNVERIFIED) | — | no |
| C093 | uncertain | 2024 | Cascade-Aware Training of Language Models | UNVERIFIED | — | no |
| C094 | Keming Lu et al. (uncertain) | 2023 | Routing to the Expert: Efficient Reward-guided Ensemble of Large Language Models (Zooter) | NAACL 2024 (UNVERIFIED) | arXiv:2311.08692 (UNVERIFIED) | no |
| C095 | Varangot-Reille et al. (uncertain) | 2025 | Doing More with Less: A Survey on Routing Strategies for Resource Optimisation in LLM-based Systems | UNVERIFIED | — | no — superseded for this project by C070 |
| C096 | various, uncertain | 2024–2026 | MetaLLM, C2MAB-V, GraphRouter, RouterDC, MixLLM, OmniRouter, Prompt-to-Leaderboard | UNVERIFIED | — | no — **one lens assesses the marginal value of each to this project as close to zero** |
| C097 | various vendors | 2026 | Gateway/router status: Not Diamond, Martian, OpenRouter auto, Portkey, TensorZero, Arch (katanemo), llm-d, NVIDIA Dynamo, AIBrix | product status | — | no — **NOT CHECKED; do not act on recalled status** |

### D.4 Test-time compute, verification, judging, factuality

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C098 | Charlie Snell, Jaehoon Lee, Kelvin Xu, Aviral Kumar | 2024 | Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters | arXiv (ICLR 2025†) | arxiv.org/abs/2408.03314 | yes (three lenses; one tagged it UNVERIFIED) |
| C099 | Yangzhen Wu, Zhiqing Sun, Shanda Li et al. | 2024 | Inference Scaling Laws: An Empirical Analysis of Compute-Optimal Inference for Problem-Solving with Language Models | arXiv (ICML 2025†) | arxiv.org/abs/2408.00724 | yes |
| C100 | Bradley Brown, Jordan Juravsky, Ryan Ehrlich, Ronald Clark, Quoc V. Le, Christopher Ré, Azalia Mirhoseini | 2024 | Large Language Monkeys: Scaling Inference Compute with Repeated Sampling | arXiv preprint | arxiv.org/abs/2407.21787 | yes |
| C101 | Rylan Schaeffer, Joshua Kazdan, John Hughes, Jordan Juravsky, Sara Price, Aengus Lynch, Erik Jones, Robert Kirk, Azalia Mirhoseini, Sanmi Koyejo | 2025 | How Do Large Language Monkeys Get Their Power (Laws)? | arXiv preprint | arxiv.org/abs/2502.17578 | yes |
| C102 | Xuezhi Wang, Jason Wei, Dale Schuurmans et al. | 2022 | Self-Consistency Improves Chain of Thought Reasoning in Language Models | arXiv (ICLR 2023†) | arxiv.org/abs/2203.11171 | yes |
| C103 | Pranjal Aggarwal, Aman Madaan, Yiming Yang, Mausam | 2023 | Let's Sample Step by Step: Adaptive-Consistency for Efficient Reasoning and Coding with LLMs | EMNLP 2023 | arxiv.org/abs/2305.11860 · doi.org/10.18653/v1/2023.emnlp-main.761 | yes (two lenses) |
| C104 | Eric Zhao, Pranjal Awasthi, Sreenivas Gollapudi | 2025 | Sample, Scrutinize and Scale: Effective Inference-Time Search by Scaling Verification | arXiv preprint | arxiv.org/abs/2502.01839 | yes |
| C105 | Xingyu Chen, Jiahao Xu, Tian Liang et al. | 2024 | Do NOT Think That Much for 2+3=? On the Overthinking of o1-Like LLMs | arXiv preprint | arxiv.org/abs/2412.21187 | yes |
| C106 | Pranjal Aggarwal, Sean Welleck | 2025 | L1: Controlling How Long A Reasoning Model Thinks With Reinforcement Learning | arXiv preprint | arxiv.org/abs/2503.04697 | yes |
| C107 | Bairu Hou, Yang Zhang, Jiabao Ji et al. | 2025 | ThinkPrune: Pruning Long Chain-of-Thought of LLMs via Reinforcement Learning | arXiv preprint | arxiv.org/abs/2504.01296 | yes |
| C108 | Max Peeperkorn, Tom Kouwenhoven, Dan Brown et al. | 2024 | Is Temperature the Creativity Parameter of Large Language Models? | arXiv (ICCC 2024†) | arxiv.org/abs/2405.00492 | yes |
| C109 | Minh Nhat Nguyen, Andrew Baker, Clement Neo et al. | 2024 | Turning Up the Heat: Min-p Sampling for Creative and Coherent LLM Outputs | arXiv (ICLR 2025†) | arxiv.org/abs/2407.01082 | yes |
| C110 | Lianmin Zheng, Wei-Lin Chiang, Ying Sheng et al. | 2023 | Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena | arXiv (NeurIPS 2023 D&B†) | arxiv.org/abs/2306.05685 | yes (one lens; two others tagged it UNVERIFIED) |
| C111 | Shehzaad Dhuliawala, Mojtaba Komeili, Jing Xu et al. | 2023 | Chain-of-Verification Reduces Hallucination in Large Language Models | arXiv (ACL Findings 2024†) | arxiv.org/abs/2309.11495 | yes |
| C112 | Junlin Wang, Jue Wang, Ben Athiwaratkun et al. | 2024 | Mixture-of-Agents Enhances Large Language Model Capabilities | arXiv (ICLR 2025†) | arxiv.org/abs/2406.04692 | yes |
| C113 | Aman Madaan, Niket Tandon, Prakhar Gupta et al. | 2023 | Self-Refine: Iterative Refinement with Self-Feedback | arXiv (NeurIPS 2023†) | arxiv.org/abs/2303.17651 | yes |
| C114 | Hunter Lightman, Vineet Kosaraju, Yura Burda et al. | 2023 | Let's Verify Step by Step | arXiv (ICLR 2024†) | arxiv.org/abs/2305.20050 | yes |
| C115 | Sebastian Farquhar, Jannik Kossen, Lorenz Kuhn, Yarin Gal | 2024 | Detecting hallucinations in large language models using semantic entropy | **Nature 630, 625–630** | doi.org/10.1038/s41586-024-07421-0 | yes (via Crossref) |
| C116 | De Sabbata et al. | 2024 | Rational Metareasoning for Large Language Models (20–37% token reduction at preserved performance) | arXiv preprint | arxiv.org/abs/2410.05563 | yes |
| C117 | Li et al. | 2026 | OCR-MetaReasoning Benchmark: Evaluating the Meta-Reasoning Ability of MLLMs in Text-Rich Image Understanding (1,500 samples) | arXiv preprint | arxiv.org/abs/2608.30678 | yes — **a possible external eval set for M3** |
| C118 | Onysk et al. | 2025 | Metareasoning constraints couple narratives, affect and cognition | arXiv preprint | arxiv.org/abs/2502.09487 | yes — cognitive science, **not relevant to this lens** |
| C119 | Noah Shinn, Federico Cassano et al. (recalled) | 2023 | Reflexion: Language Agents with Verbal Reinforcement Learning | NeurIPS 2023 (UNVERIFIED) | arXiv:2303.11366 (UNVERIFIED) | no (HTTP 429) |
| C120 | Karl Cobbe, Vineet Kosaraju et al. (recalled) | 2021 | Training Verifiers to Solve Math Word Problems | arXiv | arXiv:2110.14168 (UNVERIFIED) | no (HTTP 429) |
| C121 | Niklas Muennighoff et al. (recalled) | 2025 | s1: Simple test-time scaling (budget forcing) | arXiv | arXiv:2501.19393 (UNVERIFIED) | no (HTTP 429) |
| C122 | authors unknown | 2025 | Can 1B LLM Surpass 405B LLM? Rethinking Compute-Optimal Test-Time Scaling | arXiv | arXiv:2502.06703 (UNVERIFIED) | no (HTTP 429) |
| C123 | Peiyi Wang et al. (recalled) | 2023 | Large Language Models are not Fair Evaluators (position-bias calibration by order swapping) | ACL 2024 (UNVERIFIED) | arXiv:2305.17926 (UNVERIFIED) | no (HTTP 429) |
| C124 | Lunjun Zhang et al. (recalled) | 2024 | Generative Verifiers: Reward Modeling as Next-Token Prediction | arXiv | arXiv:2408.15240 (UNVERIFIED) | no (HTTP 429) |
| C125 | Jie Huang et al. (recalled) | 2024 | Large Language Models Cannot Self-Correct Reasoning Yet | ICLR 2024 (UNVERIFIED) | — | no — **the justification for M076's signal gate; worth one verified search** |
| C126 | recalled | 2025 | Optimizing Test-Time Compute via Meta Reinforcement Learning | arXiv | arXiv:2503.07572 (UNVERIFIED) | no (HTTP 429) |
| C127 | recalled | 2025 | Stop Overthinking: A Survey on Efficient Reasoning for LLMs | arXiv | arXiv:2503.16419 (UNVERIFIED) | no (HTTP 429) |
| C128 | Geng, Cai, Wang, Koeppl, Nakov et al. | 2024 | A Survey of Confidence Estimation and Calibration in Large Language Models | NAACL | doi.org/10.18653/v1/2024.naacl-long.366 | yes |

### D.5 LLM serving systems

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C129 | Woosuk Kwon, Zhuohan Li, Siyuan Zhuang, Ying Sheng, Lianmin Zheng, Cody Hao Yu, Joseph E. Gonzalez, Hao Zhang, Ion Stoica | 2023 | Efficient Memory Management for Large Language Model Serving with PagedAttention (vLLM) | SOSP 2023 | arxiv.org/abs/2309.06180 · doi.org/10.1145/3600006.3613165 | yes (two lenses; two others tagged it UNVERIFIED) |
| C130 | Lianmin Zheng, Liangsheng Yin, Zhiqiang Xie, Chuyue Sun, Jeff Huang, Cody Hao Yu, Shiyi Cao, Christos Kozyrakis, Ion Stoica, Joseph E. Gonzalez, Clark Barrett, Ying Sheng | 2023/2024 | SGLang: Efficient Execution of Structured Language Model Programs (RadixAttention) | arXiv; NeurIPS 2024† | arxiv.org/abs/2312.07104 | yes (one lens; two others tagged it UNVERIFIED) |
| C131 | Agrawal, Kedia, Panwar, Mohan, Kwatra, Gulavani, Tumanov, Ramjee | 2024 | Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve (chunked prefill) | arXiv (OSDI 2024†) | arxiv.org/abs/2403.02310 | yes |
| C132 | Agrawal, Kedia, Mohan, Panwar, Kwatra, Gulavani, Ramjee, Tumanov | 2024 | Vidur: A Large-Scale Simulation Framework For LLM Inference (9% latency error; 1 CPU-hour vs an estimated 42,000 GPU-hours) | arXiv (MLSys 2024†) | arxiv.org/abs/2405.05465 | yes |
| C133 | Fu, Zhu, Su, Qiao, Stoica, Zhang | 2024 | Efficient LLM Scheduling by Learning to Rank (2.8× lower latency, 6.5× throughput) | arXiv (NeurIPS 2024†) | arxiv.org/abs/2408.15792 | yes (two lenses) |
| C134 | Qiu et al. | 2024 | Efficient Interactive LLM Serving with Proxy Model-based Sequence Length Prediction (30.5–39.6% JCT reduction) | AIOps'24 | arxiv.org/abs/2404.08509 | yes |
| C135 | Shahout et al. | 2024 | Fast Inference for Augmented Large Language Models (LAMPS; ranks on memory-over-time, not length) | arXiv preprint | arxiv.org/abs/2410.18248 | yes |
| C136 | Zheng et al. | 2026 | Scheduling LLM Inference with Uncertainty-Aware Output Length Predictions ("Tail Inflated Expectation"; 2.31× per-token latency) | ICML 2026 | arxiv.org/abs/2604.00499 | yes |
| C137 | Zangwei Zheng, Xiaozhe Ren, Fuzhao Xue, Yang Luo, Xin Jiang, Yang You | 2023 | Response Length Perception and Sequence Scheduling: An LLM-Empowered LLM Inference Pipeline | arXiv (NeurIPS 2023) | arxiv.org/abs/2305.13144 | yes |
| C138 | Gregory Dexter, Shao Tang, Ata Fatahi Baarzi, Qingquan Song, Tejas Dharamsi, Aman Gupta | 2025 | LLM Query Scheduling with Prefix Reuse and Latency Constraints | arXiv preprint | arxiv.org/abs/2502.04677 | yes |
| C139 | Ruoyu Qin, Zheming Li, Weiran He, Mingxing Zhang, Yongwei Wu, Weimin Zheng, Xinran Xu | 2024 | Mooncake: A KVCache-centric Disaggregated Architecture for LLM Serving | arXiv (FAST 2025†) | arxiv.org/abs/2407.00079 | yes (two lenses) |
| C140 | Zhong, Liu, Chen, Hu, Zhu, Liu, Jin, Zhang | 2024 | DistServe: Disaggregating Prefill and Decoding for Goodput-optimized LLM Serving (7.4× more requests) | arXiv (OSDI 2024†) | arxiv.org/abs/2401.09670 | yes |
| C141 | Sun, Huang, Zhao, Xiao, Zhang, Li, Lin | 2024 | Llumnix: Dynamic Scheduling for Large Language Model Serving (live migration; 1.5× for high-priority requests) | arXiv (OSDI 2024†) | arxiv.org/abs/2406.03243 | yes |
| C142 | Stojkovic, Zhang, Goiri, Torrellas, Choukse | 2024 | DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency (53% energy saving from fleet re-provisioning) | arXiv (HPCA 2025†) | arxiv.org/abs/2408.00741 | yes |
| C143 | Li, Wei, Zhang, Zhang | 2025 | EAGLE-3: Scaling up Inference Acceleration via Training-Time Test (6.5× at batch 1; **1.38× at batch 64**) | arXiv preprint | arxiv.org/abs/2503.01840 | yes |
| C144 | Yaniv Leviathan, Matan Kalman, Yossi Matias | 2022/2023 | Fast Inference from Transformers via Speculative Decoding | ICML 2023 (Oral) | arxiv.org/abs/2211.17192 | yes (one lens; two others tagged it UNVERIFIED) |
| C145 | Yao, Li, Liu, Ray, Cheng, Zhang, Du, Lu, Jiang | 2024 | CacheBlend: Fast LLM Serving for RAG with Cached Knowledge Fusion (TTFT 2.2–3.3×, throughput 2.8–5×) | arXiv (EuroSys 2025†) | arxiv.org/abs/2405.16444 | yes |
| C146 | Lin, Han, Zhang, Yang, Yang, Chen, Qiu | 2024 | Parrot: Efficient Serving of LLM-based Applications with Semantic Variable | arXiv; **USENIX OSDI 2024** (stated on the record) | arxiv.org/abs/2405.19888 | yes (two lenses) |
| C147 | Tan, Jiang, Yang, Xu | 2024 | Teola: Towards End-to-End Optimization of LLM-based Applications (up to 2.09×) | arXiv preprint | arxiv.org/abs/2407.00326 | yes — **the brief calls it "Teola/Ayo"; the "Ayo" name is UNVERIFIED** |
| C148 | Luo, Shi, Cai, Zhang, Wong, Wang, Wang, Huang, Chen, Gonzalez, Stoica | 2025 | Autellix: An Efficient Serving Engine for LLM Agents as General Programs (4–15× program throughput) | arXiv preprint | arxiv.org/abs/2502.13965 | yes |
| C149 | Yu, Jeong, Kim, Kim, Chun (UNVERIFIED) | 2022 | Orca: A Distributed Serving System for Transformer-Based Generative Models (continuous batching) | OSDI 2022 | — | no (not on arXiv; weak evidence of absence) |
| C150 | Gim et al. (UNVERIFIED) | 2024 | Prompt Cache: Modular Attention Reuse for Low-Latency Inference | MLSys 2024 (UNVERIFIED) | — | no |
| C151 | LMCache Labs / contributors | 2024–26 | LMCache — KV cache offload and cross-instance reuse | open-source project | github.com/LMCache/LMCache (UNVERIFIED) | no |
| C152 | Patel et al. (UNVERIFIED) | 2024 | Splitwise: Efficient Generative LLM Inference Using Phase Splitting | ISCA 2024 (UNVERIFIED) | — | no |
| C153 | Wu et al. (UNVERIFIED) | 2023 | Fast Distributed Inference Serving for Large Language Models (FastServe, skip-join MLFQ) | arXiv | arXiv:2305.05920 (UNVERIFIED) | no |
| C154 | Cai et al. (UNVERIFIED) | 2024 | Medusa: Simple LLM Inference Acceleration Framework with Multiple Decoding Heads | ICML 2024 (UNVERIFIED) | — | no |
| C155 | Chen et al. (UNVERIFIED) | 2023 | Accelerating Large Language Model Decoding with Speculative Sampling | arXiv | — | no |
| C156 | Sheng et al. (UNVERIFIED) | 2024 | S-LoRA: Serving Thousands of Concurrent LoRA Adapters | MLSys 2024 (UNVERIFIED) | — | no |
| C157 | Chen et al. (UNVERIFIED) | 2024 | Punica: Multi-Tenant LoRA Serving | MLSys 2024 (UNVERIFIED) | — | no |
| C158 | Lin et al. (UNVERIFIED) | 2024 | AWQ: Activation-aware Weight Quantization for LLM Compression and Acceleration | MLSys 2024 (UNVERIFIED) | — | no |
| C159 | Frantar, Ashkboos, Hoefler, Alistarh (UNVERIFIED) | 2023 | GPTQ: Accurate Post-Training Quantization for Generative Pre-trained Transformers | ICLR 2023 (UNVERIFIED) | — | no |
| C160 | Chung, You, Fu, Oh, Chowdhury (UNVERIFIED) | 2023 | Zeus: Understanding and Optimizing GPU Energy Consumption of DNN Training | NSDI 2023 (UNVERIFIED) | — | no |
| C161 | Chung et al. (UNVERIFIED) | 2024 | Perseus: Reducing Energy Bloat in Large Model Training | SOSP 2024 (UNVERIFIED) | — | no (an earlier query returned only astrophysics papers about the Perseus cluster) |
| C162 | Shoeybi, Patwary, Puri, LeGresley, Casper, Catanzaro (UNVERIFIED) | 2019 | Megatron-LM: Training Multi-Billion Parameter Language Models Using Model Parallelism | arXiv | — | no |
| C163 | vLLM project | 2026 | vLLM Sleep Mode docs — levels 1/2, `--enable-sleep-mode`, `VLLM_SERVER_DEV_MODE=1`, endpoints `/sleep` `/wake_up` `/is_sleeping` `/collective_rpc`; **no wake-up latency numbers published; no mention of priority scheduling** | official docs | docs.vllm.ai/en/latest/features/sleep_mode.html | yes |
| C164 | Fu, Xue, Huang, Brabete, Ustiugov et al. | 2024 | ServerlessLLM: Low-Latency Serverless Inference for Large Language Models (fast multi-tier checkpoint loading) | arXiv (OSDI'24) | doi.org/10.48550/arxiv.2401.14351 | yes |

### D.6 Agent speculation, context compaction, agent safety

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C165 | Wenyue Hua, Mengting Wan, Shashank Vadrevu, Ryan Nadel, Yongfeng Zhang, Chi Wang | 2024 | Interactive Speculative Planning: Enhance Agent Efficiency through Co-design of System and User Interface | arXiv preprint | arxiv.org/abs/2410.00079 | yes |
| C166 | Yilin Guan, Qingfeng Lan, Sun Fei, Dujian Ding, Devang Acharya, Chi Wang, William Yang Wang, Wenyue Hua | 2025 | Dynamic Speculative Agent Planning (online RL trading latency against cost) | arXiv preprint | arxiv.org/abs/2509.01920 | yes |
| C167 | Haoyu Huang, Jinfa Huang, Zhongwei Wan, Xiawu Zheng, Rongrong Ji, Jiebo Luo | 2026 | SpecEyes: Accelerating Agentic Multimodal LLMs via Speculative Perception and Planning (1.1–3.35×) | arXiv preprint | arxiv.org/abs/2603.23483 | yes |
| C168 | Coleman Hooper, Minwoo Kang, Suhong Moon, Nicholas Lee, Eric Wen, John Wawrzynek, Michael W. Mahoney, Yakun Sophia Shao, Amir Gholami, Kurt Keutzer | 2026 | Speculative Interaction Agents: Building Real-Time Agents with Asynchronous I/O and Speculative Tool Calling | arXiv preprint | arxiv.org/abs/2605.13360 | yes |
| C169 | Jiabao Ji, Yujian Liu, Li An, Rohit Jain, Gungor Polatkan, Siyu Zhu, Shiyu Chang | 2026 | Speculate While You Reason: Teaching Agents to Predict Their Next Tool Call via Joint Agent-Speculator RL | arXiv preprint | arxiv.org/abs/2607.25816 | yes |
| C170 | Daewon Choi, Kyunghyun Park, Woomin Song, Saket Dingliwal, Sai Muralidhar Jayanthi, Jinwoo Shin, Aram Galstyan | 2026 | IdleSpec: Exploiting Idle Time via Speculative Planning for LLM Agents | arXiv preprint | arxiv.org/abs/2605.22154 | yes — **directly relevant to the third, standalone 3090** |
| C171 | Musa Cim, Burak Topcu, Chita Das, Mahmut Taylan Kandemir | 2026 | Parallel Context Compaction for Long-Horizon LLM Agent Serving | arXiv preprint | arxiv.org/abs/2605.23296 | yes |
| C172 | Zhuofu Chen, Rui Pan, Yinwei Dai, Ravi Netravali | 2026 | Slipstream: Trajectory-Grounded Compaction Validation for Long-Horizon Agents | arXiv preprint | arxiv.org/abs/2605.08580 | yes |
| C173 | Yujiang Li, Zhenyu Hou, Yi Jing, Jie Tang, Yuxiao Dong | 2026 | CompactionRL: Reinforcement Learning with Context Compaction for Long-Horizon Agents | arXiv preprint | arxiv.org/abs/2607.05378 | yes |
| C174 | Ziyan Liu, Zhezheng Hao, Yeqiu Chen, Hong Wang, Jingren Hou, Ruiyi Ding, Yongkang Yang, Wence Ji | 2026 | Meta-Cognitive Memory Policy Optimization for Long-Horizon LLM Agents | arXiv preprint | doi.org/10.48550/arxiv.2605.30159 | yes |
| C175 | Bardia Mohammadi, Lars Klein, Akhil Arora, Laurent Bindschaedler | 2026 | Ghost Tool Calls: Issue-Time Privacy for Speculative Agent Tools (**speculative tool calls leak intent before the agent commits**) | arXiv preprint | arxiv.org/abs/2606.02483 | yes |

### D.7 Classical systems, caching, build systems, distributed computing

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C176 | Jeffrey Dean, Luiz André Barroso | 2013 | The Tail at Scale (hedged and tied requests) | Communications of the ACM 56(2) | doi.org/10.1145/2408776.2408794 | yes |
| C177 | Jeffrey Dean, Sanjay Ghemawat | 2008 (OSDI 2004) | MapReduce: Simplified Data Processing on Large Clusters (backup tasks) | Communications of the ACM 51(1) | doi.org/10.1145/1327452.1327492 | yes |
| C178 | Gil Einziger, Roy Friedman (arXiv version with Ben Manes) | 2014 (PDP); 2015 (arXiv) | TinyLFU: A Highly Efficient Cache Admission Policy | IEEE PDP 2014 | doi.org/10.1109/pdp.2014.34 | yes |
| C179 | Jason Ansel, Shoaib Kamil, Kalyan Veeramachaneni, Jonathan Ragan-Kelley, Jeffrey Bosboom, Una-May O'Reilly, Saman Amarasinghe | 2014 | OpenTuner: An Extensible Framework for Program Autotuning | PACT 2014 | doi.org/10.1145/2628071.2628092 | yes |
| C180 | Matteo Frigo, Steven G. Johnson | 1998 | FFTW: An Adaptive Software Architecture for the FFT (the "wisdom" file) | ICASSP 1998 | doi.org/10.1109/icassp.1998.681704 | yes |
| C181 | Fernando J. Corbató, Marjorie Merwin-Daggett, Robert C. Daley | 1962 | An Experimental Time-Sharing System (CTSS; multilevel feedback queues with demotion and aging) | AIEE-IRE '62 (Spring) | doi.org/10.1145/1460833.1460871 | yes |
| C182 | Matthew A. Hammer, Jana Dunfield, Kyle Headley, Nicholas Labich, Jeffrey S. Foster, Michael Hicks, David Van Horn | 2015 | Incremental Computation with Names (Nominal Adapton) | OOPSLA 2015 | doi.org/10.1145/2814270.2814305 | yes |
| C183 | Tyler Akidau, Edmon Begoli, Slava Chernyak, Fabian Hueske, Kathryn Knight, Kenneth Knowles, Daniel Mills, Dan Sotolongo | 2021 | Watermarks in Stream Processing Systems | PVLDB | doi.org/10.14778/3476311.3476389 | yes |
| C184 | Michael Paleczny, Christopher Vick, Cliff Click | 2001 | The Java HotSpot Server Compiler (tiered compilation context) | USENIX JVM Symposium | — | no |
| C185 | Nimrod Megiddo, Dharmendra S. Modha | 2003 | ARC: A Self-Tuning, Low Overhead Replacement Cache | USENIX FAST 2003 | — | no |
| C186 | Tyler Akidau et al. | 2015 | The Dataflow Model | PVLDB 8(12) | — | no (C183 located instead) |
| C187 | R. Clint Whaley, Jack J. Dongarra | 1998 | Automatically Tuned Linear Algebra Software (ATLAS) | SC98 | — | no |
| C188 | Matthew A. Hammer, Yit Phang Khoo, Michael Hicks, Jeffrey S. Foster | 2014 | Adapton: Composable, Demand-Driven Incremental Computation | PLDI 2014 | — | no (C182 located instead) |
| C189 | Dah-Ming Chiu, Raj Jain | 1989 | Analysis of the Increase and Decrease Algorithms for Congestion Avoidance (AIMD) | Computer Networks and ISDN Systems | — | no |
| C190 | Michael T. Nygard | 2007/2018 | Release It! Design and Deploy Production-Ready Software (circuit breaker, bulkhead) | Pragmatic Bookshelf | — | no |
| C191 | Bang, F. | 2023 | GPTCache: An Open-Source Semantic Cache for LLM Applications | NLP-OSS @ EMNLP 2023 | github.com/zilliztech/GPTCache | no |
| C192 | Jianxin Yan, Wangze Ni, Lei Chen, Xuemin Lin, Peng Cheng, Zhan Qin, Kui Ren | 2025 | ContextCache: Context-Aware Semantic Cache for Multi-Turn Queries in Large Language Models | arXiv preprint | arxiv.org/abs/2506.22791 | yes |
| C193 | Dvir David Biton, Roy Friedman | 2026 | From Exact Hits to Close Enough: Semantic Caching for LLM Embeddings (**"breaks classic cache assumptions"; co-author of TinyLFU**) | arXiv preprint | arxiv.org/abs/2603.03301 | yes |
| C194 | Zafaryab Rasool, Scott Barnett, David Willie, Stefanus Kurniawan, Sherwin Balugo, Srikanth Thudumu, Mohamed Abdelrazek | 2024 | LLMs for Test Input Generation for Semantic Caches | CAIN 2024 | arxiv.org/abs/2401.08138 | yes |

### D.8 Prompt, program and context optimisation

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C195 | Lakshya A Agrawal, Shangyin Tan, Dilara Soylu, Noah Ziems, Rishi Khare, Krista Opsahl-Ong, Arnav Singhvi, Herumb Shandilya, Michael J Ryan, Meng Jiang, Christopher Potts, Koushik Sen, Alexandros G. Dimakis, Ion Stoica, Dan Klein, Matei Zaharia, Omar Khattab | 2025 | GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning (beats GRPO by 6%/up to 20% with up to **35× fewer rollouts**; beats MIPROv2 by >10%) | arXiv; **accepted ICLR 2026 (Oral)** per one lens | arxiv.org/abs/2507.19457 | yes (two lenses; a third could not locate it) |
| C196 | gepa-ai | 2025 | gepa — reference implementation, `dspy.GEPA` integration; README states **100–500 metric evaluations vs 5,000–25,000+ for RL, and "as few as 3 examples"** | GitHub | github.com/gepa-ai/gepa | yes |
| C197 | Hong, Troynikov, Huber (Chroma) | 2025 | Context Rot: How Increasing Input Tokens Impacts LLM Performance (18 models; needle similarity, distractors, LongMemEval, repeated-words) | Chroma technical report | trychroma.com/research/context-rot | yes |
| C198 | Krista Opsahl-Ong, Michael J Ryan, Josh Purtell, David Broman et al. | 2024 | Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs (MIPROv2) | EMNLP 2024† | arxiv.org/abs/2406.11695 | yes (one lens; two others tagged it UNVERIFIED) |
| C199 | Huiqiang Jiang, Qianhui Wu, Chin-Yew Lin, Yuqing Yang, Lili Qiu | 2023 | LLMLingua: Compressing Prompts for Accelerated Inference of Large Language Models | EMNLP 2023 | arxiv.org/abs/2310.05736 · doi.org/10.18653/v1/2023.emnlp-main.825 | yes |
| C200 | Zhuoshi Pan, Qianhui Wu, Huiqiang Jiang, Menglin Xia, Xufang Luo, Jue Zhang, Qingwei Lin, Victor Rühle, Yuqing Yang, Chin-Yew Lin, H. Vicky Zhao, Lili Qiu, Dongmei Zhang | 2024 | LLMLingua-2: Data Distillation for Efficient and Faithful Task-Agnostic Prompt Compression (a bidirectional token classifier; 2–5× compression) | Findings of ACL 2024† | arxiv.org/abs/2403.12968 | yes |
| C201 | Nadezhda Chirkova, Thibault Formal, Vassilina Nikoulina, Stéphane Clinchant | 2025 | Provence: efficient and robust context pruning for retrieval-augmented generation (sentence-level pruning fused with a reranker) | ICLR 2025† | arxiv.org/abs/2501.16214 | yes |
| C202 | Fangyuan Xu, Weijia Shi, Eunsol Choi | 2023 | RECOMP: Improving Retrieval-Augmented LMs with Compression and Selective Augmentation | ICLR 2024† | arxiv.org/abs/2310.04408 | yes |
| C203 | Mert Yuksekgonul, Federico Bianchi, Joseph Boen, Sheng Liu et al. | 2024 | TextGrad: Automatic "Differentiation" via Text | arXiv (venue unconfirmed) | arxiv.org/abs/2406.07496 | yes |
| C204 | Chengrun Yang, Xuezhi Wang, Yifeng Lu, Hanxiao Liu et al. | 2023 | Large Language Models as Optimizers (OPRO) | ICLR 2024† | arxiv.org/abs/2309.03409 | yes |
| C205 | Chrisantha Fernando, Dylan Banarse, Henryk Michalewski, Simon Osindero et al. | 2023 | Promptbreeder: Self-Referential Self-Improvement Via Prompt Evolution | ICML 2024† | arxiv.org/abs/2309.16797 | yes |
| C206 | Reid Pryzant, Dan Iter, Jerry Li, Yin Tat Lee et al. | 2023 | Automatic Prompt Optimization with "Gradient Descent" and Beam Search (ProTeGi/APO; bandit budget allocation) | EMNLP 2023† | arxiv.org/abs/2305.03495 | yes |
| C207 | Ching-An Cheng, Allen Nie, Adith Swaminathan | 2024 | Trace is the Next AutoDiff: Generative Optimization with Rich Feedback, Execution Traces, and LLMs | NeurIPS 2024† | arxiv.org/abs/2406.16218 | yes — **exact title confirmed; a lens's recalled title was wrong** |
| C208 | Xuefei Ning, Zinan Lin, Zixuan Zhou, Zifu Wang et al. | 2023 | Skeleton-of-Thought: Prompting LLMs for Efficient Parallel Generation | ICLR 2024† | arxiv.org/abs/2307.15337 | yes — **exact title confirmed; the v1 subtitle is obsolete** |
| C209 | Soyeong Jeong, Jinheon Baek, Sukmin Cho, Sung Ju Hwang, Jong C. Park | 2024 | Adaptive-RAG: Learning to Adapt Retrieval-Augmented LLMs through Question Complexity (a small classifier routes no-/single-/multi-step) | NAACL 2024† | arxiv.org/abs/2403.14403 | yes (one lens; the routing lens could not locate it and rated it the item it most wants verified) |
| C210 | Akari Asai, Zeqiu Wu, Yizhong Wang, Avirup Sil, Hannaneh Hajishirzi | 2023 | Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection | ICLR 2024† | arxiv.org/abs/2310.11511 | yes |
| C211 | Zhuowan Li, Cheng Li, Mingyang Zhang, Qiaozhu Mei, Michael Bendersky | 2024 | Retrieval Augmented Generation or Long-Context LLMs? A Comprehensive Study and Hybrid Approach (Self-Route) | EMNLP 2024 industry† | arxiv.org/abs/2407.16833 | yes (one lens; the routing lens could not) |
| C212 | Jerry Wei, Chengrun Yang, Xinying Song, Yifeng Lu, Nathan Hu, Jie Huang, Dustin Tran, Daiyi Peng, Ruibo Liu, Da Huang, Cosmo Du, Quoc V. Le | 2024 | Long-form factuality in large language models (LongFact + SAFE; 72% agreement with crowd annotators, 76% win on 100 disagreements, **>20× cheaper**) | NeurIPS 2024† | arxiv.org/abs/2403.18802 | yes |
| C213 | Lewis Tunstall, Nils Reimers, Unso Eun Seo Jo, Luke Bates, Daniel Korat, Moshe Wasserblat, Oren Pereg | 2022 | Efficient Few-Shot Learning Without Prompts (SetFit) | arXiv | arxiv.org/abs/2209.11055 | yes — **the "8–64 examples per class" figure is NOT in the abstract and is UNVERIFIED** |
| C214 | Zhoujun Cheng, Jungo Kasai, Tao Yu | 2023 | Batch Prompting: Efficient Inference with Large Language Model APIs (costs fall almost inverse-linearly in k; **up to 5× at k=6**) | EMNLP 2023 industry† | arxiv.org/abs/2301.08721 | yes — **the paper gives NO degradation curve; treat any k>1 as measure-first** |
| C215 | Melanie Sclar, Yejin Choi, Yulia Tsvetkov, Alane Suhr | 2023/2024 | Quantifying Language Models' Sensitivity to Spurious Features in Prompt Design (FormatSpread; **up to 76 accuracy points from formatting alone on LLaMA-2-13B**) | ICLR 2024 | arxiv.org/abs/2310.11324 | yes |
| C216 | Omar Khattab, Arnav Singhvi, Paridhi Maheshwari, Zhiyuan Zhang, Keshav Santhanam et al. | 2023 | DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines | ICLR 2024† | arXiv:2310.03714 (recalled) | no — **the framework unquestionably exists (GEPA ships `dspy.GEPA`); it is the paper metadata that is unconfirmed** |
| C217 | Yan et al. (UNVERIFIED) | 2024 | Corrective Retrieval Augmented Generation (CRAG) | arXiv† | — | no |
| C218 | Min et al. (UNVERIFIED) | 2023 | FActScore: Fine-grained Atomic Evaluation of Factual Precision in Long Form Text Generation | EMNLP 2023† | — | no |
| C219 | Li et al. (UNVERIFIED) | 2023 | Compressing Context to Enhance Inference Efficiency of LLMs (Selective Context) | EMNLP 2023† | — | no |
| C220 | Willard, Louf (UNVERIFIED) | 2023 | Efficient Guided Generation for Large Language Models (Outlines) | arXiv† | arXiv:2307.09702 (UNVERIFIED) | no |
| C221 | authors not confirmed | 2024 | XGrammar: flexible and efficient structured generation engine | arXiv† | — | no |
| C222 | Beurer-Kellner, Fischer, Vechev (UNVERIFIED) | 2023 | Prompting Is Programming: A Query Language for Large Language Models (LMQL) | PLDI 2023† | — | no |
| C223 | Liu et al. (UNVERIFIED) | 2023 | Lost in the Middle: How Language Models Use Long Contexts | TACL 2024† | — | no |
| C224 | Lingjiao Chen, Jared Quincy Davis, Boris Hanin, Peter Bailis, Ion Stoica, Matei Zaharia, James Zou (UNVERIFIED) | 2024 | Are More LLM Calls All You Need? Towards the Scaling Properties of Compound AI Systems | NeurIPS 2024 (UNVERIFIED) | — | no |
| C225 | Lingjiao Chen, Matei Zaharia, James Zou (UNVERIFIED) | 2023 | How Is ChatGPT's Behavior Changing over Time? (the canonical drift citation) | arXiv / HDSR (UNVERIFIED) | — | no |

### D.9 Vendor references, tooling and libraries

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| C226 | Anthropic | 2026 | Claude API reference — model pricing (Fable 5.1 $10/$50 1M ctx; Opus 5 $5/$25 1M; Sonnet 5 $2/$10 1M; Haiku 4.5 $1/$5 **200K ctx**), Message Batches (**50% off every token including cache reads and writes; discounts stack; results in any order, key by `custom_id`**), prompt caching (write 1.25× 5-min / 2× 1-hour, read ~0.1× and 0.025× on Fable 5.1, break-even 2 or 3 requests, max 4 breakpoints, render order `tools → system → messages`, minimum cacheable prefix 512/1024/2048/**4096** by model and **not monotonic**, lifetime from the *start* of the writing request, caches model-scoped and workspace-isolated), `output_config.effort` low..max default high (**`budget_tokens` returns 400 on Opus 5 / Sonnet 5 / Fable 5–5.1 / Opus 4.7–4.8; `temperature`/`top_p`/`top_k` removed and return 400 on the same set**), beta `output_config.task_budget` (min 20,000), citations (`cited_text` + char/page locations, **incompatible with `output_config.format`**), `strict: true` tools, `stop_reason: "refusal"` | bundled first-party `claude-api` skill, **cached 2026-06-24** | local skill files (live docs at docs.claude.com) | yes (four lenses used it; **note the source is ~3 months stale — re-verify before freezing a cost table**) |
| C227 | TensorZero contributors | 2024–2026 | TensorZero — gateway (<1 ms p99 claim), observability, evaluation, optimization, experimentation; DICL, best-of-N and mixture-of-N; **repository ARCHIVED 2026-06-12, read-only**; Apache-2.0, 11.7k stars, 4,100 commits | GitHub | github.com/tensorzero/tensorzero | yes — **contradicts the brief, which lists it as a live candidate. MINE the design (the `(inference, variant, feedback)` schema); do not depend on the binary** |
| C228 | Prefect Technologies | 2026 | Prefect 3 caching — policies `DEFAULT`, `INPUTS`, `TASK_SOURCE`, `FLOW_PARAMETERS`, `NO_CACHE`; keys hash inputs + task code definition + flow-run id; policies compose with `+` and `INPUTS` supports **subtraction**; results persisted with `cache_expiration` | official docs | docs.prefect.io/v3/concepts/caching | yes — **`pause_flow_run`/`suspend_flow_run` with `wait_for_input` was NOT verified and is a hard Budget Governor dependency** |
| C229 | Langfuse contributors | 2026 | Langfuse — LLM traces, scores, datasets, experiments, prompt versioning, human-annotation queues | official | langfuse.com | no |
| C230 | promptfoo contributors | 2024–26 | promptfoo — declarative prompt/model eval matrix, CLI + CI | GitHub | github.com/promptfoo/promptfoo | no |
| C231 | UK AI Safety Institute | 2024–26 | Inspect AI — evaluation framework (solvers, scorers, datasets) | GitHub | github.com/UKGovernmentBEIS/inspect_ai | no |
| C232 | llama-swap contributors | 2024–26 | llama-swap — on-demand model swapping proxy | GitHub | github.com/mostlygeek/llama-swap | no |
| C233 | Chen, Xiao, Zhang, Luo, Lian, Liu (uncertain) | 2024 | BGE M3-Embedding: Multi-Lingual, Multi-Functionality, Multi-Granularity Text Embeddings | arXiv | arxiv.org/abs/2402.03216 | no |
| C234 | Google OR-Tools team | 2026 | OR-Tools CP-SAT solver (no-overlap, cumulative, optional intervals, `AddCircuit` setup matrices) | official | developers.google.com/optimization/cp | no |
| C235 | Akiba, Sano, Yanase, Ohta, Koyama | 2019 | Optuna: A Next-generation Hyperparameter Optimization Framework (TPE, NSGA-II sampler, Hyperband/median pruners, resumable storage) | KDD 2019 | optuna.org | no |
| C236 | Strong, Kleynhans, Kadıoğlu | ~2021 | MABWiser: Parallelizable Contextual Multi-Armed Bandits | Int. J. Artificial Intelligence Tools | github.com/fidelity/mabwiser | no — **flagged as high abandonment risk** |
| C237 | Microsoft / community | — | Vowpal Wabbit — online learning, `--cb_explore_adf` contextual bandits | — | — | no |
| C238 | Blank, Deb | 2020 | pymoo: Multi-objective Optimization in Python | IEEE Access 8 | — | no |
| C239 | Montiel et al. | 2021 | River: Machine Learning for Streaming Data in Python (ADWIN, Page–Hinkley) | JMLR 22 | — | no |
| C240 | (SPC methods: Shewhart p-chart, CUSUM, EWMA) | classical | Statistical process control / control charts | classical | — | no — **implement via Prometheus + Grafana, already in the stack** |
| C241 | Balandat et al. | 2020 | BoTorch: A Framework for Efficient Monte-Carlo Bayesian Optimization (qEHVI) | NeurIPS 2020 | — | no |
| C242 | Huangfu, Hall | 2018 | Parallelizing the Dual Revised Simplex Method (HiGHS) | Mathematical Programming Computation 10(1) | — | no |
| — | PyPI snapshot, 2026-09-11 | 2026 | Verified present on PyPI: `palimpzest` 1.5.3, `lotus-ai` 1.2.4, `docetl` 0.3.0, `routellm` 0.2.0, `litellm` 1.100.1, `langfuse` 4.15.2, `prefect` 3.8.5, `vllm` 0.29.0 | PyPI JSON API | — | yes (one lens) |

### D.10 Operations research, statistics and algorithm selection (classical)

Every row in this block is `located = no` — the OR lens's search budget was spent before it reached
them and it reports **8 located of 60**, calling that ratio "a defect of this sweep, not a property of
the field". All are standard references whose existence is not seriously in doubt; the fields below are
as the lens wrote them and a downstream verifier should confirm each.

| id | authors | year | title | venue | located |
|---|---|---|---|---|---|
| C243 | Rice, J. R. | 1976 | The Algorithm Selection Problem | Advances in Computers 15 | no |
| C244 | Xu, Hutter, Hoos, Leyton-Brown | 2008 | SATzilla: Portfolio-based Algorithm Selection for SAT (pre-solving schedules) | JAIR 32 | no |
| C245 | Leyton-Brown, Nudelman, Shoham | 2009 | Empirical Hardness Models: Methodology and a Case Study on Combinatorial Auctions | JACM 56(4) | no |
| C246 | Gomes, Selman | 2001 | Algorithm Portfolios (gain comes from per-instance variance) | Artificial Intelligence 126(1-2) | no |
| C247 | Bischl et al. | 2016 | ASlib: A Benchmark Library for Algorithm Selection (SBS/VBS reporting) | Artificial Intelligence 237 | no |
| C248 | Lindauer, Hoos, Hutter, Schaub | 2015 | AutoFolio: An Automatically Configured Algorithm Selector | JAIR 53 | no |
| C249 | Hutter, Hoos, Leyton-Brown | 2011 | Sequential Model-Based Optimization for General Algorithm Configuration (SMAC) | LION 5 | no |
| C250 | López-Ibáñez, Dubois-Lacoste, Pérez Cáceres, Stützle, Birattari | 2016 | The irace Package: Iterated Racing for Automatic Algorithm Configuration | Operations Research Perspectives 3 | no |
| C251 | Russell, Wefald | 1991 | Principles of Metareasoning (the value of computation; the myopic approximation) | Artificial Intelligence 49(1-3) | no |
| C252 | Horvitz, E. | 1988 | Reasoning under Varying and Uncertain Resource Constraints | AAAI-88 | no |
| C253 | Zilberstein, S. | 1996 | Using Anytime Algorithms in Intelligent Systems (performance profiles and their composition) | AI Magazine 17(3) | no |
| C254 | Hay, Russell, Tolpin, Shimony | 2012 | Selecting Computations: Theory and Applications | UAI 2012 | no |
| C255 | Topcuoglu, Hariri, Wu | 2002 | Performance-Effective and Low-Complexity Task Scheduling for Heterogeneous Computing (HEFT/CPOP) | IEEE TPDS 13(3) | no |
| C256 | Schrage, L. | 1968 | A Proof of the Optimality of the Shortest Remaining Processing Time Discipline | Operations Research 16(3) | no |
| C257 | Smith, W. E. | 1956 | Various Optimizers for Single-Stage Production (WSPT) | Naval Research Logistics Quarterly 3(1) | no |
| C258 | Kuhn, H. W. | 1955 | The Hungarian Method for the Assignment Problem | Naval Research Logistics Quarterly 2(1-2) | no |
| C259 | Hansen, P. | 1980 | Bicriterion Path Problems | MCDM Theory and Application, LNEMS 177, Springer | no |
| C260 | Martins, E. Q. V. | 1984 | On a Multicriteria Shortest Path Problem | European Journal of Operational Research 16(2) | no |
| C261 | Kellerer, Pferschy, Pisinger | 2004 | Knapsack Problems, ch. 11 (Multiple-Choice Knapsack) | Springer | no |
| C262 | Dyer, M. E. | 1984 | An O(n) Algorithm for the Multiple-Choice Knapsack Linear Program | Mathematical Programming 29(1) | no |
| C263 | Haimes, Lasdon, Wismer | 1971 | On a Bicriterion Formulation… (the ε-constraint method) | IEEE Trans. SMC 1(3) | no |
| C264 | Steuer, Choo | 1983 | An Interactive Weighted Tchebycheff Procedure for Multiple Objective Programming | Mathematical Programming 26(3) | no |
| C265 | Charnes, Cooper | 1961 | Management Models and Industrial Applications of Linear Programming (goal programming) | Wiley | no |
| C266 | Deb, Pratap, Agarwal, Meyarivan | 2002 | A Fast and Elitist Multiobjective Genetic Algorithm: NSGA-II | IEEE Trans. Evolutionary Computation 6(2) | no |
| C267 | Badanidiyuru, Kleinberg, Slivkins | 2013 | Bandits with Knapsacks | FOCS 2013 | no |
| C268 | Wu, Shariff, Lattimore, Szepesvári | 2016 | Conservative Bandits | ICML 2016 | no |
| C269 | Li, Chu, Langford, Schapire | 2010 | A Contextual-Bandit Approach to Personalized News Article Recommendation (LinUCB) | WWW 2010 | no |
| C270 | Li, Jamieson, DeSalvo, Rostamizadeh, Talwalkar | 2018 | Hyperband: A Novel Bandit-Based Approach to Hyperparameter Optimization | JMLR 18 | no |
| C271 | Jamieson, Talwalkar | 2016 | Non-stochastic Best Arm Identification and Hyperparameter Optimization (successive halving) | AISTATS 2016 | no |
| C272 | Bergstra, Bardenet, Bengio, Kégl | 2011 | Algorithms for Hyper-Parameter Optimization (TPE) | NIPS 2011 | no |
| C273 | Neely, M. J. | 2010 | Stochastic Network Optimization with Application to Communication and Queueing Systems (drift-plus-penalty) | Morgan & Claypool | no |
| C274 | Talluri, van Ryzin | 1998 | An Analysis of Bid-Price Controls for Network Revenue Management | Management Science 44(11) | no |
| C275 | Talluri, van Ryzin | 2004 | The Theory and Practice of Revenue Management | Springer | no |
| C276 | Wald, A. | 1945/1947 | Sequential Tests of Statistical Hypotheses / Sequential Analysis (SPRT) | Annals of Mathematical Statistics 16(2) / Wiley | no |
| C277 | Howard, R. A. | 1966 | Information Value Theory (EVPI/EVSI) | IEEE Trans. Systems Science and Cybernetics SSC-2(1) | no |
| C278 | Luby, Sinclair, Zuckerman | 1993 | Optimal Speedup of Las Vegas Algorithms (the universal restart schedule) | Information Processing Letters 47(4) | no |
| C279 | Clopper, Pearson | 1934 | The Use of Confidence or Fiducial Limits Illustrated in the Case of the Binomial | Biometrika 26(4) | no |
| C280 | Dodge, Romig | 1959 | Sampling Inspection Tables: Single and Double Sampling (also MIL-STD-105E / ANSI-ASQ Z1.4) | Wiley | no |
| C281 | Mouret, Clune | 2015 | Illuminating Search Spaces by Mapping Elites (MAP-Elites) | arXiv:1504.04909 | no |
| C282 | Lehman, Stanley | 2011 | Abandoning Objectives: Evolution Through the Search for Novelty Alone | Evolutionary Computation 19(2) | no |
| C283 | Kouvelis, Yu | 1997 | Robust Discrete Optimization and Its Applications (min-max regret) | Kluwer | no |
| C284 | Hanley, Lippman-Hand | 1983 | If Nothing Goes Wrong, Is Everything All Right? (the rule of three) | JAMA | no |
| C285 | Shunyu Yao et al. | 2023 | Tree of Thoughts: Deliberate Problem Solving with Large Language Models | NeurIPS 2023 | no |

**Counts.** 285 unique citations. **Located by at least one sweep: 171. Recalled but unverified: 114.**
The unverified share is concentrated in two blocks — classical OR/statistics (D.10, all 43 rows) and
older serving-systems papers (D.5) — both of which are standard references whose existence is not in
doubt but whose fields must be checked before external citation. **Nothing in this table was invented:
where a lens was unsure of an author list, year or number, the row says so.**

---

*End of master mapping document. Sections: A (158 mappings), B (per-mapping notes and the disagreement
register), C (45 open questions and 41 not-found items), D (285 citations).*
