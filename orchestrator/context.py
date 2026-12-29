"""Context Manager (M4, BR-11): notice when a chat has moved to a new topic, ask the person (Pin, Not yet, Aside), and on
Pin write a handover for the finished topic, link it in a topic index, and hand back a seed of under 1,000 tokens to
start the next chat from. Chats stop paying for scrollback on topics that are finished.

Design (plan section 10): embeddings of each user turn are compared with the topic's start and its recent turns; drift
is signalled only when it persists for `context.persist_turns` turns and the finished topic is at least
`context.size_floor_tokens` long. A local-model boundary check may veto the signal. The embeddings are computed by the
chat front end (Open WebUI already carries a small embedding model), so nothing here needs a GPU or a download.
State is one JSON file per chat under runs/context/state/.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional


def tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError(f"vectors of different or zero length: {len(a)} and {len(b)}")
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def mean(vectors: list[list[float]]) -> list[float]:
    n = len(vectors)
    return [sum(v[i] for v in vectors) / n for i in range(len(vectors[0]))]


@dataclass
class ChatState:
    chat_id: str
    turns: list[dict] = field(default_factory=list)       # {"text", "vec", "tokens", "aside": bool}
    topic_start: int = 0                                   # index of the first turn of the current topic
    streak: int = 0                                        # consecutive drifting turns
    snoozed_until: int = -1                                # no suggestion before this turn index
    suggested_at: Optional[int] = None                     # boundary turn of an open suggestion
    topics: list[str] = field(default_factory=list)        # slugs of topics pinned from this chat, oldest first


@dataclass
class Signal:
    suggest: bool
    reason: str
    boundary: Optional[int] = None
    sim_start: Optional[float] = None
    sim_recent: Optional[float] = None
    topic_tokens: int = 0


def _state_path(root: Path, chat_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", chat_id)[:120]
    return root / "runs" / "context" / "state" / f"{safe}.json"


def load_state(root: Path, chat_id: str) -> ChatState:
    p = _state_path(root, chat_id)
    return ChatState(**json.loads(p.read_text(encoding="utf-8"))) if p.exists() else ChatState(chat_id=chat_id)


def save_state(root: Path, st: ChatState) -> None:
    p = _state_path(root, st.chat_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(st)), encoding="utf-8")


def observe(st: ChatState, text: str, vec: list[float], cfg: dict) -> Signal:
    """Add one user turn and decide whether to suggest a topic split. cfg: sim_start, sim_recent, persist_turns,
    size_floor_tokens, recent_window."""
    st.turns.append({"text": text, "vec": vec, "tokens": tokens(text), "aside": False})
    i = len(st.turns) - 1
    # compare with the topic as it was before the current drifting run: the drifting turns themselves are not the topic
    topic = [t for t in st.turns[st.topic_start:i - st.streak] if not t["aside"]]
    if len(topic) < 2:
        st.streak = 0
        return Signal(False, "topic still forming")
    start_vec = mean([t["vec"] for t in topic[:2]])
    recent_vec = mean([t["vec"] for t in topic[-int(cfg.get("recent_window", 3)):]])
    s_start, s_recent = cosine(vec, start_vec), cosine(vec, recent_vec)
    z = cfg.get("z")
    history = [cosine(t["vec"], start_vec) for t in topic[2:]]
    if z is not None and len(history) >= 3:
        # adaptive: a turn drifts when it is unusually far from the start for THIS topic (some topics wander by nature)
        mu = sum(history) / len(history)
        sd = math.sqrt(sum((h - mu) ** 2 for h in history) / len(history)) or 0.05
        drifting = s_start < mu - float(z) * sd and s_recent < cfg["sim_recent"]
    else:
        drifting = s_start < cfg["sim_start"] and s_recent < cfg["sim_recent"]
    st.streak = st.streak + 1 if drifting else 0
    boundary = i - st.streak + 1 if st.streak else None
    finished_tokens = sum(t["tokens"] for t in st.turns[st.topic_start:boundary] if not t["aside"]) if boundary is not None else 0
    base = dict(boundary=boundary, sim_start=round(s_start, 3), sim_recent=round(s_recent, 3), topic_tokens=finished_tokens)
    if st.streak < int(cfg["persist_turns"]):
        return Signal(False, "drifting, waiting for it to persist" if drifting else "same topic", **base)
    if i < st.snoozed_until:
        return Signal(False, "snoozed (Not yet)", **base)
    if finished_tokens < int(cfg["size_floor_tokens"]):
        return Signal(False, f"finished topic too small to split ({finished_tokens} < {cfg['size_floor_tokens']} tokens)", **base)
    if st.suggested_at == boundary:
        return Signal(False, "already suggested at this boundary", **base)
    st.suggested_at = boundary
    return Signal(True, f"new topic since turn {boundary} (similarity to the topic's start {s_start:.2f}, to recent turns {s_recent:.2f})", **base)


def not_yet(st: ChatState, snooze_turns: int) -> None:
    st.snoozed_until = len(st.turns) + snooze_turns
    st.streak, st.suggested_at = 0, None


def aside(st: ChatState) -> None:
    """The drifting turns are a tangent that will return: keep them out of the topic's comparison."""
    b = st.suggested_at if st.suggested_at is not None else len(st.turns) - max(1, st.streak)
    for t in st.turns[b:]:
        t["aside"] = True
    st.streak, st.suggested_at = 0, None


