"""The command catalogue: it covers every command word and flag the CLI dispatches on, every entry is well formed, and
`build_argv` (the gate between a web request and a process) refuses everything it should."""

import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator import commands as K
from orchestrator.commands import BY_ID, CATALOGUE, Refused, build_argv

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "orchestrator" / "__main__.py"
# the expressions the CLI compares against command words (cmd == "x", sub in (...), args[:1] == ["list"], job.name == "x")
SUBJECTS = {"cmd", "sub", "rest[0]", "args[:1]", "rest[:1]", "args[1:2]", "job.name", "args[1]"}
NOT_COMMAND_WORDS = {"--help"}  # help is not a command


def _consts(node) -> set:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return {e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return set()


def dispatch_words(source: str) -> set:
    """Every command word and flag the CLI's code looks for, read from the code itself (not from any documentation)."""
    words = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare) and ast.unparse(node.left) in SUBJECTS:
            for c in node.comparators:
                words |= _consts(c)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"--[a-z][a-z-]*", node.value):
            words.add(node.value)
    return words - NOT_COMMAND_WORDS


def catalogue_words() -> set:
    words = set()
    for c in CATALOGUE:
        words |= set(c.path) | set(c.fixed) | {a.flag for a in c.args if a.flag}
    return words


def uncatalogued(source: str) -> set:
    return dispatch_words(source) - catalogue_words()


def test_every_command_word_and_flag_in_the_code_has_a_catalogue_entry():
    assert uncatalogued(MAIN.read_text(encoding="utf-8")) == set()


def test_every_catalogue_word_is_dispatched_by_the_code():
    from orchestrator import jobs
    from orchestrator.gpu_mode import MODES
    known = dispatch_words(MAIN.read_text(encoding="utf-8")) | {j.name for j in jobs.JOBS} | set(MODES)
    assert catalogue_words() - known == set()  # a stale entry for a command that no longer exists fails too


def test_a_new_command_or_flag_without_an_entry_is_caught():
    source = MAIN.read_text(encoding="utf-8") + '\n\ndef cmd_new(cmd, rest):\n    if cmd == "frobnicate":\n        return flag(rest, "--wobble")\n'
    assert uncatalogued(source) == {"frobnicate", "--wobble"}


def test_registries_the_catalogue_copies_are_in_step():
    from orchestrator import effort, jobs
    from orchestrator.apitier import PROVIDER_KEYS
    from orchestrator.gpu_mode import MODES
    from orchestrator.taskspec import DataClass, TierOverride
    assert K.EFFORT_LEVELS == effort.LEVELS and K.GPU_MODES == MODES and K.PROVIDERS == tuple(PROVIDER_KEYS)
    assert K.DATA_CLASSES == tuple(d.value for d in DataClass) and K.TIER_OVERRIDES == tuple(t.value for t in TierOverride)
    paths = {c.path for c in CATALOGUE}
    for j in jobs.JOBS:
        assert ("jobs", "run", j.name) in paths, j.name
    for m in MODES + ("status", "refresh"):
        assert ("gpu-mode", m) in paths, m


def test_every_entry_is_well_formed():
    from orchestrator.web import create_app
    endpoints = {r.endpoint for r in create_app(ROOT, {"LFO_WEB_USER": "u", "LFO_WEB_PASSWORD": "p", "LFO_WEB_SECRET": "s" * 32}).url_map.iter_rules()}
    assert len(BY_ID) == len(CATALOGUE)
    for c in CATALOGUE:
        assert c.group in K.GROUPS and c.effect in K.EFFECTS and c.runs_on in ("container", "host") and c.help, c.id
        if c.page != "run":
            assert c.reason, f"{c.id}: a command not run from the page needs the reason"
            assert c.page == "none" or c.page.split(":", 1)[1] in endpoints, f"{c.id}: no screen {c.page}"
        names = [a.name for a in c.args]
        assert len(names) == len(set(names)), c.id
        for a in c.args:
            assert a.kind in K.ARG_KINDS and a.help, (c.id, a.name)
            assert a.kind != "choice" or a.options, (c.id, a.name)
            assert a.kind not in ("ref", "refs") or a.ref in K.REFS, (c.id, a.name)
            assert not a.cli_only or not a.required, f"{c.id}: a required argument cannot be left off the page"
            assert a.kind != "flag" or a.flag, (c.id, a.name)
        if c.confirmation == "typed":
            assert c.typed_word({a.name: "x" for a in c.args}), c.id


