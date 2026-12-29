"""CLI: `python -m orchestrator <command>` (through `./lfo`, which runs it in the control-plane container or on the host).

The commands are declared in `orchestrator/commands.py`, the command catalogue; `--help` prints the list generated from
it and `docs/COMMANDS.md` is generated from it too. A command added here without a catalogue entry fails
`tests/test_commands.py`, which walks this file's dispatch, so the list, the web page and the host runner cannot fall
behind the code.
"""

from __future__ import annotations

import json
import os
from typing import Optional
from datetime import datetime
import urllib.parse
import sys
from pathlib import Path

import yaml

from . import jobs as jobs_mod
from . import commands as commands_mod
from .capability_matrix import explain, load_matrix
from .hardware_profile import load_profile
from .models import load_registry, render_litellm_config
from . import gateway
from . import reminders as rem
from . import tools as tools_mod
from .settings import Settings, render_doc
from .taskspec import TaskSpec

ROOT = Path(__file__).resolve().parent.parent
MATRIX = ROOT / "config" / "capability-matrix.yaml"
MODELS = ROOT / "config" / "models.yaml"
SETTINGS = ROOT / "config" / "settings.yaml"
PROFILES = ROOT / "config" / "hardware-profiles"
TOOLS = ROOT / "config" / "tools.yaml"
TOOLS_LOCK = ROOT / "config" / "tools.lock.yaml"
REMINDERS = ROOT / "config" / "reminders.yaml"
REMINDERS_STATE = ROOT / "config" / "reminders.state.yaml"
EXAMPLES = ROOT / "config" / "examples"
USAGE = commands_mod.render_help()  # generated from the catalogue


def _profile_path() -> Path:
    return PROFILES / f"{os.environ.get('HARDWARE_PROFILE', 'dev-rtx2060')}.yaml"


def cmd_schema() -> int:
    print(json.dumps(TaskSpec.model_json_schema(), indent=2))
    return 0


def cmd_explain(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        task = TaskSpec.model_validate(yaml.safe_load(fh))
    settings = Settings.load(SETTINGS)
    print(explain(task, load_matrix(MATRIX), load_profile(_profile_path()), load_registry(MODELS),
                  allow_testing_models=settings.get("routing.allow_testing_models")).render())
    return 0


def cmd_settings(args: list[str]) -> int:
    if args[:1] == ["show"]:
        print(Settings.load(SETTINGS).render_show())
        return 0
    if args[:1] == ["doc"]:
        sys.stdout.write(render_doc())
        return 0
    if args[:1] == ["secrets"]:
        print(Settings.load(SETTINGS).render_secrets())
        return 0
    if args[:1] == ["set"] and len(args) == 3:
        value = Settings.set_in_file(SETTINGS, args[1], args[2])
        print(f"{args[1]} = {value!r} written to {SETTINGS.relative_to(ROOT)}")
        return 0
    print(USAGE)
    return 2


def cmd_models() -> int:
    reg = load_registry(MODELS)
    width = max(len(m.id) for m in reg.models)
    for m in reg.models:
        print(f"{m.id.ljust(width)}  {m.status:<8} tiers={','.join(m.tiers):<8} provider={m.provider:<18} allowed_for={','.join(m.allowed_for)}  {m.base_model}")
    return 0


def cmd_run(args: list[str]) -> int:
    from .executor import run_task
    approve = "--approve" in args
    paths = [a for a in args if not a.startswith("--")]
    if not paths:
        raise UsageError("run needs a TaskSpec file: run FILE [--approve]")
    path = paths[0]
    with open(path, encoding="utf-8") as fh:
        task = TaskSpec.model_validate(yaml.safe_load(fh))
    res = run_task(task, ROOT, Settings.load(SETTINGS), approve_cloud=approve)
    print(res.explain)
    for a in res.attempts:
        print(f"  attempt {a.plan.plan_id}: {'PASS' if a.passed else 'FAIL'} in {a.latency_s:.1f}s, samples {a.samples}, tokens in/out {a.tokens_in}/{a.tokens_out}, cost {a.cost:.5f}" + ("" if a.passed else "; " + "; ".join(f"{v.name}: {v.reason}" for v in a.verdicts if not v.passed)))
    print(f"  control arm: {res.control_arm} (table choice {res.table_choice}); trace -> {res.trace_written_to}; output -> {res.output_path}")
    print("RESULT: " + ("verified" if res.passed else "NOT verified"))
    return 0 if res.passed else 1


def gpu_utilisation_week() -> Optional[float]:
    """Average GPU utilisation over seven days from Prometheus (obs profile), or None when it is not reachable."""
    import urllib.request
    url = os.environ.get("LFO_PROMETHEUS_URL", "http://prometheus:9090" if os.path.exists("/.dockerenv") else "http://127.0.0.1:9090")
    try:
        q = urllib.parse.quote("avg_over_time(nvidia_smi_utilization_gpu_ratio[7d])")
        with urllib.request.urlopen(f"{url}/api/v1/query?query={q}", timeout=5) as r:
            res = json.loads(r.read().decode())["data"]["result"]
        return round(float(res[0]["value"][1]), 3) if res else None
    except Exception:  # noqa: BLE001 - the report says "not measured"
        return None


def cmd_context_eval(args: list[str]) -> int:
    """jobs run context-eval [TRANSCRIPTS_DIR]: detection grid, recall and seed sizes; report to runs/context/eval.json."""
    import hashlib
    import random
    from . import context_eval as E
    from .context_llm import _json_call, summariser
    st = Settings.load(SETTINGS)
    pos = [a for a in args if not a.startswith("--")]
    transcripts = Path(pos[0]) if pos else Path.home() / ".claude" / "projects"  # the personal profile, named explicitly (drive standards section 6)
    sessions = E.load_sessions(transcripts)
    if len(sessions) < 3:
        print(f"only {len(sessions)} usable sessions under {transcripts}; need at least 3"); return 2
    chains, texts = E.build_chains(sessions)
    print(f"{len(sessions)} sessions, {len(chains)} known boundaries, {len(texts)} turns to embed")
    cache = ROOT / "runs" / "context" / "eval-vectors.json"
    cached = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    missing = [(k, t) for k, t in texts if f"{k}|{hashlib.sha1(t.encode()).hexdigest()[:12]}" not in cached]
    if missing:
        for (k, t), v in zip(missing, E.embed_via_openwebui(ROOT, [t for _, t in missing])):
            cached[f"{k}|{hashlib.sha1(t.encode()).hexdigest()[:12]}"] = v
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(cached), encoding="utf-8")
    vecs = {k: cached[f"{k}|{hashlib.sha1(t.encode()).hexdigest()[:12]}"] for k, t in texts}
    grid = []
    for persist in (1, 2):
        for s_recent in (0.2, 0.25, 0.3, 0.35, 0.4, 0.5):
            for s_start in (0.1, 0.2, 0.3, 0.4):
                cfg = {"sim_start": s_start, "sim_recent": s_recent, "persist_turns": persist, "size_floor_tokens": 0}
                grid.append({"mode": "absolute", "sim_start": s_start, "sim_recent": s_recent, "persist_turns": persist, **E.detect(chains, vecs, cfg)})
            for z in (0.5, 1.0, 1.5, 2.0, 2.5):
                cfg = {"sim_start": 0.3, "sim_recent": s_recent, "persist_turns": persist, "size_floor_tokens": 0, "z": z}
                grid.append({"mode": "adaptive", "z": z, "sim_start": 0.3, "sim_recent": s_recent, "persist_turns": persist, **E.detect(chains, vecs, cfg)})
    ok = [g for g in grid if g["unwanted_per_20_turns"] <= 1.0]
    best = max(ok or grid, key=lambda g: (g["detection_rate"], -g["unwanted_per_20_turns"]))
    print("best without the local-model veto:", json.dumps(best))
    model = st.get("serving.local_model_l0")
    from .context_llm import boundary_check
    # the veto: the most sensitive settings, re-run with the local model judging each suggestion
    veto_rows = []
    for g in sorted(grid, key=lambda g: (-g["detection_rate"], g["unwanted_per_20_turns"]))[:3]:
        cfg = {k: g[k] for k in ("sim_start", "sim_recent", "persist_turns")} | {"size_floor_tokens": 0} | ({"z": g["z"]} if g.get("z") is not None else {})
        veto_rows.append({**{k: g.get(k) for k in ("mode", "z", "sim_start", "sim_recent", "persist_turns")},
                          **E.detect(chains, vecs, cfg, veto=lambda e, l: boundary_check(ROOT, model, e, l) in ("same", "subtopic"))})
        print("with the veto:", json.dumps(veto_rows[-1]))
    if "--detect-only" in args:
        (ROOT / "runs" / "context" / "eval-detect.json").write_text(json.dumps({"best": best, "grid": grid, "veto": veto_rows}, indent=1), encoding="utf-8")
        return 0
    ask = lambda handover, q: str(_json_call(ROOT, model, "You answer from the handover document only. Reply with exactly one JSON object {\"answer\": \"A\"} or {\"answer\": \"B\"}.",
                                            f"HANDOVER:\n{handover}\n\nQUESTION:\n{q}", 10).get("answer", ""))
    rec = E.recall(ROOT, sessions, summariser(ROOT, model), ask, random.Random(11))
    scored = [r for r in rec if "correct" in r]
    report = {"sessions": len(sessions), "best": best, "grid": grid, "veto": veto_rows, "recall": rec,
              "recall_5_of_5": sum(1 for r in scored if r["correct"] == 5), "recall_scored": len(scored),
              "seed_tokens_max": max((r["seed_tokens"] for r in scored), default=None)}
    out = ROOT / "runs" / "context" / "eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"recall: {report['recall_5_of_5']} of {len(scored)} handovers scored 5/5; " + ", ".join(f"{r['session'][:20]} {r['correct']}/5" for r in scored))
    print(f"largest seed: {report['seed_tokens_max']} tokens; report {out}")
    return 0


