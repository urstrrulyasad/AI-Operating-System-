# Laptop voice follow-up — 2026-12-25

When voice recognition stays in TRANSCRIBING without detecting a wake word, check
whether the source is correct, capture signal is distorted, and playback is audible.
A near-full-scale signal can result from excessive input gain, a bad source,
clipping or another capture/driver issue. Component readiness does not establish
that a microphone or a wake phrase has been successfully verified.

## Changes

- Do not send severely saturated, clipped or DC-biased PCM to the wake matcher;
  report microphone overload, with clipping and recognition outcomes. Preserve
  privacy by not saving unrelated ambient transcripts.
- Report failed Whisper subprocesses rather than silently treating them as silence.
- Package pactl so users can select physical audio sources/sinks; prefer the actual
  WirePlumber default when falling back to numeric IDs.
- Align short "Vision" wake preference defaults with Settings; explicit opt-outs
  and strict mode are still respected.
- For a wake-only utterance, preserve an immediate command if one arrives, otherwise
  acknowledge with "Yes, I am listening" (when spoken replies are enabled), then
  capture the following command.
- Refresh diagnostics every second while Sound & Microphone is open; label stale
  status data. Expose a user-initiated 70% selected microphone gain button.
- Distinguish wake listening, transcribing, input overload and actual agent
  processing in the HUD. Voice events no longer overwrite unrelated agent task states.

## Physical laptop test

First set playback and recording gain to comfortable values:
```bash
wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 70%
wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0
wpctl set-volume @DEFAULT_AUDIO_SINK@ 65%
wpctl set-mute @DEFAULT_AUDIO_SINK@ 0
systemctl --user restart vision-voice.service
```

Open Sound & Microphone, select the internal microphone in the device list and
run Test Mic & STT while speaking normally. The test should capture intelligible
speech and report low clipping. Use Test Speakers / TTS to confirm playback.
Say "Hey Vision" and wait for acknowledgement, then ask "What time is it?".
Repeat with "Vision" in normal wake sensitivity mode and the short phrase enabled.
Try "Hey Vision, open calculator" and verify the Calculator actually opens.
Repeat in live and installed mode with sound enabled and offline.

If still unsuccessful, collect `wpctl status`, `vision-voice-diag --test-mic`
and `journalctl --user -u vision-voice -b -n 60 --no-pager`. Redact personal
information and speech text before sharing. Do not assume software quality
checks prove that a physical microphone works.
