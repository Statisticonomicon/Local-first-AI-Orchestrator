"""Implemented jobs (M1): stats-refresh and canary."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import yaml

from .executor import gateway_call, _env
from .stats_store import aggregate, postgres_dsn, read_traces_jsonl, write_snapshot
from .templates import load_templates, resolve


def stats_refresh(root: Path) -> dict:
    rows = read_traces_jsonl(root / "runs" / "plan_trace.jsonl")
    env = _env(root)
    try:
        import psycopg

        dsn = postgres_dsn(env)
        with psycopg.connect(dsn, connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute("SELECT task_type, arm_taken, difficulty_bucket, act_cost, act_latency_s, act_output_tokens, verifier_outcome FROM plan_trace")
            rows += [dict(zip(("task_type", "arm_taken", "difficulty_bucket", "act_cost", "act_latency_s", "act_output_tokens", "verifier_outcome"), r)) for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        pass
    stats = aggregate(rows)
    from .stats_store import audit_cells
    stats.update(audit_cells(root))  # person-rated quality, read by the planner before verifier pass rates
    write_snapshot(root / "runs" / "stats.json", stats)
    return stats


def paused_by_gpu_mode(root: Path, model_ids: list[str]) -> dict[str, str]:
    """Model id -> why it cannot answer now, for models whose engine a GPU mode has stopped (orchestrator/gpu_mode.py).
    A mode pauses tiers; in library mode Ollama is the engine the mode started, so its models still answer."""
    from .gpu_mode import read_state
    from .models import load_registry
    st = read_state(root)
    if not st["paused_tiers"]:
        return {}
    reg = load_registry(root / "config" / "models.yaml")
    out = {}
    for m in model_ids:
        row = reg.get(m)
        tiers = [t for t in row.tiers if t in st["paused_tiers"]]
        if tiers and not (st["mode"] == "library" and row.engine == "ollama"):
            out[m] = f"tier {', '.join(tiers)} is paused by GPU mode {st['mode']} since {st['since'] or '?'} ({st['set_by'] or 'lfo gpu-mode'})"
    return out


def canary(root: Path, model_ids: list[str], record: bool = False, task_type: str = "config_file") -> list[str]:
    """Run the golden items for a task type against each model at temperature 0 and diff against stored references.

    A model whose engine a GPU mode has stopped is skipped with the reason, not called: on 14 September 2026 the 04:10
    canary failed with HTTP 500 because library mode had stopped vLLM, which says nothing about the model. When every
    model is skipped the last line says so and no report is written, so the job reports ok with "canary skipped"."""
    env = _env(root)
    key = env.get("LFO_KEY_LOCAL_ONLY", "")
    templates = load_templates(root / "config" / "templates.yaml")
    paused = paused_by_gpu_mode(root, model_ids)
    lines = [f"skipped {m}: {why}; it is checked again at the next canary" for m, why in paused.items()]
    model_ids = [m for m in model_ids if m not in paused]
    if not model_ids:
        mode = next(iter(paused.values())).split("GPU mode ", 1)[1].split(" ", 1)[0]
        return lines + [f"canary skipped: every model's tier is paused by GPU mode {mode} (./lfo gpu-mode normal returns the cards)"]
    report = []
    for f in sorted(p for p in (root / "config" / "golden" / task_type).glob("*.yaml") if not p.name.startswith("_")):  # _golden.yaml is the set's manifest, not an item
        if "input" not in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}):
            continue  # items that name an input_path belong to the bake-off, not the text canary
        item = yaml.safe_load(f.read_text(encoding="utf-8"))
        t = resolve(templates, "quicktask_v0", task_type)
        for m in model_ids:
            out = gateway_call(os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000"), key, m, t.static_prefix.strip() + "\n", item["input"], t.max_output_tokens or 400, 0.0)["text"]
            refs = item.get("reference") or {}
            if record or m not in refs:
                refs[m] = out
                item["reference"] = refs
                f.write_text(yaml.safe_dump(item, sort_keys=False, allow_unicode=True), encoding="utf-8")
                lines.append(f"recorded {item['id']} / {m}")
            else:
                same = refs[m] == out
                lines.append(f"{'ok  ' if same else 'DIFF'} {item['id']} / {m}")
                report.append({"item": item["id"], "model": m, "same": same})
    (root / "runs").mkdir(exist_ok=True)
    (root / "runs" / f"canary-{date.today()}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return lines


def verifier_calibrate(root: Path, task_type: str) -> dict:
    """Run every verifier the task type's template names over the labelled outputs; write 2x2 tables."""
    from .cascade import Verifier2x2
    from .verifiers import normalise, run_verifiers

    items = yaml.safe_load((root / "config" / "labelled" / f"{task_type}.yaml").read_text(encoding="utf-8"))["items"]
    templates = load_templates(root / "config" / "templates.yaml")
    tid = next(t for t in templates if not t.endswith("::per") and task_type in templates[t].task_types)
    names = resolve(templates, tid, task_type).verifiers
    # The executor strips fences (normalise) and then runs every verifier except no_fences; the tables measure exactly
    # that, plus "__combined__": the conjunction the executor actually decides on, which is what caps the sample count.
    tables = {}
    effective = [n for n in names if n != "no_fences"]
    for name in effective + ["__combined__"]:
        t = Verifier2x2()
        for it in items:
            use = effective if name == "__combined__" else [name]
            passed = all(v.passed for v in run_verifiers(use, normalise(it["output"])))
            if it["correct"]:
                t.pass_given_correct += passed; t.reject_given_correct += not passed
            else:
                t.pass_given_wrong += passed; t.reject_given_wrong += not passed
        tables[name] = {"pass_given_correct": t.pass_given_correct, "reject_given_correct": t.reject_given_correct,
                        "pass_given_wrong": t.pass_given_wrong, "reject_given_wrong": t.reject_given_wrong,
                        "sensitivity": round(t.sensitivity, 4), "false_accept_rate": round(t.false_accept_rate, 4), "n_max_at_0.05": t.n_max(0.05),
                        "leaks": [it["id"] for it in items if not it["correct"] and all(v.passed for v in run_verifiers(effective if name == "__combined__" else [name], normalise(it["output"])))]}
    p = root / "runs" / "verifier-tables.json"
    existing = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    existing[task_type] = tables
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(existing, indent=1), encoding="utf-8")
    return tables


