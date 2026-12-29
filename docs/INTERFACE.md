# Interface: the orchestrator as middleware

The Local-First Orchestrator sits between things that have work (a chat UI, a CLI, Superstack, sovereign-agent, future stacks) and things that do work (local engines, Claude Code, provider APIs). This document is the contract: what goes in, what comes out, how parameters are set, how calculations are started, and how the contract changes over time. Version: interface v0 (M2, 12 September 2026; additions through 13 September 2026 listed per row). Everything listed works today unless its status column says otherwise.

## 1. Entry points (work in)

| Entry | How | Status |
|---|---|---|
| TaskSpec file | `./lfo explain FILE.yaml` prints the plan; `./lfo run FILE.yaml` runs it in-process; `./lfo submit FILE.yaml` runs it as a workflow (approval gate, lane and GPU limits); `status`, `approve`, `reject` follow it | works |
| Bulk job file | `./lfo submit-bulk JOB.yaml [N]`: a shared TaskSpec plus a list of items, run under the batch lane with per-item checkpoints (`runs/bulk/<job_id>/`), resumable; `bulk-status JOB_ID`; `make-bulk-job DIR ...` writes the job file from a folder of inputs (absolute paths; the drive is mounted read-only in the control plane at the same path) | works (M2, one GPU) |
| Decomposition | `config/decompositions.yaml` names, per task type, the parts a task is split into: `code` steps (deterministic, free, local) and `model` steps (through the cascade; `cloud: never` pins one local). `overrides.decompose: false` runs the task whole. The envelope carries `parts` (id, kind, tier, cost, latency, passed). `jobs run decompose-propose TASK_TYPE EXAMPLE...` asks the frontier model for a draft, written to `runs/proposals/` for review | works (12 September 2026, BR-02 v0) |
| Tool tier | A task type whose Capability Matrix row names a registered tool (`tool: <id>`, tool status active, contract stated, pinned) gets a plan on the no-model tier `L-1:tool:<id>:k1`; inputs of `kind: image` reach it as file paths. Batch tools (`contract.batch: true`) run once per bulk job (`bulk-run FILE` on the host); a GPU-exclusive tool (`contract.gpu: exclusive`) pauses the local engine around the run and the swap is recorded in the job status | works (M3) |
| Audit | `./lfo audit JOB_ID`: a person rates a seeded random sample of verifier-accepted outputs; Wilson bounds on the raw counts decide accept, reject, continue or undecided against `audit.*`; `--review` lists verifier-rejected items; `runs/bulk/<job_id>/audit.json` | works (M3) |
| Python | `orchestrator.executor.run_task(TaskSpec, root, settings)` in-process; `prefect.deployments.run_deployment("orchestrate/default", parameters={"taskspec": ...})` as a workflow | works |
| HTTP | `orchestrator/api.py`, port `LFO_API_PORT` (4100) on `BIND_ADDR`, bearer token `LFO_API_TOKEN`: `GET /health`; `POST /tasks` (TaskSpec body) returns `{run_id, task_id}`; `POST /tasks/from-text` (`{"text": "... #tags", "task_type"?, "template_id"?}`); `GET /tasks/{run_id}` returns state plus the envelope when finished; `GET /tasks/{run_id}/explain`; `POST /tasks/{run_id}/approve` and `/reject` (`{"note"}`) | works (M1) |
| Chat tags | `orchestrator/tags.py`: `#local #frontier #opus #fable` (level), `#instant #effort-low #effort-medium #effort-high #extra-high #xhigh #effort-max #ultracode` (effort, since 13 September 2026), `#cheap #fast #accurate #factual` (objective), `#throwaway #useful #important #critical` (value), `#batch #interactive` (lane), `#cloud #cloud-approval #localonly` (data class; default local_only). Reached through `/tasks/from-text`, and from the chat window with the Open WebUI filter `openwebui/lfo_tags_filter.py`: a message starting with `#task` (plus `#type:<task_type>`) becomes a job | works (M5) |
| OpenAI-compatible gateway | LiteLLM with a per-client virtual key; the key's model list enforces the data class. Clients using it bypass the planner | works |
| OpenAI-compatible orchestrator endpoint | `POST /v1/chat/completions`, `GET /v1/models` on the API (bearer `LFO_API_TOKEN`): model `lfo-local` (local_only) or `lfo-cloud` (cloud_allowed); headers `X-LFO-Task-Type`, `X-LFO-Data-Class`, `X-LFO-Objective`, `X-LFO-Value-Class`, `X-LFO-Template` override. The conversation becomes a `chat_turn` task (template `chat_v0`, which keeps the newest messages when the window is short) and runs through the planner, checks and caps; `stream: true` returns the answer as one chunk. The response carries `lfo: {task_id, passed, tier, model_id, cost}` | works (M5) |
| Context Manager | `POST /context/turn {chat_id, text, embedding}` returns whether to suggest a topic split; `POST /context/action {chat_id, action: pin, not_yet or aside, messages}`; `GET /context/topics`. The Open WebUI filter `openwebui/lfo_context_filter.py` and the action `openwebui/lfo_topic_actions.py` call these; `lfo webui-install` loads all plug-ins | works (M4) |
| Effort and routes | TaskSpec `overrides.effort` (none, low, medium, high, xhigh, max, ultracode; aliases instant and extra high) pins one level; otherwise the band `routing.default_effort` to `routing.max_effort`, or a Capability Matrix row's `effort_start`/`effort_top`. Plan ids carry the level (`C2:claude-code-sonnet:medium:k1`); the envelope's `explain.chosen_plan` shows it. `routing.claude_route` and `routing.openai_route` (auto, api, cli) choose between the API and the subscription CLI per provider | works; ultracode and the OpenAI routes untested live |
| Subscription CLIs (C2) | Claude by `claude -p` (models `claude-code-*`); OpenAI by `codex exec` (models `codex-*`, dormant until `lfo codex enable`, which checks `codex login` on the host and in the control plane) | Claude works; Codex built and tested with stand-ins |
| API tier (C1) | `lfo api-tier status|enable|disable [--provider anthropic|openai]` (needs `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`); C1 models are offered beside the subscription CLIs at every reachable cloud step unless a Claude Code model is pinned; calls send `reasoning_effort` with a `max_tokens` large enough for thinking; `lfo batch submit JOB MODEL [N] [--effort LEVEL]|status|collect` (Message Batches, half price, cloud-permitted jobs only, results filed into the job like a run); `jobs run judge JOB [N] [MODEL]` and `jobs run judge-agreement` (ratings in `runs/bulk/<job>/judge.json`) | built and tested with stand-ins; live once the owner adds a key |
| Learning and advice | `jobs run learn` (runs/learn/benchmark.json, models per target), `jobs run weekly-report` (runs/reports/<year>-W<week>.md), `jobs run advise`, `jobs run replay [SETTINGS_FILE] [JOB...]`; nightly and weekly timers; the Reports and Tools pages | works (M6) |
| Evaluation Suite | Golden sets in `config/golden/<task_type>/`; `jobs run bake-off TASK_TYPE [--include-cloud] [--approve] [--limit N]` (evidence `runs/bakeoff/<type>-<stamp>.json`, quality cells `golden|type|model|effort|template` read by the planner); `jobs run golden-refresh TASK_TYPE [--approve]` (`runs/golden/`); evaluation jobs check their cloud estimate against the day and month caps and write every cloud call to `plan_trace`; `jobs run prompt-optimise TASK_TYPE [--reflector MODEL] [--calls N] [--approve]` and `jobs run knob-tune STUDY_FILE` (proposals in `runs/proposals/`, never applied) | works (13 September 2026); bake-off verified live, the tuners with stand-ins |
| Release | `lfo release build [--version V] [--out DIR]`: a one-commit copy under `runs/release/` with `report.md` and `report.json` (READY or NOT READY; findings by file, line and rule); `bin/rookie-test.sh [--keep] REPO` | works; never publishes |
| Web page | http://BIND_ADDR:4101 (`lfo web`, Compose service `web`), login `LFO_WEB_USER`/`LFO_WEB_PASSWORD`: home, settings (controls from the registry's hints, validated writes), models, tools, approvals, jobs with the audit rating screen and the review queue, the task view with the corrections form, topics | works (M5) |

