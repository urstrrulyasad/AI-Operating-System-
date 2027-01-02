"""Secure, dynamic XDG .desktop application discovery & launcher for Vision OS.

Discovers installed Debian (.deb), Flatpak, and user-local applications from
standard XDG directories without hardcoding individual application names.

Security invariants:
- Parses [Desktop Entry] strictly with configparser (no eval / shell execution).
- Rejects Exec lines containing shell metacharacters or privilege escalation binaries.
- Strips XDG field codes (%u/%U/%f/%F/%i/%c/%k) and executes via argv list (shell=False).
- Blocks launching arbitrary unindexed paths or untrusted executable names.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

_SHELL_META_RE = re.compile(r"[;&|`$<>\\\n\r]")
_DISALLOWED_BINARIES = frozenset(
    {"sudo", "su", "pkexec", "doas", "sh", "bash", "dash", "zsh", "fish", "eval", "exec", "env"}
)
_FIELD_CODES = frozenset({"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"})

DEFAULT_XDG_APP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
)


@dataclass(frozen=True)
class DesktopApp:
    desktop_id: str
    name: str
    generic_name: str
    comment: str
    keywords: tuple[str, ...]
    icon: str
    categories: tuple[str, ...]
    argv: tuple[str, ...]
    source: str  # "system" | "flatpak" | "user"
    path: Path


def _xdg_dirs(extra_dirs: list[Path] | None = None) -> list[tuple[Path, str]]:
    if extra_dirs is not None:
        return [(p, "system") for p in extra_dirs if p.is_dir()]
    dirs: list[tuple[Path, str]] = [
        (Path("/usr/share/applications"), "system"),
        (Path("/usr/local/share/applications"), "system"),
        (Path("/var/lib/flatpak/exports/share/applications"), "flatpak"),
    ]
    home = Path.home()
    dirs.append((home / ".local" / "share" / "applications", "user"))
    dirs.append((home / ".local" / "share" / "flatpak" / "exports" / "share" / "applications", "flatpak"))
    return [(p, src) for p, src in dirs if p.is_dir()]


def parse_safe_exec(raw_exec: str) -> tuple[str, ...] | None:
    """Validate and tokenize a .desktop Exec= value into a safe argv tuple (no shell)."""
    line = raw_exec.strip()
    if not line or _SHELL_META_RE.search(line):
        return None
    try:
        tokens = shlex.split(line, posix=True)
    except ValueError:
        return None
    if not tokens:
        return None

    cleaned: list[str] = []
    for i, tok in enumerate(tokens):
        if tok in _FIELD_CODES:
            continue
        tok = tok.replace("%%", "%")
        if i == 0:
            exe_name = Path(tok).name.lower()
            if exe_name in _DISALLOWED_BINARIES:
                return None
            cleaned.append(tok)
        else:
            cleaned.append(tok)
    return tuple(cleaned) if cleaned else None


def parse_desktop_file(path: Path, source: str = "system") -> DesktopApp | None:
    """Parse one .desktop file safely; returns None if hidden, invalid, or unsafe."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return None
    if not cp.has_section("Desktop Entry"):
        return None

    sec = cp["Desktop Entry"]
    if sec.get("Type", "").strip() != "Application":
        return None
    if sec.get("Hidden", "false").strip().lower() == "true":
        return None
    if sec.get("NoDisplay", "false").strip().lower() == "true":
        return None
    if sec.get("Terminal", "false").strip().lower() == "true":
        # Avoid silently spawning invisible CLI tools without a terminal wrapper.
        return None

    name = sec.get("Name", "").strip()
    raw_exec = sec.get("Exec", "").strip()
    if not name or not raw_exec:
        return None

    argv = parse_safe_exec(raw_exec)
    if not argv:
        return None

    kw_raw = sec.get("Keywords", "").strip()
    keywords = tuple(k.strip().lower() for k in kw_raw.split(";") if k.strip())
    cat_raw = sec.get("Categories", "").strip()
    categories = tuple(c.strip() for c in cat_raw.split(";") if c.strip())

    return DesktopApp(
        desktop_id=path.stem,
        name=name,
        generic_name=sec.get("GenericName", "").strip(),
        comment=sec.get("Comment", "").strip(),
        keywords=keywords,
        icon=sec.get("Icon", "").strip(),
        categories=categories,
        argv=argv,
        source=source,
        path=path,
    )


def discover_apps(extra_dirs: list[Path] | None = None) -> list[DesktopApp]:
    """Return deduplicated list of safe, launchable installed desktop apps."""
    seen: dict[str, DesktopApp] = {}
    for folder, src in _xdg_dirs(extra_dirs):
        try:
            files = sorted(folder.glob("*.desktop"))
        except OSError:
            continue
        for f in files:
            app = parse_desktop_file(f, source=src)
            if app and app.desktop_id.lower() not in seen:
                seen[app.desktop_id.lower()] = app
    return sorted(seen.values(), key=lambda a: a.name.lower())


def match_app(query: str, apps: list[DesktopApp] | None = None) -> DesktopApp | None:
    """Dynamically match a natural-language app name/description to an installed DesktopApp."""
    q = re.sub(r"[^a-z0-9\s\-+]", " ", query.lower()).strip()
    q = re.sub(r"\b(?:the|my|app|application|program|software)\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    if not q or len(q) > 80:
        return None

    candidates = apps if apps is not None else discover_apps()
    q_tokens = set(q.split())
    best: tuple[int, DesktopApp] | None = None

    for app in candidates:
        name_l = app.name.lower()
        gen_l = app.generic_name.lower()
        id_l = app.desktop_id.lower().split(".")[-1]
        score = 0

        if q == name_l or q == id_l:
            score = 100
        elif q == gen_l and gen_l:
            score = 92
        elif name_l.startswith(q) or id_l.startswith(q):
            score = 84
        elif q in name_l or (gen_l and q in gen_l):
            score = 72
        elif q in app.keywords:
            score = 68
        else:
            meta_tokens = set(re.findall(r"[a-z0-9]+", f"{name_l} {gen_l} {id_l} {' '.join(app.keywords)}"))
            overlap = q_tokens & meta_tokens
            if overlap and len(overlap) == len(q_tokens):
                score = 60 + min(10, len(overlap) * 3)

        if score >= 60 and (best is None or score > best[0]):
            best = (score, app)

    return best[1] if best else None


def launch_discovered_app(app: DesktopApp) -> dict[str, object]:
    """Launch a validated DesktopApp strictly via argv list with shell=False."""
    from .desktop_env import resolve_desktop_env

    exe = app.argv[0]
    resolved = exe if (os.path.isabs(exe) and os.access(exe, os.X_OK)) else shutil.which(exe)
    if not resolved:
        return {"ok": False, "error": f"Executable '{exe}' is not installed."}
    argv = [resolved, *app.argv[1:]]
    env, has_display = resolve_desktop_env()
    if not has_display:
        return {"ok": False, "error": "No active desktop display."}
    if env.get("VISION_DESKTOP_EXECUTOR") == "1" and shutil.which("systemd-run"):
        argv = ["systemd-run", "--user", "--scope", "--quiet", "--", *argv]
    try:
        proc = subprocess.Popen(
            argv,
            env=env,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(0.5)
        if proc.poll() not in (None, 0):
            return {"ok": False, "error": f"Application exited immediately (code {proc.returncode})."}
        return {"ok": True, "launched": app.name, "desktop_id": app.desktop_id, "source": app.source}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
