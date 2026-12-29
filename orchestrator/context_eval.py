"""M4 acceptance measurement for the Context Manager, on the owner's own past conversations.

Detection: real Claude Code sessions (the personal profile, pinned explicitly) are chained end to end, so the boundary
between two sessions is a known topic change without any hand-labelling. Suggestions near a true boundary count as
detected (simulated Pin); anywhere else as unwanted (simulated Not yet). A threshold grid picks the most sensitive
setting that keeps unwanted prompts at or below one per 20 turns. Real sessions also change topic inside themselves, so
the unwanted count is conservative.

Recall: each session, as a finished topic, gets a handover from the local model; a fresh local-model call that sees
only the handover answers five two-choice questions, each asking which of two items was mentioned (one true source from
the session, one decoy from another session). Seeds: every seed's size is checked against 1,000 tokens.
Limits, stated in the report: one embedding model, sessions from one person, recall tested on mentioned sources only.
"""

from __future__ import annotations

import json
import random
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import context as C

EMBED_SCRIPT = """
import sys, json
from sentence_transformers import SentenceTransformer
texts = json.load(sys.stdin)
m = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
print(json.dumps([[round(float(x), 5) for x in row] for row in m.encode(texts, normalize_embeddings=True, batch_size=32)]))
"""


def load_sessions(transcripts: Path, min_turns: int = 6, max_turns: int = 60) -> list[dict]:
    """Human turns (and the assistant's text replies) from Claude Code transcripts; tool traffic and meta messages dropped."""
    sessions = []
    for f in sorted(transcripts.glob("-opt-projects-*/*.jsonl")):
        msgs = []
        for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if d.get("isMeta") or d.get("isSidechain") or d.get("type") not in ("user", "assistant"):
                continue
            c = (d.get("message") or {}).get("content")
            text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text") if isinstance(c, list) else ""
            text = text.strip()
            if not text or text.startswith("<") or text.startswith("Caveat:") or "tool_use_id" in text:
                continue
            msgs.append({"role": d["type"], "content": text[:4000]})
        if min_turns <= sum(1 for m in msgs if m["role"] == "user") <= max_turns:
            sessions.append({"name": f.parent.name[len("-opt-projects-"):], "messages": msgs})
    return sessions


def embed_via_openwebui(root: Path, texts: list[str], run: Callable = subprocess.run) -> list[list[float]]:
    cmd = ["docker", "compose", "--env-file", str(root / ".env"), "-f", str(root / "docker" / "compose.yaml"), "exec", "-T", "open-webui", "python", "-c", EMBED_SCRIPT]
    r = run(cmd, input=json.dumps(texts), capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(f"embedding in the Open WebUI container failed: {r.stderr.strip()[-300:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def detect(chains: list[dict], vecs: dict, cfg: dict, snooze: int = 6, veto: Optional[Callable[[str, str], bool]] = None) -> dict:
    """chains: [{"turns": [text...], "keys": [...], "boundary": int}]; vecs: key -> vector. Returns counts. veto(earlier,
    latest) -> True suppresses a suggestion (the local-model boundary check)."""
    detected = unwanted = turns = vetoed = 0
    for ch in chains:
        st = C.ChatState("eval")
        hit = False
        for k, (text, key) in enumerate(zip(ch["turns"], ch["keys"])):
            sig = C.observe(st, text, vecs[key], cfg)
            turns += 1
            if sig.suggest and veto is not None:
                earlier = "\n".join(t["text"] for t in st.turns[st.topic_start:sig.boundary])
                latest = "\n".join(t["text"] for t in st.turns[sig.boundary:])
                if veto(earlier, latest):
                    vetoed += 1
                    st.suggested_at = None
                    continue
            if sig.suggest:
                if abs(sig.boundary - ch["boundary"]) <= 1 and not hit:
                    detected, hit = detected + 1, True
                    st.topic_start, st.streak, st.suggested_at = sig.boundary, 0, None  # simulated Pin
                else:
                    unwanted += 1
                    C.not_yet(st, snooze)  # simulated Not yet
    return {"boundaries": len(chains), "detected": detected, "unwanted": unwanted, "turns": turns, "vetoed": vetoed,
            "detection_rate": round(detected / max(1, len(chains)), 3), "unwanted_per_20_turns": round(20 * unwanted / max(1, turns), 3)}


def build_chains(sessions: list[dict]) -> tuple[list[dict], list[str]]:
    texts, chains = [], []
    users = [[m["content"] for m in s["messages"] if m["role"] == "user"] for s in sessions]
    for i in range(len(sessions) - 1):
        a, b = users[i], users[i + 1]
        keys = [f"{i}:{j}" for j in range(len(a))] + [f"{i + 1}:{j}" for j in range(len(b))]
        chains.append({"turns": a + b, "keys": keys, "boundary": len(a), "pair": (sessions[i]["name"], sessions[i + 1]["name"])})
    for i, u in enumerate(users):
        texts += [(f"{i}:{j}", t) for j, t in enumerate(u)]
    return chains, texts


def recall(root: Path, sessions: list[dict], summarise: Callable[[str], dict], ask: Callable[[str, str], str], rng: random.Random) -> list[dict]:
    """Per session: handover, then five two-choice questions answered from the handover alone."""
    all_sources = [C.sources_in("\n".join(m["content"] for m in s["messages"])) for s in sessions]
    out = []
    for i, s in enumerate(sessions):
        truths = [x for x in all_sources[i] if len(x) > 4][:5]
        decoys = [x for j, srcs in enumerate(all_sources) if j != i for x in srcs if x not in all_sources[i] and len(x) > 4]
        if len(truths) < 5 or len(decoys) < 5:
            out.append({"session": s["name"], "skipped": "fewer than five mentioned sources"})
            continue
        st = C.ChatState(f"recall-{i}")
        h = C.write_handover(root / "runs" / "context" / "eval-root", st, s["messages"], summarise, None)  # never the owner's real index
        handover = Path(h["path"]).read_text(encoding="utf-8")
        correct = 0
        for t, d in zip(truths, rng.sample(decoys, 5)):
            options = [t, d]
            rng.shuffle(options)
            q = f"Which of these two items was mentioned in the topic?\nA) {options[0]}\nB) {options[1]}\nReply with the single letter A or B."
            ans = ask(handover, q).strip().upper()[:1]
            correct += (ans == "A" and options[0] == t) or (ans == "B" and options[1] == t)
        out.append({"session": s["name"], "correct": correct, "of": 5, "seed_tokens": h["seed_tokens"], "handover": h["path"]})
    return out
