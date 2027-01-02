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
- **Interrupted desktop actions:** Stop prevents further steps, not actions already sent. If the desktop receipt is lost or invalid, Vision flags `outcome_unknown: true` even after Stop or replacement. It does not retry automatically. Check the desktop before repeating the action. The local daemon retains only one anonymous notice for the mirrored session, including when the HUD was offline. The HUD shows it through replacement replies and same-session reconnects until explicitly dismissed, expired after ten minutes, or the daemon moves to another session. It is not saved to disk, does not replay cancelled speech, and does not retry or authorize any action.
- **28 Registered OS Tools:** System telemetry, audio/brightness, networking, power, files, apps/windows, risk-gated shell, reminders, SQLite memory, clipboard, notifications, integrity & audit inspection.
- **Offline Voice ("Hey Vision"):** `whisper.cpp` (`ggml-tiny.en.bin`) STT + sentence-streaming `piper` TTS (`en_GB-alan-medium.onnx`) with `espeak-ng` fallback & barge-in.
- **Cryptographic Signing Ready:** Ed25519 manifest signing (`vision-sign`) integrated fail-closed into `vision-verify`.

## Hardware Requirements
- **Primary Target:** Quad-core `x86_64` (AVX2), **8 GB RAM**, CPU-only, 8 GB+ USB flash drive.
- **Minimum Exploratory:** Dual-core `x86_64` (SSE4.2), 4 GB RAM (`qwen3-0.6b` preset).
- See [docs/HARDWARE_REQUIREMENTS.md](docs/HARDWARE_REQUIREMENTS.md).

## Download ISO & Reconstruction
The [rolling development preview](https://github.com/urstrrulyasad/AI-Operating-System-/releases/tag/vision-dev)
is **unsigned and live-only**. It is not a permanent installer. Save the image
on your computer first, not directly on the USB. Back up your USB before
flashing: writing the image erases the selected drive.

### One-command download from a source checkout

Run **one** of these commands from the repository root with Python 3.11+
(no packages required). The tool downloads only public metadata and image
data, never executes release scripts, and never flashes a drive.

```bash
# Linux or macOS
python3 scripts/download-vision.py --output-dir ./vision-preview
```
```powershell
# Windows
py -3 scripts/download-vision.py --output-dir .\vision-preview
```

Use a new private folder on a local filesystem that supports hard links
(e.g. NTFS, ext4 or APFS). Allow **twice the image size** in free space.
Add `--check` to inspect metadata without downloading the image, or
`--tag vX.Y.Z` to select an existing versioned release. Retry the same command
after an interruption: completed parts are reused and verified again. A new
rolling build may need more space. If a cached part fails verification,
start in a fresh folder. After success, keep `vision-os-amd64.iso`; the
`.vision-downloads` cache is no longer needed.

The downloader looks up the tag through the GitHub API, then uses
the repository’s public release links for each file without credentials.
It checks each file against the size and SHA-256 from that lookup. If the
rolling preview changes mid-transfer, mismatched files are refused. If
the rolling release is briefly missing or its required assets are still
uploading, metadata checks retry twice (after 2 and 4 seconds) from a
fresh snapshot. This never retries invalid manifests, rate limits or ISO
transfers automatically. If the preview remains unavailable, retry later
or use a previously verified retained image. If GitHub limits the lookup,
wait or use the manual steps below. Keep any recorded pins when retrying.

### Retain a previously tested preview for recovery

The rolling preview is replaced by newer builds. Keep a previously tested ISO
in a separate folder, and record its full SHA-256 and commit in a trusted
location separately from the image. A recorded digest pins the exact bytes,
not publisher identity. To refuse a changed download, add
`--expected-sha256 <recorded-digest>` to the download command above.
Also use `--expected-release-commit <recorded-commit>` to require the
expected build commit (40 lowercase hexadecimal characters). These pins
check release metadata and image integrity, not publisher authenticity.
Both apply to `--check` and downloads, including after metadata retries.

Before using the retained ISO to recover from an incompatible new preview,
verify it locally with Python 3.11+ (no internet or packages required):

```bash
python3 scripts/download-vision.py --verify-local ./previous/vision-os-amd64.iso --expected-sha256 <recorded-digest>
```

On Windows use `py -3` instead of `python3`. Substitute the actual 64-digit
hexadecimal digest, without angle brackets. If verification fails, do not
flash the image. The tool never writes to the retained file or USB. See the
[USB boot guide](docs/USB_BOOT_GUIDE.md) to boot the verified older image;
this is **not** an in-place system rollback, data restoration, or signature
verification. Keep separate backups of personal data.

### Offline verification of a separately signed recovery image

The public rolling preview remains **unsigned**. This optional verifier is for
a retained image for which you already have an authenticated checksum record,
a detached signature, an independently trusted Ed25519 public key, and the
expected commit recorded through a trusted channel. Do not trust a key simply
because it was downloaded alongside the ISO. The command refuses missing or
invalid signatures and never falls back to checksum-only verification.

Use Python 3.11+ with the project's existing `cryptography>=43.0.0` dependency
installed in your trusted Python environment:

```bash
python3 scripts/download-vision.py --verify-signed-local ./previous/vision-os-amd64.iso --checksum-record ./previous/ISO_CHECKSUM_V1.txt --signature ./previous/ISO_CHECKSUM_V1.txt.sig --trusted-public-key ./trusted/recovery.pub.pem --expected-commit <recorded-commit>
```

On Windows use `py -3` instead of `python3` with the same arguments. Replace
the placeholder with the actual 40 lowercase hexadecimal characters. The
verification record format is exactly three ASCII lines (LF, including after
the last line):

```text
Vision OS ISO checksum v1
commit=<40 lowercase hexadecimal characters>
sha256=<64 lowercase hexadecimal characters>  vision-os-amd64.iso
```

Use the literal header, two spaces before the filename, and no placeholders
in a real record. The signature must cover these exact bytes using Ed25519
and be canonical standard Base64 with a final LF; the public key must be a
PEM-encoded Ed25519 public key (SubjectPublicKeyInfo). The verifier checks
the signature, expected commit, and retained ISO SHA-256 offline; it does not
issue signatures, fetch trust roots, install or roll back a system, establish
freshness, or replace independent testing and backups. No signed release or
publisher key is currently provided by the public preview.

### Manual download (also works if GitHub API limits are reached)

1. Open [Releases](https://github.com/urstrrulyasad/AI-Operating-System-/releases).
   Use **Assets**, not the source ZIP. Use a fresh folder for each build.
2. Download **all** numbered `vision-os-amd64.iso.part-*` files from the same
   build, plus `ISO_PARTS_MANIFEST.txt`, `PART_SHA256SUMS`, `SHA256SUMS` and
   your platform's reconstruction script. If a single ISO is offered instead,
   download it and `SHA256SUMS`, then skip reconstruction.
3. Review the script and run it from the download folder:
   - Windows PowerShell: `.\reconstruct-iso.ps1`
   - Linux (GNU coreutils): `bash reconstruct-iso.sh`
4. Compare the final SHA-256 against the first field of `SHA256SUMS`:
   Windows `Get-FileHash .\vision-os-amd64.iso -Algorithm SHA256` or Linux
   `sha256sum vision-os-amd64.iso`. If anything differs, **do not flash**.

Checksums catch incomplete or mixed downloads, not a compromised publisher.
The preview can change between downloads. See the [USB boot guide](docs/USB_BOOT_GUIDE.md)
for the next step.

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
