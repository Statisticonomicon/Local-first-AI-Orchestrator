# Local-First Orchestrator: User Guide

*For a reader who has decided to use this. If you are still deciding, read `docs/ARCHITECTURE.md` first.*

## Part 1: What this does and why you want it

The Local-First Orchestrator runs your AI work on your own machine whenever a local model is good enough, sends it to a frontier model only when it must, checks the results, and keeps your private material private. You want it because it cuts the cost and the waiting of AI work without you having to think about which model to use, and because "local only" means exactly that. Part 2 gets you running in minutes; Part 3 covers everything else you may want to know. How it works inside is in `docs/ARCHITECTURE.md`; you do not need it to use the tool.

---

## Part 2: Get started

### What you need

- Ubuntu 24.04 (or similar Linux), about 40 GB of free disk, and a user that can run Docker.
- Installed by name: `python3` (3.12+), `docker` (Engine 29+) with the Compose plugin, and, for a local model, an NVIDIA GPU with its driver and the NVIDIA container runtime.
- For the cloud tier on your subscription: Claude Code installed and logged in on the host at least once, so `~/.claude` and `~/.claude.json` exist. The control plane mounts both; if they are missing, Docker creates them as root-owned folders. The CLI itself ships inside the control-plane image.

Check in one go:
```
python3 --version && docker --version && docker compose version && nvidia-smi --query-gpu=name,memory.total --format=csv
```

### Eight steps

**0. Get the project.** Copy or clone the project folder to any place you like, for example `git clone <address the owner gave you> local-first-orchestrator` (the owner makes a shareable copy with `./lfo release build`, section 3.8h). Expected: a folder that contains `install.sh`.

**1. Install** (creates a private Python environment and your `.env` with generated secrets):
```
cd local-first-orchestrator          # the folder from step 0
./install.sh
```
Ends with `ALL CHECKS PASSED`.

**2. Tell it which machine this is.** Open `.env` and set `HARDWARE_PROFILE` to `dev-rtx2060` (one small GPU) or `build1` (the three-GPU build: two RTX 3090 and a 12 GB card). On a 6 GB card also set `VLLM_DTYPE=half`, `VLLM_GPU_MEMORY_UTILIZATION=0.65`, `VLLM_MAX_MODEL_LEN=4096` and `VLLM_EXTRA_ARGS=--enforce-eager`. Expected: `ls config/hardware-profiles/` lists the name you typed with `.yaml` after it (the self-test does not check this value). The containers read it from `.env`; host commands do not, so for those also run `export HARDWARE_PROFILE=<the same name>`. On a 6 GB card also set `serving.max_model_len: 4096` in `config/settings.yaml` to match `VLLM_MAX_MODEL_LEN`. On a machine without `/opt/projects`, set `LFO_TOOLS_ROOT` in `.env` to the folder that holds your tool projects, and `tools.root` in `config/settings.yaml` to match.

**3. Start everything:**
```
docker compose --env-file .env -f docker/compose.yaml --profile gpu --profile obs up -d
```
First start downloads about 30 GB of images and a 3 GB model; allow ten minutes. Then:
```
docker compose --env-file .env -f docker/compose.yaml --profile gpu --profile obs ps
```
Most lines say `Up ... (healthy)`. Three have no health check and say only `Up`, which is correct: `control-plane`, `gpu-exporter` and `langfuse-worker`. The two one-shot setup containers (`prefect-migrate`, `langfuse-db`) disappear from the list when they finish; `ps -a` shows them as `Exited (0)`, which is also correct.

**4. Create the gateway keys and prove the privacy gate:**
```
.venv/bin/python -m orchestrator gateway keys
.venv/bin/python -m orchestrator gateway test
```
Expected: `refused, gate holds`. Then give the chat its key:
```
docker compose --env-file .env -f docker/compose.yaml up -d open-webui
```

**5. Run the end-to-end check:**
```
PREFECT_API_URL=http://127.0.0.1:4200/api .venv/bin/python flows/m0_smoke.py
```
Expected: a `usage=` line and a one-sentence reply from the local model. You are running.

