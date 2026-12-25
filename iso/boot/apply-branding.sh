#!/usr/bin/env bash
set -euo pipefail

# Applies Vision OS bootloader branding (GRUB UEFI + ISOLINUX BIOS + .disk/info)
# Usage: apply-branding.sh <binary_dir> <boot_assets_dir>
BINARY_DIR="${1:-binary}"
ASSETS_DIR="${2:-/work/iso/boot}"

echo "[vision-branding] Applying Vision OS bootloader branding to ${BINARY_DIR}..."

# 1. UEFI / GRUB branding
if [[ -d "${BINARY_DIR}/boot/grub" ]]; then
  cp "${ASSETS_DIR}/splash-grub.png" "${BINARY_DIR}/boot/grub/splash.png"
  mkdir -p "${BINARY_DIR}/boot/grub/live-theme"
  cp "${ASSETS_DIR}/grub-theme.txt" "${BINARY_DIR}/boot/grub/live-theme/theme.txt"

  if [[ -f "${BINARY_DIR}/boot/grub/grub.cfg" ]]; then
    # Add direct "Install Vision OS" entry right after the primary live entry
    python3 - "${BINARY_DIR}/boot/grub/grub.cfg" <<'PY'
import re, sys
p = sys.argv[1]
txt = open(p, encoding="utf-8").read()
txt = txt.replace("Live system (amd64 fail-safe mode)", "Vision OS (amd64 safe mode)")
txt = txt.replace("Live system (amd64)", "Try Vision OS (live)")
txt = txt.replace("Live system (", "Vision OS (")
txt = txt.replace("Verify integrity of the boot medium", "Verify Vision OS boot medium")
txt = txt.replace("UEFI Firmware Settings", "UEFI / BIOS Firmware Settings")

# Insert an "Install Vision OS" menuentry cloning the live entry's linux/initrd lines
if 'menuentry "Install Vision OS"' not in txt:
    m = re.search(r'(menuentry "Try Vision OS \(live\)"[^\n]*\{\n(.*?)\n\})', txt, re.S)
    if m:
        body = m.group(2)
        if "vision-mode=install" not in body:
            body_inst = re.sub(r'(\s*linux\s+[^\n]+)', r'\1 vision-mode=install', body, count=1)
        else:
            body_inst = body
        install_entry = f'\nmenuentry "Install Vision OS" --hotkey=i {{\n{body_inst}\n}}'
        txt = txt[:m.end()] + install_entry + txt[m.end():]

open(p, "w", encoding="utf-8", newline="\n").write(txt)
PY
  fi

  if [[ -f "${BINARY_DIR}/boot/grub/config.cfg" ]]; then
    # Add 5-second auto-boot countdown so the user doesn't get stuck on the menu
    if ! grep -q '^set timeout=' "${BINARY_DIR}/boot/grub/config.cfg"; then
      sed -i '1a set timeout=5' "${BINARY_DIR}/boot/grub/config.cfg"
    else
      sed -i 's/^set timeout=.*/set timeout=5/' "${BINARY_DIR}/boot/grub/config.cfg"
    fi
  fi
fi

# 2. BIOS / ISOLINUX branding
if [[ -d "${BINARY_DIR}/isolinux" ]]; then
  cp "${ASSETS_DIR}/splash-isolinux.png" "${BINARY_DIR}/isolinux/splash.png"

  if [[ -f "${BINARY_DIR}/isolinux/menu.cfg" ]]; then
    sed -i 's/^menu title .*/menu title Vision OS — Built by Ansar Shaikh/' "${BINARY_DIR}/isolinux/menu.cfg"
    if ! grep -q '^timeout ' "${BINARY_DIR}/isolinux/menu.cfg"; then
      sed -i '1a timeout 50' "${BINARY_DIR}/isolinux/menu.cfg"
    fi
  fi

  if [[ -f "${BINARY_DIR}/isolinux/live.cfg" ]]; then
    python3 - "${BINARY_DIR}/isolinux/live.cfg" <<'PY'
import re, sys
p = sys.argv[1]
txt = open(p, encoding="utf-8").read()
txt = txt.replace("^Live system (amd64)", "^Try Vision OS (live)")
txt = txt.replace("Live system (amd64 fail-safe mode)", "Vision OS (amd64 safe mode)")
txt = txt.replace("Live system (", "Vision OS (")

if "label install-vision" not in txt:
    m = re.search(r'(label live-amd64\n(?:[ \t]+[^\n]*\n?)+)', txt)
    if m:
        block = m.group(1)
        inst = block.replace("label live-amd64", "label install-vision", 1)
        inst = inst.replace("^Try Vision OS (live)", "^Install Vision OS", 1)
        inst = re.sub(r'[ \t]*menu default\n', '', inst)
        inst = re.sub(r'(append [^\n]+)', r'\1 vision-mode=install', inst, count=1)
        txt = txt[:m.end()] + "\n" + inst + txt[m.end():]

open(p, "w", encoding="utf-8", newline="\n").write(txt)
PY
  fi

  if [[ -f "${BINARY_DIR}/isolinux/stdmenu.cfg" ]]; then
    sed -i \
      -e 's/#76a1d0ff/#e11d48ff/g' \
      -e 's/^menu tabmsg .*/menu tabmsg Vision OS — Built by Ansar Shaikh | ENTER: boot | TAB: options/' \
      "${BINARY_DIR}/isolinux/stdmenu.cfg"
  fi
fi

# 3. ISO disk metadata
mkdir -p "${BINARY_DIR}/.disk"
echo 'Vision OS 0.1 "Trixie" - Built by Ansar Shaikh (amd64 Live)' > "${BINARY_DIR}/.disk/info"

echo "[vision-branding] Bootloader branding complete."
