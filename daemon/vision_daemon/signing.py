"""Maintainer-side Ed25519 cryptographic signing for Vision OS manifest.sha256.

SECURITY BOUNDARY:
- Private key (`vision-signing-private.pem`) lives ONLY on the maintainer build host.
  It MUST NEVER be committed to Git or packaged into the ISO / runtime filesystem.
- Only the public key (`/usr/share/vision/manifest.pub.pem` or compiled trust root)
  ships inside the read-only OS image.
- Note: Without UEFI Secure Boot + dm-verity, an attacker with offline physical disk
  access or compromised root can still replace BOTH the public key and the manifest.
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import typer
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

sign_app = typer.Typer(name="vision-sign", help="Maintainer Ed25519 manifest signing tool.", no_args_is_help=True)


def generate_keypair(private_out: Path, public_out: Path) -> tuple[Path, Path]:
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()

    private_out.parent.mkdir(parents=True, exist_ok=True)
    public_out.parent.mkdir(parents=True, exist_ok=True)

    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_out.write_bytes(priv_pem)
    public_out.write_bytes(pub_pem)
    if os.name != "nt":
        os.chmod(private_out, 0o600)
        os.chmod(public_out, 0o644)
    return private_out, public_out


def sign_manifest(manifest_path: Path, private_key_path: Path, sig_out: Path | None = None) -> Path:
    data = manifest_path.read_bytes()
    priv = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise TypeError("Signing key must be an Ed25519 private key.")
    signature = priv.sign(data)
    target = sig_out or manifest_path.with_suffix(manifest_path.suffix + ".sig")
    target.write_text(base64.b64encode(signature).decode("ascii") + "\n", encoding="ascii")
    return target


def verify_manifest_signature(manifest_path: Path, sig_path: Path, public_key_path: Path) -> tuple[bool, str]:
    if not manifest_path.is_file():
        return False, "manifest_missing"
    if not sig_path.is_file():
        return False, "signature_missing"
    if not public_key_path.is_file():
        return False, "public_key_missing"
    try:
        pub = serialization.load_pem_public_key(public_key_path.read_bytes())
        if not isinstance(pub, Ed25519PublicKey):
            return False, "invalid_public_key_type"
        sig_bytes = base64.b64decode(sig_path.read_text(encoding="ascii").strip(), validate=True)
        pub.verify(sig_bytes, manifest_path.read_bytes())
        return True, "ok"
    except InvalidSignature:
        return False, "invalid_signature"
    except Exception as exc:
        return False, f"signature_error:{type(exc).__name__}"


@sign_app.command()
def keygen(
    private_out: Path = typer.Option(..., "--private-out", help="Output path for maintainer private key (KEEP SECRET)"),
    public_out: Path = typer.Option(..., "--public-out", help="Output path for public key bundled into ISO"),
) -> None:
    """Generate a new Ed25519 maintainer signing keypair."""
    generate_keypair(private_out, public_out)
    typer.echo(f"Generated Ed25519 keypair.\n  PRIVATE (DO NOT COMMIT / DO NOT PUT IN ISO): {private_out}\n  PUBLIC: {public_out}")


@sign_app.command()
def sign(
    manifest: Path = typer.Argument(..., help="Path to manifest.sha256"),
    private_key: Path = typer.Option(..., "--private-key", help="Ed25519 private key PEM"),
    out: Path | None = typer.Option(None, "--out", help="Output signature path (.sig)"),
) -> None:
    """Sign manifest.sha256 with the maintainer Ed25519 private key."""
    sig = sign_manifest(manifest, private_key, out)
    typer.echo(f"Signed manifest -> {sig}")


@sign_app.command()
def verify(
    manifest: Path = typer.Argument(..., help="Path to manifest.sha256"),
    sig: Path = typer.Option(..., "--sig", help="Path to manifest.sha256.sig"),
    public_key: Path = typer.Option(..., "--public-key", help="Ed25519 public key PEM"),
) -> None:
    """Verify an Ed25519 manifest signature."""
    ok, reason = verify_manifest_signature(manifest, sig, public_key)
    typer.echo(f"Signature valid: {ok} ({reason})")
    if not ok:
        sys.exit(1)
