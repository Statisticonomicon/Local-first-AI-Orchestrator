# Sweep: LLM serving-system optimisations for a 3x RTX 3090 Local-First Orchestrator

Date: 2026-09-11. Lens: what the serving layer (vLLM / SGLang / LiteLLM) already
does for you, what it cannot do, and which of the query-optimiser structures in
your DB notes actually map onto it without being forced.

Status of evidence: WebSearch quota for this session was exhausted before the
first query ran (200/200 used by an earlier run). All citations below were
located via the arXiv API through WebFetch, or are marked **UNVERIFIED**.
UNVERIFIED means "I am reporting it from memory and could not confirm it in this
session" — not "probably wrong", but a downstream verifier must check it. There
are more UNVERIFIED entries than I would like; see §5.

---

## 1. Executive findings

1. **The single highest-leverage move in this whole sweep is admission control,
   not any serving feature.** Any scheduling policy you want (priority, SJF,
   program-aware, deadline) can be implemented in *your* queue — but only if
   vLLM's own running queue is kept shallow. A deep server-side queue destroys
   your ordering, because vLLM re-derives its own order from what it has already
   admitted. Cap in-flight requests (Prefect concurrency limit + LiteLLM rpm/tpm
   per key) at roughly the number that saturates the batch, and hold the rest.
   This costs nothing to build and is a prerequisite for M2.

2. **Output-length estimation is the cardinality estimation of LLM serving, and
   the 2024 state of the art confirms your DB instinct: predict *rank*, not
   magnitude.** Fu et al. 2024 (Efficient LLM Scheduling by Learning to Rank)
   abandon absolute length prediction for a learned ranking within a batch and
   report 2.8x lower mean latency in chatbot serving and 6.5x higher throughput
   in synthetic data generation. This is Ioannidis & Christodoulakis's lesson
   arriving in a new domain: the optimiser needs the ordering, and errors in the
   ordering propagate, whereas absolute estimates were never the thing being
   consumed.

