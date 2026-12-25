"""User-session executor: accepts only typed operations from the Vision core.

No arbitrary argv, shell or privilege escalation is exposed by
the bridge. The installed helper still requires normal system authentication.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from typing import Any

from jsonschema import Draft202012Validator

from .app_discovery import discover_apps, launch_discovered_app
from .app_installer import APT_NAME_RE, FLATPAK_ID_RE, InstallPlan, launch_install_terminal
from .desktop_broker import MAX_MESSAGE, SESSION_TOOLS, SOCKET_PATH, active_local_uid, peer_uid
from .desktop_env import resolve_desktop_env
from . import gui_control
from .tools import build_default_registry
from .workspace import WORKSPACE_TOOLS, execute_workspace


def session_unlocked() -> bool:
    if os.getuid() != active_local_uid():
        return False
    # swaylock does not consistently set logind LockedHint on standalone compositors.
    if not shutil.which("pgrep"):
        return False
    try:
        return subprocess.run(
            ["pgrep", "-u", str(os.getuid()), "-x", "swaylock"], capture_output=True,
            timeout=2, check=False,
        ).returncode == 1
    except (OSError, subprocess.SubprocessError):
        return False


async def execute_operation(operation: str, arguments: Any) -> dict[str, Any]:
    if not isinstance(arguments, dict) or not await asyncio.to_thread(session_unlocked):
        return {"ok": False, "error": "Desktop session is locked or inactive."}
    if not resolve_desktop_env()[1]:
        return {"ok": False, "error": "No desktop display available."}
    if operation == "desktop_normal_mode":
        if arguments:
            return {"ok": False, "error": "Invalid desktop mode arguments."}
        # Fixed executable and fixed mode, not exposed to the LLM registry.
        env, _ = resolve_desktop_env()
        try:
            result = await asyncio.to_thread(
                subprocess.run, ["/usr/local/bin/vision-mode", "normal"],
                env=env, capture_output=True, timeout=6, check=False,
            )
            return {"ok": result.returncode == 0}
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "error": "Desktop mode switch unavailable."}
    if operation == "discovered_app":
        desktop_id = arguments.get("desktop_id")
        if set(arguments) != {"desktop_id"} or not isinstance(desktop_id, str):
            return {"ok": False, "error": "Invalid desktop identifier."}
        app = next((a for a in discover_apps() if a.desktop_id == desktop_id), None)
        if app is None:
            return {"ok": False, "error": "Application is not available in this session."}
        return await asyncio.to_thread(launch_discovered_app, app)
    if operation == "package_install":
        if set(arguments) != {"app", "apt_pkg", "flatpak_id"} or not all(isinstance(v, str) for v in arguments.values()):
            return {"ok": False, "error": "Invalid install plan."}
        name, apt, flatpak = arguments["app"], arguments["apt_pkg"], arguments["flatpak_id"]
        if (not name or len(name) > 80 or not (apt or flatpak)
                or (apt and not APT_NAME_RE.fullmatch(apt))
                or (flatpak and not FLATPAK_ID_RE.fullmatch(flatpak))):
            return {"ok": False, "error": "Invalid package identifiers."}
        result = await asyncio.to_thread(launch_install_terminal, InstallPlan(name, apt, flatpak))
        if result.get("ok"):
            result["pending"] = True
            result["summary"] = f"Installer opened for {name}; installation is not yet verified."
        return result
    if operation == "gui_inspect":
        allow_ocr = bool(arguments.get("allow_ocr_fallback", True))
        return await asyncio.to_thread(gui_control.inspect_screen, allow_ocr_fallback=allow_ocr)
    if operation == "gui_click":
        if "x" not in arguments or "y" not in arguments:
            return {"ok": False, "error": "gui_click requires x and y coordinates."}
        return await asyncio.to_thread(
            gui_control.click_xy,
            arguments["x"],
            arguments["y"],
            button=str(arguments.get("button", "left")),
            double=bool(arguments.get("double", False)),
        )
    if operation == "gui_click_element":
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "error": "gui_click_element requires a non-empty query."}
        return await asyncio.to_thread(
            gui_control.click_element,
            query,
            button=str(arguments.get("button", "left")),
            double=bool(arguments.get("double", False)),
        )
    if operation == "gui_type":
        text = arguments.get("text")
        if not isinstance(text, str) or not text:
            return {"ok": False, "error": "gui_type requires non-empty text."}
        return await asyncio.to_thread(gui_control.type_text, text, submit=bool(arguments.get("submit", False)))
    if operation == "gui_hotkey":
        keys = arguments.get("keys")
        if not isinstance(keys, str) or not keys.strip():
            return {"ok": False, "error": "gui_hotkey requires a key chord."}
        return await asyncio.to_thread(gui_control.press_hotkey, keys)
    if operation == "gui_scroll":
        return await asyncio.to_thread(
            gui_control.scroll,
            str(arguments.get("direction", "down")),
            int(arguments.get("amount", 3)),
        )
    if operation in WORKSPACE_TOOLS:
        spec = build_default_registry().get(operation)
        if spec is None or set(arguments) - set(spec.parameters.get("properties", {})) or not Draft202012Validator(spec.parameters).is_valid(arguments):
            return {"ok": False, "error": "Invalid workspace arguments."}
        return await asyncio.to_thread(execute_workspace, operation, arguments)
    if operation not in SESSION_TOOLS:
        return {"ok": False, "error": "Unsupported desktop operation."}
    spec = build_default_registry().get(operation)
    if spec is None or set(arguments) - set(spec.parameters.get("properties", {})):
        return {"ok": False, "error": "Invalid desktop arguments."}
    if not Draft202012Validator(spec.parameters).is_valid(arguments):
        return {"ok": False, "error": "Invalid desktop arguments."}
    # These handlers use desktop state, not daemon memory or configuration.
    result = await asyncio.to_thread(spec.handler, arguments, None)
    if result.get("desktop_delegate") or result.get("delivered") is False:
        return {"ok": False, "error": result.get("error") or "Desktop action was not completed."}
    return result


async def run_client() -> None:
    import pwd

    core_uid = pwd.getpwnam("vision").pw_uid
    while True:
        writer = None
        try:
            # Reject connections to a socket impersonating the core.
            reader, writer = await asyncio.open_unix_connection(str(SOCKET_PATH), limit=MAX_MESSAGE)
            if peer_uid(writer) != core_uid:
                raise OSError("unexpected desktop broker owner")
            while raw := await reader.readline():
                request = json.loads(raw)
                try:
                    result = await execute_operation(request.get("operation"), request.get("arguments"))
                except Exception as exc:
                    result = {"ok": False, "error": f"Desktop operation failed: {type(exc).__name__}."}
                # Do not include unbounded desktop output.
                response = json.dumps({"id": request.get("id"), "result": result}).encode() + b"\n"
                if len(response) > MAX_MESSAGE:
                    response = json.dumps({"id": request.get("id"), "result": {"ok": False, "error": "Desktop output too large."}}).encode() + b"\n"
                writer.write(response)
                await writer.drain()
        except (OSError, ValueError, AttributeError):
            pass
        finally:
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
        await asyncio.sleep(2)


def main() -> None:
    asyncio.run(run_client())


if __name__ == "__main__":
    main()
