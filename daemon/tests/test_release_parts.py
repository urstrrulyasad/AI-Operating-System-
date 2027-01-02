"""Offline release tests. Never download an ISO or write to a device."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
spec = importlib.util.spec_from_file_location("download_vision", SCRIPTS / "download-vision.py")
downloader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(downloader)
ISO = downloader.ISO
PUBLIC = "https://github.com/urstrrulyasad/AI-Operating-System-/releases/download/"
TAG_API = "https://api.github.com/repos/urstrrulyasad/AI-Operating-System-/releases/tags/"
DEV = PUBLIC + "vision-dev/"


def split(tmp_path):
    original = tmp_path / ISO
    original.write_bytes(bytes(range(256)) * 4097)
    parts = tmp_path / "download [preview]"
    cmd = ["bash", str(SCRIPTS / "split-iso.sh"), str(original), str(parts), "1"]
    subprocess.run(cmd, check=True)
    return original, parts, cmd


def test_stale_parts_do_not_pollute_a_new_build(tmp_path):
    original, parts, cmd = split(tmp_path)
    before = {p.name: p.read_bytes() for p in parts.iterdir()}
    original.write_bytes(b"smaller")
    assert subprocess.run(cmd).returncode != 0
    assert {p.name: p.read_bytes() for p in parts.iterdir()} == before


@pytest.mark.parametrize("shell", ["bash", "pwsh"])
def test_reconstruct_validates_order_hashes_and_preserves_other_files(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} unavailable")
    original, parts, _ = split(tmp_path)
    out = tmp_path / "result.iso"
    old = tmp_path / "result.iso.assembling"
    old.write_text("unrelated")
    if shell == "bash":
        cmd = ["bash", str(SCRIPTS / "reconstruct-iso.sh"), str(parts), str(out)]
    else:
        cmd = ["pwsh", "-NoProfile", "-File", str(SCRIPTS / "reconstruct-iso.ps1"),
               "-PartsDir", str(parts), "-OutputIso", str(out)]

    def rejected():
        assert subprocess.run(cmd).returncode != 0
        assert not out.exists()
        assert old.read_text() == "unrelated"
        assert not list(tmp_path.glob("result.iso.assembling.*"))

    manifest = parts / "ISO_PARTS_MANIFEST.txt"
    hashes = parts / "PART_SHA256SUMS"
    lines = manifest.read_text().splitlines()
    valid = manifest.read_bytes()
    sums = hashes.read_bytes()
    manifest.write_text("\n".join(lines[:2] + lines[2:][::-1]))
    rejected()
    manifest.write_text(valid.decode().replace(ISO, "../outside.iso"))
    rejected()
    manifest.write_text(valid.decode().replace(lines[1], "# FULL_ISO_SHA256=" + "0" * 64))
    rejected()
    manifest.write_bytes(valid)
    hashes.write_bytes(sums.splitlines()[0] + b"\n")
    rejected()
    hashes.write_bytes(sums)
    last = parts / lines[-1]
    data = last.read_bytes()
    last.write_bytes(b"corrupt")
    rejected()
    last.write_bytes(data)
    subprocess.run(cmd, check=True)
    assert old.read_text() == "unrelated"
    assert out.read_bytes() == original.read_bytes()
    out.write_bytes(b"existing")
    assert subprocess.run(cmd).returncode != 0
    assert out.read_bytes() == b"existing"


def fake_release(tmp_path, monkeypatch, tag="vision-dev"):
    original, parts, _ = split(tmp_path)
    content = original.read_bytes()
    (parts / "BUILD_INFO.json").write_text(json.dumps({
        "product": "Vision OS", "commit": "a" * 40, "iso_bytes": len(content)
    }))
    (parts / "SHA256SUMS").write_text(hashlib.sha256(content).hexdigest() + "  dist/" + ISO + "\n")
    assets, responses, requests = [], {}, []
    for index, path in enumerate(sorted(parts.iterdir()), 1):
        raw = path.read_bytes()
        url = PUBLIC + tag + "/" + path.name
        responses[url] = raw
        assets.append({"name": path.name, "browser_download_url": url, "size": len(raw), "id": index, "state": "uploaded",
                       "digest": "sha256:" + hashlib.sha256(raw).hexdigest()})

    def get(endpoint, accept):
        requests.append(endpoint)
        if endpoint == TAG_API + tag:
            return io.BytesIO(json.dumps({"tag_name": tag, "draft": False,
                                          "target_commitish": "a" * 40, "assets": assets}).encode())
        return io.BytesIO(responses[endpoint])

    monkeypatch.setattr(downloader, "get", get)
    return content, assets, responses, requests


def test_interrupted_download_reuses_only_verified_parts(tmp_path, monkeypatch):
    content, assets, responses, requests = fake_release(tmp_path, monkeypatch)
    info, digest, parts = downloader.release("vision-dev")
    first, last = [DEV + p["name"] for p in parts]
    assert first not in requests and last not in requests
    dest = tmp_path / "output"
    saved = responses[last]
    responses[last] = saved[:-1]
    with pytest.raises(ValueError, match="Truncated"):
        downloader.download(dest, info["iso_bytes"], digest, parts)
    assert not (dest / ISO).exists()
    assert len(list((dest / ".vision-downloads").iterdir())) == 1
    responses[last] = saved
    downloader.download(dest, len(content), digest, parts)
    assert requests.count(first) == 1 and requests.count(last) == 2
    assert (dest / ISO).read_bytes() == content
    with pytest.raises(ValueError, match="already exists"):
        downloader.download(dest, len(content), digest, parts)
    (dest / ISO).unlink()
    with pytest.raises(ValueError, match="Final ISO"):
        downloader.download(dest, len(content), "0" * 64, parts)
    assert not (dest / ISO).exists()
    cached = downloader.cache_file(dest / ".vision-downloads", parts[1])
    cached.write_bytes(b"x" * len(saved))
    with pytest.raises(ValueError, match="mismatch"):
        downloader.download(dest, len(content), digest, parts)
    assert not (dest / ISO).exists()


def test_mixed_release_fails_before_image_download(tmp_path, monkeypatch):
    _, assets, responses, requests = fake_release(tmp_path, monkeypatch)
    part = next(a for a in assets if a["name"].endswith("001"))
    part["digest"] = "sha256:" + "1" * 64
    with pytest.raises(ValueError, match="checksums"):
        downloader.release("vision-dev")
    assert DEV + part["name"] not in requests


def test_metadata_only_then_single_image_cli(tmp_path, monkeypatch):
    content, assets, responses, requests = fake_release(tmp_path, monkeypatch)
    assets[:] = [a for a in assets if a["name"] in {"BUILD_INFO.json", "SHA256SUMS"}]
    assets.append({"name": ISO, "browser_download_url": DEV + ISO, "size": len(content), "id": 100, "state": "uploaded",
                   "digest": "sha256:" + hashlib.sha256(content).hexdigest()})
    responses[DEV + ISO] = content
    output = tmp_path / "cli result"
    argv = ["download-vision.py", "--output-dir", str(output)]
    monkeypatch.setattr(downloader.sys, "argv", argv + ["--check"])
    assert downloader.main() == 0
    assert DEV + ISO not in requests and not output.exists()
    monkeypatch.setattr(downloader.sys, "argv", argv)
    assert downloader.main() == 0
    assert (output / ISO).read_bytes() == content


def test_retained_image_verification_is_offline_and_read_only(tmp_path, monkeypatch):
    image = tmp_path / ISO
    content = b"retained previous image"
    image.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    def no_network(*args):
        raise AssertionError("Offline verification must not use the network")
    monkeypatch.setattr(downloader, "get", no_network)
    argv = ["download-vision.py", "--verify-local", str(image)]
    monkeypatch.setattr(downloader.sys, "argv", argv)
    assert downloader.main() == 1
    monkeypatch.setattr(downloader.sys, "argv", argv + ["--expected-sha256", digest.upper()])
    mtime = image.stat().st_mtime_ns
    assert downloader.main() == 0
    assert image.read_bytes() == content and image.stat().st_mtime_ns == mtime
    image.write_bytes(b"tampered retained image")
    assert downloader.main() == 1
    assert image.read_bytes() == b"tampered retained image"


def test_pinned_rolling_digest_refuses_changed_release_before_iso_download(tmp_path, monkeypatch):
    content, assets, responses, requests = fake_release(tmp_path, monkeypatch)
    parts = [a for a in assets if a["name"].startswith(ISO + ".part-")]
    dest = tmp_path / "result"
    argv = ["download-vision.py", "--output-dir", str(dest), "--expected-sha256"]
    monkeypatch.setattr(downloader.sys, "argv", argv + ["0" * 64])
    assert downloader.main() == 1
    assert all(DEV + p["name"] not in requests for p in parts)
    assert not dest.exists()
    monkeypatch.setattr(downloader.sys, "argv", argv + [hashlib.sha256(content).hexdigest()])
    assert downloader.main() == 0
    assert (dest / ISO).read_bytes() == content


def test_retained_verification_rejects_nonfiles_and_links(tmp_path):
    image = tmp_path / ISO
    image.write_bytes(b"image")
    digest = hashlib.sha256(b"image").hexdigest()
    with pytest.raises(ValueError, match="regular ISO"):
        downloader.verify_local(tmp_path, digest)
    link = tmp_path / "linked.iso"
    try:
        link.symlink_to(image)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError, match="regular ISO"):
        downloader.verify_local(link, digest)


@pytest.mark.parametrize("tag", ["vision-dev", "v1.2.3-rc.1"])
def test_check_uses_one_api_lookup_and_only_public_metadata(tmp_path, monkeypatch, tag):
    content, assets, _, requests = fake_release(tmp_path, monkeypatch, tag)
    for item in assets:
        item["public_url"] = "https://example.org/untrusted"
    monkeypatch.setattr(downloader.sys, "argv", [
        "download-vision.py", "--tag", tag, "--check",
        "--expected-sha256", hashlib.sha256(content).hexdigest(),
    ])
    assert downloader.main() == 0
    assert requests == [TAG_API + tag] + [PUBLIC + tag + "/" + name for name in (
        "BUILD_INFO.json", "SHA256SUMS", "ISO_PARTS_MANIFEST.txt", "PART_SHA256SUMS"
    )]


@pytest.mark.parametrize("url", [
    None, "https://example.org/BUILD_INFO.json", DEV + "../BUILD_INFO.json",
    PUBLIC + "v1/BUILD_INFO.json", DEV + "SHA256SUMS", DEV + "BUILD_INFO.json?redirect=1",
])
def test_public_url_mismatch_refused_before_transfer(tmp_path, monkeypatch, url):
    _, assets, _, requests = fake_release(tmp_path, monkeypatch)
    next(a for a in assets if a["name"] == "BUILD_INFO.json")["browser_download_url"] = url
    with pytest.raises(ValueError, match="public release URL"):
        downloader.release("vision-dev")
    assert requests == [TAG_API + "vision-dev"]


def test_changed_public_metadata_refused_without_retry(tmp_path, monkeypatch):
    _, _, responses, requests = fake_release(tmp_path, monkeypatch)
    url = DEV + "SHA256SUMS"
    responses[url] = b"x" * len(responses[url])
    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--check"])
    assert downloader.main() == 1
    assert requests == [TAG_API + "vision-dev", DEV + "BUILD_INFO.json", url]


@pytest.mark.parametrize("url", [
    "http://release-assets.githubusercontent.com/file",
    "https://release-assets.githubusercontent.com.example.org/file",
    "https://github.com/other/repo",
])
def test_public_asset_redirects_remain_restricted(url):
    req = downloader.Request(DEV + "BUILD_INFO.json")
    with pytest.raises(ValueError, match="Unexpected release download location"):
        downloader.GitHubOnly().redirect_request(req, None, 302, "", {}, url)


def recovery_record(commit, content):
    return (f"Vision OS ISO checksum v1\ncommit={commit}\n"
            f"sha256={hashlib.sha256(content).hexdigest()}  {ISO}\n").encode("ascii")


@pytest.mark.parametrize("mutate", [
    lambda x: x.replace(b"v1", b"v2"),
    lambda x: x.replace(b"Vision OS", b"Other OS"),
    lambda x: x.replace(b"\n", b"\r\n"),
    lambda x: x[:-1],
    lambda x: x + x,
    lambda x: x.replace(b"commit=", b"commit=0"),
    lambda x: x.replace(b"  vision", b"  ../vision"),
    lambda x: x.replace(b"a" * 40, b"A" * 40),
])
def test_recovery_record_strict_format(mutate):
    record = recovery_record("a" * 40, b"image")
    assert downloader.parse_recovery_record(record) == ("a" * 40, hashlib.sha256(b"image").hexdigest())
    with pytest.raises(ValueError, match="checksum v1"):
        downloader.parse_recovery_record(mutate(record))


def test_ed25519_recovery_verifier_public_vector():
    # RFC 8032 section 7.1, TEST 1 (empty message): public verification
    # material only; never generate a key or sign content in these tests.
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    public = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    signature = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    pem = Ed25519PublicKey.from_public_bytes(public).public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    downloader.verify_recovery_signature(b"", signature, pem)
    with pytest.raises(ValueError, match="Invalid recovery record signature"):
        downloader.verify_recovery_signature(recovery_record("a" * 40, b"image"), signature, pem)


def test_signed_local_cli_verification_and_fail_closed(tmp_path, monkeypatch, capsys):
    image = tmp_path / ISO
    image.write_bytes(b"fixture image")
    commit = "a" * 40
    record = tmp_path / "record"
    record.write_bytes(recovery_record(commit, image.read_bytes()))
    sig = tmp_path / "sig"
    sig.write_bytes(downloader.base64.b64encode(b"s" * 64) + b"\n")
    key = tmp_path / "pub.pem"
    key.write_bytes(b"fixture public key")
    reads = []

    def no_network(*args):
        raise AssertionError("Signed verification must not access the network")

    def trusted_fixture_verifier(msg, signature, pub):
        reads.append(msg)
        if (msg, signature, pub) != (recovery_record(commit, b"fixture image"), b"s" * 64, b"fixture public key"):
            raise ValueError("Invalid fixture signature")

    monkeypatch.setattr(downloader, "get", no_network)
    monkeypatch.setattr(downloader, "verify_recovery_signature", trusted_fixture_verifier)
    argv = ["download-vision.py", "--verify-signed-local", str(image), "--checksum-record", str(record),
            "--signature", str(sig), "--trusted-public-key", str(key), "--expected-commit"]
    monkeypatch.setattr(downloader.sys, "argv", argv + [commit])
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()}
    assert downloader.main() == 0
    assert "Ed25519 signature verified" in capsys.readouterr().out
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()}

    monkeypatch.setattr(downloader.sys, "argv", argv + ["b" * 40])
    assert downloader.main() == 1
    assert len(reads) == 1
    monkeypatch.setattr(downloader.sys, "argv", argv + [commit])
    image.write_bytes(b"tampered")
    assert downloader.main() == 1
    image.write_bytes(b"fixture image")
    record.write_bytes(recovery_record(commit, b"other image"))
    assert downloader.main() == 1
    record.write_bytes(recovery_record(commit, b"fixture image"))
    sig.write_bytes(b"x" * 129)
    assert downloader.main() == 1
    sig.write_bytes(b"not base64")
    assert downloader.main() == 1
    sig.unlink()
    assert downloader.main() == 1
    assert "Verified retained ISO" not in capsys.readouterr().out

    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--verify-signed-local", str(image)])
    assert downloader.main() == 1
    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--verify-local", str(image),
                                                "--expected-sha256", hashlib.sha256(image.read_bytes()).hexdigest(),
                                                "--signature", str(sig)])
    assert downloader.main() == 1


def test_rolling_lookup_retries_404_and_missing_asset_from_fresh_metadata(tmp_path, monkeypatch):
    content, assets, _, requests = fake_release(tmp_path, monkeypatch)
    original_get = downloader.get
    asset = next(a for a in assets if a["name"] == "BUILD_INFO.json")
    attempts, delays = [], []

    def transient_get(url, accept):
        if url == TAG_API + "vision-dev":
            attempts.append(url)
            if len(attempts) == 1:
                raise downloader.HTTPError(url, 404, "Preview replacing", {}, None)
            if len(attempts) == 2:
                assets.remove(asset)
            if len(attempts) == 3:
                assets.append(asset)
        return original_get(url, accept)

    monkeypatch.setattr(downloader, "get", transient_get)
    monkeypatch.setattr(downloader.time, "sleep", delays.append)
    dest = tmp_path / "no image here"
    monkeypatch.setattr(downloader.sys, "argv", [
        "download-vision.py", "--check", "--output-dir", str(dest),
        "--expected-release-commit", "a" * 40,
        "--expected-sha256", hashlib.sha256(content).hexdigest(),
    ])
    assert downloader.main() == 0
    assert len(attempts) == 3 and delays == [2, 4]
    assert requests == [TAG_API + "vision-dev"] * 2 + [
        DEV + name for name in ("BUILD_INFO.json", "SHA256SUMS", "ISO_PARTS_MANIFEST.txt", "PART_SHA256SUMS")
    ]
    assert not dest.exists()


@pytest.mark.parametrize("tag,code,headers,max_attempts", [
    ("vision-dev", 404, {}, 3),
    ("vision-dev", 404, {"X-RateLimit-Remaining": "0"}, 1),
    ("vision-dev", 404, {"Retry-After": "60"}, 1),
    ("vision-dev", 403, {}, 1),
    ("vision-dev", 429, {}, 1),
    ("vision-dev", 503, {}, 1),
    ("v1.2.3", 404, {}, 1),
])
def test_release_retry_policy_is_bounded(tmp_path, monkeypatch, capsys, tag, code, headers, max_attempts):
    urls, delays = [], []

    def fail(url, accept):
        urls.append(url)
        raise downloader.HTTPError(url, code, "unavailable", headers, None)

    monkeypatch.setattr(downloader, "get", fail)
    monkeypatch.setattr(downloader.time, "sleep", delays.append)
    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--tag", tag, "--check"])
    assert downloader.main() == 1
    assert urls == [TAG_API + tag] * max_attempts
    assert delays == ([2, 4] if max_attempts == 3 else [])
    assert "Verified" not in capsys.readouterr().out


def test_metadata_retry_does_not_downgrade_pins_or_reuse_snapshot(tmp_path, monkeypatch):
    import json
    content, assets, responses, requests = fake_release(tmp_path, monkeypatch)
    original_get = downloader.get
    build_info_url = DEV + "BUILD_INFO.json"
    sha_url = DEV + "SHA256SUMS"
    current_build = json.loads(responses[build_info_url])
    attempts, delays = [], []

    def changing_get(url, accept):
        if url == TAG_API + "vision-dev":
            attempts.append(url)
            if len(attempts) > 1:
                new_commit = "b" * 40
                current_build["commit"] = new_commit
                raw = json.dumps(current_build).encode()
                responses[build_info_url] = raw
                current_asset = next(a for a in assets if a["name"] == "BUILD_INFO.json")
                current_asset["size"] = len(raw)
                current_asset["digest"] = "sha256:" + hashlib.sha256(raw).hexdigest()
                return io.BytesIO(json.dumps({
                    "tag_name": "vision-dev", "draft": False,
                    "target_commitish": new_commit, "assets": assets,
                }).encode())
        elif url == sha_url and len(attempts) == 1:
            raise downloader.HTTPError(url, 404, "asset retired", {}, None)
        return original_get(url, accept)

    monkeypatch.setattr(downloader, "get", changing_get)
    monkeypatch.setattr(downloader.time, "sleep", delays.append)
    dest = tmp_path / "output"
    monkeypatch.setattr(downloader.sys, "argv", [
        "download-vision.py", "--output-dir", str(dest),
        "--expected-release-commit", "a" * 40,
        "--expected-sha256", hashlib.sha256(content).hexdigest(),
    ])
    assert downloader.main() == 1
    assert len(attempts) == 2 and delays == [2]
    assert requests.count(build_info_url) == 2
    assert all(DEV + p["name"] not in requests for p in assets if ".part-" in p["name"])
    assert not dest.exists()


def test_digest_mismatch_never_retries(tmp_path, monkeypatch):
    _, _, responses, requests = fake_release(tmp_path, monkeypatch)
    responses[DEV + "ISO_PARTS_MANIFEST.txt"] += b"untrusted"

    def refuse_delay(delay):
        pytest.fail("Invalid content must not trigger retries")

    monkeypatch.setattr(downloader.time, "sleep", refuse_delay)
    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--check"])
    assert downloader.main() == 1
    assert requests.count(TAG_API + "vision-dev") == 1


def test_not_yet_uploaded_asset_retries_but_invalid_uploaded_metadata_does_not(tmp_path, monkeypatch):
    _, assets, _, requests = fake_release(tmp_path, monkeypatch)
    build = next(a for a in assets if a["name"] == "BUILD_INFO.json")
    build["state"] = "new"
    delays = []

    def wait_for_upload(delay):
        delays.append(delay)
        build["state"] = "uploaded"

    monkeypatch.setattr(downloader.time, "sleep", wait_for_upload)
    monkeypatch.setattr(downloader.sys, "argv", ["download-vision.py", "--check"])
    assert downloader.main() == 0
    assert delays == [2] and requests.count(TAG_API + "vision-dev") == 2
    build["digest"] = None
    assert downloader.main() == 1
    assert delays == [2] and requests.count(TAG_API + "vision-dev") == 3
