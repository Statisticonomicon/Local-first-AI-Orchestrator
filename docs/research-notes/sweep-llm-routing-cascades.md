# Sweep: LLM Routing, Cascades, Difficulty Estimation and Model Selection
**Lens:** routing / cascades / difficulty estimation / model selection, viewed as the query-optimiser layer of the Local-First Orchestrator.
**Date:** 2026-09-11. **Status:** FINAL for this session. Search budget exhausted (12/12 tool calls; 3 refused, 3 rate-limited); see §5.

> Tool-budget note, stated up front because it changes how you should read this file: this
> session's **WebSearch quota was already exhausted before I made a single call** (200/200
> consumed by earlier runs). Everything below was verified through **WebFetch against the arXiv
> API, the LiteLLM docs and GitHub**, or is explicitly tagged **UNVERIFIED**. The UNVERIFIED
> items are recalled from training, are probably right, and must be checked by a downstream
> verifier before anything is cited externally. I have not invented a single author list, year
> or number — where I am unsure of an author list I say so rather than guessing.

---

## 1. Executive findings

1. **The Selinger analogy is the wrong one, and this is the most important correction to the brief.** A SQL optimiser chooses among plans that are *semantically equivalent* — every plan returns the same rows, only cost differs. AI plans are **not** semantically equivalent: Haiku-with-1-sample and Opus-with-5-samples return different answers. The structurally correct DB ancestor is **approximate query processing / online aggregation / anytime algorithms** (trade answer quality for cost, with a confidence statement), not join-order enumeration. Selinger DP, Cascades memo and DPhyp solve a combinatorial problem you do not have. Build the AQP machinery; skip the enumerator.

2. **Your plan space is tiny — roughly 10^2 to 10^4 plans — so the optimiser should be a table plus a small local search, not a search engine.** Join-order space is n!; that is *why* System R needed DP. (task_type × size-bucket × objective) → plan is a lookup. A Cascades-style memo here is ceremony. Spend the engineering on the **cost model and the feedback loop**, which is where DB optimisers actually fail too (Leis et al.).

3. **Cascades beat routers whenever verification is cheap relative to generation; routers beat cascades when generation is expensive and verification is unreliable.** This is the single most actionable rule in the whole sweep, and it decides your OCR design. A router must predict difficulty *ex ante* from the prompt; a cascade *runs the cheap model and measures*. OCR has a cheap, strong, non-LLM verifier (confidence scores, dictionary/regex/checksum validation, re-OCR agreement) — so **the OCR workload should be a cascade, not a router.** AutoMix (arXiv:2310.12963) is the canonical ex-post design; FrugalGPT (arXiv:2305.05176) is the canonical cascade-with-scorer.

4. **Difficulty estimation is genuinely the cardinality estimation of AI, and it is weak in a specific, exploitable way.** Published routers are trained on O(10^4–10^5) labelled preference pairs (RouteLLM used Chatbot Arena preference data) and are tuned to *broad, heterogeneous* benchmarks. You have 3–5 task types. A hand-written Capability Matrix already captures almost all of the signal a learned router extracts from task heterogeneity — so **the evidence that a learned router beats a rule-based one for a single user with a narrow task distribution is thin to nonexistent.** No paper I located evaluates that regime. Do not build a learned router in M1.

5. **The estimand you are missing is output length, not difficulty.** Output length is the true structural analogue of cardinality: it is a *size*, it determines cost and latency near-linearly, it is predictable from cheap features, and in a multi-step pipeline step k's output size is step k+1's input size — so it **compounds multiplicatively exactly as join cardinality does**. The routing literature ignores it; the serving-scheduler literature uses it (length prediction for SJF-style scheduling). This directly feeds your GPU Resource Manager leases, batch sizing and budget prediction. Build it in M2. (Prior art recalled but UNVERIFIED — see §3.)

6. **The "interesting orders / physical properties / enforcers" transfer is real and under-exploited.** Physical properties of an AI plan: (a) which model is *currently resident* on which GPU, (b) whether a prompt prefix is already in the vLLM prefix cache or an Anthropic cache block, (c) output format/grammar, (d) tokenizer/context format, (e) whether the corpus is already embedded in Qdrant. Enforcers are model swap (tens of seconds of VRAM churn), re-prompt/re-format, re-embed. **A plan that is nominally cheaper can be dominated by one that reuses a resident model and a warm cache** — exactly like a sort-merge join winning because the input is already sorted. Your Scheduler's "model grouping" idea is this concept; name it properly and let the cost model see it.

7. **Bandits for routing under a spend cap are now a real, 2026-dated literature, and one paper matches your Budget Governor almost exactly.** WISERouter (Li, Gao, Lakshmanan, arXiv:2607.23765, 2026) formulates routing as a **constrained contextual multi-armed bandit with workload budget enforcement** and proves sublinear O(√T) regret. UniScale (arXiv:2605.30898, 2026) uses **LinUCB to jointly choose model routing *and* test-time scaling (sample count)** — which is precisely your "tier + sampling count" plan variable, and the closest published thing to your whole ask. OrcaRouter (arXiv:2605.30736, 2026) is a production LinUCB router with hybrid offline/online learning, reported 2nd on **RouterArena** at 75.54% accuracy for $1.00/1000 queries.

8. **Bao's actual lesson — Thompson sampling over a small discrete hint set, not over the plan space — is the right learned component for you, and it is cheap.** Concretely: ≤8 plan hints per task type, Beta-Bernoulli posterior on verifier pass rate, cost-aware arm elimination. Zero LLM tokens, ~50 lines of code, useful after ~30 observations per task type. That is your M6 calibration deliverable. Do not train a BERT router.

9. **Almost every pre-built component you need for the mechanical part already exists in LiteLLM, and you should not rebuild it.** The LiteLLM Router documents `simple-shuffle` (default), `least-busy`, `usage-based-routing`, `rate-limit-aware` / `rate-limit-aware-v2`, `latency-based-routing`, `cost-based-routing` and `custom`, plus ordered fallbacks, cooldowns (default 3 failures/minute → 1 minute cooldown), retries with exponential backoff, weighted failover, session affinity, tag routing, budget routing and traffic mirroring. **`custom` is your integration point**: your optimiser decides the plan, LiteLLM executes the mechanics. Verified from the docs this session.

10. **`vllm-project/semantic-router` graduated into the vLLM org and is at v0.3 "Themis" (released 2026-06-05), 5.7k stars** — a "programmable Mixture-of-Models router for heterogeneous LLM inference" with a signal-driven decision architecture and semantic caching. This is the most credible open-source, self-hostable router to sit *in front of* your local vLLM tier. Verified from GitHub this session. Its semantic-cache half is arguably more valuable to you than its routing half.

---

## 2. Technique-by-technique

Each entry gives: (i) home-domain behaviour, (ii) AI-side mechanism, (iii) prior art, (iv) where it breaks, (v) confidence, (vi) actionability (component + milestone + pre-built?).

### 2.1 Cascade with a deferral scorer — FrugalGPT

(i) **Home domain.** Nothing in SQL; the ancestor is the cascade classifier in vision (Viola–Jones) and, in DB terms, a cheap filter predicate evaluated before an expensive one (predicate reordering by selectivity/cost ratio). You pay a cheap test first and only escalate the survivors.

(ii) **AI mechanism.** Order models cheapest→dearest. Run model 1; a **learned scorer** `g(prompt, answer) → [0,1]` estimates answer reliability; if `g < τ_1`, discard and call model 2; repeat. τ thresholds are fitted on a held-out set to hit a budget. FrugalGPT reports up to **98% cost reduction** matching GPT-4 quality, or **+4% accuracy over GPT-4 at equal cost** (abstract, verified).

(iii) **Prior art.** FrugalGPT — Chen, Zaharia, Zou, arXiv:2305.05176 (2023-05-09), **located**. Also "Fly-Swat or Cannon?" meta-model for cost-effective model choice (UNVERIFIED, recalled as Šakota/Peyrard/West, WSDM 2024).

