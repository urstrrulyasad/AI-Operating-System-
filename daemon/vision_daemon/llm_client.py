"""OpenAI-compatible client for the sealed llama-server backend.

Supports strict `json_schema` and `gbnf` grammar constraints so tiny CPU LLMs
(0.5B-1.5B) always emit syntactically valid Vision tool calls or replies.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .config import VisionConfig


@dataclass
class LLMResponse:
    envelope: dict[str, Any]
    raw_text: str
    tokens_per_sec: float = 0.0
    latency_ms: float = 0.0


class LLMUnavailableError(RuntimeError):
    """Raised when llama-server is unreachable or not running."""


class LlamaServerClient:
    def __init__(self, config: VisionConfig) -> None:
        self.config = config
        self._schema: dict[str, Any] | None = None
        self._gbnf: str | None = None
        self._load_constraints()

    def _load_constraints(self) -> None:
        if self.config.schema_path.is_file():
            self._schema = json.loads(self.config.schema_path.read_text(encoding="utf-8"))
        if self.config.gbnf_path.is_file():
            self._gbnf = self.config.gbnf_path.read_text(encoding="utf-8")

    async def health(self) -> dict[str, Any]:
        url = f"{self.config.model.base_url}/health"
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return {"online": True, "model_id": self.config.model.id, "preset": self.config.model.preset}
                return {"online": False, "status_code": resp.status_code, "model_id": self.config.model.id}
        except Exception as exc:
            return {"online": False, "error": str(exc), "model_id": self.config.model.id}

    def _extract_json(self, text: str) -> dict[str, Any]:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and parsed.get("type") in {"tool_call", "reply"}:
                return parsed
        except json.JSONDecodeError:
            pass
        # Fallback: locate first balanced JSON object inside response.
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                if isinstance(parsed, dict) and parsed.get("type") in {"tool_call", "reply"}:
                    return parsed
            except json.JSONDecodeError:
                pass
        # Graceful fallback wrap as plain reply.
        return {"type": "reply", "text": cleaned[:1000] or "I did not generate a valid response."}

    async def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        url = f"{self.config.model.base_url}/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": self.config.model.id,
            "messages": messages,
            "temperature": self.config.model.temperature,
            "max_tokens": self.config.model.max_tokens,
            "stop": list(self.config.model.stop_tokens),
            "stream": False,
            "cache_prompt": True,
        }

        mode = self.config.model.grammar_mode
        if mode == "json_schema" and self._schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "VisionAgentEnvelope", "schema": self._schema},
            }
        elif mode == "gbnf" and self._gbnf is not None:
            payload["grammar"] = self._gbnf

        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=90.0, trust_env=False) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(f"llama-server unavailable at {url}: {exc}") from exc

        elapsed = max(0.001, time.perf_counter() - t0)
        choice = data.get("choices", [{}])[0]
        raw_text = (choice.get("message") or {}).get("content", "") or ""
        timings = data.get("timings") or {}
        tps = float(timings.get("predicted_per_second") or 0.0)
        # Never label end-to-end throughput as decode speed. Missing server
        # timings mean generation rate is unknown (0 is used as the API sentinel).

        envelope = self._extract_json(raw_text)
        return LLMResponse(
            envelope=envelope,
            raw_text=raw_text,
            tokens_per_sec=round(tps, 1),
            latency_ms=round(elapsed * 1000.0, 1),
        )
