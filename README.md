# Local-First Orchestrator

Sending every AI task to a big cloud model wastes money and sends private material off the machine. This project runs each task on your own machine when a local model is good enough, checks the result, and uses Claude or OpenAI models only when it must.

One system takes every AI task, decides how to run it (which local or cloud tier, how many samples, which verifier, how to batch and cache), runs the cheapest plan that meets the user's stated objective under budget, deadline and data-class constraints, and learns from what actually happened. Cloud models (Claude by the API or `claude -p`; OpenAI by the API or `codex exec`) are used only where local capability is not enough.

**Status (13 September 2026):** every feature planned for version 1 is built: milestones M0 to M6 (foundations, the core loop, bulk jobs, the first real workload with audit, the chat Context Manager, the web page, learning), the API tier and the Codex route (tested with stand-ins until a key or subscription exists), the Evaluation Suite jobs, the Build 1 scheduling pieces, and the release tooling. What remains needs something outside the software: an API key, a ChatGPT subscription, the three-GPU machine, and the owner's ratings; `HANDOVER.md` lists it. Readers: `docs/ARCHITECTURE.md` (why and what, non-technical), `docs/USER_GUIDE.md` (how to use), `HANDOVER.md` (for an AI continuing the build).

## How it is built, step by step

Languages and isolation: the control plane is Python 3.12 in a project-local `.venv` (created by `install.sh`; nothing is installed system-wide, and Ubuntu 24.04 refuses system `pip` installs anyway); `install.sh` and `selftest.sh` are bash; all configuration is YAML plus one `.env` for secrets; every service runs in a container. The host keeps only the venv and the Docker images.

1. `./install.sh` checks for `python3`, `docker` and the Compose plugin by name, creates `.venv`, installs `requirements.txt` into it, creates `.env` from `.env.example` with generated secrets if `.env` is missing, and runs `./selftest.sh`. Safe to re-run.
2. `./selftest.sh` runs the orchestrator self-test (configs, examples, the data-class gate, the reserved objective), the unit tests, `docker compose config`, and checks that `schema/taskspec-v0.json` is current.
3. `docker compose --env-file .env -f docker/compose.yaml up -d` brings up Postgres, a one-shot Prefect migration, Prefect server, the control plane (the orchestrator code plus its Prefect worker, built from `docker/Dockerfile.control-plane`), the HTTP API (4100) and the web page (4101) from the same image, LiteLLM and Open WebUI; `--profile gpu` adds vLLM; `--profile obs` adds Prometheus, Grafana, the GPU exporter and Langfuse. All exercised on the development host on 11 September 2026; the user guide shows the real outputs.

## Why the decisions were made

In short: local first with escalation on evidence; a declared goal plus limits instead of weights; a lookup table instead of a search engine; measurement instead of assumed equivalence; privacy as a gateway key, not a router rule; every tunable a setting; hardware in one profile file per machine. The full record of decisions and rejected alternatives is in `docs/ARCHITECTURE.md` (business first, technical after); `docs/TOOLS.md` explains every tool in plain words.

## Layout

