#!/usr/bin/env bash
set -euo pipefail

# Full reproducible Vision OS ISO build (runs inside iso/Dockerfile container).
# Supports:
#   VISION_LLM_PRESET=qwen2.5-1.5b|qwen3-0.6b
#   VISION_KERNEL_SOURCE=trixie|backports|deb
#   VISION_CPU_ARCH=avx2|sse42

REPO_ROOT="${REPO_ROOT:-/work}"
CACHE_BASE="${VISION_CACHE_DIR:-/cache}"
WORK_DIR="${CACHE_BASE}/live-build"
CACHE_ROOTFS="${CACHE_BASE}/vision-rootfs"
DIST_DIR="${REPO_ROOT}/dist"
ISO_NAME="vision-os-amd64.iso"

PRESET="${VISION_LLM_PRESET:-qwen3-0.6b}"
KERNEL_SOURCE="${VISION_KERNEL_SOURCE:-trixie}"

mkdir -p "${WORK_DIR}" "${CACHE_ROOTFS}" "${DIST_DIR}"

echo "[build-iso] Step 1/6: Ensure starter LLM & offline voice models..."
MODEL_CACHE="${CACHE_BASE}/model-pack"
mkdir -p "${MODEL_CACHE}/voice"
if [[ -f "${MODEL_CACHE}/vision-llm.gguf" ]]; then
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
if [[ ! -x "${BIN_CACHE}/llama-server" ]]; then
  OUT_DIR="${BIN_CACHE}" bash "${REPO_ROOT}/llm/scripts/build_llama_cpp.sh"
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
  --compression xz \
  --archive-areas "main contrib non-free-firmware" \
  --debian-installer none \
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
install -Dm755 "${BIN_CACHE}/llama-server" config/includes.chroot/usr/local/bin/llama-server
install -Dm755 "${BIN_CACHE}/whisper-cli" config/includes.chroot/usr/local/bin/whisper-cli
install -Dm755 "${REPO_ROOT}/llm/scripts/run_llama_server.sh" config/includes.chroot/usr/local/lib/vision/run_llama_server.sh

# Stage sealed OS pack -> /usr/share/vision
SEALED_STAGE="config/includes.chroot/usr/share/vision"
mkdir -p "${SEALED_STAGE}/model" "${SEALED_STAGE}/voice" "${SEALED_STAGE}/prompts" "${SEALED_STAGE}/schemas" "${SEALED_STAGE}/hud"
cp "${MODEL_SRC_FILE}" "${SEALED_STAGE}/model/vision-llm.gguf"
cp "${REPO_ROOT}/iso/model-pack/model.toml" "${SEALED_STAGE}/model.toml"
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
id vision >/dev/null 2>&1 || useradd -m -s /bin/bash -G audio,video,netdev vision
mkdir -p /var/lib/vision /opt/vision/venv /run/vision
chown -R vision:vision /var/lib/vision

# Install daemon & voice into /opt/vision/venv
python3 -m venv /opt/vision/venv
/opt/vision/venv/bin/pip install --no-cache-dir /opt/vision-src/daemon /opt/vision-src/voice
/opt/vision/venv/bin/pip install --no-cache-dir "piper-tts>=1.2.0" || echo "[vision-setup] WARNING: piper-tts unavailable for Python 3.13; espeak-ng fallback active."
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

# Verify sealed manifest immediately inside build chroot
/opt/vision/venv/bin/vision-verify

# Auto-login tty1 -> labwc Wayland session
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<'AUTO'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin vision --noclear %I $TERM
AUTO

cat > /home/vision/.bash_profile <<'PROF'
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec labwc
fi
PROF
chown vision:vision /home/vision/.bash_profile

# Enable Vision systemd units
systemctl enable NetworkManager vision-verify vision-llm vision-daemon vision-voice

# Slim rootfs cleanly to fit single unsplit ISO comfortably under GitHub's 2 GiB asset limit
rm -rf /usr/share/doc/* /usr/share/man/* /usr/share/info/* /usr/share/lintian/* /var/cache/apt/archives/*.deb /var/lib/apt/lists/*
find /usr/share/locale -mindepth 1 -maxdepth 1 ! -name 'en*' -exec rm -rf {} + 2>/dev/null || true
if [ -f /etc/initramfs-tools/initramfs.conf ] && command -v update-initramfs >/dev/null 2>&1; then
  sed -i 's/^COMPRESS=.*/COMPRESS=xz/' /etc/initramfs-tools/initramfs.conf
  grep -q '^COMPRESS=xz' /etc/initramfs-tools/initramfs.conf || echo 'COMPRESS=xz' >> /etc/initramfs-tools/initramfs.conf
  update-initramfs -u -k all || true
fi
HOOK
chmod 0755 config/hooks/live/0100-vision-setup.hook.chroot

echo "[build-iso] Step 5/6: Building Debian 13 live ISO (xz SquashFS)..."
lb build

echo "[build-iso] Step 6/6: Caching chroot & saving ISO..."
rm -rf "${CACHE_ROOTFS}/chroot"
cp -a chroot "${CACHE_ROOTFS}/chroot"
mkdir -p "${CACHE_ROOTFS}/iso-tree"
rm -rf "${CACHE_ROOTFS}/iso-tree/"*
cp -a binary/. "${CACHE_ROOTFS}/iso-tree/"
cp live-image-amd64.hybrid.iso "${DIST_DIR}/${ISO_NAME}"
sha256sum "${DIST_DIR}/${ISO_NAME}" > "${DIST_DIR}/${ISO_NAME}.sha256"
SIZE_BYTES="$(stat -c%s "${DIST_DIR}/${ISO_NAME}")"
echo "[build-iso] DONE -> ${DIST_DIR}/${ISO_NAME} (${SIZE_BYTES} bytes)"
