"""Vision OS offline voice orchestrator daemon."""

from __future__ import annotations

import os
import sys
import time
import tomllib
from pathlib import Path

import httpx

from .audio_io import probe_audio, record_clip
from .stt import WhisperSTT
from .tts import PiperTTS
from .wake import consume_ptt_trigger, match_wake_word

DEFAULT_CONFIG = Path("/usr/share/vision/model.toml")
PTT_TRIGGER_PATH = Path("/run/vision/ptt.trigger")


def _load_voice_cfg() -> tuple[dict, str]:
    path = Path(os.environ.get("VISION_CONFIG_PATH", str(DEFAULT_CONFIG)))
    if not path.is_file():
        return {
            "enabled": True,
            "wake_word": "hey vision",
            "stt_model": "/usr/share/vision/voice/ggml-tiny.en.bin",
            "tts_voice": "/usr/share/vision/voice/en_GB-alan-medium.onnx",
            "tts_fallback": "espeak-ng",
            "sample_rate": 16000,
        }, "http://127.0.0.1:8765"
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    h = raw.get("hud", {})
    daemon_url = f"http://{h.get('daemon_host', '127.0.0.1')}:{h.get('daemon_port', 8765)}"
    return raw.get("voice", {}), daemon_url


def _post_event(daemon_url: str, state: str, transcript: str | None = None, message: str | None = None) -> None:
    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            client.post(
                f"{daemon_url}/api/voice/event",
                json={"state": state, "transcript": transcript, "message": message},
            )
    except Exception:
        pass


def main() -> int:
    cfg, daemon_url = _load_voice_cfg()
    if not cfg.get("enabled", True):
        print("[vision-voice] Voice disabled in sealed model.toml.")
        return 0

    caps = probe_audio()
    stt = WhisperSTT(cfg.get("stt_model", "/usr/share/vision/voice/ggml-tiny.en.bin"))
    tts = PiperTTS(cfg.get("tts_voice", "/usr/share/vision/voice/en_GB-alan-medium.onnx"), fallback_bin=cfg.get("tts_fallback", "espeak-ng"))

    if not caps.can_record:
        msg = "No audio capture device detected (headless/VM mode). Text HUD remains active."
        print(f"[vision-voice] {msg}")
        _post_event(daemon_url, "audio_unavailable", message=msg)
        # Keep alive cleanly without crash-looping under systemd.
        while True:
            time.sleep(30)

    wake_word = str(cfg.get("wake_word", "hey vision"))
    sample_rate = int(cfg.get("sample_rate", 16000))
    print(f"[vision-voice] Online (wake='{wake_word}', stt={stt.available()}, tts={tts.available()})")
    _post_event(daemon_url, "idle")

    while True:
        try:
            is_ptt = consume_ptt_trigger(PTT_TRIGGER_PATH)
            if is_ptt:
                tts.interrupt()
                _post_event(daemon_url, "listening")
                wav = record_clip(6.0, caps, sample_rate=sample_rate)
            else:
                wav = record_clip(3.5, caps, sample_rate=sample_rate)

            if not wav:
                time.sleep(0.3)
                continue

            try:
                transcript = stt.transcribe(wav)
            finally:
                wav.unlink(missing_ok=True)

            if not transcript:
                continue

            if is_ptt:
                command = transcript
            else:
                matched, command = match_wake_word(transcript, wake_word)
                if not matched:
                    continue
                if not command:
                    tts.speak("Yes, sir?")
                    _post_event(daemon_url, "listening")
                    follow = record_clip(5.0, caps, sample_rate=sample_rate)
                    if not follow:
                        _post_event(daemon_url, "idle")
                        continue
                    try:
                        command = stt.transcribe(follow)
                    finally:
                        follow.unlink(missing_ok=True)
                    if not command:
                        _post_event(daemon_url, "idle")
                        continue

            _post_event(daemon_url, "thinking", transcript=command)
            with httpx.Client(timeout=90.0, trust_env=False) as client:
                resp = client.post(f"{daemon_url}/api/ask", json={"text": command, "source": "voice"})
                reply = str(resp.json().get("reply", "")).strip()

            if reply and tts.available():
                _post_event(daemon_url, "speaking")
                tts.speak(reply)
            _post_event(daemon_url, "idle")
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"[vision-voice] warning: {exc}", file=sys.stderr)
            _post_event(daemon_url, "idle")
            time.sleep(1.0)


if __name__ == "__main__":
    raise SystemExit(main())
