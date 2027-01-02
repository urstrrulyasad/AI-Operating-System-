"""Offline unit and packaging checks for Vision's native Wi-Fi application."""
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "iso/includes.chroot/usr/local/bin/vision-network"
loader = importlib.machinery.SourceFileLoader("vision_network", str(APP))
spec = importlib.util.spec_from_loader(loader.name, loader)
wifi = importlib.util.module_from_spec(spec)
loader.exec_module(wifi)


class FakeBytes:
    def __init__(self, value):
        self.value = value

    def get_data(self):
        return self.value


class AP:
    def __init__(self, name=b"Vision", path="/ap/1", flags=1, wpa=0, rsn=0x100, strength=70):
        self.ssid = FakeBytes(name) if name is not None else None
        self.path = path
        self.flags, self.wpa, self.rsn, self.strength = flags, wpa, rsn, strength

    def get_ssid(self): return self.ssid
    def get_path(self): return self.path
    def get_flags(self): return self.flags
    def get_wpa_flags(self): return self.wpa
    def get_rsn_flags(self): return self.rsn
    def get_strength(self): return self.strength
    def get_bssid(self): return "00:11:22:33:44:55"
    def connection_valid(self, profile): return profile == "compatible"


class Device:
    def __init__(self, aps, active=None, state=100, iface="wlan0"):
        self.aps, self.active, self.state, self.iface = aps, active, state, iface

    def get_access_points(self): return self.aps
    def get_active_access_point(self): return self.active
    def get_state(self): return self.state
    def get_iface(self): return self.iface
    def get_available_connections(self): return ["unrelated", "compatible"]


class Setting:
    def __init__(self):
        self.properties = {}
        self.permission = None

    @classmethod
    def new(cls): return cls()
    def set_property(self, key, value): self.properties[key] = value
    def add_permission(self, *args): self.permission = args


class Connection:
    def __init__(self): self.settings = []
    @classmethod
    def new(cls): return cls()
    def add_setting(self, setting): self.settings.append(setting)


FAKE_NM = SimpleNamespace(SimpleConnection=Connection, SettingConnection=Setting,
                          SettingWireless=Setting, SettingWirelessSecurity=Setting,
                          SettingIP4Config=Setting, SettingIP6Config=Setting)


