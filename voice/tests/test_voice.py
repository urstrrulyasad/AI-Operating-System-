from __future__ import annotations

import struct
from pathlib import Path

from vision_voice.audio_io import probe_audio, write_wav_pcm16
from vision_voice.stt import WhisperSTT
from vision_voice.tts import PiperTTS, split_sentences
from vision_voice.wake import consume_ptt_trigger, is_speech, match_wake_word, pcm16_rms

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_vad_silence_vs_speech() -> None:
    silence = struct.pack("<1600h", *([0] * 1600))
    tone = struct.pack("<1600h", *([8000 if i % 2 == 0 else -8000 for i in range(1600)]))
    assert pcm16_rms(silence) == 0.0
    assert is_speech(silence) is False
    assert pcm16_rms(tone) > 0.2
    assert is_speech(tone) is True


def test_wake_word_matching() -> None:
    assert match_wake_word("Hey Vision, check my RAM.") == (True, "check my ram")
    assert match_wake_word("Vision open terminal") == (True, "open terminal")
    assert match_wake_word("Hey Vishun") == (True, "")
    assert match_wake_word("Just chatting with a friend") == (False, "Just chatting with a friend")


def test_ptt_trigger_consume(tmp_path: Path) -> None:
    trig = tmp_path / "ptt.trigger"
    assert consume_ptt_trigger(trig) is False
    trig.write_text("1", encoding="utf-8")
    assert consume_ptt_trigger(trig) is True
    assert consume_ptt_trigger(trig) is False


def test_sentence_splitting_and_barge_in() -> None:
    parts = split_sentences("RAM is at 38%. Terminal is open! Ready for your next command?")
    assert len(parts) == 3
    tts = PiperTTS("/nonexistent/voice.onnx", fallback_bin="definitely-missing-bin", play_cmd="/nonexistent/play")
    assert tts.available() is False
    tts.interrupt()  # Safe no-op when idle


def test_wav_write_and_headless_probe(tmp_path: Path) -> None:
    wav = write_wav_pcm16(tmp_path / "test.wav", b"\x00\x00" * 1600)
    assert wav.is_file() and wav.stat().st_size == 44 + 3200
    caps = probe_audio()
    # Must never throw on headless Windows/VM hosts.
    assert isinstance(caps.can_record, bool) and isinstance(caps.can_play, bool)
    stt = WhisperSTT(tmp_path / "missing.bin")
    assert stt.transcribe(wav) == ""


def test_voice_fetch_script_lf() -> None:
    script = REPO_ROOT / "voice" / "scripts" / "fetch_voice_models.sh"
    data = script.read_bytes()
    assert b"\r\n" not in data
    assert data.startswith(b"#!/usr/bin/env bash")
