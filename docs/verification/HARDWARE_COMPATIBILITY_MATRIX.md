# Ultron OS — Hardware Compatibility Matrix

> **Honest reporting notice:** None of the physical hardware rows below have been tested on bare metal yet. Every row reflects architectural readiness (`DESIGNED`) vs actual test status (`BLOCKED`).

| Hardware Category | Design Support in ISO | Verification Status | Notes |
| :--- | :--- | :--- | :--- |
| Intel x86_64 (AVX2) | `llama-server` AVX2/FMA/F16C | **BLOCKED** | Requires physical/VM test |
| AMD x86_64 (AVX2) | `llama-server` AVX2/FMA/F16C | **BLOCKED** | Dev host is Ryzen 5 7535U (not booted as ISO) |
| Older SSE4.2-only CPUs (no AVX2) | `run_llama_server.sh` checks `/proc/cpuinfo` for `avx2`; falls back to `llama-server-sse42` if built | **PARTIAL** | `build-iso.sh` builds 1 arch per run; dual-binary shipping recommended later |
| Integrated Intel / AMD GPUs | Mesa + Wayland (`labwc`) | **BLOCKED** | CPU-only LLM by design; GPU used only for display |
| Wi-Fi adapters | `firmware-linux-free` + `network-manager` | **BLOCKED** | Proprietary Wi-Fi firmware may require `firmware-iwlwifi` / `firmware-realtek` (non-free-firmware enabled) |
| Ethernet | Debian 6.12 LTS kernel drivers + `nmcli` | **BLOCKED** | Pending QEMU/bare-metal test |
| Bluetooth | Not bundled in lean v0.1 package list | **NOT INCLUDED** | Add `bluez` if needed |
| USB flash drives / keyboards / touchpads | Debian kernel + libinput (`labwc`) | **BLOCKED** | Pending bare-metal test |
| Audio (ALSA / PipeWire / USB mic) | `pipewire`, `pipewire-pulse`, `wireplumber`, `alsa-utils` | **BLOCKED** | Headless fallback verified in unit tests |
| External monitors / DPI / resolutions | Wayland `labwc` + Chromium `--ozone-platform-hint=auto` | **BLOCKED** | Pending live test |
| Laptop battery / suspend / resume / thermals | `psutil` battery/thermal reads; `systemctl suspend` | **BLOCKED** | Pending laptop test |
