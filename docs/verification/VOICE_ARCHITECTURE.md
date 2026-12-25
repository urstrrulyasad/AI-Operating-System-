# Vision OS — Unified Voice Architecture

## Execution Pipeline

```text
Physical Mic (non-.monitor) -> PipeWire / WirePlumber -> pw-record --raw (16 kHz mono s16)
  -> 1.0 s Pre-roll Ring Buffer + Adaptive RMS Noise Floor + Mute Check
  -> Whisper.cpp STT (ggml-tiny.en.bin, offline CPU-only)
  -> Wake-Word Matcher ("Hey Vision" / optional "Vision", false-positive guard)
  -> Vision Core API (127.0.0.1:8765/api/ask) -> Specialist Agent -> SafetyGate / ApprovalQueue / AuditLog
  -> Piper TTS (en_GB-alan-medium.onnx, --output-raw) -> pw-play --raw (22050 Hz mono s16) [fallback: espeak-ng]
  -> 0.65 s Echo Cooldown + Clear Pre-roll -> LISTENING_FOR_WAKE_WORD
```

## Unified Service Lifecycle (Live USB & Installed OS)
- **Unit:** `/etc/systemd/user/vision-voice.service`
- **Enabled globally:** `/etc/systemd/user/default.target.wants/vision-voice.service`
- **User identity:** Active logged-in desktop user (no hardcoded username, UID, or home path; never root).
- **Dependencies:** `After=pipewire.service wireplumber.service pipewire-pulse.service`, `Wants=pipewire.service wireplumber.service pipewire-pulse.service`.
- **Recovery:** `Restart=on-failure`, `RestartSec=3`, `StartLimitIntervalSec=120`, `StartLimitBurst=6`, internal exponential backoff (`2s -> 15s`).
- **Hardening:** `NoNewPrivileges=yes`, `PrivateTmp=yes`, `RestrictSUIDSGID=yes`, `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, `MemoryMax=512M`, `TasksMax=48`.
- **Singleton protection:** Per-user `fcntl.flock` lock (`$XDG_RUNTIME_DIR/vision-voice-<uid>.lock`).
- **Legacy unit:** `/etc/systemd/system/vision-voice.service` removed and disabled.

## 15-State Voice Machine (`VoiceState`)
`INITIALIZING` · `AUDIO_UNAVAILABLE` · `READY` · `LISTENING_FOR_WAKE_WORD` · `WAKE_WORD_DETECTED` · `LISTENING_FOR_COMMAND` · `TRANSCRIBING` · `THINKING` · `AWAITING_APPROVAL` · `EXECUTING` · `SPEAKING` · `INTERRUPTED` · `RECOVERING` · `MICROPHONE_MUTED` · `DISABLED`

## Per-User Configuration & Diagnostics
- Preferences: `~/.config/vision-voice.json` (`0600`, atomic write, per-user isolated).
- Live status IPC: `$XDG_RUNTIME_DIR/vision-voice-status.json` (`0600`, atomic write).
- Redacted log: `~/.cache/vision-voice.log` (credentials stripped via regex; no raw audio stored by default).
- CLI diagnostic tool: `/usr/local/bin/vision-voice-diag [--test-mic] [--test-tts] [--export <file>]`.
- GUI panel: `Vision Control Center -> Sound & Mic`.