```
README.md                    this document
HANDOVER.md                  state, decisions, next steps for a fresh AI session
install.sh                   idempotent install: venv, requirements, .env, self-test; `--timers` installs the nightly systemd user timers and the web page's host runner
lfo                          run any orchestrator command inside the control-plane container (LFO_ON_HOST=1 for the host venv)
bin/install-claude-integration.sh  connect a Claude Code profile: the skill local-first-orchestrator and a session-start status hook (--profile personal|work)
bin/lfo-session-status       the session-start hook: UP or DOWN, GPU mode and breaker, for a Claude Code session's context
integrations/claude-code/SKILL.md.in  the skill template the installer renders with this project's path
bin/lfo-host-job.sh          one command of the web page's host runner: runs ./lfo ARGV as its own unit and records the exit code
bin/lfo-nightly-job.sh       the scheduled job runner the timers call; reports through `$LFO_OPS_DIR/lib/jobstatus.sh` (default /opt/projects/ops; without it, prints the result to the log)
bin/paired-arms.py           paired comparison of bulk-job arms on the same items (quality, cost, time, exact McNemar)
bin/rookie-test.sh           clone a repository, install it in an empty home folder, run its self-test (the deployability bar)
systemd/                     timer and service templates rendered by install.sh --timers, and lfo-host-runner.path/.service (the page's host runner)
selftest.sh                  proves code and configuration agree; names what failed
requirements.txt             pinned Python dependencies (pydantic, PyYAML, pytest, prefect, flask, scikit-learn, gepa, optuna, ...)
.env.example                 every configuration key with where to obtain it
orchestrator/                the control-plane package
  taskspec.py                TaskSpec v0 schema and validation rules
  hardware_profile.py        hardware profile loader (the only home of hardware facts)
  capability_matrix.py       Capability Matrix loader and EXPLAIN v0 (Routing Policy v0 as a table)
  models.py                  model registry: providers, statuses, tiers, prices; generates the gateway config
  settings.py                settings registry: every settable parameter, declared once; generates docs/SETTINGS.md
  commands.py                command catalogue: every lfo command, declared once; generates --help and docs/COMMANDS.md; build_argv validates a request
  hostrun.py                 the web page's host runner: requests in runs/host-queue, the dispatcher, one systemd unit per job, stop, job state in runs/host-jobs
  stack.py                   the Compose services: `lfo stack status|start|stop`, and the probes behind the page's service lamps
  jobs.py                    jobs registry: the entry point for optimisation calculations
  flows.py                   the Prefect flows: orchestrate (plan, approval gate, lane and GPU-lease limits, execute) and bulk-orchestrate
  api.py                     the HTTP entry point (standard library, bearer token LFO_API_TOKEN, port 4100)
  tags.py                    chat tags (#local #cheap #critical ...) to TaskSpec fields
  bulk.py, scheduler.py      bulk jobs with per-item checkpoints and an ETA; day and night modes and the lane limits they imply
  breaker.py                 the CUSUM circuit breaker on the control arm (state in runs/breaker.json)
  audit.py                   the sequential acceptance audit of a bulk job (a person rates a seeded sample; Wilson bounds decide)
  toolrun.py, residency.py   running a registered tool over a folder of inputs; pausing and resuming the local engine around a GPU-exclusive tool
  gpu_mode.py                GPU modes normal / library (Ollama) / training: who holds the cards, the switch, the automatic return
  decompose.py               BR-02: a task run as parts (code steps free and local, model steps through the cascade) per config/decompositions.yaml, with per-source selection rules
  context.py, context_llm.py, context_eval.py   M4 Context Manager: drift detection, Pin/Not yet/Aside, handovers, topic index, seeds; its local-model calls; its evaluation
  webui.py                   installs the Open WebUI plug-ins through Open WebUI's API
  effort.py                  one reasoning-effort scale for every provider and what each call needs for a level
  codex_cli.py               OpenAI models on a ChatGPT subscription through `codex exec` (the counterpart of claude_code.py)
  apitier.py                 switching API providers and the Codex route on and off
  batches.py, judge.py       Message Batches at half price; a cheap model rating samples of a job
  learn.py, insight.py       M6: cost and time predictors benchmarked against percentiles; weekly report, tool adviser, replay
  evaluation.py, tuning.py   golden sets, bake-off, golden refresh; prompt optimisation (GEPA) and knob tuning (Optuna), proposals only
  configdir.py               where configuration is read from; the per-job snapshot that keeps a running job unchanged
  release.py                 the sanitised, licensed public copy and its blocking scan (never publishes)
  web/                       the web page (Flask behind waitress): app, templates, controls.py (controls derived from the registries), static/controls.js and controls.css (switches, sliders, lit buttons, confirmations, job panels), fallback stylesheet
  executor.py, planner.py, intake.py, rewriter.py, verifiers.py, cascade.py, budget.py, plan_trace.py, stats_store.py, templates.py, claude_code.py, gateway.py, jobs_impl.py
  __main__.py                CLI dispatch; the command list is the catalogue in commands.py (full usage: `./lfo --help`, reference: docs/COMMANDS.md)
config/settings.yaml                  user-editable values for the settings registry
config/models.yaml                    user-editable model registry (swap models here, not in code)
config/capability-matrix.yaml         task types, minimum tiers, verifiers, escalation
config/hardware-profiles/*.yaml       dev-rtx2060, build1 (each declares its GPU modes)
config/examples/*.yaml                example TaskSpecs and one bulk job file, all validated by the self-test
config/decompositions.yaml            per task type, the parts a task is split into and where each may run
config/labelled/<task_type>.yaml      labelled outputs (correct, or with a named defect) for verifier calibration
config/wordlist-en.txt                English word list (derived from the newsletter corpus) for the dictionary_rate verifier
config/golden/<task_type>/            golden sets: items or a sampled source folder, and how to score them
config/tuning/*.yaml                  knob-tuning studies (at most four numeric knobs each)
config/tools.yaml, tool-catalogue.yaml registered tools with contracts; the adviser's catalogue of specialist tools
runs/                                 per-task outputs and explanations, bulk job files and checkpoints, audits, breaker state, verifier tables, downloaded test datasets (not tracked)
schema/taskspec-v0.json               GENERATED by `python -m orchestrator schema`; do not hand-edit
docker/compose.yaml                   the stack: core services, `gpu` profile (vLLM), `obs` profile (metrics, dashboards, Langfuse)
docker/Dockerfile.control-plane       the control plane image: Python deps, Docker CLI (for the compose verifier), Claude Code and Codex CLIs
docker/compose.build1.yaml            overlay for the three-GPU build: vLLM pinned to GPU 2, the strong local engine over GPUs 0 and 1
docker/litellm/config.yaml            GENERATED by `python -m orchestrator litellm-config` from config/models.yaml
docker/prometheus/, docker/grafana/   scrape configuration; provisioned datasource and GPU dashboard (obs profile)
flows/m0_smoke.py                     the M0 end-to-end smoke flow (Prefect -> LiteLLM -> local model -> Langfuse trace)
spikes/prefect_spike.py               the Prefect spike (concurrency limit, suspend for approval, resume after restart)
openwebui/                            the Open WebUI plug-ins: context filter, topic buttons, #task tags
tests/                                unit tests
docs/ARCHITECTURE.md                  business-level architecture with diagrams: motivations, capabilities, tooling, decisions, good to know
docs/USER_GUIDE.md                    what it does, get started in eight steps, then the full user guide
docs/TOOLS.md                         every tool in plain words, with links
docs/INTERFACE.md                     the middleware contract: entry points, exit points, settings, jobs, change policy
docs/SETTINGS.md                      GENERATED by `python -m orchestrator settings doc`; every setting with its control hint
docs/COMMANDS.md                      GENERATED by `python -m orchestrator commands doc`; every command, where it runs, what it may cost, how the page offers it
docs/plans/                           master plan, research, build plan, optimisation problem definition
docs/research-notes/                  raw multi-agent research output behind the research document
```

