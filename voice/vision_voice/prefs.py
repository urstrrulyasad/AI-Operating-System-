"""Per-user voice preferences, runtime status IPC, and redacted logging."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

VOICE_PREFS_PATH = Path.home() / ".config" / "vision-voice.json"
DEFAULT_PREFS: dict[str, Any] = {
    "enabled": True,
    "wake_enabled": True,
    "allow_short_wake": True,
    "gender": "male",
    "tts_engine": "auto",  # "auto" | "kokoro" | "piper" | "espeak"
    "tts_voice_id": "",  # Optional explicit Kokoro voice ID (e.g. bm_george, bf_emma)
    "tts_speed": 1.0,
    "always_speak": True,
    "speak_progress": True,
    "selected_mic": "",
    "selected_speaker": "",
    "auto_switch_mic": True,
    "mic_sensitivity": 0.0015,
    "wake_mode": "compatibility",  # "compatibility" (direct VAD->STT, OpenJarvis-style 100% accent recall) | "battery_saver"
    "wake_sensitivity": "normal",  # "high" | "normal" | "strict"
}

_SECRET_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)


def redact_log_text(text: str) -> str:
    """Strip accidental credential patterns before writing diagnostic logs."""
    return _SECRET_RE.sub(r"\1=[REDACTED]", text)


def private_runtime_dir() -> Path:
    """Use the user's private runtime directory, never shared /tmp filenames."""
    def usable(path: Path) -> bool:
        try:
            info = path.lstat()
            return (stat.S_ISDIR(info.st_mode)
                    and (not hasattr(os, "getuid") or info.st_uid == os.getuid())
                    and (os.name == "nt" or not (info.st_mode & 0o077)))
        except OSError:
            return False
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg and usable(Path(xdg)):
        return Path(xdg)
    fallback = Path.home() / ".cache" / "vision-voice"
    fallback.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not usable(fallback):
        raise OSError("Voice runtime directory must be private and owned by the current user")
    return fallback


def runtime_status_path() -> Path:
    return private_runtime_dir() / "vision-voice-status.json"


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    """Unique 0600 temporary file prevents symlink races and partial writes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            tmp = Path(handle.name)
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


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
        prefs["allow_short_wake"] = bool(raw.get("allow_short_wake", True))
        gender = str(raw.get("gender", "male")).strip().lower()
        prefs["gender"] = "female" if gender == "female" else "male"
        engine = str(raw.get("tts_engine", "auto")).strip().lower()
        prefs["tts_engine"] = engine if engine in {"auto", "kokoro", "piper", "espeak"} else "auto"
        prefs["tts_voice_id"] = str(raw.get("tts_voice_id", "")).strip()[:64]
        try:
            spd = float(raw.get("tts_speed", 1.0))
            prefs["tts_speed"] = max(0.7, min(1.4, spd))
        except (TypeError, ValueError):
            prefs["tts_speed"] = 1.0
        prefs["always_speak"] = bool(raw.get("always_speak", True))
        prefs["speak_progress"] = bool(raw.get("speak_progress", True))
        prefs["selected_mic"] = str(raw.get("selected_mic", "")).strip()[:160]
        prefs["selected_speaker"] = str(raw.get("selected_speaker", "")).strip()[:160]
        prefs["auto_switch_mic"] = bool(raw.get("auto_switch_mic", True))
        try:
            sens = float(raw.get("mic_sensitivity", 0.0015))
            prefs["mic_sensitivity"] = max(0.0005, min(0.05, sens))
        except (TypeError, ValueError):
            prefs["mic_sensitivity"] = 0.0015
        mode = str(raw.get("wake_mode", "compatibility")).strip().lower()
        prefs["wake_mode"] = mode if mode in {"battery_saver", "compatibility"} else "compatibility"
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
    _atomic_json(path, merged)
    return path


def write_voice_status(status: dict[str, Any], path: Path | None = None) -> None:
    """Write live runtime voice diagnostics JSON atomically (0600)."""
    payload = dict(status)
    payload["updated_at"] = round(time.time(), 2)
    try:
        _atomic_json(path or runtime_status_path(), payload)
    except OSError:
        pass
