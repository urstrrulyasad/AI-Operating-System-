"""Vision OS offline voice orchestrator daemon (unified live + installed service).

Implements an explicit 15-state voice machine with:
- Single-instance lock (prevents duplicate competing mic readers)
- Bounded readiness checks for PipeWire, WirePlumber & Vision Core
- Continuous bounded PCM buffer with speech endpoints and pre-roll
- Echo suppression cooldown after TTS playback (prevents self-triggering)
- Adaptive ambient noise floor & per-user mic/speaker selection
- Exponential backoff recovery on audio/daemon failures
- Live redacted diagnostics JSON at $XDG_RUNTIME_DIR/vision-voice-status.json
"""

from __future__ import annotations

import os
import re
import signal
import shutil
import subprocess
import sys
import time
import tomllib
import uuid
from enum import Enum
from pathlib import Path

import httpx

from .audio_io import (
    PCMStream,
    classify_audio_device,
    get_source_state,
    highpass_speech_pcm16,
    list_audio_devices,
    lower_source_gain_on_overload,
    pcm_quality,
    pipewire_socket_available,
    prepare_pcm_clip,
    probe_audio,
    select_best_microphone,
)
from .keyword_spotter import WakeFilter, SEALED_MODELS
from .prefs import load_voice_prefs, redact_log_text, save_voice_prefs, write_voice_status
from .stt_worker import InterruptibleSTT
from .task_commands import parse_interruption, submission_result, finished_task_result, cancel_acknowledged
from .tts import PiperTTS
from .wake import (
    AdaptiveNoiseFloor,
    acquire_instance_lock,
    consume_ptt_trigger,
    match_wake_word,
    strip_whisper_noise,
)

DEFAULT_CONFIG = Path("/usr/share/vision/model.toml")
ECHO_COOLDOWN_SECONDS = 0.65

_SAFE_LOCKED_RE = re.compile(
    r"^(?:what(?:'s|\s+is)?\s+(?:the\s+)?)?(?:time|date|day)(?:\s+is\s+it)?$|"
    r"^(?:check\s+)?(?:battery|ram|cpu|system\s+stats?)(?:\s+level|\s+status|\s+usage)?$|"
    r"^(?:mute|unmute|volume\s+up|volume\s+down)(?:\s+(?:audio|volume|sound))?$",
    re.IGNORECASE,
)


class VoiceState(str, Enum):
    INITIALIZING = "INITIALIZING"
    AUDIO_UNAVAILABLE = "AUDIO_UNAVAILABLE"
    READY = "READY"
    LISTENING_FOR_WAKE_WORD = "LISTENING_FOR_WAKE_WORD"
    WAKE_WORD_DETECTED = "WAKE_WORD_DETECTED"
    LISTENING_FOR_COMMAND = "LISTENING_FOR_COMMAND"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    RECOVERING = "RECOVERING"
    MICROPHONE_MUTED = "MICROPHONE_MUTED"
    DISABLED = "DISABLED"


_STATE_TO_HUD = {
    VoiceState.INITIALIZING: "idle",
    VoiceState.AUDIO_UNAVAILABLE: "audio_unavailable",
    VoiceState.READY: "idle",
    VoiceState.LISTENING_FOR_WAKE_WORD: "wake_listening",
    VoiceState.WAKE_WORD_DETECTED: "listening",
    VoiceState.LISTENING_FOR_COMMAND: "listening",
    VoiceState.TRANSCRIBING: "transcribing",
    VoiceState.THINKING: "thinking",
    VoiceState.AWAITING_APPROVAL: "awaiting_approval",
    VoiceState.EXECUTING: "executing",
    VoiceState.SPEAKING: "speaking",
    VoiceState.INTERRUPTED: "idle",
    VoiceState.RECOVERING: "idle",
    VoiceState.MICROPHONE_MUTED: "muted",
    VoiceState.DISABLED: "disabled",
}


