"""The collections voice agent (text-only here: ASR/TTS are out of scope).

This is production v9 wired to the tools. Make it work correctly. You may change anything in this file
(prompt, tool handling, add deterministic helpers or new tools), as long as the Agent interface stays:

    agent = Agent(tools: ToolRunner, now: datetime, customer: dict)
    reply: str = agent.respond(customer_utterance: str | None)   # None = start of call

`customer` has keys: name, loan_id, language.
"""
from __future__ import annotations
import json
from datetime import datetime, timedelta
from pathlib import Path

from llm import chat
from tools import TOOL_SCHEMAS, ToolRunner

PROMPT_FILE = Path(__file__).parent / "prompts" / "v9.md"  # baseline kept for before/after comparison
MAX_TOOL_ROUNDS = 6


class Agent:
    def __init__(self, tools: ToolRunner, now: datetime, customer: dict):
        self.tools = tools
        self.now = now
        self.customer = customer
        today = now.date()
        system = PROMPT_FILE.read_text().format(
            now_ist=now.strftime("%A %d %B %Y, %H:%M"), customer_name=customer["name"], loan_id=customer["loan_id"],
            language=customer["language"], today=today.isoformat(),
            tomorrow=(today + timedelta(days=1)).isoformat(), day_after=(today + timedelta(days=2)).isoformat())
        self.messages = [{"role": "system", "content": system}]

    def respond(self, customer_utterance: str | None) -> str:
        if customer_utterance is None:
            self.messages.append({"role": "user", "content": "[call connected]"})
        else:
            self.messages.append({"role": "user", "content": customer_utterance})
        for _ in range(MAX_TOOL_ROUNDS):
            msg = chat(self.messages, tools=TOOL_SCHEMAS)
            self.messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
            calls = msg.get("tool_calls") or []
            if not calls:
                return msg.get("content") or ""
            for tc in calls:
                args = json.loads(tc["function"].get("arguments") or "{}")
                result = self.tools.run(tc["function"]["name"], args)
                self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
            if self.tools.ended:
                return msg.get("content") or ""
        return msg.get("content") or ""
