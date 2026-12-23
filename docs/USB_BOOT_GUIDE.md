# USB Boot Guide

`dist/vision-os-amd64.iso` is a **live-only hybrid BIOS + UEFI ISO**.

1. Flash to a ≥ 8 GB USB drive using **Rufus (DD Image mode)**, **BalenaEtcher**, or `dd`:
   ```bash
   sudo dd if=dist/vision-os-amd64.iso of=/dev/sdX bs=4M status=progress oflag=sync
   ```
2. Reboot, open your firmware boot menu (`F12` / `F9` / `Esc`), and select the USB drive.
3. On boot, Vision OS logs into `labwc` Wayland and launches the fullscreen HUD.

**Shortcuts:** `Super+Space` (push-to-talk `"Hey Vision"`), `Super+Return` (`foot` terminal), `Super+E` (`thunar` files), `Super+M` (mute mic).

> **Note:** v0.1 is **live-only** (no permanent disk installer or default persistence). Runtime changes reset on reboot.