def test_destructive_commands_require_typing_the_name():
    typed = {c.id for c in CATALOGUE if c.confirmation == "typed"}
    assert {"gateway-keys", "tools-pin-all", "stack-stop", "jobs-run-canary-record"} <= typed
    assert BY_ID["stack-stop"].typed_word({"service": "litellm"}) == "litellm"
    assert BY_ID["tools-pin-all"].typed_word({}) == "all" and BY_ID["gateway-keys"].typed_word({}) == "keys"
    spend = {c.id for c in CATALOGUE if c.confirmation == "spend"}
    assert {"api-tier-enable", "codex-enable", "batch-submit", "run", "jobs-run-judge"} <= spend


def test_commands_that_call_the_docker_cli_run_on_the_host():
    # found live 14 September 2026: context-eval embeds through `docker compose exec open-webui`, which fails in the
    # container (no socket); the page had sent it there
    for cid in ("jobs-run-context-eval", "api-tier-enable", "api-tier-disable", "codex-enable", "codex-status", "gpu-mode-library", "stack-start", "bulk-run"):
        assert BY_ID[cid].runs_on == "host", cid


def test_help_and_doc_list_every_command():
    helptext, doc = K.render_help(), K.render_doc()
    for c in CATALOGUE:
        assert c.usage() in helptext and f"`{c.usage()}`" in doc, c.id


def test_the_wrapper_sends_only_host_commands_to_the_host():
    line = next(ln for ln in (ROOT / "lfo").read_text(encoding="utf-8").splitlines() if ln.startswith("HOST_COMMANDS="))
    words = line.split("=", 1)[1].strip('"').split()
    assert {"gpu-mode", "stack", "api-tier", "codex"} <= set(words)
    for w in words:
        entries = [c for c in CATALOGUE if c.path[0] == w]
        assert entries and all(c.runs_on == "host" for c in entries), w


# ---------------------------------------------------------------------------------------------------- build_argv

@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / "repo"
    (root / "runs" / "bulk" / "news" / "items").mkdir(parents=True)
    (root / "runs" / "bulk-jobs").mkdir(parents=True)
    (root / "runs" / "bulk-jobs" / "news.yaml").write_text("job_id: news\nitems: []\n")
    for sub in ("config/examples", "config/golden/config_file", "config/tuning"):
        (root / sub).mkdir(parents=True)
    (root / "config" / "examples" / "task.yaml").write_text("task_type: config_file\n")
    (root / "config" / "models.yaml").write_text("models:\n- {id: local-l0}\n- {id: anthropic-haiku-4-5}\n")
    (root / "config" / "tools.yaml").write_text("tools:\n- {id: ocr}\n")
    (root / "config" / "reminders.yaml").write_text("reminders:\n- {id: rotate-keys}\n")
    (root / "docker").mkdir()
    (root / "docker" / "compose.yaml").write_text("services:\n  web: {}\n  litellm: {}\n  vllm: {profiles: [gpu]}\n  prefect-migrate: {}\n")
    tools_root = tmp_path / "drive"
    (tools_root / "dev-other" / "in").mkdir(parents=True)
    return SimpleNamespace(root=root, tools=tools_root)


