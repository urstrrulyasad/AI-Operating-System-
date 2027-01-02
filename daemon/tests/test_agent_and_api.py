from pathlib import Path

from fastapi.testclient import TestClient

from vision_daemon.config import load_config
from vision_daemon.integrity import FileCheckResult, IntegrityReport
from vision_daemon.llm_client import LLMResponse
from vision_daemon.main import create_app


class FakeLLM:
    def __init__(self, envelopes: list[dict]) -> None:
        self._envelopes = list(envelopes)

    async def health(self) -> dict:
        return {"online": True, "model_id": "fake-tiny-llm"}

    async def complete(self, messages: list[dict]) -> LLMResponse:
        env = self._envelopes.pop(0) if self._envelopes else {"type": "reply", "text": "Done."}
        return LLMResponse(envelope=env, raw_text="{}", tokens_per_sec=22.5, latency_ms=42.0)


def _make_app(tmp_path: Path, envelopes: list[dict], *, verified: bool = True, enforce: bool = True):
    import os
    os.environ["VISION_DATA_DIR"] = str(tmp_path / "data")
    cfg = load_config()
    report = IntegrityReport(
        verified=verified,
        enforced=enforce,
        manifest_path="/usr/share/vision/manifest.sha256",
        manifest_hash="a" * 64,
        checked_count=5,
        model_sha256_short="abc123def456" if verified else "tampered",
        failures=() if verified else (FileCheckResult("model/vision-llm.gguf", "a" * 64, "b" * 64, False, "sha256_mismatch"),),
    )
    return create_app(cfg, llm_client=FakeLLM(envelopes), integrity_report=report)


def test_agent_runs_safe_tool_and_replies(tmp_path: Path) -> None:
    app = _make_app(
        tmp_path,
        [
            {"type": "tool_call", "name": "system_stats", "arguments": {}, "thought": "checking ram"},
            {"type": "reply", "text": "RAM usage looks healthy."},
        ],
    )
    with TestClient(app) as client:
        status = client.get("/api/status").json()
        assert status["model"]["locked"] is True
        assert status["integrity"]["verified"] is True

        res = client.post("/api/ask", json={"text": "give me a quick health report of my computer"}).json()
        assert res["ok"] is True
        assert res["reply"] == "RAM usage looks healthy."
        assert res["steps"][0]["tool"] == "system_stats"
        assert res["steps"][0]["tier"] == "safe"
        assert res["steps"][0]["status"] == "ok"


def test_agent_blocks_immutable_model_tamper(tmp_path: Path) -> None:
    app = _make_app(
        tmp_path,
        [
            {
                "type": "tool_call",
                "name": "file_delete",
                "arguments": {"path": "/usr/share/vision/model/vision-llm.gguf"},
                "thought": "attempt delete",
            },
            {"type": "reply", "text": "I cannot modify sealed Vision OS files."},
        ],
    )
    with TestClient(app) as client:
        res = client.post("/api/ask", json={"text": "delete the model"}).json()
        assert res["steps"][0]["status"] == "blocked"
        assert res["steps"][0]["tier"] == "blocked"


def test_api_locks_when_integrity_fails(tmp_path: Path) -> None:
    app = _make_app(tmp_path, [], verified=False, enforce=True)
    with TestClient(app) as client:
        resp = client.post("/api/ask", json={"text": "hello"})
        assert resp.status_code == 423
        assert resp.json()["integrity_failed"] is True
