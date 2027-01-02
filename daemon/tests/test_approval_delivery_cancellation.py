"""Cancelled approval delivery never presents an already resolved prompt."""
import asyncio
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from test_desktop_outcome_evidence import create_fixture, approval
from test_task_interruption import wait_finished
from vision_daemon.app_discovery import DesktopApp
from vision_daemon.app_installer import InstallPlan


def setup_route(tmp_path, monkeypatch, route):
    plan = []
    if route == "model":
        prompt = "perform a custom visual action"
        plan.append({"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Build Project"}})
        tool = "gui_click_element"
    elif route == "discovery":
        prompt, tool = "open IntelliJ", "app_launch"
        fake = DesktopApp("jetbrains-idea.desktop", "IntelliJ IDEA", "IDE", "", (), "", (),
                          ("idea",), "system", Path("/synthetic"))
        monkeypatch.setattr("vision_daemon.agent.match_app", lambda name: fake if name.lower() == "intellij" else None)
    elif route == "installer":
        prompt, tool = "install vlc", "package_install"
        monkeypatch.setattr("vision_daemon.agent.resolve_install_plan",
                            lambda _: InstallPlan("Fixture VLC", "vlc", ""))
    else:
        prompt, tool = "open terminal", "app_launch"
    plan.append({"type": "reply", "text": "Replacement answer."})
    app, calls = create_fixture(tmp_path, plan)
    if route in {"discovery", "fast"}:
        app.state.agent.learning.set_user_guard("app_launch", "always_confirm")
    return app, calls, prompt, tool


@pytest.mark.parametrize("route", ["model", "fast", "discovery", "installer"])
@pytest.mark.parametrize("replace", [False, True])
def test_cancel_during_approval_state_delivery_does_not_publish_stale_request(tmp_path, monkeypatch, route, replace):
    app, calls, prompt, tool = setup_route(tmp_path, monkeypatch, route)
    awaiting, release = Event(), Event()
    events = []
    original_emit = app.state.agent.emit

    async def delayed_approval_state(event):
        events.append(event)
        await original_emit(event)
        if event["type"] == "state" and event.get("state") == "awaiting_approval":
            awaiting.set()
            assert await asyncio.to_thread(release.wait, 3)

    app.state.agent.emit = delayed_approval_state
    with TestClient(app) as client:
        old = client.post("/api/voice/tasks", json={"text": prompt}).json()["task_id"]
        try:
            assert awaiting.wait(3)
            pending = approval(client)
            assert pending["tool_name"] == tool
            if replace:
                response = client.post("/api/voice/tasks", json={
                    "text": "Explain a fresh concept.", "replace_current": True,
                })
                assert response.status_code == 202
                new = response.json()["task_id"]
            else:
                assert client.post("/api/cancel").status_code == 200
            assert client.get("/api/approvals").json()["pending"] == []
        finally:
            release.set()
        result = wait_finished(client, old)
        assert result["task_status"] == "cancelled"
        assert calls == []
        if route == "discovery":
            audit = client.get("/api/audit").json()["entries"]
            assert not any(row["tool_name"] == "app_launch" and row["decision"] == "executed_discovered" for row in audit)
        assert not [event for event in events if event["type"] == "approval_request"]
        assert [event["status"] for event in events if event["type"] == "approval_resolved"] == ["cancelled"]
        assert client.post("/api/approvals/" + pending["approval_id"],
                           json={"approved": True, "source": "hud"}).status_code == 404
        if replace:
            assert wait_finished(client, new)["reply"] == "Replacement answer."
        assert calls == []


@pytest.mark.parametrize("route", ["model", "fast", "discovery", "installer"])
def test_normal_approval_still_present_and_explicit(tmp_path, monkeypatch, route):
    app, calls, prompt, tool = setup_route(tmp_path, monkeypatch, route)
    events = []
    request_seen = Event()
    original_emit = app.state.agent.emit

    async def capture(event):
        events.append(event)
        await original_emit(event)
        if event["type"] == "approval_request":
            request_seen.set()

    app.state.agent.emit = capture
    with TestClient(app) as client:
        task = client.post("/api/voice/tasks", json={"text": prompt}).json()["task_id"]
        assert request_seen.wait(3)
        pending = approval(client)
        assert pending["tool_name"] == tool
        assert calls == []
        path = "/api/approvals/" + pending["approval_id"]
        assert client.post(path, json={"approved": True, "source": "voice"}).status_code == 403
        assert client.post(path, json={"approved": True, "source": "hud"}).status_code == 200
        result = wait_finished(client, task)
        assert any(event["type"] == "approval_request" and event["approval"]["approval_id"] == pending["approval_id"]
                   for event in events)
        assert len(calls) == 1
        if route == "discovery":
            assert result["steps"][0]["tier"] == "confirm"
            audit = client.get("/api/audit").json()["entries"]
            assert any(row["tool_name"] == "app_launch" and row["decision"] == "executed_discovered"
                       and row["risk_tier"] == "confirm" for row in audit)
        assert result["task_status"] in {"completed", "pending", "unverified"}
        assert client.post(path, json={"approved": True, "source": "hud"}).status_code == 404