(iv) **Where it breaks.** FrugalGPT's headline numbers come from benchmarks with short, verifiable answers (HEADLINES, OVERRULING, COQA) where a small scorer can judge correctness. The scorer is the whole trick, and on open-ended generation it is roughly as hard as the task. Also, the 98% figure is a *ceiling* achieved by exploiting a benchmark where a cheap model is nearly always right — treat it as an upper bound, not an expectation.

(v) **Confidence: HIGH** that the mechanism transfers to OCR; **LOW** that the cost numbers do. Reason: OCR has a *non-learned* verifier (confidence, dictionary, checksum, re-read agreement), which is a strictly better scorer than anything FrugalGPT trains — so the mechanism is on firmer ground here than in the paper, while the benchmark-specific savings are not transferable.

(vi) **Actionability.** Router + Verifier Library; **M3–M4 (OCR DBVR)**, with a toy version in M1. Pre-built: no scorer exists off the shelf; the *escalation plumbing* is LiteLLM ordered fallbacks + your own thresholds. Build the scorer as classical code (confidence + regex + checksum), not a model.

### 2.2 Ex-post self-verification cascade — AutoMix

(i) **Home domain.** Mid-query re-optimisation (Kabra & DeWitt): run, observe the actual, correct the plan. AutoMix is that idea with the "actual" being answer quality rather than cardinality.

(ii) **AI mechanism.** The small model answers *and then* few-shot self-verifies its own answer. Because self-verification is noisy, a **meta-verifier** — framed as a POMDP over the latent correctness state — decides escalate/accept, rather than thresholding the raw self-verification score. Reported **>50% cost reduction at comparable performance** (abstract, verified).

(iii) **Prior art.** AutoMix: Automatically Mixing Language Models — Aggarwal, Madaan, Anand, Potharaju, Mishra, Zhou, Gupta, Rajagopal, Kappaganthu, Yang, Upadhyay, Faruqui, Mausam; arXiv:2310.12963 (2023-10-19), **located**. **Correction to the brief:** you listed this as "Madaan et al. 2023"; the arXiv v5 first author is **Pranjal Aggarwal**. Venue (NeurIPS 2024) UNVERIFIED.

(iv) **Where it breaks.** LLM self-assessment is systematically overconfident and miscalibrated; the POMDP meta-verifier is a patch over that, and it needs labelled data to fit its observation model. For OCR you have a *better* signal than self-verification, so the POMDP is unnecessary complexity — **use it only for the non-OCR quick-task loop**, where no external verifier exists.

(v) **Confidence: HIGH** for the architectural claim (ex-post beats ex-ante when verification is affordable); **MEDIUM** for the meta-verifier being worth its complexity at your scale.

(vi) **Actionability.** Verifier Library + Router; **M1 (quick-task loop)**. Pre-built: no. ~100 lines. The reusable idea is "never threshold a raw self-confidence score; calibrate it against observed outcomes first" — which lands in M6.

### 2.3 Ex-ante quality-gap router — Hybrid LLM

(i) **Home domain.** Cardinality estimation before execution: predict the hard thing from cheap features, commit to a plan, live with the error.

(ii) **AI mechanism.** Train a small encoder (DeBERTa-class) to predict the **quality gap** between a small and a large model on a given query; route to the small model when the predicted gap is below a threshold. The threshold slides to trade cost against quality, producing a Pareto curve.

(iii) **Prior art.** "Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing", Ding et al., ICLR 2024 — **UNVERIFIED**. My title search matched a *different, unrelated* 2025 paper ("Hybrid LLM Routing for Efficient App Feedback Classification", Abedini & Heydarnoori, arXiv:2507.08250, located; 98.4–100.4% of zero-shot accuracy at 67.8%/66.3% cost reduction on app-review classification). Do not conflate them. Note that **Laks V. S. Lakshmanan** appears on both the recalled Ding et al. author list and on the located WISERouter (§2.9), which is weak corroboration of the lineage, not proof.

(iv) **Where it breaks.** Predicting a quality *gap* requires paired quality labels from both models on in-distribution data — thousands of them. For a single user this is the expensive part, and the labels go stale every time a model version changes. **This is the analogue of DB statistics going stale after a bulk load, except your "bulk load" is a model release, which happens monthly.**

(v) **Confidence: MEDIUM** on the mechanism (well established), **HIGH** that it is a bad fit for you in M1–M4 for the data-cost reason.

(vi) **Actionability.** Router / Capability Matrix; **M6 at the earliest, probably never**. Pre-built: RouteLLM ships trained routers of this family (§2.4).

### 2.4 Preference-data routing with calibrated thresholds — RouteLLM

(i) **Home domain.** A cost model calibrated against observed outcomes, with a knob that trades a quality target against resource use.

(ii) **AI mechanism.** Train a binary router from **human preference data** (which of two models won) rather than from task labels. Four router families: similarity-weighted ranking, **matrix factorisation**, BERT classifier, causal LLM classifier. Crucially, RouteLLM **calibrates the threshold** so that a user-specified *fraction* of calls go to the strong model, making the cost/quality dial interpretable. Reported **>2× cost reduction in certain cases** without quality loss (abstract, verified).

(iii) **Prior art.** RouteLLM: Learning to Route LLMs with Preference Data — Ong, Almahairi, Wu, Chiang, Wu, Gonzalez, Kadous, Stoica; arXiv:2406.18665 (2024-06-26), **located**; open source (`lm-sys/RouteLLM`). Venue (ICLR 2025) UNVERIFIED.

(iv) **Where it breaks in your setting — badly.** RouteLLM routes between *exactly two* model classes (strong/weak) and is trained on Chatbot Arena chat preferences. You have **six tiers** (L0/L1/L2/C1/C2 + refusal fallback) and a workload that is mostly OCR and document processing — nothing like Arena chat. The transferable piece is **not the trained router** but the **threshold-calibration trick**: express the policy as "send ≤ X% of traffic to C1", solve for the threshold on your own logged scores. That piece is 20 lines and is genuinely worth stealing.

(v) **Confidence: HIGH** on the calibration trick; **HIGH** that the shipped checkpoints are out of distribution for you.

(vi) **Actionability.** Budget Governor (the %-to-cloud dial is a budget control, not a routing control); **M2**, refined in M6. Pre-built: yes, `lm-sys/RouteLLM` — but use it as a reference implementation, not a dependency.

### 2.5 Routing benchmarks — RouterBench, VL-RouterBench, RouterArena

(i) **Home domain.** TPC-H / the Join Order Benchmark: a fixed workload plus ground-truth costs so optimisers can be compared without running them.

(ii) **AI mechanism.** Precompute every (query, model) outcome once, then evaluate any router *offline* by table lookup — you can replay a router over 405k precomputed inference outcomes without spending a token. **This is the mechanism you should copy.** Build a small private RouterBench for your five task types: run your golden set of 50 OCR pages against every tier once, store outcome + cost + latency in PostgreSQL, and thereafter evaluate candidate routing policies by replay, for free.

(iii) **Prior art.** RouterBench — Hu, Bieker, Li, Jiang, Keigwin, Ranganath, Keutzer, Upadhyay; arXiv:2403.12031 (2024-03-18), 405k inference outcomes, **located**. VL-RouterBench — Huang, Lin, Zhang, Wang, Liu, Lu, Li, Huang; arXiv:2512.23562 (2025-12-29), 30,540 samples × 17 models = 519,180 pairs, **located** — *this is the vision-language one and therefore the one closest to your OCR workload*. **RouterArena** — a 2026 leaderboard referenced in the OrcaRouter abstract; I have it only second-hand and could not fetch it (**PARTIALLY VERIFIED**: existence attested by a located abstract, no paper/URL of its own confirmed).

(iv) **Where it breaks.** Offline replay assumes the outcome of (query, model) is deterministic and independent of the plan. With temperature > 0, self-consistency sampling, or agentic loops, it is not — the table gives you a *sample*, not the value. Fine for tier comparison; wrong for evaluating sampling-count choices. (JOB has the same flaw in reverse: fixed cardinalities hide the estimation problem.)

(v) **Confidence: HIGH** on the replay methodology; **MEDIUM** on RouterArena's details.