Input kinds: `text` (inline), `file` (read as text), `image` (a path; never read as text; for tools and vision-capable tiers), `ref` (resolved by templates that know them). The TaskSpec is the only unit of work. Its schema is `schema/taskspec-v0.json` (generated); its rules are in `orchestrator/taskspec.py`. External stacks integrate by producing TaskSpecs, never by calling engines directly.

## 2. Exit points (results out)

The result envelope, written by the executor to `runs/<task_id>/result.json` and returned under `result` by `GET /tasks/{run_id}` once the run has finished (fields as of M2; additions follow the change policy below):

```yaml
interface_version: 0
task_id: ...
status: done | deferred_for_review | deferred_budget | failed       # deferred_budget: every permitted plan was refused by a cap and nothing ran; deferred_for_review: an output exists but did not pass the checks; a person decides. The run state (queued, running, suspended) comes from the flow run
input_truncated: null | [kept_chars, total_chars]  # R7 cut the input to the local engine's window
outputs: [{kind: file, path: runs/<task_id>/output.txt}]   # references, never inline blobs
first_plan: "L0:model:k1"                          # the plan tried first, before resamples or escalation
explain: {text: <the EXPLAIN block>, chosen_plan: "L0:model:k1", tier: L0, model_id: ..., attempts: 1}
cost: {simulated: true, currency: GBP, amount: 0.0, tokens_in: 0, tokens_out: 0}
verification: {passed: true, verifiers: [{name, passed, reason}]}
parts: [{id, kind, tier, cost, latency_s, passed, info}]   # present when the task ran as a decomposition (BR-02)
control_arm: false                                # true when this run was also audited for the breaker
trace: postgres | runs/plan_trace.jsonl           # where the plan_trace row went
```

