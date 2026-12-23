# Ultron OS — Known Issues & Open Items

| ID | Severity | Area | Description | Status / Mitigation |
| :--- | :--- | :--- | :--- | :--- |
| KI-01 | High (Blocker) | Build / Environment | Docker Desktop proxy HTTPS CA not trusted (`x509: certificate signed by unknown authority`), blocking `debian:trixie` pull and ISO generation. | Open — import authorized root CA into Docker VM. |
| KI-02 | High (Blocker) | Verification | QEMU not installed on Windows host; BIOS/UEFI boot & 8 GB RAM tests cannot execute here. | Open — install QEMU (`winget install SoftwareFreedomConservancy.QEMU`). |
| KI-03 | High (Blocker) | Verification | Real GGUF CPU inference (`eval_500_cases.jsonl`), `whisper.cpp` STT, and `piper` TTS live execution pending ISO/model fetch. | Open — execute once KI-01 resolved. |
| KI-04 | Medium | Sealed Security | `manifest.sha256` is unsigned SHA-256; protects against unprivileged users & LLM, NOT compromised `root` or offline disk rewrite. | Architectural limit documented in `THREAT_MODEL.md`; roadmap: Ed25519 signing + Secure Boot + `dm-verity`. |
| KI-05 | Medium | Supply Chain | `fetch_model.sh` and `fetch_voice_models.sh` do not yet pin exact upstream SHA-256 digests. | Pin hashes after first verified download. |
| KI-06 | Medium | Hardware | `build-iso.sh` builds a single `llama-server` ISA (`avx2` or `sse42`) per run. | Build dual binaries if targeting mixed old/new CPUs. |
| KI-07 | Medium | Security / UX | `ULTRON_API_TOKEN` is opt-in (empty in single-user kiosk mode); local non-browser processes running as `ultron` can call `127.0.0.1:8765`. | Recommend auto-generating per-boot token into `/run/ultron/` readable only by HUD/voice. |
| KI-08 | Medium | Updates / Ops | No signed offline OTA updater, rollback mechanism, or DB/config schema migration engine in v0.1. | Maintainer repacks full ISO via `scripts/repack-iso.ps1`. |
| KI-09 | Low | Voice | Pure-Python RMS VAD lacks neural noise suppression (may trigger on loud fan/background noise). | Mitigated via `strict=True` wake mode & `Super+Space` PTT. |
| KI-10 | Low | Test Warning | `fastapi.testclient` emits Starlette deprecation notice recommending `httpx2`. | Cosmetic only; all 49 tests pass. |
| KI-11 | Low | Audit | Hash-chained SQLite audit log detects edits/deletes/truncation, not full chain rewrite by someone holding write access to `ultron.db`. | Optional off-box anchor export recommended for high-security deployments. |
| KI-12 | Low | Installer | ISO is live-only (`debian-installer` disabled); no default disk persistence. | Documented in `ISO_BOOT_TEST_REPORT.md`. |
