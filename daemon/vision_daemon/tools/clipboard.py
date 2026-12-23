"""Wayland clipboard & desktop notification tools."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

from .registry import ToolContext, ToolRegistry


def _clipboard_read(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if shutil.which("wl-paste") is None:
        return {"ok": False, "error": "wl-paste is not available on this host."}
    proc = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=5, check=False)
    return {"ok": proc.returncode == 0, "text": proc.stdout[:8000], "error": proc.stderr.strip() or None}


def _clipboard_write(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    text = str(args.get("text", ""))
    if shutil.which("wl-copy") is None:
        return {"ok": False, "error": "wl-copy is not available on this host."}
    proc = subprocess.run(["wl-copy"], input=text, text=True, timeout=5, check=False)
    return {"ok": proc.returncode == 0, "length": len(text), "error": proc.stderr.strip() or None}


def _notify_send(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    title = str(args.get("title", "Vision OS"))
    body = str(args.get("body", ""))
    if shutil.which("notify-send") is None:
        return {"ok": True, "delivered": False, "note": "notify-send unavailable; logged to HUD.", "title": title, "body": body}
    proc = subprocess.run(["notify-send", title, body], capture_output=True, text=True, timeout=5, check=False)
    return {"ok": proc.returncode == 0, "delivered": proc.returncode == 0, "title": title, "body": body}


def register(reg: ToolRegistry) -> None:
    reg.register(
        "clipboard_read",
        "Read current Wayland clipboard text.",
        {"type": "object", "properties": {}},
        _clipboard_read,
    )
    reg.register(
        "clipboard_write",
        "Copy text into the Wayland clipboard.",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        _clipboard_write,
    )
    reg.register(
        "notify_send",
        "Send a desktop notification.",
        {
            "type": "object",
            "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
            "required": ["body"],
        },
        _notify_send,
    )
