#!/bin/sh
# Launch Vision OS AI HUD window (waits briefly for vision-daemon on boot)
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

# Pass --password-store=basic for this local-only loopback HUD profile so
# auto-login sessions never trigger a GNOME Keyring creation popup.
exec chromium \
  --app=http://127.0.0.1:8765 \
  --class=vision-hud \
  --window-size=1180,760 \
  --no-first-run \
  --no-default-browser-check \
  --no-proxy-server \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --password-store=basic \
  --ozone-platform-hint=auto \
  --user-data-dir="${HOME}/.config/vision-hud" \
  "${GPU_FLAG}" \
  "$@"
