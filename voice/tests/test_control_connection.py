"""Verify local HTTP connection reuse without real daemon, devices or cookies."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading

import httpx

from vision_voice.main import _daemon_reachable, _post_event, _voice_paused, _playback_stopped


def test_reused_control_connection_preserves_requests_and_discards_cookies():
    requests, connections = [], []
    playback = "a" * 32

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connections.append(self.client_address)

        def log_message(self, *_):
            pass

        def respond(self, body):
            requests.append((self.path, self.headers.get("Cookie")))
            data = json.dumps(body).encode()
            self.send_response(200)
            # The actual local daemon uses no cookies. Even if an invalid
            # response attempts to add one, the voice client must not send it.
            self.send_header("Set-Cookie", "fixture_session=should-not-be-reused")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/verify":
                self.respond({"verified": True, "enforced": True})
            else:
                self.respond({"muted": False, "playback_id": playback})

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.respond({"ok": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        # Old per-call helper path: three separate connections.
        assert _daemon_reachable(url)
        _post_event(url, "listening")
        assert not _voice_paused(url)
        before = len(connections)
        assert before == 3
        # Actual loop's new path: one connection reused for four requests.
        with httpx.Client(timeout=1.0, trust_env=False) as client:
            assert _daemon_reachable(url, client)
            _post_event(url, "speaking", playback_id=playback, client=client)
            assert not _voice_paused(url, client)
            assert not _playback_stopped(url, client, playback)
        assert len(connections) - before == 1
        assert len(requests) == 7
        assert all(cookie is None for _, cookie in requests)
        print("Control HTTP requests: prior 3 connections / 3 requests; reused 1 connection / 4 requests.")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
