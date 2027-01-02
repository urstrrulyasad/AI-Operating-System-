"""Audio capture/playback helpers, device discovery & graceful degradation."""

from __future__ import annotations

import math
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


_BLUETOOTH_TOKENS = (
    "bluez_input",
    "bluez_output",
    "bluez_card",
    "bluetooth",
    "headset-head-unit",
    "handsfree",
    "airpod",
    "airbud",
    "earbud",
    "buds",
    "tws",
)
_HEADSET_TOKENS = (
    "headset",
    "headphone",
    "earphone",
    "trrs",
    "analog-input-headset",
    "analog-output-headphones",
)
_INTERNAL_TOKENS = (
    "internal",
    "built-in",
    "builtin",
    "digital mic",
    "dmic",
    "array",
    "laptop",
)


def classify_audio_device(device: AudioDevice) -> str:
    """Classify an audio source/sink as bluetooth, headset, usb, internal, or external."""
    hay = f"{device.name} {device.description}".lower()
    if any(tok in hay for tok in _BLUETOOTH_TOKENS):
        return "bluetooth"
    if any(tok in hay for tok in _HEADSET_TOKENS):
        return "headset"
    if "usb" in hay:
        return "usb"
    if any(tok in hay for tok in _INTERNAL_TOKENS):
        return "internal"
    return "external"


def _device_priority(device: AudioDevice) -> int:
    kind = classify_audio_device(device)
    base = {"bluetooth": 40, "headset": 30, "usb": 28, "external": 20, "internal": 10}.get(kind, 15)
    return base + (2 if device.is_default else 0)


