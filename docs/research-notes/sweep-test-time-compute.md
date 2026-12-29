# Sweep: Test-Time Compute Allocation, Verifier Economics, Performance Profiles
**Lens 3 of the AI-Task-Optimisation brief — for the Local-First Orchestrator**
Date: 2026-09-11 · Author: research subagent · Status: complete within a degraded search budget (see §5)

> **Budget note up front, because it affects how much you should trust §6.** The session's
> WebSearch quota (200 calls) was already exhausted by earlier agents *before this sweep started*.
> Every one of my 5 search attempts was refused. I recovered by querying the **arXiv Atom API**
> and **Crossref** directly through WebFetch, which let me verify 17 citations by title + author +
> date in 3 calls. Two further arXiv batch calls were rate-limited (HTTP 429), so ~8 papers I
> intended to verify are tagged **UNVERIFIED**. I also loaded the local `claude-api` skill (no web
> cost), which turned out to be the single most valuable source in the sweep — it overturns two
> assumptions in the brief (see bullets 2 and 3 below).

---

## 1. Executive findings

1. **The cardinality-estimation analog is per-item verifier-pass probability `p(task, tier, config)` — and you have a *second* weak link with no DB counterpart: verifier fidelity.** Everything downstream (expected samples to success, whether best-of-N pays, whether to escalate a tier) is a function of `p`. But a query optimiser's cost-model error costs you *time*; here the estimation error costs you *correctness*, because AI plans are not semantics-preserving. This asymmetry is the most important structural break in the whole DB analogy and should be stated in the README of the Router.
2. **The brief's "thinking-budget knob in Claude" is stale.** `thinking: {type:"enabled", budget_tokens: N}` is **rejected with HTTP 400** on Claude Opus 5, Sonnet 5, Fable 5/5.1, Opus 4.7/4.8. The live lever is `output_config: {effort: "low"|"medium"|"high"|"xhigh"|"max"}` (GA, default `high`), plus advisory `task_budget` (beta, min 20 000 tokens). Build the C1 tier against `effort`, not `budget_tokens`. [claude-api skill, cached 2026-06-24]
3. **Temperature is not a lever on tier C1 at all.** `temperature`, `top_p` and `top_k` are **removed and return 400** on Fable 5/5.1, Opus 5, Opus 4.7/4.8 and Sonnet 5. They survive only on Haiku 4.5, Opus/Sonnet 4.6 and older. Combined with Peeperkorn et al. 2024 (temperature correlates only weakly with novelty and not at all with cohesion or typicality), the conclusion is blunt: **decoding parameters are a local-tier-only lever (L0/L1/L2 via vLLM), and even there prefer min-p over temperature.**
4. **Adaptive-Consistency (Aggarwal et al. 2023) already *is* the beta-binomial machinery you asked me to design, and it is the single best cost lever in M1:** a Beta/Dirichlet posterior over the answer distribution, stop sampling when the modal answer is near-certain to win. Reported **up to 7.9× fewer samples for <0.1% mean accuracy loss**. Implement this as the default sampling controller instead of fixed-N best-of-N. It is pure classical code, zero LLM overhead.
5. **Compute-optimal allocation by difficulty is real and large, but the difficulty estimate is the catch.** Snell et al. 2024 report **4× efficiency over best-of-N** from difficulty-adaptive allocation, and a small model beating a **14× larger** one at matched FLOPs on easy/medium problems — with pretraining still winning on the hardest. Wu et al. 2024 independently find reward-guided tree search Pareto-dominates MCTS and best-of-N, with Llemma-7B beating Llemma-34B at equal compute. **Do not build MCTS.**
6. **Best-of-N is verifier-limited, not coverage-limited.** Brown et al. 2024 get DeepSeek-Coder-V2-Instruct from 15.9% → 56% on SWE-bench Lite at 250 samples — but SWE-bench has *unit tests*. Where the verifier is an LLM, coverage keeps rising while selection accuracy plateaus. Practical rule: **N scales with verifier fidelity, not with difficulty.** With a deterministic verifier, spend on N; with an LLM judge, spend on the judge instead (Zhao et al. 2025 show scaling *verification* is what unlocks the gains).
7. **Order the Verifier Library by fidelity ÷ cost and apply cheapest-first — this is literal predicate ordering, one of the cleanest transfers in the sweep.** For the OCR workload the near-free verifiers (dual-engine character agreement, lexicon hit-rate, layout consistency, field regex + checksum on dates/totals/VAT/IBAN) have cost ratio r ≈ 0 and fidelity ≈ 1. An LLM judge should only ever see the residue those flag as ambiguous.
8. **Prompt-cache residency and loaded-model residency are *interesting orders*.** Anthropic caches are model-scoped and a mid-conversation top-level `effort` change invalidates the message cache; a vLLM model occupying a GPU is a physical property whose change costs a model-load enforcer. So a model/effort cascade has a hidden enforcer cost the router must price. Corollary free win: **sort the 1000 OCR items by shared prompt prefix before dispatch** so vLLM prefix caching and Anthropic prefix caching both hit — a sort that enables a cheaper plan, exactly as in DB.
9. **Spend your engineering on estimation and feedback, not on plan enumeration.** Selinger DP earned its keep because the search space was astronomically large and the cost model was decent. Here the space is *tens* of plans and the cost model is terrible. Plan enumeration should be a greedy knapsack over a ladder of configs (microseconds, 0 tokens). A Pareto memo over (cost, expected quality, latency) with budget carried in the state like an interesting order is enough. **Any LLM planning call on a routine task costs more than the decision is worth — cache plans by task-type signature (the prepared-statement analog).**
10. **The arithmetic of your golden set is brutal and you should confront it now.** At p ≈ 0.9, a 50-item golden set gives a 95% CI of roughly ±8–10 points. To distinguish two configs whose true pass rates differ by δ = 0.05 you need ≈ 800 items *per arm*; δ = 0.10 needs ≈ 200. **You cannot A/B two prompt variants that differ by 3 points on 50 pages.** The golden 50 is a regression tripwire, not a decision instrument. Use hierarchical shrinkage across profile cells, and use the 5% pilot (50 docs) to fit Beta posteriors, not only to measure throughput.

---

## 2. Technique-by-technique

Each entry: **(i)** home domain · **(ii)** AI-task mechanism · **(iii)** prior art · **(iv)** where it breaks · **(v)** confidence · **(vi)** actionability (component + milestone + pre-built?).

---

### 2.1 Compute-optimal test-time allocation by difficulty — the Selinger move

**(i)** Not a DB technique; the DB parallel is Selinger's core claim that the *right plan depends on the statistics of the input*, so you estimate first and choose second.
**(ii)** Mechanism: classify each item into a difficulty bucket before execution, then look up a per-(task type, difficulty bucket) row in the Capability Matrix giving the plan: which axis of test-time compute to spend on (sequential revision vs parallel sampling against a verifier), the tier, the sample count, and the effort level. Snell et al.'s empirical result is that the *axis* flips with difficulty: easy items benefit from sequential revision of one answer; hard items benefit from parallel search against a verifier. Feed the bucket from cheap classical features (page-image entropy, OCR confidence histogram, token length, schema complexity, retrieval hit-rate) plus the running Beta posterior for that bucket.
**(iii)** Snell et al. 2024 (`2408.03314`): compute-optimal scaling **4× more efficient than best-of-N**; a smaller model + test-time compute beats a **14×** larger model at matched FLOPs on easy/medium, loses on hardest. Wu et al. 2024 (`2408.00724`): compute-optimal inference; reward-balanced tree search Pareto-dominates MCTS and best-of-N; Llemma-7B > Llemma-34B at equal compute on MATH.
**(iv)** Breaks in two places. (a) Snell's difficulty bins are cleanest when oracle-derived; a *predicted* bin loses some of the gain and I could not re-verify how much (see §3). (b) Difficulty in a DB is a property of data you already hold and can sample; here it is a property of a task you have not yet performed. The mitigation is the same one DBs use — sampling — which is precisely what your 5% pilot is. Reuse it as an estimator, not just a stopwatch.
**(v)** **HIGH** that difficulty-adaptive allocation beats uniform allocation (two independent 2024 papers, both located). **MEDIUM** on the size of the gain in your setting: both results are maths/coding benchmarks with clean verifiers; OCR-with-field-extraction has a much better verifier and much lower reasoning content, so expect the *mechanism* to transfer and the *numbers* not to.
**(vi)** **Router + Capability Matrix** (the difficulty→plan table) and **Planner** (bucket features). **M1** for a two-bucket version (easy/hard), **M6** for calibrated buckets. No pre-built component; this is your orchestration logic and rightly so.

