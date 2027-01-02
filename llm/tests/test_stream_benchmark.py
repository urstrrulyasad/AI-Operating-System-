"""Synthetic local transport fixtures; no model startup or external services."""
import io
import json
import signal
import sys
import time

import pytest

from test_cpu_and_benchmark import load


def event(delta=None, finish=None, **extra):
    body = {"choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **extra}
    return b"data: " + json.dumps(body).encode() + b"\n\n"


DONE = b"data: [DONE]\n\n"
VALID = (b": keepalive\n\n" + event({"role": "assistant"})
         + event({"content": "  ", "reasoning_content": "private synthetic reasoning"})
         + event({"content": "private synthetic response"})
         + event(finish="length") + DONE)


class Response(io.BytesIO):
    def __init__(self, body, status=200, kind="text/event-stream"):
        super().__init__(body)
        self.status = status
        self.kind = kind

    def getheader(self, name, default=None):
        return self.kind if name == "Content-Type" else default


def fixture(monkeypatch, module, responses):
    requests, connections = [], []

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 8081)
            assert timeout <= 90
            connections.append(self)
            self.closed = False

        def request(self, method, path, body=None, headers=None):
            requests.append((method, path, body, headers))

        def getresponse(self):
            return next(responses)

        def close(self):
            self.closed = True

    monkeypatch.setattr(module.http.client, "HTTPConnection", Connection)
    return requests, connections


def test_streaming_cli_only_reports_timings(monkeypatch, capsys):
    b = load("benchmark_runtime")
    responses = iter([Response(b'{"status":"ok"}', kind="application/json"),
                      Response(b'{"data":[{"id":"private-local-model"}]}', kind="application/json"),
                      Response(VALID), Response(VALID)])
    requests, connections = fixture(monkeypatch, b, responses)
    monkeypatch.setattr(sys, "argv", ["vision-benchmark", "--stream-timing", "--runs", "1", "--tokens", "32"])
    b.main()
    captured = capsys.readouterr()
    assert not captured.err
    report = json.loads(captured.out)
    assert report["warmup_discarded"] and len(report["runs"]) == 1
    assert set(report["runs"][0]) == {"first_nonblank_content_ms", "stream_complete_ms", "finish_reason"}
    assert report["runs"][0]["finish_reason"] == "length"
    assert 0 <= report["median_first_nonblank_content_ms"] <= report["median_stream_complete_ms"]
    assert "excludes assistant validation, tools, HUD and speech" in report["scope"]
    assert "private" not in captured.out and "List fifteen" not in captured.out
    assert [r[1] for r in requests] == ["/health", "/v1/models", "/v1/chat/completions", "/v1/chat/completions"]
    assert all(json.loads(r[2])["stream"] is True for r in requests[2:])
    assert all(c.closed for c in connections)


def test_ignores_blank_and_reasoning_events(monkeypatch):
    b = load("benchmark_runtime")

    class TimedResponse(Response):
        def readline(self, size):
            clock[0] += .010
            return super().readline(size)

    clock = [1.]
    monkeypatch.setattr(b.time, "perf_counter", lambda: clock[0])
    fixture(monkeypatch, b, iter([TimedResponse(VALID)]))
    row = b._measure_stream({"stream": True})
    # Comment, role-only and whitespace/reasoning frames precede first text.
    assert row["first_nonblank_content_ms"] == pytest.approx(80)
    assert row["stream_complete_ms"] == pytest.approx(120)


@pytest.mark.parametrize("body", [
    DONE,
    event({"content": "private"}) + DONE,
    event({"content": "private"}) + event(finish="stop"),
    event({"reasoning_content": "private"}) + event(finish="stop") + DONE,
    event({"content": ["invalid"]}) + event(finish="stop") + DONE,
    event({"role": "user", "content": "private"}) + event(finish="stop") + DONE,
    event({"tool_calls": []}) + event(finish="stop") + DONE,
    event({"content": "private"}) + event(finish="tool_calls") + DONE,
    event({"content": "private"}) + event(finish="stop") + event({"content": "later"}) + DONE,
    b'data: {"choices": [], " choices": 1, "choices": []}\n\n' + DONE,
    b'data: {"choices": NaN}\n\n' + DONE,
    b'data: {"error": "private exception"}\n\n',
    b'data: \xff\n\n',
    b'data: ' + b"x" * (65 * 1024) + b"\n\n",
    (b":" + b"x" * 1024 + b"\n") * 260 + VALID,
    event({"content": "private"}) + event(finish="stop") + b"data: [DONE]\n",
])
def test_invalid_or_incomplete_stream_fails_without_content(monkeypatch, body):
    b = load("benchmark_runtime")
    _, connections = fixture(monkeypatch, b, iter([Response(body)]))
    with pytest.raises(RuntimeError, match="no measurement reported") as exc:
        b._measure_stream({"stream": True})
    assert "private" not in str(exc.value)
    assert all(c.closed for c in connections)


def test_no_redirect_or_non_stream(monkeypatch):
    b = load("benchmark_runtime")
    requests, connections = fixture(monkeypatch, b, iter([Response(b"private", status=302)]))
    with pytest.raises(RuntimeError, match="no measurement reported"):
        b._measure_stream({"stream": True})
    assert len(requests) == 1 and connections[0].closed
    fixture(monkeypatch, b, iter([Response(VALID, kind="application/json")]))
    with pytest.raises(RuntimeError, match="no measurement reported"):
        b._measure_stream({"stream": True})


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="Linux CLI wall timer required")
def test_wall_deadline_interrupts_slow_reader(monkeypatch):
    b = load("benchmark_runtime")

    class SlowResponse(Response):
        def readline(self, size):
            time.sleep(2)
            return super().readline(size)

    _, connections = fixture(monkeypatch, b, iter([SlowResponse(VALID)]))
    before = time.monotonic()
    with pytest.raises(RuntimeError, match="no measurement reported"):
        b._measure_stream({"stream": True}, timeout=.05)
    assert time.monotonic() - before < 1
    assert all(c.closed for c in connections)
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0


def test_real_loopback_fixture_http_sse(monkeypatch, capsys):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    b = load("benchmark_runtime")
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = b'{"status":"ok"}' if self.path == "/health" else b'{"data":[{"id":"mock-model"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(VALID)))
            self.end_headers()
            self.wfile.write(VALID)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("Host does not permit local TCP fixtures")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    original = b.http.client.HTTPConnection

    def connection(host, port, timeout):
        # Production endpoint must be fixed; route only this fixture to an
        # ephemeral local port so no installed model is contacted.
        assert (host, port) == ("127.0.0.1", 8081)
        return original(host, server.server_port, timeout=timeout)
    monkeypatch.setattr(b.http.client, "HTTPConnection", connection)
    monkeypatch.setenv("HTTP_PROXY", "http://invalid.invalid:9")
    monkeypatch.setattr(sys, "argv", ["vision-benchmark", "--stream-timing", "--runs", "1"])
    try:
        b.main()
        report = json.loads(capsys.readouterr().out)
        assert report["runs"][0]["finish_reason"] == "length"
        assert len(requests) == 2 and all(request["stream"] for request in requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
