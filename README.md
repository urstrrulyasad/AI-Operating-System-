# Vision OS

**Intelligence. Built In.**

[![CI](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/ci.yml/badge.svg)](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/ci.yml)
[![Build Vision OS ISO](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/build-iso.yml/badge.svg)](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/build-iso.yml)
[![Security Scans](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/security.yml/badge.svg)](https://github.com/urstrrulyasad/AI-Operating-System-/actions/workflows/security.yml)
[![GitHub Release](https://img.shields.io/github/v/release/urstrrulyasad/AI-Operating-System-?include_prereleases&label=release)](https://github.com/urstrrulyasad/AI-Operating-System-/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Vision OS** is a sealed, offline-first, AI-native **Debian 13 (Trixie)** live operating system layered on **Linux 6.12 LTS** — engineered to run a local LLM assistant (**Vision**), offline voice I/O, and safe OS task automation smoothly on **8 GB RAM, CPU-only** machines.

> **Project Status:** Pre-release (`v0.1.0`, **live-only hybrid BIOS+UEFI ISO**). Automated unit, security, E2E, real offline `Qwen2.5-1.5B` inference, and real offline Piper → Whisper voice round-trip tests have passed. Live QEMU boot and bare-metal hardware tests are tracked under [Known Limitations](#known-limitations).

---

## Architecture

```mermaid
flowchart TD
    HUD["Vision HUD Desktop (React + Vite + Tailwind in Chromium Kiosk / labwc Wayland)"]
    DAEMON["vision-daemon (FastAPI + WebSocket + 3-Tier SafetyGate + SQLite Audit Chain)"]
    VOICE["vision-voice (PipeWire + VAD + 'Hey Vision' + whisper.cpp + Piper TTS)"]
    LLM["vision-llm (llama-server b13668 CPU-only + JSON/GBNF Constraints)"]
    VERIFY["vision-verify (SHA-256 + Optional Ed25519 Manifest Gate)"]
    SEALED[("/usr/share/vision (Read-Only SquashFS, root:root 0444)")]
    OS["Debian 13 (Trixie) · Linux 6.12 LTS · CPU-Only (8 GB RAM Target)"]

    VERIFY --> SEALED
    VERIFY --> LLM & DAEMON & VOICE
    HUD <-->|WebSocket / REST| DAEMON
    VOICE <-->|Local Events| DAEMON
    DAEMON <-->|127.0.0.1:8081| LLM
    DAEMON & VOICE & LLM --> OS
```

## Key Features
- **Offline-First AI (No Cloud, No GPU):** Baked-in **`Qwen2.5-1.5B-Instruct-Q4_K_M`** (`ctx=4096`, `q8_0` KV cache) served locally by static `llama-server b13668` (~20.9 tok/s CPU, ~1.84 GB `VmRSS` on 4 vCPUs).
- **Sealed & Immutable at Runtime:** LLM weights, voice models, prompts, schemas, policy, and HUD assets live inside read-only SquashFS (`/usr/share/vision/`, `root:root`, `0444`). Zero runtime model-swapping or policy-editing controls.
- **3-Tier Safety Gate:** `safe` (auto-run), `confirm` (session-bound approval bound to canonical argument hash, 60s expiry, replay-protected, **voice approval prohibited**), `blocked` (hard-denied).
- **28 Registered OS Tools:** System telemetry, audio/brightness, networking, power, files, apps/windows, risk-gated shell, reminders, SQLite memory, clipboard, notifications, integrity & audit inspection.
- **Offline Voice ("Hey Vision"):** `whisper.cpp` (`ggml-tiny.en.bin`) STT + sentence-streaming `piper` TTS (`en_GB-alan-medium.onnx`) with `espeak-ng` fallback & barge-in.
- **Cryptographic Signing Ready:** Ed25519 manifest signing (`vision-sign`) integrated fail-closed into `vision-verify`.

## Hardware Requirements
- **Primary Target:** Quad-core `x86_64` (AVX2), **8 GB RAM**, CPU-only, 8 GB+ USB flash drive.
- **Minimum Exploratory:** Dual-core `x86_64` (SSE4.2), 4 GB RAM (`qwen3-0.6b` preset).
- See [docs/HARDWARE_REQUIREMENTS.md](docs/HARDWARE_REQUIREMENTS.md).

## Download ISO & Reconstruction
Download builds from **[GitHub Releases](https://github.com/urstrrulyasad/AI-Operating-System-/releases)** (`vision-dev` rolling pre-release on `main`, or versioned `v*` tags).

Because Vision OS ISOs (~2.63 GB) exceed GitHub's 2 GiB per-asset limit, releases automatically split into `vision-os-amd64.iso.part-*` with SHA-256 verification scripts:

- **Windows (PowerShell):**
  ```powershell
  .\reconstruct-iso.ps1
  ```
- **Linux:**
  ```bash
  chmod +x reconstruct-iso.sh && ./reconstruct-iso.sh
  ```

## Build from Source

### Windows (Docker Desktop + WSL2)
```powershell
git clone https://github.com/urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
.\scripts\build-iso.ps1
Get-FileHash .\dist\vision-os-amd64.iso -Algorithm SHA256
```
See [docs/WINDOWS_BUILD_GUIDE.md](docs/WINDOWS_BUILD_GUIDE.md).

### Linux (Docker Engine)
```bash
git clone https://github.com/urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
chmod +x scripts/build-iso.sh
./scripts/build-iso.sh
sha256sum dist/vision-os-amd64.iso
```
See [docs/LINUX_BUILD_GUIDE.md](docs/LINUX_BUILD_GUIDE.md).

## Documentation
- [Build from Source](docs/BUILD_FROM_SOURCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Security Architecture](docs/SECURITY_ARCHITECTURE.md)
- [Model Provisioning](docs/MODEL_PROVISIONING.md) · [Replace Sealed LLM & Repack](docs/REPLACE_LLM_AND_REPACK_GUIDE.md) · [Signing Guide](docs/SIGNING_GUIDE.md)
- [USB Boot Guide](docs/USB_BOOT_GUIDE.md) · [CI/CD Pipeline](docs/CI_CD_PIPELINE.md) · [Release Process](docs/RELEASE_PROCESS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)
- Pre-rebranding historical audit evidence: [docs/verification/](docs/verification/) (see [PRE_REBRANDING_NOTICE.md](docs/verification/PRE_REBRANDING_NOTICE.md))

## Known Limitations
- **Live-only ISO:** No permanent disk installer or default persistence in v0.1.
- **Unsigned dev builds:** Production Ed25519 manifest signing is implemented; releases remain unsigned until maintainer signing keys are configured. Secure Boot / `dm-verity` root-hash enrollment is planned.
- **Model accuracy:** Default `Qwen2.5-1.5B-Instruct-Q4_K_M` scored `89.5%` tool selection / `95.3%` argument validity / `100%` JSON validity in stratified real CPU tests — maintainer LoRA fine-tuning is recommended for `≥ 95%` tool selection.
- **Hardware testing:** Bare-metal laptop, Wi-Fi, Bluetooth, and live microphone testing remain pending community/maintainer execution.

## Roadmap
- [ ] Live QEMU BIOS/UEFI automated boot smoke & endurance suite
- [ ] LoRA fine-tuned default Vision OS model (`≥ 95%` tool selection)
- [ ] Enrolled UEFI Secure Boot + `dm-verity` SquashFS verification
- [ ] Optional disk installer & persistent user partition

## Contributing & License
See [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [SECURITY.md](SECURITY.md), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).  
Licensed under the **MIT License** — see [LICENSE](LICENSE).