def cmd_audit(args: list[str]) -> int:
    """`audit JOB_ID [--status | --review | --rate ITEM pass|fail [note]]`, else the interactive rating loop."""
    from . import audit as au
    st = Settings.load(SETTINGS)
    job_id = args[0]
    items = au.load_items(ROOT, job_id)
    a = au.load_audit(ROOT, job_id, st.get("audit.target_pass_rate"), st.get("audit.confidence"), st.get("audit.max_items"))
    if "--supersede" in args:  # exclude this job's ratings from the statistics, with the reason recorded
        reason = " ".join(args[args.index("--supersede") + 1:]) or None
        if not reason:
            print("supersede needs a reason: audit JOB_ID --supersede <why these ratings are not evidence>"); return 2
        a["superseded"] = reason; au.save(ROOT, a)
        print(f"{job_id}: superseded ({reason}); run `jobs run stats-refresh` to rebuild the statistics"); return 0
    if "--review" in args:
        for it in au.review_list(items):
            print(f"{it['item_id']}: " + "; ".join(f"{v['name']} {'ok' if v['passed'] else 'FAIL ' + v['reason'][:60]}" for v in it.get("verdicts", [])))
        print(f"{len(au.review_list(items))} of {len(items)} items need a person (verifier-rejected)")
        return 0
    if "--rate" in args:
        i = args.index("--rate")
        print(json.dumps(au.rate(ROOT, a, args[i + 1], args[i + 2], " ".join(args[i + 3:])), indent=1)); return 0
    a["posterior"] = au.posterior(a); au.save(ROOT, a)
    if "--status" in args:
        print(json.dumps(a["posterior"], indent=1)); return 0
    if "--next" in args:  # print the next unrated items without rating (for a reviewer working from a file or a page)
        n = int(args[args.index("--next") + 1]) if len(args) > args.index("--next") + 1 else 1
        shown = set()
        for _ in range(n):
            item = au.next_item(a, items, exclude=shown)
            if item is None:
                break
            shown.add(item["item_id"]); print(au.show(item, ROOT, input_chars=int(os.environ.get("LFO_AUDIT_INPUT_CHARS", "600"))))
        return 0
    while a["posterior"]["verdict"] == "continue":
        item = au.next_item(a, items)
        if item is None:
            print("every verifier-accepted item is rated"); break
        print(au.show(item, ROOT))
        try:
            ans = input("[p]ass  [f]ail  [s]kip  [q]uit > ").strip().lower()
        except EOFError:
            ans = "q"
        if ans == "q":
            break
        if ans == "s":
            a["ratings"].append({"item": item["item_id"], "rating": "skip", "note": "", "at": ""}); au.save(ROOT, a); continue
        if ans in ("p", "f"):
            note = input("note (optional) > ").strip()
            a["posterior"] = au.rate(ROOT, a, item["item_id"], "pass" if ans == "p" else "fail", note)
            print(json.dumps(a["posterior"]))
    print("audit:", json.dumps(a["posterior"]))
    return 0


