"""The command catalogue: every `lfo` command and sub-command, declared once.

Why a catalogue: the command line is hand-parsed (`orchestrator/__main__.py`), so there is no argument parser to
introspect. The owner asked for a web page exhaustive of the software's controls (14 September 2026), and a page
written by hand falls behind the software the first time a command is added. So each command is declared here with
its arguments, what it does, where it runs and what it may cost, and four things are derived from this one source:

- the command list `python -m orchestrator --help` prints, and `docs/COMMANDS.md` (generated artefacts);
- the web page's Commands screen, one control per argument (`orchestrator/web/controls.py`);
- the host runner's validation: a request from the page becomes an argv only through `build_argv`, which refuses an
  unknown command, argument, choice or id, so nothing a browser sends reaches a process unchecked;
- `tests/test_commands.py`, which walks `__main__.py`'s dispatch and fails when a command word or flag has no entry.

Arguments that name something that exists (a bulk job, a model, a task type) are `ref` arguments: the page offers
the names that exist as a selector, and `build_argv` refuses a name that is not among them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

ARG_KINDS = ("text", "int", "float", "choice", "flag", "ref", "refs", "path", "uuid", "id")
EFFECTS = ("read", "change", "spend", "writes_env", "destroy")
GROUPS = ("Run and submit", "Bulk jobs", "Audit and review", "Spend and providers", "Gateway", "GPU", "Services",
          "Models and tools", "Evaluation and learning", "Reminders", "Settings", "Release", "Health and reference")
# What each effect asks of the person before it runs (owner's rules, 14 September 2026).
CONFIRMATION = {"read": "none", "change": "confirm", "spend": "spend", "writes_env": "typed", "destroy": "typed"}
EFFECT_LEGEND = {"read": "reads and prints; changes nothing", "change": "changes the system's state or files",
                 "spend": "may spend money on a cloud provider, within the caps", "writes_env": "writes secrets into .env",
                 "destroy": "overwrites or stops something that cannot simply be undone"}

EFFORT_LEVELS = ("none", "low", "medium", "high", "xhigh", "max", "ultracode")  # orchestrator/effort.py LEVELS
DATA_CLASSES = ("local_only", "cloud_allowed", "cloud_after_approval")  # taskspec.DataClass
TIER_OVERRIDES = ("local", "cloud", "opus", "fable")  # taskspec.TierOverride
PROVIDERS = ("anthropic", "openai")  # apitier.PROVIDER_KEYS
GPU_MODES = ("normal", "library", "training")  # gpu_mode.MODES

# Free text reaches a process as one argv element, never through a shell, so these characters are harmless there.
# They are refused anyway, as defence in depth: no reason, note or name this software asks for needs them.
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f;|&$`<>\\]")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


@dataclass(frozen=True)
class Arg:
    """One argument of a command. `name` is its key in a request and its label on the page."""
    name: str
    kind: str
    help: str
    flag: Optional[str] = None       # "--effort" for an option; None for a positional argument
    required: bool = True
    options: tuple = ()              # choice
    ref: Optional[str] = None        # ref, refs: which registry names the values (see REFS)
    min: Optional[float] = None
    max: Optional[float] = None
    pattern: Optional[str] = None    # text: the whole value must match
    base: str = "root"               # path: "root" (this repository, relative) or "tools" (under tools.root, absolute)
    must_exist: str = "file"         # path: file | dir | parent (the folder it goes into must exist)
    cli_only: str = ""               # the reason the page does not offer this argument (the command still runs without it)

    def placeholder(self) -> str:
        return self.name.upper().replace("-", "_")


@dataclass(frozen=True)
class Command:
    """One command or sub-command. `id` is unique; `path` is the words that start its argv."""
    id: str
    path: tuple
    help: str
    group: str
    args: tuple = ()
    fixed: tuple = ()                # flags always passed: a variant of a command (`audit JOB --status`)
    runs_on: str = "container"       # container (./lfo sends it there) | host (the host venv; needs the Docker CLI or the drive)
    effect: str = "read"
    lock: Optional[str] = None       # gpu | gateway | services: at most one running job per lock
    page: str = "run"                # run | screen:<endpoint> (another screen is its control) | none
    reason: str = ""                 # why the page does not run it, when page is not run
    takes_effect: str = "now"        # what a change takes effect on, for the legend
    confirm_arg: Optional[str] = None  # typed confirmation: the value of this argument; otherwise the last word of path

    @property
    def confirmation(self) -> str:
        return CONFIRMATION[self.effect]

    def typed_word(self, values: dict) -> Optional[str]:
        """The word a person must type before a typed-confirmation command runs."""
        if self.confirmation != "typed":
            return None
        if self.confirm_arg:
            return str(values.get(self.confirm_arg, ""))
        return self.path[-1].lstrip("-") if not self.fixed else self.fixed[-1].lstrip("-")

    def usage(self) -> str:
        parts = list(self.path)
        for a in self.args:
            if a.flag is None:
                word = a.placeholder() + ("..." if a.kind == "refs" else "")
                parts.append(word if a.required else f"[{word}]")
        parts += list(self.fixed)
        for a in self.args:
            if a.flag is not None:
                word = a.flag if a.kind == "flag" else f"{a.flag} {a.placeholder()}"
                parts.append(word if a.required else f"[{word}]")
        return " ".join(parts)


A = Arg
C = Command
_JOB = A("job_id", "ref", "a bulk job (runs/bulk/<job>)", ref="bulk_jobs")
_TASKSPEC = A("file", "ref", "a TaskSpec file", ref="taskspec_files")
_JOB_FILE = A("job_file", "ref", "a bulk job file (runs/bulk-jobs/ or config/examples/)", ref="job_files")
_LIMIT_N = A("n", "int", "only the first N items", required=False, min=1, max=1_000_000)
_APPROVE = A("approve", "flag", "permit estimated cloud spend above evaluation.max_spend", flag="--approve", required=False)
_PORT = A("port", "int", "the port to listen on", flag="--port", required=False, min=1, max=65535)

CATALOGUE: tuple[Command, ...] = (
    # ---- Run and submit
    C("run", ("run",), "run a TaskSpec end to end here: plan, execute, verify, one escalation, trace", "Run and submit",
      (_TASKSPEC, A("approve", "flag", "permit cloud steps above budget.approval_threshold_gbp", flag="--approve", required=False)), effect="spend"),
    C("submit", ("submit",), "start a TaskSpec as a Prefect flow run (approval gate, lane and lease limits); prints the run id", "Run and submit",
      (_TASKSPEC,), effect="spend", takes_effect="queued now; runs when its lane has a slot"),
    C("status", ("status",), "state of a flow run", "Run and submit", (A("run_id", "uuid", "the flow run id `submit` printed"),)),
    C("approve", ("approve",), "resume a run suspended for approval, approved", "Run and submit",
      (A("run_id", "uuid", "the suspended run"), A("note", "text", "why", required=False)), effect="spend",
      page="screen:approvals", reason="the Approvals screen lists the suspended runs with their EXPLAIN and approves or rejects each"),
    C("reject", ("reject",), "reject a run suspended for approval", "Run and submit",
      (A("run_id", "uuid", "the suspended run"), A("note", "text", "why", required=False)), effect="change",
      page="screen:approvals", reason="the Approvals screen lists the suspended runs with their EXPLAIN and approves or rejects each"),
    C("explain", ("explain",), "load a TaskSpec and print EXPLAIN: the permitted tier chain and the reasons", "Run and submit", (_TASKSPEC,)),
    C("setup", ("setup",), "create the lane and GPU-lease concurrency limits for this profile and register the flow deployments (Prefect)", "Run and submit",
      effect="change", takes_effect="now; the lfo-mode-refresh timer also re-applies it every 15 minutes"),
    C("setup-host", ("setup",), "register the deployments for a worker that runs on this host", "Run and submit", fixed=("--host",), runs_on="host",
      effect="change", page="none", reason="only for a Prefect worker on the host, which this deployment does not run; the container's setup is the one to use"),
    # ---- Bulk jobs
    C("make-bulk-job", ("make-bulk-job",), "write a bulk job file from a folder of input files", "Bulk jobs",
      (A("dir", "path", "folder of input files (under tools.root, as the container sees the drive)", base="tools", must_exist="dir"),
       A("job_id", "text", "name of the job (letters, digits, dot, dash, underscore)", flag="--job-id", pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}"),
       A("task_type", "ref", "task type from the Capability Matrix", flag="--task-type", ref="task_types"),
       A("template", "ref", "prompt template (default quicktask_v0)", flag="--template", required=False, ref="templates"),
       A("data_class", "choice", "where the items' data may go (default local_only)", flag="--data-class", required=False, options=DATA_CLASSES),
       A("limit", "int", "only the first N files", flag="--limit", required=False, min=1, max=1_000_000),
       A("tier", "choice", "pin the tier: local never leaves the machine; cloud, opus, fable start in the cloud", flag="--tier", required=False, options=TIER_OVERRIDES),
       A("pattern", "text", "file name pattern (default *.txt)", flag="--pattern", required=False, pattern=r"[A-Za-z0-9*?._\[\]-]{1,40}"),
       A("escalation_template", "ref", "template the cloud uses to correct a rejected local draft", flag="--escalation-template", required=False, ref="templates"),
       A("out", "path", "where to write the job file (default runs/bulk-jobs/<job>.yaml)", flag="--out", required=False, must_exist="parent")),
      effect="change"),
    C("submit-bulk", ("submit-bulk",), "start a bulk job as a Prefect flow run; bulk-status reads its progress", "Bulk jobs",
      (_JOB_FILE, _LIMIT_N), effect="spend", takes_effect="queued now; runs in the batch lane (throttled or held by day)"),
    C("bulk-run", ("bulk-run",), "run a bulk job in this process on the host (no Prefect): the way to run a GPU-exclusive tool job", "Bulk jobs",
      (_JOB_FILE, _LIMIT_N), runs_on="host", effect="spend", takes_effect="now, for as long as the job takes (a GPU-exclusive tool pauses the local engine)"),
    C("bulk-status", ("bulk-status",), "progress of a bulk job, with its audit verdict", "Bulk jobs", (_JOB,)),
    C("bulk-export", ("bulk-export",), "copy a finished job's outputs into another project's folder, with _lfo-export.json; never overwrites a file it did not write", "Bulk jobs",
      (_JOB, A("dest", "path", "destination folder under tools.root (it or its parent must exist)", base="tools", must_exist="parent"),
       A("ext", "text", "extension of the files written (default .txt)", flag="--ext", required=False, pattern=r"\.[A-Za-z0-9]{1,10}"),
       A("include_deferred", "flag", "also export items set aside for review", flag="--include-deferred", required=False)),
      runs_on="host", effect="change"),
    C("batch-submit", ("batch", "submit"), "send a cloud-permitted job's pending items as one Message Batch at half price, after checking the caps", "Bulk jobs",
      (_JOB_FILE, A("model", "ref", "the API model", ref="models"), _LIMIT_N,
       A("effort", "choice", "reasoning effort", flag="--effort", required=False, options=EFFORT_LEVELS[:-1])), effect="spend",
      takes_effect="submitted now; results within 24 hours (batch collect)"),
    C("batch-status", ("batch", "status"), "state of a Message Batch", "Bulk jobs", (A("batch_id", "ref", "a submitted batch", ref="batches"),)),
    C("batch-collect", ("batch", "collect"), "write a finished Message Batch's results into its job", "Bulk jobs",
      (A("batch_id", "ref", "a submitted batch", ref="batches"),), effect="change"),
    # ---- Audit and review
    C("audit", ("audit",), "sequential acceptance audit: rate sampled outputs until the bounds decide", "Audit and review", (_JOB,),
      effect="change", page="screen:jobs", reason="interactive (it asks for p/f at the keyboard); the Jobs screen is its rating screen"),
    C("audit-status", ("audit",), "the audit's verdict and bounds for a job", "Audit and review", (_JOB,), fixed=("--status",)),
    C("audit-review", ("audit",), "list the items the verifiers rejected (set aside for a person)", "Audit and review", (_JOB,), fixed=("--review",)),
    C("audit-next", ("audit",), "print the next unrated items without rating them", "Audit and review",
      (_JOB, A("count", "int", "how many items", flag="--next", required=False, min=1, max=100))),
    C("audit-rate", ("audit",), "record one rating without the prompt", "Audit and review",
      (_JOB, A("item", "id", "item id", flag="--rate"), A("verdict", "choice", "the rating", options=("pass", "fail")), A("note", "text", "why", required=False)),
      effect="change", page="screen:jobs", reason="the Jobs screen shows the item beside its input and records the rating"),
    C("audit-supersede", ("audit",), "exclude this job's ratings from the statistics, with the reason recorded", "Audit and review",
      (_JOB, A("reason", "text", "why these ratings are not evidence", flag="--supersede")), effect="change",
      takes_effect="at the next stats-refresh (nightly, or jobs run stats-refresh)"),
    # ---- Spend and providers
    C("spend", ("spend",), "what today and this month have cost against the caps", "Spend and providers"),
    C("breaker-status", ("breaker", "status"), "the circuit breaker's state", "Spend and providers"),
    C("breaker-reset", ("breaker", "reset"), "close the circuit breaker; new tasks run again", "Spend and providers",
      (A("reason", "text", "why it is safe again"),), effect="change"),
    C("api-tier-status", ("api-tier", "status"), "the API tier (C1) per provider: model statuses, binding, keys", "Spend and providers", runs_on="host"),
    C("api-tier-enable", ("api-tier", "enable"), "switch an API provider on: models active, C1 bound, gateway recreated, a test call; rolls back if the call fails", "Spend and providers",
      (A("provider", "choice", "which provider", flag="--provider", required=False, options=PROVIDERS),), runs_on="host", effect="spend", lock="gateway",
      takes_effect="now (the gateway is recreated, about 30 seconds)"),
    C("api-tier-disable", ("api-tier", "disable"), "switch an API provider off", "Spend and providers",
      (A("provider", "choice", "which provider", flag="--provider", required=False, options=PROVIDERS),), runs_on="host", effect="change", lock="gateway",
      takes_effect="now (the gateway is recreated, about 30 seconds)"),
    C("codex-status", ("codex", "status"), "Codex (OpenAI on the ChatGPT subscription): login on the host and in the container, model statuses", "Spend and providers", runs_on="host"),
    C("codex-enable", ("codex", "enable"), "switch the Codex route on (needs `codex login`); rolls back if the test call fails", "Spend and providers", runs_on="host", effect="spend"),
    C("codex-disable", ("codex", "disable"), "switch the Codex route off", "Spend and providers", runs_on="host", effect="change"),
    # ---- Gateway
    C("gateway-keys", ("gateway", "keys"), "create the missing LiteLLM virtual keys (one per data class, and the research key) and store them in .env", "Gateway",
      effect="writes_env", lock="gateway", takes_effect="now for the orchestrator; the chat after `stack start open-webui`"),
    C("gateway-sync", ("gateway", "sync"), "push config/models.yaml's model lists to the existing keys (after adding or retiring a model)", "Gateway",
      effect="change", lock="gateway"),
    C("gateway-test", ("gateway", "test"), "prove the local_only key is refused a cloud model and a research model, and the research key is not", "Gateway"),
    C("litellm-config", ("litellm-config",), "print the gateway configuration generated from config/models.yaml", "Gateway"),
    # ---- GPU
    C("gpu-mode-status", ("gpu-mode", "status"), "who holds the GPUs, and what each mode would stop and start", "GPU", runs_on="host"),
    C("gpu-mode-normal", ("gpu-mode", "normal"), "the local engine serves the orchestrator (stops Ollama or ends training, starts vLLM)", "GPU",
      runs_on="host", effect="change", lock="gpu", takes_effect="about 80 seconds while vLLM starts"),
    C("gpu-mode-library", ("gpu-mode", "library"), "pulled and home-made models load in Ollama; returns to normal by itself when idle", "GPU",
      runs_on="host", effect="change", lock="gpu", takes_effect="about 20 seconds; local tiers pause until normal"),
    C("gpu-mode-training", ("gpu-mode", "training"), "the cards are free for a training run; never returns by itself", "GPU",
      runs_on="host", effect="change", lock="gpu", takes_effect="now; local tiers pause until normal"),
    C("gpu-mode-refresh", ("gpu-mode", "refresh"), "return library mode to normal if Ollama has been idle long enough (the 15-minute timer does this)", "GPU",
      runs_on="host", effect="change", lock="gpu"),
    # ---- Services
    C("stack-status", ("stack", "status"), "every Compose service and its state", "Services", runs_on="host"),
    C("stack-start", ("stack", "start"), "start a Compose service (or recreate it after a .env change)", "Services",
      (A("service", "ref", "the service", ref="services"),), runs_on="host", effect="change", lock="services"),
    C("stack-stop", ("stack", "stop"), "stop a Compose service", "Services",
      (A("service", "ref", "the service", ref="services"),), runs_on="host", effect="destroy", lock="services", confirm_arg="service",
      takes_effect="now; whatever uses it fails until it is started again"),
    C("stack-profile-start", ("stack", "start-profile"), "start every service of a Compose profile, such as obs (not gpu or library, which the GPU mode switches)", "Services",
      (A("profile", "ref", "the profile", ref="profiles"),), runs_on="host", effect="change", lock="services",
      takes_effect="about a minute for obs while ClickHouse and Langfuse start"),
    C("stack-profile-stop", ("stack", "stop-profile"), "stop every service of a Compose profile, such as obs; containers and data stay", "Services",
      (A("profile", "ref", "the profile", ref="profiles"),), runs_on="host", effect="destroy", lock="services", confirm_arg="profile",
      takes_effect="now; for obs, traces and dashboards stop until it is started again"),
    C("web", ("web",), "the web page (login from LFO_WEB_USER and LFO_WEB_PASSWORD)", "Services", (_PORT,),
      page="none", reason="the page itself; in Compose it is the web service, whose lamp is on the Status screen"),
    C("serve", ("serve",), "the HTTP API (token LFO_API_TOKEN)", "Services", (_PORT,),
      page="none", reason="a server; in Compose it is the api service, whose lamp is on the Status screen"),
    C("webui-install", ("webui-install",), "load the orchestrator's plug-ins (Context Manager, topic buttons, tags) into Open WebUI; idempotent", "Services", effect="change"),
    # ---- Models and tools
    C("models-list", ("models", "list"), "the model registry with status and tiers", "Models and tools"),
    C("tools-list", ("tools", "list"), "registered tools with path, lifecycle, pin state and routability", "Models and tools"),
    C("tools-pin", ("tools", "pin"), "record a tool's current version in config/tools.lock.yaml", "Models and tools",
      (A("tool", "ref", "the tool", ref="tools"),), effect="change"),
    C("tools-pin-all", ("tools", "pin"), "record every tool's current version, replacing the whole lock", "Models and tools", fixed=("--all",), effect="destroy",
      takes_effect="now; a tool that drifted is accepted as it is"),
    # ---- Evaluation and learning (jobs run)
    C("jobs-list", ("jobs", "list"), "the jobs and their milestones", "Evaluation and learning"),
    C("jobs-run-explain", ("jobs", "run", "explain"), "EXPLAIN for a TaskSpec (as `explain`)", "Evaluation and learning", (_TASKSPEC,)),
    C("jobs-run-stats-refresh", ("jobs", "run", "stats-refresh"), "rebuild the Statistics Store from the traces (nightly)", "Evaluation and learning", effect="change"),
    C("jobs-run-canary", ("jobs", "run", "canary"), "re-run the golden items per tier and compare with the references", "Evaluation and learning",
      (A("models", "refs", "further models beside serving.local_model_l0", required=False, ref="models"),), effect="change"),
    C("jobs-run-canary-record", ("jobs", "run", "canary"), "re-run the golden items and record the answers as the new references", "Evaluation and learning",
      (A("models", "refs", "further models beside serving.local_model_l0", required=False, ref="models"),), fixed=("--record",), effect="destroy",
      takes_effect="now; later canaries compare against these answers"),
    C("jobs-run-bake-off", ("jobs", "run", "bake-off"), "run candidate plans on a golden set and keep the winner per objective", "Evaluation and learning",
      (A("task_type", "ref", "task type with a golden set", ref="golden_task_types"),
       A("include_cloud", "flag", "also try cloud plans (items must be cloud_allowed)", flag="--include-cloud", required=False), _APPROVE,
       A("limit", "int", "only the first N golden items", flag="--limit", required=False, min=1, max=10000)), effect="spend",
      takes_effect="the plan table the planner reads, at the end of the run"),
    C("jobs-run-golden-refresh", ("jobs", "run", "golden-refresh"), "re-run a golden set after a model or prompt change", "Evaluation and learning",
      (A("task_type", "ref", "task type with a golden set", ref="golden_task_types"), _APPROVE), effect="spend"),
    C("jobs-run-verifier-calibrate", ("jobs", "run", "verifier-calibrate"), "run a task type's verifiers over its labelled outputs and write the 2x2 tables", "Evaluation and learning",
      (A("task_type", "ref", "task type with labelled items (default config_file)", required=False, ref="labelled_task_types"),), effect="change"),
    C("jobs-run-decompose-propose", ("jobs", "run", "decompose-propose"), "ask the frontier model once to draft a decomposition; written to runs/proposals for review", "Evaluation and learning",
      (A("task_type", "ref", "the task type", ref="task_types"), A("example", "path", "an example input file (under tools.root)", base="tools"),
       A("example2", "path", "a second example", required=False, base="tools")), effect="spend"),
    C("jobs-run-judge", ("jobs", "run", "judge"), "a cheap API model rates a sample of a cloud-permitted job's accepted outputs", "Evaluation and learning",
      (_JOB, A("n", "int", "how many items (default 25)", required=False, min=1, max=1000), A("model", "ref", "judge model (default audit.judge_model)", required=False, ref="models")),
      effect="spend"),
    C("jobs-run-judge-agreement", ("jobs", "run", "judge-agreement"), "how often the judge agrees with people's ratings, and its false-pass rate", "Evaluation and learning",
      (A("jobs", "refs", "only these jobs (default all)", required=False, ref="bulk_jobs"),)),
    C("jobs-run-learn", ("jobs", "run", "learn"), "benchmark the cost, time and length predictors; deploy one only where it beats the table", "Evaluation and learning", effect="change"),
    C("jobs-run-weekly-report", ("jobs", "run", "weekly-report"), "KPIs for the last seven days and proposed routing changes, written to runs/reports/", "Evaluation and learning", effect="change"),
    C("jobs-run-advise", ("jobs", "run", "advise"), "the tool adviser: kinds of work a tool should take over, with the reason", "Evaluation and learning", effect="change"),
    C("jobs-run-replay", ("jobs", "run", "replay"), "re-plan recorded bulk items under candidate settings without running them", "Evaluation and learning",
      (A("candidate", "path", "a candidate settings file (default config/settings.yaml)", required=False),
       A("jobs", "refs", "only these jobs (give the candidate file first)", required=False, ref="bulk_jobs"))),
    C("jobs-run-context-eval", ("jobs", "run", "context-eval"), "measure the Context Manager on the owner's past Claude Code sessions", "Evaluation and learning",
      (A("transcripts", "path", "transcripts folder", required=False, must_exist="dir",
         cli_only="a folder other than the personal profile's transcripts (~/.claude/projects), which the page always uses"),
       A("detect_only", "flag", "boundary detection only, no recall test", flag="--detect-only", required=False)), runs_on="host", effect="change",
      takes_effect="report in runs/context/eval.json; can take an hour"),
    C("jobs-run-ocr-eval", ("jobs", "run", "ocr-eval"), "character error rate of a finished OCR job against the ground truth", "Evaluation and learning", (_JOB,)),
    C("jobs-run-audit", ("jobs", "run", "audit"), "the audit status of a job (as `audit JOB --status`)", "Evaluation and learning", (_JOB,)),
    C("jobs-run-breaker-check", ("jobs", "run", "breaker-check"), "recompute the CUSUM breaker from the control arm's audit outcomes", "Evaluation and learning", effect="change"),
    C("jobs-run-prompt-optimise", ("jobs", "run", "prompt-optimise"), "prompt optimisation (GEPA) for one task type against its golden split", "Evaluation and learning",
      (A("task_type", "ref", "task type with a golden set", ref="golden_task_types"),
       A("reflector", "ref", "model that proposes prompts (default evaluation.reflection_model)", flag="--reflector", required=False, ref="models"),
       A("calls", "int", "evaluations GEPA may spend (default evaluation.gepa_max_metric_calls)", flag="--calls", required=False, min=10, max=2000), _APPROVE),
      effect="spend", takes_effect="writes a proposal; nothing changes until you adopt it"),
    C("jobs-run-knob-tune", ("jobs", "run", "knob-tune"), "bounded numeric knob tuning (Optuna) for one route", "Evaluation and learning",
      (A("study", "ref", "a study file in config/tuning/", ref="tuning_studies"),), effect="change", takes_effect="writes a proposal; nothing changes until you adopt it"),
    # ---- Reminders
    C("reminders-list", ("reminders", "list"), "due maintenance reminders", "Reminders"),
    C("reminders-list-all", ("reminders", "list"), "every maintenance reminder", "Reminders", fixed=("--all",)),
    C("reminders-done", ("reminders", "done"), "mark a reminder done today", "Reminders", (A("reminder", "ref", "the reminder", ref="reminders"),), effect="change"),
    C("reminders-snooze", ("reminders", "snooze"), "put a reminder off for some days", "Reminders",
      (A("reminder", "ref", "the reminder", ref="reminders"), A("days", "int", "days", min=1, max=365)), effect="change"),
    C("reminders-trigger", ("reminders", "trigger"), "raise an event-driven reminder", "Reminders", (A("reminder", "ref", "the reminder", ref="reminders"),), effect="change"),
    # ---- Settings
    C("settings-show", ("settings", "show"), "every setting with its value and origin", "Settings"),
    C("settings-doc", ("settings", "doc"), "print docs/SETTINGS.md (generated)", "Settings"),
    C("settings-secrets", ("settings", "secrets"), "registered secrets, their .env variable and set or unset (never values)", "Settings"),
    C("settings-set", ("settings", "set"), "validate and write one value into config/settings.yaml", "Settings",
      (A("key", "text", "setting key"), A("value", "text", "new value")), effect="change",
      page="screen:settings_page", reason="the Settings screen has a control for every setting, fitted to its type and bounds"),
    C("mode", ("mode",), "the scheduler mode (day or night) and the lane limits it implies", "Settings"),
    # ---- Release
    C("release-build", ("release", "build"), "a sanitised, licensed copy for the owner to review under runs/release/; never publishes", "Release",
      (A("version", "text", "version label, e.g. 0.11.0", flag="--version", required=False, pattern=r"[0-9A-Za-z][0-9A-Za-z.+-]{0,30}"),
       A("out", "path", "output folder (default a new folder under release.out_dir)", flag="--out", required=False, must_exist="parent")),
      runs_on="host", effect="change"),
    # ---- Health and reference
    C("selftest", ("selftest",), "validate configs and examples; exit non-zero on any failure", "Health and reference"),
    C("schema", ("schema",), "print the TaskSpec JSON schema (generated)", "Health and reference"),
    C("commands-doc", ("commands", "doc"), "print docs/COMMANDS.md, this list with where each command runs and what it may cost (generated)", "Health and reference"),
)

BY_ID = {c.id: c for c in CATALOGUE}


# ---------------------------------------------------------------------------------------------------- the names that exist

def _yaml(p: Path) -> Any:
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _examples(root: Path, bulk: bool) -> list[str]:
    out = []
    for p in sorted((root / "config" / "examples").glob("*.yaml")):
        try:
            doc = _yaml(p)
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(doc, dict) and ("items" in doc) == bulk:
            out.append(str(p.relative_to(root)))
    return out


def _services(root: Path) -> list[str]:
    """Services a person may start or stop: not the engines, which a GPU mode starts and stops."""
    from .stack import GPU_HELD, services
    return [s for s in services(root) if s not in GPU_HELD]


def _profiles(root: Path) -> list[str]:
    """Compose profiles a person may start or stop as a whole: none that holds a GPU engine."""
    from .stack import switchable_profiles
    return sorted(switchable_profiles(root))


REFS: dict[str, Callable[[Path], list[str]]] = {
    "taskspec_files": lambda root: _examples(root, bulk=False),
    "job_files": lambda root: sorted(str(p.relative_to(root)) for p in (root / "runs" / "bulk-jobs").glob("*.yaml")) + _examples(root, bulk=True),
    "bulk_jobs": lambda root: sorted(p.name for p in (root / "runs" / "bulk").glob("*") if p.is_dir() and ((p / "items").is_dir() or (p / "status.json").exists())),
    "task_types": lambda root: sorted((_yaml(root / "config" / "capability-matrix.yaml") or {}).get("task_types", {})),
    "golden_task_types": lambda root: sorted(p.parent.name for p in (root / "config" / "golden").glob("*/_golden.yaml")),
    "labelled_task_types": lambda root: sorted(p.stem for p in (root / "config" / "labelled").glob("*.yaml")),
    "templates": lambda root: sorted((_yaml(root / "config" / "templates.yaml") or {}).get("templates", {})),
    "models": lambda root: [m["id"] for m in (_yaml(root / "config" / "models.yaml") or {}).get("models", [])],
    "tools": lambda root: [t["id"] for t in (_yaml(root / "config" / "tools.yaml") or {}).get("tools", [])],
    "reminders": lambda root: [r["id"] for r in (_yaml(root / "config" / "reminders.yaml") or {}).get("reminders", [])],
    "tuning_studies": lambda root: sorted(str(p.relative_to(root)) for p in (root / "config" / "tuning").glob("*.yaml")),
    "batches": lambda root: sorted(p.stem for p in (root / "runs" / "batches").glob("*.json")),
    "services": _services,
    "profiles": _profiles,
}


def options_for(arg: Arg, root: Path) -> list[str]:
    """The values a ref argument may take right now; a registry that cannot be read offers nothing rather than failing the page."""
    if arg.kind in ("ref", "refs"):
        try:
            return list(REFS[arg.ref](Path(root)))
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError):
            return []
    return list(arg.options)


# ---------------------------------------------------------------------------------------------------- request -> argv

class Refused(ValueError):
    """A request that must not run: the message says what is wrong, for the person who sent it."""


def _truthy(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "on", "yes")


def _check_text(arg: Arg, v: Any) -> str:
    s = str(v)
    if not s.strip():
        raise Refused(f"{arg.name}: empty")
    if len(s) > 500:
        raise Refused(f"{arg.name}: longer than 500 characters")
    if _UNSAFE_TEXT.search(s):
        raise Refused(f"{arg.name}: contains a character that is not accepted (control characters and ; | & $ ` < > \\)")
    if s.startswith("-"):
        raise Refused(f"{arg.name}: may not start with '-' (it would read as an option)")
    if arg.pattern and not re.fullmatch(arg.pattern, s):
        raise Refused(f"{arg.name}: {s!r} is not in the expected form")
    return s


def _check_path(arg: Arg, v: Any, root: Path, tools_root: Path) -> str:
    s = _check_text(arg, v)
    if ".." in Path(s).parts:
        raise Refused(f"{arg.name}: '..' is not accepted in a path")
    if arg.base == "tools":
        p = Path(s)
        if not p.is_absolute():
            raise Refused(f"{arg.name}: give the full path, under {tools_root}")
        base = Path(tools_root)
    else:
        p = Path(s) if Path(s).is_absolute() else Path(root) / s
        base = Path(root)
    try:
        p.resolve().relative_to(base.resolve())
    except ValueError:
        raise Refused(f"{arg.name}: {s} is not under {base}") from None
    if arg.must_exist == "file" and not p.is_file():
        raise Refused(f"{arg.name}: no file {s}")
    if arg.must_exist == "dir" and not p.is_dir():
        raise Refused(f"{arg.name}: no folder {s}")
    if arg.must_exist == "parent" and not (p.is_dir() or p.parent.is_dir()):
        raise Refused(f"{arg.name}: neither {s} nor the folder it goes into exists")
    return s


def _value(arg: Arg, v: Any, root: Path, tools_root: Path) -> list[str]:
    """The argv elements for one argument's value (without its flag), or Refused."""
    if arg.kind == "flag":
        return []
    if arg.kind == "text":
        return [_check_text(arg, v)]
    if arg.kind == "id":
        s = str(v)
        if not _ID.fullmatch(s):
            raise Refused(f"{arg.name}: {s!r} is not an id (letters, digits, dot, dash, underscore)")
        return [s]
    if arg.kind == "uuid":
        s = str(v).strip()
        if not _UUID.fullmatch(s):
            raise Refused(f"{arg.name}: {s!r} is not a run id")
        return [s]
    if arg.kind in ("int", "float"):
        try:
            n = int(str(v).strip()) if arg.kind == "int" else float(str(v).strip())
        except ValueError:
            raise Refused(f"{arg.name}: {v!r} is not {'a whole number' if arg.kind == 'int' else 'a number'}") from None
        if arg.min is not None and n < arg.min or arg.max is not None and n > arg.max:
            raise Refused(f"{arg.name}: {n} is outside {arg.min} to {arg.max}")
        return [str(n)]
    if arg.kind == "choice":
        if str(v) not in arg.options:
            raise Refused(f"{arg.name}: {v!r} is not one of {', '.join(arg.options)}")
        return [str(v)]
    if arg.kind in ("ref", "refs"):
        allowed = set(options_for(arg, root))
        values = [x for x in (v if isinstance(v, (list, tuple)) else str(v).split(",")) if str(x).strip()] if arg.kind == "refs" else [v]
        seen = []
        for x in values:
            x = str(x).strip()
            if x not in allowed:
                raise Refused(f"{arg.name}: {x!r} does not exist here (known: {', '.join(sorted(allowed)[:12]) or 'none'})")
            if x in seen:
                raise Refused(f"{arg.name}: {x!r} given twice")
            seen.append(x)
        return seen
    if arg.kind == "path":
        return [_check_path(arg, v, root, tools_root)]
    raise Refused(f"{arg.name}: unknown argument kind {arg.kind}")