3. **Speculative decoding is a plan operator whose sign flips with load, and
   this is the most important routing nuance for your hardware.** At batch size
   1 on a 3090 decode is memory-bandwidth-bound and speculation converts spare
   FLOPs into tokens (EAGLE-3 reports up to 6.5x, 1.4x over EAGLE-2). Under the
   overnight OCR batch the GPU is already compute-bound and speculation can be
   net-negative (EAGLE-3's own batch-64 number collapses to 1.38x). So the
   Router must select decoding params from *current queue depth*, not from task
   type alone. Structurally this is nested-loop-vs-hash: same logical operator,
   physical choice governed by an estimate that only exists at runtime.

4. **Disaggregated prefill/decode (DistServe 7.4x, Mooncake +525%) does not
   apply to you, and your brief over-weights it.** Those numbers come from
   clusters where prefill and decode pools are separately scaled across tens of
   GPUs. Carving 3 cards into a prefill pool and a decode pool strands capacity
   and adds a KV transfer over PCIe that NVLink only partly rescues. Chunked
   prefill (Sarathi-Serve) solves the same interference problem *within* one
   engine and is already on by default. Use chunked prefill; ignore
   disaggregation until you have a second machine.

5. **TP=2 over the NVLinked pair versus 2 independent replicas is the
   exchange-operator decision from your notes — broadcast vs shuffle — and the
   right answer differs by objective.** Replicate the model and partition the
   documents (DP=2, one engine per card) for the overnight OCR run: near-linear
   throughput, no collective on the critical path. Partition the model (TP=2
   over NVLink) for interactive latency and for anything that does not fit in
   24GB. The orchestrator should own two named deployment shapes and switch them
   at the day/night boundary; that is a Scheduler/GPU-Resource-Manager feature,
   M2.

6. **Prefix caching is free money for your OCR template and you should design
   the prompt to earn it.** RadixAttention/APC match on exact token prefixes, so
   put every invariant byte — system prompt, instructions, few-shot pages,
   schema — first and byte-identical, and put the page image/text last. Then
   *sort the batch by template* so the radix tree stays warm. Sorting work by a
   property a downstream operator can exploit is precisely "interesting orders",
   and it is the one place the analogy is exact rather than decorative.

7. **Chained agent steps are prefix-extensions, so prefix caching already gives
   you most of what Parrot's semantic variables promise** — provided you re-send
   the full transcript and the entry has not been evicted. The failure mode is
   eviction caused by interleaving the interactive lane with the batch lane.
   Fix by separation (a dedicated engine or a reserved cache), not by cleverness.

8. **What exposing the Step DAG to the serving layer genuinely buys, that you
   cannot get otherwise, is program-level fairness under contention.** Autellix
   reports 4-15x program throughput at equal latency versus vLLM by scheduling
   on accumulated *program* service rather than per-request arrival. With one
   user and a handful of concurrent programs the gain is far smaller — this is a
   many-tenant effect. Teola's 2.09x from overlapping non-LLM stages you already
   get for free, because Prefect's DAG already separates OCR preprocessing,
   embedding and DB writes into schedulable tasks.

9. **Quantisation is a plan alternative with a measurable quality cost and
   belongs in the Capability Matrix as (model, quant) pairs, not as a deployment
   detail.** On Ampere SM86 there is no FP8 hardware path; W4A16 (AWQ/GPTQ with
   Marlin) and W8A8-INT8 are the real options. Each pair needs an accuracy number
   on the 50-page golden set before the Router is allowed to pick it — that is
   your LEO feedback loop, and it is M6.

10. **The energy story is real but smaller than the literature suggests at your
    scale, and the honest reason to power-cap is thermal and PSU headroom.**
    DynamoLLM reports 53% energy saving, but from fleet re-provisioning you
    cannot do on three fixed cards. Three 3090s at 350W is ~1050W of GPU
    plus a Threadripper PRO. A 280W cap is the standard community setting; the
    throughput cost is usually single-digit percent but I could not confirm a
    citable number for 3090 inference — measure it, it is a 30-minute experiment
    and it gates whether the overnight run can hold all three cards.

---

## 2. Technique-by-technique

Each entry: (i) home domain, (ii) AI-task equivalent as a mechanism, (iii) prior
art doing the AI-side version, (iv) where the analogy breaks, (v) confidence,
(vi) actionability — component + milestone + whether pre-built.

### 2.1 Continuous batching (Orca)

(i) **Home domain.** Classic ML serving batches at request granularity: a batch
forms, runs to completion, returns. Orca schedules at *iteration* granularity —
each decode step re-forms the batch, so a finished sequence leaves and a queued
one joins without waiting for its neighbours.

(ii) **AI-task equivalent.** Not something you build: it is the reason your cost
model must be *concurrency-dependent*. Per-request latency under continuous
batching is a function of the batch composition at each step, so a Capability
Matrix entry of the form "model M does task T in 3.2s" is meaningless without
stating the load. Store latency as a small table keyed by (model, quant,
approximate concurrency), not as a scalar.

(iii) **Prior art.** Yu et al., Orca, OSDI 2022 — UNVERIFIED (no arXiv entry;
OSDI papers are not always on arXiv, so absence here is weak evidence). vLLM,
SGLang, TGI and TensorRT-LLM all implement it.

(iv) **Where it breaks.** There is no DB analogue for a plan whose cost changes
because *other* queries joined mid-execution — the closest is admission control
and workload management, which DB optimisers deliberately keep outside the
optimiser. That separation is worth copying: keep concurrency out of the plan
search and handle it in the Scheduler.

(v) **Confidence.** HIGH on the mechanism and its consequences; MEDIUM on the
citation, which I could not locate.

(vi) **Actionability.** Capability Matrix schema (M1), Scheduler cost model (M2).
Pre-built: yes, entirely — nothing to implement.

### 2.2 PagedAttention (vLLM)

(i) **Home domain.** KV cache is stored in fixed-size blocks with a block table
per sequence, so memory is allocated on demand rather than as a contiguous
max-length reservation; fragmentation drops from ~60-80% waste to a few percent
and batch size rises correspondingly.

(ii) **AI-task equivalent.** The GPU Resource Manager should reason in
*KV blocks*, not in "a model fits". The usable concurrency of a 24GB card is
(24GB − weights − activations) / (bytes per token per layer × context length),
and that is the number the Scheduler needs when it grants a lease. Compute it
once per (model, quant, max_model_len) and store it beside the Capability Matrix
row; it is the buffer-pool sizing calculation, and it is the thing that will
actually bite when the OCR prompts turn out longer than expected.

(iii) **Prior art.** Kwon et al., Efficient Memory Management for Large Language
Model Serving with PagedAttention, SOSP 2023 — UNVERIFIED here (well known,
arXiv 2309.06180 from memory).

(iv) **Where it breaks.** It is a storage-manager technique, not an optimiser
technique. Mapping it to query optimisation is forced; map it to buffer pool
management instead and the analogy holds.

(v) **Confidence.** HIGH on mechanism, MEDIUM on citation details.

(vi) **Actionability.** GPU Resource Manager (M2). Pre-built: yes.

### 2.3 Chunked prefill / stall-free scheduling (Sarathi-Serve)

(i) **Home domain.** Prefill is one long compute-bound step; decode is many
short memory-bound steps. Running a long prefill blocks every decode in flight,
so inter-token latency spikes. Sarathi-Serve splits prefill into fixed token
chunks and piggybacks decodes onto each chunk, removing the stall.

(ii) **AI-task equivalent.** This is what lets a single engine serve your
interactive lane and your batch lane at once without the batch lane's 4k-token
OCR prompts freezing the chat. Concretely: set a chunk size (token budget per
step) that bounds the worst-case inter-token latency you will accept
interactively, accept the small throughput loss, and stop thinking about
separate engines for latency reasons.

(iii) **Prior art.** Agrawal, Kedia, Panwar, Mohan, Kwatra, Gulavani, Tumanov,
Ramjee, *Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve*,
arXiv:2403.02310, 2024 (OSDI 2024) — **located**. Reports 2.6x higher serving
capacity for Mistral-7B on A100 and up to 5.6x for Falcon-180B with pipeline
parallelism, versus vLLM.

(iv) **Where it breaks.** The DB analogue is pipelined/vectorised execution with
a bounded morsel size — genuinely the same idea (bound the quantum so no
consumer starves). It holds well.

(v) **Confidence.** HIGH — located, and this is vLLM's default behaviour.

(vi) **Actionability.** Scheduler tuning knob, M2. Pre-built: yes, enabled by
default in vLLM V1; the only work is choosing the token budget from a measured
latency target.

### 2.4 Prefix caching / RadixAttention

(i) **Home domain.** SGLang stores KV cache entries in a radix tree keyed by
token prefix and uses an LRU eviction policy that is aware of which prefixes the
scheduler is about to need; requests sharing a prefix skip its prefill entirely.
Cache-aware scheduling reorders the queue to maximise hits.

(ii) **AI-task equivalent — two mechanisms, both yours to build.**
  a. **Prompt layout as a physical property.** Freeze a template's invariant
     prefix byte-for-byte (system prompt, instructions, schema, few-shot
     exemplars) and forbid per-request interpolation into it — no timestamps, no
     document ids, no "you are processing page 417 of 1000". Variable content
     goes last. A single mutable byte near the front voids the whole entry.
  b. **Cache-aware batch ordering.** Sort the 1,000 OCR documents by template
     (and by any shared few-shot variant the Router picks) before dispatch, so
     the radix tree is not thrashed between variants. This is "interesting
     orders": the Planner produces work in an order a downstream operator can
     exploit, and the Router must record the order as a property of the plan so
     the Scheduler does not destroy it.

(iii) **Prior art.** Zheng et al., *SGLang: Efficient Execution of Structured
Language Model Programs*, NeurIPS 2024 (arXiv 2312.07104) — UNVERIFIED.
vLLM implements the same idea as Automatic Prefix Caching (hash-per-block rather
than a radix tree).

(iv) **Where it breaks.** DB result caching is on a normalised query; here the
match is on a raw token prefix with no normalisation, so semantically identical
prompts that differ in whitespace miss entirely. There is no view-matching, no
subsumption, no "this cached result contains what you need". That is a real gap,
and CacheBlend (2.8) is the current attempt to close it.

(v) **Confidence.** HIGH on the mechanism and on the two recommendations;
MEDIUM on the SGLang citation.

(vi) **Actionability.** Planner + templates (M1); Assembler/prompt-builder must
enforce the invariant-prefix rule (M1); Scheduler batch ordering (M2); the OCR
DBVR run is where it pays (M3-M4). Pre-built: the cache is; the layout
discipline and the sort are yours, and they are cheap.

### 2.5 Prompt Cache — position-independent modular reuse

(i) **Home domain.** Prefix caching only matches a contiguous prefix. Prompt
Cache precomputes KV for reusable *segments* declared in a schema and reuses
them at different positions, so a prompt assembled from modules (system + tool
docs + retrieved passage) reuses each module regardless of order.

(ii) **AI-task equivalent.** This is the materialised-view analogue your DB notes
would predict, and it is the right shape for the Context Manager: declare
reusable context modules with stable ids, assemble prompts from them, and let the
cache serve whichever modules repeat. It is a stronger property than prefix
caching because it survives reordering.

(iii) **Prior art.** Gim et al., *Prompt Cache: Modular Attention Reuse for
Low-Latency Inference*, MLSys 2024 — UNVERIFIED.

(iv) **Where it breaks.** Attention is position-dependent; reusing a segment at a
different position is an approximation, and accuracy degrades in ways that
depend on the model. Unlike a materialised view, it is not guaranteed to produce
the same answer. Treat any adoption as requiring a golden-set accuracy check.

(v) **Confidence.** MEDIUM — I am confident the paper exists and roughly what it
does; I could not locate it, and neither vLLM nor SGLang ships it as a
first-class feature as far as I know.

(vi) **Actionability.** Context Manager plugins (M5). Pre-built: **no** in
mainstream vLLM. Do not build it; note it as the design target the Context
Manager should not preclude.

### 2.6 CacheBlend — selective recompute for non-prefix reuse

(i) **Home domain.** For RAG, the retrieved chunks differ per request so only
the system prefix is cacheable. CacheBlend caches each chunk's KV independently
and then recomputes a small selected subset of tokens to repair cross-chunk
attention, recovering most of the quality of a full prefill.

(ii) **AI-task equivalent.** The mechanism worth stealing is *partial
recomputation as a tunable knob*: you choose how much you recompute and trade
tokens-of-compute against fidelity. In optimiser terms it is a physical operator
with a continuous cost/quality parameter, which is exactly the kind of thing the
Router should expose to a weighted objective (minimise cost vs maximise
factuality).

(iii) **Prior art.** Yao, Li, Liu, Ray, Cheng, Zhang, Du, Lu, Jiang,
*CacheBlend: Fast Large Language Model Serving for RAG with Cached Knowledge
Fusion*, arXiv:2405.16444, 2024 (EuroSys 2025) — **located**. Reports TTFT
reduced 2.2-3.3x and throughput up 2.8-5x versus full recomputation, with
negligible quality loss on their benchmarks.

(iv) **Where it breaks.** There is no DB equivalent of "recompute 15% of the
join and the answer is approximately right" outside approximate query
processing; the closest honest mapping is AQP / online aggregation, not view
matching. And the quality claim is benchmark-specific.

(v) **Confidence.** HIGH that it exists and what it claims (located). LOW that
it is relevant to you in the next six months — your OCR workload has a fixed
template, not variable retrieved chunks.

(vi) **Actionability.** Context Manager (M5), only if you build a RAG path over
Qdrant. Pre-built: via LMCache (2.7), not in vanilla vLLM.

### 2.7 LMCache / KV offload to CPU and disk

(i) **Home domain.** KV cache that would be evicted from GPU memory is spilled
to CPU RAM and NVMe and fetched back on a later hit, turning an eviction into a
transfer instead of a recompute. It is the integration point through which
CacheBlend-style reuse reaches vLLM.

(ii) **AI-task equivalent.** A second-level buffer pool. The decision rule is
arithmetic and you can compute it today: offload wins when
(KV bytes / PCIe bandwidth) < (prefill tokens / prefill throughput). For a 4k
prompt on a 7B model the KV is roughly a few hundred MB; at ~10-20 GB/s over
PCIe4 that is tens of milliseconds, against a prefill of a similar order on a
3090 — so **offload is marginal on your hardware for short prompts and only
clearly wins for long ones**. Do the arithmetic with your real numbers before
adopting it.

(iii) **Prior art.** LMCache (open-source, LMCache Labs) — **UNVERIFIED**; I
could not fetch the repo. CacheBlend is by the same group.

(iv) **Where it breaks.** Your constraint is 64GB of system RAM *now*, shared
with Postgres, Qdrant, Prefect and the OS. A CPU KV pool competes with the thing
that is already your scarcest resource. Revisit after the 128GB upgrade, which
is also what unlocks tier L2.

(v) **Confidence.** MEDIUM on the mechanism, LOW on current integration status.

(vi) **Actionability.** Context Manager / GPU Resource Manager (M5). Pre-built:
partially. **Recommendation: skip until 128GB.**

### 2.8 Disaggregated prefill/decode (DistServe, Splitwise, Mooncake)

(i) **Home domain.** Prefill and decode have opposite resource profiles and
interfere when colocated. These systems run them on separate GPU pools, transfer
the KV cache between them, and scale each pool independently against its own SLO.

(ii) **AI-task equivalent.** The structural idea worth keeping is
**phase-specific resource allocation with an explicit transfer cost** — the same
reasoning as choosing a shuffle. But the *decision* it supports is "how many
prefill nodes vs decode nodes", and with 3 GPUs that decision has no interesting
answers.

(iii) **Prior art.** Zhong, Liu, Chen, Hu, Zhu, Liu, Jin, Zhang,
*DistServe*, arXiv:2401.09670, 2024 (OSDI 2024) — **located**; 7.4x more
requests or 12.6x tighter SLO. Qin, Li, He, Zhang, Wu, Zheng, Xu, *Mooncake: A
KVCache-centric Disaggregated Architecture for LLM Serving*, arXiv:2407.00079,
2024 — **located**; up to 525% throughput increase in simulation, 75% more
requests in production. Splitwise (Patel et al., ISCA 2024) — **UNVERIFIED**.

(iv) **Where it breaks — and this is a correction to the brief.** All three
papers' gains are *elasticity* gains that require enough GPUs to specialise. On
3 cards, specialising one as a prefill node idles its decode capacity for most
of the night. Chunked prefill (2.3) captures the interference fix locally.
**Verdict: not applicable. Revisit only if a second machine joins.**

(v) **Confidence.** HIGH — the numbers are located, and the reason they do not
transfer is structural, not empirical.

(vi) **Actionability.** None before M6. Pre-built: vLLM has experimental
disaggregation; do not use it.

### 2.9 Preemptive scheduling: FastServe, vLLM priority and preemption

(i) **Home domain.** FastServe applies a skip-join multi-level feedback queue:
a new request is placed into the MLFQ level matching its *first* iteration's
cost rather than at the top, and long jobs are demoted as they accumulate
service, approximating SJF without knowing job length, with preempted requests'
KV offloaded to host memory.

(ii) **AI-task equivalent.** You already need two of the three pieces:
  a. **Priority classes.** vLLM supports a priority scheduling policy; give the
     interactive lane high priority and the OCR batch low. Understand the
     semantics: preemption in vLLM means the victim's KV is *recomputed* (or
     swapped) later — it is not free, and thrashing priorities wastes prefill.
     Set priorities coarsely, per lane, not per request.
  b. **Checkpoint preemption at the orchestrator level**, which is already in
     your plan and is the right level: a preempted *task* re-enters your queue
     with its partial results durable in Postgres, which is strictly better than
     a preempted *request* whose KV must be rebuilt.
  c. Skip-join MLFQ itself: do not build it.