class WifiTests(unittest.TestCase):
    def test_security_modes(self):
        for flags, wpa, rsn, expected in [
            (0, 0, 0, "Open"), (1, 0, 0, "Other security"),
            (1, 0, 0x100, "WPA/WPA2 Personal"),
            (1, 0, 0x400, "WPA3 Personal"),
            (1, 0, 0x500, "WPA/WPA2 Personal"),
            (1, 0, 0x200, "Enterprise"), (1, 0, 0x2000, "Enterprise"),
            (0, 0, 0x800, "Enhanced Open"), (0, 0, 0x1000, "Enhanced Open"),
            (0, 0, 0x80, "Other security"),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(wifi.security_kind(flags, wpa, rsn), expected)

    def test_ssid_non_ascii_control_and_hidden(self):
        self.assertIsNone(wifi.display_ssid(None))
        self.assertIsNone(wifi.display_ssid(FakeBytes(b"")))
        self.assertEqual(wifi.display_ssid(FakeBytes(b"cafe\n\xff")), "cafe��")
        self.assertEqual(wifi.display_ssid(FakeBytes("घर".encode())), "घर")

    def test_scan_does_not_merge_same_ssid_or_adapters(self):
        weak = AP(path="/ap/1", strength=20)
        strong = AP(path="/ap/2", strength=90, flags=0, rsn=0)
        hidden = AP(name=None, path="/ap/3")
        other = AP(path="/ap/4", strength=50)
        rows = wifi.access_points([Device([weak, strong, hidden], weak),
                                   Device([other], iface="wlan1")])
        self.assertEqual([r[5] for r in rows], ["/ap/1", "/ap/2", "/ap/4"])
        self.assertEqual([r[1] for r in rows], ["WPA/WPA2 Personal", "Open", "WPA/WPA2 Personal"])
        self.assertEqual(rows[2][3], "wlan1")
        self.assertTrue(rows[0][6])

    def test_associated_before_ip_is_not_connected(self):
        ap = AP()
        self.assertFalse(wifi.access_points([Device([ap], ap, state=70)])[0][6])

    def test_no_adapter(self):
        self.assertEqual(wifi.access_points([]), [])

    def test_saved_profile_checked_against_access_point(self):
        self.assertEqual(wifi.saved_profile(Device([]), AP()), "compatible")

    def test_wpa_password_validation(self):
        self.assertFalse(wifi.valid_password("WPA/WPA2 Personal", "short"))
        self.assertTrue(wifi.valid_password("WPA/WPA2 Personal", "abcdefgh"))
        self.assertTrue(wifi.valid_password("WPA/WPA2 Personal", "a" * 64))
        self.assertFalse(wifi.valid_password("WPA/WPA2 Personal", "z" * 64))
        self.assertFalse(wifi.valid_password("WPA/WPA2 Personal", "é" * 32))
        self.assertTrue(wifi.valid_password("WPA3 Personal", "short"))
        self.assertFalse(wifi.valid_password("Enterprise", "anything"))
        self.assertFalse(wifi.valid_password("Open", "anything"))

    def test_raw_ssid_and_security_in_profile(self):
        ap = AP(name=b"raw\xffssid")
        profile = wifi.new_profile(FAKE_NM, ap, "raw�ssid", "WPA/WPA2 Personal",
                                   "verification-only", "test-user")
        identity, wireless, security, ipv4, ipv6 = profile.settings
        self.assertEqual(identity.permission, ("user", "test-user", None))
        self.assertIs(wireless.properties["ssid"], ap.ssid)
        self.assertEqual(security.properties["key-mgmt"], "wpa-psk")
        self.assertEqual(security.properties["psk"], "verification-only")
        self.assertNotIn("psk", identity.properties)
        self.assertEqual(ipv4.properties["method"], "auto")
        self.assertEqual(ipv6.properties["method"], "auto")

    def test_open_and_owe_have_no_password(self):
        for kind, count in (("Open", 4), ("Enhanced Open", 5)):
            conn = wifi.new_profile(FAKE_NM, AP(), "test", kind, "", "test-user")
            self.assertEqual(len(conn.settings), count)
            self.assertTrue(all("psk" not in setting.properties for setting in conn.settings))

    def test_wpa3_only_uses_sae(self):
        conn = wifi.new_profile(FAKE_NM, AP(), "test", "WPA3 Personal", "abcdefgh", "test-user")
        self.assertEqual(conn.settings[2].properties["key-mgmt"], "sae")

    def test_unsupported_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            wifi.new_profile(FAKE_NM, AP(), "test", "Enterprise", "abcdefgh", "test-user")

    def test_iso_integration(self):
        packages = (ROOT / "iso/package-lists/vision.list.chroot").read_text().splitlines()
        for package in ("network-manager", "gir1.2-nm-1.0", "nm-connection-editor",
                        "wpasupplicant", "rfkill", "iw", "firmware-iwlwifi",
                        "firmware-realtek", "firmware-atheros", "firmware-brcm80211",
                        "firmware-mediatek", "firmware-libertas"):
            self.assertIn(package, packages)
        bar = (ROOT / "iso/includes.chroot/etc/skel/.config/waybar/config.jsonc").read_text()
        settings = APP.with_name("vision-control-center").read_text()
        launcher = ROOT / "iso/includes.chroot/usr/share/applications/vision-network.desktop"
        self.assertIn('"on-click": "/usr/local/bin/vision-network"', bar)
        self.assertIn('["/usr/local/bin/vision-network"]', settings)
        self.assertIn("Exec=/usr/local/bin/vision-network", launcher.read_text())
        self.assertIn("vision-network --check-dependencies", (ROOT / "iso/build-iso.sh").read_text())


if __name__ == "__main__":
    unittest.main()
