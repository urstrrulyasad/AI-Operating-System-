#!/usr/bin/env bash
set -euo pipefail

# Downloads a pinned, CPU-friendly starter GGUF model into iso/model-pack/vision-llm.gguf
# and verifies its exact upstream Hugging Face LFS SHA-256 checksum.
#
# Presets:
#   qwen2.5-3b (default) -> 2,104,932,768 B, Q4_K_M (~3.35 GB runtime RSS on 8 GB target, best accuracy & safety)
#   qwen2.5-1.5b         -> 1,117,320,736 B, Q4_K_M (~1.75 GB runtime RSS, faster/lighter fallback)
#   qwen3-0.6b           ->   639,446,688 B, Q8_0   (~0.90 GB runtime RAM, ultra-slim)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUT_DIR="${REPO_ROOT}/iso/model-pack"
OUT_FILE="${OUT_DIR}/vision-llm.gguf"
PRESET="${VISION_LLM_PRESET:-qwen2.5-3b}"

mkdir -p "${OUT_DIR}"

case "${PRESET}" in
  qwen2.5-3b)
    MODEL_ID="vision-default-qwen2.5-3b-q4_k_m"
    URL="https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf"
    EXPECTED_SHA256="626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d"
    ;;
  qwen2.5-1.5b)
    MODEL_ID="vision-compact-qwen2.5-1.5b-q4_k_m"
    URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    EXPECTED_SHA256="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
    ;;
  qwen3-0.6b)
    MODEL_ID="vision-slim-qwen3-0.6b-q8_0"
    URL="https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q8_0.gguf"
    EXPECTED_SHA256="9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"
    ;;
  *)
    echo "[fetch_model] Unknown preset '${PRESET}'. Use 'qwen2.5-3b', 'qwen2.5-1.5b', or 'qwen3-0.6b'." >&2
    exit 1
    ;;
esac

verify_sha() {
  local file="$1"
  local actual
  actual="$(sha256sum "${file}" | awk '{print $1}')"
  if [[ "${actual}" != "${EXPECTED_SHA256}" ]]; then
    echo "[fetch_model] SHA-256 MISMATCH for ${file}: expected=${EXPECTED_SHA256}, actual=${actual}" >&2
    return 1
  fi
  return 0
}

if [[ -f "${OUT_FILE}" && "${VISION_FORCE_DOWNLOAD:-0}" != "1" ]]; then
  if verify_sha "${OUT_FILE}"; then
    echo "[fetch_model] Already present & SHA-256 verified: ${OUT_FILE}"
    exit 0
  fi
  echo "[fetch_model] Existing file failed SHA-256; re-downloading..."
fi

TMP_FILE="${OUT_FILE}.part"
echo "[fetch_model] Downloading preset '${PRESET}' (${MODEL_ID})..."
curl -fL --retry 3 --retry-delay 5 -o "${TMP_FILE}" "${URL}"

MAGIC="$(head -c 4 "${TMP_FILE}")"
if [[ "${MAGIC}" != "GGUF" ]]; then
  echo "[fetch_model] Invalid GGUF header ('${MAGIC}'). Aborting." >&2
  rm -f "${TMP_FILE}"
  exit 1
fi

if ! verify_sha "${TMP_FILE}"; then
  rm -f "${TMP_FILE}"
  exit 1
fi

mv "${TMP_FILE}" "${OUT_FILE}"
chmod 0644 "${OUT_FILE}"
echo "[fetch_model] Verified & saved ${OUT_FILE} (sha256=${EXPECTED_SHA256})"
