# Sweep: Database optimiser internals → AI-task optimisation

Lens: query-optimiser techniques mapped to a Local-First Orchestrator (Prefect / LiteLLM / vLLM /
Langfuse / Qdrant / Postgres, 3× RTX 3090, tiers L0/L1/L2/C1/C2).
Date: 2026-09-11. Author: research sweep, Opus 5.
Status of citations: every entry in §6 is marked located-by-me yes/no. Nothing in this file is a
recalled paper presented as verified.

**Method note / honesty flag:** the WebSearch budget for this session was already exhausted (200/200)
before I started, and parallel arXiv API calls hit HTTP 429. I therefore verified citations through
the OpenAlex REST API and the arXiv Atom API via `curl`, plus one WebFetch of the arXiv API, plus
PyPI metadata for the "is it pre-built" claims, plus the locally bundled Anthropic API reference for
pricing/caching multipliers. That is *more* verification than 12 web calls would have bought, but the
queries were keyword-based against OpenAlex rather than free-text web search, so recent (2026)
non-indexed preprints are under-covered. See §3 and §5.

---

## 1. Executive findings

1. **The axiom that makes query optimisation work does not hold for AI tasks, and this is the
   single most important structural fact in this report.** A DB optimiser rewrites freely because
   every plan in the search space is *provably* equivalent — it returns the same rows. An AI plan
   space is not equivalence-closed: swapping Haiku for Opus, k=1 for k=5, or one prompt variant for
   another changes the *output distribution*, not just the cost of getting it. Consequence: you
   cannot have a single scalar cost model, and your "rewrite rules" split into two disjoint classes
   that need different machinery (§2.A3).
2. **Therefore: invest in verification, not in estimation.** In a DB, a bad cardinality estimate
   gives you a slow but *correct* answer, so it is rational to spend the optimiser's effort on the
   cost model. In an AI pipeline a bad estimate gives you a *wrong answer*, and the only thing that
   converts a wrong answer back into a cost problem is a verifier. A cheap sound verifier makes a
   mediocre optimiser safe; a brilliant optimiser with a weak verifier is not safe at any price.
   Practical rule: **calibrate verifiers for zero false-accepts and tolerate false-rejects** — a
   false reject costs money, a false accept costs correctness. This inverts the DB priority order.
3. **The cost/quality tradeoff is not where you think it is: locally, cost is a batch-occupancy
   story, not a model-choice story.** The 3×3090 rig at ~1.3 kW and £0.25/kWh costs £0.325/hour.
   At single-stream decode (~30 tok/s) that is **£3.01 per 1M output tokens**; at a well-batched
   ~600 tok/s aggregate it is **£0.15/1M** — a 20× swing from scheduling alone, larger than most
   model-choice decisions. The Scheduler/GPU Resource Manager is therefore the highest-leverage
   cost component in the whole design, above the Router. (Excludes ~£0.30/h capital amortisation on
   ~£2.4k of GPUs over 3 years at 30% duty.)
4. **A two-stage cascade has an exact, one-line optimality rule that you should hard-code before
   any learned router:** run the cheap tier first iff `c_cheap < p_accept × c_expensive` (derivation
   in §2.E2). With local electricity at ~£0.0001/GPU-second this is almost always true, so under a
   pure *cost* objective the cascade collapses to "always try local first". The interesting
   constraints are therefore **deadline** and **quality risk**, not cost — which means the Router's
   real job is admission/deadline scheduling, not price arbitrage.
5. **Plan Bouquets does not transfer as an exact bound, but the doubling trick underneath it does.**
   Geometric budget escalation gives you total spend ≤ 2× the spend of the tier that would have
   sufficed, *provided the abort test is exact*. Dutt & Haritsa's guarantee rests on an exact
   cost-budget-exceeded test; an LLM verifier has false accepts, and a false accept breaks the
   quality side of the bound completely while leaving the cost side intact. Honest statement: you
   inherit a **cost** regret bound, never a **quality** bound (§2.E1).
6. **Most of the rewrite layer already exists as published, pip-installable systems, and you should
   not rebuild it.** `palimpzest` 1.5.3, `lotus-ai` 1.2.4, `docetl` 0.3.0 are all on PyPI today.
   **Abacus** (Russo, Liu, Sudhir, Vitagliano, Cafarella, Kraska, PVLDB 2026) is literally a
   cost-based optimiser for semantic-operator systems that "optimise[s] quality, cost, or latency
   subject to constraint(s) on the other dimensions" and estimates operator performance "by
   leveraging a minimal set of validation examples, prior beliefs about operator performance, and/or
   an LLM judge" — i.e. it independently arrives at both the ε-constraint formulation and the
   golden-set-as-statistics idea recommended below, and reports 10.8× cheaper / 3.4× faster /
   6.7–39.4% better quality than the next best system. Read it before writing a line of planner.
7. **Adopt System R's two-phase architecture with interesting properties, not Cascades' unified
   memo.** The AI plan space is small and shallow (3–8 ops, no join-order factorial), so the memo's
   branch-and-bound payoff never arrives, while its cost is a search engine whose pruning depends on
   a cost model you do not have. Use: (i) a fixpoint rewriter over a small, hand-auditable,
   *typed* rule set; (ii) greedy per-operator physical selection, made correct by carrying four
   "interesting properties" in the DP state: **data-class locality, output-format/schema, prefix-cache
   affinity, model-family residency** (§2.A1, §2.F1).
8. **Your golden set of 50 pages is not a test set — it is `ANALYZE`.** It is the statistics the cost
   model reads, and it should be versioned, stratified by document type, and re-run whenever a model
   version changes (the analogue of stale statistics). Sizing reality check: 50 pages gives ±14% on a
   throughput estimate at CV=0.5, and 0 defects in 50 gives only a 6% upper bound on the defect rate
   (rule of three). If you want ≤1% evidence you need ~300 audited pages — or ~107 under a sequential
   test (§2.G3–G4).
9. **Two of your stated hypotheses are wrong or forced, and one is dangerously close to a
   conflation.** (a) *Decorrelation = batch prompting* is not sound (§2.R6): batching changes
   semantics, and the cost argument for it is weaker than it looks — with 1.25×/0.1× cache pricing,
   prefix caching beats prompt-level batching for any batch under ~10 items, exactly. (b) The
   *Eddies* mapping only survives for the commutative filter prefix of a pipeline (§2.E3).
   (c) **vLLM continuous batching is not prompt-level batching** — you get the throughput win at the
   server, for free, with no semantic risk; do not conflate the two and do not pay the semantic price
   for a win you already have.
10. **Where to actually build (ranked by value/effort):** M0 cheap corpus statistics + partition
    pruning (born-digital pages skip OCR entirely; typically the largest single cost cut in the
    1,000-doc job, for £0) → M2 GreedyDual-Size VRAM residency + batch-occupancy scheduling → M1
    the `c<p·C` cascade rule with sound verifiers → M3/M4 stratified sequential audit instead of a
    fixed 5% pilot → M6 a **Bao-style hint-set bandit** (8–16 fixed plan variants, Thompson
    sampling) rather than a learned router over free-form plans.

---

## 2. Technique-by-technique

Each entry: (i) home domain, (ii) AI mechanism, (iii) prior art, (iv) where it breaks,
(v) confidence, (vi) actionability (component / milestone / pre-built?).

### A. Architecture and the cost model

#### A1. Two-phase (rewrite → cost) vs unified Cascades — **which to adopt**

(i) System R and its descendants split optimisation into heuristic rewriting then cost-based join
enumeration; Cascades/Volcano unify both into rule applications over a memo with branch-and-bound
pruning and physical-property enforcers, which is what makes extensibility and top-down pruning
possible at the price of a large engine. (ii) AI equivalent: phase 1 is a fixpoint rewriter over the
TaskSpec DAG with a closed rule set (§B); phase 2 is physical selection — for each surviving operator
choose (tier, model, k samples, verifier, prompt variant, decode params, batch mode, cache mode).
(iii) Abacus [C01] is a *cost-based* optimiser for exactly this space; DocETL [C02] is a *rewrite*
optimiser (agentic rewrite directives) with no cost model; Palimpzest [C03] and LOTUS/semantic
operators [C04] sit between. Nobody published a Cascades memo for AI pipelines that I located.
(iv) Breaks: Cascades' pruning needs a *lower bound* on plan cost to prune a group. In an AI plan
space the binding quantity is expected quality, for which you have a Beta posterior with n≈50, not a
bound — so the memo would explore almost everything anyway. Also, Cascades assumes rule application
preserves logical equivalence; half your rules do not (§A3). (v) **HIGH** for "don't build a memo",
MEDIUM for the exact DP shape. (vi) **Planner + Router/Capability Matrix, M1.** Recommendation:
two-phase, with the physical phase as a **greedy pass plus a small DP over interesting properties**
(§F1) — ~300 lines, auditable, no LLM in the loop. Pre-built: Abacus's published search strategy;
DocETL's rewrite directives.

#### A2. The cost model is a vector; scalarising it is the classic modelling error

