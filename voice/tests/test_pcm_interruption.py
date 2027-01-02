"""Recorder-stall tests without a recorder process or physical input."""
from collections import deque

import pytest

from vision_voice import audio_io
from vision_voice.audio_io import PCMStream
from test_ptt_preemption import TONE


class SimulatedCondition:
    """Advance a deterministic clock; let fixtures release a frame or stop."""
    def __init__(self, clock, on_wait=None):
        self.clock = clock
        self.on_wait = on_wait
        self.waits = []
        self.held = False

    def __enter__(self):
        assert not self.held
        self.held = True
        return self

    def __exit__(self, *_args):
        self.held = False

    def wait(self, seconds):
        assert self.held
        self.waits.append(seconds)
        self.clock[0] += seconds
        if self.on_wait:
            self.on_wait()


def make_stream(monkeypatch, frames=()):
    clock = [0.]
    monkeypatch.setattr(audio_io.time, "monotonic", lambda: clock[0])
    stream = object.__new__(PCMStream)
    stream.condition = SimulatedCondition(clock)
    stream.frames = deque(frames)
    stream.closed = False
    return stream, clock


def test_frame_wait_retains_deadline_and_normal_frame_delivery(monkeypatch):
    stream, clock = make_stream(monkeypatch)
    def cancelled():
        assert not stream.condition.held
        return False
    with pytest.raises(TimeoutError, match="Microphone stopped producing audio"):
        stream.read_frame(cancelled=cancelled)
    assert clock[0] == pytest.approx(1.5)
    assert 1 < len(stream.condition.waits) <= 16
    assert max(stream.condition.waits) <= .1

    # Live notification delivers valid PCM normally, with no extra waits.
    stream.condition.waits.clear()
    stream.condition.on_wait = lambda: stream.frames.append(TONE)
    assert stream.read_frame(cancelled=cancelled) == TONE
    assert len(stream.condition.waits) == 1

    stream.closed = True
    with pytest.raises(OSError, match="Microphone stream closed"):
        stream.read_frame(cancelled=cancelled)


@pytest.mark.parametrize("initial_frames", [(), (TONE, TONE)])
def test_interruption_while_waiting_discards_partial_audio(monkeypatch, initial_frames):
    stream, _ = make_stream(monkeypatch, initial_frames)
    stop = False
    def request_stop():
        nonlocal stop
        stop = True
        # Even a frame delivered concurrently with cancellation must not
        # become a stale command or be reused in a new turn.
        stream.frames.append(TONE)
    stream.condition.on_wait = request_stop
    def cancelled():
        assert not stream.condition.held
        return stop
    assert stream.utterance(6, .0015, cancelled=cancelled) == b""
    assert len(stream.condition.waits) == 1
    assert stream.condition.waits[0] <= .1
    assert not stream.frames


def test_noninterruptible_frame_wait_keeps_single_existing_deadline(monkeypatch):
    stream, clock = make_stream(monkeypatch)
    with pytest.raises(TimeoutError):
        stream.read_frame()
    assert clock[0] == pytest.approx(1.5)
    assert stream.condition.waits == [1.5]
