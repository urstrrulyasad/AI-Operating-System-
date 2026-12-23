# Ultron OS — Dependency & License Report

- **CycloneDX 1.5 SBOM:** [SBOM.json](SBOM.json) (**234 components**: 41 Python daemon packages, 185 deduplicated npm packages, 8 declared ISO/model artifacts).
- **Lockfiles present:** `daemon/uv.lock`, `voice/uv.lock`, `hud/package-lock.json`.

## Vulnerability Scan Results

| Ecosystem | Tool | Result |
| :--- | :--- | :--- |
| Node.js (`hud`, 188 packages) | `npm audit --json` | **PASS — 0 vulnerabilities** (0 critical, 0 high, 0 moderate, 0 low) |
| Python (`daemon` + `voice`) | `pip-audit` | **BLOCKED** (not installed locally; proxy CA blocks download) |
| SAST (`bandit`) / Shell (`shellcheck`) | `bandit` / `shellcheck` | **BLOCKED** (not installed locally; custom regex scan + `bash -n` completed) |
| Debian packages & container image | `trivy` / `grype` | **BLOCKED** (not installed locally & Docker pull blocked) |

## License Review

- **Ultron OS code (`daemon`, `voice`):** `MIT` (explicitly declared in `pyproject.toml`).
- **Python packages with `"Unknown"` metadata header:** `colorama==0.4.6` (BSD-3-Clause), `markdown-it-py==4.4.0` (MIT), `mdurl==0.1.2` (MIT).
- **Declared ISO / ML artifacts:**
  - `Debian 13 (Trixie)` / `Linux 6.12 LTS`: **GPL-2.0-only** (kernel) + DFSG licenses — **Public ISO redistribution obligation:** must provide or offer corresponding source code for GPL/LGPL binaries shipped inside the ISO.
  - `llama.cpp` (`b5098`), `whisper.cpp` (`v1.7.4`), `piper-tts` (`1.2.0`): **MIT**.
  - `Qwen2.5-1.5B-Instruct-Q4_K_M`, `Qwen3-0.6B-Q4_K_M`: **Apache-2.0** (preserve NOTICE/attribution when distributing).
  - `whisper ggml-tiny.en.bin`: **MIT**.
  - `piper en_GB-alan-medium.onnx`: verify voice dataset attribution before commercial redistribution.
- **Model checksum verification:** `fetch_model.sh` and `fetch_voice_models.sh` verify minimum byte size & `GGUF` magic header; **adding pinned upstream SHA-256 digests after first authorized download is recommended** (tracked in `KNOWN_ISSUES.md`).
