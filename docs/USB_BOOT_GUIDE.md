# USB Boot Guide

Vision OS is a **live-only hybrid BIOS + UEFI ISO**. Use a verified
`vision-os-amd64.iso`, not a numbered part or source ZIP. See the
[download and verification instructions](../README.md#download-iso--reconstruction).
The example below assumes a local build; substitute your actual image path
(e.g. `vision-preview/vision-os-amd64.iso`) if you downloaded it.

**Warning:** Flashing erases the entire target disk. Back up the USB first.
On Linux check the device model and size with `lsblk -o NAME,MODEL,SIZE,TRAN,MOUNTPOINTS`
before and after plugging it in. Unmount the USB's partitions first.
Replace `/dev/sdX` with the verified USB disk, never an internal drive.
If unsure, stop and use a graphical image writer.

1. Flash to a ≥ 8 GB USB drive using **Rufus (DD Image mode)**, **BalenaEtcher**, or `dd`:
   ```bash
   sudo dd if=dist/vision-os-amd64.iso of=/dev/sdX bs=4M status=progress oflag=sync
   ```
2. Reboot, open your firmware boot menu (`F12` / `F9` / `Esc`), and select the USB drive.
3. On boot, Vision OS logs into `labwc` Wayland and launches the fullscreen HUD.

**Shortcuts:** `Super+Space` (push-to-talk `"Hey Vision"`), `Super+Return` (`foot` terminal), `Super+E` (`thunar` files), `Super+M` (mute mic).

> **Note:** v0.1 is **live-only** (no permanent disk installer or default persistence). Runtime changes reset on reboot.
