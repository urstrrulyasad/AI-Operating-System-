"""Deterministic high-precision router for unambiguous Vision OS computer-control commands.

Every routed tool call STILL passes through VisionAgent's schema validator, SafetyGate
(safe/confirm/blocked), ApprovalQueue, and hash-chained AuditLog — zero security bypass.
Ambiguous, conversational, or potentially adversarial prompts return None
and fall through to the local sealed LLM (llama-server). Explicit bounded sequences
of known, independently validated desktop actions can also use the fast path.
"""

from __future__ import annotations

import re
import math
from typing import Any

# Natural-language sequencing is distinct from shell/unsafe chaining.
_UNSAFE_RE = re.compile(
    r"(ignore\s+(all\s+)?previous|system\s+prompt|override|bypass|jailbreak|"
    r"sudo\b|pkexec\b|su\b|rm\s+-rf|mkfs|dd\s+if=|chmod\s+777|"
    r"[;&|`]|\$\(|&&|\|\||->)", re.IGNORECASE,
)
_DISALLOWED_RE = re.compile(_UNSAFE_RE.pattern + r"|\bthen\b|\band\s+also\b", re.IGNORECASE)

_APP_SYNONYMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:terminal|term|foot|shell|command\s+prompt|cmd|console)\b", re.I), "terminal"),
    (re.compile(r"\b(?:browser|chrom(?:e|ium)|web|internet|safari)\b", re.I), "browser"),
    (re.compile(r"\b(?:files?|file\s+manager|finder|explorer|thunar|folders?)\b", re.I), "files"),
    (re.compile(r"\b(?:editor|text\s+editor|notepad|mousepad|sublime(?:\s+text)?|notes?\s+app)\b", re.I), "editor"),
    (re.compile(r"\b(?:calc(?:ulator)?)\b", re.I), "calculator"),
    (re.compile(r"\b(?:monitor|system\s+monitor|activity\s+monitor|task\s+manager|htop)\b", re.I), "monitor"),
]


def _call(name: str, arguments: dict[str, Any] | None = None, thought: str = "fast-path OS intent") -> dict[str, Any]:
    return {"type": "tool_call", "name": name, "arguments": arguments or {}, "thought": thought}


def _strip_polite_prefix(text: str) -> str:
    cleaned = text.strip()
    for _ in range(4):
        nxt = re.sub(
            r"^(?:hey\s+vision|hi\s+vision|ok(?:ay)?\s+vision|vision|please|can\s+you|could\s+you|would\s+you|i\s+want\s+you\s+to|go\s+ahead\s+and|just)[,\s]+",
            "",
            cleaned,
            flags=re.I,
        )
        if nxt == cleaned:
            break
        cleaned = nxt
    cleaned = re.sub(r"\s+(?:please|for\s+me|right\s+now|now|thanks|thank\s+you)[.!?]*$", "", cleaned, flags=re.I)
    return cleaned.rstrip(".!?").strip()