def breaker_check(root: Path, k: float, h: float) -> dict:
    """Recompute the breaker from the control arm's audit outcomes (plan_trace rows with control_arm true)."""
    from .breaker import check
    from .stats_store import read_traces_jsonl

    rows = [r for r in read_traces_jsonl(root / "runs" / "plan_trace.jsonl") if r.get("control_arm")]
    env = _env(root)
    try:
        import os, psycopg

        dsn = postgres_dsn(env)
        with psycopg.connect(dsn, connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute("SELECT verifier_outcome, recorded_at FROM plan_trace WHERE control_arm ORDER BY recorded_at")
            rows += [{"verifier_outcome": r[0], "recorded_at": str(r[1])} for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        pass
    rows.sort(key=lambda r: str(r.get("recorded_at", "")))
    outcomes = [0 if r.get("verifier_outcome") == "pass" else 1 for r in rows if r.get("verifier_outcome") in ("pass", "fail")]
    return check(root, outcomes, k, h)


def levenshtein(a: str, b: str) -> int:
    """Edit distance (insert, delete, substitute) between two strings; O(len(a) * len(b)), fine for text lines."""
    if a == b:
        return 0
    if not a or not b:
        return len(a) + len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _ocr_norm(text: str) -> str:
    """Whitespace collapsed, and no space next to punctuation on either side. The IAM ground truth is tokenised
    ("( B B C , 10.15 ) ."), so without this a perfect reading "(BBC, 10.15)." scored a 32 % error on 12 September 2026.
    Applied to truth and hypothesis alike; word splits between letters ("Mc Namara") still count."""
    import re as _re
    t = _re.sub(r"\s+", " ", text.replace("\u2019", "'").strip())
    t = _re.sub(r"\s*([^\w\s])\s*", r"\1", t)
    return _re.sub(r"(?<=\b[A-Z]) (?=[A-Z]\b)", "", t)  # spelled-out capitals "B B C" -> "BBC"


def ocr_eval(root: Path, job_id: str) -> dict:
    """CER per item of a finished OCR bulk job (ground truth = the .txt beside each image), aggregated per tier taken.
    An evaluation against known answers, not a runtime verifier: it says how good the tiers really were."""
    d = root / "runs" / "bulk" / job_id / "items"
    if not d.is_dir():
        raise FileNotFoundError(f"no bulk job {job_id!r}")
    rows, missing = [], 0
    for p in sorted(d.glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        gt_path = Path(rec.get("input", "")).with_suffix(".txt")
        out = rec.get("output", "")
        hyp_path = root / out[out.index("runs/"):] if "runs/" in out else Path(out)
        if not gt_path.is_file() or not hyp_path.is_file():
            missing += 1; continue
        gt, hyp = _ocr_norm(gt_path.read_text(encoding="utf-8")), _ocr_norm(hyp_path.read_text(encoding="utf-8"))
        cer = levenshtein(gt, hyp) / max(1, len(gt))
        rows.append({"item": p.stem, "tier": rec.get("tier"), "passed": rec.get("passed"), "cer": round(cer, 4), "chars": len(gt)})
    by_tier: dict = {}
    for r in rows:
        t = by_tier.setdefault(r["tier"], {"n": 0, "cer_sum": 0.0, "verifier_pass": 0})
        t["n"] += 1; t["cer_sum"] += r["cer"]; t["verifier_pass"] += bool(r["passed"])
    summary = {"job_id": job_id, "items": len(rows), "missing_ground_truth_or_output": missing,
               "mean_cer": round(sum(r["cer"] for r in rows) / len(rows), 4) if rows else None,
               "per_tier": {k: {"n": v["n"], "mean_cer": round(v["cer_sum"] / v["n"], 4), "verifier_pass": v["verifier_pass"]} for k, v in by_tier.items()},
               "verifier_vs_truth": {"accepted_but_cer_over_0.2": sum(1 for r in rows if r["passed"] and r["cer"] > 0.2),
                                     "rejected_but_cer_under_0.1": sum(1 for r in rows if not r["passed"] and r["cer"] < 0.1)}}
    (root / "runs" / "bulk" / job_id / "ocr-eval.json").write_text(json.dumps({"summary": summary, "items": rows}, indent=1), encoding="utf-8")
    return summary


def decompose_propose(root: Path, task_type: str, examples: list[Path], cc_run=None, settings=None) -> Path:
    """Design time, not run time: one frontier call drafts a decomposition (config/decompositions.yaml shape) from the
    task type's row, its template, the registered tools and two example inputs. The draft goes to runs/proposals for a
    person to review and copy; nothing is applied automatically."""
    from . import claude_code
    from .capability_matrix import load_matrix
    from .tools import load_tools

    from .models import load_registry
    from .settings import Settings

    cc_run = cc_run or claude_code.run
    row = load_matrix(root / "config" / "capability-matrix.yaml").task_types.get(task_type)
    if row is None:
        raise ValueError(f"unknown task type {task_type}")
    settings = settings or Settings.load(root / "config" / "settings.yaml")
    model_id = settings.get("evaluation.decompose_model")
    try:
        model = load_registry(root / "config" / "models.yaml").get(model_id)
    except KeyError as e:
        raise ValueError(f"evaluation.decompose_model: {e}") from None
    if model.provider != "claude_code":  # the draft is one `claude -p` call; named explicitly so the CLI's default model never decides it
        raise ValueError(f"evaluation.decompose_model is {model_id} ({model.provider}); it must be a claude_code model, such as claude-code-opus")
    templates = yaml.safe_load((root / "config" / "templates.yaml").read_text(encoding="utf-8"))["templates"]
    tpl = {k: v for k, v in templates.items() if task_type in v.get("task_types", [])}
    tools = [f"{t.id}: {t.note}" for t in load_tools(root / "config" / "tools.yaml").tools if t.status == "active"]
    heads = [f"--- example {p.name} ---\n" + p.read_text(encoding="utf-8", errors="replace")[:2500] for p in examples]
    shape = (root / "config" / "decompositions.yaml").read_text(encoding="utf-8")
    prompt = (f"You design how ONE task of type `{task_type}` is split into parts that run on different tiers of a local-first system.\n"
              f"Tiers: L-1 deterministic code in-process (free), L0 a 1.5B-parameter local model with a 4096-token window (cheap, weak), C2 a frontier model (dear: about 0.76 per call).\n"
              f"Goal: the fewest frontier tokens for a correct result. Prefer deterministic code for anything structural, the local model for anything a check can verify, the cloud only through escalation.\n"
              f"Task type row: {row.model_dump()}\nTemplates for it: {tpl}\nRegistered tools: {tools}\n\n"
              f"Existing file, whose YAML shape you must follow exactly (kinds code|model; code ops select_section|passthrough; a model step last):\n{shape}\n\n"
              f"Example inputs:\n" + "\n".join(heads) + "\n\nReply with ONLY a YAML document with one key `decompositions` holding one entry `{task_type}`, and a `description` that says why each part is where it is.")
    res = cc_run(prompt, cwd=root / "runs", model=model.base_model, max_turns=1)
    out_dir = root / "runs" / "proposals"
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"decomposition-{task_type}.yaml"
    text = res.text.strip()
    if text.startswith("```"):
        text = "\n".join(ln for ln in text.splitlines() if not ln.startswith("```"))
    p.write_text(f"# Proposed by the frontier model on request; cost {res.cost_usd}. Review, then copy into config/decompositions.yaml.\n" + text + "\n", encoding="utf-8")
    return p


def trace_rows(root: Path) -> list[dict]:
    """Every plan_trace row: Postgres when reachable, plus the JSONL fallback."""
    from .stats_store import read_traces_jsonl
    rows = read_traces_jsonl(root / "runs" / "plan_trace.jsonl")
    env = _env(root)
    try:
        import psycopg
        from psycopg.rows import dict_row
        dsn = postgres_dsn(env)
        with psycopg.connect(dsn, connect_timeout=3, row_factory=dict_row) as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM plan_trace")
            rows += [{k: (float(v) if hasattr(v, "is_finite") else v) for k, v in r.items()} for r in cur.fetchall()]
    except Exception:  # noqa: BLE001 - no database: the JSONL rows alone
        pass
    return rows


def learn(root: Path, c2_overhead: int) -> dict:
    from .learn import benchmark
    return benchmark(trace_rows(root), root / "runs" / "learn", c2_overhead=c2_overhead)
