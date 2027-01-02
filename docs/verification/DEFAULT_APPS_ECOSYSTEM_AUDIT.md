# Vision OS — Default Application Ecosystem Audit & Architecture Report

**Date:** 2026-12-25  
**Target:** Debian 13 (Trixie), Linux 6.12 LTS, Wayfire (Wayland + XWayland), CPU-only, 8 GB RAM  
**Author / Owner:** Built by Ansar Shaikh  
**Build Constraint:** Per user instruction, the **new** Wayfire + Calamares + Control Center + Vision Store ISO has **not** been rebuilt yet. Verification results below separate (1) tests actually executed against the current repo & previously built cached ISO chroot, (2) configured items awaiting the next ISO rebuild, and (3) items BLOCKED on live QEMU / bare-metal execution.

---

## 1. Exact Measured Debian 13 Package Sizes (`--no-install-recommends`)

Measured directly inside `debian:trixie` via `apt-get --print-uris`:

| Package Bundle | Download Size | Packages | Architectural Decision |
|---|---:|---:|---|
| `upower`, `power-profiles-daemon`, `gnome-keyring`, `libsecret-tools`, `at-spi2-core` | `39.8 MiB` | 126 | **Included by default** (essential power, keyring, and AT-SPI2 accessibility) |
| `orca`, `speech-dispatcher` | `59.8 MiB` | 198 | **Included by default** (real screen reader & accessibility support) |
| `libreoffice-writer`, `libreoffice-calc`, `libreoffice-impress` | `136.5 MiB` | 153 | **Optional via Vision Store** (keeps ISO lean & avoids extra RAM pressure when unused; installable offline-ready via APT or Flathub when online) |
| `gnome-software`, `gnome-software-plugin-flatpak` | `36.3 MiB` | 126 | **Replaced by custom `vision-store`** (avoids persistent background PackageKit daemon RAM overhead on 8 GB systems) |

---

## 2. Actual Cached ISO Chroot Verification (`vision-app-diag`)

Executed against the **previously built** cached chroot (`/cache/vision-rootfs/chroot`, pre-Wayfire/Calamares rebuild):

- **Desktop entries checked:** `33` entries, **`0` errors**.
- **MIME defaults (6/6 verified):**
  - `text/plain` → `org.xfce.mousepad.desktop`
  - `application/pdf` → `org.gnome.Evince.desktop`
  - `image/png` → `org.xfce.ristretto.desktop`
  - `video/mp4` → `vlc.desktop`
  - `inode/directory` → `thunar.desktop`
  - `x-scheme-handler/https` → `chromium.desktop`
- **Compatibility verified `true`:** `libfuse2` (AppImage legacy), `flathub_configured` (`gpg-verify=true`, `gpg-verify-summary=true`), `portal_wlr`, `portal_gtk`, `upower`, `gnome_keyring`.
- **Missing only because the new ISO has not been rebuilt yet (all added in `iso/package-lists/vision.list.chroot` & `iso/includes.chroot/`):** `wayfire`, `waybar`, `wf-dock`, `fuzzel`, `mako`, `swaybg`, `swaylock`, `swayidle`, `grim`, `gnome-system-monitor`, `gparted`, `nm-connection-editor`, `blueman-manager`, `zram-generator.conf`, `earlyoom`, `power-profiles-daemon`, `orca`, `vision-control-center`, `vision-store`, `vision-app-diag`.

---

## 3. New Components Implemented

