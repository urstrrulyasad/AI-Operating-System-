import asyncio
import time
from pathlib import Path
import zipfile

import pytest

from fastapi.testclient import TestClient

from test_agent_and_api import _make_app
from vision_daemon.llm_client import LLMResponse
from vision_daemon.tools.files import _file_read
from vision_daemon.tools.shell import _shell_exec


def wait_finished(client, task_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        data = client.get(f"/api/voice/tasks/{task_id}").json()
        if data["state"] == "finished":
            return data["result"]
        time.sleep(.025)
    raise AssertionError("task did not finish")


def test_voice_replace_interrupts_llm_without_executing_stale_call(tmp_path):
    app = _make_app(tmp_path, [])
    started = []
    async def complete(messages):
        text = messages[-1]["content"]
        started.append(text)
        if len(started) == 1:
            await asyncio.sleep(30)
            raise AssertionError("old generation must be interrupted")
        return LLMResponse({"type": "reply", "text": "Replacement complete."}, "{}")
    app.state.agent.llm.complete = complete
    with TestClient(app) as client:
        response = client.post("/api/voice/tasks", json={"text": "explain a difficult topic"})
        assert response.status_code == 202
        old = response.json()["task_id"]
        deadline = time.monotonic() + 3
        while not started and time.monotonic() < deadline:
            time.sleep(.02)
        assert started
        assert client.post("/api/voice/tasks", json={"text": "explain another topic"}).status_code == 409
        new = client.post("/api/voice/tasks", json={"text": "describe something else", "replace_current": True}).json()["task_id"]
        assert wait_finished(client, old)["task_status"] == "cancelled"
        assert wait_finished(client, new)["reply"] == "Replacement complete."
        assert len(started) == 2


def test_stop_cancels_pending_approval_and_does_not_execute(tmp_path):
    app = _make_app(tmp_path, [{"type": "tool_call", "name": "shell_exec",
                               "arguments": {"command": "touch /tmp/vision-cancel-test"},
                               "thought": "test"}])
    with TestClient(app) as client:
        task_id = client.post("/api/voice/tasks", json={"text": "perform a custom operation"}).json()["task_id"]
        deadline = time.monotonic() + 3
        while not app.state.agent.safety.list_pending() and time.monotonic() < deadline:
            time.sleep(.02)
        assert app.state.agent.safety.list_pending()
        assert client.post("/api/cancel").status_code == 200
        assert wait_finished(client, task_id)["task_status"] == "cancelled"
        assert not app.state.agent.safety.list_pending()


def test_shell_cancellation_reaps_process():
    async def run():
        t = asyncio.create_task(_shell_exec({"command": "sleep 30", "timeout_seconds": 60}, None))
        await asyncio.sleep(.15)
        t.cancel()
        try:
            await asyncio.wait_for(t, 2)
        except asyncio.CancelledError:
            return
        raise AssertionError("shell was not cancelled")
    asyncio.run(run())


def test_word_fsd_extraction(tmp_path):
    p = tmp_path / "requirements.docx"
    with zipfile.ZipFile(p, "w") as f:
        f.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Build must validate inputs.</w:t></w:r></w:p></w:body></w:document>')
    result = _file_read({"path": str(p)}, None)
    assert result["ok"] and result["content"] == "Build must validate inputs."


def test_voice_task_integrity_lock(tmp_path):
    app = _make_app(tmp_path, [], verified=False)
    with TestClient(app) as client:
        assert client.post("/api/voice/tasks", json={"text": "test", "replace_current": True}).status_code == 423


def test_mixed_known_sequence_does_not_need_llm():
    from vision_daemon.fast_router import route_os_sequence
    assert [c["name"] for c in route_os_sequence("open calculator and then check wifi status")] == ["app_launch", "network_status"]
    assert not route_os_sequence("open calculator and then run sudo ls")
    assert not route_os_sequence("open calculator and then make an unsupported action")


def test_word_fsd_rejects_dtd_in_utf16(tmp_path):
    p = tmp_path / "untrusted.docx"
    payload = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE doc [<!ENTITY x "expanded">]><doc>&x;</doc>'
    with zipfile.ZipFile(p, "w") as f:
        f.writestr("word/document.xml", payload.encode("utf-16"))
    result = _file_read({"path": str(p)}, None)
    assert not result["ok"]


def test_stalled_hud_does_not_block_cancellation_or_replacement(tmp_path):
    from unittest.mock import AsyncMock
    from vision_daemon.main import ConnectionManager

    async def run():
        app = _make_app(tmp_path, [])
        agent = app.state.agent
        manager = ConnectionManager()
        slow, healthy, unrelated = AsyncMock(), AsyncMock(), AsyncMock()
        await manager.connect(slow, "default")
        await manager.connect(healthy, "default")
        await manager.connect(unrelated, "other")
        started = asyncio.Event()
        stalled = asyncio.Event()

        async def slow_send(event):
            if event["type"] == "reply":
                stalled.set()
                await asyncio.Event().wait()

        slow.send_json.side_effect = slow_send

        async def emit(event):
            await manager.broadcast(event, session_id=event["session_id"])

        agent.emit = emit

        async def complete(messages):
            if not started.is_set():
                started.set()
                await asyncio.Event().wait()
            return LLMResponse({"type": "reply", "text": "Replacement complete."}, "{}")

        agent.llm.complete = complete
        old = asyncio.create_task(agent.handle_prompt("explain a difficult topic"))
        await asyncio.wait_for(started.wait(), 1)
        agent.cancel()
        await asyncio.wait_for(stalled.wait(), 1)
        replacement = asyncio.create_task(agent.handle_prompt("describe another topic"))
        old_result, new_result = await asyncio.wait_for(asyncio.gather(old, replacement), 1)
        assert old_result["task_status"] == "cancelled"
        assert new_result["reply"] == "Replacement complete."
        slow.close.assert_awaited_once_with(code=1013)
        unrelated.send_json.assert_not_awaited()
        replies = [call.args[0]["text"] for call in healthy.send_json.await_args_list
                   if call.args[0]["type"] == "reply"]
        assert replies == ["Task stopped.", "Replacement complete."]

    asyncio.run(run())


def test_failed_or_cancelled_followup_does_not_reuse_prior_stream_rate(tmp_path):
    from vision_daemon.llm_client import LLMUnavailableError

    for mode in ("failed", "cancelled"):
        app = _make_app(tmp_path / mode, [])
        started = []
        async def complete(messages):
            started.append(True)
            if len(started) == 1:
                return LLMResponse({"type":"tool_call","name":"system_stats","arguments":{}},
                                   "{}", 25.1, 300.0, 100.0)
            if mode == "failed":
                raise LLMUnavailableError("fixture failure")
            await asyncio.sleep(30)
            raise AssertionError("cancel must interrupt")
        app.state.agent.llm.complete = complete
        with TestClient(app) as client:
            response = client.post("/api/voice/tasks", json={"text":"Explain this unusual topic in detail."})
            assert response.status_code == 202
            key = response.json()["task_id"]
            if mode == "cancelled":
                deadline = time.monotonic() + 3
                while len(started) < 2 and time.monotonic() < deadline:
                    time.sleep(.02)
                assert len(started) == 2
                assert client.post("/api/cancel").status_code == 200
            result = wait_finished(client, key)
            assert len(started) == 2
            assert result["task_status"] == ("partial" if mode == "failed" else "cancelled")
            assert result["inference_timing"] is None
            assert result["tokens_per_sec"] == 0.0

@pytest.mark.parametrize("replace", [False, True])
def test_stop_before_learning_feedback_does_not_write_preference(tmp_path, replace):
    """A delayed HUD event must not let cancelled local feedback mutate policy."""
    from threading import Event

    app = _make_app(tmp_path, [{"type": "reply", "text": "Replacement answer."}])
    before_feedback = Event()
    release = Event()
    original_emit = app.state.agent.emit

    async def stalled_delivery(event):
        await original_emit(event)
        # A synthetic delayed HUD delivery before any learning mutation.
        if event["type"] == "agent_selected" and not before_feedback.is_set():
            before_feedback.set()
            assert await asyncio.to_thread(release.wait, 3)

    app.state.agent.emit = stalled_delivery
    learning = app.state.agent.learning
    assert learning.get_user_guard("system_volume") is None

    with TestClient(app) as client:
        request = client.post("/api/voice/tasks", json={"text": "Always ask before system_volume"})
        assert request.status_code == 202
        old = request.json()["task_id"]
        try:
            assert before_feedback.wait(3)
            if replace:
                response = client.post("/api/voice/tasks", json={
                    "text": "Explain a fresh concept.", "replace_current": True,
                })
                assert response.status_code == 202
                new = response.json()["task_id"]
            else:
                assert client.post("/api/cancel").status_code == 200
        finally:
            release.set()
        result = wait_finished(client, old)
        assert learning.get_user_guard("system_volume") is None
        assert result["task_status"] == "cancelled"
        assert not result["ok"]
        if replace:
            assert wait_finished(client, new)["reply"] == "Replacement answer."

        # The same explicitly requested feedback still works on a fresh turn.
        fresh = client.post("/api/ask", json={"text": "Always ask before system_volume"}).json()
        assert fresh["ok"] and fresh["task_status"] == "answered"
        assert learning.get_user_guard("system_volume") == "always_confirm"


def test_stop_after_learning_feedback_keeps_already_applied_guard(tmp_path):
    """A late Stop is not an undo of a completed local preference mutation."""
    from threading import Event

    app = _make_app(tmp_path, [])
    applied, release = Event(), Event()
    original_emit = app.state.agent.emit

    async def stalled_reply(event):
        if event["type"] == "reply":
            applied.set()
            assert await asyncio.to_thread(release.wait, 3)
        await original_emit(event)

    app.state.agent.emit = stalled_reply
    learning = app.state.agent.learning
    with TestClient(app) as client:
        response = client.post("/api/voice/tasks", json={"text": "Always ask before system_volume"})
        assert response.status_code == 202
        try:
            assert applied.wait(3)
            assert learning.get_user_guard("system_volume") == "always_confirm"
            assert client.post("/api/cancel").status_code == 200
        finally:
            release.set()
        result = wait_finished(client, response.json()["task_id"])
        assert result["ok"] and result["task_status"] == "answered"
        assert learning.get_user_guard("system_volume") == "always_confirm"
        assert not app.state.agent.safety.list_pending()
