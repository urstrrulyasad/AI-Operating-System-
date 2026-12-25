import asyncio
import time
from pathlib import Path
import zipfile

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
