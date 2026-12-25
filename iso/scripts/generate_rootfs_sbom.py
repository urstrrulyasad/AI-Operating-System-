#!/usr/bin/env python3
"""Generate a CycloneDX inventory of the built Debian rootfs.

Debian and Python components are read from the actual installed files. Sealed
models, static programs and HUD assets are hashed. npm lock entries are build
inputs, not a claim that every package is installed on the runtime rootfs.
"""
import argparse
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import quote
import uuid


def debian_components(inventory):
    components = []
    for line in inventory.splitlines():
        state, package, version, arch = line.split("\t")
        if state != "installed":
            continue
        name = package.split(":", 1)[0]
        purl = f"pkg:deb/debian/{quote(name, safe='')}@{quote(version, safe='')}?arch={quote(arch, safe='')}&distro=debian-13"
        components.append({"type": "library", "name": name, "version": version,
                           "purl": purl, "bom-ref": purl,
                           "properties": [{"name": "vision:inventory", "value": "installed-debian"}]})
    return components


def python_components(root):
    components = []
    for metadata in sorted(root.glob("opt/vision/venv/lib/python*/site-packages/*.dist-info/METADATA")):
        message = Parser().parsestr(metadata.read_text(encoding="utf-8", errors="replace"), headersonly=True)
        name, version = message.get("Name"), message.get("Version")
        if not name or not version:
            raise ValueError(f"Missing Python package metadata: {metadata}")
        purl = f"pkg:pypi/{quote(name.lower().replace('_', '-'), safe='')}@{quote(version, safe='')}"
        components.append({"type": "library", "name": name, "version": version,
                           "purl": purl, "bom-ref": purl,
                           "properties": [{"name": "vision:inventory", "value": "installed-python"}]})
    return components


def npm_components(lock):
    components = []
    for path, data in sorted(json.loads(lock.read_text())["packages"].items()):
        if not path or not data.get("version") or "node_modules/" not in path:
            continue
        name = data.get("name") or path.rsplit("node_modules/", 1)[1]
        version = data["version"]
        purl = f"pkg:npm/{quote(name, safe='/')}@{quote(version, safe='')}"
        resolved = {"type": "library", "name": name, "version": version, "purl": purl,
                    "bom-ref": f"hud-build:{path}",
                    "properties": [{"name": "vision:inventory", "value": "hud-build-input"}]}
        components.append(resolved)
    return components


def file_component(path, root):
    sha = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    name = "/" + str(path.relative_to(root))
    return {"type": "file", "name": name, "bom-ref": f"file:{name}",
            "hashes": [{"alg": "SHA-256", "content": sha.hexdigest()}],
            "properties": [{"name": "vision:inventory", "value": "installed-file"}]}


def generate(root, lock):
    inventory = subprocess.run(
        ["dpkg-query", "--admindir", str(root / "var/lib/dpkg"), "-W",
         "-f=${db:Status-Status}\t${binary:Package}\t${Version}\t${Architecture}\n"],
        check=True, capture_output=True, text=True).stdout
    installed = debian_components(inventory)
    python = python_components(root)
    if not installed or not python:
        raise ValueError("Rootfs package inventory is incomplete")
    artifacts = [root / "usr/local/bin/llama-server", root / "usr/local/bin/whisper-cli",
                 root / "usr/local/bin/vision-network"]
    for area in ("model", "voice", "hud"):
        directory = root / "usr/share/vision" / area
        files = sorted(file for file in directory.rglob("*") if file.is_file() and not file.is_symlink())
        if not files:
            raise ValueError(f"Missing sealed {area} files")
        artifacts.extend(files)
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "serialNumber": f"urn:uuid:{uuid.uuid4()}",
            "metadata": {"timestamp": datetime.now(timezone.utc).isoformat(),
                         "component": {"type": "operating-system", "name": "Vision OS"},
                         "properties": [{"name": "vision:inventory-note",
                                          "value": "Actual installed Debian/Python and hashed runtime artifacts; npm packages are lockfile build inputs."}]},
            "components": installed + python + [file_component(path, root) for path in artifacts]
                          + npm_components(lock)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rootfs", type=Path, required=True)
    parser.add_argument("--hud-lock", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bom = generate(args.rootfs.resolve(), args.hud_lock)
    args.output.write_text(json.dumps(bom, indent=2) + "\n", encoding="utf-8")
    print(f"SBOM: {len(bom['components'])} components")
