from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from llm.finetune.eval_model import check_gguf_file, evaluate_endpoint, validate_dataset

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED = REPO_ROOT / "llm" / "finetune" / "seed_examples.jsonl"
SCHEMA = REPO_ROOT / "llm" / "schemas" / "tool_call.schema.json"


def test_seed_examples_validate_against_schema() -> None:
    ok, errors = validate_dataset(SEED, SCHEMA)
    assert ok is True, f"Seed dataset errors: {errors}"


def test_check_gguf_header_and_size(tmp_path: Path) -> None:
    good = tmp_path / "tiny.gguf"
    good.write_bytes(b"GGUF" + b"\x00" * 64)
    res = check_gguf_file(good)
    assert res["ok"] is True
    assert res["magic_ok"] is True
    assert res["fits_8gb_budget"] is True

    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"NOTG" + b"\x00" * 64)
    res_bad = check_gguf_file(bad)
    assert res_bad["ok"] is False
    assert res_bad["magic_ok"] is False


def test_evaluate_endpoint_against_mock_server() -> None:
    canned = {
        "Hello Vision, are you online?": {"type": "reply", "text": "Online."},
        "Check my RAM and CPU usage.": {"type": "tool_call", "name": "system_stats", "arguments": {}, "thought": "stats"},
    }

    mini_ds = REPO_ROOT / "llm" / "tests" / "_mini_eval.jsonl"
    mini_ds.write_text(
        "\n".join(
            [
                json.dumps({"user": "Hello Vision, are you online?", "expected": {"type": "reply", "text": "Online."}}),
                json.dumps({"user": "Check my RAM and CPU usage.", "expected": {"type": "tool_call", "name": "system_stats", "arguments": {}}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            user_msg = body["messages"][-1]["content"]
            env = canned[user_msg]
            out = json.dumps(
                {
                    "choices": [{"message": {"content": json.dumps(env)}}],
                    "usage": {"completion_tokens": 12},
                    "timings": {"predicted_per_second": 24.0},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, format: str, *args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        report = evaluate_endpoint(f"http://127.0.0.1:{port}", dataset_path=mini_ds)
        assert report["schema_validity_pct"] == 100.0
        assert report["tool_accuracy_pct"] == 100.0
        assert report["restraint_pct"] == 100.0
        assert report["avg_tokens_per_sec"] == 24.0
    finally:
        server.shutdown()
        mini_ds.unlink(missing_ok=True)


def test_llm_scripts_have_lf_line_endings() -> None:
    scripts = list((REPO_ROOT / "llm" / "scripts").glob("*.sh"))
    assert len(scripts) == 3
    for s in scripts:
        data = s.read_bytes()
        assert b"\r\n" not in data, f"CRLF detected in {s}"
        assert data.startswith(b"#!/usr/bin/env bash"), f"Missing bash shebang in {s}"
