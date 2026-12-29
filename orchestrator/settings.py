"""Settings registry: the single declaration of every settable parameter.

Why a registry: the owner will change caps, models and thresholds often, and a
GUI will later render controls for them. Declaring each parameter once, with
its type, default, range or options, unit, owning component and lifecycle
fields, lets three things be generated from one source: validation of the
values file, the human documentation (docs/SETTINGS.md), and later the GUI.

Precedence, lowest to highest: registry default, config/settings.yaml, an
environment variable named LFO_<KEY> with dots replaced by underscores.
Secrets never live here; they are listed by name only and read from .env.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

ENV_PREFIX = "LFO_"
TYPES = ("int", "float", "bool", "str", "enum", "secret")


@dataclass(frozen=True)
class SettingSpec:
    key: str
    type: str  # int | float | bool | str | enum | secret
    default: Any
    description: str
    component: str
    unit: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    options: tuple = ()
    source: str = "settings"  # settings | env
    env_var: Optional[str] = None
    restart_required: bool = False
    since: str = "0.0.1"
    deprecated: Optional[str] = None
    replaces: Optional[str] = None
    gui: Optional[str] = None
    role: str = "operational"  # decision_domain | constraint | estimator_input | optimiser_behaviour | operational
    scope: str = "global"  # global (shared across the owner's machines) | machine (differs per hardware profile)

    def env_name(self) -> str:
        return self.env_var or ENV_PREFIX + self.key.upper().replace(".", "_")

    def control(self) -> str:
        """GUI control hint derived from the type; `gui` overrides it."""
        if self.gui:
            return self.gui
        if self.type == "bool":
            return "toggle"
        if self.type == "enum":
            return "radio" if len(self.options) <= 5 else "dropdown"
        if self.type in ("int", "float"):
            return "slider with number box" if self.min is not None and self.max is not None else "number box"
        if self.type == "secret":
            return "password box (env only)"
        return "text box"

    def coerce(self, raw: Any) -> Any:
        if self.type == "bool":
            if isinstance(raw, bool):
                return raw
            s = str(raw).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return True
            if s in ("0", "false", "no", "off"):
                return False
            raise ValueError(f"{self.key}: expected a boolean, got {raw!r}")
        if self.type == "int":
            if isinstance(raw, bool):
                raise ValueError(f"{self.key}: expected an integer, got a boolean")
            return int(raw)
        if self.type == "float":
            return float(raw)
        return str(raw)

    def validate(self, value: Any) -> Any:
        value = self.coerce(value)
        if self.type in ("int", "float"):
            if self.min is not None and value < self.min:
                raise ValueError(f"{self.key}: {value} is below the minimum {self.min}")
            if self.max is not None and value > self.max:
                raise ValueError(f"{self.key}: {value} is above the maximum {self.max}")
        if self.type == "enum" and value not in self.options:
            raise ValueError(f"{self.key}: {value!r} is not one of {list(self.options)}")
        return value


EFFORT = ("none", "low", "medium", "high", "xhigh", "max")  # orchestrator/effort.py; ultracode is opted into per task type, not a default
ROLES = ("decision_domain", "constraint", "estimator_input", "optimiser_behaviour", "operational")
SCOPES = ("global", "machine")

REGISTRY: tuple[SettingSpec, ...] = (
    # Budget Governor
    SettingSpec("budget.per_task_gbp", "float", 5.0, "Cloud spend cap per task; a plan above it pauses for approval.", "Budget Governor", "currency units", 0, 1000, 0.5, role="constraint"),
    SettingSpec("budget.per_day_gbp", "float", 20.0, "Cloud spend cap per calendar day.", "Budget Governor", "currency units", 0, 5000, 1, role="constraint"),
    SettingSpec("budget.per_month_gbp", "float", 200.0, "Cloud spend cap per calendar month; also the virtual queue's budget.", "Budget Governor", "currency units", 0, 50000, 5, role="constraint"),
    SettingSpec("budget.approval_threshold_gbp", "float", 2.0, "Estimated cost above which a single cloud run pauses for approval.", "Budget Governor", "currency units", 0, 1000, 0.5, role="constraint"),
    SettingSpec("budget.currency", "str", "GBP", "Currency code the caps, reports and the prices in config/models.yaml are expressed in. The system never converts or looks up exchange rates; prices are entered by the user in this currency.", "Budget Governor", role="estimator_input"),
    SettingSpec("budget.simulate_cloud_costs", "bool", True, "Price Claude Code (subscription) runs at list prices from token counts.", "Budget Governor", role="estimator_input"),
    # Router
    SettingSpec("routing.escalation_after_failures", "int", 2, "Failed verifications before one escalation to the next tier.", "Router", "attempts", 1, 5, 1, role="estimator_input"),
    SettingSpec("routing.max_escalations_per_item", "int", 1, "Hard cap on escalations per item (a catastrophe guard).", "Router", "escalations", 0, 3, 1, role="constraint"),
    SettingSpec("routing.control_arm_fraction", "float", 0.02, "Fraction of items routed to a random permitted tier and audited; the lenient-verifier detector.", "Router", "fraction", 0.0, 0.2, 0.01, role="optimiser_behaviour"),
    SettingSpec("routing.default_effort", "enum", "medium", "Lowest reasoning effort a cloud model is offered at (the start of the effort band). A model without that level runs at its nearest one; higher levels are earned by a failed verification.", "Router", options=EFFORT, role="decision_domain"),
    SettingSpec("routing.max_effort", "enum", "high", "Highest reasoning effort offered automatically (the top of the band). A task type can raise it in the Capability Matrix (effort_top); a task can pin one level.", "Router", options=EFFORT, role="decision_domain", since="0.9.0"),
    SettingSpec("routing.claude_route", "enum", "auto", "How Claude models are reached. auto: rank the API (C1) and `claude -p` (C2) against each other when the API tier is on. api: use the API for Claude whenever it is on, `claude -p` only when it is off. cli: always `claude -p`; the API tier then serves only other providers.", "Router", options=("auto", "api", "cli"), role="decision_domain", since="0.9.0"),
    SettingSpec("routing.openai_route", "enum", "auto", "How OpenAI models are reached, as routing.claude_route: auto ranks the API (C1) against `codex exec` on the ChatGPT subscription (C2); api prefers the API when it is on; cli always uses `codex exec`.", "Router", options=("auto", "api", "cli"), role="decision_domain", since="0.9.0"),
    SettingSpec("routing.ultracode_auto", "bool", True, "Offer ultracode (Claude Code at max effort, orchestrating subagents) above max for tasks marked critical whose task type sets effort_top: ultracode. Off: only a task that pins it gets it. Budget caps still apply.", "Router", role="decision_domain", since="0.9.0"),
    SettingSpec("routing.effort_quality_step", "float", 0.01, "Prior quality added per effort level above medium (subtracted below), before any measurement. Only breaks ties for accuracy objectives.", "Router", "quality", 0.0, 0.1, 0.005, role="estimator_input", since="0.9.0"),
    SettingSpec("routing.allow_testing_models", "bool", False, "Allow models with status testing to be routed for real tasks. Off: testing models are never routed automatically. On: a deliberate experiment; a single TaskSpec can also set overrides.allow_testing_models.", "Router", role="decision_domain"),
    # Planner
    SettingSpec("optimiser.allocation_scope", "enum", "run", "How a shared budget is allocated when many items compete: per run (each run's cap on its own, first come first served against the day cap) or per day (allocated across the day's runs by value class; later runs re-plan earlier ones). v2 feature; the setting exists so the choice is declared.", "Planner", options=("run", "day"), role="optimiser_behaviour"),
    SettingSpec("planning.llm_planning_alpha", "float", 0.2, "A model may plan only if plan cost < alpha x saving per item x items. Unmeasured placeholder.", "Planner", "ratio", 0.05, 1.0, 0.05, role="optimiser_behaviour"),
    SettingSpec("planning.min_items_for_llm_planning", "int", 50, "Below this many items, planning is always a table lookup.", "Planner", "items", 1, 100000, 1, role="optimiser_behaviour"),
    # Verifier Library and audit
    SettingSpec("verification.audit_confidence", "enum", "0.95", "Confidence level for the audit's error bound.", "Verifier Library", options=("0.90", "0.95", "0.99"), role="constraint"),
    SettingSpec("verification.audit_max_documents", "int", 100, "Truncation point of the sequential audit, per stratum.", "Verifier Library", "documents", 10, 1000, 10, role="estimator_input"),
    SettingSpec("verification.title_match_min", "float", 0.6, "Share of a JSON title's words that must appear in one line of the input for title_in_input to pass (1.0 = every word).", "Verifier Library", "share", 0.3, 1.0, 0.05, role="constraint"),
    SettingSpec("verification.dictionary_rate_min", "float", 0.7, "Share of words that must be in the English word list for dictionary_rate to pass (OCR and transcription screen).", "Verifier Library", "share", 0.3, 1.0, 0.05, role="constraint"),
    SettingSpec("verification.narration_wpm", "int", 200, "Words per minute a narration is expected to average (calibrated 12 September 2026 on one book: Kokoro read 9,304 counted words, licence text included, in 35 minutes); the audio_duration check accepts 0.6 to 1.6 times the expected length.", "Verifier Library", "words/min", 80, 250, 5, role="constraint"),
    SettingSpec("context.sim_start", "float", 0.30, "A user turn less similar than this to the topic's first turns counts as drifting (with sim_recent).", "Context Manager", "cosine", 0.0, 1.0, 0.01, role="optimiser_behaviour"),
    SettingSpec("context.sim_recent", "float", 0.30, "A user turn less similar than this to the topic's recent turns counts as drifting (with sim_start).", "Context Manager", "cosine", 0.0, 1.0, 0.01, role="optimiser_behaviour"),
    SettingSpec("context.persist_turns", "int", 2, "Drifting turns in a row before a split is suggested.", "Context Manager", "turns", 1, 5, 1, role="optimiser_behaviour"),
    SettingSpec("context.size_floor_tokens", "int", 8000, "A finished topic smaller than this is never offered for a split.", "Context Manager", "tokens", 0, 100000, 500, role="optimiser_behaviour"),
    SettingSpec("context.snooze_turns", "int", 6, "Turns without suggestions after Not yet.", "Context Manager", "turns", 1, 50, 1, role="optimiser_behaviour"),
    SettingSpec("context.boundary_check", "bool", True, "Ask the local model whether a drift is really a new topic before suggesting a split.", "Context Manager", role="optimiser_behaviour"),
    SettingSpec("advisor.horizon_days", "int", 180, "How far ahead the tool adviser counts savings when weighing a tool against its build cost.", "Tool Advisor", "days", 7, 1095, 1, role="estimator_input"),
    SettingSpec("advisor.build_cost", "float", 20.0, "What building a small tool is worth in the settings currency (your time, priced); the adviser suggests a tool when expected savings exceed it.", "Tool Advisor", "currency", 0.0, 10000.0, 1.0, role="estimator_input"),
    SettingSpec("verification.per_item_error_budget", "float", 0.05, "Accepted probability that a leaky verifier lets a wrong answer through per item; caps the sample count from the verifier tables.", "Verifier Library", "probability", 0.001, 0.5, 0.005, role="constraint"),
    SettingSpec("breaker.k", "float", 0.10, "CUSUM slack per control-arm sample (about target fail rate plus allowance); failures accumulate above it.", "Verifier Library", "per sample", 0.01, 0.9, 0.01, role="constraint"),
    SettingSpec("breaker.h", "float", 3.0, "CUSUM threshold; the breaker trips when the accumulated excess failures exceed it.", "Verifier Library", "excess failures", 0.5, 20.0, 0.5, role="constraint"),
    SettingSpec("audit.target_pass_rate", "float", 0.9, "The share of verifier-accepted outputs that must be truly correct for a bulk job to be accepted.", "Verifier Library", "share", 0.5, 0.999, 0.01, role="constraint"),
    SettingSpec("audit.confidence", "float", 0.95, "Confidence of the audit's accept and reject bounds (0.90, 0.95 or 0.99).", "Verifier Library", "probability", 0.9, 0.99, 0.01, role="constraint"),
    SettingSpec("audit.max_items", "int", 30, "Ratings after which an undecided audit stops asking (about 25 straight passes settle a 0.9 target at 0.95).", "Verifier Library", "items", 5, 500, 5, role="constraint"),
    SettingSpec("verification.min_pass_rate_floor", "float", 0.98, "Quality floor used when a TaskSpec does not state min_quality.", "Verifier Library", "pass rate", 0.5, 1.0, 0.01, role="constraint"),
    # Scheduler
    SettingSpec("scheduler.day_start", "str", "07:00", "Start of day mode (HH:MM, local time).", "Scheduler", role="constraint", scope="machine"),
    SettingSpec("scheduler.day_end", "str", "23:00", "End of day mode (HH:MM, local time).", "Scheduler", role="constraint", scope="machine"),
    SettingSpec("scheduler.in_flight_cap", "int", 4, "Requests in flight per local engine; keep the engine's own queue shallow.", "Scheduler", "requests", 1, 64, 1, scope="machine"),
    SettingSpec("scheduler.c2_slots", "int", 2, "Claude Code calls allowed at the same time (policy: 1 to 2).", "Scheduler", "calls", 1, 8, 1, role="constraint", scope="machine"),
    SettingSpec("scheduler.c1_slots", "int", 4, "API-tier calls allowed at the same time.", "Scheduler", "calls", 1, 64, 1, role="constraint", scope="machine"),
    SettingSpec("evaluation.quality_floor", "float", 0.8, "A bake-off winner for min_cost or max_speed must have a lower confidence bound on its golden-set score at or above this.", "Evaluation Suite", "score", 0.0, 1.0, 0.05, role="constraint", since="0.9.0"),
    SettingSpec("evaluation.max_spend", "float", 2.0, "Estimated cloud spend a bake-off, golden refresh or tuning job may incur without --approve.", "Evaluation Suite", "currency units", 0, 100, 0.5, role="constraint", since="0.9.0"),
    SettingSpec("evaluation.min_items_for_routing", "int", 10, "Golden items a bake-off score needs before the planner uses it as a model's quality.", "Evaluation Suite", "items", 3, 200, 1, role="estimator_input", since="0.9.0"),
    SettingSpec("evaluation.reflection_model", "str", "claude-code-sonnet", "Model id that reads failures and proposes better prompts in prompt-optimise (GEPA). A cloud model sees the golden inputs, so the items must be cloud_allowed.", "Evaluation Suite", gui="dropdown (ids from config/models.yaml)", role="decision_domain", since="0.9.0"),
    SettingSpec("evaluation.decompose_model", "str", "claude-code-opus", "Model id that drafts a decomposition in `jobs run decompose-propose` (a claude_code row). It is passed to `claude -p` explicitly, so the Claude Code default model, which `/model` in any session can change, never decides it.", "Evaluation Suite", gui="dropdown (ids from config/models.yaml)", role="decision_domain", since="0.11.0"),
    SettingSpec("evaluation.gepa_max_metric_calls", "int", 80, "Evaluations GEPA may spend (one item through one candidate prompt is one call).", "Evaluation Suite", "calls", 10, 2000, 10, role="constraint", since="0.9.0"),
    SettingSpec("scheduler.night_copies", "bool", True, "At night, a batch tool whose model is small (contract vram_gb up to scheduler.small_model_max_gb) runs one copy per GPU of the batch lane, its inputs split between them. Needs two or more GPUs.", "Scheduler", role="optimiser_behaviour", since="0.9.0"),
    SettingSpec("scheduler.small_model_max_gb", "float", 6.0, "Largest model (GB of GPU memory per copy) that night copies apply to.", "Scheduler", "GB", 0.5, 24, 0.5, role="optimiser_behaviour", since="0.9.0"),
    SettingSpec("scheduler.night_copies_use_interactive_gpu", "bool", False, "Also put a night copy on the interactive lane's GPU. Off: a chat at night still finds its card free.", "Scheduler", role="optimiser_behaviour", since="0.9.0"),
    SettingSpec("scheduler.group_by_model", "bool", True, "In bulk jobs, run items needing the same model together so engines swap models as rarely as possible.", "Scheduler", role="optimiser_behaviour"),
    SettingSpec("gpu_modes.library_idle_minutes", "int", 20, "Minutes in a row with no model loaded in Ollama before library mode returns the cards to the local engine by itself (checked every 15 minutes by lfo-mode-refresh). Training mode never returns by itself.", "Scheduler", "minutes", 5, 1440, 5, role="operational", scope="machine"),
    SettingSpec("scheduler.day_batch_slots", "int", 1, "Batch-lane slots by day (night uses in_flight_cap). One slot keeps the GPU responsive for interactive work on a single card.", "Scheduler", "slots", 0, 64, 1, role="constraint", scope="machine"),
    SettingSpec("scheduler.batch_in_day", "enum", "throttle", "What a bulk job does by day: throttle (day_batch_slots) or hold (wait for night before each item).", "Scheduler", options=("throttle", "hold"), role="constraint", scope="machine"),
    SettingSpec("scheduler.night_window_fill", "float", 0.7, "Fraction of the night window the dispatcher plans to fill.", "Scheduler", "fraction", 0.3, 0.95, 0.05, role="optimiser_behaviour", scope="machine"),
    # Serving (local engines)
    SettingSpec("serving.local_model_l0", "str", "local-l0-placeholder", "Model id from config/models.yaml served on tier L0.", "Serving", gui="dropdown (ids from config/models.yaml)", role="decision_domain", scope="machine"),
    SettingSpec("serving.local_model_l1", "str", "", "Model id from config/models.yaml served on tier L1; empty if the profile has no L1.", "Serving", gui="dropdown (ids from config/models.yaml)", role="decision_domain", scope="machine"),
    SettingSpec("serving.gpu_memory_utilization", "float", 0.80, "Fraction of VRAM vLLM may use.", "Serving", "fraction", 0.5, 0.95, 0.05, restart_required=True, scope="machine"),
    SettingSpec("serving.max_model_len", "int", 8192, "Maximum context length the local engine allocates for.", "Serving", "tokens", 1024, 131072, 1024, restart_required=True, scope="machine"),
    # Intake and execution (M1)
    SettingSpec("intake.large_input_tokens", "int", 2000, "Estimated input tokens above which a task falls in the large difficulty bucket.", "Intake", "tokens", 100, 200000, 100, role="estimator_input"),
    SettingSpec("cost.local_gpu_hour", "float", 0.325, "Electricity and wear cost of one local GPU hour, in budget.currency (research document: about 0.325 for the 3x3090 rig).", "Budget Governor", "currency per hour", 0.0, 100.0, 0.005, role="estimator_input", scope="machine"),
    SettingSpec("cost.c2_overhead_tokens", "int", 36000, "Context an agent call writes to the one-hour cache before the task (measured 12 September 2026 in the container: 35,000 to 39,000 tokens per Claude Code call); prices one call per model.", "Estimator", "tokens", 1000, 400000, 1000, role="estimator_input"),
    SettingSpec("routing.max_model_steps_per_tier", "int", 1, "After a failed attempt, how many further models on the same tier (cheapest first) to try before escalating a tier.", "Cascade Controller", "models", 0, 5, 1, role="optimiser_behaviour"),
    SettingSpec("cost.effort_multiplier.none", "float", 1.0, "Expected output tokens at effort none, relative to the template's answer cap. Prior until measured.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.low", "float", 1.5, "Expected output tokens (thinking included) at effort low, relative to the answer cap. Prior until measured.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.medium", "float", 2.5, "As above, at effort medium.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.high", "float", 4.0, "As above, at effort high.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.xhigh", "float", 8.0, "As above, at effort xhigh.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.max", "float", 16.0, "As above, at effort max.", "Budget Governor", "ratio", 0.1, 100, 0.1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.effort_multiplier.ultracode", "float", 40.0, "An ultracode run's cost as a multiple of one Claude Code call at max effort: every subagent carries its own context. Prior until measured.", "Budget Governor", "ratio", 1, 1000, 1, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.codex_overhead_tokens", "int", 12000, "Context tokens a `codex exec` call sends before the prompt (its instructions and tool list). Prior until measured; Claude Code's is cost.c2_overhead_tokens.", "Budget Governor", "tokens", 0, 200000, 1000, role="estimator_input", since="0.9.0"),
    SettingSpec("cost.c2_call_estimate", "float", 0.20, "Estimated list-price cost of one Claude Code invocation before tokens are known (measured 11 September 2026: about 20,000 cache-write tokens per call).", "Budget Governor", "currency per call", 0.0, 100.0, 0.01, role="estimator_input"),
    SettingSpec("execution.engine_wait_s", "int", 600, "How long a local call waits for the engine to answer when it is down or paused (a GPU-exclusive tool may hold the card); 0 fails at once.", "Executor", "seconds", 0, 7200, 30, role="operational", scope="machine"),
    SettingSpec("execution.c2_via_container", "bool", True, "Host-side jobs send their cloud calls through the control-plane container, where Claude Code carries less context (36,000 against 94,000 tokens measured).", "Executor", role="optimiser_behaviour", scope="machine"),
    SettingSpec("execution.c2_bare_with_api_key", "bool", False, "Run Claude Code in minimal mode with ANTHROPIC_API_KEY (no hooks, memory or CLAUDE.md, far less context per call). Bills the API key, not the subscription: off unless you choose it.", "Executor", role="optimiser_behaviour", scope="machine"),
    SettingSpec("audit.judge_model", "str", "anthropic-haiku-4-5", "The model that judges audit samples on the API tier.", "Verifier Library", gui="dropdown (ids from config/models.yaml)", role="optimiser_behaviour"),
    SettingSpec("audit.judge_min_agreement", "float", 0.9, "Agreement with people's ratings (over at least 20 items) a judge needs before its ratings may stand in for an audit.", "Verifier Library", "share", 0.5, 1.0, 0.01, role="constraint"),
    SettingSpec("execution.constrained_json", "bool", True, "Ask the local engine for a JSON object when the template's output is json (guided decoding); off means the verifier alone enforces the shape.", "Executor", role="optimiser_behaviour"),
    SettingSpec("execution.effort_max_tokens", "int", 16000, "max_tokens sent with effort low to high. It bounds thinking and answer together, so the template's short answer cap would cut thinking off.", "Executor", "tokens", 1000, 128000, 1000, since="0.9.0"),
    SettingSpec("execution.effort_max_tokens_top", "int", 64000, "max_tokens sent with effort xhigh and max (the providers advise starting at 64k).", "Executor", "tokens", 1000, 128000, 1000, since="0.9.0"),
    SettingSpec("execution.ultracode_max_turns", "int", 60, "Turn limit for an ultracode Claude Code run (a normal call gets 1 to 3).", "Executor", "turns", 5, 500, 5, since="0.9.0"),
    SettingSpec("execution.ultracode_timeout_s", "int", 3600, "Time limit for an ultracode Claude Code run.", "Executor", "seconds", 300, 14400, 300, since="0.9.0"),
    SettingSpec("execution.max_output_tokens", "int", 512, "Default output-length cap per model call when the template does not say.", "Executor", "tokens", 16, 32768, 16, role="decision_domain"),
    SettingSpec("execution.local_temperature", "float", 0.2, "Sampling temperature for local models when the template does not say (0 for the canary).", "Executor", "temperature", 0.0, 2.0, 0.05, role="decision_domain"),
    # Tools
    SettingSpec("release.out_dir", "str", "runs/release", "Where `release build` writes each release (a folder per build, never overwritten). Relative paths are under the repository.", "Release", since="0.9.0"),
    SettingSpec("release.licence_template", "str", "{project:my-licensing}/Personal-Home-Use-License-TEMPLATE.txt", "Licence template, relative to tools.root unless absolute; {project:NAME} stands for that project's folder whatever its stage prefix.", "Release", since="0.9.0", scope="machine"),
    SettingSpec("release.licence.project_name", "str", "Local-First Orchestrator", "Project name written into LICENSE.", "Release", since="0.9.0"),
    SettingSpec("release.licence.author_name", "str", "", "Copyright holder written into LICENSE; empty means the git user name of this repository.", "Release", since="0.9.0"),
    SettingSpec("release.licence.contact", "str", "", "Public contact written into LICENSE. Empty blocks the release: the owner chooses what address is public.", "Release", since="0.9.0"),
    SettingSpec("release.licence.year", "str", "", "Year of first publication in LICENSE; empty means the current year.", "Release", since="0.9.0"),
    SettingSpec("tools.root", "str", "/opt/projects", "Directory under which tool projects live as <stage>-<name> or <stage>-<mode>-<name> folders (for example prodstable-tool-example).", "Tools", scope="machine"),
    # Environment-only (read from .env; listed so the documentation is complete)
    SettingSpec("env.hardware_profile", "str", "dev-rtx2060", "Which config/hardware-profiles/<name>.yaml to load.", "Intake", source="env", env_var="HARDWARE_PROFILE", restart_required=True, scope="machine"),
    SettingSpec("env.bind_addr", "str", "127.0.0.1", "Address services bind to; loopback or the tailnet address, never 0.0.0.0.", "Deployment", source="env", env_var="BIND_ADDR", restart_required=True, scope="machine"),
    SettingSpec("env.vllm_model", "str", "Qwen/Qwen2.5-1.5B-Instruct", "Model the vLLM container loads; must equal base_model of serving.local_model_l0.", "Serving", source="env", env_var="VLLM_MODEL", restart_required=True, scope="machine"),
    SettingSpec("env.vllm_host_port", "int", 8002, "Host port for vLLM (8000 and 8001 belong to other stacks on this drive).", "Deployment", source="env", env_var="VLLM_HOST_PORT", restart_required=True, scope="machine"),
    SettingSpec("env.postgres_host", "str", "127.0.0.1", "Where the orchestrator finds Postgres (127.0.0.1 from the host venv, postgres inside the control-plane container).", "Deployment", source="env", env_var="POSTGRES_HOST", restart_required=True, scope="machine"),
    SettingSpec("env.postgres_host_port", "int", 15432, "Host port Postgres is published on (5432 belongs to another stack on this drive).", "Deployment", source="env", env_var="POSTGRES_HOST_PORT", restart_required=True, scope="machine"),
    SettingSpec("env.grafana_host_port", "int", 3004, "Host port for Grafana (3001 belongs to three other stacks on this drive).", "Deployment", source="env", env_var="GRAFANA_HOST_PORT", restart_required=True, scope="machine"),
    SettingSpec("env.vllm_extra_args", "str", "", "Extra vLLM command-line arguments for this machine, for example --enforce-eager on a 6 GB card.", "Serving", source="env", env_var="VLLM_EXTRA_ARGS", restart_required=True, scope="machine"),
    SettingSpec("env.vllm_dtype", "enum", "auto", "Weight data type for vLLM: auto (bfloat16 on Ampere or newer) or half (Turing cards have no bfloat16).", "Serving", source="env", env_var="VLLM_DTYPE", options=("auto", "half", "float16", "bfloat16"), restart_required=True, scope="machine"),
    # Secrets: the registry is the index; the values live only in .env (see the Secrets section of docs/SETTINGS.md)
    SettingSpec("secret.anthropic_api_key", "secret", "", "Claude API key; dormant until tier C1 is switched on. From https://platform.claude.com.", "Secrets", source="env", env_var="ANTHROPIC_API_KEY", scope="machine"),
    SettingSpec("secret.openai_api_key", "secret", "", "OpenAI API key; dormant, untested. From https://platform.openai.com.", "Secrets", source="env", env_var="OPENAI_API_KEY", scope="machine"),
    SettingSpec("secret.openai_compatible_api_key", "secret", "", "Key for any OpenAI-compatible provider registered in config/models.yaml.", "Secrets", source="env", env_var="OPENAI_COMPATIBLE_API_KEY", scope="machine"),
    SettingSpec("secret.litellm_master_key", "secret", "", "LiteLLM Proxy master key; generated by install.sh.", "Secrets", source="env", env_var="LITELLM_MASTER_KEY", scope="machine"),
    SettingSpec("secret.postgres_password", "secret", "", "PostgreSQL password for Prefect and orchestrator state; generated by install.sh.", "Secrets", source="env", env_var="POSTGRES_PASSWORD", scope="machine"),
    SettingSpec("secret.webui_secret_key", "secret", "", "Open WebUI session secret; generated by install.sh.", "Secrets", source="env", env_var="WEBUI_SECRET_KEY", scope="machine"),
    SettingSpec("observability.litellm_prometheus_metrics", "bool", True, "Expose LiteLLM's /metrics for Prometheus (obs profile). Some LiteLLM versions gate this behind an enterprise licence; if the endpoint stays 404, set it off and rely on Langfuse.", "Observability", role="operational"),
    SettingSpec("observability.litellm_langfuse_callbacks", "bool", True, "Send every LiteLLM call as a Langfuse trace (obs profile). Off: the gateway logs nothing to Langfuse.", "Observability", role="operational"),
    SettingSpec("secret.langfuse_public_key", "secret", "", "Langfuse project public key (fixed at first start; used by LiteLLM callbacks).", "Secrets", source="env", env_var="LANGFUSE_PUBLIC_KEY", scope="machine"),
    SettingSpec("secret.langfuse_secret_key", "secret", "", "Langfuse project secret key.", "Secrets", source="env", env_var="LANGFUSE_SECRET_KEY", scope="machine"),
    SettingSpec("secret.langfuse_init_user_password", "secret", "", "Langfuse login password for the owner account created at first start.", "Secrets", source="env", env_var="LANGFUSE_INIT_USER_PASSWORD", scope="machine"),
    SettingSpec("secret.langfuse_salt", "secret", "", "Langfuse SALT.", "Secrets", source="env", env_var="LANGFUSE_SALT", scope="machine"),
    SettingSpec("secret.langfuse_encryption_key", "secret", "", "Langfuse ENCRYPTION_KEY (64 hex characters).", "Secrets", source="env", env_var="LANGFUSE_ENCRYPTION_KEY", scope="machine"),
    SettingSpec("secret.langfuse_nextauth_secret", "secret", "", "Langfuse NEXTAUTH_SECRET.", "Secrets", source="env", env_var="LANGFUSE_NEXTAUTH_SECRET", scope="machine"),
    SettingSpec("secret.clickhouse_password", "secret", "", "ClickHouse password (Langfuse's analytics store).", "Secrets", source="env", env_var="CLICKHOUSE_PASSWORD", scope="machine"),
    SettingSpec("secret.minio_root_password", "secret", "", "MinIO root password (Langfuse's object store).", "Secrets", source="env", env_var="MINIO_ROOT_PASSWORD", scope="machine"),
    SettingSpec("secret.redis_auth", "secret", "", "Redis password (Langfuse's queue).", "Secrets", source="env", env_var="REDIS_AUTH", scope="machine"),
    SettingSpec("secret.webui_admin_password", "secret", "", "Open WebUI's admin password, used on its first start and by `lfo webui-install`; generated by install.sh.", "Secrets", source="env", env_var="WEBUI_ADMIN_PASSWORD", scope="machine"),
    SettingSpec("secret.lfo_web_password", "secret", "", "Password of the web page; generated by install.sh.", "Secrets", source="env", env_var="LFO_WEB_PASSWORD", scope="machine"),
    SettingSpec("secret.lfo_web_secret", "secret", "", "Key that signs the web page's login cookie; generated by install.sh.", "Secrets", source="env", env_var="LFO_WEB_SECRET", scope="machine"),
    SettingSpec("env.web_user", "str", "owner", "User name for the web page.", "Deployment", source="env", env_var="LFO_WEB_USER", scope="machine"),
    SettingSpec("env.web_host_port", "int", 4101, "Host port of the web page (checked free with ops/list-ports.sh).", "Deployment", source="env", env_var="LFO_WEB_PORT", restart_required=True, scope="machine"),
    SettingSpec("secret.lfo_api_token", "secret", "", "Bearer token for the HTTP API; generated by install.sh.", "Secrets", source="env", env_var="LFO_API_TOKEN", scope="machine"),
    SettingSpec("env.tools_root_mount", "str", "/opt/projects", "Drive root mounted read-only into the control plane at the same path, so tool projects and their data have one path on host and in the container (should equal tools.root).", "Deployment", source="env", env_var="LFO_TOOLS_ROOT", restart_required=True, scope="machine"),
    SettingSpec("env.timezone", "str", "UTC", "The owner's time zone: where a budget day and month begin (install.sh copies the host's).", "Deployment", source="env", env_var="LFO_TIMEZONE", scope="machine"),
    SettingSpec("env.api_host_port", "int", 4100, "Host port for the HTTP API (checked free with ops/list-ports.sh).", "Deployment", source="env", env_var="LFO_API_PORT", restart_required=True, scope="machine"),
    SettingSpec("secret.grafana_admin_password", "secret", "", "Grafana admin password (obs profile); generated by install.sh.", "Secrets", source="env", env_var="GRAFANA_ADMIN_PASSWORD", scope="machine"),
    SettingSpec("secret.litellm_key_local_only", "secret", "", "LiteLLM virtual key whose model list holds only local models; the gateway half of the Data Class Gate. Created by `python -m orchestrator gateway keys`.", "Secrets", source="env", env_var="LFO_KEY_LOCAL_ONLY", scope="machine"),
    SettingSpec("secret.litellm_key_cloud_allowed", "secret", "", "LiteLLM virtual key for cloud_allowed tasks (local plus active API models). Created by `gateway keys`.", "Secrets", source="env", env_var="LFO_KEY_CLOUD_ALLOWED", scope="machine"),
    SettingSpec("secret.litellm_key_research", "secret", "", "LiteLLM virtual key that alone reaches models with status testing (abliterated or home-made research variants), beside the local models; never a cloud model. Not given to the chat or to routed tasks, so research models are never used by accident. Created by `gateway keys`.", "Secrets", source="env", env_var="LFO_KEY_RESEARCH", scope="machine"),
    SettingSpec("secret.litellm_key_cloud_after_approval", "secret", "", "LiteLLM virtual key for cloud_after_approval tasks; the approval itself is enforced by the orchestrator, not the gateway. Created by `gateway keys`.", "Secrets", source="env", env_var="LFO_KEY_CLOUD_AFTER_APPROVAL", scope="machine"),
)

BY_KEY = {s.key: s for s in REGISTRY}


def _file_spec(path: Path, key: str) -> SettingSpec:
    spec = BY_KEY.get(key)
    if spec is None:
        raise KeyError(f"unknown setting {key}; see docs/SETTINGS.md")
    if spec.source != "settings":
        raise ValueError(f"{key} is set in .env as {spec.env_name()}, not in {Path(path).name}")
    return spec


def _find_key(lines: list[str], key: str) -> Optional[tuple[int, int]]:
    """Index of the key's line and how many lines its value takes (a person may have wrapped a long value onto indented
    continuation lines, which must go with it)."""
    pattern = re.compile(r"^" + re.escape(key) + r"\s*:")
    for i, line in enumerate(lines):
        if pattern.match(line):
            n = 1
            while i + n < len(lines) and lines[i + n][:1] in (" ", "\t") and lines[i + n].strip() and not lines[i + n].lstrip().startswith("#"):
                n += 1
            return i, n
    return None


def _trailing_comment(line: str, key: str) -> str:
    """The comment at the end of a `key: value` line, with its spacing; a '#' inside a quoted value is not a comment."""
    for m in re.finditer(r"\s+#", line):
        try:
            doc = yaml.safe_load(line[:m.start()])
        except yaml.YAMLError:
            continue
        if isinstance(doc, dict) and key in doc:
            return line[m.start():]
    return ""


def _replace(path: Path, lines: list[str]) -> None:
    """Write beside the file and rename over it, so a reader sees the old file or the new one, never half of one."""
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


class Settings:
    """Resolved settings with the origin of every value (default, file, env)."""

    def __init__(self, values: dict[str, Any], origins: dict[str, str], environ: Optional[dict[str, str]] = None):
        self.values = values
        self.origins = origins
        self._environ = os.environ if environ is None else environ

    @classmethod
    def load(cls, path: Optional[Path], environ: Optional[dict[str, str]] = None) -> "Settings":
        environ = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        origins: dict[str, str] = {}
        file_values: dict[str, Any] = {}
        if path is not None and Path(path).exists():
            with open(path, encoding="utf-8") as fh:
                loaded = yaml.safe_load(fh) or {}
            if not isinstance(loaded, dict):
                raise ValueError(f"{path}: expected a flat mapping of dotted keys to values")
            unknown = [k for k in loaded if k not in BY_KEY]
            if unknown:
                raise ValueError(f"{path}: unknown setting(s) {unknown}; see docs/SETTINGS.md")
            file_values = loaded
        for spec in REGISTRY:
            if spec.type == "secret":
                values[spec.key] = "(set)" if environ.get(spec.env_name()) else "(unset)"
                origins[spec.key] = "env"
                continue
            value, origin = spec.default, "default"
            if spec.source == "settings" and spec.key in file_values:
                value, origin = file_values[spec.key], "file"
            env_raw = environ.get(spec.env_name())
            if env_raw is not None and env_raw != "":
                value, origin = env_raw, "env"
            values[spec.key] = spec.validate(value)
            origins[spec.key] = origin
        return cls(values, origins, environ)

    def secret(self, key: str) -> str:
        """The one sanctioned way for code to read a secret: through the registry's pointer into the environment.
        Raises if the secret is unset, so nothing runs against a missing key by accident."""
        spec = BY_KEY.get(key)
        if spec is None or spec.type != "secret":
            raise KeyError(f"{key} is not a registered secret; see the Secrets section of docs/SETTINGS.md")
        value = self._environ.get(spec.env_name(), "")
        if not value:
            raise LookupError(f"secret {key} is unset; set {spec.env_name()} in .env")
        return value

    def render_secrets(self) -> str:
        width = max(len(s.key) for s in REGISTRY if s.type == "secret")
        return "\n".join(f"{s.key.ljust(width)}  {s.env_name():<28} {self.values[s.key]}" for s in REGISTRY if s.type == "secret")

    def get(self, key: str) -> Any:
        if key not in BY_KEY:
            raise KeyError(f"unknown setting {key}; see docs/SETTINGS.md")
        return self.values[key]

    @staticmethod
    def set_in_file(path: Path, key: str, raw: str) -> Any:
        """Validate and write one value into the flat settings file, keeping every other line and a comment at the end
        of this one. The file is replaced atomically: with every setting one click away on the web page, a failed write
        must never leave half a file that stops the whole system from loading its settings."""
        spec = _file_spec(path, key)
        value = spec.validate(raw)
        rendered = yaml.safe_dump({key: value}, default_flow_style=False, width=float("inf")).strip()  # never wrapped onto a second line
        lines = Path(path).read_text(encoding="utf-8").splitlines() if Path(path).exists() else []
        at = _find_key(lines, key)
        if at is None:
            lines.append(rendered)
        else:
            i, n = at
            lines[i:i + n] = [rendered + _trailing_comment(lines[i], key)]
        _replace(Path(path), lines)
        return value

    @staticmethod
    def unset_in_file(path: Path, key: str) -> bool:
        """Remove a setting's line so it returns to the registry default; False when the file did not set it."""
        _file_spec(path, key)
        lines = Path(path).read_text(encoding="utf-8").splitlines() if Path(path).exists() else []
        at = _find_key(lines, key)
        if at is None:
            return False
        del lines[at[0]:at[0] + at[1]]
        _replace(Path(path), lines)
        return True

    def render_show(self) -> str:
        width = max(len(s.key) for s in REGISTRY)
        out = []
        for spec in REGISTRY:
            out.append(f"{spec.key.ljust(width)}  {self.values[spec.key]!s:<28} ({self.origins[spec.key]})")
        return "\n".join(out)


