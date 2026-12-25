"""Broker-scoped personal workspace access. Never runs a user shell.

Walk the local user's home via directory descriptors with NOFOLLOW, not by
re-opening an untrusted resolved path. Hidden paths, special files and
credential containers are out of scope. Existing file modifications remain
subject to the sealed policy and an explicit approval in the core.
"""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from .tools.files import MAX_READ_BYTES, MAX_WRITE_BYTES, _file_read

WORKSPACE_TOOLS = frozenset({"file_list", "file_search", "file_read", "file_write"})
_SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".keystore"}
_MAX_DOCUMENT = 25 * 1024 * 1024


def _visible(name: str) -> bool:
    return bool(name and not name.startswith(".") and name not in {"..", "."}
                and Path(name).suffix.lower() not in _SENSITIVE_SUFFIXES
                and name.lower() not in {"id_rsa", "id_ed25519", "credentials", "secrets",
                                        "credentials.json", "secrets.json", "passwords.txt"})


def _relative_path(home: Path, raw: str) -> tuple[str, ...]:
    if raw == "~":
        raw = str(home)
    elif raw.startswith("~/"):
        raw = str(home / raw[2:])
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Use an absolute path or ~/ under the active user's home.")
    parts = path.relative_to(home).parts
    if not all(_visible(part) for part in parts):
        raise ValueError("Hidden or sensitive paths are outside the workspace.")
    return parts


def _directory(parent: int, name: str) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _owned_regular(fd: int) -> os.stat_result:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise ValueError("Only regular, single-link files owned by the desktop user are supported.")
    return info


def _scan(fd: int, parts: tuple[str, ...], query: str | None, home: Path) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    matches: list[str] = []
    visited = 0
    truncated = False

    def walk(current: int, relative: tuple[str, ...], depth: int) -> None:
        nonlocal visited, truncated
        if depth > 6:
            truncated = True
            return
        with os.scandir(current) as iterator:
            for item in iterator:
                visited += 1
                if visited > 5000 or len(matches) >= 50 or len(entries) >= 200:
                    truncated = True
                    return
                if not _visible(item.name):
                    continue
                try:
                    info = item.stat(follow_symlinks=False)
                    if info.st_uid != os.getuid():
                        continue
                    is_dir = stat.S_ISDIR(info.st_mode)
                    is_file = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    if not (is_dir or is_file):
                        continue
                    if query is None:
                        entries.append({"name": item.name, "type": "dir" if is_dir else "file",
                                        "size_bytes": 0 if is_dir else info.st_size})
                    elif is_dir:
                        child = _directory(current, item.name)
                        try:
                            walk(child, (*relative, item.name), depth + 1)
                        finally:
                            os.close(child)
                    elif query in item.name.lower():
                        matches.append(str(home.joinpath(*relative, item.name)))
                except OSError:
                    continue

    walk(fd, parts, 0)
    return {"ok": True, "path": str(home.joinpath(*parts)), "truncated": truncated,
            **({"entries": entries} if query is None else {"matches": matches})}


def execute_workspace(operation: str, arguments: dict[str, Any], *, home: Path | None = None) -> dict[str, Any]:
    """Execute typed workspace operations after core schema/policy validation."""
    home = (home or Path.home()).resolve()
    current = None
    try:
        if operation not in WORKSPACE_TOOLS:
            raise ValueError("Unsupported workspace operation.")
        raw = arguments.get("path", "~")
        if not isinstance(raw, str):
            raise ValueError("Invalid path.")
        parts = _relative_path(home, raw)
        current = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        is_directory = operation in {"file_list", "file_search"}
        for part in parts if is_directory else parts[:-1]:
            child = _directory(current, part)
            os.close(current)
            current = child
        if is_directory:
            query = str(arguments.get("query", "")).strip().lower() if operation == "file_search" else None
            if query == "":
                raise ValueError("Search query is required.")
            return _scan(current, parts, query, home)
        if not parts:
            raise ValueError("A regular file path is required.")
        name = parts[-1]
        path = str(home.joinpath(*parts))
        if operation == "file_write":
            # Existing files are deliberately not overwritten in the broker.
            # New file creation is still confirmation-gated by the core.
            if arguments.get("append"):
                raise ValueError("Appending to an existing personal file is not supported by this broker.")
            content = str(arguments.get("content", "")).encode("utf-8")
            if len(content) > MAX_WRITE_BYTES:
                raise ValueError("Write payload exceeds the limit.")
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=current)
            with os.fdopen(fd, "wb") as out:
                out.write(content)
            return {"ok": True, "path": path, "bytes_written": len(content), "append": False}
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
        with os.fdopen(fd, "rb") as source:
            info = _owned_regular(source.fileno())
            suffix = Path(name).suffix.lower()
            if suffix in {".docx", ".pdf"}:
                if info.st_size > _MAX_DOCUMENT:
                    raise ValueError("Document exceeds extraction limit.")
                # Copy bounded bytes from the already-open file; parsers never
                # dereference another path supplied by the model or document.
                with tempfile.TemporaryDirectory(prefix="vision-workspace-") as directory:
                    target = Path(directory) / ("document" + suffix)
                    data = source.read(_MAX_DOCUMENT + 1)
                    if len(data) > _MAX_DOCUMENT:
                        raise ValueError("Document exceeds extraction limit.")
                    target.write_bytes(data)
                    result = _file_read({"path": str(target)}, None)
                    if result.get("ok"):
                        result["path"] = path
                    return result
            data = source.read(MAX_READ_BYTES + 1)
            return {"ok": True, "path": path, "content": data[:MAX_READ_BYTES].decode("utf-8", "replace"),
                    "truncated": len(data) > MAX_READ_BYTES}
    except (OSError, ValueError, RuntimeError):
        return {"ok": False, "error": "Workspace operation unavailable: check path, permissions, existing file or workspace scope."}
    finally:
        if current is not None:
            os.close(current)
