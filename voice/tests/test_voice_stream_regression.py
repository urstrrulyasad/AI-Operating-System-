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
        silence = b"\0" * 3200
        speech = struct.pack("<1600h", *([200] * 1600))
        followup = struct.pack("<1600h", *([400] * 1600))
        frames = iter([silence]*3 + [speech]*45 + [silence]*6 + [followup]*10 + [silence]*6)
        stream = object.__new__(PCMStream)
        stream.read_frame = lambda: next(frames)
        first = stream.utterance(3, .0015)
        self.assertEqual(len(first), (3+45+6)*3200)
        second = stream.utterance(6, .0015)
        self.assertEqual(second, followup*10 + silence*6)

    def test_silence_not_command(self):
        stream = object.__new__(PCMStream)
        stream.read_frame = lambda: b"\0"*3200
        self.assertEqual(stream.utterance(.3, .0015), b"")

    def test_wake_preserves_command_case_and_punctuation(self):
        self.assertEqual(match_wake_word("Hey Vision, open MyFile.txt!"), (True, "open MyFile.txt!"))
        self.assertEqual(match_wake_word("Hey Vision"), (True, ""))
        self.assertFalse(match_wake_word("Vision open terminal", strict=True)[0])