1. **Dynamic Zero-Hardcode App Discovery (`daemon/vision_daemon/app_discovery.py`):**
   - Scans standard XDG `.desktop` dirs (Debian `.deb`, Flatpak exports, user-local).
   - Rejects `Hidden=true`, `NoDisplay=true`, `Terminal=true`, shell metacharacters (`;`, `&`, `|`, `` ` ``, `$`, `<`, `>`, `\`, `\n`, `\r`), and escalation/shell binaries (`sudo`, `su`, `pkexec`, `doas`, `sh`, `bash`, `env`).
   - Strips XDG field codes (`%u`, `%U`, `%f`, `%F`, etc.) and launches via `argv` list with `shell=False`.
   - Fuzzy-matches natural-language requests (`"open vlc"`, `"open pdf viewer"`, `"open video"`) with zero hardcoded app names.
   - Integrated into `VisionAgent.handle_prompt()` (`daemon/vision_daemon/agent.py`) with full `AuditLog` recording.
2. **Vision Control Center (`iso/includes.chroot/usr/local/bin/vision-control-center`):**
   - Unified GTK3 control panel wrapping `nmcli`/`nm-connection-editor`, `blueman-manager`, `wpctl`/`pavucontrol`, `upower`/`powerprofilesctl`, `wcm`/`vision-toggle-motion`, `vision-store`, `gnome-system-monitor`, `orca`, `vision-verify`, and `vision-app-diag`. Zero extra background daemons.
3. **Vision Store (`iso/includes.chroot/usr/local/bin/vision-store`):**
   - Strict regex validation for APT package names (`^[a-z0-9][a-z0-9+.\-]{1,63}$`) and Flatpak reverse-DNS IDs (`^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_\-]+){2,}$`).
   - `shell=False` everywhere; privileged APT install/remove requires authenticated `pkexec` user approval; graceful offline error handling.
4. **Application Ecosystem Diagnostics (`iso/includes.chroot/usr/local/bin/vision-app-diag`):**
   - Audits 41 required binaries, `.desktop` files, MIME associations, Flatpak/Flathub GPG, FUSE2/3, XDG portals, `zram`, `earlyoom`, `upower`, `power-profiles-daemon`, `gnome-keyring`, and `orca` (human summary or `--json`).

---

## 4. Security & Privilege Isolation Status

- **Arbitrary shell execution blocked:** Verified in `daemon/tests/test_app_discovery.py` (`parse_safe_exec` rejects `sh -c`, `sudo`, `pkexec`, `; rm -rf /`, `&&`, `|`, `$(...)`, backticks, redirects, newlines).
- **Vision Store injection blocked:** Verified regex guards and zero `shell=True` usage.
- **SafetyGate preserved:** All 28 registered OS tools retain `safe`/`confirm`/`blocked` enforcement; voice cannot auto-approve `confirm` actions.
- **Installer cleanup:** `post-install.sh` + Calamares `packages.conf` remove `calamares`, `calamares-settings-debian`, `live-boot`, `live-config`, `vision-installer`, `vision-welcome`, and live desktop shortcuts on permanently installed SSDs.
- **Duplicate/bloat check:** `labwc` remains installed only as a lightweight emergency fallback; `gnome-software`/PackageKit is omitted in favor of `vision-store`; `gnome-keyring-daemon` starts inside the user session without root.

---

## 5. 8 GB RAM Concurrent Footprint Budget (Measured Baselines + Estimates)

| Component | Physical RAM | Basis |
|---|---:|---|
| Vision Core engine (`4096` ctx, `q8_0` KV) | `1,838 MB` | **Measured** (`REAL_LLM_EVALUATION_RESULTS.json`) |
| `vision-daemon` | `65.4 MB` | **Measured** (Windows baseline) |
| Voice pipeline (idle / active STT+TTS peak) | `~90 MB / ~400 MB` | **Estimated** from component footprints |
| Wayfire + Waybar + `wf-dock` + `mako` + kernel | `~450–650 MB` | **Estimated** (not yet measured live) |
| Chromium (multi-tab) | `~1,000–1,800 MB` | **Estimated** |
| LibreOffice (optional, when running) | `~300–450 MB` | **Estimated** |
| **Total Simultaneous Active** | **`~3.8–5.3 GB`** | Plus **`8 GB zstd zram`** (`vm.swappiness=100`) & `earlyoom` |

---

## 6. Requirement Verification Matrix

| Requirement | Status | Evidence / Notes |
|---|---|---|
| Verified Debian 13 package availability & sizes | **VERIFIED** | `apt-get --print-uris` inside `debian:trixie` |
| Current cached ISO `.desktop` / MIME / FUSE2 / Flathub / portals | **VERIFIED** | `vision-app-diag` on `/cache/vision-rootfs/chroot` (`33` entries, `0` errors, `6/6` MIME OK) |
| Dynamic zero-hardcode app discovery & anti-injection | **VERIFIED** | `daemon/tests/test_app_discovery.py` (**47/47 daemon tests passed**) |
| Power, keyring, AT-SPI2 & Orca added | **CONFIGURED (Pending ISO Rebuild)** | Added to `iso/package-lists/vision.list.chroot` & `wayfire.ini` |
| Vision Control Center & Vision Store | **CONFIGURED & SYNTAX-VERIFIED** | AST/LF/regex tests passed; GUI runtime test pending ISO rebuild |
| Calamares installer-only cleanup | **CONFIGURED (Pending SSD Test)** | `packages.conf` + `post-install.sh` |
| Wayland / XWayland app launch, drag-and-drop, file picker | **BLOCKED** | Requires rebuilding Wayfire ISO & booting in QEMU/hardware |
| Screen lock, suspend/resume, battery & network settings | **BLOCKED** | Requires bare-metal laptop / VM live session |
| Simultaneous Chromium + LibreOffice + Vision Core + Voice 8 GB stress test | **BLOCKED** | Requires rebuilt Wayfire ISO & 8 GB VM execution |
| App startup time / CPU / RAM live benchmark | **BLOCKED** | Requires rebuilt Wayfire ISO boot |
