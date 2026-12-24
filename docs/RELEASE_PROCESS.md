# Release Process

Vision OS uses **two GitHub Releases channels** driven automatically by `.github/workflows/build-iso.yml` and `.github/workflows/release.yml`:

1. **Rolling Development Pre-Release (`vision-dev`):**
   - Triggered on every push to `main`.
   - Marked **pre-release**; never marked `latest`.
   - Contains commit SHA, timestamp, verification report, SBOM, checksums, and split ISO parts + reconstruction scripts (if > 1,900 MiB).
2. **Immutable Versioned Releases (`v*`):**
   - Triggered by pushing a Git tag (`v0.1.0-alpha.1`, `v0.2.0-beta.1`, `v1.0.0`).
   - Tags containing `-` (alpha/beta/rc) are automatically marked **pre-release**.
   - Stable tags (`v1.0.0`) require all mandatory release gates (CI, security, QEMU boot, real LLM eval, signing when configured).

## Single-ISO Release Package (< 2 GiB GitHub Limit)
By defaulting to **`Qwen3-0.6B-Q8_0`** (`~610 MiB`), `xz`-compressed SquashFS + `xz`-compressed initramfs, and stripping non-runtime docs/man/non-English locales, `vision-os-amd64.iso` fits comfortably under GitHub's **2 GiB** per-asset limit (~`1.8–1.9 GiB`).

The pipeline publishes **strictly ONLY `vision-os-amd64.iso`** as the release asset, with the SHA-256 checksum, commit SHA, build timestamp, kernel, model ID, and signing status embedded in the release notes. `build-iso.yml` enforces a hard gate failing the build if the ISO ever reaches `2 GiB`.
