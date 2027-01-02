"""Small offline keyword gate for battery-friendly, continuous voice listening.

PocketSphinx only examines speech candidates already identified by the PCM VAD.
It is a *prefilter*, not authorization: the existing Whisper prefix matcher and
OS safety/approval checks must still succeed before a task may be performed.
No network service, raw logs, or ambient-text transcription is involved.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import tempfile

SEALED_MODELS = Path("/usr/share/vision/voice/wake-kws")
DEFAULT_RATE = 16000


def keyphrases(wake_word: str, allow_short: bool, sensitivity: str) -> tuple[tuple[str, str], ...]:
    phrase = " ".join(wake_word.lower().split())
    if not re.fullmatch(r"[a-z]+(?: [a-z]+)*", phrase):
        raise ValueError("Unsupported wake phrase")
    # Verified with PocketSphinx 5.1.1: 1e-40 on the single word "vision" false-triggers
    # on pure digital silence! Keeping short_threshold <= 1e-30 rejects silence cleanly
    # while OpenJarvis-style compatibility mode (default) handles all accents via Faster-Whisper.
    long_threshold = {"high": "1e-40", "normal": "1e-35", "strict": "1e-25"}.get(sensitivity, "1e-35")
    short_threshold = {"high": "1e-35", "normal": "1e-30", "strict": "1e-20"}.get(sensitivity, "1e-30")
    phrases = [(phrase, long_threshold)]
    if allow_short and sensitivity != "strict" and phrase == "hey vision":
        phrases.append(("vision", short_threshold))
    return tuple(phrases)


class KeywordSpotter:
    def __init__(self, wake_word: str, allow_short: bool, sensitivity: str,
                 sample_rate: int = DEFAULT_RATE, *, sealed_models: Path | None = None,
                 decoder_factory=None) -> None:
        if sample_rate != DEFAULT_RATE:
            raise ValueError("Keyword spotter requires 16 kHz mono PCM")
        self.sample_rate = sample_rate
        phrases = keyphrases(wake_word, allow_short, sensitivity)
        if decoder_factory is None:
            from pocketsphinx import Decoder
            decoder_factory = Decoder
        kwargs = {
            "samprate": sample_rate,
            "lm": None,
            "cmn": "batch",
            "logfn": os.devnull,
        }
        # Installed Vision OS requires the build-sealed acoustic model/dictionary.
        # Developer/test runs outside the image can use the packaged defaults.
        model_dir = sealed_models if sealed_models is not None else SEALED_MODELS
        if model_dir.exists() or sealed_models is not None:
            hmm = model_dir / "en-us"
            dictionary = model_dir / "cmudict-en-us.dict"
            if not hmm.is_dir() or not dictionary.is_file():
                raise RuntimeError("Sealed keyword models missing")
            kwargs.update(hmm=str(hmm), dict=str(dictionary))
        with tempfile.TemporaryDirectory(prefix="vision-keywords-") as directory:
            keywords = Path(directory) / "keywords.txt"
            keywords.write_text("".join(f"{phrase} /{threshold}/\n" for phrase, threshold in phrases),
                                encoding="utf-8")
            self.decoder = decoder_factory(kws=str(keywords), **kwargs)

    def possible_wake(self, pcm: bytes) -> bool:
        """Return only a possible keyword hit. Never return background text."""
        if len(pcm) < self.sample_rate // 5 * 2:
            return False
        # Wake matching is prefix-based. Decode at most the first 3.5 seconds
        # of an utterance; the complete original clip remains for Whisper.
        pcm = pcm[:min(len(pcm) & ~1, int(self.sample_rate * 3.5) * 2)]
        # A short silence pad lets the final keyword score settle.
        padding = b"\0" * (self.sample_rate // 4 * 2)
        self.decoder.start_utt()
        try:
            self.decoder.process_raw(pcm + padding, False, True)
        finally:
            self.decoder.end_utt()
        hypothesis = self.decoder.hyp()
        return bool(hypothesis and hypothesis.hypstr.strip())


class WakeFilter:
    """Keep one resident keyword decoder; expose compatibility fallback explicitly."""
    def __init__(self, sample_rate: int = DEFAULT_RATE, *,
                 sealed_models: Path | None = None, factory=KeywordSpotter) -> None:
        self.sample_rate = sample_rate
        self.sealed_models = sealed_models
        self.factory = factory
        self.config = None
        self.spotter = None
        self.failed = False
        self.engine = "Initializing"
        self.warning = ""
        self.candidates = 0
        self.rejections = 0

    def should_transcribe(self, raw: bytes, wake_word: str, allow_short: bool,
                          sensitivity: str, mode: str) -> bool:
        """True permits Whisper verification, never execution. Empty audio is idle."""
        if mode != "battery_saver":
            self.spotter, self.config, self.failed = None, None, False
            self.engine = "Whisper compatibility"
            self.warning = ""
            return bool(raw)
        config = (wake_word, allow_short, sensitivity)
        if config != self.config:
            self.spotter, self.config, self.failed = None, config, False
            self.warning = ""
            try:
                self.spotter = self.factory(*config, sample_rate=self.sample_rate,
                                           sealed_models=self.sealed_models)
            except Exception:
                self.failed = True
        if not self.failed and self.spotter is not None:
            try:
                self.engine = "PocketSphinx keyword filter"
                if not raw:
                    return False
                from .audio_io import enhance_speech_pcm16
                matched = self.spotter.possible_wake(enhance_speech_pcm16(raw, self.sample_rate))
                if matched:
                    self.candidates += 1
                else:
                    self.rejections += 1
                return matched
            except Exception:
                self.failed = True
                self.spotter = None
        self.engine = "Whisper compatibility fallback"
        self.warning = "Keyword filter unavailable. Whisper fallback active; higher idle CPU usage is possible."
        return bool(raw)


def stage_sealed_models(destination: Path = SEALED_MODELS) -> None:
    """Copy local wheel assets into the root-owned, SHA-256 sealed voice pack."""
    from pocketsphinx import get_model_path
    source = Path(get_model_path()) / "en-us"
    acoustic = source / "en-us"
    dictionary = source / "cmudict-en-us.dict"
    if not acoustic.is_dir() or not dictionary.is_file():
        raise RuntimeError("PocketSphinx wheel acoustic assets not found")
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(acoustic, destination / "en-us", dirs_exist_ok=True)
    shutil.copy2(dictionary, destination / "cmudict-en-us.dict")
    # Actual native binding/asset check, not merely an import test.
    recognizer = KeywordSpotter("hey vision", True, "normal", sealed_models=destination)
    if recognizer.possible_wake(b"\0" * DEFAULT_RATE * 2):
        raise RuntimeError("Keyword spotter unexpectedly recognized silence")


if __name__ == "__main__":
    stage_sealed_models()