def cmd_prefect(cmd: str, rest: list[str]) -> int:
    from . import flows
    if cmd == "setup":
        if not os.path.exists("/.dockerenv") and "--host" not in rest:
            # Found 13 September 2026: a deployment made on the host records the host path of the code; the worker in the
            # container then finds that path on the read-only drive mount and every bulk job fails writing its status.
            print("refused: run setup inside the control plane, where the deployments must point:\n"
                  "  ./lfo setup      (the wrapper runs it in the control-plane container)\n"
                  "(add --host only for a worker that runs on this host)")
            return 2
        for line in flows.setup(ROOT, Settings.load(SETTINGS)):
            print(line)
        return 0
    if cmd == "submit" and rest:
        from prefect.deployments import run_deployment
        with open(rest[0], encoding="utf-8") as fh:
            task = TaskSpec.model_validate(yaml.safe_load(fh))
        fr = run_deployment(name="orchestrate/default", parameters={"taskspec": task.model_dump(mode="json")}, timeout=0)
        print(f"submitted {fr.id} (task {task.task_id}); follow with: status {fr.id}")
        return 0
    if cmd == "submit-bulk" and rest:
        from prefect.deployments import run_deployment
        from .bulk import load_job
        job = load_job(Path(rest[0]))
        params = {"job": job}
        if len(rest) > 1:
            params["max_items"] = int(rest[1])
        fr = run_deployment(name="bulk-orchestrate/default", parameters=params, timeout=0)
        print(f"submitted bulk {fr.id} (job {job['job_id']}, {len(job['items'])} items); follow with: bulk-status {job['job_id']}")
        return 0
    if cmd == "bulk-run" and rest:
        from .bulk import load_job, run_bulk, tool_for_job
        from .configdir import config_dir, snapshot_for_job
        from .executor import run_task
        job = load_job(Path(rest[0]))
        print(f"configuration snapshot for this job: {snapshot_for_job(ROOT, job['job_id'])}")  # edits to config/ no longer reach it
        st = Settings.load(config_dir(ROOT) / "settings.yaml")
        tool = tool_for_job(job, ROOT, st)
        print(f"bulk {job['job_id']}: {len(job['items'])} items" + (f"; batch tool {tool.id}" + (" (GPU-exclusive: the local engine is paused around it)" if tool.contract.gpu == "exclusive" else "") if tool else ""))
        from . import claude_code
        from contextlib import nullcontext
        on_host = not os.path.exists("/.dockerenv")
        cc = claude_code.run_in_container(ROOT) if on_host and st.get("execution.c2_via_container") else claude_code.run
        lease = nullcontext()
        if tool is not None and tool.contract is not None and tool.contract.gpu == "exclusive":
            # take the same Prefect GPU lease the container jobs take, so a pause can never land under a running job
            os.environ.setdefault("PREFECT_API_URL", "http://127.0.0.1:4200/api")
            from prefect.concurrency.sync import concurrency
            from .flows import limits_for_profile
            gpu_names = [n for n in limits_for_profile(ROOT, st) if n.startswith("gpu-")]
            print(f"waiting for the GPU lease ({', '.join(gpu_names)})")
            lease = concurrency(gpu_names, occupy=1, timeout_seconds=st.get("execution.engine_wait_s"))
        with lease:
            from .bulk import first_model_chooser
            grouping = {"model_of": first_model_chooser(job, ROOT, st)} if st.get("scheduler.group_by_model") and tool is None else {}
            res = run_bulk(job, ROOT, st, lambda t: run_task(t, ROOT, st, cc_run=cc), version=job.get("version", "v0"), max_items=int(rest[1]) if len(rest) > 1 else None, tool=tool, **grouping)
        print(json.dumps(res, indent=1))
        return 0
    if cmd == "api-tier":
        from . import apitier
        from .executor import _env
        sub = rest[0] if rest else "status"
        if sub == "status":
            print(json.dumps(apitier.status(ROOT, _env(ROOT)), indent=1)); return 0
        if sub in ("enable", "disable"):
            provider = flag(rest, "--provider", "anthropic")
            try:
                for line in apitier.switch(ROOT, _env(ROOT), sub == "enable", provider=provider):
                    print(line)
            except (RuntimeError, ValueError) as e:
                print(f"refused: {e}"); return 2
            return 0
        print("usage: api-tier status|enable|disable [--provider anthropic|openai]"); return 2
    if cmd == "batch" and rest:
        from . import batches
        from .bulk import load_job
        from .executor import _env
        st = Settings.load(SETTINGS)
        if rest[0] == "submit" and len(rest) >= 3:
            effort = flag(rest, "--effort")
            pos = [a for i, a in enumerate(rest) if a != "--effort" and (i == 0 or rest[i - 1] != "--effort")]
            print(json.dumps(batches.submit(ROOT, load_job(Path(pos[1])), pos[2], st, _env(ROOT), int(pos[3]) if len(pos) > 3 else None, effort=effort), indent=1)); return 0
        if rest[0] == "status" and len(rest) == 2:
            print(json.dumps(batches.status(ROOT, rest[1], _env(ROOT)), indent=1)); return 0
        if rest[0] == "collect" and len(rest) == 2:
            print(json.dumps(batches.collect(ROOT, rest[1], st, _env(ROOT)), indent=1)); return 0
        print("usage: batch submit JOB_FILE MODEL_ID [N] [--effort LEVEL] | batch status BATCH_ID | batch collect BATCH_ID"); return 2
    if cmd == "web":
        from waitress import serve as wsgi_serve
        from .web import create_app
        port = int(flag(rest, "--port", os.environ.get("LFO_WEB_PORT", "4101")))
        host = "0.0.0.0" if os.path.exists("/.dockerenv") else os.environ.get("BIND_ADDR", "127.0.0.1")
        print(f"web page on http://{host}:{port}")
        wsgi_serve(create_app(ROOT), host=host, port=port, threads=4)
        return 0
    if cmd == "webui-install":
        from .executor import _env
        from .webui import install
        print("installed or updated:", ", ".join(install(ROOT, _env(ROOT))) or "nothing")
        return 0
    if cmd == "spend":
        from .executor import _env
        from .stats_store import spend_so_far
        st = Settings.load(SETTINGS)
        d, m = spend_so_far(ROOT, _env(ROOT))
        cur = st.get("budget.currency")
        print(f"today {d:.2f} of {st.get('budget.per_day_gbp'):.2f} {cur}; this month {m:.2f} of {st.get('budget.per_month_gbp'):.2f} {cur}"
              + (" (simulated list prices: the subscription is not billed per token)" if st.get("budget.simulate_cloud_costs") else ""))
        return 0
    if cmd == "bulk-export" and rest:
        from .bulk import export_results
        if os.path.exists("/.dockerenv"):
            print("bulk-export writes into another project's folder, which the container can only read: run it on the host with LFO_ON_HOST=1"); return 2
        if len(rest) < 2:
            print("usage: bulk-export JOB_ID DEST_FOLDER [--ext .json] [--include-deferred]"); return 2
        ext = flag(rest, "--ext", ".txt")
        print(json.dumps(export_results(ROOT, rest[0], Path(rest[1]).resolve(), ext, "--include-deferred" in rest), indent=1))
        return 0
    if cmd == "bulk-status" and rest:
        p = ROOT / "runs" / "bulk" / rest[0] / "status.json"
        if not p.exists():
            print(f"no status yet for {rest[0]}"); return 0
        st = json.loads(p.read_text(encoding="utf-8"))
        ap = ROOT / "runs" / "bulk" / rest[0] / "audit.json"
        if ap.exists():
            st["audit"] = json.loads(ap.read_text(encoding="utf-8")).get("posterior")
        print(json.dumps(st, indent=1))
        return 0
    if cmd == "make-bulk-job" and rest:
        from .bulk import make_job
        def opt(name, default=None):
            return flag(rest, name, default)
        job = make_job(Path(rest[0]), opt("--job-id") or Path(rest[0]).name, opt("--task-type", "summary"), opt("--template", "quicktask_v0"),
                       opt("--data-class", "local_only"), limit=int(opt("--limit")) if opt("--limit") else None, tier=opt("--tier"), pattern=opt("--pattern", "*.txt"),
                       escalation_template=opt("--escalation-template"))
        out = Path(opt("--out") or (ROOT / "runs" / "bulk-jobs" / f"{job['job_id']}.yaml"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(yaml.safe_dump(job, sort_keys=False, allow_unicode=True), encoding="utf-8")
        print(f"wrote {out} ({len(job['items'])} items); start with: submit-bulk {out}")
        return 0
    if cmd == "audit" and rest:
        return cmd_audit(rest)
    if cmd == "mode":
        from datetime import datetime
        from .scheduler import current_mode
        st = Settings.load(SETTINGS)
        print(current_mode(datetime.now(), st.get("scheduler.day_start"), st.get("scheduler.day_end")), flows.limits_for_profile(ROOT, st))
        return 0
    if cmd == "status" and rest:
        import asyncio
        from prefect.client.orchestration import get_client

        async def _s():
            async with get_client() as c:
                fr = await c.read_flow_run(rest[0])
                return fr.state.name if fr.state else "unknown", (fr.state.message or "") if fr.state else ""

        name, msg = asyncio.run(_s())
        print(f"{name} {msg}".strip())
        return 0
    if cmd in ("approve", "reject") and rest:
        from prefect.flow_runs import resume_flow_run
        resume_flow_run(rest[0], run_input={"approved": cmd == "approve", "note": " ".join(rest[1:])})
        print(f"{cmd}d {rest[0]}")
        return 0
    print(USAGE)
    return 2


def cmd_jobs(args: list[str]) -> int:
    if args[:1] == ["list"]:
        for j in jobs_mod.JOBS:
            print(f"{j.name:<16} {j.milestone:<4} {'ready' if j.implemented else 'not implemented'}  {j.description}")
        return 0
    if args[:1] == ["run"] and len(args) >= 2:
        job = jobs_mod.get(args[1])
        if job.name == "explain" and len(args) == 3:
            return cmd_explain(args[2])
        if job.name == "stats-refresh":
            from .jobs_impl import stats_refresh
            st = stats_refresh(ROOT); print(f"{len(st)} cells written to runs/stats.json"); return 0
        if job.name == "verifier-calibrate":
            from .jobs_impl import verifier_calibrate
            tt = args[2] if len(args) > 2 else "config_file"
            for name, t in verifier_calibrate(ROOT, tt).items():
                print(f"{name:<16} sensitivity {t['sensitivity']:.2f}  false-accept {t['false_accept_rate']:.2f}  n_max@0.05 {t['n_max_at_0.05']}" + (f"  leaks: {', '.join(t['leaks'])}" if t["leaks"] else ""))
            return 0
        if job.name in ("weekly-report", "advise", "replay"):
            from . import insight
            from .jobs_impl import trace_rows
            from .stats_store import load_snapshot_with_tables
            st = Settings.load(SETTINGS)
            if job.name == "weekly-report":
                rep = insight.weekly_report(ROOT, trace_rows(ROOT), load_snapshot_with_tables(ROOT), gpu_util=gpu_utilisation_week())
                out = ROOT / "runs" / "reports" / f"{datetime.now().strftime('%G-W%V')}.md"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(insight.render_weekly(rep, st.get("budget.currency")), encoding="utf-8")
                print(out.read_text(encoding="utf-8")); print(f"written to {out}")
            elif job.name == "advise":
                sug = insight.advise(ROOT, trace_rows(ROOT), st)
                for s_ in sug:
                    print(f"- {s_['task_type']}: {s_['why']}; {s_['calls_per_day']} calls a day at {s_['model_cost_per_call']} each; candidates: " + (", ".join(x['name'] for x in s_['specialists']) or "a new script or small model"))
                print(f"{len(sug)} suggestions (nothing is built without you)")
                if sug:
                    state = rem.load_state(REMINDERS_STATE); rem.trigger(state, "tool-advice"); rem.write_state(REMINDERS_STATE, state)
            else:
                cand = Path(args[2]) if len(args) > 2 and not args[2].startswith("--") else SETTINGS
                print(json.dumps(insight.replay(ROOT, cand, [a for a in args[3:] if not a.startswith("--")] or None), indent=1))
            return 0
        if job.name in ("judge", "judge-agreement"):
            from . import judge
            from .executor import _env
            st = Settings.load(SETTINGS)
            if job.name == "judge":
                if len(args) < 3:
                    print("usage: jobs run judge JOB_ID [N] [MODEL_ID]"); return 2
                print(json.dumps(judge.judge_job(ROOT, args[2], int(args[3]) if len(args) > 3 else 25, args[4] if len(args) > 4 else st.get("audit.judge_model"), st, _env(ROOT)), indent=1))
            else:
                print(json.dumps(judge.agreement(ROOT, args[2:] or None), indent=1))
            return 0
        if job.name == "learn":
            from .jobs_impl import learn
            rep = learn(ROOT, Settings.load(SETTINGS).get("cost.c2_overhead_tokens"))
            print(f"{rep['rows']} rows; deployed: {json.dumps(rep['deployed'])}")
            for t, res in (rep.get("targets") or {}).items():
                for name, sc in res.items():
                    print(f"  {t:<18} {name:<28} " + (f"pinball {sc['pinball']:<10} coverage {sc['coverage']:<6} width {sc['width']}" if "pinball" in sc else sc.get("error", "")))
            return 0
        if job.name == "context-eval":
            return cmd_context_eval(args[2:])
        if job.name == "decompose-propose":
            from .jobs_impl import decompose_propose
            if len(args) < 4:
                print("usage: jobs run decompose-propose TASK_TYPE EXAMPLE_FILE [EXAMPLE_FILE]"); return 2
            print("proposal written to", decompose_propose(ROOT, args[2], [Path(a) for a in args[3:5]])); return 0
        if job.name in ("bake-off", "golden-refresh", "prompt-optimise", "knob-tune"):
            return cmd_evaluation(job.name, args[2:])
        if job.name == "ocr-eval":
            from .jobs_impl import ocr_eval
            if len(args) < 3:
                print("usage: jobs run ocr-eval JOB_ID"); return 2
            print(json.dumps(ocr_eval(ROOT, args[2]), indent=1)); return 0
        if job.name == "audit":
            return cmd_audit([args[2], "--status"]) if len(args) > 2 else (print("usage: jobs run audit JOB_ID") or 2)
        if job.name == "breaker-check":
            from .jobs_impl import breaker_check
            st = Settings.load(SETTINGS)
            print(breaker_check(ROOT, st.get("breaker.k"), st.get("breaker.h")))
            return 0
        if job.name == "canary":
            from .jobs_impl import canary
            reg = load_registry(MODELS); st = Settings.load(SETTINGS)
            models = [st.get("serving.local_model_l0")] + [a for a in args[2:] if not a.startswith("--")]
            for line in canary(ROOT, [m for m in models if m], record="--record" in args): print(line)
            return 0
        if not job.implemented:
            print(f"job {job.name} is not implemented until milestone {job.milestone}: {job.description}")
            return 3
        print(USAGE)
        return 2
    print(USAGE)
    return 2


def cmd_tools(args: list[str]) -> int:
    from datetime import date
    settings = Settings.load(SETTINGS)
    root = settings.get("tools.root")
    reg = tools_mod.load_tools(TOOLS)
    lock = tools_mod.load_lock(TOOLS_LOCK)
    if args[:1] == ["list"]:
        width = max(len(t.id) for t in reg.tools)
        for t in reg.tools:
            c = tools_mod.check(t, root, lock)
            flags = ("routable" if c["routable"] else "not routable") + ("; DRIFT" if c["drift"] else "") + ("; unpinned" if not c["pinned"] else "")
            print(f"{t.id.ljust(width)}  {t.status:<9} {c['lifecycle'] or '-':<10} {flags:<28} {c['path'] or '(missing)'}")
            for pr in c["problems"]:
                print(f"{''.ljust(width)}    - {pr}")
        return 0
    if args[:1] == ["pin"] and len(args) == 2:
        targets = reg.tools if args[1] == "--all" else [reg.get(args[1])]
        for t in targets:
            try:
                e = tools_mod.pin(t, root, lock, date.today())
                print(f"pinned {t.id}: {e['type']} {e['value'][:12]} ({e['lifecycle']})")
            except FileNotFoundError as exc:
                print(f"skip   {exc}")
        tools_mod.write_lock(TOOLS_LOCK, lock)
        return 0
    print(USAGE)
    return 2


def cmd_reminders(args: list[str]) -> int:
    from datetime import date
    reg = rem.load_reminders(REMINDERS)
    state = rem.load_state(REMINDERS_STATE)
    today = date.today()
    if args[:1] == ["list"]:
        items = reg.reminders if args[1:2] == ["--all"] else rem.due(reg, state, today)
        if not items:
            print("no reminders due")
        for r in items:
            print(f"- [{r.id}] {r.text}" + (f" (every {r.every_days} days)" if r.every_days else " (event-driven)"))
        return 0
    if args[:1] == ["done"] and len(args) == 2:
        reg.reminders and rem.mark_done(state, args[1], today); rem.write_state(REMINDERS_STATE, state); print(f"{args[1]} marked done {today}"); return 0
    if args[:1] == ["snooze"] and len(args) == 3:
        rem.snooze(state, args[1], int(args[2]), today); rem.write_state(REMINDERS_STATE, state); print(f"{args[1]} snoozed {args[2]} days"); return 0
    if args[:1] == ["trigger"] and len(args) == 2:
        rem.trigger(state, args[1]); rem.write_state(REMINDERS_STATE, state); print(f"{args[1]} triggered"); return 0
    print(USAGE)
    return 2


def cmd_gateway(args: list[str]) -> int:
    settings = Settings.load(SETTINGS)
    base = os.environ.get("LFO_GATEWAY_URL", "http://127.0.0.1:4000")
    env_path = ROOT / ".env"
    if args[:1] == ["keys"]:
        env = {}
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1); env[k] = v
        for line in gateway.ensure_keys(base, env["LITELLM_MASTER_KEY"], load_registry(MODELS), env_path):
            print(line)
        print("apply to the chat: docker compose --env-file .env -f docker/compose.yaml up -d open-webui")
        return 0
    if args[:1] == ["sync"]:
        env = {}
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1); env[k] = v.strip()
        for line in gateway.sync_keys(base, env["LITELLM_MASTER_KEY"], load_registry(MODELS), env):
            print(line)
        return 0
    if args[:1] == ["test"]:
        env = {}
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1); env[k] = v
        key = env.get("LFO_KEY_LOCAL_ONLY")
        if not key:
            print("LFO_KEY_LOCAL_ONLY missing; run `gateway keys` first"); return 1
        refused = gateway.gate_check(base, key, "cloud-model-that-must-be-refused")
        local = gateway.models_for("local_only", load_registry(MODELS))
        allowed = gateway.gate_check(base, key, local[0]) if local else None
        print(f"local_only key -> cloud model id: HTTP {refused} ({'refused, gate holds' if refused in (401, 403) else 'NOT refused'})")
        print(f"local_only key -> {local[0] if local else '(no local model)'}: HTTP {allowed} ({'allowed (backend may be down, which is a different error)' if gateway.gate_allowed(allowed) else 'NOT allowed: refused, or the gateway does not know the model (restart it after a config change)'})")
        reg = load_registry(MODELS)
        research = [m for m in gateway.research_models(reg) if reg.get(m).status == "testing"]
        research_ok = True
        if research:
            rkey = env.get("LFO_KEY_RESEARCH", "").strip()
            everyday = gateway.gate_check(base, key, research[0])
            print(f"local_only key -> research model {research[0]}: HTTP {everyday} ({'refused, gate holds' if everyday in (401, 403) else 'NOT refused'})")
            if not rkey:
                print("research key missing: run `gateway keys`"); research_ok = False
            else:
                with_key = gateway.gate_check(base, rkey, research[0])
                print(f"research key -> {research[0]}: HTTP {with_key} ({'allowed (Ollama runs only in GPU mode library; outside it the backend error is expected)' if gateway.gate_allowed(with_key) else 'NOT allowed: refused, or the gateway does not know the model (restart it after a config change)'})")
                research_ok = everyday in (401, 403) and gateway.gate_allowed(with_key)
        return 0 if refused in (401, 403) and gateway.gate_allowed(allowed) and research_ok else 1
    print(USAGE)
    return 2


