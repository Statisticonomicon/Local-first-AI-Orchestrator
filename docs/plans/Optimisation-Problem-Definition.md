# Optimisation Problem Definition v0

**Status:** definition, 11 September 2026. Nothing here is built beyond the enumerate-and-rank sketch in `orchestrator/capability_matrix.py`. Companion to `AI-Task-Optimisation-Build-Plan.md` (sections 5 and 6) and `AI-Task-Optimisation-Research.md` (section 3).
**Purpose:** state the decision problem precisely enough that every settable parameter has a role, every objective preset has a formula, and the solver for each problem shape is chosen on evidence rather than habit.

---

## 1. The decision, in one sentence

For a task, choose for each step a configuration (tier, model, samples, effort or decoding parameters, verifier set, transport, decomposition) from a small finite set, such that the hard constraints hold and the user's primary objective is best, using estimates that are known to be wrong by factors and improve with every run.

## 2. Decision variables (the plan space)

Per step `s` of a template's plan:

| Variable | Domain | Source of the domain |
|---|---|---|
| tier `t_s` | permitted tiers after the data-class gate and the hardware profile | Capability Matrix, profile |
| model `m_s` | routable models for `(t_s, engine)`; testing models only when deliberately allowed | `config/models.yaml`, `routing.allow_testing_models`, TaskSpec override |
| samples `k_s` | `1 .. k_max`, with `k_max` derived from the verifier's false-accept rate | Verifier Library |
| effort `e_s` (frontier tiers) or decoding parameters (local tiers) | `low .. max`; `temperature`, `min_p` where the model accepts them | model row `accepts_sampling_params`, `routing.default_effort` |
| verifier set `v_s` | screeners only; screeners plus adjudicator | Verifier Library |
| transport `b_s` | synchronous; batch (only when C1 is live and `deadline >= 1h`) | TaskSpec, models |
| decomposition `d_s` | shapes the template declares (whole; split, map, gather) | template |
| cache use | exact-hit reuse is sound and always on; not a variable | rewriter |

A plan is one assignment to all steps. After the gates, a task type has tens of plans, at most a few thousand; never the factorial space a join optimiser faces. That fact decides the solver (section 5).

## 3. Parameters (estimator inputs)

From the Statistics Store, per `(task type, tier or model, configuration, size bucket)`, each with a spread, never a point:

- cost `C` (P05, P50, P95), in the settings currency; local tiers priced by electricity, frontier tiers by list price times the exchange rate, simulated while Claude Code runs on the subscription;
- latency `L` (P05, P50, P95) and, for batch lanes, throughput at saturation from the hardware profile;
- output length (P50 for budgets, P90 for leases and deadlines);
- quality `p`: a Beta posterior on verified pass rate, updated only from audit-verifier outcomes, with hierarchical shrinkage across cells;
- verifier fidelity: `P(pass | correct)`, `P(pass | wrong)` per verifier;
- catastrophe caps and the budget price `lambda` from the Budget Governor.

Until measured, cells hold priors: the Capability Matrix ordering for quality, the hardware profile constants for latency, provider list prices for cost, each flagged `n = 0` so the planner treats them as weak.

## 4. Objectives

The TaskSpec carries one **primary** and a set of **constraints**; the value class can force the primary. Selection is **lexicographic with tolerance**: hard constraints first, then the primary, then cost, then estimated variance as tiebreaks. Weighted sums are rejected because a discrete model portfolio's cost-quality frontier is non-convex and a weighted sum cannot reach its concave parts.

| Preset | Formula (per plan `P`) | Notes |
|---|---|---|
| `min_cost` | minimise `E[C(P)]` subject to `q_lo(P) >= floor` | `floor` from the TaskSpec `min_quality` or `verification.min_pass_rate_floor` |
| `max_speed` | minimise `L_p90(P)` subject to the quality floor and the budget | uses P90, not the mean |
| `max_accuracy` (the "model power" objective) | maximise `q_lo(P)`, the lower bound of the quality posterior at `verification.audit_confidence`, subject to budget and deadline | "model power" means the *measured verified pass rate of that model in that configuration on this task type*, not a public benchmark score; before measurement, the Capability Matrix ordering is a prior with zero weight |
| `max_factuality` | as `max_accuracy`, with factuality verifiers mandatory and abstention (route to review) permitted as a plan terminal | grounding checks, semantic entropy where applicable |
| `max_creativity` | reserved; refused | no calibrated verifier exists; see the research document, section 5 |

