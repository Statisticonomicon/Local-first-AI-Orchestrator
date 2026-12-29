# The tools in this project, and what each one does here

This document explains every tool the Local-First Orchestrator is built from or works with. It is for the owner and for anyone deciding whether to use or maintain the project; no programming knowledge is needed. It says what each tool is in plain words, what job it does in this project in particular (with the file or command it serves), why it was chosen, and what else it is good for.

How to read it:
- **Section 1** is one diagram: where every tool sits.
- **Section 2** is the quick reference: short tables, one row per tool.
- **Section 3** follows one real piece of work through the tools, step by step.
- **The appendix** has a longer description of each important tool, the reasons it was chosen, and other uses.

"Runs in a container" means Docker starts it with the rest of the stack; you never install it yourself. Versions are the ones pinned in `docker/compose.yaml`, `docker/Dockerfile.control-plane` and `requirements.txt` on 13 September 2026.

**Words used below.**
- **Tier:** a level of worker. The tool tier is your own programs, no language model. L0 is the small local model. C1 is a cloud model reached by its paid API. C2 is a cloud model reached by a subscription command line tool (Claude Code or Codex).
- **Data class:** whether a piece of work may leave the machine: `local_only`, `cloud_allowed` or `cloud_after_approval`.
- **Checks (verifiers):** small automatic tests of an output, such as "is this valid JSON?".
- **Escalation:** sending work up to a dearer tier after a check failed.
- **Effort level:** how hard a cloud model thinks: `none`, `low`, `medium`, `high`, `xhigh`, `max`, and `ultracode` (Claude Code only).

---

## 1. Where each tool sits

Solid arrows are the normal path. Dotted arrows are used only when needed, or only when switched on.

```mermaid
flowchart TB
    subgraph INPUT["Where work comes in"]
        OW["Open WebUI chat :3000<br/>MiniLM embeddings, lfo plug-ins"]
        CMD["lfo command<br/>(bash wrapper)"]
        API["HTTP API :4100<br/>tasks and /v1/chat/completions"]
        WEB["Web page :4101<br/>Flask behind waitress"]
    end

    subgraph CP["Control plane (one container)"]
        PF["Prefect 3.8.5<br/>jobs, approvals, GPU lease"]
        ORCH["orchestrator Python package<br/>planner, checks, budget<br/>Pydantic, PyYAML, tzdata"]
    end

    subgraph LOCAL["Gateway and local engine"]
        LIT["LiteLLM gateway :4000<br/>one key per data class"]
        VL["vLLM 0.29.0 :8002"]
        QW["Qwen2.5-1.5B-Instruct<br/>from Hugging Face"]
    end

    subgraph SUBS["Subscription CLIs (tier C2)"]
        CC["Claude Code 2.1.269<br/>claude -p"]
        CX["Codex 0.154.0<br/>codex exec (off)"]
    end

    subgraph APIS["Provider APIs (tier C1, off until a key)"]
        CAPI["Claude API"]
        OAPI["OpenAI API (off)"]
        MB["Message Batches<br/>half price, overnight"]
    end

    subgraph TOOLS["Your own tools (no language model)"]
        NLX["newsletter-extract"]
        OCR["ocr-handwriting<br/>Qwen3.5-4B vision model"]
        AUD["audiobook-from-ebook<br/>Audiblez with Kokoro"]
    end

    subgraph STATE["State and observability"]
        PG[("PostgreSQL 16<br/>plan_trace, Prefect, LiteLLM")]
        LF["Langfuse 4.35<br/>with ClickHouse, MinIO, Redis"]
        PROM["Prometheus"]
        GRAF["Grafana :3004"]
        GPUX["GPU exporter"]
    end

    subgraph LEARN["Learning and tuning"]
        SK["scikit-learn<br/>jobs run learn"]
        GE["GEPA<br/>jobs run prompt-optimise"]
        OP["Optuna<br/>jobs run knob-tune"]
    end

    subgraph DELIV["Delivery and upkeep"]
        GIT["git"]
        SD["systemd user timers<br/>five lfo-* timers"]
        REL["Release tooling<br/>lfo release build, rookie test"]
    end

    OW -- "chat questions, local_only key" --> LIT
    OW -- "task tags, topic signals" --> API
    CMD --> ORCH
    API --> PF
    WEB --> PF
    PF --> ORCH
    ORCH -- "cheapest route first" --> LIT
    LIT --> VL --> QW
    ORCH -- "tool tier" --> TOOLS
    ORCH -. "escalation, cloud-permitted work only" .-> CC
    ORCH -. "when switched on" .-> CX
    LIT -. "API tier, when switched on" .-> CAPI
    LIT -. "only with the owner's switch" .-> OAPI
    ORCH -. "lfo batch" .-> MB
    ORCH --> PG
    WEB --> PG
    LIT --> LF
    LIT --> PROM
    VL --> PROM
    GPUX --> PROM --> GRAF
    PG --> SK
    SK -. "better cost and time estimates" .-> ORCH
    GE & OP -. "proposals for you to review" .-> ORCH
    SD -- "nightly and weekly jobs" --> ORCH
    GIT --> REL
```

---

## 2. The tools at a glance

### 2.1 Always running

These are services in `docker/compose.yaml`. Ports are on 127.0.0.1 unless you set `BIND_ADDR` to your Tailscale address.

| Tool | What it is, plainly | What it does in this project | Website |
|---|---|---|---|
| **Docker** and **Docker Compose** | Docker runs programs in sealed boxes ("containers") so they do not interfere with your machine. Compose starts a whole set of them with one command and restarts them after a reboot. | The whole stack is one Compose file, `docker/compose.yaml`, with extra profiles `gpu` (vLLM) and `obs` (dashboards and traces). `docker/compose.build1.yaml` adds the three-GPU machine. | https://www.docker.com and https://docs.docker.com/compose/ |
| **NVIDIA container toolkit** | The bridge that lets a container use your graphics card. | Gives the `vllm` and `gpu-exporter` containers the GPU. | https://github.com/NVIDIA/nvidia-container-toolkit |
| **Prefect** 3.8.5 | A job runner. It runs multi-step jobs, retries them, shows them in a web page, pauses for your approval and carries on after a restart. | Every submitted task and bulk job is a Prefect flow run (deployment `orchestrate/default`). It holds the lane slots (`lane-interactive`, `lane-batch`) and the GPU lease (`gpu-0`), and suspends a run that needs your approval. Page on :4200. | https://www.prefect.io |
| **LiteLLM** (image pinned by digest) | A gateway that speaks one simple language to every AI model, local or cloud, and hands out keys that limit who may call what. | Every local model call and every API call passes through it (`orchestrator/gateway.py`). Its keys are the privacy gate: one per data class (the `local_only` key has no cloud models on it) and the research key, the only one that reaches models with status `testing`. Its settings file `docker/litellm/config.yaml` is generated from `config/models.yaml`. | https://docs.litellm.ai |
| **vLLM** 0.29.0 | A program that serves an open AI model on your graphics card quickly. | Runs the local model (tier L0) with prefix caching and enforced JSON shapes. It is stopped and restarted around tools that need the whole card (`orchestrator/residency.py`), and stopped while the GPU is in library or training mode (`orchestrator/gpu_mode.py`). | https://docs.vllm.ai |
| **Ollama** 0.17.4 | A model server that keeps many models on disk and loads the one you ask for, unloading it when idle. | Serves library models (pulled from Hugging Face or home-made) and research models, only in GPU mode library (`./lfo gpu-mode library`); service `ollama`, profile `library`, port 11435 on loopback, data in `docker/data/ollama` (outside the backup: re-downloadable). | https://ollama.com |
| **Open WebUI** 0.9.2 | A chat window in your browser, like the ChatGPT page, that talks to your own models. | The chat entry point on :3000. Three plug-ins from `openwebui/` add topic detection (Pin, Not yet, Aside) and `#task` messages that become jobs. Installed with `lfo webui-install`. | https://openwebui.com |
| **PostgreSQL** 16.14 | A database: a program that keeps records safely on disk. | Holds the `plan_trace` table (one row per task: plan, cost, time, checks), Prefect's records, LiteLLM's keys and spend log, and a separate `langfuse` database. | https://www.postgresql.org |
| **Langfuse** 4.35.0 | A ledger of every AI call: what was asked, what came back, how many tokens, what it cost. | Receives a trace of every call that passes the LiteLLM gateway (callback `langfuse_otel`). Page on :3002. Claude Code and Codex calls do not pass the gateway, so their record is `plan_trace`. | https://langfuse.com |
| **ClickHouse**, **MinIO**, **Redis** | Langfuse's helpers: a fast analytics database, a file store, and a queue. | Only there because Langfuse needs them. | https://clickhouse.com, https://min.io, https://redis.io |
| **Prometheus** 2.55.1 | Collects numbers over time (GPU load, memory, requests per minute). | Scrapes the GPU exporter, vLLM and LiteLLM (`docker/prometheus/`). The weekly report reads the week's GPU use from it. | https://prometheus.io |
| **Grafana** 11.3.0 | Draws those numbers as dashboards in your browser. | The GPU dashboard (`docker/grafana/provisioning/dashboards/gpu.json`) on :3004. | https://grafana.com |
| **nvidia_gpu_exporter** 1.2.1 | A tiny program that asks the graphics card how it is doing and hands the answer to Prometheus. | GPU metrics on GeForce cards, which NVIDIA's own exporter does not officially support. | https://github.com/utkuozdemir/nvidia_gpu_exporter |
| **The orchestrator's own services** | This project's Python code, run from one image in three containers. | `control-plane` (the Prefect worker, plus the Claude Code and Codex CLIs), `api` (:4100) and `web` (:4101). | this repository |

