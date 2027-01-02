"""Tests for the resident, offline keyword gate and low-power audio path."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from vision_voice.audio_io import PCMStream, prepare_pcm_clip
from vision_voice.keyword_spotter import KeywordSpotter, WakeFilter, keyphrases, stage_sealed_models
from vision_voice.prefs import load_voice_prefs
from vision_voice.wake import match_wake_word


def speech_fixture() -> bytes:
    return struct.pack("<1600h", *([200, -200] * 800)) * 5


class BatteryWakeTests(unittest.TestCase):
    def test_both_wake_phrases_and_explicit_short_optout(self):
        self.assertEqual([p for p, _ in keyphrases("hey vision", True, "normal")],
                         ["hey vision", "vision"])
        self.assertEqual([p for p, _ in keyphrases("hey vision", False, "normal")],
                         ["hey vision"])
        self.assertEqual([p for p, _ in keyphrases("hey vision", True, "strict")],
                         ["hey vision"])

    def test_decoder_resident_idle_and_does_not_run_on_silence(self):
        spotter = Mock()
        spotter.possible_wake.return_value = False
        factory = Mock(return_value=spotter)
        gate = WakeFilter(factory=factory)
        for _ in range(10):
            self.assertFalse(gate.should_transcribe(b"", "hey vision", True, "normal", "battery_saver"))
        factory.assert_called_once()
        spotter.possible_wake.assert_not_called()
        self.assertEqual(gate.rejections, 0)

    def test_unrelated_audio_no_whisper_and_no_wav(self):
        spotter = Mock()
        spotter.possible_wake.return_value = False
        factory = Mock(return_value=spotter)
        gate = WakeFilter(factory=factory)
        whisper = Mock()
        with patch("vision_voice.audio_io.tempfile.mkstemp") as wav:
            for _ in range(100):
                raw = speech_fixture()
                if gate.should_transcribe(raw, "hey vision", True, "normal", "battery_saver"):
                    # Same gate as the runtime wake scan: only hits reach WAV/STT.
                    clip, _ = prepare_pcm_clip(raw)
                    whisper(clip)
            wav.assert_not_called()
        whisper.assert_not_called()
        factory.assert_called_once()
        self.assertEqual(gate.rejections, 100)
        self.assertEqual(gate.candidates, 0)

    def test_possible_hit_still_requires_full_wake_prefix(self):
        spotter = Mock()
        spotter.possible_wake.return_value = True
        gate = WakeFilter(factory=Mock(return_value=spotter))
        self.assertTrue(gate.should_transcribe(speech_fixture(), "hey vision", True, "normal", "battery_saver"))
        self.assertEqual(gate.candidates, 1)
        self.assertFalse(match_wake_word("I saw a television")[0])
        self.assertEqual(match_wake_word("Hey Vision open Calculator"), (True, "open Calculator"))

    def test_missing_decoder_falls_back_with_warning_once(self):
        factory = Mock(side_effect=RuntimeError("test failure"))
        gate = WakeFilter(factory=factory)
        for _ in range(4):
            self.assertTrue(gate.should_transcribe(speech_fixture(), "hey vision", True, "normal", "battery_saver"))
        factory.assert_called_once()
        self.assertIn("fallback", gate.engine)
        self.assertTrue(gate.warning)

    def test_compatibility_does_not_load_keyword_model(self):
        factory = Mock()
        gate = WakeFilter(factory=factory)
        self.assertTrue(gate.should_transcribe(speech_fixture(), "hey vision", True, "normal", "compatibility"))
        self.assertFalse(gate.should_transcribe(b"", "hey vision", True, "normal", "compatibility"))
        factory.assert_not_called()
        self.assertFalse(gate.warning)

    def test_reconfigures_on_explicit_preference_change(self):
        spotter = Mock()
        spotter.possible_wake.return_value = False
        factory = Mock(return_value=spotter)
        gate = WakeFilter(factory=factory)
        gate.should_transcribe(b"", "hey vision", True, "normal", "battery_saver")
        gate.should_transcribe(b"", "hey vision", False, "normal", "battery_saver")
        self.assertEqual(factory.call_count, 2)

    def test_default_compatibility_and_invalid_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "prefs.json"
            self.assertEqual(load_voice_prefs(prefs)["wake_mode"], "compatibility")
            prefs.write_text('{"wake_mode": "battery_saver"}')
            self.assertEqual(load_voice_prefs(prefs)["wake_mode"], "battery_saver")
            prefs.write_text('{"wake_mode": "invalid"}')
            self.assertEqual(load_voice_prefs(prefs)["wake_mode"], "compatibility")

    def test_quiet_frames_update_noise_floor_without_reopening_stream(self):
        stream = object.__new__(PCMStream)
        stream.read_frame = Mock(return_value=b"\0" * 3200)
        observer = Mock()
        self.assertEqual(stream.utterance(.3, .0015, quiet_observer=observer), b"")
        self.assertEqual(observer.call_count, 3)
        self.assertEqual(stream.read_frame.call_count, 3)

    def test_kw_file_not_retained_decoder_returns_only_boolean(self):
        decoder = Mock()
        decoder.hyp.return_value = Mock(hypstr="hey vision")
        paths = []
        def factory(**kwargs):
            p = Path(kwargs["kws"])
            paths.append(p)
            self.assertIn("hey vision", p.read_text())
            self.assertIn("vision /", p.read_text())
            return decoder
        spotter = KeywordSpotter("hey vision", True, "normal", decoder_factory=factory)
        self.assertFalse(paths[0].exists())
        self.assertTrue(spotter.possible_wake(speech_fixture()))
        decoder.start_utt.assert_called_once()
        decoder.end_utt.assert_called_once()


def synthetic_pcm(phrase: str, voice: str, directory: Path) -> bytes:
    wav = directory / "phrase.wav"
    subprocess.run(["espeak-ng", "-v", voice, "-s", "145", "-w", str(wav), phrase],
                   check=True, capture_output=True, timeout=10)
    with wave.open(str(wav), "rb") as source:
        assert source.getnchannels() == 1 and source.getsampwidth() == 2
        src_rate = source.getframerate()
        raw = source.readframes(source.getnframes())
    samples = struct.unpack(f"<{len(raw)//2}h", raw)
    output = []
    for i in range(int(len(samples) * 16000 / src_rate)):
        position = i * src_rate / 16000
        left = min(int(position), len(samples) - 1)
        right = min(left + 1, len(samples) - 1)
        output.append(int(samples[left] + (samples[right] - samples[left]) * (position - left)))
    return b"\0" * 9600 + struct.pack(f"<{len(output)}h", *output) + b"\0" * 16000


@unittest.skipUnless(importlib.util.find_spec("pocketsphinx") and (shutil.which("espeak-ng") or shutil.which("ffmpeg") or shutil.which("flite")),
                     "native PocketSphinx and local speech synthesizer required")
class RealKeywordTests(unittest.TestCase):
    def test_sealed_native_decoder_and_two_synthetic_wake_phrases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sealed = root / "sealed"
            stage_sealed_models(sealed)
            long = KeywordSpotter("hey vision", False, "normal", sealed_models=sealed)
            short = KeywordSpotter("hey vision", True, "normal", sealed_models=sealed)
            self.assertFalse(long.possible_wake(b"\0" * 32000))
            self.assertFalse(short.possible_wake(b"\0" * 32000))
            for phrase, detector in (("Hey Vision", long), ("Vision", short)):
                results = []
                if shutil.which("espeak-ng"):
                    results += [detector.possible_wake(synthetic_pcm(phrase, voice, root))
                                for voice in ("en-us", "en-gb", "en-us+m3")]
                if shutil.which("flite"):
                    for voice in ("slt", "kal", "rms"):
                        wav = root / f"{voice}.wav"
                        subprocess.run(["flite", "-voice", voice, "-t", phrase, "-o", str(wav)],
                                       check=True, timeout=15, capture_output=True)
                        with wave.open(str(wav), "rb") as source:
                            if source.getframerate() != 16000 or source.getsampwidth() != 2:
                                continue
                            audio = source.readframes(source.getnframes())
                        results.append(detector.possible_wake(b"\0" * 9600 + audio + b"\0" * 16000))
                if shutil.which("ffmpeg"):
                    for voice in ("slt", "kal", "rms"):
                        try:
                            audio = subprocess.check_output(
                            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                             "-i", f"flite=text={phrase}:voice={voice}", "-ar", "16000",
                             "-ac", "1", "-f", "s16le", "-"], timeout=15, stderr=subprocess.PIPE)
                        except subprocess.CalledProcessError:
                            # Not every FFmpeg distribution includes libflite.
                            continue
                        results.append(detector.possible_wake(b"\0" * 9600 + audio + b"\0" * 16000))
                self.assertTrue(any(results), f"Native keyword spotter missed synthetic {phrase}: {results}")


if __name__ == "__main__":
    unittest.main()
