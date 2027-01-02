"""Exercise local HTTP SSE transport, including cancellation and malformed streams."""
import asyncio
import json
import time
from dataclasses import replace
from contextlib import suppress

import pytest

from vision_daemon.agent import TaskInterrupted, VisionAgent
from vision_daemon.config import VisionConfig
from vision_daemon.llm_client import LlamaServerClient, LLMUnavailableError


def event(delta="", finish=None, **extra):
    data = {"choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": finish}], **extra}
    return ("data: " + json.dumps(data) + "\n\n").encode()


class StreamServer:
    def __init__(self, frames, *, hold=False, gate_before=None):
        self.frames = frames
        self.hold = hold
        self.gate_before = gate_before
        self.release = asyncio.Event()
        self.disconnected = asyncio.Event()
        self.payload = None
        self.connections = set()

    async def respond(self, reader, writer):
        self.connections.add(writer)
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(int(line.split(b":", 1)[1]) for line in headers.split(b"\r\n")
                          if line.lower().startswith(b"content-length:"))
            self.payload = json.loads(await reader.readexactly(length))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
            for index, frame in enumerate(self.frames):
                if index == self.gate_before:
                    await self.release.wait()
                writer.write(frame)
                await writer.drain()
                await asyncio.sleep(.03)
            if self.hold:
                assert await reader.read(1) == b""
                self.disconnected.set()
        except ConnectionError:
            # Invalid streams may be rejected before all fixture frames are sent.
            pass
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            self.connections.discard(writer)

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.respond, "127.0.0.1", 0)
        config = VisionConfig()
        config = replace(config, model=replace(config.model, port=self.server.sockets[0].getsockname()[1]))
        self.client = LlamaServerClient(config)
        return self.client

    async def __aexit__(self, *args):
        self.release.set()
        await self.client.aclose()
        self.server.close()
        await self.server.wait_closed()
        for writer in list(self.connections):
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()


@pytest.mark.asyncio
async def test_stream_progress_precedes_validated_reply():
    observed = []
    fixture = StreamServer([
        event('{"type":"reply",'),
        event('"text":"Hello"}'),
        event(finish="stop", timings={"predicted_per_second": 12.3}),
        b"data: [DONE]\n\n",
    ])
    async with fixture as client:
        async def progress(update):
            observed.append(update)
        client.on_progress = progress
        result = await client.complete([])
    assert fixture.payload["stream"] is True
    assert result.envelope == {"type":"reply", "text":"Hello"}
    assert result.tokens_per_sec == 12.3
    assert observed
    assert set(observed[0]) == {"type", "elapsed_ms", "chunks_received"}
    assert observed[0]["elapsed_ms"] < result.latency_ms


@pytest.mark.asyncio
async def test_stop_closes_actual_http_stream_before_generation_finishes():
    # Hold a potentially actionable but incomplete envelope indefinitely.
    fixture = StreamServer([event('{"type":"tool_call","name":"file_write",')], hold=True)
    started = asyncio.Event()
    async with fixture as client:
        async def progress(_update):
            started.set()
        client.on_progress = progress
        agent = VisionAgent.__new__(VisionAgent)
        agent._cancel_event = asyncio.Event()
        task = asyncio.create_task(agent._interruptible(client.complete([])))
        await asyncio.wait_for(started.wait(), 2)
        t = time.monotonic()
        agent._cancel_event.set()
        with pytest.raises(TaskInterrupted):
            await asyncio.wait_for(task, 1)
        await asyncio.wait_for(fixture.disconnected.wait(), 1)
        elapsed = time.monotonic() - t
        print(f"Stop to local HTTP disconnect: {elapsed * 1000:.1f} ms")
        assert elapsed < 1


@pytest.mark.asyncio
@pytest.mark.parametrize("frames", [
    [event('{"type":"reply","text":"partial"}')],
    [event('{"type":"tool_call","name":"file_write","arguments":{}}', finish="length"), b"data: [DONE]\n\n"],
    [event("secret internal content", finish="stop"), b"data: [DONE]\n\n"],
    [event('{"type":"tool_call","name":"file_write","arguments":{}', finish="stop"), b"data: [DONE]\n\n"],
])
async def test_incomplete_or_invalid_stream_cannot_be_a_reply_or_tool_call(frames):
    async with StreamServer(frames) as client:
        with pytest.raises(LLMUnavailableError):
            await client.complete([])


