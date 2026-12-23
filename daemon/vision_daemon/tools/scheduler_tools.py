"""Reminder & timer tools backed by SQLite."""

from __future__ import annotations

import time
from typing import Any

from .registry import ToolContext, ToolRegistry


def _reminder_create(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    title = str(args.get("title", "")).strip()
    in_minutes = float(args.get("in_minutes", 5))
    if not title:
        return {"ok": False, "error": "Reminder title is required."}
    due_at = time.time() + max(0.05, in_minutes * 60.0)
    rem = ctx.memory.create_reminder(title, due_at)
    return {"ok": True, "reminder": rem, "in_minutes": in_minutes}


def _reminder_list(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    status = args.get("status", "pending")
    return {"ok": True, "reminders": ctx.memory.list_reminders(status=status)}


def _reminder_cancel(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    rid = int(args.get("id", -1))
    ok = ctx.memory.cancel_reminder(rid)
    return {"ok": ok, "cancelled_id": rid if ok else None, "error": None if ok else f"Pending reminder #{rid} not found."}


def register(reg: ToolRegistry) -> None:
    reg.register(
        "reminder_create",
        "Create a timed reminder in N minutes.",
        {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "in_minutes": {"type": "number", "minimum": 0.05, "maximum": 43200},
            },
            "required": ["title", "in_minutes"],
        },
        _reminder_create,
    )
    reg.register(
        "reminder_list",
        "List pending or past reminders.",
        {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["pending", "fired", "cancelled"]}},
        },
        _reminder_list,
    )
    reg.register(
        "reminder_cancel",
        "Cancel a pending reminder by numeric ID.",
        {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
        _reminder_cancel,
    )