def is_screen_locked() -> bool:
    """Detect whether swaylock is currently locking the Wayland session."""
    if os.name == "nt" or not shutil.which("pgrep"):
        return False
    try:
        return (
            subprocess.run(
                ["pgrep", "-x", "swaylock"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            ).returncode
            == 0
        )
    except Exception:
        return False


def desktop_session_active() -> bool:
    """Only the active local session may listen or dispatch in installed Vision OS."""
    if os.environ.get("VISION_DESKTOP_SESSION") != "1":
        return True
    try:
        from vision_daemon.desktop_executor import session_unlocked
        return session_unlocked()
    except (ImportError, OSError):
        return False


def is_safe_locked_command(command: str) -> bool:
    """Allow only non-sensitive read-only/audio controls while the screen is locked."""
    cleaned = command.strip().rstrip(".!?").strip()
    return bool(cleaned and _SAFE_LOCKED_RE.fullmatch(cleaned))


def _ptt_trigger_paths() -> list[Path]:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return [Path(runtime) / "vision-ptt.trigger"] if runtime else []


def _ptt_pending() -> bool:
    # Observe without consuming. The next loop must validate session, device
    # and privacy again before opening an explicitly triggered capture.
    return any(path.is_file() for path in _ptt_trigger_paths())


def _load_voice_cfg() -> tuple[dict, str]:
    path = Path(os.environ.get("VISION_CONFIG_PATH", str(DEFAULT_CONFIG)))
    if not path.is_file():
        return {
            "enabled": True,
            "wake_word": "hey vision",
            "stt_model": "/usr/share/vision/voice/ggml-tiny.en.bin",
            "tts_voice": "/usr/share/vision/voice/en_GB-alan-medium.onnx",
            "tts_fallback": "espeak-ng",
            "sample_rate": 16000,
        }, "http://127.0.0.1:8765"
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    h = raw.get("hud", {})
    daemon_url = f"http://{h.get('daemon_host', '127.0.0.1')}:{h.get('daemon_port', 8765)}"
    return raw.get("voice", {}), daemon_url


def _log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {redact_log_text(msg)}"
    print(line, flush=True)
    try:
        log_path = Path.home() / ".cache" / "vision-voice.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _rss_mb() -> float:
    try:
        for ln in Path("/proc/self/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("VmRSS:"):
                return round(int(ln.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def _daemon_reachable(daemon_url: str, client: httpx.Client | None = None) -> bool:
    try:
        if client is None:
            with httpx.Client(timeout=2.0, trust_env=False) as temporary:
                response = temporary.get(f"{daemon_url}/api/verify")
        else:
            client.cookies.clear()
            response = client.get(f"{daemon_url}/api/verify", timeout=2.0)
        response.raise_for_status()
        data = response.json()
        return data.get("verified") is True or data.get("enforced") is False
    except Exception:
        return False


def _voice_paused(daemon_url: str, client: httpx.Client | None = None) -> bool:
    """A failed or malformed privacy-control request means no capture."""
    try:
        if client is None:
            with httpx.Client(timeout=1.0, trust_env=False) as temporary:
                response = temporary.get(f"{daemon_url}/api/voice/control")
        else:
            client.cookies.clear()
            response = client.get(f"{daemon_url}/api/voice/control")
        response.raise_for_status()
        return response.json().get("muted") is not False
    except Exception:
        return True


def _playback_stopped(daemon_url: str, client: httpx.Client, playback_id: str) -> bool:
    """A revoked ID, restarted daemon or unverifiable privacy state stops audio."""
    try:
        client.cookies.clear()
        response = client.get(f"{daemon_url}/api/voice/control", timeout=0.25)
        response.raise_for_status()
        control = response.json()
        return control.get("muted") is not False or control.get("playback_id") != playback_id
    except Exception:
        return True


def _post_event(daemon_url: str, hud_state: str, transcript: str | None = None,
                message: str | None = None, audio_available: bool | None = None,
                playback_id: str | None = None, client: httpx.Client | None = None) -> None:
    payload = {"state": hud_state, "transcript": transcript, "message": message,
               "audio_available": audio_available, "playback_id": playback_id}
    try:
        if client is None:
            with httpx.Client(timeout=2.0, trust_env=False) as temporary:
                temporary.post(f"{daemon_url}/api/voice/event", json=payload)
        else:
            client.cookies.clear()
            client.post(f"{daemon_url}/api/voice/event", json=payload, timeout=2.0)
    except Exception:
        pass


def _compute_readiness(state: VoiceState, pw_ok: bool, daemon_ok: bool, stt_ok: bool) -> str:
    if state in {VoiceState.DISABLED, VoiceState.MICROPHONE_MUTED}:
        return "grey"
    if state == VoiceState.AUDIO_UNAVAILABLE or not stt_ok:
        return "red"
    if state in {VoiceState.INITIALIZING, VoiceState.RECOVERING} or not pw_ok or not daemon_ok:
        return "amber"
    return "green"


VOICE_TASK_STATUS_TIMEOUT = 0.1


def _idle_task_probe(client: httpx.Client, url: str):
    """End only a quiet scan early. Never authorize playback from a probe:
    the main loop rechecks privacy, device, PTT and current task status first.
    """
    next_check = time.monotonic() + 0.25

    def ready() -> bool:
        nonlocal next_check
        if time.monotonic() < next_check:
            return False
        try:
            status = client.get(url, timeout=VOICE_TASK_STATUS_TIMEOUT)
        except httpx.HTTPError:
            # Leave retries to the regular loop on an unhealthy connection.
            next_check = float("inf")
            return False
        next_check = time.monotonic() + 0.25
        return status.status_code in (404, 409, 423) or finished_task_result(status) is not None

    return ready


def main() -> int:
    lock_fh = acquire_instance_lock()
    if lock_fh is None:
        print("[vision-voice] Another vision-voice instance is already running for this user; exiting cleanly.")
        return 0

    stop_requested = False

    def _handle_stop(signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True
        _log(f"received signal {signum}; shutting down cleanly")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handle_stop)
        except (ValueError, OSError):
            pass

    cfg, daemon_url = _load_voice_cfg()
    if not cfg.get("enabled", True):
        _log("voice disabled in sealed model.toml")
        return 0

    wake_word = str(cfg.get("wake_word", "hey vision"))
    sample_rate = int(cfg.get("sample_rate", 16000))
    stt = InterruptibleSTT(cfg.get("stt_model", "/usr/share/vision/voice/ggml-tiny.en.bin"))
    tts = PiperTTS(
        cfg.get("tts_voice", "/usr/share/vision/voice/en_GB-alan-medium.onnx"),
        fallback_bin=cfg.get("tts_fallback", "espeak-ng"),
    )
    noise_floor = AdaptiveNoiseFloor(base_threshold=0.0015)
    stream: PCMStream | None = None
    backoff_sec = 2.0
    last_spoken_end = 0.0
    last_privacy_check = -10.0
    privacy_paused = True
    privacy_client = httpx.Client(timeout=1.0, trust_env=False)
    control_suspended = False
    task_client = httpx.Client(timeout=3.0, trust_env=False)
    active_task: str | None = None
    silenced_task: str | None = None
    replace_next = False
    replace_until = 0.0
    wake_filter = WakeFilter(sample_rate, sealed_models=SEALED_MODELS if DEFAULT_CONFIG.exists() else None)
    last_hud_event: tuple | None = None
    last_hud_event_time = 0.0
    last_mic_target: str | None = None
    last_gain_drop_at = 0.0

    diag: dict[str, object] = {
        "state": VoiceState.INITIALIZING.value,
        "readiness": "amber",
        "pipewire_ok": False,
        "daemon_ok": False,
        "whisper_ok": False,
        "stt_engine": getattr(stt, "backend_id", "whisper.cpp"),
        "kokoro_ok": tts.kokoro.available(),
        "piper_ok": bool(tts.piper_bin and tts.voice_model.is_file()),
        "espeak_ok": bool(tts.fallback_bin),
        "tts_engine": tts.active_backend() or "unavailable",
        "selected_mic": "",
        "mic_kind": "default",
        "selected_speaker": "",
        "mic_muted": False,
        "last_rms": 0.0,
        "noise_floor_rms": 0.0,
        "acoustic_env": "silent",
        "last_clipped_percent": 0.0,
        "audio_quality": "Not tested",
        "last_stt_outcome": "Waiting for speech",
        "last_stt_ms": None,
        "wake_mode": "compatibility",
        "wake_engine": "Initializing",
        "keyword_rejections": 0,
        "keyword_candidates": 0,
        "whisper_runs": 0,
        "wake_filter_warning": "",
        "last_wake_at": "",
        "last_transcript": "",
        "last_result": "",
        "last_error": "",
        "pid": os.getpid(),
        "rss_mb": 0.0,
    }

    def set_state(st: VoiceState, *, transcript: str | None = None, message: str | None = None,
                  playback_id: str | None = None) -> None:
        nonlocal last_hud_event, last_hud_event_time
        diag["state"] = st.value
        diag["readiness"] = _compute_readiness(
            st, bool(diag["pipewire_ok"]), bool(diag["daemon_ok"]), bool(diag["whisper_ok"])
        )
        overloaded = diag["audio_quality"] == "Overloaded" and st == VoiceState.LISTENING_FOR_WAKE_WORD
        if overloaded:
            diag["readiness"] = "amber"
            message = "Microphone input is overloaded. Lower input gain or select a different microphone."
        elif st == VoiceState.LISTENING_FOR_WAKE_WORD and diag["wake_filter_warning"]:
            message = str(diag["wake_filter_warning"])
        diag["rss_mb"] = _rss_mb()
        write_voice_status(diag)
        hud_st = "mic_overloaded" if overloaded else _STATE_TO_HUD.get(st, "idle")
        available = (bool(diag["pipewire_ok"]) and bool(diag["whisper_ok"])
                     and bool(diag["daemon_ok"]) and not bool(diag["mic_muted"])
                     and st not in {VoiceState.AUDIO_UNAVAILABLE, VoiceState.INITIALIZING, VoiceState.RECOVERING,
                                    VoiceState.DISABLED, VoiceState.MICROPHONE_MUTED})
        event_key = (hud_st, transcript, message, available, playback_id)
        now = time.monotonic()
        # Keep local diagnostics fresh, but avoid an HTTP event and UI repaint
        # for every quiet wake scan. Periodic heartbeat handles daemon restarts.
        if event_key != last_hud_event or now - last_hud_event_time >= 15:
            _post_event(daemon_url, hud_st, transcript=transcript, message=message, audio_available=available,
                        playback_id=playback_id, client=None if control_suspended else privacy_client)
            last_hud_event, last_hud_event_time = event_key, now

    set_state(VoiceState.INITIALIZING, message="Initializing voice subsystem...")

    def close_stream() -> None:
        nonlocal stream
        if stream is not None:
            stream.close()
            stream = None

    def speak(text: str, message: str | None = None) -> bool:
        nonlocal last_spoken_end
        # Do not record our own TTS into the wake buffer.
        close_stream()
        playback_id = uuid.uuid4().hex
        set_state(VoiceState.SPEAKING, message=message, playback_id=playback_id)
        next_check = 0.0
        # Observe the flag without consuming it. The normal PTT path must
        # recheck permissions and device state before opening the microphone.
        def cancelled() -> bool:
            nonlocal next_check
            if stop_requested or _ptt_pending():
                return True
            now = time.monotonic()
            if now >= next_check:
                next_check = now + 0.1
                if _playback_stopped(daemon_url, privacy_client, playback_id):
                    return True
            return paused()

        try:
            count = tts.speak_interruptibly(text, cancelled)
        except Exception as exc:
            _log(f"Speech playback failed: {type(exc).__name__}")
            count = 0
        last_spoken_end = time.monotonic()
        if count is None:
            set_state(VoiceState.INTERRUPTED)
            return False
        if tts.last_engine:
            diag["tts_engine"] = tts.last_engine
        if not count:
            diag["last_error"] = "Speech playback failed."
        return True

    def paused(force: bool = False) -> bool:
        nonlocal last_privacy_check, privacy_paused
        now = time.monotonic()
        if force or now - last_privacy_check >= 0.5:
            privacy_paused = (_voice_paused(daemon_url, privacy_client) or not desktop_session_active()
                              or not load_voice_prefs().get("enabled", True))
            last_privacy_check = time.monotonic()
        return stop_requested or privacy_paused

    def capture_pcm(seconds: float, target: str | None, threshold: float, *,
                    wake_scan: bool = False) -> bytes:
        nonlocal stream
        if paused() or _ptt_pending():
            close_stream()
            return b""
        if stream is None or stream.closed or stream.target != target:
            close_stream()
            stream = PCMStream(caps, sample_rate, target)

        def cancelled() -> bool:
            # Do not delay PTT until a long idle scan finishes, and never turn
            # its preceding ambient audio into an authorized command.
            return paused() or _ptt_pending()

        diag["noise_floor_rms"] = round(noise_floor.floor, 5)
        diag["acoustic_env"] = noise_floor.environment
        probe = None
        if wake_scan and active_task:
            probe = _idle_task_probe(task_client, f"{daemon_url}/api/voice/tasks/{active_task}")
        raw = stream.utterance(seconds, threshold, cancelled=cancelled, idle_ready=probe,
                               continue_threshold=noise_floor.continue_threshold(threshold) if wake_scan else threshold * 0.85,
                               ambient_observer=noise_floor.update if wake_scan else None)
        if paused() or _ptt_pending():
            close_stream()
            return b""
        return raw

    def capture(seconds: float, target: str | None, threshold: float):
        return prepare_pcm_clip(capture_pcm(seconds, target, threshold), sample_rate)

    def wake_candidate(raw: bytes, prefs: dict) -> bool:
        mode = str(prefs.get("wake_mode", "compatibility"))
        diag["wake_mode"] = mode
        matched = wake_filter.should_transcribe(
            raw, wake_word, bool(prefs.get("allow_short_wake", True)),
            str(prefs.get("wake_sensitivity", "normal")), mode,
        )
        diag["wake_engine"] = wake_filter.engine
        diag["wake_filter_warning"] = wake_filter.warning
        diag["keyword_candidates"] = wake_filter.candidates
        diag["keyword_rejections"] = wake_filter.rejections
        if raw and not matched:
            diag["last_stt_outcome"] = "No wake keyword; Whisper not started"
            diag["last_stt_ms"] = None
        return matched

    def recognize(wav: Path, raw_pcm: bytes, *, hotwords: str | None = "Hey Vision") -> tuple[str, int]:
        """Auto-recover from DC bias & overloaded 100%-gain laptop mics without trapping voice."""
        nonlocal last_gain_drop_at
        raw_quality = pcm_quality(raw_pcm)
        # DC offset alone is already stripped by enhance_speech_pcm16; re-check after high-pass
        # so a harmless hardware DC bias never locks Vision on MIC OVERLOADED forever.
        quality = pcm_quality(highpass_speech_pcm16(raw_pcm)) if raw_quality.overloaded else raw_quality
        diag["last_rms"] = round(quality.rms, 5)
        diag["last_clipped_percent"] = round(quality.clipped_fraction * 100, 1)
        diag["audio_quality"] = "Overloaded" if quality.overloaded else "Signal captured"
        try:
            if quality.overloaded:
                now = time.monotonic()
                if now - last_gain_drop_at >= 3.0:
                    target = None if diag["selected_mic"] in {"", "default"} else str(diag["selected_mic"])
                    changed, new_pct = lower_source_gain_on_overload(target)
                    last_gain_drop_at = now
                    if changed and new_pct is not None:
                        _log(f"mic overloaded — auto-lowered input gain to {new_pct}%")
                        diag["last_error"] = f"Microphone overloaded — lowered input gain to {new_pct}%. Try saying Hey Vision again."
                    else:
                        diag["last_error"] = "Microphone signal overloaded; reduce input gain or change microphone."
                diag["last_stt_outcome"] = "Skipped: overloaded microphone"
                diag["last_stt_ms"] = None
                return "", 0
            diag["last_error"] = ""
            diag["last_stt_outcome"] = "Recognizing speech"
            diag["last_stt_ms"] = None
            set_state(VoiceState.TRANSCRIBING)
            started = time.monotonic()
            diag["whisper_runs"] += 1
            try:
                # A new PTT or privacy pause supersedes this entire recognition
                # turn. Do not publish partial text or reuse abandoned audio.
                transcript = strip_whisper_noise(stt.transcribe(
                    wav, hotwords=hotwords,
                    cancelled=lambda: paused() or _ptt_pending(),
                ))
                diag["stt_engine"] = stt.backend_id
            except Exception:
                diag["last_stt_outcome"] = "Speech recognition failed"
                raise
            elapsed = int((time.monotonic() - started) * 1000)
            diag["last_stt_ms"] = elapsed
            diag["last_stt_outcome"] = "Speech recognized" if transcript else "No recognizable speech"
            return transcript, elapsed
        finally:
            wav.unlink(missing_ok=True)

    try:
        # Warm the local model in parallel with normal voice readiness checks;
        # no audio is passed until a validated capture reaches recognize().
        if stt.available():
            try:
                stt.prewarm()
            except Exception as exc:
                _log(f"Speech recognition prewarm failed: {type(exc).__name__}")
        while not stop_requested:
            if replace_next and time.monotonic() > replace_until:
                replace_next = False
            prefs = load_voice_prefs()
            # TTS uses the configured sink, or lets PipeWire choose its live
            # default. Enumerating playback sinks here neither controls TTS
            # routing nor protects capture, and delays PTT/task-result polling.
            diag["selected_speaker"] = str(prefs.get("selected_speaker", "")).strip() or "default"

            if not prefs.get("enabled", True):
                active_task = None
                replace_next = False
                close_stream()
                if diag["state"] != VoiceState.DISABLED.value:
                    set_state(VoiceState.DISABLED, message="Voice assistant disabled in Settings.")
                if not control_suspended:
                    privacy_client.close()
                    control_suspended = True
                time.sleep(2.0)
                continue

            if not desktop_session_active():
                active_task = None
                replace_next = False
                close_stream()
                if diag["state"] != VoiceState.DISABLED.value:
                    set_state(VoiceState.DISABLED, message="Waiting for an active unlocked desktop session.")
                if not control_suspended:
                    privacy_client.close()
                    control_suspended = True
                time.sleep(1)
                continue

            if control_suspended:
                # The previous desktop/control context ended. A resumed
                # local session starts with a new HTTP connection pool.
                privacy_client = httpx.Client(timeout=1.0, trust_env=False)
                control_suspended = False

            # Refresh PipeWire & Vision Core readiness without blind sleep loops
            caps = probe_audio()
            pw_ok = pipewire_socket_available() or caps.can_record
            daemon_ok = _daemon_reachable(daemon_url, privacy_client)
            diag["pipewire_ok"] = pw_ok
            diag["daemon_ok"] = daemon_ok
            try:
                diag["whisper_ok"] = bool(stt.ready())
            except Exception:
                diag["whisper_ok"] = False
                close_stream()
                diag["last_error"] = "Local recognition model failed to load."
                set_state(VoiceState.RECOVERING, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue
            if daemon_ok and stt.available() and not diag["whisper_ok"]:
                close_stream()
                set_state(VoiceState.INITIALIZING, message="Loading local recognition model...")
                time.sleep(0.1)
                continue
            if not daemon_ok or not diag["whisper_ok"]:
                close_stream()
                diag["last_error"] = "Vision Core unavailable or speech recognition model missing."
                set_state(VoiceState.RECOVERING, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue

            if paused(force=True):
                active_task = None
                replace_next = False
                close_stream()
                if diag["state"] != VoiceState.MICROPHONE_MUTED.value:
                    set_state(VoiceState.MICROPHONE_MUTED, message="Microphone paused by Vision privacy control.")
                time.sleep(0.3)
                continue

            if not caps.can_record:
                close_stream()
                diag["last_error"] = "No physical audio capture device detected."
                if diag["state"] != VoiceState.AUDIO_UNAVAILABLE.value:
                    _log(str(diag["last_error"]))
                    set_state(VoiceState.AUDIO_UNAVAILABLE, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue

            # Discover & auto-switch physical mic (Bluetooth earbuds > wired/USB headset > built-in; never *.monitor)
            auto_switch = bool(prefs.get("auto_switch_mic", True))
            mic_target = select_best_microphone(
                str(prefs.get("selected_mic", "")),
                prefer_headset=auto_switch,
                fallback_on_missing=auto_switch,
                sync_default=auto_switch,
            )
            if mic_target and mic_target != last_mic_target:
                if last_mic_target is not None:
                    _log(f"auto-switched microphone: {last_mic_target} -> {mic_target}")
                    # Fresh device geometry => recalibrate ambient noise floor cleanly.
                    noise_floor = AdaptiveNoiseFloor(base_threshold=0.0015)
                    close_stream()
                last_mic_target = mic_target
                matched_dev = next((d for d in list_audio_devices("source") if d.name == mic_target), None)
                diag["mic_kind"] = classify_audio_device(matched_dev) if matched_dev else "external"
            elif not mic_target:
                diag["mic_kind"] = "none"
            diag["selected_mic"] = mic_target or "default"
            mic_ok, mic_muted, source_status = get_source_state(mic_target) if mic_target else (False, False, "No physical microphone selected.")
            diag["mic_muted"] = mic_muted
            if not mic_ok:
                close_stream()
                diag["last_error"] = source_status
                if diag["state"] != VoiceState.AUDIO_UNAVAILABLE.value:
                    _log(str(diag["last_error"]))
                    set_state(VoiceState.AUDIO_UNAVAILABLE, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue

            # Hardware/software mic mute respected strictly
            if mic_muted:
                active_task = None
                replace_next = False
                close_stream()
                if diag["state"] != VoiceState.MICROPHONE_MUTED.value:
                    _log("microphone muted — pausing wake-word capture")
                    set_state(VoiceState.MICROPHONE_MUTED, message="Microphone is muted.")
                time.sleep(1.5)
                continue

            is_ptt = any(consume_ptt_trigger(p) for p in _ptt_trigger_paths())
            wake_enabled = bool(prefs.get("wake_enabled", True))
            # Polling never waits for inference or tool execution. Leave the
            # physical microphone available for a new wake word or PTT.
            if active_task and not is_ptt:
                try:
                    # The endpoint reports a snapshot, not a wait for inference.
                    # Bound the ordinary read as tightly as the quiet-scan
                    # probe so a stalled response does not block a new PTT.
                    status = task_client.get(f"{daemon_url}/api/voice/tasks/{active_task}",
                                             timeout=VOICE_TASK_STATUS_TIMEOUT)
                    if status.status_code in (404, 423):
                        active_task = None
                        replace_next = False
                        diag["last_error"] = "Voice task is no longer available."
                    elif (data := finished_task_result(status)) is not None:
                        completed_task = active_task
                        active_task = None
                        replace_next = False
                        reply = data["reply"]
                        diag["last_result"] = redact_log_text(reply)[:240]
                        _log(f"voice task outcome={data.get('task_status', 'unknown')}")
                        if (completed_task != silenced_task and data.get("task_status") != "cancelled" and not paused(force=True)
                                and prefs.get("always_speak", True) and tts.available()
                                and not _ptt_pending()):
                            close_stream()
                            # A new PTT during the status read/capture close
                            # takes priority over starting old reply playback.
                            if _ptt_pending() or not speak(reply):
                                continue
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                except httpx.HTTPError:
                    pass  # transient polling failures do not stop wake recognition
            diag["task_pending"] = active_task is not None
            if not is_ptt and not wake_enabled:
                close_stream()
                if diag["state"] != VoiceState.DISABLED.value:
                    set_state(VoiceState.DISABLED, message="Wake-word listening disabled; push-to-talk available.")
                time.sleep(0.3)
                continue

            # Transition cleanly into READY -> LISTENING_FOR_WAKE_WORD
            if diag["state"] in {
                VoiceState.INITIALIZING.value,
                VoiceState.AUDIO_UNAVAILABLE.value,
                VoiceState.MICROPHONE_MUTED.value,
                VoiceState.RECOVERING.value,
                VoiceState.DISABLED.value,
            }:
                backoff_sec = 2.0
                diag["last_error"] = ""
                _log(f"voice online (mic={diag['selected_mic']}, stt={stt.available()}, daemon={daemon_ok})")
                set_state(VoiceState.READY)

            # Echo suppression cooldown right after TTS playback finishes
            if not is_ptt and (time.monotonic() - last_spoken_end) < ECHO_COOLDOWN_SECONDS:
                time.sleep(0.15)
                continue

            try:
                user_sens = float(prefs.get("mic_sensitivity", 0.0015))
                eff_threshold = noise_floor.threshold(user_sens)
                if is_ptt:
                    tts.interrupt()
                    close_stream()
                    set_state(VoiceState.LISTENING_FOR_COMMAND, message="Push-to-talk listening...")
                    wav, raw_pcm = capture(6.0, mic_target, max(0.0005, user_sens * 0.6))
                else:
                    wake_candidate(b"", prefs)  # initialize/reconfigure only, no recognition
                    if diag["state"] != VoiceState.LISTENING_FOR_WAKE_WORD.value:
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    # Keep the microphone stream open. In quiet rooms this scan
                    # sleeps on the PCM condition instead of repeatedly opening it.
                    raw_pcm = capture_pcm(1.0 if active_task else 6.0, mic_target, eff_threshold, wake_scan=True)
                    if raw_pcm:
                        raw_quality = pcm_quality(raw_pcm)
                        # Strip harmless hardware DC offset before declaring overload;
                        # auto-lower stuck 100%-gain laptop mics with a 3s cooldown.
                        quality = pcm_quality(highpass_speech_pcm16(raw_pcm)) if raw_quality.overloaded else raw_quality
                        diag["last_rms"] = round(quality.rms, 5)
                        diag["last_clipped_percent"] = round(quality.clipped_fraction * 100, 1)
                        diag["audio_quality"] = "Overloaded" if quality.overloaded else "Signal captured"
                        if quality.overloaded:
                            now = time.monotonic()
                            if now - last_gain_drop_at >= 3.0:
                                target = None if diag["selected_mic"] in {"", "default"} else str(diag["selected_mic"])
                                changed, new_pct = lower_source_gain_on_overload(target)
                                last_gain_drop_at = now
                                if changed and new_pct is not None:
                                    _log(f"mic overloaded — auto-lowered input gain to {new_pct}%")
                                    diag["last_error"] = f"Microphone overloaded — lowered input gain to {new_pct}%. Try saying Hey Vision again."
                                else:
                                    diag["last_error"] = "Microphone signal overloaded; reduce input gain or change microphone."
                            diag["last_stt_outcome"] = "Skipped: overloaded microphone"
                            diag["last_stt_ms"] = None
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue
                        if paused(force=True):
                            close_stream()
                            continue
                        if not wake_candidate(raw_pcm, prefs):
                            diag["last_error"] = ""
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue
                        if paused(force=True):
                            close_stream()
                            continue
                    wav, raw_pcm = prepare_pcm_clip(raw_pcm, sample_rate)

                if not wav:
                    # A quiet room is normal, not a crashed microphone.
                    diag["last_rms"] = 0.0
                    diag["last_clipped_percent"] = 0.0
                    if diag["audio_quality"] == "Overloaded":
                        diag["audio_quality"] = "Waiting for speech"
                        diag["last_error"] = ""
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

                if _ptt_pending():
                    # A newer PTT trigger supersedes any older turn, including a PTT turn.
                    # Never submit previously captured audio after that trigger.
                    wav.unlink(missing_ok=True)
                    continue
                transcript, stt_ms = recognize(wav, raw_pcm, hotwords=None if is_ptt else "Hey Vision")

                if _ptt_pending():
                    close_stream()
                    continue
                if not transcript:
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue


                if is_ptt:
                    command = transcript
                else:
                    wsens = str(prefs.get("wake_sensitivity", "normal"))
                    allow_short = bool(prefs.get("allow_short_wake", True))
                    matched, command = match_wake_word(
                        transcript,
                        wake_word,
                        strict=(not allow_short) or (wsens == "strict"),
                        sensitivity=wsens,
                    )
                    if not matched:
                        diag["last_stt_outcome"] = "Speech recognized, no wake phrase"
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                        continue
                    # No wake acknowledgement or command submission after mute/device change.
                    current_ok, current_muted, _ = get_source_state(mic_target)
                    current_prefs = load_voice_prefs()
                    current_auto = bool(current_prefs.get("auto_switch_mic", True))
                    if (paused(force=True) or not current_ok or current_muted
                            or not current_prefs.get("wake_enabled", True)
                            or select_best_microphone(
                                str(current_prefs.get("selected_mic", "")),
                                prefer_headset=current_auto,
                                fallback_on_missing=current_auto,
                            ) != mic_target):
                        close_stream()
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                        continue
                    diag["last_stt_outcome"] = "Wake word recognized"
                    diag["last_wake_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    set_state(VoiceState.WAKE_WORD_DETECTED, transcript=transcript, message="Wake word detected.")

                    if not command:
                        set_state(VoiceState.LISTENING_FOR_COMMAND, message="Listening for command...")
                        # First preserve any command spoken immediately after the wake phrase.
                        follow, follow_pcm = capture(0.7, mic_target, max(0.0005, user_sens * 0.6))
                        if _ptt_pending():
                            if follow:
                                follow.unlink(missing_ok=True)
                            close_stream()
                            continue
                        current_prefs = load_voice_prefs()
                        current_ok, current_muted, _ = get_source_state(mic_target)
                        current_auto = bool(current_prefs.get("auto_switch_mic", True))
                        if (not follow and not paused(force=True) and current_ok and not current_muted
                                and current_prefs.get("wake_enabled", True)
                                and select_best_microphone(
                                    str(current_prefs.get("selected_mic", "")),
                                    prefer_headset=current_auto,
                                    fallback_on_missing=current_auto,
                                ) == mic_target):
                            # No immediate command: acknowledge the wake word, then listen.
                            if current_prefs.get("always_speak", True) and tts.available():
                                if not speak("Yes, I am listening.", message="Wake word recognized."):
                                    continue
                                set_state(VoiceState.LISTENING_FOR_COMMAND, message="Listening for command...")
                            follow, follow_pcm = capture(6.0, mic_target, max(0.0005, user_sens * 0.6))
                        if not follow:
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue
                        if _ptt_pending():
                            follow.unlink(missing_ok=True)
                            close_stream()
                            continue
                        command, stt_ms = recognize(follow, follow_pcm, hotwords=None)
                        _log(f"follow-up ({stt_ms}ms)")
                        if not command:
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue

                if _ptt_pending():
                    close_stream()
                    continue
                diag["last_transcript"] = redact_log_text(command)
                # Do not execute audio captured before a mute/device switch.
                current_prefs = load_voice_prefs()
                current_ok, current_muted, _ = get_source_state(mic_target)
                current_auto = bool(current_prefs.get("auto_switch_mic", True))
                if (paused(force=True) or not current_prefs.get("enabled", True) or not current_ok or current_muted
                        or select_best_microphone(
                            str(current_prefs.get("selected_mic", "")),
                            prefer_headset=current_auto,
                            fallback_on_missing=current_auto,
                        ) != mic_target
                        or (not is_ptt and not current_prefs.get("wake_enabled", True))
                        or _ptt_pending()):
                    close_stream()
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue
                if re.fullmatch(r"(?:stop\s+listening|go\s+to\s+sleep)", command.strip().lower().rstrip(".!?")):
                    prefs["wake_enabled"] = False
                    save_voice_prefs(prefs)
                    close_stream()
                    set_state(VoiceState.INTERRUPTED)
                    if prefs.get("always_speak", True) and tts.available():
                        speak("Okay, standing by.")
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD if prefs.get("wake_enabled") else VoiceState.DISABLED)
                    continue

                if not desktop_session_active() or is_screen_locked():
                    close_stream()
                    if tts.available() and prefs.get("always_speak", True):
                        speak("Please unlock the screen and repeat your command.")
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

                if paused(force=True) or _ptt_pending():
                    close_stream()
                    continue

                stop, new_command = parse_interruption(command)
                if stop:
                    # The user has asked to stop the current turn. Suppress its
                    # speech even if the daemon never confirms the stop. Keep
                    # polling an unconfirmed task so its real outcome is visible;
                    # do not assume cancellation or authorize a replacement.
                    silenced_task = active_task
                    tts.interrupt()
                if stop and not new_command:
                    try:
                        response = task_client.post(f"{daemon_url}/api/cancel")
                        if not cancel_acknowledged(response):
                            raise ValueError("Unconfirmed cancellation")
                    except (httpx.HTTPError, ValueError):
                        diag["last_error"] = "Vision could not confirm the stop request."
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD, message=str(diag["last_error"]))
                        continue
                    # Discard the old result immediately; it must not speak over
                    # the replacement command or reset its short replacement window.
                    active_task = None
                    diag["task_pending"] = False
                    replace_next = True
                    replace_until = time.monotonic() + 10.0
                    set_state(VoiceState.INTERRUPTED, message="Stop requested. Ready for a new command.")
                    _log("task interruption requested")
                    continue

                replacement = stop or replace_next
                try:
                    response = task_client.post(
                        f"{daemon_url}/api/voice/tasks",
                        json={"text": new_command, "replace_current": replacement},
                    )
                    task_id, message = submission_result(response)
                except httpx.HTTPError:
                    task_id = None
                    message = "Vision could not confirm the submitted task. Check task activity before retrying."
                if task_id:
                    active_task = task_id
                    silenced_task = None
                    diag["task_pending"] = True
                    replace_next = False
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD, transcript=command,
                              message="Task running. Say Hey Vision, stop current task, to interrupt.")
                    _log(f"task submitted (stt={stt_ms}ms, replacement={stop})")
                else:
                    # An indeterminate acknowledgement may mean the replacement
                    # was accepted. Never poll/speak an abandoned predecessor.
                    if replacement and "could not confirm" in message:
                        active_task = None
                        diag["task_pending"] = False
                        replace_next = False
                    diag["last_error"] = redact_log_text(message)[:240]
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD, message=message)
                    # Avoid speaking server/proxy error content over a new wake command.
                    _log("voice task submission not acknowledged")
                backoff_sec = 2.0

            except KeyboardInterrupt:
                break
            except Exception as exc:
                close_stream()
                diag["last_error"] = redact_log_text(str(exc))[:240]
                _log(f"warning: {exc}")
                set_state(VoiceState.RECOVERING, message="Recovering voice pipeline...")
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
    finally:
        close_stream()
        try:
            stt.close()
        except Exception as exc:
            _log(f"Speech recognition cleanup failed: {type(exc).__name__}")
        tts.interrupt()
        try:
            set_state(VoiceState.DISABLED)
        finally:
            privacy_client.close()
            task_client.close()
        try:
            lock_fh.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
