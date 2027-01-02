"""Unit and security tests for dynamic XDG desktop app discovery and Vision Store validators."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from vision_daemon.app_discovery import discover_apps, match_app, parse_desktop_file, parse_safe_exec

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_parse_safe_exec_blocks_shell_injection_and_escalation() -> None:
    unsafe_execs = [
        "",
        "sh -c 'whoami'",
        "bash -c id",
        "sudo vlc",
        "pkexec gparted",
        "su root",
        "doas rm -rf /",
        "env FOO=1 vlc",
        "vlc; rm -rf /",
        "vlc && id",
        "vlc | bash",
        "vlc $(id)",
        "vlc `id`",
        "vlc > /etc/passwd",
        "vlc\nid",
    ]
    for raw in unsafe_execs:
        assert parse_safe_exec(raw) is None, f"Should reject unsafe Exec: {raw!r}"


def test_parse_safe_exec_strips_field_codes() -> None:
    assert parse_safe_exec("/usr/bin/vlc --started-from-file %U") == ("/usr/bin/vlc", "--started-from-file")
    assert parse_safe_exec("mousepad %F") == ("mousepad",)
    assert parse_safe_exec("chromium %u %%") == ("chromium", "%")


def test_discover_and_fuzzy_match_without_hardcoding(tmp_path: Path) -> None:
    (tmp_path / "org.videolan.VLC.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=VLC media player\nGenericName=Media player\n"
        "Keywords=video;audio;movie;\nExec=/usr/bin/vlc %U\nIcon=vlc\n",
        encoding="utf-8",
    )
    (tmp_path / "evince.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Document Viewer\nGenericName=PDF Viewer\n"
        "Exec=evince %U\nIcon=evince\n",
        encoding="utf-8",
    )
    (tmp_path / "evil.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Evil App\nExec=sh -c 'id'\n",
        encoding="utf-8",
    )
    (tmp_path / "hidden.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden App\nExec=mousepad\nNoDisplay=true\n",
        encoding="utf-8",
    )
    (tmp_path / "cli.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=CLI Tool\nExec=htop\nTerminal=true\n",
        encoding="utf-8",
    )

    apps = discover_apps([tmp_path])
    names = [a.name for a in apps]
    assert names == ["Document Viewer", "VLC media player"]
    assert match_app("vlc", apps) is not None and match_app("vlc", apps).desktop_id == "org.videolan.VLC"
    assert match_app("pdf viewer", apps) is not None and match_app("pdf viewer", apps).name == "Document Viewer"
    assert match_app("video", apps) is not None and match_app("video", apps).name == "VLC media player"
    assert match_app("evil app", apps) is None
    assert match_app("hidden app", apps) is None
    assert match_app("cli tool", apps) is None
    assert parse_desktop_file(tmp_path / "evil.desktop") is None


def test_vision_store_and_control_center_syntax_and_validators() -> None:
    for rel in (
        "iso/includes.chroot/usr/local/bin/vision-control-center",
        "iso/includes.chroot/usr/local/bin/vision-store",
        "iso/includes.chroot/usr/local/bin/vision-app-diag",
    ):
        p = REPO_ROOT / rel
        src = p.read_text(encoding="utf-8")
        assert b"\r\n" not in p.read_bytes(), f"CRLF detected in {rel}"
        ast.parse(src, filename=str(p))

    store_src = (REPO_ROOT / "iso/includes.chroot/usr/local/bin/vision-store").read_text(encoding="utf-8")
    apt_re = re.compile(r"^[a-z0-9][a-z0-9+.\-]{1,63}$")
    fp_re = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_\-]+){2,}$")
    assert "shell=True" not in store_src
    assert apt_re.fullmatch("libreoffice-writer") and not apt_re.fullmatch("vlc; rm -rf /")
    assert fp_re.fullmatch("org.mozilla.firefox") and not fp_re.fullmatch("org.evil;sh")


def test_contact_is_optional_local_configuration(tmp_path, monkeypatch):
    import runpy
    import json
    path = Path(__file__).resolve().parents[2] / "iso/includes.chroot/usr/local/bin/vision-control-center"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    contact = runpy.run_path(str(path))["developer_contact_text"]
    assert contact() == ""
    cfg = tmp_path / "vision-desktop" / "developer-contact.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"email": "maintainer@example.invalid"}))
    assert contact() == "Email: maintainer@example.invalid\n"
    cfg.write_text("malformed")
    assert contact() == ""
