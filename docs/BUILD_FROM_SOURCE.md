# Build Vision OS from Source

**Vision OS** (*Intelligence. Built In.*) is a sealed, offline-first, AI-native Linux live operating system built on **Debian 13 (Trixie)** and **Linux 6.12 LTS** for **8 GB RAM, CPU-only** machines.

## Clone the Repository

**SSH:**
```bash
git clone git@github.com:urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
```

**HTTPS:**
```bash
git clone https://github.com/urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
```

## Hardware & Build Requirements

| Requirement | Build Host | Runtime Target |
| :--- | :--- | :--- |
| CPU | 4+ threads (`x86_64` AVX2 recommended) | 4+ threads (`x86_64` AVX2; SSE4.2 build flag available) |
| RAM | 8 GB+ (16 GB comfortable) | **8 GB RAM** (CPU-only, no GPU required) |
| Disk | **25+ GB free** (Docker + cache + ISO) | USB flash drive ≥ 8 GB |
| Network | **Internet required at build time** (Debian packages, Hugging Face models, GitHub sources) | **100% offline at runtime** |

## Guides
- **Windows:** [WINDOWS_BUILD_GUIDE.md](WINDOWS_BUILD_GUIDE.md)
- **Linux:** [LINUX_BUILD_GUIDE.md](LINUX_BUILD_GUIDE.md)
- **Model Provisioning:** [MODEL_PROVISIONING.md](MODEL_PROVISIONING.md)
- **Replace Sealed LLM & Repack:** [REPLACE_LLM_AND_REPACK_GUIDE.md](REPLACE_LLM_AND_REPACK_GUIDE.md)
- **USB Boot:** [USB_BOOT_GUIDE.md](USB_BOOT_GUIDE.md)
- **Troubleshooting:** [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Expected Output & Verification
- ISO: `dist/vision-os-amd64.iso` (~2.63 GB, hybrid BIOS + UEFI, live-only)
- Checksum: `dist/vision-os-amd64.iso.sha256`
- Verify on Linux: `sha256sum dist/vision-os-amd64.iso`
- Verify on Windows: `Get-FileHash .\dist\vision-os-amd64.iso -Algorithm SHA256`
