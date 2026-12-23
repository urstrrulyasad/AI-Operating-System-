"""Offline sentence-streaming Piper TTS with espeak-ng fallback & barge-in."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from pathlib import Path


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    return [p.strip() for p in parts if p.strip()]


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
        self.piper_bin = piper_bin or shutil.which("piper")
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
        if self.piper_bin and self.voice_model.is_file() and self.play_cmd:
            piper_proc = subprocess.Popen(
                [self.piper_bin, "--model", str(self.voice_model), "--output-raw"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            play_args = (
                [self.play_cmd, "--rate", "22050", "--channels", "1", "--format", "s16", "-"]
                if Path(self.play_cmd).name == "pw-play"
                else [self.play_cmd, "-f", "S16_LE", "-r", "22050", "-c", "1", "-"]
            )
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
                return play_proc.returncode == 0
            except Exception:
                play_proc.terminate()
                piper_proc.terminate()
                return False
            finally:
                if piper_proc.poll() is None:
                    piper_proc.terminate()
                with self._lock:
                    self._active_proc = None

        if self.fallback_bin:
            proc = subprocess.Popen(
                [self.fallback_bin, sentence],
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
