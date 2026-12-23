#!/usr/bin/env bash
set -euo pipefail

# Splits an ISO into <= PART_MB MiB parts with ordered manifest & SHA-256 sums.
# Usage: bash scripts/split-iso.sh <input.iso> <output_dir> [part_mb=1800]

INPUT_ISO="${1:?Provide input ISO path}"
OUT_DIR="${2:?Provide output directory}"
PART_MB="${3:-1800}"

if [[ ! -f "${INPUT_ISO}" ]]; then
  echo "[split-iso] ERROR: Input ISO not found: ${INPUT_ISO}" >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"
BASE_NAME="$(basename "${INPUT_ISO}")"
FULL_SHA="$(sha256sum "${INPUT_ISO}" | awk '{print $1}')"

echo "[split-iso] Splitting ${INPUT_ISO} into ${PART_MB} MiB parts..."
split -b "${PART_MB}M" -d -a 3 --numeric-suffixes=1 "${INPUT_ISO}" "${OUT_DIR}/${BASE_NAME}.part-"

MANIFEST="${OUT_DIR}/ISO_PARTS_MANIFEST.txt"
PART_SUMS="${OUT_DIR}/PART_SHA256SUMS"
: > "${MANIFEST}"
: > "${PART_SUMS}"

echo "# FULL_ISO_NAME=${BASE_NAME}" > "${MANIFEST}"
echo "# FULL_ISO_SHA256=${FULL_SHA}" >> "${MANIFEST}"

for part in "${OUT_DIR}/${BASE_NAME}.part-"*; do
  pname="$(basename "${part}")"
  psha="$(sha256sum "${part}" | awk '{print $1}')"
  echo "${pname}" >> "${MANIFEST}"
  echo "${psha}  ${pname}" >> "${PART_SUMS}"
done

echo "[split-iso] Created $(grep -v '^#' "${MANIFEST}" | wc -l) parts. Manifest: ${MANIFEST}"
