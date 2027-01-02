#!/usr/bin/env python3
"""Measure real decode speed of the running sealed llama-server.

No model download, network API, fabricated estimate or hardware-independent guarantee.
Use when Vision is idle; it occupies the inference slot for several short requests.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import http.client
import json
import platform
import os
from pathlib import Path
import statistics
import signal
import time
import urllib.request

BASE = "http://127.0.0.1:8081"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PROMPTS = [
    "List fifteen practical ways to organize a computer workspace. Give a numbered list with one short explanation per item.",
    "Explain how an offline desktop assistant can organize documents and reminders. Give twenty concrete suggestions.",
    "Describe the phases of a software project in detail, including planning, development, testing, and reliability.",
]



def request(path: str, body=None, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with OPENER.open(req, timeout=timeout) as response:
        return json.load(response)


# The optional streaming probe uses a separate direct local transport.
# The installed tool runs as a Linux CLI. An absolute wall timer bounds
# even a peer that drips bytes just before each socket read timeout.
STREAM_BYTES = 256 * 1024
STREAM_LINE_BYTES = 64 * 1024
STREAM_TIMEOUT_SECONDS = 90
STREAM_ERROR = "Local streaming timing unavailable; no measurement reported."


@contextmanager
def _absolute_timeout(seconds):
    if not hasattr(signal, "setitimer") or signal.getitimer(signal.ITIMER_REAL)[0]:
        raise RuntimeError(STREAM_ERROR)

    def expired(_signum, _frame):
        raise TimeoutError(STREAM_ERROR)

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(STREAM_ERROR)
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError(STREAM_ERROR)


def _strict_json(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object,
                      parse_constant=_reject_constant)


@contextmanager
def _local_response(path, body=None, timeout=STREAM_TIMEOUT_SECONDS):
    # Fixed literal IPv4 loopback, no environment proxy, redirects, URL input,
    # cookies, authorization headers, or raw error bodies.
    conn = http.client.HTTPConnection("127.0.0.1", 8081, timeout=timeout)
    try:
        with _absolute_timeout(timeout):
            data = json.dumps(body).encode() if body is not None else None
            conn.request("POST" if body is not None else "GET", path, body=data,
                         headers={"Content-Type": "application/json", "Accept-Encoding": "identity"})
            response = conn.getresponse()
            try:
                if response.status != 200:
                    raise ValueError(STREAM_ERROR)
                yield response
            finally:
                response.close()
    except (OSError, ValueError, TypeError, RecursionError, http.client.HTTPException):
        # Do not relay exception messages containing raw response data.
        raise RuntimeError(STREAM_ERROR) from None
    finally:
        conn.close()


def _local_json(path, timeout=2):
    with _local_response(path, timeout=timeout) as response:
        data = response.read(STREAM_BYTES + 1)
        if len(data) > STREAM_BYTES:
            raise RuntimeError(STREAM_ERROR)
        return _strict_json(data)


def _stream_events(response):
    # Parse SSE event boundaries; comments never count as model content.
    # Cap each line and the whole discarded stream (including comments).
    total = 0
    data = []
    while True:
        line = response.readline(STREAM_LINE_BYTES + 1)
        total += len(line)
        if len(line) > STREAM_LINE_BYTES or total > STREAM_BYTES:
            raise RuntimeError(STREAM_ERROR)
        if not line:
            if data:
                raise RuntimeError(STREAM_ERROR)
            return
        if not line.endswith(b"\n"):
            raise RuntimeError(STREAM_ERROR)
        line = line.removesuffix(b"\n").removesuffix(b"\r")
        if not line:
            if data:
                yield b"\n".join(data)
                data.clear()
            continue
        if line.startswith(b":"):
            continue
        if line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
        else:
            raise RuntimeError(STREAM_ERROR)


def _measure_stream(payload, timeout=STREAM_TIMEOUT_SECONDS):
    started = time.perf_counter()
    first_content = None
    finished = None
    with _local_response("/v1/chat/completions", payload, timeout=timeout) as response:
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "text/event-stream":
            raise RuntimeError(STREAM_ERROR)
        for raw in _stream_events(response):
            if raw == b"[DONE]":
                if first_content is None or finished is None:
                    raise RuntimeError(STREAM_ERROR)
                completed = time.perf_counter()
                return {"first_nonblank_content_ms": round((first_content - started) * 1000, 1),
                        "stream_complete_ms": round((completed - started) * 1000, 1),
                        "finish_reason": finished}
            event = _strict_json(raw)
            if not isinstance(event, dict) or "error" in event:
                raise RuntimeError(STREAM_ERROR)
            choices = event.get("choices")
            if not isinstance(choices, list) or len(choices) > 1:
                raise RuntimeError(STREAM_ERROR)
            if not choices:
                # Optional final usage/timing event contains no assistant text.
                if finished is None:
                    raise RuntimeError(STREAM_ERROR)
                continue
            choice = choices[0]
            if (not isinstance(choice, dict) or type(choice.get("index")) is not int
                    or choice["index"] != 0 or finished is not None):
                raise RuntimeError(STREAM_ERROR)
            delta = choice.get("delta")
            if not isinstance(delta, dict) or delta.get("role") not in (None, "assistant"):
                raise RuntimeError(STREAM_ERROR)
            if "tool_calls" in delta or "function_call" in delta:
                raise RuntimeError(STREAM_ERROR)
            content = delta.get("content")
            if content is not None and not isinstance(content, str):
                raise RuntimeError(STREAM_ERROR)
            if first_content is None and content and content.strip():
                first_content = time.perf_counter()
            reason = choice.get("finish_reason")
            if reason is not None:
                # A bounded benchmark can intentionally hit its output cap.
                if reason not in ("stop", "length"):
                    raise RuntimeError(STREAM_ERROR)
                finished = reason
        raise RuntimeError(STREAM_ERROR)


def measure_streaming(runs: int, tokens: int, wait: int):
    deadline = time.monotonic() + wait
    while True:
        try:
            _local_json("/health")
            break
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise RuntimeError(STREAM_ERROR) from None
            time.sleep(min(1, max(0, deadline - time.monotonic())))
    try:
        model = _local_json("/v1/models")["data"][0]["id"]
        if not isinstance(model, str) or not model or len(model) > 4096:
            raise ValueError(STREAM_ERROR)
        rows = []
        for i in range(runs + 1):
            payload = {"model": model, "messages": [
                {"role": "system", "content": "Provide a clear, detailed answer."},
                {"role": "user", "content": PROMPTS[i % len(PROMPTS)]}],
                "max_tokens": tokens, "temperature": 0.1, "cache_prompt": True, "stream": True}
            row = _measure_stream(payload)
            if i:
                rows.append(row)
        return {
            "scope": "Warm local model transport only; excludes assistant validation, tools, HUD and speech",
            "warmup_discarded": True,
            "runs": rows,
            "median_first_nonblank_content_ms": statistics.median(row["first_nonblank_content_ms"] for row in rows),
            "median_stream_complete_ms": statistics.median(row["stream_complete_ms"] for row in rows),
        }
    except (ValueError, TypeError, KeyError, IndexError, RuntimeError, RecursionError):
        raise RuntimeError(STREAM_ERROR) from None

def read_kib_fields(path: Path, *keys: str) -> dict:
    values = {key: None for key in keys}
    try:
        for line in path.read_text().splitlines():
            key, sep, value = line.partition(":")
            if sep and key in values:
                tokens = value.strip().split()
                if len(tokens) >= 2 and tokens[1] == "kB":
                    values[key] = round(int(tokens[0]) / 1024, 1)
    except (OSError, ValueError):
        pass
    return values


def hardware_info(proc: Path = Path("/proc")) -> dict:
    processor = platform.processor()
    if not processor:
        try:
            for line in (proc / "cpuinfo").read_text().splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() in ("model name", "Hardware"):
                    processor = value.strip()
                    break
        except OSError:
            pass
    try:
        threads = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        threads = os.cpu_count()
    mem = read_kib_fields(proc / "meminfo", "MemTotal", "MemAvailable")
    return {"processor": processor or None, "logical_threads_available": threads,
            "host_memory_total_mib": mem["MemTotal"], "host_memory_available_mib": mem["MemAvailable"]}


def measure(runs: int, tokens: int, wait: int, server_pid: int | None = None):
    deadline = time.monotonic() + wait
    while True:
        try:
            request("/health", timeout=2)
            break
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise RuntimeError("Local inference server unavailable.")
            time.sleep(1)
    rows = []
    model = request("/v1/models")["data"][0]["id"]
    for i in range(runs + 1):
        start = time.perf_counter()
        result = request("/v1/chat/completions", {"model": model, "messages": [
            {"role": "system", "content": "Provide a clear, detailed answer."},
            {"role": "user", "content": PROMPTS[i % len(PROMPTS)]}],
            "max_tokens": tokens, "temperature": 0.1, "cache_prompt": True, "stream": False})
        duration = time.perf_counter() - start
        timing = result.get("timings") or {}
        completion = (result.get("usage") or {}).get("completion_tokens") or timing.get("predicted_n") or 0
        rate = float(timing.get("predicted_per_second") or 0)
        if not completion or rate <= 0:
            raise RuntimeError("Server did not return real decode timings; no speed claim can be made.")
        if i:
            rows.append({"completion_tokens": int(completion), "decode_tokens_per_second": round(rate, 2),
                         "total_latency_ms": round(duration * 1000, 1),
                         "end_to_end_tokens_per_second": round(completion / duration, 2),
                         "prompt_tokens_cached": timing.get("cache_n"),
                         "prompt_tokens_per_second": timing.get("prompt_per_second")})
    median = statistics.median(row["decode_tokens_per_second"] for row in rows)
    memory = read_kib_fields(Path("/proc") / str(server_pid) / "status", "VmRSS", "VmHWM") if server_pid else {"VmRSS": None, "VmHWM": None}
    return {"model": model, "platform": platform.platform(), **hardware_info(),
            "server_rss_mib": memory["VmRSS"], "server_peak_rss_mib": memory["VmHWM"],
            "scope": "Current hardware and loaded model; warm non-streaming requests",
            "warmup_discarded": True, "runs": rows, "median_decode_tokens_per_second": round(median, 2),
            "target_30_tps_met": median >= 30, "target_100_tps_met": median >= 100}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--tokens", type=int, default=96)
    parser.add_argument("--wait", type=int, default=20)
    parser.add_argument("--server-pid", type=int, help="Optional llama-server PID for measured RSS/peak RSS")
    parser.add_argument("--stream-timing", action="store_true", help="Measure local streaming first-content and completion latency (not user-visible reply timing)")
    args = parser.parse_args()
    try:
        runs, tokens, wait = max(1, min(args.runs, 8)), max(32, min(args.tokens, 256)), max(1, min(args.wait, 180))
        result = (measure_streaming(runs, tokens, wait) if args.stream_timing
                  else measure(runs, tokens, wait, args.server_pid))
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