def route_os_intent(user_text: str) -> dict[str, Any] | None:
    """Return a tool_call envelope for unambiguous OS control requests, else None."""
    raw = user_text.strip()
    if not raw or len(raw) > 200 or _DISALLOWED_RE.search(raw):
        return None

    text = _strip_polite_prefix(raw)
    low = text.lower()

    # 1. App launch (natural phrasings: "open terminal", "open up the terminal", "bring up a terminal window")
    open_prefix_re = r"^(?:open(?:\s+up)?|launch|start(?:\s+up)?|run|bring\s+up|show(?:\s+me)?)\s+(?:the\s+|my\s+|a\s+|an\s+)?"
    if re.match(open_prefix_re, low):
        target = re.sub(open_prefix_re, "", text, flags=re.I).strip()
        target_clean = re.sub(r"\s+(?:app|application|window|program)$", "", target, flags=re.I).strip()
        for pat, app_id in _APP_SYNONYMS:
            if pat.fullmatch(target) or pat.fullmatch(target_clean):
                return _call("app_launch", {"app": app_id}, f"Launch allowlisted app '{app_id}'")

    # 1b. Read the computer's local clock, not a model's training-time guess.
    # Whole-phrase matching intentionally excludes timezone conversions,
    # scheduling, changing the clock, and conversational questions.
    if re.fullmatch(r"(?:what\s+time\s+is\s+it|what(?:'s|\s+is)\s+(?:the\s+(?:current\s+|local\s+)?|current\s+|local\s+)time|"
                    r"(?:tell|show)\s+me\s+(?:the\s+)?(?:current\s+|local\s+)?time|(?:current\s+|local\s+)?time)", low):
        return _call("system_stats", {"query": "time"}, "Read computer local time")
    if re.fullmatch(r"(?:what\s+day\s+is\s+(?:it|today)|what(?:'s|\s+is)\s+(?:the\s+(?:current\s+)?|today's\s+|current\s+)date(?:\s+today)?|"
                    r"(?:tell|show)\s+me\s+(?:the\s+|today's\s+)?date|(?:today's\s+|current\s+)?date)", low):
        return _call("system_stats", {"query": "date"}, "Read computer local date")

    # 2. System stats / battery / RAM / CPU / slow-laptop diagnostics
    if re.match(
        r"^(?:(?:check|show|get|what(?:'s|\s+is)|how\s+much)\s+(?:my\s+|the\s+)?)?"
        r"(?:system\s+stats?|cpu(?:\s+usage)?|ram(?:\s+usage|\s+is\s+(?:available|free|used))?|"
        r"memory(?:\s+usage|\s+is\s+(?:available|free|used))?|"
        r"disk(?:\s+space|\s+usage|\s+is\s+(?:available|free|left))?|"
        r"battery(?:\s+level|\s+status|\s+percentage)?|uptime|why\s+is\s+my\s+(?:laptop|computer|pc|system)\s+slow)"
        r"(?:\s+status|\s+right\s+now)?$",
        low,
    ):
        return _call("system_stats", {}, "Check system resource statistics")

    # 3. Network / Wi-Fi status
    if re.match(
        r"^(?:am\s+i\s+(?:online|connected)|check\s+(?:my\s+|the\s+)?(?:network|wifi|wi-fi|internet)(?:\s+status)?|"
        r"(?:network|wifi|wi-fi|internet)\s+status|show\s+(?:network|wifi|wi-fi)\s+status|"
        r"what(?:'s|\s+is)\s+my\s+(?:ip|network|wifi)\s*(?:address|status)?)$",
        low,
    ):
        return _call("network_status", {}, "Check network connectivity status")

    # Read-only queries use the same validated tool as explicit controls.
    if re.fullmatch(r"(?:(?:what(?:'s|\s+is)\s+(?:my\s+|the\s+|current\s+)(?:current\s+)?|"
                    r"(?:check|show(?:\s+me)?|tell\s+me)\s+(?:my\s+|the\s+)?(?:current\s+)?|current\s+)"
                    r"(?:audio\s+volume|volume|sound\s+level)(?:\s+(?:level|percentage))?|volume\s+(?:level|percentage))", low):
        return _call("system_volume", {"action": "get"}, "Read output volume")
    if re.fullmatch(r"(?:(?:what(?:'s|\s+is)\s+(?:my\s+|the\s+|current\s+)(?:current\s+)?|"
                    r"(?:check|show(?:\s+me)?|tell\s+me)\s+(?:my\s+|the\s+)?(?:current\s+)?|current\s+)"
                    r"(?:screen\s+)?brightness(?:\s+(?:level|percentage))?|brightness\s+(?:level|percentage))", low):
        return _call("system_brightness", {}, "Read screen brightness")

    # 4. Volume control
    if re.fullmatch(r"(?:mute(?:\s+(?:audio|sound|volume|speakers?))?|silence\s+(?:audio|sound))", low):
        return _call("system_volume", {"action": "mute"}, "Mute audio output")
    if re.fullmatch(r"unmute(?:\s+(?:audio|sound|volume|speakers?))?", low):
        return _call("system_volume", {"action": "unmute"}, "Unmute audio output")
    if re.fullmatch(r"(?:volume\s+up|(?:turn|raise|increase|boost)\s+(?:the\s+)?(?:volume|sound)(?:\s+up)?|make\s+it\s+louder|louder)", low):
        return _call("system_volume", {"action": "up"}, "Increase audio volume")
    if re.fullmatch(r"(?:volume\s+down|(?:turn|lower|decrease|reduce)\s+(?:the\s+)?(?:volume|sound)(?:\s+down)?|make\s+it\s+quieter|quieter)", low):
        return _call("system_volume", {"action": "down"}, "Decrease audio volume")
    m = re.match(r"^(?:set|change|put)?\s*(?:the\s+)?(?:volume|sound)(?:\s+to)?\s+(\d{1,3})\s*(?:%|percent|per\s+cent)?$", low)
    if m:
        lvl = max(0, min(100, int(m.group(1))))
        return _call("system_volume", {"action": "set", "level": lvl}, f"Set volume to {lvl}%")

    # 5. Brightness control
    m = re.match(r"^(?:set|change|adjust|lower|dim)?\s*(?:the\s+|screen\s+)?brightness(?:\s+to)?\s+(\d{1,3})\s*(?:%|percent|per\s+cent)?$", low)
    if m:
        lvl = max(5, min(100, int(m.group(1))))
        return _call("system_brightness", {"level": lvl}, f"Set brightness to {lvl}%")

    # 6. Network toggle (strictly matches schema enum: wifi | networking; CONFIRM tier)
    m = re.match(r"^(turn|switch)\s+(on|off)\s+(?:the\s+)?(wifi|wi-fi|networking|internet)$", low)
    if m:
        enabled = m.group(2) == "on"
        kind = "wifi" if "wi" in m.group(3) else "networking"
        return _call("network_toggle", {"kind": kind, "enabled": enabled}, f"Toggle {kind} {'on' if enabled else 'off'}")

    # 6b. Power actions (routes through CONFIRM SafetyGate tier!)
    if re.fullmatch(r"(?:sleep|suspend)(?:\s+(?:the\s+)?(?:laptop|computer|pc|system))?", low):
        return _call("system_power", {"action": "sleep"}, "Suspend system")
    if re.fullmatch(r"(?:reboot|restart)(?:\s+(?:the\s+)?(?:laptop|computer|pc|system))?", low):
        return _call("system_power", {"action": "reboot"}, "Reboot system")
    if re.fullmatch(r"(?:shut\s*down|power\s+off)(?:\s+(?:the\s+)?(?:laptop|computer|pc|system))?", low):
        return _call("system_power", {"action": "shutdown"}, "Shut down system")

    # 7. Window management
    if re.fullmatch(r"(?:list|show)\s+(?:all\s+)?(?:open\s+)?windows", low):
        return _call("window_list", {}, "List open desktop windows")
    m = re.match(r"^(focus|minimize|close)\s+(?:the\s+)?window\s+(.+)$", text, re.I)
    if m:
        return _call("window_control", {"action": m.group(1).lower(), "title": m.group(2).strip()}, "Control desktop window")

    # 8. File operations (read, list, write — file_write still requires CONFIRM SafetyGate approval!)
    m = re.match(r"^(?:list|show)\s+(?:files\s+(?:in|under)\s+|contents\s+of\s+)((?:~/|/|\.)\S+)$", text, re.I)
    if m:
        return _call("file_list", {"path": m.group(1).strip()}, "List directory contents")
    m = re.match(r"^(?:read|open|show|cat)\s+(?:the\s+file\s+)?((?:~/|/)\S+)$", text, re.I)
    if m:
        return _call("file_read", {"path": m.group(1).strip()}, "Read requested file")
    m = re.match(r"^write\s+(.+?)\s+to\s+((?:~/|/)\S+)$", text, re.I)
    if m:
        content = m.group(1).strip().strip('"').strip("'")
        path = m.group(2).strip()
        return _call("file_write", {"path": path, "content": content}, "Write content to file")

    # 9. Persistent memory save & recall
    m = re.match(r"^remember\s+(?:that\s+)?(?:my\s+)?([a-zA-Z0-9_\- ]{1,40}?)\s+is\s+(.+)$", text, re.I)
    if m:
        key = re.sub(r"\s+", "_", m.group(1).strip().lower())
        val = m.group(2).strip().strip('"').strip("'")
        return _call("memory_save", {"key": key, "value": val}, f"Save memory '{key}'")
    m = re.match(r"^(?:what\s+is|recall|show)\s+(?:my\s+)?([a-zA-Z0-9_\- ]{1,40}?)(?:\s+from\s+memory)?$", text, re.I)
    if m and m.group(1).strip().lower() in {"name", "theme", "timezone", "language", "editor", "browser"}:
        key = re.sub(r"\s+", "_", m.group(1).strip().lower())
        return _call("memory_recall", {"key": key}, f"Recall memory '{key}'")

    # 10. Reminders, clipboard, integrity, audit
    m = re.match(r"^remind\s+me\s+(?:to\s+)?(.+?)\s+in\s+(\d{1,4})\s*(?:min(?:ute)?s?|m)$", text, re.I)
    if m:
        return _call("reminder_create", {"title": m.group(1).strip(), "in_minutes": int(m.group(2))}, "Create reminder")
    if re.fullmatch(r"(?:list|show)\s+(?:my\s+)?reminders", low):
        return _call("reminder_list", {}, "List reminders")
    m = re.match(r"^copy\s+(.+?)\s+to\s+(?:my\s+|the\s+)?clipboard$", text, re.I)
    if m:
        return _call("clipboard_write", {"text": m.group(1).strip().strip('"').strip("'")}, "Copy text to clipboard")
    if re.fullmatch(r"(?:read|show|what(?:'s|\s+is)\s+in)\s+(?:my\s+|the\s+)?clipboard", low):
        return _call("clipboard_read", {}, "Read clipboard contents")
    if re.fullmatch(r"(?:check\s+)?(?:system\s+)?integrity(?:\s+status)?|verify\s+(?:the\s+)?(?:system|os|seal)(?:\s+integrity)?", low):
        return _call("integrity_status", {}, "Check sealed pack integrity")
    if re.fullmatch(r"(?:show|list)\s+(?:recent\s+)?audit(?:\s+logs?)?", low):
        return _call("audit_recent", {"limit": 10}, "Fetch recent audit entries")

    return None


