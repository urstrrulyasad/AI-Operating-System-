"""Local persistent notes & user-preference memory tools."""

from __future__ import annotations

from typing import Any

from .registry import ToolContext, ToolRegistry


def _memory_save(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    key = str(args.get("key", "")).strip()
    value = str(args.get("value", ""))
    if not key:
        return {"ok": False, "error": "Key is required."}
    ctx.memory.save_note(key, value)
    return {"ok": True, "key": key, "saved": True}


def _memory_recall(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    key = str(args.get("key", "")).strip()
    note = ctx.memory.recall_note(key)
    if not note:
        return {"ok": False, "error": f"No note found for key '{key}'."}
    return {"ok": True, "note": note}


def _memory_list(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get("query", ""))
    return {"ok": True, "notes": ctx.memory.list_notes(query=query)}


def register(reg: ToolRegistry) -> None:
    reg.register(
        "memory_save",
        "Save a named note or user preference locally in SQLite.",
        {
            "type": "object",
            "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
            "required": ["key", "value"],
        },
        _memory_save,
    )
    reg.register(
        "memory_recall",
        "Recall a previously saved note by key.",
        {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
        },
        _memory_recall,
    )
    reg.register(
        "memory_list",
        "List or search locally saved notes.",
        {"type": "object", "properties": {"query": {"type": "string"}}},
        _memory_list,
    )
