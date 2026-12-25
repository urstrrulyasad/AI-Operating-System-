"""Offline sentence-streaming Piper TTS with espeak-ng fallback & barge-in."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from .prefs import load_voice_prefs as _load_voice_prefs

VOICE_PREFS_PATH = Path.home() / ".config" / "vision-voice.json"


def load_voice_prefs(prefs_path: Path | None = None) -> dict[str, object]:
    """Read user voice preferences (backward-compatible re-export)."""
    return _load_voice_prefs(prefs_path)


def resolve_voice_model_for_gender(default_model: Path, gender: str) -> Path | None:
    """Select matching Piper ONNX model if present for requested gender."""
    voice_dir = default_model.parent
    if gender == "female":
        if voice_dir.is_dir():
            for cand in sorted(voice_dir.glob("*.onnx")):
                low = cand.name.lower()
                if any(tok in low for tok in ("female", "lessac", "amy", "alba", "cori", "jenny", "kristin", "kathleen", "ljspeech", "libritts")):
                    return cand
        return None
    return default_model if default_model.is_file() else None


def clean_for_tts(text: str) -> str:
    """Strip markdown, code blocks, and raw URLs so TTS speaks naturally."""
    cleaned = re.sub(r"```[\s\S]*?```", " Code block omitted. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", " link ", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def split_sentences(text: str) -> list[str]:
    cleaned = clean_for_tts(text)
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    return [p.strip() for p in parts if p.strip()]


def _resolve_piper(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    found = shutil.which("piper")
    if found:
        return found
    # Under systemd or minimal PATH, check alongside the active venv python executable.
    venv_piper = Path(sys.executable).resolve().parent / "piper"
    if venv_piper.is_file():
        return str(venv_piper)
    return None


class PiperTTS:
    def __init__(
        self,
        voice_model: str | Path,
        *,
        fallback_bin: str = "espeak-ng",
        play_cmd: str | None = None,
        piper_bin: str | None = None,
    ) -> None:
        self.voice_model = Path(voice_model)
        self.piper_bin = _resolve_piper(piper_bin)
        self.fallback_bin = shutil.which(fallback_bin)
        self.play_cmd = play_cmd or shutil.which("pw-play") or shutil.which("aplay")
        self._cancel = threading.Event()
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        has_piper = self.piper_bin is not None and self.voice_model.is_file() and self.play_cmd is not None
        has_fallback = self.fallback_bin is not None
        return has_piper or has_fallback

    def interrupt(self) -> None:
        """Immediate barge-in cancellation of active TTS speech."""
        self._cancel.set()
        with self._lock:
            if self._active_proc and self._active_proc.poll() is None:
                self._active_proc.terminate()
                self._active_proc = None

    def speak(self, text: str) -> int:
        """Speak text sentence-by-sentence. Returns number of sentences spoken."""
        self._cancel.clear()
        sentences = split_sentences(text)
        spoken = 0
        for sentence in sentences:
            if self._cancel.is_set():
                break
            if self._speak_sentence(sentence):
                spoken += 1
        return spoken

    def _speak_sentence(self, sentence: str) -> bool:
        prefs = load_voice_prefs()
        gender = str(prefs.get("gender", "male"))
        speaker_target = str(prefs.get("selected_speaker", "")).strip()
        chosen_model = resolve_voice_model_for_gender(self.voice_model, gender)
        if self.piper_bin and chosen_model is not None and chosen_model.is_file() and self.play_cmd:
            piper_proc = subprocess.Popen(
                [self.piper_bin, "--model", str(chosen_model), "--output-raw"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if Path(self.play_cmd).name == "pw-play":
                play_args = [self.play_cmd, "--raw", "--rate", "22050", "--channels", "1", "--format", "s16"]
                if speaker_target:
                    play_args.extend(["--target", speaker_target])
                play_args.append("-")
            else:
                play_args = [self.play_cmd, "-f", "S16_LE", "-r", "22050", "-c", "1", "-"]
            play_proc = subprocess.Popen(
                play_args,
                stdin=piper_proc.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            assert piper_proc.stdin is not None
            with self._lock:
                self._active_proc = play_proc
            try:
                piper_proc.stdin.write((sentence + "\n").encode("utf-8"))
                piper_proc.stdin.close()
                if piper_proc.stdout:
                    piper_proc.stdout.close()
                play_proc.wait(timeout=30)
                piper_proc.wait(timeout=5)
                if play_proc.returncode == 0 and piper_proc.returncode == 0:
                    return True
            except Exception:
                play_proc.terminate()
                piper_proc.terminate()
            finally:
                if piper_proc.poll() is None:
                    piper_proc.terminate()
                with self._lock:
                    self._active_proc = None
            # Fall through to espeak-ng fallback if Piper or pw-play failed.

        if self.fallback_bin:
            espeak_voice = "en-gb+f3" if gender == "female" else "en-gb+m3"
            proc = subprocess.Popen(
                [self.fallback_bin, "-v", espeak_voice, "-s", "162", sentence],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with self._lock:
                self._active_proc = proc
            try:
                proc.wait(timeout=20)
                return proc.returncode == 0
            except Exception:
                proc.terminate()
                return False
            finally:
                if proc.poll() is None:
                    proc.terminate()
                with self._lock:
                    self._active_proc = None
        return False
