# Third-Party Notices

Vision OS distributes and relies on the following open-source components:

- **Debian GNU/Linux 13 (Trixie) & Linux Kernel 6.12 LTS** — GPL-2.0-only (kernel) and DFSG-compliant licenses. Corresponding source code obligations apply when publicly redistributing the compiled ISO.
- **llama.cpp** (`b13668`) — MIT License (`https://github.com/ggml-org/llama.cpp`).
- **whisper.cpp** (`v1.7.4`) — MIT License (`https://github.com/ggerganov/whisper.cpp`).
- **faster-whisper (`1.2.1`) / CTranslate2 (`4.9.5`)** — MIT License (OpenJarvis local offline STT engine, `Systran/faster-whisper-tiny.en`).
- **piper-tts** (`1.9.2` / `onnxruntime 1.32.0`) — MIT License.
- **Qwen2.5-3B-Instruct-GGUF (default) / Qwen2.5-1.5B-Instruct-GGUF / Qwen3-0.6B-GGUF** — Apache License 2.0 (Qwen Team, Alibaba Cloud).
- **Whisper `ggml-tiny.en.bin`** — MIT License (OpenAI / `ggerganov`).
- **Piper `en_GB-alan-medium.onnx`** — Verify voice dataset license terms before commercial redistribution.
- **OpenJarvis (design reference & selectively adapted patterns)** — Apache License 2.0 (`https://github.com/open-jarvis/OpenJarvis`). Adapted patterns in `daemon/vision_daemon/loop_guard.py`, `daemon/vision_daemon/guardrails.py`, and `voice/vision_voice/kokoro_tts.py` (re-engineered for zero telemetry and minimal CPU-only RAM footprint).
- **Kokoro-82M / kokoro-onnx (optional local neural TTS backend)** — Apache License 2.0 (`hexgrad/Kokoro-82M`, optional, not bundled unless configured).
- **Python & Node.js runtime dependencies** — See full CycloneDX 1.5 inventory in `docs/verification/SBOM.json`.
