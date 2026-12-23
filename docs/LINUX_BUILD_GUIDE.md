# Linux Build Guide (Vision OS)

## Supported Hosts
Ubuntu 22.04/24.04, Debian 12/13, Fedora 40+, Arch Linux (`x86_64`, ≥ 4 CPU threads, ≥ 8 GB RAM, ≥ 25 GB free disk).

## Prerequisites
- **Docker Engine** (running; user in `docker` group or `sudo`)
- **Node.js 20+** and **npm**
- **Git**

## Build the ISO

```bash
git clone https://github.com/urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
chmod +x scripts/build-iso.sh
./scripts/build-iso.sh
```

Optional positional arguments:
```bash
./scripts/build-iso.sh qwen3-0.6b trixie avx2
```

## Verify Checksum

```bash
sha256sum dist/vision-os-amd64.iso
```

## Run Full Local Verification Suite

```bash
chmod +x scripts/verify-all.sh
./scripts/verify-all.sh
```

## Boot-Test in QEMU

```bash
qemu-system-x86_64 -m 8192 -smp 4 -cpu max -cdrom dist/vision-os-amd64.iso -boot d -vga virtio
```
*(Add `-enable-kvm` on Linux hosts with hardware virtualization enabled.)*