# ---- handover, index, seed ----------------------------------------------------------------------------------------

SOURCE_RE = re.compile(r"https?://[^\s)>\]]+|(?<![\w/])/(?:[\w.@-]+/)+[\w.@-]+|\b[\w-]+\.(?:md|py|yaml|yml|json|txt|pdf|epub|csv|sh|html)\b")


def slugify(title: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", title.lower())).strip("-")[:60] or "topic"


def sources_in(text: str, limit: int = 20) -> list[str]:
    seen: list[str] = []
    for m in SOURCE_RE.findall(text):
        m = m.rstrip(".,;:")
        if m not in seen:
            seen.append(m)
    return seen[:limit]


def write_handover(root: Path, st: ChatState, segment: list[dict], summarise: Callable[[str], dict], came_from: Optional[str]) -> dict:
    """segment: [{"role", "content"}] of the finished topic. summarise(text) -> {"title", "scope", "established": [...],
    "open_questions": [...]} (the local model). Sources are extracted by code, never by the model."""
    text = "\n\n".join(f"{m['role']}: {m['content']}" for m in segment)
    s = summarise(text[-12000:])
    title = (s.get("title") or "Untitled topic").strip()[:80]
    slug = slugify(title)
    base = root / "runs" / "context" / "topics"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{slug}.md"
    n = 2
    while path.exists():
        path = base / f"{slug}-{n}.md"; n += 1
    slug = path.stem
    established = [str(x) for x in (s.get("established") or [])][:8]
    open_q = [str(x) for x in (s.get("open_questions") or [])][:6]
    srcs = sources_in(text)
    seed = render_seed(title, s.get("scope", ""), established, open_q)
    body = [f"# {title}", "", "## Scope", str(s.get("scope", "")).strip(), "", "## What You Established", *[f"- {x}" for x in established], "",
            "## Sources Mentioned", *([f"- {x}" for x in srcs] or ["- none"]), "", "## Open Questions", *([f"- {x}" for x in open_q] or ["- none"]), "",
            "## Links", f"- Came from: [[{came_from}]]" if came_from else "- Came from: (start)", "- Led to: (next topic, filled when it is pinned)", "",
            "## Resume Prompt", seed, ""]
    path.write_text("\n".join(body), encoding="utf-8")
    if came_from:
        prev = base / f"{came_from}.md"
        if prev.exists():
            prev.write_text(prev.read_text(encoding="utf-8").replace("- Led to: (next topic, filled when it is pinned)", f"- Led to: [[{slug}]]"), encoding="utf-8")
    update_index(root, slug, title, came_from, st.chat_id)
    return {"slug": slug, "path": str(path), "title": title, "seed": seed, "seed_tokens": tokens(seed), "sources": srcs}


def render_seed(title: str, scope: str, established: list[str], open_q: list[str], max_tokens: int = 950) -> str:
    """The seed a new chat starts from: under 1,000 tokens by construction (items are dropped from the end, never cut mid-word)."""
    head = [f"We are continuing the topic: {title}.", f"Scope: {str(scope).strip()}" if scope else ""]
    est, opq = list(established), list(open_q)
    while True:
        lines = [l for l in head if l] + (["Established so far:"] + [f"- {x}" for x in est] if est else []) + (["Still open:"] + [f"- {x}" for x in opq] if opq else []) + ["Pick up from here."]
        seed = "\n".join(lines)
        if tokens(seed) <= max_tokens or (not est and not opq):
            return seed[: max_tokens * 4]
        if len(opq) > len(est) // 2 and opq:
            opq.pop()
        elif est:
            est.pop()
        else:
            opq.pop()


def update_index(root: Path, slug: str, title: str, came_from: Optional[str], chat_id: str) -> Path:
    p = root / "runs" / "context" / "topics" / "00-Index.md"
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else ["# Topic index", "", "Every pinned topic, newest last, with the topic it came from.", ""]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    lines.append(f"- {stamp} [[{slug}]] {title}" + (f" (came from [[{came_from}]])" if came_from else "") + f" <!-- chat {chat_id} -->")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def pin(root: Path, st: ChatState, messages: list[dict], summarise: Callable[[str], dict]) -> dict:
    """Split at the suggested boundary (or the last `persist` user turns when pinned by hand): write the handover for
    everything before it and restart the topic at the boundary."""
    user_positions = [k for k, m in enumerate(messages) if m.get("role") == "user"]
    boundary = st.suggested_at if st.suggested_at is not None else max(st.topic_start + 1, len(st.turns) - 1)
    # the message index of the boundary turn among the chat's user messages (turns observed so far map to user messages)
    offset = len(user_positions) - len(st.turns)
    cut_user = boundary + offset
    cut = user_positions[cut_user] if 0 <= cut_user < len(user_positions) else len(messages)
    segment_start_user = st.topic_start + offset
    seg_from = user_positions[segment_start_user] if 0 <= segment_start_user < len(user_positions) else 0
    segment = messages[seg_from:cut]
    if not segment:
        raise ValueError("nothing to pin: the finished topic has no messages")
    came_from = st.topics[-1] if st.topics else None
    h = write_handover(root, st, segment, summarise, came_from)
    st.topics.append(h["slug"])
    st.topic_start, st.streak, st.suggested_at = boundary, 0, None
    return h
