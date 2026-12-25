"""Offline whisper.cpp STT adapter (supports whisper-server HTTP or whisper-cli)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import httpx


class WhisperSTT:
    def __init__(
        self,
        model_path: str | Path,
        *,
        server_url: str | None = None,
        cli_binary: str | None = None,
    ) -> None:
        self.model_path = Path(model_path)
        self.server_url = server_url.rstrip("/") if server_url else None
        self.cli_binary = cli_binary or shutil.which("whisper-cli") or shutil.which("whisper-cpp")

    def available(self) -> bool:
        if self.server_url:
            return True
        return self.cli_binary is not None and self.model_path.is_file()

    def transcribe(self, wav_path: Path) -> str:
        if not wav_path.is_file():
            return ""
        if self.server_url:
            with wav_path.open("rb") as fh:
                with httpx.Client(timeout=30.0, trust_env=False) as client:
                    resp = client.post(
                        f"{self.server_url}/inference",
                        files={"file": (wav_path.name, fh, "audio/wav")},
                        data={"temperature": "0.0", "response_format": "json"},
                    )
                    resp.raise_for_status()
                    data = resp.json()
            return str(data.get("text", "")).strip()

        if not self.cli_binary or not self.model_path.is_file():
            return ""

        proc = subprocess.run(
            [
                self.cli_binary,
                "-m",
                str(self.model_path),
                "-f",
                str(wav_path),
                "--no-timestamps",
                "-nt",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Whisper speech recognition failed (exit {proc.returncode}). Run Test Mic & STT.")
        return " ".join(ln.strip() for ln in proc.stdout.splitlines() if ln.strip()).strip()
