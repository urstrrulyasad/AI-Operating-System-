from pathlib import Path

from vision_daemon.integrity import generate_manifest, verify_manifest
from vision_daemon.signing import generate_keypair, sign_manifest, verify_manifest_signature


def test_ed25519_signing_roundtrip_and_tamper_rejection(tmp_path: Path) -> None:
    keys = tmp_path / "keys"
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    priv, pub = generate_keypair(keys / "vision-signing-private.pem", sealed / "manifest.pub.pem")
    other_priv, _ = generate_keypair(keys / "other-private.pem", keys / "other-pub.pem")

    model = sealed / "vision-llm.gguf"
    model.write_bytes(b"GGUF-SIGNED-V1")
    manifest = sealed / "manifest.sha256"
    generate_manifest(sealed, [model], manifest)

    # Unsigned manifest with pubkey present MUST fail closed!
    unsigned_rep = verify_manifest(manifest, base_dir=sealed, enforce=True)
    assert unsigned_rep.verified is False
    assert unsigned_rep.failures[0].reason == "signature_missing"

    # Valid signature passes!
    sig = sign_manifest(manifest, priv)
    ok, reason = verify_manifest_signature(manifest, sig, pub)
    assert ok is True and reason == "ok"
    good_rep = verify_manifest(manifest, base_dir=sealed, enforce=True, require_signature=True)
    assert good_rep.verified is True

    # Wrong private key signature MUST fail closed!
    sign_manifest(manifest, other_priv, sig)
    bad_key_rep = verify_manifest(manifest, base_dir=sealed, enforce=True, require_signature=True)
    assert bad_key_rep.verified is False
    assert bad_key_rep.failures[0].reason == "invalid_signature"

    # Re-sign legitimately, then tamper BOTH model AND manifest without private key -> caught!
    sign_manifest(manifest, priv, sig)
    model.write_bytes(b"GGUF-EVIL")
    generate_manifest(sealed, [model], manifest)
    tampered_rep = verify_manifest(manifest, base_dir=sealed, enforce=True, require_signature=True)
    assert tampered_rep.verified is False
    assert tampered_rep.failures[0].reason == "invalid_signature"
