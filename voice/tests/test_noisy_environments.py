"""Tests for speech-band filtering, adaptive noise floor, and silent/hall/market robustness."""
from __future__ import annotations

import math
import struct

from vision_voice.audio_io import enhance_speech_pcm16, highpass_speech_pcm16, normalize_pcm16
from vision_voice.wake import AdaptiveNoiseFloor, pcm16_rms


def _sine_pcm(freq_hz: float, amp: int, seconds: float = 0.5, sr: int = 16000) -> bytes:
    n = int(sr * seconds)
    return struct.pack(f"<{n}h", *(int(amp * math.sin(2 * math.pi * freq_hz * i / sr)) for i in range(n)))


def test_highpass_rejects_hum_and_preserves_speech_band() -> None:
    hum_60hz = _sine_pcm(60.0, 12000)
    voice_1khz = _sine_pcm(1000.0, 12000)
    hum_out = highpass_speech_pcm16(hum_60hz)
    voice_out = highpass_speech_pcm16(voice_1khz)
    assert pcm16_rms(hum_out) < pcm16_rms(hum_60hz) * 0.45
    assert pcm16_rms(voice_out) > pcm16_rms(voice_1khz) * 0.90


def test_adaptive_noise_floor_profiles_and_room_to_market_transition() -> None:
    nf = AdaptiveNoiseFloor(base_threshold=0.0015)

    # Silent room
    for _ in range(12):
        nf.update(0.0008)
    assert nf.environment == "silent"
    assert nf.threshold() == 0.0015

    # Open hall (moderate ambient + occasional speech spikes)
    for i in range(30):
        nf.update(0.09 if i % 4 == 0 else 0.022)
    assert nf.environment == "hall"
    assert 0.025 <= nf.threshold() <= 0.05
    assert nf.continue_threshold() < nf.threshold()

    # Walk suddenly into a noisy market
    for _ in range(30):
        nf.update(0.075)
    assert nf.environment == "noisy"
    assert nf.threshold() >= 0.11


def test_peak_safe_normalize_prevents_hard_clipping() -> None:
    # Quiet average RMS with one loud transient peak
    samples = [200] * 8000
    samples[1000] = 15000
    raw = struct.pack(f"<{len(samples)}h", *samples)
    out = normalize_pcm16(raw, target_rms=0.08, max_gain=15.0)
    out_samples = struct.unpack(f"<{len(samples)}h", out)
    assert max(abs(s) for s in out_samples) <= 31001


def test_enhance_speech_preserves_silence_and_suppresses_noisy_gaps() -> None:
    silence = b"\x00\x00" * 3200
    assert enhance_speech_pcm16(silence) == silence

    # 0.5s noisy gap + 0.5s speech tone + 0.5s noisy gap
    gap = _sine_pcm(420.0, 600, seconds=0.5)
    speech = _sine_pcm(1000.0, 6000, seconds=0.5)
    combo = gap + speech + gap
    enhanced = enhance_speech_pcm16(combo)
    assert len(enhanced) == len(combo)
    # Speech segment stays much louder than the suppressed noise gap
    gap_rms = pcm16_rms(enhanced[:16000])
    speech_rms = pcm16_rms(enhanced[16000:32000])
    assert speech_rms > gap_rms * 5.0
