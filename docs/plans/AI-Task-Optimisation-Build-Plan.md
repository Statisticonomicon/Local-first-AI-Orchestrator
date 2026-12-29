# Task Optimiser for the Local-First Orchestrator: Build Plan

**Status:** Draft v0.2, 11 September 2026 (amendments in section 0a). Extends `Local-First-Orchestrator-Plan.md`; grounded in `AI-Task-Optimisation-Research.md`.
**Scope:** the parts of the orchestrator that choose *how* a task runs: intake, rewriting, plan selection, scheduling, verification, budget control and the feedback loop. It does not replace the master plan's requirements, tiers, hardware or milestones; it says what to add inside them.

---

## 0a. Amendments, 11 September 2026

Closed with the owner after this plan was written; they override the text below where it conflicts.

- **OCR is an example.** Every "OCR only" scoping (Thompson sampling at M6, GEPA at M3, the cascade-not-router rule) generalises to "the first task type with volume and a cheap deterministic verifier". Nothing is tuned to OCR in code.
- **C2 first, C1 dormant, costs simulated.** The frontier tier at first is Claude Code on the subscription. The Budget Governor computes simulated cost at API list prices from token counts reported by the Claude Code Adapter, and enforces GBP 5 per task, 20 per day, 200 per month. LiteLLM budgets guard C1 for the day it is switched on. Rewriter rule 6 (Batches by deadline) and the cache-related alarms are dormant until then.
- **Hardware profiles.** The Scheduler, Capability Matrix and tier bindings read a profile file; `dev-rtx2060` (one 6 GB GPU: L0 only, L1 falls through to C2) and `build1-3x3090` are the first two. Lanes, deployment profiles and residency logic degrade to a single card or to no card.
- **Decisions 1 to 8 of section 13** closed by recommendation: own plan table; Batches versus cache measured when C1 is live; primary plus constraints; skip semantic-router; 128 GB RAM as an M2 precondition on Build 1; golden 50 as tripwire with document-level SPRT audit; effort low or medium by default; the unverified facts of decision 8 are tracked in `HANDOVER.md`.

## 0. What we are building

A **Task Optimiser** that treats a TaskSpec the way a database treats a prepared statement: bind it to a template, apply a short list of sound rewrites, look up or enumerate fewer than twenty candidate plans, filter them on data class, deadline and budget, rank them on the user's single primary objective, run the winner under a verifier cascade, and write back what actually happened so the next lookup is better. The optimiser is classical code and tables; it calls a model at planning time only when the saving is amortised over many items.

It is deliberately **not** a Cascades memo, a learned router, a job-shop solver or a semantic cache. Each of those was evaluated and rejected for this scale in the research document.

**Definition of done (v1):**
1. Every task runs under a logged plan with an `EXPLAIN` record: rules fired, estimates, plan chosen, one named alternative.
2. The cascade rule, the sampling controller, the verifier 2x2 tables and the budget virtual queue are in code and exercised by the OCR workload.
3. Estimated versus actual cost, latency and output length are within the accuracy targets of the master plan's KPIs after the pilot, and the audit reports a document-level Clopper-Pearson bound.
4. The control arm, the canary and the breaker are live, and a deliberately lenient verifier is caught by them in a test.

---

## 1. Architecture

```mermaid
flowchart LR
  TS["TaskSpec<br/>(objective, constraints,<br/>data class, value class)"] --> IN["Intake<br/>bind to template<br/>corpus statistics<br/>difficulty bucket"]
  IN --> RW["Rewriter<br/>sound rules only"]
  RW --> PL["Plan Table<br/>enumerate and rank<br/>EXPLAIN"]
  PL --> SCH["Scheduler<br/>two lanes, residency,<br/>deployment profiles"]
  SCH --> EX["Executor<br/>LiteLLM to vLLM / C1 / C2"]
  EX --> VF["Verifier cascade<br/>screeners then adjudicator<br/>sampling controller"]
  VF -->|fail, once| PL
  VF -->|pass| ASM["Assembler"]
  VF --> TR["plan_trace"]
  TR --> ST["Statistics Store<br/>nightly aggregate"]
  ST --> PL
  GS["Golden set + pilot<br/>(the ANALYZE job)"] --> ST
  BG["Budget Governor<br/>virtual queue, admission,<br/>caps, breaker"] -.-> PL
  BG -.-> SCH
  DC["Data Class Gate"] -.-> PL
  DC -.-> EX
```

