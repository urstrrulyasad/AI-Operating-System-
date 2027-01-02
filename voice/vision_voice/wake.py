"""Pure-Python RMS VAD, adaptive noise floor, wake-word matcher, and singleton lock."""

from __future__ import annotations

import math
import os
import re
import struct
import wave
from collections import deque
from pathlib import Path

from .prefs import private_runtime_dir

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
    """Environment-adaptive noise floor (silent room, open hall, noisy market).

    Uses a 25th-percentile (minimum-statistics) window over recent 100 ms
    speech-band RMS frames so background tracking keeps working even when a
    crowded room or market never drops to true silence.
    """

    def __init__(self, base_threshold: float = 0.0015, window: int = 30) -> None:
        self.base_threshold = base_threshold
        self._samples: deque[float] = deque(maxlen=max(8, window))

    def update(self, rms: float) -> None:
        if 0.0 <= rms <= 0.25:
            self._samples.append(rms)

    @property
    def floor(self) -> float:
        """Estimated ambient noise floor RMS (25th percentile of recent frames)."""
        if len(self._samples) < 4:
            return 0.0
        ordered = sorted(self._samples)
        idx = max(0, len(ordered) // 4)
        return ordered[idx]

    @property
    def environment(self) -> str:
        """Classify current acoustic environment from the estimated noise floor."""
        fl = self.floor
        if fl < 0.004:
            return "silent"
        if fl < 0.015:
            return "normal"
        if fl < 0.04:
            return "hall"
        return "noisy"

    def threshold(self, user_sensitivity: float | None = None) -> float:
        base = user_sensitivity if user_sensitivity is not None else self.base_threshold
        fl = self.floor
        if fl <= 0.0:
            return base
        # Scale SNR margin gently by environment:
        # - silent room: keep base sensitivity so quiet/whispered speech triggers cleanly
        # - normal / open hall: 1.45x floor rejects chatter & echo tail
        # - noisy market / street: 1.60x floor prevents stuck-open ambient capture
        if fl < 0.004:
            adaptive = fl * 1.25
        elif fl < 0.04:
            adaptive = fl * 1.45
        else:
            adaptive = fl * 1.60
        return max(base, min(0.28, adaptive))

    def continue_threshold(self, user_sensitivity: float | None = None) -> float:
        """Slightly lower release threshold (hysteresis) so words aren't clipped in halls."""
        base = user_sensitivity if user_sensitivity is not None else self.base_threshold
        return max(base, self.threshold(user_sensitivity) * 0.85)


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
    if not denoise or not wake_word.strip():
        return False, denoise
    # Match only the activation prefix (or short conversational filler).
    # The remainder is original text, not lowercase/punctuation-stripped tokens.
    sep = r"[\s,!.?:;\-]+"
    target = sep.join(re.escape(token) for token in wake_word.split())
    variants = [target, r"(?:he?y|hi|ok(?:ay)?)" + sep + r"(?:vision|vishun|vizion|vishan)"]
    if sensitivity == "high" and not strict:
        variants.append(r"(?:a|he|eh)" + sep + r"(?:vision|vishun|vizion)")
    if not strict:
        variants.append(r"(?:hey|hay)" + sep + r"mission" if sensitivity != "high"
                        else r"(?:hey|hay|hi)" + sep + r"(?:mission|fishing|physician)")
        variants.append(r"(?:vision|vishun|vizion)")
    prefix = r"^(?:(?:um|uh|well)" + sep + r")?" if sensitivity != "strict" else r"^"
    for variant in variants:
        match = re.match(prefix + "(?:" + variant + r")(?=$|[\s,!.?:;\-])", denoise, re.I)
        if match:
            return True, denoise[match.end():].lstrip(" ,.!?:;-")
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
    try:
        if lock_path is None:
            lock_path = private_runtime_dir() / "vision-voice.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        fh = os.fdopen(fd, "r+", encoding="utf-8")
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
