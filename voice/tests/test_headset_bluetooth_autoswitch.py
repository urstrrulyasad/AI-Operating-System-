"""Tests for wired headset & Bluetooth earbuds auto-switch mic/speaker routing."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from vision_voice.audio_io import (
    AudioDevice,
    classify_audio_device,
    select_best_microphone,
    select_best_speaker,
)
from vision_voice.prefs import DEFAULT_PREFS, load_voice_prefs, save_voice_prefs

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_classify_audio_device_types() -> None:
    assert classify_audio_device(AudioDevice("bluez_input.AA_BB_CC.0", "OnePlus Buds 3", "source")) == "bluetooth"
    assert classify_audio_device(AudioDevice("alsa_input.pci-0000.analog-stereo", "Analog Headset Mic", "source")) == "headset"
    assert classify_audio_device(AudioDevice("alsa_input.usb-Logitech.mono-fallback", "Logitech USB Mic", "source")) == "usb"
    assert classify_audio_device(AudioDevice("alsa_input.pci-sof-hda-dsp", "Built-in Digital Mic Array", "source")) == "internal"


def test_auto_switch_priority_bluetooth_over_headset_over_builtin() -> None:
    builtin = AudioDevice("alsa_input.builtin", "Built-in Digital Mic", "source", is_default=True)
    wired = AudioDevice("alsa_input.headset", "Wired Headset Mic", "source")
    buds = AudioDevice("bluez_input.11_22_33.0", "AirBuds Pro Hands-Free", "source")
    monitor = AudioDevice("bluez_output.11_22_33.0.monitor", "Monitor of AirBuds Pro", "source", is_monitor=True)

    # Only built-in present
    with patch("vision_voice.audio_io.list_audio_devices", return_value=[builtin]), patch("vision_voice.audio_io.shutil.which", return_value=None):
        assert select_best_microphone(prefer_headset=True) == builtin.name

    # Wired headset plugged in -> auto-switches away from built-in default
    with patch("vision_voice.audio_io.list_audio_devices", return_value=[builtin, wired]), patch("vision_voice.audio_io.shutil.which", return_value=None):
        assert select_best_microphone(prefer_headset=True) == wired.name

    # Bluetooth earbuds connected -> auto-switches over both wired & built-in, ignoring monitor source!
    with patch("vision_voice.audio_io.list_audio_devices", return_value=[builtin, wired, buds, monitor]), patch("vision_voice.audio_io.shutil.which", return_value=None):
        assert select_best_microphone(prefer_headset=True) == buds.name

    # Disconnecting previously selected earbuds falls back cleanly to wired headset when fallback_on_missing=True
    with patch("vision_voice.audio_io.list_audio_devices", return_value=[builtin, wired]), patch("vision_voice.audio_io.shutil.which", return_value=None):
        assert select_best_microphone(buds.name, prefer_headset=True, fallback_on_missing=True) == wired.name
        # Strict pinning still returns None when fallback_on_missing=False
        assert select_best_microphone(buds.name, prefer_headset=False, fallback_on_missing=False) is None


def test_speaker_auto_switch_and_prefs_default(tmp_path: Path) -> None:
    builtin_spk = AudioDevice("alsa_output.builtin", "Built-in Speaker", "sink", is_default=True)
    buds_spk = AudioDevice("bluez_output.11_22_33.0", "AirBuds Pro", "sink")
    with patch("vision_voice.audio_io.list_audio_devices", return_value=[builtin_spk, buds_spk]):
        assert select_best_speaker(prefer_headset=True) == buds_spk.name
        assert select_best_speaker(prefer_headset=False) == builtin_spk.name

    assert DEFAULT_PREFS["auto_switch_mic"] is True
    p = tmp_path / "vision-voice.json"
    save_voice_prefs({"auto_switch_mic": False}, p)
    assert load_voice_prefs(p)["auto_switch_mic"] is False


def test_bluetooth_pipewire_package_and_wireplumber_config_present() -> None:
    pkgs = (REPO_ROOT / "iso" / "package-lists" / "vision.list.chroot").read_text(encoding="utf-8").splitlines()
    assert "libspa-0.2-bluetooth" in pkgs
    assert "bluez" in pkgs
    assert "wireplumber" in pkgs

    wp_conf = (
        REPO_ROOT
        / "iso"
        / "includes.chroot"
        / "etc"
        / "wireplumber"
        / "wireplumber.conf.d"
        / "51-vision-bluetooth-autoswitch.conf"
    )
    assert wp_conf.is_file()
    assert b"\r\n" not in wp_conf.read_bytes()
    txt = wp_conf.read_text(encoding="utf-8")
    assert "bluetooth.autoswitch-to-headset-profile = true" in txt
    assert "hfp_hf" in txt and "msbc" in txt