How it lands in the master plan's components:

| Master-plan component | What this plan adds |
|---|---|
| Intake and TaskSpec | objective, constraints, value class, effect type, deadline as a service level, lane, template id; the zero-LLM statistics pass; difficulty buckets |
| Planner and templates | the sound-rule rewriter and template linter; the plan table; enumerate-and-rank; `EXPLAIN` |
| Router and Capability Matrix | rows keyed on (base model, adapter, quantisation) with `accepts_sampling_params`, effort column, measured throughput constants; the cascade rule hard-coded per route |
| Scheduler and GPU Resource Manager | two lanes by card, in-flight cap, queue sort key, residency lookahead, day and night deployment profiles, drain-to-boundary, night dispatcher, preprocessing lane |
| Budget Governor and Data Class Gate | LiteLLM budgets as backstop; the virtual queue price; the admission function; catastrophe caps; the CUSUM breaker |
| Verifier Library | screener-then-adjudicator ordering; 2x2 tables via defect injection; the sampling controller; the refinement-loop constructor; SPRT audit |
| Evaluation Suite | golden set as optimiser input; outcome grid; replay harness; nightly canary; GEPA and Optuna jobs |
| Assembler and Handover writer | prompt layout with invariant prefix first; cache keys with the version vector; idempotency keys |

---

## 2. TaskSpec v0: the declarative input

The TaskSpec is the SQL of the system. If a field is not declared here, the optimiser cannot optimise for it.

```yaml
task_id: uuid
task_type: ocr_document | config_file | small_code_change | codebase_audit | summary | research | chat_turn
template_id: dbvr_ocr_v3            # explicit binding; the primary path
inputs: [...]                        # content hashes, never inline blobs
data_class: local_only | cloud_allowed | cloud_after_approval
value_class: throwaway | useful | important | critical   # selects the objective preset, never scales it
objective:
  primary: min_cost | max_speed | max_accuracy | max_factuality | max_creativity   # max_creativity reserved, rejected at v1
  constraints:
    max_cost_gbp: 12.00
    deadline: {by: 2026-09-13T07:00, p: 0.9}          # service level, not a hard time
    min_quality: {metric: audit_pass_rate, bound: 0.98, confidence: 0.95}
lane: interactive | batch
steps:                                # filled by the template; each step carries
  - id: extract
    effect: no_external_effect | reads_fs | writes_fs | network | destructive
    preempt_granularity: item          # only here may the scheduler checkpoint
constraints_checks: [...]             # integrity checks the Verifier Library compiles to code
overrides: {tier: local | opus | fable}   # user tags, always within data_class
version_vector: {model_ids: {}, prompt_hashes: {}, decode_params: {}, verifier_versions: {}, tool_versions: {}}
```

Rules the schema enforces:
- `value_class` maps to a preset: `throwaway` forces `min_cost` with one local sample; `critical` forces `max_accuracy` using the lower confidence bound on quality. No exchange rate between money and quality is ever invented by the user.
- `max_creativity` is accepted by the parser and rejected by the Planner with an explicit "unimplemented" error. Nothing in v1 pretends to optimise it.
- A step with any effect other than `no_external_effect` cannot be sampled, retried or hedged without an idempotency key and a sandbox.

---

## 3. Operators and templates

Five semantic operators, matching the DB community's algebra so their rewrite catalogues can be mined:

