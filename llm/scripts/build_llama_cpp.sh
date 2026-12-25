#!/usr/bin/env bash
set -euo pipefail

# Builds portable CPU-only llama-server for Vision OS (zero GPU drivers required).
# Outputs binary to $OUT_DIR/llama-server (default: /usr/local/bin).

LLAMA_TAG="${LLAMA_CPP_TAG:-b13668}"
SRC_DIR="${LLAMA_SRC_DIR:-/tmp/llama.cpp-src}"
OUT_DIR="${OUT_DIR:-/usr/local/bin}"
CPU_ARCH="${VISION_CPU_ARCH:-avx2}"

if [[ ! -d "${SRC_DIR}" ]]; then
  git clone --depth 1 --branch "${LLAMA_TAG}" https://github.com/ggml-org/llama.cpp.git "${SRC_DIR}"
fi

CMAKE_FLAGS=(
  -B "${SRC_DIR}/build"
  -DCMAKE_BUILD_TYPE=Release
  -DBUILD_SHARED_LIBS=OFF
  -DGGML_NATIVE=OFF
  -DGGML_BLAS=ON
  -DGGML_BLAS_VENDOR=OpenBLAS
  -DGGML_CUDA=OFF
  -DGGML_VULKAN=OFF
  -DLLAMA_BUILD_TESTS=OFF
  -DLLAMA_BUILD_EXAMPLES=ON
  -DLLAMA_BUILD_SERVER=ON
  -DLLAMA_CURL=OFF
)

if [[ "${CPU_ARCH}" == "avx2" ]]; then
  CMAKE_FLAGS+=(-DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON)
else
  CMAKE_FLAGS+=(-DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_SSE42=ON)
fi

cmake -S "${SRC_DIR}" "${CMAKE_FLAGS[@]}"
cmake --build "${SRC_DIR}/build" --target llama-server llama-cli -j"$(nproc)"

install -Dm755 "${SRC_DIR}/build/bin/llama-server" "${OUT_DIR}/llama-server"
install -Dm755 "${SRC_DIR}/build/bin/llama-cli" "${OUT_DIR}/llama-cli"
echo "[build_llama_cpp] Installed llama-server & llama-cli to ${OUT_DIR}"
