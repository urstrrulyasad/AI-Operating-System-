"""Physical-laptop failure regressions: saturation, real default, wake and HUD."""
import importlib.machinery
import importlib.util
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from vision_voice.audio_io import AudioDevice, PCMStream, pcm_quality, select_best_microphone
from vision_voice.main import VoiceState, _STATE_TO_HUD
from vision_voice.prefs import load_voice_prefs, DEFAULT_PREFS
from vision_voice.stt import WhisperSTT
from vision_voice.wake import match_wake_word

ROOT = Path(__file__).resolve().parents[2]


class LaptopVoiceTests(unittest.TestCase):
    def test_synthetic_saturated_signal(self):
        raw = struct.pack("<1600h", *([31000, -31000] * 800))
        quality = pcm_quality(raw)
        self.assertGreater(quality.rms, .9)
        self.assertTrue(quality.overloaded)

    def test_clipping_and_dc_offset(self):
        clipped = struct.pack("<100h", *([32767, -32768] * 10 + [0] * 80))
        self.assertTrue(pcm_quality(clipped).overloaded)
        offset = struct.pack("<100h", *([13000] * 100))
        self.assertTrue(pcm_quality(offset).overloaded)

    def test_ordinary_speech_and_silence_not_overload(self):
        pcm = struct.pack("<1600h", *(int(2500 * math.sin(i / 10)) for i in range(1600)))
        self.assertFalse(pcm_quality(pcm).overloaded)
        self.assertFalse(pcm_quality(b"\0" * 3200).overloaded)

    def test_continuous_overload_returns_without_full_eight_second_stt_clip(self):
        stream = object.__new__(PCMStream)
        overloaded = struct.pack("<1600h", *([30000, -30000] * 800))
        frames = iter([overloaded] * 10)
        stream.read_frame = lambda **_kwargs: next(frames)
        raw = stream.utterance(3, .0015)
        self.assertEqual(len(raw), 32000)
        self.assertTrue(pcm_quality(raw).overloaded)

    def test_wireplumber_default_not_first_source(self):
        entries = [AudioDevice("51", "Headset", "source"), AudioDevice("56", "Internal", "source", is_default=True)]
        with patch("vision_voice.audio_io.list_audio_devices", return_value=entries), patch("vision_voice.audio_io.shutil.which", return_value=None):
            self.assertEqual(select_best_microphone(), "56")

    def test_default_short_wake_matches_gui_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = load_voice_prefs(Path(tmp) / "absent.json")
        self.assertTrue(DEFAULT_PREFS["allow_short_wake"])
        self.assertTrue(prefs["allow_short_wake"])
        self.assertEqual(match_wake_word("Vision", strict=not prefs["allow_short_wake"]), (True, ""))
        self.assertEqual(match_wake_word("Hey Vision"), (True, ""))
        self.assertFalse(match_wake_word("television")[0])

    def test_explicit_short_wake_disabled_is_respected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            path.write_text(json.dumps({"allow_short_wake": False}))
            self.assertFalse(load_voice_prefs(path)["allow_short_wake"])

    def test_whisper_nonzero_exit_is_not_reported_as_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "model.bin"
            wav = Path(tmp) / "test.wav"
            model.touch()
            wav.touch()
            stt = WhisperSTT(model, cli_binary="/usr/local/bin/whisper-cli")
            with patch("vision_voice.stt.subprocess.run", return_value=subprocess.CompletedProcess([], 2, "", "error")):
                with self.assertRaisesRegex(RuntimeError, "exit 2"):
                    stt.transcribe(wav)

    def test_voice_and_agent_have_distinct_states(self):
        self.assertEqual(_STATE_TO_HUD[VoiceState.TRANSCRIBING], "transcribing")
        self.assertEqual(_STATE_TO_HUD[VoiceState.THINKING], "thinking")
        self.assertEqual(_STATE_TO_HUD[VoiceState.LISTENING_FOR_WAKE_WORD], "wake_listening")

    def test_live_settings_status_flags_stale_snapshot(self):
        app = ROOT / "iso/includes.chroot/usr/local/bin/vision-control-center"
        loader = importlib.machinery.SourceFileLoader("control_center", str(app))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cc = importlib.util.module_from_spec(spec)
        loader.exec_module(cc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vision-voice-status.json"
            path.write_text(json.dumps({"state": "TRANSCRIBING", "readiness": "green", "updated_at": time.time() - 90}))
            with patch.dict("os.environ", {"XDG_RUNTIME_DIR": tmp}):
                result = cc.read_voice_runtime_status()
                self.assertEqual(result["readiness"], "amber")
                self.assertIn("STALE", result["state"])

    def test_offline_image_has_pactl_for_source_selection(self):
        packages = (ROOT / "iso/package-lists/vision.list.chroot").read_text().splitlines()
        self.assertIn("pulseaudio-utils", packages)


if __name__ == "__main__":
    unittest.main()