Tolerance: two plans whose primary values differ by less than the estimator's standard error are tied and decided by the tiebreaks. This keeps plans stable (cache affinity, model residency) instead of flapping on noise.

## 5. Constraints

| Constraint | Form | Enforced by |
|---|---|---|
| data class | plans containing a cloud step are deleted before costing for `local_only`; require approval for `cloud_after_approval` | Data Class Gate, LiteLLM key |
| budget | `E[C(P)] <= min(task cap, remaining day cap, remaining month cap)`; online decisions use the price `lambda` | Budget Governor |
| deadline | `P(finish <= T) >= p`, evaluated by bootstrapping logged trajectories | Scheduler |
| quality floor | `q_lo(P) >= floor` | Verifier Library |
| hardware | co-residency and VRAM fit; lanes | Scheduler, profile |
| escalation | at most `routing.max_escalations_per_item` | Router |
| effects | only `no_external_effect` steps may be sampled, retried or hedged | TaskSpec effect types |

## 6. Solvers, chosen by problem shape

| Shape | Size | Method | Tool | Why |
|---|---|---|---|---|
| One task, choose its plan | tens to a few thousand plans | exhaustive enumeration, hard filter, lexicographic rank | plain Python (`orchestrator/capability_matrix.py` is the skeleton) | microseconds; no estimate is good enough to justify pruning |
| Many items or tasks sharing a budget or a deadline (a bulk run, a day's queue) | thousands of binary variables | **multiple-choice knapsack** as a mixed-integer linear programme: `x_ij = 1` if item `i` takes configuration `j`; maximise `sum q_ij x_ij` (or minimise `sum c_ij x_ij`) subject to `sum_j x_ij = 1`, `sum c_ij x_ij <= B`, lane time limits | **HiGHS through `scipy.optimize.milp`** (open source, already a scipy dependency; no OR-Tools) | the LP relaxation's dual on the budget row is `lambda`, the currency per unit of quality that every online decision then uses; the greedy-by-ratio heuristic is within a few percent and is the fallback when no solver is wanted |
| Continuous knobs (chunk size, overlap, retrieval k, thresholds) | a handful of dimensions | Bayesian optimisation against the golden set, offline | Optuna (TPE, Hyperband pruner) | evaluations are expensive and noisy |
| Online adaptation of a task type's plan | at most 8 arms | Thompson sampling on Beta posteriors | 50 lines or MABWiser | Bao's lesson; only with a sound verifier and volume |
| Uncertainty in every estimate | 3 scenarios per estimate (x0.5, x1, x3) | min-max regret on cost with the quality floor hard | plain Python | the Join Order Benchmark lesson: avoid catastrophic plans, do not chase the optimum |

Decision 11 September 2026: while a task type has only a few combinations of settings and values, no solver is used; enumeration and ranking suffice. The multiple-choice knapsack shape stays documented for item-level allocation under a shared budget and is built only when that case arises.

Deliberately not used: general nonlinear solvers (the objective is piecewise, estimated and stochastic), dynamic programming over the plan DAG (step quality does not compose along edges), constraint programming for the schedule (four slots), a learned end-to-end planner (no equivalence class to learn within). Each rejection is argued in the research document, sections 3 and 7.

## 7. Learning the parameters from previous runs

The "small model that learns costs" is a machine-learning model: regression with prediction intervals, trained on `plan_trace`. Costs, latencies and lengths are numbers. Decision 11 September 2026: benchmark a few algorithms by offline replay before choosing one.

| Level | What | When it applies | Guard |
|---|---|---|---|
| 0 | empirical percentiles per cell from `plan_trace` | from about 20 observations per cell | running-median correction, clamped to a factor of 3 |
| 1 | a regressor from features (input tokens, size bucket, task type, model, effort, decomposition) to output tokens, cost and latency, with prediction intervals. Candidates to benchmark: gradient boosting with quantile loss (scikit-learn `HistGradientBoostingRegressor` or LightGBM), Bayesian ridge regression, k-nearest neighbours over the feature vector, random forest with conformal intervals. Selection criteria: interval coverage at the stated level and pinball loss on held-out `plan_trace` rows, per task type | nightly retrain from `plan_trace`; M6 or when replay shows a gain over level 0 | offline replay on the outcome grid must beat level 0; otherwise it is not deployed |
| quality | Beta posterior per cell with hierarchical shrinkage, updated only from audit outcomes and the control arm | from the golden set and the pilot onwards | never updated from the inline verifier |
| difficulty | two or three buckets from a hand-written table over data features; a learned bucketer only if replay says so | M1 table; M6 learned | the control arm keeps the logs on-policy |

Where a language model belongs (and only there): task-type binding and difficulty features at intake (cheap, small, local), and planning for a novel bulk task type when the plan is amortised over many items (`planning.llm_planning_alpha`, `planning.min_items_for_llm_planning`). One user produces little data; the honest expectation is that levels 0 and the Beta posteriors carry the system through M6.

## 8. Map of every settable parameter to its role

The role decides how the future GUI groups a control and what a change means.

| Role | Meaning | Settings (registry keys) | Files |
|---|---|---|---|
| Decision variable domain | changes what the optimiser may choose | `routing.default_effort`, `routing.allow_testing_models`, `serving.local_model_l0`, `serving.local_model_l1` | `config/models.yaml` (models, statuses, tiers), `config/capability-matrix.yaml` (minimum tiers, escalation), templates (decomposition shapes) |
| Constraint | bounds the feasible set | `budget.per_task_gbp`, `budget.per_day_gbp`, `budget.per_month_gbp`, `budget.approval_threshold_gbp`, `routing.max_escalations_per_item`, `verification.min_pass_rate_floor`, `verification.audit_confidence`, `scheduler.day_start`, `scheduler.day_end` | TaskSpec `data_class`, `deadline`, `min_quality`; hardware profile lanes and VRAM |
| Estimator input | changes the numbers the optimiser reasons with | `budget.usd_to_gbp`, `budget.simulate_cloud_costs`, `routing.escalation_after_failures` (rework model), `verification.audit_max_documents` | `config/models.yaml` pricing; hardware profile throughput constants; the Statistics Store |
| Optimiser behaviour | changes how the search runs | `routing.control_arm_fraction`, `planning.llm_planning_alpha`, `planning.min_items_for_llm_planning`, `scheduler.night_window_fill` | none |
| Operational | affects execution, not the choice | `scheduler.in_flight_cap`, `serving.gpu_memory_utilization`, `serving.max_model_len`, `env.*`, `secret.*` | `.env`, Compose profiles |

Every new setting must be assigned one of these roles when it is added; the registry gains a `role` field when the GUI work starts (a lifecycle change recorded in `docs/SETTINGS.md`).

## 9. Worked shape (illustrative, values unknown until the golden set exists)

Bulk task on Build 1 with `max_accuracy`, budget GBP 5, deadline tomorrow 07:00 at `p = 0.9`:
1. Gate: `cloud_after_approval`, so cloud plans stay and are flagged for approval.
2. Domains: tiers `{L1, C2}`; models on L1 `{the bake-off winner}`, on C2 `{claude-code-fable, claude-code-opus}`; `k in {1, 3}` with `k_max` set by the screeners' false-accept rate; verifier sets `{screeners, screeners + adjudicator}`; transport synchronous (C1 dormant). About 24 plans.
3. Filter: the deadline check by bootstrapped trajectories removes `k = 3` on C2 if the P90 finish misses 07:00; the budget removes any plan whose P95 cost exceeds GBP 5.
4. Rank: by `q_lo`; ties within one standard error decided by cost, then variance.
5. Explain: the chosen plan, one alternative in a line, and the reasons, as `orchestrator explain` already prints for the tier chain.
6. Run under the control arm (2 percent random permitted plan), write `plan_trace`, refresh the cells nightly.

## 10. Definition questions, answered 11 September 2026

1. **Public-benchmark prior for model power:** yes, as an ordering only, zero weight once any local measurement exists.
2. **Tolerance on the primary objective:** one standard error of the estimate.
3. **Shared-budget allocation scope:** a user option, `optimiser.allocation_scope`, values `run` (default) or `day`. Trade-offs. *Per run:* simple and predictable; each run's cap is honoured on its own; ETAs are independent; but runs are served first come first served against the day cap, so an early low-value run can consume budget a later important one needed. *Per day:* budget is allocated across all runs of the day by value class, which is globally better; but runs arriving later force re-planning of earlier ones (churn), ETAs become interdependent, and the allocation is only as good as the day's forecast of what will arrive. Default `run`; switch to `day` only when several bulk runs routinely compete for one day cap.
4. **Currency:** a user-set text value (ISO code) and prices entered by the user in that currency; the system never converts or looks up exchange rates. Consequences, queued as registry changes (section 12): remove `budget.usd_to_gbp`; make `budget.currency` free text; rename model pricing fields to be currency-agnostic (`input_per_m`, `output_per_m`, `cache_read_per_m`, in `budget.currency`). Maintenance of prices is the user's, prompted by a dismissible reminder (section 14).
5. **Enumeration versus solver, clarified.** Two different decisions were conflated. (a) Choosing the plan for one task: the candidates are a few dozen; enumeration always. (b) Sharing one fixed budget among many items or tasks at once, where the choice for one item changes what is left for the others: enumeration explodes (choices to the power of items), so either a greedy ratio rule or a knapsack solver is needed. Question still open for the owner: should (b) be supported in v1 at all, or deferred until a real bulk run cannot afford its best plan for every item under its cap? Recommendation: defer; implement the greedy ratio rule first when the case arises; the solver only if the greedy rule is measurably short.
6. **Verified quality without a deterministic verifier:** both. A human-labelled sample is ground truth; a judge is admitted only after its two-by-two table is measured against that sample. The owner's precedent: the handwriting OCR project, where hand-corrected transcripts improved the model. Consequence: the **human correction loop is a first-class exit point** (section 13).

## 11. Why regression with prediction intervals

The planner never consumes a point estimate: budgets use the median, deadlines and leases use the ninetieth percentile, min-max regret uses a spread, and the tolerance rule (question 2) needs a standard error. A regressor that returns intervals (quantile loss, or conformal bands around any regressor) gives those quantities directly; a point regressor would have to be wrapped in a second model for the spread. Intervals also say when the model does not know: a wide band on an unseen combination (a new model, a new size bucket) tells the planner to fall back to the percentile table and to be conservative. And the reason for a regressor at all, rather than only the percentile table: the table needs about twenty observations per cell and cannot say anything about a cell it has never seen, while a regressor pools across cells through features (input tokens, model, effort, decomposition) and can estimate a model that was registered yesterday. Since models change monthly, that pooling is the point.

## 12. Queued registry and schema changes (definition only; not yet applied)

| Change | Reason |
|---|---|
| remove `budget.usd_to_gbp`; `budget.currency` becomes free text (ISO code) | answer 4 |
| model pricing fields become currency-agnostic (`input_per_m`, `output_per_m`, `cache_read_per_m`) with an `as_of` date | answer 4 |
| add `optimiser.allocation_scope` enum `run`, `day`, default `run` | answer 3 |
| add a `role` field to every setting (decision-variable domain, constraint, estimator input, optimiser behaviour, operational) | section 8 |
| add a `scope` field to every setting: `machine` (hardware profile, `serving.*`, `env.*`) or `global` (budget, routing, verification); global settings are shared across the owner's machines through git, machine settings are not | new; see criticisms in `HANDOVER.md` |
| add a tools registry `config/tools.yaml` and the tool advisor (section 15) | requirement 7 |
| add a reminders registry (section 14) | answer 4 |

## 13. The human correction loop (exit point, first class)

When the owner corrects an output by hand (as in the handwriting OCR project), the corrected output is recorded as ground truth: it joins the golden set for that task type, updates the quality posterior of the plan that produced the original, calibrates any judge used on that task type, and is available as training or few-shot data for a specialist tool (section 15). The correction interface is undecided (editor on files, Open WebUI, or a small page); it is the most valuable interface to build early because every learned quantity in sections 3 and 7 depends on labelled outcomes.

## 14. Reminders (maintenance the system cannot do itself)

Some upkeep is deliberately the user's: prices and currency, reviewing the model list against new releases, refreshing the golden set after a model change, rotating secrets. Each is a registered reminder with a text, an interval set by the user, and a dismiss action; before the GUI exists it prints at CLI start-up and in the EXPLAIN output, later it is a dismissible notification with an "x" in the GUI. Reminders never block work.

## 15. Specialist tool advisor (requirement 7, 11 September 2026)

When work is being done by a foundation or local language model that a small or tiny language model, an offline machine-learning model, or a specialist model could do as well or better and cheaper (audio transcription by Whisper is the owner's example; OCR engines, embedding models, named-entity recognisers, classifiers are others), the system should **suggest building it as a tool** and, on approval, save it in a tool repository with its registry entry, tests and a verifier.

Definition:
- A **tools registry** `config/tools.yaml`, shaped like the model registry: id, kind (`ml_model`, `cli`, `script`, `mcp`), task types served, cost profile, verifier, status (`suggested`, `building`, `active`, `retired`), and where the tool lives (the tool repo path or the MCP endpoint).
- A **catalogue of known specialists** per task type (transcription: faster-whisper; OCR: the engines already shortlisted; embeddings; entity recognition; classification), so a suggestion can name a concrete candidate rather than "something smaller".
- The **advisor rule**, from the index-advisor and tiered-JIT mappings in the research document: suggest when a catalogue specialist exists for the task type, or when `frequency x saving per call x horizon > build cost` on the Statistics Store's numbers. Suggestions appear in EXPLAIN and as a reminder; nothing is built without the owner's approval; the build runs through the Design, Build, Verify, Run, Audit template and lands in the tool repo; the tool then becomes a routable no-model or specialist tier entry, and the human correction loop (section 13) supplies its evaluation and training data.
- Decided 11 September 2026: fine-tuning a specialist on the owner's corrections is **v2**; shared-budget allocation across items (question 5b) is **v2**, greedy ratio rule first. Tools are **separate mini-projects on the `/opt/projects` drive with their own lifecycles**, referenced in place, not copied (section 15.1).

### 15.1 Tools as separate projects: referencing without breaking

The owner's tools live as projects under `/opt/projects` (`prod-*` when deployed, `dev-*` while in development) and evolve independently. Referencing them in place is not a problem **provided each registry entry pins a version and states a contract**, so that a tool changing under the orchestrator is detected rather than silently breaking it:

- **Path by name, not by prefix.** The entry names the tool (`example`); the loader resolves `/opt/projects/prod-example` or `/opt/projects/dev-example`, whichever exists, and records which. A `dev` to `prod` rename is therefore not a break; it is a status change the self-test reports.
- **Pin.** For tools with their own git repository, the commit hash. For tools without one, a content hash over the tool's entry-point files. The self-test compares the pin and fails on drift with "update the pin deliberately", which is a one-line edit after the owner has checked the tool still honours its contract.
- **Contract.** The command line, its inputs, outputs and exit codes, and a cheap smoke test the self-test can run. A tool is routable only when its contract is stated and its smoke test passes.
- **Copy and freeze only as a fallback**, for a tool without git that the owner does not want to initialise; then the copy lives under this project's `tools/vendored/<name>/` with its hash, and the self-test reports it as vendored.

Recommendation: run `git init` in each tool project that lacks one (seven of twelve on 11 September 2026). It costs nothing, makes pinning uniform, and gives each tool its own history, which the `/opt/projects` standards already expect.

**Tool creation as a subproject.** When the advisor's suggestion is approved, the orchestrator kicks off a new `dev-<tool>` project under `/opt/projects`, built through the Design, Build, Verify, Run, Audit template and held to the drive's project standards (README, user guide, handover, `.env` template, venv or stdlib-only), then registers it. That is how on-premises drudge work moves to tiny models or Python scripts over time.

## 16. Client and engine candidates on the drive

**Superstack**: an offline, single-user platform for RAG applications, open-model experiments and training small custom models on one GPU, managed through web UIs (Docker Compose, Langflow flows, a model registry, a Ragas evaluation harness, Zotero as a source). As a **client**, its flows call OpenAI-compatible endpoints, so the gateway entry point of `docs/INTERFACE.md` fits without changes to Superstack: point its endpoint at LiteLLM with a virtual key that carries its data class. As an **engine**, its training pipeline is the natural home for v2 fine-tuning of specialists. Its model registry overlaps with `config/models.yaml`; unifying them is a v2 question, not a v1 task.

## 17. The web interface (the "GUI")

Decided 11 September 2026: the graphical interface is a **small web page**, and a fat installed GUI may never be built. Definition: server-rendered pages generated from the registries (settings with their control hints, models, tools, reminders with dismiss, the EXPLAIN viewer, the corrections form of section 13), bound to `BIND_ADDR`, with a login (the tailnet is not authentication), no JavaScript build toolchain, styled with the `skins` project's themes. Technology is chosen at build time; the recommendation is Python server-side rendering (FastAPI or Flask with templates, HTMX for the few dynamic parts), which keeps the whole project in one language and one venv or container.

## 18. Notes from the owner, 11 September 2026

- Claude Code displays tokens used per step while it runs; the adapter can therefore collect per-step usage (verify the JSON stream output at M0), which is what simulated cost needs.
- Settings **should** diverge across machines where hardware differs (one RTX 2060, one with three RTX 3090, one with no GPU); the `scope` field (section 12) marks which settings are machine-specific and which are global.

## 19. Next iteration (deferred by decision)

Efficiency through tools, skills, MCP connectors and context management (compaction, memory, prompt caching, the Agent SDK) will be considered in the iteration after this one, starting from the vendor documentation index at https://platform.claude.com/docs/en/ (tool use, MCP connector, memory tool, compaction, prompt caching, Agent SDK, Skills). Nothing from that set is in the plan space above yet; when it is added, each becomes a decision variable or an estimator input under section 8.
