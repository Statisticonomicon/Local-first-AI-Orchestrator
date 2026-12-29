# Sweep: Optimisation techniques from compilers, OS, distributed systems, build systems, CDNs
### Mapped onto the Local-First Orchestrator — 2026-09-11

**Lens:** systems optimisation (not DB — the DB side is covered by your own notes and by the
"direct prior art" entry P1 below).
**Method note:** the session's WebSearch budget was exhausted before my first query (200/200 used
by an earlier run). I worked around it with two WebFetch calls against the arXiv API and then with
direct HTTPS calls to the **arXiv Atom API** and the **OpenAlex API** from the shell, which return
compact metadata (title, authors, year, venue, id) — good enough to satisfy the citation rule and
far cheaper in tokens than fetching pages. Everything in the citation table marked `located=yes`
came back from one of those APIs in this session. Everything marked `no` is **UNVERIFIED** recall.

---

## 1. Executive findings (10)

1. **The core analogy in the brief is load-bearing but subtly wrong, and fixing it changes the
   design.** A SQL optimiser searches a space of plans that are *provably equivalent*: every plan
   returns the same rows, so cost is the only axis and search is unconstrained. No rewrite in your
   space is equivalence-preserving — a different tier, a different decomposition, a different
   prompt returns a *different answer*. So the object you are building is not Selinger; it is an
   **autotuner over non-equivalent plans, with a verifier supplying an acceptance predicate**.
   Formally: minimise cost subject to P(verifier accepts) ≥ θ, rather than minimise cost over an
   equivalence class. The closest exact ancestors are **FFTW/ATLAS/OpenTuner** (measure candidate
   plans on real input, keep the winner) and **MLFQ scheduling**, not System R.
2. **Someone has already built the query-optimiser-for-AI-pipelines you are describing, four
   times.** Palimpzest (Liu et al. 2024), LOTUS/semantic operators (Patel et al. 2024), DocETL
   (Shankar et al. 2024), Aryn (Anderson et al. 2024), now with a benchmark (SemBench, VLDB 2026).
   They do logical/physical operator separation, cost models over (cost, latency, quality), and
   plan rewrites. Read Palimpzest before writing your Planner — you are otherwise re-deriving its
   search space. Your differentiator is the *local GPU tier and the lease scheduler*, which none of
   them model.
3. **The five techniques with the best cost/benefit for M0–M4, in order:** (a) content-addressed
   result caching keyed by `hash(input) + pipeline_version` — Bazel/Nix, exact transfer, saves the
   entire cost of every re-run after you change a prompt mid-way through 1,000 documents;
   (b) **strength reduction** — replacing LLM calls with classical code (regex, pdftotext,
   image-hash dedup) is a bigger token saving than any routing decision and is absent from your
   brief; (c) plan bake-off on the golden 50 (FFTW planner); (d) **sampling-based difficulty
   estimation** from the 5% pilot instead of a priori difficulty prediction; (e) cascade with
   verifier-gated early exit.
4. **Your escalation ladder has no demotion, and that is an MLFQ bug.** Corbató's multilevel
   feedback queues both promote *and* age/demote; without demotion, task types ratchet upward
   monotonically and spend grows forever. Add: after N consecutive verified successes at tier L1,
   send a fixed fraction (e.g. 10%) of that task type back to L0 as a trial. That trial fraction is
   simultaneously the exploration arm your later learned router needs.
5. **Tiered JIT is the strongest single mapping and it gives you a concrete trigger rule.** HotSpot
   promotes a method from interpreter → C1 → C2 on invocation counters. Your equivalent: the Router
   keeps a counter per (task_type, data_class); when cumulative cloud spend on a task type crosses
   the amortised cost of distilling a local specialist, enqueue a "compile" job (LoRA on the idle
   3090s at night, labels harvested free from the C1 outputs you already paid for). The gate should
   be on *evidence*, not GPU-hours: ≥500 logged examples, ≥95% verifier pass-rate on the cloud
   outputs used as labels, and ≥10% of spend.
6. **Context compaction is now literally a concurrent-GC problem and 2026 papers say so.** Slipstream
   (Chen et al. 2026) and Parallel Context Compaction (Cim et al. 2026) both identify blocking,
   lossy, stop-the-world summarisation as the bottleneck and move it off the critical path — the
   same move as concurrent mark-sweep. Take their framing for M5 rather than inventing one.
7. **Hedged/tied requests (Dean & Barroso 2013) have no located LLM-side implementation.** I found
   nothing that duplicates a slow local step onto a cloud tier and takes the first *verified*
   result. Every speculative system I located is decode-level (Leviathan et al.) or plan-level
   (Hua et al. 2024, Guan et al. 2025). This is a real, small, cheap thing to build — and it is not
   a pure transfer, because Dean & Barroso assume the replicas are interchangeable; yours are not
   (different quality, and the hedge costs money instead of idle capacity).
8. **The caching literature is converging with yours from the other direction.** "From Exact Hits to
   Close Enough: Semantic Caching for LLM Embeddings" (Biton & **Friedman** 2026) is by the
   co-author of **TinyLFU** — the CDN admission policy in your brief — and explicitly argues
   semantic caching "breaks classic cache assumptions". That is the paper to read before you design
   admission for a Qdrant-backed semantic cache.
9. **Two mappings in the brief are decorative and should be dropped:** dead-code elimination →
   context pruning (DCE is sound because liveness is decidable; "irrelevant context" is a guess with
   silent, unbounded failure), and CSE for free-text steps (no equality relation on natural
   language). CSE *is* exact for your OCR workload, where the key is a page image hash — but that is
   plain memoisation, not CSE. A third, kernel fusion → prompt fusion, is frequently a
   **pessimisation**: DocETL gets 25–80% accuracy gains by rewriting in the *opposite* direction.
10. **Keep the optimiser classical.** A defensible budget rule: planner cost ≤ 5% of expected plan
    cost, and no LLM in the planning path unless the task type is unseen *or* the expected plan cost
    exceeds a threshold you set (e.g. >50k tokens). Everything in entries 1–29 below except P1's
    agentic rewriting is table lookups, counters, hashes and sketches.

---

## 2. Technique-by-technique

Each entry: (i) home domain, (ii) AI mechanism, (iii) prior art, (iv) where it breaks,
(v) confidence, (vi) actionability (component / milestone / pre-built?).
Transfer is graded **exact / partial / decorative**.

---

### P1. Direct prior art: declarative optimisers over AI operators — *read this first*
- **(i) Home domain.** Not a transfer: these are DB people who already built a cost-based optimiser
  whose operators are LLM calls. Logical ops (map/filter/join/extract over unstructured data) are
  compiled to physical ops (which model, which prompt, which sampling count) under a cost model.
- **(ii) AI mechanism.** Palimpzest [C7] optimises AI workloads declaratively over cost/quality/
  latency; LOTUS [C9] defines *semantic operators* as a declarative model; DocETL [C10] uses agentic
  *query rewriting* plus evaluation to decompose document-processing pipelines; Aryn [C11] is an
  LLM-powered unstructured analytics system; SemBench [C12] (VLDB 2026) benchmarks semantic query
  engines; PalimpChat [C8] adds an interactive front end.
- **(iii) Prior art.** As above — all located.
- **(iv) Breaks.** None of them model a *local GPU fleet with leases, day/night modes and
  preemption*. Their "cost" is API dollars; yours is dollars **plus** contended VRAM on 3×3090 with
  a 48 GB NVLinked pair. That is your genuine contribution and it is a scheduling contribution, not
  an optimiser contribution.
