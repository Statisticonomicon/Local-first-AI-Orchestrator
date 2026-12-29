"""
title: LFO Tags
author: local-first-orchestrator
version: 0.1.0
description: Start a chat message with #task to hand it to the orchestrator as a job instead of chatting about it. Other
  tags set how it runs: #local, #frontier, #opus, #fable (level); #cheap, #fast, #accurate (goal); #critical, #throwaway
  (importance); #cloud (the data may leave the machine; the default is that it never does); #type:config_file (kind of
  work). The chat replies with the job's number; results appear on the orchestrator's web page.
"""

import re

import aiohttp
from pydantic import BaseModel, Field


class Filter:
    class Valves(BaseModel):
        api_url: str = Field("http://api:4100", description="The orchestrator's API, as seen from the Open WebUI container")
        api_token: str = Field("", description="LFO_API_TOKEN from the orchestrator's .env (the installer fills it)")
        web_url: str = Field("http://127.0.0.1:4101", description="The orchestrator's web page, as seen from your browser")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __event_emitter__=None) -> dict:
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        if not users or not isinstance(users[-1].get("content"), str) or not re.search(r"(?<!\w)#task\b", users[-1]["content"]):
            return body
        text = users[-1]["content"]
        m = re.search(r"#type:([a-z_]+)", text)
        task_type = m.group(1) if m else "chat_turn"
        clean = re.sub(r"#type:[a-z_]+|(?<!\w)#task\b", "", text).strip()
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(self.valves.api_url.rstrip("/") + "/tasks/from-text", json={"text": clean, "task_type": task_type},
                                  headers={"Authorization": f"Bearer {self.valves.api_token}"}, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    out = await r.json()
        except Exception as exc:
            out = {"error": str(exc)}
        if out.get("run_id"):
            note = f"Handed to the orchestrator as job {out['task_id']} ({task_type}). Follow it at {self.valves.web_url}/task/{out['task_id']}"
            users[-1]["content"] = f"(The user handed a request to the orchestrator; it is now job {out['task_id']}. Reply with exactly: {note})"
        else:
            note = f"The orchestrator refused the task: {out.get('error', out)}"
            users[-1]["content"] = f"(Tell the user, in one sentence: {note})"
        if __event_emitter__:
            await __event_emitter__({"type": "notification", "data": {"type": "success" if out.get("run_id") else "error", "content": note}})
        return body
