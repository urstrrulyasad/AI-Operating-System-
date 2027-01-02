"""Synthetic ASGI WebSocket handshake ordering through actual daemon routes."""
import asyncio
import json

import httpx
import pytest

from test_agent_and_api import _make_app


class SyntheticHud:
    """Delay only the real endpoint's hello transport send; no live socket."""
    def __init__(self, app, session_id, *, hold_hello=False):
        self.app = app
        self.session_id = session_id
        self.events = []
        self.outgoing = asyncio.Queue()
        self.hello_started = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = asyncio.Event()
        if not hold_hello:
            self.release.set()

    async def receive(self):
        return await self.outgoing.get()

    async def send(self, message):
        if message["type"] == "websocket.send":
            event = json.loads(message["text"])
            if event["type"] == "hello":
                self.hello_started.set()
                await self.release.wait()
            self.events.append(event)
        elif message["type"] == "websocket.close":
            self.closed.set()

    async def __aenter__(self):
        scope = {"type": "websocket", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "http_version": "1.1", "scheme": "ws", "path": "/ws",
                 "raw_path": b"/ws", "root_path": "",
                 "query_string": ("session_id=" + self.session_id).encode(),
                 "headers": [(b"host", b"localhost")], "client": ("127.0.0.1", 12345),
                 "server": ("127.0.0.1", 8080), "subprotocols": [], "state": {}}
        self.outgoing.put_nowait({"type": "websocket.connect"})
        self.task = asyncio.create_task(self.app(scope, self.receive, self.send))
        await asyncio.wait_for(self.hello_started.wait(), 2)
        return self

    async def __aexit__(self, *_):
        self.release.set()
        self.outgoing.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self.task, 2)


@pytest.mark.asyncio
async def test_reconnecting_hud_hello_precedes_concurrent_reply(tmp_path):
    app = _make_app(tmp_path, [{"type": "reply", "text": "Completed fixture answer."}])
    user_message_ready = asyncio.Event()
    original = app.state.agent.emit

    async def observe(event):
        if event["type"] == "user_message":
            user_message_ready.set()
        await original(event)

    app.state.agent.emit = observe
    async with SyntheticHud(app, "other") as other, SyntheticHud(app, "work", hold_hello=True) as hud:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            work = asyncio.create_task(api.post("/api/ask", json={
                "text": "Explain a synthetic concept.", "session_id": "work",
            }))
            try:
                await asyncio.wait_for(user_message_ready.wait(), 2)
                # Allow the actual task broadcast to enter delivery while the
                # initial hello is still blocked, then release promptly.
                for _ in range(3):
                    await asyncio.sleep(0)
            finally:
                hud.release.set()
            response = await asyncio.wait_for(work, 2)
            assert response.json()["reply"] == "Completed fixture answer."
        assert hud.events[0]["type"] == "hello"
        assert hud.events[0]["task_progress"]["state"] == "idle"
        assert [e["text"] for e in hud.events if e["type"] == "reply"] == ["Completed fixture answer."]
        assert [e["type"] for e in other.events] == ["hello"]


@pytest.mark.asyncio
async def test_unresponsive_hello_does_not_hold_task_slot(tmp_path):
    app = _make_app(tmp_path, [{"type": "reply", "text": "Answer despite stalled HUD."}])
    async with SyntheticHud(app, "work", hold_hello=True) as hud:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            response = await asyncio.wait_for(api.post("/api/ask", json={
                "text": "Explain a synthetic concept.", "session_id": "work",
            }), 2)
            assert response.json()["reply"] == "Answer despite stalled HUD."
            await asyncio.wait_for(hud.closed.wait(), .5)
            await asyncio.wait_for(asyncio.shield(hud.task), .5)
            assert hud.events == []
            assert (await api.get("/api/task-progress")).json() == {"state": "idle"}


@pytest.mark.asyncio
async def test_reconnecting_hud_receives_approval_after_hello(tmp_path):
    from test_desktop_outcome_evidence import create_fixture

    app, calls = create_fixture(tmp_path, [
        {"type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Fixture button"}},
        {"type": "reply", "text": "Requested action dispatched."},
    ])
    started = asyncio.Event()
    original = app.state.agent.emit

    async def observe(event):
        if event["type"] == "user_message":
            started.set()
        await original(event)

    app.state.agent.emit = observe
    async with SyntheticHud(app, "other") as other, SyntheticHud(app, "default", hold_hello=True) as hud:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            try:
                response = await api.post("/api/voice/tasks", json={"text": "Please perform a visual action."})
                assert response.status_code == 202
                await asyncio.wait_for(started.wait(), 2)
                for _ in range(3):
                    await asyncio.sleep(0)
            finally:
                hud.release.set()
            try:
                async with asyncio.timeout(2):
                    while not any(e["type"] == "approval_request" for e in hud.events):
                        await asyncio.sleep(.01)
            except TimeoutError:
                raise AssertionError(str(hud.events)) from None
            pending = next(e["approval"] for e in hud.events if e["type"] == "approval_request")
            assert hud.events[0]["type"] == "hello"
            assert calls == []
            assert other.events[0]["type"] == "hello"
            assert not any(e["type"] == "approval_request" for e in other.events)
            path = "/api/approvals/" + pending["approval_id"]
            assert (await api.post(path, json={"approved": True, "source": "voice"})).status_code == 403
            assert (await api.post(path, json={"approved": True, "source": "hud"})).status_code == 200
            task_id = response.json()["task_id"]
            async with asyncio.timeout(2):
                while True:
                    state = (await api.get("/api/voice/tasks/" + task_id)).json()
                    if state["state"] == "finished":
                        break
                    await asyncio.sleep(.01)
            assert len(calls) == 1
            assert state["result"]["task_status"] == "unverified"
            assert not (await api.get("/api/approvals")).json()["pending"]
