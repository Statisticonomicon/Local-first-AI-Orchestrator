"""
title: LFO Topic
author: local-first-orchestrator
version: 0.1.0
description: Pin topic (write a handover for the finished topic and open a new chat from a short seed), Not yet (stop
  suggesting for a while), Aside (this is a tangent that will return).
"""

import time
import uuid

import aiohttp
from pydantic import BaseModel, Field


class Action:
    actions = [{"id": "pin", "name": "Pin topic"}, {"id": "not_yet", "name": "Not yet"}, {"id": "aside", "name": "Aside"}]

    class Valves(BaseModel):
        api_url: str = Field("http://api:4100", description="The orchestrator's API, as seen from the Open WebUI container")
        api_token: str = Field("", description="LFO_API_TOKEN from the orchestrator's .env (the installer fills it)")

    def __init__(self):
        self.valves = self.Valves()

    async def action(self, body: dict, __id__=None, __user__=None, __event_emitter__=None, __model__=None):
        chat_id = body.get("chat_id")
        payload = {"chat_id": chat_id, "action": __id__, "messages": [{"role": m.get("role"), "content": m.get("content")} for m in body.get("messages", [])]}
        async with aiohttp.ClientSession() as s:
            async with s.post(self.valves.api_url.rstrip("/") + "/context/action", json=payload,
                              headers={"Authorization": f"Bearer {self.valves.api_token}"}, timeout=aiohttp.ClientTimeout(total=300)) as r:
                out = await r.json()
        if not out.get("ok"):
            await __event_emitter__({"type": "notification", "data": {"type": "error", "content": f"Topic action failed: {out.get('error', out)}"}})
            return
        if __id__ != "pin":
            await __event_emitter__({"type": "notification", "data": {"type": "success", "content": "Not yet: no suggestions for a while." if __id__ == "not_yet" else "Aside noted: the topic continues."}})
            return
        new_id = await self._new_chat(__user__, body.get("model") or (__model__ or {}).get("id"), out["title"], out["seed"])
        await __event_emitter__({"type": "notification", "data": {"type": "success", "content":
            f"Pinned \"{out['title']}\" ({out['seed_tokens']} tokens of seed). Continue in the new chat: /c/{new_id}"}})

    @staticmethod
    async def _new_chat(user: dict, model: str, title: str, seed: str) -> str:
        from open_webui.models.chats import ChatForm, Chats
        now = int(time.time())
        mid = str(uuid.uuid4())
        message = {"id": mid, "parentId": None, "childrenIds": [], "role": "assistant", "content": seed, "timestamp": now, "model": model}
        chat = {"title": f"{title} (continued)", "models": [model] if model else [], "history": {"messages": {mid: message}, "currentId": mid},
                "messages": [message], "tags": [], "timestamp": now * 1000}
        new_id = str(uuid.uuid4())
        await Chats.insert_new_chat(new_id, user["id"], ChatForm(chat=chat))
        return new_id