(vi) **Actionability.** Evaluation Suite; **M0 foundations** (this is cheap and unblocks everything downstream — the golden set of 50 pages IS your RouterBench). Pre-built: the datasets are public; the harness is 50 lines of SQL and pandas.

### 2.6 Preference-aligned / policy-described routing — Arch-Router

(i) **Home domain.** Query hints and session-level `SET` directives: the user declares intent, the optimiser honours it rather than inferring it.

(ii) **AI mechanism.** Instead of predicting which model scores higher on a benchmark, match the query to **user-declared domains ("travel") or action types ("image editing")** written in natural language, then map those to models by a policy the operator edits. A small (1.5B-class) router model does the matching. The point is that benchmark-optimal ≠ preference-optimal, and that the routing policy should be **editable text, not learned weights**.

(iii) **Prior art.** Arch-Router: Aligning LLM Routing with Human Preferences — Co Tran, Salman Paracha, Adil Hafeez, Shuguang Chen; arXiv:2506.16655 (2025-06-19), **located**. Ships in katanemo's Arch gateway (gateway status in 2026 UNVERIFIED).

(iv) **Where it breaks.** It replaces a hard estimation problem with a taxonomy-maintenance problem, and taxonomies rot. Also, matching *intent* says nothing about *difficulty* — "image editing" doesn't tell you whether this particular edit is easy. For your project it is complementary to, not a substitute for, difficulty estimation.

(v) **Confidence: HIGH** that this is the right philosophy for a single-operator system (declared policy beats learned policy when you are the only user and you know your own workload); **MEDIUM** on the 1.5B router being worth its VRAM versus regex + embedding kNN.

(vi) **Actionability.** Capability Matrix + Intake/TaskSpec — **this is essentially a validation of your existing design**: your Capability Matrix *is* a preference-aligned routing policy. **M0/M1**. Pre-built: yes (Arch), but a YAML table plus `sentence-transformers` kNN gets you the same thing at zero VRAM.

### 2.7 Semantic routing in the serving layer — vllm-project/semantic-router

(i) **Home domain.** A mid-tier that sits between the client and the engines and makes the physical-operator choice: which replica, which index, which cache.

(ii) **AI mechanism.** A "programmable Mixture-of-Models router for heterogeneous LLM inference": classify the request from signals, apply operator policy, dispatch to the right backend, and short-circuit via **semantic caching** when a near-duplicate request has been served.

(iii) **Prior art.** `github.com/vllm-project/semantic-router`, **located**: 5.7k stars, 933 forks, maintained under the vLLM project, **v0.3 "Themis" released 2026-06-05** ("From Signals to Stateful Production Routing"), with published work on semantic caching and routing optimisation. Exact classifier internals not documented on the page I fetched.

(iv) **Where it breaks.** It routes *requests to backends*. It does not decompose a task, choose a sampling count, pick a verifier or manage a budget across a 1,000-document job. It is a layer beneath your optimiser, not the optimiser. Also: semantic caching is dangerous for OCR (near-duplicate pages are *not* interchangeable) — the cache-hit criterion must be exact-hash on page image, never embedding similarity.

(v) **Confidence: HIGH** on status and role (fetched today); **MEDIUM** on how cleanly it composes with LiteLLM (two routers in series is a debugging hazard — see §4).

(vi) **Actionability.** Sits at the vLLM tier (L0/L1); **M2 (scheduler/batching)**, optional. Pre-built: yes. Recommendation: **take the semantic cache, defer the router** — you already have LiteLLM for dispatch.

### 2.8 The gateway layer — LiteLLM Router

(i) **Home domain.** The execution engine's operator library: you do not write your own hash join, you emit a plan that names one.

(ii) **AI mechanism.** Verified from `docs.litellm.ai/docs/routing` today, LiteLLM Router provides, by exact name: **`simple-shuffle`** (default, recommended), **`rate-limit-aware-v2`** (async), **`latency-based-routing`**, **`rate-limit-aware`**, **`least-busy`**, **`usage-based-routing`**, **`cost-based-routing`**, **`custom`**. Plus: ordered **fallbacks** via the `order` parameter (order=1 → 2 → 3), **cooldowns** (default: 3 failures in a minute → cooled for a minute; configurable globally or per deployment), **retries** with exponential backoff for rate limits and immediate retries otherwise (`num_retries` at request/deployment/router level), **weighted failover** (re-pick within the model group before crossing groups), **session affinity** (pin a conversation to the deployment that served its first request), **tag-based routing** and **budget routing** (documented elsewhere in the site), and **traffic mirroring** for silent evaluation.

(iii) **Prior art.** The docs themselves; **located**.

(iv) **Where it breaks.** Every one of those strategies is a *load-balancing* policy over deployments of the same logical model. None of them is a *quality* policy. `cost-based-routing` picks the cheapest deployment that can serve the request — it does not decide whether the task deserves a cheap model. **The gap between LiteLLM and your ask is exactly the gap between a scheduler and an optimiser**, and that gap is your custom code. Say this in the README so nobody re-litigates it.

(v) **Confidence: HIGH** (fetched today).

(vi) **Actionability.** **M0.** Your Router emits a plan; `custom` routing strategy + tag routing executes it; budget routing and virtual-key budgets back the Budget Governor; traffic mirroring gives you free shadow-evaluation of a candidate policy (the AI analogue of running a new optimiser in "explain-only" mode against production traffic — use it).

### 2.9 Routing as a constrained bandit under a spend cap — WISERouter

(i) **Home domain.** Bandits-with-knapsacks: sequential decisions maximising reward subject to a resource budget that depletes, with regret measured against the best budget-feasible policy in hindsight.

(ii) **AI mechanism.** Formulate per-query model choice as a **constrained contextual multi-armed bandit**, arms = models, context = query features, reward = quality, consumption = tokens/dollars, with explicit **workload budget enforcement**; reported **sublinear O(√T) regret** while adhering to the budget (abstract, verified).

(iii) **Prior art.** WISERouter: LLM Routing with Workload Budget Constraint — Yifei Li, Zihui Gao, Laks V. S. Lakshmanan; arXiv:2607.23765 (2026-07-26), **located**. This is the direct answer to your brief's question "any paper that does routing as a constrained bandit" — **yes, and it is two months old.**

(iv) **Where it breaks.** O(√T) regret is an asymptotic statement. With T ≈ a few hundred tasks per month for one user, you are entirely inside the constant factor; the bound tells you nothing about your regime. Also, "budget" in the paper is a per-workload token/cost cap; your Budget Governor also gates on **data class**, which is a *hard feasibility constraint*, not a cost — a bandit must never be allowed to explore a cloud arm for local-only data. **Keep the data-class gate outside the bandit, as a pre-filter on the arm set.** That is a correctness requirement, not a tuning choice.

(v) **Confidence: HIGH** that the paper exists and matches (located); **MEDIUM** that its algorithm beats a fixed table at your volume — see finding 4.

(vi) **Actionability.** Budget Governor + Router; **M6 (calibration)**. Pre-built: no. Implement the *shape* (arm set filtered by the data-class gate, then cost-aware Thompson sampling), not the paper's algorithm.

### 2.10 Joint routing + test-time scaling — UniScale

(i) **Home domain.** Choosing a physical operator *and* its parameters together (e.g. join algorithm and its memory grant / degree of parallelism) rather than sequentially — because the best algorithm depends on the grant.

(ii) **AI mechanism.** Treat **model choice and test-time scaling (how many samples / how much reasoning) as a single arm** in a contextual bandit, solved with **LinUCB**, giving one unified quality–cost trade-off instead of two independently tuned knobs.

(iii) **Prior art.** UniScale: Adaptive Unified Inference Scaling — Kaiyu Huang, Xingyu Wang, Mingze Kong, Zhubo Shi, Yuqian Hou, Hong Xu, Zhongxiang Dai, Minchen Yu, Qingjiang Shi; arXiv:2605.30898 (2026-05-29), **located**. **This is the closest published work to your actual ask** (plan = model × sampling count, optimised against a cost objective).

