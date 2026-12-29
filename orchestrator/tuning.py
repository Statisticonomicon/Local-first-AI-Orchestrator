"""Prompt optimisation (GEPA) and numeric knob tuning (Optuna) against a golden set (build plan section 9, item 6).

Both jobs write a proposal for the owner to review under runs/proposals/ and change nothing by themselves, like
decompose-propose. Both hold items back: a prompt or a setting is judged on items it was never tuned on, with a paired
sign test against the current one, because a tuned score on the tuning items says nothing about new work.

prompt-optimise: split the golden set 60/20/20 (train, validation, test) with a fixed seed. Baseline: the task type's
current template on its cheapest local model plan. Few-shot baseline: the same prompt plus up to three worked examples
the baseline got right on the train split (text inputs only). GEPA (gepa 0.1.4, Agrawal et al. 2025) then evolves the
template's static prefix: a reflection model reads inputs, outputs and the scorer's feedback and proposes a better
prefix; candidates are kept on a per-item Pareto front over the validation split. Local model calls cost nothing; the
reflection model's calls are counted against evaluation.max_spend. A cloud reflection model sees the golden inputs, so
every item must be cloud_allowed.

knob-tune: one Optuna study (TPE sampler, seed 0) over at most four numeric knobs of one route, each a setting key or
a template field, on the tuning items; the best trial is compared with the current values on the held-out items.
"""
from __future__ import annotations

import os
import random
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import yaml

from .configdir import config_dir
from .evaluation import GoldenSet, default_runner, evaluate, load_golden, sign_test
from .settings import BY_KEY, Settings

TEMPLATE_KNOBS = {"max_output_tokens"}
# Settings a trial can change with an effect: the prompt builder and the executor read these per call. Planner-only
# settings are fixed when the plan is chosen, local_temperature does nothing on the k=1 plan the tuner uses, and
# verification thresholds only move the checks, never the output.
TUNABLE_SETTING_PREFIXES = ("execution.", "serving.", "intake.")
UNTUNABLE_SETTINGS = {"execution.local_temperature", "execution.engine_wait_s", "execution.ultracode_max_turns", "execution.ultracode_timeout_s"}


def split(items: list, seed: int = 0, fractions=(0.6, 0.2, 0.2)) -> tuple[list, list, list]:
    """Seeded shuffle, then train / validation / test. At least two items in validation and test."""
    if len(items) < 10:
        raise ValueError(f"{len(items)} golden items: prompt optimisation needs at least 10 (two each for validation and test)")
    xs = list(items)
    random.Random(seed).shuffle(xs)
    n_test = max(2, round(fractions[2] * len(xs)))
    n_val = max(2, round(fractions[1] * len(xs)))
    return xs[: len(xs) - n_val - n_test], xs[len(xs) - n_val - n_test: len(xs) - n_test], xs[len(xs) - n_test:]


def local_plan(root: Path, settings: Settings, gs: GoldenSet):
    """The cheapest plan on a local model (not a tool: a tool has no prompt)."""
    from .evaluation import candidate_plans
    from .planner import rank
    from .taskspec import Primary
    plans = [p for p in candidate_plans(root, settings, gs, include_cloud=False) if p.tier in ("L0", "L1", "L2") and p.k == 1]
    if not plans:
        raise ValueError(f"no local model plan for {gs.task_type} on this machine: nothing whose prompt could be optimised here")
    return rank(plans, Primary.MIN_COST)[0]


class Spend:
    """Money spent by the reflection model, checked by GEPA's stop condition after every iteration."""

    def __init__(self, cap: float):
        self.cap, self.total, self.calls = cap, 0.0, 0

    def __call__(self, gepa_state) -> bool:  # gepa StopperProtocol
        return self.total >= self.cap


