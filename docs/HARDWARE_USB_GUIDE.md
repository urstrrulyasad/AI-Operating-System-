# Flashing Vision OS to USB & Hardware Testing

`dist\vision-os-amd64.iso` is a **hybrid BIOS + UEFI** image bootable on real 8 GB RAM CPU-only laptops and desktops.

## Flash to USB (Windows)
1. Download **Rufus** or **BalenaEtcher**.
2. Select `d:\Projects\os\dist\vision-os-amd64.iso`.
3. Select your USB drive (≥ 8 GB recommended) and write in **DD Image mode** (Rufus) or default mode (Etcher).
4. Reboot, enter the boot menu (`F12` / `Esc` / `F9`), and select the USB drive.

## First Boot Shortcuts (`labwc` Wayland)
- `Super + Space` — Push-to-talk voice trigger (or click mic in HUD)
- `Super + Return` — Open native `foot` terminal
- `Super + E` — Open `thunar` file manager
- `Super + M` — Toggle microphone mute
