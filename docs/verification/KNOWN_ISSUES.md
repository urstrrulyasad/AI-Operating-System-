# Vision OS — Known Issues & Open Items

Updated 2026-12-25. This file tracks release limitations rather than treating historical
build obstacles as current failures. See the verification reports for historical evidence.

| Area | Current status | Required follow-up |
| :--- | :--- | :--- |
| Wi-Fi discovery | Native Wi-Fi picker, desktop launcher, NetworkManager integration and common laptop firmware added. | Test scanning, connection and reconnect on physical Intel, Realtek, Broadcom, Atheros and MediaTek adapters. In Try mode profiles are not guaranteed to persist across reboot. |
| Wi-Fi authentication | WPA/WPA2 Personal, WPA3 Personal, open and Enhanced Open profiles supported by the picker. | Verify with real access points. Hidden, enterprise/802.1X, legacy security and editing saved credentials use the advanced NetworkManager editor. Other chipsets may require additional firmware/drivers. |
| Boot & installation | CI builds hybrid BIOS/UEFI ISO and checks image structure. Optional QEMU smoke test is not a boot guarantee. | Confirm live and installed boots (BIOS/UEFI), disconnected first boot, Calamares install, sleep/resume and 8 GB CPU-only behavior on actual hardware. |
| Voice | Continuous offline voice capture, mute handling and desktop execution regression fixes landed. | Physical microphone, wake word, noise handling, speaker playback and real spoken commands on multiple laptops remain required. Synthetic and unit tests do not substitute for microphone tests. |
| LLM task completion | Automated tool/desktop workflow and policy tests are available. | Re-run real GGUF evaluations, including compound tasks and adversarial refusals; measure completion, not merely valid JSON. |
| Endurance | No new physical endurance run is asserted by this report. | Run 1h/8h/24h workload with memory, temperature, audio and networking observations. |
| Signing & trusted boot | Ed25519 support exists; rolling development builds are unsigned. A writable root filesystem must not be equated with protection from compromised root. | Generate/protect maintainer keys and establish independent trust, signed release verification, and evaluate Secure Boot/dm-verity. |
| Updates & recovery | Full ISO rebuild/repack workflow; retained live ISO can be verified offline against a previously recorded digest; no production-grade signed OTA or in-place rollback guarantee. | Define and test supported migration, signed updates, recovery and backup paths. |
| Dependencies | CI scans dependencies; multiple major-version Dependabot updates are pending review. | Review compatibility and CI for each major update rather than merging them blindly. |
| SBOM | The ISO build now inventories the actual installed Debian/Python packages and hashes key runtime files; npm lockfile entries are labeled build inputs. | Review license obligations and vulnerability findings for each release, including firmware. |

Historical Docker CA, missing QEMU on a specific Windows host, and earlier model-download
blockers are not treated as universal current build failures. Development releases remain
prereleases, not evidence of complete hardware validation.

## Physical laptop Wi-Fi acceptance checklist

Use the new ISO in **Try** mode first, then repeat after installation (back up existing
data before installation). A network connection is not required to open the picker.

1. Click the top-bar Wi-Fi / Offline / Ethernet indicator, or search **Wi-Fi Networks**
   in All Apps, or open **Settings → Wi-Fi & Network → Available Wi-Fi Networks**.
2. Verify nearby SSIDs, security type, signal level and adapter. Scan again with Wi-Fi
   on; disable and re-enable Wi-Fi. Check hardware-airplane-mode messaging.
3. Connect to your own WPA2/WPA3 access point with an incorrect password first (must
   not report success), then a correct password. Use **Advanced** to edit an existing
   profile if needed. Connection success means NetworkManager activated the connection,
   not necessarily unrestricted Internet access (captive portals may still need a browser).
4. Verify DHCP, DNS and browsing; then disconnect and confirm Vision's offline assistant
   still works. Repeat with an Ethernet cable present and a second adapter if available.
5. If the adapter is missing, collect non-secret diagnostics in a terminal:
   ```sh
   nmcli general status
   nmcli device status
   rfkill list
   lspci -nnk | grep -A3 -i 'network controller'
   lsusb
   journalctl -b -u NetworkManager --no-pager -n 100
   ```
   Redact private SSIDs, MAC addresses and other personal information before sharing logs.
6. Reboot the installed OS and check reconnect. On an older already-installed version,
   the new ISO does not upgrade the installed system automatically.