| Operator | Classical form (no model) | Model form |
|---|---|---|
| filter | metadata, regex, text-layer statistics, small classifier | semantic predicate |
| map / extract | pdftotext, parsers, checksums | vision model, extraction prompt |
| reduce | any distributive or algebraic aggregate runs in Python at zero tokens (counts, sets, ranges, typed records) | holistic summary only |
| verify | field regex, checksums, dual-engine diff, schema validation | judge, self-verification with a measured 2x2 table |
| assemble | deterministic merge, index, handover | none |

Templates (QuickTask, CodebaseAudit, DBVR) are plan skeletons with rewrite-eligible slots. Each template ships with its plan-table rows and a linter that asserts the invariant prompt prefix is byte-identical and longer than the target model's minimum cacheable length.

---

## 4. Rewriter v0 (sound rules, ordered, one pass)

1. **Constraint checks to code.** Compile `constraints_checks` into deterministic verifiers; compute derived fields in Python.
2. **Strength reduction.** Where a classical guard says the item is born-digital or otherwise deterministic, route to the no-model tier (OCRmyPDF skip-text plus a dictionary-coverage score; regex; hashing).
3. **Invariant prefix hoisting.** Emit prompts as an ordered list of (module id, content hash, byte range), invariant modules first; place cache breakpoints; lint.
4. **Constrained decoding.** Any structured output uses vLLM guided JSON or Anthropic structured output; a free-form reasoning field precedes the constrained fields.
5. **Exact memoisation.** Prefect `INPUTS + TASK_SOURCE` minus (trace id, attempt, seed) with model id, decode params, template hash and tool versions passed as explicit parameters; LiteLLM exact cache for leaf calls; no-cache inside a k-sample set; writes gated on verifier pass.
6. **Batch tier by deadline.** `deadline.by` at least one hour away and `lane: batch` routes C1 work to Message Batches through LiteLLM's Anthropic pass-through.

Anything else (compression, pruning, fusion, k-item packing, self-consistency, retrieval versus long context) is a plan alternative, not a rewrite, and enters only through the plan table with a measured golden-set delta.

---

## 5. Statistics Store and `plan_trace`

One Postgres aggregate, refreshed nightly from Langfuse and the LiteLLM spend log:

```
stats(task_type, tier, size_bucket, version_vector_hash) ->
  cost_gbp{p05,p50,p95}, latency_s{p05,p50,p95}, output_tokens{p50,p90},
  pass_alpha, pass_beta            # Beta posterior on verifier pass
  n, last_refreshed
```

One `plan_trace` row per task: estimated and actual tokens, latency, cost, GPU-seconds, output length; plan id; difficulty bucket; rules fired; verifier outcome; the arm the table would have chosen; whether the item was in the control arm. Corrections are running medians of actual over estimate per bucket, applied only after 20 observations, clamped to a factor of 3.

The golden set and the pilot are the `ANALYZE` job: they seed the Betas and the percentiles, are versioned, and are re-run when a model snapshot changes. Fifty golden items give about plus or minus 8 to 10 points at a pass rate near 0.9, so they detect regressions and seed priors; they cannot pick between two prompts that differ by 3 points.

---

## 6. Plan selection

```
plans = template.enumerate(task)                 # tier x samples x verifier x effort x batch-or-sync; under 20
plans = [p for p in plans if gate.allows(p, task.data_class)]           # cloud plans deleted, not penalised
plans = [p for p in plans if p90_finish(p) <= task.deadline.by]          # bootstrap of pilot trajectories
plans = [p for p in plans if p.cost_p95 <= min(task.max_cost, governor.allowance())]
ranked = sort(plans, key=(primary_objective, cost_p50, quality_variance))
explain(task, ranked[0], ranked[1] if trade_off(ranked[0], ranked[1]) else None)
plan_table.write_back(task.signature, ranked[0])  # only after it beats one alternative on the golden set or via the control arm
```

**Cascade rule, per route, evaluated as a spreadsheet at design time and hard-coded:** run the cheap tier first iff
`c_cheap + c_verify + f x (1 - p) x C_bad < p x C_expensive`, where p is the Beta mean per (task type, bucket) and f the verifier's measured false-accept rate. One escalation per item; the escalation target is the next tier by measured cost per verified item, not by tier label.

