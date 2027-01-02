#!/usr/bin/env python3
"""Fetch a public Vision OS release without executing files from the release."""
import argparse
import base64
import hashlib
import io
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://api.github.com/repos/urstrrulyasad/AI-Operating-System-/releases"
PUBLIC = "https://github.com/urstrrulyasad/AI-Operating-System-/releases/download"
ISO = "vision-os-amd64.iso"
MAX_ISO = 16 * 1024**3
BLOCK = 1024**2
ROLLING_RETRY_DELAYS = (2, 4)


class ReleaseIncomplete(ValueError):
    """A required asset is not yet present/uploaded in a public release."""


class GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
            "api.github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"
        }:
            raise ValueError("Unexpected release download location")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, accept):
    req = Request(url, headers={"Accept": accept, "User-Agent": "VisionOS-Downloader"})
    return build_opener(GitHubOnly()).open(req, timeout=60)


def transfer(source, asset, target, full=None):
    """Bound the stream and verify before allowing any part into the final image."""
    digest = hashlib.sha256()
    remaining = asset["size"]
    while remaining:
        block = source.read(min(BLOCK, remaining))
        if not block:
            raise ValueError("Truncated download: " + asset["name"])
        digest.update(block)
        if full is not None:
            full.update(block)
        target.write(block)
        remaining -= len(block)
    if source.read(1) or "sha256:" + digest.hexdigest() != asset["digest"]:
        raise ValueError("Size or SHA-256 mismatch: " + asset["name"])


def fetch(asset, target):
    with get(asset["public_url"], "application/octet-stream") as source:
        transfer(source, asset, target)


def release(tag):
    if not re.fullmatch(r"vision-dev|v[0-9][a-zA-Z0-9._-]{0,79}", tag):
        raise ValueError("Expected vision-dev or an explicit version tag")
    with get(API + "/tags/" + tag, "application/vnd.github+json") as response:
        raw = response.read(BLOCK + 1)
        if len(raw) > BLOCK:
            raise ValueError("Oversized release metadata")
        data = json.loads(raw)
    if data["tag_name"] != tag or data["draft"] is not False:
        raise ValueError("Release tag mismatch or draft")
    assets = {a["name"]: a for a in data["assets"]}
    if len(assets) != len(data["assets"]):
        raise ValueError("Duplicate release asset")

    def require(name, maximum):
        item = assets.get(name)
        if item is None or item.get("state") == "new":
            raise ReleaseIncomplete("Release asset not yet available: " + name)
        if item["state"] != "uploaded" or type(item["id"]) is not int or item["id"] <= 0 \
                or type(item["size"]) is not int or not 0 < item["size"] <= maximum \
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["digest"] or ""):
            raise ValueError("Missing or invalid GitHub asset metadata for " + name)
        # Only fixed metadata names or validated, consecutive image names reach here.
        # Never follow a URL supplied by the release. Bind every transfer to this tag.
        public_url = f"{PUBLIC}/{tag}/{name}"
        if item.get("browser_download_url") != public_url:
            raise ValueError("Unexpected public release URL for " + name)
        return {**item, "public_url": public_url}

    def metadata(name):
        target = io.BytesIO()
        fetch(require(name, 65536), target)
        return target.getvalue().decode("ascii")

    info = json.loads(metadata("BUILD_INFO.json"))
    size = info["iso_bytes"]
    if info["product"] != "Vision OS" or type(size) is not int or not 0 < size <= MAX_ISO \
            or not re.fullmatch("[0-9a-f]{40}", info["commit"]):
        raise ValueError("Invalid Vision OS build metadata")
    if tag == "vision-dev" and data["target_commitish"] != info["commit"]:
        raise ValueError("Rolling release changed; retry with fresh metadata")
    sums = metadata("SHA256SUMS").splitlines()
    if len(sums) != 1 or not re.fullmatch(r"[0-9a-f]{64}  (?:dist/)?" + re.escape(ISO), sums[0]):
        raise ValueError("Invalid SHA256SUMS")
    expected = sums[0][:64]
    names = sorted(n for n in assets if n.startswith(ISO + ".part-"))
    if not names:
        parts = [require(ISO, MAX_ISO)]
        if parts[0]["digest"] != "sha256:" + expected:
            raise ValueError("Image and GitHub digest disagree")
    else:
        if ISO in assets or len(names) > 999 or names != [
            f"{ISO}.part-{i:03}" for i in range(1, len(names) + 1)
        ]:
            raise ValueError("Ambiguous or incomplete release parts")
        parts = [require(name, 2 * 1024**3) for name in names]
        if metadata("ISO_PARTS_MANIFEST.txt").splitlines() != [
            "# FULL_ISO_NAME=" + ISO, "# FULL_ISO_SHA256=" + expected, *names
        ]:
            raise ValueError("Manifest does not match this release")
        if metadata("PART_SHA256SUMS").splitlines() != [
            p["digest"][7:] + "  " + p["name"] for p in parts
        ]:
            raise ValueError("Part checksums do not match GitHub digests")
    if sum(p["size"] for p in parts) != size:
        raise ValueError("Combined size differs from build metadata")
    return info, expected, parts


