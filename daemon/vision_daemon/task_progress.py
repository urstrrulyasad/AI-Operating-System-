"""Bounded in-memory progress mirror for mode switches and reconnects.

No raw arguments, tool results, screenshots or model reasoning are retained.
Only the existing user-facing request/reply and step metadata are mirrored.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import time

from .llm_client import validated_stream_timing


@dataclass
class TaskProgress:
    state: str = "idle"
    tool: str | None = None
    session_id: str = "default"
    request: str = ""
    reply: str = ""
    outcome: str = "idle"
    started_at: float | None = None
    finished_at: float | None = None
    tokens_per_sec: float = 0.0
    inference_timing: dict[str, float] | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)

    def observe(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        session = str(event.get("session_id", self.session_id))[:64]
        if kind != "user_message" and session != self.session_id:
            return
        if kind == "user_message":
            self.state = "thinking"
            self.tool = None
            self.tokens_per_sec = 0.0
            self.session_id = session
            self.request = str(event.get("text", ""))[:4000]
            self.reply = ""
            self.outcome = "running"
            self.started_at = time.time()
            self.finished_at = None
            self.inference_timing = None
            self.steps.clear()
        elif kind == "state":
            self.state = str(event.get("state", "idle"))[:32]
            self.tool = str(event["tool"])[:80] if event.get("tool") else None
        elif kind == "tool_event" and isinstance(event.get("event"), dict):
            step = event["event"]
            # Never mirror command arguments, paths, credentials, thought or result.
            self.steps.append({
                "step": len(self.steps) + 1,
                "tool": str(step.get("tool", "unknown"))[:80],
                "status": str(step.get("status", "unknown"))[:32],
                "tier": str(step.get("tier", "safe"))[:16],
                "arguments": {},
            })
            self.steps = self.steps[-24:]
        elif kind == "reply":
            self.reply = str(event.get("text", ""))[:4000]
            self.outcome = str(event.get("task_status") or "answered")[:32]
            self.finished_at = time.time()
            self.tool = None
            successful = self.outcome not in {"cancelled", "failed", "partial"}
            self.inference_timing = (validated_stream_timing(event.get("inference_timing"))
                                     if successful else None)
            rate = event.get("tokens_per_sec")
            self.tokens_per_sec = (float(rate) if successful and type(rate) in (float, int)
                                   and 0 < rate < 100000 else 0.0)

    def public_status(self) -> dict[str, Any]:
        return {"state": self.state, "outcome": self.outcome, "steps_done": len(self.steps)}

    def snapshot(self, session_id: str = "default") -> dict[str, Any]:
        if self.session_id != session_id:
            # No tool, count, timing, outcome or inference data crosses sessions.
            return TaskProgress(session_id=session_id).snapshot(session_id)
        return {**self.public_status(), "tool": self.tool, "request": self.request,
                "reply": self.reply, "started_at": self.started_at, "finished_at": self.finished_at,
                "tokens_per_sec": self.tokens_per_sec,
                "inference_timing": dict(self.inference_timing) if self.inference_timing else None,
                "steps": [dict(s) for s in self.steps]}
