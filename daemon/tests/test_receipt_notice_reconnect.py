"""Anonymous uncertain-outcome notice must survive a same-session reconnect."""
import asyncio
import re
from threading import Event

from fastapi.testclient import TestClient

from test_desktop_outcome_evidence import create_fixture, approval
from test_task_interruption import wait_finished
from vision_daemon.task_progress import TaskProgress


def receive_type(ws, kind):
    while True:
        event = ws.receive_json()
        if event["type"] == kind:
            return event


def test_lost_receipt_survives_replacement_while_hud_disconnected(tmp_path):
    app, _ = create_fixture(tmp_path, [
        {"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Fixture"}},
        {"type": "reply", "text": "Replacement answer."},
    ])
    dispatched, release = Event(), Event()
    calls = []

    async def executor(operation, arguments):
        calls.append((operation, arguments))
        dispatched.set()
        assert await asyncio.to_thread(release.wait, 3)
        return {"ok": False, "outcome_unknown": True, "error": "Synthetic receipt missing."}

    app.state.agent.desktop_executor = executor
    with TestClient(app) as client:
        try:
            with client.websocket_connect("/ws") as hud:
                assert hud.receive_json()["type"] == "hello"
                old = client.post("/api/voice/tasks", json={"text": "Perform a fixture operation."}).json()["task_id"]
                pending = approval(client)
                assert client.post("/api/approvals/" + pending["approval_id"], json={"approved": True}).status_code == 200
                assert dispatched.wait(3)
            # HUD is offline. The replacement cancels but cannot recall the
            # already dispatched operation whose receipt is subsequently lost.
            new = client.post("/api/voice/tasks", json={
                "text": "Explain replacement.", "replace_current": True,
            }).json()["task_id"]
        finally:
            release.set()
        assert wait_finished(client, old)["outcome_unknown"] is True
        assert wait_finished(client, new)["reply"] == "Replacement answer."
        assert len(calls) == 1
        with client.websocket_connect("/ws?session_id=other") as unrelated:
            other = unrelated.receive_json()
            assert not other["task_progress"].get("receipt_warning")
            with client.websocket_connect("/ws") as hud:
                hello = hud.receive_json()
                notice = hello["task_progress"]["receipt_warning"]
                assert hello["task_progress"]["reply"] == "Replacement answer."
                assert set(notice) == {"id", "ttl_ms"}
                assert re.fullmatch(r"[0-9a-f]{32}", notice["id"])
                assert 0 < notice["ttl_ms"] <= 600000
                # Another session and a stale ID cannot dismiss this notice.
                unrelated.send_json({"type": "dismiss_receipt_warning", "id": notice["id"]})
                hud.send_json({"type": "dismiss_receipt_warning", "id": "0" * 32})
                with client.websocket_connect("/ws") as same:
                    assert same.receive_json()["task_progress"]["receipt_warning"]["id"] == notice["id"]
                    hud.send_json({"type": "dismiss_receipt_warning", "id": notice["id"]})
                    assert receive_type(hud, "receipt_warning_dismissed")["id"] == notice["id"]
                    assert receive_type(same, "receipt_warning_dismissed")["id"] == notice["id"]
            with client.websocket_connect("/ws") as again:
                assert again.receive_json()["task_progress"]["receipt_warning"] is None
        assert len(calls) == 1


def test_receipt_notice_expires_and_does_not_cross_session(monkeypatch):
    now = [100.]
    monkeypatch.setattr("vision_daemon.task_progress.time.monotonic", lambda: now[0])
    progress = TaskProgress()
    progress.observe({"type": "user_message", "session_id": "work", "text": "fixture"})
    progress.observe({"type": "reply", "session_id": "work", "outcome_unknown": True,
                      "text": "Synthetic warning"})
    first = progress.snapshot("work")["receipt_warning"]
    assert first and progress.snapshot("other")["receipt_warning"] is None
    progress.observe({"type": "user_message", "session_id": "work", "text": "replacement"})
    assert progress.snapshot("work")["receipt_warning"]["id"] == first["id"]
    progress.observe({"type": "reply", "session_id": "work", "outcome_unknown": True})
    second = progress.snapshot("work")["receipt_warning"]
    assert second["id"] != first["id"]
    assert not progress.dismiss_receipt_warning("work", first["id"])
    assert not progress.dismiss_receipt_warning("other", second["id"])
    now[0] += 601
    assert progress.snapshot("work")["receipt_warning"] is None
    assert not progress.dismiss_receipt_warning("work", second["id"])
    progress.observe({"type": "reply", "session_id": "work", "outcome_unknown": True})
    progress.observe({"type": "user_message", "session_id": "other", "text": "new session"})
    assert progress.snapshot("work")["receipt_warning"] is None
    assert progress.snapshot("other")["receipt_warning"] is None
