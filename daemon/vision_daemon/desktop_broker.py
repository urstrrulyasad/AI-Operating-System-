"""Local desktop execution channel. No HTTP endpoint accepts executable argv.

The core sends only authorized, typed operations to the active local login
session. Kernel peer credentials bind the connection to that user; responses
are correlated to a single request and awaited before the next agent step.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import struct
import subprocess
import uuid
from pathlib import Path
from typing import Any

SOCKET_PATH = Path("/run/vision/desktop.sock")
SESSION_TOOLS = frozenset({
    "app_launch", "window_list", "window_control", "system_volume",
    "system_brightness", "clipboard_read", "clipboard_write", "notify_send",
    "gui_inspect", "gui_click_element", "gui_type", "gui_hotkey", "gui_scroll",
})
MAX_MESSAGE = 128 * 1024


def active_local_uid() -> int | None:
    """Resolve one unambiguous active, unlocked, local seat (including tty autologin)."""
    try:
        sessions = subprocess.run(
            ["loginctl", "list-sessions", "--no-legend", "--no-pager"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout
        users = set()
        for line in sessions.splitlines()[:32]:
            if not line.split():
                continue
            sid = line.split()[0]
            raw = subprocess.run(
                ["loginctl", "show-session", sid, "-p", "User", "-p", "Active",
                 "-p", "Remote", "-p", "Seat", "-p", "LockedHint"],
                capture_output=True, text=True, timeout=2, check=True,
            ).stdout
            p = dict(x.split("=", 1) for x in raw.splitlines() if "=" in x)
            if (p.get("Active") == "yes" and p.get("Remote") == "no"
                    and p.get("Seat") and p.get("LockedHint") == "no"):
                uid = int(p["User"])
                if uid != 0:
                    users.add(uid)
        return next(iter(users)) if len(users) == 1 else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def peer_uid(writer: asyncio.StreamWriter) -> int:
    sock = writer.get_extra_info("socket")
    if sock is None:
        raise OSError("missing Unix peer credentials")
    _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    return uid


class DesktopBroker:
    def __init__(self, path: Path = SOCKET_PATH) -> None:
        self.path = path
        self.server: asyncio.AbstractServer | None = None
        self.peer: tuple[int, asyncio.StreamReader, asyncio.StreamWriter] | None = None
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        # RuntimeDirectory is owned by the service account; it is not world writable.
        if self.path.exists() and not self.path.is_socket():
            raise OSError("desktop broker path is not a Unix socket")
        self.path.unlink(missing_ok=True)
        self.server = await asyncio.start_unix_server(self._connect, path=str(self.path), limit=MAX_MESSAGE)
        try:
            if self.path == SOCKET_PATH:
                # Dedicated group shared only with installed login users. The service
                # retains its existing primary group for private database files.
                import grp

                os.chown(self.path, -1, grp.getgrnam("vision-desktop").gr_gid)
                # AF_UNIX connect requires write permission for the dedicated group;
                # SO_PEERCRED and the active-seat check still authorize each request.
                os.chmod(self.path, 0o660)  # nosec B103
            else:
                os.chmod(self.path, 0o600)
        except (OSError, KeyError):
            await self.close()
            raise OSError("Cannot secure desktop broker socket") from None

    async def _connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            uid = peer_uid(writer)
            if uid != await asyncio.to_thread(active_local_uid):
                writer.close()
                return
            async with self.lock:
                if self.peer:
                    previous_uid, previous_reader, previous_writer = self.peer
                    if previous_uid == uid and not previous_reader.at_eof() and not previous_writer.is_closing():
                        # No competing connection may replace a currently active executor.
                        writer.close()
                        return
                    previous_writer.close()
                self.peer = (uid, reader, writer)
        except (OSError, AttributeError, ValueError):
            writer.close()

    async def execute(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with self.lock:
            if not self.peer:
                return {"ok": False, "error": "Desktop executor is unavailable. Log in to Vision OS."}
            uid, reader, writer = self.peer
            if uid != await asyncio.to_thread(active_local_uid) or reader.at_eof() or writer.is_closing():
                writer.close()
                self.peer = None
                return {"ok": False, "error": "No active unlocked desktop session."}
            request_id = uuid.uuid4().hex
            dispatched = False
            try:
                packet = json.dumps({"id": request_id, "operation": operation, "arguments": arguments}).encode() + b"\n"
                if len(packet) > MAX_MESSAGE:
                    return {"ok": False, "error": "Desktop request too large."}
                writer.write(packet)
                dispatched = True
                await asyncio.wait_for(writer.drain(), 3)
                raw = await asyncio.wait_for(reader.readline(), 25 if operation == "file_read" else 15)
                data = json.loads(raw)
                result = data.get("result")
                if data.get("id") != request_id or not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
                    raise ValueError("invalid desktop result")
                # This field describes the broker transport, not executor output.
                result.pop("outcome_unknown", None)
                return result
            except (OSError, TimeoutError, ValueError, AttributeError):
                writer.close()
                self.peer = None
                if not dispatched:
                    return {"ok": False, "error": "Could not send desktop request."}
                return {"ok": False, "outcome_unknown": True,
                        "error": "Desktop receipt missing or invalid; not retried."}
            except asyncio.CancelledError:
                writer.close()
                self.peer = None
                raise

    async def close(self) -> None:
        if self.peer:
            self.peer[2].close()
            self.peer = None
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
            self.path.unlink(missing_ok=True)
