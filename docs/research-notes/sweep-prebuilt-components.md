# Sweep: pre-built components for the Local-First Orchestrator
### Lens — inventory, 2026 status, fit verdict, build-vs-buy
Date: 2026-09-11 · Author: sweep subagent · Status: DRAFT-FINAL

> **Budget note, read first.** I was given 12 web tool calls. The first five WebSearch
> calls were **refused by the harness** — this session had already consumed its
> 200-search quota before I was spawned (`this session has used its web search budget
> (200 of 200 WebSearch calls)`). I therefore had **7 usable calls**, all WebFetch, and
> spent them on the seven items where being wrong would change a build decision. One
> further authoritative source was obtained **without** a web call: the bundled
> `claude-api` skill (cached 2026-06-24), which is Anthropic-maintained and is the
> source for every Anthropic number below. Everything else is tagged **UNVERIFIED**.
> Do not treat UNVERIFIED items as false — treat them as "a downstream verifier must
> check this before it goes in a design doc".

---

## 1. Executive findings (10 bullets)

1. **TensorZero is archived.** `github.com/tensorzero/tensorzero` was **archived on
   2026-06-12** and is read-only (Apache-2.0, 11.7k stars, 4,100 commits). The brief
   lists it as a candidate; it is now a **code-quarry, not a dependency**. Its five-part
   decomposition (gateway / observability / evaluation / optimization / experimentation)
   is still the single best published blueprint for exactly the layer you are building,
   and it explicitly shipped **best-of-N and mixture-of-N inference-time optimisation**
   plus a feedback→optimisation flywheel. Read the design, do not adopt the binary.
   **AVOID (as a dependency) / MINE (as a design source).**
2. **Two academic systems already are "a query optimiser for AI tasks", and they are
   alive.** **Palimpzest** (MIT, MIT-licensed, CIDR 2025) ships **Abacus**, an explicitly
   *cost-based optimizer for semantic operator systems* (arXiv:2505.14661, 2025).
   **DocETL** (UC Berkeley EPIC, MIT-licensed, VLDB 2025) ships an **agentic rewrite
   optimiser** — "swapping models, rewriting prompts, decomposing operations, and
   replacing subtasks with code" — with a 2026 successor, **MOAR: Multi-Objective
   Agentic Rewrites (VLDB 2026)**. Your "plan optimiser" component is not greenfield.
   The honest framing: **you are building the scheduler, budget governor and data-class
   gate that they lack, around an optimiser they already have.**
3. **The brutal one: a Cascades/Volcano memo is the wrong shape for M0–M4.** Your first
   workload is one template (OCR DBVR) over one corpus. The plan space is roughly
   *models(4–6) × decomposition(2–3) × sampling k(1,3,5) × verifier(2–3) × decoding(2)*
   ≈ **100–300 plans, fully enumerable offline**. A DP/memo search buys nothing when
   exhaustive enumeration on a 50-page golden set is affordable. What you actually need
   from the DB playbook at this stage is the **cost model and the statistics store**,
   not the enumerator. Build the memo at M6 or never; build the stats store at M0.
4. **Cardinality estimation's true analogue is *difficulty/quality estimation*, and it is
   the weak link here too** — for the same structural reason Leis et al. found in JOB:
   errors compound multiplicatively through a plan, and the optimiser is only as good as
   its estimates. Concretely: predicting "will Qwen-VL-at-L1 get this page right?" is
   harder than predicting the cost of running it. Spend disproportionate effort here
   (calibrated per-page difficulty features: DPI, skew, glyph density, language ID,
   table-ness) and treat everything upstream of it as plumbing.
5. **vllm-project/semantic-router is real, current and the closest off-the-shelf fit to
   your Router + Capability Matrix.** Apache-2.0, **v0.3 "Themis: From Signals to
   Stateful Production Routing" released 2026-06-05**, 5.7k stars / 933 forks, with
   ONNX/candle/OpenVINO/NLP bindings, a semantic cache, tool selection, and a dashboard.
   It routes on "request signals, user preferences, and application policies" across
   heterogeneous compute (GPU/edge/cloud) and data location. **TRIAL** — the classifier
   + policy front-end is what you would otherwise hand-build; the risk is that it is an
   Envoy-ExtProc-shaped deployment sitting beside, not behind, LiteLLM.