**6. Register the job limits and the workflow, then run your first task** (a Compose service written by the local model and checked by `docker compose config`):
```
./lfo setup
./lfo submit config/examples/taskspec-redis-service.yaml
```
Expected from `setup`: `created lane-interactive=4`, `created lane-batch=1` by day (`=4` at night), `created gpu-0=1`, `created cloud-c2=2`, `created cloud-c1=4`, then `deployment orchestrate/default <id>`. On a second run the lines say `ok` or `updated` instead of `created`. Expected from `submit`: `submitted <run id>`; then `./lfo status <run id>` goes `Submitting`, `Running`, `Completed` within about 15 seconds, and the run appears in the Prefect page (http://127.0.0.1:4200) with the lines `holding lane-interactive, gpu-0` and `result: verified on L0`. The output is in `runs/<task id>/output.txt`. (`./lfo run FILE` does the same directly, without the job page and without the approval gate.)

**7. Open the web page and load the chat plug-ins:**
```
LFO_ON_HOST=1 ./lfo webui-install
```
Expected: `installed or updated: lfo_context_filter, lfo_topic_actions, lfo_tags_filter`. Then open http://127.0.0.1:4101 and log in with `LFO_WEB_USER` and `LFO_WEB_PASSWORD` from `.env`. Expected: the Home page shows today's spend, the breaker, and your jobs. This is where you approve cloud steps, rate results and correct them, change settings, and read the topics you pinned in the chat.

**8. Let the web page run commands** (installs the scheduled jobs and the host runner, the small helper that runs the page's commands on this machine):
```
./install.sh --timers
```
Expected, among the timer lines: `host runner: lfo-host-runner.path active (watching runs/host-queue)`. Then on the web page open **Commands**, find `lfo spend` and press **Run**. Expected: under the button, within a few seconds, `lfo spend done (exit 0)` and the line `today ... of ... this month ...`; the same command appears at the top right of every screen. Without this step the page still works, but its commands wait and then say how to install the runner.

**If something went wrong:** every failure seen so far is in section 3.11 of the full guide, with the fix beside it. Section 3.0 lists the checks that prove it works.

### Where things are

| What | Address | Login |
|---|---|---|
| The orchestrator's web page | http://127.0.0.1:4101 | `LFO_WEB_USER` and `LFO_WEB_PASSWORD` in `.env` |
| Chat | http://127.0.0.1:3000 | `WEBUI_ADMIN_EMAIL` and `WEBUI_ADMIN_PASSWORD` in `.env` (created on the chat's first start) |
| Dashboards | http://127.0.0.1:3004 | `admin`, password `GRAFANA_ADMIN_PASSWORD` in `.env` |
| Traces and costs | http://127.0.0.1:3002 | email and password `LANGFUSE_INIT_USER_*` in `.env` |
| Jobs and approvals | http://127.0.0.1:4200 | none (Flow Runs: a `Suspended` run is waiting for `./lfo approve`) |
| HTTP API for other programs | http://127.0.0.1:4100 | header `Authorization: Bearer` with `LFO_API_TOKEN` from `.env` |

---

## Part 3: The full guide

### 3.0 Check that it works

Run these any time. Each line says what to expect.
```
./selftest.sh                                  # ALL CHECKS PASSED
curl -s http://127.0.0.1:4100/health           # {"status": "ok", "interface_version": 0}
./lfo gateway test                             # refused, gate holds
./lfo breaker status                           # "tripped": false
systemctl --user list-timers | grep lfo        # five lfo- timers, each with a next run time
systemctl --user is-active lfo-host-runner.path  # active (the web page's commands can run)
```

### 3.1 What you are looking at

These run in containers on your machine: a workflow engine (Prefect) that runs jobs and pauses for your approval; a gateway (LiteLLM) that every model call passes through; a local model server (vLLM) on the GPU; a chat window (Open WebUI); a trace store (Langfuse) that records every call with its tokens and cost; dashboards (Grafana with Prometheus) for the GPU; and the orchestrator itself in three containers from one image: the control plane (runs jobs), the HTTP API (port 4100) and the web page (port 4101). You drive it from the web page, the `./lfo` command or the API.

Wherever the system says where work ran, it uses these codes:

| Code | Who does the work |
|---|---|
| L-1 | plain code or one of your tools (no model) |
| L0 | the small local model |
| L1 | a strong local model (the three-GPU build) |
| L2 | a heavy local model (more memory) |
| C1 | a cloud model through the API (off until you add a key) |
| C2 | a cloud model on your subscription (`claude -p`, or `codex exec`) |

### 3.2 Describe a piece of work

Work is described in a short YAML file, a "TaskSpec". Copy one of the examples in `config/examples/` and change the fields:

| Field | Meaning | Values |
|---|---|---|
| `task_type` | what kind of work | one of the types in `config/capability-matrix.yaml` (config_file, small_code_change, codebase_audit_component, codebase_audit_system, system_design, bulk_ocr, ebook_narration, handwriting_line_ocr, newsletter_summary, summary, research, chat_turn) |
| `template_id` | which prompt and checks to use (required) | an id from `config/templates.yaml`, for example `quicktask_v0` |
| `inputs` | the material to work on | a list of `{kind: text, content: "..."}`, `{kind: file, path: ...}` or `{kind: image, path: ...}` |
| `data_class` | may the data leave the machine? | `local_only`, `cloud_allowed`, `cloud_after_approval` |
| `value_class` | how much it matters | `throwaway` (forces cheapest), `useful`, `important`, `critical` (forces most accurate) |
| `objective.primary` | what you want most | `min_cost`, `max_speed`, `max_accuracy`, `max_factuality` |
| `objective.constraints` | limits | `max_cost_gbp`, `deadline` (by when, with a probability), `min_quality` |
| `lane` | interactive or batch | `interactive`, `batch` |
| `overrides.tier` | force a level | `local` (never leave the machine), `cloud` (start in the cloud, cheapest model first), `opus` or `fable` (that model only); all within the data class |

See how the system would route it, then run it as a job:
```
./lfo explain my-task.yaml
./lfo submit my-task.yaml        # prints a run id
./lfo status <run id>            # Scheduled, Running, Suspended, Completed or Failed
```
`./lfo` runs every command inside the control-plane container (the deployed way); `LFO_ON_HOST=1 ./lfo ...` runs it on the host's Python environment instead (the development way). Both read the same files.

**Approvals.** When the chosen plan would spend more than `budget.approval_threshold_gbp` on the cloud tier, the job stops with state `Suspended` and waits (up to seven days, surviving restarts). Look at it in the Prefect page or with `status`, then:
```
./lfo approve <run id> "fine, go ahead"      # resumes it with the cloud step permitted
./lfo reject <run id> "too dear"             # ends it without running the cloud step
```
Expected after `approve`: `status` goes `Resuming`, `Running`, `Completed`, and the trace row records the spend.

**Limits.** Runs hold a slot on their lane (`lane-interactive`, `lane-batch`, size from `scheduler.in_flight_cap`) and on the GPU lease of that lane (`gpu-0` on this machine, one slot). A run that cannot get a slot waits in `Running` state until one frees.
`explain` prints the levels it may use, the models on each and one reason per decision. `run` plans (candidate plans ranked on your objective, with one alternative shown), executes on the chosen level, verifies with the template's checks, resamples once with more samples if a single sample fails, escalates one level once if that fails too, and records everything: the output in `runs/<task id>/output.txt`, the explanation in `runs/<task id>/explain.txt`, and a trace row (the `plan_trace`) for the statistics. A cloud step above `budget.approval_threshold_gbp` is refused unless you pass `--approve`. Worked example: `config/examples/taskspec-redis-service.yaml` stays local and costs a fraction of a penny; `taskspec-redis-service-accurate.yaml` (cloud allowed, accuracy objective) goes to Claude Code and records about 0.23 at list price, most of it the fixed per-call overhead.

**From another program (the HTTP API).** Anything that can make a web request can hand in work. Every call except `/health` needs the token from `.env` (`LFO_API_TOKEN`):
```
TOKEN=$(grep '^LFO_API_TOKEN=' .env | cut -d= -f2)
curl -s http://127.0.0.1:4100/health                                                # {"status": "ok", ...}
curl -s -X POST http://127.0.0.1:4100/tasks -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d @my-task.json                            # a TaskSpec as JSON; returns {run_id, task_id}
curl -s http://127.0.0.1:4100/tasks/<run id> -H "Authorization: Bearer $TOKEN"      # state, and the result once finished
curl -s http://127.0.0.1:4100/tasks/<run id>/explain -H "Authorization: Bearer $TOKEN"
curl -s -X POST http://127.0.0.1:4100/tasks/<run id>/approve -H "Authorization: Bearer $TOKEN" -d '{"note":"go"}'
```
The result is the envelope described in `docs/INTERFACE.md`: status, where the output file is, the explanation, cost and tokens, and what the checks said. It is also written to `runs/<task id>/result.json`.

**In plain words with tags.** Instead of a YAML file, send a sentence and mark it with tags; untagged parts take the defaults, and the data never leaves the machine unless you say `#cloud`:
```
curl -s -X POST http://127.0.0.1:4100/tasks/from-text -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"text": "Define one Compose service named cache using image redis:7. #local #cheap #useful", "task_type": "config_file"}'
```
| Tag | Sets |
|---|---|
| `#local` `#frontier` `#opus` `#fable` | the level it must use: local only; the cloud, cheapest model first; that model only. The last three also need `#cloud` or `#cloud-approval`, or the task is refused |
| `#cheap` `#fast` `#accurate` `#factual` | what you want most |
| `#throwaway` `#useful` `#important` `#critical` | how much it matters |
| `#batch` `#interactive` | the lane |
| `#cloud` `#cloud-approval` `#localonly` | whether the data may leave the machine (default: never) |

The same tags work in the chat window: start the message with `#task` (section 3.8c).

**Many items at once (bulk jobs).** Put the items in one file (copy `config/examples/bulk-redis-variants.yaml`: a shared description plus a list of items) and start it:
```
./lfo submit-bulk config/examples/bulk-redis-variants.yaml       # or add a number to run only the first N items
./lfo bulk-status redis-variants-demo                            # processed, done, failed, skipped, and an estimate of the time left
```
Each finished item is saved under `runs/bulk/<job id>/items/`. If the job is stopped, the machine restarts, or you simply run it again, finished items are skipped and only the rest run (checked: a six-item job cancelled after four items finished the last two on resubmission in three seconds). Change the items or the template version and they run again. The time estimate (`eta_s`, a middle value and a cautious one) comes from the durations already measured in this job, so it is empty until the first item is done.

**A real bulk workload, end to end.** The first one is newsletters: the `newsletter-extract` tool (a separate project, `/opt/projects/newsletter-extract`, registered in `config/tools.yaml`) turns saved HTML e-mails into clean text, and a bulk job asks the model for a structured summary of each (a JSON object with title, date, source, key points and links, checked for valid JSON and the required keys). The drive is mounted read-only into the control plane at the same path (`LFO_TOOLS_ROOT`), so a job can point at the tool's output files directly:
The paths below are the owner's; use your own folder:
```
./lfo make-bulk-job /opt/projects/newsletter-extract/data/clean/the-neuron --job-id neuron-v0 \
      --task-type newsletter_summary --template newsletter_v0 --data-class cloud_allowed --tier local
./lfo submit-bulk runs/bulk-jobs/neuron-v0.yaml
./lfo bulk-status neuron-v0
```
`--tier local` keeps the first run on the local model; leave it out and a failed item escalates to Claude Code within the budget caps. Long e-mails are cut to the local model's window (the EXPLAIN line saying the input was cut, `R7 input_truncated`, and the result's `input_truncated` field say so).

**A workload that needs the whole GPU (handwriting).** Some tools cannot share the card with the local model. The handwriting reader (`ocr-handwriting`, a 4-billion-parameter vision model) is one: its row in `config/tools.yaml` says `gpu: exclusive` and `batch: true`, so a bulk job through it pauses the local engine, runs the whole folder in one go, resumes the engine, and records how long the swap took. Because pausing needs Docker, run such a job on the host:
`runs/datasets/iam-line` is not in the repository: put line images (`.jpg`) with a `.txt` transcription beside each into that folder first (the owner used the test split of the Hugging Face dataset `Teklia/IAM-line`).
```
LFO_ON_HOST=1 ./lfo make-bulk-job runs/datasets/iam-line --job-id iam-line-tool --task-type handwriting_line_ocr \
      --template ocr_line_v0 --data-class cloud_allowed --pattern '*.jpg' --limit 20 --tier local
LFO_ON_HOST=1 ./lfo bulk-run runs/bulk-jobs/iam-line-tool.yaml         # pauses vLLM, OCRs the lines, resumes vLLM
LFO_ON_HOST=1 ./lfo jobs run ocr-eval iam-line-tool                    # character error rate against the .txt beside each image
```
A line the dictionary check rejects goes to Claude Code on its own (leave out `--tier local`); with `--escalation-template ocr_line_v1` the cloud receives the local reader's draft with the image and corrects it instead of starting from nothing. `bulk-status` shows `escalated` and `residency`.

**Comparing ways of running the same work.** `bin/paired-arms.py JOB_A=label JOB_B=label ...` lines up jobs that ran the same items: audited pass rate with its interval, cost, time, the tiers taken, escalations, and an exact paired test against the first job. This is how the local/cloud split is measured rather than assumed (see `docs/reports/`).

**Splitting a task into parts (decomposition).** For task types listed in `config/decompositions.yaml`, a task is run as parts: deterministic code parts (free, always local) and model parts (through the normal checks and escalation). The newsletter entry cuts each e-mail down to its main story with a rule, then summarises only that on the local model; the cloud is reached only if the summary fails its checks. The result lists every part with the tier it ran on (`parts` in `result.json`, and in the EXPLAIN text). Turn it off for one task with `overrides: {decompose: false}`. To have the frontier model draft a decomposition for a new task type (once, at design time), run:
```
./lfo jobs run decompose-propose newsletter_summary /path/to/example1.txt /path/to/example2.txt
```
The draft lands in `runs/proposals/` for you to review and copy into the config; nothing is applied by itself.

**Which cloud model runs.** The cloud models are rows in `config/models.yaml` with their list prices, and each Claude model is there twice:
- **By `claude -p`** (Claude Code on your subscription): Haiku 4.5, Sonnet 5, Opus 5, Fable 5.1. On by default.
- **By the API** (billed per call): the same four models. Off until you add a key (section 3.8e).

OpenAI models (GPT-5.6 Luna, Terra, Sol and GPT-6 Astra) are there the same two ways, by `codex exec` on a ChatGPT subscription (section 3.8f) or by the API, and are off until you switch them on.

The planner prices one call of each and tries the cheapest first. For `claude -p` that is the agent's own context (`cost.c2_overhead_tokens`) plus the answer; for the API it is only the prompt plus the answer. So the usual order is Haiku, Sonnet, Opus, Fable. When an answer fails the checks, the next plan on the same level is tried (`routing.max_model_steps_per_tier`, one by default) before anything else happens. Once the statistics store has measured costs, those replace the list-price estimate. The chosen model is passed to the CLI explicitly, so your own default model does not change what the orchestrator runs. `#opus` or `#fable` on a task pins that model.

**Which route.** `routing.claude_route` decides how Claude is reached: `auto` compares the API with `claude -p` whenever the API is on, `api` uses the API whenever it is on, `cli` always uses `claude -p`. `routing.openai_route` does the same for OpenAI with `codex exec`.

**Thinking effort.** Most of these models can think harder or less hard. The levels are `none` (ChatGPT's "instant"), `low`, `medium`, `high`, `xhigh` (ChatGPT's "extra high") and `max`; each model row lists the ones it accepts, and Haiku has none. The planner offers each model at every level from `routing.default_effort` (medium) to `routing.max_effort` (high), cheapest first. So Sonnet at medium comes before Sonnet at high, and a higher level is tried only after a failed check. A task type can widen the band in `config/capability-matrix.yaml` with `effort_start` and `effort_top`. To pin one level for one task, put a tag in the message or `overrides: {effort: high}` in the TaskSpec:
```
#instant  #effort-low  #effort-medium  #effort-high  #extra-high  #effort-max  #ultracode
```
A model that lacks the pinned level runs at the nearest one it has. Higher effort costs more: thinking is billed as output. The estimate uses `cost.effort_multiplier.*` until real runs are measured.

**Ultracode, for the hardest work.** Ultracode is Claude Code at max effort, orchestrating helper agents (the `ultracode` keyword), with up to 60 turns and an hour (`execution.ultracode_max_turns`, `execution.ultracode_timeout_s`). It is estimated at 40 times a max-effort call, so the per-task cap usually asks for your approval first. It is never chosen by accident. It is offered only when you tag a task `#ultracode`, or when a task is marked critical and its task type sets `effort_top: ultracode` (switch that off with `routing.ultracode_auto: false`). Not yet tried on real work: try it first on a small critical task and watch it.

**Judging the results: the audit.** The automatic checks prove the shape of an output, not its truth. When the job is done, a short audit settles whether the outputs are good enough:
```
./lfo audit neuron-v0 --review      # the items the checks rejected: every one needs a person
./lfo audit neuron-v0               # shows a random accepted item with its input; answer p (pass), f (fail), s (skip), q (quit)
./lfo audit neuron-v0 --status      # rated, passed, failed, the interval, and the verdict
```
The audit stops by itself: `accept` once the lower bound of the true pass rate clears `audit.target_pass_rate` (about 25 straight passes for 0.9 at 95 %), `reject` once the upper bound cannot reach it (three early failures do it), `undecided` after `audit.max_items`. Ratings are saved after each answer; quit and resume any time, the same sequence continues. Run it on the host (`LFO_ON_HOST=1 ./lfo audit ...`) or in the container; both read the same files.

**Your ratings steer the routing.** `./lfo jobs run stats-refresh` (nightly, or by hand) turns every audit's pass and fail ratings into a quality figure per task type, level, template and whether the task was split into parts. The planner uses that figure before anything else, so a level whose outputs you keep failing loses its place, and one you keep passing gains it. If a job's ratings should not count, because the run itself was wrong, exclude them with a reason: `./lfo audit JOB_ID --supersede "why"`, then refresh.

**Jobs that need the GPU run on the host.** `LFO_ON_HOST=1 ./lfo bulk-run ...` takes the same GPU lease as the jobs inside the containers, so the local model is never paused under a running job, and it sends its cloud calls through the control-plane container (`execution.c2_via_container`), where each call costs about a third of a host call.

**Day and night.** Between `scheduler.day_start` and `scheduler.day_end` the batch lane gets `scheduler.day_batch_slots` slots (one by default) so that chat and interactive work stay responsive; at night it gets the full `scheduler.in_flight_cap`. `./lfo mode` shows the current mode and limits; `./lfo setup` applies them, and the `lfo-mode-refresh` timer (installed by `./install.sh --timers`) runs that every fifteen minutes, so a limit is never more than fifteen minutes behind the clock. While the stack is stopped the timer reports `ok, skipped`. With `scheduler.batch_in_day: hold`, bulk jobs wait for night before each item instead of running slowly by day. On a machine with several GPUs, a batch tool whose model is small (its contract declares `vram_gb`, at most `scheduler.small_model_max_gb`) runs one copy per batch-lane GPU at night, with the inputs split between them (`scheduler.night_copies`).

**A running job keeps its settings.** When a bulk job starts, it copies `config/` into a new folder `runs/bulk/<job>/config-snapshot-<time>-<random>/` and reads only that copy, so you can edit settings, models or templates while it runs. To give a running job a change, stop it and submit it again: finished items are skipped, and the new submission takes a fresh copy.

**The circuit breaker.** About 2 tasks in 100 (`routing.control_arm_fraction`) run on a randomly chosen permitted plan instead of the planner's pick. This is the control arm: it keeps the records fair and shows when a check is too lenient, and it can pick a cloud plan when the data class allows it. If its checks start failing more than `breaker.k` per sample allows, and the excess piles above `breaker.h`, the breaker trips and every new task is refused with the reason until you look. A provider answering "too many requests" (HTTP 429) trips it at once. `./lfo breaker status` shows it; `./lfo breaker reset "what you fixed"` closes it again; `./lfo jobs run breaker-check` recomputes it from the recorded outcomes.

**Verifier tables.** `./lfo jobs run verifier-calibrate config_file` runs the checks over the labelled examples in `config/labelled/config_file.yaml` (correct outputs and outputs with a named defect) and prints, per check and for the whole set, how often a wrong output slipped through and which ones. The planner reads the result: a check set that leaks caps how many samples a plan may take, and EXPLAIN says so. Add your own labelled items to that file as you find outputs the checks missed.

**Scheduled jobs.** `./install.sh --timers` installs five systemd user timers: `lfo-stats-refresh` (03:50), `lfo-canary` (04:10), `lfo-learn` (04:30) and `lfo-weekly-report` (Monday 06:00), which run their jobs inside the control plane, and `lfo-mode-refresh` (every fifteen minutes, see Day and night above). They report through the drive's job-status files (on the owner's drive `/opt/projects/ops/check-jobs.sh` complains at login if one failed or went stale; elsewhere the result is printed to the log). Check them with `systemctl --user list-timers | grep lfo`. While a GPU mode holds the card (library or training), the canary skips the models whose engine is stopped and says why; if that is every model it reports `canary skipped: ...` and counts as ok, because a stopped engine says nothing about the model. The other nightly jobs still fail if the stack itself is stopped.

