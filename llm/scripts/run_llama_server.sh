#!/usr/bin/env bash
set -euo pipefail

# Boot-time launcher for vision-llm.service.
# Reads the sealed /usr/share/vision/model.toml descriptor, reserves 2 logical
# CPU threads for the Wayland HUD & PipeWire voice stack, and enables q8_0 KV cache
# quantization for smooth operation on 8 GB RAM CPU-only machines.

CONFIG_FILE="${VISION_CONFIG_PATH:-/usr/share/vision/model.toml}"

read -r MODEL_FILE HOST PORT CTX KV_TYPE RESERVE GPU_LAYERS <<EOF
$(python3 - "${CONFIG_FILE}" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    m = tomllib.load(fh)["model"]
print(
    m["file"],
    m.get("host", "127.0.0.1"),
    m.get("port", 8081),
    m.get("context_size", 4096),
    m.get("kv_cache_type", "q8_0"),
    max(2, m.get("threads_reserve", 2)),
    m.get("gpu_layers", 0),
)
PY
)
EOF

if [[ ! -f "${MODEL_FILE}" ]]; then
  echo "[vision-llm] Sealed model missing: ${MODEL_FILE}" >&2
  exit 1
fi

TOTAL_CORES="$(nproc 2>/dev/null || echo 4)"
THREADS=$(( TOTAL_CORES - RESERVE ))
if (( THREADS < 1 )); then THREADS=1; fi
# Cap inference at three workers to leave capacity for voice and desktop.
if (( THREADS > 3 )); then THREADS=3; fi

# CPU ISA feature check (prevent unexpected SIGILL on older SSE4.2-only CPUs)
if [[ -r /proc/cpuinfo ]] && ! grep -q '\bavx2\b' /proc/cpuinfo; then
  if [[ -x /usr/local/bin/llama-server-sse42 ]]; then
    LLAMA_BIN=/usr/local/bin/llama-server-sse42
  else
    echo "[vision-llm] WARNING: CPU lacks AVX2 and no sse42 fallback binary found." >&2
    LLAMA_BIN=/usr/local/bin/llama-server
  fi
else
  LLAMA_BIN=/usr/local/bin/llama-server
fi

echo "[vision-llm] Starting ${LLAMA_BIN} (model=${MODEL_FILE}, ctx=${CTX}, kv=${KV_TYPE}, threads=${THREADS})"
exec "${LLAMA_BIN}" \
  --model "${MODEL_FILE}" \
  --host "${HOST}" \
  --port "${PORT}" \
  --ctx-size "${CTX}" \
  --cache-type-k "${KV_TYPE}" \
  --cache-type-v "${KV_TYPE}" \
  --threads "${THREADS}" \
  --threads-batch "${THREADS}" \
  --batch-size 256 \
  --ubatch-size 128 \
  --n-gpu-layers "${GPU_LAYERS}" \
  --jinja \
  --no-webui \
  --parallel 1 \
  --metrics
