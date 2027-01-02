"""Exercise speech interruption without audio devices, models or subprocesses."""

import threading
from unittest.mock import MagicMock

import pytest

from vision_voice.tts import PiperTTS


def test_interrupt_during_inference_discards_late_audio_and_allows_next_turn(tmp_path, monkeypatch):
    tts = PiperTTS(tmp_path / "missing", play_cmd="pw-play")
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow_model(sentence, **kwargs):
        calls.append(sentence)
        started.set()
        assert release.wait(3)
        return b"pcm", 22050

    monkeypatch.setattr("vision_voice.tts.load_voice_prefs", lambda: {})
    monkeypatch.setattr(tts.kokoro, "available", lambda: True)
    monkeypatch.setattr(tts.kokoro, "synthesize_pcm16", slow_model)
    proc = MagicMock(returncode=0)
    spawn = MagicMock(return_value=proc)
    monkeypatch.setattr("subprocess.Popen", spawn)
    tts.fallback_bin = "espeak-ng"
    try:
        assert tts.speak_interruptibly("First sentence takes a while. Discard me.", started.is_set) is None
        assert tts._playback.is_alive()  # control returned before inference did
        assert tts.speak_interruptibly("Also cancelled.", lambda: True) is None
    finally:
        release.set()
    assert tts.speak_interruptibly("New turn.", lambda: False) == 1
    assert calls == ["First sentence takes a while.", "New turn."]
    spawn.assert_called_once()
    proc.stdin.write.assert_called_once_with(b"pcm")


@pytest.mark.parametrize("backend", ["piper", "espeak", "kokoro"])
def test_stop_terminates_playback_and_synthesis_without_fallback(tmp_path, monkeypatch, backend):
    model = tmp_path / "voice.onnx"
    model.touch()
    tts = PiperTTS(model, play_cmd="pw-play", piper_bin="piper")
    tts.fallback_bin = "espeak-ng"
    monkeypatch.setattr("vision_voice.tts.load_voice_prefs", lambda: {"tts_engine": backend})
    monkeypatch.setattr(tts.kokoro, "available", lambda: True)
    monkeypatch.setattr(tts.kokoro, "synthesize_pcm16", lambda *a, **kw: (b"pcm", 24000))
    playing = threading.Event()
    processes = {}

    def spawn(args, **kwargs):
        killed = threading.Event()
        proc = MagicMock(returncode=-9)
        proc.poll.side_effect = lambda: -9 if killed.is_set() else None
        proc.kill.side_effect = killed.set

        def wait(timeout):
            playing.set()
            assert killed.wait(2)
            return -9

        proc.wait.side_effect = wait
        processes[args[0]] = proc
        return proc

    monkeypatch.setattr("subprocess.Popen", spawn)
    assert tts.speak_interruptibly("This is the first sentence. Skip the rest.", playing.is_set) is None
    tts._playback.join(1)
    assert not tts._playback.is_alive()
    assert list(processes) == {"piper": ["piper", "pw-play"], "espeak": ["espeak-ng"],
                               "kokoro": ["pw-play"]}[backend]
    for proc in processes.values():
        proc.kill.assert_called_once()
        assert proc.wait.called


def test_already_paused_never_starts_worker(tmp_path):
    tts = PiperTTS(tmp_path / "missing")
    assert tts.speak_interruptibly("No audio.", lambda: True) is None
    assert tts._playback is None