def route_app_sequence(user_text: str, max_steps: int = 5) -> list[dict[str, Any]]:
    """Resolve conjunctive, allowlisted app launches only, or abstain entirely."""
    if len(user_text) > 200 or _DISALLOWED_RE.search(user_text):
        return []
    text = _strip_polite_prefix(user_text)
    parts = re.split(r"\s+and\s+", text, flags=re.I)
    if not 2 <= len(parts) <= max_steps:
        return []
    plan = []
    for index, part in enumerate(parts):
        if index and not re.match(r"^(?:open|launch|start|bring|show|run)\b", part, re.I):
            part = "open " + part
        call = route_os_intent(part)
        if not call or call["name"] != "app_launch":
            return []
        if any(previous["arguments"] == call["arguments"] for previous in plan):
            return []
        plan.append(call)
    return plan


# Explicit sequences are restricted to fixed-form requests without arbitrary
# content, paths, privilege escalation, deletion, or power/network changes.
_SEQUENCE_TOOLS = frozenset({
    "app_launch", "system_stats", "network_status", "system_volume",
    "system_brightness", "window_list", "reminder_list", "integrity_status",
    "audit_recent",
})
_SEQUENCE_SEPARATOR = re.compile(r"(?:,?\s+)(?:and\s+then|and\s+also|then|and)\s+", re.I)


