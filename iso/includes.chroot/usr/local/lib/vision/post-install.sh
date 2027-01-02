#!/bin/bash
set -euo pipefail
# Runs inside the target installed SSD chroot at the end of Calamares installation.
# Keeps the sealed `vision` daemon service account intact while configuring the
# new human user created in Calamares to auto-login directly into Wayfire.

echo "[vision-post-install] Configuring installed Vision OS system..."

# 1. Ensure sealed `vision` daemon account exists for AI services
id vision >/dev/null 2>&1 || useradd -r -m -s /usr/sbin/nologin -G audio,video,netdev vision || true
getent group vision-desktop >/dev/null || groupadd --system vision-desktop
usermod -aG vision-desktop vision
mkdir -p /var/lib/vision /run/vision
chown -R vision:vision /var/lib/vision

# 2. Find primary human user created by Calamares (UID >= 1000, excluding nobody/vision)
TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 && $1 != "vision" && $1 != "nobody" { print $1; exit }' /etc/passwd || true)"
if [ -n "${TARGET_USER}" ]; then
  echo "[vision-post-install] Configuring desktop session for user: ${TARGET_USER}"
  usermod -aG vision-desktop "${TARGET_USER}"
  usermod -aG audio,video,netdev,sudo,plugdev,render,input "${TARGET_USER}" 2>/dev/null || \
    usermod -aG audio,video,netdev,sudo,plugdev "${TARGET_USER}" || true

  USER_HOME="$(getent passwd "${TARGET_USER}" | cut -d: -f6)"
  mkdir -p "${USER_HOME}/.config" "${USER_HOME}/Pictures" "${USER_HOME}/Desktop"
  cp -rn /etc/skel/. "${USER_HOME}/" 2>/dev/null || true

  cat > "${USER_HOME}/.bash_profile" <<'PROF'
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec wayfire
fi
PROF
  # Remove live-only installer desktop icon
  rm -f "${USER_HOME}/Desktop/install-vision-os.desktop"
  chown -R "${TARGET_USER}:${TARGET_USER}" "${USER_HOME}"

  mkdir -p /etc/systemd/system/getty@tty1.service.d
  cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<AUTO
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${TARGET_USER} --noclear %I \$TERM
AUTO
fi

# 3. Clean up live-only installer shortcut/autostart
rm -f /etc/xdg/autostart/calamares-desktop-icon.desktop \
      /usr/share/applications/calamares-install-debian.desktop \
      /usr/share/applications/install-vision-os.desktop \
      /home/vision/Desktop/install-vision-os.desktop \
      /usr/local/bin/vision-installer \
      /usr/local/bin/vision-welcome

chmod 0755 /usr/local/lib/vision/auto-driver-setup.sh 2>/dev/null || true

# 4. Ensure Vision OS Plymouth boot splash & dual-boot OS detection work on installed SSD
if command -v plymouth-set-default-theme >/dev/null 2>&1 && [ -f /usr/share/plymouth/themes/vision/vision.plymouth ]; then
  plymouth-set-default-theme -R vision || plymouth-set-default-theme vision || true
fi
if [ -f /etc/default/grub ]; then
  if grep -q '^#\?GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub; then
    sed -i 's/^#\?GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"/' /etc/default/grub
  else
    echo 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"' >> /etc/default/grub
  fi
fi
if [ -f /etc/default/grub ] && command -v os-prober >/dev/null 2>&1; then
  if grep -q '^#\?GRUB_DISABLE_OS_PROBER=' /etc/default/grub; then
    sed -i 's/^#\?GRUB_DISABLE_OS_PROBER=.*/GRUB_DISABLE_OS_PROBER=false/' /etc/default/grub
  else
    echo 'GRUB_DISABLE_OS_PROBER=false' >> /etc/default/grub
  fi
  command -v update-grub >/dev/null 2>&1 && update-grub || true
fi

# 5. Ensure Vision OS system services, unified user voice service & driver setup are enabled.
# vision-voice runs as a unified systemd --user service for EVERY desktop user (never root, never hardcoded username).
systemctl enable NetworkManager earlyoom vision-verify vision-llm vision-daemon vision-driver-setup || true
systemctl disable vision-voice >/dev/null 2>&1 || true
mkdir -p /etc/systemd/user/default.target.wants
if [ -f /etc/systemd/user/vision-voice.service ]; then
  ln -sf /etc/systemd/user/vision-voice.service /etc/systemd/user/default.target.wants/vision-voice.service
fi
if [ -f /etc/systemd/user/ydotoold.service ] && [ -x /usr/bin/ydotoold ]; then
  ln -sf /etc/systemd/user/ydotoold.service /etc/systemd/user/default.target.wants/ydotoold.service
fi

# 5. Verify sealed OS pack integrity on target SSD
if [ -x /opt/vision/venv/bin/vision-verify ]; then
  /opt/vision/venv/bin/vision-verify || echo "[vision-post-install] WARNING: vision-verify reported an issue"
fi

echo "[vision-post-install] Installed Vision OS finalized successfully."