(iii) **Prior art.** FastServe / *Fast Distributed Inference Serving for Large
Language Models*, Wu et al., 2023 — **UNVERIFIED** (arXiv 2305.05920 from
memory; I could not confirm).

(iv) **Where it breaks.** MLFQ assumes many competing tenants and an
adversarially unknown mix. You have one user with two known lanes, so the
learned machinery is unnecessary: a static two-class priority plus your own
admission control gets most of it.

(v) **Confidence.** MEDIUM on the citation; HIGH on the recommendation.

(vi) **Actionability.** Scheduler + GPU Resource Manager (M2), day/night modes.
Pre-built: the priority policy is; the checkpointing is yours.

### 2.10 Learning-to-rank output length for SJF-style scheduling

(i) **Home domain.** SJF/SRTF minimises mean latency but needs job length, which
for LLM generation is unknown until the sequence ends. Absolute length prediction
has been tried and is poor. Fu et al. instead train a small model to predict the
*relative ordering* of output lengths within a batch and schedule on that rank.

(ii) **AI-task equivalent — and the most interesting structural result in this
sweep for your project.** Your Router faces the identical problem: it must
choose a plan using an estimate of "how big is this task", and absolute estimates
will be badly calibrated. The transferable design rule is: **make every estimator
in the optimiser produce a comparison, not a number, wherever the consumer only
needs a comparison.** Rank the 1,000 OCR documents by predicted difficulty
(classical features: page count, image entropy, text-layer presence, DPI) and use
the rank, not a predicted token count, to decide decomposition and tier. Ranks
are cheap to learn, robust to drift, and you can validate them with Kendall tau
on the golden set — a far better M6 calibration target than a regression error.

(iii) **Prior art.** Fu, Zhu, Su, Qiao, Stoica, Zhang, *Efficient LLM Scheduling
by Learning to Rank*, arXiv:2408.15792, 2024 — **located**. Reports 2.8x lower
latency in chatbot serving and 6.5x higher throughput in synthetic data
generation versus existing approaches.

(iv) **Where it breaks — honest limit for your first workload.** For the OCR run
the output lengths are near-uniform (one structured record per page), so SJF has
almost nothing to exploit and the serving-layer gain is near zero. The value is
in the *design principle* (rank, not magnitude) applied to your Router, and in
the mixed interactive+batch case where the interactive requests are genuinely
short. Do not port their scheduler; port their epistemics.

