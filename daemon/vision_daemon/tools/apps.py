"""GUI app launcher & Wayland window controls (safe allowlist)."""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import Any

from ..desktop_env import resolve_desktop_env
from .registry import ToolContext, ToolRegistry

ALLOWLISTED_APPS: dict[str, list[str]] = {
    "terminal": ["foot"],
    "files": ["thunar"],
    "browser": ["chromium"],
    "editor": ["mousepad"],
    "calculator": ["gnome-calculator"],
    "monitor": ["foot", "-e", "htop"],
}


def _app_launch(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    app_name = str(args.get("app", "")).strip().lower()
    if app_name == "editor" and shutil.which("subl"):
        cmd = ["subl"]
    else:
        cmd = ALLOWLISTED_APPS.get(app_name)
    if not cmd:
        return {
            "ok": False,
            "error": f"App '{app_name}' is not allowlisted. Choose from: {', '.join(sorted(ALLOWLISTED_APPS))}",
        }
    exe = shutil.which(cmd[0])
    if exe is None:
        return {"ok": False, "error": f"Executable '{cmd[0]}' is not installed on this host."}

    env, has_display = resolve_desktop_env()
    if not has_display:
        # Running as headless system service on a separate user's desktop:
        # delegate strictly allowlisted launch to the active user session (vision-voice).
        return {
            "ok": True,
            "launched": app_name,
            "command": cmd,
            "desktop_delegate": {"kind": "allowlisted_app", "app": app_name, "argv": cmd},
        }
    try:
        proc = subprocess.Popen(
            [exe, *cmd[1:]],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(0.12)
        rc = proc.poll()
        if rc is not None and rc != 0:
            return {
                "ok": False,
                "error": f"'{app_name}' exited immediately (code {rc}). Delegating to desktop session.",
                "desktop_delegate": {"kind": "allowlisted_app", "app": app_name, "argv": cmd},
            }
        return {"ok": True, "launched": app_name, "command": cmd}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _window_list(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if shutil.which("wlrctl") is None:
        return {"ok": False, "error": "wlrctl is not available on this host."}
    env, _ = resolve_desktop_env()
    proc = subprocess.run(["wlrctl", "toplevel", "list"], env=env, capture_output=True, text=True, timeout=5, check=False)
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return {"ok": proc.returncode == 0, "windows": lines, "error": proc.stderr.strip() or None}


def _window_control(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action", "focus")).lower()
    title = str(args.get("title", "")).strip()
    if action not in {"focus", "minimize", "close"} or not title:
        return {"ok": False, "error": "Provide action (focus|minimize|close) and window title."}
    if shutil.which("wlrctl") is None:
        return {"ok": False, "error": "wlrctl is not available on this host."}
    env, _ = resolve_desktop_env()
    proc = subprocess.run(
        ["wlrctl", "toplevel", action, f"title:{title}"],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return {"ok": proc.returncode == 0, "action": action, "title": title, "error": proc.stderr.strip() or None}


def register(reg: ToolRegistry) -> None:
    reg.register(
        "app_launch",
        "Launch an allowlisted desktop app (terminal, files, browser, editor, calculator, monitor).",
        {
            "type": "object",
            "properties": {"app": {"type": "string", "enum": sorted(ALLOWLISTED_APPS.keys())}},
            "required": ["app"],
        },
        _app_launch,
    )
    reg.register(
        "window_list",
        "List open Wayland desktop windows.",
        {"type": "object", "properties": {}},
        _window_list,
    )
    reg.register(
        "window_control",
        "Focus, minimize, or close an open Wayland window by title.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["focus", "minimize", "close"]},
                "title": {"type": "string"},
            },
            "required": ["action", "title"],
        },
        _window_control,
    )
