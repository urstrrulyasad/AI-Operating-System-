"""Exercise the real voice loop with synthetic PCM and a local PTT marker.

No real recording, audio playback, model, or network calls.
"""
from types import SimpleNamespace
from unittest.mock import Mock
import math
import struct

import httpx
import pytest

from vision_voice import main as voice
from vision_voice.audio_io import PCMStream


TONE = struct.pack("<1600h", *(int(3000 * math.sin(2 * math.pi * 1000 * i / 16000))
                                for i in range(1600)))
QUIET = bytes(3200)


@pytest.mark.parametrize("preempt_at", ["followup_capture", "wake_recognition", "followup_recognition", "ptt_after_locked", "ptt_repeat_capture", "ptt_repeat_recognition", "ptt_repeat_validation"])
def test_new_ptt_discards_old_wake_turn(tmp_path, monkeypatch, preempt_at):
    trigger = tmp_path / "vision-ptt.trigger"
    monkeypatch.setattr(voice, "_ptt_trigger_paths", lambda: [trigger])
    monkeypatch.setattr(voice, "acquire_instance_lock", Mock())
    stop = []
    monkeypatch.setattr(voice.signal, "signal", lambda _, callback: stop.append(callback))
    monkeypatch.setattr(voice, "_load_voice_cfg", lambda: ({}, "http://localhost:8080"))
    monkeypatch.setattr(voice, "_log", Mock())
    monkeypatch.setattr(voice, "write_voice_status", Mock())
    monkeypatch.setattr(voice, "_post_event", Mock())
    monkeypatch.setattr(voice, "_voice_paused", lambda *_: False)
    if preempt_at == "ptt_after_locked":
        # Simulate a previously locked desktop becoming active. A fresh PTT
        # is accepted only after a new control connection context is created.
        active_checks = iter([False])
        monkeypatch.setattr(voice, "desktop_session_active", lambda: next(active_checks, True))
        monkeypatch.setattr(voice.time, "sleep", Mock())
        trigger.touch()
    else:
        monkeypatch.setattr(voice, "desktop_session_active", lambda: True)
    if preempt_at.startswith("ptt_repeat"):
        trigger.touch()
    monkeypatch.setattr(voice, "is_screen_locked", lambda: False)
    monkeypatch.setattr(voice, "load_voice_prefs", lambda: {"enabled": True, "always_speak": False})
    monkeypatch.setattr(voice, "pipewire_socket_available", lambda: True)
    reachable = Mock(return_value=True)
    monkeypatch.setattr(voice, "_daemon_reachable", reachable)
    monkeypatch.setattr(voice, "probe_audio", Mock(side_effect=[SimpleNamespace(can_record=True)] * 3))
    monkeypatch.setattr(voice, "select_best_microphone", lambda *a, **kw: "mic")
    sink_probe = Mock(return_value=[])
    monkeypatch.setattr("vision_voice.audio_io.list_audio_devices", sink_probe)
    monkeypatch.setattr(voice, "list_audio_devices", lambda _: [])
    revalidated = False
    def source_state(_):
        nonlocal revalidated
        if preempt_at == "ptt_repeat_validation" and len(recognized) == 1 and not revalidated:
            revalidated = True
            trigger.touch()
        return True, False, "OK"
    monkeypatch.setattr(voice, "get_source_state", source_state)
    stt = Mock()
    stt.available.return_value = True
    monkeypatch.setattr(voice, "InterruptibleSTT", lambda _: stt)
    tts = Mock()
    monkeypatch.setattr(voice, "PiperTTS", lambda *a, **kw: tts)
    wake = Mock()
    wake.should_transcribe.return_value = True
    monkeypatch.setattr(voice, "WakeFilter", lambda *a, **kw: wake)
    client = Mock()
    old_control, resumed_control = Mock(), Mock()
    client_factory = Mock(side_effect=[old_control, client, resumed_control])
    monkeypatch.setattr(voice.httpx, "Client", client_factory)
    posts = []

    def post(url, json):
        posts.append((url, json))
        stop[0](15, None)
        return httpx.Response(202, json={"task_id": "1" * 32})

    client.post.side_effect = post
    clips = []
    def clip(raw, _rate):
        if not raw:
            return None, b""
        path = tmp_path / f"clip-{len(clips)}.wav"
        path.write_bytes(raw)
        clips.append(path)
        return path, raw
    monkeypatch.setattr(voice, "prepare_pcm_clip", clip)

    captures = []
    class SyntheticStream:
        def __init__(self, _caps, _rate, target):
            self.target = target
            self.closed = False
            self.flush = Mock()

        def close(self):
            self.closed = True

        def utterance(self, *args, **kwargs):
            index = len(captures)
            captures.append(0)
            frames = iter([TONE] * 4 + [QUIET] * 6)
            def read_frame(**_kwargs):
                captures[index] += 1
                if ((preempt_at == "followup_capture" and index == 1)
                        or (preempt_at == "ptt_repeat_capture" and index == 0)) and captures[index] == 1:
                    trigger.touch()
                return next(frames)
            stream = object.__new__(PCMStream)
            stream.read_frame = read_frame
            stream.flush = self.flush
            return stream.utterance(*args, **kwargs)
    monkeypatch.setattr(voice, "PCMStream", SyntheticStream)

    recognized = []
    def transcribe(_path, hotwords=None, cancelled=None):
        index = len(recognized)
        recognized.append(hotwords)
        if index == 0:
            if preempt_at == "ptt_repeat_capture":
                return "open calculator" if len(captures) == 2 else "open terminal"
            if preempt_at == "ptt_repeat_validation":
                return "open terminal"
            if preempt_at == "ptt_repeat_recognition":
                trigger.touch()
                return "open terminal"
            if preempt_at == "ptt_after_locked":
                return "open calculator"
            if preempt_at == "wake_recognition":
                trigger.touch()
                return "Hey Vision open terminal"
            return "Hey Vision"
        if preempt_at == "followup_recognition" and index == 1:
            trigger.touch()
            return "open terminal"
        return "open calculator"
    stt.transcribe.side_effect = transcribe

    assert voice.main() == 0
    assert [post[1]["text"] for post in posts] == ["open calculator"]
    # The actual PTT/wake loop has no playback-sink probe; the diagnostic
    # reflects the configured/default target and leaves audio routing to TTS.
    sink_probe.assert_not_called()
    assert voice.write_voice_status.call_args.args[0]["selected_speaker"] == "default"
    assert not trigger.exists()
    assert all(not clip.exists() for clip in clips)
    if preempt_at == "ptt_after_locked":
        assert captures == [10]
        assert len(recognized) == 1
        old_control.close.assert_called_once()
        resumed_control.close.assert_called_once()
        reachable.assert_called_once_with("http://localhost:8080", resumed_control)
        assert client_factory.call_count == 3
    elif preempt_at == "ptt_repeat_capture":
        assert captures == [1, 10]
        assert len(recognized) == 1
    elif preempt_at in {"ptt_repeat_recognition", "ptt_repeat_validation"}:
        assert captures == [10, 10]
        assert len(recognized) == 2
    elif preempt_at == "followup_capture":
        assert captures == [10, 1, 10]
        assert len(recognized) == 2
    elif preempt_at == "wake_recognition":
        assert captures == [10, 10]
        assert len(recognized) == 2
    else:
        assert captures == [10, 10, 10]
        assert len(recognized) == 3