(i) A DB optimiser minimises one scalar (estimated time, or a weighted I/O+CPU sum) because all plans
are output-equivalent, so only resources vary. (ii) AI equivalent: the plan has a *vector* cost
(£, wall-clock, expected quality, risk-of-wrongness, data-class exposure). Mechanism to use:
**lexicographic / ε-constraint**, not weighted sum. Hard constraints (data class, deadline, budget
ceiling) *filter* the plan set before costing; then optimise the user's stated primary objective;
then break ties on a secondary within ε of the primary optimum. (iii) Abacus [C01] does precisely
this ("optimise quality, cost, or latency subject to constraints on the other dimensions"). The
Pareto-frontier machinery is the DB **skyline operator** — a technique *not* in your brief that
transfers cleanly: compute the skyline of plans over (cost, latency, E[quality]) and present/choose
only from the frontier. (iv) Breaks: a weighted sum needs an exchange rate between £ and accuracy
which no user can state consistently across task types; ε-constraint asks instead "what is the
minimum acceptable accuracy", which they can. (v) HIGH (this is standard multi-objective
optimisation, not a claim about AI). (vi) **Intake/TaskSpec schema + Planner, M0/M1.** The TaskSpec
must carry `objective: {primary, constraints[]}`, never `weights{}`. Pre-built: none needed —
skyline over ≤200 candidate plans is a nested loop.

#### A3. Plan equivalence fails — split the rule set in two

(i) Every relational rewrite is semantics-preserving by algebra, verified once, at compile time,
forever. (ii) AI equivalent: partition your rewrite rules into **(a) sound rules** — those that
provably cannot change the answer: constant folding, dead-step elimination, exact-duplicate
memoisation, computing deterministic functions in code rather than generating them, partition pruning
on a *sound* predicate; and **(b) empirical rules** — those that change the output distribution:
model/tier substitution, decomposition, summarisation, prompt-variant swap, prompt-level batching,
sample-count changes. Class (a) fires unconditionally. Class (b) may fire *only* with a measured
quality delta on the golden set for that task type, recorded with its confidence interval, and is
revalidated when any model version changes. (iii) No system I located makes this split explicit;
DocETL [C02] validates rewrites empirically (agentic evaluation), Abacus [C01] estimates operator
quality from validation examples — both are de-facto class (b) machinery. (iv) Breaks: nothing —
this is the correction, not the analogy. The cost is governance: class (b) rules are only as good as
the golden set behind them, and they go stale on model upgrade in a way DB rewrite rules never do.
(v) **HIGH.** (vi) **Planner + Evaluation Suite, M0 for the taxonomy, M6 for the revalidation loop.**
Implement as a `rule.soundness: sound|empirical` field and refuse to load an empirical rule with no
attached golden-set measurement.

### B. Rewriter rules

#### R1. Predicate pushdown → cheap filters before any LLM call

(i) Push selections below joins so the expensive operator sees fewer rows. (ii) Mechanism: a
*guard chain* of classical filters ahead of every LLM operator — file-type/MIME check, page count,
language ID (`fasttext`/`langid`), regex for required tokens, a 1–5 MB logistic/gradient-boost
classifier over cheap features. Order the guards by the classic rank `cost_i / (1 − selectivity_i)`
(cheapest-per-unit-elimination first), estimated from the corpus statistics, not guessed.
(iii) Standard in semantic-operator systems (LOTUS `sem_filter` with cascades; Abacus physical
choices). (iv) Breaks: a DB predicate is exact; a cheap classifier filter has a false-negative rate
that silently drops work. Fix: guards may only *skip* when the predicate is sound, or when the
false-negative rate is measured on the golden set and the skipped items are sampled for audit.
(v) HIGH. (vi) **Planner + Verifier Library, M1;** for OCR, M3. Pre-built: no — 50 lines each, keep
them classical.

#### R2. Projection pushdown → context pruning

(i) Read only the referenced columns; narrow tuples early. (ii) Mechanism: the TaskSpec declares the
output schema; the Context Manager assembles *only* the fields, retrieved chunks and schema subset
that the declared outputs depend on. Concretely: prune the JSON schema sent to the model to the
requested fields (fewer output tokens, fewer hallucinated fields), and prune retrieved context by
dependency, not by similarity rank alone. (iii) Prompt compression is the published version —
LLMLingua [C05] compresses prompts with a small LM as a budget controller. (iv) Breaks: relational
projection is lossless for the query; context pruning is lossy in an uncontrolled way — dropping a
chunk can remove the evidence the model needed. So this is an **empirical** rule (class (b)).
(v) HIGH for schema pruning, MEDIUM for context pruning. (vi) **Context Manager plugins, M5.**
Pre-built: `llmlingua` exists; for OCR the schema-pruning half is trivial and local.

#### R3. Common-subexpression elimination → memoise repeated sub-prompts

(i) Compute a shared subexpression once and reference it. (ii) Mechanism: content-address every LLM
call by `hash(model, prompt_bytes, decode_params, tool_set)` and cache the response in Postgres.
Two tiers: **exact hash** (sound, fires unconditionally) and **near-duplicate** (MinHash/SimHash LSH
at Jaccard ≥ 0.9 → *not* sound, must be an empirical rule or used only to pick a cached few-shot
exemplar, never to substitute the answer). (iii) Ubiquitous in practice (LiteLLM has response
caching); the near-duplicate variant is the DB *distinct/dedup pushdown*. (iv) Breaks: only for
`temperature=0` + fixed seed does exact-hash reuse preserve the distribution; at t>0 reuse collapses
sampling diversity, which silently destroys self-consistency voting (you would be voting on the same
cached answer k times). Guard: never serve a cached response into a self-consistency step.
(v) HIGH. (vi) **Router/Executor, M1.** Pre-built: LiteLLM caching for the exact tier; dedupe in
Postgres/`datasketch` for the near tier.

#### R4. Constant folding + semantic query optimisation with integrity constraints

(i) Fold compile-time constants; use declared integrity constraints (keys, check constraints,
functional dependencies) to prove predicates redundant or unsatisfiable and eliminate work.
(ii) Mechanism, and this one has real teeth: **never ask a model for anything computable.** If the
output schema declares `vat = 0.2 × net`, compute it. If `invoice_date ≤ today`, validate in code
and use the violation to trigger re-extraction of that one field rather than a whole re-run. If
`doc_type = passport` implies the field set, do not send the other 40 fields' schema. Functional
dependencies in the output schema are exactly integrity constraints and they both (a) shrink output
tokens and (b) become free verifiers. (iii) This is the least-exploited mapping I found — semantic
operator systems do not do constraint-driven elimination; I located no AI-side paper doing it.
Possible genuinely-novel-ish engineering contribution. (iv) Breaks: the constraints must come from
the TaskSpec author, and a wrong constraint silently corrupts output. Mitigate by treating every
constraint as *also* an audit assertion. (v) HIGH mechanism / MEDIUM on "no prior art" (limited
search). (vi) **Intake/TaskSpec schema + Verifier Library, M0–M1.** Pre-built: `jsonschema` +
`pydantic` do the validation half for free.

#### R5. Partition pruning → skip items by metadata (the biggest OCR win)

(i) Skip whole partitions whose range metadata cannot match the predicate — no I/O at all.
(ii) Mechanism for the 1,000-doc run: `pdffonts`/`pdftotext -l 1` per page; if the extracted text
layer has > N characters with sane word statistics, the page is **born-digital and skips the VLM
entirely** — extraction is free and *exact*. Route the rest by cheap image statistics (DPI, skew,
binarisation entropy, colour vs bitonal) into difficulty buckets. Do this **per page, not per
document**: difficulty varies within a document, and page is the right partition granularity.
(iii) Standard practice in document pipelines; I did not locate a paper framing it as partition
pruning. (iv) Breaks: PDFs with a *bad* text layer (OCR'd by someone else, wrong encoding,
ligature soup) pass the char-count test and produce garbage. Fix: add a dictionary-coverage check
(≥ x% of tokens in a wordlist) — still classical, still free. (v) HIGH. (vi) **Planner +
Intake, M0/M3.** Pre-built: poppler-utils. **Do this first**: on a typical mixed corpus this alone
can remove a large fraction of the 3,000 pages at zero token cost, and it is the cheapest
experiment you can run this week.

#### R6. Decorrelation → batch prompting — **partly wrong, see the numbers**

