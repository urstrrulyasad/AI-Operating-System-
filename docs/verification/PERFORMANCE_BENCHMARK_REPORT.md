# Ultron OS — Performance & Resource Benchmark Report

## Measured Host Baseline (Real Data — Windows 11 Pro, Ryzen 5 7535U, 31.3 GB RAM)

| Measurement | Measured Value | Budget | Status |
| :--- | ---: | ---: | :--- |
| `ultron-daemon` cold init (FastAPI + SQLite + 28 JSON Schema validators) | **1,983.8 ms** | < 5,000 ms | **PASS** |
| Python baseline RSS before daemon import | **25.7 MB** | — | Measured |
| Python RSS after `create_app()` | **65.4 MB** | — | Measured |
| `ultron-daemon` RSS delta | **39.7 MB** | < 120 MB | **PASS** |
| `/api/verify` latency (50 consecutive req, in-process `TestClient`) | **6.48 ms avg / 9.99 ms p95** | < 50 ms | **PASS** |
| Compiled HUD bundle (`hud/dist`) | **472.09 kB JS (129.27 kB gzip), 21.06 kB CSS, 0.46 kB HTML** | < 2 MB | **PASS** |
| Full pytest suite runtime (`daemon` 39 tests) | **4.01 s** | — | Measured |
| Voice pytest suite runtime (6 tests) | **0.55 s** | — | Measured |

## Design Resource Budget (8 GB RAM, 4-Core CPU-Only Target — UNVERIFIED IN QEMU)

| Component | Design Estimate | Actual Measured in QEMU |
| :--- | ---: | :--- |
| Debian 13 + Kernel 6.12 LTS + core services | ~350–450 MB | **BLOCKED** |
| `labwc` + Chromium kiosk HUD | ~650–850 MB | **BLOCKED** |
| `ultron-daemon` | ~65–120 MB | **65.4 MB on Windows** (Linux RSS pending) |
| `ultron-voice` (`whisper tiny.en` + `piper` warm) | ~400 MB | **BLOCKED** |
| `ultron-llm` (`Qwen2.5-1.5B-Instruct-Q4_K_M`, `ctx=4096`, `q8_0` KV) | ~1,350 MB | **BLOCKED** |
| **Total Estimated** | **~2.9–3.2 GB** | **BLOCKED** |

## Matrix Benchmarks & Endurance Soaks

| Scenario | Status | Reason |
| :--- | :--- | :--- |
| 2 vCPU / 4 GB RAM cold boot & idle | **BLOCKED** | Requires built ISO + QEMU |
| 4 vCPU / 8 GB RAM primary target | **BLOCKED** | Requires built ISO + QEMU |
| 8 vCPU / 16 GB RAM high-perf config | **BLOCKED** | Requires built ISO + QEMU |
| ISO size / cold boot time / model load time | **BLOCKED** | Requires built ISO |
| TTFT / tok/s / STT latency / TTS latency | **BLOCKED** | Requires live `llama-server` + `whisper-cli` + `piper` |
| 1-hour continuous interaction test | **BLOCKED** | Requires live VM + LLM |
| 8-hour endurance & 24-hour soak test | **BLOCKED** | Requires live VM + LLM |
| Disk-full / low-memory / CPU saturation | **BLOCKED** | Requires disposable Linux VM |
