from pathlib import Path

from vision_daemon.integrity import generate_manifest, verify_manifest


def test_manifest_roundtrip_and_tamper_detection(tmp_path: Path) -> None:
    sealed = tmp_path / "vision"
    (sealed / "model").mkdir(parents=True)
    model = sealed / "model" / "vision-llm.gguf"
    policy = sealed / "policy.toml"
    model.write_bytes(b"GGUF-FAKE-WEIGHTS-V1")
    policy.write_text("[general]\nconfirm_timeout_seconds = 60\n", encoding="utf-8")

    manifest = sealed / "manifest.sha256"
    generate_manifest(sealed, [model, policy], manifest)

    report = verify_manifest(manifest, base_dir=sealed, enforce=True)
    assert report.verified is True
    assert report.checked_count == 2
    assert len(report.model_sha256_short) == 12
    assert report.failures == ()

    # Tamper with model weights -> must fail closed!
    model.write_bytes(b"GGUF-TAMPERED-WEIGHTS")
    bad = verify_manifest(manifest, base_dir=sealed, enforce=True)
    assert bad.verified is False
    assert any(f.reason == "sha256_mismatch" and f.rel_path == "model/vision-llm.gguf" for f in bad.failures)


def test_missing_manifest_enforced_vs_dev(tmp_path: Path) -> None:
    missing = tmp_path / "manifest.sha256"
    enforced = verify_manifest(missing, enforce=True)
    assert enforced.verified is False
    assert enforced.failures[0].reason == "manifest_missing"

    dev = verify_manifest(missing, enforce=False)
    assert dev.verified is True
    assert dev.mode == "dev-unsealed"


def test_manifest_blocks_path_traversal(tmp_path: Path) -> None:
    sealed = tmp_path / "vision"
    sealed.mkdir()
    outside = tmp_path / "evil.gguf"
    outside.write_bytes(b"evil")
    import hashlib
    digest = hashlib.sha256(b"evil").hexdigest()
    manifest = sealed / "manifest.sha256"
    manifest.write_text(f"{digest}  ../evil.gguf\n", encoding="utf-8")

    report = verify_manifest(manifest, base_dir=sealed, enforce=True)
    assert report.verified is False
    assert report.failures[0].reason == "path_traversal"
