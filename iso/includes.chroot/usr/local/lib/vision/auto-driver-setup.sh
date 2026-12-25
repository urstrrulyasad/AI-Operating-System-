#!/usr/bin/env bash
set -euo pipefail

# Vision OS — Automated Background CPU & Hardware Driver Setup
# - Runs ONLY on a permanently installed SSD (strictly skipped on live USB trial).
# - Non-blocking: sends desktop notification and runs at idle CPU/I/O priority.
# - On failure or offline timeout, records a retry flag and leaves the completion
#   marker absent so systemd automatically retries after the next restart.

STATE_DIR="/var/lib/vision"
OK_FLAG="${STATE_DIR}/drivers-installed.ok"
RETRY_FLAG="${STATE_DIR}/drivers-pending.flag"
LOG_FILE="${STATE_DIR}/driver-setup.log"

mkdir -p "${STATE_DIR}"

# 1. Strictly exclude live USB trial mode
if [[ -e /run/live/medium ]] || [[ -x /usr/local/bin/vision-installer ]] || grep -qw 'boot=live' /proc/cmdline 2>/dev/null; then
  echo "[vision-drivers] Live trial detected — skipping automatic driver installation."
  exit 0
fi

# 2. Skip if already completed on this installed system
if [[ -f "${OK_FLAG}" ]]; then
  echo "[vision-drivers] Drivers already installed (${OK_FLAG})."
  exit 0
fi

exec >>"${LOG_FILE}" 2>&1
echo "=== [vision-drivers] Started at $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

notify_user() {
  local body="$1"
  local target_user uid bus
  target_user="$(awk -F: '$3 >= 1000 && $3 < 65534 && $1 != "vision" && $1 != "nobody" { print $1; exit }' /etc/passwd || true)"
  if [[ -z "${target_user}" ]]; then
    return 0
  fi
  uid="$(id -u "${target_user}" 2>/dev/null || true)"
  bus="/run/user/${uid}/bus"
  if [[ -n "${uid}" && -S "${bus}" ]] && command -v notify-send >/dev/null 2>&1; then
    runuser -u "${target_user}" -- env \
      DBUS_SESSION_BUS_ADDRESS="unix:path=${bus}" \
      WAYLAND_DISPLAY="wayland-0" \
      notify-send -a "Vision OS" "Vision OS" "${body}" >/dev/null 2>&1 || true
  fi
}

mark_retry() {
  local reason="$1"
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${reason}" > "${RETRY_FLAG}"
  echo "[vision-drivers] Will retry after next restart: ${reason}"
  notify_user "Driver installation could not finish (${reason}). Vision will retry after your next restart."
  exit 1
}

# 3. Wait quietly in background for internet connectivity (up to 10 minutes, non-blocking)
ONLINE=0
for _ in $(seq 1 40); do
  if curl -fsS --max-time 4 https://deb.debian.org/debian/dists/trixie/InRelease >/dev/null 2>&1; then
    ONLINE=1
    break
  fi
  sleep 15
done

if (( ONLINE == 0 )); then
  mark_retry "no internet connection"
fi

# 4. Notify user (non-blocking — user keeps using Vision OS normally)
notify_user "Vision is installing the required drivers in the background. You can keep using your system normally."

# 5. Update APT metadata securely (TLS + GPG verified official Debian 13 repos)
if ! nice -n 19 ionice -c 3 env DEBIAN_FRONTEND=noninteractive apt-get update -qq; then
  mark_retry "apt update failed"
fi

# 6. Detect CPU microcode & hardware firmware packages
CANDIDATES=()
if grep -qi 'GenuineIntel' /proc/cpuinfo 2>/dev/null; then
  CANDIDATES+=(intel-microcode)
fi
if grep -qi 'AuthenticAMD' /proc/cpuinfo 2>/dev/null; then
  CANDIDATES+=(amd64-microcode)
fi

CANDIDATES+=(firmware-linux firmware-misc-nonfree alsa-ucm-conf alsa-topology-conf)

if command -v lspci >/dev/null 2>&1; then
  PCI_INFO="$(lspci 2>/dev/null || true)"
  echo "${PCI_INFO}" | grep -qiE 'intel.*(wireless|wifi|wi-fi|centrino|ax2|be2)' && CANDIDATES+=(firmware-iwlwifi) || true
  echo "${PCI_INFO}" | grep -qi 'realtek' && CANDIDATES+=(firmware-realtek) || true
  echo "${PCI_INFO}" | grep -qiE 'atheros|qualcomm' && CANDIDATES+=(firmware-atheros) || true
  echo "${PCI_INFO}" | grep -qi 'broadcom' && CANDIDATES+=(firmware-brcm80211) || true
  echo "${PCI_INFO}" | grep -qiE 'intel.*(audio|sound|multimedia|dsp|hda)' && CANDIDATES+=(firmware-sof-signed firmware-intel-sound) || true
  echo "${PCI_INFO}" | grep -qiE 'cirrus' && CANDIDATES+=(firmware-cirrus) || true
  echo "${PCI_INFO}" | grep -qiE 'amd|ati|radeon' && CANDIDATES+=(firmware-amd-graphics) || true
  echo "${PCI_INFO}" | grep -qiE 'intel.*(vga|display|graphics|iris|uhd|arc)' && CANDIDATES+=(firmware-intel-graphics) || true
else
  CANDIDATES+=(firmware-sof-signed firmware-intel-sound firmware-cirrus)
fi

# Filter to packages actually present in configured Debian repositories
PKGS=()
for pkg in "${CANDIDATES[@]}"; do
  if apt-cache show "${pkg}" >/dev/null 2>&1; then
    PKGS+=("${pkg}")
  fi
done

if (( ${#PKGS[@]} == 0 )); then
  echo "[vision-drivers] No additional driver packages required."
  date -u +%Y-%m-%dT%H:%M:%SZ > "${OK_FLAG}"
  rm -f "${RETRY_FLAG}"
  exit 0
fi

echo "[vision-drivers] Installing packages: ${PKGS[*]}"
if ! nice -n 19 ionice -c 3 env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${PKGS[@]}"; then
  mark_retry "package installation failed"
fi

# 7. Mark completed & notify user
date -u +%Y-%m-%dT%H:%M:%SZ > "${OK_FLAG}"
rm -f "${RETRY_FLAG}"
echo "[vision-drivers] SUCCESS: installed ${PKGS[*]}"
notify_user "Required drivers installed successfully. A restart is recommended when convenient."
exit 0
