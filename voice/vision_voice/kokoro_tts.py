"""Lightweight local neural Kokoro TTS backend for Vision OS.

Inspired by OpenJarvis's KokoroTTSBackend (Apache License 2.0), redesigned to
run leaner on 8 GB RAM CPU-only Linux desktops:
- Primary engine: ``kokoro-onnx`` (ONNX Runtime CPU, int8 model — NO PyTorch,
  NO spaCy, ~10x smaller memory/disk footprint than the PyTorch stack).
- Optional secondary engine: ``kokoro`` PyTorch KPipeline (lazy-loaded only if
  a user explicitly installs it, with bounded LRU pipeline cache).
- Streams raw 24 kHz s16le mono PCM straight to ``pw-play`` / ``aplay`` (no
  WAV/soundfile round-trip).
- Strictly offline: never downloads weights at runtime.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

# Default search directories for optional offline Kokoro ONNX model pack.
DEFAULT_KOKORO_DIRS: tuple[Path, ...] = (
    Path("/usr/share/vision/voice/kokoro"),
    Path.home() / ".local" / "share" / "vision" / "voice" / "kokoro",
)

# Preferred ONNX filenames (int8 first for faster CPU inference & lower RAM).
_ONNX_FILENAMES: tuple[str, ...] = (
    "kokoro-v1.0.int8.onnx",
    "kokoro-v1.0.fp16.onnx",
    "kokoro-v1.0.onnx",
)
_VOICES_FILENAME = "voices-v1.0.bin"

# Curated British & American male/female voices for Vision OS.
KOKORO_VOICES: tuple[str, ...] = (
    "bm_george",   # British male (default Vision Jarvis-style)
    "bm_lewis",    # British male
    "bf_emma",     # British female (default Vision female)
    "bf_isabella", # British female
    "am_michael",  # American male
    "am_adam",     # American male
    "af_heart",    # American female
    "af_bella",    # American female
    "af_sky",      # American female
)

DEFAULT_MALE_VOICE = "bm_george"
DEFAULT_FEMALE_VOICE = "bf_emma"
KOKORO_SAMPLE_RATE = 24000

_VOICE_PREFIX_TO_LANG: dict[str, str] = {
    "a": "a",  # American English
    "b": "b",  # British English
    "z": "z",  # Mandarin Chinese
    "j": "j",  # Japanese
    "f": "f",  # French
    "i": "i",  # Italian
    "p": "p",  # Brazilian Portuguese
    "h": "h",  # Hindi
    "e": "e",  # Spanish
}


def resolve_kokoro_voice(gender: str, voice_id: str = "") -> str:
    """Resolve a Kokoro voice ID matching requested gender or explicit override."""
    vid = voice_id.strip().lower()
    if vid in KOKORO_VOICES:
        return vid
    return DEFAULT_FEMALE_VOICE if gender == "female" else DEFAULT_MALE_VOICE


def _lang_for_voice(voice_id: str) -> str:
    return _VOICE_PREFIX_TO_LANG.get(voice_id[:1].lower(), "b") if voice_id else "b"


def discover_kokoro_onnx_files(model_dir: str | Path | None = None) -> tuple[Path, Path] | None:
    """Locate offline ``kokoro-v1.0*.onnx`` + ``voices-v1.0.bin`` without network access."""
    candidates: list[Path] = []
    if model_dir:
        candidates.append(Path(model_dir))
    env_dir = os.environ.get("VISION_KOKORO_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(DEFAULT_KOKORO_DIRS)

    for directory in candidates:
        if not directory.is_dir():
            continue
        voices_path = directory / _VOICES_FILENAME
        if not voices_path.is_file():
            continue
        for fname in _ONNX_FILENAMES:
            onnx_path = directory / fname
            if onnx_path.is_file():
                return onnx_path, voices_path
    return None


def _float32_to_pcm16le(samples: Any) -> bytes:
    """Convert float32 waveform [-1, 1] directly to s16le bytes without soundfile."""
    import numpy as np  # Lazy: only imported when Kokoro is actually used.

    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return b""
    clipped = np.clip(arr, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


class KokoroTTS:
    """Offline neural Kokoro TTS backend (ONNX Runtime CPU primary, PyTorch optional)."""

    backend_id = "kokoro"

    def __init__(
        self,
        *,
        model_dir: str | Path | None = None,
        play_cmd: str | None = None,
        max_cached_pipelines: int = 2,
    ) -> None:
        self.model_dir = Path(model_dir) if model_dir else None
        self.play_cmd = play_cmd or shutil.which("pw-play") or shutil.which("aplay")
        self._max_cached_pipelines = max(1, max_cached_pipelines)
        self._onnx_session: Any | None = None
        self._pt_model: Any | None = None
        self._pt_pipelines: OrderedDict[str, Any] = OrderedDict()
        self._engine_kind: str = ""  # "onnx" | "torch" | ""
        self._cancel = threading.Event()
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.RLock()
        self._proc_lock = threading.Lock()

    @property
    def engine_kind(self) -> str:
        return self._engine_kind

    def _has_onnx_runtime(self) -> bool:
        try:
            import kokoro_onnx  # noqa: F401
            import numpy  # noqa: F401
            return True
        except ImportError:
            return False

    def _has_torch_kokoro(self) -> bool:
        try:
            import kokoro  # noqa: F401
            import numpy  # noqa: F401
            return True
        except ImportError:
            return False

    def available(self) -> bool:
        """Return True iff playback cmd and an offline Kokoro runtime+model are ready."""
        if not self.play_cmd:
            return False
        if discover_kokoro_onnx_files(self.model_dir) is not None and self._has_onnx_runtime():
            return True
        if self.model_dir is not None and (self.model_dir / "kokoro-v1_0.pth").is_file() and self._has_torch_kokoro():
            return True
        return False

    def available_voices(self) -> list[str]:
        return list(KOKORO_VOICES)

    def _ensure_engine(self) -> str:
        with self._lock:
            if self._engine_kind:
                return self._engine_kind
            onnx_files = discover_kokoro_onnx_files(self.model_dir)
            if onnx_files is not None and self._has_onnx_runtime():
                from kokoro_onnx import Kokoro  # type: ignore[import-not-found]

                onnx_path, voices_path = onnx_files
                self._onnx_session = Kokoro(str(onnx_path), str(voices_path))
                self._engine_kind = "onnx"
                return self._engine_kind

            if self.model_dir is not None and (self.model_dir / "kokoro-v1_0.pth").is_file() and self._has_torch_kokoro():
                import kokoro  # type: ignore[import-not-found]

                self._pt_model = kokoro.KModel(
                    repo_id="hexgrad/Kokoro-82M",
                    model=str(self.model_dir / "kokoro-v1_0.pth"),
                ).to("cpu").eval()
                self._engine_kind = "torch"
                return self._engine_kind

            raise RuntimeError("No offline Kokoro runtime/model available.")

    def _get_torch_pipeline(self, lang_code: str) -> Any:
        with self._lock:
            pipe = self._pt_pipelines.get(lang_code)
            if pipe is not None:
                self._pt_pipelines.move_to_end(lang_code)
                return pipe
            import kokoro  # type: ignore[import-not-found]

            pipe = kokoro.KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", model=self._pt_model)
            self._pt_pipelines[lang_code] = pipe
            if len(self._pt_pipelines) > self._max_cached_pipelines:
                _, evicted = self._pt_pipelines.popitem(last=False)
                close = getattr(evicted, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
            return pipe

    def synthesize_pcm16(
        self,
        text: str,
        *,
        voice_id: str = DEFAULT_MALE_VOICE,
        speed: float = 1.0,
    ) -> tuple[bytes, int]:
        """Synthesize raw mono s16le PCM bytes and return ``(pcm_bytes, sample_rate)``."""
        kind = self._ensure_engine()
        with self._lock:
            if kind == "onnx":
                assert self._onnx_session is not None
                lang = "en-gb" if voice_id.startswith("b") else "en-us"
                samples, sr = self._onnx_session.create(text, voice=voice_id, speed=speed, lang=lang)
                return _float32_to_pcm16le(samples), int(sr)

            import numpy as np

            pipe = self._get_torch_pipeline(_lang_for_voice(voice_id))
            chunks = [audio for _, _, audio in pipe(text, voice=voice_id, speed=speed)]
            if not chunks:
                return b"", KOKORO_SAMPLE_RATE
            return _float32_to_pcm16le(np.concatenate(chunks)), KOKORO_SAMPLE_RATE

    def interrupt(self) -> None:
        self._cancel.set()
        with self._proc_lock:
            proc = self._active_proc
            self._active_proc = None
        if proc is not None and proc.poll() is None:
            proc.kill()  # speak_pcm owns wait; do not stall the control loop

    def speak_pcm(
        self,
        pcm_bytes: bytes,
        sample_rate: int = KOKORO_SAMPLE_RATE,
        *,
        speaker_target: str = "",
    ) -> bool:
        """Stream raw s16le mono PCM directly to ``pw-play`` or ``aplay``."""
        if not pcm_bytes or not self.play_cmd or self._cancel.is_set():
            return False
        if Path(self.play_cmd).name == "pw-play":
            args = [self.play_cmd, "--raw", "--rate", str(sample_rate), "--channels", "1", "--format", "s16"]
            if speaker_target:
                args.extend(["--target", speaker_target])
            args.append("-")
        else:
            args = [self.play_cmd, "-f", "S16_LE", "-r", str(sample_rate), "-c", "1", "-"]

        with self._proc_lock:
            if self._cancel.is_set():
                return False
            proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._active_proc = proc
        try:
            assert proc.stdin is not None
            proc.stdin.write(pcm_bytes)
            proc.stdin.close()
            proc.wait(timeout=30)
            return proc.returncode == 0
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
            with self._proc_lock:
                self._active_proc = None

    def speak_sentence(
        self,
        sentence: str,
        *,
        gender: str = "male",
        voice_id: str = "",
        speed: float = 1.0,
        speaker_target: str = "",
        cancel_event: threading.Event | None = None,
    ) -> bool:
        """Synthesize and play a single sentence via offline Kokoro."""
        self._cancel.clear()
        if cancel_event is not None and cancel_event.is_set():
            return False
        resolved_voice = resolve_kokoro_voice(gender, voice_id)
        try:
            pcm, sr = self.synthesize_pcm16(sentence, voice_id=resolved_voice, speed=speed)
        except Exception:
            return False
        return self.speak_pcm(pcm, sr, speaker_target=speaker_target)

    def close(self) -> None:
        self.interrupt()
        with self._lock:
            for pipe in self._pt_pipelines.values():
                close = getattr(pipe, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
            self._pt_pipelines.clear()
            self._pt_model = None
            self._onnx_session = None
            self._engine_kind = ""


__all__ = [
    "DEFAULT_FEMALE_VOICE",
    "DEFAULT_KOKORO_DIRS",
    "DEFAULT_MALE_VOICE",
    "KOKORO_SAMPLE_RATE",
    "KOKORO_VOICES",
    "KokoroTTS",
    "discover_kokoro_onnx_files",
    "resolve_kokoro_voice",
]
