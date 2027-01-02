"""Continuous PCM, wake text preservation and correct microphone addressing."""
import struct
import subprocess
import unittest
from unittest.mock import patch

from vision_voice.audio_io import AudioDevice, PCMStream, get_source_state, select_best_microphone
from vision_voice.wake import match_wake_word


class VoiceStreamTests(unittest.TestCase):
    def test_pulse_name_uses_pactl(self):
        with patch("vision_voice.audio_io.shutil.which", return_value="/usr/bin/tool"), patch("vision_voice.audio_io.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Mute: no\n", "")) as run:
            self.assertEqual(get_source_state("alsa_input.pci-0000_01.analog-stereo")[:2], (True, False))
            self.assertEqual(run.call_args.args[0], ["pactl", "get-source-mute", "alsa_input.pci-0000_01.analog-stereo"])

    def test_numeric_pipewire_node_uses_wpctl_and_respects_mute(self):
        with patch("vision_voice.audio_io.shutil.which", return_value="/usr/bin/tool"), patch("vision_voice.audio_io.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Volume: 0.50 [MUTED]", "")) as run:
            self.assertEqual(get_source_state("57")[:2], (True, True))
            self.assertEqual(run.call_args.args[0], ["wpctl", "get-volume", "57"])

    def test_default_physical_source_and_missing_explicit_source(self):
        devices = [AudioDevice("output.monitor", "Monitor", "source", True), AudioDevice("internal", "Internal", "source"), AudioDevice("usb", "USB", "source")]
        with patch("vision_voice.audio_io.list_audio_devices", return_value=devices), patch("vision_voice.audio_io.shutil.which", return_value="/usr/bin/pactl"), patch("vision_voice.audio_io.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "usb\n", "")):
            self.assertEqual(select_best_microphone(), "usb")
            self.assertEqual(select_best_microphone("Internal"), "internal")
            self.assertIsNone(select_best_microphone("output.monitor"))
            self.assertIsNone(select_best_microphone("unplugged"))

    def test_long_utterance_and_followup_retained(self):
        import math
        silence = b"\0" * 3200
        # Use speech-band (1 kHz) oscillating tones — real DC offset is rejected by the high-pass filter.
        speech = struct.pack("<1600h", *(int(300 * math.sin(2 * math.pi * 1000 * i / 16000)) for i in range(1600)))
        followup = struct.pack("<1600h", *(int(600 * math.sin(2 * math.pi * 1000 * i / 16000)) for i in range(1600)))
        frames = iter([silence]*3 + [speech]*45 + [silence]*6 + [followup]*10 + [silence]*6)
        stream = object.__new__(PCMStream)
        stream.read_frame = lambda **_kwargs: next(frames)
        first = stream.utterance(3, .0015)
        self.assertEqual(len(first), (3+45+6)*3200)
        second = stream.utterance(6, .0015)
        self.assertEqual(second, followup*10 + silence*6)

    def test_silence_not_command(self):
        stream = object.__new__(PCMStream)
        stream.read_frame = lambda **_kwargs: b"\0"*3200
        self.assertEqual(stream.utterance(.3, .0015), b"")

    def test_wake_preserves_command_case_and_punctuation(self):
        self.assertEqual(match_wake_word("Hey Vision, open MyFile.txt!"), (True, "open MyFile.txt!"))
        self.assertEqual(match_wake_word("Hey Vision"), (True, ""))
        self.assertFalse(match_wake_word("Vision open terminal", strict=True)[0])



class PrivateRuntimeTests(unittest.TestCase):
    def test_private_fallback_and_atomic_write(self):
        import os
        import tempfile
        from pathlib import Path
        from vision_voice.prefs import runtime_status_path, write_voice_status
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}), patch("vision_voice.prefs.Path.home", return_value=Path(tmp)):
            target = runtime_status_path()
            self.assertEqual(target.parent, Path(tmp) / ".cache" / "vision-voice")
            write_voice_status({"state": "READY"}, target)
            self.assertTrue(target.is_file())
            if os.name != "nt":
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)

    def test_lock_refuses_symlink(self):
        import os
        import tempfile
        from pathlib import Path
        from vision_voice.wake import acquire_instance_lock
        if not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("O_NOFOLLOW unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target"
            target.write_text("keep")
            link = Path(tmp) / "lock"
            link.symlink_to(target)
            self.assertIsNone(acquire_instance_lock(link))
            self.assertEqual(target.read_text(), "keep")



class VoicePrivacyTests(unittest.TestCase):
    def test_muting_during_utterance_discards_buffer(self):
        from unittest.mock import MagicMock
        stream = object.__new__(PCMStream)
        stream.read_frame = MagicMock(return_value=struct.pack("<1600h", *([400] * 1600)))
        stream.flush = MagicMock()
        flags = iter([False, False, True])
        self.assertEqual(stream.utterance(3, .0015, cancelled=lambda: next(flags)), b"")
        stream.flush.assert_called_once()
        self.assertEqual(stream.read_frame.call_count, 2)

    def test_privacy_control_fails_closed(self):
        from vision_voice.main import _voice_paused
        from unittest.mock import MagicMock
        with patch("vision_voice.main.httpx.Client") as mock_client:
            response = mock_client.return_value.__enter__.return_value.get.return_value
            response.raise_for_status = MagicMock()
            for payload, expected in [({"muted": True}, True), ({"muted": False}, False), ({}, True)]:
                response.json.return_value = payload
                self.assertEqual(_voice_paused("http://127.0.0.1:8765"), expected)
            response.raise_for_status.side_effect = OSError("offline")
            self.assertTrue(_voice_paused("http://127.0.0.1:8765"))
