"""Tests for OpenJarvis-style STT discovery, hotwords biasing, and direct wake flow."""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from vision_voice.prefs import DEFAULT_PREFS, load_voice_prefs
from vision_voice.stt import FasterWhisperSTT, WhisperSTT, discover_stt_backend
from vision_voice.tts import split_sentences


def test_default_wake_mode_is_direct_compatibility(tmp_path: Path) -> None:
    assert DEFAULT_PREFS["wake_mode"] == "compatibility"
    assert load_voice_prefs(tmp_path / "missing.json")["wake_mode"] == "compatibility"


def test_whisper_cli_passes_prompt_hotwords(tmp_path: Path) -> None:
    model = tmp_path / "tiny.bin"
    wav = tmp_path / "clip.wav"
    model.write_bytes(b"m")
    wav.write_bytes(b"w")
    stt = WhisperSTT(model, cli_binary="/usr/local/bin/whisper-cli")
    seen: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "Hey Vision, open terminal\n", "")

    with patch("vision_voice.stt.subprocess.run", side_effect=fake_run):
        tx = stt.transcribe(wav, hotwords="Hey Vision")
    assert tx == "Hey Vision, open terminal"
    assert "--prompt" in seen[0]
    assert seen[0][seen[0].index("--prompt") + 1] == "Hey Vision"


def test_discover_stt_backend_falls_back_cleanly(tmp_path: Path) -> None:
    fw = FasterWhisperSTT("tiny.en", download_root=tmp_path)
    with patch.object(FasterWhisperSTT, "_installed", return_value=False):
        assert fw.available() is False
        backend = discover_stt_backend(tmp_path / "model.bin", cli_binary="/usr/local/bin/whisper-cli")
        assert isinstance(backend, WhisperSTT)


def test_tts_merges_short_fragments_like_openjarvis() -> None:
    parts = split_sentences("Done. Opening the terminal window for you now.", min_chunk_chars=20)
    assert len(parts) == 1
    assert parts[0] == "Done. Opening the terminal window for you now."


def test_record_until_silence_stops_after_pause() -> None:
    import math
    import struct
    import sys
    import types
    from vision_voice.audio_io import record_until_silence

    loud = struct.pack("<1024h", *(int(3000 * math.sin(2 * math.pi * 600 * i / 16000)) for i in range(1024)))
    quiet = b"\x00\x00" * 1024
    chunks = iter([quiet] * 2 + [loud] * 4 + [quiet] * 30)

    class _FakeStream:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n): return (next(chunks), False)

    fake_sd = types.SimpleNamespace(RawInputStream=_FakeStream)
    with patch.dict(sys.modules, {"sounddevice": fake_sd}):
        pcm = record_until_silence(silence_seconds=0.3, startup_silence_seconds=2.0, max_seconds=5.0)
    assert len(pcm) > len(loud) * 4
    assert len(pcm) < len(loud) * 20


def test_faster_whisper_bypasses_pyav_with_float32_wav(tmp_path: Path) -> None:
    import types
    import wave

    wav = tmp_path / "sample.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)

    seen: dict[str, object] = {}

    class _FakeModel:
        def transcribe(self, audio, language="en", vad_filter=True, hotwords=None):
            seen["audio"] = audio
            seen["vad_filter"] = vad_filter
            seen["hotwords"] = hotwords
            return [types.SimpleNamespace(text="Hey Vision, open terminal.")], None

    stt = FasterWhisperSTT(tmp_path)
    stt._model = _FakeModel()
    tx = stt.transcribe(wav, hotwords="Hey Vision")
    assert tx == "Hey Vision, open terminal."
    assert seen["vad_filter"] is True
    assert seen["hotwords"] == "Hey Vision"
    # If numpy is installed, input MUST NOT be a string path (bypasses PyAV 19 break).
    try:
        import numpy as np  # noqa: F401
        assert not isinstance(seen["audio"], str)
        assert str(seen["audio"].dtype) == "float32"
    except ImportError:
        pass


def test_faster_whisper_empty_dir_not_available(tmp_path: Path) -> None:
    with patch.object(FasterWhisperSTT, "_installed", return_value=True):
        assert FasterWhisperSTT("tiny.en", download_root=tmp_path).available() is False
        assert FasterWhisperSTT(tmp_path).available() is False
        (tmp_path / "model.bin").write_bytes(b"ok")
        assert FasterWhisperSTT(tmp_path).available() is True


def test_main_and_control_center_voice_regression_guards() -> None:
    import ast

    root = Path(__file__).resolve().parents[2]
    main_src = (root / "voice" / "vision_voice" / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(main_src)
    # Every select_best_microphone() call in main.py must pass prefer_headset= so
    # Bluetooth/headset wake words are never silently dropped during re-validation.
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "select_best_microphone"
    ]
    assert len(calls) >= 4
    for call in calls:
        kw_names = {kw.arg for kw in call.keywords}
        assert "prefer_headset" in kw_names, f"Missing prefer_headset= at line {call.lineno}"
    assert "lower_source_gain_on_overload(target)" in main_src
    assert main_src.count("lower_source_gain_on_overload(target)") >= 2
    assert "hotwords=None if is_ptt else" in main_src

    cc_src = (root / "iso" / "includes.chroot" / "usr" / "local" / "bin" / "vision-control-center").read_text(encoding="utf-8")
    assert '"wake_mode": "compatibility"' in cc_src
    assert '"tts_engine"' in cc_src
    assert "merged = load_voice_prefs()" in cc_src
    assert 'wake_mode_combo.set_active_id("compatibility")' in cc_src

    unit_src = (root / "iso" / "includes.chroot" / "etc" / "systemd" / "user" / "vision-voice.service").read_text(encoding="utf-8")
    assert "MemoryMax=768M" in unit_src
    assert "TasksMax=64" in unit_src
    assert "HF_HUB_OFFLINE=1" in unit_src