**Measuring and tuning on reference examples.** Each kind of work can have a golden set: fixed example inputs in `config/golden/<task type>/` with a way to score an output. The scorer is the task's checks (these prove the format, not the truth), 1 minus the character error rate against a known answer, or an exact match. The sets defined (two need data outside the repository):
- **Configuration files:** 12 requests, scored by the checks.
- **Newsletter summaries:** 50 cleaned e-mails, passed through the task's code steps first, scored by the checks. Needs the `newsletter-extract` project under `LFO_TOOLS_ROOT` (any stage prefix: `config/golden/newsletter_summary/_golden.yaml` names it `{project:newsletter-extract}`).
- **Handwriting lines:** 50 IAM lines with their transcriptions, scored by character error rate. Needs `runs/datasets/iam-line`.

Four jobs use them. None changes a prompt or a setting by itself.
```
./lfo jobs run bake-off config_file [--include-cloud] [--approve] [--limit N]   # every candidate plan on the set; a winner per goal
./lfo jobs run golden-refresh config_file                                        # after a model or prompt change: better, worse, or no detectable change
./lfo jobs run prompt-optimise newsletter_summary [--reflector MODEL] [--calls N] # GEPA proposes a better prompt; judged on held-back examples
./lfo jobs run knob-tune config/tuning/newsletter-output-cap.yaml                 # Optuna tries up to four numbers; judged on held-back examples
```
- **Bake-off.** Prints each plan's mean score, its 95% lower bound, cost and time, then the winners. Its cloud estimate is checked against your daily and monthly caps first, and every cloud call it makes is counted in `./lfo spend`. A subscription limit stops it and opens the breaker, and a plan with any failed call is not used for routing. A cheap or fast winner must have a lower bound of at least `evaluation.quality_floor`. The planner then uses that measured score for that model at that effort, once the set has at least `evaluation.min_items_for_routing` items; your own audit ratings still count for more. Cloud plans run only with `--include-cloud`, and above `evaluation.max_spend` only with `--approve`.
- **Golden refresh.** Re-runs the winners, compares each example with its earlier score, and says better, worse or no detectable change. A refresh with failed calls leaves the saved scores alone.
- **Prompt optimisation.** Splits the set 60/20/20, tries the current prompt, the prompt with worked examples, and GEPA's evolved prompt, then compares them on the held-back fifth. It writes a proposal to `runs/proposals/`. The reflecting model (`evaluation.reflection_model`, Sonnet by `claude -p`) reads the examples, so a cloud reflector needs examples marked `cloud_allowed`.
- **Knob tuning.** Accepts only knobs that change the output of the plan it evaluates: `template.max_output_tokens` and numeric settings under `execution.`, `serving.` and `intake.` It refuses a check's threshold, because loosening a check would look like an improvement.

