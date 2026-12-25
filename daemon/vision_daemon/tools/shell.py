"""Risk-gated shell execution tool (already evaluated by SafetyGate before running)."""

from __future__ import annotations

import asyncio
import os
import shlex
import signal
from typing import Any

from .registry import ToolContext, ToolRegistry

MAX_OUTPUT_CHARS = 8000


def _minimal_env() -> dict[str, str]:
    """Pass only minimal safe environment variables to child commands."""
    keep = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env.setdefault("TERM", "dumb")
    return env


def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    try:
        if os.name != "nt" and hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


async def _shell_exec(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    cmd = str(args.get("command", "")).strip()
    timeout = max(1, min(60, int(args.get("timeout_seconds", 20))))
    if not cmd:
        return {"ok": False, "error": "Empty command."}

    has_shell_ops = any(op in cmd for op in ("|", ";", "&&", "||", ">", "<", "$", "`"))
    proc: asyncio.subprocess.Process | None = None
    try:
        kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "env": _minimal_env(),
        }
        if os.name != "nt":
            kwargs["start_new_session"] = True
        if has_shell_ops:
            proc = await asyncio.create_subprocess_shell(cmd, **kwargs)
        else:
            argv = shlex.split(cmd)
            proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.CancelledError:
        if proc is not None:
            _kill_process_group(proc)
            await proc.communicate()
        raise
    except asyncio.TimeoutError:
        if proc is not None:
            _kill_process_group(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except Exception:
                pass
        return {"ok": False, "error": f"Command timed out after {timeout}s."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    stdout = stdout_b.decode("utf-8", errors="replace")[:MAX_OUTPUT_CHARS]
    stderr = stderr_b.decode("utf-8", errors="replace")[:MAX_OUTPUT_CHARS]
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": stdout.strip(),
        "stderr": stderr.strip(),
    }


def register(reg: ToolRegistry) -> None:
    reg.register(
        "shell_exec",
        "Run a shell command (read-only allowlisted commands auto-run; others require confirmation; sealed paths blocked).",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string", "minLength": 1, "maxLength": 2048},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60},
            },
            "required": ["command"],
        },
        _shell_exec,
    )
