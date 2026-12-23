# Development Guide

Run Vision OS locally (without rebuilding the ISO) for rapid iteration on the daemon, tools, voice logic, and HUD:

```powershell
.\scripts\dev-up.ps1
```

Or run the full unified verification suite:
```powershell
.\scripts\verify-all.ps1   # Windows
./scripts/verify-all.sh    # Linux / CI
```

## Key Directories
- `daemon/vision_daemon/` — FastAPI, WebSocket, `SafetyGate`, `integrity.py`, `signing.py`, 28 OS tools, SQLite memory, scheduler, `vision` CLI
- `voice/vision_voice/` — RMS VAD, `"Hey Vision"` wake matcher, `whisper.cpp` STT, `piper` TTS
- `hud/` — React 18 + Vite + TypeScript + Tailwind dark HUD
- `llm/` — system prompt, JSON Schema, GBNF grammar, `llama.cpp` scripts, 520-case eval suite
- `iso/` — Debian 13 `live-build` pipeline, systemd units, `labwc` config, `repack-model.sh`
