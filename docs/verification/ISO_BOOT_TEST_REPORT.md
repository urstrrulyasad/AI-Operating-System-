# Ultron OS — ISO Build & Boot Test Report (Phase 19 Update)

## Build Status: **PASS — REAL HYBRID BIOS+UEFI ISO BUILT!**

- **Output file:** `D:\Projects\os\dist\ultron-os-amd64.iso`
- **Size:** **`2,824,273,920` bytes (`2.63 GB`)**
- **SHA-256:** **`098a047f75e399ccdb76003d104b22e19fe02fceb34649721fb00d28baef651a`**
- **Base OS / Kernel:** Debian `13.8 (trixie)` / `linux-image-6.12.122+deb13-amd64` (`vmlinuz` `12 MB`, `initrd.img` `128 MB`, `dm-verity` hook confirmed present in `live-boot`)
- **Compression:** `zstd` SquashFS (`1,379,040` sectors)
- **Live-only:** Yes (`--debian-installer false`; no default disk persistence).

## Verified Inside Built ISO & Chroot
| Check | Status | Evidence |
| :--- | :--- | :--- |
| Docker `debian:trixie` pull & `ultron-iso-builder:trixie` build | **PASS** | `sha256:74e757e5...` |
| Static `llama-server b13668` (23 MB) & `whisper-cli v1.7.4` (1.6 MB) | **PASS** | `ldd`: zero missing shared libs |
| Real `piper-tts 1.9.2` + `onnxruntime 1.32.0` on Python 3.13 | **PASS** | Installed in `/opt/ultron/venv` |
| El Torito BIOS boot image | **PASS** | `/isolinux/isolinux.bin` (`isohybrid-suitable`, LBA `1799`) |
| El Torito UEFI boot image | **PASS** | `/boot/grub/efi.img` (`6656` sectors, LBA `135`) |
| `/usr/share/ultron` permissions | **PASS** | `root:root`, dirs `0555`, files `0444` |
| Real `ultron-verify` inside chroot | **PASS** | `OK (12 files verified, model=6a1a2eb6d156, mode=sealed)` |
| All 5 `systemd` units enabled | **PASS** | `NetworkManager`, `ultron-verify`, `ultron-llm`, `ultron-daemon`, `ultron-voice` |
| **QEMU BIOS / UEFI live boot (8 GB RAM, CPU-only)** | **BLOCKED** | QEMU not installed on Windows host (`winget install SoftwareFreedomConservancy.QEMU`) |
| **Fast repack (`repack-iso.ps1`)** | **READY / NOT YET RE-RUN** | Cached rootfs + `iso-tree` populated in `ultron-rootfs-cache` |
