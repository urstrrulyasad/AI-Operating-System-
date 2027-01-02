#!/usr/bin/env bash
set -euo pipefail

# Full reproducible Vision OS ISO build (runs inside iso/Dockerfile container).
# Supports:
#   VISION_LLM_PRESET=qwen2.5-3b|qwen2.5-1.5b|qwen3-0.6b
#   VISION_KERNEL_SOURCE=trixie|backports|deb
#   VISION_CPU_ARCH=avx2|sse42

REPO_ROOT="${REPO_ROOT:-/work}"
CACHE_BASE="${VISION_CACHE_DIR:-/cache}"
WORK_DIR="${CACHE_BASE}/live-build"
CACHE_ROOTFS="${CACHE_BASE}/vision-rootfs"
DIST_DIR="${REPO_ROOT}/dist"
ISO_NAME="vision-os-amd64.iso"

PRESET="${VISION_LLM_PRESET:-qwen2.5-3b}"
KERNEL_SOURCE="${VISION_KERNEL_SOURCE:-trixie}"
CPU_ARCH="${VISION_CPU_ARCH:-avx2}"
case "$CPU_ARCH" in avx2|sse42) ;; *) echo "Unsupported CPU architecture: $CPU_ARCH" >&2; exit 1;; esac

mkdir -p "${WORK_DIR}" "${CACHE_ROOTFS}" "${DIST_DIR}"

echo "[build-iso] Step 1/6: Ensure starter LLM & offline voice models..."
MODEL_CACHE="${CACHE_BASE}/model-pack"
mkdir -p "${MODEL_CACHE}/voice"
PRESET_CACHE_FILE="${MODEL_CACHE}/${PRESET}-instruct-q4_k_m.gguf"
if [[ -f "${PRESET_CACHE_FILE}" ]]; then
  echo "[build-iso] Using cached ${PRESET_CACHE_FILE}"
  MODEL_SRC_FILE="${PRESET_CACHE_FILE}"
elif [[ "${PRESET}" == "qwen2.5-1.5b" && -f "${MODEL_CACHE}/vision-llm.gguf" ]]; then
  echo "[build-iso] Using cached ${MODEL_CACHE}/vision-llm.gguf"
  MODEL_SRC_FILE="${MODEL_CACHE}/vision-llm.gguf"
else
  VISION_LLM_PRESET="${PRESET}" bash "${REPO_ROOT}/llm/scripts/fetch_model.sh"
  MODEL_SRC_FILE="${REPO_ROOT}/iso/model-pack/vision-llm.gguf"
fi
if [[ -f "${MODEL_CACHE}/voice/ggml-tiny.en.bin" && -f "${MODEL_CACHE}/voice/en_GB-alan-medium.onnx" ]]; then
  echo "[build-iso] Using cached voice models from ${MODEL_CACHE}/voice/"
  VOICE_SRC_DIR="${MODEL_CACHE}/voice"
else
  bash "${REPO_ROOT}/voice/scripts/fetch_voice_models.sh"
  VOICE_SRC_DIR="${REPO_ROOT}/iso/model-pack/voice"
fi

echo "[build-iso] Step 2/6: Verify HUD build exists..."
if [[ ! -f "${REPO_ROOT}/hud/dist/index.html" ]]; then
  echo "[build-iso] ERROR: hud/dist/index.html missing. Run 'npm run build' in hud/ first." >&2
  exit 1
fi

echo "[build-iso] Step 3/6: Compile portable CPU-only llama-server & whisper-cli..."
BIN_CACHE="${CACHE_BASE}/bin"
mkdir -p "${BIN_CACHE}"
LLAMA_CACHE="${BIN_CACHE}/llama-${CPU_ARCH}"
if [[ ! -x "${LLAMA_CACHE}/llama-server" ]]; then
  VISION_CPU_ARCH="${CPU_ARCH}" OUT_DIR="${LLAMA_CACHE}" bash "${REPO_ROOT}/llm/scripts/build_llama_cpp.sh"