def render_doc() -> str:
    """docs/SETTINGS.md, generated. One table per component, plus the lifecycle rules."""
    lines = [
        "# Settings",
        "",
        "GENERATED by `python -m orchestrator settings doc`; do not hand-edit. Source of truth: `orchestrator/settings.py` (the registry).",
        "",
        "Values: edit `config/settings.yaml` (flat `key: value` lines) or run `python -m orchestrator settings set KEY VALUE`. Any setting can be overridden for one run by an environment variable `LFO_<KEY>` with dots as underscores (for example `LFO_BUDGET_PER_DAY_GBP=50`). Settings marked *env* live only in `.env`. Secrets are never printed; `settings show` prints `(set)` or `(unset)`.",
        "",
        "The **control** column is the GUI hint derived from the type: toggle for booleans, radio for up to five options, dropdown for more, slider with a number box for bounded numbers, number box otherwise, text box for strings. It is advice for the future web interface, not a mandate. **Role** says what a change means to the optimiser (decision_domain, constraint, estimator_input, optimiser_behaviour, operational; see the optimisation definition, section 8). **Scope** says whether the value is shared across the owner's machines (global) or differs per machine (machine); machine-scoped values are expected to diverge and are not synchronised.",
        "",
    ]
    components: dict[str, list[SettingSpec]] = {}
    for s in REGISTRY:
        components.setdefault(s.component, []).append(s)
    for comp, specs in components.items():
        lines += [f"## {comp}", "", "| Key | Type | Control | Role | Scope | Default | Range or options | Unit | Restart | Description |", "|---|---|---|---|---|---|---|---|---|---|"]
        for s in specs:
            rng = ""
            if s.type in ("int", "float") and s.min is not None:
                rng = f"{s.min} to {s.max}" + (f", step {s.step}" if s.step else "")
            elif s.type == "enum":
                rng = ", ".join(s.options)
            default = "(secret)" if s.type == "secret" else repr(s.default)
            where = " *(env: `" + s.env_name() + "`)*" if s.source == "env" else ""
            life = ""
            if s.deprecated:
                life += f" **Deprecated:** {s.deprecated}."
            if s.replaces:
                life += f" Replaces `{s.replaces}`."
            lines.append(f"| `{s.key}`{where} | {s.type} | {s.control()} | {s.role} | {s.scope} | {default} | {rng} | {s.unit} | {'yes' if s.restart_required else 'no'} | {s.description} Since {s.since}.{life} |")
        lines.append("")
    lines += [
        "## Secrets: how they are managed",
        "",
        "- **One place.** Every secret lives in `.env` and nowhere else: not in code, not in `config/*.yaml`, not in Compose files, not in logs or error messages. The registry above is the index: each `secret.*` entry names the `.env` variable that holds it.",
        "- **One way to read them.** Code calls `Settings.secret(\"secret.<name>\")`, which follows the registry pointer into the environment and raises if the value is unset. Direct `os.environ` reads of secrets are not allowed; the self-test will grep for them from M1.",
        "- **Not encrypted or obfuscated in the first versions**, by decision of 11 September 2026. File mode should be `600`, and a backup should copy it with the project folder. `lfo release build` leaves `.env` out of a public copy whether or not the repository tracks it, and the copy's `.gitignore` always lists it; keep `.env` out of any repository that is shared or pushed. Because everything goes through one loader, moving to an encrypted store later (for example sops with age, or a vault) is a change to that loader only.",
        "- **Listing:** `python -m orchestrator settings secrets` prints each secret's key, its `.env` variable and whether it is set; values are never printed.",
        "- **Rotation:** edit the value in `.env`, restart the services that read it (`docker compose ... up -d` re-reads `.env`), and re-run `./selftest.sh`. If a secret is ever pasted, printed, or pushed or published anywhere, rotate it; deleting it is not enough.",
        "- **Generated secrets** (`LITELLM_MASTER_KEY`, `POSTGRES_PASSWORD`, `WEBUI_SECRET_KEY`) are created by `install.sh` on first run and never regenerated automatically.",
        "",
        "## Other settable configuration",
        "",
        "- `config/models.yaml`: the model registry (providers, statuses, tiers, prices in `budget.currency`). Change models here; regenerate the gateway config with `python -m orchestrator litellm-config > docker/litellm/config.yaml`.",
        "- `config/tools.yaml`: the tools registry (separate tool projects on the drive, pinned and with a stated contract; `python -m orchestrator tools list|pin`).",
        "- `config/reminders.yaml`: maintenance reminders with user-set intervals (`python -m orchestrator reminders list|done|snooze`).",
        "- `config/capability-matrix.yaml`: task types, minimum tiers, verifiers, escalation targets.",
        "- `config/hardware-profiles/*.yaml`: tier bindings per machine; selected by `HARDWARE_PROFILE`.",
        "",
        "## Lifecycle rules (for humans and for Claude)",
        "",
        "1. To add a setting: add one `SettingSpec` to the registry with `since` set to the current version, give it a default that keeps existing behaviour, regenerate this file, add a line to `config/settings.yaml` if users should see it, and record the addition in `HANDOVER.md`.",
        "2. To deprecate a setting: keep it in the registry with `deprecated` set to the version and the reason, add the replacement with `replaces` pointing back, and keep reading the old key for at least one milestone. Never delete a key in the same change that deprecates it.",
        "3. To rename or retire a tool (a model, a gateway, an engine): change `config/models.yaml` or the hardware profile, not code; if code must change, the change lands with a settings entry that lets the old behaviour be restored for one milestone.",
        "4. Every change to this registry is validated by `./selftest.sh`, which fails if this document is stale.",
        "",
    ]
    return "\n".join(lines)