def test_build_argv_ordinary_requests(tree):
    b = lambda cid, v: build_argv(cid, v, tree.root, tree.tools)
    assert b("gpu-mode-library", {}) == ["gpu-mode", "library"]
    assert b("audit-status", {"job_id": "news"}) == ["audit", "news", "--status"]
    assert b("batch-submit", {"job_file": "runs/bulk-jobs/news.yaml", "model": "anthropic-haiku-4-5", "n": "5", "effort": "low"}) == \
        ["batch", "submit", "runs/bulk-jobs/news.yaml", "anthropic-haiku-4-5", "5", "--effort", "low"]
    assert b("bulk-export", {"job_id": "news", "dest": str(tree.tools / "dev-other" / "out"), "include_deferred": "on", "ext": ""}) == \
        ["bulk-export", "news", str(tree.tools / "dev-other" / "out"), "--include-deferred"]
    assert b("breaker-reset", {"reason": "limits reset at 18:00, checked"}) == ["breaker", "reset", "limits reset at 18:00, checked"]
    assert b("jobs-run-canary", {"models": ["local-l0"]}) == ["jobs", "run", "canary", "local-l0"]
    assert b("stack-stop", {"service": "litellm"}) == ["stack", "stop", "litellm"]
    assert b("reminders-snooze", {"reminder": "rotate-keys", "days": 7}) == ["reminders", "snooze", "rotate-keys", "7"]


@pytest.mark.parametrize("cid, values, why", [
    ("frobnicate", {}, "unknown command"),
    ("gpu-mode-library", {"extra": "1"}, "unknown argument"),
    ("api-tier-enable", {"provider": "mistral"}, "is not one of"),
    ("audit-status", {"job_id": "no-such-job"}, "does not exist"),
    ("audit-status", {"job_id": "news; rm -rf ~"}, "does not exist"),
    ("breaker-reset", {"reason": "ok; rm -rf ~"}, "not accepted"),
    ("breaker-reset", {"reason": "$(reboot)"}, "not accepted"),
    ("breaker-reset", {"reason": "--force"}, "may not start with '-'"),
    ("breaker-reset", {}, "is required"),
    ("explain", {"file": "../../etc/passwd"}, "does not exist"),
    ("bulk-export", {"job_id": "news", "dest": "/etc"}, "is not under"),
    ("bulk-export", {"job_id": "news", "dest": "dev-other"}, "full path"),
    ("jobs-run-judge", {"job_id": "news", "model": "local-l0"}, "give n before model"),
    ("reminders-snooze", {"reminder": "rotate-keys", "days": "400"}, "outside"),
    ("reminders-snooze", {"reminder": "rotate-keys", "days": "7.5"}, "whole number"),
    ("stack-stop", {"service": "vllm"}, "does not exist"),  # the GPU mode starts and stops the engines
    ("settings-set", {"key": "budget.per_day_gbp", "value": "30"}, "not run from the page"),
    ("jobs-run-context-eval", {"transcripts": "/tmp"}, "unknown argument"),  # command line only
])
def test_build_argv_refuses(tree, cid, values, why):
    with pytest.raises(Refused, match=re.escape(why)):
        build_argv(cid, values, tree.root, tree.tools)


# ---------------------------------------------------------------------------------------------------- stack

def test_stack_services_and_refusals(tree):
    from orchestrator import stack
    (tree.root / "config" / "hardware-profiles").mkdir(parents=True)
    assert list(stack.services(tree.root)) == ["web", "litellm", "vllm"]
    with pytest.raises(ValueError, match="GPU mode"):
        stack.start(tree.root, "vllm", run=lambda *a, **k: None)
    with pytest.raises(ValueError, match="no Compose service"):
        stack.stop(tree.root, "nginx", run=lambda *a, **k: None)


