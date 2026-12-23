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

## Splitting Large ISOs (> 2 GiB GitHub Limit)
GitHub caps individual release assets at **2 GiB**. `build-iso.yml` automatically splits ISOs > 1,900 MiB into `vision-os-amd64.iso.part-001`, `.part-002`, etc., alongside `ISO_PARTS_MANIFEST.txt`, `PART_SHA256SUMS`, `SHA256SUMS`, `reconstruct-iso.ps1`, and `reconstruct-iso.sh`.