fi
if [[ ! -x "${BIN_CACHE}/whisper-cli" ]]; then
  rm -rf /tmp/whisper-src
  git clone --depth 1 --branch v1.7.4 https://github.com/ggerganov/whisper.cpp.git /tmp/whisper-src
  cmake -S /tmp/whisper-src -B /tmp/whisper-src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF
  cmake --build /tmp/whisper-src/build --target whisper-cli -j"$(nproc)"
  install -Dm755 /tmp/whisper-src/build/bin/whisper-cli "${BIN_CACHE}/whisper-cli"
fi

echo "[build-iso] Step 4/6: Configure Debian 13 (Trixie) live-build..."
cd "${WORK_DIR}"
lb clean --purge || true
lb config \
  --distribution trixie \
  --architecture amd64 \
  --binary-images iso-hybrid \
  --bootloaders "syslinux,grub-efi" \
  --archive-areas "main contrib non-free-firmware" \
  --debian-installer false \
  --iso-application "Vision OS" \
  --iso-volume "VISION_OS" \
  --bootappend-live "boot=live components quiet splash locales=en_US.UTF-8 username=vision hostname=vision-os"

cp "${REPO_ROOT}/iso/package-lists/vision.list.chroot" config/package-lists/
cp -r "${REPO_ROOT}/iso/includes.chroot/." config/includes.chroot/

# Optional newer kernel track (no custom kernel coding!)
if [[ "${KERNEL_SOURCE}" == "backports" ]]; then
  echo "deb http://deb.debian.org/debian trixie-backports main contrib non-free-firmware" > config/archives/backports.list.chroot
  echo "linux-image-amd64/trixie-backports" > config/package-lists/kernel-backports.list.chroot
elif [[ "${KERNEL_SOURCE}" == "deb" ]] && compgen -G "${REPO_ROOT}/iso/custom-kernel/*.deb" > /dev/null; then
  mkdir -p config/packages.chroot
  cp "${REPO_ROOT}/iso/custom-kernel/"*.deb config/packages.chroot/
fi

# Inject compiled binaries
install -Dm755 "${LLAMA_CACHE}/llama-server" config/includes.chroot/usr/local/bin/llama-server
mkdir -p config/includes.chroot/usr/local/lib/vision
printf "%s\n" "${CPU_ARCH}" > config/includes.chroot/usr/local/lib/vision/llama-cpu-arch
install -Dm755 "${BIN_CACHE}/whisper-cli" config/includes.chroot/usr/local/bin/whisper-cli
install -Dm755 "${REPO_ROOT}/llm/scripts/run_llama_server.sh" config/includes.chroot/usr/local/lib/vision/run_llama_server.sh
install -Dm644 "${REPO_ROOT}/llm/scripts/choose_cpu_profile.py" config/includes.chroot/usr/local/lib/vision/choose_cpu_profile.py
install -Dm755 "${REPO_ROOT}/llm/scripts/benchmark_runtime.py" config/includes.chroot/usr/local/bin/vision-benchmark

# Stage sealed OS pack -> /usr/share/vision
SEALED_STAGE="config/includes.chroot/usr/share/vision"
mkdir -p "${SEALED_STAGE}/model" "${SEALED_STAGE}/voice" "${SEALED_STAGE}/prompts" "${SEALED_STAGE}/schemas" "${SEALED_STAGE}/hud"
cp "${MODEL_SRC_FILE}" "${SEALED_STAGE}/model/vision-llm.gguf"
cp "${REPO_ROOT}/iso/model-pack/model.toml" "${SEALED_STAGE}/model.toml"
# The selected model must match its sealed descriptor and known digest, even on
# a model cache hit. Keep the public pipeline's existing licensed preset list.
case "${PRESET}" in
  qwen2.5-3b) MODEL_ID="vision-default-qwen2.5-3b-q4_k_m"; MODEL_SHA="626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d" ;;
  qwen2.5-1.5b) MODEL_ID="vision-compact-qwen2.5-1.5b-q4_k_m"; MODEL_SHA="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e" ;;
  qwen3-0.6b) MODEL_ID="vision-slim-qwen3-0.6b-q8_0"; MODEL_SHA="9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031" ;;
  *) echo "Unsupported model preset: ${PRESET}" >&2; exit 1 ;;
