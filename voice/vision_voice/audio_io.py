"""Audio capture/playback helpers, device discovery & graceful degradation."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from collections import deque
import wave
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable

from .wake import pcm16_rms


@dataclass(frozen=True)
class AudioCapabilities:
    can_record: bool
    can_play: bool
    record_cmd: str | None = None
    play_cmd: str | None = None


@dataclass(frozen=True)
class AudioDevice:
    name: str
    description: str
    kind: str  # "source" | "sink"
    is_monitor: bool = False
    is_default: bool = False


def pipewire_socket_available() -> bool:
    """Return True if a PipeWire user socket exists in XDG_RUNTIME_DIR."""
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if not xdg_rt:
        return False
    return (Path(xdg_rt) / "pipewire-0").exists()


def probe_audio() -> AudioCapabilities:
    """Detect PipeWire/ALSA tooling without failing on headless VMs."""
    if os.name == "nt":
        return AudioCapabilities(can_record=False, can_play=False)

    rec = shutil.which("pw-record") or shutil.which("arecord")
    play = shutil.which("pw-play") or shutil.which("aplay")

    # Verify /dev/snd exists so containers/VMs with zero sound cards degrade cleanly.
    has_snd = Path("/dev/snd").is_dir() and any(Path("/dev/snd").iterdir())
    if not has_snd and not pipewire_socket_available():
        return AudioCapabilities(can_record=False, can_play=False, record_cmd=None, play_cmd=None)

    return AudioCapabilities(
        can_record=rec is not None,
        can_play=play is not None,
        record_cmd=rec,
        play_cmd=play,
    )


def _filter_source_devices(raw_lines: list[tuple[str, str]]) -> list[AudioDevice]:
    devices: list[AudioDevice] = []
    for name, desc in raw_lines:
        low_n = name.lower()
        low_d = desc.lower()
        is_mon = low_n.endswith(".monitor") or "monitor of " in low_d
        devices.append(AudioDevice(name=name, description=desc or name, kind="source", is_monitor=is_mon))
    return devices


def list_audio_devices(kind: str = "source") -> list[AudioDevice]:
    """List physical audio inputs or outputs, flagging monitor/virtual sources explicitly."""
    if os.name == "nt":
        return []
    # Prefer pactl (pipewire-pulse) for stable node names & descriptions
    if shutil.which("pactl"):
        sub = "sources" if kind == "source" else "sinks"
        try:
            p = subprocess.run(["pactl", "list", sub], capture_output=True, text=True, timeout=4, check=False, env={**os.environ, "LC_ALL": "C"})
            if p.returncode == 0 and p.stdout:
                entries: list[tuple[str, str]] = []
                cur_name = ""
                cur_desc = ""
                for ln in p.stdout.splitlines():
                    s = ln.strip()
                    if s.startswith("Name:"):
                        if cur_name:
                            entries.append((cur_name, cur_desc or cur_name))
                        cur_name = s.split(":", 1)[1].strip()
                        cur_desc = ""
                    elif s.startswith("Description:") and cur_name:
                        cur_desc = s.split(":", 1)[1].strip()
                if cur_name:
                    entries.append((cur_name, cur_desc or cur_name))
                if kind == "source":
                    return _filter_source_devices(entries)
                return [AudioDevice(name=n, description=d, kind="sink", is_monitor=False) for n, d in entries]
        except Exception:
            pass

    # Fallback: wpctl status parsing
    if shutil.which("wpctl"):
        try:
            p = subprocess.run(["wpctl", "status"], capture_output=True, text=True, timeout=4, check=False, env={**os.environ, "LC_ALL": "C"})
            if p.returncode == 0 and p.stdout:
                section = "Sources:" if kind == "source" else "Sinks:"
                in_sec = False
                results: list[AudioDevice] = []
                for ln in p.stdout.splitlines():
                    stripped = ln.strip()
                    if section in stripped:
                        in_sec = True
                        continue
                    if in_sec:
                        if not stripped or stripped.endswith(":") or "Filters:" in stripped or "Streams:" in stripped:
                            if results or "Filters:" in stripped or "Streams:" in stripped or stripped.endswith(":"):
                                break
                        m = re.search(r"(\d+)\.\s+([^[]+)", stripped)
                        if m:
                            nid, desc = m.group(1), m.group(2).strip()
                            is_mon = kind == "source" and "monitor" in desc.lower()
                            results.append(AudioDevice(name=nid, description=desc, kind=kind, is_monitor=is_mon,
                                                       is_default='*' in stripped[:m.start()]))
                return results
        except Exception:
            pass
    return []


def select_best_microphone(preferred: str = "") -> str | None:
    """Honor the configured or actual default microphone, never a monitor source."""
    physical = [d for d in list_audio_devices("source") if not d.is_monitor]
    if preferred:
        for d in physical:
            if d.name == preferred or d.description == preferred:
                return d.name
        # Do not silently substitute another microphone for an explicitly selected one.
        return None
    if shutil.which("pactl"):
        try:
            p = subprocess.run(["pactl", "get-default-source"], capture_output=True,
                               text=True, timeout=3, check=False)
            if p.returncode == 0 and any(d.name == p.stdout.strip() for d in physical):
                return p.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return next((d.name for d in physical if d.is_default), physical[0].name if physical else None)


def get_source_state(target: str | None = None) -> tuple[bool, bool, str]:
    """Use the correct addressing API for Pulse names vs PipeWire numeric node IDs."""
    if target and not target.isdecimal():
        if not shutil.which("pactl"):
            return False, False, "pactl unavailable for named source"
        try:
            p = subprocess.run(["pactl", "get-source-mute", target], capture_output=True,
                               text=True, timeout=3, check=False, env={**os.environ, "LC_ALL": "C"})
            state = p.stdout.strip().lower()
            if p.returncode == 0 and state in {"mute: yes", "mute: no"}:
                return True, state == "mute: yes", p.stdout.strip()
            return False, False, p.stderr.strip() or "Selected microphone unavailable"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, False, str(exc)
    if not shutil.which("wpctl"):
        return False, False, "wpctl unavailable"
    try:
        p = subprocess.run(["wpctl", "get-volume", target or "@DEFAULT_AUDIO_SOURCE@"],
                           capture_output=True, text=True, timeout=3, check=False,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, str(exc)
    out = (p.stdout or "").strip()
    if p.returncode != 0 or not out.startswith("Volume:"):
        return False, False, p.stderr.strip() or "No microphone detected"
    return True, "MUTED" in out.upper(), out


@dataclass(frozen=True)
class PCMQuality:
    rms: float
    clipped_fraction: float
    dc_offset: float

    @property
    def overloaded(self) -> bool:
        # Do not send severely clipped or DC-saturated audio into wake matching.
        # A few clipped peaks are tolerated; ordinary speech is not rejected.
        return self.rms >= 0.75 or self.clipped_fraction >= 0.15 or abs(self.dc_offset) >= 0.35


def pcm_quality(pcm: bytes) -> PCMQuality:
    count = len(pcm) // 2
    if not count:
        return PCMQuality(0.0, 0.0, 0.0)
    samples = struct.unpack(f"<{count}h", pcm[:count * 2])
    return PCMQuality(
        pcm16_rms(pcm),
        sum(abs(s) >= 32000 for s in samples) / count,
        sum(samples) / count / 32768.0,
    )


class PCMStream:
    """Bounded, continuous microphone reader. Audio stays in RAM until consumed."""
    def __init__(self, caps: AudioCapabilities, sample_rate: int, target: str | None):
        if not caps.can_record or not caps.record_cmd:
            raise OSError("No microphone recorder")
        self.frame_bytes = sample_rate * 2 // 10  # 100 ms PCM16 frames
        self.target = target
        self.frames = deque(maxlen=120)  # never buffer more than 12 seconds
        self.condition = threading.Condition()
        self.closed = False
        if Path(caps.record_cmd).name == "pw-record":
            cmd = [caps.record_cmd, "--raw", "--rate", str(sample_rate),
                   "--channels", "1", "--format", "s16"]
            if target:
                cmd += ["--target", target]
            cmd += ["-"]
        else:
            # The ALSA default device cannot accept Pulse source names.
            cmd = [caps.record_cmd, "-q", "-t", "raw", "-f", "S16_LE",
                   "-r", str(sample_rate), "-c", "1"]
        self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def _pump(self):
        try:
            assert self.process.stdout is not None
            while not self.closed:
                frame = self.process.stdout.read(self.frame_bytes)
                if len(frame) != self.frame_bytes:
                    break
                with self.condition:
                    self.frames.append(frame)
                    self.condition.notify_all()
        finally:
            with self.condition:
                self.closed = True
                self.condition.notify_all()

    def flush(self):
        with self.condition:
            self.frames.clear()

    def read_frame(self, timeout: float = 1.5) -> bytes:
        deadline = time.monotonic() + timeout
        with self.condition:
            while not self.frames and not self.closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Microphone stopped producing audio")
                self.condition.wait(remaining)
            if not self.frames:
                raise OSError("Microphone stream closed")
            return self.frames.popleft()

    def utterance(self, wait_seconds: float, threshold: float, max_seconds: float = 8.0,
                  cancelled: Callable[[], bool] | None = None,
                  quiet_observer: Callable[[float], None] | None = None) -> bytes:
        """Wait for speech, preserve 300ms pre-roll, stop at a 600ms speech endpoint."""
        before = deque(maxlen=3)
        spoken = []
        silent_frames = 0
        overloaded_frames = 0
        wait_frames = max(1, round(wait_seconds * 10))
        max_frames = max(1, round(max_seconds * 10))
        while not spoken or len(spoken) < max_frames:
            if cancelled is not None and cancelled():
                self.flush()
                return b""
            frame = self.read_frame()
            level = pcm16_rms(frame)
            loud = level >= threshold
            overloaded_frames = overloaded_frames + 1 if level >= 0.75 else 0
            if overloaded_frames >= 10:
                return b"".join([*spoken, frame])
            if not spoken:
                if loud:
                    spoken.extend(before)
                    spoken.append(frame)
                else:
                    if quiet_observer is not None:
                        quiet_observer(level)
                    before.append(frame)
                    wait_frames -= 1
                    if wait_frames <= 0:
                        return b""
            else:
                spoken.append(frame)
                silent_frames = 0 if loud else silent_frames + 1
                if silent_frames >= 6:
                    break
        return b"".join(spoken)

    def close(self):
        self.closed = True
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.thread.join(timeout=2)
        if self.process.stdout:
            self.process.stdout.close()
        self.flush()


def write_wav_pcm16(path: Path, pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    aligned = pcm_bytes[: (len(pcm_bytes) // 2) * 2]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(aligned)
    return path


def record_raw_pcm(
    seconds: float,
    caps: AudioCapabilities,
    *,
    sample_rate: int = 16000,
    target: str | None = None,
) -> bytes:
    """Capture mono 16kHz PCM16 bytes cleanly without WAV header corruption."""
    if not caps.can_record or not caps.record_cmd:
        return b""
    exe = Path(caps.record_cmd).name
    try:
        if exe == "pw-record":
            cmd = [caps.record_cmd, "--raw", "--rate", str(sample_rate), "--channels", "1", "--format", "s16"]
            if target:
                cmd.extend(["--target", target])
            cmd.append("-")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                pcm_bytes, _ = proc.communicate(timeout=max(0.5, seconds))
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    pcm_bytes, _ = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    pcm_bytes, _ = proc.communicate(timeout=1)
            if not pcm_bytes:
                return b""
            return pcm_bytes[: (len(pcm_bytes) // 2) * 2]

        # ALSA arecord fallback (raw signed 16-bit LE to stdout)
        cmd = [
            caps.record_cmd,
            "-q",
            "-t",
            "raw",
            "-f",
            "S16_LE",
            "-r",
            str(sample_rate),
            "-c",
            "1",
            "-d",
            str(max(1, int(round(seconds)))),
        ]
        if target:
            cmd.extend(["-D", target])
        p = subprocess.run(cmd, capture_output=True, timeout=seconds + 3, check=False)
        if p.returncode != 0 or not p.stdout:
            return b""
        return p.stdout[: (len(p.stdout) // 2) * 2]
    except Exception:
        return b""


def normalize_pcm16(pcm_bytes: bytes, target_rms: float = 0.08, max_gain: float = 15.0) -> bytes:
    """Boost quiet laptop-mic speech cleanly toward Whisper's sweet spot without clipping or amplifying pure silence."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return pcm_bytes
    rms = pcm16_rms(pcm_bytes)
    if rms < 0.0005 or rms >= target_rms:
        return pcm_bytes[: count * 2]
    gain = min(max_gain, target_rms / rms)
    if gain <= 1.05:
        return pcm_bytes[: count * 2]
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    boosted = [max(-32768, min(32767, int(s * gain))) for s in samples]
    return struct.pack(f"<{count}h", *boosted)


