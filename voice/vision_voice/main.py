"""Vision OS offline voice orchestrator daemon (unified live + installed service).

Implements an explicit 15-state voice machine with:
- Single-instance lock (prevents duplicate competing mic readers)
- Bounded readiness checks for PipeWire, WirePlumber & Vision Core
- Ring-buffer pre-roll (1.0 s) so wake words never split across chunk boundaries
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
from enum import Enum
from pathlib import Path

import httpx

from .audio_io import (
    get_source_state,
    pipewire_socket_available,
    probe_audio,
    record_clip,
    select_best_microphone,
)
from .prefs import load_voice_prefs, redact_log_text, write_voice_status
from .stt import WhisperSTT
from .tts import PiperTTS
from .wake import (
    AdaptiveNoiseFloor,
    acquire_instance_lock,
    consume_ptt_trigger,
    match_wake_word,
    pcm16_rms,
    strip_whisper_noise,
)

DEFAULT_CONFIG = Path("/usr/share/vision/model.toml")
PTT_TRIGGER_PATH = Path("/run/vision/ptt.trigger")
PENDING_TASK_TTL_SECONDS = 60.0
PREROLL_SECONDS = 1.0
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
    VoiceState.LISTENING_FOR_WAKE_WORD: "idle",
    VoiceState.WAKE_WORD_DETECTED: "listening",
    VoiceState.LISTENING_FOR_COMMAND: "listening",
    VoiceState.TRANSCRIBING: "thinking",
    VoiceState.THINKING: "thinking",
    VoiceState.AWAITING_APPROVAL: "awaiting_approval",
    VoiceState.EXECUTING: "executing",
    VoiceState.SPEAKING: "speaking",
    VoiceState.INTERRUPTED: "idle",
    VoiceState.RECOVERING: "idle",
    VoiceState.MICROPHONE_MUTED: "idle",
    VoiceState.DISABLED: "idle",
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


def is_safe_locked_command(command: str) -> bool:
    """Allow only non-sensitive read-only/audio controls while the screen is locked."""
    cleaned = command.strip().rstrip(".!?").strip()
    return bool(cleaned and _SAFE_LOCKED_RE.fullmatch(cleaned))


def _ptt_trigger_paths() -> list[Path]:
    paths = [PTT_TRIGGER_PATH]
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt:
        paths.append(Path(xdg_rt) / "vision-ptt.trigger")
    paths.append(Path("/tmp/vision-ptt.trigger"))
    return paths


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


_ALLOWED_DELEGATE_BINS = frozenset(
    {
        "foot", "thunar", "chromium", "subl", "mousepad", "gnome-calculator",
        "htop", "pavucontrol", "vlc", "evince", "ristretto", "gnome-system-monitor",
        "xfce4-appfinder", "gparted", "xarchiver", "wdisplays", "wcm",
        "vision-control-center", "vision-store", "vision-learning-center",
        "nm-connection-editor", "blueman-manager", "orca",
    }
)


def _execute_desktop_delegate(delegate: object) -> bool:
    """Safely launch a daemon-delegated allowlisted GUI app inside the active user's Wayland session."""
    if not isinstance(delegate, dict):
        return False
    kind = str(delegate.get("kind", ""))
    argv = delegate.get("argv")
    if kind not in {"allowlisted_app", "discovered_app", "install_terminal"}:
        return False
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        return False
    exe_name = Path(argv[0]).name.lower()
    # Strictly prohibit shell/privilege-escalation binaries on delegated launches.
    if exe_name in {"sh", "bash", "dash", "zsh", "sudo", "pkexec", "su", "doas", "env", "eval"}:
        return False
    if kind == "allowlisted_app" and exe_name not in _ALLOWED_DELEGATE_BINS:
        return False
    if kind == "install_terminal" and (exe_name != "foot" or "/usr/local/lib/vision/install-app-with-retry.sh" not in argv):
        return False
    resolved = argv[0] if (os.path.isabs(argv[0]) and os.access(argv[0], os.X_OK)) else shutil.which(argv[0])
    if not resolved:
        return False
    launch_argv = [resolved, *argv[1:]]
    # Use systemd-run --user --scope when available so launched apps (foot/chromium/etc.)
    # escape vision-voice's 512M cgroup and survive voice service restarts cleanly.
    if os.name != "nt" and shutil.which("systemd-run"):
        launch_argv = ["systemd-run", "--user", "--scope", "--quiet", "--", *launch_argv]
    try:
        subprocess.Popen(
            launch_argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def _daemon_reachable(daemon_url: str) -> bool:
    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            return client.get(f"{daemon_url}/api/verify").status_code == 200
    except Exception:
        return False


def _post_event(daemon_url: str, hud_state: str, transcript: str | None = None, message: str | None = None) -> None:
    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            client.post(
                f"{daemon_url}/api/voice/event",
                json={"state": hud_state, "transcript": transcript, "message": message},
            )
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
    stt = WhisperSTT(cfg.get("stt_model", "/usr/share/vision/voice/ggml-tiny.en.bin"))
    tts = PiperTTS(
        cfg.get("tts_voice", "/usr/share/vision/voice/en_GB-alan-medium.onnx"),
        fallback_bin=cfg.get("tts_fallback", "espeak-ng"),
    )
    noise_floor = AdaptiveNoiseFloor(base_threshold=0.0015)
    preroll_bytes = int(sample_rate * 2 * PREROLL_SECONDS)
    preroll_pcm = b""
    backoff_sec = 2.0
    last_spoken_end = 0.0

    diag: dict[str, object] = {
        "state": VoiceState.INITIALIZING.value,
        "readiness": "amber",
        "pipewire_ok": False,
        "daemon_ok": False,
        "whisper_ok": stt.available(),
        "piper_ok": bool(tts.piper_bin and tts.voice_model.is_file()),
        "espeak_ok": bool(tts.fallback_bin),
        "selected_mic": "",
        "selected_speaker": "",
        "mic_muted": False,
        "last_rms": 0.0,
        "last_wake_at": "",
        "last_transcript": "",
        "last_result": "",
        "last_error": "",
        "pid": os.getpid(),
        "rss_mb": 0.0,
    }

    def set_state(st: VoiceState, *, transcript: str | None = None, message: str | None = None) -> None:
        diag["state"] = st.value
        diag["readiness"] = _compute_readiness(
            st, bool(diag["pipewire_ok"]), bool(diag["daemon_ok"]), bool(diag["whisper_ok"])
        )
        diag["rss_mb"] = _rss_mb()
        write_voice_status(diag)
        hud_st = _STATE_TO_HUD.get(st, "idle")
        _post_event(daemon_url, hud_st, transcript=transcript, message=message)

    set_state(VoiceState.INITIALIZING, message="Initializing voice subsystem...")

    pending_unlocked_cmd: str | None = None
    pending_unlocked_at = 0.0

    try:
        while not stop_requested:
            prefs = load_voice_prefs()
            diag["selected_speaker"] = str(prefs.get("selected_speaker", "")) or "default"

            if not prefs.get("enabled", True):
                if diag["state"] != VoiceState.DISABLED.value:
                    set_state(VoiceState.DISABLED, message="Voice assistant disabled in Settings.")
                time.sleep(2.0)
                continue

            # Refresh PipeWire & Vision Core readiness without blind sleep loops
            caps = probe_audio()
            pw_ok = pipewire_socket_available() or caps.can_record
            daemon_ok = _daemon_reachable(daemon_url)
            diag["pipewire_ok"] = pw_ok
            diag["daemon_ok"] = daemon_ok

            if not caps.can_record:
                diag["last_error"] = "No physical audio capture device detected."
                if diag["state"] != VoiceState.AUDIO_UNAVAILABLE.value:
                    _log(str(diag["last_error"]))
                    set_state(VoiceState.AUDIO_UNAVAILABLE, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue

            # Discover & validate physical mic (never select a *.monitor loopback source)
            mic_target = select_best_microphone(str(prefs.get("selected_mic", "")))
            diag["selected_mic"] = mic_target or "default"
            mic_ok, mic_muted, _ = get_source_state(mic_target)
            diag["mic_muted"] = mic_muted
            if not mic_ok:
                diag["last_error"] = "Default microphone unavailable."
                if diag["state"] != VoiceState.AUDIO_UNAVAILABLE.value:
                    _log(str(diag["last_error"]))
                    set_state(VoiceState.AUDIO_UNAVAILABLE, message=str(diag["last_error"]))
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
                continue

            # Hardware/software mic mute respected strictly
            if mic_muted:
                preroll_pcm = b""
                if diag["state"] != VoiceState.MICROPHONE_MUTED.value:
                    _log("microphone muted — pausing wake-word capture")
                    set_state(VoiceState.MICROPHONE_MUTED, message="Microphone is muted.")
                time.sleep(1.5)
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

            # Resume queued task ONLY after normal unlock (never voice auto-unlock!)
            if pending_unlocked_cmd is not None:
                if time.monotonic() - pending_unlocked_at > PENDING_TASK_TTL_SECONDS:
                    pending_unlocked_cmd = None
                elif not is_screen_locked():
                    cmd_resume = pending_unlocked_cmd
                    pending_unlocked_cmd = None
                    set_state(VoiceState.THINKING, transcript=cmd_resume)
                    try:
                        with httpx.Client(timeout=90.0, trust_env=False) as client:
                            resp = client.post(f"{daemon_url}/api/ask", json={"text": cmd_resume, "source": "voice"})
                            reply = str(resp.json().get("reply", "")).strip()
                    except Exception as exc:
                        reply = ""
                        diag["last_error"] = str(exc)
                    if reply and prefs.get("always_speak", True) and tts.available():
                        set_state(VoiceState.SPEAKING)
                        tts.speak(reply)
                        last_spoken_end = time.monotonic()
                        preroll_pcm = b""
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

            is_ptt = any(consume_ptt_trigger(p) for p in _ptt_trigger_paths())
            wake_enabled = bool(prefs.get("wake_enabled", True))
            if not is_ptt and not wake_enabled:
                time.sleep(0.3)
                continue

            # Echo suppression cooldown right after TTS playback finishes
            if not is_ptt and (time.monotonic() - last_spoken_end) < ECHO_COOLDOWN_SECONDS:
                time.sleep(0.15)
                continue

            try:
                if is_ptt:
                    tts.interrupt()
                    preroll_pcm = b""
                    set_state(VoiceState.LISTENING_FOR_COMMAND, message="Push-to-talk listening...")
                    wav, raw_pcm = record_clip(6.0, caps, sample_rate=sample_rate, target=mic_target)
                else:
                    if diag["state"] != VoiceState.LISTENING_FOR_WAKE_WORD.value:
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    wav, raw_pcm = record_clip(
                        3.0, caps, sample_rate=sample_rate, target=mic_target, preroll_pcm=preroll_pcm
                    )
                    # Keep trailing 1.0 s of current clip as pre-roll for the next chunk
                    if raw_pcm:
                        preroll_pcm = raw_pcm[-preroll_bytes:]

                if not wav:
                    diag["last_error"] = "Audio capture returned empty stream."
                    set_state(VoiceState.RECOVERING, message="Recovering audio stream...")
                    time.sleep(backoff_sec)
                    backoff_sec = min(15.0, backoff_sec * 1.5)
                    continue

                rms = pcm16_rms(raw_pcm)
                diag["last_rms"] = round(rms, 5)
                user_sens = float(prefs.get("mic_sensitivity", 0.0015))
                eff_threshold = noise_floor.threshold(user_sens)

                try:
                    if not is_ptt and rms < eff_threshold:
                        noise_floor.update(rms)
                        continue
                    set_state(VoiceState.TRANSCRIBING)
                    t0 = time.monotonic()
                    transcript = strip_whisper_noise(stt.transcribe(wav))
                    stt_ms = int((time.monotonic() - t0) * 1000)
                finally:
                    wav.unlink(missing_ok=True)

                if not transcript:
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

                diag["last_transcript"] = transcript
                _log(f"heard ({stt_ms}ms, rms={rms:.4f}, ptt={is_ptt}): {transcript!r}")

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
                        set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                        continue
                    diag["last_wake_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    set_state(VoiceState.WAKE_WORD_DETECTED, transcript=transcript, message="Wake word detected.")
                    preroll_pcm = b""

                    if not command:
                        if tts.available() and prefs.get("always_speak", True):
                            set_state(VoiceState.SPEAKING, message="I'm listening.")
                            tts.speak("I'm listening.")
                            last_spoken_end = time.monotonic()
                        set_state(VoiceState.LISTENING_FOR_COMMAND, message="Listening for command...")
                        follow, follow_pcm = record_clip(6.0, caps, sample_rate=sample_rate, target=mic_target)
                        if not follow:
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue
                        try:
                            follow_rms = pcm16_rms(follow_pcm)
                            diag["last_rms"] = round(follow_rms, 5)
                            if follow_rms < max(0.0008, user_sens * 0.6):
                                _log("follow-up clip was silent; returning to wake-word mode")
                                set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                                continue
                            set_state(VoiceState.TRANSCRIBING)
                            t0 = time.monotonic()
                            command = strip_whisper_noise(stt.transcribe(follow))
                            stt_ms = int((time.monotonic() - t0) * 1000)
                            diag["last_transcript"] = command
                            _log(f"follow-up ({stt_ms}ms, rms={follow_rms:.4f}): {command!r}")
                        finally:
                            follow.unlink(missing_ok=True)
                        if not command:
                            set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                            continue

                # Explicit "stop listening" voice command
                if re.fullmatch(r"(?:stop\s+listening|go\s+to\s+sleep|cancel)", command.strip().lower().rstrip(".!?")):
                    set_state(VoiceState.INTERRUPTED)
                    if prefs.get("always_speak", True) and tts.available():
                        set_state(VoiceState.SPEAKING)
                        tts.speak("Okay, standing by.")
                        last_spoken_end = time.monotonic()
                    preroll_pcm = b""
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

                # Security: NEVER auto-unlock lock screen from unauthenticated voice.
                if is_screen_locked() and not is_safe_locked_command(command):
                    pending_unlocked_cmd = command
                    pending_unlocked_at = time.monotonic()
                    if tts.available() and prefs.get("always_speak", True):
                        set_state(VoiceState.SPEAKING)
                        tts.speak("Please unlock the screen first, and I will continue your task right away.")
                        last_spoken_end = time.monotonic()
                    preroll_pcm = b""
                    set_state(VoiceState.LISTENING_FOR_WAKE_WORD)
                    continue

                set_state(VoiceState.THINKING, transcript=command)
                if prefs.get("speak_progress", True) and tts.available():
                    set_state(VoiceState.SPEAKING, transcript=command)
                    tts.speak("Got it. Working on that now.")
                    last_spoken_end = time.monotonic()
                    set_state(VoiceState.THINKING, transcript=command)

                t1 = time.monotonic()
                with httpx.Client(timeout=90.0, trust_env=False) as client:
                    resp = client.post(f"{daemon_url}/api/ask", json={"text": command, "source": "voice"})
                    data = resp.json()
                reply = str(data.get("reply", "")).strip()
                if data.get("desktop_delegate"):
                    if _execute_desktop_delegate(data["desktop_delegate"]):
                        _log(f"launched delegated GUI app: {data['desktop_delegate'].get('kind')}")
                agent_info = data.get("agent") or {}
                agent_name = str(agent_info.get("name", "")).strip()
                llm_ms = int((time.monotonic() - t1) * 1000)
                diag["last_result"] = reply[:240]
                _log(f"turn: stt={stt_ms}ms llm={llm_ms}ms agent={agent_name!r} cmd={command!r}")

                if prefs.get("always_speak", True) and tts.available():
                    spoken = reply or "Task complete."
                    if agent_name and agent_name != "Vision Core" and prefs.get("speak_progress", True):
                        spoken = f"Handled by {agent_name}. {spoken}"
                    set_state(VoiceState.SPEAKING, transcript=command)
                    t2 = time.monotonic()
                    tts.speak(spoken)
                    last_spoken_end = time.monotonic()
                    _log(f"tts={int((time.monotonic() - t2) * 1000)}ms")

                preroll_pcm = b""
                backoff_sec = 2.0
                set_state(VoiceState.LISTENING_FOR_WAKE_WORD)

            except KeyboardInterrupt:
                break
            except Exception as exc:
                diag["last_error"] = redact_log_text(str(exc))[:240]
                _log(f"warning: {exc}")
                set_state(VoiceState.RECOVERING, message="Recovering voice pipeline...")
                time.sleep(backoff_sec)
                backoff_sec = min(15.0, backoff_sec * 1.5)
    finally:
        set_state(VoiceState.DISABLED)
        try:
            lock_fh.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
