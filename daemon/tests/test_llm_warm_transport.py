"""Actual local transport + assistant entry points; synthetic SSE, no model or devices."""
import asyncio
from contextlib import suppress
from dataclasses import replace
import json
import time

import httpx
import pytest

from test_llm_streaming import event
from vision_daemon.config import load_config
from vision_daemon.integrity import IntegrityReport
from vision_daemon.llm_client import LlamaServerClient
from vision_daemon.main import create_app


class KeepaliveModel:
    def __init__(self):
        self.connections = 0
        self.requests = []
        self.writers = set()
        self.hold_started = asyncio.Event()
        self.hold_disconnected = asyncio.Event()

    async def handler(self, reader, writer):
        self.connections += 1
        connection_id = self.connections
        self.writers.add(writer)
        try:
            while True:
                headers = await reader.readuntil(b"\r\n\r\n")
                rows = headers.decode("ascii").split("\r\n")
                method, path, _ = rows[0].split()
                fields = dict(line.split(":", 1) for line in rows[1:] if ":" in line)
                fields = {key.lower(): val.strip() for key, val in fields.items()}
                body = await reader.readexactly(int(fields.get("content-length", "0")))
                request = json.loads(body) if body else {}
                self.requests.append((connection_id, path, fields.get("cookie"), request))
                if method == "GET" and path == "/health":
                    response = b'{"status":"ok"}'
                    kind = "application/json"
                else:
                    assert path == "/v1/chat/completions"
                    text = request["messages"][-1]["content"]
                    kind = "text/event-stream"
                    if "heldfixture" in text:
                        partial = event('{"type":"reply","text":"NEVER_VISIBLE_PARTIAL')
                        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                                     b"Transfer-Encoding: chunked\r\nSet-Cookie: fixture=private\r\n\r\n"
                                     + f"{len(partial):x}\r\n".encode() + partial + b"\r\n")
                        await writer.drain()
                        self.hold_started.set()
                        assert await reader.read(1) == b""
                        self.hold_disconnected.set()
                        return
                    if "badfixture" in text:
                        response = event('{"type":"reply","text":"invalid"}')  # no valid terminal frames
                    else:
                        response = (event('{"type":"reply","text":"Fresh reply."}', finish="stop",
                                          timings={"predicted_per_second": 18.6}) + b"data: [DONE]\n\n")
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {len(response)}\r\n"
                             "Connection: keep-alive\r\nSet-Cookie: fixture=private\r\n\r\n".encode() + response)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            self.writers.discard(writer)

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handler, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *_):
        self.server.close()
        await self.server.wait_closed()
        for writer in list(self.writers):
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()


@pytest.mark.asyncio
async def test_warm_requests_reuse_bounded_clients_and_recover_after_interruption(tmp_path):
    async with KeepaliveModel() as fixture:
        cfg = load_config()
        cfg = replace(cfg, data_dir=tmp_path,
                      model=replace(cfg.model, port=fixture.server.sockets[0].getsockname()[1]))
        llm = LlamaServerClient(cfg)
        app = create_app(cfg, llm_client=llm, integrity_report=IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7))

        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as api:
            for i in range(4):
                result = (await api.post("/api/ask", json={"text": f"Explain a warm concept {i}",
                                                           "session_id": f"session-{i}"})).json()
                assert result["reply"] == "Fresh reply."
                assert result["tokens_per_sec"] == 18.6
                assert result["inference_timing"]["stream_ms"] >= result["inference_timing"]["first_content_ms"]
                assert (await api.get("/api/status")).json()["model"]["online"] is True
                if i == 0:
                    generation_http, health_http = llm._generation_http, llm._health_http
                    assert generation_http is not health_http
                assert llm._generation_http is generation_http
                assert llm._health_http is health_http
            # Fully consumed health responses reuse one connection for all
            # four checks. Generation transport may close streams at DONE
            # and must never wait for untrusted trailing bytes just to reuse.
            assert len({c for c, path, _, _ in fixture.requests if path == "/health"}) == 1
            generation_ids = {c for c, path, _, _ in fixture.requests if path != "/health"}
            print(f"Warm 4 model requests: one generation client, {len(generation_ids)} TCP connections")

            # Simulate model restart/closed keepalive sockets. The same
            # logical health pool reconnects without replaying a generation.
            for writer in list(fixture.writers):
                writer.close()
                with suppress(ConnectionError):
                    await writer.wait_closed()
            assert (await api.get("/api/status")).json()["model"]["online"] is True
            assert llm._health_http is health_http
            assert len({c for c, path, _, _ in fixture.requests if path == "/health"}) == 2

            held = await api.post("/api/voice/tasks", json={"text": "Explain heldfixture"})
            assert held.status_code == 202
            held_id = held.json()["task_id"]
            await asyncio.wait_for(fixture.hold_started.wait(), 2)
            # A single in-flight generation occupies the sole model stream
            # connection but cannot block independent health/status polling.
            status = await asyncio.wait_for(api.get("/api/status"), 2)
            assert status.json()["model"]["online"] is True
            assert (await api.post("/api/cancel")).json()["ok"]
            await asyncio.wait_for(fixture.hold_disconnected.wait(), 2)
            async with asyncio.timeout(3):
                while True:
                    held_result = (await api.get(f"/api/voice/tasks/{held_id}")).json()
                    if held_result["state"] == "finished":
                        break
                    await asyncio.sleep(.01)
            assert held_result["result"]["task_status"] == "cancelled"
            assert "NEVER_VISIBLE_PARTIAL" not in str(held_result)
            assert held_result["result"]["inference_timing"] is None

            bad = (await api.post("/api/ask", json={"text":"Explain badfixture"})).json()
            assert bad["task_status"] == "failed" and bad["inference_timing"] is None
            # Neither cancellation nor malformed output poisons the pool or
            # creates an automatic replay; the explicit next request succeeds.
            fresh = (await api.post("/api/ask", json={"text":"Explain a fresh topic"})).json()
            assert fresh["reply"] == "Fresh reply."
            assert llm._generation_http is generation_http
            assert all(cookie is None for _, _, cookie, _ in fixture.requests)
            generation_requests = [r for r in fixture.requests if r[1] != "/health"]
            assert len(generation_requests) == 7
            assert all(r[3]["cache_prompt"] and r[3]["stream"] for r in generation_requests)

        assert generation_http.is_closed and health_http.is_closed
        assert llm._generation_http is None and llm._health_http is None
