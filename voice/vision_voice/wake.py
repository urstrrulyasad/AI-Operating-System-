"""Pure-Python RMS VAD, adaptive noise floor, wake-word matcher, and singleton lock."""

from __future__ import annotations

import math
import os
import re
import struct
import wave
from collections import deque
from pathlib import Path

_WHISPER_NOISE_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)")

# Words that contain 'vision' as a suffix/substring and must NEVER trigger wake-word detection.
_FALSE_POSITIVE_WORDS = frozenset(
    {
        "television",
        "supervision",
        "revision",
        "division",
        "provision",
        "envisions",
        "envision",
        "envisioned",
        "eurovision",
        "multivision",
        "nightvision",
        "subdivision",
        "revisions",
        "divisions",
        "provisions",
    }
)


def strip_whisper_noise(transcript: str) -> str:
    """Remove Whisper bracket/paren noise tokens such as [BLANK_AUDIO] or (music)."""
    cleaned = _WHISPER_NOISE_RE.sub(" ", transcript)
    return re.sub(r"\s+", " ", cleaned).strip()


def pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute normalized RMS energy (0.0 - 1.0) of signed 16-bit little-endian PCM."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    sum_sq = sum(s * s for s in samples)
    return min(1.0, math.sqrt(sum_sq / count) / 32768.0)


def is_speech(pcm_bytes: bytes, threshold: float = 0.0015) -> bool:
    return pcm16_rms(pcm_bytes) >= threshold


def wav_has_speech(wav_path: Path, threshold: float = 0.0015) -> bool:
    """Fast local VAD check on a PCM16 WAV file to skip silent clips before running Whisper."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            if wf.getsampwidth() != 2:
                return True
            frames = wf.readframes(wf.getnframes())
        return pcm16_rms(frames) >= threshold
    except Exception:
        return False


class AdaptiveNoiseFloor:
    """Tracks recent ambient RMS levels so noisy rooms don't constantly trigger STT."""

    def __init__(self, base_threshold: float = 0.0015, window: int = 12) -> None:
        self.base_threshold = base_threshold
        self._samples: deque[float] = deque(maxlen=window)

    def update(self, rms: float) -> None:
        if 0.0 <= rms <= 0.08:
            self._samples.append(rms)

    def threshold(self, user_sensitivity: float | None = None) -> float:
        base = user_sensitivity if user_sensitivity is not None else self.base_threshold
        if len(self._samples) < 4:
            return base
        ordered = sorted(self._samples)
        median = ordered[len(ordered) // 2]
        # Adapt gently above ambient floor while keeping quiet normal speech audible.
        return max(base, min(0.012, median * 1.2))


def match_wake_word(
    transcript: str,
    wake_word: str = "hey vision",
    *,
    strict: bool = False,
    sensitivity: str = "normal",
) -> tuple[bool, str]:
    """Check if transcript contains the wake word and return `(matched, remainder_command)`.

    Handles Indian English and common Whisper phonetic variations while explicitly
    blocking substring false positives (television, revision, division, supervision, etc.).
    """
    denoise = strip_whisper_noise(transcript)
    cleaned = re.sub(r"[^a-z0-9\s]", " ", denoise.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    target = re.sub(r"\s+", " ", wake_word.lower().strip())
    if not target or not cleaned:
        return False, denoise

    tokens = cleaned.split()
    if any(tok in _FALSE_POSITIVE_WORDS for tok in tokens) and "hey vision" not in cleaned and "hi vision" not in cleaned:
        return False, denoise

    if cleaned == target:
        return True, ""
    if cleaned.startswith(target + " "):
        return True, cleaned[len(target) :].strip()

    # Exact & phonetic wake-word prefixes
    alt_patterns = [
        r"^(?:he?y|hi|ok(?:ay)?)\s+(?:vision|vishun|vizion|vishan)\b\s*",
    ]
    if sensitivity == "high":
        alt_patterns.append(r"^(?:a|he|eh)\s+(?:vision|vishun|vizion)\b\s*")
    if not strict:
        alt_patterns.extend(
            [
                r"^(?:hey|hay|hi)\s+(?:mission|fishing|physician)\b\s*" if sensitivity == "high" else r"^(?:hey|hay)\s+mission\b\s*",
                r"^(?:vision|vishun|vizion)\b\s*",
            ]
        )
    for pat in alt_patterns:
        m = re.match(pat, cleaned)
        if m:
            return True, cleaned[m.end() :].strip()

    # Also allow "hey vision" appearing mid-sentence after short filler ("um hey vision open browser").
    if sensitivity != "strict":
        mid = re.search(r"\b(?:he?y|hi|ok(?:ay)?)\s+(?:vision|vishun|vizion)\b\s*", cleaned)
        if mid:
            return True, cleaned[mid.end() :].strip()

    return False, denoise


def consume_ptt_trigger(trigger_path: Path) -> bool:
    """Check and clear a push-to-talk IPC flag created by Wayfire/HUD hotkey."""
    if trigger_path.is_file():
        try:
            trigger_path.unlink()
        except OSError:
            pass
        return True
    return False


def acquire_instance_lock(lock_path: Path | None = None):
    """Acquire a non-blocking per-user singleton lock. Returns file handle or None if already running."""
    if lock_path is None:
        xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
        base = Path(xdg_rt) if xdg_rt and Path(xdg_rt).is_dir() else Path("/tmp")
        uid = os.getuid() if hasattr(os, "getuid") else "user"
        lock_path = base / f"vision-voice-{uid}.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = lock_path.open("a+", encoding="utf-8")
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except BlockingIOError:
            fh.close()
            return None
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        return fh
    except OSError:
        return None