### 2.2 Models and AI services

| Tool | What it is, plainly | What it does in this project | Website |
|---|---|---|---|
| **Qwen2.5-1.5B-Instruct** | A small open AI model that fits on a 6 GB graphics card. | The local model (tier L0, row `local-l0-placeholder` in `config/models.yaml`). It wrote all 1,716 newsletter summaries in the full run. A placeholder until a bake-off on the bigger machine picks a better one. | https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct |
| **Hugging Face** | The library where open models and datasets are downloaded from. | vLLM fetches the local model from there on first start (cache in `docker/data/hf-cache`). The IAM handwriting lines came from there too. | https://huggingface.co |
| **Claude Code** CLI 2.1.269 | Anthropic's AI assistant for the terminal; runs on your Claude subscription. `claude -p` is its one-question-and-answer mode. | Tier C2 for Claude: escalations, design-time drafts (`jobs run decompose-propose`) and GEPA's reflecting model. Runs as `claude -p` inside the control-plane container with the model and effort passed explicitly (`orchestrator/claude_code.py`). Models: Haiku 4.5, Sonnet 5, Opus 5, Fable 5.1. On by default. | https://code.claude.com/docs |
| **Codex** CLI 0.154.0 | OpenAI's AI assistant for the terminal; runs on a ChatGPT subscription. `codex exec` is its one-question-and-answer mode. | Tier C2 for OpenAI models (GPT-5.6 Luna, Terra, Sol and GPT-6 Astra), read-only, through `orchestrator/codex_cli.py`. **Off by your decision** until `lfo codex enable`. Not yet tried with a real subscription. | https://github.com/openai/codex |
| **Claude API** | Pay-per-use access to Claude models from a program. | Tier C1 through LiteLLM. **Built and switched off** until you add a key and run `lfo api-tier enable`. Then it also powers the audit judge (`jobs run judge`). | https://platform.claude.com |
| **OpenAI API** | Pay-per-use access to GPT models from a program. | Tier C1 for OpenAI through LiteLLM. **Off by your decision**; switched on only with `lfo api-tier enable --provider openai`. | https://platform.openai.com |
| **Message Batches** (Claude API) | A way to send many requests at once and collect the answers later, at half the price. | `lfo batch submit`, `status`, `collect` for cloud-permitted bulk jobs that can wait (`orchestrator/batches.py`). Needs the Claude API key. | https://platform.claude.com/docs/en/build-with-claude/batch-processing |
| **all-MiniLM-L6-v2** | A small model that turns a sentence into a list of numbers, so that similar sentences get similar numbers. | Open WebUI already carries it. The chat plug-in `openwebui/lfo_context_filter.py` uses it on the CPU for each of your messages; `orchestrator/context.py` compares those numbers to notice a topic change. | https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2 |

**Your own tools**, registered in `config/tools.yaml` and pinned by version in `config/tools.lock.yaml`. Only rows with `status: active` and a contract are used for work.

| Tool id | What it is, plainly | What it does in this project | Where |
|---|---|---|---|
| **newsletter-extract** | Your program that turns saved HTML newsletter e-mails into clean text, with a set of rules per newsletter source (it uses Beautiful Soup). | The no-model first stage of the newsletter workload: 1,716 e-mails from six sources became the inputs of the bulk jobs. | `/opt/projects/newsletter-extract` |
| **ocr-handwriting** | Your handwriting reader: a small vision-language model, Qwen3.5-4B, squeezed to 4 bits so it fits a 6 GB card. | The tool tier for `handwriting_line_ocr` and `handwriting_page_ocr`. It needs the whole card (`gpu: exclusive`), so vLLM is paused around it. Mean character error 0.030 on 20 IAM lines. | `/opt/projects/ocr-handwriting` |
| **audiobook-from-ebook** | Your e-book narrator: Audiblez with the Kokoro voice model, turning an EPUB into an .m4b audiobook. | The tool tier for `ebook_narration`, run on the CPU (voice `bf_emma`), with the `audio_duration` check. Three test books narrated on 13 September 2026. | `/opt/projects/audiobook-from-ebook` |
| **skins** | Your collection of web page themes. | Styles the orchestrator's web page when the skins project is on the drive. | `/opt/projects/skins` |
| Inventory only | audio-transcriber, pdf-to-markdown-converter, book-file-renamer, book-valuation, claude-usage, voicenote-capture, listfetch, hbr-email-clean-extract | Known to the tool adviser; no contract yet, so never routed. password-recovery-toolkit is listed as retired. | `config/tools.yaml` |

**Test data**, downloaded to `runs/datasets/` (disposable):

| Data | What it is | What it is used for | Website |
|---|---|---|---|
| **IAM handwriting lines** | Photographs of single handwritten lines with their correct text (Hugging Face `Teklia/IAM-line`, MIT packaging, research-use origin). | The handwriting tests, the golden set `config/golden/handwriting_line_ocr/` (50 lines) and the labelled examples for calibrating the dictionary check. | https://huggingface.co/datasets/Teklia/IAM-line |
| **Project Gutenberg e-books** | Free public-domain books. | Four books for the audiobook tests (among them The Time Machine and The Yellow Wallpaper). | https://www.gutenberg.org |
| **Your saved newsletters** | Your own e-mails, cleaned by newsletter-extract. | The full run and the golden set `config/golden/newsletter_summary/` (50 e-mails). | local only |

### 2.3 On the host and the command line

