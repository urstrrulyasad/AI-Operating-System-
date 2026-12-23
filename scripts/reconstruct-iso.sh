#!/usr/bin/env bash
set -euo pipefail

# Verifies part checksums, reconstructs Vision OS ISO in exact order, verifies full SHA-256.
# Never silently overwrites an existing output ISO.
# Usage: ./reconstruct-iso.sh [parts_dir=.] [output_iso=./vision-os-amd64.iso]

PARTS_DIR="${1:-.}"
MANIFEST="${PARTS_DIR}/ISO_PARTS_MANIFEST.txt"
PART_SUMS="${PARTS_DIR}/PART_SHA256SUMS"

if [[ ! -f "${MANIFEST}" || ! -f "${PART_SUMS}" ]]; then
  echo "[reconstruct] ERROR: Missing ISO_PARTS_MANIFEST.txt or PART_SHA256SUMS in ${PARTS_DIR}" >&2
  exit 1
fi

ISO_NAME="$(grep '^# FULL_ISO_NAME=' "${MANIFEST}" | cut -d= -f2-)"
EXPECTED_FULL="$(grep '^# FULL_ISO_SHA256=' "${MANIFEST}" | cut -d= -f2-)"
OUT_ISO="${2:-./${ISO_NAME}}"

if [[ -e "${OUT_ISO}" ]]; then
  echo "[reconstruct] ERROR: Output file already exists (refusing to overwrite): ${OUT_ISO}" >&2
  exit 1
fi

echo "[reconstruct] Verifying individual part checksums..."
(cd "${PARTS_DIR}" && sha256sum -c "PART_SHA256SUMS")

echo "[reconstruct] Reconstructing ${OUT_ISO}..."
TMP_OUT="${OUT_ISO}.assembling"
: > "${TMP_OUT}"
while IFS= read -r part_name; do
  [[ -z "${part_name}" || "${part_name}" == \#* ]] && continue
  PART_PATH="${PARTS_DIR}/${part_name}"
  if [[ ! -f "${PART_PATH}" ]]; then
    rm -f "${TMP_OUT}"
    echo "[reconstruct] ERROR: Missing part: ${PART_PATH}" >&2
    exit 1
  fi
  cat "${PART_PATH}" >> "${TMP_OUT}"
done < "${MANIFEST}"

echo "[reconstruct] Verifying full ISO SHA-256..."
ACTUAL_FULL="$(sha256sum "${TMP_OUT}" | awk '{print $1}')"
if [[ "${ACTUAL_FULL}" != "${EXPECTED_FULL}" ]]; then
  rm -f "${TMP_OUT}"
  echo "[reconstruct] ERROR: Final ISO SHA-256 mismatch! expected=${EXPECTED_FULL} actual=${ACTUAL_FULL}" >&2
  exit 1
fi

mv "${TMP_OUT}" "${OUT_ISO}"
echo "[reconstruct] SUCCESS -> ${OUT_ISO} (sha256=${ACTUAL_FULL})"
