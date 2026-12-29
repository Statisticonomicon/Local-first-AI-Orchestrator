"""Jobs: the entry point for starting optimisation calculations.

Each job is declared here with its milestone. Until implemented, `run` refuses
with the milestone, so the interface exists before the implementation and
external callers can be written against it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Job:
    name: str
    description: str
    milestone: str
    implemented: bool = False


JOBS: tuple[Job, ...] = (
    Job("explain", "Print the permitted tier chain and reasons for a TaskSpec.", "M0", True),
    Job("stats-refresh", "Rebuild the Statistics Store aggregate from traces.", "M1", True),
    Job("canary", "Re-run the fixed golden items per tier and diff against references.", "M1", True),
    Job("bake-off", "Run candidate plans on the golden set and persist the winner per objective.", "M1", True),
    Job("golden-refresh", "Re-run the golden set after a model or prompt version change.", "M1", True),
    Job("verifier-calibrate", "Run the task type's verifiers over its labelled outputs and write the 2x2 tables.", "M1", True),
    Job("decompose-propose", "Ask the frontier model (design time, once) to draft a decomposition for a task type; written to runs/proposals for review.", "M4", True),
    Job("judge", "A cheap API model rates a sample of a cloud-permitted job's accepted outputs (runs/bulk/<job>/judge.json, kept apart from people's ratings).", "API", True),
    Job("judge-agreement", "How often the judge agrees with the audit's ratings on the same items, and its false-pass rate.", "API", True),
    Job("learn", "Benchmark the cost, time and output-length predictors on plan_trace and deploy one only where it beats the percentile table.", "M6", True),
    Job("weekly-report", "KPIs for the last seven days and proposed routing-table changes, written to runs/reports/.", "M6", True),
    Job("advise", "The tool adviser: kinds of work a tool should take over, with the reason.", "M6", True),
    Job("replay", "Re-plan recorded bulk items under candidate settings (FILE) without running them; what would change.", "M6", True),
    Job("context-eval", "Measure the Context Manager on the owner's past Claude Code sessions: boundary detection, unwanted prompts, handover recall, seed size.", "M4", True),
    Job("ocr-eval", "Character error rate of a finished OCR bulk job against the ground-truth text beside each image.", "M3", True),
    Job("breaker-check", "Recompute the CUSUM breaker from the control arm's audit outcomes.", "M1", True),
    Job("audit", "Sequential acceptance audit of a finished bulk run (interactive: `audit JOB_ID`; here: its status).", "M3", True),
    Job("prompt-optimise", "Prompt optimisation (GEPA) for one task type against its golden split.", "M3", True),
    Job("knob-tune", "Bounded numeric knob tuning (Optuna) for one route.", "M3", True),
)


def get(name: str) -> Job:
    for j in JOBS:
        if j.name == name:
            return j
    raise KeyError(f"unknown job {name}; run `python -m orchestrator jobs list`")