def cmd_gpu_mode(args: list[str]) -> int:
    """GPU modes (orchestrator/gpu_mode.py). Switching needs the Docker CLI, so it runs on the host; `./lfo` sends it there."""
    from . import gpu_mode
    from .executor import _env
    from .hardware_profile import load_profile
    sub = args[0] if args else "status"
    env = _env(ROOT) if (ROOT / ".env").exists() else {}
    name = os.environ.get("HARDWARE_PROFILE") or env.get("HARDWARE_PROFILE") or "dev-rtx2060"
    profile = load_profile(ROOT / "config" / "hardware-profiles" / f"{name}.yaml")
    if sub == "status":
        st = gpu_mode.read_state(ROOT)
        modes = {m: gpu_mode.plan(profile, m) for m in gpu_mode.MODES if m == "normal" or m in profile.gpu_modes}
        print(json.dumps({**st, "profile": profile.name, "modes": modes}, indent=1))
        return 0
    if sub not in gpu_mode.MODES and sub != "refresh":
        print("usage: gpu-mode status|normal|library|training|refresh"); return 2
    if os.path.exists("/.dockerenv"):
        print("gpu-mode starts and stops engines with the Docker CLI, which the containers deliberately lack; run `./lfo gpu-mode ...` on the host")
        return 2
    try:
        if sub == "refresh":
            print(gpu_mode.refresh(ROOT, profile, Settings.load(SETTINGS).get("gpu_modes.library_idle_minutes")))
        else:
            for line in gpu_mode.switch(ROOT, profile, sub):
                print(line)
    except (RuntimeError, ValueError) as e:
        print(f"refused: {e}")
        return 1
    return 0