@pytest.mark.asyncio
@pytest.mark.parametrize("frames", [
    # A syntactically valid tool request assembled after a terminal stop.
    [event('{"type":"tool_call","name":"file_write","arguments":', finish="stop"), event('{} }'), b"data: [DONE]\n\n"],
    # Ambiguous member names are never silently resolved using last-key-wins.
    [event('{"type":"reply","text":"one","text":"two"}', finish="stop"), b"data: [DONE]\n\n"],
    [event('{"type":"tool_call","name":"file_write","arguments":{"a":NaN}}', finish="stop"), b"data: [DONE]\n\n"],
    [event('{"type":"tool_call","name":"file_write","arguments":{"a":1e999}}', finish="stop"), b"data: [DONE]\n\n"],
    [event([]), event('{"type":"reply","text":"OK"}', finish="stop"), b"data: [DONE]\n\n"],
    [event(0), event('{"type":"reply","text":"OK"}', finish="stop"), b"data: [DONE]\n\n"],
    [event('{"type":"tool_call","name":"file_write","arguments":{"x":' + '[' * 1200 + '0' + ']' * 1200 + '}}', finish="stop"), b"data: [DONE]\n\n"],
])
async def test_ambiguous_or_malformed_stream_fails_closed(frames):
    async with StreamServer(frames) as client:
        with pytest.raises(LLMUnavailableError):
            await client.complete([])


@pytest.mark.asyncio
async def test_usage_only_event_after_stop_is_valid():
    async with StreamServer([
        event('{"type":"reply","text":"OK"}', finish="stop"),
        b'data: {"choices":[],"timings":{"predicted_per_second":5}}\n\n',
        b"data: [DONE]\n\n",
    ]) as client:
        result = await client.complete([])
        assert result.envelope["text"] == "OK"
        assert result.tokens_per_sec == 5


@pytest.mark.asyncio
async def test_silent_server_has_waiting_progress_and_stop_cleans_up():
    fixture = StreamServer([], hold=True)
    updates = []
    tick = asyncio.Event()
    async with fixture as client:
        async def progress(update):
            updates.append(update)
            tick.set()

        client.on_progress = progress
        task = asyncio.create_task(client.complete([]))
        try:
            await asyncio.wait_for(tick.wait(), 3)
            assert updates[0]["chunks_received"] == 0
            assert updates[0]["elapsed_ms"] >= 900
            assert set(updates[0]) == {"type", "elapsed_ms", "chunks_received"}
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await asyncio.wait_for(fixture.disconnected.wait(), 2)


@pytest.mark.asyncio
async def test_stalled_hud_does_not_hold_http_reader_or_survive_response():
    started, cleaned = asyncio.Event(), asyncio.Event()
    async with StreamServer([event('{"type":"reply",'), event('"text":"private"}', finish="stop"),
                             b"data: [DONE]\n\n"]) as client:
        async def progress(update):
            assert "private" not in str(update)
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        client.on_progress = progress
        result = await asyncio.wait_for(client.complete([]), 2)
        assert started.is_set() and cleaned.is_set()
        assert result.envelope == {"type": "reply", "text": "private"}