(iv) **Where it breaks.** It unifies two of your plan dimensions. Your plan has at least seven (decomposition, tier, sampling count, verifier, batching, caching, prompt variant, decoding params). Extending LinUCB to a 7-dimensional discrete arm space explodes the arm count and destroys the sample efficiency that made it viable. **The fix is the DB one: factorise.** Decide decomposition and data class by rules; decide caching and batching by the executor; leave only (tier × sampling count × prompt variant) — maybe 8–12 arms — to the bandit.

(v) **Confidence: HIGH** (located, abstract matches).

(vi) **Actionability.** Router + Verifier (acceptance sampling count); **M6**, prototyped in M2. Pre-built: no.

### 2.11 Production LinUCB routing, and the 2026 leaderboard — OrcaRouter

(i) **Home domain.** LEO: learn from executed plans, feed actuals back into the estimator, blend prior statistics with observed outcomes.

(ii) **AI mechanism.** **Hybrid offline–online learning**: pretrain the router on logged/benchmark data, then update online with LinUCB as live outcomes arrive. Reported **2nd on RouterArena at 75.54% accuracy for $1.00 per 1,000 queries** (abstract, verified).

(iii) **Prior art.** OrcaRouter: Production-Oriented LLM Router — Zhenghua Bao, Fengya Tian, Chris Zhang, Zhenjun Chen, Xile Ma, Yi Shi; arXiv:2605.30736 (2026-05-29), **located**.

(iv) **Where it breaks.** The offline half needs a RouterBench-scale corpus you do not have; and the reported operating point ($1.00/1000 queries ≈ $0.001/query) is a *chat* economics regime. Your OCR job is 1,000 documents of multi-page images — two to three orders of magnitude more tokens per item. The leaderboard's cost axis does not transfer.

(v) **Confidence: HIGH** on existence and numbers; **HIGH** that the economics do not transfer to OCR.

(vi) **Actionability.** Evidence, not a component. The transferable structure is **offline prior + online update**, which is precisely your Capability Matrix (prior) + Langfuse-logged outcomes (update). **M6.**

### 2.12 Other 2026 bandit routers located (short form)

All **located** via the arXiv API this session; none is a dependency, each contributes one idea:

- **TRACE-ROUTER: Task-Consistent and Adaptive Online Routing for Agentic AI** — Ritik Raj, Souvik Kundu, Sarbartha Banerjee, Dheemanth Joshi, Ishita Vohra, Tushar Krishna; arXiv:2607.22465 (2026-07-24). Contextual bandit at the **task level with delayed task-level feedback**; +7–8 accuracy points over latency-matched baselines on τ²-Bench. **Idea to steal: route once per task, not per call — switching models mid-task costs consistency.** This directly contradicts naive per-step routing in an agentic loop and matters for your C2 "ultracode" runs.
- **Correlation-Aware Contextual Bandits with Surrogate Rewards for LLM Routing** — Ajay Narayanan Sridhar, Ronak Singh, Mehrdad Mahdavi, Vijaykrishnan Narayanan; arXiv:2607.09015 (2026-07-10). Exploits **correlated arms** (models fail on the same hard queries) and **surrogate rewards** (a cheap proxy when the true quality label is unavailable). **Idea to steal: model correlation is the reason a cascade's second stage often fails too — your escalation policy should escalate across *families*, not just up the size ladder.**
- **Learning to Route LLMs from Implicit Cost–Performance Preferences via Meta-Learning** — Jiahao Zeng, Ming Tang, Ningning Ding; arXiv:2606.06178 (2026-06-04). Meta-learning so a router adapts to a *new* user's cost/quality preference from few interactions. Relevant to the cold-start problem you will have.
- **Online Learning with LLM Experts from Limited Feedback** — Wang Wei, Soumyabrata Pal, Koyel Mukherjee, Franck Dernoncourt, Ryan A. Rossi, Branislav Kveton, Hoda Eldardiry; arXiv:2609.05820 (2026-09-05, six days old). Full-information regret Õ(dT/√m), bandit regret Õ(dT√(K/m)) with m the feedback budget. **This is the theory for "how few quality labels can I get away with", which is your real constraint as a single user.**
- **RouteLMT: Learned Sample Routing for Hybrid LLM Translation Deployment** — Yingfeng Luo, Hongyu Liu, Dingyang Lin, Kaiyan Chang, Chenglong Wang, Bei Li, Quan Du, Tong Xiao, Jingbo Zhu; arXiv:2604.22520 (2026-04-24). Quality–budget Pareto frontier for a **per-sample** routing decision in a production pipeline — the closest published analogue to routing 1,000 OCR documents item by item.

### 2.13 Surveys, 2025–2026

(i) **Home domain.** Chaudhuri's decomposition (search space / cost model / enumeration) — the survey that gives everyone a shared vocabulary.

(ii) **AI mechanism.** Two located surveys give you the field's current taxonomy:
- **Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey** — Yasmin Moslem, John D. Kelleher; arXiv:2603.04445 (2026-02-23), **located**. Covers routing *and* cascading together, organised by query difficulty, preferences, clustering, **uncertainty quantification** and RL. **This is the single best entry point and it is six months old — read this instead of the 2025 ones.**
- **Towards Efficient Multi-LLM Inference: Characterization and Analysis of LLM Routing and Hierarchical Techniques** — Adarsh Prasad Behera, Jaya Prakash Champati, Roberto Morabito, Sasu Tarkoma, James Gross; arXiv:2506.06579 (2025-06-06), **located**. Characterisation/measurement angle, edge-inference flavour.

(iii) **Prior art.** As above. The brief's "Doing More with Less" (Varangot-Reille et al. 2025) is **UNVERIFIED** — not located, and in any case superseded by Moslem & Kelleher for your purposes.

(iv) **Where it breaks.** Surveys index the *published* design space, which is overwhelmingly "one user query → one model". Almost none of it addresses your actual problem: a **batch job of 1,000 items with a shared budget, a deadline, and a sampled audit**. That regime lives in the DB and scheduling literature, not the routing literature. Be aware you are off the map here — which is also where the contribution is.

(v) **Confidence: HIGH** (both located).

(vi) **Actionability.** Reading, M0. The taxonomy ("difficulty / preference / clustering / UQ / RL") is a good skeleton for your HANDOVER.md §Architecture.

### 2.14 Difficulty and complexity estimation — the cardinality-estimation analogue

(i) **Home domain.** Estimate the size of an intermediate result from histograms and independence assumptions; be wrong by orders of magnitude; watch the optimiser pick a catastrophic plan (Ioannidis & Christodoulakis 1991 on error propagation; Leis et al. 2015 showing estimates are the dominant error source in practice).

(ii) **AI mechanism.** Features actually used in the literature and in practice, roughly in increasing cost:
  1. **Surface features** — input length, token count, presence of code/math/tables, language, number of constraints. Free; weak but non-trivial.
  2. **Small-model perplexity / predictive entropy** over its own draft answer. One cheap forward pass; correlates with difficulty; **badly calibrated** — entropy conflates "hard question" with "many valid phrasings".
  3. **Encoder classifier** (BERT/DeBERTa) trained on observed quality gaps (§2.3). Strongest reported ex-ante signal; needs O(10^4) labels.
  4. **LLM self-assessment** ("how confident are you?"). Cheap in engineering, expensive in tokens, systematically **overconfident**; AutoMix's meta-verifier exists precisely because raw self-assessment is unusable.
  5. **Embedding kNN to past outcomes** — embed the prompt, look up the k nearest previously-executed tasks in Qdrant, use their observed pass rates. **This is the direct analogue of a DB's histogram/sample-based estimator, it is the cheapest thing that actually adapts, and you already have Qdrant.** Strongly recommended.
  6. **Empirical hardness models** (the SAT/CSP tradition): hand-engineered features + a regressor predicting runtime/quality. The honest name for what you should build.

(iii) **Prior art.** Located this session as *evidence that difficulty estimation is the organising axis*: Moslem & Kelleher's survey organises routing partly by query difficulty and uncertainty quantification (arXiv:2603.04445); Behera et al. describe allocating compute "based on query complexity" (arXiv:2506.06579). **Adaptive-RAG** (Jeong et al. 2024) — a small classifier over query complexity choosing no-retrieval / single-step / multi-step retrieval — is the cleanest published instance of "classify difficulty, choose a *strategy* not just a model", but is **UNVERIFIED** (my targeted arXiv query was rate-limited). **Self-Route** (Li et al. 2024) — let the model decline, then fall back from RAG to long context — likewise **UNVERIFIED**.