(v) **Confidence.** HIGH — located, with numbers.

(vi) **Actionability.** Router + cost model (M1 for the design rule, M6 for the
learned ranker). Pre-built: **no**. This is orchestration logic, which is exactly
the category you said you would build.

### 2.11 Llumnix — live migration across engine instances

(i) **Home domain.** Multiple serving instances fragment over time: one holds a
few long sequences, another is full of short ones. Llumnix migrates running
requests (with their KV) between instances to rebalance load, isolate
interference and make room for priority requests — a virtual-machine live
migration applied to inference.

(ii) **AI-task equivalent.** With two or three vLLM engines on one box (which is
a shape you will plausibly run: one L0 engine on the standalone card, one L1
engine on the NVLinked pair), the same fragmentation appears. But you do not
need migration: your unit of work is a *task*, it is checkpointed, and moving a
task between engines is a queue operation, not a memory transfer. **Task-level
mobility dominates request-level migration when tasks are idempotent and
checkpointed** — a genuine advantage of orchestrating above the serving layer.

(iii) **Prior art.** Sun, Huang, Zhao, Xiao, Zhang, Li, Lin, *Llumnix: Dynamic
Scheduling for Large Language Model Serving*, arXiv:2406.03243, 2024 (OSDI 2024,
venue UNVERIFIED) — **located**. Reports tail latencies improved by an order of
magnitude, high-priority requests up to 1.5x faster, and up to 36% cost savings
at similar tail latencies. Note the shape of those gains: they are all
*multi-instance* effects.

(iv) **Where it breaks.** Migration presumes requests you cannot restart cheaply.
Yours you can. Analogy does not transfer.

(v) **Confidence.** HIGH — located with numbers, and the "does not apply"
reasoning is structural. The one part that *does* transfer is the 1.5x figure for
high-priority requests: that is the value of having a priority mechanism at all,
which you get from vLLM's priority policy without any migration machinery.

(vi) **Actionability.** Informs the Scheduler design (M2) by *ruling something
out*. Pre-built: no, and you do not need it.

### 2.12 Vidur — simulation-based configuration search

(i) **Home domain.** Choosing a serving configuration (parallelism degree, batch
token budget, replica count, scheduler) empirically costs GPU-hours per point.
Vidur builds a profiled performance simulator so the configuration space can be
searched offline in CPU time, reportedly within single-digit percent error.

(ii) **AI-task equivalent — and a direct answer to "make the optimiser cheap".**
Build a tiny analytic simulator of your own stack: per (model, quant, TP) you
need three measured constants — prefill tokens/s, decode tokens/s at batch 1,
and decode tokens/s at saturation — plus the KV-blocks calculation from 2.2.
That is enough to predict the wall-clock and energy of a 1,000-document run
under any plan, in microseconds of CPU, with no LLM call. This is your cost
model, and it is classical code, which is what you asked for. Calibrate it on
the 5% pilot; that is the pilot's real purpose.

(iii) **Prior art.** Agrawal, Kedia, Mohan, Panwar, Kwatra, Gulavani, Ramjee,
Tumanov, *Vidur: A Large-Scale Simulation Framework for LLM Inference*,
arXiv:2405.05465, 2024 (MLSys 2024, venue UNVERIFIED) — **located**, and the
numbers are the argument: latency estimated to **within 9% error**, and a
configuration search that takes **one hour on a CPU machine** versus an estimated
**42,000 GPU-hours** of real deployment exploration. That ratio is the
justification for building a cost model at all, and it is the number to quote in
your design docs when someone asks why the Router should not simply try things.

(iv) **Where it breaks.** Vidur simulates a cluster; you need three numbers and a
spreadsheet. Copy the idea, not the artefact. Also: the simulator cannot model
the cloud tiers' queueing, so C1/C2 costs stay as measured rates.

(v) **Confidence.** HIGH — located with error bounds. Note that 9% error is
*good enough for ranking plans* even though it would be poor as an absolute
prediction, which is the same lesson as 2.10: the optimiser consumes comparisons.

(vi) **Actionability.** Router cost model (M1), Scheduler planning (M2),
calibrated at M3-M4 pilot, refined M6. Pre-built: **no** — and it should be
~200 lines, not a dependency.

### 2.13 Speculative decoding (draft-verify, Medusa, EAGLE-2/3, n-gram)

(i) **Home domain.** A cheap draft proposes k tokens; the target model verifies
them in one forward pass and accepts the longest correct prefix, with a sampling
correction that makes the output distribution exactly the target's. The win comes
from decode being memory-bandwidth-bound: verifying k tokens costs almost the
same as generating one.

(ii) **AI-task equivalent — the mechanism is fine; the *routing rule* is what
you build.** Three concrete rules:
  a. **Load-conditional.** Enable speculation when in-flight sequences are few
     (interactive lane, daytime); disable it for the saturated overnight batch,
     where the GPU is compute-bound and the extra verification FLOPs come out of
     throughput. EAGLE-3's own figures show the gap: up to 6.5x at low batch vs
     1.38x throughput at batch 64.
  b. **Prefer n-gram / prompt-lookup speculation for the OCR task specifically.**
     When the output copies heavily from the input (transcription, extraction,
     reformatting), the draft can be a string match against the prompt — zero
     extra VRAM, no draft model to load, and acceptance is unusually high
     precisely because of the copying. This is the highest-value, lowest-cost
     speculation variant for your first workload, and it is a one-flag change.
  c. **VRAM accounting.** A draft model or EAGLE head takes memory that would
     otherwise be KV blocks, which reduces batch size. On a 24GB card that
     trade-off is real and belongs in the GPU Resource Manager's lease
     arithmetic, not in a config file.

(iii) **Prior art.** Li, Wei, Zhang, Zhang, *EAGLE-3: Scaling up Inference
Acceleration of Large Language Models via Training-Time Test*, arXiv:2503.01840,
2025 — **located**; up to 6.5x speedup, 1.4x over EAGLE-2, 1.38x throughput at
batch 64. Leviathan, Kalman, Matias, *Fast Inference from Transformers via
Speculative Decoding*, ICML 2023 — **UNVERIFIED**. Chen et al., *Accelerating
Large Language Model Decoding with Speculative Sampling*, 2023 — **UNVERIFIED**.
Cai et al., *Medusa*, 2024 — **UNVERIFIED**.

(iv) **Where it breaks.** There is no DB analogue of a speculative execution that
is *provably* distribution-preserving; the closest is speculative/eager
evaluation in pipelined execution, which does not have the sampling-equivalence
guarantee. Do not over-extend the metaphor. Also: realistic 3090 numbers are well
below headline figures — expect 1.5-2.5x on single-stream decode for a 7B-14B
model with a good draft, not 6.5x, because published speedups are measured on
H100-class hardware with tuned drafts and often at temperature 0.

(v) **Confidence.** HIGH on the mechanism and the load-conditional rule; MEDIUM
on the 1.5-2.5x realistic-Ampere figure (my estimate, not a located number);
LOW-MEDIUM on the three older citations.

(vi) **Actionability.** Router decoding-params selection (M1), Scheduler
load-conditional switch (M2), OCR run flag (M3). Pre-built: yes in vLLM
(including n-gram/prompt-lookup); the *policy* is yours.

