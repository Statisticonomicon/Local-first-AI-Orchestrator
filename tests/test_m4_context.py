"""Context Manager: drift detection, Not yet, Aside, pin with handover, index and seed."""

import json
from pathlib import Path

import pytest

from orchestrator import context as C

CFG = {"sim_start": 0.5, "sim_recent": 0.5, "persist_turns": 2, "size_floor_tokens": 10, "recent_window": 3}
A, B = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]


def feed(st, vecs, text="some words about the topic here " * 3):
    return [C.observe(st, text, v, CFG) for v in vecs]


def test_cosine_and_mean():
    assert C.cosine(A, A) == pytest.approx(1.0) and C.cosine(A, B) == pytest.approx(0.0)
    assert C.mean([A, B]) == [0.5, 0.5, 0.0]
    with pytest.raises(ValueError):
        C.cosine([1.0], [1.0, 2.0])


def test_drift_must_persist_and_pass_the_floor():
    st = C.ChatState("c1")
    sig = feed(st, [A, A, A, A, B, B])
    assert [s.suggest for s in sig] == [False, False, False, False, False, True]  # one drifting turn is not enough
    assert sig[-1].boundary == 4 and "new topic since turn 4" in sig[-1].reason
    assert not C.observe(st, "x " * 20, B, CFG).suggest  # never twice for the same boundary
    small = C.ChatState("c2")
    sig = [C.observe(small, "hi", v, CFG) for v in (A, A, B, B)]
    assert not sig[-1].suggest and "too small" in sig[-1].reason  # the size floor
    jitter = C.ChatState("c3")
    assert not any(s.suggest for s in feed(jitter, [A, A, B, A, B, A, A]))  # alternating turns never persist


def test_not_yet_and_aside():
    st = C.ChatState("c4")
    feed(st, [A, A, A, B, B])
    C.not_yet(st, snooze_turns=3)
    assert not any(s.suggest for s in feed(st, [B, B]))  # snoozed
    st2 = C.ChatState("c5")
    feed(st2, [A, A, A, B, B])
    C.aside(st2)
    assert all(t["aside"] for t in st2.turns[3:]) and not any(t["aside"] for t in st2.turns[:3])
    assert not any(s.suggest for s in feed(st2, [A, A]))  # back on topic: nothing to suggest


def test_pin_writes_handover_index_and_seed(tmp_path):
    st = C.ChatState("chat-9")
    msgs = []
    for k, v in enumerate([A, A, A, B, B]):
        text = f"turn {k} about /opt/projects/dev-x/README.md and https://example.org/doc words words words"
        msgs += [{"role": "user", "content": text}, {"role": "assistant", "content": f"reply {k}"}]
        C.observe(st, text, v, CFG)
    assert st.suggested_at == 3
    summarise = lambda text: {"title": "Setting up X", "scope": "the X project", "established": [f"fact {i}" for i in range(8)], "open_questions": ["q1"]}
    h = C.pin(tmp_path, st, msgs, summarise)
    body = Path(h["path"]).read_text()
    assert "## What You Established" in body and "/opt/projects/dev-x/README.md" in body and "https://example.org/doc" in body
    assert "turn 3" not in json.dumps(h) and h["seed_tokens"] < 1000 and st.topic_start == 3 and st.topics == ["setting-up-x"]
    idx = (tmp_path / "runs" / "context" / "topics" / "00-Index.md").read_text()
    assert "[[setting-up-x]] Setting up X" in idx
    # a second pin links the two topics both ways
    for v in (A, A):
        C.observe(st, "back to a new thread words words words words", v, CFG)
    st.suggested_at = len(st.turns) - 1
    msgs += [{"role": "user", "content": "back"}, {"role": "assistant", "content": "ok"}] * 2
    h2 = C.pin(tmp_path, st, msgs, lambda t: {"title": "Setting up X", "established": ["y"]})
    assert h2["slug"] == "setting-up-x-2" and "Came from: [[setting-up-x]]" in Path(h2["path"]).read_text()
    assert "Led to: [[setting-up-x-2]]" in Path(h["path"]).read_text()


def test_seed_stays_under_budget():
    long = [("an established fact with plenty of words " * 12) for _ in range(40)]
    seed = C.render_seed("A long topic", "scope " * 50, long, long[:10])
    assert C.tokens(seed) <= 950 and seed.startswith("We are continuing the topic: A long topic.")
    with pytest.raises(ValueError):
        C.pin(Path("/tmp"), C.ChatState("empty"), [], lambda t: {})


def test_context_routes(tmp_path):
    import shutil
    from orchestrator.api import context_route
    shutil.copytree(Path(__file__).resolve().parent.parent / "config", tmp_path / "config")
    s = open(tmp_path / "config" / "settings.yaml").read().replace("context.size_floor_tokens: 8000", "context.size_floor_tokens: 5")
    open(tmp_path / "config" / "settings.yaml", "w").write(s)
    labels = []
    def check(earlier, latest):
        labels.append((earlier, latest)); return "new"
    outs = [context_route(["turn"], {"chat_id": "c", "text": f"about topic words {k}", "embedding": v}, tmp_path, check=check) for k, v in enumerate([A, A, A, B, B])]
    assert [o["suggest"] for o in outs] == [False, False, False, False, True] and outs[-1]["boundary_check"] == "new" and len(labels) == 1
    msgs = [{"role": r, "content": f"{r} {k}"} for k in range(5) for r in ("user", "assistant")]
    out = context_route(["action"], {"chat_id": "c", "action": "pin", "messages": msgs}, tmp_path, summarise=lambda t: {"title": "First thing", "established": ["a"]})
    assert out["ok"] and out["slug"] == "first-thing" and out["seed_tokens"] < 1000
    vetoed = [context_route(["turn"], {"chat_id": "d", "text": "x words words words", "embedding": v}, tmp_path, check=lambda e, l: "subtopic") for v in (A, A, A, B, B)]
    assert not vetoed[-1]["suggest"] and "subtopic" in vetoed[-1]["reason"]  # the local model vetoes
    assert context_route(["action"], {"chat_id": "d", "action": "not_yet"}, tmp_path)["ok"]
    with pytest.raises(ValueError):
        context_route(["turn"], {"chat_id": "e", "text": "x"}, tmp_path)  # no embedding
    with pytest.raises(ValueError):
        context_route(["action"], {"chat_id": "e", "action": "explode"}, tmp_path)


def test_eval_detect_and_chains():
    from orchestrator import context_eval as E
    sessions = [{"name": f"s{i}", "messages": [{"role": "user", "content": f"s{i} turn {j} " * 5} for j in range(5)]} for i in range(3)]
    chains, texts = E.build_chains(sessions)
    assert len(chains) == 2 and chains[0]["boundary"] == 5 and len(texts) == 15
    basis = {"0": [1.0, 0.0, 0.0], "1": [0.0, 1.0, 0.0], "2": [0.0, 0.0, 1.0]}
    vecs = {k: basis[k.split(":")[0]] for k, _ in texts}
    r = E.detect(chains, vecs, {"sim_start": 0.5, "sim_recent": 0.5, "persist_turns": 2, "size_floor_tokens": 0})
    assert r["detected"] == 2 and r["unwanted"] == 0 and r["detection_rate"] == 1.0
    r2 = E.detect(chains, vecs, {"sim_start": 0.0, "sim_recent": 0.0, "persist_turns": 2, "size_floor_tokens": 0})
    assert r2["detected"] == 0  # thresholds that never fire detect nothing, and say so
