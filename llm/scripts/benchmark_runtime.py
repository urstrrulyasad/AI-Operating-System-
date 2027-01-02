#!/usr/bin/env python3
"""Measure real decode speed of the running sealed llama-server.

No model download, network API, fabricated estimate or hardware-independent guarantee.
Use when Vision is idle; it occupies the inference slot for several short requests.
"""
from __future__ import annotations

import argparse
import json
import platform
import os
from pathlib import Path
import statistics
import time
import urllib.request

BASE = "http://127.0.0.1:8081"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(path: str, body=None, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with OPENER.open(req, timeout=timeout) as response:
        return json.load(response)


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
    prompts = [
        "List fifteen practical ways to organize a computer workspace. Give a numbered list with one short explanation per item.",
        "Explain how an offline desktop assistant can organize documents and reminders. Give twenty concrete suggestions.",
        "Describe the phases of a software project in detail, including planning, development, testing, and reliability.",
    ]
    rows = []
    model = request("/v1/models")["data"][0]["id"]
    for i in range(runs + 1):
        start = time.perf_counter()
        result = request("/v1/chat/completions", {"model": model, "messages": [
            {"role": "system", "content": "Provide a clear, detailed answer."},
            {"role": "user", "content": prompts[i % len(prompts)]}],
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
    args = parser.parse_args()
    try:
        print(json.dumps(measure(max(1, min(args.runs, 8)), max(32, min(args.tokens, 256)),
                                 max(1, min(args.wait, 180)), args.server_pid), indent=2))
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
