"""Regression tests for natural app-launch routing & Wayland desktop_env delegation."""

from __future__ import annotations

from vision_daemon.desktop_env import resolve_desktop_env
from vision_daemon.fast_router import route_os_intent


def test_natural_terminal_and_app_phrasings() -> None:
    for phrase in (
        "open terminal",
        "open the terminal",
        "open a terminal",
        "open up the terminal",
        "open the terminal window",
        "can you please open the terminal for me",
        "hey vision, open the terminal please",
        "bring up terminal",
        "show me the terminal",
        "start up foot",
        "open term",
    ):
        env = route_os_intent(phrase)
        assert env is not None, f"Failed to route: {phrase!r}"
        assert env["name"] == "app_launch"
        assert env["arguments"] == {"app": "terminal"}

    assert route_os_intent("open sublime text")["arguments"] == {"app": "editor"}
    assert route_os_intent("open the browser please")["arguments"] == {"app": "browser"}
    # Safety check: injection still refused from fast-path routing
    assert route_os_intent("open terminal && whoami") is None
    assert route_os_intent("open terminal; rm -rf /") is None


def test_resolve_desktop_env_returns_tuple() -> None:
    env, has_display = resolve_desktop_env()
    assert isinstance(env, dict)
    assert isinstance(has_display, bool)


def test_service_mode_delegates_terminal_launch_end_to_end(tmp_path, monkeypatch) -> None:
    """Verify real POST /api/ask ('open the terminal') delegates foot to user session under VISION_SERVICE_MODE=1."""
    from fastapi.testclient import TestClient
    from vision_daemon.config import load_config
    from vision_daemon.integrity import IntegrityReport
    from vision_daemon.main import create_app

    monkeypatch.setenv("VISION_SERVICE_MODE", "1")
    monkeypatch.setattr("vision_daemon.tools.apps.shutil.which", lambda name: f"/usr/bin/{name}" if name == "foot" else None)

    from dataclasses import replace

    cfg = replace(load_config(), data_dir=tmp_path)
    integ = IntegrityReport(
        verified=True,
        enforced=False,
        manifest_path="/usr/share/vision/manifest.sha256",
        manifest_hash="abc",
        checked_count=12,
    )
    calls = []
    async def executor(operation, arguments):
        calls.append((operation, arguments))
        return {"ok": True, "launched": "terminal"}
    app = create_app(config=cfg, integrity_report=integ, desktop_executor=executor)
    with TestClient(app) as client:
        resp = client.post("/api/ask", json={"text": "Hey Vision, open the terminal.", "source": "voice"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "Opened terminal" in body["reply"]
    assert "desktop_delegate" not in body
    assert calls == [("app_launch", {"app": "terminal"})]
    assert body["task_status"] == "completed"