| Tool | What it is, plainly | What it does in this project | Website |
|---|---|---|---|
| **Python** 3.12 and **venv** | The programming language the orchestrator is written in, and Python's way of keeping a project's add-ons in a private folder (`.venv`). | All control logic. `install.sh` creates `.venv`; nothing is installed system-wide. The container uses Python 3.12.11. | https://www.python.org and https://docs.python.org/3/library/venv.html |
| **The `lfo` command** | A short bash script in this project. | Runs any orchestrator command inside the control-plane container (`./lfo explain`, `submit`, `audit`, `jobs run ...`). `LFO_ON_HOST=1 ./lfo ...` runs it on the host instead. | this repository |
| **git** | Keeps the history of every change to files, and lets you go back. | This project's history, on this machine only: the repository has no remote, and the nightly drive backup copies `.git` with the files. The release tooling builds public copies from it. | https://git-scm.com |
| **Tailscale** | A private network between your own devices, anywhere. | Optional. Set `BIND_ADDR` to this machine's Tailscale address to reach the pages from your other devices. | https://tailscale.com |
| **systemd user timers** | Linux's built-in scheduler for your own user. It runs a job at set times and catches up after the machine was off. | Five timers from `systemd/`, installed by `./install.sh --timers`: `lfo-stats-refresh` (03:50), `lfo-canary` (04:10), `lfo-learn` (04:30), `lfo-mode-refresh` (every 15 minutes), `lfo-weekly-report` (Mondays 06:00, then the tool adviser). | https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html |
| **Release tooling** | This project's own commands for making a clean public copy. | `./lfo release build` makes a one-commit copy under `runs/release/` with a licence from the `my-licensing` project and a strict scan; `bin/rookie-test.sh` proves it installs on a clean home folder. Nothing is ever pushed by it. | this repository |
| **Node.js** and **npm** | A second programming language runtime and its package installer. | Only inside the control-plane image, to install the pinned Claude Code and Codex CLIs. | https://nodejs.org |
| **curl** | Fetches a web address from the terminal. | Health checks and API examples in the guides. | https://curl.se |
| **Mermaid** | A way of drawing diagrams by writing short text. | The diagrams in this file and in `docs/ARCHITECTURE.md`; any Markdown viewer with Mermaid support draws them. | https://mermaid.js.org |

### 2.4 Inside the Python code

These are Python add-ons listed in `requirements.txt`. They are installed into `.venv` and into the control-plane image.

| Tool | What it is, plainly | What it does in this project | Website |
|---|---|---|---|
| **Pydantic** 2 | Checks that data has the right shape and types. | Validates the TaskSpec (`orchestrator/taskspec.py`), the model, tool and hardware registries and the Claude Code result, and generates `schema/taskspec-v0.json`. | https://docs.pydantic.dev |
| **PyYAML** 6 | Reads and writes YAML, the indented text format of the configuration. | All `config/*.yaml` files. | https://pyyaml.org |
| **pytest** 8 | Runs the automated tests. | `.venv/bin/python -m pytest` and `./selftest.sh` (the count is in `HANDOVER.md`, "How to verify"). | https://docs.pytest.org |
| **psycopg** 3 | Lets Python talk to PostgreSQL. | Writes and reads `plan_trace` rows (`orchestrator/plan_trace.py`). | https://www.psycopg.org |
| **Flask** 3 | A small toolkit for building web pages in Python. | The web page in `orchestrator/web/`: home, settings, models, tools, approvals, jobs with the audit rating screen, task view with corrections, reports, topics. | https://flask.palletsprojects.com |
| **waitress** 3 | A dependable web server written in pure Python. | Serves the Flask page (`./lfo web`, service `web` on :4101). | https://docs.pylonsproject.org/projects/waitress/ |
| **scikit-learn** 1 | A library of proven statistical learning methods. | `./lfo jobs run learn` (`orchestrator/learn.py`): predicts cost, time and answer length from past runs, with ranges, and uses a predictor only where it beats the plain table. | https://scikit-learn.org |
| **tzdata** with Python's **zoneinfo** | The world's time zone rules, packaged for Python. | Makes the budget day and month start at midnight in your time zone (`LFO_TIMEZONE`, `orchestrator/stats_store.py`), not in UTC. | https://pypi.org/project/tzdata/ |
| **GEPA** 0.1.4 | A method and library that improves a prompt by letting a strong model read failures and propose better wording. Used directly, without DSPy. | `./lfo jobs run prompt-optimise TASK_TYPE` (`orchestrator/tuning.py`): proposes a better prompt, judged on held-back golden examples. | https://github.com/gepa-ai/gepa |
| **Optuna** 5 | A library that searches for good settings in few tries. | `./lfo jobs run knob-tune STUDY_FILE` (`orchestrator/tuning.py`): tries up to four numbers, such as the answer-length cap in `config/tuning/newsletter-output-cap.yaml`. | https://optuna.org |

The HTTP API (`orchestrator/api.py`) uses only Python's standard library; it needs no add-on.

### 2.5 Considered or catalogued, not used

| Tool | What it is | Where it appears | Why it is not used |
|---|---|---|---|
| **OCRmyPDF** and **pdfplumber** | Read text out of PDFs; tell scanned pages from born-digital ones. | The research notes (`docs/research-notes/joined-mappings.md`), for skipping pages that already have text. | No PDF workload has been built. The only document tool registered is your pdf-to-markdown-converter, inventory only. |
| **faster-whisper** | Turns speech into text on your own machine. | `config/tool-catalogue.yaml` (transcription) and the note on `audio-transcriber` in `config/tools.yaml`. | It lives inside your audio-transcriber project, which has no contract yet, so it is never routed. The orchestrator does not import it. |
| **DSPy** | A framework for building and tuning AI programs; it includes GEPA. | The build plan and research notes named `dspy.GEPA`. | GEPA is used directly: the same method without DSPy's dependency stack (`docs/ARCHITECTURE.md` section 9). |
| **Temporal** | A heavier workflow engine. | The fallback to Prefect in the plan. | The Prefect spike passed (approval pause, concurrency limits, resume after restart), so Temporal was not needed. |
| **llama.cpp** | A model server that can spill a large model into ordinary memory. | Planned engine for the heavy local tier L2 (`config/hardware-profiles/build1.yaml`). | Needs 128 GB of RAM or more; that machine does not exist yet. |
| **Qdrant** and **llama-swap** | A search database for text; a tool that swaps models on demand. | Components listed in `docs/plans/Local-First-Orchestrator-Plan.md` (llama-swap "to evaluate"). | Not built; reason not recorded. |
| **Claude Agent SDK** | Anthropic's library for building agents in code. | Listed beside the Claude Code CLI in the plan. | Only the CLI (`claude -p`) is used; reason not recorded. |

---

## 3. How the tools work together on one task

The example is one newsletter e-mail in a bulk job, as in the full run of 13 September 2026. The three moments you asked about are marked: **[cheapest route]**, **[checks]** and **[escalation]**.