(iv) **Where it breaks — and this is the crux of the brief.** Three disanalogies, in order of importance:
  - **Errors do not compound the way cardinality errors do.** A 5-way join chains five estimates multiplicatively; your pipelines are 3–8 steps and mostly *sequential text transforms*, so a difficulty misestimate at step 2 does not exponentially corrupt step 5. Cardinality estimation is the weak link in DB *because of the compounding*. Remove the compounding and the estimator matters much less. **Your optimiser is therefore structurally more robust than a query optimiser — do not over-invest here.**
  - **You can afford to just run it.** A DB cannot execute a plan to learn its cost. You *can* execute the cheap model on a sample of 50 pages for a few cents. When measurement is affordable, estimation is a premature optimisation. This is why **cascades and pilot runs dominate ex-ante routers in your regime.**
  - **The estimand is fuzzy.** "Cardinality" is a number with a ground truth. "Difficulty" is only defined relative to a quality threshold you have not yet fixed. Fix the acceptance criterion *first* (your Verifier Library), and difficulty becomes "P(this item passes verifier V under plan P)" — a well-posed Bernoulli parameter you can actually estimate, and which a Beta posterior handles with ~30 observations.

(v) **Confidence: HIGH** on the disanalogies (they follow from structure, not from citation); **MEDIUM** on the specific accuracy figures in the literature, which I could not re-verify in this session and therefore do not quote.

(vi) **Actionability.** Router + Context Manager; **M1 (surface features + Beta posteriors), M5/M6 (embedding kNN over Qdrant)**. Pre-built: Qdrant gives you the kNN; the pass-rate table is a PostgreSQL view. **Do not train a classifier before M6, and only then if replay on your private RouterBench (§2.5) shows it beats the table.**

### 2.15 Output-length estimation — the estimand the routing literature ignores

(i) **Home domain.** Cardinality, properly understood: a *size* estimate that determines buffer allocation, join order and parallelism, and that compounds through the plan.

(ii) **AI mechanism.** Predict output token count from the prompt before generating, using a small regressor or a percentile bucket per (task_type, input_size). Uses: (a) cost prediction for the Budget Governor, which currently cannot price a job before running it; (b) **GPU lease duration** for your Resource Manager; (c) **batch composition** — grouping similar-length requests raises vLLM throughput and cuts head-of-line blocking; (d) deadline feasibility for day/night mode.

(iii) **Prior art.** UNVERIFIED. I recall sequence-length-prediction work for LLM serving schedulers (response-length perception for scheduling, 2023; learning-to-rank for LLM scheduling, 2024) but **could not locate any of it in this session** — treat as a lead, not a citation.

(iv) **Where it breaks.** Length is bimodal for many tasks (a refusal is 20 tokens, an answer is 2,000), so point estimates are misleading; use quantiles. For OCR, length is *actually predictable* from the page image (text density), which makes your first workload the ideal place to build and validate this.

(v) **Confidence: MEDIUM-HIGH** on the value (it follows from how vLLM batching works); **LOW** on prior art, since I located none.

(vi) **Actionability.** Scheduler + GPU Resource Manager + Budget Governor; **M2**. Pre-built: no. Start with a per-(task_type) empirical quantile table from Langfuse logs — zero modelling.

### 2.16 Bao's lesson, correctly applied

(i) **Home domain.** Bao does **not** learn a cost model or a plan. It learns, by Thompson sampling over a **small discrete set of hint sets**, which coarse steer to give the existing optimiser — accepting the optimiser's competence and correcting only its systematic biases.

(ii) **AI mechanism.** Define ≤8 **plan hints** per task type, e.g. `{L0×1, L0×3+vote, L1×1, L1×1+verify+escalate, C1-Haiku-batch, C1-Sonnet×1, C1-Sonnet+cache, C2-agent}`. Maintain a Beta(α,β) posterior on verifier pass per (task_type, hint). Each job: sample from each posterior, pick the arm maximising `E[quality] − λ·cost` subject to the data-class-filtered arm set, execute, update. **Zero LLM tokens, no training set, works from the first observation, degrades gracefully to the prior (your Capability Matrix) when data is scarce.**

(iii) **Prior art.** The AI-side instantiations located this session are §2.9–2.12 (WISERouter, UniScale, OrcaRouter, TRACE-ROUTER). None of them is *Bao-shaped* in the key respect — they learn over models, not over **hint sets that steer an existing rule-based planner**. **That specific framing appears to be unoccupied in the AI literature.** Stated as a gap, with LOW-MEDIUM confidence given my search budget was cut short: absence of evidence here is weak evidence of absence.

(iv) **Where it breaks.** Bao's hint sets are *semantics-preserving* (`disable hashjoin` cannot change the answer). Your hints change the answer. So the reward must be measured by a verifier, and the exploration must be **safe**: never explore a plan that would breach the data-class gate, and cap exploration on expensive arms explicitly (that is the knapsack constraint, §2.9).

(v) **Confidence: HIGH** that this is the right learned component at your scale; **MEDIUM** that it beats a frozen table within your first year of data.

(vi) **Actionability.** Router + Budget Governor; **M6**, with the logging that feeds it built in **M1** (log `(task_type, hint, cost, latency, verifier_outcome)` from day one, or M6 has nothing to learn from — this is the one thing that is expensive to retrofit).

### 2.17 AQE / pilot-then-replan, and mid-execution re-optimisation

(i) **Home domain.** Spark AQE: run a stage, read the real statistics off the shuffle, re-plan the remainder (switch join strategy, coalesce partitions). Kabra & DeWitt / Markl: detect that an estimate was badly wrong mid-query and re-optimise.

(ii) **AI mechanism.** You already have this in Routing Policy v0 and it is the strongest part of your design. Make it explicit as two operators: **(a) PILOT** — run 5% of the corpus, measure actual pass rate, actual tokens/item, actual throughput; re-solve the plan for the remaining 95% with *measured* rather than estimated parameters. **(b) ESCALATE** — per-item re-optimisation after 2 failed verifications. Add a third: **(c) ABORT/PAUSE** — if the pilot shows the job will breach budget or deadline, stop and surface the trade-off (Prefect approval pause) rather than burning the budget. That is the "materialisation point" of your plan and it is where the human belongs.

(iii) **Prior art.** Spark AQE (DB side, in your notes). AI side: no located paper does pilot-then-replan over a document corpus. The closest located idea is OrcaRouter's offline-prior/online-update (§2.11) and TRACE-ROUTER's delayed task-level feedback (§2.12).

(iv) **Where it breaks.** Pilot sampling assumes the 5% is representative. Document corpora are **not** i.i.d. — they arrive in batches by source, scanner, era, language. **Stratify the pilot by whatever metadata you have** (source, scan date, page count), or your measured pass rate will be optimistic. This is exactly the DB problem of a non-uniform column with a single-bucket histogram, and it has the same fix: stratify.

(v) **Confidence: HIGH** (structural, and it is standard practice in both fields).

(vi) **Actionability.** Planner + Scheduler + Budget Governor; **M3–M4 (OCR DBVR)** — the pilot is already in your template. Pre-built: Prefect gives you the subflow, the concurrency limit and the approval pause. Good fit; no custom orchestration needed beyond the re-plan step.

### 2.18 Interesting orders / physical properties / enforcers

(i) **Home domain.** A plan carries physical properties (sort order, partitioning). A property that is free to preserve can make a nominally dearer operator win; an enforcer (sort, exchange) buys a missing property at a cost the optimiser must price.