def _sync_default_device(name: str, kind: str = "source") -> None:
    """Best-effort sync of Pulse/PipeWire default source or sink so other apps match."""
    if os.name == "nt" or not name or name.isdecimal() or not shutil.which("pactl"):
        return
    cmd = ["pactl", "set-default-source" if kind == "source" else "set-default-sink", name]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def get_source_volume_percent(target: str | None = None) -> int | None:
    """Read current input source volume percentage via pactl or wpctl."""
    if os.name == "nt":
        return None
    if target and not target.isdecimal() and shutil.which("pactl"):
        try:
            p = subprocess.run(
                ["pactl", "get-source-volume", target],
                capture_output=True, text=True, timeout=3, check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
            if p.returncode == 0 and p.stdout:
                m = re.search(r"(\d{1,3})%", p.stdout)
                if m:
                    return int(m.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("wpctl"):
        try:
            p = subprocess.run(
                ["wpctl", "get-volume", target or "@DEFAULT_AUDIO_SOURCE@"],
                capture_output=True, text=True, timeout=3, check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
            if p.returncode == 0 and p.stdout:
                m = re.search(r"Volume:\s*(\d+(?:\.\d+)?)", p.stdout)
                if m:
                    return int(round(float(m.group(1)) * 100))
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def lower_source_gain_on_overload(target: str | None = None, *, min_percent: int = 25) -> tuple[bool, int | None]:
    """Automatically step down an overloaded/clipping laptop mic (never below min_percent).

    Prevents Realtek/Intel SOF mics stuck at 100% hardware gain from locking
    Vision Voice on MIC OVERLOADED forever.
    """
    cur = get_source_volume_percent(target)
    if cur is None or cur <= min_percent:
        return False, cur
    if cur > 75:
        nxt = 60
    elif cur > 55:
        nxt = 45
    elif cur > 38:
        nxt = 35
    else:
        nxt = max(min_percent, cur - 10)
    if target and not target.isdecimal() and shutil.which("pactl"):
        try:
            p = subprocess.run(
                ["pactl", "set-source-volume", target, f"{nxt}%"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
            )
            if p.returncode == 0:
                return True, nxt
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("wpctl"):
        try:
            p = subprocess.run(
                ["wpctl", "set-volume", target or "@DEFAULT_AUDIO_SOURCE@", f"{nxt / 100.0:.2f}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
            )
            if p.returncode == 0:
                return True, nxt
        except (OSError, subprocess.SubprocessError):
            pass
    return False, cur


def select_best_microphone(
    preferred: str = "",
    *,
    prefer_headset: bool = False,
    fallback_on_missing: bool = False,
    sync_default: bool = False,
) -> str | None:
    """Select the active physical microphone (never a monitor source).

    - Honors explicit `preferred` device if connected (optionally falls back if unplugged).
    - When `prefer_headset=True`, automatically prefers Bluetooth earbuds/AirBuds,
      then wired/USB headsets, then external mics, then the built-in laptop mic.
    - When `prefer_headset=False` (default), preserves the WirePlumber/Pulse default.
    """
    physical = [d for d in list_audio_devices("source") if not d.is_monitor]
    if not physical:
        return None
    if preferred:
        for d in physical:
            if d.name == preferred or d.description == preferred:
                return d.name
        if not fallback_on_missing:
            # Do not silently substitute another microphone when caller demands strict pinning.
            return None

    chosen: AudioDevice | None = None
    if prefer_headset:
        # Auto-switch only elevates clearly external devices (bluetooth/headset/usb).
        external = [d for d in physical if classify_audio_device(d) in {"bluetooth", "headset", "usb"}]
        if external:
            chosen = max(external, key=_device_priority)
            if sync_default:
                _sync_default_device(chosen.name, "source")
            return chosen.name

    if shutil.which("pactl"):
        try:
            p = subprocess.run(["pactl", "get-default-source"], capture_output=True,
                               text=True, timeout=3, check=False)
            cur = p.stdout.strip()
            if p.returncode == 0 and any(d.name == cur for d in physical):
                return cur
        except (OSError, subprocess.SubprocessError):
            pass
    return next((d.name for d in physical if d.is_default), physical[0].name)


def select_best_speaker(
    preferred: str = "",
    *,
    prefer_headset: bool = False,
    fallback_on_missing: bool = True,
) -> str | None:
    """Select the active playback sink, optionally auto-switching to Bluetooth/wired headphones."""
    sinks = list_audio_devices("sink")
    if not sinks:
        return None
    if preferred:
        for d in sinks:
            if d.name == preferred or d.description == preferred:
                return d.name
        if not fallback_on_missing:
            return None
    if prefer_headset:
        external = [d for d in sinks if classify_audio_device(d) in {"bluetooth", "headset", "usb"}]
        if external:
            return max(external, key=_device_priority).name
    return next((d.name for d in sinks if d.is_default), sinks[0].name)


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

    def read_frame(self, timeout: float = 1.5,
                   cancelled: Callable[[], bool] | None = None) -> bytes | None:
        """Wait for the next frame, or return None on an explicit interruption.

        A stalled recorder may never notify the condition. Wake briefly to
        observe local cancellation without changing the normal frame deadline;
        never call privacy/control checks while holding the producer lock.
        """
        deadline = time.monotonic() + timeout
        while True:
            if cancelled is not None and cancelled():
                return None
            with self.condition:
                if self.frames:
                    return self.frames.popleft()
                if self.closed:
                    raise OSError("Microphone stream closed")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Microphone stopped producing audio")
                self.condition.wait(min(remaining, 0.1) if cancelled is not None else remaining)

    def utterance(self, wait_seconds: float, threshold: float, max_seconds: float = 8.0,
                  cancelled: Callable[[], bool] | None = None,
                  quiet_observer: Callable[[float], None] | None = None,
                  continue_threshold: float | None = None,
                  ambient_observer: Callable[[float], None] | None = None,
                  idle_ready: Callable[[], bool] | None = None) -> bytes:
        """Wait for speech (using speech-band RMS + hysteresis), keep 300ms pre-roll, stop on 600ms pause."""
        before = deque(maxlen=3)
        spoken: list[bytes] = []
        silent_frames = 0
        overloaded_frames = 0
        wait_frames = max(1, round(wait_seconds * 10))
        max_frames = max(1, round(max_seconds * 10))
        release_thresh = continue_threshold if continue_threshold is not None else threshold * 0.85
        # Guard: if a caller explicitly raises threshold above ambient silence, keep release sane.
        release_thresh = max(0.0, min(threshold, release_thresh))
        while not spoken or len(spoken) < max_frames:
            if cancelled is not None and cancelled():
                self.flush()
                return b""
            # The recorder can stall even while this process stays alive.
            # Interrupt the wait itself rather than turning a PTT/privacy
            # change into an audio failure and exponential recovery delay.
            frame = self.read_frame(cancelled=cancelled)
            if frame is None:
                self.flush()
                return b""
            filtered = highpass_speech_pcm16(frame)
            level = pcm16_rms(filtered)
            if ambient_observer is not None:
                ambient_observer(level)
            active_thresh = release_thresh if spoken else threshold
            loud = level >= active_thresh
            raw_level = pcm16_rms(frame)
            overloaded_frames = overloaded_frames + 1 if raw_level >= 0.75 else 0
            if overloaded_frames >= 10:
                return b"".join([*spoken, frame])
            if not spoken:
                if loud:
                    spoken.extend(before)
                    spoken.append(frame)
                    # Still observe low ambient frames even when triggered briefly in noisy rooms
                else:
                    if quiet_observer is not None:
                        quiet_observer(level)
                    before.append(frame)
                    wait_frames -= 1
                    if wait_frames <= 0 or (idle_ready is not None and idle_ready()):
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


def highpass_speech_pcm16(pcm_bytes: bytes, cutoff_hz: float = 180.0, sample_rate: int = 16000) -> bytes:
    """Fast 1st-order high-pass filter removing DC, AC hum, fan rumble, and traffic bass.

    Preserves the human speech formant band (300-3400 Hz) with zero external deps.
    """
    count = len(pcm_bytes) // 2
    if count < 2:
        return pcm_bytes[: count * 2]
    rc = 1.0 / (2.0 * math.pi * max(20.0, cutoff_hz))
    dt = 1.0 / max(1, sample_rate)
    alpha = rc / (rc + dt)
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    out = [0] * count
    prev_x = float(samples[0])
    prev_y = 0.0
    for i in range(1, count):
        x = float(samples[i])
        y = alpha * (prev_y + x - prev_x)
        prev_x = x
        prev_y = y
        if y > 32767.0:
            out[i] = 32767
        elif y < -32768.0:
            out[i] = -32768
        else:
            out[i] = int(y)
    return struct.pack(f"<{count}h", *out)


def _soft_noise_suppress_pcm16(pcm_bytes: bytes, sample_rate: int = 16000, floor_attenuation: float = 0.50) -> bytes:
    """Gentle 20ms soft-knee noise attenuation for noisy halls/markets.

    Leaves silent-room clips untouched and never hard-gates speech to digital zero,
    avoiding choppy artifacts that hurt Whisper and PocketSphinx accuracy.
    """
    count = len(pcm_bytes) // 2
    frame_len = max(1, sample_rate // 50)  # 20 ms
    if count < frame_len * 4:
        return pcm_bytes[: count * 2]
    samples = list(struct.unpack(f"<{count}h", pcm_bytes[: count * 2]))
    energies: list[float] = []
    for start in range(0, count - frame_len + 1, frame_len):
        seg = samples[start : start + frame_len]
        energies.append(math.sqrt(sum(s * s for s in seg) / frame_len) / 32768.0)
    ordered = sorted(energies)
    noise_floor = ordered[max(0, int(len(ordered) * 0.15))]
    # Silent/clean room — do not alter audio dynamics.
    if noise_floor < 0.004:
        return pcm_bytes[: count * 2]
    gate_low = noise_floor * 1.15
    gate_high = noise_floor * 1.85
    span = max(1e-6, gate_high - gate_low)
    prev_gain = 1.0
    for idx, start in enumerate(range(0, count - frame_len + 1, frame_len)):
        rms = energies[idx]
        if rms <= gate_low:
            target_gain = floor_attenuation
        elif rms >= gate_high:
            target_gain = 1.0
        else:
            target_gain = floor_attenuation + (1.0 - floor_attenuation) * ((rms - gate_low) / span)
        # Smooth gain transition across 20ms frame boundaries to prevent clicks.
        step = (target_gain - prev_gain) / frame_len
        for j in range(frame_len):
            g = prev_gain + step * j
            samples[start + j] = int(samples[start + j] * g)
        prev_gain = target_gain
    return struct.pack(f"<{count}h", *samples)


def normalize_pcm16(pcm_bytes: bytes, target_rms: float = 0.08, max_gain: float = 15.0) -> bytes:
    """Boost quiet laptop-mic speech cleanly toward Whisper's sweet spot with peak limiting."""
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
    peak = max(abs(s) for s in samples)
    if peak > 0:
        # Prevent hard clipping on transients/consonants when boosting quiet speech.
        gain = min(gain, 31000.0 / peak)
    if gain <= 1.05:
        return pcm_bytes[: count * 2]
    boosted = [max(-32768, min(32767, int(s * gain))) for s in samples]
    return struct.pack(f"<{count}h", *boosted)


def enhance_speech_pcm16(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Full environment-adaptive speech cleanup for silent rooms, halls, and noisy markets.

    - Silent room (low noise floor): light 60 Hz DC/mains-hum cut + peak-safe AGC
      so quiet male/deep voices keep full warmth.
    - Hall / noisy market: 180 Hz rumble/traffic high-pass -> gentle soft-knee
      noise suppression (0.50 floor) -> peak-safe AGC.
    """
    if len(pcm_bytes) < 64:
        return pcm_bytes
    # Estimate raw ambient floor quickly from 20ms frame energies.
    count = len(pcm_bytes) // 2
    frame_len = max(1, sample_rate // 50)
    raw_floor = 0.0
    if count >= frame_len * 4:
        samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
        energies = sorted(
            math.sqrt(sum(s * s for s in samples[i : i + frame_len]) / frame_len) / 32768.0
            for i in range(0, count - frame_len + 1, frame_len)
        )
        raw_floor = energies[max(0, int(len(energies) * 0.15))]
    cutoff = 60.0 if raw_floor < 0.004 else 180.0
    cleaned = highpass_speech_pcm16(pcm_bytes, cutoff_hz=cutoff, sample_rate=sample_rate)
    if raw_floor >= 0.004:
        cleaned = _soft_noise_suppress_pcm16(cleaned, sample_rate=sample_rate, floor_attenuation=0.50)
    return normalize_pcm16(cleaned)


def prepare_pcm_clip(raw_pcm: bytes, sample_rate: int = 16000, *,
                     preroll_pcm: bytes = b"") -> tuple[Path | None, bytes]:
    """Write a private temporary WAV only after the caller accepts the PCM."""
    if len(raw_pcm) < 64:
        return None, b""
    combined = enhance_speech_pcm16((preroll_pcm + raw_pcm) if preroll_pcm else raw_pcm, sample_rate=sample_rate)
    fd, tmp_name = tempfile.mkstemp(prefix="vision_rec_", suffix=".wav")
    os.close(fd)
    out_path = Path(tmp_name)
    try:
        write_wav_pcm16(out_path, combined, sample_rate=sample_rate, channels=1)
        return out_path, raw_pcm
    except Exception:
        out_path.unlink(missing_ok=True)
        return None, b""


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
    """Record a mono 16kHz PCM16 WAV clip (optional pre-roll + speech enhancement). Returns (wav_path, raw_pcm)."""
    raw_pcm = stream.utterance(seconds, threshold, cancelled=cancelled) if stream else record_raw_pcm(seconds, caps, sample_rate=sample_rate, target=target)
    return prepare_pcm_clip(raw_pcm, sample_rate, preroll_pcm=preroll_pcm)


def record_until_silence(
    *,
    sample_rate: int = 16000,
    silence_threshold: float = 500.0,
    silence_seconds: float = 1.5,
    startup_silence_seconds: float = 5.0,
    max_seconds: float = 30.0,
    chunk_size: int = 1024,
) -> bytes:
    """OpenJarvis-style microphone capture using sounddevice.RawInputStream.

    Records 16 kHz mono int16 PCM directly from the default microphone until
    silence is detected (or startup_silence_seconds elapses with no speech).
    Returns raw PCM16 bytes (raises RuntimeError if sounddevice is unavailable).
    """
    try:
        import sounddevice as sd  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("sounddevice is required for direct voice capture.") from exc

    chunks_per_second = sample_rate / float(chunk_size)
    silence_chunks = max(1, int(silence_seconds * chunks_per_second))
    startup_chunks = max(1, int(startup_silence_seconds * chunks_per_second))
    max_chunks = max(1, int(max_seconds * chunks_per_second))

    frames: list[bytes] = []
    silence_count = 0
    has_speech = False
    with sd.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk_size) as stream:
        for _ in range(max_chunks):
            raw, _ = stream.read(chunk_size)
            data = bytes(raw)
            frames.append(data)
            amp = pcm16_rms(data) * 32768.0
            if amp > silence_threshold:
                has_speech = True
                silence_count = 0
            elif not has_speech and len(frames) >= startup_chunks:
                break
            elif has_speech:
                silence_count += 1
                if silence_count >= silence_chunks:
                    break
    return b"".join(frames)


def is_silent_pcm(pcm_bytes: bytes, threshold: float = 0.004) -> bool:
    return pcm16_rms(pcm_bytes) < threshold
