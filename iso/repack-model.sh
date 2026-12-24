#!/usr/bin/env bash
set -euo pipefail

# FAST REPACK: replaces /usr/share/vision model pack inside cached rootfs,
# regenerates manifest.sha256, re-compresses ONLY filesystem.squashfs, and
# re-wraps the bootable hybrid ISO (takes ~2-4 min instead of full rebuild).

REPO_ROOT="${REPO_ROOT:-/work}"
CACHE_BASE="${VISION_CACHE_DIR:-/cache}"
CACHE_ROOTFS="${CACHE_BASE}/vision-rootfs"
DIST_DIR="${REPO_ROOT}/dist"
ISO_NAME="vision-os-amd64.iso"

if [[ ! -d "${CACHE_ROOTFS}/chroot" || ! -d "${CACHE_ROOTFS}/iso-tree" ]]; then
  echo "[repack] ERROR: Cached rootfs not found in ${CACHE_ROOTFS}. Run full build-iso.sh first." >&2
  exit 1
fi

MODEL_SRC="${REPO_ROOT}/iso/model-pack/vision-llm.gguf"
if [[ ! -f "${MODEL_SRC}" ]]; then
  echo "[repack] ERROR: Missing replacement model at ${MODEL_SRC}" >&2
  exit 1
fi

MAGIC="$(head -c 4 "${MODEL_SRC}")"
if [[ "${MAGIC}" != "GGUF" ]]; then
  echo "[repack] ERROR: ${MODEL_SRC} is not a valid GGUF file (header='${MAGIC}')." >&2
  exit 1
fi

SEALED="${CACHE_ROOTFS}/chroot/usr/share/vision"
echo "[repack] Unlocking cached sealed directory for maintainer repack..."
chmod -R u+w "${SEALED}"

cp "${MODEL_SRC}" "${SEALED}/model/vision-llm.gguf"
cp "${REPO_ROOT}/iso/model-pack/model.toml" "${SEALED}/model.toml"
cp "${REPO_ROOT}/config/policy.toml" "${SEALED}/policy.toml"
cp "${REPO_ROOT}/llm/prompts/system.md" "${SEALED}/prompts/system.md"
cp "${REPO_ROOT}/llm/schemas/tool_call.schema.json" "${SEALED}/schemas/"
cp "${REPO_ROOT}/llm/schemas/tool_call.gbnf" "${SEALED}/schemas/"

if [[ -d "${REPO_ROOT}/iso/model-pack/voice" ]]; then
  cp "${REPO_ROOT}/iso/model-pack/voice/"* "${SEALED}/voice/" || true
fi
if [[ -f "${REPO_ROOT}/hud/dist/index.html" ]]; then
  rm -rf "${SEALED}/hud/"*
  cp -r "${REPO_ROOT}/hud/dist/." "${SEALED}/hud/"
fi

echo "[repack] Regenerating manifest.sha256 (all files in /usr/share/vision)..."
python3 - "${SEALED}" <<'PY'
import hashlib, sys
from pathlib import Path

root = Path(sys.argv[1])
targets = [
    p for p in sorted(root.rglob("*"))
    if p.is_file() and p.name not in {"manifest.sha256", "manifest.sha256.sig"}
]
lines = []
for f in sorted(targets, key=lambda p: p.relative_to(root).as_posix()):
    h = hashlib.sha256()
    with f.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    lines.append(f"{h.hexdigest()}  {f.relative_to(root).as_posix()}")
(root / "manifest.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"[repack] Wrote {len(lines)} SHA-256 entries to manifest.sha256")
PY

echo "[repack] Re-locking /usr/share/vision (root:root, read-only 0444)..."
chown -R root:root "${SEALED}"
find "${SEALED}" -type d -exec chmod 0555 {} +
find "${SEALED}" -type f -exec chmod 0444 {} +

echo "[repack] Re-compressing filesystem.squashfs (zstd)..."
rm -f "${CACHE_ROOTFS}/iso-tree/live/filesystem.squashfs"
mksquashfs "${CACHE_ROOTFS}/chroot" "${CACHE_ROOTFS}/iso-tree/live/filesystem.squashfs" \
  -comp zstd -Xcompression-level 6 -noappend

echo "[repack] Wrapping hybrid BIOS+UEFI ISO..."
mkdir -p "${DIST_DIR}"
xorriso -as mkisofs \
  -iso-level 3 \
  -full-iso9660-filenames \
  -volid "VISION_OS" \
  -isohybrid-mbr /usr/lib/ISOLINUX/isohdpfx.bin \
  -b isolinux/isolinux.bin \
  -c isolinux/boot.cat \
  -no-emul-boot -boot-load-size 4 -boot-info-table \
  -eltorito-alt-boot \
  -e boot/grub/efi.img \
  -no-emul-boot -isohybrid-gpt-basdat \
  -output "${DIST_DIR}/${ISO_NAME}" \
  "${CACHE_ROOTFS}/iso-tree"

sha256sum "${DIST_DIR}/${ISO_NAME}" > "${DIST_DIR}/${ISO_NAME}.sha256"
echo "[repack] DONE -> ${DIST_DIR}/${ISO_NAME}"
