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
