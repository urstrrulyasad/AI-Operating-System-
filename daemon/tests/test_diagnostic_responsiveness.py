"""Blocked read-only HUD refreshes must not delay the actual assistant stop path."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from test_agent_and_api import _make_app
from vision_daemon.main import _SnapshotReader


@pytest.mark.asyncio
async def test_cancelled_snapshot_waiter_does_not_spawn_duplicate_worker_or_cache():
    started, release = threading.Event(), threading.Event()
    calls = []

    def read():
        calls.append(len(calls) + 1)
        started.set()
        assert release.wait(3)
        return calls[-1]

    reader = _SnapshotReader(read)
    first = asyncio.create_task(reader.get())
    try:
        assert await asyncio.to_thread(started.wait, 1)
        second = asyncio.create_task(reader.get())
        await asyncio.sleep(.01)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        third = asyncio.create_task(reader.get())
        await asyncio.sleep(.02)
        assert calls == [1]
        release.set()
        assert await asyncio.gather(second, third) == [1, 1]
        assert await reader.get() == 2
        assert calls == [1, 2]
    finally:
        release.set()


def test_hud_stop_remains_responsive_during_blocked_status_and_audit(tmp_path):
    app = _make_app(tmp_path, [])
    inference_started = threading.Event()
    blocked, release = threading.Event(), threading.Event()
    stats_started, audit_started = threading.Event(), threading.Event()
    stats_calls, audit_calls = [], []
    real_snapshot = app.state.memory.audit_snapshot

    async def complete(_messages):
        inference_started.set()
        await asyncio.Event().wait()
        raise AssertionError("Stop must interrupt generation")

    app.state.agent.llm.complete = complete
    app.state.registry.execute = AsyncMock(side_effect=AssertionError("Tool must not execute without approval"))

    def sample():
        if blocked.is_set():
            stats_calls.append(time.monotonic())
            stats_started.set()
            assert release.wait(8), "Fixture did not release telemetry probe"
        return {"ok": True, "cpu_percent": 10}

    def verify(*, limit):
        if blocked.is_set():
            audit_calls.append(time.monotonic())
            audit_started.set()
            assert release.wait(8), "Fixture did not release audit probe"
        return real_snapshot(limit=limit)

    with (
        patch("vision_daemon.main.collect_system_stats", side_effect=sample),
        patch.object(app.state.memory, "audit_snapshot", side_effect=verify),
        TestClient(app) as client,
        client.websocket_connect("/ws") as hud,
        ThreadPoolExecutor(max_workers=4) as requests,
    ):
        assert hud.receive_json()["type"] == "hello"
        response = client.post("/api/voice/tasks", json={"text": "Explain a complicated topic"})
        assert response.status_code == 202
        key = response.json()["task_id"]
        assert inference_started.wait(2)
        blocked.set()
        pending = [requests.submit(client.get, "/api/status") for _ in range(3)]
        pending.append(requests.submit(client.get, "/api/audit?limit=1"))
        # The watchdog allows the regression to exit instead of deadlocking
        # on old synchronous I/O. The stop reply must arrive before release.
        watchdog = threading.Timer(5, release.set)
        watchdog.start()
        try:
            assert stats_started.wait(2) and audit_started.wait(2)
            start = time.monotonic()
            hud.send_json({"type": "cancel"})
            while True:
                event = hud.receive_json()
                if event["type"] == "reply":
                    break
            elapsed_ms = (time.monotonic() - start) * 1000
            assert event["task_status"] == "cancelled"
            assert event["tokens_per_sec"] == 0.0 and event["inference_timing"] is None
            assert not release.is_set(), "Stop waited for unrelated diagnostics to finish"
            assert all(not future.done() for future in pending)
            # Verification and sensor sampling are each single-flight even
            # with concurrent HUD/status/audit refreshes.
            assert len(stats_calls) == len(audit_calls) == 1
            def finished(task_id):
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    state = client.get(f"/api/voice/tasks/{task_id}").json()
                    if state["state"] == "finished":
                        return state["result"]
                    time.sleep(.01)
                raise AssertionError("Voice task did not finish")

            assert finished(key)["task_status"] == "cancelled"
            print(f"HUD cancel-to-reply while two diagnostic reads held: {elapsed_ms:.1f} ms")

            # A subsequent confirm-tier action still requests explicit
            # approval, rather than silently executing under load.
            response = client.post("/api/voice/tasks", json={"text": "Turn off wifi"})
            assert response.status_code == 202
            while True:
                event = hud.receive_json()
                if event["type"] == "approval_request":
                    break
            approval = event["approval"]
            assert approval["tool_name"] == "network_toggle"
            assert approval["arguments"] == {"kind": "wifi", "enabled": False}
            app.state.registry.execute.assert_not_awaited()
            hud.send_json({"type":"approval","approval_id":approval["approval_id"],"approved":False})
            result = finished(response.json()["task_id"])
            assert not result["ok"] and result["task_status"] == "failed"
            app.state.registry.execute.assert_not_awaited()
            assert not release.is_set(), "Approval path stalled behind a diagnostic read"
        finally:
            blocked.clear()
            release.set()
            watchdog.cancel()
        responses = [future.result(timeout=3) for future in pending]
        assert all(r.status_code == 200 for r in responses)
        for r in responses[:3]:
            assert r.json()["stats"]["cpu_percent"] == 10
            assert r.json()["audit_chain_valid"] is True
        assert responses[3].json()["chain_valid"] is True
        assert len(responses[3].json()["entries"]) == 1



def test_audit_endpoint_snapshot_remains_consistent_during_real_append(tmp_path):
    app = _make_app(tmp_path, [])
    memory = app.state.memory
    owner = threading.get_ident()
    started, release = threading.Event(), threading.Event()
    real_hash = memory._compute_entry_hash

    def delayed_hash(*args):
        if threading.get_ident() != owner and not started.is_set():
            # Snapshot reader has fetched rows before hashing. Pause that
            # worker while a concurrent normal writer appends a real entry.
            started.set()
            assert release.wait(5)
        return real_hash(*args)

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        before = client.get("/api/audit?limit=200").json()
        assert before["chain_valid"] and before["total_entries"] == len(before["entries"])
        with patch.object(memory, "_compute_entry_hash", side_effect=delayed_hash):
            in_flight = pool.submit(client.get, "/api/audit?limit=200")
            try:
                assert started.wait(2)
                memory.record_audit("concurrent", {}, decision="accepted")
            finally:
                release.set()
            snapshot = in_flight.result(timeout=3).json()
            assert snapshot == before, "Unverified row leaked into the prior snapshot"
            fresh = client.get("/api/audit?limit=200").json()
            assert fresh["chain_valid"] and fresh["total_entries"] == before["total_entries"] + 1
            assert fresh["entries"][0]["event_type"] == "concurrent"
            assert fresh["entries"][1:] == before["entries"]


def test_corrupt_audit_payload_cannot_crash_status_or_appear_verified(tmp_path):
    app = _make_app(tmp_path, [])
    with patch("vision_daemon.main.collect_system_stats", return_value={"ok":True}), TestClient(app) as client:
        with app.state.memory._connect() as conn:
            conn.execute("UPDATE audit_log SET payload_json=? WHERE id=1", ("not JSON",))
        status = client.get("/api/status")
        assert status.status_code == 200 and status.json()["audit_chain_valid"] is False
        audit = client.get("/api/audit")
        assert audit.status_code == 200 and audit.json()["chain_valid"] is False
        assert audit.json()["entries"][-1]["payload"] == {"error":"Malformed audit payload"}
