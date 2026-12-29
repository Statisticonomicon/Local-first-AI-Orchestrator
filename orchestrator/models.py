"""Model registry: the one place where models, providers, statuses and prices live.

Why separate from the Capability Matrix: task types change rarely; models change
monthly. A model row declares its provider (which decides the engine it needs),
the tiers it may serve, its status, what it is allowed for, and its list prices
for simulated cost. Models with status `testing` (for example abliterated or
fine-tuned variants under evaluation in sovereign-agent) are never routed for
real tasks automatically. They can be included deliberately, per run through the
setting `routing.allow_testing_models` or per task through the TaskSpec override
`overrides.allow_testing_models`, and only if their `allowed_for` includes
`tasks`; EXPLAIN reports every inclusion and exclusion with its reason.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, model_validator

# provider -> engine a hardware profile must bind for the model to be usable
PROVIDER_ENGINE = {
    "claude_code": "claude_code_cli",
    "codex_cli": "codex_cli",
    "anthropic": "api",
    "openai": "api",
    "openai_compatible": "api",
    "vllm": "vllm",
    "llama_cpp": "llama_cpp",
    "ollama": "ollama",  # library models loaded on demand; runs only in GPU mode library (orchestrator/gpu_mode.py)
    "code": "code",
}
STATUSES = ("active", "dormant", "testing", "retired")


class Pricing(BaseModel):
    """List prices per million tokens, entered by the user in the settings currency (budget.currency). No conversion is ever performed."""

    input_per_m: Optional[float] = None
    output_per_m: Optional[float] = None
    cache_read_per_m: Optional[float] = None
    cache_write_per_m: Optional[float] = None  # 5-minute cache write; what an agent call pays for its context on a cache miss
    as_of: Optional[str] = None
    note: Optional[str] = None


class ModelRow(BaseModel):
    id: str
    provider: str
    base_model: str
    tiers: list[str]
    status: str = "active"
    allowed_for: list[str] = Field(default_factory=lambda: ["tasks", "evaluation"])
    adapter: Optional[str] = None
    quantisation: Optional[str] = None
    context_length: Optional[int] = None
    accepts_sampling_params: bool = True
    effort_default: Optional[str] = None
    efforts: list[str] = Field(default_factory=list, description="reasoning effort levels this model accepts (orchestrator/effort.py names); empty: no effort control")
    quality_prior: Optional[float] = Field(None, ge=0, le=1, description="unmeasured prior used before a measured cell exists; the tier's prior when absent")
    pricing: Optional[Pricing] = None
    api_base: Optional[str] = None
    note: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "ModelRow":
        if self.provider not in PROVIDER_ENGINE:
            raise ValueError(f"model {self.id}: unknown provider {self.provider}; known: {sorted(PROVIDER_ENGINE)}")
        if self.status not in STATUSES:
            raise ValueError(f"model {self.id}: unknown status {self.status}; known: {STATUSES}")
        for a in self.allowed_for:
            if a not in ("tasks", "evaluation"):
                raise ValueError(f"model {self.id}: unknown allowed_for entry {a}")
        from .effort import ULTRACODE_PROVIDERS, normalise
        self.efforts = [normalise(e) for e in self.efforts]
        if "ultracode" in self.efforts and self.provider not in ULTRACODE_PROVIDERS:
            raise ValueError(f"model {self.id}: ultracode is a Claude Code level; provider {self.provider} cannot run it")
        if self.provider == "claude_code" and "none" in self.efforts:
            raise ValueError(f"model {self.id}: Claude Code has no 'none' effort")
        if self.effort_default is not None:
            self.effort_default = normalise(self.effort_default)
            if self.efforts and self.effort_default not in self.efforts:
                raise ValueError(f"model {self.id}: effort_default {self.effort_default} is not in its efforts {self.efforts}")
        return self

    @property
    def engine(self) -> str:
        return PROVIDER_ENGINE[self.provider]

    def routable(self, allow_testing: bool = False) -> bool:
        """Active models are routable; testing models only when explicitly allowed and permitted for tasks."""
        if "tasks" not in self.allowed_for:
            return False
        if self.status == "active":
            return True
        return self.status == "testing" and allow_testing


class ModelRegistry(BaseModel):
    version: int
    models: list[ModelRow]

    @model_validator(mode="after")
    def _unique(self) -> "ModelRegistry":
        ids = [m.id for m in self.models]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate model ids: {sorted(dupes)}")
        return self

    def get(self, model_id: str) -> ModelRow:
        for m in self.models:
            if m.id == model_id:
                return m
        raise KeyError(f"unknown model id {model_id}; see config/models.yaml")

    def candidates(self, tier: str, engine, allow_testing: bool = False) -> tuple[list[ModelRow], list[ModelRow]]:
        """(routable, excluded) models for a tier on an engine (or a list of engines); excluded carries the reason via status and allowed_for."""
        routable, excluded = [], []
        engines = None if engine is None else ({engine} if isinstance(engine, str) else set(engine))
        for m in self.models:
            if tier not in m.tiers or (engines is not None and m.engine not in engines):
                continue
            (routable if m.routable(allow_testing) else excluded).append(m)
        return routable, excluded


def load_registry(path: str | Path) -> ModelRegistry:
    with open(path, encoding="utf-8") as fh:
        return ModelRegistry.model_validate(yaml.safe_load(fh))


def call_estimate(model: ModelRow, overhead_tokens: int, output_tokens: int = 300) -> Optional[float]:
    """List-price estimate of one agent call: the context written to the cache (overhead_tokens at the cache-write price,
    or the input price when no cache price is known) plus a short answer. None when the row has no prices."""
    p = model.pricing
    if p is None or p.output_per_m is None or (p.cache_write_per_m is None and p.input_per_m is None):
        return None
    write = p.cache_write_per_m if p.cache_write_per_m is not None else p.input_per_m
    return overhead_tokens / 1e6 * write + output_tokens / 1e6 * p.output_per_m


def simulated_cost(model: ModelRow, tokens_in: int, tokens_out: int, cache_read_tokens: int = 0) -> float:
    """List-price cost in the settings currency. Raises for unpriced models so nothing is silently free."""
    p = model.pricing
    if p is None or p.input_per_m is None or p.output_per_m is None:
        raise ValueError(f"model {model.id} has no list prices in config/models.yaml; fill pricing (in budget.currency) before simulating cost")
    cost = tokens_in / 1e6 * p.input_per_m + tokens_out / 1e6 * p.output_per_m
    if cache_read_tokens:
        if p.cache_read_per_m is None:
            raise ValueError(f"model {model.id}: cache_read_per_m missing but cache reads were reported")
        cost += cache_read_tokens / 1e6 * p.cache_read_per_m
    return cost


def render_litellm_config(registry: ModelRegistry, langfuse_callbacks: bool = True, prometheus_metrics: bool = True) -> str:
    """docker/litellm/config.yaml, generated from the registry: active models, and testing models too, because the
    research key (orchestrator/gateway.py) must be able to reach them. The gateway's list is not the gate; the virtual
    keys are: no data-class key ever lists a testing model."""
    model_list = []
    for m in registry.models:
        if m.status not in ("active", "testing"):
            continue
        if m.provider == "vllm":
            params = {"model": f"openai/{m.base_model}", "api_base": m.api_base or "http://vllm:8000/v1", "api_key": "none"}
        elif m.provider == "ollama":
            params = {"model": f"ollama_chat/{m.base_model}", "api_base": m.api_base or "http://ollama:11434"}
        elif m.provider == "llama_cpp":
            params = {"model": f"openai/{m.base_model}", "api_base": m.api_base or "http://llama-cpp:8080/v1", "api_key": "none"}
        elif m.provider == "anthropic":
            params = {"model": f"anthropic/{m.base_model}", "api_key": "os.environ/ANTHROPIC_API_KEY"}
        elif m.provider == "openai":
            params = {"model": f"openai/{m.base_model}", "api_key": "os.environ/OPENAI_API_KEY"}
        elif m.provider == "openai_compatible":
            params = {"model": f"openai/{m.base_model}", "api_base": m.api_base, "api_key": "os.environ/OPENAI_COMPATIBLE_API_KEY"}
        else:
            continue  # claude_code and code are not gateway models
        model_list.append({"model_name": m.id, "litellm_params": params, "model_info": {"tiers": m.tiers}})
    litellm_settings = {"drop_params": False, "set_verbose": False,
                        # Prometheus scrapes /metrics on the internal Compose network; the endpoint is not published to the host.
                        "require_auth_for_metrics_endpoint": False}
    if langfuse_callbacks:
        # langfuse_otel is LiteLLM's OpenTelemetry-based integration, the one that works with Langfuse v3 and later;
        # the legacy "langfuse" callback returned Bad Request against Langfuse v4 on 11 September 2026.
        litellm_settings["callbacks"] = ["langfuse_otel"]
    if prometheus_metrics:
        litellm_settings.setdefault("callbacks", []).append("prometheus")
    doc = {
        "model_list": model_list,
        "litellm_settings": litellm_settings,
        "general_settings": {"master_key": "os.environ/LITELLM_MASTER_KEY", "database_url": "os.environ/DATABASE_URL"},
    }
    header = (
        "# GENERATED by `python -m orchestrator litellm-config`; do not hand-edit.\n"
        "# Source: config/models.yaml (active and testing models; testing models are reachable only with the research key).\n"
        "# drop_params false: an unsupported parameter must fail loudly.\n"
    )
    return header + yaml.safe_dump(doc, sort_keys=False)