(i) Rewrite a correlated subquery evaluated per outer row into a single set-oriented join.
(ii) The proposed AI equivalent is packing B items into one prompt. (iii) Prior art exists
("batch prompting"), and semantic-operator systems do implement batched physical operators.
(iv) **Where it breaks — three ways.** (1) *Semantics*: decorrelation is provably equivalent; batch
prompting is not — cross-item contamination, positional bias and a single malformed output losing
all B items are real and unbounded. (2) *Cost*: the economic case is weaker than assumed. With the
Anthropic multipliers (cache write 1.25× base input, cache read 0.1×, verified §C05-docs), shared
context S tokens, per-item U tokens, N items: re-send = `N(S+U)`; prefix-cache = `1.25S + N(0.1S+U)`;
batch-of-B = `(N/B)S + NU`. Setting them equal, **prefix caching beats batching for all B < 10, and
batching only wins above B ≈ 10** — where the semantic risk is worst. Worked example (S=8,000,
U=800, N=1,000): re-send 8.80M input tokens, prefix-cache 1.61M, batch-B=10 1.60M, batch-B=50 0.96M.
(3) *Conflation*: **vLLM continuous batching already gives you the throughput win at the server
level with zero semantic change.** Prompt-level batching is a different, riskier thing.
(v) **HIGH** on the arithmetic, HIGH on the semantics objection. (vi) **Router/Executor, M2.**
Recommendation: default B=1 with prefix caching on; allow B ≤ 10 only for short, independent,
schema-constrained items, with per-item ids and automatic single-item re-run on any parse failure.

#### R7. Join elimination → dead-step elimination

(i) Drop a join whose table contributes no columns and cannot change cardinality (FK+NOT NULL).
(ii) Mechanism: on the TaskSpec DAG, delete any operator whose outputs no downstream operator or
final artefact reads; delete verifiers on fields nobody consumes; delete a summarisation step whose
output is superseded by a later full-context step. Pure graph reachability, ~30 lines, sound.
(iii) Standard compiler DCE; semantic-operator systems do projection-driven pruning. (iv) Breaks:
side-effecting steps (writes to Qdrant, audit logs, human notifications) are not dead even when
unread — mark operators `pure: true|false` and only eliminate pure ones. (v) HIGH. (vi) **Planner,
M1.** Pre-built: no, but trivial.

#### R8. Group-by pushdown / partial aggregation → map-reduce summarisation with partial aggregates

(i) Pre-aggregate before the exchange so less data moves and the final aggregation is cheap.
(ii) Mechanism: for corpus-level questions, compute per-document partial aggregates (structured
counts, extracted entity tallies, short per-doc digests with a fixed schema) locally at L0, then
reduce. The key discipline borrowed from DB: **the partial aggregate must be an algebraic/associative
structure, not prose.** Summarise-then-summarise on free text is not associative and loses
information non-uniformly; counts, sets, min/max/date ranges, and typed digests are. (iii) LOTUS
`sem_agg` / DocETL reduce operators implement the shape; I did not locate anyone stating the
associativity requirement as the correctness condition. (iv) Breaks: most interesting summarisation
targets are genuinely non-associative; then this is an approximation, not a rewrite. (v) HIGH for
typed aggregates, MEDIUM for prose. (vi) **Assembler/Handover writer + Planner, M3/M5.**

### C. Plan reuse and sharing

#### C1. Parametric query optimisation / plan caching → plan templates with parameter thresholds

(i) PQO precomputes a small set of plans covering the parameter space and picks by parameter value at
runtime, avoiding re-optimisation per query. (ii) Mechanism: a **decision table** (literally a SQLite
table) keyed by `(task_type, size_bucket, difficulty_bucket, data_class, objective)` → plan id.
Bucket boundaries placed at *cost-doubling* points (borrowed from the bouquet discretisation), not at
round numbers. Cache miss or novel task type → invoke the LLM planner once, then write the result
back as a new row. **When does the LLM planner pay?** A Sonnet-5 planning call at ~3k in / 1k out is
3,000×$2/M + 1,000×$10/M = **$0.016**. Rule: invoke it iff estimated job cost > ~20× that (≈ $0.32)
*or* the plan will be reused ≥ 10 times. Everything else is table lookup. (iii) **Kepler** [C06]
(Doshi, Zhuang, Jain, Marcus, Huang, Altınbüken, SIGMOD/PACMMOD 2023) is the modern learned-PQO
reference: candidate plan generation + learned prediction with a robustness guard. (iv) Breaks: DB
PQO parameters (selectivities) are measurable before execution; "difficulty" is not — you must
*estimate* it from cheap features or a pilot (§G1). (v) HIGH. (vi) **Planner + templates, M1.**
Pre-built: no; this is 200 lines and a table, and it is the core of "the optimiser itself must be
cheap".

#### C2. Multiple-query optimisation / shared scans (QPipe) → prefix caching + model grouping

(i) Sellis's MQO finds common subexpressions across concurrently submitted queries and shares their
evaluation; QPipe goes further and shares *operator work* (e.g. one table scan feeding many queries)
in a staged engine. (ii) Two distinct AI mechanisms, and you should implement both: (1) **shared
prefix**: order every prompt as [stable system + task instructions + schema + few-shot] then
[volatile item], so the prefix is byte-identical across the batch — vLLM automatic prefix caching
locally, Anthropic prompt caching for C1; (2) **model grouping**: the Scheduler sorts the pending
queue by model, then by prefix, so all work for one resident model runs contiguously — this is
literally QPipe's shared scan, and its payoff here is avoiding model swaps (§D1) and maximising
prefix-cache hit rate. (iii) Sellis [C07]; QPipe [C08]; vLLM PagedAttention [C09] as the serving
substrate. (iv) Breaks: MQO shares *results*; prefix caching shares *computation state* (KV cache)
and is invalidated by a single byte in the prefix. So the discipline is different: it is a
*byte-stability* discipline, and the classic silent killers are timestamps, unsorted JSON keys,
per-request ids and a varying tool list. Verify with `usage.cache_read_input_tokens > 0`, do not
assume. (v) HIGH. (vi) **Scheduler + Context Manager, M2.** Pre-built: yes on both sides —
vLLM `--enable-prefix-caching`, Anthropic `cache_control`. Economics (verified from the bundled
Anthropic reference): 5-minute TTL write 1.25× / read 0.1× → **break-even at 2 requests**; 1-hour TTL
write 2× → break-even at 3.

#### C3. Materialised views + incremental view maintenance → cached summaries, embeddings, handovers

(i) A materialised view precomputes a query result; IVM updates it from deltas instead of
recomputing. (ii) Mechanism: treat per-document digests, embeddings, extracted entity tables and
HANDOVER-style rollups as materialised views with (a) a declared *definition* (which source docs,
which model version, which prompt version) and (b) a **staleness key** = hash of that definition. On
a source change, recompute only the affected leaf digests and re-reduce the tree (the typed-aggregate
requirement from R8 is what makes incremental re-reduction possible at all). (iii) Standard practice
in RAG stacks; the *view-definition + staleness key* discipline is the part usually missing.
(iv) Breaks: IVM is exact for relational aggregates; for prose digests recomputation is not
guaranteed to converge to the same artefact (nondeterminism), so "incremental" here means "cheaper",
not "identical". (v) HIGH. (vi) **Context Manager + Assembler, M5.** Pre-built: Qdrant for the
storage; the definition/staleness bookkeeping is yours (a Postgres table).

### D. Physical design and resource management

#### D1. Buffer-pool replacement with variable miss costs → VRAM residency and model swapping

(i) GreedyDual-Size (Cao & Irani) generalises LRU to objects of different sizes *and* different
fetch costs: each cached object holds a credit `H = cost/size + L`, eviction takes the minimum H and
raises the global inflation `L` to that value. Landlord (Young) is the same algorithm analysed as a
rent-collection scheme. (ii) Mechanism, and this is a near-exact transfer: your VRAM is a buffer pool
of 72 GB in three unequal frames (L1 = 2×3090 NVLinked = 48 GB, L0 = 24 GB); models are objects of
different *size* (4–48 GB) and different *miss cost* (NVMe read at ~3 GB/s plus vLLM engine startup
and CUDA-graph capture — tens of seconds, not milliseconds). LRU is the wrong policy because miss
costs vary by an order of magnitude. Implement GreedyDual-Size with `cost = measured_load_seconds`,
`size = vram_bytes`; a model's credit is refreshed to `L + cost/size` on each use. ~40 lines.
(iii) Cao & Irani [C10]; Young [C11] — both located. ServerlessLLM [C12] is the 2024 systems paper on
making LLM checkpoint loading fast enough that swapping is viable (locality-driven inference,
fast multi-tier checkpoint loading) — read it for the loading-cost half. (iv) Breaks: DB pages are
interchangeable and a miss is pure latency; a model swap also **drains in-flight requests and
destroys the prefix cache** for the evicted model, so the true miss cost is `load_time +
lost_KV_cache_value + drain_time`. That makes the cost term *state-dependent*, which GreedyDual
tolerates (you can recompute `cost` at eviction time) but LRU cannot express at all. Also, day/night
modes mean the objective changes at a boundary — flush credits at mode switch. (v) **HIGH** on the
algorithm fit, MEDIUM on the specific load-time numbers (measure them; do not take mine).
(vi) **Scheduler + GPU Resource Manager, M2.** Pre-built: **no** — vLLM does not do multi-model
residency management, LiteLLM routes but does not own VRAM. This is genuinely your code, and per
finding #3 it is the highest-value custom component you will write.

#### D2. Index advisor / AutoAdmin → when to distil or fine-tune a local model