**Sampling controller:** Adaptive-Consistency on routes with exchangeable draws; stop when the modal answer class is near-certain; N_max derived from the verifier's false-accept rate against the per-item error budget.

**Prompt-bug discriminator:** if all k samples fail the same structural check, treat it as a prompt or template bug and do not escalate.

**Budget Governor:** LiteLLM `max_budget`, `budget_duration`, `soft_budget` and per-key rpm/tpm are the backstop. On top: a virtual queue `Q` decremented every hour by `budget / hours_remaining` and incremented by observed spend; each cloud decision minimises `V x (-quality) + Q x cost`, so `Q` is the price lambda. At the soft threshold an admission function returns defer (to Batches or the night window), degrade (lower tier, fewer samples), refuse, or ask (approval pause). Hard caps per run: cloud tokens, documents, escalations per item, agent wall-clock and a no-progress detector.

---

## 7. Runtime

**Scheduler.** Two static lanes in Prefect: interactive on the standalone GPU, batch on the NVLink pair. In-flight cap at the measured throughput knee so vLLM's own queue holds one or two requests. Queue sort key (model id, template hash, difficulty rank). Residency by lookahead over the queue (group by model, evict by furthest next use). Two deployment profiles: night (one engine per card, documents partitioned) and day (tensor parallel over the NVLink pair, third card standalone); switch by draining to a boundary. A preprocessing lane runs two or three documents ahead of the GPU lane. Per-item timeout at P95 cancels and re-queues once at the next permitted tier. Night dispatcher sizes admitted work to about 70 percent of the window from bootstrapped pilot durations and defers the rest by value class.

**Caching layers.** Exact result cache (Prefect and LiteLLM) with the version vector in the key; vLLM prefix cache (assert on `prefix_cache_hits / prefix_cache_queries`); Anthropic prompt cache (assert `cache_read_input_tokens > 0`; caches are model-scoped, so an escalation pays a cold cache; Haiku 4.5 needs a 4096-token prefix). No semantic cache in v1.

**Speculation.** vLLM n-gram prompt-lookup on copy-heavy text routes at low batch only.

**Approvals.** An approval gate releases the GPU lease, checkpoints, and re-acquires; pre-authorised envelopes make the common case non-blocking; the deferred set is excluded from ETA arithmetic and reported as outstanding.

---

## 8. Feedback loop

1. `plan_trace` written for every task, including successes.
2. Nightly aggregate refresh of the Statistics Store.
3. **Control arm:** at least 2 percent of items get a random permitted arm, logged with the table's choice and the audit outcome. Its pass stream feeds a one-sided CUSUM that trips the breaker. This is the lenient-verifier detector and the only sound training data a future learned router could use.
4. **Canary:** ten fixed golden items per tier nightly under greedy decoding, byte-for-byte diff, alert on any character-error-rate change. Detects silent provider-side model swaps.
5. **Outcome grid:** golden 50 x every tier at M0, stored with outcome, cost, latency, plan id; every routing policy is reported as the fraction of the single-best-to-virtual-best gap it closes, with a paired interval, on offline replay.
6. **Prompt and knob tuning at M3:** BootstrapFewShot baseline, then `dspy.GEPA` on OCR extraction with a 30/10/10 split accepted on the held-out 10; one Optuna study per route over at most four numeric knobs, three seeds, 15 sequestered documents.
7. **M6 only:** Thompson sampling over at most 8 plan hints for OCR (sound verifier plus volume); epsilon-demotion trials of the tier floor on audit evidence; a difficulty estimator only if replay on the outcome grid beats the hand-written table.

---

## 9. Build versus buy