6. **LiteLLM gives you more of the optimiser's *mechanism* layer than you think, for
   free.** Verified strategy names: `simple-shuffle` (default, weighted), `least-busy`,
   `latency-based-routing`, `cost-based-routing`, `rate-limit-aware` and
   `rate-limit-aware-v2`, plus tag-based routing. Also `enable_pre_call_checks`
   (**filters deployments by context window** — this is your "decompose if over local
   context" guard, already built), `num_retries` + `RetryPolicy` per error type,
   `allowed_fails` (default 3/min) + `cooldown_time` (default 5s), per-deployment
   `rpm`/`tpm`/`max_parallel_requests`, `deployment_affinity_ttl_seconds` (session
   affinity → **prefix-cache affinity**, the AI analogue of a clustered-index scan),
   and Redis-backed caching. **ADOPT.**
7. **Prefect 3's cache policies are a usable plan-and-result cache with composable
   keys**: `DEFAULT`, `INPUTS`, `TASK_SOURCE`, `FLOW_PARAMETERS`, `NO_CACHE`; keys hash
   *inputs + task code definition + flow-run id*; policies **compose with `+`** and
   `INPUTS` supports **subtraction** to exclude parameters. That subtraction is the
   feature that makes it work for LLM tasks: exclude `temperature`/`seed`/`trace_id`
   from the key and you get content-addressed memoisation of page→text. **ADOPT.**
8. **The Anthropic economics are more asymmetric than the brief assumes, in your favour
   and against your cascade.** Batch = **50% off every token in the request, including
   cache reads and writes — the discounts stack**. Cache writes cost **1.25× (5-min TTL)
   / 2× (1-hour TTL)**; reads ~**0.1×** base (**0.025× on Fable 5.1**). But two traps:
   (a) **caches are model-scoped**, so every escalation step in Routing Policy v0 pays a
   **cold cache**, which can erase the "cheap model first" saving; (b) the **minimum
   cacheable prefix is 4096 tokens on Haiku 4.5** vs 512 on Opus 5 — a per-page OCR
   prompt under 4K tokens **silently will not cache on Haiku**, no error, just
   `cache_creation_input_tokens: 0`. Design the shared prefix to clear 4096 tokens or
   accept that Haiku caching is off.
9. **vLLM sleep mode is real but is a poor fit at 64GB RAM.** Verified: `--enable-sleep-mode`
   + `VLLM_SERVER_DEV_MODE=1`, endpoints `POST /sleep?level=1`, `POST /wake_up`,
   `GET /is_sleeping`, `POST /collective_rpc`. **Level 1 offloads weights to CPU RAM and
   discards KV cache; Level 2 discards weights too.** With 72GB VRAM and only 64GB
   system RAM, level 1 cannot hold a large model's weights alongside the OS and Prefect;
   you will be on level 2, i.e. re-reading weights from disk/page-cache. **The 128GB RAM
   upgrade is therefore not just an L2-tier enabler — it is what makes fast model
   swapping viable at all.** Until then, prefer a swap-supervisor (llama-swap-style) over
   in-process sleep. The docs page makes **no mention of priority scheduling**.
10. **Build-vs-buy verdict in one line:** buy the gateway (LiteLLM), the workflow engine
    (Prefect), the serving engine (vLLM), the trace/eval store (Langfuse), the bandit
    (MABWiser or VW), the HPO (Optuna) and the constrained scheduler (OR-Tools CP-SAT);
    **build only four things**: the TaskSpec/data-class gate, the difficulty estimator +
    statistics store, the GPU lease manager, and the Verifier Library. Everything else in
    your custom-code list is either already shipped or is glue.

---

## 2. Component-by-component

Each entry follows rule 3: (i) home-domain function, (ii) AI-task equivalent as a
mechanism, (iii) prior art, (iv) where the analogy breaks, (v) confidence, (vi) landing
component + milestone + whether pre-built.

---

### 2.1 LiteLLM Proxy — the gateway *is* your access-path layer
**Licence** MIT (UNVERIFIED for current release; the project has been MIT throughout).
**Maturity** Actively developed; docs current as fetched 2026-09-11.
**Located** `https://docs.litellm.ai/docs/routing`.

**(i) Home domain.** In a DBMS the access-path selector chooses between a sequential
scan, an index scan and an index-only scan using catalogue statistics, and the executor
enforces resource governance (admission control, per-user limits). It is the layer that
turns "a logical operator" into "a physical operator against a specific replica".

**(ii) AI equivalent — mechanism, not metaphor.** LiteLLM's *model group* is a logical
operator; each *deployment* under it is a physical alternative (vLLM-on-L0,
vLLM-on-L1, Anthropic-C1). Routing strategy = access-path rule. Verified strategies:

| LiteLLM strategy | DB analogue | Use in your Router |
|---|---|---|
| `simple-shuffle` (default, weighted by rpm/tpm/weight) | round-robin over replicas | baseline |
| `least-busy` (fewest concurrent calls) | queue-depth-aware replica choice | L0 vs L1 contention |
| `latency-based-routing` (lowest observed response time, cached metrics) | **LEO-style feedback** — observed, not estimated | maximise-speed objective |
| `cost-based-routing` (lowest-cost healthy deployment; custom input/output pricing) | cost-model-driven plan choice | minimise-cost objective |
| `rate-limit-aware` / `rate-limit-aware-v2` (filters over-limit deployments, routes to lowest TPM) | admission control | C1 tier under rate limits |
| tag-based routing | partition pruning on a predicate | **the data-class gate's enforcement point** |

Reliability primitives that map directly onto your Routing Policy v0:
`enable_pre_call_checks` — "filters by context window and EU-region requirements" — is
literally your *"decompose if over local context"* precondition, already implemented as a
pre-call filter; `num_retries` with per-error-type `RetryPolicy`; `allowed_fails`
(default **3 fails/minute**) with `cooldown_time` (default **5 seconds**) — a circuit
breaker you would otherwise write; deployment `order` tiers with automatic failover
between tiers — **your escalation ladder, declaratively**; `deployment_affinity_ttl_seconds`
pins a conversation to one deployment, which is prefix-cache affinity.

**(iii) Prior art doing the AI-side version.** This *is* the prior art. Portkey and Arch
(katanemo) occupy the same slot [UNVERIFIED]; vllm-project/semantic-router sits in front
of it rather than replacing it (§2.3).

**(iv) Where the analogy breaks.** LiteLLM chooses among *deployments of a named model
group* on operational signals (cost, latency, load). It does **not** choose the *logical
plan* — it cannot decide to decompose a task, sample k=3, or swap the prompt variant. It
has no notion of output quality, so `cost-based-routing` will happily route to the
cheapest model that fails your verifier. Cost-based routing without a quality signal is
the classic cost-model-without-cardinalities failure.

**(v) Confidence HIGH** — strategy names, defaults and pre-call-check semantics read off
the official docs page today.

**(vi) Lands in** Router + Capability Matrix (enforcement half) and Budget Governor
(per-key budgets). **Milestone M0–M1.** **Pre-built: yes, substantially.** What remains
to build: the *decision* of which model group to name — LiteLLM executes the choice, it
does not make the quality-aware one. **ADOPT.**

---

### 2.2 Prefect 3 — caching, concurrency limits, approval pauses
**Licence** Apache-2.0 [UNVERIFIED for current release].
**Located** `https://docs.prefect.io/v3/concepts/caching`.

**(i) Home domain.** Materialised views and result caching: a deterministic operator over
unchanged inputs need not be re-executed; the key is derived from the query text plus the
input relations' versions.

**(ii) AI equivalent — mechanism.** Prefect 3 cache policies compute a key by hashing
**"the inputs provided to the task" + "the code definition of the task" + "the prevailing
flow run ID, or if executed autonomously, the prevailing task run ID"**. Built-ins:
`DEFAULT`, `INPUTS`, `TASK_SOURCE`, `FLOW_PARAMETERS`, `NO_CACHE`. Policies **compose
with `+`**; `INPUTS` supports **subtraction to exclude specific parameters**. Results are
persisted (default `~/.prefect/storage/`, filename = the computed key), with
`cache_expiration` as a `timedelta`.

The subtraction operator is the whole ballgame for LLM work: define
`INPUTS - "trace_id" - "attempt" - "seed"` so that a retried or re-traced call hits the
same cache entry, while `TASK_SOURCE` guarantees that **editing the prompt-building code
invalidates the cache** — a prompt change is a plan change, and you want it to invalidate
like a schema change does. That is a genuinely better default than most bespoke LLM
caches, which key on the rendered prompt string and therefore silently serve stale
results after a template edit.

**(iii) Prior art.** GPTCache and LiteLLM's Redis cache do semantic/exact response
caching [GPTCache UNVERIFIED]; neither ties the key to *code version*, which is the part
that matters for reproducibility of a 1,000-document run.

**(iv) Where it breaks.** Prefect's cache is **exact-match on a hash** — no semantic
similarity, no partial reuse. It cannot express "this page is 0.93-similar to one already
processed". And `DEFAULT` includes the flow-run ID, so **the default policy does not
share across runs** — for the OCR corpus you must explicitly use `INPUTS + TASK_SOURCE`
or your 5% pilot's work is thrown away before the full run.

**(v) Confidence HIGH** for policy names, composition and key derivation (read today).
**MEDIUM** for approval pauses: `pause_flow_run` / `suspend_flow_run` with
`wait_for_input` is the mechanism I recall for your "budget approval pause", but **I did
not verify it this session — UNVERIFIED**, and it is the one Prefect feature your
Budget Governor hard-depends on. Verify before M1.

**(vi) Lands in** Scheduler, Budget Governor (approval pause), and the OCR DBVR run.
**Milestone M0 (caching), M1 (pauses).** **Pre-built: yes.** **ADOPT.**

---

### 2.3 vllm-project/semantic-router — classifier-driven routing
**Licence Apache-2.0.** **v0.3 "Themis: From Signals to Stateful Production Routing",
released 2026-06-05.** 5.7k stars, 933 forks, 373 open issues, 160 PRs; AMD supplies GPU
+ ROCm resources. Bindings: `candle-binding`, `ml-binding`, `nlp-binding`, `onnx-binding`,
`openvino-binding`. Dashboard + E2E test infra. Integrates with the **vLLM Production
Stack** (noted 2025-10-08) and OpenAI-compatible backends. A July 2026 post,
"Beyond a Single Model: Building Mixture-of-Models Systems", indicates the project is
moving toward exactly your composition problem.
**Located** `https://github.com/vllm-project/semantic-router`.

**(i) Home domain.** The optimiser's *classification* step: recognise the query shape
(point lookup vs range scan vs star join) before costing anything, and prune the search
space by shape.

**(ii) AI equivalent — mechanism.** A small encoder (ONNX/candle-served BERT-class model,
sub-10ms on CPU) classifies the incoming request into a category, and a policy table maps
category → model/backend, with a semantic cache in front and tool-selection narrowing
the tool list. This is **your Intake classifier + Capability Matrix, already built**, and
it is the right architecture for your "the optimiser must itself be cheap" constraint: a
classical classifier, not an LLM planner.

**(iii) Prior art.** RouteLLM (Ong et al., 2024 — trains a router on preference data to
route between a strong and a weak model, arXiv:2406.18665) [UNVERIFIED, could not
re-locate]; RouterBench [UNVERIFIED]; FrugalGPT's LLM cascade with a scored abstention
threshold (Chen, Zaharia, Zou, 2023, arXiv:2305.05176) [UNVERIFIED].

**(iv) Where it breaks.** It routes **one request to one model**. It does not plan
multi-step decompositions, does not choose k for sampling, has no budget ledger, and
knows nothing about GPU leases. It is a *front-end*, not an optimiser. Its natural
deployment is an Envoy ExtProc filter, which is an awkward second data plane to run
beside LiteLLM on a single workstation — you may end up lifting the classifier and the
category table out and calling them in-process from your Router rather than deploying the
proxy. That is a legitimate outcome and cheaper than deploying Envoy.

**(v) Confidence HIGH** on existence/licence/release; **MEDIUM** on whether the
deployment model suits a one-box install (inferred from the ExtProc architecture, not
verified end to end).

**(vi) Lands in** Intake/TaskSpec classifier + Router. **Milestone M1.**
**Pre-built: yes (the classifier and policy table); no (the multi-step planning).**
**TRIAL** — adopt the classifier, be sceptical of the proxy.

---

### 2.4 TensorZero — **archived 2026-06-12**
**Licence Apache-2.0. 11.7k stars, 4,100 commits. Repository archived and read-only as of
2026-06-12.** **Located** `https://github.com/tensorzero/tensorzero`.

Five components as documented: **Gateway** ("<1ms p99 latency"), **Observability**
(inferences + feedback in your own DB), **Evaluation** (heuristics + LLM judges, per
inference and end-to-end), **Optimization** (metrics and human feedback improve prompts,
models and inference strategies), **Experimentation** (built-in A/B testing, routing,
fallbacks, retries). Supported inference-time optimisations: **dynamic in-context
learning (DICL), best-of-N and mixture-of-N sampling**. Works with self-hosted vLLM and
lists Anthropic as a provider.

**(i) Home domain.** LEO (LEarning Optimizer): compare estimated to actual cardinalities,
feed the adjustment back into the catalogue, and let subsequent plans improve.

**(ii) AI equivalent — mechanism.** Every inference is logged with its variant (prompt
template + model + decoding params); downstream metrics and human feedback are attached
to the inference id; the optimisation loop then selects or fine-tunes variants on the
accumulated data. That is LEO with the feedback signal being task success rather than
row count, and it is exactly your "learned router from logged decisions".

**(iii) Prior art.** It *is* the prior art, and the archive means the design is now
public domain in practice. DSPy + GEPA occupies the prompt-variant half [UNVERIFIED];
Langfuse occupies the logging + eval half.

**(iv) Where it breaks / why it matters that it is archived.** An archived gateway in the
hot path of a single-operator system is an unacceptable dependency: no security patches,
no provider updates when Anthropic ships a new model id or beta header. **Do not put it
behind LiteLLM.** Its *schema* — the (inference, variant, feedback) triple keyed by an
episode id — is the thing to copy into your PostgreSQL statistics store.

**(v) Confidence HIGH** on the archive date and feature list (read off the repo page
today). This **contradicts the brief**, which lists TensorZero as a live candidate.

**(vi) Lands in** statistics store schema + Evaluation Suite design. **Milestone M6
(calibration) as a design input; never as a runtime dependency.** **AVOID as dependency /
MINE as design.**

---

### 2.5 Palimpzest + Abacus — a genuine cost-based optimiser for semantic operators
**Licence MIT.** 896 commits on main; on PyPI. **Located** `https://github.com/mitdbg/palimpzest`.
Papers (both named on the repo page): *"Palimpzest: Optimizing AI-Powered Analytics with
Declarative Query Processing"*, Liu, Russo, Cafarella, Cao, Chen P.B., Chen Z., Franklin,
Kraska, Madden, Shahout, Vitagliano — **CIDR 2025**; and *"Abacus: A Cost-Based Optimizer
for Semantic Operator Systems"*, Russo, Sudhir, Vitagliano, Liu, Kraska, Madden,
Cafarella — **arXiv:2505.14661, 2025**.

**(i) Home domain.** Selinger-style cost-based optimisation: logical operators, physical
implementations, a cost model over catalogue statistics, and an enumerator that picks the
cheapest plan satisfying required properties.

**(ii) AI equivalent — mechanism.** Declare the computation semantically
(`convert`/`filter`/`retrieve` over unstructured records); the system enumerates physical
implementations — **which model executes each semantic operator**, at what quality, with
what prompt — and costs them on a *quality × cost × latency* three-way objective rather
than a scalar cost. Abacus is the part that makes the cost model tractable, and this is
the closest published thing to the framework your brief describes.

**(iii) Prior art.** Itself; DocETL (§2.6) from the other coast; LOTUS (semantic operators
over tables) [UNVERIFIED — not located this session].

**(iv) Where it breaks.** Two mismatches with your project. First, it optimises a
**declarative pipeline over a dataset** — it assumes a *relation* of records to amortise
plan choice over. Your M1 "quick-task loop" is a single ad-hoc request where there is
nothing to amortise over, so the optimiser cannot pay for itself. Second, it has no GPU
resource model, no data-class gate, and no budget ledger; it assumes an API you can call
freely. It is a fit for **M3–M4 (the 1,000-document OCR run)** and a bad fit for M1.
Also note the specific optimiser techniques (plan enumeration, sentinel-based sample
estimation, code synthesis) are described in the Abacus paper, which I did **not** read —
I only confirmed the paper exists and its title/authors/venue.

**(v) Confidence HIGH** on existence, licence, papers. **MEDIUM** on internal technique
detail (title-level only). **MEDIUM-LOW** on production maturity — no release version or
last-commit date was visible on the page I fetched.

**(vi) Lands in** Plan optimiser (the OCR half). **Milestone M3–M4.**
**Pre-built: yes, for dataset-scale semantic pipelines.** **TRIAL** — run the golden-50
through it before writing your own enumerator; if its plans beat your hand-built ladder,
you have saved the largest single chunk of custom code in the project.

---

### 2.6 DocETL + MOAR — agentic plan rewriting
**Licence MIT.** 918 commits on main, 31 open issues, 14 PRs; actively developed.
**Located** `https://github.com/ucbepic/docetl`.
Papers named on the repo page: **DocETL — VLDB 2025** (Shankar, Chambers, Shah,
Parameswaran, Wu); **DocWrangler — UIST 2025**, Best Paper Honorable Mention (Shankar,
Chopra, Hasan, Lee, Hartmann, Hellerstein, Parameswaran, Wu); **MOAR (Multi-Objective
Agentic Rewrites) — VLDB 2026** (Wei, Shankar, Zeighami, Chung, Ozcan, Parameswaran).

**(i) Home domain.** Rule-based query rewriting: predicate pushdown, subquery
decorrelation, view merging — semantics-preserving transformations applied before (or
interleaved with) cost-based enumeration.

**(ii) AI equivalent — mechanism.** DocETL provides `map`, `reduce`, `filter` and other
operators over documents, and its optimiser applies **rewrite directives**: decomposing
one map into a chain of smaller maps (the *decomposition* lever in your brief), swapping
the model per operator, rewriting the prompt, and **replacing a subtask with generated
code where deterministic code suffices**. That last one is the highest-value rewrite in
the whole space for your OCR workload — the AI analogue of pushing a predicate down into
the storage engine: if a step can be done by a regex or a layout heuristic, the LLM
should never see it. MOAR (VLDB 2026) generalises this to **multi-objective** rewriting,
which is precisely your "weighted/lexicographic objective" requirement.

**(iii) Prior art.** DocETL/MOAR is the prior art. Palimpzest/Abacus is the cost-based
sibling; the two are complementary (rewrite rules vs cost-based enumeration), exactly as
in Cascades.

**(iv) Where it breaks.** The optimiser is **agentic — it uses an LLM to propose
rewrites**, which is in direct tension with your "the optimiser must be cheap" rule. The
resolution is the standard one from DB practice: **rewriting is a compile-time activity,
not a run-time one.** Pay the LLM-planning cost once, on the golden 50, cache the winning
plan, and execute it 1,000 times with zero planner tokens. Say this explicitly in the
design or someone will put the agentic optimiser in the hot path. Also: no GPU model, no
budget governor, no data-class gate — same gap as Palimpzest.

**(v) Confidence HIGH** on existence, licence, papers, and the rewrite list (quoted from
the repo page). **LOW** on version/recency — no release number or date was visible.

**(vi) Lands in** Planner + templates, and the Plan optimiser's rewrite half.
**Milestone M3–M4**, with the planner run **offline at M3** and only the cached plan used
at M4. **Pre-built: yes.** **TRIAL.**

---

### 2.7 vLLM — sleep mode, prefix caching, priority scheduling
**Licence Apache-2.0** [UNVERIFIED for current release]. **Located**
`https://docs.vllm.ai/en/latest/features/sleep_mode.html`.

**(i) Home domain.** Buffer pool management and admission control: keep hot pages
resident, evict cold ones, and admit queries under a memory-grant policy so that a large
query does not starve small ones.

**(ii) AI equivalent — mechanism.** Verified from the docs page: sleep mode "temporarily
release[s] most GPU memory used by a model, including model weights and KV cache, without
stopping the server". **Level 1 offloads model weights to CPU RAM and discards the KV
cache** (weights preserved in CPU memory for quick restoration). **Level 2 discards both
weights and KV cache**, keeping only small buffers (e.g. rope scaling tensors) in CPU.
Enabled offline with `enable_sleep_mode=True` on the `LLM` class; online with
`VLLM_SERVER_DEV_MODE=1` and `--enable-sleep-mode`. Endpoints: `POST /sleep?level=1`,
`POST /wake_up`, `POST /collective_rpc`, `GET /is_sleeping`. **No wake-up latency numbers
are published** — the page only says "quick resume". **The page makes no reference to
priority scheduling.**

For your GPU Resource Manager this is the eviction primitive: a day/night mode switch
becomes "sleep the interactive model, wake the batch model", and `GET /is_sleeping` is
the lease-state probe.

**(iii) Prior art.** llama-swap (an on-demand model swapping proxy) [UNVERIFIED];
NVIDIA Dynamo, llm-d and AIBrix all address multi-model GPU scheduling at cluster scale
[all UNVERIFIED]; SGLang's RadixAttention is the prefix-cache analogue [UNVERIFIED].

**(iv) Where it breaks — and this is a real constraint on your box.** Level 1 requires
**CPU RAM ≥ model weights**. With **64GB system RAM** and 72GB VRAM, offloading a large
quantised model to host RAM while Prefect, PostgreSQL, Qdrant and Langfuse are resident
is marginal at best; you will be on **level 2**, which re-reads weights from disk (fast
only if the page cache holds them — which again needs RAM you do not have). **Therefore:
the 128GB RAM upgrade is not only the L2-tier enabler your brief says it is; it is the
precondition for cheap model switching on L0/L1.** Until then, budget seconds-to-tens-of-
seconds per model switch and make the scheduler's **model grouping** aggressive — batch
all work for one model before switching, which is exactly the DB technique of *sorting by
the grouping column to avoid rescanning*.

**(v) Confidence HIGH** on sleep-mode mechanics (read today). **MEDIUM** on my RAM
arithmetic (depends on quantisation and what else is resident). **UNVERIFIED** for
priority scheduling — I recall `--scheduling-policy priority` with a per-request
`priority` field, but the page I fetched does not mention it and I had no call left to
check. **Verify before designing the scheduler around it.**

**(vi) Lands in** Scheduler + GPU Resource Manager (leases, day/night modes, model
grouping). **Milestone M2.** **Pre-built: the primitive, yes; the lease manager, no.**
**ADOPT the primitive.**

---

### 2.8 Anthropic API economics — batch, caching, effort
**Source: bundled `claude-api` skill, Anthropic-maintained, cached 2026-06-24.** No web
call spent. Treat as authoritative-but-dated; re-check prices before committing a budget.

**Models and list prices ($/MTok in/out):** `claude-fable-5-1` $10/$50 (1M ctx);
`claude-opus-5` $5/$25 (1M); `claude-sonnet-5` $2/$10 (1M); `claude-haiku-4-5` $1/$5
(**200K ctx** — the only current model without 1M).

**Message Batches:** "50% off **every token in the request, including cache reads and
writes** — the discounts stack." Results arrive **in any order — key by `custom_id`**.
Flow: `batches.create(requests=[{custom_id, params}])` → poll `processing_status` until
`"ended"` → stream results; each has `.result.type` ∈ succeeded/errored/canceled/expired.

**Prompt caching:** write **1.25× (5-min TTL)**, **2× (1-hour TTL)**; read **~0.1×**
base, **0.025× on Fable 5.1**. Break-even: 5-min TTL pays off at **2 requests**
(1.25 + 0.1 = 1.35 vs 2.0); 1-hour TTL at **3** (2.0 + 0.2 = 2.2 vs 3.0). A read
**refreshes the timer free**, and lifetime is measured from the **start** of the writing
request — a 4-minute generation leaves ~1 minute of a 5-minute entry. Max **4
breakpoints**. Render order `tools → system → messages`.

**Minimum cacheable prefix (silent failure if under):** Opus 5 / Fable 5 / Fable 5.1 =
**512**; Opus 4.8 / Sonnet 5 / Sonnet 4.6 = **1024**; Opus 4.7 = **2048**;
**Opus 4.6 / Opus 4.5 / Haiku 4.5 = 4096**. *Not monotonic across generations.*

**Effort:** `output_config: {effort: "low"|"medium"|"high"|"xhigh"|"max"}`, default
`high`. Opus 5 supports all five; **Haiku 4.5 errors on `effort`**. A **top-level effort
change invalidates the messages cache**; on Opus 5 / Fable 5.1 a per-message
`output_config` system message (beta `mid-conversation-output-config-2026-07-01`) changes
effort **without** the cache reset.

**(i) Home domain.** Materialised-view maintenance cost vs query saving, and the
throughput-vs-latency tradeoff of batch scheduling.

**(ii) AI equivalent — mechanism.** Three independent, multiplicative levers:
`batch × cache × effort`. For 1,000 OCR pages with a shared 6K-token instruction prefix
and 50%-batchable traffic: batch halves everything; caching cuts the shared prefix to
0.1× after the first two pages; effort is the *quality dial inside one model*, which is
strictly better than a model cascade because **it preserves cache locality** (one model =
one cache namespace).

**(iii) Prior art.** FrugalGPT's cascade [UNVERIFIED] is the naive version; the
skill's own guidance explicitly argues the opposite: *"Before building a multi-model cost
cascade, measure the simpler alternative first — the most capable model at lower effort"*,
because "caches are model-scoped, so a cascade forfeits cache reuse across its models".

**(iv) Where it breaks — and it breaks your Routing Policy v0.** Your policy
"escalate one tier after 2 failed local verifications" is correct for the **local→cloud**
boundary (different infrastructure, no shared cache anyway) but is **probably wrong
within C1**. Escalating Haiku→Sonnet→Opus pays a cold cache at every step *and* pays for
the failed attempts. The measured-first alternative is **Opus 5 at `effort: "low"`**,
which the vendor's own guidance claims often matches prior-generation models at high
effort. **Add this as an arm in your bandit at M6; do not assume the cascade wins.**
Second break: **Haiku 4.5's 4096-token cache minimum** means the cheapest tier is also the
one where caching silently fails on short prompts — the tier you reach for to save money
is the tier where the money-saving mechanism is off.

**(v) Confidence HIGH** (vendor-maintained source) but **dated 2026-06-24** — prices and
model ids move. Re-verify before the budget governor's cost table is frozen.

**(vi) Lands in** Budget Governor, Router cost model, Batcher. **Milestone M0 (cost
table), M2 (batcher), M3–M4 (the OCR run).** **Pre-built: the API features, yes; the cost
table and the break-even logic, no — that is ~200 lines you own.**

---

### 2.9 Langfuse — the statistics store / catalogue
**Licence:** MIT core with some enterprise features [UNVERIFIED]. Not checked this
session.

**(i) Home domain.** The system catalogue plus `pg_stat_statements`: the place where
per-operator actuals accumulate and where the optimiser reads its statistics.

**(ii) AI equivalent — mechanism.** Every orchestrator decision is logged as a trace with
the plan (model, tier, prompt variant, k, decoding params) as metadata and the verifier
outcome as a score. Your optimiser then reads *(task-type, difficulty-bucket, plan) →
(p(success), cost, latency)* from aggregated traces. This is the LEO feedback loop, and
it is the single most important thing to get right at M0 because **every later milestone
is downstream of having this data**.

**(iii) Prior art.** TensorZero's (inference, variant, feedback) schema (§2.4);
promptfoo and inspect-ai for the eval-harness half [both UNVERIFIED].

**(iv) Where it breaks.** Langfuse is built for *observability*, not for *statistics
serving*. Querying it on the hot path to cost a plan will be too slow and too coupled.
**Build a materialised summary table in your own PostgreSQL** — a few thousand rows of
(task_type, difficulty_bucket, plan_id, n, p_success, mean_cost, p95_latency), refreshed
nightly. That table is your catalogue; Langfuse is the log it is computed from. This is
the same separation as `pg_statistic` vs the raw heap.

**(v) Confidence MEDIUM** — not verified this session; the architectural point stands
regardless of Langfuse's exact feature set.

**(vi) Lands in** Statistics store. **Milestone M0 (log everything), M6 (compute the
catalogue).** **Pre-built: the logging, yes; the catalogue, no.** **ADOPT for logging,
BUILD the summary table.**

---

### 2.10 Bandits (MABWiser / Vowpal Wabbit) — the Bao analogue
**All UNVERIFIED this session.** MABWiser: Fidelity Investments' contextual-bandit library
(Strong, Kleynhans, Kadıoğlu; IJAIT ~2021 — details UNVERIFIED). Vowpal Wabbit:
Microsoft/community online-learning library with `--cb_explore_adf` contextual bandits.

**(i) Home domain.** Bao: instead of learning a cost model from scratch, learn to pick
among a small set of *hint sets* using Thompson sampling over observed runtimes — an
optimiser correction layer, not a replacement.

**(ii) AI equivalent — mechanism.** Enumerate a **small, fixed arm set** (≤ ~30 plans:
tier × k × verifier × prompt-variant), extract a context vector (task type, difficulty
bucket, data class, objective weights, deadline slack), and run contextual Thompson
sampling or LinUCB with reward = *objective-weighted utility* (e.g.
`w_acc·verifier_pass − w_cost·$ − w_lat·seconds`). Log every pull to the statistics
store. This is Bao almost without modification, and it is the **right** learned component
— far cheaper and more robust than a learned cost model (Neo/Balsa's problem: they need
an enormous amount of training data before they beat the hand-written model).

**(iii) Prior art.** Bao itself (Marcus et al., SIGMOD 2021) [UNVERIFIED — in your notes];
I could not locate an AI-task-routing paper that does Thompson sampling over plan arms
specifically, which is mildly interesting: **this may be the most novel piece of your
design.** Flag it for the novelty-verification protocol rather than assuming novelty.

**(iv) Where it breaks.** Bao's reward (runtime) is cheap, immediate and objective. Your
reward is **a verifier's opinion**, which is noisy, sometimes expensive, and *correlated
with the arm you pulled* (an LLM judge is biased toward the model family that generated
the text). Two consequences: (a) you need the verifier to be cheap and model-independent
for the bandit to be affordable — favour deterministic verifiers (schema validity,
checksum, regex, cross-engine agreement) over LLM judges; (b) non-stationarity is severe
— a new model release invalidates every arm's history, so use a discounted or
sliding-window variant, not vanilla Thompson sampling.

**(v) Confidence MEDIUM** on the mechanism (it is a standard construction), **LOW** on
library specifics — versions and maintenance status unverified.

**(vi) Lands in** the feedback/learned-router component. **Milestone M6.**
**Pre-built: yes (the bandit algorithms).** **TRIAL — and do not start it before M6;
a bandit with no traffic history is a random router with extra steps.**

---

### 2.11 OR-Tools CP-SAT and Optuna — scheduler and offline tuning
**Both UNVERIFIED this session.** OR-Tools CP-SAT: Google, Apache-2.0 constraint
programming solver. Optuna: Preferred Networks, MIT, TPE-based hyperparameter search
(Akiba, Sano, Yanase, Ohta, Koyama, KDD 2019 — UNVERIFIED).

**(i) Home domain.** CP-SAT ≈ the *resource scheduling* the DBMS does outside the
optimiser: memory grants, degree of parallelism, admission queues. Optuna ≈ offline
`ANALYZE`/index-advisor tuning — a search run once, not per query.

**(ii) AI equivalent — mechanism.** CP-SAT: model the night-batch window as a scheduling
problem — jobs with (model, VRAM footprint, est. duration, deadline, data class), three
GPU resources with the constraint that L1 = two NVLinked cards allocated together,
minimise makespan or weighted tardiness subject to model-group changeovers (a sequence-
dependent setup-time problem — the setup time is the sleep/wake cost from §2.7). This is
a textbook CP-SAT model, perhaps 150 lines, and it is the *right* tool: your brief's
"model grouping" is literally setup-time minimisation.
Optuna: offline search over the plan-parameter space (k, temperature, chunk size, DPI,
prompt variant) against the golden 50, maximising accuracy subject to a cost ceiling.
Run once per template, store the winner, spend zero tokens at run time.

**(iii) Prior art.** None specific to LLM orchestration that I located; both are generic.

**(iv) Where it breaks.** CP-SAT assumes **known durations**. LLM job durations are
right-tailed and depend on output length, which is what you are trying to predict. Feed
it p50 durations and re-solve on a rolling window (the Spark-AQE-style re-optimisation
your notes already cover) rather than solving once for the whole night. Optuna's TPE
assumes a *continuous, reasonably smooth* response surface; plan choice is mostly
categorical with hard interactions (a prompt variant only works with one model), so use
it for the numeric knobs and enumerate the categorical ones exhaustively.

**(v) Confidence MEDIUM** on the modelling, **LOW** on library specifics (unverified).

**(vi) CP-SAT lands in** Scheduler (M2, night mode). **Optuna lands in** the offline plan
search (M3). **Pre-built: yes, both.** **ADOPT CP-SAT (M2) / TRIAL Optuna (M3).**

---

### 2.12 The rest of the list — from knowledge, all UNVERIFIED
I had no calls left. Every row here is recall, not verification.

| Component | What it provides (recalled) | Slot in your stack | Verdict (provisional) |
|---|---|---|---|
| **GPTCache** | Semantic (embedding-similarity) response cache with pluggable vector store; NLP-OSS 2023 paper, Bang | Cache layer, semantic tier above Prefect's exact cache | **TRIAL** — but semantic caching on OCR output is dangerous (near-duplicate pages ≠ same text). Use for *chat*, never for extraction. |
| **LMCache** | KV-cache offload/reuse across vLLM instances and to CPU/disk; non-prefix reuse | Sits under vLLM, extends prefix caching | **TRIAL at M2** — highest-value unverified item on this list for a 3-GPU box |
| **SGLang** | Alternative serving engine; RadixAttention prefix-cache tree; structured generation | Replaces/complements vLLM | **AVOID for now** — you have decided on vLLM; a second engine doubles the ops surface |
| **llama-swap** | Small proxy that starts/stops llama.cpp (and other) servers on demand by model name | The L2 tier (MoE offload) and the model-switch supervisor before 128GB RAM | **TRIAL at M2** — likely a better fit than vLLM sleep level 2 at 64GB |
| **Arch (katanemo)** | Gateway with small purpose-built function-calling/routing models at the edge | Overlaps semantic-router + LiteLLM | **AVOID** — third gateway; no room |
| **Portkey** | Commercial/OSS AI gateway: routing, caching, budgets, guardrails | Overlaps LiteLLM | **AVOID** — LiteLLM already chosen |
| **llm-d / NVIDIA Dynamo / AIBrix** | Kubernetes-scale disaggregated serving, prefill/decode split, cache-aware routing | Cluster-scale | **AVOID** — all assume K8s and many nodes; you have one workstation |
| **outlines / Instructor** | Constrained decoding to a grammar/JSON schema; Instructor adds retry-on-validation-failure | **Verifier Library — the cheapest verifier there is** | **ADOPT at M1** — a schema-constrained decode is a verifier that costs zero extra tokens. This is the AI analogue of a CHECK constraint enforced by the storage engine rather than the application. |
| **SetFit / sentence-transformers / BGE-M3** | Few-shot text classification from tiny labelled sets; embeddings | **Intake classifier + difficulty estimator** — trainable on ~50 labelled TaskSpecs | **ADOPT at M1** — this is how the optimiser stays cheap |
| **promptfoo** | Declarative prompt/model eval matrix, CLI + CI | Evaluation Suite | **TRIAL at M3** |
| **inspect-ai** | UK AI Safety Institute eval framework; solvers, scorers, datasets | Evaluation Suite, more rigorous than promptfoo | **TRIAL at M3** — better fit if the OCR audit needs statistical rigour |
| **Temporal / Hatchet** | Durable execution engines; stronger guarantees than Prefect, heavier ops | Alternative to Prefect | **AVOID** — Prefect is decided, and its caching (§2.2) is a better fit for this problem than Temporal's |

---

## 3. What I was told to test and did NOT find

1. **RouteLLM** — could not locate. I recall Ong, Almahairi, Wu, Chiang, Zhang, Gonzalez,
   Stoica et al., *"RouteLLM: Learning to Route LLMs with Preference Data"*, arXiv
   2406.18665 (2024), repo `lm-sys/RouteLLM`. **UNVERIFIED — author list and number are
   recall.** Its 2026 status (maintained? superseded by vllm semantic-router?) is unknown
   and matters, because if it is dormant, semantic-router is the only live option.
2. **DSPy + GEPA** — not located. GEPA = reflective prompt evolution using natural-language
   reflection on execution traces instead of scalar rewards; I recall Agrawal et al.,
   2025, arXiv 2507.19457, and a `gepa-ai/gepa` repo integrated as a DSPy optimiser
   alongside MIPROv2 (Opsahl-Ong et al., EMNLP 2024). **All UNVERIFIED.** This is the
   biggest gap in this sweep: **prompt-variant selection is one of your eight plan
   levers**, and GEPA is the current state of the art for choosing it offline.
3. **LOTUS** — not located; DocETL's page did not mention it. I recall Patel, Jha,
   Guestrin, Zaharia, *"LOTUS: Enabling Semantic Queries with LLMs Over Tables of
   Unstructured and Structured Data"*, arXiv 2407.11418 (2024), with semantic operators
   `sem_filter` / `sem_join` / `sem_topk` and **cardinality-style optimisations with
   statistical accuracy guarantees**. **UNVERIFIED**, and the accuracy-guarantee part is
   the most directly relevant thing in this whole sweep to your "sampled audit with the
   rule of three".
4. **Langfuse evaluators** — not checked. Whether Langfuse's built-in evaluator/score API
   is sufficient for the Verifier Library, or whether it is only a score *sink*, is
   unresolved.
5. **MABWiser and Vowpal Wabbit maintenance status in 2026** — not checked.
6. **OR-Tools CP-SAT and Optuna current versions** — not checked (low risk; both are
   long-lived and stable).
7. **vLLM priority scheduling** — the sleep-mode page does not mention it, and I had no
   call left. I recall `--scheduling-policy priority` plus a per-request `priority` field.
   **UNVERIFIED and load-bearing for M2** — verify first thing next session.
8. **Anthropic prices/model ids as of 2026-09-11** — my figures are from a vendor-
   maintained cache dated **2026-06-24**. Nearly three months stale.
9. **Licences for LiteLLM, Prefect, vLLM, Langfuse current releases** — asserted from
   memory, not read off the repos.
10. **Bao / Thompson-sampling-over-plan-arms applied to LLM orchestration** — I found no
    paper doing this. That is a *negative result from a failed search budget*, not
    evidence of novelty. Run the §3 novelty protocol properly before claiming it.

---

## 4. Open questions

1. **Does Prefect 3's `pause_flow_run` / `wait_for_input` actually support the
   budget-approval pattern you need** (typed input, resumable after process restart,
   visible in the UI)? The Budget Governor's approval pause is a hard dependency. Verify
   before M1. If it does not, the fallback is a Prefect *automation* + an external
   approval table, which is more code.
2. **Deploy vllm-project/semantic-router as a proxy, or lift its classifier in-process?**
   Running Envoy ExtProc beside LiteLLM on one workstation is a real ops cost for a
   single-operator system. Recommendation: **lift the classifier**, keep their category
   taxonomy, skip the proxy — unless the semantic cache turns out to be worth it on its
   own.
3. **Palimpzest/Abacus vs DocETL/MOAR vs your own enumerator for the OCR plan search.**
   This is a one-week bake-off on the golden 50 and it decides whether "Plan optimiser"
   is 2,000 lines of yours or 200 lines of glue. **Do this at M3 before writing an
   enumerator.** My prior: DocETL wins on OCR specifically, because code-substitution
   rewrites matter more than cost-based model selection when one model is clearly best.
4. **Is the within-C1 escalation cascade actually cheaper than Opus 5 at low effort?**
   The vendor's own guidance says measure first, and model-scoped caches argue against the
   cascade. This is a two-hour experiment on the golden 50 that could delete a whole
   branch of Routing Policy v0.
5. **Does the 128GB RAM upgrade move ahead of the L2 tier in priority?** §2.7 says the
   upgrade is the precondition for cheap model switching, which is an M2 concern, not an
   M5 one. If M2's scheduler is spending 30s per model switch, the upgrade is the
   cheapest possible optimisation and should be bought before any code is written.
6. **What is the verifier for OCR, exactly?** The bandit's reward, the escalation trigger
   and the audit all depend on it. Deterministic candidates (cross-engine agreement
   between two OCR engines, dictionary rate, layout-consistency checks) are cheap,
   unbiased and model-independent; an LLM judge is none of those. This is the single
   highest-leverage unresolved design question in the project and it is not a DB-analogy
   question at all.
7. **Where does the data-class gate physically live?** LiteLLM tag-based routing can
   enforce it at the gateway (good: one chokepoint, auditable), but then the gate's
   *decision* is upstream in the TaskSpec. Recommendation: **decide in Intake, enforce
   with LiteLLM tags, assert in the Verifier** — defence in depth, because a mis-routed
   local-only document is the one failure mode with no rollback.

---

## 5. Build-vs-buy table

| Framework component | Buy (pre-built) | Build (yours) | Milestone | Verdict |
|---|---|---|---|---|
| **Intake / TaskSpec schema** | — | schema, data-class field, user override tags | M0 | **BUILD** — small, and it is the contract everything else reads |
| **Task-type classifier** | SetFit/BGE-M3 [UNVERIFIED]; semantic-router's BERT classifier + taxonomy | ~50 labelled examples, a threshold, a fallback-to-ask | M1 | **BUY the model, BUILD the labels** |
| **Difficulty estimator** | nothing fits | feature extraction (DPI, skew, glyph density, lang, table-ness) + calibrated regressor | M1→M6 | **BUILD** — *the weak link; spend the effort here* |
| **Rewriter (decomposition, code substitution)** | DocETL / MOAR (MIT, VLDB 2025/2026) | directive set for your templates | M3 | **BUY, run offline only** |
| **Plan optimiser** | Palimpzest/Abacus (MIT, CIDR 2025) | exhaustive enumeration over ~100–300 plans on the golden 50 | M3 | **BUILD trivially first, BUY if it loses the bake-off.** Do *not* build a memo. |
| **Statistics store** | Langfuse (logging) | materialised catalogue table in PostgreSQL; TensorZero's (inference, variant, feedback) schema as the model | M0 (log) / M6 (aggregate) | **BUY the log, BUILD the catalogue** |
| **Router / Capability Matrix** | LiteLLM (`cost-based-routing`, `enable_pre_call_checks`, `order` tiers, tag routing) | the matrix itself: task type × min tier, as a table | M1 | **BUY enforcement, BUILD the table** |
| **Scheduler / GPU Resource Manager** | Prefect concurrency limits; vLLM `--enable-sleep-mode` + `/sleep` `/wake_up` `/is_sleeping`; OR-Tools CP-SAT | lease manager, day/night modes, model grouping, checkpoint preemption | M2 | **BUY primitives, BUILD the manager** — the largest genuinely-yours component |
| **Cache layers** | Prefect `INPUTS + TASK_SOURCE` (exact, code-versioned); vLLM prefix cache; Anthropic prompt caching; LMCache [UNVERIFIED]; LiteLLM Redis | break-even logic, TTL choice, the ≥4096-token prefix guard for Haiku | M0–M2 | **BUY** |
| **Batcher** | Anthropic Message Batches (**50% off, stacks with caching**); vLLM continuous batching | `custom_id` bookkeeping, order-independent reassembly, partial-failure handling | M2 | **BUY, ~150 lines of glue** |
| **Budget governor** | LiteLLM per-key budgets + spend tracking; Prefect pause [UNVERIFIED] | cost table, forecast-before-run, approval thresholds | M1 | **BUY mechanism, BUILD policy** |
| **Feedback / bandit** | MABWiser or Vowpal Wabbit [UNVERIFIED] | arm definition, context vector, discounted reward, non-stationarity handling | M6 | **BUY the algorithm, BUILD the arms.** Not before M6. |
| **Verifier library** | outlines/Instructor (constrained decoding) [UNVERIFIED]; promptfoo / inspect-ai [UNVERIFIED] | deterministic verifiers, acceptance sampling, rule-of-three audit | M1→M4 | **BUILD** — second-largest genuinely-yours component |
| **Evaluation suite** | promptfoo / inspect-ai / Langfuse evaluators [all UNVERIFIED] | golden-50 harness, regression gate | M3 | **BUY** |
| **Assembler / Handover writer** | — | templated report writer | M3 | **BUILD, trivial** |
| **Context manager plugins** | LiteLLM `enable_pre_call_checks` (context-window filter) | chunking policy per task type | M5 | **BUY the guard, BUILD the policy** |
| **Human interface** | Open WebUI (chat); Prefect UI (approvals); Langfuse (traces); semantic-router dashboard | nothing | M1 | **BUY — write no UI** |

**Net:** four components are genuinely yours — **TaskSpec + data-class gate**,
**difficulty estimator + statistics catalogue**, **GPU lease manager**, **Verifier
Library**. Everything else is configuration, a table, or ≤200 lines of glue. If you find
yourself writing a plan enumerator or a UI before M6, stop.

---

## 6. Search log

| # | Tool | Query / URL | Outcome |
|---|---|---|---|
| 1 | WebSearch | `vLLM sleep mode priority scheduling 2026 release` | **REFUSED** — session search quota (200/200) already exhausted before spawn |
| 2 | WebSearch | `vllm-project semantic-router GitHub RouteLLM 2025 2026` | REFUSED, same reason |
| 3 | WebSearch | `TensorZero LLM gateway 2026 DSPy GEPA optimizer` | REFUSED, same reason |
| 4 | WebSearch | `Palimpzest LOTUS DocETL declarative LLM query optimizer 2025 2026` | REFUSED, same reason |
| 5 | WebSearch | `Prefect 3 cache policy task caching input hash pause_flow_run wait for input` | REFUSED, same reason |
| 6 | WebFetch | `https://github.com/vllm-project/semantic-router` | **SUCCESS** — Apache-2.0, v0.3 "Themis" 2026-06-05, 5.7k stars, bindings, semantic cache, tool selection |
| 7 | WebFetch | `https://github.com/tensorzero/tensorzero` | **SUCCESS** — **archived 2026-06-12**, Apache-2.0, 11.7k stars, 5 components, DICL/best-of-N/mixture-of-N |
| 8 | WebFetch | `https://github.com/mitdbg/palimpzest` | **SUCCESS** — MIT, Abacus optimizer, CIDR 2025 + arXiv:2505.14661 |
| 9 | WebFetch | `https://github.com/ucbepic/docetl` | **SUCCESS** — MIT, agentic rewrites, VLDB 2025 / UIST 2025 / MOAR VLDB 2026; no LOTUS mention |
| 10 | WebFetch | `https://docs.litellm.ai/docs/routing` | **SUCCESS** — 7 strategies, pre-call checks, retries/cooldowns/affinity |
| 11 | WebFetch | `https://docs.prefect.io/v3/concepts/caching` | **SUCCESS** — 5 policies, key derivation, `+` composition, `INPUTS` subtraction |
| 12 | WebFetch | `https://docs.vllm.ai/en/latest/features/sleep_mode.html` | **SUCCESS** — levels 1/2, flags, 4 endpoints, no latency numbers, no priority scheduling |
| — | Skill (no web call) | bundled `claude-api` skill, Anthropic-maintained, cached 2026-06-24 | **SUCCESS** — prices, batch 50%, cache multipliers/minimums, effort |
| — | Bash (local) | `shared/prompt-caching.md`, `shared/cost-optimization.md` | **SUCCESS** — TTL economics, break-even, minimum-prefix table |

**12/12 web calls used. 5 were refused by the harness and returned nothing.**

---

## 7. Citation table

| id | authors | year | title | venue | url | located by me |
|---|---|---|---|---|---|---|
| C1 | vLLM project contributors | 2026 | vLLM Semantic Router (v0.3 "Themis: From Signals to Stateful Production Routing", 2026-06-05) | GitHub, Apache-2.0 | https://github.com/vllm-project/semantic-router | **yes** |
| C2 | TensorZero contributors | 2026 | TensorZero — gateway, observability, evaluation, optimization, experimentation (repo **archived 2026-06-12**) | GitHub, Apache-2.0 | https://github.com/tensorzero/tensorzero | **yes** |
| C3 | Liu, Russo, Cafarella, Cao, Chen P.B., Chen Z., Franklin, Kraska, Madden, Shahout, Vitagliano | 2025 | Palimpzest: Optimizing AI-Powered Analytics with Declarative Query Processing | CIDR 2025 | https://github.com/mitdbg/palimpzest | **yes** (title/authors/venue read off repo page; paper not read) |
| C4 | Russo, Sudhir, Vitagliano, Liu, Kraska, Madden, Cafarella | 2025 | Abacus: A Cost-Based Optimizer for Semantic Operator Systems | arXiv:2505.14661 | https://arxiv.org/abs/2505.14661 | **yes** (reference read off repo page; abstract not fetched) |
| C5 | Shankar, Chambers, Shah, Parameswaran, Wu | 2025 | DocETL | VLDB 2025 | https://github.com/ucbepic/docetl | **yes** (read off repo page) |
| C6 | Shankar, Chopra, Hasan, Lee, Hartmann, Hellerstein, Parameswaran, Wu | 2025 | DocWrangler (Best Paper Honorable Mention) | UIST 2025 | https://github.com/ucbepic/docetl | **yes** (read off repo page) |
| C7 | Wei, Shankar, Zeighami, Chung, Ozcan, Parameswaran | 2026 | MOAR: Multi-Objective Agentic Rewrites | VLDB 2026 | https://github.com/ucbepic/docetl | **yes** (read off repo page) |
| C8 | BerriAI / LiteLLM contributors | 2026 | LiteLLM Router documentation (strategies, pre-call checks, retries, cooldowns, affinity) | official docs | https://docs.litellm.ai/docs/routing | **yes** |
| C9 | Prefect Technologies | 2026 | Prefect 3 — Caching concepts (DEFAULT/INPUTS/TASK_SOURCE/FLOW_PARAMETERS/NO_CACHE) | official docs | https://docs.prefect.io/v3/concepts/caching | **yes** |
| C10 | vLLM project | 2026 | vLLM Sleep Mode (levels 1/2, `--enable-sleep-mode`, `/sleep` `/wake_up` `/is_sleeping` `/collective_rpc`) | official docs | https://docs.vllm.ai/en/latest/features/sleep_mode.html | **yes** |
| C11 | Anthropic | 2026 | Claude API reference — model pricing, Message Batches (50%), prompt caching multipliers and minimum prefixes, `output_config.effort` | bundled `claude-api` skill, cached 2026-06-24 | (local skill; live docs at https://docs.claude.com) | **yes** (local authoritative source, not a web fetch; **dated 2026-06-24**) |
| U1 | Ong, Almahairi, Wu, Chiang, Zhang, Gonzalez, Stoica *(author list uncertain)* | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv:2406.18665 | https://arxiv.org/abs/2406.18665 | **no — UNVERIFIED** |
| U2 | Agrawal et al. *(uncertain)* | 2025 | GEPA: Reflective Prompt Evolution (Can Outperform Reinforcement Learning) | arXiv:2507.19457 | https://arxiv.org/abs/2507.19457 | **no — UNVERIFIED** |
| U3 | Opsahl-Ong, Ryan, Purtell, Broman, Potts, Zaharia, Khattab *(uncertain)* | 2024 | Optimizing Instructions and Demonstrations for Multi-Stage LM Programs (MIPROv2) | EMNLP 2024 | — | **no — UNVERIFIED** |
| U4 | Khattab, Singhvi, Maheshwari, Zhang, Santhanam, et al. | 2023 | DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines | arXiv:2310.03714 / ICLR 2024 | https://arxiv.org/abs/2310.03714 | **no — UNVERIFIED** |
| U5 | Patel, Jha, Guestrin, Zaharia *(uncertain)* | 2024 | LOTUS: Enabling Semantic Queries with LLMs Over Tables of Unstructured and Structured Data | arXiv:2407.11418 | https://arxiv.org/abs/2407.11418 | **no — UNVERIFIED** |
| U6 | Chen, Zaharia, Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv:2305.05176 | https://arxiv.org/abs/2305.05176 | **no — UNVERIFIED** |
| U7 | Marcus, Negi, Mao, Tatbul, Alizadeh, Kraska | 2021 | Bao: Making Learned Query Optimization Practical | SIGMOD 2021 | — | **no — UNVERIFIED** (already in the user's notes) |
| U8 | Strong, Kleynhans, Kadıoğlu *(uncertain)* | ~2021 | MABWiser: Parallelizable Contextual Multi-Armed Bandits | IJAIT *(uncertain)* | https://github.com/fidelity/mabwiser | **no — UNVERIFIED** |
| U9 | Akiba, Sano, Yanase, Ohta, Koyama | 2019 | Optuna: A Next-generation Hyperparameter Optimization Framework | KDD 2019 | https://optuna.org | **no — UNVERIFIED** |
| U10 | Zheng, Yin, Xie, Huang, Sun, Yu, Cao, Kozyrakis, Stoica, Gonzalez, Barrett, Sheng *(uncertain)* | 2024 | SGLang: Efficient Execution of Structured Language Model Programs (RadixAttention) | NeurIPS 2024 | https://github.com/sgl-project/sglang | **no — UNVERIFIED** |
| U11 | Bang | 2023 | GPTCache: An Open-Source Semantic Cache for LLM Applications | NLP-OSS @ EMNLP 2023 | https://github.com/zilliztech/GPTCache | **no — UNVERIFIED** |
| U12 | LMCache contributors | 2025–26 | LMCache — KV cache offload and cross-instance reuse | GitHub | https://github.com/LMCache/LMCache | **no — UNVERIFIED** |
| U13 | Tunstall, Reimers, Jo, Bates, Korat, Wasserblat, Pereg | 2022 | Efficient Few-Shot Learning Without Prompts (SetFit) | arXiv:2209.11055 | https://arxiv.org/abs/2209.11055 | **no — UNVERIFIED** |
| U14 | Chen, Xiao, Zhang, Luo, Lian, Liu *(uncertain)* | 2024 | BGE M3-Embedding: Multi-Lingual, Multi-Functionality, Multi-Granularity Text Embeddings | arXiv:2402.03216 | https://arxiv.org/abs/2402.03216 | **no — UNVERIFIED** |
| U15 | UK AI Safety Institute | 2024–26 | Inspect AI — evaluation framework | GitHub | https://github.com/UKGovernmentBEIS/inspect_ai | **no — UNVERIFIED** |
| U16 | promptfoo contributors | 2024–26 | promptfoo — prompt/model eval matrix | GitHub | https://github.com/promptfoo/promptfoo | **no — UNVERIFIED** |
| U17 | Willard, Louf *(uncertain)* | 2023 | Efficient Guided Generation for Large Language Models (outlines) | arXiv:2307.09702 | https://github.com/dottxt-ai/outlines | **no — UNVERIFIED** |
| U18 | llama-swap contributors | 2024–26 | llama-swap — on-demand model swapping proxy | GitHub | https://github.com/mostlygeek/llama-swap | **no — UNVERIFIED** |
| U19 | Google OR-Tools team | 2026 | OR-Tools CP-SAT solver | official | https://developers.google.com/optimization/cp | **no — UNVERIFIED** |
| U20 | Langfuse contributors | 2026 | Langfuse — LLM traces, scores, evaluators | official | https://langfuse.com | **no — UNVERIFIED** |

**Counts: 11 located (C1–C11), 20 unverified (U1–U20).**
