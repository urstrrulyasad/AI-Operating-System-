"""Pure-Python RMS VAD, wake-word matcher, and push-to-talk trigger helper."""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path


def pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute normalized RMS energy (0.0 - 1.0) of signed 16-bit little-endian PCM."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    sum_sq = sum(s * s for s in samples)
    return min(1.0, math.sqrt(sum_sq / count) / 32768.0)


def is_speech(pcm_bytes: bytes, threshold: float = 0.015) -> bool:
    return pcm16_rms(pcm_bytes) >= threshold


def match_wake_word(transcript: str, wake_word: str = "hey vision", *, strict: bool = False) -> tuple[bool, str]:
    """Check if transcript begins with the configured wake word and strip it.

    Returns `(matched, remainder_command)`. When `strict=True`, requires the
    two-word greeting wake phrase to reduce false positives in casual speech.
    """
    cleaned = re.sub(r"[^a-z0-9\s]", " ", transcript.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    target = re.sub(r"\s+", " ", wake_word.lower().strip())
    if not target:
        return False, transcript.strip()

    if cleaned == target:
        return True, ""
    if cleaned.startswith(target + " "):
        return True, cleaned[len(target) :].strip()

    # Handle slight Whisper phonetic variations ("hay vision", "hey vishun").
    alt_patterns = [r"^he?y\s+(vision|vishun|vizion)\b\s*"]
    if not strict:
        alt_patterns.append(r"^vision\b\s*")
    for pat in alt_patterns:
        m = re.match(pat, cleaned)
        if m:
            return True, cleaned[m.end() :].strip()
    return False, transcript.strip()


def consume_ptt_trigger(trigger_path: Path) -> bool:
    """Check and clear a push-to-talk IPC flag created by labwc Super+Space hotkey."""
    if trigger_path.is_file():
        try:
            trigger_path.unlink()
        except OSError:
            pass
        return True
    return False
