# CI/CD Pipeline

| Workflow | File | Triggers | Purpose |
| :--- | :--- | :--- | :--- |
| **CI** | `.github/workflows/ci.yml` | Push (all branches), PR → `main`, dispatch | Python tests (daemon, LLM, voice), 520-case schema check, HUD `tsc` + build, shell lint, ISO split/reconstruct round-trip |
| **Build ISO** | `.github/workflows/build-iso.yml` | Push → `main`, tags `v*`, dispatch | Full Debian 13 Docker ISO build, `xorriso` BIOS+UEFI check, optional QEMU smoke test, auto-split > 1,900 MiB, uploads release bundle |
| **Release** | `.github/workflows/release.yml` | Completion of Build ISO | Publishes rolling `vision-dev` pre-release on `main` or immutable versioned release on `v*` tags |
| **Security** | `.github/workflows/security.yml` | Push/PR → `main`, weekly Mon 06:00 UTC, dispatch | `bandit`, `pip-audit`, `ShellCheck`, `npm audit`, `Gitleaks` |

> **Hosted runner note:** Standard `ubuntu-latest` runners have ~14 GB free disk initially; `build-iso.yml` cleans unused SDKs first so the Debian 13 ISO build fits cleanly. If needed, a self-hosted runner with 40+ GB SSD and KVM acceleration can be attached later.