## Prerequisites

- Ubuntu 24.04 (developed on 24.04 with kernel 6.8), `python3` 3.12 with `python3-venv`, Docker Engine 29 with the Compose plugin v5. About 5 minutes.
- Optional: an NVIDIA GPU with the NVIDIA container runtime for the local tier (`nvidia-smi` and `docker info | grep -i nvidia` both work). Without one, no ready-made profile exists: local-only work cannot run, and local calls wait 10 minutes and then fail. Running without a GPU is not tested.
- For the cloud tier on your subscription: Claude Code installed and logged in on the host at least once, so `~/.claude` and `~/.claude.json` exist (the control plane mounts both; if they are missing, Docker creates them as root-owned folders). The CLI itself ships inside the control-plane image. Codex likewise for OpenAI models (`~/.codex`, created by `install.sh`).

## Quickstart

```
git clone <repo> local-first-orchestrator && cd local-first-orchestrator   # <repo>: the address of the copy you were given (`./lfo release build` makes one)
./install.sh
.venv/bin/python -m orchestrator explain config/examples/taskspec-bulk-ocr.yaml
```

Expected: `ALL CHECKS PASSED` from the install, then an EXPLAIN block showing the tier chain for the example on the `dev-rtx2060` profile (the host Python reads `HARDWARE_PROFILE` from the shell, not from `.env`; `./lfo explain` in the container reads `.env`). Full walkthrough in `docs/USER_GUIDE.md`.
