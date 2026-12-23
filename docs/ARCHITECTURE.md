# Vision OS Architecture

Vision OS stacks a sealed local AI runtime on top of **Debian 13 (Trixie)** and its prebuilt **Linux 6.12 LTS** kernel (opt-in `trixie-backports` or custom `.deb` kernel supported).

## Sealed Layers
1. **Boot & Integrity Gate (`vision-verify.service`):** Verifies SHA-256 digests of every file listed in `/usr/share/vision/manifest.sha256` before starting `vision-llm`, `vision-daemon`, or `vision-voice`.
2. **CPU-Only LLM Engine (`vision-llm.service`):** Runs `llama-server` bound to `127.0.0.1:8081` with `q8_0` KV cache and 1 reserved CPU core. Default model: `Qwen2.5-1.5B-Instruct-Q4_K_M` (~1.0 GB weights, ~1.35 GB runtime RAM).
3. **Core Orchestrator (`vision-daemon.service`):** FastAPI + WebSocket server, bounded 5-step tool loop, 3-tier `SafetyGate`, SQLite memory + hash-chained audit log, reminder scheduler, PTY terminal bridge, and static HUD server.
4. **Offline Voice (`vision-voice.service`):** Pure-Python RMS VAD, wake-word matcher (`"Hey Vision"`), `Super+Space` push-to-talk trigger, `whisper.cpp` (`ggml-tiny.en.bin`) STT, and `piper` (`en_GB-alan-medium.onnx`) streaming TTS with graceful headless VM fallback.
5. **HUD Desktop (`labwc` + Chromium Kiosk):** Dark obsidian glassmorphism UI with Vision Crimson / Jarvis Cyan themes, reactive `CoreOrb`, telemetry rail, approval modal, reminder/audit timeline, and embedded `xterm.js` PTY drawer. Contains **no** model-swapping controls.
