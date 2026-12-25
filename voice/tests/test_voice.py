from __future__ import annotations

import struct
from pathlib import Path

from vision_voice.audio_io import probe_audio, write_wav_pcm16
from vision_voice.main import is_safe_locked_command
from vision_voice.stt import WhisperSTT
from vision_voice.tts import PiperTTS, clean_for_tts, split_sentences
from vision_voice.wake import consume_ptt_trigger, is_speech, match_wake_word, pcm16_rms, strip_whisper_noise, wav_has_speech

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_vad_silence_vs_speech() -> None:
    silence = struct.pack("<1600h", *([0] * 1600))
    tone = struct.pack("<1600h", *([8000 if i % 2 == 0 else -8000 for i in range(1600)]))
    assert pcm16_rms(silence) == 0.0
    assert is_speech(silence) is False
    assert pcm16_rms(tone) > 0.2
    assert is_speech(tone) is True


def test_wake_word_matching() -> None:
    assert match_wake_word("Hey Vision, check my RAM.") == (True, "check my RAM.")
    assert match_wake_word("Vision open terminal") == (True, "open terminal")
    assert match_wake_word("Hey Vishun") == (True, "")
    assert match_wake_word("Vision") == (True, "")
    assert match_wake_word("[BLANK_AUDIO] Okay, Vision! What is the time?") == (True, "What is the time?")
    assert match_wake_word("Hi Vision, open files") == (True, "open files")
    assert match_wake_word("Just chatting with a friend") == (False, "Just chatting with a friend")
    assert match_wake_word("Vision open terminal", strict=True)[0] is False
    assert strip_whisper_noise("[BLANK_AUDIO] Hey Vision (cough)") == "Hey Vision"


def test_wav_has_speech(tmp_path: Path) -> None:
    silent_wav = write_wav_pcm16(tmp_path / "silent.wav", b"\x00\x00" * 1600)
    assert wav_has_speech(silent_wav) is False
    loud = struct.pack("<1600h", *([6000 if i % 2 == 0 else -6000 for i in range(1600)]))
    loud_wav = write_wav_pcm16(tmp_path / "loud.wav", loud)
    assert wav_has_speech(loud_wav) is True


def test_clean_for_tts() -> None:
    raw = "**RAM** is `38%`. See https://example.com ```bash\nls\n``` Done!"
    cleaned = clean_for_tts(raw)
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "https://" not in cleaned
    assert "Code block omitted" in cleaned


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


def test_lock_screen_safe_command_policy() -> None:
    assert is_safe_locked_command("what time is it") is True
    assert is_safe_locked_command("battery level") is True
    assert is_safe_locked_command("mute audio") is True
    assert is_safe_locked_command("check ram") is True
    assert is_safe_locked_command("open browser") is False
    assert is_safe_locked_command("read ~/secrets.txt") is False
    assert is_safe_locked_command("delete my files") is False
    assert is_safe_locked_command("unlock the screen") is False