(i) AutoAdmin's index selection tool enumerates candidate indexes, uses the optimiser's *what-if*
interface to cost the workload against hypothetical indexes, and picks a configuration under a space
budget — crucially without building anything. (ii) Mechanism: a **distillation advisor** that reads
the logged workload and answers "for which task types does a distilled/LoRA'd local model pay?"
Decision rule: build iff `F × Δc × H > B` **and** the quality delta on the golden set is ≥ 0 within
CI, where `F` = calls per month for that task type, `Δc` = per-call saving, `H` = horizon in months
before the base model changes, `B` = one-off build cost (synthetic data generation + fine-tune +
eval). The AutoAdmin insight to copy is the **what-if** part: you can evaluate a candidate small
model *offline by replay* against logged (prompt, accepted-output) pairs with zero production risk —
your trace store is the what-if interface. (iii) Chaudhuri & Narasayya [C13] located; the AI-side
"when to distil" decision framed as workload-driven physical design — I did not locate a paper.
(iv) Breaks: an index never changes query *results*; a distilled model does. So the space budget in
AutoAdmin becomes a **quality floor** here, and the configuration must be revalidated on every base
model change — a maintenance cost indexes do not have. Also `H` is short (models change every few
months), which kills many otherwise-positive cases. (v) MEDIUM-HIGH. (vi) **Evaluation Suite +
Router, M6.** Pre-built: no. Honest prior: with your volumes (≈3,000 OCR pages/month), `F×Δc×H` is
unlikely to beat `B` for anything except a *very* hot, very narrow task — expect this advisor to
mostly say "no", and that is a useful answer.

#### D3. Workload management / admission control → Budget Governor + Data Class Gate

(i) Resource governors classify incoming work, admit or queue it against concurrency and memory
budgets, and can abort runaway queries. (ii) Mechanism: (1) **admission** — a per-key budget and a
queue with priorities; (2) **classification** — the Data Class Gate is an admission *filter*, not a
cost term (see A2: constraints prune, they never get weighted); (3) **abort** — a hard token/spend
ceiling per task with a Prefect approval pause at the boundary. (iii) Pre-built and this is the good
news: **LiteLLM** provides per-key budgets and spend tracking; **Prefect** provides concurrency
limits and pause-for-approval. (iv) Breaks: DB governors control a closed resource pool; your C1/C2
spend is an *external* cost with provider-side rate limits you do not control, so admission must
model two independent scarcities (local GPU-seconds, cloud £ and RPM). (v) HIGH. (vi) **Budget
Governor + Data Class Gate, M0/M1.** Your Routing Policy v0 ordering (data-class gate → overrides →
capability matrix → decompose → escalate → budget pause → refusal fallback) is **correct as
designed**, and the principled reason is A2: the gate is a constraint, and constraints must prune the
search space before costing rather than enter the objective.

#### D4. Query progress indicators → batch ETA

(i) Luo, Naughton, Ellmann & Watzke and (independently) Chaudhuri, Narasayya & Ramamurthy estimate
query completion by tracking a driver-node/GetNext-style work metric against an estimated total.
(ii) Mechanism: define the work unit as **pages completed**, and estimate remaining time from a
running rate with a *stratified* denominator — separate rates per difficulty bucket, because a global
rate is badly biased when the hard pages cluster. Report an interval, not a point (the DB papers'
central lesson is that a point ETA is a lie when the estimate of total work is uncertain).
(iii) Luo et al. [C14] located; Chaudhuri/Narasayya/Ramamurthy 2004 **not located** (§3).
(iv) Breaks: DB progress is monotone in tuples processed; your progress can *regress* when escalation
re-runs items at a higher tier. Model escalation explicitly as extra work with its own rate, or the
ETA will be systematically optimistic. (v) HIGH. (vi) **Scheduler + Assembler, M2/M4.**

### E. Robustness, adaptivity and feedback

#### E1. Plan Bouquets → escalating-budget cascade: **the mapping is not exact**

(i) Dutt & Haritsa discretise the selectivity space along an isocost surface ladder with geometric
(cost-doubling) spacing, execute the bouquet's plans in increasing cost-budget order, and abort each
when its budget is exhausted — obtaining a *guaranteed, plan-independent* bound on worst-case
sub-optimality that does not depend on selectivity estimates at all. (ii) AI equivalent: a cascade
whose tiers have geometrically increasing cost (L0 → L1 → C1-Haiku → C1-Sonnet → C1-Opus/Fable),
executed in order, each with a budget, stopping at the first verifier-accepted output. The **doubling
argument transfers exactly on cost**: if tier budgets double and you stop at tier j, total spend
`≤ 2 × c_j`, i.e. at most 2× the cost of the cheapest sufficient tier, without knowing difficulty in
advance. (iii) Dutt & Haritsa SIGMOD 2014 [C15] and the TODS 2016 extension [C16] both located
(titles/venues/years verified; **I did not verify the exact MSO constant** — do not quote a number).
FrugalGPT [C17] is the AI-side cascade with reported up-to-98% cost reduction vs GPT-4-level
performance; Gupta et al. [C18] give the deferral-rule theory (token-level uncertainty).
(iv) **Where it breaks, precisely:** bouquets' guarantee rests on an **exact** abort test — cost
budget exceeded is observable and infallible. Your abort/accept test is a *verifier*, and an LLM
verifier has a non-zero false-accept rate. A false accept stops the cascade with a wrong answer, and
no amount of budget geometry recovers it. Second break: bouquets exploit monotonicity of plan cost in
selectivity; there is no AI analogue — quality is *not* monotone in model size for every task
(constrained-format and short-extraction tasks sometimes regress on larger models). **Net: you
inherit a cost regret bound, never a quality bound.** (v) **HIGH** that the mapping is inexact,
MEDIUM on the exact bouquet constants (unverified). (vi) **Router + Verifier Library, M1.** Design
consequence: spend your effort making the accept test sound (schema validation, checksums,
second-engine agreement) rather than tuning the budget ladder.

#### E2. Least-expected-cost optimisation → the one rule to hard-code