def cmd_selftest() -> int:
    failures: list[str] = []

    def check(name: str, fn) -> None:
        try:
            fn()
            print(f"ok    {name}")
        except Exception as exc:  # noqa: BLE001 - a self-test must report every failure by name
            failures.append(name)
            print(f"FAIL  {name}: {exc}")

    matrix = registry = settings = None
    profiles = {}

    def load_all():
        nonlocal matrix, registry, settings
        matrix = load_matrix(MATRIX)
        registry = load_registry(MODELS)
        settings = Settings.load(SETTINGS)
        for p in sorted(PROFILES.glob("*.yaml")):
            profiles[p.stem] = load_profile(p)
        if not profiles:
            raise RuntimeError("no hardware profiles found")

    check("capability matrix, model registry, settings and hardware profiles load", load_all)
    if matrix is None or registry is None or settings is None:
        return 1

    def l0_model_consistent():
        m = registry.get(settings.get("serving.local_model_l0"))
        if "L0" not in m.tiers or not m.routable():
            raise AssertionError(f"{m.id} is not an active L0 model")
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("VLLM_MODEL="):
                    val = line.split("=", 1)[1].strip()
                    if val != m.base_model:
                        raise AssertionError(f".env VLLM_MODEL={val} but settings serving.local_model_l0={m.id} has base_model {m.base_model}")

    check("serving.local_model_l0 names an active L0 model and matches .env VLLM_MODEL", l0_model_consistent)

    def explain_everywhere(task: TaskSpec) -> None:
        for prof in profiles.values():
            ex = explain(task, matrix, prof, registry)
            if task.data_class.value == "local_only" and any(t.startswith("C") for t in ex.chain):
                raise AssertionError(f"local_only task reached cloud tier on {prof.name}: {ex.chain}")
            for ids in ex.models.values():
                for i in ids:
                    if registry.get(i).status != "active":
                        raise AssertionError(f"non-active model {i} was routed")

    for p in sorted(EXAMPLES.glob("*.yaml")):
        def run(p=p):
            with open(p, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            if "items" in doc:  # a bulk job file: every item must be a valid task
                from .bulk import item_task, load_job
                job = load_job(p)
                for item in job["items"]:
                    explain_everywhere(item_task(job, item))
            else:
                explain_everywhere(TaskSpec.model_validate(doc))
        check(f"example {p.name} explains on every profile with only active models", run)

    def testing_never_automatic():
        from .models import ModelRegistry
        reg = ModelRegistry.model_validate({"version": 0, "models": [
            {"id": "t", "provider": "vllm", "base_model": "x", "tiers": ["L0"], "status": "testing", "allowed_for": ["tasks", "evaluation"]}]})
        task = TaskSpec(task_type="config_file", template_id="q", data_class="local_only", value_class="useful", objective={"primary": "min_cost"})
        auto = explain(task, matrix, profiles["dev-rtx2060"], reg)
        if auto.chain:
            raise AssertionError(f"testing model routed automatically: {auto.models}")
        deliberate = explain(task, matrix, profiles["dev-rtx2060"], reg, allow_testing_models=True)
        if deliberate.models.get("L0") != ["t"] or not any("deliberate" in r for r in deliberate.reasons):
            raise AssertionError("deliberate inclusion of a testing model did not work or was not logged")

    check("testing models are never routed automatically, only deliberately with a logged reason", testing_never_automatic)

    def secrets_indexed():
        env = ROOT / ".env"
        if not env.exists():
            return
        names = {line.split("=", 1)[0] for line in env.read_text(encoding="utf-8").splitlines() if "=" in line and not line.startswith("#")}
        from .settings import REGISTRY
        registered = {s.env_name() for s in REGISTRY if s.type == "secret"}
        suspicious = {n for n in names if any(w in n for w in ("KEY", "PASSWORD", "SECRET", "TOKEN"))}
        missing = suspicious - registered
        if missing:
            raise AssertionError(f".env has secret-looking variables not indexed in the settings registry: {sorted(missing)}")

    check("every secret-looking .env variable is indexed in the settings registry", secrets_indexed)

    def local_only_gate():
        task = TaskSpec(task_type="codebase_audit_system", template_id="audit", data_class="local_only", value_class="useful", objective={"primary": "max_accuracy"})
        for prof in profiles.values():
            ex = explain(task, matrix, prof, registry)
            if any(t in ("C1", "C2") for t in ex.chain):
                raise AssertionError(f"gate leaked on {prof.name}")

    check("data-class gate deletes cloud tiers for local_only", local_only_gate)

    def creativity_refused():
        task = TaskSpec(task_type="chat_turn", template_id="chat", data_class="cloud_allowed", value_class="useful", objective={"primary": "max_creativity"})
        try:
            task.check_supported()
        except NotImplementedError:
            return
        raise AssertionError("max_creativity was not refused")

    check("max_creativity is refused with an explicit error", creativity_refused)

    def override_gate():
        try:
            TaskSpec(task_type="chat_turn", template_id="chat", data_class="local_only", value_class="useful", objective={"primary": "min_cost"}, overrides={"tier": "opus"})
        except ValueError:
            return
        raise AssertionError("cloud override accepted on a local_only task")

    check("override tier stays within data class", override_gate)

    def settings_bounds():
        try:
            Settings.load(SETTINGS, environ={"LFO_BUDGET_PER_DAY_GBP": "-1"})
        except ValueError:
            return
        raise AssertionError("out-of-range env override accepted")

    check("settings reject an out-of-range value", settings_bounds)

    def tools_ok():
        reg = tools_mod.load_tools(TOOLS)
        lock = tools_mod.load_lock(TOOLS_LOCK)
        root = settings.get("tools.root")
        problems = []
        for t in reg.tools:
            c = tools_mod.check(t, root, lock)
            if t.status == "active" and c["path"] is None:
                # another machine without the owner's tool projects: the tool is simply unavailable and never planned
                # (found by the rookie test, 13 September 2026); a present tool that drifted is still a failure
                print(f"note  tool {t.id} is not installed under tools.root on this machine; the planner will not offer it")
            elif t.status == "active" and (c["drift"] or not c["pinned"]):
                problems.append(f"{t.id}: {'; '.join(c['problems'])}")
            elif c["problems"]:
                print(f"note  tool {t.id}: {'; '.join(c['problems'])}")
        if problems:
            raise AssertionError("active tools with problems: " + " | ".join(problems))

    check("tools registry loads; active tools are pinned without drift", tools_ok)

    def reminders_ok():
        from datetime import date
        reg = rem.load_reminders(REMINDERS)
        for r in rem.due(reg, rem.load_state(REMINDERS_STATE), date.today()):
            print(f"note  reminder due [{r.id}]: {r.text}")

    check("reminders registry loads (due ones printed above as notes)", reminders_ok)

    if failures:
        print(f"\nSELFTEST FAILED: {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print("\nSELFTEST PASSED")
    return 0


def cmd_stack(args: list[str]) -> int:
    """stack status | start SERVICE | stop SERVICE | start-profile PROFILE | stop-profile PROFILE: the Compose services
    (orchestrator/stack.py). Needs the Docker CLI, so it runs on the host."""
    from . import stack
    sub = args[0] if args else "status"
    if sub not in ("status", "start", "stop", "start-profile", "stop-profile") or (sub != "status" and len(args) != 2):
        print("usage: stack status | stack start SERVICE | stack stop SERVICE | stack start-profile PROFILE | stack stop-profile PROFILE"); return 2
    if os.path.exists("/.dockerenv"):
        print("stack uses the Docker CLI, which the containers deliberately lack; run `./lfo stack ...` on the host"); return 2
    try:
        if sub == "status":
            print(json.dumps(stack.status(ROOT), indent=1)); return 0
        action = {"start": stack.start, "stop": stack.stop, "start-profile": stack.start_profile, "stop-profile": stack.stop_profile}[sub]
        for line in action(ROOT, args[1]):
            print(line)
    except (RuntimeError, ValueError) as e:
        print(f"refused: {e}"); return 1
    return 0


class UsageError(Exception):
    """A command was called wrongly (a flag without its value, a missing file argument); main prints the message and exits 2
    instead of a stack trace."""


def flag(args: list[str], name: str, default=None):
    """The value after a flag, the default when the flag is absent, and a UsageError when the flag is last."""
    if name not in args:
        return default
    i = args.index(name)
    if i + 1 >= len(args) or args[i + 1].startswith("--"):
        raise UsageError(f"{name} needs a value")
    return args[i + 1]


def cmd_evaluation(name: str, args: list[str]) -> int:
    """bake-off TASK_TYPE [--include-cloud] [--approve] [--limit N]; golden-refresh TASK_TYPE [--approve];
    prompt-optimise TASK_TYPE [--reflector MODEL_ID] [--calls N] [--approve]; knob-tune STUDY_FILE."""
    from . import evaluation, tuning
    flags = {a for a in args if a.startswith("--")}
    val = lambda f: args[args.index(f) + 1] if f in args and args.index(f) + 1 < len(args) else None
    pos = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--limit", "--reflector", "--calls"))]
    if not pos:
        print(f"usage: jobs run {name} " + ("STUDY_FILE" if name == "knob-tune" else "TASK_TYPE")); return 2
    st = Settings.load(SETTINGS)
    try:
        if name == "bake-off":
            rep = evaluation.bake_off(ROOT, st, pos[0], include_cloud="--include-cloud" in flags, approve="--approve" in flags, limit=int(val("--limit")) if val("--limit") else None)
            for s_ in sorted(rep["summaries"], key=lambda s_: -s_["lower"]):
                print(f"{s_['plan_id']:<44} mean {s_['mean']:.3f}  lower {s_['lower']:.3f}  cost {s_['cost_mean']:.5f}  p50 {s_['latency_p50']}s  errors {s_['errors']}")
            for obj, w in rep["winners"].items():
                print(f"winner {obj:<13} {w['plan_id']}" + ("  (below the quality floor: not written to the plan table)" if w["below_floor"] else ""))
            print(f"{rep['items']} items, score {rep['score']}. {rep['note']}\nwritten to runs/bakeoff/{pos[0]}-{rep['stamp']}.json")
        elif name == "golden-refresh":
            print(json.dumps(evaluation.golden_refresh(ROOT, st, pos[0], approve="--approve" in flags), indent=1))
        elif name == "prompt-optimise":
            rep = tuning.prompt_optimise(ROOT, st, pos[0], reflector_id=val("--reflector"), max_metric_calls=int(val("--calls")) if val("--calls") else None, approve="--approve" in flags)
            print(json.dumps({k: v for k, v in rep.items() if k not in ("static_prefix", "log_tail")}, indent=1))
        else:
            rep = tuning.knob_tune(ROOT, SETTINGS, Path(pos[0]))
            print(json.dumps(rep, indent=1))
    except (FileNotFoundError, ValueError, PermissionError, KeyError) as e:
        print(f"refused: {e}"); return 2
    return 0


def cmd_release(args: list[str]) -> int:
    """release build [--version V] [--out DIR]: a sanitised, licensed copy under runs/release/. Never publishes."""
    import subprocess
    from datetime import date, datetime
    from . import release
    st = Settings.load(ROOT / "config" / "settings.yaml")
    version = flag(args, "--version", "")
    base = Path(st.get("release.out_dir"))
    base = base if base.is_absolute() else ROOT / base
    out = Path(flag(args, "--out")) if "--out" in args else base / (datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{version}" if version else ""))
    from .tools import expand_projects
    try:
        tpl = Path(expand_projects(st.get("release.licence_template"), st.get("tools.root")))
    except FileNotFoundError:
        tpl = Path(st.get("tools.root")) / "(licence template project not found)"  # release.build reports the missing template as a blocker
    tpl = tpl if tpl.is_absolute() else Path(st.get("tools.root")) / tpl
    author = st.get("release.licence.author_name") or subprocess.run(["git", "-C", str(ROOT), "config", "user.name"], capture_output=True, text=True).stdout.strip()
    values = {"PROJECT_NAME": st.get("release.licence.project_name"), "YEAR": st.get("release.licence.year") or str(date.today().year),
              "AUTHOR_NAME": author, "CONTACT": st.get("release.licence.contact")}
    try:
        res = release.build(ROOT, out, ROOT / "config" / "release.yaml", tpl, values, env_file=ROOT / ".env", version=version)
    except (FileExistsError, ValueError) as e:
        print(f"refused: {e}")
        return 2
    print(f"{'READY for review' if res.ready else 'NOT READY'}: {res.files} files, {len(res.findings)} findings, {len(res.blockers)} blockers")
    for b in res.blockers:
        print("  blocker:", b)
    print(f"report: {res.out_dir / 'report.md'}\nrepository: {res.repo} (one commit; pushing is refused by a hook)")
    return 0 if res.ready else 1


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in {"-h", "--help"}:
        print(USAGE)
        return 0
    cmd, rest = argv[1], argv[2:]
    if cmd == "schema":
        return cmd_schema()
    if cmd == "explain" and len(rest) == 1:
        return cmd_explain(rest[0])
    if cmd == "run" and rest:
        return cmd_run(rest)
    if cmd == "codex":
        from . import apitier
        sub = rest[0] if rest else "status"
        if sub == "status":
            from .models import load_registry as _load_registry  # an unaliased import here would shadow the module-level name in all of main()
            places = apitier.codex_login_places(ROOT)
            print(json.dumps({"login": {k: {"logged_in": v[0], "said": v[1]} for k, v in places.items()},
                              "models": {m.id: m.status for m in _load_registry(MODELS).models if m.provider == "codex_cli"}}, indent=1))
            return 0
        if sub in ("enable", "disable"):
            try:
                for line in apitier.codex_switch(ROOT, sub == "enable"):
                    print(line)
            except (RuntimeError, ValueError) as e:
                print(f"refused: {e}"); return 2
            return 0
        print("usage: codex status|enable|disable"); return 2
    if cmd in ("setup", "submit", "status", "approve", "reject", "submit-bulk", "bulk-run", "bulk-export", "spend", "webui-install", "web", "api-tier", "batch", "bulk-status", "mode", "make-bulk-job", "audit"):
        return cmd_prefect(cmd, rest)
    if cmd == "serve":
        from .api import serve
        port = int(flag(rest, "--port", os.environ.get("LFO_API_PORT", "4100")))
        serve("0.0.0.0" if os.path.exists("/.dockerenv") else "127.0.0.1", port)
        return 0
    if cmd == "breaker" and rest:
        from .breaker import read_state, write_state
        if rest[0] == "status":
            print(json.dumps(read_state(ROOT), indent=1)); return 0
        if rest[0] == "reset":
            reason = " ".join(rest[1:]) or None
            if not reason:
                print("reset needs a reason: breaker reset <why it is safe again>"); return 2
            print(json.dumps(write_state(ROOT, False, "manual reset: " + reason), indent=1)); return 0
    if cmd == "settings":
        return cmd_settings(rest)
    if cmd == "release" and rest[:1] == ["build"]:
        return cmd_release(rest[1:])
    if cmd == "models" and rest[:1] == ["list"]:
        return cmd_models()
    if cmd == "litellm-config":
        st = Settings.load(SETTINGS)
        sys.stdout.write(render_litellm_config(load_registry(MODELS), st.get("observability.litellm_langfuse_callbacks"), st.get("observability.litellm_prometheus_metrics")))
        return 0
    if cmd == "jobs":
        return cmd_jobs(rest)
    if cmd == "tools":
        return cmd_tools(rest)
    if cmd == "gateway":
        return cmd_gateway(rest)
    if cmd == "gpu-mode":
        return cmd_gpu_mode(rest)
    if cmd == "reminders":
        return cmd_reminders(rest)
    if cmd == "selftest":
        return cmd_selftest()
    if cmd == "commands" and rest[:1] == ["doc"]:
        sys.stdout.write(commands_mod.render_doc())
        return 0
    if cmd == "stack":
        return cmd_stack(rest)
    print(USAGE)
    return 2


def run_cli(argv: list[str]) -> int:
    """main() with a usage error turned into a message and exit code 2."""
    try:
        return main(argv)
    except UsageError as e:
        print(f"usage error: {e} (see python -m orchestrator --help)")
        return 2


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv))