### 2.14 Multi-LoRA serving (S-LoRA, Punica)

(i) **Home domain.** Many fine-tuned adapters share one base model; S-LoRA and
Punica keep the base weights resident and batch requests for *different*
adapters in a single kernel, so hundreds of adapters serve from one GPU with the
memory cost of one base model.

(ii) **AI-task equivalent.** This is how a Capability Matrix gets more rows
without more VRAM: one base model plus task-specific adapters (an OCR-extraction
adapter, a verifier adapter, a classifier adapter) served concurrently from the
same engine. It converts "which model" from a *scheduling* decision requiring a
swap into a *routing* decision costing nothing — which is a large simplification
of the GPU Resource Manager.

(iii) **Prior art.** Sheng et al., *S-LoRA: Serving Thousands of Concurrent LoRA
Adapters*, MLSys 2024 — **UNVERIFIED**. Chen et al., *Punica: Multi-Tenant LoRA
Serving*, MLSys 2024 — **UNVERIFIED**.

(iv) **Where it breaks.** You currently have no adapters and no training loop,
so this is capacity you cannot spend yet. It also interacts badly with
quantisation choices (adapter kernels on quantised bases are fussier).

(v) **Confidence.** MEDIUM on citations, HIGH on the architectural consequence.

(vi) **Actionability.** Capability Matrix design (M1) — *design the schema so a
row can be (base, adapter, quant), not just (model)*. Pre-built: vLLM supports
multi-LoRA. Deferred use: post-M6.

### 2.15 Quantisation on Ampere (AWQ / GPTQ / INT8; no FP8)

(i) **Home domain.** Weight-only 4-bit quantisation (AWQ, GPTQ) with
dequantising matmul kernels (Marlin) cuts weight bytes ~4x, which raises both the
batch size (more room for KV) and decode speed (decode is bandwidth-bound, so
fewer weight bytes read per token = faster).

(ii) **AI-task equivalent.** A *(model, quant)* pair is a physical plan
alternative with a distinct cost *and a distinct quality*, and the Router must
treat quality as a first-class dimension rather than assuming plan equivalence.
This is where the DB analogy genuinely strains: a query optimiser may only choose
among plans that produce **identical** results, and every interesting choice in
your optimiser changes the answer. Your framework therefore needs something a DB
optimiser does not have — a per-plan accuracy estimate with a confidence
interval, measured on the golden set. Say this explicitly in the design docs;
it is the load-bearing difference.

(iii) **Prior art.** Lin et al., *AWQ: Activation-aware Weight Quantization*,
MLSys 2024 — **UNVERIFIED**. Frantar et al., *GPTQ*, ICLR 2023 — **UNVERIFIED**.

(iv) **Hardware fact for your box.** RTX 3090 is Ampere SM86: **no FP8 tensor
cores** (FP8 arrives with Ada SM89 / Hopper SM90), so the FP8 paths that dominate
2024-2026 serving benchmarks are unavailable to you. Your options are W4A16
(AWQ/GPTQ+Marlin), W8A8-INT8, and FP16/BF16. Confidence HIGH on the FP8 absence,
MEDIUM on current kernel support status in vLLM 2026 — verify against the
installed version.

(v) **Confidence.** HIGH on the architectural consequence, MEDIUM on citations
and kernel status.

(vi) **Actionability.** Capability Matrix (M1), Verifier Library supplies the
accuracy numbers (M3-M4), calibration (M6). Pre-built: kernels yes; the
accuracy-per-plan table is yours and is the real work.

### 2.16 Model residency: sleep mode, llama-swap, NVMe cold loads

(i) **Home domain.** Only so many models fit in 72GB. vLLM "sleep mode" releases
GPU memory while keeping the engine process alive (level 1 parks weights in CPU
RAM for a fast wake; level 2 discards them and reloads from disk). llama-swap is
a small proxy that starts/stops backend processes on demand, keyed by the model
name in the request.

(ii) **AI-task equivalent.** Model residency is a *cache with a very large miss
penalty*, and the Scheduler's job is to minimise misses by **grouping work by
model** — which you have already identified as "model grouping". Quantify it:
if a cold load costs T seconds and a task takes t seconds, then grouping n tasks
per residency amortises the miss to T/n, and the Scheduler should refuse to
interleave models unless the interactive lane's deadline forces it. This is the
same reasoning as avoiding a plan that re-reads a relation per outer tuple.

(iii) **Prior art.** vLLM sleep mode and llama-swap — **UNVERIFIED** (feature and
project both exist to my knowledge; I could not confirm current status).

(iv) **Realistic numbers for your box (my estimates, not located).** FP16 7B =
~14GB, AWQ-4bit 32B = ~19GB. A PCIe 4.0 NVMe at 5-7 GB/s reads 14GB in 2-3s, but
end-to-end engine startup (safetensors load, CUDA context, graph capture,
warm-up) realistically puts a cold vLLM start at **30-90s**, and a page-cache-warm
one lower. Sleep-level-1 wake should be a few seconds. **Measure these three
numbers early** — they are inputs to every scheduling decision you will make, and
guessing them wrongly by 3x will misdesign the Scheduler. Confidence MEDIUM-LOW.

(v) **Constraint you should notice.** With 64GB of system RAM shared with
Postgres/Qdrant/Prefect, sleep-level-1 parking of more than one or two models is
not affordable. Another argument for the 128GB upgrade beyond tier L2.

(vi) **Actionability.** GPU Resource Manager leases + model grouping (M2).
Pre-built: partially (sleep mode, llama-swap); the grouping policy is yours.

### 2.17 Tensor parallel over the NVLinked pair vs independent replicas

(i) **Home domain.** TP shards each layer's weight matrices across GPUs and
all-reduces activations at every layer boundary — two collectives per
transformer block. NVLink (3090 NVLink is ~56-60 GB/s bidirectional, one bridge)
makes this viable for a pair; over PCIe it is much worse.

(ii) **AI-task equivalent — the strongest DB mapping in this sweep.** This is
exactly partition-vs-replicate, and the decision rule is the same one your notes
already contain for broadcast vs shuffle:
  - **Replicate (DP=2, one engine per card), partition the data** when the model
    fits in 24GB and the objective is throughput on many independent items — the
    overnight OCR run. No collective on the critical path; scaling is near-linear.
  - **Partition the model (TP=2 over NVLink)** when the model does not fit, or
    when the objective is single-request latency — the interactive lane. Expect
    **sublinear** decode gains (my estimate: ~1.3-1.6x on a pair, not 2x) because
    the all-reduces are on the critical path of every layer.
  - **Never TP across the non-NVLinked card.** TP=3 on this box would put a
    PCIe hop in every layer.

(iii) **Prior art.** Megatron-LM tensor parallelism (Shoeybi et al. 2019) —
**UNVERIFIED**; the 1.3-1.6x figure is my estimate, **not** a located number.

(iv) **Where it breaks.** DB shuffles move rows once per operator; TP all-reduces
once or twice per *layer*, so the interconnect sensitivity is far higher. The
decision rule transfers; the cost constants do not.

(v) **Confidence.** HIGH on the rule and on "never TP across the odd card";
MEDIUM on the speedup magnitude.

(vi) **Actionability.** GPU Resource Manager: define two named deployment shapes
(NIGHT = 3 independent engines or 1xTP2 + 1; DAY = TP2 interactive + 1 spare) and
switch at the day/night boundary. M2. Pre-built: vLLM supports both; the policy
and the switch are yours.

