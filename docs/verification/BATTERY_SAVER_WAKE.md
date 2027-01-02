# Low-power always-ready Vision voice mode

## Design

Battery saver is the default voice wake mode for an active, unlocked desktop.
PipeWire captures mono 16 kHz PCM into a bounded, in-memory stream. A simple
voice activity detector waits for speech. A resident offline PocketSphinx
keyword decoder examines speech candidates for the configured wake phrase
("Hey Vision") and, if enabled and not strict, the short "Vision" phrase.

Unmatched speech is discarded in memory: no WAV file, Whisper process or
LLM task is created for a rejected candidate. PocketSphinx is only a permissive
prefilter; the existing Whisper transcript prefix matcher, user preferences,
session/privacy checks and OS safety policy still decide whether a wake
and subsequent task may proceed. Push-to-talk skips the keyword gate.

For an accepted candidate, the existing Whisper/command/acknowledgement flow
runs normally. Capture pauses during playback and processing to prevent
self-triggering, and resumes automatically afterward. The listener also
stops capture on microphone mute, disabled listening, lock or suspend; it
does not promise wake-from-suspend.

The STT decoder and keyword models are local. The ISO builds against
the version-pinned PocketSphinx wheel, verifies the Debian 13 amd64 wheel
SHA-256 and stages its acoustic model and dictionary into the sealed voice
pack before generating the integrity manifest. No runtime model download,
cloud microphone streaming or background transcription is required by
the keyword filter.

For development outside an ISO, install the native extra with `cd voice && uv sync --python 3.13 --extra dev --extra wake`. Standard dev installations without the optional native engine use the explicit compatibility fallback.

Settings → Sound & Microphone offers:
- **Battery saver:** keyword prefilter (default).
- **Compatibility:** previous Whisper wake recognition, for accents or
  microphones the prefilter misses.

If the keyword engine cannot initialize, the service visibly reports a
Whisper compatibility fallback instead of silently losing wake functionality.
Diagnostics report the actual wake engine, rejected clips, possible wake
candidates, and Whisper runs since the service started. A short wake phrase
can have more false candidates than a longer phrase. The full wake-prefix
check is retained even after a keyword hit.

## Verification and physical acceptance

The CI suite validates native keyword recognition for both wake phrases using
locally generated synthetic English speech, silence rejection, mode selection,
short-wake opt-out, resident decoder reuse, and rejection of unrelated
candidates without launching Whisper or creating capture files. These
checks do not measure physical-microphone recognition accuracy or power use.

On a real laptop, test both the long and short wake phrases in a quiet room,
around fan noise and ordinary conversations, including different accents
and microphone distances. Verify inline commands and a standalone wake
followed by a command. Confirm mute and screen lock stop capture; then
unlock and verify listening resumes. Try mode and installed mode should
both work without network access.

Compare 30–60 minutes of idle listening in battery-saver mode and compatibility
mode at matching display brightness, audio gain, power profile, and background
workload; repeat with a 30–60-minute voice-disabled baseline. Record CPU time,
RSS and battery energy decrease. On an installed Vision OS terminal:

```sh
systemctl --user show vision-voice.service -p CPUUsageNSec -p MemoryCurrent
upower -i "$(upower -e | grep -m1 battery)"
```

Record starting and ending CPUUsageNSec and battery energy (Wh) if exposed by
hardware. Read the voice diagnostics counters after each run. A quiet-room
test should have zero new Whisper runs; ordinary speech without a wake
phrase should be rejected without Whisper where the keyword filter succeeds.
Count true wake detections, missed wakes and false wakes, not just model hits.

No specific CPU percentage, battery runtime or zero-drain guarantee is claimed.
The microphone, audio stack and keyword detector require some energy; actual
savings and wake accuracy are hardware-dependent.
