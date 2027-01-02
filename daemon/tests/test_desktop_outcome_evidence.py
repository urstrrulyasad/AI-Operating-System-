"""Offline API qualification: GUI input receipt isn't project-build proof."""
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_desktop_broker_regression import ScriptedLLM
from test_task_interruption import wait_finished
from vision_daemon.app_discovery import DesktopApp
from vision_daemon.config import load_config
from vision_daemon.integrity import IntegrityReport
from vision_daemon.llm_client import LLMUnavailableError
from vision_daemon.main import create_app


REQUEST = "open IntelliJ and build FSD project"
FALSE_SUCCESS = "IntelliJ opened and FSD project built successfully."


def create_fixture(tmp_path, plan):
    calls = []

    async def executor(operation, arguments):
        calls.append((operation, arguments))
        if operation == "gui_inspect":
            return {"ok": True, "window": "FSD — IntelliJ IDEA", "text": "Build Project / waiting"}
        if operation == "gui_click_element":
            return {"ok": True, "clicked": "Build Project"}
        if operation == "package_install":
            return {"ok": True, "pending": True, "summary": "Installer opened; installation pending."}
        if operation in {"app_launch", "discovered_app"}:
            return {"ok": True, "launched": arguments.get("app", "IntelliJ IDEA")}
        return {"ok": False, "error": "Fixture operation unavailable."}

    app = create_app(replace(load_config(), data_dir=tmp_path),
                     llm_client=ScriptedLLM(plan),
                     integrity_report=IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7),
                     desktop_executor=executor)
    return app, calls


def approval(client):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        pending = client.get("/api/approvals").json()["pending"]
        if pending:
            return pending[0]
        time.sleep(.01)
    raise AssertionError("Expected desktop input to require approval")


@pytest.mark.parametrize("post_inspection", [False, True])
def test_gui_input_does_not_verify_requested_build(tmp_path, post_inspection):
    plan = [
        {"type": "tool_call", "name": "gui_inspect", "arguments": {}},
        {"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Build Project"}},
    ]
    if post_inspection:
        plan.append({"type": "tool_call", "name": "gui_inspect", "arguments": {}})
    plan.append({"type": "reply", "text": FALSE_SUCCESS})
    app, calls = create_fixture(tmp_path, plan)
    with TestClient(app) as client:
        task_id = client.post("/api/voice/tasks", json={"text": REQUEST}).json()["task_id"]
        pending = approval(client)
        assert pending["tool_name"] == "gui_click_element"
        assert calls == [("gui_inspect", {})]
        # Voice approval remains forbidden, even for the user's specific request.
        path = "/api/approvals/" + pending["approval_id"]
        assert client.post(path, json={"approved": True, "source": "voice"}).status_code == 403
        assert client.post(path, json={"approved": True, "source": "hud"}).status_code == 200
        result = wait_finished(client, task_id)
        assert result["ok"] is False
        assert result["task_status"] == "unverified"
        assert "not independently verified" in result["reply"]
        assert FALSE_SUCCESS not in result["reply"]
        assert ("inspected afterward" in result["reply"]) == post_inspection
        assert calls == [("gui_inspect", {}), ("gui_click_element", {"query": "Build Project"})] + (
            [("gui_inspect", {})] if post_inspection else []
        )
        assert result["steps"][1]["status"] == "ok"  # receipt of the input, not build completion


@pytest.mark.parametrize("action", ["denial", "stop"])
def test_stop_or_deny_gui_build_before_input_dispatch(tmp_path, action):
    app, calls = create_fixture(tmp_path, [
        {"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Build Project"}},
        {"type": "reply", "text": FALSE_SUCCESS},
    ])
    with TestClient(app) as client:
        task_id = client.post("/api/voice/tasks", json={"text": REQUEST}).json()["task_id"]
        pending = approval(client)
        if action == "denial":
            assert client.post("/api/approvals/" + pending["approval_id"],
                               json={"approved": False}).status_code == 200
        else:
            assert client.post("/api/cancel").status_code == 200
        result = wait_finished(client, task_id)
        assert result["ok"] is False
        assert result["task_status"] in {"failed", "cancelled"}
        assert calls == []
        assert FALSE_SUCCESS not in result["reply"]


def test_local_model_offline_only_known_commands_succeed(tmp_path, monkeypatch):
    app, calls = create_fixture(tmp_path, [])
    async def unavailable(messages):
        raise LLMUnavailableError("Synthetic offline model")
    app.state.agent.llm.complete = unavailable
    fake = DesktopApp("jetbrains-idea.desktop", "IntelliJ IDEA", "IDE", "", (), "", (),
                      ("idea",), "system", Path("/synthetic"))
    monkeypatch.setattr("vision_daemon.agent.match_app", lambda name: fake if name.lower() == "intellij" else None)
    with TestClient(app) as client:
        for request in ("open terminal and browser", "open IntelliJ"):
            body = client.post("/api/ask", json={"text": request}).json()
            assert body["ok"] and body["task_status"] == "completed"
        body = client.post("/api/ask", json={"text": REQUEST}).json()
        assert not body["ok"] and body["task_status"] == "failed"
        assert "offline" in body["reply"]
        assert calls == [
            ("app_launch", {"app": "terminal"}),
            ("app_launch", {"app": "browser"}),
            ("discovered_app", {"desktop_id": "jetbrains-idea.desktop"}),
        ]


def test_duplicate_inspection_without_state_change_still_blocked(tmp_path):
    app, calls = create_fixture(tmp_path, [
        {"type": "tool_call", "name": "gui_inspect", "arguments": {}},
        {"type": "tool_call", "name": "gui_inspect", "arguments": {}},
        {"type": "reply", "text": FALSE_SUCCESS},
    ])
    with TestClient(app) as client:
        result = client.post("/api/ask", json={"text": REQUEST}).json()
        assert result["ok"] is False
        assert "repeated call" in result["reply"]
        assert calls == [("gui_inspect", {})]



def test_actual_pending_install_is_not_relabelled_unverified(tmp_path):
    app, calls = create_fixture(tmp_path, [])
    with TestClient(app) as client:
        task = client.post("/api/voice/tasks", json={"text": "install vlc"})
        assert task.status_code == 202
        pending = approval(client)
        assert pending["tool_name"] == "package_install"
        assert calls == []
        assert client.post("/api/approvals/" + pending["approval_id"],
                           json={"approved": True}).status_code == 200
        result = wait_finished(client, task.json()["task_id"])
        assert not result["ok"] and result["task_status"] == "pending"
        assert result["steps"][0]["status"] == "pending"
        assert calls[0][0] == "package_install"
