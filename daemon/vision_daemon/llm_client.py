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
    first_content_ms: float | None = None

    def stream_timing(self) -> dict[str, float] | None:
        return validated_stream_timing({"first_content_ms": self.first_content_ms,
                                        "stream_ms": self.latency_ms})


def validated_stream_timing(value: Any) -> dict[str, float] | None:
    """Accept only finite, bounded metadata; never copy arbitrary fields."""
    if not isinstance(value, dict):
        return None
    first, total = value.get("first_content_ms"), value.get("stream_ms")
    if (type(first) not in (int, float) or type(total) not in (int, float)
            or not 0 <= first <= total <= 100_000):
        return None
    return {"first_content_ms": round(float(first), 1), "stream_ms": round(float(total), 1)}


class LLMUnavailableError(RuntimeError):
    """Raised when llama-server is unreachable or not running."""


def _strict_json(text: str) -> Any:
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_value):
        raise ValueError("Non-standard JSON constant")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Non-finite JSON number")
        return number

    parsed = json.loads(text, object_pairs_hook=object_pairs,
                        parse_constant=reject_constant, parse_float=finite_float)
    stack = [(parsed, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 64:
            raise ValueError("JSON nesting exceeds limit")
        if isinstance(node, dict):
            stack.extend((value, depth + 1) for value in node.values())
        elif isinstance(node, list):
            stack.extend((value, depth + 1) for value in node)
    return parsed


# A generous raw budget in addition to the existing 32K decoded content
# budget. One 32K-character envelope can occupy almost 384 KiB as
# escaped surrogate pairs; long valid replies still fit. Metadata/comments count too.
_MAX_STREAM_BYTES = 4 * 1024 * 1024
_MAX_STREAM_LINE_BYTES = 512 * 1024


async def _bounded_stream_lines(response: httpx.Response):
    """Read bounded raw SSE lines before JSON parsing, with Stop checkpoints."""
    pending = bytearray()
    total = 0
    delivered = 0
    async for chunk in response.aiter_raw():
        total += len(chunk)
        if total > _MAX_STREAM_BYTES:
            raise LLMUnavailableError("Vision Core exceeded its stream limit.")
        view = memoryview(chunk)
        start = 0
        # Scan each incoming chunk once, not the accumulating partial line.
        # Check the budget before extending the bytearray, then decode only
        # once a line is complete (including split UTF-8 sequences).
        while (end := chunk.find(b"\n", start)) >= 0:
            if len(pending) + end - start > _MAX_STREAM_LINE_BYTES:
                raise LLMUnavailableError("Vision Core exceeded its stream limit.")
            pending.extend(view[start:end])
            line = pending.decode("utf-8").removesuffix("\r")
            pending.clear()
            yield line
            start = end + 1
            delivered += 1
            if delivered % 128 == 0:
                # A peer can send many already-buffered frames without a
                # network await; give cancellation and progress a turn.
                await asyncio.sleep(0)
        if len(pending) + len(chunk) - start > _MAX_STREAM_LINE_BYTES:
            raise LLMUnavailableError("Vision Core exceeded its stream limit.")
        pending.extend(view[start:])
    if pending:
        yield pending.decode("utf-8").removesuffix("\r")


class LlamaServerClient:
    def __init__(self, config: VisionConfig) -> None:
        self.config = config
        self._schema: dict[str, Any] | None = None
        self._gbnf: str | None = None
        self._generation_http: httpx.AsyncClient | None = None
        self._health_http: httpx.AsyncClient | None = None
        self.on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self._load_constraints()

    def _load_constraints(self) -> None:
        if self.config.schema_path.is_file():
            self._schema = json.loads(self.config.schema_path.read_text(encoding="utf-8"))
        if self.config.gbnf_path.is_file():
            self._gbnf = self.config.gbnf_path.read_text(encoding="utf-8")

    def _http(self, *, health: bool = False) -> httpx.AsyncClient:
        # Client construction initializes HTTP/TLS transport state even for
        # localhost. Reuse bounded, process-local pools across warm requests.
        # Health has a separate pool so status checks cannot occupy the one
        # generation connection.
        attr = "_health_http" if health else "_generation_http"
        client = getattr(self, attr)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=2.0 if health else 90.0, trust_env=False,
                limits=httpx.Limits(max_connections=2 if health else 1,
                                    max_keepalive_connections=2 if health else 1,
                                    keepalive_expiry=30.0),
            )
            setattr(self, attr, client)
        # No local model/session cookies are part of the protocol.
        client.cookies.clear()
        return client

    async def aclose(self) -> None:
        clients = [c for c in (self._health_http, self._generation_http) if c is not None]
        self._health_http = self._generation_http = None
        await asyncio.gather(*(c.aclose() for c in clients))

    async def health(self) -> dict[str, Any]:
        url = f"{self.config.model.base_url}/health"
        client = None
        try:
            client = self._http(health=True)
            resp = await client.get(url)
            if resp.status_code == 200:
                return {"online": True, "model_id": self.config.model.id, "preset": self.config.model.preset}
            return {"online": False, "status_code": resp.status_code, "model_id": self.config.model.id}
        except Exception as exc:
            return {"online": False, "error": str(exc), "model_id": self.config.model.id}
        finally:
            if client is not None:
                client.cookies.clear()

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
        first_content_ms: float | None = None
        timings: dict[str, Any] = {}
        finished = False
        done = False
        # A single request-scoped reporter never queues deltas or delays the
        # HTTP reader. Show elapsed time until the first nonblank content.
        first_content = asyncio.Event()
        notify = self.on_progress

        async def report_progress():
            if notify is None:
                return
            while True:
                elapsed = time.perf_counter() - t0
                until_tick = max(0.001, math.floor(elapsed) + 1 - elapsed)
                if first_content.is_set():
                    await asyncio.sleep(until_tick)
                else:
                    try:
                        async with asyncio.timeout(until_tick):
                            await first_content.wait()
                    except TimeoutError:
                        pass
                try:
                    async with asyncio.timeout(0.15):
                        await notify({"type": "inference_progress",
                                      "elapsed_ms": round((time.perf_counter() - t0) * 1000),
                                      "chunks_received": received})
                except (TimeoutError, OSError):
                    # A missing or slow HUD is not an inference failure.
                    continue

        reporter = asyncio.create_task(report_progress()) if notify is not None else None
        client = None
        try:
            # Bound total generation time as well as the HTTP read timeout.
            async with asyncio.timeout(90):
                client = self._http()
                async with client.stream("POST", url, json=payload,
                                         headers={"Accept-Encoding": "identity"}) as resp:
                    resp.raise_for_status()
                    if "text/event-stream" not in resp.headers.get("content-type", "").lower():
                        raise LLMUnavailableError("Vision Core returned a non-streaming response.")
                    if resp.headers.get("content-encoding", "identity").strip().lower() != "identity":
                        raise LLMUnavailableError("Vision Core returned an unsupported stream encoding.")
                    async for line in _bounded_stream_lines(resp):
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            done = True
                            break
                        event = _strict_json(data)
                        if not isinstance(event, dict) or event.get("error"):
                            raise LLMUnavailableError("Vision Core returned a generation error.")
                        timings = event.get("timings") or timings
                        for choice in event.get("choices", []):
                            if choice.get("index", 0) != 0:
                                continue
                            reason = choice.get("finish_reason")
                            if finished:
                                raise LLMUnavailableError("Vision Core returned a choice after generation completed.")
                            if reason is not None:
                                if reason != "stop":
                                    raise LLMUnavailableError("Vision Core generation did not complete normally.")
                                finished = True
                            # Never forward raw tokens, tool arguments, or reasoning.
                            delta_obj = choice.get("delta")
                            if delta_obj is None:
                                delta_obj = {}
                            if not isinstance(delta_obj, dict):
                                raise LLMUnavailableError("Vision Core returned an invalid delta.")
                            delta = delta_obj.get("content")
                            if delta is None:
                                delta = ""
                            if not isinstance(delta, str):
                                raise LLMUnavailableError("Vision Core returned an invalid content delta.")
                            if delta:
                                chars += len(delta)
                                if chars > 32768:
                                    raise LLMUnavailableError("Vision Core exceeded its response limit.")
                                chunks.append(delta)
                                # Preserve every byte of the eventual envelope,
                                # but padding/whitespace alone is not content
                                # for the progress UI or first-content timing.
                                if delta.strip():
                                    received += 1
                                    if received == 1:
                                        first_content_ms = (time.perf_counter() - t0) * 1000.0
                                        first_content.set()
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            raise LLMUnavailableError(f"Vision Core generation failed: {type(exc).__name__}") from exc
        finally:
            if client is not None:
                client.cookies.clear()
            # Join before relinquishing the task slot: late updates from an
            # abandoned turn must not reach the next session.
            if reporter is not None:
                reporter.cancel()
                await asyncio.gather(reporter, return_exceptions=True)
        if not (finished and done):
            raise LLMUnavailableError("Vision Core stream ended before generation completed.")

        raw_text = "".join(chunks)
        # A truncated, malformed, or reasoning-only response must not become a
        # tool call or a visible reply through the legacy plain-text fallback.
        try:
            envelope = _strict_json(raw_text)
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
        except (TypeError, AttributeError, ValueError, RecursionError, OverflowError) as exc:
            raise LLMUnavailableError("Vision Core returned an invalid response envelope.") from exc
        # Only the server's decoder timing is labeled as generation rate.
        return LLMResponse(
            envelope=envelope,
            raw_text=raw_text,
            tokens_per_sec=round(tps, 1),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            first_content_ms=round(first_content_ms, 1) if first_content_ms is not None else None,
        )
