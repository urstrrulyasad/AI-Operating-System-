# Contributing to Vision OS

1. Fork the repository and create a feature branch from `main`.
2. Make focused changes preserving offline-first, CPU-only, 8 GB RAM compatibility and sealed security controls.
3. Run the local verification suite before opening a PR:
   - Windows: `.\scripts\verify-all.ps1`
   - Linux: `./scripts/verify-all.sh`
4. Ensure no `.iso`, `.gguf`, `.onnx`, `.bin`, `.pem`, `.key`, `.env`, or compiled binaries are staged.
5. Open a pull request against `main` using the PR template. All CI and security checks must pass.
