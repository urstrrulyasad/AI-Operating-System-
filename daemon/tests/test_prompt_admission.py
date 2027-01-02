import asyncio
import time

from fastapi.testclient import TestClient

from test_agent_and_api import _make_app
from test_task_interruption import wait_finished
from vision_daemon.llm_client import LLMResponse


def receive_type(ws, event_type):
    while True:
        event = ws.receive_json()
        if event["type"] == event_type:
            return event


def wait_started(seen):
    deadline = time.monotonic() + 3
    while not seen and time.monotonic() < deadline:
        time.sleep(.01)
    assert seen


def test_mixed_hud_voice_queue_retains_slot_for_stop_and_replace(tmp_path):
    app = _make_app(tmp_path, [])
    seen = []

    async def complete(messages):
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            await asyncio.sleep(30)
        return LLMResponse({"type": "reply", "text": "Replacement complete."}, "{}")

    app.state.agent.llm.complete = complete
    with TestClient(app) as client, client.websocket_connect("/ws") as hud:
        assert hud.receive_json()["type"] == "hello"
        old = client.post("/api/voice/tasks", json={"text": "Explain an unusual topic."})
        assert old.status_code == 202
        wait_started(seen)
        for i in range(4):
            hud.send_json({"type": "ask", "text": f"Describe an unusual topic {i}."})
        # The fourth HUD request is rejected (one voice, three queued HUD).
        assert "busy" in receive_type(hud, "error")["message"]
        assert client.post("/api/ask", json={"text": "Describe another topic."}).status_code == 409
        started = time.monotonic()
        replacement = client.post("/api/voice/tasks", json={
            "text": "Explain a replacement topic.", "replace_current": True,
        })
        assert replacement.status_code == 202
        assert wait_finished(client, old.json()["task_id"])["task_status"] == "cancelled"
        assert wait_finished(client, replacement.json()["task_id"])["reply"] == "Replacement complete."
        assert time.monotonic() - started < 3
        # The stopped generation's queued prompts never reached inference.
        assert len(seen) == 2
        # Finished prompts release capacity.
        assert client.post("/api/ask", json={"text": "Explain the next topic."}).status_code == 200
        assert len(seen) == 3


def test_hud_shares_http_rate_limit_but_cancellation_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr("vision_daemon.main.RATE_LIMIT_PER_MIN", 2)
    app = _make_app(tmp_path, [])
    seen = []

    async def complete(messages):
        seen.append(messages[-1]["content"])
        await asyncio.sleep(30)
        return LLMResponse({"type": "reply", "text": "Never delivered."}, "{}")

    app.state.agent.llm.complete = complete
    with TestClient(app) as client, client.websocket_connect("/ws") as hud:
        assert hud.receive_json()["type"] == "hello"
        hud.send_json({"type": "ask", "text": "Explain something unusual."})
        wait_started(seen)
        hud.send_json({"type": "ask", "text": "Describe a different topic."})
        hud.send_json({"type": "ask", "text": "Explain another different topic."})
        assert "Rate limit" in receive_type(hud, "error")["message"]
        assert client.post("/api/ask", json={"text": "Different request"}).status_code == 429
        hud.send_json({"type": "cancel"})
        assert receive_type(hud, "reply")["task_status"] == "cancelled"
        assert len(seen) == 1


def test_disconnected_hud_work_can_be_stopped_and_slots_reused(tmp_path):
    app = _make_app(tmp_path, [])
    seen = []

    async def complete(messages):
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            await asyncio.sleep(30)
        return LLMResponse({"type": "reply", "text": "New turn."}, "{}")

    app.state.agent.llm.complete = complete
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as hud:
            assert hud.receive_json()["type"] == "hello"
            hud.send_json({"type": "ask", "text": "Explain something unusual."})
            wait_started(seen)
            for i in range(4):
                hud.send_json({"type": "ask", "text": f"Explain another topic {i}."})
            assert "busy" in receive_type(hud, "error")["message"]
        # Closing the HUD doesn't discard an in-flight task: the user can
        # reconnect or explicitly stop it. The old queue must then be released.
        assert client.post("/api/cancel").status_code == 200
        deadline = time.monotonic() + 3
        while app.state.agent.busy and time.monotonic() < deadline:
            time.sleep(.01)
        response = client.post("/api/ask", json={"text": "Explain a fresh topic."})
        assert response.status_code == 200
        assert response.json()["reply"] == "New turn."
        assert len(seen) == 2


def test_correlated_hud_receipt_is_private_to_originating_socket(tmp_path, monkeypatch):
    monkeypatch.setattr("vision_daemon.main.RATE_LIMIT_PER_MIN", 1)
    app = _make_app(tmp_path, [])
    seen = []

    async def complete(messages):
        seen.append(messages[-1]["content"])
        await asyncio.sleep(30)
        return LLMResponse({"type": "reply", "text": "Never delivered."}, "{}")

    app.state.agent.llm.complete = complete
    with TestClient(app) as client, client.websocket_connect("/ws") as first, client.websocket_connect("/ws") as second:
        assert first.receive_json()["ask_receipts"] is True
        assert second.receive_json()["ask_receipts"] is True
        first_id, second_id = "1" * 32, "2" * 32
        first.send_json({"type": "ask", "text": "Describe the first unusual topic", "request_id": first_id})
        assert receive_type(first, "ask_ack") == {"type": "ask_ack", "request_id": first_id, "accepted": True}
        wait_started(seen)
        # Same-session peer observes task progress, never the first receipt.
        second.send_json({"type": "ask", "text": "Describe the second unusual topic", "request_id": second_id})
        assert receive_type(second, "ask_ack") == {
            "type": "ask_ack", "request_id": second_id, "accepted": False,
            "message": "Rate limit exceeded.",
        }
        first.send_json({"type": "cancel"})
        # A leaked rejection would precede the old task's cancelled reply.
        while True:
            event = first.receive_json()
            assert event["type"] != "ask_ack"
            if event["type"] == "reply":
                assert event["task_status"] == "cancelled"
                break
        assert len(seen) == 1
