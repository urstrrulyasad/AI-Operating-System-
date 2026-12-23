# Optional Newer Linux Kernel Drop-In

By default Vision OS uses **Debian 13 (Trixie)'s signed `linux-image-amd64` (6.12 LTS)** kernel.
To upgrade to a newer prebuilt kernel without writing any kernel code:

- **Option A (`trixie-backports`):** Run `.\scripts\build-iso.ps1 -KernelSource backports`.
- **Option B (Mainline `.deb`):** Place `linux-image-*.deb` (and matching `linux-modules-*.deb` if split) into this folder and run `.\scripts\build-iso.ps1 -KernelSource deb`.
