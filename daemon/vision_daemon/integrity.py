"""SHA-256 integrity manifest generator & fail-closed boot verifier.

Verifies the sealed OS pack under `/usr/share/vision/` (LLM weights, voice models,
policy, prompts, schemas, model.toml, HUD static bundle) before `vision-llm` or
`vision-daemon` accepts any request.

Security note: SHA-256 checksums + read-only SquashFS + root:root 0444 stop
runtime tampering by normal users and the LLM. They do NOT protect against an
offline attacker with physical disk access or a compromised root user unless
paired with UEFI Secure Boot and signed dm-verity SquashFS (see THREAT_MODEL.md).
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming reads to stay light on 8 GB RAM
IGNORED_MANIFEST_NAMES = frozenset({"manifest.sha256", "manifest.sha256.sig", "manifest.pub.pem"})


@dataclass(frozen=True)
class FileCheckResult:
    rel_path: str
    expected: str
    actual: str | None
    ok: bool
    reason: str = ""


@dataclass(frozen=True)
class IntegrityReport:
    verified: bool
    enforced: bool
    manifest_path: str
    manifest_hash: str
    checked_count: int
    failures: tuple[FileCheckResult, ...] = field(default_factory=tuple)
    model_sha256_short: str = "unverified"
    mode: str = "sealed"

    def to_dict(self) -> dict:
        return {
            "verified": self.verified,
            "enforced": self.enforced,
            "manifest_path": self.manifest_path,
            "manifest_hash": self.manifest_hash[:12] if self.manifest_hash else "",
            "checked_count": self.checked_count,
            "model_sha256_short": self.model_sha256_short,
            "mode": self.mode,
            "failures": [
                {
                    "path": f.rel_path,
                    "expected": f.expected[:12],
                    "actual": f.actual[:12] if f.actual else None,
                    "reason": f.reason,
                }
                for f in self.failures
            ],
        }


def _open_nofollow(path: Path):
    """Open a regular file refusing symlinks on POSIX (reduces TOCTOU races)."""
    if hasattr(os, "O_NOFOLLOW") and os.name != "nt":
        flags = os.O_RDONLY | os.O_NOFOLLOW
        fd = os.open(str(path), flags)
        return os.fdopen(fd, "rb")
    return path.open("rb")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with _open_nofollow(path) as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def generate_manifest(base_dir: Path, files: Iterable[Path], output_path: Path) -> Path:
    """Create a deterministic sorted SHA-256 manifest relative to `base_dir`."""
    entries: dict[str, str] = {}
    base_resolved = base_dir.resolve()
    for file_path in files:
        if file_path.is_symlink():
            raise ValueError(f"Refusing to hash symlink in sealed pack: {file_path}")
        resolved = file_path.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Cannot hash missing file: {resolved}")
        rel = unicodedata.normalize("NFC", resolved.relative_to(base_resolved).as_posix())
        if rel in entries:
            raise ValueError(f"Duplicate manifest entry detected: {rel}")
        entries[rel] = sha256_file(resolved)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{entries[rel]}  {rel}" for rel in sorted(entries)]
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def _is_hex64(value: str) -> bool:
    return len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def parse_manifest(manifest_path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for raw_line in manifest_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed manifest line: {raw_line!r}")
        digest = parts[0].lower()
        if not _is_hex64(digest):
            raise ValueError(f"Invalid SHA-256 hex digest: {parts[0]!r}")
        rel_path = parts[1].strip()
        if rel_path.startswith("./"):
            rel_path = rel_path[2:]
        entries.append((digest, rel_path))
    return entries


def verify_manifest(
    manifest_path: Path,
    base_dir: Path | None = None,
    *,
    enforce: bool = True,
    check_extra: bool = True,
    public_key_path: Path | None = None,
    require_signature: bool = False,
) -> IntegrityReport:
    """Verify every entry in `manifest_path` using streaming SHA-256.

    Also enforces:
    - No duplicate or Unicode-colliding entries
    - No absolute paths or `..` traversal
    - No symlinks or POSIX hard links (`st_nlink > 1`)
    - No unexpected unmanifested files inside `base_dir` (when `check_extra=True`)
    """
    resolved_manifest = manifest_path.resolve()
    root = (base_dir or resolved_manifest.parent).resolve()

    if not resolved_manifest.is_file() or manifest_path.is_symlink():
        if not enforce and not manifest_path.is_symlink():
            return IntegrityReport(
                verified=True,
                enforced=False,
                manifest_path=str(manifest_path),
                manifest_hash="",
                checked_count=0,
                failures=(),
                model_sha256_short="dev-mode",
                mode="dev-unsealed",
            )
        reason = "symlink_forbidden" if manifest_path.is_symlink() else "manifest_missing"
        return IntegrityReport(
            verified=False,
            enforced=True,
            manifest_path=str(manifest_path),
            manifest_hash="",
            checked_count=0,
            failures=(FileCheckResult(str(manifest_path), "<manifest>", None, False, reason),),
            model_sha256_short="missing",
            mode="sealed",
        )

    manifest_hash = sha256_file(resolved_manifest)

    # Ed25519 signature verification before trusting any manifest digest.
    sig_path = manifest_path.with_suffix(manifest_path.suffix + ".sig")
    pub_path = public_key_path or (root / "manifest.pub.pem")
    if require_signature or pub_path.is_file() or sig_path.is_file():
        from .signing import verify_manifest_signature

        sig_ok, sig_reason = verify_manifest_signature(resolved_manifest, sig_path, pub_path)
        if not sig_ok:
            return IntegrityReport(
                verified=False,
                enforced=enforce,
                manifest_path=str(manifest_path),
                manifest_hash=manifest_hash,
                checked_count=0,
                failures=(FileCheckResult(str(sig_path), "<valid Ed25519 sig>", None, False, sig_reason),),
                model_sha256_short="sig-invalid",
                mode="sealed-ed25519",
            )

    try:
        entries = parse_manifest(resolved_manifest)
    except ValueError as exc:
        return IntegrityReport(
            verified=False,
            enforced=enforce,
            manifest_path=str(manifest_path),
            manifest_hash=manifest_hash,
            checked_count=0,
            failures=(FileCheckResult(str(manifest_path), "<valid sha256 lines>", None, False, str(exc)),),
            model_sha256_short="invalid",
            mode="sealed",
        )

    if not entries:
        return IntegrityReport(
            verified=False,
            enforced=enforce,
            manifest_path=str(manifest_path),
            manifest_hash=manifest_hash,
            checked_count=0,
            failures=(FileCheckResult(str(manifest_path), "<non-empty manifest>", None, False, "manifest_empty"),),
            model_sha256_short="empty",
            mode="sealed",
        )

    failures: list[FileCheckResult] = []
    seen_nfc: set[str] = set()
    model_short = "unknown"

    for expected, rel_path in entries:
        # Reject absolute paths and backslashes explicitly before resolving.
        if rel_path.startswith("/") or rel_path.startswith("\\") or (len(rel_path) >= 2 and rel_path[1] == ":"):
            failures.append(FileCheckResult(rel_path, expected, None, False, "absolute_path_forbidden"))
            continue

        norm_rel = unicodedata.normalize("NFC", rel_path.replace("\\", "/"))
        if norm_rel in seen_nfc:
            failures.append(FileCheckResult(rel_path, expected, None, False, "duplicate_entry"))
            continue
        seen_nfc.add(norm_rel)

        raw_target = root / rel_path
        if raw_target.is_symlink():
            failures.append(FileCheckResult(rel_path, expected, None, False, "symlink_forbidden"))
            continue

        target = raw_target.resolve()
        try:
            target.relative_to(root)
        except ValueError:
            failures.append(FileCheckResult(rel_path, expected, None, False, "path_traversal"))
            continue

        if not target.exists():
            failures.append(FileCheckResult(rel_path, expected, None, False, "file_missing"))
            continue

        st = os.lstat(target)
        if not stat.S_ISREG(st.st_mode):
            failures.append(FileCheckResult(rel_path, expected, None, False, "not_regular_file"))
            continue

        if os.name != "nt" and st.st_nlink > 1:
            failures.append(FileCheckResult(rel_path, expected, None, False, "hardlink_forbidden"))
            continue

        try:
            actual = sha256_file(target)
        except OSError as exc:
            failures.append(FileCheckResult(rel_path, expected, None, False, f"read_error:{exc.errno}"))
            continue

        if actual != expected:
            failures.append(FileCheckResult(rel_path, expected, actual, False, "sha256_mismatch"))
        elif norm_rel.endswith(".gguf"):
            model_short = actual[:12]

    # Detect unexpected extra files or symlinks dropped into the sealed root.
    if check_extra and root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dp = Path(dirpath)
            for dname in dirnames:
                dpath = dp / dname
                if dpath.is_symlink():
                    rel = dpath.relative_to(root).as_posix()
                    failures.append(FileCheckResult(rel, "<no symlink>", None, False, "symlink_forbidden"))
            for fname in filenames:
                fpath = dp / fname
                rel = unicodedata.normalize("NFC", fpath.relative_to(root).as_posix())
                if rel in IGNORED_MANIFEST_NAMES:
                    continue
                if fpath.is_symlink():
                    failures.append(FileCheckResult(rel, "<no symlink>", None, False, "symlink_forbidden"))
                elif rel not in seen_nfc:
                    failures.append(FileCheckResult(rel, "<absent>", None, False, "unexpected_file"))

    verified = len(failures) == 0
    return IntegrityReport(
        verified=verified,
        enforced=enforce,
        manifest_path=str(manifest_path),
        manifest_hash=manifest_hash,
        checked_count=len(entries),
        failures=tuple(failures),
        model_sha256_short=model_short,
        mode="sealed" if enforce else "dev-unsealed",
    )


def cli_verify() -> None:
    """Systemd ExecStartPre entrypoint: exits non-zero on tamper detection."""
    from .config import load_config

    cfg = load_config()
    manifest = Path(cfg.integrity.manifest_file)
    report = verify_manifest(manifest, enforce=cfg.integrity.enforce)
    if report.verified:
        print(
            f"[vision-verify] OK ({report.checked_count} files verified, "
            f"model={report.model_sha256_short}, mode={report.mode})"
        )
        sys.exit(0)

    print("[vision-verify] INTEGRITY CHECK FAILED — refusing to start AI services!", file=sys.stderr)
    for fail in report.failures:
        print(
            f"  - {fail.rel_path}: {fail.reason} "
            f"(expected={fail.expected[:12]}, actual={(fail.actual or 'NONE')[:12]})",
            file=sys.stderr,
        )
    sys.exit(1)
