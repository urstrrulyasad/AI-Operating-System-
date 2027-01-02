"""Synthetic 100 ms frames, no device access or real-time sleeps."""
from unittest.mock import Mock, patch

import httpx

from vision_voice.audio_io import PCMStream
from vision_voice.main import _idle_task_probe

QUIET = bytes(3200)
TONE = b"\x00\x04\x00\x00\x00\xfc\x00\x00" * 400
DONE = httpx.Response(200, json={"state": "finished", "result": {"reply": "OK"}})


def scan(frames, client=None):
    stream = object.__new__(PCMStream)
    stream.read_frame = Mock(side_effect=frames)
    with patch("vision_voice.main.time.monotonic", side_effect=lambda: stream.read_frame.call_count / 10):
        probe = _idle_task_probe(client, "http://localhost/api/voice/tasks/t") if client else None
        raw = stream.utterance(1.0, .0015, idle_ready=probe)
    return raw, stream.read_frame.call_count


def test_finished_task_shortens_only_quiet_wait():
    client = Mock()
    client.get.return_value = DONE
    assert scan([QUIET] * 10) == (b"", 10)
    assert scan([QUIET] * 10, client) == (b"", 3)
    client.get.assert_called_once_with("http://localhost/api/voice/tasks/t", timeout=0.1)


def test_running_task_preserves_preroll_and_does_not_interrupt_speech():
    client = Mock()
    client.get.side_effect = [httpx.Response(200, json={"state": "running"}), DONE]
    frames = [QUIET] * 3 + [TONE] * 12 + [QUIET] * 6
    assert scan(frames, client) == (b"".join(frames), len(frames))
    assert client.get.call_count == 1


def test_slow_daemon_not_retried_inside_scan():
    client = Mock()
    client.get.side_effect = httpx.ReadTimeout("slow")
    assert scan([QUIET] * 10, client) == (b"", 10)
    assert client.get.call_count == 1
