#!/usr/bin/env python3
"""Verify Unix files in a real Git checkout (including Windows-style checkout)."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUFFIXES = {".sh", ".py", ".ini", ".conf", ".config", ".plymouth", ".script", ".service",
            ".socket", ".timer", ".target", ".mount", ".desktop", ".toml",
            ".xml", ".gbnf", ".json", ".jsonc", ".jsonl", ".yaml", ".yml"}
PREFIXES = ("iso/includes.chroot/usr/local/bin/", "iso/includes.chroot/usr/local/lib/vision/")
SPECIAL = {"autostart", "iso/includes.chroot/etc/skel/.config/mako/config"}


def main():
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    selected = [name for name in files if name and
                (Path(name).suffix in SUFFIXES or name.startswith(PREFIXES)
                 or Path(name).name == "autostart" or name in SPECIAL)]
    if not selected:
        raise SystemExit("No POSIX files found")
    # check-attr -z also expects NUL-delimited input; use the documented format.
    attrs = subprocess.check_output(["git", "check-attr", "-z", "--stdin", "eol"],
                                    input=("\0".join(selected) + "\0").encode(), cwd=ROOT)
    fields = attrs.decode().split("\0")
    values = {fields[i]: fields[i+2] for i in range(0, len(fields)-1, 3)}
    errors = [name for name in selected if values.get(name) != "lf" or b"\r" in (ROOT / name).read_bytes()]
    if errors:
        raise SystemExit("Missing LF rules or CR bytes:\n" + "\n".join(errors))
    print(f"Verified {len(selected)} POSIX files use explicit LF attributes and LF bytes")


if __name__ == "__main__":
    main()