### 2.18 Power: DynamoLLM, Zeus, Perseus, and a 280W cap

(i) **Home domain.** Inference energy varies with model, phase and load;
DynamoLLM reconfigures frequency/instances/parallelism per workload to cut energy
under SLOs. Zeus tunes batch size and GPU power limit to trade energy against
time-to-accuracy for training; Perseus removes energy "bloat" in large-model
training pipelines by slowing non-critical-path work.

(ii) **AI-task equivalent.** Two mechanisms that fit your objective language
directly:
  a. **Power cap as a plan parameter.** Add `power_cap_w` to the Scheduler's
     night-mode configuration and treat electricity as a term in the cost model
     alongside API spend, so "minimise cost" is comparable across the local/cloud
     boundary. Without this, local looks free and the Budget Governor is
     systematically biased toward L0/L1.
  b. **Perseus's critical-path insight, at your level.** In a Step DAG, work that
     is not on the critical path can run at lower clocks (or on the slow card)
     for free. That is a real, cheap optimisation you can implement because you
     own the DAG — one of the few places where your orchestrator can do something
     the serving layer cannot.

(iii) **Prior art.** Stojkovic, Zhang, Goiri, Torrellas, Choukse, *DynamoLLM:
Designing LLM Inference Clusters for Performance and Energy Efficiency*,
arXiv:2408.00741, 2024 — **located**. Reports **53% energy saving**, 38% lower
operational carbon and 61% lower cost to the customer while meeting latency SLOs.
Chung et al., *Zeus* (NSDI 2023) and *Perseus* (SOSP 2024) — **UNVERIFIED**; an
earlier arXiv query for "Perseus" returned only astrophysics papers about the
Perseus galaxy cluster.

(iv) **Where it breaks.** DynamoLLM's gains come from re-provisioning a fleet.
You have three fixed cards; the only free variables are clocks and which card
runs what.

(v) **Confidence.** HIGH on DynamoLLM (located); LOW on Zeus and Perseus.
MEDIUM on the recommendations, which stand on their own arithmetic. **Caveat on
the 53%:** DynamoLLM's saving comes largely from re-provisioning instance counts
and frequencies across a heterogeneous fleet under varying load. You have three
fixed cards and a workload you control, so a realistic local figure is the
frequency/power-cap component alone — far less than 53%, and the honest reason to
cap remains thermal and PSU headroom.

(vi) **280W cap, concretely.** `nvidia-smi -pl 280` on each card. Expect a
single-digit-percent throughput loss for a 20% power reduction — **this is my
estimate and I could not locate a citable inference benchmark for the 3090**;
community training benchmarks are the source of my prior. Measure it: run the 5%
OCR pilot twice, at 350W and 280W, and record tokens/s and wall-clock. That
experiment also tells you whether three cards at full power are thermally
sustainable overnight in your case, which is the real question.

(vii) **Actionability.** Scheduler day/night modes, Budget Governor cost model
(M2), measured at the M3 pilot.

### 2.19 Program-level serving: Parrot, Teola/Ayo, Autellix, SGLang frontend

This is the section that answers your key question, so it is longer.

(i) **Home domain.** All four make the same observation: an LLM application is a
DAG of calls, but the serving layer sees an unordered stream of independent HTTP
requests, so it optimises the wrong objective (per-request latency) and cannot
exploit structure it cannot see.
  - **Parrot** introduces the *Semantic Variable* — a named placeholder in a
    prompt, connected across requests — which lets the service recover the
    data-flow graph and then do inter-request analysis: deduplicate shared
    prefixes, schedule an end-to-end objective, stream an intermediate value to
    the next stage.
  - **Teola** decomposes an application into *primitive-level* tasks (embedding,
    retrieval, generation, post-processing) and builds a fine-grained dataflow
    graph, enabling parallelisation and pipelining across module boundaries that
    a coarse per-module pipeline cannot express.
  - **Autellix** treats an agent *program* as the scheduling unit, tracks
    accumulated service per program, and preempts to avoid head-of-line blocking
    between programs.

