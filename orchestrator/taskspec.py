"""TaskSpec v0: the declarative input of the Task Optimiser.

Why a schema: the optimiser can only optimise for what is declared. Objective,
constraints, data class, value class, effect type and lane are therefore
mandatory or defaulted here, never inferred later from prose.

Rules enforced by validation (see the build plan, section 2):
- `value_class` selects an objective preset; a conflicting explicit objective
  is an error, so no exchange rate between money and quality is ever invented.
- `overrides.tier` must stay within `data_class`: a local-only task cannot ask
  for a cloud tier.
- `max_creativity` is accepted by the schema and refused by `check_supported`,
  so the enum slot exists without pretending v0 optimises it.
- A step with any effect other than `no_external_effect` is marked
  `retry_safe=False`; the Scheduler may not sample, retry or hedge it without
  an idempotency key and a sandbox (M1).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class DataClass(str, Enum):
    LOCAL_ONLY = "local_only"
    CLOUD_ALLOWED = "cloud_allowed"
    CLOUD_AFTER_APPROVAL = "cloud_after_approval"


class ValueClass(str, Enum):
    THROWAWAY = "throwaway"
    USEFUL = "useful"
    IMPORTANT = "important"
    CRITICAL = "critical"


class Primary(str, Enum):
    MIN_COST = "min_cost"
    MAX_SPEED = "max_speed"
    MAX_ACCURACY = "max_accuracy"
    MAX_FACTUALITY = "max_factuality"
    MAX_CREATIVITY = "max_creativity"  # reserved; refused by check_supported()


class Lane(str, Enum):
    INTERACTIVE = "interactive"
    BATCH = "batch"


class Effect(str, Enum):
    NO_EXTERNAL_EFFECT = "no_external_effect"
    READS_FS = "reads_fs"
    WRITES_FS = "writes_fs"
    NETWORK = "network"
    DESTRUCTIVE = "destructive"


class TierOverride(str, Enum):
    """local: never leave the machine. cloud: start at the cloud tier, cheapest model first (Sonnet, Opus, Fable).
    opus, fable: start at the cloud tier on that model only (a deliberate choice, never climbed past)."""
    LOCAL = "local"
    CLOUD = "cloud"
    OPUS = "opus"
    FABLE = "fable"


# Presets: value class -> objective primary. Only throwaway and critical force
# a primary; useful and important leave it to the template default.
VALUE_CLASS_PRESET = {
    ValueClass.THROWAWAY: Primary.MIN_COST,
    ValueClass.CRITICAL: Primary.MAX_ACCURACY,
}

CLOUD_OVERRIDES = {TierOverride.CLOUD, TierOverride.OPUS, TierOverride.FABLE}  # CLOUD was missing until 13 September 2026


class Deadline(BaseModel):
    """A service level, not a hard time: P(finish <= by) >= p."""

    by: datetime
    p: float = Field(0.9, ge=0.5, le=1.0)


class MinQuality(BaseModel):
    metric: str = Field(..., description="e.g. audit_pass_rate")
    bound: float = Field(..., ge=0.0, le=1.0)
    confidence: float = Field(0.95, ge=0.5, le=1.0)


class Constraints(BaseModel):
    max_cost_gbp: Optional[float] = Field(None, ge=0.0)
    deadline: Optional[Deadline] = None
    min_quality: Optional[MinQuality] = None


class Objective(BaseModel):
    primary: Primary
    constraints: Constraints = Field(default_factory=Constraints)


class InputRef(BaseModel):
    """Inputs are references (path or content hash), never inline blobs."""

    kind: str = Field(..., description="file | text | image | binary | ref (image and binary are paths, never read as text)")
    path: Optional[str] = None
    content: Optional[str] = Field(None, description="inline text for kind text; keep it short, large inputs are files")
    sha256: Optional[str] = None
    note: Optional[str] = None


class Step(BaseModel):
    id: str
    effect: Effect = Effect.NO_EXTERNAL_EFFECT
    preempt_granularity: str = Field(
        "item", description="only at these points may the Scheduler checkpoint"
    )

    @property
    def retry_safe(self) -> bool:
        return self.effect == Effect.NO_EXTERNAL_EFFECT


class Overrides(BaseModel):
    tier: Optional[TierOverride] = None
    effort: Optional[str] = Field(None, description="pin one reasoning effort: none (instant), low, medium, high, xhigh (extra high), max, or ultracode (Claude Code only); a model without it runs at its nearest level")
    decompose: Optional[bool] = Field(None, description="None: split the task when config/decompositions.yaml has an entry for its type; False: never")
    allow_testing_models: bool = Field(
        False, description="deliberately permit models with status testing for this task; never automatic"
    )

    @field_validator("effort")
    @classmethod
    def _effort(cls, v):
        from .effort import normalise
        return normalise(v)


class TaskSpec(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task_type: str = Field(..., description="must exist in the Capability Matrix")
    template_id: str
    inputs: list[InputRef] = Field(default_factory=list)
    data_class: DataClass
    value_class: ValueClass = ValueClass.USEFUL
    objective: Optional[Objective] = None
    lane: Lane = Lane.BATCH
    steps: list[Step] = Field(default_factory=list)
    constraints_checks: list[str] = Field(
        default_factory=list,
        description="integrity checks the Verifier Library compiles to code (M1)",
    )
    overrides: Overrides = Field(default_factory=Overrides)
    version_vector: dict[str, str] = Field(
        default_factory=dict,
        description="filled by Intake: model ids, prompt hashes, decode params, verifier and tool versions",
    )

    @field_validator("task_type", "template_id")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must be a non-empty string")
        return v.strip()

    @model_validator(mode="after")
    def _apply_presets_and_gates(self) -> "TaskSpec":
        preset = VALUE_CLASS_PRESET.get(self.value_class)
        if self.objective is None:
            if preset is None:
                raise ValueError(
                    f"objective is required for value_class={self.value_class.value}; "
                    "only throwaway and critical have presets"
                )
            self.objective = Objective(primary=preset)
        elif preset is not None and self.objective.primary != preset:
            raise ValueError(
                f"value_class={self.value_class.value} forces objective.primary="
                f"{preset.value}; got {self.objective.primary.value}"
            )
        if (
            self.data_class == DataClass.LOCAL_ONLY
            and self.overrides.tier in CLOUD_OVERRIDES
        ):
            raise ValueError(
                f"override tier={self.overrides.tier.value} is outside data_class=local_only: to let this material leave the machine, "
                "set data_class cloud_allowed or cloud_after_approval (chat tags #cloud or #cloud-approval)"
            )
        return self

    def check_supported(self) -> None:
        """Raise for declared-but-unimplemented objectives. Called by the Planner."""
        if self.objective and self.objective.primary == Primary.MAX_CREATIVITY:
            raise NotImplementedError(
                "objective max_creativity is reserved in TaskSpec v0 and not optimised; "
                "see the research document, section 5"
            )