def record_clip(
    seconds: float,
    caps: AudioCapabilities,
    sample_rate: int = 16000,
    *,
    target: str | None = None,
    preroll_pcm: bytes = b"",
    stream: PCMStream | None = None,
    threshold: float = 0.0015,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[Path | None, bytes]:
    """Record a mono 16kHz PCM16 WAV clip (optional pre-roll + auto-gain). Returns (wav_path, raw_pcm)."""
    raw_pcm = stream.utterance(seconds, threshold, cancelled=cancelled) if stream else record_raw_pcm(seconds, caps, sample_rate=sample_rate, target=target)
    return prepare_pcm_clip(raw_pcm, sample_rate, preroll_pcm=preroll_pcm)


def prepare_pcm_clip(raw_pcm: bytes, sample_rate: int = 16000, *,
                     preroll_pcm: bytes = b"") -> tuple[Path | None, bytes]:
    """Write a private temporary WAV only after the caller accepts the PCM."""
    if len(raw_pcm) < 64:
        return None, b""
    combined = normalize_pcm16((preroll_pcm + raw_pcm) if preroll_pcm else raw_pcm)
    fd, tmp_name = tempfile.mkstemp(prefix="vision_rec_", suffix=".wav")
    os.close(fd)
    out_path = Path(tmp_name)
    try:
        write_wav_pcm16(out_path, combined, sample_rate=sample_rate, channels=1)
        return out_path, raw_pcm
    except Exception:
        out_path.unlink(missing_ok=True)
        return None, b""


def is_silent_pcm(pcm_bytes: bytes, threshold: float = 0.004) -> bool:
    return pcm16_rms(pcm_bytes) < threshold
