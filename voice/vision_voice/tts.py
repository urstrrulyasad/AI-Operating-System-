"""Offline sentence-streaming TTS with auto-discovery: Kokoro -> Piper -> espeak-ng."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path

from .kokoro_tts import KokoroTTS, resolve_kokoro_voice
from .prefs import load_voice_prefs as _load_voice_prefs

TTS_BACKEND_ORDER: tuple[str, ...] = ("kokoro", "piper", "espeak")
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


_MIN_SPEECH_CHUNK_CHARS = 20


def split_sentences(text: str, *, min_chunk_chars: int = 0) -> list[str]:
    cleaned = clean_for_tts(text)
    if not cleaned:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", cleaned) if p.strip()]
    if min_chunk_chars <= 0:
        return parts
    # OpenJarvis-style fragment merging: avoid awkward pauses on tiny phrases like "Done."
    merged: list[str] = []
    for part in parts:
        if merged and len(merged[-1]) < min_chunk_chars:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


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
        kokoro: KokoroTTS | None = None,
        kokoro_dir: str | Path | None = None,
    ) -> None:
        self.voice_model = Path(voice_model)
        self.piper_bin = _resolve_piper(piper_bin)
        self.fallback_bin = shutil.which(fallback_bin)
        self.play_cmd = play_cmd or shutil.which("pw-play") or shutil.which("aplay")
        self.kokoro = kokoro if kokoro is not None else KokoroTTS(model_dir=kokoro_dir, play_cmd=self.play_cmd)
        self.last_engine: str = ""
        self._cancel = threading.Event()
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._synth_proc: subprocess.Popen[bytes] | None = None
        self._playback: threading.Thread | None = None

    def _ordered_engines(self, preferred: str = "auto") -> list[str]:
        pref = preferred.strip().lower()
        if pref in TTS_BACKEND_ORDER:
            return list(dict.fromkeys((pref, *TTS_BACKEND_ORDER)))
        return list(TTS_BACKEND_ORDER)

    def active_backend(self, preferred: str = "auto") -> str:
        """Return the highest-priority healthy offline TTS engine."""
        prefs = load_voice_prefs()
        gender = str(prefs.get("gender", "male"))
        chosen = preferred if preferred and preferred != "auto" else str(prefs.get("tts_engine", "auto"))
        for engine in self._ordered_engines(chosen):
            if engine == "kokoro" and self.kokoro.available():
                return "kokoro"
            if engine == "piper":
                model = resolve_voice_model_for_gender(self.voice_model, gender)
                if self.piper_bin and model is not None and model.is_file() and self.play_cmd:
                    return "piper"
            if engine == "espeak" and self.fallback_bin:
                return "espeak"
        return ""

    def available(self) -> bool:
        has_kokoro = self.kokoro.available()
        has_piper = self.piper_bin is not None and self.voice_model.is_file() and self.play_cmd is not None
        has_fallback = self.fallback_bin is not None
        return has_kokoro or has_piper or has_fallback

    def interrupt(self) -> None:
        """Immediate barge-in cancellation of active TTS speech."""
        self._cancel.set()
        self.kokoro.interrupt()
        with self._lock:
            for proc in (self._active_proc, self._synth_proc):
                if proc is not None and proc.poll() is None:
                    proc.kill()  # private subprocess; worker owns wait/cleanup

    def speak_interruptibly(self, text: str, cancelled: Callable[[], bool]) -> int | None:
        """Run on the voice control thread. None denotes intentional interruption.

        Native inference may not be preemptible. Leave at most one worker to
        discard its result, and never reset cancellation until it has exited.
        """
        while self._playback and self._playback.is_alive():
            if cancelled():
                return None
            self._playback.join(0.04)
        if cancelled():
            return None
        self._cancel.clear()
        result: Future[int] = Future()

        def render() -> None:
            try:
                result.set_result(self._render(text))
            except BaseException as exc:
                result.set_exception(exc)

        self._playback = threading.Thread(target=render, name="vision-speech", daemon=True)
        self._playback.start()
        try:
            while not result.done():
                self._playback.join(0.04)
                if cancelled():
                    self.interrupt()
                    return None
            return result.result()
        finally:
            if not result.done() and not self._cancel.is_set():
                self.interrupt()

    def speak(self, text: str) -> int:
        """Speak text sentence-by-sentence. Returns number of sentences spoken."""
        if self._playback:
            self._playback.join()
        self._cancel.clear()
        return self._render(text)

    def _render(self, text: str) -> int:
        sentences = split_sentences(text, min_chunk_chars=_MIN_SPEECH_CHUNK_CHARS)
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
        preferred = str(prefs.get("tts_engine", "auto"))
        voice_id = str(prefs.get("tts_voice_id", "")).strip()
        speed = float(prefs.get("tts_speed", 1.0))

        for engine in self._ordered_engines(preferred):
            if self._cancel.is_set():
                return False
            if engine == "kokoro" and self.kokoro.available():
                if self.kokoro.speak_sentence(
                    sentence,
                    gender=gender,
                    voice_id=voice_id,
                    speed=speed,
                    speaker_target=speaker_target,
                    cancel_event=self._cancel,
                ):
                    self.last_engine = "kokoro"
                    return True
                continue

            if engine == "piper":
                chosen_model = resolve_voice_model_for_gender(self.voice_model, gender)
                if self.piper_bin and chosen_model is not None and chosen_model.is_file() and self.play_cmd:
                    with self._lock:
                        if self._cancel.is_set():
                            return False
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
                        try:
                            play_proc = subprocess.Popen(
                                play_args,
                                stdin=piper_proc.stdout,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                            )
                            assert piper_proc.stdin is not None
                        except OSError:
                            piper_proc.kill()
                            piper_proc.wait()
                            continue
                        self._synth_proc = piper_proc
                        self._active_proc = play_proc
                    try:
                        piper_proc.stdin.write((sentence + "\n").encode("utf-8"))
                        piper_proc.stdin.close()
                        if piper_proc.stdout:
                            piper_proc.stdout.close()
                        play_proc.wait(timeout=30)
                        piper_proc.wait(timeout=5)
                        if play_proc.returncode == 0 and piper_proc.returncode == 0:
                            self.last_engine = "piper"
                            return True
                    except Exception:
                        for p in (play_proc, piper_proc):
                            if p.poll() is None:
                                p.terminate()
                                try:
                                    p.wait(timeout=2)
                                except subprocess.TimeoutExpired:
                                    p.kill()
                                    p.wait(timeout=1)
                    finally:
                        if piper_proc.poll() is None:
                            piper_proc.terminate()
                            try:
                                piper_proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                piper_proc.kill()
                                piper_proc.wait(timeout=1)
                        if play_proc.poll() is None:
                            play_proc.terminate()
                            try:
                                play_proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                play_proc.kill()
                                play_proc.wait(timeout=1)
                        with self._lock:
                            self._active_proc = None
                            self._synth_proc = None
                continue

            if engine == "espeak" and self.fallback_bin:
                espeak_voice = "en-gb+f3" if gender == "female" else "en-gb+m3"
                with self._lock:
                    if self._cancel.is_set():
                        return False
                    proc = subprocess.Popen(
                        [self.fallback_bin, "-v", espeak_voice, "-s", "162", sentence],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._active_proc = proc
                try:
                    proc.wait(timeout=20)
                    if proc.returncode == 0:
                        self.last_engine = "espeak"
                        return True
                    return False
                except Exception:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=1)
                    return False
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=1)
                    with self._lock:
                        self._active_proc = None
        return False


def discover_tts_backend(
    voice_model: str | Path = "/usr/share/vision/voice/en_GB-alan-medium.onnx",
    *,
    preferred: str = "auto",
    fallback_bin: str = "espeak-ng",
    kokoro_dir: str | Path | None = None,
) -> tuple[PiperTTS, str]:
    """Build the unified Vision TTS engine and report its active backend id."""
    engine = PiperTTS(voice_model, fallback_bin=fallback_bin, kokoro_dir=kokoro_dir)
    return engine, engine.active_backend(preferred)


__all__ = [
    "TTS_BACKEND_ORDER",
    "KokoroTTS",
    "PiperTTS",
    "clean_for_tts",
    "discover_tts_backend",
    "load_voice_prefs",
    "resolve_kokoro_voice",
    "resolve_voice_model_for_gender",
    "split_sentences",
]
