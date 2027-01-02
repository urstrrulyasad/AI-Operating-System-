"""One reusable, isolated local recognizer with cancellable parent-side waits.

Native decoder calls cannot be interrupted reliably from Python threads. Keep
the warm model in a child process, never start a second decoder until the old
one is reaped, and discard the entire response when a turn is superseded.
"""
from __future__ import annotations

import importlib.util
import multiprocessing
from multiprocessing.connection import wait
import os
import signal
import time
from pathlib import Path
from typing import Callable

from .stt import DEFAULT_FASTER_WHISPER_DIR, WhisperSTT, discover_stt_backend


def _run_worker(connection, model_path):
    try:
        # A private session also contains any fallback whisper-cli subprocess.
        if os.name == "posix":
            os.setsid()

            def terminate(*_args):
                # subprocess.run() unwinds and reaps the CLI fallback on
                # SystemExit. A native decoder that cannot unwind is killed
                # by the parent after the short graceful deadline.
                raise SystemExit(0)

            signal.signal(signal.SIGTERM, terminate)
        backend = discover_stt_backend(model_path)
        if not backend.available():
            connection.send(("error", "Recognition model unavailable"))
            return
        connection.send(("ready", backend.backend_id))
        while True:
            wav, hotwords = connection.recv()
            try:
                result = backend.transcribe(Path(wav), hotwords=hotwords)
                if not isinstance(result, str) or len(result) > 4096:
                    connection.send(("error", "Invalid recognition result"))
                else:
                    connection.send(("result", result))
            except Exception as exc:
                connection.send(("error", type(exc).__name__))
    except (EOFError, OSError, BrokenPipeError):
        pass
    finally:
        connection.close()


class InterruptibleSTT:
    backend_id = "local-whisper"

    def __init__(self, model_path: str | Path):
        self.model_path = str(model_path)
        self._process = None
        self._connection = None
        self._ctx = multiprocessing.get_context("spawn")
        self._ready = False
        self._startup_deadline = 0.0

    def available(self) -> bool:
        # Do not load native models in the control process. The worker performs
        # the actual discovery/load with its existing fail-safe fallback.
        local = DEFAULT_FASTER_WHISPER_DIR
        fast = importlib.util.find_spec("faster_whisper") is not None and (
            not local.is_dir() or (local / "model.bin").is_file()
            or any(local.glob("models--*/snapshots/*/model.bin"))
        )
        return fast or WhisperSTT(self.model_path).available()

    def _running(self) -> bool:
        return self._process is not None and not wait([self._process.sentinel], timeout=0)

    def prewarm(self) -> None:
        """Start model loading without holding the voice control loop."""
        if self._running():
            return
        self.close()
        parent, child = self._ctx.Pipe()
        self._connection = parent
        worker = self._ctx.Process(target=_run_worker, args=(child, self.model_path), daemon=True)
        try:
            worker.start()
            self._process = worker
            self._startup_deadline = time.monotonic() + 30.0
        except BaseException:
            self.close()
            raise
        finally:
            child.close()

    def close(self) -> None:
        connection, proc = self._connection, self._process
        self._connection = None
        self._ready = False
        if connection is not None:
            connection.close()
        if proc is None:
            return
        # Do not reap the leader before signaling its entire owned group.
        # A child may ignore TERM even when the recognizer itself exits.
        group = None
        if os.name == "posix":
            try:
                if os.getpgid(proc.pid) == proc.pid:
                    group = proc.pid
            except ProcessLookupError:
                pass
        try:
            if group is not None:
                os.killpg(group, signal.SIGTERM)
                wait([proc.sentinel], timeout=0.15)
                os.killpg(group, signal.SIGKILL)
            elif self._running():
                proc.terminate()
                if not wait([proc.sentinel], timeout=0.15):
                    proc.kill()
        except ProcessLookupError:
            pass
        proc.join(timeout=2)
        if proc.is_alive():
            # Retain the process reference and refuse to start another worker.
            raise RuntimeError("Local recognition worker did not exit.")
        proc.close()
        self._process = None

    def _receive(self, cancelled: Callable[[], bool], deadline: float):
        while not cancelled():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Local speech recognition timed out.")
            if self._connection.poll(min(0.05, remaining)):
                message = self._connection.recv()
                return None if cancelled() else message
            if not self._running():
                raise RuntimeError("Local speech recognition worker exited.")
        return None

    def ready(self) -> bool:
        if not self.available():
            return False
        if self._process is None:
            self.prewarm()
        if self._ready and self._running():
            return True
        if time.monotonic() >= self._startup_deadline:
            self.close()
            raise RuntimeError("Local recognition model startup timed out.")
        if not self._running() or self._connection.poll(0):
            try:
                message = self._connection.recv() if self._connection.poll(0) else None
                if message is None or message[0] != "ready":
                    raise RuntimeError("Local recognition model unavailable.")
                self.backend_id = message[1]
                self._ready = True
                return self._running()
            except (EOFError, OSError, RuntimeError):
                self.close()
                raise RuntimeError("Local recognition model unavailable.") from None
        return False

    def transcribe(self, wav_path: Path, *, hotwords: str | None = None,
                   cancelled: Callable[[], bool] | None = None) -> str:
        cancelled = cancelled or (lambda: False)
        if cancelled():
            return ""
        deadline = time.monotonic() + 30.0
        try:
            self.prewarm()
            if not self._ready:
                ready = self._receive(cancelled, deadline)
                if ready is None:
                    self.close()
                    return ""
                if ready[0] != "ready":
                    raise RuntimeError("Local recognition model unavailable.")
                self.backend_id = ready[1]
                self._ready = True
            if cancelled():
                self.close()
                return ""
            self._connection.send((str(wav_path), hotwords))
            result = self._receive(cancelled, deadline)
            if result is None:
                self.close()
                return ""
            if result[0] != "result" or not isinstance(result[1], str):
                raise RuntimeError("Local speech recognition failed.")
            return result[1]
        except BaseException:
            self.close()
            raise