(ii) **AI mechanism.** Define the physical properties of an AI plan explicitly in your plan representation:
  - **`model_resident_on: {gpu0, gpu1+2, none}`** — enforcer = model load/swap, cost = tens of seconds of VRAM churn plus eviction of whatever was there.
  - **`prefix_cached: bool`** — vLLM prefix cache or Anthropic prompt-cache block. Enforcer = pay the cold write once; property is then free for the rest of the batch. **This is why a shared system prompt should be a first-class plan property, not an implementation detail.**
  - **`output_grammar: {free, json-schema, regex}`** — enforcer = constrained decoding or a repair pass.
  - **`embedded_in_qdrant: bool`** — enforcer = an embedding pass over the corpus.
  - **`batchable: bool`** — Anthropic Message Batches at 50% price requires tolerance for asynchronous completion; that tolerance is a *property of the task*, priced by the deadline constraint.
(iii) **Prior art.** None located on the AI side; the vLLM prefix-cache and Anthropic prompt-cache mechanisms exist as features, but nothing I located treats cache-warmth as an optimiser-visible property. **Claimed gap, LOW-MEDIUM confidence** for the same search-budget reason as §2.16.

(iv) **Where it breaks.** In DB, physical properties are *exact* (sorted or not). Cache warmth is *probabilistic and decaying* (evictions, TTLs), and model residency is contended by other jobs. So price them as expected values with a decay, not as booleans — closer to a buffer-pool hit-rate model than to interesting orders.

(v) **Confidence: HIGH** that this is the right abstraction; **HIGH** that it is materially worth money to you, because your 50%-off batch tier and your prompt cache are both large multiplicative cost effects that a naive per-item router cannot see.

(vi) **Actionability.** Planner + Scheduler/GPU Resource Manager + Router cost model; **M2**, essential by **M3** (the 1,000-doc OCR job lives or dies on cache reuse and batch grouping). Pre-built: the mechanisms yes, the optimiser-visible modelling no. **This is probably the highest-ROI custom component in the whole system and it is not a routing problem at all.**

### 2.19 Sideways information passing / dynamic filters

(i) **Home domain.** Build a Bloom filter or min/max range on the build side of a join and push it into the probe-side scan, so the expensive operator sees less data.

(ii) **AI mechanism.** The cheap model's output becomes a **constraint** on the expensive model's input, not merely a discarded draft. For OCR specifically: the cheap pass produces per-region confidence; only low-confidence regions are cropped and re-read by the expensive VLM. The expensive call then processes 5% of the pixels, not 100%. Generalises to: cheap extraction → expensive model only fills the fields the cheap pass flagged; cheap retrieval → expensive model sees 3 chunks, not 30.

(iii) **Prior art.** None located. Conceptually adjacent to cascades, but cascades *re-do* the work whereas this *narrows* it. **Claimed gap; LOW-MEDIUM confidence.**

(iv) **Where it breaks.** Bloom filters are one-sided-error (no false negatives). Cheap-model confidence is **two-sided** — it misses errors it is confident about, and OCR's silent failures are exactly the confident-but-wrong ones. So the narrowing must be backed by the **sampled audit** (rule of three) on the regions you *did not* re-read, or you will ship confident garbage. That audit is not optional; it is what makes the optimisation sound.

(v) **Confidence: MEDIUM-HIGH** on mechanism; **HIGH** on the failure mode.

(vi) **Actionability.** Planner + Verifier Library; **M3–M4**. Pre-built: no. Cost saving here is likely larger than anything routing gives you, because it attacks token *volume* rather than token *price*.

### 2.20 Acceptance sampling and the rule of three

(i) **Home domain.** Approximate query processing / online aggregation: return an answer with an error bound from a sample, rather than an exact answer from the full scan.

(ii) **AI mechanism.** You already have it: audit a sample, and with 0 defects in n items conclude the defect rate is below roughly 3/n at 95% confidence. Two refinements worth making: (a) **stratify the audit** by the same strata as the pilot (§2.17), or the bound applies to a population you did not sample; (b) make the *audit sample size a plan variable the optimiser chooses* — a tighter quality guarantee costs more audit, and that trade-off belongs in the objective function alongside model choice. Most systems fix n arbitrarily; making it a decision variable is a genuine, small contribution.

(iii) **Prior art.** Classical acceptance sampling; the AI-side instance is your own template. Nothing located.

(iv) **Where it breaks.** The rule of three assumes independent defects. OCR defects are **strongly correlated by source document, scanner and font** — one bad batch produces clustered failures, and an unstratified sample will miss them entirely while reporting a reassuring bound. Cluster sampling, not simple random sampling.

(v) **Confidence: HIGH** (statistics, not speculation).

(vi) **Actionability.** Verifier Library + Assembler; **M3–M4**. Pre-built: `statsmodels` / `scipy` for the intervals; everything else is yours.

### 2.21 Plan caching and parameterised plans — how to make LLM planning cheap

(i) **Home domain.** Parse once, optimise once, **cache the plan**, reuse it for every subsequent execution of the same query shape; re-optimise only when statistics drift or the shape changes.

(ii) **AI mechanism.** This is the direct answer to "the optimiser itself must be cheap". Structure it as four layers, where an LLM is touched only in layer 3 and its output is *cached as a table row*:
  - **L0 Gate** (pure code, 0 tokens): data-class → feasible tier set; user override tags; hard constraints. Never learned, never skipped.
  - **L1 Table** (pure code, 0 tokens): `(task_type, size_bucket, objective) → default plan`. Your Capability Matrix. Handles ~90% of traffic.
  - **L2 Local search / bandit** (0 LLM tokens): Thompson sampling over ≤8 hints (§2.16), active only once ~30 observations exist for that task type.
  - **L3 LLM planner** (expensive, rare): invoked **only** when the task type is not in the table, or L1's posterior is wide. Its output is written back into L1 as a new row, keyed by a normalised task signature. **A given task shape costs one planning call, ever.**
  This gives the property you asked for: planning cost amortises to ~zero over a 1,000-document job, and the LLM is used where it is uniquely good (novel shapes) rather than as a per-item dispatcher.

(iii) **Prior art.** DB plan caching is the source. On the AI side, Arch-Router's editable policy (§2.6) and OrcaRouter's offline-prior/online-update (§2.11) are partial instances. Nothing located does the full four-layer escalation with write-back.

(iv) **Where it breaks.** **Plan-cache staleness is the classic bug and it will bite you**: the cached plan for "OCR a scanned 1950s typescript" was fitted to Model X, and Model X was deprecated or silently updated. DB solves this by invalidating on statistics change; you must invalidate on **model version change** — so the plan cache key must include model identifiers, and a model upgrade must mark affected rows stale rather than silently reusing them. Put this in HANDOVER.md gotchas.

(v) **Confidence: HIGH** (this is the standard solution to exactly the stated constraint).

(vi) **Actionability.** Planner + Capability Matrix + Router; **M0/M1** for L0/L1, **M1** for L3 write-back, **M6** for L2. Pre-built: no, but it is a PostgreSQL table and a dispatch function — small.

---

## 3. What I was told to test and did NOT find

**Cause for most of these: the session's WebSearch quota (200/200) was already spent before this task began, and the arXiv API began returning HTTP 429 after six calls.** These are *not* claims of non-existence. All are recalled with moderate-to-high personal confidence but are **UNVERIFIED** and must be checked.

