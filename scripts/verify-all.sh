#!/usr/bin/env bash
set -euo pipefail

# Unified Vision OS Verification Runner (Linux / CI / Container)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "=== [1/5] Generate & validate 520-case eval dataset ==="
PYTHONPATH="${REPO_ROOT}" python3 "${REPO_ROOT}/llm/finetune/generate_eval_500.py"

echo "=== [2/5] Daemon + Security + Adversarial tests ==="
(cd "${REPO_ROOT}/daemon" && uv run --extra dev pytest -v)

echo "=== [3/5] LLM Layer tests ==="
PYTHONPATH="${REPO_ROOT}" "${REPO_ROOT}/daemon/.venv/bin/python" -m pytest "${REPO_ROOT}/llm/tests" -v

echo "=== [4/5] Voice Pipeline tests ==="
(cd "${REPO_ROOT}/voice" && uv run --extra dev pytest -v)

echo "=== [5/5] HUD Typecheck + Production Build ==="
(cd "${REPO_ROOT}/hud" && npm run build)

echo "ALL AVAILABLE VERIFICATION SUITES PASSED."