| Component | Decision | Specific |
|---|---|---|
| Gateway, fallbacks, cooldowns, budgets, rate limits, exact cache, Batches pass-through, context-window pre-check, prefix affinity | ADOPT | LiteLLM Proxy; `custom` routing strategy as the hook |
| Flow engine, retries, concurrency limits, result cache | ADOPT | Prefect 3 cache policies with subtraction; verify pause-for-input |
| Local serving, prefix cache, chunked prefill, guided decoding, n-gram speculation, sleep mode | ADOPT | vLLM; verify priority scheduling locally; 128 GB RAM is a precondition for cheap model switching |
| Born-digital detection, text statistics | ADOPT | OCRmyPDF, pdfplumber |
| Prompt compilation | ADOPT at M3 | DSPy with GEPA; BootstrapFewShot baseline |
| Numeric tuning | ADOPT at M3 | Optuna |
| Traces, scores, datasets | ADOPT | Langfuse |
| Rewrite catalogues, cost-model design, validation prompts | MINE | Palimpzest and Abacus, DocETL and MOAR, LOTUS, TensorZero (archived) |
| Classifier front-end and semantic cache | TRIAL at M2 | vllm-project/semantic-router v0.3, only if it sits behind LiteLLM cleanly |
| TaskSpec, Data Class Gate, Intake statistics, difficulty buckets | BUILD | Python, Pydantic |
| Rewriter and template linter | BUILD | about 200 lines |
| Plan table, enumerate-and-rank, EXPLAIN | BUILD | about 100 lines plus YAML rows |
| Statistics Store, `plan_trace` | BUILD | Postgres, one nightly Prefect flow |
| Verifier Library: screeners, adjudicator hook, 2x2 tables, defect injection, sampling controller, refinement-loop constructor | BUILD | about 600 lines |
| Cascade controller | BUILD | about 150 lines |
| Budget Governor: virtual queue, admission function, caps, breaker | BUILD | about 200 lines |
| Scheduler: lanes, cap, sort key, residency lookahead, profiles, night dispatcher, timeout-escalate | BUILD | about 400 lines over Prefect primitives |
| Audit: SPRT with document units, Clopper-Pearson reporting | BUILD | about 100 lines |
| Canary, control arm, outcome grid, replay harness | BUILD | about 300 lines |
| CP-SAT, HEFT, learned router, semantic cache, MoA, CoVe, distillation job | DO NOT BUILD | see the research document's dropped list |

Line counts are inferences for sizing, not estimates to hold anyone to.

---

## 10. Interfaces

*Amendment 11 September 2026:* the contract is now `docs/INTERFACE.md` (entry and exit points, settings and jobs interfaces, integration of external stacks, change policy); every tunable is declared in the settings registry (`orchestrator/settings.py`, documented in the generated `docs/SETTINGS.md`), models in `config/models.yaml`. The text below is the original sketch.

**Human.**
- Chat tags map to TaskSpec fields: `#local` and `#opus` set overrides; `#cheap`, `#fast`, `#accurate`, `#factual` set the primary objective; `#critical` and `#throwaway` set the value class. Anything unset takes the template's default.
- An `EXPLAIN` card before any approval: plan, tier per step, estimated cost range, P90 finish time, rules fired, and at most one alternative in one line ("Sonnet 5 instead: +GBP 12, about 2 points better on the golden set").
- Approvals are a queue in the Prefect UI with pre-authorised envelopes; the deferred set is listed, not blocking.
- Grafana panels added: prefix-cache hit ratio, `cache_read_input_tokens == 0` count, vLLM preemptions per hour, control-arm CUSUM, virtual-queue price, spend per task and tier, local share.

**System.**
- Task API and CLI accept the TaskSpec YAML above; the same schema is what Open WebUI's plugin emits.
- LiteLLM config: per-data-class virtual keys (the local-only key lists no cloud models), per-key budgets and rate limits, `drop_params=false`, tag routing, Anthropic pass-through for Batches.
- Prefect: one flow per job with items mapped inside; concurrency limits `gpu-pair`, `gpu-2`, `cloud-c2`, `cloud-c1`; cache policies per task; the nightly aggregate, canary and audit flows.
- vLLM: two profile files (day, night); prefix caching and chunked prefill on; n-gram speculation per route; sleep mode when RAM allows.

