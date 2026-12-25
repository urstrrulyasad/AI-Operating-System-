# Vision OS — Voice Root Cause Analysis

**Date:** 2026-12-25  
**Scope:** Live USB (`Try Vision OS`) and permanently installed SSD/HDD Vision OS  
**Status:** Software root causes **FIXED**; physical hardware round-trip acceptance **BLOCKED** (requires physical laptop boot & spoken tests).

## Confirmed Root Causes (Evidence-Based)

1. **`pw-play` missing `--raw` flag (`voice/vision_voice/tts.py`) — CRITICAL**
   - `piper --output-raw` writes headerless 22050 Hz mono s16 PCM bytes (verified `75,264 B`, `RC=0`).
   - `PiperTTS._speak_sentence()` piped raw PCM into `pw-play --rate 22050 --channels 1 --format s16 -` **without `--raw`**.
   - On PipeWire 1.4, reading stdin `-` without `--raw` expects a container header and fails silently (`stderr=DEVNULL`).
   - `PiperTTS` also returned `False` without falling back to `espeak-ng` when `pw-play` exited non-zero.
   - **Fix:** Added `--raw` to `pw-play` (plus optional `--target <speaker>`) and wired automatic fallthrough to `espeak-ng`.

2. **`pw-record` killed with `SIGTERM` on `.wav` container (`voice/vision_voice/audio_io.py`) — HIGH**
   - Terminating `pw-record ... file.wav` with `SIGTERM` risked unflushed/corrupt RIFF headers.
   - **Fix:** Switched capture to `pw-record --raw --rate 16000 --channels 1 --format s16 [--target <mic>] -`, writing a valid aligned PCM16 WAV via `write_wav_pcm16()`. Added `arecord -q -t raw` fallback.

3. **Duplicate competing PipeWire / WirePlumber startup (`wayfire.ini`, `labwc/autostart`) — HIGH**
   - Debian 13 enables `pipewire.service`, `pipewire-pulse.service`, and `wireplumber.service` via systemd user units.
   - Wayfire/labwc previously spawned manual `pipewire` + `wireplumber` in parallel, causing competing WirePlumber instances (`Translate ID error: '-1'`).
   - **Fix:** Replaced manual spawns with idempotent `systemctl --user start pipewire.socket pipewire-pulse.socket pipewire wireplumber`.

4. **Missing unified `systemd --user` service & singleton lock — HIGH**
   - `vision-voice` previously launched via `sleep 3; exec vision-voice` in `wayfire.ini`, while a legacy system unit `/etc/systemd/system/vision-voice.service` ran as `User=vision` with `ProtectHome=yes` (cannot read user prefs or non-`vision` PipeWire sockets).
   - **Fix:** Added unified `/etc/systemd/user/vision-voice.service` enabled globally in `/etc/systemd/user/default.target.wants/` for Live USB, Calamares primary user, and any newly created user. Removed legacy system unit. Added `fcntl.flock` singleton lock (`acquire_instance_lock()`).

5. **Pipeline blind spots & UX defects (`voice/vision_voice/main.py`, `wake.py`) — MEDIUM**
   - No retry when mic appeared after second 3 of boot (previously `while True: time.sleep(30)`).
   - No pre-roll buffer across chunk boundaries (split `"Hey | Vision"` risk).
   - No echo-suppression cooldown after TTS playback.
   - No live diagnostics status JSON or redacted log file.
   - Too-strict static RMS threshold (`0.012`).
   - **Fix:** Implemented 15-state machine (`VoiceState`), 1.0 s pre-roll ring buffer, 0.65 s echo cooldown, adaptive noise floor, monitor-source exclusion (`*.monitor`), mute respect, bounded exponential backoff (`2s..15s`), `$XDG_RUNTIME_DIR/vision-voice-status.json` (`0600`), and redacted `~/.cache/vision-voice.log`.

## Non-Root-Cause Findings
- **Whisper.cpp (`ggml-tiny.en.bin`)** was **NOT** the root cause: real end-to-end synthetic-speech testing (`Piper -> resample -> Whisper`) transcribed **4/4** male phrases + **1/1** female `espeak-ng` phrase with `100%` wake-word match in `~924–1199 ms`.
- **Laptop audio firmware** (`firmware-sof-signed`, `firmware-intel-sound`, `firmware-realtek`, `firmware-cirrus`, `alsa-ucm-conf`, `alsa-topology-conf`) is already installed in the Debian 13 chroot and explicitly pinned in `iso/package-lists/vision.list.chroot`.