def _empty(arg: Arg, v: Any) -> bool:
    if arg.kind == "flag":
        return not _truthy(v)
    if arg.kind == "refs":
        return not (v if isinstance(v, (list, tuple)) else [x for x in str(v or "").split(",") if x.strip()])
    return v is None or str(v).strip() == ""


def build_argv(command_id: str, values: dict, root: Path, tools_root: Path, from_page: bool = True) -> list[str]:
    """The argv (after `lfo`) for a request, or Refused with the reason. The one gate between a request and a process."""
    cmd = BY_ID.get(command_id)
    if cmd is None:
        raise Refused(f"unknown command {command_id!r}")
    if from_page and cmd.page != "run":
        raise Refused(f"{cmd.usage()} is not run from the page: {cmd.reason}")
    if not isinstance(values, dict):
        raise Refused("the values must be a mapping of argument names to values")
    known = {a.name: a for a in cmd.args if not (from_page and a.cli_only)}
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise Refused(f"{cmd.id}: unknown argument(s) {', '.join(unknown)}")
    positionals, flags, gap = [], [], None
    for a in cmd.args:
        if a.name not in known:
            continue
        v = values.get(a.name)
        if _empty(a, v):
            if a.required:
                raise Refused(f"{cmd.id}: {a.name} is required")
            if a.flag is None:
                gap = gap or a.name
            continue
        if a.flag is None:
            if gap:
                # the command line reads positional arguments by place: a later one without an earlier one would be misread
                raise Refused(f"{cmd.id}: give {gap} before {a.name}")
            positionals += _value(a, v, root, tools_root)
        else:
            flags += [a.flag] + _value(a, v, root, tools_root)
    return list(cmd.path) + positionals + list(cmd.fixed) + flags