---

## 11. Milestone additions

| Milestone | Add | Acceptance |
|---|---|---|
| M0 Foundations | TaskSpec v0 with objective, constraints, value class, effect type, lane, template id; version vector on every artefact; Statistics Store schema; Data Class Gate at the LiteLLM key; the tag table; the outcome grid job; `cache_read_input_tokens` alarm; effort column in the Capability Matrix; measure cold vLLM start, sleep wake and NVMe throughput; record the "do not patch vLLM" decision; verify Prefect pause-for-input and vLLM priority scheduling | A local-only TaskSpec cannot reach a cloud model; golden 50 x tiers grid exists; measured load times recorded |
| M1 Quick-task loop | Rewriter rules 1 to 5 and the linter; plan table with two difficulty buckets; enumerate-and-rank with EXPLAIN; cascade rule per route from the design spreadsheet; sampling controller; verifier 2x2 tables by defect injection; VOI spreadsheet; virtual queue and admission function; catastrophe caps; control arm; canary; `plan_trace` | Forced verifier failure escalates exactly once with a logged reason; a deliberately lenient verifier trips the CUSUM in a test; EXPLAIN present on 100 percent of tasks |
| M2 Scheduler and batching | Two lanes by card; in-flight cap at the measured knee; queue sort key; residency lookahead; day and night profiles with drain-to-boundary; preprocessing lane; timeout-then-escalate; Batches accumulator through pass-through; ETA and deadline check by trajectory bootstrap; rewriter rule 6 | Interactive P95 time-to-first-token holds while the batch lane is saturated; prefix-cache hit ratio above a set floor; a Batch is submitted and reconciled with spend attributed |
| M3 DBVR and pilot | Random stratified pilot sized per estimand; Beta posteriors fitted from it; min-max regret over three scenarios; SPRT audit design with document units; GEPA on OCR extraction; Optuna on at most four knobs; Batches-versus-cache measured fork | Pilot-derived P90 ETA within the KPI; audit plan's operating characteristic curve documented; GEPA acceptance on the held-out 10 |
| M4 Full run | Nothing new; the run exercises everything above | Audit bound reported at document level with Clopper-Pearson; control arm and canary ran nightly |
| M5 Context manager | Prompt as modules; semantic entropy on free-text routes; CRAG-shaped retrieval coverage check; compaction off the critical path with validation | As in the master plan |
| M6 Calibration | Thompson sampling over at most 8 hints for OCR; epsilon-demotion trials; difficulty estimator only if replay says so; the (bucket x size) plan heatmap for inspection | Policy reported against single-best and virtual-best with a paired interval |

Effort (inference, one person with AI assistance): M0 additions about 2 days; M1 about 5 days; M2 about 5 days; M3 about 4 days plus GPU nights. Confidence: low; the master plan's own budgets remain authoritative.

---

## 12. Silent failure modes and their detectors

| Failure | Why silent | Detector |
|---|---|---|
| Lenient verifier accepts wrong outputs | Cheap, fast, every metric looks green | Control-arm audit stream with CUSUM; defect-injection negatives |
| Cache poisoned by one wrong accepted answer | Served forever at zero cost | Verifier-gated writes; version vector; time box |
| Model snapshot changed under the same name | Statistics silently stale | Nightly canary diff |
| Escalation ratchets upward, spend grows | Each step individually justified | Consecutive-success counters; epsilon-demotion at M6; monthly local-share KPI |
| Learned router trained on its own logs | Confounded, looks accurate offline | Control arm from M1; SBS/VBS reporting on replay |
| Estimates wrong by 3x, plan still "optimal" | Point estimates hide variance | Three scenarios and min-max regret; P90 deadlines; hard caps |
| Prompt-formatting change moves accuracy | Looks cosmetic | Every empirical rule needs a paired golden delta; template hash in the version vector |
| Deep vLLM queue reorders work | Engine looks busy and healthy | In-flight cap; preemptions-per-hour panel |
| Cascade forfeits prompt cache | Each tier's call looks normal | `cache_read_input_tokens == 0` alarm |
| Agent step retried with side effects | Retry policy looks correct | Effect typing; idempotency keys |