@pytest.mark.asyncio
async def test_validated_stream_timing_is_separate_from_decode_rate(tmp_path):
    import httpx
    from vision_daemon.config import load_config
    from vision_daemon.integrity import IntegrityReport
    from vision_daemon.main import create_app

    # A metadata-only frame must not start first-content timing. The fixture
    # spaces each frame by 30 ms, independently of decoder rate.
    fixture = StreamServer([
        event("", role="assistant"),
        event('{"type":"reply",'),
        event('"text":"Timed answer."}', finish="stop", timings={"predicted_per_second": 12.3}),
        b"data: [DONE]\n\n",
    ])
    async with fixture as local_llm:
        cfg = replace(load_config(), data_dir=tmp_path,
                      model=replace(load_config().model, port=local_llm.config.model.port))
        report = IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7)
        app = create_app(cfg, llm_client=local_llm, integrity_report=report)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://localhost") as api:
            # Actual text entry point routes through the local HTTP adapter.
            response = await api.post("/api/ask", json={"text": "Explain a difficult concept."})
            assert response.status_code == 200
            result = response.json()
            assert result["reply"] == "Timed answer."
            timing = result["inference_timing"]
            assert set(timing) == {"first_content_ms", "stream_ms"}
            assert 20 <= timing["first_content_ms"] < timing["stream_ms"]
            assert timing["stream_ms"] - timing["first_content_ms"] >= 30
            assert result["tokens_per_sec"] == 12.3
            # The shared native status endpoint exposes no timing.
            assert (await api.get("/api/task-progress")).json() == {"state": "idle"}

            voice = await api.post("/api/voice/tasks", json={"text": "Explain another difficult concept."})
            assert voice.status_code == 202
            async with asyncio.timeout(3):
                while True:
                    state = (await api.get(f"/api/voice/tasks/{voice.json()['task_id']}")).json()
                    if state["state"] == "finished":
                        break
                    await asyncio.sleep(.01)
            assert state["result"]["inference_timing"]["first_content_ms"] >= 20

            # A content chunk was received, but without the terminal stop
            # and DONE validation it must not publish a completed timing.
            fixture.frames = [event('{"type":"reply","text":"unvalidated"}')]
            failed = (await api.post("/api/ask", json={"text":"Explain a third concept."})).json()
            assert failed["task_status"] == "failed"
            assert failed["inference_timing"] is None
            assert failed["tokens_per_sec"] == 0.0


@pytest.mark.asyncio
async def test_whitespace_stream_is_still_waiting_and_timing_starts_at_real_content(tmp_path):
    import httpx
    from vision_daemon.config import load_config
    from vision_daemon.integrity import IntegrityReport
    from vision_daemon.main import create_app

    fixture = StreamServer([
        event(" \r\n\t"),
        event('{"type":"reply","text":"Validated answer."}', finish="stop",
              timings={"predicted_per_second": 12.3}),
        b"data: [DONE]\n\n",
    ], gate_before=1)
    async with fixture as local_llm:
        cfg = replace(load_config(), data_dir=tmp_path,
                      model=replace(load_config().model, port=local_llm.config.model.port))
        app = create_app(cfg, llm_client=local_llm,
                         integrity_report=IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7))
        progress = asyncio.Event()
        observed = []
        original = app.state.agent.emit

        async def capture(event):
            if event["type"] == "inference_progress":
                observed.append(event)
                progress.set()
            await original(event)

        app.state.agent.emit = capture
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            request = asyncio.create_task(api.post("/api/ask", json={"text": "Explain a difficult concept."}))
            try:
                await asyncio.wait_for(progress.wait(), 3)
                assert not request.done()
                assert observed[0]["chunks_received"] == 0
                assert observed[0]["elapsed_ms"] >= 900
                assert set(observed[0]) == {"type", "elapsed_ms", "chunks_received", "session_id"}
            finally:
                fixture.release.set()
                response = await asyncio.wait_for(request, 3)
            result = response.json()
            assert result["reply"] == "Validated answer."
            assert result["inference_timing"]["first_content_ms"] >= observed[0]["elapsed_ms"] - 1
            assert result["inference_timing"]["stream_ms"] >= result["inference_timing"]["first_content_ms"]
            assert result["tokens_per_sec"] == 12.3


