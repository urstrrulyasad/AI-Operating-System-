# Vision OS — Voice Diagnostics & Troubleshooting Guide

## Quick Self-Check (Live USB or Installed OS)

Open **Terminal** (`Super + Enter` or `Ctrl + Alt + T`) and run:

```sh
vision-voice-diag --test-mic --test-tts --export ~/vision-voice-diag.txt
```

This checks:
- Mode (`LIVE_USB` vs `INSTALLED_OS`), user/groups, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`, PipeWire socket.
- Service status: `vision-verify`, `vision-llm`, `vision-daemon`, user `pipewire`, `wireplumber`, `pipewire-pulse`, `vision-voice`.
- Hardware audio controllers (`lspci`), ALSA capture cards (`arecord -l`), default source/sink (`wpctl`).
- Presence of models & binaries (`whisper-cli`, `piper`, `espeak-ng`, `pw-record`, `pw-play`, `ggml-tiny.en.bin`, `en_GB-alan-medium.onnx`).
- Vision Core connectivity (`http://127.0.0.1:8765/api/verify`).
- Live `$XDG_RUNTIME_DIR/vision-voice-status.json` and last 25 redacted lines of `~/.cache/vision-voice.log`.
- Live 3-second raw PCM16 mic recording -> Whisper transcription (`--test-mic`).
- Live Piper `--output-raw` -> `pw-play --raw` speaker test (`--test-tts`).

## GUI Controls (`Settings -> Sound & Mic`)
- **Readiness badge:**
  - `READY (GREEN)`: PipeWire, Vision Core, STT, and mic all ready.
  - `INITIALIZING / DEGRADED (AMBER)`: Starting up or recovering.
  - `UNAVAILABLE (RED)`: No mic detected or Whisper missing.
  - `DISABLED / MUTED (GREY)`: Voice disabled or mic muted.
- Select physical microphone/speaker (monitor loopback sources automatically excluded).
- Adjust **Microphone sensitivity** (lower values capture quieter speech) and **Wake sensitivity** (`Normal` / `High` / `Strict`).
- Click **Test Speakers / TTS**, **Test Mic & STT**, **Restart Voice**, **Export Logs**, or **Reset**.

## Common Issues
- **`NO MIC` on top bar:** Check `arecord -l` and `lspci | grep -i audio`. On installed systems connected to internet, `vision-driver-setup.service` installs Intel/SOF/Realtek/Cirrus firmware and prompts a restart.
- **No response after "Hey Vision":** Check `journalctl --user -u vision-voice -n 50` and `~/.cache/vision-voice.log` to see captured RMS level and transcribed text.
- **Duplicate audio issues:** Ensure only user units run (`systemctl --user status pipewire wireplumber vision-voice`).