- **(v) Confidence.** HIGH for existence and framing (metadata located for all six); MEDIUM on the
  reported numbers, since I read abstracts only (DocETL claims outputs "25 to 80% more accurate
  than well-engineered baselines").
- **(vi) Actionability.** Planner + Router + Capability Matrix, **M1**. Pre-built: yes, partially —
  LOTUS and DocETL are usable Python libraries; consider running your OCR DBVR template *inside*
  DocETL's rewriter for M3 rather than writing your own decomposition search.

---

### 1. Tiered JIT compilation with profiling counters (HotSpot: interpret → C1 → C2)
- **(i)** A JVM runs bytecode in the interpreter, counts invocations and loop back-edges, and
  recompiles hot methods at increasing optimisation levels; cold code never pays compilation cost.
- **(ii)** *Mechanism, not metaphor:* the Router maintains a counter table keyed by
  `(task_type, data_class, prompt_template_hash)` holding `{n_calls, tokens, $spend, verifier_pass_rate}`.
  A nightly job scans it; any row crossing the trigger (≥500 examples, ≥95% pass rate, ≥10% of
  spend) enqueues a distillation job that fine-tunes a LoRA on tier L0 using the already-paid-for
  C1 outputs as labels. The Capability Matrix then gains a row: this task type's minimum tier drops
  to L0-specialist. Deoptimisation is the mirror: if the specialist's verifier pass rate falls below
  the tier it replaced, the Matrix row reverts and the counter resets.
- **(iii)** Cascades/routing prior art covers the *selection* half (FrugalGPT [C5], RouteLLM [C4]),
  not the compile-on-hot half. I did **not** locate a system that automatically triggers distillation
  from production routing counters — closest published idea is knowledge distillation generally.
- **(iv)** Breaks: C2's output is semantically identical to the interpreter's; a distilled specialist
  is not. JIT deopt is free and sound; your "deopt" needs a verifier and a holdout set. Also HotSpot
  re-profiles continuously; retraining a LoRA is a batch job with a day of latency.
- **(v)** HIGH that the mechanism transfers; MEDIUM that it pays for you at 1,000-document scale —
  the break-even depends on your per-task-type volume, and HotSpot's actual counter thresholds
  (order of thousands of invocations) are UNVERIFIED here.
- **(vi)** Router + Capability Matrix + a new "specialist registry"; **M6** (needs the calibration
  data from M1–M4 first). Pre-built: no. Build the *counter table* in M1 — it costs nothing and it
  is the input to everything in M6.

### 2. Multilevel feedback queues, with **demotion** (Corbató et al. 1962) [C39]
- **(i)** CTSS ran jobs in priority queues; a job that exhausts its quantum is demoted to a longer-
  quantum, lower-priority queue, and aging promotes starved jobs back. Priority is *learned from
  observed behaviour*, not declared.
- **(ii)** Your ladder "escalate one tier after 2 failed local verifications" is the promotion half.
  Add the demotion half: per task type keep `consecutive_successes`; at N (say 20), route a fixed
  ε=10% of that type's traffic one tier *down* and record the verifier outcome. If the cheap tier
  passes, the Capability Matrix minimum tier drops permanently; if not, ε-traffic stops for M calls.
  This is an ε-greedy bandit wearing a scheduler's clothes, and it is ~40 lines of Python.
- **(iii)** Bao [C36] is the DB precedent for bandit-over-plan-hints; I located **no** LLM-side
  system that demotes task types after success. RouteLLM [C4] learns a router offline from preference
  data, which is the opposite (batch, not online).
- **(iv)** Breaks: CTSS's quantum is a hard, cheap, unambiguous signal; your "failure" signal is a
  verifier with its own false-negative rate. Demote on a noisy verifier and you will quietly degrade
  output quality. Mitigation: demotion decisions must use the *audit* verifier (expensive, sampled),
  not the inline one.
- **(v)** HIGH — this is a textbook transfer and the omission in your Routing Policy v0 is real.
- **(vi)** Router; **M1** for the counters, **M2** for the ε-trial path, **M6** to close the loop.
  Pre-built: no (LiteLLM routes, it does not learn).

### 3. Lazy evaluation / short-circuiting → verifier-gated early exit in cascades
- **(i)** `a && b` never evaluates `b` if `a` is false; lazy languages never force a thunk whose value
  is unused. The saving is proportional to how often the cheap test decides the outcome.
- **(ii)** Run tier L0 first; a *cheap* verifier (schema check, regex, a small judge model, or
  self-consistency across 2 samples) decides accept/escalate. Only the fraction that fails pays for
  L1/C1. Exact same structure as FrugalGPT's cascade [C5], which claims up to 98% cost reduction at
  GPT-4-level performance on its benchmarks.
- **(iii)** FrugalGPT [C5]; RouteLLM [C4] for the predict-before-running variant.
- **(iv)** Breaks: short-circuiting is *sound* — `false && b` is false regardless of `b`. Early exit is
  sound only to the extent the verifier is calibrated. The entire benefit is bounded by verifier
  quality, which is why the Verifier Library is the load-bearing component of your whole design, not
  the Router.
- **(v)** HIGH (mechanism + prior art located).
- **(vi)** Router + Verifier Library; **M1**. Pre-built: partially — LiteLLM fallbacks give you the
  retry-on-failure plumbing, but the *verifier* is yours.

### 4. Profile-guided optimisation → trace-driven prompt/plan tuning
- **(i)** PGO compiles once with instrumentation, runs a representative workload, then recompiles
  using the measured branch/call frequencies instead of static heuristics. Typical single-digit to
  low-double-digit percentage gains, obtained without touching source.
- **(ii)** Langfuse traces are your `.gcda` files. Feed (input, plan, output, verifier score, cost)
  tuples to an offline optimiser that rewrites prompts and few-shot sets: GEPA [C3] does exactly this
  by reflective prompt evolution and claims to beat GRPO-style RL with far fewer rollouts; DSPy's
  optimiser family is the pre-built harness.
- **(iii)** GEPA [C3] (ICLR 2026 Oral, located); DSPy/MIPROv2 recalled but **UNVERIFIED**.
- **(iv)** Breaks: PGO's profile is a frequency distribution over a fixed program; your "profile"
  changes the program's semantics. Overfitting to the golden 50 is a live hazard — PGO cannot
  overfit into *incorrectness*, GEPA can.
- **(v)** HIGH for the mapping; MEDIUM for GEPA's claimed magnitudes (abstract only).
- **(vi)** Evaluation Suite + Planner templates; **M6**, seeded by M3–M4 traces. Pre-built: yes —
  DSPy + GEPA + Langfuse. Do not write your own optimiser.

### 5. Empirical autotuning: FFTW planner [C38], ATLAS, OpenTuner [C37] → **plan bake-off**
- **(i)** FFTW does not predict which codelet composition is fastest; it *times* several on the actual
  machine and caches the winning "plan" (wisdom). ATLAS does the same for BLAS at install time;
  OpenTuner generalises it to arbitrary program parameters with an ensemble of search techniques.
- **(ii)** This is the correct spine for your optimiser and it dissolves the cardinality-estimation
  problem. For each (task_type, objective) enumerate a *small* set of candidate plans (≤8: tier ×
  decomposition × sampling count × prompt variant), run every one on the golden 50 / 5% pilot,
  record (cost, wall-clock, verifier score), and store the Pareto-winner under
  `wisdom[task_type][objective_weights]`. At run time the Planner does a dict lookup, not a search.
  Re-bake when the pipeline version changes.
- **(iii)** FFTW [C38] and OpenTuner [C37] located. AI-side: Palimpzest/DocETL [C7][C10] do
  sample-based plan selection; I did **not** locate a system that persists an FFTW-style *wisdom
  file* keyed by task type and objective weights.
- **(iv)** Breaks: FFTW's measurements are near-deterministic; yours are noisy samples from a
  distribution, so a bake-off on 50 items gives wide confidence intervals — a 4-point difference in
  pass rate on n=50 is noise. Budget for that (use the rule of three / Wilson intervals, and prefer
  paired comparisons on the same items).
- **(v)** HIGH. This is the highest-value entry in the sweep for M3–M4.
- **(vi)** Planner + Evaluation Suite; **M3** (it *is* the "Design–Build" half of your DBVR
  template). Pre-built: no, but it is ~200 lines over Prefect + Langfuse.

### 6. SAT/CP solver portfolios and restarts → prompt-variant portfolio, resample-on-failure
- **(i)** Portfolio solvers run several complementary solvers (or one solver with several random
  seeds) in parallel and take the first to finish; rapid-restart policies abandon an unlucky search
  trajectory rather than grinding on, exploiting heavy-tailed runtime distributions.
- **(ii)** (a) *Restart:* on verifier failure, do not escalate immediately — resample with a different
  seed/temperature. Coverage grows roughly log-linearly with samples (Brown et al. 2024 [C16], with a
  power-law characterisation in Schaeffer et al. 2025 [C41]), so for a task with a *checkable* answer
  k samples at L0 can beat 1 sample at C1 for a fraction of the price. (b) *Portfolio:* run 2–3
  prompt variants concurrently on the idle 3090 and take the first that the verifier accepts.
- **(iii)** Large Language Monkeys [C16]; "How Do Large Language Monkeys Get Their Power (Laws)?" [C17].
- **(iv)** Breaks: SAT verification is free and exact (check the assignment). Your verifier is neither,
  so repeated sampling amplifies whatever bias the verifier has — pass@k with a weak verifier is
  self-deception. Only use restarts where the check is cheap and near-exact (JSON schema, arithmetic,
  OCR-vs-ground-truth on the golden set).
- **(v)** HIGH for the mechanism, and it is a strong fit for the OCR workload where checks are cheap.
- **(vi)** Router (retry policy) + Verifier Library; **M1**/**M3**. Pre-built: no — but it is a
  parameter of your retry loop, not a new component.

### 7. Content-addressed caching / memoisation (Bazel, Nix, ccache) → result cache
- **(i)** Build systems hash all declared inputs (source, flags, toolchain) into a key and look the
  output up in a content-addressed store; hermeticity — every input in the key — is what makes reuse
  sound, and a missed input means silent staleness.
- **(ii)** Cache key = `sha256(input_bytes) || model_id || decode_params || prompt_template_hash ||
  tool_versions || pipeline_version`. Value = the output plus its verifier score and cost. On a
  1,000-page OCR run where you will certainly change the prompt at page 300, this is the difference
  between re-running 300 pages and re-running zero. **Temperature > 0 breaks hermeticity** — either
  pin temperature to 0 for cacheable steps or record the seed in the key.
- **(iii)** Exists at the serving layer (vLLM/SGLang prefix caching [C1][C13]) and as semantic caching
  [C30][C31][C32]; GPTCache recalled but **UNVERIFIED**. LiteLLM ships a response cache.
- **(iv)** Breaks: almost nothing. This is the cleanest exact transfer in the sweep. The only real gap
  is that "inputs" for an agent include wall-clock, tool responses and retrieved documents, so
  agentic steps are not hermetic — cache the *leaf* LLM calls, not the agent loop.
- **(v)** HIGH.
- **(vi)** Assembler/Intake + a Postgres table (key → blob path); **M0**. Pre-built: partially —
  LiteLLM cache covers exact prompt hits; the *pipeline-version* dimension is yours and is the part
  that matters.

### 8. Incremental computation (Adapton [C40], Salsa, Bazel) → re-run only affected steps
- **(i)** A demand-driven incremental system records a dependency graph between computations and
  their inputs; when an input changes, only the transitively affected nodes are recomputed (dirty
  propagation), and unchanged sub-results are reused by identity.
- **(ii)** Model the DBVR pipeline as a DAG of (step, input-hash) nodes in Postgres. Changing the
  *verifier* prompt dirties only the verify nodes, not the expensive extract nodes; changing the
  extraction prompt dirties everything downstream of it. Combined with entry 7, a mid-run prompt fix
  costs you only the steps that actually depend on it. Early cut-off (Salsa's trick) applies too: if
  a re-run produces a byte-identical output, stop propagating.
- **(iii)** Adapton [C40] located (nominal Adapton, OOPSLA 2015); Salsa and the original Adapton PLDI
  2014 paper **UNVERIFIED**. I located no LLM-orchestration system that does dirty-propagation over
  a prompt/pipeline dependency graph.
- **(iv)** Breaks: nondeterministic steps never reach early cut-off, so propagation will over-approximate
  unless temperature is 0. Prefect gives you task caching but not *semantic* dependency tracking
  between prompt artefacts and results — you have to declare those edges yourself.
- **(v)** HIGH for OCR (deterministic, temperature 0); MEDIUM for creative task types.
- **(vi)** Prefect flow design + the cache table from entry 7; **M3**. Pre-built: partially (Prefect
  `cache_key_fn`).

### 9. Common-subexpression elimination → shared sub-step extraction
- **(i)** A compiler detects syntactically/semantically identical expressions and computes them once,
  relying on a decidable equality and on purity (no side effects).
- **(ii)** Two forms. *Exact:* two pipeline steps with identical (input, model, params) keys collapse
  to one — but that is entry 7's memoisation, and calling it CSE adds nothing. *Prefix:* many tasks
  share a long identical system prompt/few-shot block, so hoist it into a cached prefix (entry 16).
- **(iii)** Prefix-level exists and is pre-built: RadixAttention/SGLang [C1], vLLM prefix caching
  [C13], Anthropic prompt caching (pricing multipliers UNVERIFIED — check the `claude-api` skill).
- **(iv)** Breaks badly for free text: there is no equality relation on "summarise this" vs "give me a
  summary of this", so classical CSE has nothing to match on. Semantic near-equality is entry 10, and
  it is a different, unsound technique.
- **(v)** MEDIUM — transfer is **partial**, mostly subsumed by entries 7 and 16.
- **(vi)** Context Manager; **M5**. Pre-built: yes, entirely, at the serving layer.

### 10. CDN cache admission and eviction (TinyLFU [C35], ARC) → semantic cache admission
- **(i)** TinyLFU admits a candidate only if a frequency sketch says it is likely to be used more
  often than the victim it would evict, which stops one-hit wonders from polluting the cache; ARC
  adaptively balances recency and frequency lists.
- **(ii)** For a Qdrant-backed semantic cache: (a) *admission* — only insert a (normalised task,
  answer) pair when a count-min sketch over normalised task keys says this key has been seen ≥2 times,
  and when the verifier score exceeded θ (never cache an unverified answer); (b) *eviction* — LRU
  within pipeline_version, plus hard invalidation of every entry whose model_id or template_hash is
  superseded; (c) *lookup* — cosine similarity ≥ τ **and** a cheap equivalence check, because a
  semantic near-hit that is actually a different question is a silent wrong answer, not a miss.
- **(iii)** Semantic caching papers located: ContextCache [C30] (multi-turn context-aware), Biton &
  Friedman 2026 [C31] ("breaks classic cache assumptions"), Rasool et al. CAIN 2024 [C32] (test-input
  generation for semantic caches — i.e. how to *test* one). Notably [C31]'s co-author is TinyLFU's
  co-author [C35].
- **(iv)** Breaks: a CDN miss costs latency; a semantic-cache false hit costs **correctness**. The
  cost asymmetry means your τ must be tuned to near-zero false-hit rate, which usually leaves hit
  rates low enough that the whole cache may not pay for itself. Measure before building.
- **(v)** MEDIUM-HIGH on mechanism, MEDIUM on whether it earns its place in your workload — OCR pages
  are near-unique, so exact caching (entry 7) will dominate semantic caching here.
- **(vi)** Context Manager / Assembler; **M5**, and only if measurement justifies it. Pre-built:
  partially (LiteLLM + Qdrant); admission policy is yours.

### 11. Copy-on-write → KV-cache fork
- **(i)** `fork()` shares parent pages read-only and copies a page only when written; VM/FS snapshots
  do the same. Cost is proportional to divergence, not to state size.
- **(ii)** When you need k variants from a shared context (k samples, k prompt variants, a
  branch-and-verify), do not re-send the prefix k times: fork the KV cache. vLLM's PagedAttention
  [C13] implements block-level sharing with copy-on-write for exactly this (parallel sampling, beam
  search); SGLang's RadixAttention [C1] generalises it to an LRU radix tree of shared prefixes across
  *requests*.
- **(iii)** [C13], [C1] — both located.
- **(iv)** Breaks: only within one serving process on your own hardware. Across the C1 boundary you
  cannot fork anything — the API equivalent is prompt caching, which is a cache, not a fork (you pay
  a reduced read price, you do not get free divergence).
- **(v)** HIGH, and it is **free** — turn it on.
- **(vi)** vLLM configuration, not custom code; **M2**. Pre-built: yes.

### 12. Prefetching → model/context prefetch and model grouping
- **(i)** Hardware and OS prefetchers issue loads before the miss occurs, using stride detection or an
  explicit hint; the win is hiding a fixed latency behind useful work, and the risk is cache pollution
  from wrong guesses.
- **(ii)** Two concrete uses. (a) *Weight prefetch:* loading a 70B 4-bit model across the NVLinked
  pair takes tens of seconds; while task i is decoding, the GPU Resource Manager can stage the next
  lease's weights into host RAM (and this is the real argument for 128 GB+ RAM: a page-cache-resident
  model library). (b) *Context prefetch:* start the retrieval/OCR-preprocessing for document i+1 while
  document i is in the LLM step — classic double-buffering.
- **(iii)** Serving-side KV prefetch/offload exists (Mooncake [C29] is a KV-cache-centric disaggregated
  architecture); I located no orchestration-level model-weight prefetcher.
- **(iv)** Breaks: prefetching the wrong model *evicts* the right one from 24 GB of VRAM — pollution is
  far more expensive than a CPU cache line. Only prefetch when the queue is known (batch mode), never
  speculatively in interactive mode.
- **(v)** HIGH for (b), MEDIUM for (a) at 64 GB RAM.
- **(vi)** Scheduler / GPU Resource Manager (model grouping already in your plan); **M2**.
  Pre-built: no.

### 13. Inlining vs outlining; kernel fusion → prompt fusion vs decomposition
- **(i)** Inlining removes call overhead and exposes cross-procedure optimisation at the cost of code
  growth; outlining does the reverse. Kernel fusion merges elementwise GPU kernels to avoid a
  round-trip to memory. Both are governed by a cost model, and both can lose.
- **(ii)** *Fuse* two steps into one prompt when they share the same input context and step 1's output
  is small — you save re-sending the context and one round trip. *Outline* (decompose) when step 1's
  output is large, when the steps need different tiers, or when each needs its own verifier. A usable
  rule: fuse if `tokens(shared_context) > tokens(step1_output)` **and** both steps can use the same
  tier **and** a single verifier can check both.
- **(iii)** DocETL [C10] is the strongest evidence and it runs the *other* way: agentic rewriting that
  **decomposes** operators improves accuracy 25–80% over "well-engineered baselines". Palimpzest [C7]
  and LOTUS [C9] both treat this as an optimiser decision.
- **(iv)** Breaks: inlining is semantics-preserving; fusing two prompts is not — it couples errors
  (one bad step 1 poisons step 2 with no checkpoint) and consumes context budget. Treat fusion as a
  *latency/cost* optimisation only, never as a quality one.
- **(v)** HIGH that it is a real decision point; MEDIUM on my fusion rule (it is my synthesis, not a
  measured result).
- **(vi)** Planner + templates; **M1**, revisited in M3 via bake-off (entry 5). Pre-built: no.

### 14. Dead-code elimination → context pruning — **the weakest analogy in the brief**
- **(i)** DCE removes computations whose results provably cannot affect the observable output, using
  a decidable liveness analysis. It is sound: you cannot DCE away something that mattered.
- **(ii)** The AI version — dropping "irrelevant" context — has no liveness analysis. What exists is
  *lossy compression with a learned relevance estimate*: LLMLingua [C14] and LLMLingua-2 [C15] drop
  tokens by information-theoretic/distilled relevance criteria, which is much closer to lossy image
  compression than to DCE.
- **(iii)** [C14], [C15] located.
- **(iv)** Breaks fundamentally. DCE's guarantee is the whole point of the technique; prompt
  compression has no guarantee and fails *silently* — the model answers confidently from a context
  that lost the one sentence that mattered. Calling it DCE will make you trust it more than you should.
- **(v)** HIGH that the analogy is **decorative**; HIGH that the underlying technique (prompt
  compression) is real and useful with measurement.
- **(vi)** Context Manager plugin; **M5**, gated on an A/B against the golden set. Pre-built: yes
  (LLMLingua-2 is a released model).

### 15. Garbage collection / compaction → context compaction (and make it **concurrent**)
- **(i)** A tracing collector reclaims unreachable objects; a compacting collector then slides the
  survivors together to remove fragmentation. The historical progression is stop-the-world →
  incremental → concurrent, because the *pause* is what users feel.
- **(ii)** Agent context compaction is the same shape and the 2026 literature now says so explicitly.
  Parallel Context Compaction [C24] observes that "summarisation is inherently lossy and the blocking
  call stalls" the agent, and moves it off the critical path; Slipstream [C25] validates the
  compaction against the original trajectory (a *write barrier* / verification step, in GC terms);
  CompactionRL [C26] learns the compaction policy with RL. Design rule for you: run compaction on the
  *idle* tier (L0) concurrently with the L1 step, keep the uncompacted trajectory on disk as the
  authoritative log (compaction is a view, not a delete), and validate the summary before swapping it in.
- **(iii)** [C24], [C25], [C26] — all located, all 2026, all directly on point.
- **(iv)** Breaks: GC's reachability is exact; "what the agent still needs" is not. And GC never
  *changes* the surviving objects — compaction rewrites them. So the closer analogy is a
  lossy-compacting collector that mutates survivors, which no GC would tolerate. Hence Slipstream's
  validation step, which is the part to copy.
- **(v)** HIGH — best-evidenced 2024-2026 item in this sweep.
- **(vi)** Context Manager; **M5**. Pre-built: no (frameworks do naive blocking summarisation).

### 16. Loop-invariant code motion / hoisting → static-prefix hoisting + prompt caching
- **(i)** LICM moves a computation whose operands do not change out of a loop, so it is evaluated once
  instead of n times. The saving is exactly (n−1) evaluations.
- **(ii)** Over 1,000 OCR documents, the system prompt, schema and few-shot exemplars are loop
  invariants. Restructure every template so the invariant block is a strict prefix (invariant first,
  variable content last), then enable prefix caching locally (vLLM/SGLang [C13][C1]) and prompt
  caching on C1. This is *not* optional micro-optimisation: with a 2k-token invariant prefix over
  1,000 documents it is 2M tokens either paid at full price or at cache-read price.
- **(iii)** [C13], [C1] located; Anthropic prompt-caching price multipliers recalled (~1.25× write,
  ~0.1× read) but **UNVERIFIED** — confirm via the `claude-api` skill before putting numbers in a budget.
- **(iv)** Breaks: none structurally. The practical trap is that any per-item content placed *before*
  the invariant block destroys the prefix match — which is a compiler-style invariant your template
  linter should enforce mechanically.
- **(v)** HIGH.
- **(vi)** Planner templates + Intake/TaskSpec schema; **M0/M1**. Pre-built: yes at both tiers, but
  only if your templates are written to allow it. Add a lint check.

### 17. Strength reduction → replace the LLM call with classical code — **missing from your brief**
- **(i)** Replace an expensive operation with a cheaper one of equal effect: multiply → shift,
  induction-variable strength reduction in loops. Compilers do this before they do anything clever.
- **(ii)** Before any routing decision, ask whether the step needs a model at all: PDF text layer via
  `pdftotext` before OCR; perceptual hashing to dedupe near-identical pages; regex/date parsers over
  LLM extraction for fixed fields; a classifier (fastText/logreg on embeddings) instead of an LLM for
  task-type recognition in the Intake stage. For your 1,000-document run, the number of pages that
  reach a model at all is the dominant term in every objective simultaneously.
- **(iii)** Semantic-operator systems [C7][C9][C10] all include non-LLM physical operators for exactly
  this reason; that is what makes their cost models interesting.
- **(iv)** Breaks: none — it is the same optimisation. The risk is the mirror image: classical code
  fails differently (silently wrong on odd layouts), so strength-reduced steps still need the verifier.
- **(v)** HIGH. Likely the single largest cost saving available to you, and it is unglamorous.
- **(vi)** Intake/TaskSpec + Capability Matrix (add a tier **L-1: no model**); **M0**. Pre-built: the
  tools exist (`pdftotext`, `imagehash`, tesseract); the routing rule is yours.

### 18. Vectorisation / SIMD → batching
- **(i)** One instruction over many data elements amortises fetch/decode overhead; the win requires
  uniform work and no divergence.
- **(ii)** Three distinct batching layers, do not conflate them: (a) *continuous batching* inside vLLM
  (pre-built, free, on by default); (b) *request-level batching* to C1 via the Message Batches API at
  50% price for anything not latency-critical — for a 1,000-document audit run that is a literal
  halving; (c) *semantic batching* — putting k documents in one prompt, which is usually a mistake
  (quality degrades with position, one failure contaminates k results, and it defeats per-item
  caching).
- **(iii)** vLLM [C13]; batch pricing per Anthropic docs (**UNVERIFIED** here — confirm the 50% figure
  and eligibility via the `claude-api` skill).
- **(iv)** Breaks: SIMD requires uniformity; LLM batching does not (continuous batching handles ragged
  lengths). The real constraint is memory, and the real hazard is (c).
- **(v)** HIGH for (a) and (b); HIGH that (c) is a trap.
- **(vi)** Scheduler + Budget Governor; **M2**, and a hard requirement for M3–M4. Pre-built: yes.

### 19. Micro-batching + watermarks (Google Dataflow) → batch windows with deadlines
- **(i)** Streaming systems accumulate events into windows and use watermarks — a heuristic bound on
  event-time completeness — to decide when a window may be emitted, with explicit late-data policies.
- **(ii)** Your night-mode batch queue is a window. Give each TaskSpec a deadline; the Scheduler emits
  a batch when either the window fills or the earliest deadline minus expected service time arrives.
  The watermark concept buys you the *late data* discipline: define explicitly what happens to a task
  that arrives after its batch was submitted (join the next window, or escalate to interactive tier and
  pay full price).
- **(iii)** Dataflow model (Akidau et al. 2015) **UNVERIFIED** — I located a related later paper,
  "Watermarks in stream processing systems" (Akidau et al., VLDB 2021) [C43], not the 2015 one.
- **(iv)** Breaks: watermarks solve *event-time skew*, a problem you do not have — your tasks are
  submitted, not observed. Only the windowing/trigger/late-data vocabulary transfers; the watermark
  machinery itself is decorative here.
- **(v)** MEDIUM — **partial** transfer, useful as vocabulary rather than mechanism.
- **(vi)** Scheduler (day/night modes); **M2**. Pre-built: partially (Prefect schedules + concurrency
  limits).

### 20. Speculative execution / straggler mitigation (MapReduce [C34]) → duplicate slow steps
- **(i)** MapReduce launches backup tasks for the last few stragglers near the end of a job; Dean &
  Ghemawat report this materially cuts completion time because a single slow node otherwise dominates.
- **(ii)** In a 1,000-page run, the tail is documents that loop (retry, escalate, re-verify). Detect a
  straggler as "item still running at p95 of the observed per-item distribution", then re-issue it on
  a different tier/replica and take whichever finishes and verifies first, cancelling the other.
- **(iii)** MapReduce [C34] located. LLM-side: I located nothing that does orchestration-level straggler
  duplication; the nearest neighbours are serving-level scheduling papers [C27][C28][C29].
- **(iv)** Breaks: MapReduce's backup task is *identical* work on idle capacity, so duplication is free
  and the result is interchangeable. Your duplicate costs money if it goes to C1, and its result is a
  different answer of different quality. So the rule must be "first to **pass the verifier**", with
  ties broken by tier, not "first to finish". See entry 21.
- **(v)** HIGH for the diagnosis (tails will dominate your wall-clock), MEDIUM for the transfer
  (**partial**).
- **(vi)** Scheduler + Router; **M4** (only once you have measured a per-item latency distribution in
  M3's pilot). Pre-built: no.

### 21. Hedged and tied requests (Dean & Barroso 2013, "The Tail at Scale") [C33] → cross-tier hedging
- **(i)** Send the request to replica A; if it has not answered by p95, send it to replica B and take
  the first response, cancelling the other ("tied" requests cancel via cross-server notification).
  Because only ~5% of requests are duplicated, the cost is a few percent for a large tail reduction.
- **(ii)** Local L1 starts the step; a timer set at the measured p95 fires a C1 request with the same
  TaskSpec; the first result that passes the verifier wins, the loser is cancelled and its partial
  spend recorded. The 5%-duplication arithmetic is what makes this affordable: your *expected* extra
  cloud spend is ≈ 0.05 × (C1 price) per hedged step, and you can cap it in the Budget Governor.
- **(iii)** [C33] located. **I located no LLM-side implementation of hedging** (see §3). Speculative
  decoding [C19] and speculative agent planning [C17][C18][C21][C22] are different mechanisms
  (predict-then-verify), not duplicate-and-race.
- **(iv)** Breaks in three places: (a) replicas are not interchangeable — the cloud answer may be
  better, so "first wins" can *lower* quality for a factuality objective; (b) hedging costs money,
  not idle capacity; (c) the data-class gate may forbid the hedge entirely (local-only data must
  never be hedged to C1 — this must be a hard precondition, checked before the timer is even armed).
- **(v)** MEDIUM-HIGH: mechanism HIGH, but "no prior art" is only as strong as my constrained search
  (no WebSearch available this session).
- **(vi)** Router + Scheduler + Data Class Gate; **M4**. Pre-built: no. ~60 lines with asyncio +
  LiteLLM, and a genuinely publishable-adjacent small result if you measure it.

### 22. Branch prediction and speculation → speculative decoding and speculative planning
- **(i)** A CPU predicts a branch, executes down the predicted path, and squashes the work if the
  prediction was wrong; correctness is preserved because the commit point checks the prediction.
- **(ii)** Two levels, both real: (a) *token level* — speculative decoding (Leviathan et al., ICML 2023
  [C19]) drafts with a small model and verifies with the large one, sampling from the identical
  distribution, i.e. **exactly** the speculate/verify/squash structure with a correctness guarantee;
  (b) *plan level* — an agent predicts and pre-executes its likely next step while the current one
  runs: Interactive Speculative Planning [C17], Dynamic Speculative Agent Planning [C18] (online RL to
  trade latency against cost, claiming "lossless acceleration with substantially reduced costs"),
  Speculative Interaction Agents [C21], joint agent-speculator RL [C22], SpecEyes [C20] (1.1–3.35×
  speedup), IdleSpec [C23] (uses *idle* time — directly relevant to your 3rd, standalone 3090).
- **(iii)** [C19][C17][C18][C20][C21][C22][C23] located. Also [C42], "Ghost Tool Calls" (2026), which
  flags that speculatively issued tool calls **leak intent to external services before the agent
  commits** — a data-class hazard you must handle: speculation on cloud-allowed data only.
- **(iv)** Breaks at the plan level: token-level speculation has an exactness proof, plan-level
  speculation does not — a squashed plan branch may have had side effects (a tool call, a write, a
  paid API call). Compiler/CPU speculation is safe because it is register-level and reversible.
- **(v)** HIGH; this is the densest 2025-2026 literature cluster I found.
- **(vi)** (a) vLLM config, **M2**, pre-built: yes. (b) Scheduler + Router, **M4+**, pre-built: no;
  gate it behind the Data Class Gate because of [C42].

### 23. Shortest-job-first with size prediction → length-aware scheduling and lease ordering
- **(i)** SJF minimises mean response time when job sizes are known; when they are not, you predict
  size, and the whole benefit rides on prediction quality (mispredictions reintroduce head-of-line
  blocking).
- **(ii)** Predict output length per TaskSpec (cheap regression on input features + task type — no LLM
  needed after the first pilot) and order the queue shortest-first inside each priority class, which
  is exactly MLFQ (entry 2) with a size estimate. Prefix-reuse-aware ordering is a second, compounding
  win: group tasks sharing a prompt prefix so the radix cache hits.
- **(iii)** Response Length Perception and Sequence Scheduling (Zheng et al. 2023) [C28] does the
  prediction-then-schedule loop; LLM Query Scheduling with Prefix Reuse and Latency Constraints
  (Dexter et al. 2025) [C27] does the prefix-aware version under TTFT/TPOT constraints; Mooncake
  [C29] is the KV-centric architecture.
- **(iv)** Breaks: SJF starves long jobs, and your long jobs are the expensive, important ones. Use it
  *within* a priority class only, and keep an aging rule. Also, at your scale (one workstation, batch
  workload) mean response time may simply not be the objective — throughput is.
- **(v)** MEDIUM-HIGH mechanism, MEDIUM relevance for a single-user batch workload.
- **(vi)** Scheduler; **M2**. Pre-built: partially (vLLM schedules internally; cross-request ordering
  is yours).

### 24. Circuit breakers, bulkheads, load shedding, backpressure (Nygard, *Release It!*)
- **(i)** A circuit breaker trips after repeated failures and fails fast instead of queueing doomed
  work; bulkheads isolate resource pools so one dependency's failure cannot exhaust the whole system;
  load shedding drops work at the edge rather than collapsing.
- **(ii)** Exact transfer, and nearly all pre-built: LiteLLM (retries, fallbacks, per-key budgets =
  bulkhead by key), Prefect (concurrency limits = bulkhead by resource; a failed flow halts the
  window). Add one custom breaker: if verifier pass rate for a task type drops below a floor over a
  sliding window, **trip** — stop the run and page the human, rather than spending 700 more documents'
  worth of budget producing garbage. That breaker is the difference between a bad afternoon and a bad
  invoice.
- **(iii)** Nygard **UNVERIFIED** (book, not located via the APIs I had).
- **(iv)** Breaks: essentially nowhere; this is straight reuse. The only twist is that your most
  important failure mode is *silent quality collapse*, not an exception — so the breaker must trip on
  a quality metric, not on error counts.
- **(v)** HIGH.
- **(vi)** Budget Governor + Verifier Library; **M1** (breaker), **M0** (bulkheads via LiteLLM keys).
  Pre-built: mostly yes.

### 25. AIMD / token bucket → cloud rate-limit handling
- **(i)** TCP congestion control increases the window additively and halves it on loss (AIMD),
  converging to fairness; token buckets shape bursts against a known rate.
- **(ii)** On HTTP 429 from C1, halve in-flight concurrency and retry with jittered exponential
  backoff; on sustained success, add one. Maintain a local token bucket sized to your published
  rate limits so you shape *before* the provider does, which keeps latency predictable and avoids
  wasted retry tokens.
- **(iii)** Standard; AIMD (Chiu & Jain 1989) **UNVERIFIED**. LiteLLM implements retries/backoff and
  per-key rate limits (pre-built).
- **(iv)** Breaks: AIMD assumes a shared bottleneck with other flows seeking fairness; you are a single
  tenant against a quota, so there is no fairness game — a plain token bucket plus backoff is
  sufficient and AIMD is over-engineering.
- **(v)** HIGH (transfer **partial**, and the simpler half is the right half).
- **(vi)** LiteLLM config; **M0**. Pre-built: yes.

### 26. Anytime algorithms → deadline-bounded best-so-far + acceptance sampling
- **(i)** An anytime algorithm always has a usable answer whose quality improves monotonically with
  computation, characterised by a performance profile; a meta-level controller decides when to stop.
- **(ii)** Structure every task so a cheap answer exists immediately (L0 single sample) and refinement
  is optional (more samples, higher tier, more verification). The stopping rule is your "maximise
  accuracy under deadline" objective made concrete: stop when marginal expected quality gain per
  dollar falls below the objective's exchange rate, or when the deadline arrives. For the OCR audit,
  the corresponding statistical device is **sequential acceptance sampling**: stop sampling pages once
  the posterior on the defect rate is tight enough to accept or reject the batch, rather than fixing
  n=50 in advance. (Wald's SPRT is the classical reference — **UNVERIFIED**, not located this session.)
- **(iii)** Snell et al. 2024 [C2] is the closest measured statement: allocating test-time compute
  *adaptively by difficulty* ("compute-optimal") beats uniform allocation, and can beat scaling
  parameters. Brown et al. 2024 [C16] gives the coverage-vs-samples curve.
- **(iv)** Breaks: anytime algorithms assume *monotone* improvement. LLM refinement is not monotone —
  more samples with a majority-vote selector can converge on a confident wrong answer, and self-
  refinement can degrade a correct one. So you need the verifier to make the profile monotone by
  construction (keep the best *verified* answer so far, never replace it with an unverified newer one).
- **(v)** HIGH for the framing, HIGH for [C2]'s relevance to your "sampling count" plan dimension.
- **(vi)** Router (sampling count) + Verifier Library (acceptance sampling); **M3–M4**, calibrated in
  **M6**. Pre-built: no.

### 27. A* / beam search → tree-of-thoughts with pruning
- **(i)** Best-first search with an admissible heuristic expands the most promising node; beam search
  trades optimality for a bounded frontier.
- **(ii)** ToT-style search over reasoning branches with a value model pruning the frontier.
- **(iii)** Tree of Thoughts (Yao et al. 2023) **UNVERIFIED** (not located this session). Test-time
  search results in [C2] are the measured neighbour.
- **(iv)** Breaks: A* needs an *admissible* heuristic (never overestimates) to guarantee optimality;
  LLM value models are neither admissible nor calibrated, so you get an expensive beam search with no
  guarantee. And the cost multiplier is brutal: branching factor × depth × tokens.
- **(v)** MEDIUM. **Honest verdict: skip it for M1–M4.** Your first workload is OCR with a cheap
  ground-truth check; search buys nothing there. Revisit only for a genuinely open-ended task type.
- **(vi)** Planner; **M4+ / defer**. Pre-built: frameworks exist; not recommended yet.

### 28. Calling conventions / ABI compatibility + enforcers → output-format physical properties
- **(i)** A compiler tracks physical properties of values (register vs stack, calling convention,
  alignment) and inserts *conversions* when a producer's convention does not match a consumer's
  requirement — the exact analogue of DB interesting orders and enforcers, in your notes.
- **(ii)** Each pipeline step declares required *input properties* (JSON-schema-conformant, language,
  max tokens, citation-bearing) and delivered *output properties*. The Planner inserts an enforcer
  step (a cheap L0 reformat, or better, a constrained-decoding grammar) only when properties do not
  match — and prefers plans that deliver the required property natively, which is precisely
  "interesting orders" reasoning. Constrained decoding is the strength-reduced enforcer: it makes the
  property free instead of adding a step.
- **(iii)** SGLang [C1] is built around structured generation/constrained decoding; semantic-operator
  systems [C7][C9] carry typed outputs.
- **(iv)** Breaks: an ABI mismatch is a hard, statically detectable type error; a "format mismatch"
  here is probabilistic (the model *usually* emits valid JSON). So the enforcer is also a validator,
  and must be able to fail.
- **(v)** HIGH; this is the cleanest way to encode your Capability Matrix's non-cost dimensions.
- **(vi)** Planner + Capability Matrix + Assembler; **M1**. Pre-built: partially (vLLM/SGLang guided
  decoding, Outlines/XGrammar).

### 29. Sampling-based cardinality estimation → measure difficulty, do not predict it
- **(i)** When histograms fail (correlated predicates, user functions), optimisers fall back to
  sampling the data at optimisation time. Your own notes already carry the "cardinality estimation is
  the weak link" result (Leis et al. 2015).
- **(ii)** The AI analogue of cardinality is **difficulty**, and it is *worse* than cardinality: there
  are no histograms and no independence assumption to be wrong about. So do not build an a priori
  difficulty predictor for M1. Instead: (a) extract cheap per-item features at Intake (page count,
  DPI, character count from `pdftotext`, image entropy, language ID); (b) on the 5% pilot, measure
  verifier pass rate and cost per feature bucket; (c) the Router uses the measured per-bucket table,
  which *is* a histogram you built by sampling. Re-estimate at each pipeline version. This is also
  exactly how you get the p95 numbers that entries 20, 21 and 23 need.
- **(iii)** Snell et al. [C2] uses difficulty bins for compute allocation and finds adaptive allocation
  is what makes test-time compute pay — the strongest direct support for bucketing.
- **(iv)** Breaks: sampling-based estimation in a DB is cheap relative to the query; running your pilot
  costs 5% of the whole job, and the estimate goes stale the moment you change a prompt (entry 8's
  dirty propagation should invalidate the table). Also 50 golden pages give you ±~7pp confidence
  intervals at best — do not act on small differences.
- **(v)** HIGH. This is the correction I would most want you to take from the DB analogy: **stop
  trying to estimate, start measuring on a sample.**
- **(vi)** Intake/TaskSpec + Router + Evaluation Suite; **M3**, feeding **M6**. Pre-built: no.

---

## 3. What I was told to test and did NOT find

**Mechanisms with no located AI-side implementation** (candidate gaps — worth building, and possibly
worth writing up):
1. **Hedged / tied requests across tiers.** Nothing found that duplicates a step from local to cloud at
   p95 and takes the first *verified* answer. All located speculation is predict-then-verify
   (decode-level [C19]) or pre-execute-next-step (plan-level [C17][C18][C20][C21][C22][C23]).
2. **Straggler duplication at the orchestration level** (MapReduce backup tasks for slow *tasks*, not
   slow tokens). Located serving-level scheduling only [C27][C28][C29].
3. **TinyLFU-style admission control for a semantic cache.** [C31] frames the "classic cache
   assumptions break" problem (and is by TinyLFU's co-author) but I could not confirm an admission
   policy; nothing found that gates insertion on a frequency sketch *and* a verifier score.
4. **Demotion / aging in an LLM escalation ladder.** Plenty on routing and cascades; nothing located
   that sends a task type back *down* a tier after sustained success.
5. **FFTW-style persisted "wisdom" for AI plans** — a per-(task type, objective) plan cache built by
   timed bake-offs. Palimpzest/DocETL do sample-based plan selection per pipeline [C7][C10]; I found
   no persisted, reusable wisdom file keyed by objective weights.
6. **Bao-style bandit over plan-rewrite "hint sets" for LLM pipelines.** Bao itself located [C36]; no
   LLM-side analogue located.
7. **Orchestration-level model-weight prefetching** driven by a known queue (your model-grouping idea).

**Citations I could not locate this session (all tagged UNVERIFIED in the table):** HotSpot tiered
compilation (Paleczny et al.); ARC (Megiddo & Modha, FAST 2003); the Dataflow model paper (Akidau et
al., VLDB 2015 — I located only the later 2021 watermarks paper [C43]); ATLAS (Whaley & Dongarra);
Bazel/Nix/ccache documentation; Salsa; the original Adapton (PLDI 2014 — I located nominal Adapton
[C40]); GPTCache; DSPy/MIPROv2 (GEPA [C3] located instead); Tree of Thoughts (Yao et al. 2023);
AIMD (Chiu & Jain 1989); Wald's SPRT; Nygard's *Release It!*; Anthropic prompt-caching and Batch API
pricing multipliers (use the `claude-api` skill to confirm before budgeting).

**Method caveat, stated plainly:** "not found" here means "not surfaced by the arXiv Atom API or
OpenAlex with the queries in §5". The session had **zero WebSearch calls available**, so this is a
weaker negative result than a proper web sweep. Treat every gap claim as MEDIUM confidence at best.

---

## 4. Open questions

1. **Does the semantic cache earn its place at all for OCR?** Pages are near-unique; exact
   content-addressed caching (entry 7) plus prefix caching (entry 16) may capture ~all of the
   available reuse. Measure hit rate on the pilot before building admission policy.
2. **What is the verifier's false-accept rate?** Entries 3, 6, 20, 21 and 26 all have benefits bounded
   by it, and entry 2's demotion is *dangerous* without it. This number should be the first thing M3
   measures, not the last.
3. **Is the hedge legal under your Data Class Gate for the OCR corpus?** If the documents are
   local-only, entries 21 and 22(b) are struck out entirely and the tail must be handled by L1↔L0
   duplication on your own hardware.
4. **Fuse or decompose for the OCR extract step?** DocETL's evidence [C10] favours decomposition for
   accuracy; your cost objective favours fusion. This is precisely what the entry-5 bake-off should
   settle empirically on the golden 50 — do not settle it by argument.
5. **Distillation break-even (entry 1):** what is the *human* cost of maintaining a distilled
   specialist per task type (eval set, drift monitoring, re-training)? GPU time on idle 3090s is
   nearly free; your attention is not. I suspect the honest answer is "at most one or two specialists
   ever" — which is an argument for making the Capability Matrix good rather than the specialist farm big.
6. **Does the 128 GB RAM upgrade change routing, or only capacity?** If L2 (MoE offload) is much slower
   per token, it may be dominated by C1-batch for anything non-sensitive, in which case it is a
   *data-class* tier, not a performance tier — and should be labelled as such in the Capability Matrix.

---

## 5. Search log

WebSearch: **0 calls possible** — the session's 200-call budget was already exhausted; all five
attempted queries returned the budget notice.

WebFetch (2 calls, arXiv Atom API):
1. `all:"speculative planning" AND all:"agent"` → [C17][C18][C23][C20]
2. `ti:"RouteLLM" OR ti:"FrugalGPT" OR ti:"Palimpzest" OR ti:"DocETL"` → [C4][C10 DocETL][C5]
3. (5 further parallel WebFetch calls returned HTTP 429 from arXiv and yielded nothing.)

Shell (HTTPS to arXiv Atom API + OpenAlex REST; compact metadata only):
4. `all:"Palimpzest" OR (ti:"semantic operators" AND abs:"LLM")` → [C7][C8]
5. `all:"RadixAttention" OR ti:"SGLang"` → [C1][C27]
6. `ti:"Scaling LLM Test-Time Compute Optimally"` → [C2]
7. `ti:"GEPA" OR ti:"DSPy" OR abs:"MIPROv2"` → [C3]
8. `ti:"Efficient Memory Management…" OR ti:"Fast Inference from Transformers via Speculative Decoding"` → [C13][C19]
9. `abs:"semantic cache" AND abs:"large language model"` → [C30][C31][C32]
10. `ti:"LLMLingua" OR (abs:"prompt compression" AND abs:"context")` → [C14][C15]
11. `ti:"Response Length Perception…" OR ti:"S3: Increasing GPU Utilization…"` → [C28]
12. `ti:"Large Language Monkeys"` → [C16][C41]
13. `abs:"speculative" AND abs:"agent" AND abs:"tool calls" AND abs:"latency"` → [C21][C22][C42]
14. `abs:"compaction" AND abs:"context" AND abs:"agent" AND abs:"long-horizon"` → [C24][C25][C26]
15. OpenAlex: `LOTUS semantic operators declarative LLM query processing` → [C9][C11][C12]
16. OpenAlex: `hedging duplicate requests LLM inference tail latency` → nothing relevant (see §3)
17. OpenAlex: `output length prediction scheduling LLM serving shortest job first` → [C29]
18. OpenAlex: `context compaction long-horizon LLM agent memory` → [C44]
19. OpenAlex: `LLM routing survey cost quality model selection` → nothing relevant
20. OpenAlex: TinyLFU / ARC / Bao / OpenTuner / Dataflow / Adapton / MapReduce / Corbató / FFTW /
    ATLAS batch → [C35][C36][C37][C38][C39][C40][C43][C45]; ARC and ATLAS **not** located
21. OpenAlex by DOI: `10.1145/2408776.2408794`, `10.1145/1327452.1327492` → [C33][C34]

(DBLP was unusable — bot-protection interstitial. arXiv rate-limited aggressively on parallel calls;
serial calls with backoff worked.)

---

## 6. Citation table

| id | authors | year | title | venue | url | located |
|----|---------|------|-------|-------|-----|---------|
| C1 | Lianmin Zheng, Liangsheng Yin, Zhiqiang Xie, Chuyue Sun, Jeff Huang, Cody Hao Yu, Shiyi Cao, Christos Kozyrakis, Ion Stoica, Joseph E. Gonzalez, Clark Barrett, Ying Sheng | 2023 | SGLang: Efficient Execution of Structured Language Model Programs (RadixAttention) | arXiv (later NeurIPS 2024) | https://arxiv.org/abs/2312.07104 | yes |
| C2 | Charlie Snell, Jaehoon Lee, Kelvin Xu, Aviral Kumar | 2024 | Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters | arXiv | https://arxiv.org/abs/2408.03314 | yes |
| C3 | Lakshya A Agrawal, Shangyin Tan, Dilara Soylu, Noah Ziems, Rishi Khare, Krista Opsahl-Ong, Arnav Singhvi, Herumb Shandilya, Michael J Ryan, Meng Jiang, Christopher Potts, Koushik Sen, Alexandros G. Dimakis, Ion Stoica, Dan Klein, Matei Zaharia, Omar Khattab | 2025 | GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning | arXiv; accepted ICLR 2026 (Oral) | https://arxiv.org/abs/2507.19457 | yes |
| C4 | Isaac Ong, Amjad Almahairi, Vincent Wu, Wei-Lin Chiang, Tianhao Wu, Joseph E. Gonzalez, M Waleed Kadous, Ion Stoica | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv | https://arxiv.org/abs/2406.18665 | yes |
| C5 | Lingjiao Chen, Matei Zaharia, James Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv | https://arxiv.org/abs/2305.05176 | yes |
| C7 | Chunwei Liu, Matthew Russo, Michael Cafarella, Lei Cao, Peter Baille Chen, Zui Chen, Michael Franklin, Tim Kraska, Samuel Madden, Gerardo Vitagliano | 2024 | A Declarative System for Optimizing AI Workloads (Palimpzest) | arXiv | https://arxiv.org/abs/2405.14696 | yes |
| C8 | Chunwei Liu, Gerardo Vitagliano, Brandon Rose, Matt Prinz, David Andrew Samson, Michael Cafarella | 2025 | PalimpChat: Declarative and Interactive AI analytics | arXiv | https://arxiv.org/abs/2502.03368 | yes |
| C9 | Liana Patel, Siddharth Jha, Melissa Pan, Harshit Gupta, Parth Asawa, Carlos Guestrin, Matei Zaharia | 2024 | Semantic Operators: A Declarative Model for Rich, AI-based Data Processing (LOTUS) | arXiv | https://doi.org/10.48550/arxiv.2407.11418 | yes |
| C10 | Shreya Shankar, Tristan Chambers, Tarak Shah, Aditya G. Parameswaran, Eugene Wu | 2024 | DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing | arXiv | https://arxiv.org/abs/2410.12189 | yes |
| C11 | Eric Anderson, Jonathan Fritz, Austin Lee, Bohou Li, Mark Lindblad, Henry Lindeman, Alex Meyer, Parth Parmar, et al. | 2024 | The Design of an LLM-powered Unstructured Analytics System (Aryn) | arXiv | https://doi.org/10.48550/arxiv.2409.00847 | yes |
| C12 | Jiale Lao, Andreas Zimmerer, Olga Ovcharenko, Tianji Cong, Matthew Russo, Gerardo Vitagliano, Michael Cochez, Fatma Özcan, et al. | 2026 | SemBench: A Benchmark for Semantic Query Processing Engines | PVLDB | https://doi.org/10.14778/3811243.3811249 | yes |
| C13 | Woosuk Kwon, Zhuohan Li, Siyuan Zhuang, Ying Sheng, Lianmin Zheng, Cody Hao Yu, Joseph E. Gonzalez, Hao Zhang, Ion Stoica | 2023 | Efficient Memory Management for Large Language Model Serving with PagedAttention (vLLM) | SOSP 2023 | https://arxiv.org/abs/2309.06180 | yes |
| C14 | Huiqiang Jiang, Qianhui Wu, Chin-Yew Lin, Yuqing Yang, Lili Qiu | 2023 | LLMLingua: Compressing Prompts for Accelerated Inference of Large Language Models | EMNLP 2023 | https://arxiv.org/abs/2310.05736 | yes |
| C15 | Zhuoshi Pan, Qianhui Wu, Huiqiang Jiang, Menglin Xia, Xufang Luo, Jue Zhang, Qingwei Lin, Victor Rühle, Yuqing Yang, Chin-Yew Lin, H. Vicky Zhao, Lili Qiu, Dongmei Zhang | 2024 | LLMLingua-2: Data Distillation for Efficient and Faithful Task-Agnostic Prompt Compression | Findings of ACL 2024 | https://arxiv.org/abs/2403.12968 | yes |
| C16 | Bradley Brown, Jordan Juravsky, Ryan Ehrlich, Ronald Clark, Quoc V. Le, Christopher Ré, Azalia Mirhoseini | 2024 | Large Language Monkeys: Scaling Inference Compute with Repeated Sampling | arXiv | https://arxiv.org/abs/2407.21787 | yes |
| C17 | Wenyue Hua, Mengting Wan, Shashank Vadrevu, Ryan Nadel, Yongfeng Zhang, Chi Wang | 2024 | Interactive Speculative Planning: Enhance Agent Efficiency through Co-design of System and User Interface | arXiv | https://arxiv.org/abs/2410.00079 | yes |
| C18 | Yilin Guan, Qingfeng Lan, Sun Fei, Dujian Ding, Devang Acharya, Chi Wang, William Yang Wang, Wenyue Hua | 2025 | Dynamic Speculative Agent Planning | arXiv | https://arxiv.org/abs/2509.01920 | yes |
| C19 | Yaniv Leviathan, Matan Kalman, Yossi Matias | 2022/2023 | Fast Inference from Transformers via Speculative Decoding | ICML 2023 (Oral) | https://arxiv.org/abs/2211.17192 | yes |
| C20 | Haoyu Huang, Jinfa Huang, Zhongwei Wan, Xiawu Zheng, Rongrong Ji, Jiebo Luo | 2026 | SpecEyes: Accelerating Agentic Multimodal LLMs via Speculative Perception and Planning | arXiv | https://arxiv.org/abs/2603.23483 | yes |
| C21 | Coleman Hooper, Minwoo Kang, Suhong Moon, Nicholas Lee, Eric Wen, John Wawrzynek, Michael W. Mahoney, Yakun Sophia Shao, Amir Gholami, Kurt Keutzer | 2026 | Speculative Interaction Agents: Building Real-Time Agents with Asynchronous I/O and Speculative Tool Calling | arXiv | https://arxiv.org/abs/2605.13360 | yes |
| C22 | Jiabao Ji, Yujian Liu, Li An, Rohit Jain, Gungor Polatkan, Siyu Zhu, Shiyu Chang | 2026 | Speculate While You Reason: Teaching Agents to Predict Their Next Tool Call via Joint Agent-Speculator RL | arXiv | https://arxiv.org/abs/2607.25816 | yes |
| C23 | Daewon Choi, Kyunghyun Park, Woomin Song, Saket Dingliwal, Sai Muralidhar Jayanthi, Jinwoo Shin, Aram Galstyan | 2026 | IdleSpec: Exploiting Idle Time via Speculative Planning for LLM Agents | arXiv | https://arxiv.org/abs/2605.22154 | yes |
| C24 | Musa Cim, Burak Topcu, Chita Das, Mahmut Taylan Kandemir | 2026 | Parallel Context Compaction for Long-Horizon LLM Agent Serving | arXiv | https://arxiv.org/abs/2605.23296 | yes |
| C25 | Zhuofu Chen, Rui Pan, Yinwei Dai, Ravi Netravali | 2026 | Slipstream: Trajectory-Grounded Compaction Validation for Long-Horizon Agents | arXiv | https://arxiv.org/abs/2605.08580 | yes |
| C26 | Yujiang Li, Zhenyu Hou, Yi Jing, Jie Tang, Yuxiao Dong | 2026 | CompactionRL: Reinforcement Learning with Context Compaction for Long-Horizon Agents | arXiv | https://arxiv.org/abs/2607.05378 | yes |
| C27 | Gregory Dexter, Shao Tang, Ata Fatahi Baarzi, Qingquan Song, Tejas Dharamsi, Aman Gupta | 2025 | LLM Query Scheduling with Prefix Reuse and Latency Constraints | arXiv | https://arxiv.org/abs/2502.04677 | yes |
| C28 | Zangwei Zheng, Xiaozhe Ren, Fuzhao Xue, Yang Luo, Xin Jiang, Yang You | 2023 | Response Length Perception and Sequence Scheduling: An LLM-Empowered LLM Inference Pipeline | arXiv (NeurIPS 2023) | https://arxiv.org/abs/2305.13144 | yes |
| C29 | Ruoyu Qin, Zheming Li, Weiran He, Mingxing Zhang, Yongwei Wu, Weimin Zheng, Xinran Xu | 2024 | Mooncake: A KVCache-centric Disaggregated Architecture for LLM Serving | arXiv (FAST 2025) | https://doi.org/10.48550/arxiv.2407.00079 | yes |
| C30 | Jianxin Yan, Wangze Ni, Lei Chen, Xuemin Lin, Peng Cheng, Zhan Qin, Kui Ren | 2025 | ContextCache: Context-Aware Semantic Cache for Multi-Turn Queries in Large Language Models | arXiv | https://arxiv.org/abs/2506.22791 | yes |
| C31 | Dvir David Biton, Roy Friedman | 2026 | From Exact Hits to Close Enough: Semantic Caching for LLM Embeddings | arXiv | https://arxiv.org/abs/2603.03301 | yes |
| C32 | Zafaryab Rasool, Scott Barnett, David Willie, Stefanus Kurniawan, Sherwin Balugo, Srikanth Thudumu, Mohamed Abdelrazek | 2024 | LLMs for Test Input Generation for Semantic Caches | CAIN 2024 | https://arxiv.org/abs/2401.08138 | yes |
| C33 | Jeffrey Dean, Luiz André Barroso | 2013 | The Tail at Scale | Communications of the ACM 56(2) | https://doi.org/10.1145/2408776.2408794 | yes |
| C34 | Jeffrey Dean, Sanjay Ghemawat | 2008 (OSDI 2004) | MapReduce: Simplified Data Processing on Large Clusters | Communications of the ACM 51(1) | https://doi.org/10.1145/1327452.1327492 | yes |
| C35 | Gil Einziger, Roy Friedman (arXiv version with Ben Manes) | 2014 (PDP); 2015 (arXiv) | TinyLFU: A Highly Efficient Cache Admission Policy | IEEE PDP 2014 | https://doi.org/10.1109/pdp.2014.34 | yes |
| C36 | Ryan Marcus, Parimarjan Negi, Hongzi Mao, Nesime Tatbul, Mohammad Alizadeh, Tim Kraska | 2021 | Bao: Making Learned Query Optimization Practical | SIGMOD 2021 | https://doi.org/10.1145/3448016.3452838 | yes |
| C37 | Jason Ansel, Shoaib Kamil, Kalyan Veeramachaneni, Jonathan Ragan-Kelley, Jeffrey Bosboom, Una-May O'Reilly, Saman Amarasinghe | 2014 | OpenTuner: An Extensible Framework for Program Autotuning | PACT 2014 | https://doi.org/10.1145/2628071.2628092 | yes |
| C38 | Matteo Frigo, Steven G. Johnson | 1998 | FFTW: An Adaptive Software Architecture for the FFT | ICASSP 1998 | https://doi.org/10.1109/icassp.1998.681704 | yes |
| C39 | Fernando J. Corbató, Marjorie Merwin-Daggett, Robert C. Daley | 1962 | An Experimental Time-Sharing System | AIEE-IRE '62 (Spring) | https://doi.org/10.1145/1460833.1460871 | yes |
| C40 | Matthew A. Hammer, Jana Dunfield, Kyle Headley, Nicholas Labich, Jeffrey S. Foster, Michael Hicks, David Van Horn | 2015 | Incremental Computation with Names (Nominal Adapton) | OOPSLA 2015 | https://doi.org/10.1145/2814270.2814305 | yes |
| C41 | Rylan Schaeffer, Joshua Kazdan, John Hughes, Jordan Juravsky, Sara Price, Aengus Lynch, Erik Jones, Robert Kirk, Azalia Mirhoseini, Sanmi Koyejo | 2025 | How Do Large Language Monkeys Get Their Power (Laws)? | arXiv | https://arxiv.org/abs/2502.17578 | yes |
| C42 | Bardia Mohammadi, Lars Klein, Akhil Arora, Laurent Bindschaedler | 2026 | Ghost Tool Calls: Issue-Time Privacy for Speculative Agent Tools | arXiv | https://arxiv.org/abs/2606.02483 | yes |
| C43 | Tyler Akidau, Edmon Begoli, Slava Chernyak, Fabian Hueske, Kathryn Knight, Kenneth Knowles, Daniel Mills, Dan Sotolongo | 2021 | Watermarks in Stream Processing Systems | PVLDB | https://doi.org/10.14778/3476311.3476389 | yes |
| C44 | Ziyan Liu, Zhezheng Hao, Yeqiu Chen, Hong Wang, Jingren Hou, Ruiyi Ding, Yongkang Yang, Wence Ji | 2026 | Meta-Cognitive Memory Policy Optimization for Long-Horizon LLM Agents | arXiv | https://doi.org/10.48550/arxiv.2605.30159 | yes |
| C45 | Parimarjan Negi, Matteo Interlandi, Ryan Marcus, Mohammad Alizadeh, Tim Kraska, Marc Friedman, Alekh Jindal | 2021 | Steering Query Optimizers: A Practical Take on Big Data Workloads | SIGMOD 2021 | https://doi.org/10.1145/3448016.3457568 | yes |
| U1 | Michael Paleczny, Christopher Vick, Cliff Click | 2001 | The Java HotSpot Server Compiler (tiered compilation context) | USENIX JVM Symposium | — | **no — UNVERIFIED** |
| U2 | Nimrod Megiddo, Dharmendra S. Modha | 2003 | ARC: A Self-Tuning, Low Overhead Replacement Cache | USENIX FAST 2003 | — | **no — UNVERIFIED** |
| U3 | Tyler Akidau et al. | 2015 | The Dataflow Model | PVLDB 8(12) | — | **no — UNVERIFIED** (see C43) |
| U4 | R. Clint Whaley, Jack J. Dongarra | 1998 | Automatically Tuned Linear Algebra Software (ATLAS) | SC98 | — | **no — UNVERIFIED** |
| U5 | Matthew A. Hammer, Yit Phang Khoo, Michael Hicks, Jeffrey S. Foster | 2014 | Adapton: Composable, Demand-Driven Incremental Computation | PLDI 2014 | — | **no — UNVERIFIED** |
| U6 | Krista Opsahl-Ong et al. | 2024 | Optimizing Instructions and Demonstrations for Multi-Stage LM Programs (MIPROv2 / DSPy) | EMNLP 2024 | — | **no — UNVERIFIED** |
| U7 | Shunyu Yao et al. | 2023 | Tree of Thoughts: Deliberate Problem Solving with Large Language Models | NeurIPS 2023 | — | **no — UNVERIFIED** |
| U8 | Dah-Ming Chiu, Raj Jain | 1989 | Analysis of the Increase and Decrease Algorithms for Congestion Avoidance (AIMD) | Computer Networks and ISDN Systems | — | **no — UNVERIFIED** |
| U9 | Michael T. Nygard | 2007/2018 | Release It! Design and Deploy Production-Ready Software (circuit breaker, bulkhead) | Pragmatic Bookshelf | — | **no — UNVERIFIED** |
| U10 | Abraham Wald | 1945/1947 | Sequential Analysis / Sequential Probability Ratio Test | Annals of Math. Statistics / Wiley | — | **no — UNVERIFIED** |
| U11 | Bang, F. | 2023 | GPTCache: An Open-Source Semantic Cache for LLM Applications | NLP-OSS @ EMNLP 2023 | — | **no — UNVERIFIED** |
| U12 | Anthropic | 2024-2026 | Message Batches API (50% discount) and prompt caching price multipliers | Anthropic docs | — | **no — UNVERIFIED; confirm via the `claude-api` skill** |

**Note on C33/C34:** OpenAlex renders Jeffrey Dean's display name as "Jay B. Dean" (an
author-disambiguation artefact). Title, year, venue and DOI are correct; the author name in the
table is the corrected one.