def resolve_release(tag):
    """Retry only incomplete rolling metadata, from a fresh snapshot each time."""
    for delay in (*ROLLING_RETRY_DELAYS, None):
        try:
            return release(tag)
        except HTTPError as exc:
            if tag != "vision-dev" or exc.code != 404:
                raise
            if exc.headers and (exc.headers.get("Retry-After") or exc.headers.get("X-RateLimit-Remaining") == "0"):
                raise
            exc.close()
        except ReleaseIncomplete:
            if tag != "vision-dev":
                raise
        if delay is None:
            raise ValueError("Rolling preview temporarily unavailable or incomplete; retry later, or verify a retained ISO offline")
        print(f"Rolling preview not ready; checking fresh metadata in {delay}s.", file=sys.stderr)
        time.sleep(delay)


def cache_file(directory, asset):
    return directory / (asset["digest"][7:] + ".part")


def publish(directory, name, write):
    """Stage on the destination filesystem. A competing writer must never be replaced."""
    out = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    temp = Path(out.name)
    try:
        with out:
            write(out)
            out.flush()
            os.fsync(out.fileno())
        os.link(temp, name)
    finally:
        temp.unlink(missing_ok=True)


def download(directory, size, expected, parts):
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / ISO
    if os.path.lexists(output):
        raise ValueError("Destination already exists; use a new folder")
    cache = directory / ".vision-downloads"
    if cache.is_symlink():
        raise ValueError("Use a private destination without a linked cache")
    cache.mkdir(mode=0o700, exist_ok=True)
    needed = size + sum(p["size"] for p in parts if not cache_file(cache, p).exists())
    if shutil.disk_usage(directory).free < needed:
        raise ValueError(f"Need at least {needed:,} free bytes in the destination")

    for part in parts:
        path = cache_file(cache, part)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Invalid cache entry; use a clean destination")
        if not path.exists():
            print("Downloading", part["name"], f"({part['size']:,} bytes)", flush=True)
            publish(cache, path, lambda out: fetch(part, out))

    def assemble(out):
        digest = hashlib.sha256()

        for part in parts:
            print("Verifying", part["name"], flush=True)
            with cache_file(cache, part).open("rb") as src:
                transfer(src, part, out, digest)
        if out.tell() != size or digest.hexdigest() != expected:
            raise ValueError("Final ISO verification failed")

    publish(directory, output, assemble)
    print(f"Verified {output} (SHA-256: {expected}). You can now remove the .vision-downloads cache.")


