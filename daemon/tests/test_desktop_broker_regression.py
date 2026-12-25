"""Regression coverage for acknowledged desktop operations and failure propagation."""
import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from vision_daemon.config import load_config
from vision_daemon.desktop_broker import DesktopBroker
from vision_daemon.desktop_executor import execute_operation
from vision_daemon.integrity import IntegrityReport
from vision_daemon.llm_client import LLMResponse
from vision_daemon.main import create_app


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.broker = DesktopBroker(Path(self.tmp.name) / "desktop.sock")
        try:
            await self.broker.start()
        except PermissionError:
            self.tmp.cleanup()
            self.skipTest("Host does not permit AF_UNIX sockets")

    async def asyncTearDown(self):
        await self.broker.close()
        self.tmp.cleanup()

    async def connect(self):
        reader, writer = await asyncio.open_unix_connection(str(self.broker.path))
        for _ in range(100):
            if self.broker.peer:
                break
            await asyncio.sleep(.01)
        return reader, writer

    async def test_actual_socket_correlates_each_result(self):
        with patch("vision_daemon.desktop_broker.active_local_uid", return_value=os.getuid()):
            reader, writer = await self.connect()
            async def respond():
                for name in ("app_launch", "system_volume"):
                    req = json.loads(await reader.readline())
                    self.assertEqual(req["operation"], name)
                    writer.write(json.dumps({"id": req["id"], "result": {"ok": True, "operation": name}}).encode() + b"\n")
                    await writer.drain()
            responder = asyncio.create_task(respond())
            self.assertEqual((await self.broker.execute("app_launch", {"app": "terminal"}))["operation"], "app_launch")
            self.assertEqual((await self.broker.execute("system_volume", {}))["operation"], "system_volume")
            await responder
            writer.close()
            await writer.wait_closed()

    async def test_inactive_uid_denied(self):
        with patch("vision_daemon.desktop_broker.active_local_uid", return_value=os.getuid()+1):
            reader, writer = await asyncio.open_unix_connection(str(self.broker.path))
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            self.assertFalse((await self.broker.execute("app_launch", {}))["ok"])
            writer.close()
            await writer.wait_closed()

    async def test_mismatched_result_rejected(self):
        with patch("vision_daemon.desktop_broker.active_local_uid", return_value=os.getuid()):
            reader, writer = await self.connect()
            async def respond():
                await reader.readline()
                writer.write(b'{"id":"wrong","result":{"ok":true}}\n')
                await writer.drain()
            responder = asyncio.create_task(respond())
            result = await self.broker.execute("app_launch", {})
            self.assertFalse(result["ok"])
            self.assertIn("not retried", result["error"])
            await responder
            writer.close()
            await writer.wait_closed()

class SimulatedTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_protocol_reports_each_result(self):
        broker = DesktopBroker()
        reader = asyncio.StreamReader()
        writer = MagicMock()
        writer.is_closing.return_value = False
        writer.drain = AsyncMock()
        def write(packet):
            req = json.loads(packet)
            reader.feed_data(json.dumps({"id": req["id"], "result": {"ok": True, "operation": req["operation"]}}).encode() + b"\n")
        writer.write.side_effect = write
        broker.peer = (1234, reader, writer)
        with patch("vision_daemon.desktop_broker.active_local_uid", return_value=1234):
            for op in ("app_launch", "system_volume"):
                self.assertEqual((await broker.execute(op, {}))["operation"], op)
        with patch("vision_daemon.desktop_broker.active_local_uid", return_value=1235):
            self.assertFalse((await broker.execute("app_launch", {}))["ok"])
        writer.close.assert_called_once()

    async def test_executor_rejects_untyped_operations(self):
        with patch("vision_daemon.desktop_executor.session_unlocked", return_value=True), patch("vision_daemon.desktop_executor.resolve_desktop_env", return_value=({}, True)):
            for operation, arguments in [
                ("shell_exec", {"command": "id"}),
                ("app_launch", {"app": "terminal", "argv": ["sh"]}),
                ("app_launch", {"app": "not_allowlisted"}),
                ("system_volume", {"action": "set", "level": 500}),
                ("package_install", {"app": "x", "apt_pkg": "invalid;arg", "flatpak_id": ""}),
            ]:
                self.assertFalse((await execute_operation(operation, arguments))["ok"], operation)
        with patch("vision_daemon.desktop_executor.session_unlocked", return_value=False):
            self.assertFalse((await execute_operation("app_launch", {"app": "terminal"}))["ok"])


class ScriptedLLM:
    def __init__(self, plan):
        self.plan = list(plan)
    async def health(self):
        return {"online": True}
    async def complete(self, messages):
        env = self.plan.pop(0)
        return LLMResponse(envelope=env, raw_text=json.dumps(env), tokens_per_sec=20, latency_ms=1)