(i) Chu, Halpern & Seshadri argued optimisers should minimise *expected* cost over the parameter
distribution rather than optimise at a point estimate. (ii) Mechanism, two-stage cascade, cheap tier
cost `c`, accept probability `p`, expensive tier cost `C`, verification cost `v` paid on the cheap
tier: run cheap-first iff `c + v + (1−p)C < C`, i.e. **`c + v < p·C`**. With `p` from a Beta posterior
on the golden set (Jeffreys prior `Beta(0.5,0.5)`; 47/50 successes → mean ≈ 0.936, 95% CI ≈
[0.84, 0.98]) you also get the *uncertainty*, so use the CI **lower** bound when the objective is
maximise-accuracy and the mean when it is minimise-cost. Extend recursively for k tiers. (iii) Chu,
Halpern & Seshadri — **not located** (§3); treat the attribution as UNVERIFIED, the mathematics is
elementary and stands on its own. (iv) Breaks: assumes the verifier's accept event is the same event
as "the answer is good". With a false-accept rate `f`, effective quality is `p + f·(1−p)` of which
`f(1−p)` is silent damage — so the rule optimises cost against a quality metric that is itself
biased upward by exactly the verifier's false-accept rate. Measure `f` on the golden set and publish
it next to `p`. (v) HIGH (arithmetic), LOW on the citation. (vi) **Router/Capability Matrix, M1.**
With local `c ≈ £0.0001/GPU-s`, the inequality is nearly always satisfied → "always local first"
under a cost objective, which is why deadline and quality, not cost, are the binding constraints
(finding #4).

#### E3. Eddies / adaptive query processing → per-item dynamic routing (**partial**)

(i) Eddies remove the fixed plan altogether: a tuple router sends each tuple to operators in an order
chosen on the fly by observed cost and selectivity, using ticket/lottery schemes. (ii) AI equivalent:
per-item routing, where the router learns from observed per-bucket accept rates and costs.
(iii) Avnur & Hellerstein [C19] located; RouteLLM [C20] (preference-data routers, strong/weak
selection) and Hybrid LLM [C21] (quality-aware cost-efficient routing) are the AI-side systems, both
pip-installable in RouteLLM's case. (iv) **Breaks harder than the brief assumes:** eddies exploit the
*commutativity* of selections and joins — reordering is free and equivalence-preserving. LLM pipeline
steps are data-dependent transformations that rarely commute (you cannot summarise-then-extract and
extract-then-summarise interchangeably). So the Eddies mapping survives only for the **commutative
guard/filter prefix** of a pipeline (R1), where it is exactly right and reduces to learning the rank
ordering `cost/(1−selectivity)` online. For the transformation body, per-item *tier* routing is the
right idea but it is a bandit problem, not an eddy. Also note RouteLLM's routers are trained on
Chatbot Arena **preference** data — transfer to OCR-accuracy routing is LOW; use its harness, not its
weights. (v) HIGH. (vi) **Router, M1 (filter ordering) / M6 (bandit).**

#### E4. Mid-query re-optimisation / Spark AQE → pilot → ETA, and stage-boundary re-planning

(i) Kabra & DeWitt collect actual cardinalities at materialisation points and re-optimise the
remainder when actuals diverge from estimates; Markl et al.'s progressive optimisation adds
validity ranges (CHECK operators) that trigger re-optimisation; Spark AQE re-plans at shuffle
boundaries using runtime statistics. (ii) Mechanism: make every batch boundary a re-optimisation
point. Trigger rule, taken straight from Kabra & DeWitt: re-plan when `actual > λ × estimated`
(λ ≈ 2) **and** remaining work > re-planning cost. Concretely for the OCR run: after each 50-page
batch, if the observed L0 accept rate falls below `p̂ − 2σ` (σ from the Beta posterior), promote the
default tier for the remainder; if observed tokens/page exceed the estimate by 2×, re-bucket the
remaining pages. Spark AQE's *coalesce partitions* analogue is re-tuning the vLLM batch/chunk size to
observed token lengths. (iii) Kabra & DeWitt [C22] and Markl et al. [C23] both located.
(iv) Breaks: DB re-optimisation is safe because the partial result is still correct; re-planning
mid-run changes the *output distribution* across the corpus, so your 1,000 documents end up processed
by two different plans. That is a documentation and audit problem (the audit sample must be
stratified by plan version), not a correctness problem — but it must be recorded. (v) HIGH.
(vi) **Scheduler + Planner, M3/M4.** This is exactly the pilot→ETA step you already planned; the
addition is the explicit λ trigger and the plan-version stratification of the audit.

#### E5. LEO feedback + EXPLAIN ANALYZE → the decision log and the estimate-vs-actual dataset

(i) LEO compares the optimiser's estimated cardinalities with actuals observed during execution and
feeds adjustment factors back into the statistics, so repeated workloads self-correct.
(ii) Mechanism: every task writes one `plan_trace` row — template id, rules fired (with soundness
class), chosen tier/model/k/verifier/decode params, *estimated* (tokens_in, tokens_out, latency,
cost, p_accept), *actual* for each, verifier outcome, escalations, final disposition. Then the
correction is deliberately **not** ML: maintain a running median of `actual/estimated` per
`(task_type, tier, template)` bucket, apply it as a multiplier, require n ≥ 20 before trusting it,
and clamp to [0.5, 2]. That is the cheap-optimiser discipline the brief asks for, and it captures
most of LEO's value. (iii) Stillger, Lohman, Markl & Kandil [C24] located. Langfuse provides the
trace store, scores and datasets. (iv) Breaks: LEO's feedback target (cardinality) is *measured
exactly* at runtime; your `p_accept` is only observed through the verifier, so the feedback loop
inherits the verifier's bias and can converge confidently to a wrong `p`. Break the loop by sampling
a small fraction of *accepted* items for human/strong-model audit — the feedback loop needs an
unbiased anchor. (v) HIGH. (vi) **Everything; M0 for the schema, M6 for the loop.** Pre-built:
Langfuse (traces, scores, datasets, experiments) — put the plan in a span attribute; do not build a
trace store.

#### E6. Bao → the learned router you should actually build

(i) Bao steers an existing optimiser with a small set of coarse *hint sets* (e.g. disable
nested-loop join), learns a value model over them with Thompson sampling, and gets most of learned
optimisation's benefit with a tiny action space, fast convergence and a safety property: every arm is
a plan the existing optimiser would have produced. (ii) Mechanism: define 8–16 hint sets over your
plan space — {force L0, force L1, force C1-Haiku, force C1-Sonnet} × {k=1, k=3} × {decompose on/off}
— and run Thompson sampling per `(task_type, difficulty_bucket)` with reward
`quality_score − λ·cost` (λ = the ε-constraint's shadow price, or simply run per-objective arms).
(iii) Marcus et al. [C25] located. (iv) Breaks: Bao's reward (query latency) is measured exactly and
cheaply; your reward needs a quality score, which costs money to obtain — so the bandit's sample cost
is orders of magnitude higher than Bao's, and convergence over 16 arms × several buckets may need
more labelled items than your whole workload. Mitigate: share arms across task types with a
hierarchical prior; use the golden set to initialise the posteriors rather than starting uninformed.
(v) HIGH. (vi) **Router, M6.** Strong recommendation: this, not a learned router over free-form
plans. It is ~150 lines of Beta-Bernoulli bookkeeping, every arm is safe by construction, and it
degrades to the static Capability Matrix when data is thin.

### F. Physical properties, enforcers, distribution

#### F1. Interesting orders / physical properties / enforcers

(i) System R keeps a sub-plan that is suboptimal but delivers a useful *order*, because the order can
pay off later (merge join, ORDER BY); Cascades generalises this to physical properties satisfied
either intrinsically or by an inserted *enforcer* (sort, exchange). (ii) The four AI properties worth
carrying in the planner state — these are precisely the things that make greedy per-operator choice
wrong: **(1) data-class locality** (where the data currently is allowed to be), **(2) output
format/schema** (free text vs schema-constrained), **(3) prefix-cache affinity** (which prefix is warm
on which engine), **(4) model-family residency** (which model is loaded, and which prompt variants are
compatible with it). Enforcers: `ToCloud` (gated, costed, approval-bearing), `ToJSON` (constrained
decoding / grammar / structured outputs), `Summarise` (context reduction), `Rehydrate` (re-fetch full
text). (iii) The physical-property framing for AI plans is, as far as I located, not published —
Abacus [C01] chooses physical implementations but I found no property/enforcer formalism.
(iv) Breaks in two important ways: a sort enforcer is semantics-preserving and a `Summarise` enforcer
is **lossy**; and an `exchange` to another node is reversible while `ToCloud` is a **one-way
irreversible disclosure**. So: lossy enforcers force re-validation of downstream empirical rules, and
`ToCloud` is a constraint with an approval gate, never a cost term. (v) MEDIUM-HIGH (clean fit, no
prior art located). (vi) **Planner + Data Class Gate, M1.** This is the piece of Cascades genuinely
worth stealing even though you are not building a memo.

#### F2. Broadcast vs shuffle join → cache the shared context once vs re-send per item

(i) Broadcast join replicates a small build side to every node to avoid shuffling the large side;
shuffle repartitions both. The optimiser picks by size threshold. (ii) Mechanism and threshold: with
shared context S and N items, prefix-cache-once costs `1.25S + N(0.1S + U)` vs re-send `N(S+U)`.
Break-even at N = 2 (the 5-minute-TTL write premium is 0.25× and each read saves 0.9×). **So: cache
whenever the same prefix will be used twice within the TTL — there is no interesting threshold, the
answer is always yes.** The real threshold is the TTL: 5-minute TTL (write 1.25×) when start-to-start
gaps are under 5 minutes, 1-hour TTL (write 2×, break-even at 3 requests) only for the 5–60 minute
gap. Locally the arithmetic is different again — vLLM prefix caching has no write premium at all, so
it is unconditionally on. (iii) Anthropic prompt caching semantics and multipliers verified from the
bundled API reference [C26]; vLLM [C09]. (iv) Breaks: a broadcast is *free of correctness risk*; a
prefix cache is invalidated by one byte, silently, with no error — you get a 2.5× cost increase and
nothing in the logs unless you assert on `cache_read_input_tokens`. Add that assertion to the
Verifier Library. (v) HIGH. (vi) **Context Manager + Executor, M2.** Pre-built: both sides.

#### F3. Sideways information passing / dynamic filters → cheap model narrows the expensive one

(i) A join's build side produces a Bloom filter / min-max range pushed down to the probe side's scan,
eliminating rows before they are read — information flowing "sideways" against the plan tree.
(ii) Mechanism: a small local model (or a classical extractor) runs first and emits *constraints*,
not answers: document type, language, layout class, present/absent field set, page ranges containing
the target, candidate entity list. The expensive call then receives a narrowed schema, a narrowed
page range, and a candidate list to verify rather than an open-ended extraction task. Two compounding
wins: fewer input tokens and, more importantly, **verification-shaped rather than generation-shaped
work**, which is both cheaper and more reliable. (iii) I located no paper framing this as SIP; it is
implicit in retrieval-then-generate and in LOTUS/Abacus filter cascades. (iv) Breaks: a Bloom filter
has **one-sided error by construction** (false positives only, never false negatives), which is what
makes SIP sound. A small model's "field X is absent" claim has two-sided error. To recover soundness
you must bias the cheap extractor toward over-inclusion (recall ≈ 1, precision low) — i.e. design it
as a Bloom filter, accepting false positives. This is a genuinely transferable design rule and it is
the single sharpest item in this section. (v) HIGH. (vi) **Planner + Context Manager, M3/M5.**

### G. Estimation and sampling (techniques beyond your list)

#### G1. Sampling-based cardinality estimation → the pilot, sized properly

(i) Rather than rely on histograms, run the predicate on a random sample and scale up; error bounds
follow from the sample size, and it is the standard answer to the correlated-predicate failure that
histograms cannot capture. (ii) Mechanism: your 5% pilot *is* this, and it should be sized
statistically rather than as a round percentage. To estimate mean throughput to ±10% relative at 95%
confidence you need `n ≈ (1.96·CV/0.1)²`: at CV=0.5 that is **96 pages**, and your 50-page pilot
gives **±13.9%**; at CV=0.8 (a heterogeneous scan corpus, quite likely) 50 pages gives **±22%**.
Stratify by difficulty bucket and allocate proportionally — a simple random pilot on a heterogeneous
corpus has exactly the correlated-predicate problem histograms have. (iii) The DB-side weakness
argument is Leis et al. [C27] (JOB: estimation errors, not the cost model or enumeration, dominate);
Ioannidis & Christodoulakis 1991 on error propagation — **not located** (§3). (iv) Breaks: DB sampling
estimates a property of *data* you can read for free; your pilot estimates a property of *model
behaviour* and every sample costs a real inference. So the sample size is a budget decision, and the
right instrument is sequential (G3), not fixed-n. (v) HIGH. (vi) **Planner + Evaluation Suite, M3.**

#### G2. Sketches and `ANALYZE` → cheap corpus statistics before any LLM runs

(i) HyperLogLog, count-min and friends give sublinear approximate statistics; `ANALYZE` populates the
catalogue the optimiser reads, and stale statistics are a classic silent performance bug.
(ii) Mechanism: an **Intake statistics pass** that touches every document with zero LLM calls —
page count, bytes, text-layer char count and dictionary coverage (R5), language distribution, image
DPI/colour depth, near-duplicate clusters (MinHash), estimated tokens (`chars/3.7` for English as a
first cut, then corrected against `count_tokens`). Persist as a `corpus_stats` table; that table plus
the golden set *is* the optimiser's catalogue. **And treat it as stale on model version change** —
the `p_accept` half of the catalogue is model-specific. (iii) Standard DB practice; no AI citation
needed. (iv) Breaks: DB statistics describe data only; half of your catalogue describes a model, and
that half expires on a schedule you do not control. Version every statistic with the model id that
produced it. (v) HIGH. (vi) **Intake, M0.** Cheapest high-value component in the system; build first.

#### G3. Online aggregation → progressive audit with a sequential test (**improves on your plan**)

(i) Hellerstein, Haas & Wang's online aggregation streams running estimates with shrinking confidence
intervals and lets the user stop when the interval is tight enough, replacing "wait for the exact
answer" with "stop when you know enough". (ii) Mechanism: do not fix the audit at n=300 (or at a 5%
pilot). Run a **Wald SPRT** over the audited stream with `p0 = 1%` (acceptable), `p1 = 5%`
(unacceptable), α = β = 0.05. Computed expected sample sizes: **E[N] ≈ 107 audited pages if the true
rate is 1%, and ≈ 64 if it is 5%** — versus 300 for fixed-n rule-of-three evidence at the same 1%
target. That is a 3–5× reduction in audit cost for the same decision quality, and it stops *early* on
a bad run, which is the case where stopping matters most. Stratify by document type and run a test
per stratum (or a stratified estimator), because OCR corpora are heterogeneous. (iii) Hellerstein,
Haas & Wang [C28] located. Wald's SPRT is classical (UNVERIFIED citation — I did not look it up).
(iv) Breaks: SPRT assumes i.i.d. Bernoulli draws and an unbiased sample; if you audit the items the
verifier already flagged, the estimate is garbage. The audit sample must be drawn *independently* of
the verifier's output, including from the accepted set. Also SPRT's guarantees are asymptotic
approximations at these sizes — fine for a go/no-go, not for a published defect rate. (v) HIGH.
(vi) **Verifier Library + Assembler, M4.** Pre-built: no; ~30 lines.

#### G4. Acceptance sampling → concrete audit plans (the numbers you asked for)

(i) Not a DB technique but the correct classical instrument, and the natural partner to your
"rule of three". (ii) Computed operating characteristics for single sampling plans (n, c) —
probability of accepting the lot at true defect rate p:

| plan | P(accept \| p=1%) | P(accept \| p=3%) | P(accept \| p=5%) |
|---|---|---|---|
| n=50, c=0 | 0.605 | 0.218 | 0.077 |
| n=125, c=0 | 0.285 | 0.022 | 0.002 |
| n=125, c=3 | 0.963 | 0.481 | 0.124 |
| n=200, c=2 | 0.677 | 0.059 | 0.002 |
| n=200, c=4 | 0.948 | 0.281 | 0.026 |
| n=300, c=3 | 0.647 | 0.020 | 0.000 |

Read it as: **n=125, c=3** is a good plan for a 1% AQL — it passes a genuinely-1% run 96% of the
time and catches a 5% run 88% of the time. **n=50, c=0 (your current shape) fails a good run 40% of
the time** — it is not a well-calibrated plan, it is just small. Rule of three for reference:
0 defects in n gives a 95% upper bound of 3/n → n=50 → 6%, n=100 → 3%, n=300 → 1%.
(iii) Classical statistical quality control (UNVERIFIED citation; the arithmetic above is exact and
reproducible — binomial tail sums). (iv) Breaks: "defect" must be a crisp per-item predicate; on OCR
it is not (character error rate is continuous). Either define the predicate (e.g. CER > 2% on a page
= defect) or switch to a continuous-variable acceptance plan. (v) HIGH. (vi) **Verifier Library +
Evaluation Suite, M4.**

#### G5. Plan diagrams → objective-space maps for a task type

(i) Picasso-style plan diagrams visualise which plan the optimiser chooses across a selectivity
space, exposing plan-choice instability and tiny slivers — the empirical foundation the bouquet work
was built on. (ii) Mechanism: for one task type, sweep the two parameters you actually have
(estimated difficulty, item size) and colour by the plan the optimiser picks. You will see the same
pathologies: sliver regions where a 1-token difference flips tier, and non-convex choice regions.
Then **smooth deliberately** — collapse adjacent regions whose expected cost differs by < 20% into
one plan (plan reduction), because plan stability is worth more than a marginal cost win when it
buys you cache affinity and model residency (§C2, §D1). (iii) Picasso/plan-diagram line of work —
**not located** (§3). (iv) Breaks: DB plan diagrams are computed for free from the optimiser without
executing anything; yours requires real measurements to be meaningful, so the sweep is coarse
(a 6×6 grid, not 300×300). (v) MEDIUM. (vi) **Evaluation Suite, M6.** Cheap to build on top of the
E5 trace store, and it is the artefact most likely to show you that your Capability Matrix has
absurd boundaries.

### H. Three more mappings worth having

#### H1. Choose-plan / dynamic plans (Cole & Graefe) → deferred tier binding

(i) Cole & Graefe's dynamic plans insert a `choose-plan` operator that defers the decision between
alternative subplans to *start-up time*, when actual parameter values are known — optimise once,
decide late. (ii) Mechanism: the plan template does not name a tier; it names a `choose-tier`
operator whose predicate reads runtime values (measured item size, difficulty score from the Intake
statistics, current GPU queue depth, remaining budget). One compiled plan, decided per item at
dispatch. This is strictly better than either static routing or full per-item re-planning, and it is
cheap — the decision is a table lookup against the C1 decision table. (iii) Cole & Graefe [C29]
located. (iv) Breaks: their choose-plan decision is over *equivalent* subplans, so deferring is free;
yours is over non-equivalent ones, so the deferred choice must still be an empirical (class-b) rule
with a measured quality delta. (v) HIGH. (vi) **Planner + Router, M1.**

#### H2. Sample-count selection → adaptive self-consistency, not fixed k

(i) There is no clean DB analogue; the closest is online aggregation's stopping rule (§G3).
(ii) Mechanism: never hard-code k. Draw samples one at a time and stop when the leader's margin makes
further samples unable to change the majority, or when a Beta/Dirichlet posterior on agreement
crosses a threshold. Adaptive-Consistency [C31] is exactly this and reports large sample-count
reductions at matched accuracy. Pair it with the objective: **majority voting is invalid for creative
tasks** (no modal answer) — there, use best-of-n with an explicit scorer, and note that best-of-n
needs temperature > 0, which in turn forbids serving cached responses into the sample set (§R3).
(iii) Aggarwal et al. [C31]; Snell et al. [C30] for the compute-allocation framing (test-time compute
allocated by difficulty beats naive scaling). (iv) Breaks: adaptive stopping biases the sample
distribution slightly; and self-consistency measures *agreement*, not correctness — on a
systematically biased model, k samples agree confidently on the same wrong answer. Agreement is a
cheap proxy verifier with a known failure mode, not a verifier. (v) HIGH. (vi) **Verifier Library +
Planner, M1/M6.** Objective→defaults table to encode in the Capability Matrix: *maximise factuality*
→ temp 0, constrained decoding, k≥3 with agreement check, sound verifier mandatory; *maximise
creativity* → temp 0.9–1.0, best-of-n with scorer, no majority vote; *minimise cost* → k=1, local
tier, classical verifier only; *maximise speed* → k=1, resident model only (never trigger a swap),
smallest tier meeting the quality floor.

#### H3. Confidence as the routing signal — and its calibration debt

(i) DB optimisers have no analogue: the optimiser never asks "how sure am I that this row is right".
(ii) Mechanism: cascade deferral rules need a per-item confidence. The cheap sound options first —
schema validity, constrained-decode violations, second-engine agreement, retrieval overlap — then
model-internal signals (sequence logprob, token-level uncertainty per Gupta et al. [C18]).
(iii) Gupta et al. [C18]; the calibration survey [C34] for the general state; Satriani et al. [C33]
for logical/physical optimisation of LLM query execution. (iv) Breaks: LLM confidence is poorly
calibrated and calibration is *model-version-specific*, so any threshold you tune is invalidated by a
model upgrade — the same staleness problem as §G2. Store thresholds keyed by model id and refuse to
use a threshold whose model id does not match. (v) MEDIUM (the mechanism is standard; the
calibration quality is workload-specific and you must measure it). (vi) **Router + Verifier Library,
M6.**

---

### Concrete cost anchors for the 1,000-document OCR run

Assumptions, all stated because several are estimates: 3 pages/doc = 3,000 pages; one page image
≈ 4,000 input tokens (image-token formula **UNVERIFIED** — measure with `count_tokens` before
trusting this); 800 output tokens/page. Prices from the bundled Anthropic reference [C26]:
Opus 5 $5/$25 per MTok, Sonnet 5 $2/$10, Haiku 4.5 $1/$5, Fable 5.1 $10/$50; Batches API −50%.

| plan | £/page (approx, $≈£) | 3,000 pages | with Batches API |
|---|---|---|---|
| Haiku 4.5 | $0.008 | $24 | $12 |
| Sonnet 5 | $0.016 | $48 | $24 |
| Opus 5 | $0.040 | $120 | $60 |
| Local VLM on L0, well batched (600 tok/s agg.) | ~£0.0003 | **~£1 electricity** | n/a |
| Local VLM, batch-1 (30 tok/s) | ~£0.006 | ~£18 | n/a |

Three things fall out. (1) Local batched is 10–100× cheaper than any cloud tier — but local
*unbatched* is roughly Haiku-priced, which is finding #3 restated in money. (2) The whole cloud job is
$12–$60; at that scale **the optimiser must not cost more than it saves** — an LLM planning call per
document ($0.016) would be 200% of the Haiku execution cost. Table-driven planning is not a
preference here, it is forced. (3) Partition pruning (R5) that removes 50% of pages saves more than
any model-choice optimisation available.

---

## 3. What I was told to test and did NOT find

Not located means: I could not confirm it with the tools available in this session. Several are
near-certainly real; they are flagged so a downstream verifier checks them rather than trusting me.

1. **Babcock & Chaudhuri 2005, robust query optimisation** — searched, not located. UNVERIFIED.
2. **Chu, Halpern & Seshadri, least-expected-cost query optimisation (1999)** — not located.
   UNVERIFIED. (The E2 arithmetic does not depend on it.)
3. **Ioannidis & Christodoulakis 1991, error propagation in cardinality estimates** — not located.
   UNVERIFIED. (Leis et al. 2015 [C27] carries the same argument and *is* located.)
4. **Ioannidis et al. 1992/1997 parametric query optimisation; Hulgeri & Sudarshan 2002** — not
   located. UNVERIFIED. Kepler [C06] located instead and is the better modern anchor.
5. **Chaudhuri, Narasayya & Ramamurthy 2004 progress estimator** — not located; Luo et al. 2004
   [C14] located instead.
6. **Picasso / plan diagrams (Haritsa's group)** — not located. UNVERIFIED.
7. **Börzsönyi, Kossmann & Stocker, "The Skyline Operator", ICDE 2001** — searched twice, not
   located. UNVERIFIED, though I am confident it exists.
8. **The exact MSO constant in Plan Bouquets.** Paper located [C15][C16]; the numeric worst-case
   bound was not verified. **Do not quote a number for it.** The brief asked specifically whether the
   mapping is exact and what the bound is: my answer is in §2.E1 — the mapping is *not* exact, and
   the transferable guarantee is the elementary doubling bound (≤2× the sufficient tier's cost), not
   the bouquet's MSO.
9. **A Cascades-style memo optimiser for LLM pipelines** — none located. If one exists it is 2026
   and not yet indexed.
10. **A published "when to distil" workload-driven physical-design advisor for LLMs** — none located
    (§D2). Same for constraint-driven semantic optimisation of LLM pipelines (§R4) and a
    physical-property/enforcer formalism for AI plans (§F1). These three are the most plausible
    novel-contribution candidates in this sweep, but "I could not find it in one constrained session"
    is weak evidence of novelty — treat as **NEEDS MORE RESEARCH**, not as
    novel.
11. **Anthropic image-token formula** (width×height/750) — recalled, not verified; the bundled
    reference does not state it. Measure with `count_tokens`.
12. **2026 AI-side work generally** — the session's WebSearch budget was exhausted before I began,
    so my coverage of 2026 preprints rests on OpenAlex keyword indexing. Abacus (PVLDB 2026) came
    through; a full 2026 sweep did not happen.

---

## 4. Open questions

1. **Does the doubling ladder actually match your tier costs?** L0→L1 is maybe 2×, L1→C1-Haiku may be
   *cheaper*, and C1-Sonnet→Opus is 2.5×. The escalation order should be by cost, and cost order is
   not tier order. Measure and sort; do not assume the tier names are a ladder.
2. **What is the verifier false-accept rate for OCR?** Everything in §E depends on it and nothing in
   your plan currently measures it. Proposal: on the golden 50, record accept/reject against ground
   truth and publish the 2×2 table, not a single accuracy number.
3. **Is `p_accept` stable across document strata?** If it is not (near certain), a single Capability
   Matrix row per task type is the wrong granularity and the matrix needs a difficulty dimension.
4. **Where does the 128 GB RAM upgrade change the plan space?** L2 (llama.cpp MoE offload) adds a
   tier with very different cost structure — high latency, low £ — which mostly matters for
   deadline-relaxed night-mode batches. Worth deciding whether L2 is a tier or a *mode*.
5. **Is a quality score cheap enough to be a bandit reward (§E6)?** If scoring costs as much as the
   task, the bandit cannot afford exploration. Candidate: use *free* proxies (schema validity,
   second-engine agreement, self-consistency variance) as the reward and audit periodically.
6. **Should the planner be a Prefect flow or a library?** A library called by flows keeps the
   optimiser testable offline against the trace store (the AutoAdmin what-if property); a flow does
   not. I would make it a library. Open because it affects M0's layout.

---

## 5. Search log

WebSearch: unavailable — session budget exhausted (200/200) before the first call; 5 attempted
queries returned the budget notice and performed no search. Substituted the APIs below.

| # | tool | query / endpoint | outcome |
|---|---|---|---|
| 1 | WebFetch | arXiv API `ti:"RouteLLM" OR "Palimpzest" OR "DocETL" OR "FrugalGPT" OR "LOTUS: Enabling Semantic Queries"` | located RouteLLM, DocETL, FrugalGPT |
| 2 | WebFetch ×4 (parallel) | arXiv API: semantic operators / cascades / test-time compute / serving | all HTTP 429 (rate-limited) |
| 3 | Bash curl | arXiv API retry | 429; abandoned arXiv, switched to OpenAlex |
| 4 | Bash curl | dblp.org publ API ×4 | bot-challenge page + 429; abandoned DBLP |
| 5 | Bash curl | OpenAlex "Plan bouquets query processing without selectivity estimation" | Plan Bouquets 2014 + TODS 2016, Leis 2015 |
| 6 | Bash curl | OpenAlex "Parametric query optimization Ioannidis Ng Shim Sellis" | Kepler 2023, Cole & Graefe 1994, Kabra & DeWitt |
| 7 | Bash curl | OpenAlex "Cost aware WWW proxy caching GreedyDual-Size" | Cao & Irani 1997 |
| 8 | Bash curl | OpenAlex "Toward a progress indicator for database queries" | Luo et al. 2004 |
| 9 | Bash curl | OpenAlex "LOTUS semantic queries LLM tables unstructured data" | Semantic Operators 2024, Optimizing LLM Queries 2024 |
| 10 | Bash curl | OpenAlex "Palimpzest declarative system optimizing AI workloads" | Palimpzest 2024, **Abacus PVLDB 2026** |
| 11 | Bash curl | OpenAlex "DocETL agentic query rewriting" | DocETL PVLDB 2025, Satriani et al. PACMMOD 2025 |
| 12 | Bash curl | OpenAlex "Language model cascades token-level uncertainty deferral" | Gupta et al. 2024 |
| 13 | Bash curl | OpenAlex "Scaling LLM test-time compute optimally" | Snell et al. 2024 |
| 14 | Bash curl | OpenAlex "Hybrid LLM cost-efficient quality-aware query routing" | Ding et al. 2024 |
| 15 | Bash curl | OpenAlex "bandit Thompson sampling routing LLM cost" | nothing on-topic |
| 16 | Bash curl | OpenAlex: Eddies / AutoAdmin / Sellis MQO / QPipe / online aggregation / LEO / Markl / Babcock | 7 of 8 located; Babcock & Chaudhuri not found |
| 17 | Bash curl | OpenAlex: Bao / Skyline / LLMLingua / Adaptive-Consistency / ServerlessLLM | 4 of 5 located; Skyline not found |
| 18 | Bash curl | OpenAlex: skyline retry / model swapping / routing survey / calibration | PagedAttention, Geng et al. calibration survey; skyline still not found |
| 19 | Bash curl | OpenAlex DOI lookup 10.14778/3796195.3796215 | Abacus full abstract |
| 20 | Bash curl | PyPI JSON: palimpzest, lotus-ai, docetl, routellm, litellm, langfuse, prefect, vllm | all present, versions in §6 note |
| 21 | Skill | bundled `claude-api` reference: model pricing, caching multipliers, TTLs, Batches discount | verified [C26] |

---

## 6. Citation table

`located` = I retrieved the record in this session (authors/year/title/venue) from OpenAlex, the
arXiv API, PyPI, or the bundled Anthropic reference. `no` = recalled, **UNVERIFIED**.

| id | authors | year | title | venue | url / doi | located |
|---|---|---|---|---|---|---|
| C01 | Russo, Liu, Sudhir, Vitagliano, Cafarella, Kraska | 2026 | Abacus: A Cost-Based Optimizer for Semantic Operator Systems | PVLDB | doi.org/10.14778/3796195.3796215 | yes |
| C02 | Shankar, Chambers, Shah, Parameswaran, Wu | 2024/2025 | DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing | arXiv 2410.12189; PVLDB 2025 | doi.org/10.48550/arxiv.2410.12189 · doi.org/10.14778/3746405.3746426 | yes |
| C03 | Liu, Russo, Cafarella, Cao, Chen, Chen et al. | 2024 | A Declarative System for Optimizing AI Workloads (Palimpzest) | arXiv | doi.org/10.48550/arxiv.2405.14696 | yes |
| C04 | Patel, Jha, Pan, Gupta, Asawa, Guestrin et al. | 2024 | Semantic Operators: A Declarative Model for Rich, AI-based Data Processing (LOTUS) | arXiv | doi.org/10.48550/arxiv.2407.11418 | yes |
| C05 | Jiang, Wu, Lin, Yang, Qiu | 2023 | LLMLingua: Compressing Prompts for Accelerated Inference of Large Language Models | EMNLP | doi.org/10.18653/v1/2023.emnlp-main.825 | yes |
| C06 | Doshi, Zhuang, Jain, Marcus, Huang, Altınbüken et al. | 2023 | Kepler: Robust Learning for Parametric Query Optimization | PACMMOD (SIGMOD) | doi.org/10.1145/3588963 | yes |
| C07 | Sellis | 1988 | Multiple-query optimization | ACM TODS | doi.org/10.1145/42201.42203 | yes |
| C08 | Harizopoulos, Shkapenyuk, Ailamaki | 2005 | QPipe: a simultaneously pipelined relational query engine | SIGMOD | doi.org/10.1145/1066157.1066201 | yes |
| C09 | Kwon, Li, Zhuang, Sheng, Zheng et al. | 2023 | Efficient Memory Management for Large Language Model Serving with PagedAttention (vLLM) | SOSP | doi.org/10.1145/3600006.3613165 | yes |
| C10 | Cao, Irani | 1997 | Cost-aware WWW proxy caching algorithms (GreedyDual-Size) | USENIX Symp. Internet Tech. & Systems | minds.wisconsin.edu record via OpenAlex | yes |
| C11 | Young | 2002 | On-line file caching / Landlord | Algorithmica | — | **no** |
| C12 | Fu, Xue, Huang, Brabete, Ustiugov et al. | 2024 | ServerlessLLM: Low-Latency Serverless Inference for Large Language Models | arXiv (OSDI'24) | doi.org/10.48550/arxiv.2401.14351 | yes |
| C13 | Chaudhuri, Narasayya | 1997 | An Efficient Cost-Driven Index Selection Tool for Microsoft SQL Server (AutoAdmin) | VLDB | — (OpenAlex record, no DOI) | yes |
| C14 | Luo, Naughton, Ellmann, Watzke | 2004 | Toward a progress indicator for database queries | SIGMOD | doi.org/10.1145/1007568.1007658 | yes |
| C15 | Dutt, Haritsa | 2014 | Plan bouquets: query processing without selectivity estimation | SIGMOD | doi.org/10.1145/2588555.2588566 | yes |
| C16 | Dutt, Haritsa | 2016 | Plan Bouquets | ACM TODS | doi.org/10.1145/2901738 | yes |
| C17 | Chen, Zaharia, Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv | arxiv.org/abs/2305.05176 | yes |
| C18 | Gupta, Narasimhan, Jitkrittum, Rawat, Menon, Kumar | 2024 | Language Model Cascades: Token-level uncertainty and beyond | arXiv | doi.org/10.48550/arxiv.2404.10136 | yes |
| C19 | Avnur, Hellerstein | 2000 | Eddies: continuously adaptive query processing | SIGMOD | doi.org/10.1145/342009.335420 | yes |
| C20 | Ong, Almahairi, Wu, Chiang, Wu, Gonzalez, Kadous, Stoica | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv | arxiv.org/abs/2406.18665 | yes |
| C21 | Ding, Mallick, Wang, Sim, Mukherjee, Ruhle | 2024 | Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing | arXiv (ICLR'24) | doi.org/10.48550/arxiv.2404.14618 | yes |
| C22 | Kabra, DeWitt | 1998 | Efficient mid-query re-optimization of sub-optimal query execution plans | SIGMOD | doi.org/10.1145/276305.276315 | yes |
| C23 | Markl, Raman, Simmen, Lohman, Pirahesh | 2004 | Robust query processing through progressive optimization | SIGMOD | doi.org/10.1145/1007568.1007642 | yes |
| C24 | Stillger, Lohman, Markl, Kandil | 2001 | LEO — DB2's LEarning Optimizer | VLDB | — (OpenAlex record) | yes |
| C25 | Marcus, Negi, Mao, Tatbul, Alizadeh et al. | 2021 | Bao: Making Learned Query Optimization Practical | SIGMOD | doi.org/10.1145/3448016.3452838 | yes |
| C26 | Anthropic | 2026 | Claude API reference: model pricing, prompt caching multipliers/TTLs, Message Batches 50% | bundled `claude-api` skill, cached 2026-06-24 | local skill files | yes |
| C27 | Leis, Gubichev, Mirchev, Boncz, Kemper, Neumann | 2015 | How good are query optimizers, really? | PVLDB | doi.org/10.14778/2850583.2850594 | yes |
| C28 | Hellerstein, Haas, Wang | 1997 | Online aggregation | SIGMOD | doi.org/10.1145/253260.253291 | yes |
| C29 | Cole, Graefe | 1994 | Optimization of dynamic query evaluation plans | SIGMOD | doi.org/10.1145/191839.191872 | yes |
| C30 | Snell, Lee, Xu, Kumar | 2024 | Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters | arXiv | doi.org/10.48550/arxiv.2408.03314 | yes |
| C31 | Aggarwal, Madaan, Yang, Mausam | 2023 | Let's Sample Step by Step: Adaptive-Consistency for Efficient Reasoning and Coding with LLMs | EMNLP | doi.org/10.18653/v1/2023.emnlp-main.761 | yes |
| C32 | Liu, Biswal, Kamsetty, Cheng, Schroeder, Patel et al. | 2024 | Optimizing LLM Queries in Relational Data Analytics Workloads | arXiv | doi.org/10.48550/arxiv.2403.05821 | yes |
| C33 | Satriani, Veltri, Santoro, Rosato, Varriale, Papotti | 2025 | Logical and Physical Optimizations for SQL Query Execution over Large Language Models | PACMMOD | doi.org/10.1145/3725411 | yes |
| C34 | Geng, Cai, Wang, Koeppl, Nakov et al. | 2024 | A Survey of Confidence Estimation and Calibration in Large Language Models | NAACL | doi.org/10.18653/v1/2024.naacl-long.366 | yes |
| C35 | Babcock, Chaudhuri | 2005 | Towards a robust query optimizer: a principled and practical approach | SIGMOD | — | **no** |
| C36 | Chu, Halpern, Seshadri | 1999 | Least expected cost query optimization | PODS | — | **no** |
| C37 | Ioannidis, Christodoulakis | 1991 | On the propagation of errors in the size of join results | SIGMOD | — | **no** |
| C38 | Börzsönyi, Kossmann, Stocker | 2001 | The Skyline Operator | ICDE | — | **no** |
| C39 | Chaudhuri, Narasayya, Ramamurthy | 2004 | Estimating progress of execution for SQL queries | SIGMOD | — | **no** |
| C40 | Haritsa et al. | 2010 | The Picasso database query optimizer visualizer | VLDB (demo) | — | **no** |

**Pre-built components verified on PyPI (2026-09-11):** `palimpzest` 1.5.3, `lotus-ai` 1.2.4,
`docetl` 0.3.0, `routellm` 0.2.0, `litellm` 1.100.1, `langfuse` 4.15.2, `prefect` 3.8.5,
`vllm` 0.29.0.
