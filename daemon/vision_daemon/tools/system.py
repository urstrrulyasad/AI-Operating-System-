"""System telemetry, volume, brightness, network, power & integrity status tools."""

from __future__ import annotations

import os
import re
import platform
import shutil
import subprocess
import time
from datetime import datetime
from typing import Any

import psutil

from .registry import ToolContext, ToolRegistry


def _run_quiet(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except Exception as exc:
        return 1, "", str(exc)


def collect_system_stats() -> dict[str, Any]:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/" if os.name != "nt" else os.getcwd())
    cpu_pct = psutil.cpu_percent(interval=0.05)
    temps: dict[str, float] = {}
    if hasattr(psutil, "sensors_temperatures"):
        try:
            for chip, entries in (psutil.sensors_temperatures() or {}).items():
                if entries:
                    temps[chip] = round(entries[0].current, 1)
        except Exception:
            pass
    battery = None
    if hasattr(psutil, "sensors_battery"):
        try:
            b = psutil.sensors_battery()
            if b:
                battery = {"percent": round(b.percent, 1), "plugged": bool(b.power_plugged)}
        except Exception:
            pass

    net = psutil.net_io_counters()
    return {
        "ok": True,
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu_percent": round(cpu_pct, 1),
        "cpu_cores_logical": psutil.cpu_count(logical=True) or 1,
        "cpu_cores_physical": psutil.cpu_count(logical=False) or 1,
        "ram_used_gb": round((mem.total - mem.available) / (1024**3), 2),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_percent": round(mem.percent, 1),
        "disk_used_gb": round(disk.used / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "disk_percent": round(disk.percent, 1),
        "uptime_minutes": round((time.time() - psutil.boot_time()) / 60.0, 1),
        "temperatures_c": temps,
        "battery": battery,
        "net_sent_mb": round(net.bytes_sent / (1024**2), 2),
        "net_recv_mb": round(net.bytes_recv / (1024**2), 2),
    }


def _system_stats(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = args.get("query")
    if query is None:
        return collect_system_stats()
    if not isinstance(query, str) or query not in {"time", "date"}:
        return {"ok": False, "error": "Unsupported system query."}
    # No shell, network time lookup or model call. Return the configured
    # computer clock with its actual local UTC offset, not guessed timezone.
    now = datetime.now().astimezone()
    if query == "date":
        return {"ok": True, "local_date": now.strftime("%A, %d %B %Y")}
    offset = now.strftime("%z")
    if not re.fullmatch(r"[+-]\d{4}", offset):
        return {"ok": False, "error": "Computer local time zone is unavailable."}
    return {"ok": True, "local_time": now.strftime("%H:%M"),
            "utc_offset": f"UTC{offset[:3]}:{offset[3:]}"}


def _system_volume(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from ..desktop_env import resolve_desktop_env

    action = str(args.get("action", "get")).lower()
    level = args.get("level")
    if os.name == "nt" or shutil.which("wpctl") is None:
        return {"ok": False, "error": "PipeWire (wpctl) is not available on this host."}
    env, _ = resolve_desktop_env()

    def _wp(cmd: list[str]) -> tuple[int, str, str]:
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=5, check=False)
        return p.returncode, p.stdout.strip(), p.stderr.strip()

    if action == "get":
        code, out, err = _wp(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        if code != 0:
            return {"ok": False, "error": err or "Output volume is unavailable."}
        match = re.fullmatch(r"Volume:\s*(\d{1,3}(?:\.\d{1,6})?)(?:\s*\[(MUTED)\])?", out, re.I)
        if not match:
            return {"ok": False, "error": "Output volume is unavailable."}
        return {"ok": True, "output": out, "volume_percent": round(float(match.group(1)) * 100, 1),
                "muted": match.group(2) is not None}
    if action == "mute":
        code, out, err = _wp(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"])
        return {"ok": code == 0, "muted": True, "error": err or None}
    if action == "unmute":
        code, out, err = _wp(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
        return {"ok": code == 0, "muted": False, "error": err or None}
    if action == "up":
        code, out, err = _wp(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"])
        return {"ok": code == 0, "action": "up", "error": err or None}
    if action == "down":
        code, out, err = _wp(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "10%-"])
        return {"ok": code == 0, "action": "down", "error": err or None}
    if action == "set" and level is not None:
        pct = max(0, min(100, int(level)))
        code, out, err = _wp(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct}%"])
        return {"ok": code == 0, "volume_percent": pct, "error": err or None}
    return {"ok": False, "error": "Invalid volume action. Use get, set, up, down, mute, or unmute."}


def _system_brightness(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    level = args.get("level")
    if os.name == "nt" or shutil.which("brightnessctl") is None:
        return {"ok": False, "error": "brightnessctl is not available on this host."}
    if level is None:
        # Machine-readable backlight output gives the measured percentage,
        # unlike "get", which returns hardware units (e.g. 320 of 500).
        code, out, err = _run_quiet(["brightnessctl", "--class=backlight", "--machine-readable", "info"])
        if code != 0:
            return {"ok": False, "error": err or "Screen brightness is unavailable."}
        fields = out.split(",")
        if (len(fields) != 5 or fields[1] != "backlight"
                or not re.fullmatch(r"[0-9]{1,10}", fields[2])
                or not re.fullmatch(r"[0-9]{1,3}%", fields[3])
                or not re.fullmatch(r"[0-9]{1,10}", fields[4])
                or int(fields[4]) <= 0 or int(fields[2]) > int(fields[4])
                or not 0 <= int(fields[3][:-1]) <= 100):
            return {"ok": False, "error": "Screen brightness is unavailable."}
        return {"ok": True, "raw": fields[2], "brightness_percent": int(fields[3][:-1])}
    pct = max(5, min(100, int(level)))
    code, out, err = _run_quiet(["brightnessctl", "set", f"{pct}%"])
    return {"ok": code == 0, "brightness_percent": pct, "output": out, "error": err or None}


def _network_status(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    addrs: dict[str, list[str]] = {}
    try:
        interfaces = psutil.net_if_addrs()
    except (PermissionError, psutil.AccessDenied):
        # A restricted session has unknown connectivity, not zero interfaces.
        # Do not try another enumerator after an explicit access denial.
        return {
            "ok": True,
            "status": "restricted",
            "interfaces": None,
            "warning": "Network status is unavailable. This session cannot read network interfaces.",
        }
    for iface, items in interfaces.items():
        ips = [i.address for i in items if i.family.name in {"AF_INET", "AF_INET6"}]
        if ips:
            addrs[iface] = ips
    result: dict[str, Any] = {"ok": True, "interfaces": addrs}
    if shutil.which("nmcli"):
        code, out, _ = _run_quiet(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])
        if code == 0:
            result["nmcli"] = out.splitlines()
    return result


def _network_toggle(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    kind = str(args.get("kind", "wifi")).lower()
    state = "on" if bool(args.get("enabled", True)) else "off"
    if not shutil.which("nmcli"):
        return {"ok": False, "error": "NetworkManager (nmcli) is not available on this host."}
    if kind == "wifi":
        code, out, err = _run_quiet(["nmcli", "radio", "wifi", state])
    else:
        code, out, err = _run_quiet(["nmcli", "networking", state])
    return {"ok": code == 0, "kind": kind, "state": state, "output": out, "error": err or None}


def _system_power(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action", "")).lower()
    if os.name == "nt" or shutil.which("systemctl") is None:
        return {"ok": False, "error": f"Power action '{action}' requires systemd on Linux."}
    mapping = {
        "sleep": ["systemctl", "suspend"],
        "reboot": ["systemctl", "reboot"],
        "shutdown": ["systemctl", "poweroff"],
    }
    cmd = mapping.get(action)
    if not cmd:
        return {"ok": False, "error": "action must be one of: sleep, reboot, shutdown"}
    code, out, err = _run_quiet(cmd)
    return {"ok": code == 0, "action": action, "output": out, "error": err or None}


def _integrity_status(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    return {"ok": True, **ctx.integrity.to_dict(), "model_id": ctx.config.model.id}


def _audit_recent(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    limit = max(1, min(50, int(args.get("limit", 10))))
    ok_chain, count = ctx.memory.verify_audit_chain()
    return {
        "ok": True,
        "chain_valid": ok_chain,
        "total_entries": count,
        "entries": ctx.memory.list_audit(limit=limit),
    }


def register(reg: ToolRegistry) -> None:
    reg.register(
        "system_stats",
        "Read live CPU, RAM, disk, uptime, battery, temperature, and network telemetry; query time or date for the computer clock.",
        {"type": "object", "properties": {"query": {"type": "string", "enum": ["time", "date"]}}},
        _system_stats,
    )
    reg.register(
        "system_volume",
        "Get or control audio output volume (get, set, up, down, mute, unmute).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set", "up", "down", "mute", "unmute"]},
                "level": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            "required": ["action"],
        },
        _system_volume,
    )
    reg.register(
        "system_brightness",
        "Get or set screen brightness percentage (5-100).",
        {
            "type": "object",
            "properties": {"level": {"type": "integer", "minimum": 5, "maximum": 100}},
        },
        _system_brightness,
    )
    reg.register(
        "network_status",
        "Inspect network interfaces, IP addresses, and Wi-Fi connection status.",
        {"type": "object", "properties": {}},
        _network_status,
    )
    reg.register(
        "network_toggle",
        "Enable or disable Wi-Fi or networking (requires user confirmation).",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["wifi", "networking"]},
                "enabled": {"type": "boolean"},
            },
            "required": ["kind", "enabled"],
        },
        _network_toggle,
    )
    reg.register(
        "system_power",
        "Suspend, reboot, or shut down the system (requires user confirmation).",
        {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["sleep", "reboot", "shutdown"]}},
            "required": ["action"],
        },
        _system_power,
    )
    reg.register(
        "integrity_status",
        "Check the sealed OS pack SHA-256 verification status and active model ID.",
        {"type": "object", "properties": {}},
        _integrity_status,
    )
    reg.register(
        "audit_recent",
        "Inspect recent action audit log entries and verify hash-chain integrity.",
        {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        },
        _audit_recent,
    )
