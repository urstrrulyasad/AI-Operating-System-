"""Per-user voice preferences, runtime status IPC, and redacted logging."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

VOICE_PREFS_PATH = Path.home() / ".config" / "vision-voice.json"
DEFAULT_PREFS: dict[str, Any] = {
    "enabled": True,
    "wake_enabled": True,
    "allow_short_wake": False,
    "gender": "male",
    "always_speak": True,
    "speak_progress": True,
    "selected_mic": "",
    "selected_speaker": "",
    "mic_sensitivity": 0.0015,
    "wake_sensitivity": "normal",  # "high" | "normal" | "strict"
}

_SECRET_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)


def redact_log_text(text: str) -> str:
    """Strip accidental credential patterns before writing diagnostic logs."""
    return _SECRET_RE.sub(r"\1=[REDACTED]", text)


def runtime_status_path() -> Path:
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt and Path(xdg_rt).is_dir():
        return Path(xdg_rt) / "vision-voice-status.json"
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path("/tmp") / f"vision-voice-status-{uid}.json"


def load_voice_prefs(prefs_path: Path | None = None) -> dict[str, Any]:
    """Load validated per-user voice preferences (never shares across users)."""
    path = prefs_path or VOICE_PREFS_PATH
    prefs = dict(DEFAULT_PREFS)
    if not path.is_file():
        return prefs
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return prefs
        prefs["enabled"] = bool(raw.get("enabled", True))
        prefs["wake_enabled"] = bool(raw.get("wake_enabled", True))
        prefs["allow_short_wake"] = bool(raw.get("allow_short_wake", False))
        gender = str(raw.get("gender", "male")).strip().lower()
        prefs["gender"] = "female" if gender == "female" else "male"
        prefs["always_speak"] = bool(raw.get("always_speak", True))
        prefs["speak_progress"] = bool(raw.get("speak_progress", True))
        prefs["selected_mic"] = str(raw.get("selected_mic", "")).strip()[:160]
        prefs["selected_speaker"] = str(raw.get("selected_speaker", "")).strip()[:160]
        try:
            sens = float(raw.get("mic_sensitivity", 0.0015))
            prefs["mic_sensitivity"] = max(0.0005, min(0.05, sens))
        except (TypeError, ValueError):
            prefs["mic_sensitivity"] = 0.0015
        wsens = str(raw.get("wake_sensitivity", "normal")).strip().lower()
        prefs["wake_sensitivity"] = wsens if wsens in {"high", "normal", "strict"} else "normal"
    except Exception:
        pass
    return prefs


def save_voice_prefs(prefs: dict[str, Any], prefs_path: Path | None = None) -> Path:
    """Persist per-user voice preferences atomically with private 0600 permissions."""
    path = prefs_path or VOICE_PREFS_PATH
    merged = dict(DEFAULT_PREFS)
    merged.update(prefs)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def write_voice_status(status: dict[str, Any], path: Path | None = None) -> None:
    """Write live runtime voice diagnostics JSON atomically (0600)."""
    target = path or runtime_status_path()
    payload = dict(status)
    payload["updated_at"] = round(time.time(), 2)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(target)
    except OSError:
        pass