- **Hybrid LLM (Ding et al., ICLR 2024)** — "Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing". Title search returned an unrelated 2025 paper instead. Recalled arXiv:2404.14618. UNVERIFIED.
- **Yue et al. 2023, "Large Language Model Cascades with Mixture of Thought Representations for Cost-efficient Reasoning"** (ICLR 2024, recalled arXiv:2310.03094). Targeted query rate-limited. UNVERIFIED.
- **Adaptive-RAG (Jeong et al., NAACL 2024)** — query-complexity classifier choosing no-/single-/multi-step retrieval. UNVERIFIED. *This is the one I most want verified*: it is the cleanest "classify difficulty → choose a strategy" precedent for your Planner.
- **Self-Route (Li et al. 2024)** — "Retrieval Augmented Generation or Long-Context LLMs? A Comprehensive Study and Hybrid Approach", EMNLP 2024 Industry. UNVERIFIED. Relevant to your Context Manager (M5): the decision "retrieve vs. stuff the context" is a plan choice, and this paper is the reference for making the model itself decline.
- **"Fly-Swat or Cannon?"** (recalled: Šakota, Peyrard, West; WSDM 2024) — meta-model over model choice. UNVERIFIED.
- **Online Cascade Learning** (recalled: ICML 2024, learning a cascade online over a stream). UNVERIFIED. Directly relevant to a 1,000-document stream.
- **Cascade-Aware Training** (recalled 2024: train the small model knowing it sits in a cascade, so it learns to defer). UNVERIFIED. Not actionable for you anyway — you are not training models.
- **Zooter** ("Routing to the Expert", reward-guided ensemble, recalled 2023/NAACL 2024). UNVERIFIED.
- **MetaLLM, C2MAB-V, GraphRouter, RouterDC, MixLLM, OmniRouter, Prompt-to-Leaderboard.** None located. **Honest assessment: the marginal value of each to this project is close to zero.** They are variations on a learned scorer over a broad public benchmark — the regime finding 4 says does not describe you. If you verify three things from this list, verify Adaptive-RAG, Self-Route and Hybrid LLM, and drop the rest.
- **"Doing More with Less" routing survey (Varangot-Reille et al. 2025).** Not located; superseded for your purposes by Moslem & Kelleher 2026 (arXiv:2603.04445, located).
- **Calibration for cascades** as a distinct literature. Not located. The located survey lists "uncertainty quantification" as an organising axis, which is the right place to look.
- **Commercial/OSS gateway status in 2026: Not Diamond, Martian, OpenRouter auto, Portkey, TensorZero, Arch (katanemo), llm-d, NVIDIA Dynamo router, AIBrix.** **Not verified at all** — I had no calls left. Only LiteLLM and vllm-project/semantic-router were checked today. **Do not act on any recalled status for these.** My prior, stated as a prior: TensorZero and Arch are self-hostable and plausible behind LiteLLM; llm-d, Dynamo and AIBrix are Kubernetes-scale serving-layer projects and are **overkill and wrong-shaped for one workstation** — you would be running a multi-node inference control plane to serve one user. LiteLLM + vLLM + Prefect is the right weight class; I would not change that on current evidence.
- **RouterArena** — existence attested only inside the located OrcaRouter abstract. No paper, URL or leaderboard confirmed.
- **Output-length prediction prior art** (§2.15). None located.
- **Any paper evaluating learned vs. rule-based routing for a single user with a narrow task distribution.** None located, and I do not believe one exists. **State this as an open research gap, and as a reason not to build a learned router in M1.**

---

## 4. Open questions

1. **Two routers in series is a debugging hazard.** If `vllm-project/semantic-router` sits in front of vLLM and LiteLLM sits in front of everything, a single request passes two independent policy engines with separate logs. Decide one owner for the dispatch decision. My recommendation: **LiteLLM owns dispatch; take only the semantic cache from semantic-router, and only for non-OCR tasks.**
2. **Where does the data-class gate live?** It must be a hard pre-filter on the arm set, enforced *before* any learned component sees the task, and it must be enforced somewhere that a bug in the optimiser cannot bypass — ideally at the LiteLLM virtual-key level (a local-only key that physically cannot reach Anthropic), not only in your Python. **Defence in depth, because a routing bug that leaks local-only data is unrecoverable.**
3. **What is the objective function, exactly?** The brief lists six objectives and "weighted or lexicographic mix". Weighted sums over incommensurable units (dollars, seconds, accuracy) require exchange rates you have not stated. **Recommendation: lexicographic with constraints — hard-constrain data class and budget, then optimise quality subject to a deadline.** It is easier to explain, easier to debug, and avoids the pathology where a tiny cost saving trades away accuracy.
4. **Does "maximise creativity" belong in the same optimiser at all?** Creativity has no verifier, so the entire feedback loop (§2.16) is inoperative for it. Either give it a proxy metric you actually believe, or carve it out as a separate, human-judged path. **Do not let an unverifiable objective sit inside a machinery that is justified by verification.**
5. **Per-call or per-task routing?** TRACE-ROUTER's finding (§2.12) argues for per-task consistency in agentic runs. Your C2 "ultracode" runs are agentic. Decide, and record the decision.
6. **How will you detect plan-cache staleness on a model upgrade** (§2.21)? Concretely: does a new Anthropic model id automatically mark Capability Matrix rows stale and trigger a golden-set re-run?
7. **Is the 64GB RAM constraint, not VRAM, actually your binding constraint for the OCR job?** 1,000 documents of page images plus a KV cache plus Prefect plus Postgres plus Qdrant on 64GB is tight, and the optimiser's cost model should include host RAM as a resource, not just VRAM. Not a routing question, but it will determine your real throughput.

---

## 5. Search log

