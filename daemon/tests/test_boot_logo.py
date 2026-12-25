"""Validate Vision OS Plymouth boot splash assets and bootloader wiring."""
from __future__ import annotations

import struct
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
THEME_DIR = REPO_ROOT / "iso" / "includes.chroot" / "usr" / "share" / "plymouth" / "themes" / "vision"


def test_plymouth_vision_theme_files_and_lf() -> None:
    ply = THEME_DIR / "vision.plymouth"
    script = THEME_DIR / "vision.script"
    logo = THEME_DIR / "logo.png"
    conf = REPO_ROOT / "iso" / "includes.chroot" / "etc" / "plymouth" / "plymouthd.conf"

    for fp in (ply, script, conf):
        assert fp.is_file(), f"Missing {fp}"
        raw = fp.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fp}"

    ply_txt = ply.read_text(encoding="utf-8")
    assert "ModuleName=script" in ply_txt
    assert "ImageDir=/usr/share/plymouth/themes/vision" in ply_txt
    assert "ScriptFile=/usr/share/plymouth/themes/vision/vision.script" in ply_txt

    conf_txt = conf.read_text(encoding="utf-8")
    assert "Theme=vision" in conf_txt

    script_txt = script.read_text(encoding="utf-8")
    assert 'Image("logo.png")' in script_txt
    assert "Plymouth.SetBootProgressFunction" in script_txt
    assert "Plymouth.SetDisplayPasswordFunction" in script_txt
    assert "Plymouth.SetQuitFunction" in script_txt

    assert logo.is_file()
    data = logo.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    assert w >= 128 and h >= 128


def test_build_and_post_install_activate_plymouth_theme() -> None:
    build_sh = (REPO_ROOT / "iso" / "build-iso.sh").read_text(encoding="utf-8")
    post_sh = (
        REPO_ROOT / "iso" / "includes.chroot" / "usr" / "local" / "lib" / "vision" / "post-install.sh"
    ).read_text(encoding="utf-8")
    assert "plymouth-set-default-theme -R vision" in build_sh
    assert "plymouth-set-default-theme -R vision" in post_sh
    assert 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"' in post_sh
