# Local-First Orchestrator Plan

**Status:** Draft v0.2, 11 September 2026 (v0.1 of 10 September plus the amendments in section 0)
**Working title:** Local-First Orchestrator (rename freely)
**Target platform:** Updated Build 1 (Section 5)
**Companion file:** `HANDOVER.md` at the project root

## 0. Amendments, 11 September 2026

Decisions taken with the owner on 11 September 2026 that change what follows. Where the older text conflicts, this section wins.

1. **OCR is an example workload, not a design objective.** The system is a general task optimiser; bulk OCR is the first template used to exercise it. Read every "OCR" below as "the first high-volume task type with a cheap deterministic verifier".
2. **Frontier tier at first is Claude Code on the subscription (C2), not the Claude API (C1).** C1 stays in the design as a dormant tier: the Budget Governor, Data Class Gate and LiteLLM keys are built for it, but no API key is configured until the system is developed and tested. Costs of C2 runs are **simulated at API list prices** from token counts (as `claude-usage` already does) and governed by the M0 caps: GBP 5 per task, 20 per day, 200 per month. Message Batches and prompt caching mechanics apply only once C1 is switched on. This closes Session 1 decision 2 (billing route: subscription CLI first) and decision 6 (caps, simulated).
3. **Portability is a requirement (new NFR-08).** Tiers L0, L1, L2, C1, C2 are capability classes. A **hardware profile** file, discovered or written at install time, binds each tier to an engine and GPUs on the machine at hand. Development happens now on this Ubuntu host (RTX 2060, 6 GB VRAM, 62 GB RAM, 16 cores) under profile `dev-rtx2060`; Build 1 is profile `build1-3x3090`. Nothing in code may assume three GPUs, NVLink, or any GPU at all; a profile with no local GPU must still run with C2 only. This closes Session 1 decision 3.
4. **Project name and repository.** Folder and repo are `dev-local-first-orchestrator` (renamed `prod-local-first-orchestrator` on 13 September 2026, then `prodactive-infra-local-first-orchestrator` on 14 September 2026), hosted on a local Forgejo instance once one exists (none is deployed yet; the repo starts as a local git repository). Closes Session 1 decision 9. *Amended 13 September 2026: Forgejo was deployed on 11 September and removed on 13 September at the owner's request; the repository is local only (`HANDOVER.md`, `docs/TOOLS.md` A.18).*
5. **sovereign-agent stays a separate repository.** It is a coding agent with its own guardrail postures; the orchestrator may drive it later as another execution-plane agent alongside the Claude Code Adapter. Closes Session 1 decision 8.
6. **Orchestration engine: Prefect**, confirmed as the working choice; the one-hour spike (approval pause, concurrency limits, resume after reboot) is the first M0 task. Temporal remains the fallback. Closes Session 1 decision 1 provisionally.
7. **The Task Optimiser design** in `AI-Task-Optimisation-Build-Plan.md` (same folder) extends sections 6 to 8 and 12 of this plan; its open decisions 1 to 8 were closed on 11 September 2026 by recommendation, recorded in `HANDOVER.md`.
8. **Status, 12 September 2026.** M0 and M1 are closed. Of M2, the items achievable on one GPU are built and verified: bulk jobs with per-item checkpoints and resume (BR-07), day and night modes for the batch lane (section 8, on a single card by lane limits rather than pre-emption), an ETA from bootstrapped item durations. The Message Batches client stays a stub while C1 is dormant, and model grouping (section 8) waits for Build 1. The CUSUM breaker and the verifier tables (research document 2.5 and 2.6) are built. The chat tag mapping works through the HTTP API; the Open WebUI plugin moves to M5 with the web page.
9. **M3 first workload, 12 September 2026.** The owner chose the six saved-newsletter folders (1,717 HTML e-mails, `cloud_allowed`) over OCR; `newsletter-extract` is the no-model tool (L-1) and `newsletter_summary` the task type (L0, JSON structure verified, escalation to C2). The sequential acceptance audit (section 9, "audit") is `lfo audit JOB_ID` with Wilson bounds on raw counts and no prior. Vision (handwriting from a public dataset) and voice (`audiobook-from-ebook` on a free e-book) follow as the second and third bulk templates, each subject to the owner naming the dataset and licence first.
10. **The split measured, 12 September 2026 (afternoon).** The owner asked whether the local/cloud split and the optimisations make a significant difference. Answered by a paired experiment on the same twenty e-mails (four arms: local v0, local v1, orchestrated v1, cloud-only) with strict ratings against the brief and an exact McNemar test, then by a handwriting workload through the no-model tier (the owner's own OCR tool, GPU-exclusive, engine paused around it) against Claude Code on the same twenty lines with the character error rate as the truth. The report is `docs/reports/2026-09-12-local-cloud-split.md`; the owner named the datasets by leaving the choice to Claude (IAM-line test split via Hugging Face, Project Gutenberg e-books).
13. **Milestone numbering and status, 13 September 2026 (the owner asked to finish M3, M4 and M5).** From here the milestone names follow item 12, not section 12: M3 is the first real workload with audit (the original M3 OCR pilot and M4 full run, with newsletters in place of OCR), M4 is the Context Manager (the original M5), M5 is the web page and chat plug-ins (section 17 of the definition). Status against acceptance:
    - **M3:** golden-set metrics and audit per arm recorded in the report; throughput and an ETA are produced by every bulk job; the full run of all 1,716 e-mails through the per-source decomposition on the local model is recorded in `HANDOVER.md` with its audit; the voice workload runs as a tool with a length check.
    - **M4:** built and installed in Open WebUI. Handover recall 5/5 on 10 of 11 handovers (one 4/5) and seeds of at most 201 tokens meet the acceptance; boundary detection does not (5 of 11 at 0.77 unwanted prompts per 20 turns, 9 of 11 at 2.1), measured on the owner's past Claude Code sessions chained at known boundaries. Accepted as built with that miss recorded; the remedy is a stronger embedding model (Build 1) and calibration on labelled Open WebUI chats.
    - **M5:** web page, approvals, audit rating, corrections, reminders, settings from the registry, topics, `#task` tags in the chat, and the OpenAI-compatible endpoint that routes other apps through the planner: built, tested and verified live.
14. **Remaining features built, 13 September 2026 (the owner asked to build everything left; additions mid-session).** Built: the Build 1 scheduling pieces (section 8 items 2, 4, 5: cloud leases, model grouping, night copies of small models), the API tier with both providers, effort as a plan dimension for every cloud model (levels verified per model on the vendors' pages), each provider reachable by API or subscription CLI (`claude -p`, `codex exec`) with a route setting, ultracode for critical work of opted-in task types, the Evaluation Suite jobs (bake-off, golden refresh, GEPA, Optuna; section 9 items 5 and 6) with golden sets for three task types, a per-job configuration snapshot (after a live edit crashed the full run), and the release tooling with the rookie test. The OpenAI routes, ultracode and multi-GPU behaviour are tested with stand-ins only. Version 1 is complete in software; what remains needs an API key, a ChatGPT subscription, the Build 1 machine, or the owner's ratings.
12. **Roadmap to completion (written 12 September 2026, evening; the owner asked).** What "complete" means for v1: a person can point the system at a folder of work, it runs the parts where they belong, spends within the caps, hands a person the doubtful items, learns from the audit, and the whole thing deploys on another machine from the documents. Sessions are half-days of this kind of work.
    - **M3 remainder (1 session):** done the same evening: the cloud arms, the handwriting split (tool part, cloud ladder correcting the draft) and the cloud model ladder. Also done that night: audit verdicts into the Statistics Store as the planner's quality prior; host runs take the GPU lease and send their cloud parts through the container. Left: decompositions per newsletter source (their section markers differ); voice workload on the four e-books as a batch tool.
    - **M4 chat context management (2 sessions, BR-11):** the Context Manager (handover files per topic, retrieval of what was established, the "reminder" of open questions) so the chat entry point stops paying for scrollback; measured on token use per turn.
    - **M5 the web page (2 to 3 sessions):** settings from the registry with the control hints, the approval queue, the audit rating screen (the owner rates a sample by clicking), reminders, the chat plugin for tags; the Open WebUI plugin that forwards tagged messages.
    - **M6 learning (2 sessions):** cost and latency learning by regression with prediction intervals over the trace store, benchmarked against the current medians; the tool advisor that spots repeated work fit for a tool; replay of past traces against a new plan table before it goes live.
    - **The API tier (1 session):** switch C1 on for judging samples and drafting decompositions at a few thousand tokens a call instead of Claude Code's tens of thousands; Message Batches for overnight bulk.
    - **Build 1 port (1 to 2 sessions, when the 3×3090 exists):** the profile, real GPU leases, model grouping, the strong local tier (L1) that should take most of what today escalates.
    - **Release (1 session):** the sanitised, licensed copy for the public repository; the rookie test on a clean machine from the documents alone.
    Roughly ten to twelve sessions of this size to v1 complete; the order above is the recommended one because each step makes the next one measurable.
11. **BR-02 first version, 12 September 2026 (evening).** Decomposition is configuration per task type (`config/decompositions.yaml`): code parts on the no-model tier and model parts through the cascade, with `cloud: never` to pin a part local. The owner's question "should the frontier model decide the split?" was answered: not per item (a frontier call costs as much as the work), yes once per workload at design time (`decompose-propose`) and as an occasional judge through the API tier when it is switched on. The daily cap was set to 25 from the ledger (heaviest day 19; the monthly cap implies about 9 a day).

## 1. Purpose and Scope

One system takes every task, breaks it into steps, sends each step to the cheapest resource that can do it well, and schedules and batches the work so the local GPUs stay busy. Claude Code and the Claude API are used only where local capability is not enough. The same system manages chat context so long conversations split cleanly by topic.

**In scope (v1):**
- Task intake from chat and API.
- Planning, routing, scheduling and batching.
- Local inference, plus escalation to Claude Code and the Claude API.
- Verification and assembly of results.
- Budget and data-sovereignty controls.
- Chat drift detection with topic handovers.
- Dashboards.

**Out of scope (v1):** multi-user access, public exposure, model fine-tuning pipelines, mobile clients.

## 2. Outcomes and KPIs

| KPI | Initial Target | Measured By |
|---|---|---|
| Local share of steps (by count) | 80% or more per month | Router decision log |
| GPU utilisation while work is queued | 60% or more, daily average | GPU metrics exporter, Grafana |
| Cloud spend | Within monthly cap | Budget Governor, LiteLLM, Langfuse |
| Batch ETA accuracy (after pilot) | Within 20% | Scheduler |
| Escalations with a logged reason | 100% | Router decision log |
| Topic split detection | 80% or more of boundaries, at most 1 unwanted prompt per 20 turns | Context Manager evaluation |

Targets are starting values and get revised once real measurements exist.

## 3. Business Requirements

### BR-01 Single Entry Point
- **Requirement:** Tasks can be submitted from chat (Open WebUI) or from an API/CLI. Each becomes a TaskSpec recording type, inputs, acceptance criteria, data class, priority, deadline and budget.
- **Acceptance:** A chat request and an API call both create TaskSpecs that appear in the same task list.

### BR-02 Decomposition and Assembly
- **Requirement:** The Planner turns each TaskSpec into a Plan: a graph of Steps. Each Step declares the capability it needs, its inputs, its outputs and its verifier. Every Plan ends with an Assembly step that merges outputs into one deliverable plus a handover file.
- **Acceptance:** A codebase audit and an OCR job each produce a Plan from a template, and each finishes with one assembled deliverable.

### BR-03 Local-First Routing
- **Requirement:** The Router assigns each Step the lowest capable tier, using the Capability Matrix and the routing rules (Section 7), and logs the reason for every decision.
- **Acceptance:** 100% of routing decisions are logged with a reason, and a manual "keep it local" override is honoured.

### BR-04 Verified Escalation
- **Requirement:** A Step moves up one tier when its verifier fails twice locally (configurable), when the Capability Matrix requires it, or when you ask. A refusal from Fable 5.1 falls back to Opus 5.
- **Acceptance:** A deliberately failed verifier triggers escalation with a logged reason, and a simulated refusal falls back to Opus 5.

### BR-05 GPU Scheduling
- **Requirement:** GPU work runs under leases (NVLink pair, GPU 2, all GPUs) with priorities P0–P3.
  - Day and night modes change how GPUs are shared.
  - Batch work can be pre-empted at its next checkpoint.
  - Steps needing the same model are grouped, so models aren't loaded and unloaded repeatedly.
- **Acceptance:** An interactive request pre-empts a batch job within one checkpoint interval, no GPU is ever over-committed, and model loads per night are logged.

### BR-06 Queuing and Batching
- **Requirement:**
  - **Local:** vLLM batches concurrent requests, and small models run as one copy per GPU.
  - **Cloud API:** work that can wait goes through the Claude Message Batches API.
  - **Claude Code:** related audits are grouped into one workflow run.
- **Acceptance:** An OCR audit sample is submitted as a single batch, and the cost report shows batch pricing.

### BR-07 Long-Running Jobs
- **Requirement:** Bulk jobs are split into per-item Steps that are safe to rerun. Results are cached by input hash and pipeline version, and jobs resume after a crash or reboot.
- **Acceptance:** A job killed mid-run resumes without redoing completed items.

### BR-08 Verification Everywhere
- **Requirement:** Every Step has a verifier. Bulk jobs use acceptance sampling to put a statistical bound on error rates.
- **Acceptance:** No Step completes without a verifier result, and every audit report states its sample size and error bound.

### BR-09 Budget Control
- **Requirement:**
  - Cloud spend caps apply per task, per day and per month.
  - Each cloud run gets a cost estimate before it starts.
  - Runs above a threshold pause for your approval.
  - Spend is attributed to each task.
- **Acceptance:** A task over its cap pauses for approval, and a monthly report shows spend per task.

### BR-10 Data Sovereignty
- **Requirement:** Every task carries a data class: local-only, cloud-allowed, or cloud-after-approval. The class is enforced at the Router, the LiteLLM gateway and the Claude Code Adapter.
- **Acceptance:** A local-only task cannot reach any Anthropic endpoint even if misrouted, because the gateway refuses it.

### BR-11 Chat Context Management
- **Requirement:**
  - Detect topic drift in chat and ask you to confirm with Pin, Not yet or Aside.
  - On Pin, split the finished topic into its own chat in the background and write a handover file for it.
  - Maintain an index that links topics and records how each led to the next.
  - Start each new chat from a seed of under 1,000 tokens.
  - Only suggest a split once the finished topic passes a size floor (about 8,000 tokens to start).
- **Acceptance:** Detection meets its KPI on your labelled chats, and a fresh chat given only a handover answers 5 recall questions correctly.

### BR-12 Design–Build–Verify–Run–Audit (DBVR) Template
- **Requirement:** A reusable template for bulk work: frontier design, local build, frontier verification, local run, sampled audit (Section 9).
- **Acceptance:** The OCR job runs end to end through the template.

### BR-13 Observability
- **Requirement:** Dashboards show the queue, GPU utilisation, VRAM, temperature and power, cloud spend and local share. Every model call is traced and linked to its task ID.
- **Acceptance:** One Grafana dashboard plus Langfuse traces, all filterable by task ID.

### BR-14 Operability and Documentation
- **Requirement:**
  - Everything can be operated from existing interfaces (Open WebUI, Prefect UI, Grafana) plus short runbooks.
  - The repo keeps README.md current with every change. (An identical README.txt twin was required until 11 September 2026; the drive standards now ban it, and the root standard wins.)
  - Any custom web interface ships the full favicon set.
- **Acceptance:** From a cold reboot, the stack can be brought back up using the runbook alone.

## 4. Non-Functional Requirements

1. **NFR-01 Platform:** updated Build 1, Ubuntu LTS, Docker.
2. **NFR-02 Reproducible deployment:** Docker Compose, configuration in git, secrets in an `.env` file excluded from git.
3. **NFR-03 Code standards:** error handling, edge cases, docstrings and tests throughout. Prototypes are labelled PROTOTYPE, and "it runs" never counts as done.
4. **NFR-04 Resilience:** survives reboot, Steps are safe to rerun, and the system degrades gracefully if a GPU fails.
5. **NFR-05 Security:** agent code runs in sandboxes (containers plus git worktrees), nothing destructive happens without approval, and actions are recorded in an audit log.
6. **NFR-06 Power and thermals:** respect the 280W GPU caps and back off on thermal alarms. An off-peak electricity window is optional.
7. **NFR-07 Build versus buy:** use open-source components wherever they exist; custom code covers orchestration logic only.
8. **NFR-08 Portability (added 11 September 2026):** all hardware assumptions live in a hardware profile file; the same code base runs on a machine with one small GPU, three GPUs, or none; tiers are capability classes bound by the profile; an install on a new machine needs only a profile and `.env`.

## 5. Hardware Allocation (Updated Build 1)

| Component | Specification |
|---|---|
| CPU | AMD Threadripper PRO 7960WX, 24 cores |
| Motherboard | ASRock WRX90 WS EVO, 8 memory slots, IPMI remote management |
| GPUs | 3× RTX 3090 Founders Edition (refurbished), 72GB VRAM total, capped at 280W each |
| NVLink | One 3-slot bridge joining GPU 0 and GPU 1 (the NVLink pair); GPU 2 standalone |
| RAM | 1×64GB DDR5 ECC RDIMM now (single channel). Next 2×64GB = 128GB (dual channel), up to 8×64GB = 512GB |
| PSU | 2,200W class |
| Storage | 1TB NVMe (hot tier), 22TB HDD (cold tier), bays for up to three 3.5" HDDs |

### Tiers

| Tier | Resource | Role | Candidate Models and Tools |
|---|---|---|---|
| L0 Fast Local | GPU 2 (24GB) | Routing classification, drift detection, embeddings, quick tasks | Small instruct model (chosen in M1), BGE-M3 |
| L1 Strong Local | NVLink pair (48GB) | Code building, long-context work, OCR batches | 27B-class dense model, tensor-parallel across the pair (e.g. Qwen3.8-27B); OCR models |
| L2 Heavy Local | NVLink pair plus 128GB+ RAM (future) | Overnight batch reasoning | Qwen3.8-Flash-Next (needs about 110GB system RAM) |
| C1 Frontier API | Claude API | Non-agentic frontier work: reference transcriptions, sampled audits, bulk checks | Opus 5, Sonnet 5, Haiku 4.5, Fable 5.1; Message Batches when latency allows |
| C2 Frontier Agent | Claude Code | Design, codebase audits, verification of local builds | Fable 5.1 or Opus 5; ultracode for design and audit |

### Operating Modes

- **Day (default 07:00–23:00, configurable):** GPU 2 runs L0 services. The NVLink pair serves interactive L1 work, and runs batch work when idle, which can be pre-empted.
- **Night:** the NVLink pair and GPU 2 go to the batch queue; the L0 router stays up with a minimal footprint.
- **Degraded:** if a GPU fails, work planned for the pair is re-planned for a single card, or sent to C1/C2 with approval.

### CPU, RAM and Storage Notes

- **CPU:** the 24 cores handle document preprocessing, sandboxes and builds.
- **RAM:** single-channel 64GB slows memory-heavy CPU work, so that work is scheduled off-peak. L2 isn't available until RAM reaches at least 128GB. At 2×64GB (dual channel), L2 will run well under the published 2× 3090 reference speeds (my estimate).
- **Storage:** the NVMe holds models in use and active job data. The HDD holds the model library, document corpora, finished outputs and package mirrors.

## 6. Architecture

```mermaid
flowchart TB
  subgraph IF["Interfaces"]
    UI["Open WebUI + Context Manager plugins"]
    API["Task API and CLI"]
    APR["Prefect UI approvals"]
  end
  subgraph CP["Control Plane (custom, on Prefect)"]
    INT["Intake: TaskSpec"]
    PLN["Planner and Templates"]
    RTR["Router and Capability Matrix"]
    SCH["Scheduler and GPU Resource Manager"]
    BUD["Budget Governor and Data Class Gate"]
    VER["Verifier Library"]
    ASM["Assembler and Handover Writer"]
  end
  subgraph EP["Execution Plane"]
    GW["LiteLLM Proxy"]
    VLM["vLLM: L0 on GPU 2, L1 on NVLink pair"]
    LCP["llama.cpp MoE offload: L2 (future)"]
    CCA["Claude Code Adapter: C2"]
    CAP["Claude API and Message Batches: C1"]
    SBX["Docker sandboxes and git worktrees"]
  end
  subgraph ST["State and Observability"]
    PG[("PostgreSQL")]
    FS[("NVMe hot and HDD cold")]
    QD[("Qdrant")]
    OBS["Langfuse, Prometheus, Grafana"]
  end
  UI --> INT
  API --> INT
  INT --> PLN
  PLN --> RTR
  RTR --> SCH
  SCH --> BUD
  BUD --> GW
  BUD --> CCA
  GW --> VLM
  GW --> LCP
  GW --> CAP
  SCH --> SBX
  VLM --> VER
  CCA --> VER
  SBX --> VER
  VER -->|"fail"| RTR
  VER -->|"pass"| ASM
  APR --> SCH
  ASM --> FS
  ASM --> QD
  SCH --> PG
  GW --> OBS
```

### Components

| Component | Pre-Built or Build | Role |
|---|---|---|
| Open WebUI | Pre-built | Chat interface; plugin host for the Context Manager |
| Prefect (server and workers) | Pre-built | Flows, retries, schedules, concurrency limits, approval pauses, run UI |
| PostgreSQL | Pre-built | Prefect backend and orchestrator state |
| LiteLLM Proxy | Pre-built | One OpenAI-compatible gateway to local and Anthropic models; per-key model access, spend tracking |
| vLLM | Pre-built | GPU serving: batching, prefix caching, tensor parallelism across the NVLink pair |
| llama.cpp | Pre-built | MoE expert offload to RAM for the future L2 tier |
| Docker and Docker Compose | Pre-built | Services and sandboxes |
| Qdrant | Pre-built | Retrieval over handovers and outputs |
| Langfuse | Pre-built | Model call traces and cost analytics |
| Prometheus and Grafana | Pre-built | Metrics and dashboards |
| GPU metrics exporter | Pre-built | nvidia-smi–based exporter; check whether NVIDIA's DCGM Exporter supports GeForce cards before choosing it |
| Claude Code CLI and Claude Agent SDK | Pre-built | Frontier agent execution (C2) |
| OCR engines | Pre-built | Shortlist for the bake-off in Section 9 |
| Forgejo and Actions runner | Pre-built, optional | Local git hosting and CI. *Removed 13 September 2026: no CI ran on it and it added no redundancy.* |
| llama-swap | Pre-built, evaluate | On-demand model swapping for interactive endpoints |
| Intake and TaskSpec schema | Build | Task definition and validation |
| Planner and templates | Build | QuickTask, CodebaseAudit and DBVR templates |
| Router and Capability Matrix | Build | Tier assignment with a logged reason for each decision |
| Scheduler and GPU Resource Manager | Build | Leases, modes, pre-emption, model grouping |
| Budget Governor and Data Class Gate | Build | Caps, estimates, approvals, sovereignty enforcement |
| Claude Code Adapter | Build | Runs `claude -p` or the Agent SDK in sandboxes; collects reports and cost; handles refusal fallback |
| Verifier Library | Build | Task-type checks and acceptance sampling |
| Assembler and Handover Writer | Build | Merges outputs; writes phase and topic handovers |
| Context Manager plugins | Build | Open WebUI filter (drift detection) and action buttons (Pin, Not yet, Aside) |
| Evaluation Suite | Build | Your task benchmark for calibrating routing |

## 7. Routing Policy v0

The rules apply in order:

1. **Data class gate:** local-only tasks never leave the machine.
2. **User override tags:** `#local`, `#opus` or `#fable`, always within the data class.
3. **Capability Matrix:** sets each task type's minimum tier.
4. **Context size:** if a Step exceeds local context, decompose it before escalating.
5. **Verification-driven escalation:** two failed local attempts move the Step up one tier.
6. **Budget check:** a projected cost above the threshold pauses for approval.
7. **Refusal fallback:** Fable 5.1 falls back to Opus 5; if that also refuses, report back to you.

### Capability Matrix v0

| Task Type | Minimum Tier | Verifier | Escalation |
|---|---|---|---|
| Config files (docker-compose, systemd units) | L0 or L1 | `docker compose config`, start the stack, check container health | C2 after 2 failures |
| Small code change with tests | L1 | Tests and lint pass | C2 |
| Codebase audit, per component | L1 | Component tests, static analysis | C2 for the whole-system pass |
| Codebase audit, whole system | C2 with ultracode | Reproducible findings with tests | Opus 5 fallback |
| System or pipeline design | C2 | Design checklist plus your approval | None |
| Bulk OCR | L1 | Golden-set metrics, acceptance sampling | C1 for low-confidence pages |
| Summaries and handovers | L0 or L1 | Recall questions | C1 if they fail |
| Long multi-source research | C1 or C2 | Citations present and checked | None |

The matrix is recalibrated from Evaluation Suite pass rates (M6).

## 8. Scheduling and Batching Policy v0

1. **Priorities:**
   - P0: interactive.
   - P1: has a deadline.
   - P2: batch.
   - P3: background (evaluations, mirrors).
2. **Leases:** implemented with Prefect global concurrency limits.
   - `gpu-pair`: 1 slot.
   - `gpu-2`: 1 slot.
   - `cloud-c2`: 1–2 slots.
   - `cloud-c1`: a rate limit.
3. **Checkpoints:** batch Steps checkpoint at least every 10 minutes; pre-emption happens only at checkpoints.
4. **Model grouping:** queued Steps needing the same model are grouped, and every model load time is logged so the Scheduler can avoid constant swapping.
5. **Copies of small models:** tiny models such as 0.9B OCR models run one copy per GPU in night mode.
6. **Cloud API batching:**
   - C1 work that can wait goes through Message Batches, which cost 50% of standard prices and mostly finish within an hour.
   - Batches sharing context use the 1-hour prompt cache.
7. **Claude Code batching:**
   - Related audits are grouped into one workflow run.
   - Set `workflowSizeGuideline` to small or medium.
   - Consider `subagentPromptCacheTtl` of 1h for large fan-outs.
8. **Job granularity:** one Prefect flow run per job, with items mapped inside it, rather than thousands of separate flow runs. Large numbers of concurrency-limited runs have congested Prefect workers before.
9. **Thermals:** no new GPU work starts while a temperature threshold is exceeded.

## 9. Design–Build–Verify–Run–Audit Pipeline Template

| Stage | Tier | Output | Gate |
|---|---|---|---|
| 0 Specify | You plus L0 | TaskSpec, acceptance criteria, corpus inventory | Your approval |
| 1 Golden Set | C1 (Batches) plus you | Reference outputs for a stratified sample | Disagreements adjudicated by you |
| 2 Design | C2 with ultracode | DESIGN.md, tickets with tests, evaluation harness spec | Your approval |
| 3 Build | L1, with C2 checkpoint reviews | Code that passes its tests | Stop-loss rules |
| 4 Verify | C2 on Fable 5.1 | Audit report, golden-set metrics | Acceptance criteria met |
| 5 Pilot | L1 | Outputs for 5% of the corpus, measured throughput, ETA | ETA accepted |
| 6 Run | L1 plus GPU 2 | Full outputs with confidence scores | Completes or resumes |
| 7 Audit | C1 (Batches) | Sampled error bound, rework list | Rule-of-three threshold |
| 8 Assemble | L0 or L1 | Deliverable, QA report, handover | None |

**Build stop-loss rules:** a C2 review after every 5 tickets, and after 2 failed tickets in a row. Pause for your approval if the build exceeds its time budget by 50%.

### Worked Example: OCR of 1,000 Documents

1. **Specify.**
   - Set targets such as character error rate at or below 1% on printed text, correct table structure and correct reading order.
   - A CPU script inventories the corpus: page counts, scanned versus born-digital, languages, handwriting, tables.
   - Born-digital pages keep their embedded text and skip OCR, often the biggest saving.
2. **Golden Set.** Pick 50 pages stratified by page type. Build references from two independent frontier transcriptions, and you settle any disagreements between them.
3. **Design (C2).** Claude Code writes the pipeline design, ticket list and evaluation harness.
   - **Bake-off shortlist:** PaddleOCR-VL-1.6, GLM-OCR, MinerU 2.5, DeepSeek-OCR 2, olmOCR-2-7B, and Granite-Docling for tables.
   - **Preprocessing:** render resolution, deskew, rotation.
   - **Scoring and fallback:** a confidence score per page, and a fallback path for low-confidence pages.
   - **Output:** Markdown plus JSON.
   - Public benchmarks are only for building the shortlist; the bake-off uses your own page types.
4. **Build (L1, budget about 10 hours).** The local model implements tickets test-first, under the stop-loss rules.
5. **Verify (C2, Fable 5.1).** Fable audits the code and runs the harness against the golden set, looping until the acceptance criteria are met.
6. **Pilot.** Run 50 documents, measure pages per hour per configuration, and let the Scheduler set night windows. Sub-1B OCR models are fast on a 3090, so the 100-hour budget is probably conservative; the pilot replaces it with a measured figure.
7. **Run.** Each page is processed independently, safe to rerun, and scored for confidence. Low-confidence pages queue for C1.
8. **Audit.** Send 150 random pages plus every low-confidence page through Message Batches.
   - With zero critical errors in 150 pages, the critical-error rate is below 2% at 95% confidence (rule of three: the bound is 3 divided by the sample size).
   - With 300 pages, the bound tightens to 1%.
9. **Assemble.** Per-document outputs, an index, a QA report and a handover.

## 10. Context Manager

### Components

1. **Drift detection filter (Open WebUI filter function, inlet).**
   - Embeds each user turn with a local embedding model.
   - Compares it against the topic's starting point and its recent turns.
   - Signals drift only when it persists for two turns.
2. **Boundary check (L0).** At candidate boundaries only, a small model classifies the turn as same topic, subtopic, new topic or aside, and checks whether the main subject has changed.
3. **Confirmation.** An on-screen notice plus action buttons: Pin, Not yet (snooze this topic), Aside (a tangent that returns). A manual `/pin` command covers misses.
4. **Background split.** On Pin, the conversation continues uninterrupted. The finished segment becomes its own archived chat with a handover, and the live chat restarts from a seed of under 1,000 tokens. How the plugin creates chats must be verified against Open WebUI's API in M5.
5. **Topic index.** `00-Index.md` links topic handovers and records how each topic led to the next. Later chats fetch a sibling handover through Qdrant on demand.

### Handover Template

```markdown
# <Topic Title>

## Scope
## What You Established
## Sources Mentioned
## Open Questions
## Links
- Came from: [[<previous topic>]]
- Led to: [[<next topic>]] via <bridge>
## Resume Prompt
```

### Calibration

Label topic boundaries by hand in 10–20 past chats, then tune the drift thresholds and the size floor (start around 8,000 tokens). The DBVR stage handovers use the same Handover Writer.

## 11. Budget and Sovereignty Controls

1. **Data classes:** local-only, cloud-allowed, cloud-after-approval. Enforced at the Router, at LiteLLM (per-key model access) and in the Claude Code Adapter.
2. **Caps:** per task, per day, per month (values decided in the handover's open decisions).
3. **Estimates:** token estimates before each cloud run; for Claude Code, the workflow size guideline plus historical averages per template.
4. **Approvals:** Prefect pauses the flow until you approve in the UI.
5. **Reporting:** spend by task, tier and model.
6. **Claude Code billing route:** subscription or API key for automated runs is still open; check current terms before M1.

## 12. Roadmap

Only one milestone is active at a time. A milestone closes when its acceptance criteria pass.

### M0 Foundations
- **Closed 11 September 2026** on the development host (RTX 2060). All deliverables exist; acceptance passed for the local half (a Prefect flow to local vLLM through LiteLLM, traced in Langfuse; GPU metrics in Grafana; all services healthy after a full restart). The Claude API half of the acceptance is deferred because tier C1 is dormant by decision (section 0, item 2). Record in `HANDOVER.md`.
- **Deliverables:**
  - A repo with README.md (README.txt twin withdrawn 11 September 2026 per the drive standards).
  - A Docker Compose stack: PostgreSQL, Prefect server and worker, LiteLLM Proxy, Open WebUI, Langfuse, Prometheus, Grafana, GPU exporter and one vLLM service.
  - TaskSpec schema v0 and an `.env` template.
- **Acceptance:** all services come up healthy after a reboot. One Prefect flow sends a prompt to local vLLM and to the Claude API through LiteLLM, both calls appear in Langfuse, and GPU metrics show in Grafana.

### M1 Quick Task Loop
- **Deliverables:** Intake API, Router v0, the verifiers for config files and tests, Claude Code Adapter v0, Budget Governor v0, Data Class Gate, Evaluation Suite v0 (20 tasks), and an L0 model bake-off.
- **Acceptance:**
  - A docker-compose task completes locally and verified in under 5 minutes.
  - A forced failure escalates to C2 with a logged reason and recorded spend.
  - A local-only task is blocked from the cloud at the gateway.

### M2 Scheduler and Batching
- **Deliverables:** GPU Resource Manager, priorities, day and night modes, checkpoint and resume, model grouping, and a Message Batches client.
- **Acceptance:**
  - A batch job resumes after a reboot without redoing completed items.
  - An interactive request pre-empts batch work within one checkpoint interval.
  - A C1 batch is submitted and its results reconciled.

### M3 DBVR Template and OCR Pilot
- **Deliverables:** the DBVR template, the golden set, the design, build and verify loop, and a 50-document pilot.
- **Acceptance:** golden-set metrics meet the target, throughput is measured and an ETA is produced.

### M4 OCR Full Run and Audit
- **Acceptance:** all 1,000 documents are processed, the audit passes its threshold (or rework is completed), and the report and handover are produced.

### M5 Context Manager
- **Acceptance:**
  - At least 80% of hand-labelled boundaries are detected, with at most 1 unwanted prompt per 20 turns.
  - Handover recall scores 5 out of 5.
  - Seeds stay under 1,000 tokens.

### M6 Calibration and Reporting
- **Deliverables:** Capability Matrix updated from measured pass rates; weekly local-share and utilisation report.
- **Acceptance:** KPIs are reported automatically for 4 consecutive weeks.

### M7 Heavy Local Tier (After 128GB RAM or More)
- **Deliverables:** L2 service with llama.cpp MoE offload, and routing recalibration.
- **Acceptance:** L2 passes the Evaluation Suite tasks assigned to it, with measured speeds recorded.

## 13. Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Local build steps drift during long runs | Wasted hours, weak code | Small tickets, tests first, C2 reviews, stop-loss rules |
| Router sends work to the wrong tier | Poor quality or wasted spend | Verifiers decide completion; conservative escalation; calibration from evaluations |
| Frontier cost overrun | Budget | Size guideline, caps, approval pauses, Message Batches for C1 |
| Fable 5.1 refusals | Blocked audits | Opus 5 fallback; flag sensitive task classes up front |
| GPU contention and heat (cards touching) | Throttling, instability | Leases, 280W caps, thermal back-off, batch at night |
| Single-channel RAM (1×64GB) | Slow CPU-heavy steps; no L2 | Off-peak CPU scheduling; RAM price triggers |
| Scope creep | Nothing finishes | One active milestone, existing UIs, acceptance gates |
| Data leaving the machine | Sovereignty breach | Data classes enforced at Router, gateway and adapter; audit log |
| Prefect's pause-for-input feature is experimental | Approvals break on upgrade | Wrap approvals behind your own interface; pin versions |
| Reference transcriptions biased by the frontier model | False confidence in accuracy | Two independent references plus your adjudication |
| Refurbished GPU failure | Lost capacity | Degraded mode; re-plan to fewer GPUs; cloud with approval |

## 14. Open Decisions

Tracked in the handover document, which is the working list for the next session.

## 15. Glossary

- **TaskSpec:** a task definition with type, inputs, acceptance criteria, data class, priority, deadline and budget.
- **Plan / Step:** the graph a TaskSpec is broken into, and each unit of work in it.
- **Tier:** L0 Fast Local, L1 Strong Local, L2 Heavy Local, C1 Frontier API, C2 Frontier Agent.
- **Lease:** exclusive or shared use of a GPU resource for a Step.
- **Capability Matrix:** the table setting each task type's minimum tier, verifier and escalation path.
- **DBVR:** the Design–Build–Verify–Run–Audit pipeline template.
- **Golden Set:** reference outputs for a stratified sample, used to measure accuracy.
- **Rule of three:** with zero errors in n samples, the 95% upper bound on the error rate is 3/n.
- **Handover:** a Markdown summary that lets a new chat or pipeline stage resume without the full history.
- **Data class:** local-only, cloud-allowed or cloud-after-approval.

## 16. References

- Claude Code dynamic workflows and ultracode: https://code.claude.com/docs/en/workflows
- Claude Code model configuration and effort: https://code.claude.com/docs/en/model-config
- Claude Fable 5.1 overview: https://platform.claude.com/docs/en/models/fable-5-1/overview
- Effort levels: https://platform.claude.com/docs/en/build-with-claude/effort
- Message Batches API: https://platform.claude.com/docs/en/build-with-claude/batch-processing
- Server-side compaction: https://platform.claude.com/docs/en/build-with-claude/compaction
- Memory tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool
- Prefect pause and resume: https://docs.prefect.io/v3/develop/pause-resume
- Prefect global concurrency limits: https://docs.prefect.io/latest/how-to-guides/workflows/global-concurrency-limits
- Prefect worker congestion issue: https://github.com/prefecthq/prefect/issues/19403
- Open WebUI functions: https://docs.openwebui.com/features/extensibility/plugin/functions/
- Local MoE reference numbers (2× RTX 3090): https://github.com/noonghunna/club-3090/discussions/1117
- OCR model comparisons: https://blog.roboflow.com/best-open-source-ocr-models/ and https://www.spheron.network/blog/best-open-source-ocr-vlm-self-host-gpu-cloud-2026/
- Context rot research: https://research.trychroma.com/context-rot