**Jobs.** `./lfo jobs run stats-refresh` rebuilds `runs/stats.json` (per task type, level and size bucket: cost, latency and output-token percentiles, pass counts) from the trace rows; the planner reads it on the next run. `jobs run canary --record` stores the local model's answers to the golden items in `config/golden/`; `jobs run canary` later re-runs them at temperature 0 and reports `ok` or `DIFF`, which is how a silently changed model is caught.

### 3.3 Change limits and settings

Every tunable value is listed in `docs/SETTINGS.md` with its meaning, range and default. Change one:
```
./lfo settings set budget.per_day_gbp 30
./lfo settings show
```
Or edit `config/settings.yaml` directly, or use the web page's Settings screen. Values that concern this machine only (GPU memory, ports, model to load) live in `.env`; the settings document says which is which. A value changed for one command only: `LFO_BUDGET_PER_DAY_GBP=30 LFO_ON_HOST=1 ./lfo ...` (host only; `./lfo` in the container does not see it).

A "day" for the daily cap starts at midnight in your time zone (`LFO_TIMEZONE` in `.env`, filled from the machine by `install.sh`). The shipped `config/settings.yaml` sets the caps to 5 per task, 25 per day and 200 per month in USD (the registry defaults are 20 per day and GBP; `budget.currency` is a label, no conversion is done for you). While the frontier tier runs on the Claude Code subscription, costs are simulated at list prices from token counts.

### 3.4 Change the model

