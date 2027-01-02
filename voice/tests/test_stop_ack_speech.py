"""Synthetic PTT/HTTP loop: an unconfirmed Stop still means don't speak old work."""
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from test_ptt_preemption import TONE, QUIET
from vision_voice import main as voice
from vision_voice.audio_io import PCMStream


@pytest.mark.parametrize("failure", ["timeout", "negative", "malformed", "confirmed"])
def test_stop_silences_old_reply_without_cancelling_new_voice_work(tmp_path, monkeypatch, failure):
    trigger = tmp_path / "vision-ptt.trigger"
    trigger.touch()
    stop = []
    monkeypatch.setattr(voice, "_ptt_trigger_paths", lambda: [trigger])
    monkeypatch.setattr(voice, "acquire_instance_lock", Mock())
    monkeypatch.setattr(voice.signal, "signal", lambda _, callback: stop.append(callback))
    monkeypatch.setattr(voice, "_load_voice_cfg", lambda: ({}, "http://localhost:8080"))
    monkeypatch.setattr(voice, "_log", Mock())
    monkeypatch.setattr(voice, "write_voice_status", Mock())
    monkeypatch.setattr(voice, "_post_event", Mock())
    monkeypatch.setattr(voice, "_voice_paused", lambda *_: False)
    monkeypatch.setattr(voice, "desktop_session_active", lambda: True)
    monkeypatch.setattr(voice, "is_screen_locked", lambda: False)
    monkeypatch.setattr(voice, "load_voice_prefs", lambda: {"enabled": True, "always_speak": True})
    monkeypatch.setattr(voice, "pipewire_socket_available", lambda: True)
    monkeypatch.setattr(voice, "_daemon_reachable", lambda *_: True)
    monkeypatch.setattr(voice, "probe_audio", lambda: SimpleNamespace(can_record=True))
    monkeypatch.setattr(voice, "select_best_microphone", lambda *a, **kw: "mic")
    monkeypatch.setattr(voice, "list_audio_devices", lambda _: [])
    monkeypatch.setattr(voice, "get_source_state", lambda _: (True, False, "OK"))
    monkeypatch.setattr(voice.time, "sleep", Mock())
    monkeypatch.setattr(voice, "ECHO_COOLDOWN_SECONDS", 0)

    stt = Mock()
    stt.transcribe.side_effect = ["open terminal", "stop current task",
                                  "open calculator" if failure == "confirmed" else "Hey Vision open calculator"]
    monkeypatch.setattr(voice, "InterruptibleSTT", lambda _: stt)
    tts = Mock()
    monkeypatch.setattr(voice, "PiperTTS", lambda *a, **kw: tts)
    wake = Mock()
    wake.should_transcribe.return_value = True
    monkeypatch.setattr(voice, "WakeFilter", lambda *a, **kw: wake)
    client = Mock()
    monkeypatch.setattr(voice.httpx, "Client", Mock(side_effect=[Mock(), client]))

    old, new = "1" * 32, "2" * 32
    posts, polls, spoken = [], [], []
    def post(url, json=None):
        posts.append((url, json))
        if len(posts) == 1:
            trigger.touch()
            return httpx.Response(202, json={"task_id": old})
        if len(posts) == 2:
            if failure == "confirmed":
                trigger.touch()
                return httpx.Response(200, json={"ok": True})
            if failure == "timeout":
                raise httpx.ReadTimeout("synthetic timeout")
            if failure == "negative":
                return httpx.Response(200, json={"ok": False})
            return httpx.Response(200, text="bad receipt")
        if len(posts) == 3:
            return httpx.Response(202, json={"task_id": new})
        raise AssertionError("unexpected submission")
    client.post.side_effect = post

    def get(url, **kwargs):
        task = url.rsplit("/", 1)[-1]
        polls.append(task)
        if task == old:
            return httpx.Response(200, json={"state": "finished", "result": {
                "ok": True, "task_status": "completed", "reply": "Old reply."
            }})
        assert task == new
        return httpx.Response(200, json={"state": "finished", "result": {
            "ok": True, "task_status": "completed", "reply": "New reply."
        }})
    client.get.side_effect = get

    def speak(text, cancelled):
        spoken.append(text)
        if text == "New reply.":
            stop[0](15, None)
        return 1
    tts.speak_interruptibly.side_effect = speak
    clips = []
    def clip(raw, _rate):
        if not raw:
            return None, b""
        path = tmp_path / f"clip-{len(clips)}.wav"
        path.write_bytes(raw)
        clips.append(path)
        return path, raw
    monkeypatch.setattr(voice, "prepare_pcm_clip", clip)

    class SyntheticStream:
        def __init__(self, _caps, _rate, target):
            self.target = target
            self.closed = False
        def close(self):
            self.closed = True
        def utterance(self, *args, **kwargs):
            frames = iter([TONE] * 4 + [QUIET] * 6)
            stream = object.__new__(PCMStream)
            stream.read_frame = lambda **_kwargs: next(frames)
            stream.flush = Mock()
            return stream.utterance(*args, **kwargs)
    monkeypatch.setattr(voice, "PCMStream", SyntheticStream)

    assert voice.main() == 0
    assert [p[0].rsplit("/", 1)[-1] for p in posts] == ["tasks", "cancel", "tasks"]
    assert posts[-1][1] == {"text": "open calculator", "replace_current": failure == "confirmed"}
    assert polls == ([new] if failure == "confirmed" else [old, new])
    assert spoken == ["New reply."]
    assert all(not path.exists() for path in clips)
    expected = "Stop requested" if failure == "confirmed" else "could not confirm the stop request"
    assert any(expected in str(call.kwargs.get("message", ""))
               for call in voice._post_event.call_args_list)
