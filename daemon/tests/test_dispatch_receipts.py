"""Exercise voice stop/replacement while a synthetic desktop receipt is in flight."""
import asyncio
import json
from threading import Event
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from test_desktop_outcome_evidence import approval, create_fixture
from test_task_interruption import wait_finished
from vision_daemon.desktop_broker import DesktopBroker


@pytest.mark.parametrize("action", ["stop", "replace", "continue"])
def test_lost_receipt_is_not_a_confirmed_stop(tmp_path, monkeypatch, action):
    app, _ = create_fixture(tmp_path, [{"type": "reply", "text": "New task."}])
    broker = DesktopBroker()
    app.state.agent.desktop_executor = broker.execute
    monkeypatch.setattr("vision_daemon.desktop_broker.active_local_uid", lambda: 1234)
    sent, release = Event(), Event()
    reader, writer = MagicMock(), MagicMock()
    writer.is_closing.return_value = reader.at_eof.return_value = False
    writer.write.side_effect = lambda packet: sent.set()
    writer.drain = AsyncMock()

    async def lost_ack():
        assert await asyncio.to_thread(release.wait, 3)
        return b""

    reader.readline = lost_ack
    broker.peer = (1234, reader, writer)
    with TestClient(app) as client:
        old = client.post("/api/voice/tasks", json={"text": "open terminal and browser"}).json()["task_id"]
        try:
            assert sent.wait(3)
            if action == "stop":
                assert client.post("/api/cancel").status_code == 200
            elif action == "replace":
                new = client.post("/api/voice/tasks", json={
                    "text": "explain something else", "replace_current": True,
                }).json()["task_id"]
        finally:
            release.set()
        result = wait_finished(client, old)
        assert not result["ok"]
        assert result["task_status"] == ("failed" if action == "continue" else "cancelled")
        assert "may have run" in result["reply"], result["reply"]
        assert "before retrying" in result["reply"]
        assert result["outcome_unknown"] is True
        assert result["steps"][0]["result"]["outcome_unknown"] is True
        if action == "replace":
            replacement = wait_finished(client, new)
            assert replacement["reply"] == "New task."
            assert not replacement.get("outcome_unknown")
    writer.write.assert_called_once()
    assert json.loads(writer.write.call_args.args[0])["arguments"] == {"app": "terminal"}
    assert broker.peer is None


def test_no_dispatch_or_warning_while_approval_pending(tmp_path):
    app, calls = create_fixture(tmp_path, [
        {"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Build Project"}},
    ])
    with TestClient(app) as client:
        task = client.post("/api/voice/tasks", json={"text": "build FSD in IntelliJ"}).json()["task_id"]
        assert approval(client)["tool_name"] == "gui_click_element"
        assert client.post("/api/cancel").status_code == 200
        result = wait_finished(client, task)
        assert not calls
        assert result["reply"] == "Task stopped."
        assert not result.get("outcome_unknown")


@pytest.mark.parametrize("failure,unknown", [
    ("write", False), ("denied", False), ("drain", True), ("wrong_id", True),
])
async def test_only_uncertain_dispatch_sets_marker(monkeypatch, failure, unknown):
    broker = DesktopBroker()
    monkeypatch.setattr("vision_daemon.desktop_broker.active_local_uid", lambda: 1234)
    reader, writer = asyncio.StreamReader(), MagicMock()
    writer.is_closing.return_value = False
    writer.drain = AsyncMock(side_effect=TimeoutError if failure == "drain" else None)

    def respond(packet):
        if failure == "write":
            raise BrokenPipeError
        req_id = "other" if failure == "wrong_id" else json.loads(packet)["id"]
        result = {"ok": False, "error": "Denied", "outcome_unknown": True}
        reader.feed_data(json.dumps({"id": req_id, "result": result}).encode() + b"\n")

    writer.write.side_effect = respond
    broker.peer = (1234, reader, writer)
    result = await broker.execute("app_launch", {"app": "terminal"})
    assert not result["ok"]
    assert result.get("outcome_unknown", False) is unknown
    writer.write.assert_called_once()
    if failure == "denied":
        assert result["error"] == "Denied"
        writer.close.assert_not_called()
    else:
        assert broker.peer is None
        writer.close.assert_called_once()


@pytest.mark.parametrize("replace", [False, True])
def test_streamed_lost_receipt_hud_events_and_reconnect(tmp_path, monkeypatch, replace):
    app, _ = create_fixture(tmp_path, [])
    from vision_daemon.llm_client import LLMResponse
    complete_calls = []

    async def complete(messages):
        complete_calls.append(1)
        await app.state.agent._inference_progress({
            "type": "inference_progress", "elapsed_ms": 1200, "chunks_received": 4
        })
        env = ({"type": "tool_call", "name": "app_launch", "arguments": {"app": "terminal"}}
               if len(complete_calls) == 1 else {"type": "reply", "text": "Replacement done."})
        return LLMResponse(env, json.dumps(env), tokens_per_sec=40)

    app.state.agent.llm.complete = complete
    broker = DesktopBroker()
    app.state.agent.desktop_executor = broker.execute
    monkeypatch.setattr("vision_daemon.desktop_broker.active_local_uid", lambda: 1234)
    sent, release = Event(), Event()
    reader, writer = MagicMock(), MagicMock()
    writer.is_closing.return_value = reader.at_eof.return_value = False
    writer.write.side_effect = lambda packet: sent.set()
    writer.drain = AsyncMock()

    async def lost_ack():
        assert await asyncio.to_thread(release.wait, 3)
        return b""

    reader.readline = lost_ack
    broker.peer = (1234, reader, writer)

    # Observe the actual event callbacks through the task API, as well as
    # the real local HUD reconnect snapshot. No native desktop is used.
    original = app.state.agent.emit
    events = []

    async def record(event):
        events.append(event)
        await original(event)

    app.state.agent.emit = record
    with TestClient(app) as client:
        old = client.post("/api/voice/tasks", json={"text": "Please complete a desktop operation"}).json()["task_id"]
        try:
            assert sent.wait(3)
            if replace:
                new = client.post("/api/voice/tasks", json={
                    "text": "Explain something new", "replace_current": True,
                }).json()["task_id"]
            else:
                assert client.post("/api/cancel").status_code == 200
        finally:
            release.set()
        result = wait_finished(client, old)
        assert result["outcome_unknown"] is True
        assert result["task_status"] == "cancelled"
        assert result["tokens_per_sec"] == 0
        assert result["inference_timing"] is None
        if replace:
            assert wait_finished(client, new)["reply"] == "Replacement done."
        kinds = [event["type"] for event in events]
        replies = [event for event in events if event["type"] == "reply"]
        assert "inference_progress" in kinds[:kinds.index("reply")]
        assert replies[0]["text"] == result["reply"]
        assert replies[0]["outcome_unknown"] is True
        assert replies[0]["tokens_per_sec"] == 0
        if replace:
            assert len(replies) == 2
            assert replies[1]["text"] == "Replacement done."
            assert not replies[1].get("outcome_unknown")
        with client.websocket_connect("/ws") as ws:
            snapshot = ws.receive_json()["task_progress"]
            assert snapshot["reply"] == ("Replacement done." if replace else result["reply"])
            assert snapshot["outcome"] == ("answered" if replace else "cancelled")
            if not replace:
                assert snapshot["tokens_per_sec"] == 0
                assert snapshot["inference_timing"] is None

    writer.write.assert_called_once()