@pytest.mark.asyncio
async def test_stop_during_whitespace_only_stream_closes_generation_without_reply(tmp_path):
    import httpx
    from vision_daemon.config import load_config
    from vision_daemon.integrity import IntegrityReport
    from vision_daemon.main import create_app

    fixture = StreamServer([event("   \t")], hold=True)
    async with fixture as local_llm:
        cfg = replace(load_config(), data_dir=tmp_path,
                      model=replace(load_config().model, port=local_llm.config.model.port))
        app = create_app(cfg, llm_client=local_llm,
                         integrity_report=IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7))
        tick = asyncio.Event()
        observed = []
        original = app.state.agent.emit

        async def capture(event):
            if event["type"] == "inference_progress":
                observed.append(event)
                tick.set()
            await original(event)

        app.state.agent.emit = capture
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            submitted = await api.post("/api/voice/tasks", json={"text": "Explain an unusual concept."})
            assert submitted.status_code == 202
            task_id = submitted.json()["task_id"]
            try:
                await asyncio.wait_for(tick.wait(), 3)
                assert observed[0]["chunks_received"] == 0
            finally:
                assert (await api.post("/api/cancel")).status_code == 200
                await asyncio.wait_for(fixture.disconnected.wait(), 2)
                async with asyncio.timeout(2):
                    while True:
                        state = (await api.get(f"/api/voice/tasks/{task_id}")).json()
                        if state["state"] == "finished":
                            break
                        await asyncio.sleep(.01)
            assert state["result"]["task_status"] == "cancelled"
            assert state["result"]["reply"] == "Task stopped."
            assert state["result"]["inference_timing"] is None
            assert state["result"]["tokens_per_sec"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("frames", [
    [event('{"type":"reply","text":"private"}', finish="stop",
           metadata="x" * (520 * 1024)), b"data: [DONE]\n\n"],
    [b": ignored comment\n" * 270000,
     event('{"type":"reply","text":"private"}', finish="stop"), b"data: [DONE]\n\n"],
])
async def test_oversized_noncontent_transport_is_rejected(frames):
    async with StreamServer(frames) as client:
        with pytest.raises(LLMUnavailableError, match="stream limit"):
            await client.complete([])


@pytest.mark.asyncio
@pytest.mark.parametrize("character,min_bytes", [("é", 190000), ("😀", 380000)])
async def test_long_valid_utf8_envelope_survives_stream_line_bound(character, min_bytes):
    # Nearly the existing 32K decoded-character limit. Outer JSON escapes
    # every non-ASCII character, substantially increasing raw SSE bytes.
    text = character * 32000
    raw = json.dumps({"type": "reply", "text": text}, ensure_ascii=False)
    frame = event(raw, finish="stop").replace(b"\n", b"\r\n")
    assert len(frame) > min_bytes
    async with StreamServer([frame[i:i+65533] for i in range(0, len(frame), 65533)] +
                            [b"data: [DONE]\r\n\r\n"]) as client:
        result = await client.complete([])
        assert result.envelope == {"type": "reply", "text": text}


@pytest.mark.asyncio
async def test_oversized_tool_envelope_does_not_reach_agent_approval(tmp_path):
    import httpx
    from vision_daemon.config import load_config
    from vision_daemon.integrity import IntegrityReport
    from vision_daemon.main import create_app

    envelope = '{"type":"tool_call","name":"gui_click_element","arguments":{"query":"Private fixture"}}'
    fixture = StreamServer([event(envelope, finish="stop", metadata="x" * (520 * 1024)), b"data: [DONE]\n\n"])
    async with fixture as local_llm:
        cfg = replace(load_config(), data_dir=tmp_path,
                      model=replace(load_config().model, port=local_llm.config.model.port))
        calls = []

        async def executor(operation, arguments):
            calls.append((operation, arguments))
            return {"ok": True}

        app = create_app(cfg, llm_client=local_llm, desktop_executor=executor,
                         integrity_report=IntegrityReport(True, True, "manifest.sha256", "a" * 64, 7))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
            response = await api.post("/api/ask", json={"text": "Please perform a visual action."})
            result = response.json()
            assert result["task_status"] == "failed"
            assert result["inference_timing"] is None
            assert "Private fixture" not in result["reply"]
            assert not result["steps"] and not calls
            assert (await api.get("/api/approvals")).json()["pending"] == []


@pytest.mark.asyncio
async def test_split_utf8_scalar_across_transport_chunks():
    envelope = json.dumps({"type": "reply", "text": "Fixture 😀"}, ensure_ascii=False)
    event_obj = {"choices": [{"index": 0, "delta": {"content": envelope}, "finish_reason": "stop"}]}
    frame = ("data: " + json.dumps(event_obj, ensure_ascii=False) + "\r\n\r\n").encode()
    split = frame.index("😀".encode()) + 2
    async with StreamServer([frame[:split], frame[split:], b"data: [DONE]\r\n\r\n"]) as client:
        result = await client.complete([])
        assert result.envelope == {"type": "reply", "text": "Fixture 😀"}