Models are listed in `config/models.yaml`. To swap the local model: add a row (or edit the placeholder's `base_model`), keep `status: active`, point `serving.local_model_l0` in `config/settings.yaml` at the row's id, set `VLLM_MODEL` in `.env` to the same model name, then:
```
./selftest.sh
.venv/bin/python -m orchestrator litellm-config > docker/litellm/config.yaml
docker compose --env-file .env -f docker/compose.yaml --profile gpu up -d --force-recreate vllm litellm
```
A model you only want to test gets `status: testing`; it is never used for real work unless you say so (`routing.allow_testing_models`), and the only gateway key that reaches it is the research key (section 3.4b). To retire a model, set `status: retired`. To switch on a cloud API, put the provider's key in `.env` and run `LFO_ON_HOST=1 ./lfo api-tier enable` (add `--provider openai` for OpenAI). Do not set the status by hand: the command also updates the gateway keys and makes a test call (section 3.8e).

### 3.4b Library models, research models and GPU modes

The local engine (vLLM) serves one model and holds the graphics card while it runs. To use other models, such as ones you pull from Hugging Face or make yourself, the card changes hands. A **GPU mode** says who holds it:

| Mode | The card is used by | Starts | Ends |
|---|---|---|---|
| `normal` | vLLM, for the orchestrator's own local work | the default | — |
| `library` | Ollama, for pulled and home-made models | `./lfo gpu-mode library` | `./lfo gpu-mode normal`, or by itself after `gpu_modes.library_idle_minutes` (20) with no model loaded, checked every 15 minutes |
| `training` | a training run | `./lfo gpu-mode training` | `./lfo gpu-mode normal` only; never by itself |

While a mode other than `normal` lasts, the orchestrator's local tier on that card is paused: batch work waits, and chat or API requests are refused at once with the way back (HTTP 503). Nothing is sent to the cloud instead. On the three-GPU build only the NVLink pair changes hands; the 12 GB card keeps serving. `./lfo gpu-mode status` and the web page's Models screen show the mode.

**Use a library model, step by step:**
1. `./lfo gpu-mode library`. Expected: `stopped vllm`, `started ollama`, `GPU mode library: tiers L0 paused`. The first time only, if it says `docker/data/ollama must exist and be writable`, run the command it prints.
2. Pull the model: `docker compose --env-file .env -f docker/compose.yaml exec ollama ollama pull qwen2.5:7b` (or a Hugging Face GGUF: `... ollama pull hf.co/<user>/<repo>:<quantisation>`). Expected: `success`.
   **A home-made model** (a merged Hugging Face folder of safetensors) is imported instead: copy the folder to `docker/data/ollama/import/<name>/`, write a `Modelfile` there starting `FROM /data/import/<name>`, and run `... exec ollama ollama create <name> -q q8_0 -f /data/import/<name>/Modelfile`. **Copy the chat template into that Modelfile** from the Ollama model of the same base (`... exec ollama ollama show qwen2.5:0.5b --modelfile`: its `TEMPLATE` and `SYSTEM` blocks). Ollama does not take the template from the safetensors folder, so without it the model answers as raw text completion. Check: `... ollama show <name> --template` prints more than `{{ .Prompt }}`. A training project's run script can do all of this.
3. Add a row to `config/models.yaml`: `provider: ollama`, `base_model:` the name you pulled, `tiers: [L0]`, and `status: active` for everyday use or `status: testing` for a research model.
4. Apply it: `.venv/bin/python -m orchestrator litellm-config > docker/litellm/config.yaml`, then `docker compose --env-file .env -f docker/compose.yaml up -d --force-recreate litellm`, then `./lfo gateway sync`. Expected: one `models updated (HTTP 200)` line per key. (`--force-recreate` matters: without it the gateway keeps the old list.)
5. Everyday models appear in the chat. Research models do not: only `LFO_KEY_RESEARCH` reaches them, so they are never used by accident. To use one in the chat deliberately, add a connection in Open WebUI (Admin Panel, Settings, Connections: `http://litellm:4000/v1` with the research key) and remove it afterwards.
6. `./lfo gpu-mode normal` when done. Expected on the 6 GB card: `started vllm` after about 80 seconds.

**Check it works:** `./lfo gateway test` prints four lines; the two `refused, gate holds` lines are the privacy gate (a cloud model and a research model on the everyday key), and the research key line says `allowed`.

### 3.5 Privacy, in practice

Three classes. `local_only` work uses a gateway key that lists only local models, so it cannot reach the cloud even if something upstream is misconfigured; `cloud_allowed` may use the frontier tier; `cloud_after_approval` may, but every cloud step waits for your approval first (on the web page's Approvals screen, the Prefect page, or `./lfo approve`). The cloud tiers send their inputs to Anthropic or OpenAI; that is why they are not on the local-only key.

### 3.6 Keep it healthy

- `./selftest.sh` any time: it checks that code, settings, models, tools and the generated files agree, and names what is wrong.
- Reminders: `./lfo reminders list` shows upkeep that is due (prices, model review, secrets). Mark done with `reminders done <id>`.
- Your existing tools (transcriber, OCR, converters) are inventoried in `config/tools.yaml`; `./lfo tools list` shows whether each is where it was and unchanged since it was pinned.
- Dashboards show GPU load, memory, temperature and the gateway's request counts; Langfuse shows every call with tokens.

### 3.7 Stop, start, update

```
docker compose --env-file .env -f docker/compose.yaml --profile gpu --profile obs down    # stop everything (data is kept)
docker compose --env-file .env -f docker/compose.yaml --profile gpu --profile obs up -d   # start again
./lfo stack status                                                                        # every service and its state (runs on the host)
./lfo stack start grafana; ./lfo stack stop grafana                                       # one service (its Compose profile is added for you)
./lfo stack start-profile obs; ./lfo stack stop-profile obs                               # the whole obs profile: Langfuse, ClickHouse, Prometheus, Grafana (containers and data kept)
git pull && ./install.sh                                                                  # update the software; safe to repeat
```
After editing `docker/compose.yaml` or `.env`, use `up -d` (not `restart`), otherwise changed values are not applied.

**The obs profile** (Langfuse traces, ClickHouse, MinIO, Redis, Prometheus, Grafana, the GPU exporter) is optional: planning, the caps, the breaker and the orchestrator's own traces work without it. Start it when you want to browse traces or dashboards (Status screen, the `profile obs` lamp, or `./lfo stack start-profile obs`; about a minute), and stop it when you are done. While it runs, the nightly project backup cannot archive ClickHouse's volume, so the Langfuse traces are in no backup until it is stopped. `gpu` and `library` are not switched this way: the GPU mode starts and stops their engines.

### 3.8 Use it for your next project (example: a RAG with AnythingLLM)

**In one sentence:** keep building in Claude Code, but hand the boring bulk work and the small checkable jobs to `lfo`, and point the finished app at the local model.

**Where the money goes, and who should do each part:**

| Work | Who does it | Why |
|---|---|---|
| Deciding the design, fixing hard problems | Claude Code, as now | thinking is worth paying for |
| Turning 500 PDFs or scans into clean text | an `lfo` bulk job, your own tools | free |
| A summary, title and tags for every document | an `lfo` bulk job, local model; cloud only for the ones that fail a check | pennies |
| Test questions with expected answers | an `lfo` bulk job | the same |
| A Compose file or a config file | `lfo run`, local model, checked by `docker compose config` | pennies |
| Answering questions in the finished app | AnythingLLM talking to the local model through the gateway | nothing in the cloud |

**Step 1. Tell Claude Code the tool exists.** Claude Code does not use the orchestrator by itself. Put this paragraph in the new project's `CLAUDE.md`:

```
## Spend: route bulk and checkable work through the orchestrator
Do not process many files yourself, and do not write simple config files yourself.
- Many files: <orchestrator folder>/lfo make-bulk-job <absolute folder> --job-id <name> --task-type <type> --data-class <class>
  then .../lfo submit-bulk <the job file it prints>, wait with .../lfo bulk-status <name>,
  and copy results here with LFO_ON_HOST=1 .../lfo bulk-export <name> <folder in this project>.
- One small job: write a TaskSpec YAML (see .../config/examples/) and run .../lfo run <file>.
- Before anything cloud-heavy: .../lfo spend.
Keep design and hard debugging here.
```

Expected: when you ask Claude Code to "summarise all the papers", it writes and starts a job instead of reading every paper itself.

**Step 2. Prepare the documents as a bulk job.** Put the files in one folder, then:

```
cd local-first-orchestrator          # the orchestrator's folder
./lfo make-bulk-job /path/to/your-rag-project/data/papers-text --job-id rag-summaries \
      --task-type summary --template quicktask_v0 --data-class cloud_allowed
./lfo submit-bulk runs/bulk-jobs/rag-summaries.yaml
./lfo bulk-status rag-summaries                          # wait until remaining is 0
LFO_ON_HOST=1 ./lfo bulk-export rag-summaries /opt/projects/dev-my-rag/data/summaries --ext .md
```

Expected: one summary file per paper in your project, plus `_lfo-export.json` saying which ran locally, which went to the cloud, and what each cost. Use `--data-class local_only` if the papers must never leave the machine; failures are then set aside for you instead of going to the cloud.

Two honest limits. First, the generic `summary` work type only checks "not empty", so rate a sample with `./lfo audit rag-summaries` before trusting it. Second, a new kind of work (say "extract gene names as JSON") needs one row in `config/capability-matrix.yaml` and one template in `config/templates.yaml` first. Ask Claude Code to add them, or ask for a draft split with `./lfo jobs run decompose-propose <type> <two example files>`. That is one cloud call, once.

**Step 3. Small jobs.** For a single checkable job, write a short YAML and run it:

```
./lfo run my-compose-service.yaml       # copy config/examples/taskspec-redis-service.yaml and change the text
```

Or send a sentence with tags through the web API (section 3.2): `#local` keeps it on the machine; `#frontier #cloud` lets it use the cloud, cheapest model first (`#frontier` alone is refused, because the material has not been allowed to leave the machine).

**Step 4. Point AnythingLLM at the orchestrator.** Two ways; the first is better.

*Through the orchestrator (checks, spend caps, a record of every question, the cloud as fallback when you allow it).* AnythingLLM's "Generic OpenAI" provider talks to the orchestrator's own chat endpoint:

```
services:
  anythingllm:
    environment:
      LLM_PROVIDER: generic-openai
      GENERIC_OPEN_AI_BASE_PATH: http://api:4100/v1
      GENERIC_OPEN_AI_MODEL_PREF: lfo-local        # lfo-cloud lets a question that fails its checks go to the cloud
      GENERIC_OPEN_AI_MODEL_TOKEN_LIMIT: 4096
      GENERIC_OPEN_AI_API_KEY: ${LFO_API_TOKEN}     # copy the value from the orchestrator's .env
      EMBEDDING_ENGINE: native
    networks: [default, lfo]
networks:
  lfo:
    external: true
    name: local-first-orchestrator_default
```

Expected: each question appears as a task on the web page with where it ran and what it cost. Apps that can set headers may add `X-LFO-Task-Type`, `X-LFO-Data-Class`, `X-LFO-Objective` or `X-LFO-Value-Class` to override the defaults.

*Straight to the local model (no checks, no record in the orchestrator).* Use the gateway with the local-only key instead:

```
services:
  anythingllm:
    # ...your existing settings...
    environment:
      LLM_PROVIDER: litellm
      LITE_LLM_BASE_PATH: http://litellm:4000
      LITE_LLM_MODEL_PREF: local-l0-placeholder
      LITE_LLM_MODEL_TOKEN_LIMIT: 4096
      LITE_LLM_API_KEY: ${LFO_KEY_LOCAL_ONLY}      # copy the value from the orchestrator's .env into this project's .env
      EMBEDDING_ENGINE: native
    networks: [default, lfo]
networks:
  lfo:
    external: true
    name: local-first-orchestrator_default
```

Expected: questions in AnythingLLM show up in Langfuse (http://127.0.0.1:3002) as calls to `local-l0-placeholder`, with no cloud cost. Port 3001, AnythingLLM's usual port, is already claimed by three stacks on this drive (`ops/list-ports.sh 3001`), so only one of them can run at a time.

**Be realistic about the local model.** On this 6 GB card it is small (1.5 billion parameters, 4,096 tokens). It is good enough to test the RAG end to end and poor at long, careful answers. The three-GPU build is where local answers get good.

**Step 5. Check the spend.** `./lfo spend` shows today and this month against the caps. `./lfo bulk-status <job>` shows what a job did.

**What it cannot do yet:**
- It does not watch Claude Code. Claude Code must be told, as in step 1.
- A chat question's only check is "the answer is not empty", so the cloud fallback rarely fires for chat. The value of routing AnythingLLM through the orchestrator today is the privacy gate, the spend caps and the record of every question.
- Results come back to your project only when you export them.

### 3.8b The web page, day to day

Open http://127.0.0.1:4101. It is a remote control for the whole system: every `lfo` command and every setting has a control on it, so nothing has to be looked up in this guide to be found.

| Page | What you do there |
|---|---|
| Home | See today's and this month's spend against the caps, whether the breaker is open, day or night mode, and the reminders that are due (Done, or ✕ to put one off for a week). |
| **Status** | The states of the system as **lit buttons** (a lit lamp is on; click one to change it): the GPU mode (normal, library, training: one is lit), the circuit breaker (lit when it is open; resetting asks for the reason), the API tier per provider and the Codex route (lit when their models are active), the **obs profile** as one lamp (lit when all nine of its services answer; an unlit or partly running one starts them all, a lit one stops them all after you type `obs`), and every Compose service (lit when it answers; click a lit one to stop it, an unlit one to start it). |
| **Commands** | Every `lfo` command, grouped, with a control for each argument: a switch for a flag, a selector of what exists for a job, model, task type or tool, chips for a set of names, a number box for a count. Each says what it does, whether it may cost money, where it runs and when it takes effect. **Run** shows its output live under the form. |
| Jobs | See every bulk job, and the last commands started from the page (all of them under **Actions**, each with its full output). Open a bulk job to **rate a random result** (Pass, Fail, Skip, with a note): after about 25 ratings the page says whether the whole job is good enough. Below that, the items the checks set aside for you. |
| A task | Opened from a job: why it ran where it ran, what it cost, which checks passed, the output, and **Correct it**. Your corrected version is kept as the right answer for that kind of work, and the original counts as a failure, so the routing learns. |
| Approvals | Cloud steps above `budget.approval_threshold_gbp`, every cloud step of `cloud_after_approval` work, and every ultracode run wait here. Approve or reject with a note. |
| **Settings** | Every setting with the control its value calls for: a drag switch for on/off, a slider with its number (editable) for a value with bounds, a number box for a count, a selector for a choice or a model. It saves as you change it ("saved ✓"). The legend says the unit, the bounds, the default and when a change takes effect; **changed** marks a value that differs from the default, and **Reset to default** puts it back. Machine settings (`.env`) and secrets are shown, never edited, here; a secret shows only whether it is set. |
| Models, Tools | What is registered, its prices, whether each of your tools is usable right now. |
| Reports | The weekly reports (`jobs run weekly-report`): spend, pass rates and proposed routing changes. |
| Topics | The chat topics you pinned, with their handovers. |

**Before anything runs, the page asks, in proportion to what it does.** A command that only reads runs at once. One that changes something asks you to confirm. One that may **spend money** (switching on an API provider or Codex, `run`, `submit`, a batch, a judge or a bake-off) shows today's and this month's spend against the caps in the question. One that **writes secrets into `.env`** (`gateway keys`) or cannot simply be undone (stopping a service, pinning every tool, recording new canary references) needs a word typed: the service's name, or the word the dialog shows. The caps still apply to everything.

**How a command runs.** The page never runs a command itself: it leaves a request in `runs/host-queue/`, and the host runner (installed in step 8 of part 2) checks it again against the list of commands and runs it as `./lfo ...` in its own process on this machine. Commands that start or stop containers run on the machine itself; the rest run inside the control-plane container, exactly as when you type them. A command can be stopped from its output panel (**Stop**), which also ends what it started inside the container. The header at the top right always shows the last command started from the page and its state; click it for the output.

**What stays on the command line:** `web` and `serve` (they are the page and the API; their services have lamps on Status), the keyboard rating loop of `audit JOB_ID` (the Jobs screen is its rating screen), `setup --host`, and a transcripts folder other than your own for `jobs run context-eval`. The Commands screen lists each with the reason. Other configuration is edited in its file, named on the Settings screen: the model registry `config/models.yaml`, tools `config/tools.yaml`, reminders `config/reminders.yaml`, task types `config/capability-matrix.yaml`, machines `config/hardware-profiles/`.

**With or without Tailscale.** Without a tailnet the page listens on this machine only (http://127.0.0.1:4101) and needs nothing else. With Tailscale, set `BIND_ADDR` to this machine's tailnet address (section 3.9) and open `http://<tailnet address>:4101` from your other devices; the host runner needs no change, because it works through a folder, not the network. Either way the login is what protects it: whoever has the password can stop services and switch on paid providers (within the caps), so keep it private and never bind it to `0.0.0.0`.

**Busy commands.** Only one GPU-mode switch, one gateway change and one service start or stop run at a time; the page says which one is still running. A GPU switch takes a few seconds into library or training mode and about a minute back to normal while vLLM starts (the button shows "switching to ..."). The page checks the Status lamps every 15 seconds and redraws when something changed.

The skin picker at the top changes the page's look (from the skins tool project, when it is on the drive).

### 3.8c The chat: topics and tasks

**Topics.** When a chat moves on to something new, the chat shows a notice. Under every reply there are three buttons:
- **Pin topic** writes a handover of the finished topic (what was settled, sources, open questions), adds it to the topic index, and opens a new chat that starts from a short summary instead of the whole history. Use it whenever a topic is done, notice or not.
- **Not yet** stops the notices for a few turns.
- **Aside** tells it the last messages were a tangent; the topic carries on.

Be realistic: on your past conversations the notice caught about half of the real topic changes, at under one unwanted notice per 20 messages (tuned that way so it does not nag). The Pin button always works.

**Tasks from the chat.** Start a message with `#task` to hand it to the orchestrator as a job instead of chatting about it. Other tags say how: `#local`, `#frontier`, `#opus`, `#fable` (level), `#cheap`, `#fast`, `#accurate` (goal), `#critical`, `#throwaway` (importance), `#cloud` (the data may leave the machine; without it, it never does), `#type:config_file` (the kind of work). The chat replies with the job's number and a link; the result is on the web page.

```
#task #local #type:config_file Define one Docker Compose service named cache using image redis:7 with restart unless-stopped.
```

### 3.8d Audiobooks (a tool, no model)

The narrator from `audiobook-from-ebook` is registered as a tool. Put EPUB files in a folder and run a bulk job; each book becomes an `.m4b` audiobook, checked for a length that fits its word count.
```
LFO_ON_HOST=1 ./lfo make-bulk-job /path/to/books --job-id my-audiobooks --task-type ebook_narration --template narration_v0 --data-class local_only --pattern '*.epub'
LFO_ON_HOST=1 ./lfo bulk-run runs/bulk-jobs/my-audiobooks.yaml
```
It runs on the CPU, about 11 minutes for a 9,000-word book, so it never competes with the local model for the GPU.

### 3.8e The API tier (when you add a key)

Everything is built and tested with stand-ins; it is off until you switch it on.

1. Create an API key at https://platform.claude.com and put credit on the account.
2. Put the key in `.env` as `ANTHROPIC_API_KEY=...`.
3. Switch the tier on:
   ```
   LFO_ON_HOST=1 ./lfo api-tier enable
   ```
   Expected: the four Claude models (Haiku 4.5, Sonnet 5, Opus 5, Fable 5.1) activated, the gateway restarted, both cloud keys updated, and `test call through the gateway: 'ok'`. `api-tier status` shows the state; `api-tier disable` switches it off again.

What changes once it is on:
- **Cheaper cloud steps.** An API call carries only its own prompt, not Claude Code's 36,000 tokens of context, so at every cloud step the planner compares the API models with Claude Code and usually picks Haiku or Sonnet. Local-only work still never reaches either.
- **A judge for audits.** `./lfo jobs run judge JOB_ID 25` has Haiku rate 25 accepted outputs of a cloud-permitted job (about a penny each; kept apart from your ratings). `./lfo jobs run judge-agreement` shows how often it agrees with your ratings. Trust it only after it agrees with your ratings at least 90% of the time over at least 20 items (`audit.judge_min_agreement`, 0.9).
- **Overnight batches at half price.** For a cloud-permitted bulk job that can wait:
  ```
  ./lfo batch submit runs/bulk-jobs/JOB.yaml anthropic-haiku-4-5      # prints a batch id and the estimated cost
  ./lfo batch status BATCH_ID                                          # in_progress, then ended (usually within the hour)
  ./lfo batch collect BATCH_ID                                         # checks every answer and files the results into the job
  ```
  Requests the API did not answer stay pending and are not billed. Add `--effort high` (or any level the model lists) to make every request in the batch think harder.
- **Optional:** `execution.c2_bare_with_api_key` runs Claude Code in its minimal mode with the key, with far less context per call. It bills the key, not your subscription, so it stays off unless you choose it.

The API costs real money, unlike the subscription: the caps apply to it in the same way, and `./lfo spend` shows it.

**OpenAI models by the API.** Put `OPENAI_API_KEY=...` in `.env` (key from https://platform.openai.com/api-keys), then:
```
LFO_ON_HOST=1 ./lfo api-tier enable --provider openai
```
Expected: the four OpenAI models activated, the gateway restarted, and a test call on GPT-5.6 Luna at effort `none`. Each provider is switched on and off on its own; the API tier stays on while either is.

### 3.8f OpenAI models on a ChatGPT subscription (Codex)

If you have a ChatGPT subscription, GPT models can run through `codex exec` without an API key, the way Claude runs through `claude -p`.

1. Log Codex in, on the host and in the control plane (queued jobs run there):
   ```
   npm install -g @openai/codex@0.154.0     # on the host, if you want host runs too
   codex login
   docker compose --env-file .env -f docker/compose.yaml exec control-plane codex login
   ```
   The control-plane image already carries Codex 0.154.0, and `~/.codex` is shared with it.
2. Switch the route on:
   ```
   LFO_ON_HOST=1 ./lfo codex enable
   ```
   Expected: where Codex is logged in, the four Codex models activated, and a test call answering `'ok'`. `./lfo codex status` shows both logins; `./lfo codex disable` switches the route off.

Codex runs read-only (it cannot change files), without saving sessions, with the prompt passed on its standard input. Not yet tried with a real subscription.

### 3.8g Learning from past runs

The system learns cost and time from what it has already run.
- **`./lfo jobs run learn`** compares several predictors of cost, time and output length against the plain percentile table, on the recorded runs. It uses a predictor only where it wins, and only for kinds of work with fewer than 20 runs. The benchmark is in `runs/learn/benchmark.json`. The `lfo-learn` timer runs it at 04:30.
- **`./lfo jobs run weekly-report`** writes the week's figures and proposed routing changes to `runs/reports/<year>-W<week>.md`. The `lfo-weekly-report` timer runs it on Monday at 06:00.
- **`./lfo jobs run advise`** lists kinds of work that a tool (code, no model) should take over, with the reason, and raises a reminder. Nothing is built without you.
- **`./lfo jobs run replay SETTINGS_FILE`** re-plans recorded items under different settings without running anything, and shows which first choices would change.

### 3.8h A public copy (only when you decide)

Nothing is ever published by the orchestrator. When you want a copy you could put on GitHub:
```
LFO_ON_HOST=1 ./lfo release build --version 0.9.1
bin/rookie-test.sh runs/release/<folder>/repo
```
Run the build on the host (`LFO_ON_HOST=1`), not in the container: it reads your login name to scan for it, and the container has no name for your user (it stops with `KeyError: 'getpwuid(): uid not found'`). `.env` is gitignored, and the build leaves it out of the copy every time, even from a repository that tracks it.
- **`release build`** makes a new repository under `runs/release/`. It has one commit, no history, machine paths rewritten, and a `LICENSE` from the `my-licensing` project's template (`release.licence_template`, which finds the project folder whatever its stage prefix). A strict scan looks for secrets, values from `.env`, this machine's names, your git identity, tailnet addresses and e-mail addresses. `report.md` beside the copy says READY or NOT READY and lists each finding by file, line and rule, never the secret itself. Push is refused by a hook until you remove it deliberately. Reviewed exceptions go in `config/release.yaml`, each with a reason; it also names the file shipped in place of another (`substitute`: `docs/release/HANDOVER.md` becomes the copy's `HANDOVER.md`), and a rewrite rule that no longer matches blocks the build. The copy's `.gitignore` always lists `.env`. The public contact address in the licence is yours to choose: set `release.licence.contact`, or the copy stays NOT READY.
- **`bin/rookie-test.sh`** clones the copy, runs `install.sh` in an empty home folder, and runs the self-test. It proves another machine can install it. It cannot prove a person can follow the documents: that half is someone reading this guide on another machine.

### 3.8i Claude Code sessions hand work to it

Claude Code sessions on this machine can pass narrow, checkable work to the orchestrator instead of doing it with the frontier model: summaries, extraction, the same prompt over many files, OCR, Compose files. Connect a Claude Code profile once:
```
bin/install-claude-integration.sh --profile personal              # ~/.claude
bin/install-claude-integration.sh --profile work /path/to/profile # a second profile (the folder its CLAUDE_CONFIG_DIR names)
```
Expected: `ok    skill: .../skills/local-first-orchestrator/SKILL.md` and `ok    SessionStart hook (--profile ...)`. It is safe to re-run (after an update, re-run it to refresh the skill); it backs up `settings.json` first and keeps every other setting and hook.

What a new session then gets:
- **A status line at start**, from `bin/lfo-session-status`: `Local-First Orchestrator: UP (GPU mode normal, breaker closed)` or `DOWN`. Check it by hand with `bin/lfo-session-status --profile personal` (prints one line of JSON).
- **The skill `local-first-orchestrator`**: what to delegate and what not, the data-class rules, the `./lfo run` and bulk commands, and to read every output before using it (`verified` proves shape, not truth).

The profiles differ in one rule. `personal` uses `local_only` by default and `cloud_allowed` only when you say so. `work` may use **`local_only` only**, because the cloud tier runs Claude Code on the account mounted into the control plane (`~/.claude`), and a wider data class would move work material to that account. Delegated outputs are written to `runs/` on this machine either way.

A session never starts the stack, switches GPU modes or resets the breaker by itself; when the line says DOWN it does the work itself and says so. To disconnect a profile, delete its `skills/local-first-orchestrator` folder and the hook whose command names `lfo-session-status` in its `settings.json` (or open `/hooks` in Claude Code).

### 3.9 Reaching it from other devices

By default everything listens on the machine itself (`BIND_ADDR=127.0.0.1`) and nothing is reachable from the network; that is complete on its own. To use it from your other devices over Tailscale, set `BIND_ADDR` to this machine's Tailscale address (`tailscale ip -4` prints it), run `up -d`, and use that address instead of 127.0.0.1. Host commands still look for 127.0.0.1: before any `LFO_ON_HOST=1 ./lfo ...` or `.venv/bin/python -m orchestrator ...` command, export `LFO_GATEWAY_URL=http://<tailnet address>:4000`, `PREFECT_API_URL=http://<tailnet address>:4200/api` and `POSTGRES_HOST=<tailnet address>`. Commands through `./lfo` without `LFO_ON_HOST` need no change. Keep the logins: the private network is not a login. Never set `BIND_ADDR=0.0.0.0`. If this machine is ever restored from backup, Tailscale must be signed in again; its identity is deliberately not backed up.

### 3.10 Secrets

All secrets are in `.env` and nowhere else; the file is excluded from git. `./lfo settings secrets` lists which are set without showing values. To rotate one, change it in `.env` and run `up -d`. They are not encrypted at rest in this version.

### 3.11 When something goes wrong

| You see | Cause | Do |
|---|---|---|
| `FAIL  .venv missing` | not installed | `./install.sh` |
| `FAIL  ... is stale; run: ...` | a generated file is out of date | run the command the message names |
| a service stays `unhealthy` | first start still pulling or migrating | wait ten minutes; then `docker compose ... logs <service>` |
| vLLM restarts forever on a 6 GB card | out of GPU memory | the four `.env` values in step 2 |
| `refused` missing in `gateway test` | keys not created or gateway down | `gateway keys`, then check http://127.0.0.1:4000/health/liveliness |
| `HTTP 503 ... local tier L0 is paused: GPU mode library` from the chat or API | a GPU mode holds the card | `./lfo gpu-mode normal`, or wait for the automatic return when the library is idle |
| `docker/data/ollama must exist and be writable` | Docker created the folder as root | run the `docker run ... chown` command the message prints; nothing was stopped |
| the gateway answers `Invalid model name` (HTTP 400) for a model you just added | the gateway kept its old model list | `docker compose ... up -d --force-recreate litellm`, then `./lfo gateway sync` |
| `research key missing` in `gateway test` | the key predates this feature | `./lfo gateway keys` (creates only the missing key) |
| the call does not appear in Langfuse | gateway started before Langfuse | `docker compose ... up -d litellm` |
| `tier chain: (none...)` in explain | task type unknown, or no active model for the level on this machine | add the task type, or set a model `active` |
| `value_class=critical forces ...` | conflicting objective | remove `objective` or match the preset |
| `401` from the API | missing or wrong token | send `Authorization: Bearer <LFO_API_TOKEN from .env>`; after changing the token, `docker compose ... up -d api` |
| `breaker is open: subscription limit ...` | Claude Code answered "You've hit your session limit" (the 5-hour window); the adapter refuses it and opens the breaker so a bulk job stops instead of paying for sentences | wait for the reset time in the message, then `./lfo breaker reset "limit reset"` |
| `breaker is open: ...` | the control arm's checks failed too often, or a provider returned 429 | read the reason, fix the cause, then `./lfo breaker reset "reason"` |
| `Permission denied` under `runs/` | files written by the containers before they ran as your user (before 12 September 2026) | `docker compose ... exec control-plane chown -R $(id -u):$(id -g) /app/runs`; `install.sh` now sets `LFO_UID`/`LFO_GID` in `.env` |
| the web page refuses to start: `LFO_WEB_USER, LFO_WEB_PASSWORD and LFO_WEB_SECRET must be set` | `.env` from before the web page existed | re-run `./install.sh`, or copy the three lines from `.env.example` and invent values; then `docker compose ... up -d web` |
| `webui-install`: sign-in returned no token or HTTP 400 | the chat's admin account was created by hand before `WEBUI_ADMIN_*` existed | put that account's email and password into `WEBUI_ADMIN_EMAIL` and `WEBUI_ADMIN_PASSWORD` in `.env` |
| no topic notice ever appears | the finished topic is below `context.size_floor_tokens` (8,000), or the notice is snoozed | press Pin topic yourself; lower the floor on the Settings page |
| the narrator runs out of GPU memory | it takes the GPU whenever it can see one | the registered contract hides the GPU (`CUDA_VISIBLE_DEVICES=`); run it only through `lfo` |
| a bulk job failed with `unknown provider` or another configuration error after an edit | a job from before 13 September 2026 read `config/` live while it was being edited | submit it again: finished items are skipped, and jobs now keep a copy of `config/` from their start |
| `refused: run setup inside the control plane` | `setup` was run with the host Python; the deployment would point the container at the read-only drive | `./lfo setup` (the wrapper runs it in the container) |
| a `cloud_after_approval` task or an ultracode run waits instead of running | both always need your approval (since 13 September 2026) | approve it on the web page's Approvals screen, or `./lfo approve <run id>` |
| `usage error: --flag needs a value` | a command flag was given without its value | add the value, for example `--provider openai` |
| `effort X is not in the efforts of model Y` | a level the model does not accept was planned or pinned by hand | use one of the levels in that model's row in `config/models.yaml` |
| `codex is not logged in anywhere` | `codex login` not done, or done only on the host | `codex login`, and `docker compose ... exec control-plane codex login` for queued jobs |
| `prompt-optimise` or `knob-tune` fails with `No module named gepa` or `optuna` in the container | the control-plane image predates them | `docker compose ... build control-plane`, then `up -d control-plane`, then `./lfo setup` |
| `release build` says NOT READY | a finding or a blocker in `report.md` | fix the file, or add a reviewed exception with a reason to `config/release.yaml`; set `release.licence.contact` |
| `./lfo run` stops with `ValueError: input not found: <path>` | the control-plane container sees only this project and `tools.root`; the file is elsewhere, or the path is wrong | run on the host: `LFO_ON_HOST=1 ./lfo run FILE`, or put the input under the project; the task is refused before any model call, so nothing was spent |
| `release build` says "replace rule matched nothing" | the text a rule in `config/release.yaml` rewrote was edited, so the new wording would ship unreviewed | read the new wording, then update the rule's `from`, remove the rule, or mark it `optional: true` |
| a command on the web page says "waiting: the host runner has not picked this up" | the host runner is not installed, or its path unit stopped | `./install.sh --timers`; then `systemctl --user status lfo-host-runner.path` (expected `active (waiting)`) |
| `lfo-host-runner.path` is `failed` with `trigger-limit-hit` | the dispatcher failed on every start, so systemd stopped starting it | `journalctl --user -u lfo-host-runner.service -n 20` names the error; fix it, then `systemctl --user reset-failed lfo-host-runner.path lfo-host-runner.service && systemctl --user start lfo-host-runner.path` |
| **Run** answers `refused: ...` at once | the command, an argument, or the typed word did not pass the checks (an unknown id, a character such as `;` in a text box, a second GPU switch while one runs) | the message says which; correct it and run again |
| a command from the page fails with `failed to connect to the docker API` | it ran inside the container but needs the Docker CLI on the machine | run it on the host (`LFO_ON_HOST=1 ./lfo ...`) and report it: its entry in `orchestrator/commands.py` needs `runs_on="host"` |
| a change to the page's code does not show | the web service loaded the code when it started | `./lfo stack start web` does not restart a running service: `docker compose --env-file .env -f docker/compose.yaml restart web` |
| a lamp on Status is dashed | the service cannot be asked from where the page runs (a page started with `lfo web` on the host cannot reach services that are not published) | use the page in the `web` container, or `./lfo stack status` |
| port already in use | another program on 3000, 3002, 3004, 4000, 4100, 4101, 4200, 8002, 9090, 9092, 9835 or 15432 | check who holds it with `ss -ltnp | grep :<port>` (on the owner's drive: `/opt/projects/ops/list-ports.sh <port>`), then change the port in `.env` (`GRAFANA_HOST_PORT`, `VLLM_HOST_PORT`) or `docker/compose.yaml` |

### 3.12 What is coming

Everything planned for version 1 is built. What is left needs something outside the software: an API key (live tests of the API tier, the judge and batches), a ChatGPT subscription (the Codex route), the three-GPU build (the strong local model, real GPU leases, night copies), and your ratings of the full newsletter run. Fine-tuning a local model on your corrections is version 2.
