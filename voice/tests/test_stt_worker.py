"""A real process boundary with synthetic recognizers: no model/audio/network."""
import os
import signal
import subprocess
import sys
from pathlib import Path
import time

import pytest

from vision_voice import stt_worker


def synthetic_worker(conn, _model_path):
    if os.name == "posix":
        os.setsid()
        # Model a native decoder that cannot honor a graceful interruption.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    conn.send(("ready", "synthetic"))
    try:
        while True:
            wav, hotwords = conn.recv()
            if hotwords == "stall":
                Path(wav).with_suffix(".started").touch()
                time.sleep(60)
            elif hotwords == "descendant":
                marker = str(Path(wav).with_suffix(".descendant"))
                # The leader terminates on TERM, but this fake CLI refuses
                # TERM and would leak if only the leader were terminated.
                signal.signal(signal.SIGTERM, signal.SIG_DFL)
                subprocess.Popen([sys.executable, "-c",
                                  "import os,signal,time,pathlib,sys; signal.signal(signal.SIGTERM,signal.SIG_IGN); pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)",
                                  marker])
                time.sleep(60)
            elif hotwords == "error":
                conn.send(("error", "SyntheticFailure"))
            elif hotwords == "exit":
                return
            else:
                conn.send(("result", f"fresh-{os.getpid()}"))
    finally:
        conn.close()


def test_warm_worker_is_reused_and_cancelled_turn_reaped(tmp_path, monkeypatch):
    monkeypatch.setattr(stt_worker, "_run_worker", synthetic_worker)
    recognizer = stt_worker.InterruptibleSTT("unused")
    clip = tmp_path / "test.wav"
    clip.touch()
    try:
        recognizer.prewarm()
        pid = recognizer._process.pid
        first = recognizer.transcribe(clip)
        assert first == recognizer.transcribe(clip) == f"fresh-{pid}"
        marker = clip.with_suffix(".started")
        started = time.monotonic()
        assert recognizer.transcribe(clip, hotwords="stall", cancelled=marker.exists) == ""
        assert marker.exists()
        assert time.monotonic() - started < 2.5
        assert recognizer._process is None and recognizer._connection is None
        assert recognizer.transcribe(clip).startswith("fresh-")
        assert recognizer._process.pid != pid
    finally:
        recognizer.close()
    assert recognizer._process is None


@pytest.mark.parametrize("failure", ["error", "exit"])
def test_failed_worker_is_reaped_and_can_restart(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(stt_worker, "_run_worker", synthetic_worker)
    recognizer = stt_worker.InterruptibleSTT("unused")
    clip = tmp_path / "test.wav"
    clip.touch()
    try:
        with pytest.raises((RuntimeError, EOFError)):
            recognizer.transcribe(clip, hotwords=failure)
        assert recognizer._process is None and recognizer._connection is None
        assert recognizer.transcribe(clip).startswith("fresh-")
    finally:
        recognizer.close()


def test_already_cancelled_turn_never_spawns_worker(tmp_path):
    recognizer = stt_worker.InterruptibleSTT("unused")
    assert recognizer.transcribe(tmp_path / "test.wav", cancelled=lambda: True) == ""
    assert recognizer._process is None


@pytest.mark.skipif(sys.platform != "linux", reason="Linux private process-group regression")
def test_cancel_terminates_cli_descendant_even_when_leader_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(stt_worker, "_run_worker", synthetic_worker)
    recognizer = stt_worker.InterruptibleSTT("unused")
    clip = tmp_path / "test.wav"
    clip.touch()
    marker = clip.with_suffix(".descendant")
    try:
        def started():
            return marker.exists() and bool(marker.read_text())
        assert recognizer.transcribe(clip, hotwords="descendant", cancelled=started) == ""
        pid = int(marker.read_text())
        # An orphan can briefly remain as a zombie until system init reaps it,
        # but no recognizer/CLI execution should survive cancellation.
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            try:
                status = Path(f"/proc/{pid}/stat").read_text()
            except FileNotFoundError:
                break
            if status.split(") ", 1)[1].split()[0] == "Z":
                break
            time.sleep(0.02)
        else:
            pytest.fail("Synthetic CLI descendant is still running")
    finally:
        recognizer.close()


def test_ready_does_not_claim_model_before_handshake(tmp_path, monkeypatch):
    monkeypatch.setattr(stt_worker, "_run_worker", synthetic_worker)
    recognizer = stt_worker.InterruptibleSTT("unused")
    monkeypatch.setattr(recognizer, "available", lambda: True)
    try:
        assert recognizer.ready() is False
        deadline = time.monotonic() + 5
        while not recognizer.ready():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert recognizer.backend_id == "synthetic"
    finally:
        recognizer.close()


def failing_startup(conn, _model_path):
    conn.send(("error", "SyntheticModelFailure"))
    conn.close()


def test_startup_failure_never_reports_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(stt_worker, "_run_worker", failing_startup)
    recognizer = stt_worker.InterruptibleSTT("unused")
    monkeypatch.setattr(recognizer, "available", lambda: True)
    deadline = time.monotonic() + 5
    with pytest.raises(RuntimeError, match="model unavailable"):
        while True:
            assert not recognizer.ready()
            assert time.monotonic() < deadline
            time.sleep(0.02)
    assert recognizer._process is None