(ii) **What you actually gain by exposing the Step DAG — three separable
benefits, with honest magnitudes for one user.**
  1. **Program-level fairness / anti-head-of-line-blocking (Autellix's 4-15x).**
     Requires many concurrent programs contending. With one user running maybe
     2-10 concurrent programs, expect a *small* gain. **Mostly does not apply.**
  2. **Cross-stage overlap (Teola's up to 2.09x).** You get this **free and by
     construction**, because Prefect already models OCR preprocessing,
     embedding, generation and DB writes as separate tasks with declared
     dependencies. Do not build anything; just make sure your tasks are
     fine-grained enough that the non-GPU work can overlap the GPU work, and that
     you are not serialising a whole document's pipeline before starting the next.
  3. **Data-flow-aware caching and dependency-aware ordering (Parrot's
     order-of-magnitude, in its best cases).** Partly free: a chained step's
     prompt is a prefix-extension of the previous step, so automatic prefix
     caching already elides the re-prefill **if** the entry survives. The part
     you must build is *not thrashing the cache* — see 2.4b and the lane
     separation below.

(iii) **Can Prefect + LiteLLM + vLLM do any of it? Honest answer: partly, and
none of it through the serving layer.**
  - **vLLM** has no program abstraction; its scheduler sees requests.
  - **LiteLLM** is a routing/budget/observability proxy. It forwards requests and
    can carry metadata, but it does not reason about a DAG and will not reorder
    on one. Do not expect scheduling intelligence from it; expect per-key budgets,
    spend tracking and a uniform API, which is what you chose it for.
  - **Prefect** holds the DAG and is where all the structural knowledge lives.
  So the achievable design is: **push the program-aware decisions up into Prefect
  and keep the serving layer dumb but shallow.** Concretely, four moves, all
  cheap:
    a. **Shallow server queue + deep orchestrator queue** (executive finding 1).
       Without this, nothing else in this list works.
    b. **Two lanes, two engines.** Interactive on the standalone L0 card
       (chunked prefill, speculation on, priority high); batch on the NVLinked
       pair. This buys cache isolation — the thing that makes chained-step prefix
       reuse actually survive — far more cheaply than any scheduler change.
    c. **Cache-aware dispatch order** (2.4b): sort by template, then by predicted
       difficulty rank (2.10).
    d. **Critical-path awareness** (2.18b): the DAG tells you which steps are on
       the critical path; run off-path steps on the spare card or at lower
       priority.
  - **What you genuinely cannot get:** Autellix-style preemption based on
    accumulated program service, and Parrot-style KV hand-off that avoids
    re-sending the transcript. Both would require patching vLLM's scheduler.
    **Recommendation: do not.** The gains are many-tenant gains; you are one
    tenant.

(iv) **Where the analogy breaks.** Tempting mapping: "exposing the Step DAG to
vLLM is like pushing a predicate down into the storage engine". It is not — a
DBMS optimiser and executor share a cost model and a schema, whereas vLLM has no
notion of your objective (cost/speed/accuracy/creativity) and could not act on
it. **The right architectural conclusion is the opposite of the brief's framing:
do not push your DAG down into the serving layer; pull the scheduling decision up
into the orchestrator and keep the serving layer's queue shallow enough that your
decision is the one that takes effect.** That inversion is, I think, the single
most useful sentence in this document.

(v) **Confidence.** HIGH — all three papers located with numbers, and the
"one-tenant" discount is structural.

(vi) **Prior art, located.**
  - Lin, Han, Zhang, Yang, Yang, Chen, Qiu, *Parrot: Efficient Serving of
    LLM-based Applications with Semantic Variable*, arXiv:2405.19888, 2024
    (OSDI 2024) — up to an order-of-magnitude end-to-end improvement.
  - Tan, Jiang, Yang, Xu, *Teola: Towards End-to-End Optimization of LLM-based
    Applications*, arXiv:2407.00326, 2024 — up to 2.09x speedup. (The brief calls
    it "Teola/Ayo"; the arXiv title is Teola. If "Ayo" is a later rename, I could
    not confirm it — treat the Ayo name as UNVERIFIED.)
  - Luo, Shi, Cai, Zhang, Wong, Wang, Wang, Huang, Chen, Gonzalez, Stoica,
    *Autellix: An Efficient Serving Engine for LLM Agents as General Programs*,
    arXiv:2502.13965, 2025 — 4-15x program throughput at equal latency vs vLLM.

(vii) **Actionability.** Scheduler (M2) for a-d; Planner/Step-DAG schema (M1)
must carry the fields these decisions need — template id, predicted difficulty
rank, lane, critical-path flag. Add those four fields to TaskSpec **now**, at M0,
because retrofitting them into a schema that 1,000 documents have already flowed
through is the expensive version.

---

## 3. What I was told to test and did NOT find

Web search was unavailable for this entire session (quota exhausted before my
first query), so everything below failed for lack of search, not because it does
not exist. Do not read these as negative results.

1. **Orca (Yu et al., OSDI 2022)** — not on arXiv as far as I know; not located.
2. **PagedAttention (Kwon et al., SOSP 2023)** — not located this session.
3. **SGLang / RadixAttention (Zheng et al. 2024)** — not located.
4. **Prompt Cache (Gim et al., MLSys 2024)** — not located.
5. **LMCache** — not located; current vLLM integration status unknown.
6. **Splitwise (Patel et al., ISCA 2024)** — not located.
7. **FastServe (Wu et al. 2023)** — not located.
8. ~~Llumnix~~ — **located on the final retry** (arXiv:2406.03243). See 2.11.
9. ~~Vidur~~ — **located on the final retry** (arXiv:2405.05465). See 2.12.
10. **Zeus and Perseus (Chung et al.)** — not located. DynamoLLM *was* located on
    the final retry (arXiv:2408.00741). An earlier attempt returned only
    astrophysics papers about the Perseus galaxy cluster, which is a good
    reminder that a codename search needs a disambiguating term.
11. **Leviathan et al. 2023, Chen et al. 2023, Medusa** — not located.
12. **S-LoRA, Punica, AWQ, GPTQ, Megatron-LM** — not located.
13. **Current vLLM/SGLang 2026 feature status** — the vLLM compatibility-matrix
    docs URL 404'd. **Everything I say about vLLM defaults (V1 engine, prefix
    caching on by default, chunked prefill on by default, priority scheduling
    policy, sleep mode, n-gram speculation) is from knowledge to May 2026 and
    must be verified against the installed version.** This is the largest single
    gap in this document, and it is cheap to close locally:
    `vllm --version`, `vllm serve --help | grep -E 'prefix|chunked|priority|speculative|sleep'`.
14. **A citable 3090 inference throughput-vs-power-cap benchmark** — not found.
    Measure it yourself at the M3 pilot.
15. **Realistic 3090-class speculative decoding speedups** — no located source;
    my 1.5-2.5x is an estimate.
16. **"Ayo"** as a name for Teola — unconfirmed.

---

## 4. Open questions

1. **Two engines or one?** Lane separation (2.19 iii b) buys cache isolation and
   simple priority, at the cost of splitting KV capacity. With chunked prefill,
   one engine with priority scheduling might be enough. Decide empirically at the
   M3 pilot; it is one A/B run.
2. **Does the OCR prompt actually share a long prefix?** If page images are sent
   as base64 in a multimodal prompt, the invariant text prefix may be short and
   prefix caching may buy little. Measure the hit rate before designing around it.
3. **What is the real cold-load time on your NVMe?** Three numbers gate the whole
   Scheduler design (2.16). Measure at M0.
4. **Is the standalone card the right home for the interactive lane?** It is the
   smaller resource but the latency-sensitive lane; the alternative (interactive
   on TP=2, batch on the single card) trades interactive latency for batch
   throughput. Depends on whether the interactive model fits in 24GB.
5. **Does the Budget Governor price electricity?** If not, local is systematically
   under-costed and every routing comparison with C1/C2 is biased. Needs a
   decision, not research.
6. **Accuracy-per-plan is the missing primitive.** A DB optimiser chooses among
   result-equivalent plans; yours does not. Where does the accuracy estimate live
   — Capability Matrix row, or a separate calibration table the Verifier Library
   writes to? This is an architecture decision for M0/M1 and it is more important
   than any technique in §2.

---

## 5. Search log

| # | Tool | Query / URL | Outcome |
|---|---|---|---|
| 1 | WebSearch | Autellix serving engine LLM agent programs Luo 2025 arxiv | **Refused — session WebSearch quota (200/200) already exhausted** |
| 2 | WebSearch | "Efficient LLM Scheduling by Learning to Rank" Fu 2024 | Refused, same reason |
| 3 | WebSearch | Teola Ayo end-to-end LLM application serving dataflow Tan 2024 | Refused, same reason |
| 4 | WebSearch | LMCache CacheBlend KV cache reuse non-prefix RAG 2024 EuroSys | Refused, same reason |
| 5 | WebSearch | vLLM 2026 priority scheduling / sleep mode / prefix caching / EAGLE-3 status | Refused, same reason |
| 6 | WebFetch | arXiv API: ti:Autellix OR "Efficient LLM Scheduling by Learning to Rank" OR Teola | **Success — 3 papers confirmed with authors, ids, numbers** |
| 7 | WebFetch | arXiv API: ti:CacheBlend OR ti:Parrot AND "semantic variable" | **Success — 2 papers confirmed** |
| 8 | WebFetch | arXiv API: ti:DynamoLLM OR Vidur OR Llumnix OR Perseus AND energy | Failed usefully — returned 10 astrophysics papers about the Perseus cluster; the `OR` chain matched only "Perseus" |
| 9 | WebFetch | arXiv API: ti:EAGLE-3 OR Sarathi-Serve OR Mooncake OR DistServe | **Success — 4 papers confirmed with numbers** |
| 10 | WebFetch | arXiv API: ti:DynamoLLM OR Llumnix OR Vidur OR FastServe | Failed — HTTP 429 rate limit from arXiv |
| 11 | WebFetch | https://docs.vllm.ai/en/latest/features/compatibility_matrix.html | Failed — HTTP 404 |
| 12 | WebFetch | arXiv API retry: ti:Llumnix OR Vidur OR DynamoLLM (FastServe dropped to shorten the OR chain) | **Success — 3 papers confirmed with numbers** |

**Method note.** The arXiv Atom API (`export.arxiv.org/api/query`) proved to be
the efficient tool under a call budget: one call confirms 3-5 papers with full
author lists and abstract numbers, versus one paper per WebSearch. Two lessons
for the next sweep: (a) do not mix a distinctive title with a common word in an
`OR` chain — "Perseus" poisoned call 8; (b) arXiv rate-limits aggressively, so
space the calls.

---

## 6. Citation table

`Located` = I confirmed it in this session via the arXiv API. `No` = reported
from memory; a verifier must check authors, year, venue and numbers.

| id | authors | year | title | venue | url | located |
|---|---|---|---|---|---|---|
| AUTELLIX | Luo, Shi, Cai, Zhang, Wong, Wang, Wang, Huang, Chen, Gonzalez, Stoica | 2025 | Autellix: An Efficient Serving Engine for LLM Agents as General Programs | arXiv preprint | https://arxiv.org/abs/2502.13965 | **yes** |
| LTR-SCHED | Fu, Zhu, Su, Qiao, Stoica, Zhang | 2024 | Efficient LLM Scheduling by Learning to Rank | arXiv preprint (NeurIPS 2024, UNVERIFIED venue) | https://arxiv.org/abs/2408.15792 | **yes** |
| TEOLA | Tan, Jiang, Yang, Xu | 2024 | Teola: Towards End-to-End Optimization of LLM-based Applications | arXiv preprint | https://arxiv.org/abs/2407.00326 | **yes** |
| PARROT | Lin, Han, Zhang, Yang, Yang, Chen, Qiu | 2024 | Parrot: Efficient Serving of LLM-based Applications with Semantic Variable | arXiv preprint (OSDI 2024, UNVERIFIED venue) | https://arxiv.org/abs/2405.19888 | **yes** |
| CACHEBLEND | Yao, Li, Liu, Ray, Cheng, Zhang, Du, Lu, Jiang | 2024 | CacheBlend: Fast Large Language Model Serving for RAG with Cached Knowledge Fusion | arXiv preprint (EuroSys 2025, UNVERIFIED venue) | https://arxiv.org/abs/2405.16444 | **yes** |
| SARATHI | Agrawal, Kedia, Panwar, Mohan, Kwatra, Gulavani, Tumanov, Ramjee | 2024 | Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve | arXiv preprint (OSDI 2024, UNVERIFIED venue) | https://arxiv.org/abs/2403.02310 | **yes** |
| MOONCAKE | Qin, Li, He, Zhang, Wu, Zheng, Xu | 2024 | Mooncake: A KVCache-centric Disaggregated Architecture for LLM Serving | arXiv preprint | https://arxiv.org/abs/2407.00079 | **yes** |
| EAGLE3 | Li, Wei, Zhang, Zhang | 2025 | EAGLE-3: Scaling up Inference Acceleration of Large Language Models via Training-Time Test | arXiv preprint | https://arxiv.org/abs/2503.01840 | **yes** |
| DISTSERVE | Zhong, Liu, Chen, Hu, Zhu, Liu, Jin, Zhang | 2024 | DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving | arXiv preprint (OSDI 2024, UNVERIFIED venue) | https://arxiv.org/abs/2401.09670 | **yes** |
| ORCA | Yu, Jeong, Kim, Kim, Chun (UNVERIFIED) | 2022 | Orca: A Distributed Serving System for Transformer-Based Generative Models | OSDI 2022 | n/a | no |
| PAGEDATTN | Kwon, Li, Zhuang, Sheng, Zheng, Yu, Gonzalez, Zhang, Stoica (UNVERIFIED) | 2023 | Efficient Memory Management for Large Language Model Serving with PagedAttention | SOSP 2023 | https://arxiv.org/abs/2309.06180 (UNVERIFIED) | no |
| SGLANG | Zheng et al. (UNVERIFIED) | 2024 | SGLang: Efficient Execution of Structured Language Model Programs | NeurIPS 2024 (UNVERIFIED) | https://arxiv.org/abs/2312.07104 (UNVERIFIED) | no |
| PROMPTCACHE | Gim et al. (UNVERIFIED) | 2024 | Prompt Cache: Modular Attention Reuse for Low-Latency Inference | MLSys 2024 (UNVERIFIED) | n/a | no |
| LMCACHE | LMCache Labs | 2024- | LMCache (KV cache offload/reuse layer) | open-source project | https://github.com/LMCache/LMCache (UNVERIFIED) | no |
| SPLITWISE | Patel et al. (UNVERIFIED) | 2024 | Splitwise: Efficient Generative LLM Inference Using Phase Splitting | ISCA 2024 (UNVERIFIED) | n/a | no |
| FASTSERVE | Wu et al. (UNVERIFIED) | 2023 | Fast Distributed Inference Serving for Large Language Models | arXiv preprint | https://arxiv.org/abs/2305.05920 (UNVERIFIED) | no |
| LLUMNIX | Sun, Huang, Zhao, Xiao, Zhang, Li, Lin | 2024 | Llumnix: Dynamic Scheduling for Large Language Model Serving | arXiv preprint (OSDI 2024, UNVERIFIED venue) | https://arxiv.org/abs/2406.03243 | **yes** |
| VIDUR | Agrawal, Kedia, Mohan, Panwar, Kwatra, Gulavani, Ramjee, Tumanov | 2024 | Vidur: A Large-Scale Simulation Framework For LLM Inference | arXiv preprint (MLSys 2024, UNVERIFIED venue) | https://arxiv.org/abs/2405.05465 | **yes** |
| SPECDEC | Leviathan, Kalman, Matias (UNVERIFIED) | 2023 | Fast Inference from Transformers via Speculative Decoding | ICML 2023 (UNVERIFIED) | n/a | no |
| SPECSAMP | Chen et al. (UNVERIFIED) | 2023 | Accelerating Large Language Model Decoding with Speculative Sampling | arXiv preprint | n/a | no |
| MEDUSA | Cai et al. (UNVERIFIED) | 2024 | Medusa: Simple LLM Inference Acceleration Framework with Multiple Decoding Heads | ICML 2024 (UNVERIFIED) | n/a | no |
| SLORA | Sheng et al. (UNVERIFIED) | 2024 | S-LoRA: Serving Thousands of Concurrent LoRA Adapters | MLSys 2024 (UNVERIFIED) | n/a | no |
| PUNICA | Chen et al. (UNVERIFIED) | 2024 | Punica: Multi-Tenant LoRA Serving | MLSys 2024 (UNVERIFIED) | n/a | no |
| AWQ | Lin et al. (UNVERIFIED) | 2024 | AWQ: Activation-aware Weight Quantization for LLM Compression and Acceleration | MLSys 2024 (UNVERIFIED) | n/a | no |
| GPTQ | Frantar, Ashkboos, Hoefler, Alistarh (UNVERIFIED) | 2023 | GPTQ: Accurate Post-Training Quantization for Generative Pre-trained Transformers | ICLR 2023 (UNVERIFIED) | n/a | no |
| DYNAMOLLM | Stojkovic, Zhang, Goiri, Torrellas, Choukse | 2024 | DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency | arXiv preprint (HPCA 2025, UNVERIFIED venue) | https://arxiv.org/abs/2408.00741 | **yes** |
| ZEUS | Chung, You, Fu, Oh, Chowdhury (UNVERIFIED) | 2023 | Zeus: Understanding and Optimizing GPU Energy Consumption of DNN Training | NSDI 2023 (UNVERIFIED) | n/a | no |
| PERSEUS | Chung et al. (UNVERIFIED) | 2024 | Perseus: Reducing Energy Bloat in Large Model Training | SOSP 2024 (UNVERIFIED) | n/a | no |
| MEGATRON | Shoeybi, Patwary, Puri, LeGresley, Casper, Catanzaro (UNVERIFIED) | 2019 | Megatron-LM: Training Multi-Billion Parameter Language Models Using Model Parallelism | arXiv preprint | n/a | no |