1. **Clean the input (your tool, no model).** `newsletter-extract` has already turned the saved HTML e-mail into a clean text file.
2. **Hand in the job (the `lfo` command, Docker).** You run `./lfo make-bulk-job ... --task-type newsletter_summary --template newsletter_v2`, then `./lfo submit-bulk runs/bulk-jobs/JOB.yaml`. The `lfo` script runs the command inside the control-plane container.
3. **Start and protect the job (Prefect).** Prefect starts one flow run for the whole job. It takes a slot on `lane-batch` and the GPU lease `gpu-0`, so nothing else pauses the local model under it. The job copies `config/` into its own snapshot, so later edits cannot change it mid-run.
4. **Read the work (Pydantic, PyYAML).** For each e-mail the orchestrator builds a TaskSpec, checked by Pydantic, and reads the settings and template from YAML.
5. **Split it (plain Python).** The decomposition in `config/decompositions.yaml` cuts out the main story with a rule. This part is free and never leaves the machine.
6. **Choose the route (the planner).** **[cheapest route]** The planner lists the possible plans (a tool, the local model, each cloud model at each effort level) and ranks them on your goal. It uses measured figures: your audit ratings, bake-off scores, `runs/stats.json`, and scikit-learn's estimates where few runs exist. The Budget Governor checks the caps for today in your time zone (tzdata). The data class gate removes every cloud plan from `local_only` work. Here the winner is the local model.
7. **Run it (LiteLLM, vLLM, the local model).** The executor sends the prompt to LiteLLM with the key of the task's data class. LiteLLM passes it to vLLM, which runs Qwen2.5-1.5B on the GPU with the JSON shape enforced. On the way, LiteLLM sends a trace to Langfuse and counts to Prometheus; the GPU exporter reports the card; Grafana shows it.
8. **Check it (the verifiers).** **[checks]** Code first removes the `links` key the small model adds anyway. Then the checks run: valid JSON, the required keys, three to five key points, a title that appears in the e-mail, and links that appear in the e-mail (`orchestrator/verifiers.py`). If a check fails, the local model tries again (up to three samples).
9. **Go up only if needed (Claude Code, or the API when on).** **[escalation]** If the local answers still fail and the data class allows the cloud, the planner takes the next plan: the cheapest Claude model at the lowest effort, run as `claude -p` in the container with `--model` and `--effort`. If the API tier is on, the Claude API through LiteLLM may be cheaper and is compared (`routing.claude_route`). A cloud step that would break a cap, or that needs an approval nobody gave, is not run, and the item is set aside with the reason. (For a single task handed in with `./lfo submit`, Prefect instead pauses the run until you approve on the web page or with `./lfo approve`.) The cloud answer goes through the same checks. Work that must stay local is set aside for you instead.
10. **Record it (PostgreSQL, files).** The output is saved under `runs/bulk/<job>/items/`, a `plan_trace` row goes into PostgreSQL through psycopg, and the spend ledger is charged.
11. **Learn from it (web page, timers, scikit-learn).** You rate a sample on the web page (Flask and waitress) or with `./lfo audit`. At night the systemd timers run `stats-refresh` (your ratings and the traces become the planner's figures), `canary` and `learn` (scikit-learn). On Monday the weekly report reads Prometheus. The next job starts from better numbers.

In the real run, every one of the 1,716 e-mails ran on the local model with no online tokens: 1,682 passed the checks and 34 were set aside for review. A 20-item rating of the same route suggests about 80% are truly correct, which is why the audit (step 11) matters.

**A chat question, for contrast.** In Open WebUI, a normal question goes straight to LiteLLM with the `local_only` key and on to vLLM; the planner is not involved. The filter plug-in sends a MiniLM embedding of your message to the API, which may suggest Pin, Not yet or Aside. A message starting with `#task` goes to the API and becomes a Prefect job, following steps 3 to 11. Another app such as AnythingLLM can instead call `/v1/chat/completions` on the API (models `lfo-local`, `lfo-cloud`), and then every question does go through the planner, the checks and the caps.

---

## Appendix: the tools in depth

Each entry has four parts: **What it is**, **What it does here**, **Why it was chosen**, and **What else it can be used for**. Reasons come from `docs/ARCHITECTURE.md` sections 6 and 9, the plans in `docs/plans/` and `HANDOVER.md`. Where nothing was recorded, the entry says so.

### A.1 Prefect

**What it is.** Prefect is an open-source workflow engine for Python. You write ordinary Python functions and mark them as a "flow"; Prefect then runs them, retries failed steps, keeps a record of every run, and shows it all in a web page. It can limit how many runs use a shared thing at once (a "concurrency limit"), and it can pause a run and wait, even for days, until a person gives an answer. A small server keeps the records; "workers" pick up runs and execute them.

**What it does here.**
- The server (`prefect-server`, page on :4200) keeps its records in PostgreSQL. A one-shot `prefect-migrate` container prepares the database first, because the server once started with a half-made schema.
- The worker runs inside the `control-plane` container on the `local` process pool. `./lfo setup` registers the deployment `orchestrate/default` and creates the limits `lane-interactive`, `lane-batch` and `gpu-0`.
- `./lfo submit` and `./lfo submit-bulk` start flow runs (`orchestrator/flows.py`). A bulk job is one flow run with its items inside, not thousands of runs.
- A plan that needs approval suspends the run. `./lfo approve`, `./lfo reject` or the web page's Approvals screen resume it with your note. A suspended run survives restarts for up to seven days.
- Host jobs that swap the GPU (`LFO_ON_HOST=1 ./lfo bulk-run`) take the same `gpu-0` lease.
- The timer `lfo-mode-refresh` re-applies the day or night lane limits every 15 minutes.

**Why it was chosen.** Temporal was the rejected alternative. A one-hour spike (`spikes/prefect_spike.py`) proved the three things this project needs: an approval pause with typed input, concurrency limits that serialise GPU work, and a suspended run that resumes after a server restart. Temporal would have added a heavier engine without a shown need (`docs/ARCHITECTURE.md` section 9). An approval as a suspended flow run beat a blocking prompt or a polling loop, because it releases its process and its GPU lease. Prefect's own schedules were rejected for nightly jobs in favour of systemd timers (see A.20). Known risk, recorded in the plan: Prefect marks pause-for-input as experimental, so versions are pinned.

**What else it can be used for.** Nightly data pipelines (download, clean, load into a database); scheduled reports; web scraping with retries; machine learning training runs with a record of each attempt; any script you now run by hand that should retry and tell you when it failed.

### A.2 LiteLLM

**What it is.** LiteLLM is an open-source gateway (a "proxy") for AI models. Every program talks to it in the OpenAI request format, and LiteLLM translates to whatever the real model needs: a local server, Anthropic, OpenAI and many others. It issues "virtual keys", each allowed only certain models and optionally a spending budget. It can retry, fall back to another model, log every call and export metrics.

**What it does here.**
- Runs as `litellm` on :4000; its image is pinned by digest.
- Its configuration `docker/litellm/config.yaml` is generated from `config/models.yaml` (`./lfo litellm-config`); the self-test fails if it is stale. `drop_params: false` makes an unsupported parameter fail loudly instead of being silently dropped.
- `./lfo gateway keys` creates three virtual keys: `lfo-local-only`, `lfo-cloud-allowed` and `lfo-cloud-after-approval`. The local-only key lists only local models, so a local-only task cannot reach a cloud model even through a bug in the router (`orchestrator/gateway.py`). Open WebUI uses the local-only key.
- It passes the enforced JSON shape (`response_format`) to vLLM and the effort level (`reasoning_effort`) to the API models.
- It sends traces to Langfuse (`langfuse_otel`) and metrics to Prometheus.
- `lfo api-tier enable` regenerates its configuration with the API models, restarts it and updates the cloud keys.

**Why it was chosen.** The plan made it the one door for all model calls. The recorded decision is about how it is used: its keys are the privacy gate, rejecting "router-only enforcement", because a key with no cloud models cannot leak while a routing rule can be wrong (`docs/ARCHITECTURE.md` sections 6 and 9). The build plan adopted it for fallbacks, budgets, rate limits and caching rather than building those. The OpenTelemetry callback replaced the legacy Langfuse callback, which Langfuse v4 rejects. Other gateways as alternatives: not recorded.

**What else it can be used for.** Giving every app in a household or small team its own key with a monthly budget; switching an app from one AI provider to another without changing the app; putting local models and cloud models behind one address for tools such as AnythingLLM or a coding assistant; logging all AI use in one place.

### A.3 vLLM

**What it is.** vLLM is an open-source program that serves open AI models on graphics cards. It is known for speed when many requests arrive together: it batches them continuously and manages the card's memory carefully. It answers in the OpenAI request format. It can reuse the work already done on a repeated start of a prompt ("prefix caching"), force answers into a given structure such as a JSON schema, and split one large model across several cards.

**What it does here.**
- Runs as `vllm` (profile `gpu`) on :8002 with the model named in `.env` `VLLM_MODEL`, and `--enable-prefix-caching`.
- On the RTX 2060 it needs `VLLM_DTYPE=half`, a memory fraction of 0.65, a 4096-token window and `--enforce-eager`. `serving.max_model_len` in `config/settings.yaml` must match.
- Measured on this machine: about 138 s to become healthy with the model cached, about 2 s for a 60-token answer, 4.5 GB of the 6 GB card in use. The prefix cache saved 20% of prompt tokens; enforcing JSON added about 1.5 s per item and did not change validity on that test.
- `orchestrator/residency.py` stops it before a tool that needs the whole card and starts it again after, timing both.
- On the three-GPU machine, `docker/compose.build1.yaml` adds `vllm-l1` for a 27 B-class model across the NVLink pair.

**Why it was chosen.** The plan lists it as the pre-built GPU server for batching, prefix caching and tensor parallelism across the NVLink pair of the planned machine. The research added that on local hardware the cost of a token depends mostly on how full each batch is, so the scheduler feeding a batching server is the main cost lever (`docs/ARCHITECTURE.md` section 10). Alternatives rejected for the L0 and L1 tiers: not recorded. llama.cpp is kept for the future heavy tier, where a large model must spill into ordinary memory.

**What else it can be used for.** Serving a private chat model for a family or office; running a coding model for an editor; bulk classification or extraction over thousands of documents overnight; serving an embedding model for a search system; testing several open models behind the same API.

### A.4 The local model: Qwen2.5-1.5B-Instruct

**What it is.** A small open-weights language model from Alibaba's Qwen team, tuned to follow instructions. "1.5B" means about 1.5 billion parameters; it is small enough for a 6 GB card and fast, but weak at long or subtle writing.

**What it does here.**
- Tier L0, row `local-l0-placeholder` in `config/models.yaml`, with a 32,768-token context in the registry (4,096 on this card).
- It is the first worker tried for checkable work: config files, newsletter summaries, chat turns, and the optional boundary check of the Context Manager.
- Results that shaped the design: on newsletters it adds a `links` key whatever the prompt says (so code removes it); decomposed and cleaned, it was correct on 16 of 20 test e-mails at 0.008, against 20 of 20 at 15.19 for cloud-only. On the full run, 1,682 of 1,716 passed the checks.
- `canary` and the golden sets catch a silent change of this model.

**Why it was chosen.** It is a placeholder: the largest sensible instruct model that fits the development card (`.env.example`, `config/models.yaml`). The real L0 and L1 models are to be chosen by a bake-off on the three-GPU machine. Other placeholder candidates: not recorded.

**What else it can be used for.** Short summaries and classification on a laptop; tagging or sorting e-mails; extracting fields into JSON; a fast first draft that a bigger model checks; experiments where many quick calls matter more than depth.

### A.5 Claude Code and `claude -p`

**What it is.** Claude Code is Anthropic's AI assistant for the terminal. Interactively it reads and edits files, runs commands and plans work. With `-p` ("print mode") it takes one prompt, works on it without asking questions, prints the answer and exits, which makes it usable from scripts. With `--output-format json` it also reports tokens and a list-price cost. It runs on a Claude subscription, so its calls cost no money per call; they count against the subscription's usage limits.

**What it does here.**
- The control-plane image installs `@anthropic-ai/claude-code@2.1.269` (`docker/Dockerfile.control-plane`). Your `~/.claude` and `~/.claude.json` are mounted in, so it uses your login; nothing is baked into the image.
- `orchestrator/claude_code.py` runs `claude -p PROMPT --output-format json --max-turns N --model MODEL --effort LEVEL`. The model and effort are always passed, so your own default model never decides what the orchestrator runs.
- Four model rows: `claude-code-haiku`, `-sonnet`, `-opus`, `-fable`. The planner tries the cheapest first and one more model after a failed check (`routing.max_model_steps_per_tier`).
- Effort levels: `low` to `max` as each row lists; `ultracode` is max effort plus the `ultracode` keyword and the Workflow tool, with up to 60 turns and an hour, used only when you tag a task `#ultracode` or a critical task's kind of work allows it, and always after your approval (`orchestrator/effort.py`). Not yet tried live.
- Cost is simulated at list price. Each call carries about 36,000 tokens of the agent's own context in the container (`cost.c2_overhead_tokens`), about 94,000 on the host, so host cloud calls are sent through the container (`execution.c2_via_container`).
- Its "session limit" sentence is recognised as a refusal and trips the circuit breaker.
- Other users: `jobs run decompose-propose`, GEPA's reflecting model (`evaluation.reflection_model`, default Sonnet), and `lfo-cloud` on the chat endpoint for cloud-permitted questions.

**Why it was chosen.** The owner already pays for the subscription, while the API costs money per call; so the frontier tier started on the subscription with the API optional (`docs/ARCHITECTURE.md` section 6; plan decision 2). Later every cloud model got two routes, API and CLI, ranked by the same planner, rejecting "API only" and "subscription only" (section 9). Running it in the container rather than on the host was measured cheaper, because the container does not load the drive's `CLAUDE.md` files. `--bare` mode was tried and rejected for the subscription, because it accepts only API-key login. The Claude Agent SDK was listed in the plan; why only the CLI is used: not recorded.

**What else it can be used for.** Building and fixing software in a terminal; reviewing a change before a commit; writing or updating documentation; one-shot scripted jobs such as "summarise today's log file" from a shell script or a git hook; exploring an unfamiliar codebase.

### A.6 Codex and `codex exec`

**What it is.** Codex is OpenAI's open-source AI assistant for the terminal, the counterpart of Claude Code. `codex exec` runs one prompt without interaction and can print its progress as JSON events. It can log in with a ChatGPT subscription instead of an API key.

**What it does here.**
- The control-plane image installs `@openai/codex@0.154.0`; `~/.codex` is mounted in, and `install.sh` creates that folder so Docker does not make it root-owned.
- `orchestrator/codex_cli.py` runs `codex exec --json --skip-git-repo-check --ephemeral -s read-only -C FOLDER -o ANSWER_FILE -m MODEL -c model_reasoning_effort="LEVEL" -`, with the prompt on standard input. Read-only means it cannot change files; ephemeral means no session files pile up.
- Four rows, all `dormant`: GPT-5.6 Luna, Terra, Sol and GPT-6 Astra. `./lfo codex status | enable | disable` switches the route; `enable` makes a test call.
- `routing.openai_route` decides between Codex and the OpenAI API when both are on. Ultracode does not exist on Codex.
- Tested with stand-ins and in a throwaway container (flags and event shapes); never with a real subscription.

**Why it was chosen.** So that OpenAI models, like Claude, can run without an API key: the paid API stays optional for both providers (`orchestrator/codex_cli.py`; `docs/ARCHITECTURE.md` section 6). It stays off by the owner's decision; whether OpenAI models may receive cloud-permitted work at all is an open decision in `HANDOVER.md`.

**What else it can be used for.** Coding help in a terminal for ChatGPT subscribers; scripted code review; generating tests; a second opinion from a different model family on a design or a bug.

### A.7 The Claude API and the OpenAI API, with Message Batches

**What they are.** The APIs are the pay-per-use way for a program to call Claude or GPT models directly. Each call is billed by the tokens it sends and receives. Unlike a CLI agent, an API call carries only its own prompt, so a short question is cheap. Anthropic's **Message Batches** accepts many requests in one go, answers them within 24 hours (most within an hour) and bills them at half price. OpenAI has a similar batch service; it is not used here.

**What they do here.**
- Tier C1. Rows `anthropic-haiku-4-5`, `anthropic-sonnet-5`, `anthropic-opus-5`, `anthropic-fable-5-1` and four `openai-*` rows in `config/models.yaml`, all `dormant`, reached through LiteLLM.
- **Built and switched off.** `LFO_ON_HOST=1 ./lfo api-tier enable` (needs `ANTHROPIC_API_KEY` in `.env`) activates the Claude rows, regenerates the gateway settings, restarts LiteLLM, updates the cloud keys and makes a one-token test call (`orchestrator/apitier.py`). OpenAI needs `--provider openai` and `OPENAI_API_KEY`, and stays off by the owner's decision.
- When on: the planner compares the API with `claude -p` at each cloud step (`routing.claude_route: auto`); `./lfo jobs run judge JOB 25` has Haiku rate audit samples (`orchestrator/judge.py`, `audit.judge_model`), and `jobs run judge-agreement` measures how often it agrees with you.
- **Message Batches:** `./lfo batch submit JOB MODEL [N] [--effort LEVEL]`, `batch status`, `batch collect` (`orchestrator/batches.py`). The client calls Anthropic's batch address directly, not through LiteLLM. It refuses `local_only` jobs, checks the caps against the estimate first, runs the normal checks on every answer, and leaves unanswered items pending and unbilled.
- The caps and `./lfo spend` treat API spend like simulated subscription spend.

**Why they were chosen.** Short calls are far cheaper by the API than through an agent's 36,000-token context, and Batches halve the price again for work that can wait (`docs/ARCHITECTURE.md` sections 6 and 10). They are off because they cost real money per call; the owner will add a key later. The plan had Batches go through LiteLLM's Anthropic pass-through; why the built client calls the API directly: not recorded.

**What else they can be used for.** Adding AI features to your own apps; nightly classification or summarising of large collections at batch prices; an "AI judge" that grades outputs; any automation that needs a model without a person at a terminal.

### A.8 Open WebUI, with the MiniLM embedding model

**What it is.** Open WebUI is a self-hosted chat website, similar to the ChatGPT page, that talks to your own models through the OpenAI request format or Ollama. It keeps chat history, supports documents and search, and can be extended with Python "functions": filters that see each message before and after the model, and actions that add buttons under a reply. It ships with a small embedding model, `sentence-transformers/all-MiniLM-L6-v2`, which turns text into 384 numbers so that similar meanings get similar numbers.

**What it does here.**
- Runs as `open-webui` 0.9.2 on :3000, talking to LiteLLM with the `local_only` key. The admin account comes from `.env` on first start.
- `./lfo webui-install` loads three plug-ins from `openwebui/`:
  - `lfo_context_filter.py` embeds each of your messages with MiniLM on the CPU and sends it to the API (`/context/turn`). `orchestrator/context.py` compares it with the start and the recent turns of the topic and signals drift only when it persists.
  - `lfo_topic_actions.py` adds Pin, Not yet and Aside. Pin writes a handover, links it in a topic index and opens a new chat from a seed of under 1,000 tokens.
  - `lfo_tags_filter.py` turns a message starting with `#task` into a job through `/tasks/from-text`.
- `jobs run context-eval` measures detection with the same model (`orchestrator/context_eval.py`). Result: handover recall 5 of 5 on 10 of 11 handovers, but detection misses about half of real topic changes at the chosen low interruption rate.

**Why it was chosen.** The plan made it the chat interface and the host for the Context Manager plug-ins; its filter and action functions were verified to do what those plug-ins need (`docs/plans/Handover-Local-First-Orchestrator-Session-1.md`). MiniLM was used because Open WebUI already carries it, so detection needs no GPU and no download (`orchestrator/context.py`). A stronger embedding model on the bigger machine is the planned fix for the detection miss. Other chat front ends as alternatives: not recorded.

**What else it can be used for.** A private ChatGPT-style page for a household; chatting with your own documents; comparing several models side by side; custom buttons and filters, for example to strip personal data before a message reaches a model.

### A.9 PostgreSQL

**What it is.** PostgreSQL is a mature open-source database. It stores data in tables, keeps it safe when the power fails, lets many programs read and write at once, and answers questions in SQL.

**What it does here.**
- Runs as `postgres` 16.14, data in `docker/data/postgres`, published on loopback port 15432 so the host's Python can reach it; containers use `postgres:5432`.
- One database is shared by Prefect (its runs and limits), LiteLLM (virtual keys and spend log) and the orchestrator's `plan_trace` table (`orchestrator/plan_trace.py`): one row per task with the plan, cost, tokens, time and check results. The Statistics Store and the scikit-learn predictors are built from those rows.
- A one-shot `langfuse-db` container creates a separate `langfuse` database in the same server.
- If PostgreSQL is not reachable, trace rows go to `runs/plan_trace.jsonl` instead.

**Why it was chosen.** The plan lists it as the pre-built backend for Prefect and the orchestrator's state; Prefect, LiteLLM and Langfuse all support it, so one server serves all four. Alternatives: not recorded.

**What else it can be used for.** The database behind almost any web app; a personal data warehouse for finances or reading logs; storing sensor readings; with the pgvector add-on, a search index for AI retrieval.

### A.10 Langfuse, with ClickHouse, MinIO and Redis

**What it is.** Langfuse is an open-source "LLM engineering" platform. It records each AI call as a trace (prompt, answer, tokens, cost, time), lets you search and compare them, attach scores, keep datasets of examples and manage prompts. Version 4 stores its events in **ClickHouse** (a very fast database for counting and summing large tables), large payloads in **MinIO** (a file store that speaks the Amazon S3 protocol), uses **Redis** (a memory-based store) as its work queue and cache, and keeps accounts in PostgreSQL.

**What it does here.**
- `langfuse-web` (:3002) and `langfuse-worker` 4.35.0, with `clickhouse` 25.12.11.4, `minio` (pinned by digest; its free registry has no version tags; :9092) and `redis` 7.4.11, all in profile `obs`.
- The first start creates an organisation, a project with fixed keys and one login from `.env`, so LiteLLM can send traces with no manual step.
- LiteLLM sends every gateway call (the local model, and API models when on) through the `langfuse_otel` callback. Switch it off with `observability.litellm_langfuse_callbacks`.
- Claude Code and Codex calls do not pass the gateway; their record is `plan_trace`.
- Gotcha: Langfuse v4's older public traces API lists nothing; read the page or ClickHouse.

**Why it was chosen.** The build plan adopted it for traces, scores and datasets rather than building a trace store. It is fed through OpenTelemetry because Langfuse v4 rejects the legacy ingestion LiteLLM's classic callback used (`docs/ARCHITECTURE.md` section 9). Named Docker volumes were chosen over bind mounts for its helpers, because a Docker-made bind mount is root-owned and these images run unprivileged. Alternatives to Langfuse: not recorded.

**What else it can be used for.** Debugging a chatbot by reading exactly what it was sent; tracking AI spend per user or feature; building test datasets from real conversations; comparing two prompt versions with scores. ClickHouse, MinIO and Redis are each widely used on their own: analytics dashboards, a private file store for backups, and caches or queues for web apps.

### A.11 Prometheus, Grafana and the GPU exporter

**What they are.** **Prometheus** is an open-source metrics system: every few seconds it asks programs for their current numbers and stores them as time series, which you can query. **Grafana** is an open-source dashboard tool that draws those series as graphs. **nvidia_gpu_exporter** is a small open-source program that runs `nvidia-smi` and presents the card's load, memory, temperature and power in the format Prometheus reads.

**What they do here.**
- `prometheus` 2.55.1 (:9090) scrapes `gpu-exporter:9835`, `vllm:8000` and `litellm:4000` (`docker/prometheus/`).
- `grafana` 11.3.0 (:3004) is provisioned with its data source and the GPU dashboard `docker/grafana/provisioning/dashboards/gpu.json`.
- `gpu-exporter` 1.2.1 has an explicit field list, because driver 580's field names made this version crash at start.
- `./lfo jobs run weekly-report` asks Prometheus for the week's GPU use (KPI: at least 60% while work is queued).
- LiteLLM's metrics need `require_auth_for_metrics_endpoint: false` and the `prometheus` callback.

**Why they were chosen.** The plan lists Prometheus and Grafana as the pre-built metrics and dashboards; alternatives were not recorded. For the exporter the plan asked to check first whether NVIDIA's own DCGM exporter supports GeForce cards; it does not officially, so the nvidia-smi based exporter was chosen (`docker/compose.yaml` comment). Named volumes replaced bind mounts after Prometheus crashed on a root-owned folder.

**What else they can be used for.** Watching a home server's disk, memory and temperature; alerts when a backup or website stops; graphs of internet speed, solar output or room temperature; watching a gaming PC's GPU.

### A.12 Pydantic

**What it is.** Pydantic is a Python library that checks data against a described shape. You describe the fields and their types once; Pydantic then rejects wrong data with a clear message, converts what it safely can, and can write the description out as a JSON Schema that other programs read.

**What it does here.**
- `orchestrator/taskspec.py` defines the TaskSpec: task type, data class, value class, objective, constraints, lane, overrides. `./lfo schema` writes its schema to `schema/taskspec-v0.json`; the self-test fails if that file is stale.
- The registries are Pydantic models too: models (`models.py`), tools and their contracts (`tools.py`), hardware profiles, the Capability Matrix, templates, decompositions and reminders. So a typo in a YAML file fails at load time, not in the middle of a job.
- `claude_code.py` parses Claude Code's JSON result into a checked object.

**Why it was chosen.** The build plan names "Python, Pydantic" for the parts built in-house (TaskSpec, Data Class Gate, intake statistics). Alternatives: not recorded.

**What else it can be used for.** Checking settings files for any program; validating data arriving at a web API (FastAPI is built on it); reading messy CSV or JSON exports safely; defining the structured output you want from an AI model.

### A.13 Flask and waitress

**What they are.** **Flask** is a small, long-established Python toolkit for web pages: you map an address such as `/jobs` to a Python function, and it fills an HTML template with the result. **waitress** is a web server written entirely in Python that runs such apps reliably for real use, without a compiler or extra system software, on Linux, macOS and Windows.

**What they do here.**
- `orchestrator/web/__init__.py` builds the page with Flask: login (from `.env`), home (spend against caps, breaker, mode, reminders, recent jobs, review count), settings with a control per setting and validated saves, models, tools with the adviser's suggestions, approvals, jobs with the audit rating screen, task view with EXPLAIN and the corrections form, reports, topics. Every form carries a CSRF token.
- `./lfo web --port 4101` serves it with waitress (four threads). Compose service `web`, bound to `BIND_ADDR`.
- Styled with your skins project's themes (`skins`) when present, with a plain fallback.

**Why they were chosen.** The decision was a small server-rendered web page, rejecting an installed application and a JavaScript build toolchain: one language, one environment, reachable from any device on the tailnet (`docs/ARCHITECTURE.md` section 9; `docs/plans/Optimisation-Problem-Definition.md`). The plan recommended "FastAPI or Flask with templates" and left the pick to build time; why Flask over FastAPI, and why waitress: not recorded.

**What else they can be used for.** A small dashboard for a home server; a form that collects entries into a file or database; an internal tool for a club or office; a quick page in front of any Python script so others can use it without a terminal.

### Three words used in A.14 to A.16

- **Golden set:** a fixed list of example inputs for one kind of work, with a way to score an output. Kept in `config/golden/<task type>/`; shipped for config files (12), newsletter summaries (50) and handwriting lines (50).
- **Bake-off:** running every candidate plan (model, effort level, samples) on a golden set and picking a winner per goal by a cautious lower bound, not the average (`./lfo jobs run bake-off`).
- **Golden refresh:** re-running the winners after a model or prompt change to see whether things got better, worse or did not detectably change (`./lfo jobs run golden-refresh`).

All three, with the commands, are in `docs/USER_GUIDE.md` section 3.2, under "Measuring and tuning on reference examples".

### A.14 scikit-learn

**What it is.** scikit-learn is the standard open-source Python library for classic machine learning: methods that learn patterns from tables of numbers, such as regression (predicting a number), classification and clustering. It needs no GPU and is known for reliable, well-tested implementations.

**What it does here.**
- `./lfo jobs run learn` (`orchestrator/learn.py`, nightly by the `lfo-learn` timer at 04:30) predicts three things for a planned task: cost, time and answer length, each with a range (10th, 50th and 90th percentile).
- The baseline is the plain percentile table from `stats-refresh`. Four scikit-learn candidates compete with it: gradient boosting with quantile loss (`HistGradientBoostingRegressor`), Bayesian ridge regression, k-nearest neighbours, and a random forest with split-conformal ranges.
- They are trained on the older 80% of `plan_trace` rows and scored on the newest 20%. A candidate is used only if it beats the table and its ranges cover the truth about as often as they claim. The planner then uses it only for cells with fewer than 20 runs, and says so in EXPLAIN. On 662 real traces, k-nearest neighbours won all three.
- The benchmark is saved in `runs/learn/benchmark.json` and shown on the web page's Reports.
- Unlike GEPA and Optuna, it learns from past runs (`plan_trace`), not from a golden set.

**Why it was chosen.** The decision was cost learning by regression with prediction ranges, rejecting a language model that estimates costs and percentile tables alone: the planner needs medians, 90th percentiles and spreads, a regressor can pool across similar cells for unseen models, and a language model has no advantage on numbers (`docs/ARCHITECTURE.md` section 9). The definition named scikit-learn's gradient boosting or LightGBM as options; the built code uses scikit-learn for all four candidates. Why not LightGBM: not recorded.

**What else it can be used for.** Predicting household energy use from the weather; sorting e-mails or documents into folders from past examples; spotting unusual bank transactions; grouping customers or books by similarity; the "small classifier trained on past labels" the tool catalogue suggests instead of paying a language model.

### A.15 GEPA

**What it is.** GEPA ("Genetic-Pareto") is a method and open-source library for improving the prompts of AI programs, from Agrawal and others, 2025 ("GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning"). It runs the current prompt on examples, lets a strong model read what went wrong in words, and has it propose a better prompt. It keeps every candidate that is best on at least one example (a "Pareto front") and combines their lessons. Its authors report it needs a few hundred evaluations where reinforcement learning needs thousands, and works from few examples.

**What it does here.**
- `./lfo jobs run prompt-optimise newsletter_summary [--reflector MODEL] [--calls N]` (`orchestrator/tuning.py`) uses `gepa` 0.1.4 directly.
- It splits the task type's golden set 60/20/20 (train, validation, test) with a fixed seed. It scores three contestants: the current template, the template with up to three worked examples, and GEPA's evolved version of the template's fixed opening text ("static prefix").
- The reflecting model is `evaluation.reflection_model` (Sonnet by `claude -p`). Because it reads the golden inputs, a cloud reflector requires cloud-permitted items. Its spend counts against `evaluation.max_spend`; `evaluation.gepa_max_metric_calls` (80) limits evaluations. Local model calls cost nothing.
- The winner is judged on the held-back test fifth with a paired sign test, and written as a proposal to `runs/proposals/`. **Nothing is applied by itself.**
- Verified with stand-in runners; not yet run against the real local model.

**Why it was chosen.** The build plan adopted DSPy's GEPA for prompt tuning of the highest-volume task type. The built decision uses the standalone library instead, rejecting the full DSPy framework and a hand-written reflection loop: it is the same method without DSPy's dependency stack, and a packaged tool beats a clever custom one (`docs/ARCHITECTURE.md` section 9). Held-back examples decide, because a prompt tuned and scored on the same examples always looks better (section 6). The research notes rank it as the optimiser most worth using at this data scale, and warn that it needs rich failure text and a strong reflecting model.

**What else it can be used for.** Tuning the prompt of any AI step with a score: extraction, classification, summaries, code generation; improving an agent's instructions from its failed runs; tuning a system prompt for a customer-service bot against real past questions.

### A.16 Optuna

**What it is.** Optuna is an open-source library for finding good settings with as few tries as possible. You say which numbers may vary and within what range, and give a function that scores one try. Its default method, TPE (Tree-structured Parzen Estimator), learns from earlier tries which regions look promising and tries there next, instead of testing every combination.

**What it does here.**
- `./lfo jobs run knob-tune config/tuning/newsletter-output-cap.yaml` (`orchestrator/tuning.py`) runs one Optuna study with the TPE sampler, seed 0.
- A study file names up to four numeric knobs (a setting key or a template field), the number of trials and the held-out items. The example varies `template.max_output_tokens` from 200 to 900 in steps of 50 over 12 trials, with 15 held-out items.
- Trials are scored on the tuning items; the best is then compared with the current values on the held-out items.
- It refuses to tune a knob that sets the very checks producing the score, because loosening a check would look like an improvement.
- The result is a proposal in `runs/proposals/`; nothing is applied. Verified with stand-in runners; not yet run against the real local model.

**Why it was chosen.** The problem definition assigns "a handful of continuous knobs" to Bayesian optimisation against the golden set, with Optuna named, because evaluations are expensive and noisy (`docs/plans/Optimisation-Problem-Definition.md`). The decision rejected grid search and tuning on all items (`docs/ARCHITECTURE.md` section 9).

**What else it can be used for.** Tuning a machine learning model's settings; finding the best chunk size and number of retrieved passages for a document search system; tuning a trading or scheduling rule on past data; picking compression or encoding settings for media files.

### A.17 Docker and Docker Compose, with the NVIDIA container toolkit

**What it is.** Docker packages a program with everything it needs into an "image" and runs it as an isolated "container", so it behaves the same on any machine and does not clutter the host. Docker Compose describes a set of containers, their settings, ports, storage and start order in one YAML file, and starts or stops them together. The NVIDIA container toolkit lets containers use an NVIDIA graphics card.

**What it does here.**
- `docker/compose.yaml` defines the stack `local-first-orchestrator`: core services always, `gpu` for vLLM, `obs` for dashboards and traces. `docker/compose.build1.yaml` adds the three-GPU machine.
- Every image is pinned to an exact version, or by digest where no version exists (LiteLLM, MinIO); upgrading is a deliberate edit in its own commit.
- `docker/Dockerfile.control-plane` builds this project's own image: Python 3.12.11-slim, the Docker CLI and Compose plugin (so the `compose_config` check can validate generated Compose files without any Docker socket), Node.js with the pinned Claude Code and Codex CLIs, and `requirements.txt`. The project folder is mounted at `/app`, so the host and the container run the same files. The same image runs `control-plane`, `api` and `web`, as your user.
- The drive is mounted read-only (`LFO_TOOLS_ROOT`) so jobs can read your tools' outputs.
- Health checks let each service wait for the ones it needs.

**Why it was chosen.** The plan requires reproducible deployment with Docker Compose, configuration in git and secrets in `.env` (NFR-02). The control plane runs in a container with the project mounted, rejecting host-only and code copied into the image: both paths run the same files, and another machine needs only the image, a hardware profile and `.env` (`docs/ARCHITECTURE.md` section 9). Running every service as a container keeps the host down to the venv and the images.

**What else it can be used for.** Running self-hosted apps (a photo library, a password manager, a media server) with one file each; trying software without installing it; giving every project its own versions of databases; moving a whole setup to a new machine by copying a folder.

### A.18 git

**What it is.** **git** records every change to a project's files as a "commit" with a message, so you can see what changed, when and why, and go back.

**What it does here.**
- This project is its own git repository on branch `main`, on this machine only: it has no remote. The nightly drive backup copies its `.git` with the files, which is what protects the history.
- The release tooling (`orchestrator/release.py`, `config/release.yaml`) builds a public copy from the tracked files of `HEAD`, as a new one-commit repository with a pre-push hook that refuses. `bin/rookie-test.sh` clones that copy into an empty home folder, installs it and runs the self-test.
- `.env` holds every password and key and is gitignored: never commit or push it. A release never contains it either: `orchestrator/release.py` leaves out every `.env` whatever `config/release.yaml` says, and the release scan refuses any `.env` value it finds. The rookie test runs on the release, so it still proves that `install.sh` creates `.env` from `.env.example`.

**Why it was chosen.** git per project is the drive standard. A release is a fresh copy rather than a rewritten history, because history rewrites are destructive and a copy built from tracked files cannot contain `.env` or run data (`docs/ARCHITECTURE.md` section 9).

**What was removed.** The plan listed "Forgejo and Actions runner" as an optional component, "local git hosting and CI" (`docs/plans/Local-First-Orchestrator-Plan.md`). A private Forgejo server hosted this repository from 11 to 13 September 2026. It was removed at the owner's request: it hosted this one repository, no automated checks ran on it, no code used it, and it added no safety, because its data sat on the same disk and in the same nightly backup as the project's own `.git`.

**What else it can be used for.** Versioning writing, notes or configuration files, not only code; seeing exactly what changed in a settings file before something broke.

### A.19 Tailscale

**What it is.** Tailscale builds a private network ("tailnet") between your own devices over the internet, using WireGuard encryption. Each device gets a stable private address; devices reach each other as if on one home network, without opening ports on your router.

**What it does here.**
- Nothing by default: every service binds to 127.0.0.1 (`BIND_ADDR` in `.env`), which is complete on its own.
- To reach the chat, the web page, the API or the dashboards from your other devices, set `BIND_ADDR` to this machine's Tailscale address (`tailscale ip -4`) and run `up -d`.
- The logins stay on: the web page login, the API token and the Open WebUI account still apply. A tailnet is not a login. `BIND_ADDR` must never be `0.0.0.0`.
- Tailscale's identity is deliberately not backed up; a restored machine signs in again.

**Why it was chosen.** It is the drive's standard for reaching services across devices, and the standard requires every project to work both with and without it (`/opt/projects/CLAUDE.md` section 3). Alternatives: not recorded for this project.

**What else it can be used for.** Reaching a home server or NAS from a phone while away; remote desktop to your own PC; sharing one service with a friend without exposing it to the internet; connecting a cloud server to your home machines privately.

### A.20 systemd user timers

**What it is.** systemd is the part of Linux that starts and supervises services. A "timer" tells it to run a service at set times. User timers run as you, without administrator rights. With `Persistent=true`, a run missed while the machine was off or asleep happens at the next start.

**What it does here.**
- `./install.sh --timers` renders `systemd/*.service.in` with this folder's path, copies them and the `.timer` files to `~/.config/systemd/user/`, and enables five timers:

| Timer | When | What it runs |
|---|---|---|
| `lfo-stats-refresh` | 03:50 | Rebuilds the Statistics Store from `plan_trace` and your audit ratings |
| `lfo-canary` | 04:10 | Re-runs the golden items and flags a silently changed model |
| `lfo-learn` | 04:30 | The scikit-learn benchmark and predictors (A.14) |
| `lfo-mode-refresh` | every 15 minutes | Applies the day or night lane limits in Prefect |
| `lfo-weekly-report` | Mondays 06:00 | The weekly report, then the tool adviser |

- Each service runs `bin/lfo-nightly-job.sh JOB`, which runs the job inside the control plane, logs to `/opt/projects/ops/logs/lfo-<job>.log` and reports through the drive's job-status files; `ops/check-jobs.sh` complains at login if a job failed or went stale.
- Check them with `systemctl --user list-timers | grep lfo`.

**Why it was chosen.** Nightly jobs as systemd user timers, rejecting cron and Prefect schedules: it is the drive standard, with persistent timers reporting through one job-status mechanism that the shell checks at login (`docs/ARCHITECTURE.md` section 9). The drive standard banned cron after a cron `@reboot` job unmounted the encrypted home folder during boot on 7 September 2026 (`/opt/projects/CLAUDE.md` section 3).

**What else it can be used for.** Nightly backups; cleaning old downloads; renewing certificates; syncing a folder to another disk; a daily reminder script; anything you now start by hand at the same time every day.
