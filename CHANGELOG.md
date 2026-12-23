# Changelog

## v0.1.0 (Phase 32 — Vision OS Rebrand & Automated Distribution)
- Rebranded active codebase from **Ultron OS** to **Vision OS** (assistant **Vision**, wake word `"Hey Vision"`, ISO `vision-os-amd64.iso`).
- Preserved historical pre-rebranding verification evidence under `docs/verification/` with `PRE_REBRANDING_NOTICE.md`.
- Added GitHub Actions pipelines: `ci.yml`, `build-iso.yml`, `release.yml`, `security.yml`, and `dependabot.yml`.
- Added ISO split/reconstruction tooling (`split-iso.sh`, `reconstruct-iso.sh`, `reconstruct-iso.ps1`) for GitHub's 2 GiB per-asset limit.
- Added comprehensive build, security, signing, hardware, and release documentation.
- Added open-source governance files (`LICENSE`, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, issue/PR templates).