| # | Tool | Query / URL | Outcome |
|---|---|---|---|
| 1 | WebSearch | `LLM routing survey 2025 "Doing More with Less" Varangot-Reille router taxonomy` | **Refused — session WebSearch budget already exhausted (200/200) before this task began** |
| 2 | WebSearch | `Arch-Router preference-aligned LLM routing 2025 katanemo arxiv` | Refused, same reason |
| 3 | WebSearch | `vllm-project semantic-router 2025 2026 intent-aware mixture of models` | Refused, same reason |
| 4 | WebFetch | arXiv API `all:"Arch-Router"` | **Success** — Arch-Router located |
| 5 | WebFetch | `github.com/vllm-project/semantic-router` | **Success** — v0.3 "Themis", 2026-06-05, 5.7k stars |
| 6 | WebFetch | arXiv API `ti:"RouterBench" OR ti:"RouteLLM" OR ti:"Hybrid LLM" OR ti:"AutoMix" OR ti:"FrugalGPT"` | **Success** — 7 entries; FrugalGPT, AutoMix, RouteLLM, RouterBench, VL-RouterBench, RouteLMT located; "Hybrid LLM" matched the wrong paper |
| 7 | WebFetch | arXiv API `all:"LLM routing" AND all:"survey"`, newest first | **Success** — Moslem & Kelleher 2026 survey; Behera et al. 2025 |
| 8 | WebFetch | arXiv API `abs:"LLM" AND abs:"routing" AND abs:"bandit"`, newest first | **Success** — 15 entries; WISERouter, UniScale, OrcaRouter, TRACE-ROUTER, Sridhar et al., Zeng et al., Wang Wei et al. located |
| 9 | WebFetch | arXiv API `ti:"Adaptive-RAG" OR ti:"Fly-Swat" OR ti:"Online Cascade Learning" OR ti:"Cascade-Aware Training" OR ti:"Mixture of Thought" OR ...` | **HTTP 429** — rate limited |
| 10 | WebFetch | arXiv API `abs:"query difficulty" AND abs:"routing"`, newest first | **HTTP 429** — rate limited |
| 11 | WebFetch | `docs.litellm.ai/docs/routing` | **Success** — full strategy list, fallbacks, cooldowns, retries, session affinity, tag/budget routing, traffic mirroring |
| 12 | WebFetch | arXiv API `ti:"Adaptive-RAG" OR ti:"Quality-Aware Query Routing" OR ti:"Mixture of Thought Representations" OR ti:"Fly-Swat or Cannon" OR ti:"Online Cascade Learning"` (retry of #9) | **HTTP 429** — rate limited again; budget of 12 tool calls exhausted. This is why §3 is as long as it is. |

---

## 6. Citation table

| id | authors | year | title | venue | url | located by me |
|---|---|---|---|---|---|---|
| C1 | Lingjiao Chen, Matei Zaharia, James Zou | 2023 | FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance | arXiv preprint (venue unconfirmed) | https://arxiv.org/abs/2305.05176 | **yes** |
| C2 | Pranjal Aggarwal, Aman Madaan, Ankit Anand, Srividya Pranavi Potharaju, Swaroop Mishra, Pei Zhou, Aditya Gupta, Dheeraj Rajagopal, Karthik Kappaganthu, Yiming Yang, Shyam Upadhyay, Manaal Faruqui, Mausam | 2023 | AutoMix: Automatically Mixing Language Models | arXiv (NeurIPS 2024 UNVERIFIED) | https://arxiv.org/abs/2310.12963 | **yes** |
| C3 | Isaac Ong, Amjad Almahairi, Vincent Wu, Wei-Lin Chiang, Tianhao Wu, Joseph E. Gonzalez, M Waleed Kadous, Ion Stoica | 2024 | RouteLLM: Learning to Route LLMs with Preference Data | arXiv (ICLR 2025 UNVERIFIED) | https://arxiv.org/abs/2406.18665 | **yes** |
| C4 | Qitian Jason Hu, Jacob Bieker, Xiuyu Li, Nan Jiang, Benjamin Keigwin, Gaurav Ranganath, Kurt Keutzer, Shriyash Kaustubh Upadhyay | 2024 | RouterBench: A Benchmark for Multi-LLM Routing System | arXiv | https://arxiv.org/abs/2403.12031 | **yes** |
| C5 | Co Tran, Salman Paracha, Adil Hafeez, Shuguang Chen | 2025 | Arch-Router: Aligning LLM Routing with Human Preferences | arXiv | https://arxiv.org/abs/2506.16655 | **yes** |
| C6 | Zhehao Huang, Baijiong Lin, Jingyuan Zhang, Jingying Wang, Yuhang Liu, Ning Lu, Tao Li, Xiaolin Huang | 2025 | VL-RouterBench: A Benchmark for Vision-Language Model Routing | arXiv | https://arxiv.org/abs/2512.23562 | **yes** |
| C7 | Yasmin Moslem, John D. Kelleher | 2026 | Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey | arXiv | https://arxiv.org/abs/2603.04445 | **yes** |
| C8 | Adarsh Prasad Behera, Jaya Prakash Champati, Roberto Morabito, Sasu Tarkoma, James Gross | 2025 | Towards Efficient Multi-LLM Inference: Characterization and Analysis of LLM Routing and Hierarchical Techniques | arXiv | https://arxiv.org/abs/2506.06579 | **yes** |
| C9 | Yifei Li, Zihui Gao, Laks V. S. Lakshmanan | 2026 | WISERouter: LLM Routing with Workload Budget Constraint | arXiv | https://arxiv.org/abs/2607.23765 | **yes** |
| C10 | Kaiyu Huang, Xingyu Wang, Mingze Kong, Zhubo Shi, Yuqian Hou, Hong Xu, Zhongxiang Dai, Minchen Yu, Qingjiang Shi | 2026 | UniScale: Adaptive Unified Inference Scaling | arXiv | https://arxiv.org/abs/2605.30898 | **yes** |
| C11 | Zhenghua Bao, Fengya Tian, Chris Zhang, Zhenjun Chen, Xile Ma, Yi Shi | 2026 | OrcaRouter: Production-Oriented LLM Router | arXiv | https://arxiv.org/abs/2605.30736 | **yes** |
| C12 | Ritik Raj, Souvik Kundu, Sarbartha Banerjee, Dheemanth Joshi, Ishita Vohra, Tushar Krishna | 2026 | TRACE-ROUTER: Task-Consistent and Adaptive Online Routing for Agentic AI | arXiv | https://arxiv.org/abs/2607.22465 | **yes** |
| C13 | Ajay Narayanan Sridhar, Ronak Singh, Mehrdad Mahdavi, Vijaykrishnan Narayanan | 2026 | Correlation-Aware Contextual Bandits with Surrogate Rewards for LLM Routing | arXiv | https://arxiv.org/abs/2607.09015 | **yes** |
| C14 | Jiahao Zeng, Ming Tang, Ningning Ding | 2026 | Learning to Route LLMs from Implicit Cost-Performance Preferences via Meta-Learning | arXiv | https://arxiv.org/abs/2606.06178 | **yes** |
| C15 | Wang Wei, Soumyabrata Pal, Koyel Mukherjee, Franck Dernoncourt, Ryan A. Rossi, Branislav Kveton, Hoda Eldardiry | 2026 | Online Learning with LLM Experts from Limited Feedback | arXiv | https://arxiv.org/abs/2609.05820 | **yes** |
| C16 | Yingfeng Luo, Hongyu Liu, Dingyang Lin, Kaiyan Chang, Chenglong Wang, Bei Li, Quan Du, Tong Xiao, Jingbo Zhu | 2026 | RouteLMT: Learned Sample Routing for Hybrid LLM Translation Deployment | arXiv | https://arxiv.org/abs/2604.22520 | **yes** |
| C17 | Yasaman Abedini, Abbas Heydarnoori | 2025 | Hybrid LLM Routing for Efficient App Feedback Classification | arXiv | https://arxiv.org/abs/2507.08250 | **yes** (not the Ding et al. paper) |
| C18 | vLLM project contributors | 2026 | vllm-project/semantic-router (v0.3 "Themis", 2026-06-05) | GitHub | https://github.com/vllm-project/semantic-router | **yes** |
| C19 | BerriAI / LiteLLM | 2026 | LiteLLM Router documentation (routing strategies, fallbacks, cooldowns, tag & budget routing) | docs site | https://docs.litellm.ai/docs/routing | **yes** |
| U1 | Dujian Ding et al. (author list UNCERTAIN) | 2024 | Hybrid LLM: Cost-Efficient and Quality-Aware Query Routing | ICLR 2024 (UNVERIFIED) | arXiv:2404.14618 (UNVERIFIED) | **no — UNVERIFIED** |
| U2 | Murong Yue et al. (UNCERTAIN) | 2023 | Large Language Model Cascades with Mixture of Thought Representations for Cost-efficient Reasoning | ICLR 2024 (UNVERIFIED) | arXiv:2310.03094 (UNVERIFIED) | **no — UNVERIFIED** |
| U3 | Soyeong Jeong et al. (UNCERTAIN) | 2024 | Adaptive-RAG: Learning to Adapt Retrieval-Augmented LLMs through Question Complexity | NAACL 2024 (UNVERIFIED) | arXiv:2403.14403 (UNVERIFIED) | **no — UNVERIFIED** |
| U4 | Zhuowan Li et al. (UNCERTAIN) | 2024 | Retrieval Augmented Generation or Long-Context LLMs? A Comprehensive Study and Hybrid Approach (Self-Route) | EMNLP 2024 Industry (UNVERIFIED) | arXiv:2407.16833 (UNVERIFIED) | **no — UNVERIFIED** |
| U5 | Marija Šakota, Maxime Peyrard, Robert West (UNCERTAIN) | 2023/2024 | Fly-Swat or Cannon? Cost-Effective Language Model Choice via Meta-Modeling | WSDM 2024 (UNVERIFIED) | arXiv:2308.06077 (UNVERIFIED) | **no — UNVERIFIED** |
| U6 | UNCERTAIN | 2024 | Online Cascade Learning for Efficient Inference over Streams | ICML 2024 (UNVERIFIED) | UNVERIFIED | **no — UNVERIFIED** |
| U7 | UNCERTAIN | 2024 | Cascade-Aware Training of Language Models | UNVERIFIED | UNVERIFIED | **no — UNVERIFIED** |
| U8 | Keming Lu et al. (UNCERTAIN) | 2023 | Routing to the Expert: Efficient Reward-guided Ensemble of Large Language Models (Zooter) | NAACL 2024 (UNVERIFIED) | arXiv:2311.08692 (UNVERIFIED) | **no — UNVERIFIED** |
| U9 | Varangot-Reille et al. (UNCERTAIN) | 2025 | Doing More with Less: A Survey on Routing Strategies for Resource Optimisation in LLM-based Systems | UNVERIFIED | UNVERIFIED | **no — UNVERIFIED** |
| U10 | — | 2026 | RouterArena (routing leaderboard) | UNVERIFIED | UNVERIFIED | **no — attested only inside C11's abstract** |
| U11 | — | — | MetaLLM, C2MAB-V, GraphRouter, RouterDC, MixLLM, OmniRouter, Prompt-to-Leaderboard | UNVERIFIED | UNVERIFIED | **no — UNVERIFIED, and low value here (see §3)** |
| U12 | — | 2026 | Gateway/router status: Not Diamond, Martian, OpenRouter auto, Portkey, TensorZero, Arch, llm-d, NVIDIA Dynamo, AIBrix | UNVERIFIED | UNVERIFIED | **no — NOT CHECKED, do not act on recalled status** |
