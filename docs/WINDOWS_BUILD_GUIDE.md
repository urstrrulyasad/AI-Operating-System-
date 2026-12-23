# Windows Build Guide (Vision OS)

## Prerequisites (Windows 10 / 11)
1. **Git for Windows** (`winget install Git.Git`)
2. **Docker Desktop** with **WSL2 backend** enabled (allocate ≥ 4 CPUs and ≥ 8 GB RAM in Docker Desktop Settings → Resources)
3. **Node.js 20+** (`winget install OpenJS.NodeJS.LTS`) — builds the static HUD bundle before ISO packing
4. **uv** (`irm https://astral.sh/uv/install.ps1 | iex`) — optional for running local daemon/voice tests
5. **QEMU** (optional, for boot-testing): `winget install SoftwareFreedomConservancy.QEMU`
6. ≥ **25 GB free disk space**

## Build the ISO

```powershell
git clone https://github.com/urstrrulyasad/AI-Operating-System-.git
cd AI-Operating-System-
.\scripts\build-iso.ps1
```

Optional flags:
- `.\scripts\build-iso.ps1 -Preset qwen3-0.6b` *(smaller, ultra-slim Q8_0 model)*
- `.\scripts\build-iso.ps1 -KernelSource backports` *(newer Debian backports kernel)*
- `.\scripts\build-iso.ps1 -CpuArch sse42` *(older CPUs without AVX2)*
- `.\scripts\build-iso.ps1 -Clean` *(wipe cached `live-build` workspace)*

## Expected Output & Checksum

Output ISO: `dist\vision-os-amd64.iso`

```powershell
Get-FileHash .\dist\vision-os-amd64.iso -Algorithm SHA256
```

## Boot-Test in QEMU (8 GB RAM, CPU-Only)

```powershell
.\scripts\run-qemu.ps1 -RamMB 8192 -Cpus 4
```

## Cached Rebuild & Model Repack
After the first full build, Docker volume `vision-rootfs-cache` caches the models, compiled static `llama-server` / `whisper-cli`, and Debian chroot. Run `.\scripts\repack-iso.ps1` after replacing `iso\model-pack\vision-llm.gguf` to repack in ~2–4 minutes.

## Common Docker TLS / Proxy Issues
If `docker pull debian:trixie` fails with `x509: certificate signed by unknown authority`:
- Check corporate/proxy HTTPS inspection certificates — **do not disable TLS verification**.
- Export your IT-approved root CA `.crt` and add it to Docker Desktop's VM trust store, then retry.