Bulk jobs also leave `runs/bulk/<job_id>/config-snapshot-<time>-<random>/`, the configuration each start ran with. Planned additions: a `needs_approval` status when the envelope is written before execution, `per_tier` cost, `trace_id` (Langfuse), `version_vector`. The audit's bound is per job, in `runs/bulk/<job_id>/audit.json` and merged into `bulk-status`, not per item. Corrections (definition section 13): a correction made on the web page is written to `runs/<task_id>/correction.txt` and appended to `runs/corrections/<task_type>.jsonl` as `{task_id, tier, original, corrected, at}`, and counts as a fail rating in the job's audit. Topic handovers: `runs/context/topics/<slug>.md` and `00-Index.md`. Other exits today: the EXPLAIN text in `runs/<task_id>/explain.txt`, `plan_trace` rows in Postgres (JSONL fallback), bulk status in `runs/bulk/<job_id>/status.json` (counts, an ETA with P50 and P90 from bootstrapped item durations) and per-item records, Langfuse traces and Prometheus metrics (obs profile), the approval queue in the Prefect UI, the breaker state in `runs/breaker.json`, verifier tables in `runs/verifier-tables.json`.

## 3. Settings interface (parameters in)

Every settable parameter is declared once in `orchestrator/settings.py` and documented in the generated `docs/SETTINGS.md`. Values are set in `config/settings.yaml`, per run through `LFO_<KEY>` environment variables, or with `python -m orchestrator settings set KEY VALUE`, which validates before writing. Models are set in `config/models.yaml`; task types in `config/capability-matrix.yaml`; machine facts in `config/hardware-profiles/`.

The registry carries, for each parameter, the type, default, range or options, unit, owning component, whether a restart is needed, and a derived GUI control hint (toggle, radio for up to five options, dropdown for more, slider with a number box for bounded numbers). The web page's Settings screen renders controls from this registry, so adding a setting adds a control.

## 4. Jobs interface (calculations to start)

`python -m orchestrator jobs list` shows every optimisation job with its milestone; `jobs run NAME` runs it or refuses with the milestone. All declared jobs are implemented as of 13 September 2026: stats-refresh, canary, bake-off, golden-refresh, verifier-calibrate (2x2 tables from `config/labelled/<task_type>.yaml`; the combined false-accept rate caps the planner's sample count against `verification.per_item_error_budget`), decompose-propose, judge, judge-agreement, learn, weekly-report, advise, replay, context-eval, ocr-eval, breaker-check (CUSUM over the control arm's outcomes with `breaker.k` and `breaker.h`), audit, prompt-optimise, knob-tune. Each job, when implemented, takes its parameters from the settings registry and writes its results to the Statistics Store and to a report file; none mutates settings.

## 5. Integrating external stacks

- **As a client** (Superstack, sovereign-agent's planner, a script): produce a TaskSpec, submit it through any entry point, poll or receive the envelope. The data class on the TaskSpec is enforced regardless of what the client asks for.
- **As an execution engine** (sovereign-agent running a coding task under its own guardrails): register a provider in `orchestrator/models.py` (`PROVIDER_ENGINE`) and an engine binding in the hardware profile; the model rows in `config/models.yaml` then make it routable. Done this way for Codex (`codex_cli`, 13 September 2026); the shape is the same as the Claude Code adapter.
- **Models under test** (tuned or abliterated variants): register them with `status: testing`. They are never routed automatically. To route one deliberately, give it `allowed_for: [tasks, evaluation]` and either set `routing.allow_testing_models: true` for the run or `overrides.allow_testing_models: true` on the TaskSpec; EXPLAIN logs the inclusion as deliberate.
- **Secrets:** all in `.env`, indexed by the `secret.*` entries of the settings registry, read through `Settings.secret()`; not encrypted in the first versions; see the Secrets section of `docs/SETTINGS.md`.

## 6. Change policy

- The envelope carries `interface_version`; fields are added, never repurposed. Removing a field takes one milestone of deprecation with the replacement present.
- Settings follow the lifecycle rules at the end of `docs/SETTINGS.md` (since, deprecated, replaces; old keys read for one milestone).
- Model, gateway and engine swaps are configuration changes; when code must change, it lands with a setting that restores the old behaviour for one milestone.
- Every change to this contract is recorded in `HANDOVER.md` under decisions, with the date.