def make_reflector(root: Path, settings: Settings, model_id: str, spend: Spend) -> Callable[[str], str]:
    """prompt -> text through the route the model row names: `claude -p`, `codex exec` or the gateway."""
    from . import claude_code
    from .executor import CODEX_RUN, _env, gateway_call
    from .models import load_registry, simulated_cost
    from .planner import LOCAL_TIERS
    row = load_registry(config_dir(root) / "models.yaml").get(model_id)
    if not row.routable():
        raise ValueError(f"reflection model {model_id} is {row.status}; switch it on or set evaluation.reflection_model")
    work = root / "runs" / "tuning" / "reflect"
    work.mkdir(parents=True, exist_ok=True)
    env = _env(root)

    def reflect(prompt) -> str:
        text = prompt if isinstance(prompt, str) else "\n\n".join(str(m.get("content", "")) for m in prompt)
        spend.calls += 1
        if row.provider in ("claude_code", "codex_cli"):
            on_host = not os.path.exists("/.dockerenv")
            run = CODEX_RUN if row.provider == "codex_cli" else (claude_code.run_in_container(root) if on_host and settings.get("execution.c2_via_container") else claude_code.run)
            res = run(text, cwd=work, model=row.base_model, max_turns=1)
            spend.total += float(res.total_cost_usd_reported or settings.get("cost.c2_call_estimate"))
            return res.text
        key = env.get("LFO_KEY_LOCAL_ONLY" if set(row.tiers) & set(LOCAL_TIERS) else "LFO_KEY_CLOUD_ALLOWED", "")
        r = gateway_call(os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000"), key, row.id, "", text, 4000, None)
        if row.pricing and row.pricing.input_per_m is not None:
            spend.total += simulated_cost(row, r["tokens_in"], r["tokens_out"])
        return r["text"]
    return reflect


class _Log:
    def __init__(self):
        self.lines: list[str] = []

    def log(self, message: str):
        self.lines.append(str(message))


def _item_text(root: Path, gs: GoldenSet, item) -> str:
    from .evaluation import _prepared_text
    if item.kind == "image":
        return f"(image {Path(item.path).name})"
    raw = item.text if item.text is not None else Path(item.path).read_text(encoding="utf-8", errors="replace")
    return _prepared_text(root, gs, raw)


def prompt_optimise(root: Path, settings: Settings, task_type: str, reflector_id: Optional[str] = None, max_metric_calls: Optional[int] = None,
                    approve: bool = False, runner: Optional[Callable] = None, reflect: Optional[Callable] = None, now: Optional[datetime] = None) -> dict:
    """GEPA over the template's static prefix on the local plan; judged on held-out items; writes a proposal to runs/proposals/ and returns it. Refuses a cloud reflection model for items that are not cloud_allowed and checks the reflection spend against the caps."""
    import gepa
    from gepa.core.adapter import EvaluationBatch
    from .models import load_registry
    from .planner import LOCAL_TIERS
    from .templates import load_templates, resolve

    gs = load_golden(root, task_type, settings)
    train, val, test = split(gs.items)
    reflector_id = reflector_id or settings.get("evaluation.reflection_model")
    row = load_registry(config_dir(root) / "models.yaml").get(reflector_id)
    if not set(row.tiers) & set(LOCAL_TIERS) and any(it.data_class != "cloud_allowed" for it in gs.items):
        # the reflection prompts carry the inputs, outputs and expected texts; local_only and cloud_after_approval items
        # may not reach a cloud model without the owner, so they need a local reflection model
        raise PermissionError(f"reflection model {reflector_id} is a cloud model and the golden set has items that are not cloud_allowed "
                              "(local_only or cloud_after_approval); choose a local reflection model or mark the items cloud_allowed")
    plan = local_plan(root, settings, gs)
    runner = runner or default_runner(root)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    tpl = resolve(load_templates(config_dir(root) / "templates.yaml"), gs.template_id, task_type)
    base_prefix = tpl.static_prefix
    from .evaluation import check_spend
    reflect_cap = settings.get("evaluation.max_spend")
    if row.provider not in ("vllm", "llama_cpp"):
        check_spend(root, settings, reflect_cap, approve, f"prompt-optimise {task_type} (reflection spend up to evaluation.max_spend)")
    spend = Spend(reflect_cap)
    reflect = reflect or make_reflector(root, settings, reflector_id, spend)
    run = lambda items, prefix, tag: evaluate(root, settings, gs, items, plan, f"gepa-{stamp}-{tag}", runner, prefix=prefix)

    # few-shot baseline from what the current prompt already gets right
    base_train = run(train, base_prefix, "base-train")
    demos = [(it, r) for it, r in zip(train, base_train) if r["score"] >= 1.0 and it.kind == "text"][:3]
    fewshot_prefix = base_prefix + ("\n\nWorked examples:\n" + "\n\n".join(f"Input:\n{_item_text(root, gs, it)[:1500]}\nOutput:\n{r['output'][:800]}" for it, r in demos) if demos else "")

    class PrefixAdapter:
        propose_new_texts = None  # GEPA's own reflective proposer

        def evaluate(self, batch, candidate, capture_traces=False):
            rows = run(batch, candidate["static_prefix"], "search")
            traces = [{"input": _item_text(root, gs, it)[:3000], "row": r} for it, r in zip(batch, rows)] if capture_traces else None
            return EvaluationBatch(outputs=[r["output"] for r in rows], scores=[r["score"] for r in rows], trajectories=traces)

        def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
            recs = [{"Inputs": t["input"], "Generated Outputs": t["row"]["output"][:2000], "Feedback": t["row"]["feedback"]} for t in (eval_batch.trajectories or [])]
            return {c: recs for c in components_to_update}

    log = _Log()
    result = gepa.optimize(seed_candidate={"static_prefix": base_prefix}, trainset=train, valset=val, adapter=PrefixAdapter(),
                           reflection_lm=reflect, max_metric_calls=max_metric_calls or settings.get("evaluation.gepa_max_metric_calls"),
                           stop_callbacks=[spend], logger=log, seed=0, display_progress_bar=False, raise_on_exception=False)
    best_prefix = result.best_candidate["static_prefix"]

    on_test = {name: run(test, prefix, f"test-{name}") for name, prefix in (("baseline", base_prefix), ("fewshot", fewshot_prefix), ("gepa", best_prefix))}
    means = {k: round(sum(r["score"] for r in v) / len(v), 4) for k, v in on_test.items()}
    diffs = [g["score"] - b["score"] for g, b in zip(on_test["gepa"], on_test["baseline"])]
    p = sign_test(diffs)
    better = means["gepa"] > means["baseline"]
    proposal = {
        "task_type": task_type, "base_template": gs.template_id, "proposed_template_id": f"{gs.template_id}_gepa{stamp[:8]}",
        "plan": plan.plan_id, "reflection_model": reflector_id, "reflection_calls": spend.calls, "reflection_spend": round(spend.total, 4),
        "split": {"train": len(train), "validation": len(val), "test": len(test)}, "candidates_explored": len(result.candidates),
        "validation_best": round(result.val_aggregate_scores[result.best_idx], 4), "test_means": means, "gepa_vs_baseline_p": round(p, 4),
        "recommendation": ("adopt after reading it: better on held-out items" + (" (significant)" if p < 0.05 else " (not significant at 0.05; more items would tell)"))
                          if better else "keep the current prompt: not better on held-out items",
        "static_prefix": best_prefix, "fewshot_examples": [it.id for it, _ in demos], "score": gs.score, "log_tail": log.lines[-20:],
    }
    out = root / "runs" / "proposals" / f"prompt-{task_type}-{stamp}.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(proposal, sort_keys=False, allow_unicode=True), encoding="utf-8")
    proposal["path"] = str(out)
    return proposal


def load_study(path: Path) -> dict:
    """Read and validate a study file: one to four knobs that can change the evaluated output, each with low below high."""
    spec = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    knobs = spec.get("knobs") or []
    if not 1 <= len(knobs) <= 4:
        raise ValueError(f"a study tunes one to four knobs (build plan section 9), not {len(knobs)}")
    for k in knobs:
        key = k["key"]
        if key.startswith("template."):
            if key.split(".", 1)[1] not in TEMPLATE_KNOBS:
                raise ValueError(f"template knob {key} is not tunable; allowed: {sorted(TEMPLATE_KNOBS)}")
        elif key not in BY_KEY or BY_KEY[key].type not in ("int", "float"):
            raise ValueError(f"knob {key} is not a numeric setting in the registry")
        elif not key.startswith(TUNABLE_SETTING_PREFIXES) or key in UNTUNABLE_SETTINGS:
            raise ValueError(f"knob {key} does not change the output of the fixed k=1 local plan the tuner evaluates; "
                             f"tunable: template.max_output_tokens and numeric settings under {', '.join(TUNABLE_SETTING_PREFIXES)} except {sorted(UNTUNABLE_SETTINGS)}")
        if not k["low"] < k["high"]:
            raise ValueError(f"knob {key}: low must be below high")
    spec.setdefault("trials", 20)
    spec.setdefault("holdout", 15)
    spec.setdefault("cost_weight", 0.0)
    spec.setdefault("repeats", 1)
    return spec


def _apply(settings_path: Path, tpl, values: dict) -> tuple[Settings, object]:
    env = dict(os.environ)
    upd = {}
    for key, v in values.items():
        if key.startswith("template."):
            upd[key.split(".", 1)[1]] = v
        else:
            env[BY_KEY[key].env_name()] = str(v)
    return Settings.load(settings_path, environ=env), (tpl.model_copy(update=upd) if upd else tpl)


def knob_tune(root: Path, settings_path: Path, study_path: Path, runner: Optional[Callable] = None, now: Optional[datetime] = None) -> dict:
    """One Optuna study over the study file's knobs on the tuning items, then the best values against the current ones on held-out items; writes a proposal and returns it."""
    import optuna
    from .templates import load_templates, resolve
    spec = load_study(study_path)
    base = Settings.load(settings_path)
    gs = load_golden(root, spec["task_type"], base)
    circular = [k["key"] for k in spec["knobs"] if k["key"].startswith("verification.")]
    if gs.score == "verifiers" and circular:
        raise ValueError(f"knobs {circular} set the checks that also produce the score: loosening a check would 'improve' the score. "
                         "Tune generation knobs, or score this golden set with cer or exact")
    xs = list(gs.items)
    random.Random(0).shuffle(xs)
    hold = xs[-spec["holdout"]:]
    tune = xs[: -spec["holdout"]]
    if len(tune) < 5:
        raise ValueError(f"{len(xs)} golden items leave {len(tune)} to tune on after holding out {spec['holdout']}; need at least 5")
    plan = local_plan(root, base, gs)
    runner = runner or default_runner(root)
    tpl = resolve(load_templates(config_dir(root) / "templates.yaml"), gs.template_id, gs.task_type)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")

    def measure(values: dict, items: list, tag: str) -> list[dict]:
        st, t2 = _apply(settings_path, tpl, values)
        rows = []
        for r in range(spec["repeats"]):
            rows += evaluate(root, st, gs, items, plan, f"knobs-{stamp}-{tag}-{r}", runner, template=t2)
        return rows

    def objective(trial):
        values = {}
        for k in spec["knobs"]:
            values[k["key"]] = (trial.suggest_int(k["key"], int(k["low"]), int(k["high"]), step=int(k.get("step", 1))) if k.get("type", "float") == "int"
                                else trial.suggest_float(k["key"], float(k["low"]), float(k["high"])))
        rows = measure(values, tune, f"t{trial.number}")
        return sum(r["score"] for r in rows) / len(rows) - spec["cost_weight"] * sum(r["cost"] for r in rows) / len(rows)

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=0))
    study.optimize(objective, n_trials=spec["trials"])
    current = {k["key"]: (getattr(tpl, k["key"].split(".", 1)[1]) if k["key"].startswith("template.") else base.get(k["key"])) for k in spec["knobs"]}
    best_rows, cur_rows = measure(study.best_params, hold, "best"), measure(current, hold, "current")
    diffs = [b["score"] - c["score"] for b, c in zip(best_rows, cur_rows)]
    mean = lambda rows: round(sum(r["score"] for r in rows) / len(rows), 4)
    p = sign_test(diffs)
    proposal = {"study": spec.get("name", Path(study_path).stem), "task_type": gs.task_type, "plan": plan.plan_id, "trials": spec["trials"],
                "tuning_items": len(tune), "held_out_items": len(hold), "current": current, "best": study.best_params,
                "tuning_objective_best": round(study.best_value, 4), "held_out_mean": {"current": mean(cur_rows), "best": mean(best_rows)},
                "p_value": round(p, 4),
                "recommendation": ("change them after reading this: better on held-out items" + (" (significant)" if p < 0.05 else " (not significant at 0.05)"))
                                  if mean(best_rows) > mean(cur_rows) else "keep the current values: not better on held-out items"}
    out = root / "runs" / "proposals" / f"knobs-{proposal['study']}-{stamp}.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(proposal, sort_keys=False), encoding="utf-8")
    proposal["path"] = str(out)
    return proposal
