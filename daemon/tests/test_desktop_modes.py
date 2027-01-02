"""Dual-mode switch and task progress regressions (no real screen capture)."""
from dataclasses import replace
import asyncio
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from fastapi.testclient import TestClient

from vision_daemon.config import load_config
from vision_daemon.integrity import IntegrityReport
from vision_daemon.main import create_app
from vision_daemon.task_progress import TaskProgress
from vision_daemon import desktop_executor
from vision_daemon.llm_client import LLMResponse


class ReplyLLM:
    async def health(self):
        return {"online": True}

    async def complete(self, messages):
        return LLMResponse({"type": "reply", "text": "Ready."}, "{}", 30.0, 100.0)


def test_progress_metadata_and_reconnect():
    p = TaskProgress()
    p.observe({"type": "user_message", "text": "Do a task", "session_id": "work"})
    p.observe({"type": "state", "state": "executing", "tool": "file_read"})
    step = {"tool": "file_read", "status": "ok", "tier": "safe",
            "arguments": {"path": "/private"}, "result": {"secret": "private"}, "thought": "private"}
    p.observe({"type": "tool_event", "event": step})
    assert p.public_status() == {"state": "executing", "outcome": "running", "steps_done": 1}
    assert p.snapshot("work")["request"] == "Do a task"
    assert p.snapshot("other") == TaskProgress(session_id="other").snapshot("other")
    assert p.snapshot("other")["tool"] is None and p.snapshot("other")["steps"] == []
    assert "private" not in str(p.snapshot("work"))
    p.observe({"type": "reply", "text": "Stopped.", "task_status": "cancelled", "tokens_per_sec": 30.0})
    p.observe({"type": "state", "state": "idle"})
    assert p.snapshot("work")["outcome"] == "cancelled"
    assert p.snapshot("work")["steps"][0]["tool"] == "file_read"
    assert p.snapshot("work")["tokens_per_sec"] == 0.0
    p.observe({"type": "user_message", "text": "New task", "session_id": "work"})
    assert p.public_status()["steps_done"] == 0 and p.snapshot("work")["reply"] == ""


def test_mode_endpoint_same_origin_and_progress(tmp_path):
    calls = []

    async def delegate(operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True}

    cfg = replace(load_config(), data_dir=tmp_path)
    report = IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7)
    app = create_app(cfg, llm_client=ReplyLLM(), integrity_report=report, desktop_executor=delegate)
    origin = f"http://127.0.0.1:{cfg.hud.daemon_port}"
    with TestClient(app) as c:
        assert c.post("/api/desktop/normal-mode").status_code == 403
        assert c.post("/api/desktop/normal-mode", headers={"Origin": "http://evil.example"}).status_code == 403
        assert c.post("/api/desktop/normal-mode", headers={"Origin": origin}).status_code == 200
        assert calls == [("desktop_normal_mode", {})]
        assert "desktop_normal_mode" not in app.state.registry.names()
        assert c.post("/api/ask", json={"text": "What is the meaning of a test?"}).status_code == 200
        result = c.get("/api/task-progress").json()
        assert result == {"state": "idle"}
        with c.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["task_progress"]["reply"] == "Ready."
            assert hello["task_progress"]["outcome"] == "answered"


def test_executor_rejects_locked_and_invalid_operation():
    async def run():
        with patch.object(desktop_executor, "session_unlocked", return_value=False):
            assert not (await desktop_executor.execute_operation("desktop_normal_mode", {}))["ok"]
        with patch.object(desktop_executor, "session_unlocked", return_value=True), \
                patch.object(desktop_executor, "resolve_desktop_env", return_value=({}, True)), \
                patch.object(desktop_executor.subprocess, "run") as proc:
            assert not (await desktop_executor.execute_operation("desktop_normal_mode", {"mode": "bad"}))["ok"]
            proc.assert_not_called()
            proc.return_value = subprocess.CompletedProcess([], 0)
            assert (await desktop_executor.execute_operation("desktop_normal_mode", {}))["ok"]
            assert proc.call_args.args[0] == ["/usr/local/bin/vision-mode", "normal"]
    asyncio.run(run())


def test_native_normal_switch_preserves_apps_and_persists(tmp_path):
    path = Path(__file__).resolve().parents[2] / "iso/includes.chroot/usr/local/bin/vision-mode"
    mock = tmp_path / "wlrctl"
    mock.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MODE_TEST_LOG"\nexit 0\n')
    mock.chmod(0o700)
    log = tmp_path / "calls"
    env = {**os.environ, "PATH": str(tmp_path) + ":" + os.environ["PATH"],
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "MODE_TEST_LOG": str(log)}
    subprocess.run(["sh", str(path), "normal"], env=env, check=True)
    assert (tmp_path / "config/vision-desktop/mode").read_text().strip() == "normal"
    calls = log.read_text()
    assert "toplevel minimize app_id:vision-hud" in calls
    assert "close" not in calls and "kill" not in calls
    subprocess.run(["sh", str(path), "ai"], env=env, check=True)
    assert "toplevel focus app_id:vision-hud" in log.read_text()
    assert (tmp_path / "config/vision-desktop/mode").read_text().strip() == "ai"


