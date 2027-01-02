"""Deterministic synthetic voice-loop measurement, not hardware benchmarking."""
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from test_ptt_preemption import TONE, QUIET
from vision_voice import main as voice
from vision_voice.audio_io import PCMStream


@pytest.mark.parametrize("answer_delay, stall, variant", [
    (.05, False, "normal"), (.45, False, "normal"), (2.30, False, "normal"), (5.05, False, "normal"),
    (.45, True, "normal"), (None, True, "normal"),
    (.05, False, "malformed_status"), (.05, False, "nested_reply"),
    (.05, False, "contradictory_ok"), (0., False, "ptt_at_completion"),
    (None, False, "ptt_during_pcm_stall"),
])
def test_voice_pickup_latency_quiet_room(tmp_path, monkeypatch, answer_delay, stall, variant):
    trigger = tmp_path / "vision-ptt.trigger"
    trigger.touch()
    stop = []
    virtual = [10.0]
    monkeypatch.setattr(voice.time, "monotonic", lambda: virtual[0])
    monkeypatch.setattr(voice.time, "sleep", lambda seconds: virtual.__setitem__(0, virtual[0] + seconds))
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

    stt = Mock()
    stt.transcribe.side_effect = (["open calculator", "stop current task and open calculator"]
                                  if answer_delay is None else
                                  ["open calculator", "open calculator"] if variant == "ptt_at_completion"
                                  else ["open calculator"])
    monkeypatch.setattr(voice, "InterruptibleSTT", lambda _: stt)
    tts = Mock()
    monkeypatch.setattr(voice, "PiperTTS", lambda *a, **kw: tts)
    wake = Mock()
    wake.should_transcribe.return_value = True
    monkeypatch.setattr(voice, "WakeFilter", lambda *a, **kw: wake)
    client = Mock()
    monkeypatch.setattr(voice.httpx, "Client", Mock(side_effect=[Mock(), client]))
    submitted, polls, spoken = [], [], []

    def post(url, json=None):
        assert url.endswith("/api/voice/tasks")
        assert json == {"text": "open calculator", "replace_current": bool(submitted) and answer_delay is None}
        submitted.append(virtual[0])
        return httpx.Response(202, json={"task_id": str(len(submitted)) * 32})
    client.post.side_effect = post

    def get(url, **kwargs):
        assert url.endswith("/api/voice/tasks/" + str(len(submitted)) * 32)
        elapsed = virtual[0] - submitted[0]
        polls.append((elapsed, kwargs.get("timeout")))
        if stall and len(polls) == 1:
            # Model a local daemon stuck during the first regular GET;
            # a PTT press arrives while that request is outstanding.
            if answer_delay is None:
                trigger.touch()
            virtual[0] += kwargs.get("timeout", 3.0)
            raise httpx.ReadTimeout("synthetic stalled GET")
        if (variant == "ptt_during_pcm_stall" and len(submitted) == 1) or (answer_delay is not None and elapsed + 1e-7 < answer_delay):
            return httpx.Response(200, json={"state": "running", "result": {
                "task_status": "running", "reply": "Private interim content."
            }})
        result = {"ok": True, "task_status": "completed", "reply": "Completed synthetic request."}
        if variant == "malformed_status":
            result.update(task_status="running", reply="Private partial content.")
        elif variant == "nested_reply":
            result["reply"] = {"tool": "Private nested payload."}
        elif variant == "contradictory_ok":
            result.update(task_status="failed", reply="Private inconsistent response.")
        elif variant == "ptt_at_completion" and len(submitted) == 1:
            # The user presses PTT while the completed first result is read.
            trigger.touch()
            result["reply"] = "Old result must not start speech."
        return httpx.Response(200, json={"state": "finished", "result": result})
    client.get.side_effect = get

    def speak(text, cancelled):
        spoken.append((text, virtual[0] - submitted[0]))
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
            frames = iter([TONE] * 4 + [QUIET] * 6) if not submitted or ((answer_delay is None or variant == "ptt_at_completion") and len(submitted) == 1 and polls) else None
            def read(**_kwargs):
                virtual[0] += .1
                return next(frames) if frames is not None else QUIET
            stream = object.__new__(PCMStream)
            if variant == "ptt_during_pcm_stall" and len(submitted) == 1 and kwargs.get("idle_ready"):
                # Use the actual frame-read condition against a simulated
                # silent PipeWire stall. A PTT arrives during its first wait.
                class StallCondition:
                    def __enter__(self):
                        return self
                    def __exit__(self, *_args):
                        pass
                    def wait(self, timeout):
                        trigger.touch()
                        virtual[0] += timeout
                stream.condition = StallCondition()
                stream.frames = []
                stream.closed = False
            else:
                stream.read_frame = read
            stream.flush = Mock()
            return stream.utterance(*args, **kwargs)
    monkeypatch.setattr(voice, "PCMStream", SyntheticStream)
    assert voice.main() == 0
    if answer_delay is None or variant == "ptt_at_completion":
        assert len(submitted) == 2 and len(spoken) == 1
        assert len(polls) == 2
        # One second of synthetic PTT speech + no more than a short status
        # read; the legacy 3s task-client timeout would yield four seconds.
        if variant == "ptt_during_pcm_stall":
            print(f"stalled PCM: new turn admitted after {submitted[1] - submitted[0]:.2f}s"
                  " (includes 1s synthetic command capture)")
        assert submitted[1] - submitted[0] < 1.3
        assert stt.transcribe.call_count == 2
        assert all(timeout is not None and timeout <= .1 for _, timeout in polls)
        assert spoken[0][0] == "Completed synthetic request."
        assert all(not clip.exists() for clip in clips)
        return
    assert len(submitted) == 1 and len(spoken) == 1
    if variant == "normal":
        assert spoken[0][0] == "Completed synthetic request."
    else:
        assert spoken[0][0] == "Vision could not verify the task result. Check task activity before retrying."
        assert "Private" not in str(voice.write_voice_status.call_args.args[0].get("last_result"))
    pickup = spoken[0][1]
    print(f"done={answer_delay:.2f} pickup={pickup:.2f} gap={pickup-answer_delay:.2f}; polls={len(polls)}")
    # Quiet PCM chunks are 100ms and the probe cadence is 250ms.
    # Permit a bounded pickup window, not an exact virtual timestamp.
    assert answer_delay - 1e-7 <= pickup <= answer_delay + .4
    assert len(polls) <= int(pickup * 5) + 3
    assert all(timeout is not None and timeout <= .1 for _, timeout in polls)
    assert stt.transcribe.call_count == 1
    assert all(not clip.exists() for clip in clips)
