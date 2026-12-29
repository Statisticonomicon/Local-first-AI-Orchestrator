"""
title: LFO Context Manager
author: local-first-orchestrator
version: 0.1.0
description: Notices when a chat moves to a new topic and offers Pin, Not yet or Aside (the buttons under a reply). Computes
  a small embedding of each of your messages with Open WebUI's own embedding model and sends it, with the message, to the
  orchestrator; nothing leaves this machine.
"""

import aiohttp
from pydantic import BaseModel, Field


class Filter:
    class Valves(BaseModel):
        api_url: str = Field("http://api:4100", description="The orchestrator's API, as seen from the Open WebUI container")
        api_token: str = Field("", description="LFO_API_TOKEN from the orchestrator's .env (the installer fills it)")
        embedding_model: str = Field("sentence-transformers/all-MiniLM-L6-v2", description="Open WebUI's cached embedding model")
        enabled: bool = True

    def __init__(self):
        self.valves = self.Valves()
        self._model = None

    def _embed(self, text: str) -> list:
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.valves.embedding_model, device="cpu")
        return [float(x) for x in self._model.encode(text[:4000])]

    @staticmethod
    def _text(content) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        return ""

    async def inlet(self, body: dict, __chat_id__=None, __event_emitter__=None) -> dict:
        if not self.valves.enabled or not __chat_id__:
            return body
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        if not users:
            return body
        text = self._text(users[-1].get("content"))
        if not text.strip():
            return body
        try:
            payload = {"chat_id": __chat_id__, "text": text, "embedding": self._embed(text)}
            async with aiohttp.ClientSession() as s:
                async with s.post(self.valves.api_url.rstrip("/") + "/context/turn", json=payload,
                                  headers={"Authorization": f"Bearer {self.valves.api_token}"}, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    out = await r.json()
        except Exception as exc:  # the chat must never break because context management is unavailable
            print(f"lfo context filter: {exc}")
            return body
        if out.get("suggest") and __event_emitter__:
            await __event_emitter__({"type": "notification", "data": {"type": "info", "content":
                "This looks like a new topic. Under the reply: Pin topic (save a handover and start fresh), Not yet, or Aside."}})
        return body
