"""The small web page (M5, definition section 17): server-rendered pages built from the registries, no JavaScript build
step, a login (the tailnet is not authentication), bound to BIND_ADDR. Pages: home (spend, breaker, mode, reminders, jobs,
review queue), settings (controls from each setting's hint), models, tools, approvals, jobs with the audit rating
screen, the task view with EXPLAIN and the corrections form, topics. Styled with the skins project when it is on the drive.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import time
from datetime import date, datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Optional

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_from_directory, session, url_for

ROOT = Path(os.environ.get("LFO_ROOT", Path(__file__).resolve().parent.parent.parent))


def _env(root: Path) -> dict:
    from ..executor import _env as env_of
    return env_of(root)


def create_app(root: Optional[Path] = None, env: Optional[dict] = None) -> Flask:
    root = Path(root or ROOT)
    env = env if env is not None else {**_env(root), **{k: v for k, v in os.environ.items() if k.startswith("LFO_WEB_")}}
    user, password, secret = env.get("LFO_WEB_USER", ""), env.get("LFO_WEB_PASSWORD", ""), env.get("LFO_WEB_SECRET", "")
    if not (user and password and secret):
        raise RuntimeError("LFO_WEB_USER, LFO_WEB_PASSWORD and LFO_WEB_SECRET must be set in .env (install.sh generates them)")
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secret, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict", MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    settings_path = root / "config" / "settings.yaml"

    def load_settings():
        from ..settings import Settings
        return Settings.load(settings_path)

    # The skins project carries a stage (and mode) prefix like any tool folder, so it is
    # found the same way. A path that never exists keeps the is_dir() fallbacks below unchanged when it is absent.
    from ..tools import find_project
    skins_project, _ = find_project(load_settings().get("tools.root"), "skins")
    skins_dir = skins_project / "skins" if skins_project else Path("/nonexistent/skins")

    # ---- auth and CSRF ----------------------------------------------------------------------------------------------
    def login_required(fn):
        @wraps(fn)
        def wrapper(*a, **k):
            api = request.path.startswith("/api/")
            if not session.get("user"):
                return (jsonify(error="signed out: reload the page and log in"), 401) if api else redirect(url_for("login", next=request.path))
            token = request.headers.get("X-CSRF") or request.form.get("csrf", "")
            if request.method == "POST" and not hmac.compare_digest(token, session.get("csrf", "")):
                if api:
                    return jsonify(error="form expired or forged; reload the page"), 400
                abort(400, "form expired or forged; reload the page")
            return fn(*a, **k)
        return wrapper

    @app.context_processor
    def common():
        return {"csrf": session.get("csrf", ""), "has_skins": skins_dir.is_dir(), "now": datetime.now().strftime("%Y-%m-%d %H:%M")}

    @app.template_filter("when")
    def when(iso):
        """An ISO timestamp as local date and minute for people; anything unparseable is shown as it is."""
        try:
            return datetime.fromisoformat(str(iso)).astimezone().strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return iso

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            ok = hmac.compare_digest(request.form.get("user", ""), user) & hmac.compare_digest(request.form.get("password", ""), password)
            if ok:
                session.clear()
                session["user"], session["csrf"] = user, secrets.token_hex(16)
                nxt = request.args.get("next", "/")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")
            time.sleep(1)  # slows guessing; the page is also bound to loopback or the tailnet
            flash("wrong user or password", "err")
        return render_template("login.html")

    @app.post("/logout")
    @login_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/skins/<path:name>")
    def skins(name):
        if not skins_dir.is_dir():
            abort(404)
        return send_from_directory(skins_dir, name)

    # ---- home ---------------------------------------------------------------------------------------------------------
    @app.route("/")
    @login_required
    def home():
        from .. import reminders as rem
        from ..breaker import read_state
        from ..scheduler import current_mode
        from ..stats_store import spend_so_far
        st = load_settings()
        today_spend, month_spend = spend_so_far(root, _env(root))
        reg = rem.load_reminders(root / "config" / "reminders.yaml")
        due = rem.due(reg, rem.load_state(root / "config" / "reminders.state.yaml"), date.today())
        jobs = bulk_jobs(root)
        review = sum(j["deferred"] for j in jobs)
        return render_template("home.html", spend={"today": today_spend, "month": month_spend, "day_cap": st.get("budget.per_day_gbp"), "month_cap": st.get("budget.per_month_gbp"),
                               "currency": st.get("budget.currency"), "simulated": st.get("budget.simulate_cloud_costs")}, breaker=read_state(root),
                               mode=current_mode(datetime.now(), st.get("scheduler.day_start"), st.get("scheduler.day_end")), due=due, jobs=jobs[:12], review=review)

    @app.post("/reminders/<rid>/<action>")
    @login_required
    def reminder_action(rid, action):
        from .. import reminders as rem
        state_path = root / "config" / "reminders.state.yaml"
        state = rem.load_state(state_path)
        if action == "done":
            rem.mark_done(state, rid, date.today())
        elif action == "snooze":
            rem.snooze(state, rid, 7, date.today())
        else:
            abort(400)
        rem.write_state(state_path, state)
        return redirect(url_for("home"))

    # ---- settings -------------------------------------------------------------------------------------------------------
    @app.route("/settings")
    @login_required
    def settings_page():
        from ..models import load_registry
        from .controls import setting_controls
        st = load_settings()
        model_ids = [m.id for m in load_registry(root / "config" / "models.yaml").models]
        groups: dict = {}
        for c in setting_controls(st, {**_env(root), **os.environ}, model_ids):
            groups.setdefault(c["component"], []).append(c)
        return render_template("settings.html", groups=groups)

    def _wants_json() -> bool:
        return "application/json" in request.headers.get("Accept", "")

    @app.post("/settings/<key>")
    @login_required
    def settings_set(key):
        from ..settings import BY_KEY, Settings
        spec = BY_KEY.get(key) or abort(404)
        raw = request.form.get("value", "")
        if spec.type == "bool":
            raw = "true" if request.form.get("value") in ("on", "true", "1") else "false"
        try:
            value = Settings.set_in_file(settings_path, key, raw)
            msg = f"{key} = {value}" + (" (takes effect after the services that read it are started again)" if spec.restart_required else "")
            if _wants_json():
                return jsonify(ok=True, value=value, message=msg, changed=value != spec.validate(spec.default))
            flash(msg, "ok")
        except (ValueError, KeyError) as exc:
            if _wants_json():
                return jsonify(ok=False, error=f"{key}: {exc}"), 400
            flash(f"{key}: {exc}", "err")
        return redirect(url_for("settings_page") + f"#{key}")

    @app.post("/settings/<key>/reset")
    @login_required
    def settings_reset(key):
        from ..settings import BY_KEY, Settings
        spec = BY_KEY.get(key) or abort(404)
        try:
            removed = Settings.unset_in_file(settings_path, key)
            msg = f"{key} back to its default {spec.default!r}" if removed else f"{key} was already at its default"
            if _wants_json():
                return jsonify(ok=True, value=spec.validate(spec.default), message=msg, changed=False)
            flash(msg, "ok")
        except (ValueError, KeyError) as exc:
            if _wants_json():
                return jsonify(ok=False, error=f"{key}: {exc}"), 400
            flash(f"{key}: {exc}", "err")
        return redirect(url_for("settings_page") + f"#{key}")

    # ---- status, commands and the actions they start (host runner) ----------------------------------------------------
    def tools_root() -> Path:
        return Path(load_settings().get("tools.root"))

    @app.route("/status")
    @login_required
    def status_page():
        from .. import hostrun
        from .controls import lamps
        return render_template("status.html", lamps=lamps(root, {**_env(root), **os.environ}, hostrun.list_jobs(root), probe=app.config.get("LFO_PROBE")),
                               runner_seen=hostrun.runner_seen(root))

    @app.route("/api/state")
    @login_required
    def api_state():
        from .. import hostrun
        from .controls import lamps
        return jsonify(lamps=lamps(root, {**_env(root), **os.environ}, hostrun.list_jobs(root), probe=app.config.get("LFO_PROBE")), runner_seen=hostrun.runner_seen(root))

    @app.route("/commands")
    @login_required
    def commands_page():
        from ..commands import GROUPS
        from .controls import command_forms
        forms = command_forms(root)
        return render_template("commands.html", groups=[(g, [f for f in forms if f["group"] == g]) for g in GROUPS], focus=request.args.get("c", ""))

    @app.post("/api/run/<command_id>")
    @login_required
    def api_run(command_id):
        from .. import hostrun
        from ..commands import Refused
        body = request.get_json(silent=True) or {}
        try:
            job = hostrun.request(root, command_id, body.get("values") or {}, tools_root(), confirm=body.get("confirm"), requested_by=session.get("user", "web"))
        except Refused as e:
            return jsonify(error=str(e)), 400
        return jsonify(job=job)

    @app.route("/api/actions")
    @login_required
    def api_actions():
        from .. import hostrun
        jobs = hostrun.list_jobs(root, limit=int(request.args.get("limit", "30")))
        return jsonify(jobs=jobs, latest=jobs[0] if jobs else None, runner_seen=hostrun.runner_seen(root))

    @app.route("/api/actions/<job_id>")
    @login_required
    def api_action(job_id):
        from .. import hostrun
        try:
            return jsonify(job=hostrun.get(root, job_id))
        except KeyError:
            return jsonify(error="no such action"), 404

    @app.route("/api/actions/<job_id>/log")
    @login_required
    def api_action_log(job_id):
        from .. import hostrun
        try:  # the job's state comes with its log, so a panel asks once a second rather than twice
            return jsonify({**hostrun.read_log(root, job_id, int(request.args.get("offset", "0") or 0)), "job": hostrun.get(root, job_id)})
        except (KeyError, ValueError):
            return jsonify(error="no such action"), 404

    @app.post("/api/actions/<job_id>/stop")
    @login_required
    def api_action_stop(job_id):
        from .. import hostrun
        from ..commands import Refused
        try:
            hostrun.request_stop(root, job_id, requested_by=session.get("user", "web"))
        except KeyError:
            return jsonify(error="no such action"), 404
        except Refused as e:
            return jsonify(error=str(e)), 400
        return jsonify(ok=True)

    @app.route("/api/spend")
    @login_required
    def api_spend():
        from ..stats_store import spend_so_far
        st = load_settings()
        try:
            today, month = spend_so_far(root, _env(root))
        except Exception as exc:  # noqa: BLE001 - the confirmation says the figures are unavailable rather than failing
            return jsonify(error=f"spend unavailable: {str(exc)[:160]}")
        return jsonify(today=today, month=month, day_cap=st.get("budget.per_day_gbp"), month_cap=st.get("budget.per_month_gbp"),
                       currency=st.get("budget.currency"), simulated=st.get("budget.simulate_cloud_costs"))

    @app.route("/actions")
    @login_required
    def actions_page():
        from .. import hostrun
        return render_template("actions.html", jobs=hostrun.list_jobs(root, limit=100), runner_seen=hostrun.runner_seen(root))

    @app.route("/actions/<job_id>")
    @login_required
    def action_page(job_id):
        from .. import hostrun
        try:
            job = hostrun.get(root, job_id)
        except KeyError:
            abort(404)
        return render_template("action.html", job=job)

    # ---- models and tools ---------------------------------------------------------------------------------------------
    @app.route("/models")
    @login_required
    def models_page():
        from ..models import load_registry
        from ..gpu_mode import read_state
        try:
            gpu = read_state(root)
        except RuntimeError as e:
            gpu = {"mode": "unreadable", "error": str(e)}
        return render_template("models.html", models=load_registry(root / "config" / "models.yaml").models, gpu=gpu)

    @app.route("/tools")
    @login_required
    def tools_page():
        from ..tools import check, load_lock, load_tools
        lock_path = root / "config" / "tools.lock.yaml"
        lock = load_lock(lock_path) if lock_path.exists() else {}
        reg = load_tools(root / "config" / "tools.yaml")
        rows = [{"tool": t, "check": check(t, load_settings().get("tools.root"), lock)} for t in reg.tools]
        from ..insight import advise
        from ..jobs_impl import trace_rows
        try:
            suggestions = advise(root, trace_rows(root), load_settings())
        except Exception as exc:  # noqa: BLE001 - the adviser must not take the page down
            suggestions = [{"task_type": "(adviser unavailable)", "why": str(exc)[:120], "specialists": [], "calls_per_day": 0, "model_cost_per_call": 0}]
        return render_template("tools.html", rows=rows, suggestions=suggestions)

    # ---- approvals ------------------------------------------------------------------------------------------------------
    @app.route("/approvals")
    @login_required
    def approvals():
        runs, error = [], None
        try:
            runs = suspended_runs(root)
        except Exception as exc:  # noqa: BLE001 - Prefect down must not take the page with it
            error = f"the workflow server did not answer: {str(exc)[:160]}"
        return render_template("approvals.html", runs=runs, error=error)

    @app.post("/approvals/<run_id>/<verdict>")
    @login_required
    def approve(run_id, verdict):
        if verdict not in ("approve", "reject"):
            abort(400)
        from prefect.flow_runs import resume_flow_run
        resume_flow_run(run_id, run_input={"approved": verdict == "approve", "note": request.form.get("note", "")[:500]})
        flash(f"{verdict}d {run_id}", "ok")
        return redirect(url_for("approvals"))

    # ---- jobs, audit rating, review queue -----------------------------------------------------------------------------
    @app.route("/jobs")
    @login_required
    def jobs():
        from .. import hostrun
        return render_template("jobs.html", jobs=bulk_jobs(root), actions=hostrun.list_jobs(root, limit=8))

    @app.route("/jobs/<job_id>")
    @login_required
    def job(job_id):
        from .. import audit as au
        st = load_settings()
        try:
            items = au.load_items(root, job_id)
        except (FileNotFoundError, ValueError):
            abort(404)
        a = au.load_audit(root, job_id, st.get("audit.target_pass_rate"), st.get("audit.confidence"), st.get("audit.max_items"))
        a["posterior"] = au.posterior(a)
        nxt = au.next_item(a, items) if a["posterior"]["verdict"] == "continue" else None
        view = item_view(root, nxt) if nxt else None
        review = [i for i in au.review_list(items)][:50]
        status_path = root / "runs" / "bulk" / job_id / "status.json"
        return render_template("job.html", job_id=job_id, status=json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {},
                               audit=a, view=view, review=review, total=len(items))

    @app.post("/jobs/<job_id>/rate/<item_id>")
    @login_required
    def rate(job_id, item_id):
        from .. import audit as au
        st = load_settings()
        a = au.load_audit(root, job_id, st.get("audit.target_pass_rate"), st.get("audit.confidence"), st.get("audit.max_items"))
        rating = request.form.get("rating")
        try:
            if rating == "skip":
                a["ratings"].append({"item": item_id, "rating": "skip", "note": "", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}); au.save(root, a)
            else:
                au.rate(root, a, item_id, rating, (request.form.get("note", "")[:500] + " [rated by a person on the web page]").strip())
        except ValueError as exc:
            flash(str(exc), "err")
        return redirect(url_for("job", job_id=job_id))

    # ---- task view and corrections --------------------------------------------------------------------------------------
    @app.route("/task/<task_id>")
    @login_required
    def task(task_id):
        d = task_dir(root, task_id)
        if d is None:
            abort(404)
        read = lambda n: (d / n).read_text(encoding="utf-8", errors="replace") if (d / n).exists() else None
        env_json = read("result.json")
        return render_template("task.html", task_id=task_id, explain=read("explain.txt"), envelope=json.loads(env_json) if env_json else None,
                               output=read("output.txt"), correction=read("correction.txt"), job_id=request.args.get("job", ""), item_id=request.args.get("item", ""))

    @app.post("/task/<task_id>/correct")
    @login_required
    def correct(task_id):
        d = task_dir(root, task_id)
        if d is None:
            abort(404)
        corrected = request.form.get("corrected", "")
        if not corrected.strip():
            flash("the correction is empty", "err")
            return redirect(url_for("task", task_id=task_id))
        try:
            record_correction(root, task_id, corrected, request.form.get("job_id") or None, request.form.get("item_id") or None, load_settings())
        except ValueError as e:
            flash(f"correction not saved: {e}", "err")
            return redirect(url_for("task", task_id=task_id))
        flash("correction saved: recorded as ground truth, and the original counted as a failure in its job's audit", "ok")
        return redirect(url_for("task", task_id=task_id))

    # ---- reports and learning ------------------------------------------------------------------------------------------
    @app.route("/reports")
    @login_required
    def reports():
        base = root / "runs" / "reports"
        files = sorted([p.name for p in base.glob("*.md")], reverse=True) if base.is_dir() else []
        name = request.args.get("r") or (files[0] if files else None)
        body = (base / name).read_text(encoding="utf-8") if name in files else None
        bench_path = root / "runs" / "learn" / "benchmark.json"
        bench = json.loads(bench_path.read_text(encoding="utf-8")) if bench_path.exists() else None
        return render_template("reports.html", files=files, name=name, body=body, bench=bench)

    # ---- topics ---------------------------------------------------------------------------------------------------------
    @app.route("/topics")
    @login_required
    def topics():
        base = root / "runs" / "context" / "topics"
        index = (base / "00-Index.md").read_text(encoding="utf-8") if (base / "00-Index.md").exists() else ""
        files = sorted([p.stem for p in base.glob("*.md") if p.name != "00-Index.md"]) if base.is_dir() else []
        return render_template("topics.html", index=index, files=files)

    @app.route("/topics/<slug>")
    @login_required
    def topic(slug):
        p = root / "runs" / "context" / "topics" / f"{slug}.md"
        if not p.is_file() or "/" in slug or ".." in slug:
            abort(404)
        return render_template("topic.html", slug=slug, body=p.read_text(encoding="utf-8"))

    return app


# ---- helpers (module level so tests can reach them) ---------------------------------------------------------------------

def bulk_jobs(root: Path) -> list[dict]:
    out = []
    for status in sorted((root / "runs" / "bulk").glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        s = json.loads(status.read_text(encoding="utf-8"))
        audit_path = status.parent / "audit.json"
        post = json.loads(audit_path.read_text(encoding="utf-8")).get("posterior") if audit_path.exists() else None
        out.append({"job_id": status.parent.name, "total": s.get("total"), "processed": s.get("processed"), "done": s.get("done"), "deferred": s.get("failed", 0),
                    "remaining": s.get("remaining"), "eta_h": round((s.get("eta_s") or {}).get("p50") or 0, 0) / 3600 if s.get("remaining") else 0,
                    "audit": post, "updated": s.get("updated")})
    return out


def task_dir(root: Path, task_id: str) -> Optional[Path]:
    if not task_id or "/" in task_id or ".." in task_id:
        return None
    d = root / "runs" / task_id
    return d if d.is_dir() else None


def item_view(root: Path, item: dict) -> dict:
    from ..audit import resolve_output
    src = Path(item.get("input") or "")
    out = resolve_output(root, item.get("output", ""))
    return {"item_id": item["item_id"], "task_id": item.get("task_id"), "tier": item.get("tier"), "input_name": src.name,
            "input": src.read_text(encoding="utf-8", errors="replace")[:6000] if src.is_file() and src.suffix in (".txt", ".md", ".json") else "(not text; open the file)",
            "output": out.read_text(encoding="utf-8", errors="replace")[:6000] if out and out.is_file() else "(output file not found)"}


def record_correction(root: Path, task_id: str, corrected: str, job_id: Optional[str], item_id: Optional[str], settings) -> Path:
    """Definition section 13: a person's correction is ground truth. It is kept beside the task, appended to the task type's
    corrections file (for the golden set, judges and few-shot use), and counts as a failure of the original in its job's
    audit, which feeds the planner's quality figures at the next stats-refresh. A job and item that are not this task's
    raise ValueError before anything is written (found 13 September 2026: a stale form created audit files for jobs that
    did not exist), and the audit keeps the configured target, confidence and maximum."""
    from .. import audit as au
    if job_id or item_id:
        rec = au.job_dir(root, job_id or "") / "items" / f"{item_id or ''}.json"
        safe = all(x and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", x) for x in (job_id, item_id))
        if not safe or not rec.is_file() or json.loads(rec.read_text(encoding="utf-8")).get("task_id", task_id) != task_id:
            raise ValueError(f"job {job_id!r} item {item_id!r} is not an item of this task")
    d = task_dir(root, task_id)
    (d / "correction.txt").write_text(corrected, encoding="utf-8")
    env = json.loads((d / "result.json").read_text(encoding="utf-8")) if (d / "result.json").exists() else {}
    original = (d / "output.txt").read_text(encoding="utf-8", errors="replace") if (d / "output.txt").exists() else ""
    task_type = (env.get("explain", {}).get("text", "").split("(", 1)[1].split(",", 1)[0].split(")", 1)[0].strip() if "(" in env.get("explain", {}).get("text", "") else "unknown")
    out = root / "runs" / "corrections" / f"{task_type}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"task_id": task_id, "tier": env.get("explain", {}).get("tier"), "original": original, "corrected": corrected,
                             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, ensure_ascii=False) + "\n")
    if job_id and item_id:
        a = au.load_audit(root, job_id, settings.get("audit.target_pass_rate"), settings.get("audit.confidence"), settings.get("audit.max_items"))
        if not any(r["item"] == item_id for r in a["ratings"]):
            au.rate(root, a, item_id, "fail", "corrected by a person on the web page")
    return out


def suspended_runs(root: Path) -> list[dict]:
    from prefect.client.orchestration import get_client
    from prefect.client.schemas.filters import FlowRunFilter, FlowRunFilterState, FlowRunFilterStateType
    from prefect.client.schemas.objects import StateType

    async def _q():
        async with get_client() as c:
            return await c.read_flow_runs(flow_run_filter=FlowRunFilter(state=FlowRunFilterState(type=FlowRunFilterStateType(any_=[StateType.PAUSED]))), limit=50)
    rows = []
    for fr in asyncio.run(_q()):
        spec = (fr.parameters or {}).get("taskspec") or {}
        tid = spec.get("task_id")
        explain = (root / "runs" / str(tid) / "explain.txt")
        rows.append({"id": str(fr.id), "name": fr.name, "task_id": tid, "task_type": spec.get("task_type"), "message": fr.state.message if fr.state else "",
                     "explain": explain.read_text(encoding="utf-8") if tid and explain.exists() else None})
    return rows