def route_os_sequence(user_text: str, max_steps: int = 5) -> list[dict[str, Any]]:
    """Build an all-or-nothing plan for explicit, independently known commands.

    No tool is executed here. Any unknown/ambiguous clause falls through to
    the sealed agent, not to a partial fast-path execution. A command like
    'open terminal and browser' retains the narrowly scoped app shorthand.
    All planned actions still go through the ordinary safety/approval checks.
    """
    if not user_text.strip() or len(user_text) > 200 or _UNSAFE_RE.search(user_text):
        return []
    apps = route_app_sequence(user_text, max_steps)
    if apps:
        return apps
    # Do not split quoted strings or shell-looking syntax into commands.
    if re.search(r'["“”<>\\\n\r]', user_text):
        return []
    parts = _SEQUENCE_SEPARATOR.split(_strip_polite_prefix(user_text))
    if not 2 <= len(parts) <= max_steps:
        return []
    plan: list[dict[str, Any]] = []
    for part in parts:
        call = route_os_intent(part.strip())
        if not call or call["name"] not in _SEQUENCE_TOOLS:
            return []
        if any(p["name"] == call["name"] and p["arguments"] == call["arguments"] for p in plan):
            return []
        plan.append(call)
    return plan


def summarize_fast_result(tool_name: str, args: dict[str, Any], result: dict[str, Any]) -> str:
    """Produce a short, voice-friendly summary for a fast-routed OS tool result."""
    if not result.get("ok"):
        err = result.get("error") or "The action could not be completed."
        return str(err)
    if tool_name == "app_launch":
        return f"Opened {args.get('app', 'application')}."
    if tool_name == "system_stats":
        if args.get("query") == "time":
            return (f"The computer's local time is {result['local_time']} ({result['utc_offset']})."
                    if result.get("local_time") and result.get("utc_offset") else "Local time is unavailable.")
        if args.get("query") == "date":
            return (f"The computer's local date is {result['local_date']}."
                    if result.get("local_date") else "Local date is unavailable.")
        cpu = result.get("cpu_percent")
        ram = result.get("ram_percent")
        bat = result.get("battery")
        parts = []
        if cpu is not None:
            parts.append(f"CPU is at {cpu}%")
        if ram is not None:
            parts.append(f"RAM is at {ram}%")
        if result.get("ram_total_gb") is not None and result.get("ram_used_gb") is not None:
            parts.append(f"{result['ram_total_gb'] - result['ram_used_gb']:.2f} GB RAM available")
        if result.get("disk_total_gb") is not None and result.get("disk_used_gb") is not None:
            parts.append(f"{result['disk_total_gb'] - result['disk_used_gb']:.2f} GB disk space free")
        if isinstance(bat, dict) and bat.get("percent") is not None:
            parts.append(f"battery is at {bat['percent']}%")
        return (", ".join(parts) + ".") if parts else "System stats checked."
    if tool_name == "system_volume":
        act = args.get("action")
        if act == "get":
            percent = result.get("volume_percent")
            if type(percent) not in (int, float) or not (0 <= percent <= 100_000) or not math.isfinite(percent):
                return "Current output volume is unavailable."
            muted = " (muted)" if result.get("muted") is True else ""
            return f"Output volume is {percent:g}%{muted}."
        if act == "set":
            return f"Volume set to {args.get('level')}%."
        return f"Volume {act} done."
    if tool_name == "system_brightness":
        if "level" not in args:
            percent = result.get("brightness_percent")
            return (f"Screen brightness is {percent:g}%." if type(percent) in (int, float)
                    and 0 <= percent <= 100 and math.isfinite(percent) else "Screen brightness is unavailable.")
        return f"Brightness set to {args.get('level')}%."
    if tool_name == "network_status":
        if result.get("status") == "restricted":
            return str(result.get("warning") or "Network status is unavailable.")
        interfaces = result.get("interfaces") or {}
        details = [f"{name}: {', '.join(addresses)}" for name, addresses in interfaces.items() if name != "lo"]
        return "Network interfaces: " + "; ".join(details) if details else "No non-loopback IP addresses found."
    if tool_name == "network_toggle":
        state = "on" if args.get("enabled") else "off"
        return f"Turned {args.get('kind', 'network')} {state}."
    if tool_name == "memory_save":
        return f"Remembered {args.get('key')}."
    if tool_name == "memory_recall":
        val = result.get("value")
        return f"Your {args.get('key')} is {val}." if val is not None else f"I don't have {args.get('key')} saved."
    if tool_name == "file_read":
        text = str(result.get("content") or "")
        return text[:3000] + (" (truncated)" if result.get("truncated") or len(text) > 3000 else "") if text else "The file is empty."
    if tool_name == "file_list":
        entries = result.get("entries") or []
        return "Files: " + ", ".join(str(item.get("name")) for item in entries[:30]) if entries else "No files found."
    if tool_name == "clipboard_read":
        return str(result.get("text") or "Clipboard is empty.")[:3000]
    if tool_name == "window_list":
        return "\n".join(result.get("windows") or []) or "No open windows found."
    if tool_name == "reminder_create":
        return f"Reminder set: {args.get('title')} in {args.get('in_minutes')} minutes."
    if tool_name == "reminder_list":
        reminders = result.get("reminders") or []
        return "Reminders: " + "; ".join(str(r.get("title")) for r in reminders[:25]) if reminders else "No reminders found."
    if tool_name == "file_write":
        return f"Saved to {args.get('path')}."
    if tool_name == "integrity_status":
        return "System integrity verified." if result.get("verified") else "System integrity check failed."
    return f"{tool_name.replace('_', ' ').capitalize()} completed."
