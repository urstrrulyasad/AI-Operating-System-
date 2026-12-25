"""Safe Wayland/X11 desktop environment resolver for Vision OS app launchers.

When vision-daemon runs under systemd (`vision-daemon.service`), WAYLAND_DISPLAY,
XDG_RUNTIME_DIR, and DBUS_SESSION_BUS_ADDRESS are not inherited automatically.
This helper locates an active Wayland socket accessible to the *current* process
UID (never escalates privileges, never touches another user's private socket).
"""

from __future__ import annotations

import os
from pathlib import Path


def resolve_desktop_env() -> tuple[dict[str, str], bool]:
    """Return `(env_dict, has_display)` for launching GUI apps cleanly.

    When running inside the hardened `vision-daemon.service` sandbox
    (`VISION_SERVICE_MODE=1`, which enforces NoNewPrivileges=yes, PrivateTmp=yes,
    and ProtectSystem=strict), return `has_display=False` so GUI apps are always
    delegated to the user's real Wayland session (`vision-desktop`) instead of
    launching broken inside the daemon sandbox.
    """
    env = os.environ.copy()
    if env.get("VISION_SERVICE_MODE") == "1":
        return env, False

    # Already inside a Wayland/X11 session (e.g., interactive/dev runs)
    if env.get("WAYLAND_DISPLAY") and env.get("XDG_RUNTIME_DIR"):
        if not env.get("DBUS_SESSION_BUS_ADDRESS"):
            bus = Path(env["XDG_RUNTIME_DIR"]) / "bus"
            if bus.exists():
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
        return env, True

    if os.name == "nt":
        return env, True

    uid = os.getuid() if hasattr(os, "getuid") else -1
    candidates: list[Path] = []
    if env.get("XDG_RUNTIME_DIR"):
        candidates.append(Path(env["XDG_RUNTIME_DIR"]))
    if uid >= 0:
        candidates.append(Path(f"/run/user/{uid}"))

    for rt_dir in candidates:
        if not rt_dir.is_dir():
            continue
        for sock in sorted(rt_dir.glob("wayland-*")):
            if sock.name.endswith(".lock"):
                continue
            if os.access(sock, os.R_OK | os.W_OK):
                env["XDG_RUNTIME_DIR"] = str(rt_dir)
                env["WAYLAND_DISPLAY"] = sock.name
                bus = rt_dir / "bus"
                if bus.exists() and not env.get("DBUS_SESSION_BUS_ADDRESS"):
                    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
                if Path("/tmp/.X11-unix/X0").exists() and not env.get("DISPLAY"):
                    env["DISPLAY"] = ":0"
                return env, True

    if env.get("DISPLAY"):
        return env, True
    if Path("/tmp/.X11-unix/X0").exists():
        env["DISPLAY"] = ":0"
        return env, True

    return env, False
