#!/bin/sh
# Launch the full Vision command deck, retaining the optional compact widget.
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8765/api/verify >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

# Use hardware GPU acceleration when a DRM render node is accessible;
# otherwise fall back cleanly to software rendering without disabling
# Chromium's sandbox (avoids the unsupported --disable-gpu-sandbox banner).
has_gpu=0
for node in /dev/dri/renderD*; do
  if [ -r "${node}" ] && [ -w "${node}" ]; then
    has_gpu=1
    break
  fi
done

if [ "${has_gpu}" -eq 1 ]; then
  GPU_FLAG="--enable-gpu-rasterization"
else
  GPU_FLAG="--disable-gpu"
fi

HUD_URL="http://127.0.0.1:8765/?full=1"
WIN_SIZE="1280,760"
EXTRA_ARGS="--start-maximized"
for arg in "$@"; do
  if [ "${arg}" = "--compact" ]; then
    HUD_URL="http://127.0.0.1:8765/?compact=1"
    WIN_SIZE="450,330"
    EXTRA_ARGS=""
  elif [ "${arg}" = "--full" ] || [ "${arg}" = "--start-fullscreen" ]; then
    HUD_URL="http://127.0.0.1:8765/?full=1"
    WIN_SIZE="1280,760"
    if [ "${arg}" = "--start-fullscreen" ]; then
      EXTRA_ARGS="${EXTRA_ARGS} --start-fullscreen"
    fi
  else
    EXTRA_ARGS="${EXTRA_ARGS} ${arg}"
  fi
done

# shellcheck disable=SC2086
exec chromium \
  --app="${HUD_URL}" \
  --class=vision-hud \
  --window-size="${WIN_SIZE}" \
  --no-first-run \
  --no-default-browser-check \
  --no-proxy-server \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --password-store=basic \
  --ozone-platform-hint=auto \
  --user-data-dir="${HOME}/.config/vision-hud" \
  "${GPU_FLAG}" \
  ${EXTRA_ARGS}
