# Phase 16 — Host Remediation Report

- **Date:** `2026-12-24`
- **Host:** Windows 11 Pro (`10.0.26200`), AMD Ryzen 5 7535U (12 threads), 31.3 GB RAM.

## Docker TLS Diagnosis & Resolution
- **Root cause observed earlier:** Docker Desktop `29.1.3` VM (`http.docker.internal:3128`) previously returned `x509: certificate signed by unknown authority` for `auth.docker.io`.
- **TLS chain verified (read-only):** `CN=auth.docker.io` → `CN=YE1, O=Let's Encrypt, C=US` → `CN=Root YE, O=ISRG, C=US` → `CN=ISRG Root X2` (`ChainStatus: empty` = completely valid).
- **Resolution:** Verified cleanly with **zero TLS bypass**: `docker pull debian:trixie` succeeded (`sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c`, Debian `13.8`), and `ultron-iso-builder:trixie` built cleanly.
- **Note on Hugging Face LFS CDN:** Windows `curl.exe` (Schannel) hit `SEC_E_UNTRUSTED_ROOT` on HF's redirect, while **Debian 13's `ca-certificates 20250419+deb13u1` inside Docker** validated TLS strictly and downloaded/SHA-256-verified all 4 models cleanly with zero bypass.

## Verification Tool Inventory
| Tool | Status | Notes |
| :--- | :--- | :--- |
| `docker` (`29.1.3`) | **AVAILABLE** | Built `ultron-iso-builder:trixie` & real ISO |
| `bandit` (via ephemeral `uvx`) | **EXECUTED** | `0 HIGH`, `0 MEDIUM`, `34 LOW` (3,493 LOC) |
| `pip-audit` (via ephemeral `uvx`) | **EXECUTED** | `0` vulns in both `daemon` and `voice` venvs |
| `npm audit` | **EXECUTED** | `0` vulns across 188 Node.js packages |
| `qemu-system-x86_64` | **NOT INSTALLED** | Requires user approval (`winget install SoftwareFreedomConservancy.QEMU`) |
| `shellcheck`, `trivy`, `semgrep`, `gitleaks`, `syft`, `playwright` | **NOT INSTALLED** | Deferred (no global host install without approval) |
