"""Comprehensive automated voice regression suite (220+ wake/command/negative/security cases).

Covers:
- Positive & phonetic wake-word recognition (continuous & two-stage)
- Negative false-positive rejection (substrings, casual speech, TV chatter)
- 15-state voice machine & readiness indicator mapping
- Monitor-source filtering (prevents loopback mic selection)
- Per-user preference validation, persistence & redaction
- Adaptive noise floor & singleton lock
- Unified systemd user service & installer consistency
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from vision_voice.audio_io import _filter_source_devices, write_wav_pcm16
from vision_voice.main import VoiceState, _compute_readiness, is_safe_locked_command
from vision_voice.prefs import load_voice_prefs, redact_log_text, save_voice_prefs, write_voice_status
from vision_voice.wake import (
    AdaptiveNoiseFloor,
    acquire_instance_lock,
    match_wake_word,
    pcm16_rms,
    strip_whisper_noise,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

COMMANDS = [
    "open chromium",
    "open my files",
    "what is my battery percentage",
    "how much ram is available",
    "take a screenshot",
    "increase the volume",
    "open vision store",
    "why is my laptop slow",
    "stop listening",
    "open terminal",
    "check cpu usage",
    "lower the brightness to 50 percent",
    "mute audio",
    "unmute audio",
    "what time is it",
    "check network status",
    "open calculator",
    "open settings",
    "close the window browser",
    "install vlc",
    "show running processes",
    "check disk space",
    "open sublime text",
    "turn on wifi",
    "turn off bluetooth",
]

PREFIXES = [
    "Hey Vision, ",
    "Hey vision ",
    "Hi Vision, ",
    "Okay Vision, ",
    "Ok vision, ",
    "Hey Vishun, ",
    "Hey Vizion, ",
    "Vision, ",
]

# 25 commands * 8 prefixes = 200 positive continuous cases!
POSITIVE_200 = [f"{p}{c}." for p in PREFIXES for c in COMMANDS]

TWO_STAGE_CASES = [
    "Hey Vision",
    "Hey vision.",
    "Hi Vision!",
    "Okay Vision",
    "Hey Vishun",
    "Hey Vizion",
    "Vision",
    "[BLANK_AUDIO] Hey Vision",
    "(background noise) Hey Vision",
    "um hey vision",
]

NEGATIVE_CASES = [
    "I watched television all evening.",
    "We need better supervision on this project.",
    "Please send the final revision before Friday.",
    "The sales division exceeded its target.",
    "Make a provision for backup power.",
    "I envision a cleaner architecture next quarter.",
    "Did you see the Eurovision contest last night?",
    "Let us check the subdivision map.",
    "Open the browser later maybe.",
    "Good morning everyone, let's start the standup.",
    "Can you pass the water bottle?",
    "My battery is dying during the meeting.",
    "Turn up the volume on the TV.",
    "The weather is really nice outside today.",
    "What did you eat for lunch?",
    "Check the email from the manager.",
    "Restart the laptop after dinner.",
    "We should deploy Docker containers tomorrow.",
    "The Java build passed all unit tests.",
    "Install the driver update later tonight.",
    "Who won the cricket match yesterday?",
    "Look at that beautiful nightvision camera.",
    "No thanks, I am done for today.",
    "Just chatting with my colleague about SQL.",
    "Multiple revisions were submitted.",
    "Equal divisions help simplify the math.",
    "All provisions are packed for the trip.",
    "She has great vision for product design",  # 'vision' mid-sentence without hey/prefix
    "",
    "[BLANK_AUDIO]",
    "(music)",
    "   ",
]


@pytest.mark.parametrize("phrase", POSITIVE_200)
def test_positive_wake_and_command_200(phrase: str) -> None:
    matched, cmd = match_wake_word(phrase, "hey vision")
    assert matched is True, f"Missed wake word in: {phrase!r}"
    assert len(cmd) >= 3, f"Empty/short command extracted from {phrase!r}: {cmd!r}"


@pytest.mark.parametrize("phrase", TWO_STAGE_CASES)
def test_two_stage_wake_word(phrase: str) -> None:
    matched, _cmd = match_wake_word(phrase, "hey vision")
    assert matched is True, f"Missed two-stage wake word in: {phrase!r}"


@pytest.mark.parametrize("phrase", NEGATIVE_CASES)
def test_negative_false_positives_rejected(phrase: str) -> None:
    matched, _ = match_wake_word(phrase, "hey vision")
    assert matched is False, f"False positive wake word on: {phrase!r}"


def test_strict_mode_blocks_standalone_vision() -> None:
    assert match_wake_word("Vision open terminal", "hey vision", strict=True)[0] is False
    assert match_wake_word("Hey Vision open terminal", "hey vision", strict=True) == (True, "open terminal")


def test_state_machine_and_readiness_colors() -> None:
    assert len(VoiceState) == 15
    assert _compute_readiness(VoiceState.LISTENING_FOR_WAKE_WORD, True, True, True) == "green"
    assert _compute_readiness(VoiceState.INITIALIZING, False, True, True) == "amber"
    assert _compute_readiness(VoiceState.RECOVERING, True, False, True) == "amber"
    assert _compute_readiness(VoiceState.AUDIO_UNAVAILABLE, True, True, True) == "red"
    assert _compute_readiness(VoiceState.READY, True, True, False) == "red"
    assert _compute_readiness(VoiceState.MICROPHONE_MUTED, True, True, True) == "grey"
    assert _compute_readiness(VoiceState.DISABLED, True, True, True) == "grey"


def test_monitor_source_filtered_out() -> None:
    raw = [
        ("alsa_output.pci-0000_00_1f.3.analog-stereo.monitor", "Monitor of Built-in Audio Analog Stereo"),
        ("alsa_input.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo"),
        ("usb_mic", "USB Condenser Microphone"),
    ]
    devs = _filter_source_devices(raw)
    physical = [d for d in devs if not d.is_monitor]
    assert len(devs) == 3
    assert len(physical) == 2
    assert all("monitor" not in d.name.lower() for d in physical)


def test_prefs_validation_persistence_and_redaction(tmp_path: Path) -> None:
    p = tmp_path / "voice.json"
    save_voice_prefs({"gender": "female", "mic_sensitivity": 0.999, "wake_sensitivity": "bogus", "selected_mic": "usb_mic"}, p)
    loaded = load_voice_prefs(p)
    assert loaded["gender"] == "female"
    assert loaded["mic_sensitivity"] == 0.05  # clamped!
    assert loaded["wake_sensitivity"] == "normal"  # safe default!
    assert loaded["selected_mic"] == "usb_mic"

    st_path = tmp_path / "status.json"
    write_voice_status({"state": "READY", "readiness": "green"}, st_path)
    data = json.loads(st_path.read_text(encoding="utf-8"))
    assert data["state"] == "READY" and "updated_at" in data

    assert "secret=[REDACTED]" in redact_log_text("error secret=myPass123")
    assert "token=[REDACTED]" in redact_log_text("token:abc.def.ghi")


def test_adaptive_noise_floor_and_preroll_wav(tmp_path: Path) -> None:
    nf = AdaptiveNoiseFloor(base_threshold=0.004)
    for _ in range(8):
        nf.update(0.01)
    assert 0.004 <= nf.threshold(0.004) <= 0.025
    # Verify WAV pre-roll alignment trims odd byte cleanly
    wav = write_wav_pcm16(tmp_path / "odd.wav", b"\x00\x01\x02")
    assert wav.stat().st_size == 46
    assert strip_whisper_noise("[BLANK_AUDIO] Hey Vision") == "Hey Vision"
    assert pcm16_rms(struct.pack("<4h", 0, 0, 0, 0)) == 0.0


def test_singleton_lock(tmp_path: Path) -> None:
    lp = tmp_path / "vv.lock"
    h1 = acquire_instance_lock(lp)
    assert h1 is not None
    h1.close()


def test_unified_systemd_user_service_and_installer_consistency() -> None:
    user_unit = REPO_ROOT / "iso" / "includes.chroot" / "etc" / "systemd" / "user" / "vision-voice.service"
    assert user_unit.is_file()
    txt = user_unit.read_text(encoding="utf-8")
    assert "User=" not in txt  # Must run as active desktop user, never hardcoded!
    assert "pipewire.service" in txt and "wireplumber.service" in txt
    assert "Restart=on-failure" in txt
    assert b"\r\n" not in user_unit.read_bytes()

    post_inst = (REPO_ROOT / "iso" / "includes.chroot" / "usr" / "local" / "lib" / "vision" / "post-install.sh").read_text(encoding="utf-8")
    assert "/etc/systemd/user/default.target.wants/vision-voice.service" in post_inst
    assert "TARGET_USER" in post_inst

    diag = REPO_ROOT / "iso" / "includes.chroot" / "usr" / "local" / "bin" / "vision-voice-diag"
    assert diag.is_file() and b"\r\n" not in diag.read_bytes()


def test_voice_lock_screen_security() -> None:
    assert is_safe_locked_command("what time is it") is True
    assert is_safe_locked_command("install docker") is False
    assert is_safe_locked_command("open chromium") is False
    assert is_safe_locked_command("sudo rm -rf /") is False


def test_desktop_delegate_validation() -> None:
    from unittest.mock import patch
    from vision_voice.main import _execute_desktop_delegate

    # Strictly block shell & privilege-escalation binaries
    assert _execute_desktop_delegate({"kind": "allowlisted_app", "argv": ["bash", "-c", "id"]}) is False
    assert _execute_desktop_delegate({"kind": "allowlisted_app", "argv": ["sudo", "foot"]}) is False
    assert _execute_desktop_delegate({"kind": "discovered_app", "argv": ["pkexec", "sh"]}) is False
    assert _execute_desktop_delegate({"kind": "install_terminal", "argv": ["foot", "-e", "/tmp/evil.sh"]}) is False

    # Allow strictly allowlisted terminal launch via shell=False
    with patch("vision_voice.main.shutil.which", return_value="/usr/bin/foot"), \
         patch("vision_voice.main.subprocess.Popen") as mock_popen:
        assert _execute_desktop_delegate({"kind": "allowlisted_app", "argv": ["foot"]}) is True
        mock_popen.assert_called_once()
        assert mock_popen.call_args.kwargs["shell"] is False


def test_normalize_pcm16_boosts_quiet_speech_only() -> None:
    from vision_voice.audio_io import normalize_pcm16

    # Pure silence remains untouched
    silence = struct.pack("<1600h", *([0] * 1600))
    assert normalize_pcm16(silence) == silence

    # Quiet conversational speech (amp 200 -> rms ~0.0061) boosted smoothly toward ~0.08
    quiet = struct.pack("<1600h", *([200 if i % 2 == 0 else -200 for i in range(1600)]))
    boosted = normalize_pcm16(quiet)
    assert pcm16_rms(boosted) > pcm16_rms(quiet) * 5.0
    assert pcm16_rms(boosted) <= 0.12
