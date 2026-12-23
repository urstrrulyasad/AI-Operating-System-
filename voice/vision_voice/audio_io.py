"""Audio capture/playback helpers with graceful headless VM degradation."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AudioCapabilities:
    can_record: bool
    can_play: bool
    record_cmd: str | None = None
    play_cmd: str | None = None


def probe_audio() -> AudioCapabilities:
    """Detect PipeWire/ALSA tooling without failing on headless VMs."""
    if os.name == "nt":
        return AudioCapabilities(can_record=False, can_play=False)

    rec = shutil.which("pw-record") or shutil.which("arecord")
    play = shutil.which("pw-play") or shutil.which("aplay")

    # Also verify /dev/snd exists so containers/VMs with zero sound cards degrade cleanly.
    has_snd = Path("/dev/snd").is_dir() and any(Path("/dev/snd").iterdir())
    if not has_snd:
        return AudioCapabilities(can_record=False, can_play=False, record_cmd=None, play_cmd=None)

    return AudioCapabilities(
        can_record=rec is not None,
        can_play=play is not None,
        record_cmd=rec,
        play_cmd=play,
    )


def write_wav_pcm16(path: Path, pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return path


def record_clip(seconds: float, caps: AudioCapabilities, sample_rate: int = 16000) -> Path | None:
    """Record a short mono 16kHz PCM16 WAV clip using pw-record or arecord."""
    if not caps.can_record or not caps.record_cmd:
        return None
    fd, tmp_name = tempfile.mkstemp(prefix="vision_rec_", suffix=".wav")
    os.close(fd)
    out_path = Path(tmp_name)
    exe = Path(caps.record_cmd).name
    if exe == "pw-record":
        cmd = [caps.record_cmd, "--rate", str(sample_rate), "--channels", "1", "--format", "s16", str(out_path)]
    else:
        cmd = [caps.record_cmd, "-f", "S16_LE", "-r", str(sample_rate), "-c", "1", "-d", str(max(1, int(seconds))), str(out_path)]

    try:
        if exe == "pw-record":
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                proc.wait(timeout=max(0.5, seconds))
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=2)
        else:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=seconds + 3, check=False)
        return out_path if out_path.is_file() and out_path.stat().st_size > 44 else None
    except Exception:
        out_path.unlink(missing_ok=True)
        return None
