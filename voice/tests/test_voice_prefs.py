"""Tests for male/female voice preferences and Piper/espeak selection."""

from __future__ import annotations

import json
from pathlib import Path

from vision_voice.tts import load_voice_prefs, resolve_voice_model_for_gender


def test_voice_prefs_default_and_override(tmp_path: Path):
    p = tmp_path / "vision-voice.json"
    d = load_voice_prefs(p)
    assert d["gender"] == "male"
    assert d["always_speak"] is True
    assert d["speak_progress"] is True

    p.write_text(json.dumps({"gender": "female", "always_speak": False, "speak_progress": True}), encoding="utf-8")
    d2 = load_voice_prefs(p)
    assert d2["gender"] == "female"
    assert d2["always_speak"] is False
    assert d2["speak_progress"] is True


def test_resolve_voice_model_for_gender(tmp_path: Path):
    male_onnx = tmp_path / "en_GB-alan-medium.onnx"
    male_onnx.write_bytes(b"fake")
    assert resolve_voice_model_for_gender(male_onnx, "male") == male_onnx
    # No female ONNX present -> returns None so TTS falls back cleanly to espeak-ng female voice
    assert resolve_voice_model_for_gender(male_onnx, "female") is None

    female_onnx = tmp_path / "en_US-amy-medium.onnx"
    female_onnx.write_bytes(b"fake")
    assert resolve_voice_model_for_gender(male_onnx, "female") == female_onnx


def test_tts_passes_raw_flag_to_pw_play_and_falls_back(tmp_path: Path):
    from unittest.mock import MagicMock, patch
    from vision_voice.tts import PiperTTS

    model = tmp_path / "en_GB-alan-medium.onnx"
    model.write_bytes(b"fake")
    tts = PiperTTS(model, piper_bin="/usr/bin/piper", play_cmd="/usr/bin/pw-play", fallback_bin="espeak-ng")
    calls: list[list[str]] = []

    def fake_popen(args, *a, **kw):
        calls.append(list(args))
        proc = MagicMock()
        proc.returncode = 1 if "pw-play" in args[0] else 0
        proc.poll.return_value = 0
        proc.wait.return_value = proc.returncode
        return proc

    with patch("vision_voice.tts.load_voice_prefs", return_value={"gender": "male"}), \
         patch("vision_voice.tts.subprocess.Popen", side_effect=fake_popen):
        tts.fallback_bin = "/usr/bin/espeak-ng"
        ok = tts._speak_sentence("Hello Vision")

    assert ok is True
    assert any("--raw" in c and c[0].endswith("pw-play") for c in calls)
    assert any(c[0].endswith("espeak-ng") for c in calls)