---

## 13. Open decisions

Numbered, with a recommendation each. These extend the master plan's list.

1. **Own plan table versus adopting Palimpzest or DocETL as the document-pipeline optimiser.** Trade-off: they carry mature rewrite catalogues and sampling-based cost-quality estimation but call hosted APIs and do not model GPU residency or data classes. *Recommendation:* own thin plan table for v1; mine their catalogues; trial DocETL at M3 for the extraction stage only if it runs through LiteLLM and respects the data-class key.
2. **Batches versus prompt caching for the C1 audit.** Trade-off: 50 percent discount versus best-effort cache hits and no pre-warm inside a batch. *Recommendation:* measure both on the pilot's audit sample at M3 and hard-code the winner per route.
3. **Objective representation.** Primary plus constraints (lexicographic) versus weights. *Recommendation:* primary plus constraints; the evidence that weighted sums lose plans on a discrete portfolio is standard multi-objective theory.
4. **semantic-router in front of vLLM.** *Recommendation:* trial at M2 only if it deploys behind LiteLLM; otherwise skip; its semantic cache is not needed by this workload.
5. **RAM upgrade timing.** Sleep-mode model switching needs CPU RAM at least the weight size. *Recommendation:* treat 128 GB as an M2 precondition, not only an L2 enabler; until then keep one resident model per card and switch only at the day/night boundary.
6. **Golden set and audit sizes.** *Recommendation:* keep the golden 50 as a regression tripwire; audit by document-level SPRT truncated at 100 documents per stratum; report Clopper-Pearson; do not claim a 1 percent bound without about 300 audited pages or a sequential test.
7. **Effort defaults on C1.** *Recommendation:* low or medium per route with escalation earned by a failed verification; measure Opus 5 at low effort against the local-then-cloud cascade, since model-scoped caches can erase the cheap-first saving.
8. **Verification of load-bearing unverified facts before M0 closes:** vLLM priority scheduling and sleep-mode semantics on the installed version; Prefect pause-for-input; current Anthropic prices and minimum cacheable prefixes; whether LiteLLM's pass-through carries Message Batches with spend tracking.

---

## 14. Names to remember

- **TaskSpec:** the declarative task; carries objective primary, constraints, data class, value class, effect type, lane.
- **Plan table:** rows keyed by (task type, difficulty bucket, objective) giving the plan; the prepared-statement cache.
- **Statistics Store:** per (task type, tier, size bucket) percentiles and Beta pass posteriors; the catalog.
- **`plan_trace`:** one row per task with estimates, actuals, rules fired, verifier outcome, control-arm flag; `EXPLAIN ANALYZE`.
- **Golden set:** 50 stratified reference items; the `ANALYZE` input, not QA.
- **Outcome grid:** golden set x every tier; the private routing benchmark.
- **Cascade rule:** `c_cheap + c_verify + f(1-p)C_bad < pC_expensive`.
- **Sampling controller:** Adaptive-Consistency; stop when the modal answer is near-certain.
- **Screener, adjudicator:** one-sided cheap checks that only flag; the one verifier allowed to reject.
- **Virtual queue Q:** the budget price lambda from Lyapunov drift-plus-penalty.
- **Control arm:** 2 percent random permitted arm; the lenient-verifier detector.
- **Canary:** ten golden items per tier nightly, byte-for-byte diff.
- **Version vector:** model id and snapshot, prompt hash, decode params, verifier version, tool versions, data class.
- **Lanes:** interactive on the standalone GPU, batch on the NVLink pair.
- **Deployment profiles:** day (tensor parallel on the pair) and night (one engine per card).
- **SPRT:** Wald's sequential test for the audit, document as the unit.
