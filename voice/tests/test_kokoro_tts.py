from __future__ import annotations

from pathlib import Path

from vision_voice.kokoro_tts import (
    DEFAULT_FEMALE_VOICE,
    DEFAULT_MALE_VOICE,
    KokoroTTS,
    discover_kokoro_onnx_files,
    resolve_kokoro_voice,
)
from vision_voice.prefs import load_voice_prefs, save_voice_prefs
from vision_voice.tts import PiperTTS, discover_tts_backend


def test_resolve_kokoro_voice() -> None:
    assert resolve_kokoro_voice("male") == DEFAULT_MALE_VOICE
    assert resolve_kokoro_voice("female") == DEFAULT_FEMALE_VOICE
    assert resolve_kokoro_voice("female", "af_heart") == "af_heart"
    assert resolve_kokoro_voice("male", "unknown_voice") == DEFAULT_MALE_VOICE


def test_discover_kokoro_onnx_prefers_int8(tmp_path: Path) -> None:
    assert discover_kokoro_onnx_files(tmp_path) is None
    (tmp_path / "voices-v1.0.bin").write_bytes(b"v")
    (tmp_path / "kokoro-v1.0.onnx").write_bytes(b"fp32")
    assert discover_kokoro_onnx_files(tmp_path)[0].name == "kokoro-v1.0.onnx"
    (tmp_path / "kokoro-v1.0.fp16.onnx").write_bytes(b"fp16")
    assert discover_kokoro_onnx_files(tmp_path)[0].name == "kokoro-v1.0.fp16.onnx"
    (tmp_path / "kokoro-v1.0.int8.onnx").write_bytes(b"int8")
    assert discover_kokoro_onnx_files(tmp_path)[0].name == "kokoro-v1.0.int8.onnx"


def test_kokoro_missing_runtime_is_graceful(tmp_path: Path) -> None:
    kokoro = KokoroTTS(model_dir=tmp_path, play_cmd="/nonexistent/pw-play")
    assert kokoro.available() is False
    assert kokoro.speak_sentence("Hello") is False
    kokoro.close()


class _FakeKokoro:
    def __init__(self, *, available: bool = True, succeed: bool = True) -> None:
        self._available = available
        self._succeed = succeed
        self.calls: list[tuple[str, str, str, float]] = []
        self.interrupted = False

    def available(self) -> bool:
        return self._available

    def interrupt(self) -> None:
        self.interrupted = True

    def speak_sentence(self, sentence: str, *, gender: str = "male", voice_id: str = "", speed: float = 1.0, speaker_target: str = "", cancel_event=None) -> bool:
        self.calls.append((sentence, gender, voice_id, speed))
        return self._succeed


def test_tts_discovery_prefers_kokoro_and_falls_back(tmp_path: Path, monkeypatch) -> None:
    fake_k = _FakeKokoro(available=True, succeed=True)
    monkeypatch.setattr("vision_voice.tts.load_voice_prefs", lambda: {"gender": "female", "tts_engine": "auto", "tts_voice_id": "bf_emma", "tts_speed": 1.05, "selected_speaker": ""})
    tts = PiperTTS(tmp_path / "missing.onnx", fallback_bin="definitely-missing", play_cmd="/bin/true", kokoro=fake_k)
    assert tts.active_backend() == "kokoro"
    assert tts.available() is True
    assert tts.speak("Hello Vision, I am online. Ready for your command now.") == 2
    assert tts.last_engine == "kokoro"
    assert fake_k.calls[0] == ("Hello Vision, I am online.", "female", "bf_emma", 1.05)

    tts.interrupt()
    assert fake_k.interrupted is True

    # Fail-through to espeak when Kokoro returns False.
    fake_fail = _FakeKokoro(available=True, succeed=False)
    tts_fb = PiperTTS(tmp_path / "missing.onnx", fallback_bin="definitely-missing", play_cmd="/bin/true", kokoro=fake_fail)
    assert tts_fb.speak("Fallback test.") == 0

    # discover_tts_backend works with nonexistent paths.
    eng, active = discover_tts_backend(tmp_path / "none.onnx", fallback_bin="definitely-missing", kokoro_dir=tmp_path)
    assert active == ""
    assert eng.available() is False


def test_voice_prefs_validates_tts_fields(tmp_path: Path) -> None:
    p = tmp_path / "vision-voice.json"
    save_voice_prefs({"tts_engine": "kokoro", "tts_voice_id": "bm_george", "tts_speed": 5.0}, p)
    loaded = load_voice_prefs(p)
    assert loaded["tts_engine"] == "kokoro"
    assert loaded["tts_voice_id"] == "bm_george"
    assert loaded["tts_speed"] == 1.4

    save_voice_prefs({"tts_engine": "bogus", "tts_speed": 0.1}, p)
    loaded2 = load_voice_prefs(p)
    assert loaded2["tts_engine"] == "auto"
    assert loaded2["tts_speed"] == 0.7
