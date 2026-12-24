#!/usr/bin/env bash
set -euo pipefail

# Builds the full bootable Vision OS hybrid BIOS+UEFI ISO on Linux via Docker.
# Usage: ./scripts/build-iso.sh [qwen2.5-1.5b|qwen3-0.6b] [trixie|backports|deb] [avx2|sse42]

PRESET="${1:-qwen2.5-1.5b}"
KERNEL_SOURCE="${2:-trixie}"
CPU_ARCH="${3:-avx2}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

docker info >/dev/null 2>&1 || {
  echo "[build-iso] ERROR: Docker is not running or inaccessible." >&2
  exit 1
}

echo "[build-iso] Building HUD production bundle..."
(cd "${REPO_ROOT}/hud" && npm ci --no-audit --no-fund && npm run build)

echo "[build-iso] Building Docker builder image (vision-iso-builder:trixie)..."
docker build -t vision-iso-builder:trixie -f "${REPO_ROOT}/iso/Dockerfile" "${REPO_ROOT}/iso"

echo "[build-iso] Running Debian 13 ISO build (preset=${PRESET}, kernel=${KERNEL_SOURCE}, cpu=${CPU_ARCH})..."
docker run --rm --privileged \
  -v "${REPO_ROOT}:/work" \
  -v vision-rootfs-cache:/cache \
  -e "VISION_CACHE_DIR=/cache" \
  -e "VISION_LLM_PRESET=${PRESET}" \
  -e "VISION_KERNEL_SOURCE=${KERNEL_SOURCE}" \
  -e "VISION_CPU_ARCH=${CPU_ARCH}" \
  vision-iso-builder:trixie \
  /work/iso/build-iso.sh

echo "[build-iso] DONE -> ${REPO_ROOT}/dist/vision-os-amd64.iso"
sha256sum "${REPO_ROOT}/dist/vision-os-amd64.iso"