---

### 2.2 Adaptive-Consistency — sequential stopping on a Beta posterior

**(i)** DB analog: online aggregation / early stopping — stop scanning when the confidence interval around the running estimate is tight enough to decide.
**(ii)** Mechanism, concretely: sample answers one at a time; maintain counts over answer-equivalence classes; at each step compute the posterior probability (Dirichlet, or Beta in the binary case) that the current modal class is the true mode; stop when that exceeds a threshold `1-δ`. For OCR the equivalence function is free: normalise whitespace/case/ligatures and compare. For extracted fields, compare the parsed JSON. For free text, cluster by entailment (→ §2.11).
**(iii)** Aggarwal et al. 2023, *Let's Sample Step by Step: Adaptive-Consistency* (`2305.11860`): **up to 7.9× sample reduction, average accuracy drop under 0.1%**. Baseline: Wang et al. 2022 self-consistency (`2203.11171`), **+17.9% on GSM8K**, 3–12% on other reasoning benchmarks.
**(iv)** Requires an equivalence relation over answers. Degrades to uselessness on genuinely open-ended generation, where every sample is distinct and the modal class has count 1. Also: self-consistency's *premise* — that the majority answer is the right one — fails on systematically-biased tasks, where the model is confidently and consistently wrong. That failure mode is silent, which is worse than a wrong cardinality.
**(v)** **HIGH** (both papers located, mechanism is classical statistics, 7.9× is the authors' own headline).
**(vi)** **Scheduler + Verifier Library** as a *sampling controller* sitting between the Router and the tier. **M1** — this is the highest value-per-line-of-code item in the entire sweep and it is ~150 lines. No pre-built component; LiteLLM and Prefect give you neither.

---

### 2.3 Best-of-N with a verifier — and why N is a function of verifier fidelity

**(i)** DB analog: none clean. The closest is speculative/redundant execution with a cheap arbiter.
**(ii)** Mechanism: draw N samples, score each with a verifier, return argmax. Decompose the quality into two factors: **coverage** `C(N) = P(at least one of N is correct)` and **selection accuracy** `S = P(verifier picks a correct one | one exists)`. Realised accuracy ≈ `C(N)·S`. Coverage rises roughly log-linearly in log N; `S` is flat in N and set by the verifier. Therefore **N has a ceiling determined entirely by `S`** — past `N* ≈ ` the point where `C(N)` saturates relative to `S`, more samples buy nothing and can actively hurt when the verifier is adversarially fooled by an outlier.
**(iii)** Brown et al. 2024, *Large Language Monkeys* (`2407.21787`): DeepSeek-Coder-V2-Instruct coverage **15.9% → 56%** on SWE-bench Lite from 1 → 250 samples. That works because SWE-bench ships tests. Lightman et al. 2023 (`2305.20050`): process supervision beats outcome supervision, **78% on a MATH test subset** — i.e. a *better verifier* is worth more than more samples. Zhao et al. 2025 (`2502.01839`): scaling *verification* lifts Gemini v1.5 Pro above o1-Preview on the benchmarks tested.
**(iv)** The gap between `pass@k` in a paper and what you can actually ship is exactly `S`. Papers routinely report coverage because it is the flattering number. If your verifier is an LLM judge with 80% agreement with a human, `S ≤ 0.8`-ish and your ceiling is low regardless of N. Second break: cost. N samples cost N× generation *plus* N× verification; the DB analog of "redundant work is cheap because the arbiter is exact" does not hold.
**(v)** **HIGH** on the mechanism and on Brown's numbers (located). **HIGH** on the verifier-limited claim, which both Brown and Zhao state explicitly.
**(vi)** **Verifier Library + Router**. Store `S` per verifier in the profile table and make `N_max` a *derived* field, not a tunable. **M1** for the plumbing, **M3–M4** for the OCR-specific verifiers. Pre-built: nothing — but LiteLLM's per-key budgets and Langfuse's trace/score schema give you the accounting for free.

---

### 2.4 Verification-scaling and pairwise scrutiny (Zhao et al. 2025)

**(i)** DB analog: none.
**(ii)** Two reusable mechanisms, both cheap. (a) **Comparative verification**: instead of asking "is this answer correct?" (absolute), ask "which of these two candidates is better, and where do they diverge?" — divergence points localise the error and are far easier to adjudicate than a global judgment. (b) **Rewrite-to-verify**: transform the candidate into a more mechanically checkable form (a table of extracted fields, a numbered claim list, a program) before checking it. For OCR both are direct: (a) diff two engines' outputs and adjudicate only the divergent spans; (b) the DBVR template's field schema *is* the verifiable form.
**(iii)** Zhao, Awasthi, Gollapudi 2025, *Sample, Scrutinize and Scale* (`2502.01839`).
**(iv)** Their gains are on reasoning benchmarks with a strong frontier model doing the scrutiny; a 3090-class local judge is materially weaker, and pairwise comparison doubles judge calls. Also pairwise judging carries a position bias you must cancel (→ §2.9).
**(v)** **MEDIUM-HIGH**: paper located with its headline claim; the transfer to OCR-field extraction is my inference, not theirs.
**(vi)** **Verifier Library** (`compare_and_localise` verifier) and the **Assembler**. **M3–M4**. Partly pre-built: any diff library gives you (a) for free on text.

---

### 2.5 Effort / thinking-budget control (the C1 lever, as it actually exists in 2026)

**(i)** DB analog: the optimiser's own time budget — a cost-based optimiser that spends more search time on expensive queries. Also rate-control in video coding: a bit budget allocated per frame by complexity.
**(ii)** Mechanism on Claude, verified against the current API surface: `output_config: {effort: low|medium|high|xhigh|max}`, GA, default `high`; thinking is `{type:"adaptive"}` (or omitted) and the model decides depth within the effort envelope. `budget_tokens` is **removed (400)** on Opus 5 / Sonnet 5 / Fable 5 / Fable 5.1 / Opus 4.7 / 4.8 and deprecated on 4.6; it survives only on Haiku 4.5 and older. A separate beta `output_config.task_budget = {type:"tokens", total: N}` (min 20 000) gives an *advisory* ceiling for an agentic loop so the model paces itself — distinct from `max_tokens`, which is an enforced cut the model cannot see.
Two operational facts that belong in the Router's cost model, not a footnote: **a mid-conversation top-level `effort` change invalidates the message cache** (except via the per-message effort system message on Opus 5 / Fable 5.1 under beta `mid-conversation-output-config-2026-07-01`), and **caches are model-scoped, so a model cascade forfeits cache reuse across its models**.
**(iii)** `claude-api` skill (Anthropic-maintained, cached 2026-06-24). Its own guidance is itself a finding: effort responds *strongly* on coding and long-horizon agentic work and *weakly* on chat, classification and high-volume routes, where `low`/`medium` often hold quality; and "lower effort on the newest models often matches or exceeds prior-generation performance at high effort". It also says to judge **cost per completed task, not cost per request**.
**(iv)** No published cost-quality curve per effort level that I could locate (→ §3). The vendor guidance is directional, not quantitative. The local tiers (L0/L1/L2) have **no equivalent knob at all** — an open-weights model's analog is prompt-level length control or a length-controlled checkpoint (→ §2.6), which is a different mechanism with different failure modes. So the "effort" column of your Capability Matrix is not commensurable across tiers and must not be modelled as one scalar.
**(v)** **HIGH** on the API surface (first-party, current). **LOW** on any specific quality-per-effort number — there isn't one.
**(vi)** **Router + Budget Governor**, as a per-*route* column in the Capability Matrix (not a global default). **M0** to get the parameter right, **M6** to tune it per task type from logged data. Pre-built: the parameter itself; nothing tunes it for you.

---

### 2.6 Overthinking, length control, and the flat region

**(i)** DB analog: an optimiser that spends 30 seconds planning a 200 ms query — pure overhead, and the fix is a plan cache plus a complexity cut-off.
**(ii)** Three distinct mechanisms in the literature, all pointing the same way: (a) detect and penalise excess reasoning on trivial items (efficiency metrics + self-training); (b) **train** a model to respect a token budget stated in its prompt (LCPO — reinforcement learning with a length constraint), giving a dial you can set per item; (c) **prune** long chains-of-thought by RL so the deployed model is simply terser.
**(iii)** Chen et al. 2024, *Do NOT Think That Much for 2+3=?* (`2412.21187`) — o1-like models burn tokens on trivial problems; mitigation cuts overhead while preserving accuracy on GSM8K/MATH500/GPQA/AIME. Aggarwal & Welleck 2025, **L1** (`2503.04697`) — length-controlled RL; headline: a **1.5B** length-controlled model matches GPT-4o at equal (short) reasoning lengths. Hou et al. 2025, **ThinkPrune** (`2504.01296`) — **reasoning length halved for ~2% drop on AIME24**.
**(iv)** L1 and ThinkPrune are *training-time* interventions on open-weights models. They land on your L0/L1 tiers only if you are willing to run RL on a 3090 cluster, which you are not at M1. What transfers *without training* is the empirical shape: **there is a wide flat region where you can cut reasoning tokens by ~half for a couple of points.** ThinkPrune's 2%-for-50% is the closest thing to a published cost-quality curve in this sweep, and it is on one benchmark with one model.
**(v)** **HIGH** that the flat region exists (three independent papers, all located). **MEDIUM** that ~50%-for-2% generalises to your workloads — AIME24 is a 30-item competition-maths set and is not your OCR pipeline.
**(vi)** **Router default policy**: start every task type at `low`/`medium` effort (C1) or a short reasoning budget (local) and **earn** escalation via the two-failed-verifications rule you already have in Routing Policy v0. That policy is well-supported by this evidence — keep it. **M1**. Pre-built: no.

---

### 2.7 Self-refine / Reflexion — and the gate that must be on them

**(i)** DB analog: mid-query re-optimisation (Kabra & DeWitt; Markl) — observe actual behaviour, revise the remaining plan. The transfer is good *for the re-planning part* and bad for the self-critique part.
**(ii)** Mechanism: generate → critique → revise, looping until a stop condition. The load-bearing question is *where the critique's information comes from*. If it comes from an external signal (compiler, unit tests, a schema validator, a retrieval hit, a second OCR engine), the loop is genuine feedback control and works. If it comes from the same model's unaided judgment on the same input, it adds tokens and frequently *degrades* the answer, because the model has no new information.
**(iii)** Madaan et al. 2023, *Self-Refine* (`2303.17651`): **~20% absolute improvement across 7 tasks**, no training. Shinn et al. 2023, *Reflexion* (`2303.11366`, **UNVERIFIED** — could not re-fetch): verbal reinforcement with an episodic memory of past failures; recalled headline 91% pass@1 on HumanEval. The counter-literature (Huang et al., "LLMs cannot self-correct reasoning yet", **UNVERIFIED** — could not locate within budget) is the reason for the gate.
**(iv)** This is where the brief is most at risk of being over-sold. Self-Refine's own 7 tasks include several where an external signal is implicitly present. **Design rule: the Verifier Library must refuse to construct a refinement loop that has no external signal on its critique edge.** Encode that as a type constraint, not a guideline.
**(v)** **MEDIUM**: Self-Refine located with its number; the negative literature I could not locate and am therefore flagging rather than asserting. My confidence in the *gate* is HIGH on mechanistic grounds (no new information in, no new information out).
**(vi)** **Verifier Library** (signal-gated refine combinator) + **Scheduler** (loop budget). **M3–M4** where the signal is dual-engine OCR agreement. Pre-built: no.

---

### 2.8 Chain-of-Verification — the factuality objective

**(i)** DB analog: none; the closest is a constraint check run against the result.
**(ii)** Mechanism, and the detail that makes it work: draft the answer → generate a list of verification questions → **answer each question independently, without the draft in context** → revise the draft using the answers. The independence is the whole trick: conditioning the check on the draft makes the model repeat its own hallucination.
**(iii)** Dhuliawala et al. 2023, *Chain-of-Verification* (`2309.11495`): reduces hallucination on list-based, closed-book and longform tasks.
**(iv)** Cost: roughly 1 + k calls for k verification questions, with the answers unable to reuse the draft's cache (by design) — so CoVe is genuinely expensive per item and is a *factuality* lever, not a general one. It also cannot fix errors that the verification questions don't probe.
**(v)** **HIGH** on existence and mechanism (located); **MEDIUM** on magnitude — the abstract states direction, not a headline number.
**(vi)** **Assembler / Handover writer** and any cloud-allowed summarisation route. **M5** (Context Manager plugins: CoVe is naturally a context-manager plugin because it manipulates what each sub-call sees). Pre-built: no.

---

### 2.9 LLM-as-judge: the instrument, and its calibration curve

**(i)** DB analog: a cost model. And like a cost model, it is systematically wrong in known directions and you must correct for them rather than trust it.
**(ii)** Mechanism + the corrections that actually matter: (a) **position bias** — run every pairwise judgment in both orders; treat order-disagreement as *abstention*, not as a coin flip. (b) **verbosity bias** — judges prefer longer answers; normalise or constrain length in the rubric. (c) **self-enhancement bias** — never let a model judge its own output on a route where that matters; on your box this is free, because the judge can be a different local model from the generator. (d) The judge is an *instrument*: keep a permanent human-labelled calibration set and report judge–human agreement as a tracked metric, because that number is the `S` in §2.3.
**(iii)** Zheng et al. 2023, *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* (`2306.05685`): GPT-4 judges reach **over 80% agreement with human preferences, matching inter-human agreement** — and the same paper documents position, verbosity and self-enhancement biases and weak grading of maths/reasoning. Wang et al. 2023, *Large Language Models are not Fair Evaluators* (`2305.17926`, **UNVERIFIED** — could not re-fetch): position-bias calibration by order swapping.
**(iv)** The "80% ≈ human-human" headline is routinely over-read. It is agreement on *preference* between two chat answers, on MT-Bench, with GPT-4 in 2023. It is not evidence that a judge can grade OCR field extraction, and 80% agreement is a hard ceiling on any pipeline that depends on it. Worse for your Router: **if you train a learned router on judge scores, you will hill-climb into judge-pleasing outputs** — the LEO-feedback analog is actively dangerous here in a way it is not in a DB, because a DB's feedback (actual cardinality) is ground truth and a judge's is not.
**(v)** **HIGH** on the located paper and its biases. **HIGH** on the Goodhart warning (mechanistic).
**(vi)** **Verifier Library** (judge wrappers with mandatory order-swap) + **Evaluation Suite** (judge–human agreement as a first-class tracked metric) + **M6 calibration**. Pre-built: **Langfuse gives you the scoring schema, trace linkage and human-annotation queues** — use it, do not build a scoring store.

---

### 2.10 Process reward models and step-level pruning

**(i)** DB analog: pushing a selective predicate below a join, and pruning a partial plan in the Cascades memo before it is fully expanded. Both save work by rejecting a *prefix*.
**(ii)** Mechanism: score partial reasoning/work at each step and kill branches early rather than generating whole candidates and scoring outcomes. The cost saving is the same shape as predicate pushdown — you pay for the prefix only.
**(iii)** Lightman et al. 2023 (`2305.20050`): **process supervision outperforms outcome supervision, 78% on a MATH test subset**. Zhang et al. 2024, *Generative Verifiers* (`2408.15240`, **UNVERIFIED** — could not re-fetch).
**(iv)** A PRM needs step-level labels, which you do not have and cannot cheaply get. **The substitute you already have is better for your workload: the DBVR template's per-stage acceptance tests are step-level deterministic verifiers.** Design → Build → Verify → Run → Audit already gives you five prune points at r ≈ 0 cost. Do not train a PRM; instrument the template.
**(v)** **HIGH** on the paper; **HIGH** on the substitution argument for a document pipeline (deterministic stage checks strictly dominate a learned step scorer when they exist).
**(vi)** **Verifier Library** + **Planner templates**. **M3–M4**. Pre-built: no, but it is a schema decision, not an ML project.

---

### 2.11 Semantic entropy — the cheapest hallucination detector, and where it fails you

**(i)** DB analog: none. Closest is a consistency check across replicas.
**(ii)** Mechanism: sample K answers; cluster them by **bidirectional entailment** using a small NLI model (i.e. cluster by *meaning*, not by token sequence); compute entropy over the meaning clusters. High semantic entropy ⇒ the model is confabulating. Cost on your box: K local generations (which you may already be paying for self-consistency — **the same K samples serve both**) plus O(K²) small-NLI calls, which on a 3090 is negligible. Output is an **abstention/escalation signal** requiring no ground truth.
**(iii)** Farquhar, Kossen, Kuhn & Gal 2024, *Detecting hallucinations in large language models using semantic entropy*, **Nature 630, 625–630** (located via Crossref).
**(iv)** It detects **confabulations** — arbitrary, unstable wrong answers driven by lack of knowledge. It does **not** detect systematic error, where the model is confidently and *consistently* wrong. That distinction bites you directly: a mis-read font or a systematically mangled table layout produces *low*-entropy wrong OCR output, so **semantic entropy is a poor verifier for OCR itself and a good verifier for downstream free-text extraction and summarisation.** Put it on the right routes only.
**(v)** **HIGH** — peer-reviewed in Nature, mechanism simple, and the failure mode is stated by the authors.
**(vi)** **Verifier Library** (cheap abstention signal) + **Router** (escalation trigger). **M1** for extraction routes, **M6** for calibrating the threshold. Pre-built: an off-the-shelf NLI model (DeBERTa-MNLI class) runs on the L0 card; no orchestration exists.

---

### 2.12 Mixture-of-Agents — the creativity / high-budget lever

**(i)** DB analog: parallel plans with different physical properties, results merged — but the merge here is generative, not a union.
**(ii)** Mechanism: layer 1, several heterogeneous proposers answer independently; layer 2+, each agent sees all previous-layer responses and refines; a final aggregator synthesises. On 3× 3090 you can run three genuinely different open-weights models concurrently, which is precisely the heterogeneity the method needs and which a single-vendor API cannot give you cheaply.
**(iii)** Wang et al. 2024, *Mixture-of-Agents* (`2406.04692`): **65.1% on AlpacaEval 2.0 with open-source models vs GPT-4 Omni at 57.5%**.
**(iv)** Be suspicious of that number. AlpacaEval 2.0 is an **LLM-judged, length-biased** benchmark, and MoA outputs are long by construction — §2.9's verbosity bias is exactly the failure mode that would manufacture this result. Cost scales as layers × proposers, so a 3×2 MoA is ~6–9× a single call. Treat MoA as a *creativity/diversity* lever where there is no ground truth, not as an accuracy lever where there is.
**(v)** **MEDIUM**: paper and number located; my confidence that the number reflects real quality gain rather than judge bias is **LOW**.
**(vi)** **Planner template** ("high-budget synthesis") + **GPU Resource Manager** (three concurrent model leases — this is the one workload that genuinely wants all three cards with *different* models, which conflicts with your NVLink L1 pairing; note the tension). **M2** (scheduler) then **M5**. Pre-built: no.

---

### 2.13 Decoding parameters: temperature, min-p, and the honest evidence

**(i)** DB analog: none; the closest is a physical-operator parameter like a hash-table fill factor — a knob that changes performance, not semantics. Except here it *does* change semantics.
**(ii)** Mechanisms. **Temperature** rescales logits; the folk claim is that it is the creativity dial. **Min-p** sets a dynamic truncation floor proportional to the top token's probability: where the model is confident the floor is high (tight sampling), where it is uncertain the floor is low (broad sampling). This decouples "how adventurous" from "how incoherent" and lets you raise temperature without falling off a cliff.
**(iii)** Peeperkorn, Kouwenhoven, Brown et al. 2024, *Is Temperature the Creativity Parameter of Large Language Models?* (`2405.00492`): **temperature correlates only weakly with novelty, and shows no relationship with cohesion or typicality.** Nguyen, Baker, Neo et al. 2024, *Turning Up the Heat: Min-p Sampling* (`2407.01082`): improves quality and diversity across model families and sizes.
**(iv)** **The lever does not exist on your C1 tier.** `temperature`/`top_p`/`top_k` return **400** on Fable 5/5.1, Opus 5, Opus 4.7/4.8, Sonnet 5; they remain on Haiku 4.5 and the 4.6 generation. So: decoding params are an **L0/L1/L2-only column** in the Capability Matrix. Second break: min-p's evaluation is partly on LLM-judged creative-writing benchmarks, inheriting §2.9's biases; I would call it a well-motivated default rather than a proven win.
**(v)** **HIGH** on both papers (located) and **HIGH** on the API restriction (first-party source). **MEDIUM** on min-p's magnitude.
**(vi)** **Router / Capability Matrix** — mark the decoding-params column tier-scoped. Set vLLM defaults to min-p (≈0.05–0.1) with temperature ≈1.0 for creative routes and greedy/near-greedy for extraction routes. **M0** (config) / **M1**. Pre-built: **vLLM implements min-p natively** — you set a sampling parameter, you do not build anything.

---

### 2.14 Prompt caching as an interesting order (and the enforcer it implies)

**(i)** Interesting orders: a plan that produces output already sorted the way a later operator needs it avoids a sort; the optimiser therefore carries "sortedness" as a physical property in the DP state and prices the enforcer when it must be introduced.
**(ii)** Mechanism, mapped exactly: the physical property is **"a warm prefix cache exists for (model, effort, system+tools prefix hash)"**. A plan that keeps that tuple constant reads the prefix at the cache rate; a plan that changes it pays full input price — the enforcer. Concrete rules from the current API: caching is a **prefix match** (any byte change anywhere in the prefix invalidates everything after it), render order is `tools → system → messages`, max 4 breakpoints, minimum cacheable prefix is model-dependent (512–4096 tokens) and shorter prefixes **silently** fail to cache. **Caches are model-scoped**, so a model cascade forfeits reuse. A mid-conversation top-level `effort` change invalidates the message cache (the per-message effort system message on Opus 5 / Fable 5.1 avoids this, beta). Verify with `usage.cache_read_input_tokens`; a persistent zero means a silent invalidator (a timestamp in the system prompt, unsorted JSON, a varying tool list).
The local analog is **vLLM prefix caching**, and it yields a free win for the OCR run: **sort the 1000 items by shared prompt prefix before dispatch.** That is literally "introduce a sort to enable a cheaper plan".
**(iii)** `claude-api` skill (first-party, cached 2026-06-24); vLLM prefix caching is in your already-decided stack.
**(iv)** The analogy is unusually tight here, with one break: sortedness in a DB is free to *check*, whereas cache residency is a time-decaying, provider-side property you can only observe after the fact via `usage`. So the Router's model of it is a prediction, not a fact — treat it as another estimated quantity with its own error.
**(v)** **HIGH** (first-party mechanics; the analogy is structural and I am confident in it).
**(vi)** **Router** (carry cache-residency in the plan state and price switching), **Scheduler** (prefix-sorted dispatch), **Budget Governor** (cache-hit rate as a tracked KPI). **M0** for prefix hygiene, **M2** for prefix-sorted batching. Pre-built: LiteLLM forwards `cache_control` and surfaces usage; vLLM does prefix caching automatically — **you must not defeat it by shuffling items.**

---

### 2.15 Batching: Message Batches API and vLLM continuous batching

**(i)** DB analog: set-at-a-time processing and vectorised execution — amortise per-call overhead over many tuples.
**(ii)** Two distinct mechanisms with different objective profiles. **Anthropic Message Batches: 50% of standard price, asynchronous.** This is a pure cost lever with *zero* quality cost and a latency cost — exactly the right trade for the 1000-document full run and exactly the wrong trade for an interactive quick task. **vLLM continuous batching** raises throughput by keeping the GPU saturated; it trades *per-request* latency for aggregate throughput, so the scheduler's day/night modes should carry different batch-size targets.
**(iii)** `claude-api` skill: batches at 50% cost, results return **in any order — key by `custom_id`, never by position**; poll `processing_status` until `"ended"`. vLLM continuous batching is in your decided stack.
**(iv)** No quality break — this is the rare lever that is free. The break is operational: batch results are asynchronous, which means your Prefect flow needs a durable wait, and the Data Class Gate must be evaluated *before* the batch is submitted, not per-response.
**(v)** **HIGH** (first-party for the 50%; vLLM behaviour is well-established).
**(vi)** **Scheduler + Budget Governor**. **M2** (batching) and **M3–M4** (the OCR full run). Pre-built: **both**. Write no batching logic beyond submission and `custom_id` reconciliation.

---

### 2.16 Mid-plan re-optimisation (Kabra & DeWitt / Markl / Spark AQE) — the best transfer in the sweep

**(i)** Observe actual cardinalities at a materialisation point, compare to the estimate, and re-optimise the remainder of the plan if the divergence exceeds a threshold.
**(ii)** Mechanism, directly implementable: after each stage of a plan (and after each block of *k* items in a bulk run), compute the observed verifier pass rate and observed token cost. Compare against the profile's predicted 90% interval. If observed falls outside, **re-run the allocation for the remaining steps/items** with the posterior updated. For the 1000-doc OCR run this is the 5% pilot generalised: don't pilot once, re-plan continuously at, say, every 50 documents. Cost: a Beta update and a greedy re-sort — microseconds, zero tokens.
**(iii)** Your own DB notes (Kabra & DeWitt; Markl; Spark AQE) — **UNVERIFIED** here by construction; the brief says not to re-explain them and I did not spend web budget on them.
**(iv)** The break is subtle and important. In a DB, re-optimisation is safe because the *result* is invariant — you only change how you get it. Here, changing the plan mid-run changes the *output distribution*, so a 1000-document corpus processed under three different plans is not homogeneous. Your audit sampling must then be **stratified by plan**, or the rule-of-three bound is invalid. Nobody will notice this until an audit is challenged.
**(v)** **HIGH** on value; **HIGH** on the stratification caveat (it is a straightforward sampling-theory consequence).
**(vi)** **Scheduler + Router** (a `replan_if_outside_interval` hook), **Evaluation Suite** (stratified audit). **M2**, hardened in **M3–M4**. Pre-built: Prefect gives you the task boundaries to hang this on and nothing else.

---

### 2.17 Bao-style Thompson sampling over plan templates — your M6 learned router, cheaply

**(i)** Bao: Thompson sampling over a small discrete set of optimiser hint sets, learning which hints work for which queries rather than learning a cost model.
**(ii)** Mechanism, and it is almost free: keep a **Beta(α, β) per (task type, difficulty bucket, plan template)**. To route, draw one sample from each candidate's Beta and pick the argmax; after execution, increment α or β by the verifier outcome. This gives principled exploration/exploitation with no model training, no feature engineering, no inference cost, and it is *the same Beta table* that already serves the performance profile (§2.18) and the audit bound (§2.20). Cap the template set at ~5–8 per task type — Bao's whole thesis is that a small hint-set arm space beats a full cost model.
**(iii)** Bao (Marcus et al.) — **UNVERIFIED** here; in your existing DB notes. No AI-side implementation located within budget (→ §3).
**(iv)** Two breaks. (a) Non-stationarity: a model upgrade or a provider change resets the world, and a Beta with 500 observations will not notice. Use a **discounted/windowed** Beta (decay α and β by γ ≈ 0.99 per update) or a changepoint reset keyed to the model ID. (b) The reward is the *verifier's* opinion, not truth — see §2.9's Goodhart warning. Mitigate by periodically feeding human-labelled items into the same arms.
**(v)** **MEDIUM-HIGH** on mechanism (Thompson sampling on Bernoulli arms is textbook); **LOW** on any AI-side empirical precedent, because I could not search for one.
**(vi)** **Router** (the "learned router" in your plan, but built at M1 cost). **M1** to log the arms, **M6** to switch the router from table-lookup to Thompson sampling. Pre-built: no, but it is ~50 lines.

---

### 2.18 The performance profile: representation and estimation from few samples

This is one of the four explicit deliverables, so it gets a spec rather than an entry.

**Key.** `(task_type, difficulty_bucket, tier, config_hash)` where
`config = (model_id, effort_or_reasoning_budget, template_id, n_samples, verifier_id, decoding_params, prompt_variant_id)`.

**Fields.**

| Field | Representation | Why this and not something richer |
|---|---|---|
| quality | `Beta(α, β)` over per-item verifier-pass probability; store `(successes, trials)` | Conjugate: update is two integer additions. Gives an interval, not a point — which is what the allocator needs. |
| verifier fidelity | two Betas: `P(pass\|correct)`, `P(pass\|wrong)`, estimated only on the human-labelled set | This is the `S` of §2.3 and the thing nobody instruments. |
| input tokens | measured exactly, ahead of time | **Unlike cardinality, this is observable before execution.** A real advantage over the DB case — use it. |
| output tokens | empirical p50/p90 + a Gamma posterior on the mean | Heavy-tailed; a mean alone will mislead the budget governor. |
| latency | service rate (items/s at a given batch occupancy), not per-item latency | Local tiers are queueing systems; per-item latency is meaningless without occupancy. |
| refusal / error rate | Beta | Refusal is a real C1 failure mode with a `stop_reason: "refusal"` and a fallback path. |
| provenance | model_id, prompt hash, date | Non-stationarity invalidates everything above; without this you cannot detect it. |

**Estimation from few samples — hierarchical shrinkage.** You will never have enough data per cell. Borrow strength up the hierarchy: `task_type` → `(task_type, tier)` → `(task_type, tier, config)`. Fit the coarse level's Beta by empirical Bayes and use it as the *prior* for the fine level. A cell with 8 observations then inherits a sensible prior instead of a flat Beta(1,1). This is the exact DB move of falling back to a coarser histogram when the fine one is empty.

**The arithmetic you must accept.** With Beta(1,1) and 9/10 successes: posterior mean 0.83, 90% credible interval ≈ [0.61, 0.96]. To distinguish two configs differing by δ in true pass rate with 80% power at α = 0.05 you need roughly `n ≈ 16·p(1−p)/δ²` per arm: at p = 0.85, **δ = 0.10 → ~205 items per arm; δ = 0.05 → ~815**. Consequences:
- The **golden 50** is a regression tripwire (it will catch a 20-point break), not an instrument for choosing between prompt variants.
- The **5% pilot (50 docs)** should be used to fit priors and detect gross mis-specification, not to select a config.
- To actually select among configs you need the **full-run logs**, i.e. selection is an M6 activity, not an M3 one. Plan accordingly rather than discovering it.

---

### 2.19 Allocating compute across the steps of a plan — marginal quality per token

Second explicit deliverable.

**Formulation.** For a chain of steps with per-step success probabilities `p_i(b_i)` under budget `b_i`, end-to-end success is `Π p_i(b_i)`. Take logs: **maximise `Σ log p_i(b_i)` subject to `Σ c_i(b_i) ≤ B`.** With concave `log p_i`, the optimum equalises the marginal `d(log p_i)/d(cost_i)` across steps — classical Lagrangian water-filling (the same argument as bit allocation in rate control).

**Implementation (classical, zero tokens, microseconds).**
1. For each step, enumerate its **config ladder**: effort `low→medium→high→xhigh`, `N = 1,2,4,8` under Adaptive-Consistency, tier `L0→L1→C1`, verifier `cheap→judge`. Tens of rungs, not thousands.
2. For each rung, look up `(Δ log p, Δ cost, Δ latency)` from the profile table (§2.18), using the *posterior mean*, and record the posterior width.
3. Sort all candidate upgrades across all steps by `Δ log p / Δ cost` and apply greedily until the budget binds. That is the whole optimiser.
4. Because `log p_i(b)` is **not** globally concave — verifier-limited accuracy can peak and then decline in N (§2.3) — run a tiny DP over the discrete ladder instead of pure greedy when a step has a non-monotone rung. The state is `(step index, remaining budget bucket)`; it is Selinger DP with budget as the interesting order.
5. Keep a **Pareto frontier** over `(expected cost, expected quality, expected latency)` and prune dominated plans — Cascades' memo with a 3-vector instead of a scalar. With tens of plans this is free.
6. **Objective handling.** "Minimise cost subject to quality ≥ q" and "maximise quality subject to cost ≤ B" are the same Lagrangian with the multiplier on the other side; implement one and derive the other by bisection on λ. Lexicographic objectives (e.g. data class first, then deadline, then cost) are handled by *filtering the plan space* before the Pareto step, never by weighting — this matches your Routing Policy v0's gate ordering and is correct.
7. **Uncertainty.** Where two plans' expected qualities are within the posterior width, do not pick the argmax — that is how you freeze a bad estimate. Draw from the Beta instead (§2.17). Exploration is the cure for a bad cost model, and it is the thing Selinger DP could never do.

---

### 2.20 The cardinality-estimation analog, and how badly it fails

Third explicit deliverable. Stated plainly, because this is the load-bearing answer.

**The analog is `p` — the per-item probability that one sample passes the verifier.** Secondary estimated quantities: output-token count (heavy-tailed), verifier fidelity `S`, and refusal rate.

**How it fails, ranked by how much it will hurt you:**

1. **Within-bucket heterogeneity dominates.** Just as uniformity assumptions kill cardinality estimates, a single `p` for a task type is a *mixture* over items of wildly different difficulty. The population mean is a poor predictor for any individual item, which is exactly why Snell's per-difficulty allocation wins. Mitigation: more buckets, and per-item features, and accept wide intervals.
2. **Multiplicative error compounding across steps.** A 5-step plan at `p = 0.9` per step is 0.59 end-to-end; if each `p` is really 0.85, it is 0.44. Small per-step estimation errors compound exactly as join-cardinality errors do (Leis et al. 2015's finding transfers in spirit: errors grow with depth). Mitigation: fewer, fatter steps; and per-stage acceptance tests so errors are caught rather than propagated.
3. **The feedback signal is not ground truth.** This has no DB counterpart and it is the nastiest failure. LEO works because actual cardinality *is* the truth. Here you observe the verifier's opinion, so a LEO-style loop hill-climbs into verifier-pleasing output. Mitigation: a permanently maintained human-labelled holdout, and judge–human agreement tracked as a first-class metric.
4. **Non-stationarity.** A provider model update silently shifts every `p` in the table. Cardinality statistics go stale slowly and visibly; model behaviour changes overnight and invisibly. Mitigation: key every profile row by `model_id` + prompt hash, and use discounted Beta updates.
5. **Plans are not semantics-preserving.** Restated here because it belongs in the failure list: a wrong plan choice does not merely cost time, it changes the answer — and a cheaper plan that is *usually* right produces a corpus with a heterogeneous error profile (see §2.16's stratification caveat).

**One place the AI case is *easier* than the DB case, which nobody says out loud:** input size is *exactly* known before execution (you can count tokens with `messages.count_tokens`), whereas a DB must estimate intermediate cardinalities it cannot see. Exploit that: a large part of your cost model is not estimated at all, it is measured. Only the *output* side and the *quality* side are uncertain.

**Link to your audit plan.** The rule of three ("0 failures in n ⇒ 95% upper bound on failure rate ≈ 3/n") is the upper tail of a Beta posterior with a flat prior. So the audit bound and the router's quality estimate are **the same object**. Build one Beta store and let both read it; for 1000 documents, a 300-document clean audit bounds the failure rate below ~1%.

---

### 2.21 Abstention and escalation as an explicit plan operator

**(i)** DB analog: none, and its absence is telling — a DB never declines to answer.
**(ii)** Mechanism: make "abstain / route to human" a first-class terminal in the plan space with its own cost (human minutes) and its own quality (1.0 by assumption, or the human error rate if you are honest). Then the optimiser will *choose* it whenever the marginal cost of reaching the quality target by machine exceeds the human cost. Trigger on: semantic entropy above threshold (§2.11), order-swap judge disagreement (§2.9), Adaptive-Consistency failing to converge within N_max (§2.2), or two failed verifications (your Routing Policy v0).
**(iii)** No single canonical citation located; the components are Farquhar et al. 2024 (signal) and Zheng et al. 2023 (judge disagreement as signal).
**(iv)** Only works if there is a human in the loop with bounded capacity — so it is really a *constrained* resource, and the optimiser should treat the human queue as a tier with a very low rate limit and a very high unit cost. That is a clean fit for your GPU Resource Manager's lease abstraction: humans are a tier with capacity 1.
**(v)** **MEDIUM-HIGH** (mechanism sound; no single paper to anchor it).
**(vi)** **Router + Budget Governor + Data Class Gate** (a `cloud-after-approval` item is already an abstention with a human resolver — generalise that machinery rather than building a second one). **M1**, extended in **M3–M4**.

---

### 2.22 Lever × objective matrix

Direction of effect on each objective: **↑↑** strong gain, **↑** gain, **0** none, **↓** loss, **↓↓** strong loss. Citations are to located work where a cell has one; unmarked cells are my reasoning from mechanism.

| Lever | Accuracy | Factuality | Creativity | Speed | Cost | Anchor |
|---|---|---|---|---|---|---|
| Escalate tier L0→L1→C1 | ↑↑ | ↑↑ | ↑ | ↓ | ↓↓ | Snell `2408.03314` (small+TTC beats 14× larger on easy/medium — so escalate only when difficulty warrants) |
| Raise `effort` low→xhigh (C1) | ↑ on coding/agentic, **0** on chat/classification | ↑ | 0 | ↓↓ | ↓↓ | claude-api skill (directional only; no published curve) |
| Cut reasoning length ~50% | ↓ ~2% (AIME24) | ↓ slight | 0 | ↑↑ | ↑↑ | ThinkPrune `2504.01296`; L1 `2503.04697`; Chen `2412.21187` |
| N samples + **deterministic** verifier | ↑↑ | ↑↑ | 0 | ↓↓ | ↓↓ | Brown `2407.21787` (15.9→56% @250 on SWE-bench Lite) |
| N samples + **LLM-judge** verifier | ↑ then plateau | ↑ then plateau | 0 | ↓↓ | ↓↓ | Brown (coverage ≫ selection); Zhao `2502.01839` |
| Adaptive-Consistency stopping | ≈0 (−0.1%) | ≈0 | 0 | ↑↑ | ↑↑ (up to 7.9×) | Aggarwal `2305.11860` |
| Self-consistency (fixed N) | ↑↑ (+17.9% GSM8K) | ↑ | ↓ (collapses to mode) | ↓↓ | ↓↓ | Wang `2203.11171` |
| Process/step-level verification | ↑↑ | ↑↑ | 0 | ↓ | ↓ | Lightman `2305.20050` (78% MATH subset) |
| Self-refine **with** external signal | ↑↑ (~20% abs.) | ↑↑ | ↑ | ↓↓ | ↓↓ | Madaan `2303.17651` |
| Self-refine **without** signal | 0 / ↓ | 0 / ↓ | 0 | ↓↓ | ↓↓ | negative literature UNVERIFIED (§3); mechanistic |
| Chain-of-Verification | ↑ | ↑↑ | ↓ | ↓↓ | ↓↓ | Dhuliawala `2309.11495` |
| Mixture-of-Agents | ↑ (judge-measured) | ? | ↑↑ | ↓↓ | ↓↓ | Wang `2406.04692` (65.1 vs 57.5 AlpacaEval 2.0 — length-biased) |
| Raise temperature | 0/↓ | ↓ | **↑ weakly at best** | 0 | 0 | Peeperkorn `2405.00492` — and **unavailable on C1 (400)** |
| min-p sampling | 0/↑ | 0 | ↑ | 0 | 0 | Nguyen `2407.01082`; **local tiers only** |
| Greedy / near-greedy decoding | ↑ on extraction | ↑ | ↓↓ | 0 | 0 | mechanism; local tiers only |
| Prompt caching | 0 | 0 | 0 | ↑↑ | ↑↑ | claude-api skill (prefix match; cache reads heavily discounted) |
| Message Batches API | 0 | 0 | 0 | ↓↓ (async) | ↑↑ (50%) | claude-api skill |
| vLLM continuous batching + prefix sort | 0 | 0 | 0 | ↑↑ throughput / ↓ per-item | ↑↑ | vLLM; §2.14 |
| Decompose into more steps | ↑ per step, ↓ end-to-end (multiplicative) | ↑ | ↓ | ↓ | ↓ | §2.20 failure mode 2 |
| Semantic-entropy abstention | ↑ (on accepted set) | ↑↑ | 0 | ↓ slight | ↑ (avoids wasted escalation) | Farquhar Nature 2024 |
| Judge order-swap (2× judging) | ↑ of `S` | ↑ | 0 | ↓ | ↓ | Zheng `2306.05685` |

**Reading the matrix.** Three cells are free lunches with no quality cost — **caching, batching, Adaptive-Consistency stopping**. Do those first and completely before touching any lever that trades quality. Two cells are traps — **fixed-N best-of-N behind an LLM judge**, and **unsignalled self-refine** — both burn tokens for a gain that the evidence does not support.

---

## 3. What I was told to test and did NOT find

Honest list. Items 1–4 are the ones that would most change the design if found.

1. **Published cost–quality curves for Claude's `effort` levels (or Gemini / Qwen3 thinking budgets).** I found the *parameter surface* (first-party, current, reliable) and vendor guidance that is explicitly directional ("coding and agentic work respond strongly; chat and classification often don't"). I found **no** published accuracy-vs-effort curve. **Implication: you must generate your own.** A one-off sweep of effort ∈ {low, medium, high, xhigh} × your top 3 task types on the golden set is the highest-value experiment in M0, and §2.18's arithmetic says the golden 50 will only resolve differences ≳10 points — so run it on ~200 items per arm if you want to act on it.
2. **A canonical "difficulty-aware adaptive best-of-N" paper.** The phrase in the brief does not name a body of work I could locate. The *concept* is fully covered by Snell et al. 2024 (difficulty-conditioned allocation) + Aggarwal et al. 2023 (adaptive stopping). **Recommendation: drop the phrase; it will send a future session hunting a paper that may not exist under that name.**
3. **The 2024 negative result on self-correction** (Huang et al., "Large Language Models Cannot Self-Correct Reasoning Yet", ICLR 2024 — recalled, **UNVERIFIED**). This matters because it is the justification for the signal-gate in §2.7. Worth one verified search in a later session.
4. **A published AI-side Bao analog** — Thompson sampling over LLM plan templates with a reported gain. I believe it exists in 2025 agent-routing work but could not search. §2.17's design stands on Bao + textbook bandits regardless.
5. **s1 / budget forcing** (Muennighoff et al. 2025, arXiv 2501.19393 — **UNVERIFIED**, my fetch was 429'd). Recalled mechanism: append "Wait" to extend thinking, or force an end-of-thinking token to truncate it — a training-free length knob for local models. If verified it belongs in §2.6 as the L0/L1 substitute for `effort`.
6. **"Can 1B LLM Surpass 405B LLM? Rethinking Compute-Optimal Test-Time Scaling"** (arXiv 2502.06703 — **UNVERIFIED**, same 429). Recalled as the strongest 2025 restatement of Snell's small-model result.
7. **Generative Verifiers** (Zhang et al. 2024, arXiv 2408.15240 — **UNVERIFIED**, same 429).
8. **Reflexion** (Shinn et al. 2023, arXiv 2303.11366 — **UNVERIFIED**, same 429) and **Cobbe et al. 2021** GSM8K verifiers (arXiv 2110.14168 — **UNVERIFIED**, same 429). Both are well-known; I simply did not re-confirm them and will not assert numbers.
9. **Wang et al. 2023 "LLMs are not Fair Evaluators"** (arXiv 2305.17926 — **UNVERIFIED**, same 429).
10. **Quantitative generation–verification gap results.** I found the *phenomenon* stated indirectly (Brown: coverage rises, selection doesn't) but no paper that measures `c_verify / c_generate` across task families. This is a gap in the literature, not just in my search — and it is exactly the number your Verifier Library wants. **You will have to measure it yourself**, and it is cheap to do: log verify-tokens and generate-tokens per route from day one.
11. **A 2025–2026 critique literature on LLM-as-judge.** I could not search for it. Zheng et al. 2023 is located and its self-documented biases carry the argument, but the brief explicitly asked for the newer critiques and I did not get them.

---

## 4. Open questions

1. **Is your OCR workload actually reasoning-limited?** Almost every number in this sweep comes from maths/coding benchmarks with clean verifiers and high reasoning content. OCR + field extraction is a *perception* task with an excellent verifier and near-zero reasoning. My honest expectation: test-time-compute scaling will buy you **much less** than the papers suggest, while verifier ordering (§2.3, §2.7) and the free levers (caching, batching, stopping) will buy you **much more**. If so, the DBVR OCR workload is the wrong first workload for exercising the *optimiser* — it is the right first workload for exercising the *plumbing*. Consider a second, reasoning-heavy pilot task to actually test the router.
2. **Does the MoA workload conflict with your L1 NVLink pairing?** §2.12 wants three *different* models on three cards; your tier design wants two cards fused. The GPU Resource Manager needs a policy for this and it is a real architectural decision, not a detail.
3. **What is your human-labelled holdout budget?** Everything in §2.9 and §2.20 depends on having one and keeping it fresh. If the answer is "none", the Router will Goodhart and you will not see it happen. This is the single biggest unaddressed risk in the plan as briefed.
4. **Discount factor for the Beta store.** Non-stationarity (§2.20 failure 4) needs γ or a changepoint rule keyed to model ID. Pick γ ≈ 0.99 per update as a default and revisit at M6.
5. **Where does the plan cache live, and what is its key?** If plans are cached by task-type signature (the prepared-statement analog), the key must include the model IDs and the prompt hashes, or a model upgrade silently reuses a stale plan.
6. **Is `effort` commensurable enough across tiers to be one Capability Matrix column?** I argued no (§2.5). If you model it as one column anyway, at minimum store the tier-native units and convert only at display time.

---

## 5. Search log

| # | Tool | Query / URL | Outcome |
|---|---|---|---|
| 1 | WebSearch | `Snell 2024 "Scaling LLM Test-Time Compute Optimally" compute-optimal difficulty arxiv` | **REFUSED** — session WebSearch budget (200/200) already exhausted before this sweep began |
| 2 | WebSearch | `Zhao 2025 "Sample, Scrutinize and Scale" self-verification inference scaling arxiv` | **REFUSED** — same |
| 3 | WebSearch | `Aggarwal Welleck 2025 L1 length controlled policy optimization ThinkPrune reasoning length arxiv` | **REFUSED** — same |
| 4 | WebSearch | `min-p sampling Nguyen 2024 arxiv; Peeperkorn 2024 "is temperature the creativity parameter"` | **REFUSED** — same |
| 5 | WebSearch | `Farquhar semantic entropy Nature 2024 detecting hallucinations confabulations` | **REFUSED** — same |
| 6 | Bash/curl | `export.arxiv.org/api/query?id_list=…` | Empty (0 bytes) — no network from the sandboxed shell |
| 7 | WebFetch | arXiv Atom API, `id_list=2408.03314,2408.00724,2407.21787,2203.11171,2305.11860,2502.01839,2412.21187,2503.04697` | **SUCCESS** — 8 papers verified (title, authors, date, headline claim) |
| 8 | WebFetch | arXiv Atom API, `id_list=2504.01296,2405.00492,2407.01082,2306.05685,2309.11495,2406.04692,2303.17651,2305.20050` | **SUCCESS** — 8 papers verified |
| 9 | Skill | `claude-api` (local, no web cost) — effort parameter, budget_tokens, batch pricing, prompt caching | **SUCCESS** — first-party current API surface; overturned two brief assumptions |
| 10 | WebFetch | arXiv Atom API, `id_list=2303.11366,2110.14168,2501.19393,2502.06703,2305.17926,2408.15240,2503.07572,2503.16419` | **HTTP 429** (first attempt) |
| 11 | WebFetch | Crossref `10.1038/s41586-024-07421-0` | **SUCCESS** — Farquhar et al., Nature 630, 625–630 (2024) |
| 12 | WebFetch | arXiv Atom API, same 8 IDs as #10 | **HTTP 429** (retry 1) |
| 13 | WebFetch | arXiv Atom API, 6 IDs (2303.11366, 2110.14168, 2501.19393, 2502.06703, 2305.17926, 2408.15240) | **HTTP 429** (retry 2) — these remain UNVERIFIED |
| 14 | WebFetch | Semantic Scholar search: `Large Language Models Cannot Self-Correct Reasoning Yet` | **HTTP 429** — web tool budget (12 calls) now exhausted |

**Method note.** The arXiv Atom API (`export.arxiv.org/api/query?id_list=…`) verifies up to ~8 papers per WebFetch call at low token cost and returns title + full author list + date + abstract. Crossref (`api.crossref.org/works/<DOI>`) does the same for journal articles. **Use these instead of WebSearch for citation verification in future sweeps** — 17 citations for 3 calls, versus 17 searches.

---

## 6. Citation table

`Located` = I confirmed title + authors + date this session via arXiv Atom API or Crossref. Venue fields marked *(recalled)* are from memory and are **not** verified — treat them as UNVERIFIED even on an otherwise located row.

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| snell24 | Charlie Snell, Jaehoon Lee, Kelvin Xu et al. | 2024 | Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters | arXiv:2408.03314 *(ICLR 2025, recalled)* | https://arxiv.org/abs/2408.03314 | **yes** |
| wu24 | Yangzhen Wu, Zhiqing Sun, Shanda Li et al. | 2024 | Inference Scaling Laws: An Empirical Analysis of Compute-Optimal Inference for Problem-Solving with Language Models | arXiv:2408.00724 *(ICML 2025, recalled)* | https://arxiv.org/abs/2408.00724 | **yes** |
| brown24 | Bradley Brown, Jordan Juravsky, Ryan Ehrlich et al. | 2024 | Large Language Monkeys: Scaling Inference Compute with Repeated Sampling | arXiv:2407.21787 | https://arxiv.org/abs/2407.21787 | **yes** |
| wang22sc | Xuezhi Wang, Jason Wei, Dale Schuurmans et al. | 2022 | Self-Consistency Improves Chain of Thought Reasoning in Language Models | arXiv:2203.11171 *(ICLR 2023, recalled)* | https://arxiv.org/abs/2203.11171 | **yes** |
| aggarwal23ac | Pranjal Aggarwal, Aman Madaan, Yiming Yang et al. | 2023 | Let's Sample Step by Step: Adaptive-Consistency for Efficient Reasoning and Coding with LLMs | arXiv:2305.11860 *(EMNLP 2023, recalled)* | https://arxiv.org/abs/2305.11860 | **yes** |
| zhao25 | Eric Zhao, Pranjal Awasthi, Sreenivas Gollapudi | 2025 | Sample, Scrutinize and Scale: Effective Inference-Time Search by Scaling Verification | arXiv:2502.01839 | https://arxiv.org/abs/2502.01839 | **yes** |
| chen24over | Xingyu Chen, Jiahao Xu, Tian Liang et al. | 2024 | Do NOT Think That Much for 2+3=? On the Overthinking of o1-Like LLMs | arXiv:2412.21187 | https://arxiv.org/abs/2412.21187 | **yes** |
| aggarwal25l1 | Pranjal Aggarwal, Sean Welleck | 2025 | L1: Controlling How Long A Reasoning Model Thinks With Reinforcement Learning | arXiv:2503.04697 | https://arxiv.org/abs/2503.04697 | **yes** |
| hou25thinkprune | Bairu Hou, Yang Zhang, Jiabao Ji et al. | 2025 | ThinkPrune: Pruning Long Chain-of-Thought of LLMs via Reinforcement Learning | arXiv:2504.01296 | https://arxiv.org/abs/2504.01296 | **yes** |
| peeperkorn24 | Max Peeperkorn, Tom Kouwenhoven, Dan Brown et al. | 2024 | Is Temperature the Creativity Parameter of Large Language Models? | arXiv:2405.00492 *(ICCC 2024, recalled)* | https://arxiv.org/abs/2405.00492 | **yes** |
| nguyen24minp | Minh Nhat Nguyen, Andrew Baker, Clement Neo et al. | 2024 | Turning Up the Heat: Min-p Sampling for Creative and Coherent LLM Outputs | arXiv:2407.01082 *(ICLR 2025, recalled)* | https://arxiv.org/abs/2407.01082 | **yes** |
| zheng23judge | Lianmin Zheng, Wei-Lin Chiang, Ying Sheng et al. | 2023 | Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena | arXiv:2306.05685 *(NeurIPS 2023 D&B, recalled)* | https://arxiv.org/abs/2306.05685 | **yes** |
| dhuliawala23cove | Shehzaad Dhuliawala, Mojtaba Komeili, Jing Xu et al. | 2023 | Chain-of-Verification Reduces Hallucination in Large Language Models | arXiv:2309.11495 *(ACL Findings 2024, recalled)* | https://arxiv.org/abs/2309.11495 | **yes** |
| wang24moa | Junlin Wang, Jue Wang, Ben Athiwaratkun et al. | 2024 | Mixture-of-Agents Enhances Large Language Model Capabilities | arXiv:2406.04692 *(ICLR 2025, recalled)* | https://arxiv.org/abs/2406.04692 | **yes** |
| madaan23refine | Aman Madaan, Niket Tandon, Prakhar Gupta et al. | 2023 | Self-Refine: Iterative Refinement with Self-Feedback | arXiv:2303.17651 *(NeurIPS 2023, recalled)* | https://arxiv.org/abs/2303.17651 | **yes** |
| lightman23prm | Hunter Lightman, Vineet Kosaraju, Yura Burda et al. | 2023 | Let's Verify Step by Step | arXiv:2305.20050 *(ICLR 2024, recalled)* | https://arxiv.org/abs/2305.20050 | **yes** |
| farquhar24 | Sebastian Farquhar, Jannik Kossen, Lorenz Kuhn, Yarin Gal | 2024 | Detecting hallucinations in large language models using semantic entropy | Nature 630, 625–630 | https://doi.org/10.1038/s41586-024-07421-0 | **yes** |
| anthropic-api | Anthropic (claude-api skill, cached 2026-06-24) | 2026 | Claude API reference: `output_config.effort`, adaptive thinking, `task_budget`, Message Batches (50%), prompt caching, sampling-parameter removal | first-party skill bundle, local | Claude Code bundled skill `claude-api` (2.1.268) | **yes** (local) |
| shinn23reflexion | Noah Shinn, Federico Cassano et al. *(recalled)* | 2023 | Reflexion: Language Agents with Verbal Reinforcement Learning | arXiv:2303.11366 *(NeurIPS 2023, recalled)* | https://arxiv.org/abs/2303.11366 | **no — UNVERIFIED (429)** |
| cobbe21 | Karl Cobbe, Vineet Kosaraju et al. *(recalled)* | 2021 | Training Verifiers to Solve Math Word Problems | arXiv:2110.14168 | https://arxiv.org/abs/2110.14168 | **no — UNVERIFIED (429)** |
| muennighoff25s1 | Niklas Muennighoff et al. *(recalled)* | 2025 | s1: Simple test-time scaling | arXiv:2501.19393 | https://arxiv.org/abs/2501.19393 | **no — UNVERIFIED (429)** |
| liu25tts | *(authors unknown)* | 2025 | Can 1B LLM Surpass 405B LLM? Rethinking Compute-Optimal Test-Time Scaling | arXiv:2502.06703 | https://arxiv.org/abs/2502.06703 | **no — UNVERIFIED (429)** |
| wang23unfair | Peiyi Wang et al. *(recalled)* | 2023 | Large Language Models are not Fair Evaluators | arXiv:2305.17926 *(ACL 2024, recalled)* | https://arxiv.org/abs/2305.17926 | **no — UNVERIFIED (429)** |
| zhang24genverifier | Lunjun Zhang et al. *(recalled)* | 2024 | Generative Verifiers: Reward Modeling as Next-Token Prediction | arXiv:2408.15240 | https://arxiv.org/abs/2408.15240 | **no — UNVERIFIED (429)** |
| huang24selfcorrect | Jie Huang et al. *(recalled)* | 2024 | Large Language Models Cannot Self-Correct Reasoning Yet | *(ICLR 2024, recalled)* | not located | **no — UNVERIFIED (no search budget)** |
| qu25metarl | *(recalled)* | 2025 | Optimizing Test-Time Compute via Meta Reinforcement Learning | arXiv:2503.07572 | https://arxiv.org/abs/2503.07572 | **no — UNVERIFIED (429)** |
| survey25efficient | *(recalled)* | 2025 | Stop Overthinking: A Survey on Efficient Reasoning for LLMs | arXiv:2503.16419 | https://arxiv.org/abs/2503.16419 | **no — UNVERIFIED (429)** |

**Count: 18 located (17 papers/records + 1 first-party API source), 9 unverified.**
