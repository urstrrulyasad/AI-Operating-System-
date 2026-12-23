"""WebSocket PTY bridge for the Vision HUD embedded terminal.

Uses native POSIX `pty` on Linux (Vision OS ISO) and degrades gracefully on Windows dev hosts.
Enforces resize bounds; caller (`main.py`) enforces Origin, auth, and integrity lock.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import struct
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect


async def handle_terminal_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    if os.name == "nt":
        await websocket.send_text(
            "\r\n\x1b[1;31m[Vision Terminal]\x1b[0m Native PTY requires Linux (Debian/Vision OS ISO).\r\n"
            "You are running the Windows dev preview; use PowerShell or boot the ISO in QEMU.\r\n"
        )
        try:
            while True:
                msg = await websocket.receive_text()
                await websocket.send_text(f"\r\n> {msg[:1024]}\r\n")
        except WebSocketDisconnect:
            return

    import fcntl
    import pty
    import termios

    shell = shutil.which("bash") or "/bin/sh"
    master_fd, slave_fd = pty.openpty()
    proc = await asyncio.create_subprocess_exec(
        shell,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        start_new_session=True,
        env={**os.environ, "TERM": "xterm-256color"},
    )
    os.close(slave_fd)

    loop = asyncio.get_running_loop()
    read_queue: asyncio.Queue[bytes | None] = asyncio.Queue()

    def _on_readable() -> None:
        try:
            data = os.read(master_fd, 4096)
            read_queue.put_nowait(data if data else None)
        except OSError:
            read_queue.put_nowait(None)

    loop.add_reader(master_fd, _on_readable)

    async def _pump_out() -> None:
        while True:
            chunk = await read_queue.get()
            if chunk is None:
                break
            await websocket.send_text(chunk.decode("utf-8", errors="replace"))

    async def _pump_in() -> None:
        while True:
            raw = await websocket.receive_text()
            if raw.startswith("{") and '"resize"' in raw:
                try:
                    info: dict[str, Any] = json.loads(raw)
                    if info.get("type") == "resize":
                        rows = max(1, min(200, int(info.get("rows", 24))))
                        cols = max(1, min(500, int(info.get("cols", 80))))
                        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                        continue
                except Exception:
                    pass
            os.write(master_fd, raw.encode("utf-8")[:4096])

    out_task = asyncio.create_task(_pump_out())
    in_task = asyncio.create_task(_pump_in())
    try:
        done, pending = await asyncio.wait({out_task, in_task}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            _ = task.exception() if not task.cancelled() else None
    except WebSocketDisconnect:
        pass
    finally:
        loop.remove_reader(master_fd)
        try:
            os.close(master_fd)
        except OSError:
            pass
        if proc.returncode is None:
            proc.terminate()
