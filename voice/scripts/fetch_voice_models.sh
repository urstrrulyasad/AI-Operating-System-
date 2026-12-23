#!/usr/bin/env bash
set -euo pipefail

# Downloads pinned offline voice models into iso/model-pack/voice/
# and verifies upstream Hugging Face LFS SHA-256 checksums.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUT_DIR="${REPO_ROOT}/iso/model-pack/voice"
mkdir -p "${OUT_DIR}"

fetch_and_verify() {
  local target="$1"
  local url="$2"
  local expected_sha="$3"
  local min_bytes="$4"

  if [[ -f "${target}" && "${VISION_FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if [[ -n "${expected_sha}" ]]; then
      local actual
      actual="$(sha256sum "${target}" | awk '{print $1}')"
      if [[ "${actual}" == "${expected_sha}" ]]; then
        echo "[fetch_voice] Verified & cached: ${target}"
        return 0
      fi
    else
      local sz
      sz="$(stat -c%s "${target}" 2>/dev/null || wc -c < "${target}")"
      if (( sz >= min_bytes )); then
        echo "[fetch_voice] Already present: ${target} (${sz} bytes)"
        return 0
      fi
    fi
  fi

  echo "[fetch_voice] Downloading ${target}..."
  curl -fL --retry 3 --retry-delay 5 -o "${target}.part" "${url}"
  if [[ -n "${expected_sha}" ]]; then
    local actual
    actual="$(sha256sum "${target}.part" | awk '{print $1}')"
    if [[ "${actual}" != "${expected_sha}" ]]; then
      echo "[fetch_voice] SHA-256 MISMATCH for ${target}: expected=${expected_sha}, actual=${actual}" >&2
      rm -f "${target}.part"
      exit 1
    fi
  fi
  mv "${target}.part" "${target}"
  chmod 0644 "${target}"
}

fetch_and_verify \
  "${OUT_DIR}/ggml-tiny.en.bin" \
  "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.en.bin" \
  "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f" \
  50000000

fetch_and_verify \
  "${OUT_DIR}/en_GB-alan-medium.onnx" \
  "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx" \
  "149984ff0aedb53d9d5a0051f5ce5d0532bca5237d7a8f16ec624d4d98904dd1" \
  40000000

fetch_and_verify \
  "${OUT_DIR}/en_GB-alan-medium.onnx.json" \
  "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx.json" \
  "" \
  1000

echo "[fetch_voice] All voice models verified & ready in ${OUT_DIR}"
