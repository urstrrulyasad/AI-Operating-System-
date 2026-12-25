"""Offline STT backends with OpenJarvis-style auto-discovery & hotword biasing.

Discovery order (strictly offline, CPU-only, zero telemetry):
1. ``faster-whisper`` (CTranslate2 int8 + VAD filter + hotwords — optional extra)
2. ``whisper-server`` (persistent HTTP whisper.cpp server, zero cold-load latency)
3. ``whisper-cli`` (bundled in Vision OS ISO, uses ``--prompt`` hotword hint)
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import wave
from inspect import signature
from pathlib import Path
from typing import Any

import httpx


DEFAULT_FASTER_WHISPER_DIR = Path("/usr/share/vision/voice/faster-whisper")


def _load_wav_float32_16k(wav_path: Path) -> Any | None:
    """Decode mono 16 kHz PCM16 WAV via stdlib wave + numpy (bypasses PyAV 19 API break)."""
    try:
        import numpy as np

        with wave.open(str(wav_path), "rb") as wf:
            if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != 16000:
                return None
            raw = wf.readframes(wf.getnframes())
        if not raw:
            return None
        aligned = raw[: (len(raw) // 2) * 2]
        return np.frombuffer(aligned, dtype="<i2").astype(np.float32) / 32768.0
    except Exception:
        return None


class FasterWhisperSTT:
    """Optional CTranslate2 int8 Whisper backend (mirrors OpenJarvis FasterWhisperBackend)."""

    backend_id = "faster-whisper"

    def __init__(
        self,
        model_size: str = "tiny.en",
        *,
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int = 2,
        download_root: str | Path | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.cpu_threads = max(1, cpu_threads)
        self.download_root = str(download_root) if download_root else None
        self._model: Any | None = None

    @staticmethod
    def _installed() -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    def available(self) -> bool:
        if not self._installed():
            return False
        model_path = Path(self.model_size)
        if model_path.is_dir():
            return (model_path / "model.bin").is_file()
        if self.download_root:
            root = Path(self.download_root)
            return root.is_dir() and (
                (root / "model.bin").is_file()
                or any(root.glob("models--*/snapshots/*/model.bin"))
            )
        return True

    def _ensure_model(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]

            kwargs: dict[str, Any] = {
                "device": self.device,
                "compute_type": self.compute_type,
                "cpu_threads": self.cpu_threads,
                "local_files_only": True,
            }
            if self.download_root and not Path(self.model_size).is_dir():
                kwargs["download_root"] = self.download_root
            self._model = WhisperModel(self.model_size, **kwargs)
        return self._model

    def transcribe(self, wav_path: Path, *, hotwords: str | None = None, language: str = "en") -> str:
        if not wav_path.is_file():
            return ""
        model = self._ensure_model()
        kwargs: dict[str, Any] = {"language": language, "vad_filter": True}
        if hotwords and "hotwords" in signature(model.transcribe).parameters:
            # Exact OpenJarvis #1301 pattern: hotwords always paired with vad_filter=True.
            kwargs["hotwords"] = hotwords
        # Pass float32 numpy array for standard 16 kHz mono PCM16 WAVs to bypass
        # faster-whisper 1.2.1 + PyAV 19 `metadata_errors` incompatibility and overhead.
        audio_input = _load_wav_float32_16k(wav_path)
        source: Any = audio_input if audio_input is not None else str(wav_path)
        segments, _ = model.transcribe(source, **kwargs)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


class WhisperSTT:
    """Offline whisper.cpp STT adapter (whisper-server HTTP or whisper-cli with --prompt hotwords)."""

    backend_id = "whisper.cpp"

    def __init__(
        self,
        model_path: str | Path,
        *,
        server_url: str | None = None,
        cli_binary: str | None = None,
    ) -> None:
        self.model_path = Path(model_path)
        self.server_url = server_url.rstrip("/") if server_url else None
        self.cli_binary = cli_binary or shutil.which("whisper-cli") or shutil.which("whisper-cpp")

    def available(self) -> bool:
        if self.server_url:
            return True
        return self.cli_binary is not None and self.model_path.is_file()

    def transcribe(self, wav_path: Path, *, hotwords: str | None = None, language: str = "en") -> str:
        if not wav_path.is_file():
            return ""
        if self.server_url:
            data: dict[str, str] = {"temperature": "0.0", "response_format": "json"}
            if hotwords:
                data["prompt"] = hotwords
            with wav_path.open("rb") as fh:
                with httpx.Client(timeout=30.0, trust_env=False) as client:
                    resp = client.post(
                        f"{self.server_url}/inference",
                        files={"file": (wav_path.name, fh, "audio/wav")},
                        data=data,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
            return str(payload.get("text", "")).strip()

        if not self.cli_binary or not self.model_path.is_file():
            return ""

        cmd = [
            self.cli_binary,
            "-m",
            str(self.model_path),
            "-f",
            str(wav_path),
            "--no-timestamps",
            "-nt",
        ]
        if hotwords:
            # Vocabulary bias fixes "Hey Vision" -> "Head vision"/"Cave vision" on accented speech.
            cmd.extend(["--prompt", hotwords])
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Whisper speech recognition failed (exit {proc.returncode}). Run Test Mic & STT.")
        return " ".join(ln.strip() for ln in proc.stdout.splitlines() if ln.strip()).strip()


def discover_stt_backend(
    model_path: str | Path,
    *,
    preferred: str = "auto",
    server_url: str | None = None,
    cli_binary: str | None = None,
    faster_whisper_model: str = "tiny.en",
    faster_whisper_dir: str | Path | None = None,
) -> WhisperSTT | FasterWhisperSTT:
    """Auto-discover the fastest healthy offline STT backend (OpenJarvis pattern).

    Prioritizes ``faster-whisper`` (OpenJarvis's exact local CTranslate2 int8 engine)
    whenever installed with a local offline model directory.
    """
    pref = preferred.strip().lower()
    fw_dir = Path(faster_whisper_dir) if faster_whisper_dir else DEFAULT_FASTER_WHISPER_DIR
    if pref in {"auto", "faster-whisper"}:
        fw_model = str(fw_dir) if (fw_dir.is_dir() and (fw_dir / "model.bin").is_file()) else faster_whisper_model
        fw = FasterWhisperSTT(fw_model, download_root=fw_dir if fw_dir.is_dir() else None)
        if fw.available():
            try:
                fw._ensure_model()
                return fw
            except Exception as exc:
                print(f"[vision-voice] WARNING: faster-whisper unavailable ({type(exc).__name__}); falling back to whisper.cpp.", file=sys.stderr)
    return WhisperSTT(model_path, server_url=server_url, cli_binary=cli_binary)


__all__ = ["DEFAULT_FASTER_WHISPER_DIR", "FasterWhisperSTT", "WhisperSTT", "discover_stt_backend"]
