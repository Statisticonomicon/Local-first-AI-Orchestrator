"""HTTP entry point (M1): a small token-protected JSON API in front of the Prefect deployment (docs/INTERFACE.md).

Standard library only. Routes:
  GET  /health                        liveness
  POST /tasks                         body: a TaskSpec; starts a flow run; returns {run_id, task_id}
  POST /tasks/from-text               body: {"text": "...#tags", "task_type"?, "template_id"?}
  GET  /tasks/{run_id}                state plus the result envelope when the run has finished
  GET  /tasks/{run_id}/explain        the EXPLAIN text of the task
  POST /tasks/{run_id}/approve|reject body: {"note": "..."}
Every request needs `Authorization: Bearer <LFO_API_TOKEN>`; the tailnet is not authentication.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .tags import taskspec_from_text
from .taskspec import TaskSpec

ROOT = Path(os.environ.get("LFO_ROOT", Path(__file__).resolve().parent.parent))
# a chat with a long history is a few megabytes of JSON; this bounds what one caller can make the server allocate
MAX_BODY_BYTES = 16 * 1024 * 1024


class BodyTooLarge(ValueError):
    """The declared request body is over MAX_BODY_BYTES; answered with 413 before anything is read."""


def _read_run(run_id: str) -> dict:
    from prefect.client.orchestration import get_client

    async def _r():
        async with get_client() as c:
            fr = await c.read_flow_run(run_id)
            return {"state": fr.state.name if fr.state else "unknown", "message": (fr.state.message or "") if fr.state else "",
                    "task_id": ((fr.parameters or {}).get("taskspec") or {}).get("task_id")}

    return asyncio.run(_r())


def _submit(task: TaskSpec) -> str:
    from prefect.deployments import run_deployment

    fr = run_deployment(name="orchestrate/default", parameters={"taskspec": task.model_dump(mode="json")}, timeout=0)
    return str(fr.id)


class Handler(BaseHTTPRequestHandler):
    server_version = "lfo/0"

    def _json(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self) -> bool:
        token = os.environ.get("LFO_API_TOKEN", "")
        # constant-time, like the web page's login (found 13 September 2026: == stops at the first differing byte)
        ok = bool(token) and hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode())
        if not ok:
            self._json(401, {"error": "missing or wrong bearer token (LFO_API_TOKEN)"})
        return ok

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY_BYTES:  # checked before reading: read(n) would allocate whatever the client declared
            raise BodyTooLarge(f"request body too large: {n} bytes declared, the limit is {MAX_BODY_BYTES}")
        return json.loads(self.rfile.read(n).decode() or "{}") if n else {}

    def _openai_chat(self, body: dict):
        """OpenAI-compatible chat: an app's question becomes a chat_turn task and goes through the planner, the checks and
        the budget, instead of straight to one model. The model name picks the data class; X-LFO-* headers override."""
        out = openai_chat(body, {k.lower(): v for k, v in self.headers.items()})
        if body.get("stream"):
            data = b"".join(b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in openai_stream_chunks(out)) + b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-LFO-Task-Id", out["lfo"]["task_id"])
            self.end_headers()
            self.wfile.write(data)
            return
        return self._json(200, out)

    def log_message(self, fmt, *args):  # quiet by default; the gateway and Prefect have the audit trail
        pass

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"status": "ok", "interface_version": 0})
        if not self._auth():
            return
        if self.path.rstrip("/") == "/v1/models":
            return self._json(200, {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "local-first-orchestrator"} for m in CHAT_MODELS]})
        parts = self.path.strip("/").split("/")
        if parts == ["context", "topics"]:
            idx = ROOT / "runs" / "context" / "topics" / "00-Index.md"
            return self._json(200, {"index": idx.read_text(encoding="utf-8") if idx.exists() else ""})
        if len(parts) >= 2 and parts[0] == "tasks":
            try:
                run = _read_run(parts[1])
            except Exception as exc:  # noqa: BLE001 - report the lookup failure, do not crash the server
                return self._json(404, {"error": f"run not found: {str(exc)[:120]}"})
            if len(parts) == 3 and parts[2] == "explain":
                p = ROOT / "runs" / str(run.get("task_id")) / "explain.txt"
                return self._json(200, {"run_id": parts[1], "explain": p.read_text(encoding="utf-8") if p.exists() else None})
            envelope = None
            p = ROOT / "runs" / str(run.get("task_id")) / "result.json"
            if p.exists():
                envelope = json.loads(p.read_text(encoding="utf-8"))
            return self._json(200, {"run_id": parts[1], **run, "result": envelope})
        self._json(404, {"error": "unknown route"})

    def do_POST(self):
        if not self._auth():
            return
        parts = self.path.strip("/").split("/")
        try:
            if parts == ["v1", "chat", "completions"]:
                return self._openai_chat(self._body())
            if parts[:1] == ["context"]:
                return self._json(200, context_route(parts[1:], self._body()))
            if parts == ["tasks"]:
                task = TaskSpec.model_validate(self._body())
                task.check_supported()
                return self._json(202, {"run_id": _submit(task), "task_id": task.task_id})
            if parts == ["tasks", "from-text"]:
                b = self._body()
                task = taskspec_from_text(b["text"], b.get("task_type", "chat_turn"), b.get("template_id", "quicktask_v0"))
                task.check_supported()
                return self._json(202, {"run_id": _submit(task), "task_id": task.task_id, "taskspec": task.model_dump(mode="json")})
            if len(parts) == 3 and parts[0] == "tasks" and parts[2] in ("approve", "reject"):
                from prefect.flow_runs import resume_flow_run

                resume_flow_run(parts[1], run_input={"approved": parts[2] == "approve", "note": self._body().get("note", "")})
                return self._json(200, {"run_id": parts[1], "action": parts[2]})
        except BodyTooLarge as exc:
            self.close_connection = True  # the unread body must not be parsed as the next request
            return self._json(413, {"error": str(exc)})
        except (ValueError, KeyError, NotImplementedError) as exc:
            return self._json(400, {"error": str(exc)[:300]})
        except RuntimeError as exc:
            # a run that cannot proceed now (a GPU mode pausing the local tier, a missing gateway key) is the service being
            # unavailable, with its reason; uncaught, it killed the handler thread and the client saw no response at all
            return self._json(503, {"error": str(exc)[:500]})
        self._json(404, {"error": "unknown route"})


CHAT_MODELS = {"lfo-local": "local_only", "lfo-cloud": "cloud_allowed"}


def openai_chat(body: dict, headers: dict, root: Path = None, run=None) -> dict:
    import time as _time
    from .executor import run_task
    from .settings import Settings
    root = root or ROOT
    model = body.get("model") or "lfo-local"
    if model not in CHAT_MODELS:
        raise ValueError(f"unknown model {model!r}; use one of {sorted(CHAT_MODELS)}")
    msgs = body.get("messages") or []
    if not msgs:
        raise ValueError("messages is required")
    def text(c):
        return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if isinstance(p, dict)) if isinstance(c, list) else ""
    convo = "\n\n".join(f"{m.get('role', 'user')}: {text(m.get('content'))}" for m in msgs if text(m.get("content")).strip())
    spec = {"task_type": headers.get("x-lfo-task-type", "chat_turn"), "template_id": headers.get("x-lfo-template", "chat_v0"),
            "inputs": [{"kind": "text", "content": convo}], "data_class": headers.get("x-lfo-data-class", CHAT_MODELS[model]),
            "value_class": headers.get("x-lfo-value-class", "useful"), "objective": {"primary": headers.get("x-lfo-objective", "min_cost")}, "lane": "interactive"}
    task = TaskSpec.model_validate(spec)
    task.check_supported()
    settings = Settings.load(root / "config" / "settings.yaml")
    res = (run or run_task)(task, root, settings)
    answer = res.final.output if res.final is not None else ""
    if not answer.strip():
        raise ValueError("the orchestrator produced no answer: " + (res.explain.splitlines()[-1] if res.explain else "no plan"))
    return {"id": f"chatcmpl-{task.task_id}", "object": "chat.completion", "created": int(_time.time()), "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": sum(a.tokens_in for a in res.attempts), "completion_tokens": sum(a.tokens_out for a in res.attempts),
                      "total_tokens": sum(a.tokens_in + a.tokens_out for a in res.attempts)},
            "lfo": {"task_id": task.task_id, "passed": bool(res.passed), "tier": res.final.plan.tier if res.final else None,
                    "model_id": res.final.plan.model_id if res.final else None, "cost": sum(a.cost for a in res.attempts)}}


def openai_stream_chunks(out: dict) -> list[dict]:
    """The whole answer as one streamed chunk plus a stop chunk: apps that insist on streaming get a valid stream."""
    base = {"id": out["id"], "object": "chat.completion.chunk", "created": out["created"], "model": out["model"]}
    return [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": out["choices"][0]["message"]["content"]}, "finish_reason": None}]},
            {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]


def context_route(parts: list[str], body: dict, root: Path = None, summarise=None, check=None) -> dict:
    """POST /context/turn {chat_id, text, embedding, earlier?}; POST /context/action {chat_id, action: pin|not_yet|aside, messages}."""
    from . import context as C
    from .context_llm import boundary_check, summariser
    from .settings import Settings
    root = root or ROOT
    st_cfg = Settings.load(root / "config" / "settings.yaml")
    chat_id = str(body.get("chat_id") or "")
    if not chat_id:
        raise ValueError("chat_id is required")
    state = C.load_state(root, chat_id)
    model = st_cfg.get("serving.local_model_l0")
    if parts == ["turn"]:
        vec = body.get("embedding")
        if not isinstance(vec, list) or not vec:
            raise ValueError("embedding (a list of numbers) is required")
        cfg = {"sim_start": st_cfg.get("context.sim_start"), "sim_recent": st_cfg.get("context.sim_recent"), "persist_turns": st_cfg.get("context.persist_turns"),
               "size_floor_tokens": st_cfg.get("context.size_floor_tokens")}
        sig = C.observe(state, str(body.get("text", "")), [float(x) for x in vec], cfg)
        out = {"suggest": sig.suggest, "reason": sig.reason, "boundary": sig.boundary, "sim_start": sig.sim_start, "sim_recent": sig.sim_recent, "topic_tokens": sig.topic_tokens}
        if sig.suggest and st_cfg.get("context.boundary_check"):
            earlier = "\n".join(t["text"] for t in state.turns[state.topic_start:sig.boundary])
            latest = "\n".join(t["text"] for t in state.turns[sig.boundary:])
            label = (check or (lambda e, l: boundary_check(root, model, e, l)))(earlier, latest)
            out["boundary_check"] = label
            if label in ("same", "subtopic"):
                state.suggested_at = None
                out["suggest"], out["reason"] = False, f"the local model judged the drift a {label} of the topic"
        C.save_state(root, state)
        return out
    if parts == ["action"]:
        action = body.get("action")
        if action == "not_yet":
            C.not_yet(state, st_cfg.get("context.snooze_turns")); C.save_state(root, state)
            return {"ok": True, "action": action}
        if action == "aside":
            C.aside(state); C.save_state(root, state)
            return {"ok": True, "action": action}
        if action == "pin":
            msgs = [{"role": m.get("role"), "content": m.get("content") if isinstance(m.get("content"), str) else json.dumps(m.get("content"))}
                    for m in body.get("messages", []) if m.get("role") in ("user", "assistant")]
            h = C.pin(root, state, msgs, summarise or summariser(root, model))
            C.save_state(root, state)
            return {"ok": True, "action": action, **h}
        raise ValueError("action must be pin, not_yet or aside")
    raise ValueError("unknown context route")


def serve(host: str, port: int) -> None:
    if not os.environ.get("LFO_API_TOKEN"):
        raise SystemExit("LFO_API_TOKEN is not set; refusing to serve an unauthenticated API")
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"lfo api listening on {host}:{port}")
    httpd.serve_forever()
