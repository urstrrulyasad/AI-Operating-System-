#!/usr/bin/env bash
set -uo pipefail

# Vision OS — Visible Terminal App Installer with Safe Bounded Retry & Fallback
# Usage: install-app-with-retry.sh <display_name> <apt_pkg_or_empty> <flatpak_id_or_empty> <status_json>

APP_NAME="${1:-Application}"
APT_PKG="${2:-}"
FLATPAK_ID="${3:-}"
STATUS_JSON="${4:-/tmp/vision-install-status.json}"

# Strict input validation (defense in depth — never execute arbitrary shell input)
if [[ -n "${APT_PKG}" && ! "${APT_PKG}" =~ ^[a-z0-9][a-z0-9+.\-]{1,63}$ ]]; then
  echo "[Vision OS] Rejected invalid APT package name: ${APT_PKG}"
  exit 2
fi
if [[ -n "${FLATPAK_ID}" && ! "${FLATPAK_ID}" =~ ^[A-Za-z0-9_]+(\.[A-Za-z0-9_\-]+){2,}$ ]]; then
  echo "[Vision OS] Rejected invalid Flatpak app ID: ${FLATPAK_ID}"
  exit 2
fi

say() {
  local msg="$1"
  echo ""
  echo "[Vision OS] ${msg}"
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -a "Vision OS" "Vision OS Installer" "${msg}" >/dev/null 2>&1 || true
  fi
}

write_status() {
  local ok="$1" method="$2" attempts="$3" err="$4" msg="$5"
  python3 - "$STATUS_JSON" "$ok" "$method" "$attempts" "$err" "$msg" <<'PY' 2>/dev/null || true
import json, sys
path, ok, method, attempts, err, msg = sys.argv[1:7]
with open(path, "w", encoding="utf-8") as fh:
    json.dump({
        "ok": ok == "true",
        "method": method,
        "attempts": int(attempts),
        "error": err,
        "message": msg,
    }, fh)
PY
}

echo "================================================================"
echo "  Vision OS — Installing ${APP_NAME}"
echo "================================================================"

ATTEMPTS=0
LAST_ERR=""
LOG_FILE="$(mktemp /tmp/vision_apt_XXXXXX.log)"
trap 'rm -f "${LOG_FILE}"' EXIT

# Basic connectivity check
if ! curl -fsS --max-time 5 https://deb.debian.org/debian/dists/trixie/InRelease >/dev/null 2>&1 \
   && ! curl -fsS --max-time 5 https://flathub.org/ >/dev/null 2>&1; then
  LAST_ERR="No internet connection detected."
  say "Facing error: ${LAST_ERR} Connect to Wi-Fi/Ethernet and try again."
  write_status "false" "none" 0 "${LAST_ERR}" "Offline — installation paused."
  echo ""
  read -r -p "Press Enter to close..." _ || true
  exit 1
fi

run_apt() {
  ATTEMPTS=$((ATTEMPTS + 1))
  : > "${LOG_FILE}"
  sudo apt-get install -y -- "${APT_PKG}" 2>&1 | tee "${LOG_FILE}"
  return "${PIPESTATUS[0]}"
}

# Strategy 1: Debian APT (with bounded recovery & cache refresh)
if [[ -n "${APT_PKG}" ]]; then
  say "Trying APT install: sudo apt-get install -y ${APT_PKG}"
  if run_apt; then
    say "${APP_NAME} installed successfully via APT!"
    write_status "true" "apt" "${ATTEMPTS}" "" "${APP_NAME} installed via APT."
    sleep 2
    exit 0
  fi

  ERR_TXT="$(tail -n 15 "${LOG_FILE}" 2>/dev/null || true)"
  LAST_ERR="$(echo "${ERR_TXT}" | grep -iE 'E:|Err:|error|unable to locate|interrupted|locked' | head -n 1 || echo "APT install failed")"

  if echo "${ERR_TXT}" | grep -qiE 'dpkg was interrupted|dpkg --configure -a'; then
    say "Facing error: interrupted package manager (${LAST_ERR}). Fixing with dpkg --configure -a and retrying..."
    sudo dpkg --configure -a || true
    if run_apt; then
      say "${APP_NAME} installed successfully after repairing dpkg!"
      write_status "true" "apt-repaired" "${ATTEMPTS}" "" "${APP_NAME} installed after repairing dpkg."
      sleep 2
      exit 0
    fi
  fi

  if echo "${ERR_TXT}" | grep -qiE 'unable to locate package|failed to fetch|404|cache'; then
    say "Facing error: ${LAST_ERR}. Retrying with another solution: refreshing APT package list (apt-get update)..."
    sudo apt-get update 2>&1 | tee "${LOG_FILE}" || true
    if run_apt; then
      say "${APP_NAME} installed successfully after refreshing APT!"
      write_status "true" "apt-updated" "${ATTEMPTS}" "" "${APP_NAME} installed after apt-get update."
      sleep 2
      exit 0
    fi
    LAST_ERR="$(tail -n 10 "${LOG_FILE}" | grep -iE 'E:|unable to locate|error' | head -n 1 || echo "APT still failed after update")"
  fi
fi

# Strategy 2: Flathub (Flatpak) fallback
if [[ -n "${FLATPAK_ID}" ]] && command -v flatpak >/dev/null 2>&1; then
  ATTEMPTS=$((ATTEMPTS + 1))
  if [[ -n "${APT_PKG}" ]]; then
    say "Facing error: ${LAST_ERR}. Retrying with another solution: installing ${APP_NAME} via Flathub (Flatpak)..."
  else
    say "Installing ${APP_NAME} via Flathub (Flatpak): ${FLATPAK_ID}"
  fi

  if flatpak install --noninteractive -y flathub "${FLATPAK_ID}" 2>&1 | tee "${LOG_FILE}"; then
    say "${APP_NAME} installed successfully via Flathub!"
    write_status "true" "flatpak" "${ATTEMPTS}" "" "${APP_NAME} installed via Flathub."
    sleep 2
    exit 0
  fi

  LAST_ERR="$(tail -n 10 "${LOG_FILE}" | grep -iE 'error|failed|unable' | head -n 1 || echo "Flathub install failed")"
  say "Facing error: ${LAST_ERR}. Retrying with Flatpak user remote repair..."
  flatpak remote-add --if-not-exists --user flathub https://dl.flathub.org/repo/flathub.flatpakrepo >/dev/null 2>&1 || true
  ATTEMPTS=$((ATTEMPTS + 1))
  if flatpak install --noninteractive -y --user flathub "${FLATPAK_ID}" 2>&1 | tee "${LOG_FILE}"; then
    say "${APP_NAME} installed successfully via user Flathub!"
    write_status "true" "flatpak-user" "${ATTEMPTS}" "" "${APP_NAME} installed via user Flathub."
    sleep 2
    exit 0
  fi
  LAST_ERR="$(tail -n 10 "${LOG_FILE}" | grep -iE 'error|failed|unable' | head -n 1 || echo "Flatpak install failed")"
fi

say "Facing error: ${LAST_ERR}. Could not finish installing ${APP_NAME} automatically after ${ATTEMPTS} attempt(s)."
write_status "false" "failed" "${ATTEMPTS}" "${LAST_ERR}" "Installation failed: ${LAST_ERR}"
echo ""
read -r -p "Press Enter to close..." _ || true
exit 1