esac
echo "${MODEL_SHA}  ${SEALED_STAGE}/model/vision-llm.gguf" | sha256sum -c -
sed -i -e "s/^id = .*/id = \"${MODEL_ID}\"/" -e "s/^preset = .*/preset = \"${PRESET}\"/" "${SEALED_STAGE}/model.toml"

cp "${VOICE_SRC_DIR}/"* "${SEALED_STAGE}/voice/"
cp "${REPO_ROOT}/config/policy.toml" "${SEALED_STAGE}/policy.toml"
cp "${REPO_ROOT}/llm/prompts/system.md" "${SEALED_STAGE}/prompts/system.md"
cp "${REPO_ROOT}/llm/schemas/tool_call.schema.json" "${SEALED_STAGE}/schemas/"
cp "${REPO_ROOT}/llm/schemas/tool_call.gbnf" "${SEALED_STAGE}/schemas/"
cp -r "${REPO_ROOT}/hud/dist/." "${SEALED_STAGE}/hud/"

# Stage Python packages cleanly in /opt/vision-src (NOT /tmp — 8070-remove-temporary-files clears /tmp!)
mkdir -p config/includes.chroot/opt/vision-src/daemon config/includes.chroot/opt/vision-src/voice
cp "${REPO_ROOT}/daemon/pyproject.toml" config/includes.chroot/opt/vision-src/daemon/
cp -r "${REPO_ROOT}/daemon/vision_daemon" config/includes.chroot/opt/vision-src/daemon/
cp "${REPO_ROOT}/voice/pyproject.toml" config/includes.chroot/opt/vision-src/voice/
cp -r "${REPO_ROOT}/voice/vision_voice" config/includes.chroot/opt/vision-src/voice/
find config/includes.chroot/opt/vision-src -name '__pycache__' -type d -exec rm -rf {} +

cat > config/hooks/live/0100-vision-setup.hook.chroot <<'HOOK'
#!/bin/sh
set -e
# Create unprivileged user + writable runtime data dir
id vision >/dev/null 2>&1 || useradd -m -s /bin/bash -G audio,video,netdev,input vision
getent group vision-desktop >/dev/null || groupadd --system vision-desktop
usermod -aG vision-desktop,input vision
mkdir -p /var/lib/vision /opt/vision/venv /run/vision
chown -R vision:vision /var/lib/vision

# Install daemon & voice into /opt/vision/venv
python3 -m venv /opt/vision/venv
# Debian 13 amd64 uses CPython 3.13. Verify the pinned upstream wheel before
# installing its native code and acoustic assets into the image.
KWS_WHEEL_DIR="$(mktemp -d)"
/opt/vision/venv/bin/pip download --no-deps --only-binary=:all: --dest "$KWS_WHEEL_DIR" 'pocketsphinx==5.1.1'
KWS_WHEEL="pocketsphinx-5.1.1-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"
printf '%s  %s\n' '38ff34e47b35f0caa1b58939806c4ab86c234a13536299c8c929a3cb45761941' "$KWS_WHEEL" | (cd "$KWS_WHEEL_DIR" && sha256sum -c -)
/opt/vision/venv/bin/pip install --no-cache-dir "$KWS_WHEEL_DIR/$KWS_WHEEL"
rm -rf "$KWS_WHEEL_DIR"
/opt/vision/venv/bin/pip install --no-cache-dir /opt/vision-src/daemon /opt/vision-src/voice
/opt/vision/venv/bin/pip install --no-cache-dir "piper-tts>=1.2.0" || echo "[vision-setup] WARNING: piper-tts unavailable for Python 3.13; espeak-ng fallback active."
# OpenJarvis's exact local offline STT backend: faster-whisper (CTranslate2 int8 CPU) + pre-bundled tiny.en model.
/opt/vision/venv/bin/pip install --no-cache-dir --only-binary=:all: "faster-whisper>=1.2.0" "av<19" || echo "[vision-setup] WARNING: faster-whisper unavailable; whisper-cli fallback active."
if /opt/vision/venv/bin/python -c "import faster_whisper" >/dev/null 2>&1 && [ ! -f /usr/share/vision/voice/faster-whisper/model.bin ]; then
  mkdir -p /usr/share/vision/voice/faster-whisper
  /opt/vision/venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-tiny.en', local_dir='/usr/share/vision/voice/faster-whisper', allow_patterns=['model.bin','config.json','tokenizer.json','vocabulary.*'])" || echo "[vision-setup] WARNING: could not pre-bundle faster-whisper model."