def test_stack_start_passes_the_services_profile_and_status_reads_both_json_shapes(tree, monkeypatch):
    from orchestrator import stack
    seen = []
    monkeypatch.setattr(stack, "compose_cmd", lambda root: ["docker", "compose"])
    (tree.root / "docker" / "compose.yaml").write_text("services:\n  grafana: {profiles: [obs]}\n  web: {}\n")
    stack.start(tree.root, "grafana", run=lambda cmd, **k: seen.append(cmd) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert seen[0] == ["docker", "compose", "--profile", "obs", "up", "-d", "grafana"]
    lines = "\n".join(json.dumps({"Service": s, "State": "running"}) for s in ("web",))
    assert stack.status(tree.root, run=lambda *a, **k: SimpleNamespace(returncode=0, stdout=lines, stderr="")) == {"grafana": "absent", "web": "running"}
    arr = json.dumps([{"Service": "grafana", "State": "exited"}])
    assert stack.status(tree.root, run=lambda *a, **k: SimpleNamespace(returncode=0, stdout=arr, stderr=""))["grafana"] == "exited"


def test_probe_counts_an_http_error_status_as_answering(tree, monkeypatch):
    import urllib.error
    from orchestrator import stack
    monkeypatch.setattr(stack, "in_container", lambda: True)
    def urlopen_401(url, timeout):
        raise urllib.error.HTTPError(url, 401, "unauthorised", {}, None)
    monkeypatch.setattr(stack.urllib.request, "urlopen", urlopen_401)
    assert stack.probe(tree.root, "litellm") is True
    def refused(url, timeout):
        raise urllib.error.URLError("connection refused")
    monkeypatch.setattr(stack.urllib.request, "urlopen", refused)
    assert stack.probe(tree.root, "litellm") is False
    assert stack.probe(tree.root, "control-plane", worker_online=lambda: True) is True
    assert stack.probe(tree.root, "nginx") is None


def test_the_prefect_worker_answer_is_cached_between_lamp_polls():
    from orchestrator import stack
    stack._WORKER_SEEN.clear()
    asked = []
    ask = lambda: asked.append(1) or True
    assert stack.prefect_worker_online(now=100.0, ask=ask) and stack.prefect_worker_online(now=110.0, ask=ask)
    assert len(asked) == 1
    stack.prefect_worker_online(now=100.0 + stack.WORKER_CACHE_S + 1, ask=ask)
    assert len(asked) == 2
    stack._WORKER_SEEN.clear()


def test_stack_profiles_switch_a_whole_profile_but_never_one_holding_an_engine(tree, monkeypatch):
    """Owner, 15 September 2026: the page should start and stop obs. A profile is switched as a whole only when none of
    its services is a GPU engine, which the GPU mode starts and stops."""
    from orchestrator import stack
    seen = []
    monkeypatch.setattr(stack, "compose_cmd", lambda root: ["docker", "compose"])
    (tree.root / "docker" / "compose.yaml").write_text(
        "services:\n  web: {}\n  clickhouse: {profiles: [obs]}\n  grafana: {profiles: [obs]}\n  vllm: {profiles: [gpu]}\n  ollama: {profiles: [library]}\n")
    ok = lambda cmd, **k: seen.append(cmd) or SimpleNamespace(returncode=0, stdout="", stderr="")
    assert stack.switchable_profiles(tree.root) == {"obs": ["clickhouse", "grafana"]}
    assert stack.start_profile(tree.root, "obs", run=ok)[0].startswith("started profile obs")
    stack.stop_profile(tree.root, "obs", run=ok)
    assert seen == [["docker", "compose", "--profile", "obs", "up", "-d", "clickhouse", "grafana"],
                    ["docker", "compose", "--profile", "obs", "stop", "clickhouse", "grafana"]]
    for held in ("gpu", "library"):
        with pytest.raises(ValueError, match="GPU mode"):
            stack.start_profile(tree.root, held, run=ok)
    with pytest.raises(ValueError, match="no Compose profile"):
        stack.stop_profile(tree.root, "nope", run=ok)
    assert len(seen) == 2  # nothing ran for a refused profile
    with pytest.raises(RuntimeError, match="could not start profile obs: no such image"):
        stack.start_profile(tree.root, "obs", run=lambda cmd, **k: SimpleNamespace(returncode=1, stdout="", stderr="no such image"))
    assert build_argv("stack-profile-start", {"profile": "obs"}, tree.root, tree.tools) == ["stack", "start-profile", "obs"]
    assert build_argv("stack-profile-stop", {"profile": "obs"}, tree.root, tree.tools) == ["stack", "stop-profile", "obs"]
    assert BY_ID["stack-profile-stop"].typed_word({"profile": "obs"}) == "obs" and BY_ID["stack-profile-start"].confirmation == "confirm"
    with pytest.raises(Refused):
        build_argv("stack-profile-start", {"profile": "gpu"}, tree.root, tree.tools)