def test_switch_normal_during_running_task_preserves_execution(tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    entered, release = threading.Event(), threading.Event()

    class SlowLLM(ReplyLLM):
        async def complete(self, messages):
            entered.set()
            await asyncio.to_thread(release.wait, 5)
            return await super().complete(messages)

    async def delegate(operation, arguments):
        assert operation == "desktop_normal_mode" and not arguments
        return {"ok": True}

    cfg = replace(load_config(), data_dir=tmp_path)
    app = create_app(cfg, llm_client=SlowLLM(), integrity_report=IntegrityReport(
        True, True, "manifest.sha256", "a" * 64, 7), desktop_executor=delegate)
    origin = f"http://127.0.0.1:{cfg.hud.daemon_port}"
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/ask", json={"text": "Explain a general abstract concept."})
        try:
            assert entered.wait(3)
            assert client.get("/api/task-progress").json()["state"] == "thinking"
            assert client.post("/api/desktop/normal-mode", headers={"Origin": origin}).status_code == 200
            assert not pending.done()  # Switching modes must not cancel a task.
            with client.websocket_connect("/ws") as ws:
                assert ws.receive_json()["task_progress"]["outcome"] == "running"
        finally:
            release.set()
        assert pending.result(timeout=5).json()["ok"]
        assert client.get("/api/task-progress").json() == {"state": "idle"}
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["task_progress"]["outcome"] == "answered"


def test_hud_matching_falls_back_to_chromium_id(tmp_path):
    path = Path(__file__).resolve().parents[2] / "iso/includes.chroot/usr/local/bin/vision-mode"
    mock = tmp_path / "wlrctl"
    mock.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MODE_TEST_LOG"\ncase "$*" in\n*"app_id:vision-hud"*) exit 1;;\n*) exit 0;;\nesac\n')
    mock.chmod(0o700)
    log = tmp_path / "calls"
    env = {**os.environ, "PATH": str(tmp_path) + ":" + os.environ["PATH"],
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "MODE_TEST_LOG": str(log)}
    subprocess.run(["sh", str(path), "normal"], env=env, check=True)
    subprocess.run(["sh", str(path), "ai"], env=env, check=True)
    calls = log.read_text().splitlines()
    assert "toplevel minimize app_id:chrome-127.0.0.1__-Default" in calls
    assert "toplevel focus app_id:chrome-127.0.0.1__-Default" in calls
    assert all(line.count("app_id:") == 1 for line in calls)


def test_scoped_progress_broadcast():
    from unittest.mock import AsyncMock
    from vision_daemon.main import ConnectionManager
    async def run():
        manager = ConnectionManager()
        a, b = AsyncMock(), AsyncMock()
        await manager.connect(a, "one")
        await manager.connect(b, "two")
        await manager.broadcast({"type": "tool_event"}, session_id="one")
        a.send_json.assert_awaited_once()
        b.send_json.assert_not_awaited()
        await manager.broadcast({"type": "system_stats"})
        b.send_json.assert_awaited_once()
    asyncio.run(run())


def test_state_only_event_stream(tmp_path):
    from unittest.mock import AsyncMock
    cfg = replace(load_config(), data_dir=tmp_path)
    app = create_app(cfg, llm_client=ReplyLLM(), integrity_report=IntegrityReport(
        True, True, "manifest.sha256", "a" * 64, 7))
    async def run():
        route = next(r.endpoint for r in app.routes if r.path == "/api/task-status-stream")
        req = AsyncMock()
        req.is_disconnected.return_value = False
        response = await route(req)
        assert await anext(response.body_iterator) == "data: idle\n\n"
        await response.body_iterator.aclose()
    asyncio.run(run())


def test_timing_snapshot_is_session_scoped_and_cleared_on_new_task(tmp_path):
    from test_agent_and_api import _make_app
    app = _make_app(tmp_path, [])
    async def complete(messages):
        return LLMResponse({"type": "reply", "text": "Timed."}, "{}", 25.0, 314.2, 102.5)
    app.state.agent.llm.complete = complete
    timing = {"first_content_ms": 102.5, "stream_ms": 314.2}
    with TestClient(app) as client:
        with client.websocket_connect("/ws?session_id=work") as ws:
            assert ws.receive_json()["task_progress"]["inference_timing"] is None
            ws.send_json({"type":"ask", "text":"Explain a complex idea."})
            while True:
                event = ws.receive_json()
                if event["type"] == "reply":
                    break
            assert event["inference_timing"] == timing
        with client.websocket_connect("/ws?session_id=other") as other:
            snapshot = other.receive_json()["task_progress"]
            assert snapshot["inference_timing"] is None
            assert snapshot["tokens_per_sec"] == 0.0
        with client.websocket_connect("/ws?session_id=work") as same:
            snapshot = same.receive_json()["task_progress"]
            assert snapshot["inference_timing"] == timing
            assert snapshot["tokens_per_sec"] == 25.0

    progress = TaskProgress()
    progress.observe({"type":"user_message", "session_id":"work"})
    progress.observe({"type":"reply", "session_id":"work", "inference_timing":{**timing,"private":"never copy"}, "tokens_per_sec":25.0})
    assert progress.snapshot("work")["inference_timing"] == timing
    assert progress.snapshot("work")["tokens_per_sec"] == 25.0
    assert progress.snapshot("other")["inference_timing"] is None
    progress.observe({"type":"user_message", "session_id":"work"})
    assert progress.snapshot("work")["inference_timing"] is None
    assert progress.snapshot("work")["tokens_per_sec"] == 0.0
    progress.observe({"type":"reply", "session_id":"work", "task_status":"cancelled", "inference_timing":timing,
                      "tokens_per_sec":25.0})
    assert progress.snapshot("work")["inference_timing"] is None
    assert progress.snapshot("work")["tokens_per_sec"] == 0.0
    for bad in [dict(first_content_ms=400,stream_ms=10), dict(first_content_ms=False,stream_ms=10),
                dict(first_content_ms=float("nan"),stream_ms=10), dict(first_content_ms=1,stream_ms=float("inf"))]:
        progress.observe({"type":"reply","session_id":"work","inference_timing":bad})
        assert progress.snapshot("work")["inference_timing"] is None