# ---------------------------------------------------------------------------------------------------- generated text

def render_help() -> str:
    lines = ["Commands (generated from orchestrator/commands.py; docs/COMMANDS.md has where each runs and what it may cost):", ""]
    for group in GROUPS:
        cmds = [c for c in CATALOGUE if c.group == group]
        if not cmds:
            continue
        lines.append(f"{group}:")
        width = min(max(len(c.usage()) for c in cmds), 34)
        for c in cmds:
            usage = c.usage()
            lines.append(f"  {usage.ljust(width)}  {c.help}" if len(usage) <= width else f"  {usage}\n  {''.ljust(width)}  {c.help}")
        lines.append("")
    lines.append("Run inside the control-plane container by ./lfo, except the commands marked host in docs/COMMANDS.md.")
    return "\n".join(lines)


def render_doc() -> str:
    """docs/COMMANDS.md, generated."""
    lines = ["# Commands", "",
             "GENERATED by `python -m orchestrator commands doc`; do not hand-edit. Source of truth: `orchestrator/commands.py` (the catalogue).", "",
             "Every `lfo` command, with where it runs, what it may change or cost, and how the web page offers it. **Runs on**: `container` means "
             "`./lfo` runs it inside the control-plane container; `host` means the host venv (it needs the Docker CLI or writes outside the project). "
             "**Effect** decides the page's confirmation: *read* none, *change* a confirmation, *spend* a confirmation showing today's and this "
             "month's spend against the caps, *writes_env* and *destroy* the name typed. **Page**: *run* (Commands screen), a screen that is its "
             "control, or *not on the page* with the reason.", ""]
    for group in GROUPS:
        cmds = [c for c in CATALOGUE if c.group == group]
        lines += [f"## {group}", "", "| Command | What it does | Runs on | Effect | Takes effect | Page |", "|---|---|---|---|---|---|"]
        for c in cmds:
            page = "run" if c.page == "run" else (f"{c.page.split(':', 1)[1]} screen: {c.reason}" if c.page.startswith("screen:") else f"not on the page: {c.reason}")
            args = "".join(f"<br>`{a.placeholder()}`: {a.help}" + (f" ({', '.join(a.options)})" if a.options else "") + (f" *(command line only: {a.cli_only})*" if a.cli_only else "")
                           for a in c.args)
            lines.append(f"| `{c.usage()}` | {c.help}{args} | {c.runs_on} | {c.effect} | {c.takes_effect} | {page} |")
        lines.append("")
    return "\n".join(lines)