fi
# OpenJarvis's exact local neural TTS model (Kokoro-82M) via Python 3.13-compatible kokoro-onnx (int8 CPU).
/opt/vision/venv/bin/pip install --no-cache-dir --only-binary=:all: "kokoro-onnx>=0.4.0" || echo "[vision-setup] WARNING: kokoro-onnx unavailable; Piper fallback active."
if /opt/vision/venv/bin/python -c "import kokoro_onnx" >/dev/null 2>&1 && { [ ! -f /usr/share/vision/voice/kokoro/kokoro-v1.0.int8.onnx ] || [ ! -f /usr/share/vision/voice/kokoro/voices-v1.0.bin ]; }; then
  mkdir -p /usr/share/vision/voice/kokoro
  if curl -fsSL "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx" -o /usr/share/vision/voice/kokoro/kokoro-v1.0.int8.onnx.tmp && \
     curl -fsSL "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" -o /usr/share/vision/voice/kokoro/voices-v1.0.bin.tmp; then
    mv -f /usr/share/vision/voice/kokoro/kokoro-v1.0.int8.onnx.tmp /usr/share/vision/voice/kokoro/kokoro-v1.0.int8.onnx
    mv -f /usr/share/vision/voice/kokoro/voices-v1.0.bin.tmp /usr/share/vision/voice/kokoro/voices-v1.0.bin
  else
    rm -f /usr/share/vision/voice/kokoro/*.tmp
    echo "[vision-setup] WARNING: could not pre-bundle Kokoro ONNX voice models; Piper fallback active."
  fi
fi
# Stage and exercise the offline keyword model before the manifest is generated.
# Use only the packaged, version-pinned local assets (no runtime downloads).
/opt/vision/venv/bin/python -m vision_voice.keyword_spotter
rm -rf /opt/vision-src

# Generate SHA-256 manifest covering ALL files in /usr/share/vision (including HUD bundle)
/opt/vision/venv/bin/python - <<'PY'
from pathlib import Path
from vision_daemon.integrity import generate_manifest

root = Path("/usr/share/vision")
files = [
    p for p in sorted(root.rglob("*"))
    if p.is_file() and p.name not in {"manifest.sha256", "manifest.sha256.sig", "manifest.pub.pem"}
]
generate_manifest(root, files, root / "manifest.sha256")
PY

chown -R root:root /usr/share/vision
find /usr/share/vision -type d -exec chmod 0555 {} +
find /usr/share/vision -type f -exec chmod 0444 {} +

# Pre-register Flathub remote for easy GUI/CLI Linux app installation when online (strict TLS/GPG)
if command -v flatpak >/dev/null 2>&1; then
  flatpak remote-add --if-not-exists --system flathub https://dl.flathub.org/repo/flathub.flatpakrepo || \
    echo "[vision-setup] WARNING: could not pre-register Flathub remote during build (can be added later online)."
fi

# Verify sealed manifest immediately inside build chroot
/opt/vision/venv/bin/vision-verify

# Auto-login tty1 -> animated Wayfire macOS-inspired desktop session
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<'AUTO'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin vision --noclear %I $TERM
AUTO

cat > /home/vision/.bash_profile <<'PROF'
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec wayfire
fi
PROF

# Copy Vision OS Wayfire/Waybar/Dock/Spotlight/GTK defaults into live user home
cp -rf /etc/skel/. /home/vision/
mkdir -p /home/vision/Pictures /home/vision/Desktop
cp -f /usr/share/applications/install-vision-os.desktop /home/vision/Desktop/
chmod 0755 /home/vision/Desktop/install-vision-os.desktop
chown -R vision:vision /home/vision
[ -f /etc/xdg/labwc/autostart ] && chmod 0755 /etc/xdg/labwc/autostart
chmod 0755 /usr/local/lib/vision/launch-hud.sh /usr/local/lib/vision/post-install.sh /usr/local/lib/vision/auto-driver-setup.sh /usr/local/lib/vision/install-app-with-retry.sh /usr/local/bin/vision-installer /usr/local/bin/vision-welcome /usr/local/bin/vision-toggle-motion /usr/local/bin/vision-control-center /usr/local/bin/vision-store /usr/local/bin/vision-app-diag /usr/local/bin/vision-learning-center /usr/local/bin/vision-network /usr/local/bin/vision-gui-helper /usr/local/bin/vision-mode /usr/local/bin/vision-task-status
/usr/bin/python3 /usr/local/bin/vision-network --check-dependencies

# Install Sublime Text as default text editor (official GPG-signed APT repo, TLS verified; mousepad stays fallback)
if curl -fsSL --max-time 15 https://download.sublimetext.com/sublimehq-pub.gpg -o /tmp/sublimehq-pub.gpg 2>/dev/null; then
  mkdir -p /etc/apt/keyrings
  if grep -q "BEGIN PGP PUBLIC KEY BLOCK" /tmp/sublimehq-pub.gpg 2>/dev/null; then
    mv /tmp/sublimehq-pub.gpg /etc/apt/keyrings/sublimehq-pub.asc
    chmod 0644 /etc/apt/keyrings/sublimehq-pub.asc
    KEY_PATH="/etc/apt/keyrings/sublimehq-pub.asc"
  else
    mv /tmp/sublimehq-pub.gpg /etc/apt/keyrings/sublimehq-pub.gpg
    chmod 0644 /etc/apt/keyrings/sublimehq-pub.gpg
    KEY_PATH="/etc/apt/keyrings/sublimehq-pub.gpg"
  fi
  echo "deb [signed-by=${KEY_PATH}] https://download.sublimetext.com/ apt/stable/" > /etc/apt/sources.list.d/sublime-text.list
  if apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends sublime-text; then
    mkdir -p /etc/xdg
    cat > /etc/xdg/mimeapps.list <<'MIME'
[Default Applications]
text/plain=sublime_text.desktop;org.xfce.mousepad.desktop;
text/x-python=sublime_text.desktop;org.xfce.mousepad.desktop;
text/markdown=sublime_text.desktop;org.xfce.mousepad.desktop;
application/json=sublime_text.desktop;org.xfce.mousepad.desktop;
MIME
    echo "[vision-setup] Sublime Text installed and set as default text editor."
  else
    rm -f /etc/apt/sources.list.d/sublime-text.list "${KEY_PATH}"
    echo "[vision-setup] WARNING: Sublime Text install failed; keeping Mousepad as default fallback."
  fi
else
  rm -f /tmp/sublimehq-pub.gpg
  echo "[vision-setup] WARNING: Sublime HQ unreachable during build; keeping Mousepad as default fallback."
fi

# Overlay Vision OS Calamares branding & modules AFTER calamares-settings-debian installs
if [ -d /opt/vision-calamares ]; then
  mkdir -p /etc/calamares/branding/vision /etc/calamares/modules
  cp -rf /opt/vision-calamares/. /etc/calamares/
  rm -rf /opt/vision-calamares
fi
# Hide Debian's default live installer icon & unused Thunar Bulk Rename launcher
rm -f /etc/xdg/autostart/calamares-desktop-icon.desktop /usr/share/applications/calamares-install-debian.desktop /usr/share/applications/thunar-bulk-rename.desktop

# Enable Vision OS Plymouth boot splash logo (Live USB & initramfs)
if command -v plymouth-set-default-theme >/dev/null 2>&1 && [ -f /usr/share/plymouth/themes/vision/vision.plymouth ]; then
  plymouth-set-default-theme -R vision || plymouth-set-default-theme vision || true
  echo "[vision-setup] Plymouth boot splash theme set to: vision"
fi

# Enable Vision systemd units & macOS-style OOM desktop protection
# Unified user voice service runs under the active desktop user (Live USB, installed user & new accounts).
systemctl enable NetworkManager earlyoom vision-verify vision-llm vision-daemon
systemctl disable vision-voice >/dev/null 2>&1 || true
mkdir -p /etc/systemd/user/default.target.wants
if [ -f /etc/systemd/user/vision-voice.service ]; then
  ln -sf /etc/systemd/user/vision-voice.service /etc/systemd/user/default.target.wants/vision-voice.service
fi
if [ -f /etc/systemd/user/ydotoold.service ] && [ -x /usr/bin/ydotoold ]; then
  ln -sf /etc/systemd/user/ydotoold.service /etc/systemd/user/default.target.wants/ydotoold.service
fi

# Brand OS identity (preserve VERSION_CODENAME=trixie & ID_LIKE=debian for apt compatibility)
cat > /etc/os-release <<'OSREL'
PRETTY_NAME="Vision OS 0.1"
NAME="Vision OS"
VERSION_ID="13"
VERSION="0.1 (Trixie Core)"
VERSION_CODENAME=trixie
DEBIAN_VERSION_FULL=13
ID=vision
ID_LIKE=debian
HOME_URL="https://github.com/urstrrulyasad/AI-Operating-System-"
SUPPORT_URL="https://github.com/urstrrulyasad/AI-Operating-System-/issues"
BUG_REPORT_URL="https://github.com/urstrrulyasad/AI-Operating-System-/issues"
OSREL
cp /etc/os-release /usr/lib/os-release

cat > /etc/issue <<'ISSUE'
Vision OS 0.1 — Intelligence. Built In. \n \l

ISSUE
cp /etc/issue /etc/issue.net

cat > /etc/motd <<'MOTD'
===============================================================
  Vision OS 0.1 — Intelligence. Built In.
  Linux 6.12 LTS • Offline AI (CPU-Only) • Flatpak & AppImage
===============================================================
MOTD
HOOK
chmod 0755 config/hooks/live/0100-vision-setup.hook.chroot

# Stage Vision OS bootloader branding (GRUB UEFI + ISOLINUX BIOS splash, menu & auto-boot)
mkdir -p config/vision-boot config/hooks/live
cp "${REPO_ROOT}/iso/boot/splash-grub.png" "${REPO_ROOT}/iso/boot/splash-isolinux.png" \
   "${REPO_ROOT}/iso/boot/grub-theme.txt" "${REPO_ROOT}/iso/boot/apply-branding.sh" \
   config/vision-boot/
chmod 0755 config/vision-boot/apply-branding.sh
cat > config/hooks/live/0900-vision-branding.hook.binary <<'BHOOK'
#!/bin/sh
set -e
# live-build executes binary hooks with cwd=binary/
bash ../config/vision-boot/apply-branding.sh . ../config/vision-boot
BHOOK
chmod 0755 config/hooks/live/0900-vision-branding.hook.binary

echo "[build-iso] Step 5/6: Building Debian 13 live ISO..."
lb build

echo "[build-iso] Step 6/6: Caching chroot & saving ISO..."
python3 "${REPO_ROOT}/iso/scripts/generate_rootfs_sbom.py" \
  --rootfs chroot --hud-lock "${REPO_ROOT}/hud/package-lock.json" --output "${DIST_DIR}/SBOM.json"
rm -rf "${CACHE_ROOTFS}/chroot"
cp -a chroot "${CACHE_ROOTFS}/chroot"
mkdir -p "${CACHE_ROOTFS}/iso-tree"
rm -rf "${CACHE_ROOTFS}/iso-tree/"*
cp -a binary/. "${CACHE_ROOTFS}/iso-tree/"
cp live-image-amd64.hybrid.iso "${DIST_DIR}/${ISO_NAME}"
sha256sum "${DIST_DIR}/${ISO_NAME}" > "${DIST_DIR}/${ISO_NAME}.sha256"
echo "[build-iso] DONE -> ${DIST_DIR}/${ISO_NAME}"
