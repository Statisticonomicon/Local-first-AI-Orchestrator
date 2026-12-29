# Local-First Orchestrator: Architecture

*For a reader deciding whether to adopt this. Business case first, technical design after: a non-technical reader can stop at the end of section 7; sections 8 to 11 are for engineers. If you have already decided, open `docs/USER_GUIDE.md`. Every tool named here is explained plainly in `docs/TOOLS.md`.*
*Version 13 September 2026. Status: every feature planned for version 1 is built and running on one development machine. What remains needs an API key, a ChatGPT subscription, the three-GPU machine and your ratings.*

## 1. Why this exists

Modern AI work is expensive in three currencies: money (cloud model fees), time (waiting for slow models or re-doing bad output) and trust (sending private material to someone else's servers). Most people spend all three carelessly, because every request goes to the same big cloud model regardless of whether a small local model would have done the job.

The Local-First Orchestrator is a control layer that sits between the people and programs that have work and the models that can do it. It looks at each piece of work, decides the cheapest way to do it that still meets the goal you set, runs it on your own hardware whenever that is good enough, escalates to a frontier model only when it must, checks the result, and keeps records so the next decision is better than the last. Think of it as a dispatcher and a quality inspector for AI work.

## 2. What it does for you

**What it does today:**
- One place to define a piece of work: what it is, what you care about most (cost, speed, accuracy or factual reliability), how much it may cost, by when, and whether the data may leave the machine (three data classes: local only, cloud allowed, cloud after your approval).
- A routing table that says, for each kind of work, which level of worker may do it and when to escalate; it explains every decision in plain lines you can read.
- A hard privacy gate: work marked "local only" cannot reach a cloud model, even by mistake, because the gateway key it uses simply has no cloud models on it. Work marked "cloud after your approval" waits for you before every cloud step.
- It runs a task end to end: plans it against your goal, runs it on the cheapest permitted worker, checks the result, tries again or escalates once when needed, and records what happened for the next decision.
- Work can be split into parts, decided once per kind of work: free rule-based parts that always stay on the machine, and model parts that reach the cloud only by escalation. The frontier model can draft such a split for a new kind of work, once, for you to review.
- Long jobs of many items run with each finished item saved, so a stop or a restart never redoes work, with a running time estimate; by day they are throttled so interactive work stays responsive; a long job keeps the settings it started with.
- Your own tools can do work with no model at all (the newsletter extractor, the handwriting reader, the audiobook narrator), with the local model paused around a tool that needs the whole GPU.
- A circuit breaker stops everything when spot checks start failing or a provider refuses; the checks themselves are measured against labelled examples.
- A short audit, in which you rate a random sample, decides whether a batch is good enough; your ratings and corrections steer later routing.
- In the cloud, the cheapest model goes first (Haiku before Sonnet, Opus and Fable; GPT-5.6 Luna before the larger OpenAI models), at the lowest thinking effort in its range, by the API or by your subscription (`claude -p`, `codex exec`).
- Reference examples per kind of work (a golden set): every candidate way of running the work is scored on them (a bake-off), the scores are re-checked after a model or prompt change (a golden refresh), and prompts and numeric settings can be tuned on them and judged on examples held back.
- It learns cost and time from past runs, writes a weekly report, and suggests work that a tool should take over.
- The chat notices a new topic and offers Pin, Not yet or Aside; a pinned topic becomes a handover and a fresh chat that starts from a short summary. `#task` in the chat hands work over as a job.
- A web page shows spend, approvals, jobs, settings, reports and topics, and lets you rate and correct results. It is a remote control for everything: every command and every setting has a control fitted to it (a switch, a slider with its number, a selector, a lit button for something that is on or off), with a legend, and anything that costs money or cannot be undone asks first. Other apps can send their questions through the orchestrator's own chat endpoint.
- Every limit and threshold is a setting you can change, never a number buried in code. Reminders cover the upkeep only you can do (prices, model list, secrets).
- A shareable copy of the project, with a licence and a scan for secrets, is built on request and never published by the tool.

Measured on the owner's newsletters: all 1,716 e-mails ran on the local model for 0.91 in electricity, with 98% passing the checks (the checks prove format, not truth; section 7).

**Next:** one acceptance miss remains: topic detection in the chat (section 7). Still waiting on things outside the software: live tests of the API tier and overnight batches (needs a key), the Codex route (needs a ChatGPT subscription), and real GPU leases and night copies (needs the three-GPU build).

## 3. What this is not

- Not a chat product or a model: it decides how work runs and records what happened; the chat window, the models and the dashboards are bundled tools.
- Not multi-user or public: one person, one machine, private network at most. No accounts for others, no internet exposure.
- Not a guarantee of correctness: it checks results with the verifiers a task type declares; a task type with no cheap check is only as good as its model.
- Not tried at full scale: the cloud API, the Codex route, ultracode and the three-GPU machine are built but tested only with stand-ins (section 7).
- Not for anyone who needs a frontier model on every request or has no local GPU to save with: with nothing to run locally, it adds a control layer without the saving.

## 4. The tools inside it

All of these are established open-source components; the project adds only the orchestration logic and configuration around them.

| Role | Tool | In one line |
|---|---|---|
| Workflow engine | Prefect | Runs the steps of a job, pauses for your approval, resumes after a restart, limits how many jobs share the GPU |
| Model gateway | LiteLLM | One door for every model call, local or cloud, with per-purpose keys, spend limits and fallbacks |
| Local model server | vLLM | Serves an open model on your GPU efficiently |
| Library model server | Ollama | Loads pulled and home-made models on demand, only while the GPU is in library mode |
| Chat | Open WebUI | The chat window; talks to the gateway |
| Records | PostgreSQL | State for the workflow engine and the orchestrator |
| Traces | Langfuse | Every model call, its tokens and cost, searchable |
| Metrics | Prometheus and Grafana | GPU load, memory, temperature and gateway metrics on a dashboard |
| Frontier models | Claude Code on your subscription now; Codex (ChatGPT subscription) and the Claude and OpenAI APIs built but switched off | The expensive tier, used only when needed |
| Containers | Docker Compose | Everything above starts with one command and survives a reboot |

## 5. How it is put together

### 5.1 The big picture

Work comes in from the places you already use. The orchestrator decides where each piece runs. Most of it never leaves your machine.

```mermaid
flowchart LR
    subgraph IN["Where work comes from"]
        CC["Claude Code<br/>(you, building something)"]
        APP["Your apps<br/>(AnythingLLM, Superstack...)"]
        CLI["The lfo command, the web API,<br/>#task in the chat"]
        WEB["The web page<br/>(approve, rate, correct)"]
    end
    subgraph LFO["The orchestrator"]
        SPLIT["1 Split the job<br/>into parts"]
        PLAN["2 Pick the cheapest<br/>worker for each part"]
        GATE["3 Privacy and<br/>budget checks"]
        RUN["4 Run it"]
        CHECK{"5 Is the<br/>result OK?"}
        LEARN["6 Write down cost,<br/>time and quality"]
    end
    subgraph WORK["Who does the work"]
        CODE["Plain code and<br/>your own tools<br/>(free)"]
        LOCAL["Local model<br/>on your GPU<br/>(pennies)"]
        CLOUD["Cloud model<br/>cheapest first (Haiku),<br/>one step up if it fails<br/>(real money)"]
    end
    CC --> CLI
    APP --> CLI
    CLI --> SPLIT --> PLAN --> GATE --> RUN
    RUN --> CODE & LOCAL
    RUN -. "only if needed" .-> CLOUD
    CODE & LOCAL & CLOUD --> CHECK
    CHECK -- "yes" --> LEARN
    CHECK -- "no: try the next<br/>worker up, once" --> RUN
    LEARN -. "better choices<br/>next time" .-> PLAN
    WEB -. "your ratings and<br/>corrections" .-> LEARN
```

### 5.2 One task, step by step

A task climbs a ladder from cheap to dear, and stops at the first step whose result passes the checks.

```mermaid
flowchart TD
    T["A task arrives"] --> P{"Is there a tool<br/>that does this?"}
    P -- "yes" --> TOOL["Your tool runs it<br/>(cost: nothing)"]
    P -- "no" --> L0["Local model tries<br/>(cost: pennies)"]
    TOOL --> C1{"Checks pass?"}
    L0 --> C1
    C1 -- "yes" --> DONE["Done. Stays on<br/>your machine."]
    C1 -- "no" --> R["Local model tries once more,<br/>three samples at once"]
    R --> C2{"Checks pass?"}
    C2 -- "yes" --> DONE
    C2 -- "no, and the data<br/>may leave the machine" --> S["Cloud: cheapest model<br/>(Haiku)"]
    C2 -- "no, and the data<br/>must stay local" --> REV["Set aside for you<br/>to look at"]
    S --> C3{"Checks pass?"}
    C3 -- "yes" --> DONE2["Done"]
    C3 -- "no" --> O["Cloud: one step up<br/>(usually Sonnet)"]
    O --> C4{"Checks pass?"}
    C4 -- "yes" --> DONE2
    C4 -- "no" --> REV
    DONE & DONE2 & REV --> REC["Recorded: who did it,<br/>what it cost, did it pass"]
```

Opus and Fable are tried only if you pin them (`#opus`, `#fable`) or raise `routing.max_model_steps_per_tier`. The daily and monthly caps sit in front of every cloud step. A step that would go over is not run, and the task is set aside with the reason.

### 5.3 Splitting a job into parts

Big savings come from not sending a whole job to one worker. The job is split once per kind of work, and each part goes where it is cheapest. The newsletter test looked like this:

```mermaid
flowchart LR
    E["A newsletter e-mail<br/>(12,000 characters)"] --> A["Part 1: plain code<br/>cuts out the main story<br/>(free)"]
    A --> B["Part 2: local model<br/>writes the summary<br/>(pennies)"]
    B --> C["Part 3: plain code<br/>removes the links the<br/>model made up (free)"]
    C --> K{"Checks pass?"}
    K -- "yes (18 of 20)" --> OK["Done locally"]
    K -- "no (2 of 20)" --> CL["Cloud fixes that one"]
```

Measured on twenty e-mails: 17 correct for 1.41 this way, against 20 correct for 15.19 sending every e-mail to the cloud.

### 5.4 Using it from another project

You keep building in Claude Code. Claude Code keeps the thinking; the orchestrator takes the repetitive and checkable work; your finished app talks to the local model directly.

```mermaid
flowchart TB
    YOU["You"] --> CC["Claude Code<br/>in your new project"]
    CC -- "design, hard problems:<br/>stays in Claude Code" --> CC
    CC -- "many files to process<br/>(PDFs, scans, summaries)" --> BULK["lfo bulk job"]
    CC -- "small checkable jobs<br/>(a config file, a test)" --> ONE["lfo run"]
    BULK & ONE --> LFO["The orchestrator<br/>(local first, cloud if needed)"]
    LFO -- "results copied back<br/>(lfo bulk-export)" --> PROJ["Your project folder"]
    subgraph RUNTIME["When the app is running"]
        APP["AnythingLLM"] -- "every question" --> GW["Orchestrator chat endpoint<br/>(lfo-local or lfo-cloud)"]
        GW --> LM["Local model,<br/>cloud only if allowed and needed"]
    end
    PROJ --> APP
```

Every piece of work enters as a small declaration (the "TaskSpec"): what kind of work it is, whether the data may leave the machine, and what matters most (cost, speed, accuracy). The steps in `docs/USER_GUIDE.md` section 3.8 walk through a real example.

Levels of worker, from cheapest to dearest: no model at all (plain code and your own tools), a small local model, a strong local model (needs the bigger GPU build), a heavy local model (needs more memory), the cloud API (off until you add a key), and the subscription agents (Claude Code, and Codex for OpenAI models if you have a ChatGPT subscription). In the cloud (codes C1 for the API, C2 for the subscription agents; the local levels are L-1, L0, L1 and L2), the cheapest model is tried first (Haiku for Claude, GPT-5.6 Luna for OpenAI), then one step up after a failed check.

### 5.5 The web page as a remote control

The page shows every control of the software, taken from the software's own lists, so it cannot fall behind when a command or a setting is added. It never runs anything itself: it leaves a request, and a small helper on the machine checks the request again and runs it.

```mermaid
flowchart LR
    subgraph BROWSER["Your browser"]
        PAGE["Status · Commands · Settings<br/>lit buttons, switches, sliders,<br/>a confirmation before anything costly"]
    end
    subgraph WEB["web container (code read-only, no Docker access)"]
        APP["Flask app<br/>login, CSRF"]
        CAT["command list and settings list<br/>(commands.py, settings.py)"]
        PROBE["lamps: asks each service<br/>whether it answers"]
    end
    subgraph DISK["runs/ (shared folder)"]
        Q[("host-queue/<br/>one file per request")]
        J[("host-jobs/<br/>request, output, exit code")]
    end
    subgraph MACHINE["This machine"]
        PATHU["lfo-host-runner.path<br/>fires when the queue is not empty"]
        DISP["dispatcher<br/>checks the request again<br/>against the command list"]
        UNIT["one unit per command<br/>lfo-job-&lt;id&gt; runs ./lfo ..."]
        STACK["containers, GPU engines,<br/>the control plane"]
    end
    PAGE -- "Run / click a lamp" --> APP
    APP --> CAT
    APP -- "request" --> Q
    Q --> PATHU --> DISP
    DISP -- "refused: reason" --> J
    DISP -- "accepted" --> UNIT
    UNIT -- "starts, stops, runs" --> STACK
    UNIT -- "output as it runs" --> J
    J -- "state and log, every second" --> APP
    PROBE -. "health checks over the Compose network" .-> STACK
    APP --> PAGE
```

What this buys you: a click has visible feedback at once (the state and the output appear under the control and in the header of every screen); a long command survives a restart of the page; a request that is wrong in any way (an unknown command, a job that does not exist, a character that has no business in a reason) is refused with the reason, both by the page and again on the machine; and the page, which faces the network, has no way to start containers or rewrite the code the machine runs.

## 6. Decisions, and why

| Decision | Why |
|---|---|
| **Local first, escalate on evidence.** Cheap tier first; up one level only after a failed check. | Local electricity costs a fraction of a cloud call; most work does not need a frontier model, but you only know which after trying. |
| **You declare the goal; the system does not guess.** One primary goal plus limits, never a formula of weights. | Weighted formulas hide trade-offs and quietly drop good options; a stated goal is auditable. |
| **A lookup table, not a search engine.** The choices per kind of work are a few dozen; they are enumerated and ranked (the routing table in `config/capability-matrix.yaml`). | The research showed the database-optimiser idea of searching millions of plans does not apply here; measurement matters, cleverness does not. |
| **Measure, do not assume.** A small set of reference examples per kind of work (a golden set); every candidate way of running the work is scored on it (a bake-off), and the set is re-run when a model or prompt changes (a golden refresh); every estimate compared with what happened. | AI outputs change when you change the model or the prompt; nothing is "equivalent". |
| **Privacy is a gate, not a preference.** Three data classes (local only, cloud allowed, cloud after your approval); local-only work has no path to the cloud. | A rule the router might get wrong is not protection; a key without cloud models is. |
| **Frontier tier on the subscription first, API optional.** Costs of subscription runs are simulated at list prices. | You already pay for a subscription; the API costs real money per call, so it is switched on only when you add a key. |
| **Every cloud model can be reached two ways.** Claude by the API or by `claude -p`; OpenAI by the API or by `codex exec`. A setting per provider says which, or lets the planner compare them. | A subscription makes the API optional; the API makes short calls far cheaper. Neither should lock you in. |
| **Thinking effort is part of the plan.** A model is tried at medium effort first and at high only after a failed check (both are settings). The most expensive mode (ultracode, where Claude Code runs helper agents) is used only when you tag a task `#ultracode`, or when a task is marked critical and its kind of work allows it, and it always waits for your approval. | Effort multiplies cost; most work does not need deep thinking, and the checks tell you when it does. |
| **A running job keeps its configuration.** A long job copies the settings when it starts and ignores later edits. | On 13 September 2026 an edit during a run crashed it; a job that changes under its feet cannot be trusted or reproduced. |
| **Prompts and settings are tuned on reference examples, and judged on examples held back.** Proposals only; you apply them. | A prompt tuned and scored on the same examples always looks better; held-back examples tell the truth. |
| **A public copy is built, never pushed.** A separate copy with no history, a licence and a strict scan for secrets and personal details. | The development history can never be cleaned by editing files; publishing is your decision. |
| **Everything tunable is a setting.** Declared once with its range, documented automatically, changeable in a file today and a web page later. | You will change models and limits often; nothing tunable may hide in code. |
| **Portable.** All hardware facts live in one profile file per machine. | One small GPU today, three large ones on the next build, none on a laptop; same software. |
| **Your tools stay separate projects**, pinned by version and referenced in place. | They have their own lifecycles; a version pin catches change instead of hiding it. |
| **Testing models are never used for real work automatically.** | Experimental models can be evaluated freely but only reach real work by your explicit switch. |
| **Research models sit behind their own key.** Models with status `testing` are reachable only with the research key, never with the chat's or a task's key. | Abliterated or home-made models must not be used by accident; a key that lacks them cannot reach them (14 September 2026). |
| **The graphics card changes hands by an explicit mode.** normal (vLLM), library (Ollama), training; library returns by itself when idle. | Two engines on one card do not share, they fail; a mode says in advance who holds it, and your work is told, not silently rerouted (14 September 2026). |
| **Small web page, not an installed application.** | Fast to build, works from any device on your private network, may be all that is ever needed. |
| **The page shows every control, derived from the software** (the command list and the settings list), with a test that fails when a command or setting has none. | A page written by hand falls behind the first time a command is added, and a control nobody can find might as well not exist (owner, 14 September 2026). |
| **The page asks the machine to run commands; it never runs them itself.** A helper on the machine checks every request again and runs it as its own process. | The page faces the network; giving it the power to start containers would make its weakest bug a way into the whole machine. The login is still what keeps others out: the page is, by design, a remote control. |

## 7. Good to know

- **Where it runs:** on one machine, bound to that machine (or to your Tailscale private network if you set the address). It is not on the internet.
- **The web page is a remote control.** Anyone with its password can stop services, switch the graphics card between engines and switch on paid providers (within the caps). The helper that runs its commands checks them and cannot be talked into running anything else, but the password is what keeps others out.
- **Passing the checks is not the same as being right.** The checks prove an output's format (valid JSON, the right keys, a title found in the input); they cannot tell a wrong summary from a right one. On twenty rated newsletters the local route passed every check and was correct on sixteen. A person's audit, or a judge model when the API is on, measures truth.
- **What it costs to run:** electricity for the GPU, plus whatever frontier work you approve. The system shows estimated costs before expensive runs and enforces the caps you set.
- **What it is not, yet:** it does not sit inside a Claude Code session and intercept its work; Claude Code hands work to it through the `lfo` command, when told to (section 5.4). It learns from your ratings, your corrections, measured costs and reference-example scores, and it runs on one small GPU, so the local model is weak at writing long answers.
- **Topic detection in the chat misses about half of real topic changes** at the low interruption rate it is tuned for (measured on your past conversations with the embedding model the chat already carries). The Pin button under every reply is the reliable path; a better embedding model on the bigger build is the planned fix.
- **Privacy:** the local-only class never leaves the machine. The cloud tiers send their inputs to Anthropic (Claude) or OpenAI (GPT models), so they are only available to the two cloud-permitted classes. OpenAI models stay switched off until you switch them on.
- **Not yet tried for real:** the OpenAI routes (no key or subscription on the development machine), ultracode, and night copies on several GPUs (the three-GPU build does not exist yet). Each is built and tested with stand-ins and says so where it is described.
- **Two documents for two readers:** `docs/USER_GUIDE.md` is for using it; `HANDOVER.md` is for an AI assistant continuing the build. The technical plans and the research behind the decisions are in `docs/plans/`.
- **Naming:** folders on the drive carry the project's stage, and on the owner's drive its kind, before its name (`dev-`, `prodactive-`, `prodstable-` ...; `infra`, `tool`, `lib`); this project was `dev-local-first-orchestrator` during development, `prod-local-first-orchestrator` from 13 September 2026, and has been `prodactive-infra-local-first-orchestrator` (live, still gaining features) since 14 September 2026. Configuration that points into another project names it `{project:NAME}`, so a rename of that folder breaks nothing. It went into daily use on 13 September 2026.

---

## 8. Technical architecture

```mermaid
flowchart TB
    subgraph HOST["This machine"]
        subgraph STACK["docker compose: local-first-orchestrator"]
            API["api :4100<br/>token-protected"]
            CP["control-plane<br/>Prefect worker, lfo,<br/>Claude Code and Codex CLIs"]
            PF["prefect-server :4200<br/>flows, approvals, leases"]
            GWY["litellm :4000<br/>one key per data class"]
            VL["vllm :8002<br/>local model on the GPU"]
            PG[("postgres<br/>plan_trace")]
            OBS["langfuse :3002, grafana :3004,<br/>prometheus :9090"]
            OW["open-webui :3000<br/>+ topic and #task plug-ins"]
            WEBP["web :4101<br/>login from .env"]
        end
        TOOLS["Tool projects on the drive<br/>(OCR, extractor...)<br/>mounted read-only"]
        CLAUDE["Anthropic and OpenAI<br/>(subscriptions by CLI,<br/>APIs when switched on)"]
    end
    OTHER["Other projects and apps"] --> API & GWY
    API --> PF --> CP
    CP --> GWY --> VL
    CP --> TOOLS
    CP -. "cloud parts only: claude -p, codex exec" .-> CLAUDE
    GWY -. "API tier, when on" .-> CLAUDE
    CP --> PG
    GWY --> OBS
    OW --> GWY
    OW --> API
    WEBP --> PF
    WEBP --> PG
```

**Planes.** An interface plane (Open WebUI, the `lfo` command, the Prefect page for approvals, the HTTP API (port 4100), other stacks through the gateway), a control plane (the `orchestrator` package running as Prefect flows inside its own container, which also carries the Prefect worker, the Docker CLI for the compose verifier and the Claude Code and Codex CLIs for the subscription tier; the host's Python environment runs the same code for development), an execution plane (vLLM behind LiteLLM, Claude Code through the adapter, the API providers when switched on, registered tools), and a state and observability plane (PostgreSQL, Langfuse with ClickHouse, Prometheus and Grafana).

**Control-plane components** (build plan section 1): Intake (bind to a template, corpus statistics, difficulty bucket) → Rewriter (six sound rules only) → Planner (enumerate candidate plans, one per tier, model, effort level and sample count; hard-filter on data class, deadline and budget; rank lexicographically on the primary objective; emit EXPLAIN) → Scheduler (two lanes, in-flight cap, residency, day and night profiles) → Executor (gateway or adapter) → Verifier cascade (screeners that only flag, one adjudicator that may reject; a sampling controller) → `plan_trace` → Statistics Store (nightly aggregate feeding the next plan). The Budget Governor (caps, virtual-queue price, admission) and the Data Class Gate (a hard filter plus a gateway key per class) cut across.

**Data flow for one task.** TaskSpec in → template and statistics → candidate plans → the chosen plan's steps run through LiteLLM with the key of the task's data class (or through the Claude Code adapter) → verifiers → on failure one escalation to the next permitted tier → outputs to the task folder, a `plan_trace` row, a Langfuse trace, metrics.

**Registries** (declared once, generated documents): settings (`orchestrator/settings.py` → `docs/SETTINGS.md`), models (`config/models.yaml` → `docker/litellm/config.yaml`), tools (`config/tools.yaml` with a generated lockfile), reminders, hardware profiles, the Capability Matrix.

## 9. Architecture decisions, technical depth

| Decision | Alternatives rejected | Why (evidence in `docs/plans/AI-Task-Optimisation-Research.md`) |
|---|---|---|
| Enumerate-and-rank planner | Selinger dynamic programming, Cascades memo, multi-objective DAG DP, a learned planner | Plan equivalence does not hold for AI tasks; the space is tens of plans; estimates are wrong by factors; validation, not enumeration, is the expensive step |
| Lexicographic objective (primary plus constraints) | Weighted sums, Chebyshev scalarisation | A discrete portfolio's cost-quality frontier is non-convex; weighted sums cannot reach its concave parts |
| Verification over estimation; verifiers calibrated for zero false-accepts | Better cardinality-style estimators first | A bad estimate here costs correctness, not time; best-of-N is verifier-limited |
| Golden set as `ANALYZE`; version vector on every artefact | Runtime self-correction (LEO) | Quality is unobservable at runtime; only a reference set measures it; models change under the same name |
| Cascade (run cheap, verify, escalate once) for task types with cheap verifiers | Ex-ante routers (RouteLLM-style) | Routers need ten thousand labelled pairs; a cascade measures instead of predicting |
| GPU modes with an explicit switch; Ollama only in library mode; paused tiers make batch work wait and interactive work fail fast (`orchestrator/gpu_mode.py`) | Both engines on one card with memory fractions; switching per request; re-routing paused work to the cloud | vLLM claims its memory at start; a per-request switch makes a first answer wait minutes with no explanation; re-routing would spend money and move data nobody decided to move |
| A research key listing active local plus testing models; the gateway config lists testing models too | Testing models absent from the gateway; a per-request header | The gateway must know a model for any key to reach it; keys, not the list, are the gate, and no data-class key ever lists a testing model |
| Bao-style Thompson sampling over at most 8 plan hints, one task type (decided, not built; M6 delivered cost and time predictors instead) | BERT or preference-trained routers | No evidence learned routers beat rules for one user; off-policy logs are unusable without a control arm |
| Prefect | Temporal | Approval pauses, concurrency limits and resume after restart proven in the spike; Temporal would add an engine without a shown need |
| LiteLLM keys as the privacy gate | Router-only enforcement | A key with no cloud models cannot leak; a rule can be wrong |
| Named volumes for observability state | Bind mounts | Docker-created bind mounts are root-owned; the images run unprivileged |
| Langfuse via OpenTelemetry | Legacy ingestion callback | Langfuse v4 rejects the legacy events |
| Cost learning by regression with prediction intervals | A language model estimating costs; percentile tables only | The planner consumes medians, P90s and spreads; a regressor pools across cells for unseen models; a language model has no advantage on numbers |
| Small server-rendered web page | Installed GUI, JavaScript build toolchain | One language, one venv or container; reachable from any device on the tailnet |
| Management page on the same Flask app, server-rendered, with one dependency-free script for switches, sliders, confirmations, job panels and the header indicator (14 September 2026) | Porting to a sibling project's Starlette JSON API and single-page app; a front-end build step | The behaviours are what the owner asked for, not the framework; a rewrite would gain nothing and the existing CSRF and login would have to be redone |
| Claude Code sessions delegate through a skill and a read-only session-start status hook, installed per profile (15 September 2026) | An MCP server exposing the HTTP API as tools; an instruction in a CLAUDE.md alone; routing Claude Code's own model traffic through the gateway | The owner's choice. A skill reuses the tested `./lfo` commands with no new server to run; the hook tells a session up front whether delegating is possible; a gateway route would break subscription sign-in. The work profile is held to `local_only` in both, because the cloud tier runs on the account mounted into the control plane |
| A declarative command catalogue, `orchestrator/commands.py`, from which `--help`, `docs/COMMANDS.md`, the Commands screen and the host runner's validation are derived; a test walks `__main__.py` with `ast` and fails on a command word or flag without an entry | Rewriting the CLI on argparse to introspect it; parsing the module docstring | argparse would touch every command of a system in daily use for no visible gain; the docstring had already missed eight flags and arguments, so it is not a source of truth |
| A host runner behind a request folder: `lfo-host-runner.path` (`DirectoryNotEmpty`) starts a oneshot dispatcher that re-validates each request (`build_argv`, typed confirmation, lock) and starts it as a transient unit `lfo-job-<id>` (`systemd-run --user`) running `bin/lfo-host-job.sh ./lfo ARGV`; job state is three files | A Docker socket in the web container; a loopback HTTP host service; SSH from the container; the dispatcher running jobs itself; the dispatcher starting them in the background | A socket is root on the host; a second listening service needs its own authentication kept right, a folder needs none; a key in the container is a key to the host; a dispatcher running jobs holds the queue (a stop request included) for a whole bulk run, and one starting background children loses them when its oneshot unit ends (`KillMode=control-group`) |
| Stopping a container command signals the processes carrying its `LFO_JOB_ID` inside the container, then stops the unit | Stopping the unit only | Tested 14 September 2026: stopping `docker compose exec` leaves the process running inside the container |
| Every catalogue command goes through the runner, container commands included | Calling container commands in-process from the page | waitress serves the page from four threads; a long evaluation in one would take a quarter of the page, and `./lfo` already knows where each command runs |
| Service lamps from probes over the Compose network (HTTP health or TCP; the Prefect worker's heartbeat, cached 20 seconds, for the control plane) | `docker compose ps` through the runner | Live without depending on the host runner; "answers or not" is what a person needs; the Prefect query takes about two seconds, so it is cached |
| The `web` container mounts the repository read-only, with `runs/` and `config/` writable | The whole repository writable, as before | With the repository writable, a compromised page could rewrite code that the host runner and the 15-minute timer execute on the host, whatever else it was denied |
| Control plane in a container, host venv for development | Host-only, or code copied into the image | The project directory is bind-mounted, so both run the same files; the image carries only dependencies and CLIs; deployment on another machine is the image plus a profile and `.env` |
| Approval as a suspended flow run | Blocking prompt, polling loop | A suspended run releases its process and its GPU lease, survives a restart (proven in the spike), and is resumed with typed input from the command or the page |
| Nightly jobs as systemd user timers | cron, Prefect schedules | The drive standard: persistent timers reporting through one job-status mechanism that the shell checks at login |
| Tools referenced in place with pinned versions | Vendoring every tool | Tools have their own lifecycles; a pin detects change instead of hiding it |
| Effort as a plan dimension, one scale for all providers (`orchestrator/effort.py`), levels listed per model row | One effort per tier; letting the model choose | Effort multiplies output tokens; a per-row list is the only guard against a level a model refuses (the pinned gateway lets `none` reach GPT-6) |
| Two routes per provider (API through the gateway; subscription CLI) ranked by the same planner | API only; subscription only | The API makes short calls cheap; the subscription makes the API optional; `routing.claude_route` and `routing.openai_route` pin one when wanted |
| Ultracode only for critical tasks of an opted-in task type, costed at 40 times a max-effort call | Automatic for any hard task | Its cost is unbounded by a single call; the multiplier is a prior until measured, and the per-task cap still applies |
| Per-job configuration snapshot plus preloading every module | Immutable images per job; forbidding edits during runs | Snapshot and preload fix code and configuration for the job's lifetime with no build step; resubmitting is the explicit way to change them |
| Golden-set bake-off with a lower confidence bound; its scores become the planner's quality cells (plans with failed calls excluded), below a person's audit | Choosing on mean score; trusting verifier pass rates | A mean on a few items hides luck; the bound keeps a lucky small sample from winning; verifier pass rates prove shape, not truth |
| GEPA used directly (gepa 0.1.4, no dependencies) for prompt optimisation | The full DSPy framework; a hand-written reflection loop | The plan adopted DSPy's GEPA; the standalone library is the same algorithm without DSPy's dependency stack, and a packaged tool beats a clever custom one |
| Optuna TPE for at most four knobs, judged on held-out items; knobs that set the scoring checks are refused | Grid search; tuning on all items | Evaluations are expensive and noisy; tuning a check against itself would reward loosening it |
| Release as a fresh one-commit copy from `HEAD`'s tracked files with a blocking scan | Rewriting the development history; publishing from a filtered branch | History rewrites are destructive and easy to get wrong; a copy built from tracked files cannot contain `.env` or run data, and the scan blocks what the rules did not foresee |

## 10. Capacity and scaling behaviour

On the development host (one 6 GB GPU) the local tier serves a 1.5 B-parameter model in eager mode: about 2 s for a 60-token answer, 4.5 GB VRAM. Build 1 (three 24 GB GPUs) adds the strong local tier (a 27 B-class model tensor-parallel over the NVLink pair by day, one engine per card by night) and later the heavy tier at 128 GB RAM. Locally, cost is batch occupancy: the electricity per output token differs by about twenty times between single-stream and saturated decode, so the scheduler is the main cost lever. Frontier calls through Claude Code carry a fixed overhead of about 36,000 tokens written to the cache per call inside the container (about 50,000 input tokens in all, counting cache reads) (about 94,000 on the host, which loads the drive's instructions), which favours few large calls over many small ones; an API call carries only its prompt. At night a small batch tool runs one copy per GPU of the batch lane.

## 11. Known trade-offs

Simulated costs are only as good as the prices you enter and the token counts the adapter captures. The cost of each effort level is a prior multiplier (settings `cost.effort_multiplier.*`) until measured runs replace it. The golden set of 50 items detects regressions but cannot decide between two configurations that differ by a few points; that needs hundreds of items per arm. The Claude Code tier sends its inputs to Anthropic and is therefore unavailable to local-only work, by design. Langfuse v4's older public traces API does not list v4 events; read the UI or ClickHouse until the orchestrator's own trace reader exists.
