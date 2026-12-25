"""Universal desktop GUI control tools (AT-SPI2/OCR read, click, type, hotkey, scroll).

Executed strictly in the active unlocked desktop user session via desktop_broker
(never as root) and guarded inside gui_control against password fields, lock
screens, polkit/sudo dialogs, and Vision's own approval modals.
"""

from __future__ import annotations

from typing import Any

from .. import gui_control
from .registry import ToolContext, ToolRegistry


def _gui_inspect(args: dict[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
    _ = ctx
    return gui_control.inspect_screen(allow_ocr_fallback=bool(args.get("allow_ocr_fallback", True)))


def _gui_click_element(args: dict[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
    _ = ctx
    return gui_control.click_element(
        str(args.get("query", "")),
        button=str(args.get("button", "left")),
        double=bool(args.get("double", False)),
    )


def _gui_type(args: dict[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
    _ = ctx
    return gui_control.type_text(str(args.get("text", "")), submit=bool(args.get("submit", False)))


def _gui_hotkey(args: dict[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
    _ = ctx
    return gui_control.press_hotkey(str(args.get("keys", "")))


def _gui_scroll(args: dict[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
    _ = ctx
    return gui_control.scroll(str(args.get("direction", "down")), int(args.get("amount", 3)))


def register(reg: ToolRegistry) -> None:
    reg.register(
        "gui_inspect",
        "Inspect interactive buttons, inputs, menus, and text in the active desktop window (AT-SPI2 with OCR fallback).",
        {
            "type": "object",
            "properties": {"allow_ocr_fallback": {"type": "boolean"}},
        },
        _gui_inspect,
    )
    reg.register(
        "gui_click_element",
        "Click a visible UI button, menu item, tab, or label in the active app by name.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 120},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "double": {"type": "boolean"},
            },
            "required": ["query"],
        },
        _gui_click_element,
    )
    reg.register(
        "gui_type",
        "Type text into the focused input field (automatically blocked on password fields and approval dialogs).",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 2000},
                "submit": {"type": "boolean"},
            },
            "required": ["text"],
        },
        _gui_type,
    )
    reg.register(
        "gui_hotkey",
        "Press a validated keyboard shortcut chord (e.g. ctrl+s, ctrl+shift+p, enter, escape).",
        {
            "type": "object",
            "properties": {"keys": {"type": "string", "minLength": 1, "maxLength": 64}},
            "required": ["keys"],
        },
        _gui_hotkey,
    )
    reg.register(
        "gui_scroll",
        "Scroll the active desktop window up, down, left, or right.",
        {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                "amount": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["direction"],
        },
        _gui_scroll,
    )