class ExecutionTests(unittest.TestCase):
    def run_plan(self, fail=False, prompt="Please perform the two requested desktop actions", fail_on=None):
        plan = [
            {"type": "tool_call", "name": "app_launch", "arguments": {"app": "terminal"}},
            {"type": "tool_call", "name": "app_launch", "arguments": {"app": "browser"}},
            {"type": "reply", "text": "Opened both."},
        ]
        calls = []
        async def executor(operation, arguments):
            calls.append((operation, arguments))
            return {"ok": False, "error": "No active desktop"} if fail or len(calls) == fail_on else {"ok": True, "launched": arguments["app"]}
        with tempfile.TemporaryDirectory() as tmp:
            config = replace(load_config(), data_dir=Path(tmp))
            report = IntegrityReport(True, True, "manifest.sha256", "a"*64, 7)
            app = create_app(config, llm_client=ScriptedLLM([] if prompt.startswith("open terminal") else plan), integrity_report=report, desktop_executor=executor)
            with TestClient(app) as client:
                data = client.post("/api/ask", json={"text": prompt, "source": "voice"}).json()
        return data, calls

    def test_two_actions_acknowledged_in_order(self):
        data, calls = self.run_plan()
        self.assertEqual(calls, [("app_launch", {"app": "terminal"}), ("app_launch", {"app": "browser"})])
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["task_status"], "completed")
        self.assertNotIn("desktop_delegate", data)

    def test_first_failed_action_stops_next(self):
        data, calls = self.run_plan(fail=True)
        self.assertEqual(len(calls), 1)
        self.assertFalse(data["ok"], data)
        self.assertEqual(data["task_status"], "failed")
        self.assertIn("No active desktop", data["reply"])

    def test_immediate_app_failure_is_not_success(self):
        from vision_daemon.tools.apps import _app_launch
        with patch("vision_daemon.tools.apps.shutil.which", return_value="/usr/bin/foot"), patch("vision_daemon.tools.apps.resolve_desktop_env", return_value=({}, True)), patch("vision_daemon.tools.apps.subprocess.Popen") as popen, patch("vision_daemon.tools.apps.time.sleep"):
            popen.return_value.poll.return_value = 1
            self.assertFalse(_app_launch({"app": "terminal"}, None)["ok"])


    def test_natural_compound_command_without_llm(self):
        data, calls = self.run_plan(prompt="open terminal and browser")
        self.assertEqual(len(calls), 2)
        self.assertTrue(data["ok"], data)
        self.assertIn("terminal", data["reply"])
        self.assertIn("browser", data["reply"])

    def test_natural_compound_reports_partial_result(self):
        data, calls = self.run_plan(prompt="open terminal and browser", fail_on=2)
        self.assertEqual(len(calls), 2)
        self.assertFalse(data["ok"], data)
        self.assertEqual(data["task_status"], "partial")


    def test_large_file_read_is_bounded(self):
        from vision_daemon.tools.files import _file_read, MAX_READ_BYTES
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "large.txt"
            target.write_bytes(b"x" * (MAX_READ_BYTES + 20))
            with patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded read")):
                result = _file_read({"path": str(target)}, None)
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["content"]), MAX_READ_BYTES)


    def test_hud_mute_blocks_voice_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = replace(load_config(), data_dir=Path(tmp))
            report = IntegrityReport(True, True, "manifest.sha256", "a"*64, 7)
            def new_app():
                return create_app(config, llm_client=ScriptedLLM([]), integrity_report=report)
            with TestClient(new_app()) as client:
                self.assertFalse(client.get("/api/voice/control").json()["muted"])
                with client.websocket_connect("/ws") as ws:
                    ws.receive_json()
                    ws.send_json({"type": "voice_mute", "muted": True})
                    for _ in range(10):
                        event = ws.receive_json()
                        if event.get("type") == "voice_state" and event.get("muted"):
                            break
                    else:
                        self.fail("Mute acknowledgement missing")
                    self.assertTrue(client.get("/api/voice/control").json()["muted"])
                    denied = client.post("/api/ask", json={"text": "open terminal", "source": "voice"})
                    self.assertEqual(denied.status_code, 409)
            with TestClient(new_app()) as client:
                self.assertTrue(client.get("/api/voice/control").json()["muted"])
                with client.websocket_connect("/ws") as ws:
                    self.assertTrue(ws.receive_json()["voice"]["muted"])
                    ws.send_json({"type": "voice_mute", "muted": False})
                    for _ in range(10):
                        event = ws.receive_json()
                        if event.get("type") == "voice_state" and event.get("muted") is False:
                            break
                    else:
                        self.fail("Unmute acknowledgement missing")
                self.assertFalse(client.get("/api/voice/control").json()["muted"])
                # DNS rebinding / untrusted Host does not reach the local API.
                self.assertEqual(client.get("/api/voice/control", headers={"Host": "evil.example"}).status_code, 403)
                for available in (False, True):
                    response = client.post("/api/voice/event", json={"state": "idle", "audio_available": available})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(client.app.state.voice_status["audio_available"], available)

    def test_voice_recognition_events_do_not_change_agent_task_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = replace(load_config(), data_dir=Path(tmp))
            report = IntegrityReport(True, True, "manifest.sha256", "a"*64, 7)
            app = create_app(config, llm_client=ScriptedLLM([]), integrity_report=report)
            with TestClient(app) as client, client.websocket_connect("/ws") as ws:
                ws.receive_json()
                for state in ("transcribing", "thinking", "mic_overloaded"):
                    response = client.post("/api/voice/event", json={
                        "state": state, "message": "Voice diagnostic", "audio_available": True})
                    self.assertEqual(response.status_code, 200)
                observed = []
                for _ in range(15):
                    message = ws.receive_json()
                    self.assertNotEqual(message.get("type"), "state")
                    if message.get("type") == "voice_state":
                        observed.append(message.get("state"))
                    if len(observed) == 3:
                        break
                self.assertEqual(observed, ["transcribing", "thinking", "mic_overloaded"])
                self.assertEqual(client.app.state.voice_status["message"], "Voice diagnostic")
