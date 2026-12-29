"""Hardware profiles: the only place hardware assumptions may live (NFR-08).

A profile binds each tier (a capability class) to an engine and to GPU indices
on the machine at hand. A tier with `engine: null` is absent on this machine and
falls through to its `fallback`. Nothing else in the code base may mention GPU
counts, VRAM sizes or NVLink.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, model_validator

TIER_ORDER = ["L-1", "L0", "L1", "L2", "C1", "C2"]


class Gpu(BaseModel):
    index: int
    name: str
    vram_gb: float
    nvlink_group: Optional[str] = None


class TierBinding(BaseModel):
    engine: Optional[str] = Field(
        None, description="vllm | llama_cpp | anthropic_api | claude_code_cli | code | null"
    )
    engines: list[str] = Field(default_factory=list, description="further engines on the same tier (C2: codex_cli beside claude_code_cli)")
    gpus: list[int] = Field(default_factory=list)
    status: str = Field("active", description="active | dormant")
    fallback: Optional[str] = Field(None, description="tier to use when this one is absent")
    service: Optional[str] = Field(None, description="the Compose service that runs this tier's engine; a GPU mode stops and starts it")
    note: Optional[str] = None

    @property
    def available(self) -> bool:
        return self.engine is not None and self.status == "active"

    @property
    def all_engines(self) -> list[str]:
        """The primary engine and any further engines bound to the tier, without duplicates."""
        return ([self.engine] if self.engine else []) + [e for e in self.engines if e != self.engine]


GPU_MODES = ("library", "training")  # "normal" needs no declaration: every engine as bound above


class GpuModeSpec(BaseModel):
    """What a GPU mode takes off the cards (orchestrator/gpu_mode.py). library: pulled and home-made models in Ollama;
    training: the cards left free for a training run."""

    pause_tiers: list[str] = Field(default_factory=list, description="tiers whose engine service is stopped in this mode")
    start: list[str] = Field(default_factory=list, description="Compose services started in this mode (ollama)")
    note: Optional[str] = None


class HardwareProfile(BaseModel):
    name: str
    ram_gb: float
    gpus: list[Gpu] = Field(default_factory=list)
    tier_bindings: dict[str, TierBinding]
    lanes: dict[str, list[int]] = Field(default_factory=dict)
    gpu_modes: dict[str, GpuModeSpec] = Field(default_factory=dict)
    compose_files: list[str] = Field(default_factory=list, description="Compose overlays after docker/compose.yaml, relative to the project root")

    @model_validator(mode="after")
    def _check(self) -> "HardwareProfile":
        known = {g.index for g in self.gpus}
        for tier, b in self.tier_bindings.items():
            if tier not in TIER_ORDER:
                raise ValueError(f"unknown tier {tier}; expected one of {TIER_ORDER}")
            for g in b.gpus:
                if g not in known:
                    raise ValueError(f"tier {tier} binds GPU {g} which is not in the profile")
            if b.fallback is not None and b.fallback not in TIER_ORDER:
                raise ValueError(f"tier {tier} falls back to unknown tier {b.fallback}")
        for tier in TIER_ORDER:
            if tier not in self.tier_bindings:
                raise ValueError(f"profile {self.name} must declare tier {tier} (engine may be null)")
        for mode, spec in self.gpu_modes.items():
            if mode not in GPU_MODES:
                raise ValueError(f"profile {self.name}: unknown GPU mode {mode}; expected one of {GPU_MODES}")
            for tier in spec.pause_tiers:
                if tier not in TIER_ORDER or not self.tier_bindings[tier].service:
                    raise ValueError(f"profile {self.name}: GPU mode {mode} pauses tier {tier}, which names no Compose service")
        return self


def load_profile(path: str | Path) -> HardwareProfile:
    with open(path, encoding="utf-8") as fh:
        return HardwareProfile.model_validate(yaml.safe_load(fh))
