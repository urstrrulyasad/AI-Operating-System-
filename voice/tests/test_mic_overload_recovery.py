"""Regression tests for MIC OVERLOADED auto-recovery & harmless DC offset handling."""
from __future__ import annotations

import math
import struct
import subprocess
from unittest.mock import patch

from vision_voice.audio_io import highpass_speech_pcm16, lower_source_gain_on_overload, pcm_quality


def test_dc_offset_with_normal_speech_clears_after_highpass() -> None:
    # Realtek/Intel SOF mic with large DC bias (+13000) carrying normal speech
    raw = struct.pack("<3200h", *(max(-32768, min(32767, 13000 + int(2500 * math.sin(2 * math.pi * 600 * i / 16000)))) for i in range(3200)))
    assert pcm_quality(raw).overloaded is True
    cleaned = highpass_speech_pcm16(raw)
    assert pcm_quality(cleaned).overloaded is False


def test_lower_source_gain_steps_down_without_muting_mic() -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "pactl" and cmd[1] == "get-source-volume":
            return subprocess.CompletedProcess(cmd, 0, "Volume: front-left: 65536 / 100% / 0.00 dB", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with (
        patch("vision_voice.audio_io.os.name", "posix"),
        patch("vision_voice.audio_io.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n == "pactl" else None),
        patch("vision_voice.audio_io.subprocess.run", side_effect=fake_run),
    ):
        changed, new_pct = lower_source_gain_on_overload("alsa_input.pci-0000.analog-stereo")
        assert changed is True
        assert new_pct == 60
        assert calls[1] == ["pactl", "set-source-volume", "alsa_input.pci-0000.analog-stereo", "60%"]

    # Already at floor -> never drops below 25%
    with (
        patch("vision_voice.audio_io.os.name", "posix"),
        patch("vision_voice.audio_io.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n == "pactl" else None),
        patch("vision_voice.audio_io.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Volume: 25%", "")),
    ):
        changed2, new_pct2 = lower_source_gain_on_overload("alsa_input.pci-0000.analog-stereo")
        assert changed2 is False and new_pct2 == 25
