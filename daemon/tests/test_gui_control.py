from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from unittest.mock import patch

from vision_daemon import gui_control
from vision_daemon.gui_control import (
    UIElement,
    click_element,
    click_xy,
    is_blocked_window,
    match_element,
    normalize_hotkey,
    parse_tesseract_tsv,
    press_hotkey,
    type_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_blocked_windows_prevent_self_approval_and_password_abuse() -> None:
    assert is_blocked_window("swaylock")
    assert is_blocked_window("Authentication Required", "polkit")
    assert is_blocked_window("Choose password for new keyring", "gnome-keyring")
    assert is_blocked_window("Vision Approval — Confirm Action")
    assert is_blocked_window("pkexec prompt")
    assert not is_blocked_window("MyProject — IntelliJ IDEA", "jetbrains-idea")
    assert not is_blocked_window("Document.md — Sublime Text", "sublime_text")


def test_normalize_hotkey_allows_safe_and_blocks_dangerous() -> None:
    assert normalize_hotkey("Ctrl+Shift+P") == (["ctrl", "shift", "p"], "")
    assert normalize_hotkey("Control+S") == (["ctrl", "s"], "")
    assert normalize_hotkey("Enter") == (["enter"], "")
    assert normalize_hotkey("Ctrl+Alt+Delete")[0] is None
    assert normalize_hotkey("Ctrl+Alt+Backspace")[0] is None
    assert normalize_hotkey("Ctrl+Alt+F3")[0] is None
    assert normalize_hotkey("Super+L")[0] is None
    assert normalize_hotkey("Ctrl+FakeKey")[0] is None
    assert normalize_hotkey("Ctrl+Shift")[0] is None


def test_parse_tesseract_tsv_and_match_element() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t100\t200\t80\t24\t96.5\tAccept\n"
        "5\t1\t1\t1\t1\t2\t20\t20\t10\t10\t12.0\tnoise\n"
        "5\t1\t1\t1\t1\t3\t300\t400\t120\t30\t88.0\tCopilot\n"
    )
    els = parse_tesseract_tsv(tsv)
    assert len(els) == 2
    assert els[0].name == "Accept" and els[0].center == (140, 212)
    assert match_element(els, "accept") == els[0]
    assert match_element(els, "pil") == els[1]

    pw = UIElement(99, "password text", "Password", 10, 10, 100, 30, "atspi", focused=True, is_password=True)
    assert match_element([pw], "password") is None


def test_type_click_and_hotkey_enforce_guards() -> None:
    # Refuses typing into password field even on a normal window
    with patch.object(gui_control, "_inspect_atspi", return_value=("idea", "Login", [], True)):
        res = type_text("secret123")
        assert res["ok"] is False and "password" in res["error"].lower()

    # Refuses clicking/typing on protected approval modal
    with patch.object(gui_control, "_inspect_atspi", return_value=("vision", "Vision Approval", [], False)):
        assert click_xy(100, 100)["ok"] is False
        assert type_text("hello")["ok"] is False
        assert press_hotkey("enter")["ok"] is False

    # Rejects invalid coords/buttons/text length
    assert click_xy(-5, 10)["ok"] is False
    assert click_xy(10, 10, button="bogus")["ok"] is False
    assert type_text("x" * 3000)["ok"] is False

    # Strips trailing newline when submit=True to prevent double-Enter
    sent: list[list[str]] = []
    with (
        patch.object(gui_control, "_inspect_atspi", return_value=("idea", "Copilot", [], False)),
        patch.object(gui_control.shutil, "which", side_effect=lambda name: "/usr/bin/wtype" if name == "wtype" else None),
        patch.object(gui_control.subprocess, "run", side_effect=lambda cmd, **kw: (sent.append(list(cmd)), subprocess.CompletedProcess(cmd, 0, "", ""))[1]),
    ):
        res_t = type_text("hello world\n", submit=True)
        assert res_t["ok"] is True
        assert sent == [
            ["/usr/bin/wtype", "--", "hello world"],
            ["/usr/bin/wtype", "-k", "Return"],
        ]
        sent.clear()
        res_hk = press_hotkey("Alt+F4")
        assert res_hk["ok"] is True
        assert sent == [["/usr/bin/wtype", "-M", "alt", "-k", "F4", "-m", "alt"]]


def test_click_element_uses_wtype_and_ydotool_safely() -> None:
    fake_snap = {
        "ok": True,
        "source": "atspi",
        "app": "jetbrains-idea",
        "window": "shop-api — IntelliJ IDEA",
        "blocked_window": False,
        "password_focused": False,
        "elements": [{"id": 1, "role": "push button", "name": "Accept", "x": 800, "y": 500, "width": 80, "height": 30, "source": "atspi"}],
    }
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with (
        patch.object(gui_control, "inspect_screen", return_value=fake_snap),
        patch.object(gui_control, "_inspect_atspi", return_value=("jetbrains-idea", "shop-api", [], False)),
        patch.object(gui_control.shutil, "which", return_value="/usr/bin/ydotool"),
        patch.object(gui_control.subprocess, "run", side_effect=fake_run),
    ):
        res = click_element("Accept")
        assert res["ok"] is True
        assert res["x"] == 840 and res["y"] == 515
        assert res["matched"] == "Accept"
        assert calls[0][:3] == ["/usr/bin/ydotool", "mousemove", "--absolute"]
        assert calls[1] == ["/usr/bin/ydotool", "click", "0xC0"]


def test_iso_packages_uinput_rule_and_helper_syntax() -> None:
    pkgs = (REPO_ROOT / "iso" / "package-lists" / "vision.list.chroot").read_text(encoding="utf-8").splitlines()
    for pkg in ("wtype", "wlrctl", "xdotool", "python3-evdev", "tesseract-ocr", "tesseract-ocr-eng", "gir1.2-atspi-2.0", "libatk-wrapper-java-jni", "grim", "at-spi2-core"):
        assert pkg in pkgs, f"Missing GUI control package: {pkg}"

    rule = REPO_ROOT / "iso" / "includes.chroot" / "etc" / "udev" / "rules.d" / "91-vision-uinput.rules"
    assert rule.is_file() and b"\r\n" not in rule.read_bytes()
    assert 'GROUP="input"' in rule.read_text(encoding="utf-8")

    helper = REPO_ROOT / "iso" / "includes.chroot" / "usr" / "local" / "bin" / "vision-gui-helper"
    assert helper.is_file() and b"\r\n" not in helper.read_bytes()
    ast.parse(helper.read_text(encoding="utf-8"))

    yd_unit = REPO_ROOT / "iso" / "includes.chroot" / "etc" / "systemd" / "user" / "ydotoold.service"
    assert yd_unit.is_file() and b"\r\n" not in yd_unit.read_bytes()
    assert "--socket-perm=0600" in yd_unit.read_text(encoding="utf-8")
