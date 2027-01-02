"""OpenAI-compatible client for the sealed llama-server backend.

Supports strict `json_schema` and `gbnf` grammar constraints so tiny CPU LLMs
(0.5B-1.5B) always emit syntactically valid Vision tool calls or replies.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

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
        self.on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None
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

    async def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        url = f"{self.config.model.base_url}/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": self.config.model.id,
            "messages": messages,
            "temperature": self.config.model.temperature,
            "max_tokens": self.config.model.max_tokens,
            "stop": list(self.config.model.stop_tokens),
            "stream": True,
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
        chunks: list[str] = []
        chars = 0
        received = 0
        timings: dict[str, Any] = {}
        last_progress = 0.0
        finished = False
        done = False
        try:
            # Bound total generation time as well as the HTTP read timeout.
            async with asyncio.timeout(90):
                async with httpx.AsyncClient(timeout=90.0, trust_env=False) as client:
                    async with client.stream("POST", url, json=payload) as resp:
                        resp.raise_for_status()
                        if "text/event-stream" not in resp.headers.get("content-type", "").lower():
                            raise LLMUnavailableError("Vision Core returned a non-streaming response.")
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                done = True
                                break
                            event = json.loads(data)
                            if not isinstance(event, dict) or event.get("error"):
                                raise LLMUnavailableError("Vision Core returned a generation error.")
                            timings = event.get("timings") or timings
                            for choice in event.get("choices", []):
                                if choice.get("index", 0) != 0:
                                    continue
                                reason = choice.get("finish_reason")
                                if reason is not None:
                                    if reason != "stop":
                                        raise LLMUnavailableError("Vision Core generation did not complete normally.")
                                    finished = True
                                # Never forward raw tokens, tool arguments, or reasoning.
                                delta = (choice.get("delta") or {}).get("content") or ""
                                if delta:
                                    if not isinstance(delta, str):
                                        raise LLMUnavailableError("Vision Core returned an invalid content delta.")
                                    chars += len(delta)
                                    if chars > 32768:
                                        raise LLMUnavailableError("Vision Core exceeded its response limit.")
                                    chunks.append(delta)
                                    received += 1
                            now = time.perf_counter()
                            if received and self.on_progress is not None and now - last_progress >= 0.25:
                                last_progress = now
                                await self.on_progress({"type": "inference_progress",
                                                        "elapsed_ms": round((now - t0) * 1000),
                                                        "chunks_received": received})
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, AttributeError) as exc:
            raise LLMUnavailableError(f"Vision Core generation failed: {type(exc).__name__}") from exc
        if not (finished and done):
            raise LLMUnavailableError("Vision Core stream ended before generation completed.")

        elapsed = max(0.001, time.perf_counter() - t0)
        raw_text = "".join(chunks)
        # A truncated, malformed, or reasoning-only response must not become a
        # tool call or a visible reply through the legacy plain-text fallback.
        try:
            envelope = json.loads(raw_text)
            if not isinstance(envelope, dict) or envelope.get("type") not in {"tool_call", "reply"}:
                raise ValueError
            if envelope["type"] == "reply":
                if set(envelope) != {"type", "text"} or not isinstance(envelope["text"], str):
                    raise ValueError
            elif not isinstance(envelope.get("name"), str) or not isinstance(envelope.get("arguments"), dict):
                raise ValueError
            tps = float(timings.get("predicted_per_second") or 0.0)
            if not math.isfinite(tps) or tps < 0:
                tps = 0.0
        except (TypeError, AttributeError, ValueError) as exc:
            raise LLMUnavailableError("Vision Core returned an invalid response envelope.") from exc
        # Only the server's decoder timing is labeled as generation rate.
        return LLMResponse(
            envelope=envelope,
            raw_text=raw_text,
            tokens_per_sec=round(tps, 1),
            latency_ms=round(elapsed * 1000.0, 1),
        )