def check_local_digest(path, expected):
    """Read a retained image only; never fetch a new rolling release or write media."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("Select a retained regular ISO file, not a device or link")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ISO:
            raise ValueError("Invalid retained ISO size or file type")
        count = 0
        while block := source.read(BLOCK):
            count += len(block)
            if count > info.st_size:
                raise ValueError("Retained ISO changed during verification")
            digest.update(block)
        final = os.fstat(source.fileno())
        if count != info.st_size or final.st_size != info.st_size or final.st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Retained ISO changed during verification")
    if digest.hexdigest() != expected:
        raise ValueError("Retained ISO SHA-256 mismatch")


def verify_local(path, expected):
    check_local_digest(path, expected)
    print(f"Verified retained ISO {path} (SHA-256: {expected}).")
    print("Checksums detect corruption, not publisher identity. No signature verification.")


def read_bounded_file(path, limit):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Select a regular file, not a device or link: " + str(path))
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Invalid verification file size or type")
        data = source.read(limit + 1)
        final = os.fstat(source.fileno())
        if len(data) != info.st_size or final.st_size != info.st_size or final.st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Verification file changed during read")
    return data


def parse_recovery_record(record):
    """Exact signed bytes; no normalization, flexible fields or alternate products."""
    match = re.fullmatch(
        rb"Vision OS ISO checksum v1\ncommit=([0-9a-f]{40})\nsha256=([0-9a-f]{64})  "
        rb"vision-os-amd64\.iso\n", record
    )
    if not match:
        raise ValueError("Invalid Vision OS ISO checksum v1 record")
    return tuple(field.decode("ascii") for field in match.groups())


def verify_recovery_signature(record, signature, public_key):
    # Import only in signed mode: the ordinary downloader stays stdlib-only.
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ValueError("Signed verification requires cryptography>=43.0.0; unsigned verification is not a substitute") from exc
    try:
        key = load_pem_public_key(public_key)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("Expected an independently trusted Ed25519 public key PEM")
        key.verify(signature, record)
    except InvalidSignature as exc:
        raise ValueError("Invalid recovery record signature") from exc
    except UnsupportedAlgorithm as exc:
        raise ValueError("Unsupported recovery key algorithm") from exc


def verify_signed_local(path, record_path, signature_path, key_path, expected_commit):
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        raise ValueError("Expected a full lowercase 40-character Git commit")
    record = read_bounded_file(record_path, 256)
    commit, digest = parse_recovery_record(record)
    if commit != expected_commit:
        raise ValueError("Recovery record commit differs from the expected commit")
    encoded_signature = read_bounded_file(signature_path, 128)
    signature = base64.b64decode(encoded_signature.removesuffix(b"\n"), validate=True)
    if len(signature) != 64 or encoded_signature != base64.b64encode(signature) + b"\n":
        raise ValueError("Expected a canonical Base64 Ed25519 signature followed by LF")
    verify_recovery_signature(record, signature, read_bounded_file(key_path, 1024))
    check_local_digest(path, digest)
    print(f"Verified retained ISO {path} (commit: {commit}, SHA-256: {digest}).")
    print("Ed25519 signature verified against the provided trusted public key. No installation or rollback performed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="vision-dev", help="GitHub release tag (default: rolling development preview)")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="store_true", help="Verify release metadata only; do not download the ISO")
    parser.add_argument("--expected-release-commit", help="Pin the full Git commit of the release before downloading")
    parser.add_argument("--expected-sha256", help="Pin a previously recorded full ISO SHA-256 digest")
    parser.add_argument("--verify-local", type=Path, help="Verify a retained ISO offline against --expected-sha256; no downloads or writes")
    parser.add_argument("--verify-signed-local", type=Path, help="Verify a retained ISO offline using an independently trusted public key")
    parser.add_argument("--checksum-record", type=Path, help="Versioned signed ISO checksum record")
    parser.add_argument("--signature", type=Path, help="Detached Ed25519 signature in Base64")
    parser.add_argument("--trusted-public-key", type=Path, help="Independently trusted Ed25519 public key PEM")
    parser.add_argument("--expected-commit", help="Independently recorded full lowercase Git commit")
    args = parser.parse_args()
    try:
        release_commit = args.expected_release_commit
        if release_commit is not None:
            if not re.fullmatch(r"[0-9a-f]{40}", release_commit):
                raise ValueError("Expected release commit must be 40 lowercase hexadecimal characters")
            if args.verify_local is not None or args.verify_signed_local is not None:
                raise ValueError("--expected-release-commit applies only to public release lookup")
        signed_inputs = (args.checksum_record, args.signature, args.trusted_public_key, args.expected_commit)
        if args.verify_signed_local is not None:
            if any(value is None for value in signed_inputs) or args.verify_local is not None or args.check or args.expected_sha256 is not None:
                raise ValueError("Signed verification requires --checksum-record, --signature, --trusted-public-key and --expected-commit; do not combine with unsigned verification")
            verify_signed_local(args.verify_signed_local, *signed_inputs)
            return 0
        if any(value is not None for value in signed_inputs):
            raise ValueError("Signed verification arguments require --verify-signed-local")
        pinned = args.expected_sha256
        if pinned is not None:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", pinned):
                raise ValueError("Expected exactly 64 hexadecimal SHA-256 characters")
            pinned = pinned.lower()
        if args.verify_local is not None:
            if pinned is None or args.check:
                raise ValueError("--verify-local requires --expected-sha256 and cannot be combined with --check")
            verify_local(args.verify_local, pinned)
            return 0
        info, expected, parts = resolve_release(args.tag)
        if release_commit is not None and info["commit"] != release_commit:
            raise ValueError("Release commit does not match the pinned commit; no image downloaded.")
        if pinned is not None and expected != pinned:
            raise ValueError("Release digest does not match the pinned ISO; no image downloaded. The rolling preview may have changed.")
        print(f"Vision OS {args.tag} / {info['commit']} / {info['iso_bytes']:,} bytes / {len(parts)} part(s)")
        print("Expected SHA-256:", expected)
        print("Checksums detect corruption, not publisher identity. No signature verification.")
        if not args.check:
            download(args.output_dir, info["iso_bytes"], expected, parts)
    except HTTPError as exc:
        if exc.code == 404:
            print("GitHub release or asset unavailable (HTTP 404). Retry later with the same pins; use a retained ISO for offline recovery.", file=sys.stderr)
        else:
            print(f"GitHub returned HTTP {exc.code}. Check release availability and API limits.", file=sys.stderr)
        return 1
    except (OSError, URLError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as exc:
        print("Download refused:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
