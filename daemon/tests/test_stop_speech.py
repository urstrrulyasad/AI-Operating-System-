"""The shared speaker has its own revocable playback id, never a task approval."""
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from test_agent_and_api import _make_app


def test_only_the_current_utterance_can_be_stopped(tmp_path):
    app = _make_app(tmp_path, [])
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["voice"]["playback_id"] is None

        def control():
            return client.get("/api/voice/control").json()

        def speak(key):
            assert client.post("/api/voice/event", json={"state":"speaking","playback_id":key}).is_success
            for _ in range(10):
                event = ws.receive_json()
                if event["type"] == "voice_state":
                    assert event["playback_id"] == key
                    return
            raise AssertionError("missing playback update")

        first, second = "a"*32, "b"*32
        speak(first)
        with patch.object(app.state.agent, "cancel") as cancel:
            ws.send_json({"type":"stop_speech","playback_id":first})
            deadline = time.monotonic()+2
            while control()["playback_id"] and time.monotonic() < deadline:
                time.sleep(.01)
            assert control() == {"muted":False, "playback_id":None}
            assert app.state.voice_status["state"] == "speaking"  # no fabricated completion
            speak(second)
            ws.send_json({"type":"stop_speech","playback_id":first})
            # Round-trip the socket to ensure the preceding frame was processed.
            ws.send_json({"type":"stop_speech","playback_id":None})
            ws.send_json({"type":"stop_speech","playback_id":{}})
            time.sleep(.05)
            assert control()["playback_id"] == second
            cancel.assert_not_called()
        client.post("/api/voice/event", json={"state":"idle"})
        assert control()["playback_id"] is None


def test_mute_revokes_playback_without_reactivation(tmp_path):
    with TestClient(_make_app(tmp_path, [])) as client:
        assert client.post("/api/voice/event",json={"state":"speaking","playback_id":"bad"}).status_code == 422
        key = "a"*32
        client.post("/api/voice/event",json={"state":"speaking","playback_id":key})
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["voice"]["playback_id"] == key
            for muted in (True,False):
                ws.send_json({"type":"voice_mute","muted":muted})
                for _ in range(10):
                    event=ws.receive_json()
                    if event["type"] == "voice_state":
                        assert event["muted"] is muted
                        break
                assert client.get("/api/voice/control").json() == {"muted":muted,"playback_id":None}
