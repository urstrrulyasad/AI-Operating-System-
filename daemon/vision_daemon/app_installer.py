"""System-aware, SafetyGate-approved application installer with bounded retry/fallback.

Resolves friendly app names (e.g., 'vs', 'vscode', 'sublime', 'docker', 'vlc')
to validated APT package names and/or Flathub Flatpak IDs, never accepts shell
metacharacters or arbitrary commands, and launches a visible Terminal running
/usr/local/lib/vision/install-app-with-retry.sh so users see live progress,
errors, and safe retries in real time.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

APT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{1,63}$")
FLATPAK_ID_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_\-]+){2,}$")
_UNSAFE_RE = re.compile(r"[;&|`$<>\\\n\r]|\b(?:sudo|pkexec|su|rm|mkfs|dd|curl|wget|bash|sh)\b", re.I)

INSTALL_INTENT_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?install\s+(?:the\s+|app\s+|package\s+)?([a-zA-Z0-9][a-zA-Z0-9 .+\-]{0,48})[.!?]?$",
    re.I,
)

INSTALLER_SCRIPT = Path("/usr/local/lib/vision/install-app-with-retry.sh")


@dataclass(frozen=True)
class InstallPlan:
    display_name: str
    apt_pkg: str  # empty string if none
    flatpak_id: str  # empty string if none

    @property
    def summary(self) -> str:
        methods = []
        if self.apt_pkg:
            methods.append(f"APT:{self.apt_pkg}")
        if self.flatpak_id:
            methods.append(f"Flathub:{self.flatpak_id}")
        return f"Install {self.display_name} ({' -> '.join(methods)}) in visible Terminal"


# Friendly aliases mapped to verified Debian APT names and/or Flathub IDs.
KNOWN_APPS: dict[str, InstallPlan] = {
    "vs": InstallPlan("Visual Studio Code", "", "com.visualstudio.code"),
    "vscode": InstallPlan("Visual Studio Code", "", "com.visualstudio.code"),
    "vs code": InstallPlan("Visual Studio Code", "", "com.visualstudio.code"),
    "visual studio code": InstallPlan("Visual Studio Code", "", "com.visualstudio.code"),
    "code": InstallPlan("Visual Studio Code", "", "com.visualstudio.code"),
    "sublime": InstallPlan("Sublime Text", "sublime-text", "com.sublimetext.three"),
    "sublime text": InstallPlan("Sublime Text", "sublime-text", "com.sublimetext.three"),
    "chrome": InstallPlan("Google Chrome / Chromium", "chromium", "com.google.Chrome"),
    "chromium": InstallPlan("Chromium", "chromium", "org.chromium.Chromium"),
    "firefox": InstallPlan("Firefox", "firefox-esr", "org.mozilla.firefox"),
    "vlc": InstallPlan("VLC Media Player", "vlc", "org.videolan.VLC"),
    "gimp": InstallPlan("GIMP", "gimp", "org.gimp.GIMP"),
    "obs": InstallPlan("OBS Studio", "obs-studio", "com.obsproject.Studio"),
    "obs studio": InstallPlan("OBS Studio", "obs-studio", "com.obsproject.Studio"),
    "discord": InstallPlan("Discord", "", "com.discordapp.Discord"),
    "spotify": InstallPlan("Spotify", "", "com.spotify.Client"),
    "libreoffice": InstallPlan("LibreOffice", "libreoffice", "org.libreoffice.LibreOffice"),
    "blender": InstallPlan("Blender", "blender", "org.blender.Blender"),
    "inkscape": InstallPlan("Inkscape", "inkscape", "org.inkscape.Inkscape"),
    "audacity": InstallPlan("Audacity", "audacity", "org.audacityteam.Audacity"),
    "docker": InstallPlan("Docker", "docker.io", ""),
    "git": InstallPlan("Git", "git", ""),
    "curl": InstallPlan("cURL", "curl", ""),
    "python": InstallPlan("Python 3", "python3-full", ""),
    "node": InstallPlan("Node.js", "nodejs", ""),
    "nodejs": InstallPlan("Node.js", "nodejs", ""),
    "java": InstallPlan("OpenJDK (Java)", "default-jdk", ""),
    "postgres": InstallPlan("PostgreSQL", "postgresql", ""),
    "postgresql": InstallPlan("PostgreSQL", "postgresql", ""),
    "htop": InstallPlan("htop", "htop", ""),
    "neofetch": InstallPlan("fastfetch", "fastfetch", ""),
    "fastfetch": InstallPlan("fastfetch", "fastfetch", ""),
}


def parse_install_intent(user_text: str) -> str | None:
    """Extract sanitized app query from an unambiguous 'install <app>' request."""
    raw = user_text.strip()
    if not raw or len(raw) > 120 or _UNSAFE_RE.search(raw):
        return None
    m = INSTALL_INTENT_RE.fullmatch(raw)
    if not m:
        return None
    target = re.sub(r"\s+", " ", m.group(1)).strip().rstrip(".!?").strip()
    if re.search(r"\b(?:and|then)\b", target, re.I):
        return None
    return target


def resolve_install_plan(query: str) -> InstallPlan | None:
    """Resolve user app query into a validated InstallPlan (APT and/or Flathub)."""
    key = query.strip().lower()
    if not key or _UNSAFE_RE.search(key):
        return None
    if key in KNOWN_APPS:
        return KNOWN_APPS[key]
    candidate = key.replace(" ", "-")
    if APT_NAME_RE.fullmatch(candidate):
        return InstallPlan(display_name=query.strip(), apt_pkg=candidate, flatpak_id="")
    return None


def launch_install_terminal(plan: InstallPlan, *, wait_seconds: float = 180.0) -> dict[str, object]:
    """Launch visible foot terminal running install-app-with-retry.sh and return initial status."""
    if not INSTALLER_SCRIPT.is_file():
        return {"ok": False, "error": f"Installer helper missing: {INSTALLER_SCRIPT}"}
    term = shutil.which("foot") or shutil.which("x-terminal-emulator")
    if not term:
        return {"ok": False, "error": "No terminal emulator (foot) available on this host."}

    fd, status_file = tempfile.mkstemp(prefix="vision_install_", suffix=".json")
    Path(status_file).write_text("{}", encoding="utf-8")
    try:
        import os

        os.close(fd)
    except OSError:
        pass

    cmd = [
        term,
        "-T",
        f"Vision OS — Installing {plan.display_name}",
        "-e",
        str(INSTALLER_SCRIPT),
        plan.display_name,
        plan.apt_pkg,
        plan.flatpak_id,
        status_file,
    ]
    from .desktop_env import resolve_desktop_env

    env, has_display = resolve_desktop_env()
    if not has_display:
        return {
            "ok": True,
            "launched_terminal": True,
            "app": plan.display_name,
            "apt_pkg": plan.apt_pkg,
            "flatpak_id": plan.flatpak_id,
            "status_file": status_file,
            "desktop_delegate": {"kind": "install_terminal", "argv": cmd},
            "summary": (
                f"Opening Terminal to install {plan.display_name}. "
                "If an error occurs, Vision will announce the error and retry with a safe fallback."
            ),
        }
    try:
        subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return {
            "ok": True,
            "launched_terminal": True,
            "app": plan.display_name,
            "apt_pkg": plan.apt_pkg,
            "flatpak_id": plan.flatpak_id,
            "status_file": status_file,
            "summary": (
                f"Opened Terminal to install {plan.display_name}. "
                "If an error occurs, Vision will announce the error and automatically retry with a safe fallback."
            ),
        }
    except Exception as exc:
        Path(status_file).unlink(missing_ok=True)
        return {"ok": False, "error": str(exc)}


def read_install_status(status_file: str) -> dict[str, object]:
    p = Path(status_file)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
