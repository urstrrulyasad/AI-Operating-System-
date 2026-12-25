# Vision OS — Voice Verification & Release Readiness Summary

**Date:** 2026-12-25  
**Scope:** Automated, container-verified, and physical-hardware acceptance status  
**Honesty rule:** Tests requiring physical laptop mics/speakers, bare-metal reboots, USB removal, or 8h/24h runs are explicitly marked `BLOCKED` or `NOT TESTED` — never fabricated as `PASS`.

## Verified Results (Executed in This Environment)

| Test Category | Result | Evidence |
| --- | --- | --- |
| Voice automated regression suite (`voice/tests/`) | **PASS** (`262/262`, `0.59s`) | 200 positive continuous wake+command, 10 two-stage, 32 negative false-positive rejections, 15-state machine, monitor-source exclusion, `0600` prefs/status, log redaction, adaptive noise floor, singleton lock, unified user systemd unit, lock-screen policy |
| Real Piper Male TTS -> resample -> real Whisper STT | **PASS** (`4/4`) | `1053ms/1191ms`, `915ms/1199ms`, `822ms/924ms`, `731ms/1003ms`; `100%` wake match on synthetic speech |
| Real Female `espeak-ng` (`en-gb+f3`) -> real Whisper STT | **PASS** (`1/1`) | Transcribed `'Hey vision, open terminal.'`, `wake=True` |
| `PiperTTS` -> `pw-play --raw` pipe check | **PASS** | Verified `--raw` arg passed and `76,800 B` valid PCM16 streamed; real `/usr/bin/pw-play` accepts `--raw` |
| `record_clip()` (`pw-record --raw`) -> WAV -> Whisper STT | **PASS** | `RAW_RECORD_OK frames=16000` + valid transcription `'Hey Vision, check memory usage.'` |
| Daemon pytest suite (`daemon/tests/`) | **PASS** (`58/58`, `23.74s`) | Includes specialist agents, app installer SafetyGate approval, voice-approval block, integrity, learning |
| Sealed pack integrity (`vision-verify`) | **PASS** | `OK (12 files verified, model=6a1a2eb6d156, mode=sealed)` |
| App ecosystem diagnostics (`vision-app-diag`) | **PASS** | `41/41` bins OK, `56` desktop entries (`0` errors), `10/10` compat flags `true`, `text/plain` -> `sublime_text.desktop` |

## Wake-Word Engine Evaluation (Phase 7)
| Engine | Status | Notes |
| --- | --- | --- |
| Current Whisper.cpp (`ggml-tiny.en.bin`) + Pre-roll + Adaptive RMS + False-Positive Guard | **ACTIVE (PASS synthetic)** | Already bundled (`75 MB`, MIT), zero extra RAM model, 200/200 positive & 32/32 negative pattern checks passed |
| openWakeWord | **NOT TESTED** | Requires custom trained `"Hey Vision"` wake-word ONNX model; do not substitute unrelated pretrained keyword |
| Sherpa-ONNX KWS | **NOT TESTED** | Candidate future optimization for `<2%` idle CPU |
| Vosk streaming | **NOT TESTED** | Lightweight (`~40 MB`) candidate for ultra-low-CPU wake-word |

## Physical Hardware Acceptance Matrix (Phase 15)
| Scenario | Live USB | Installed SSD | Status |
| --- | --- | --- | --- |
| Automatic `systemd --user` voice startup | Required | Required | **BLOCKED** (run `vision-voice-diag` on hardware) |
| Internal / USB / Bluetooth mic detection | Required | Required | **BLOCKED** (physical audio hardware required) |
| Spoken `"Hey Vision"` (Indian English + noise, 100+ cmds) | Required | Required | **BLOCKED** (physical mic required) |
| Two-stage & continuous spoken commands | Required | Required | **BLOCKED** (physical mic required) |
| Audible Piper / `espeak-ng` speaker response | Required | Required | **BLOCKED** (physical speakers required) |
| Suspend / resume & hotplug recovery | Required | Required | **BLOCKED** (physical laptop required) |
| Installed SSD without USB, multi-user isolation, reboot persistence | N/A | Required | **BLOCKED** (disposable disk/hardware test required) |
| 8h voice reliability & 24h endurance soak | Required | Required | **NOT TESTED** (time/hardware required) |

## Release Recommendation
**CONDITIONAL / PRE-RELEASE ONLY (NOT STABLE)** until physical hardware acceptance tests in Live USB and Installed SSD modes are executed with `vision-voice-diag --test-mic --test-tts` and marked `PASS`.
