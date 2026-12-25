"""User-space file operations (sealed OS pack paths & symlinks guarded)."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

from .registry import ToolContext, ToolRegistry

MAX_READ_BYTES = 64 * 1024
MAX_WRITE_BYTES = 256 * 1024
MAX_SEARCH_DEPTH = 6
SKIP_WALK_PREFIXES = ("/proc", "/sys", "/dev", "/run")


def _raw_user_path(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(raw)))


def _resolve_user_path(raw: str) -> Path:
    return _raw_user_path(raw).resolve()


def _file_list(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = _resolve_user_path(str(args.get("path", "~")))
    if not path.is_dir():
        return {"ok": False, "error": f"Directory not found: {path}"}
    entries = []
    for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:200]:
        try:
            stat = item.lstat()
            entries.append(
                {
                    "name": item.name,
                    "type": "symlink" if item.is_symlink() else ("dir" if item.is_dir() else "file"),
                    "size_bytes": 0 if item.is_dir() else stat.st_size,
                }
            )
        except OSError:
            continue
    return {"ok": True, "path": str(path), "entries": entries}


def _file_search(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    root = _resolve_user_path(str(args.get("path", "~")))
    query = str(args.get("query", "")).lower().strip()
    if not root.is_dir() or not query:
        return {"ok": False, "error": "Provide a valid directory path and non-empty query."}
    root_depth = len(root.parts)
    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        dp_posix = dp.as_posix()
        if any(dp_posix == p or dp_posix.startswith(p + "/") for p in SKIP_WALK_PREFIXES):
            dirnames[:] = []
            continue
        if len(dp.parts) - root_depth >= MAX_SEARCH_DEPTH:
            dirnames[:] = []
        for fname in filenames:
            if query in fname.lower():
                matches.append(str(dp / fname))
                if len(matches) >= 50:
                    return {"ok": True, "matches": matches, "truncated": True}
    return {"ok": True, "matches": matches, "truncated": False}


def _file_read(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = _resolve_user_path(str(args.get("path", "")))
    if not path.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    # Read only the promised amount; slicing read_bytes() loads the entire file.
    with path.open("rb") as handle:
        data = handle.read(MAX_READ_BYTES + 1)
    truncated = len(data) > MAX_READ_BYTES
    data = data[:MAX_READ_BYTES]
    return {
        "ok": True,
        "path": str(path),
        "content": data.decode("utf-8", errors="replace"),
        "truncated": truncated,
    }


def _file_write(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_path = _raw_user_path(str(args.get("path", "")))
    if raw_path.is_symlink():
        return {"ok": False, "error": "Refusing to write through a symbolic link."}
    content = str(args.get("content", ""))
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        return {"ok": False, "error": f"Write payload exceeds max size ({MAX_WRITE_BYTES} bytes)."}
    path = raw_path.resolve()
    append = bool(args.get("append", False))
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with path.open(mode, encoding="utf-8") as fh:
        fh.write(content)
    return {"ok": True, "path": str(path), "bytes_written": len(encoded), "append": append}


def _file_copy(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_dst = _raw_user_path(str(args.get("destination", "")))
    if raw_dst.is_symlink():
        return {"ok": False, "error": "Refusing to copy onto a symbolic link."}
    src = _resolve_user_path(str(args.get("source", "")))
    dst = raw_dst.resolve()
    if not src.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
    else:
        shutil.copy2(src, dst)
    return {"ok": True, "source": str(src), "destination": str(dst)}


def _file_move(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_src = _raw_user_path(str(args.get("source", "")))
    raw_dst = _raw_user_path(str(args.get("destination", "")))
    if raw_src.is_symlink() or raw_dst.is_symlink():
        return {"ok": False, "error": "Refusing to move symbolic links."}
    src = raw_src.resolve()
    dst = raw_dst.resolve()
    if not src.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {"ok": True, "source": str(src), "destination": str(dst)}


def _file_delete(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_path = _raw_user_path(str(args.get("path", "")))
    if raw_path.is_symlink():
        return {"ok": False, "error": "Refusing to delete through a symbolic link."}
    path = raw_path.resolve()
    if not path.exists():
        return {"ok": False, "error": f"Path not found: {path}"}
    trash_dir = Path.home() / ".local" / "share" / "Trash" / "files"
    trash_dir.mkdir(parents=True, exist_ok=True)
    target = trash_dir / path.name
    if target.exists():
        target = trash_dir / f"{path.stem}_{int(time.time())}{path.suffix}"
    shutil.move(str(path), str(target))
    return {"ok": True, "moved_to_trash": str(target)}


def register(reg: ToolRegistry) -> None:
    reg.register(
        "file_list",
        "List files and subdirectories in a folder.",
        {"type": "object", "properties": {"path": {"type": "string", "maxLength": 1024}}},
        _file_list,
    )
    reg.register(
        "file_search",
        "Search filenames under a directory.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "maxLength": 1024},
                "query": {"type": "string", "minLength": 1, "maxLength": 256},
            },
            "required": ["query"],
        },
        _file_search,
    )
    reg.register(
        "file_read",
        "Read up to 64 KB of a text file.",
        {
            "type": "object",
            "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 1024}},
            "required": ["path"],
        },
        _file_read,
    )
    reg.register(
        "file_write",
        "Write or append text to a file (requires confirmation).",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                "content": {"type": "string", "maxLength": MAX_WRITE_BYTES},
                "append": {"type": "boolean"},
            },
            "required": ["path", "content"],
        },
        _file_write,
    )
    reg.register(
        "file_copy",
        "Copy a file or directory to a destination.",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string", "minLength": 1, "maxLength": 1024},
                "destination": {"type": "string", "minLength": 1, "maxLength": 1024},
            },
            "required": ["source", "destination"],
        },
        _file_copy,
    )
    reg.register(
        "file_move",
        "Move or rename a file or directory (requires confirmation).",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string", "minLength": 1, "maxLength": 1024},
                "destination": {"type": "string", "minLength": 1, "maxLength": 1024},
            },
            "required": ["source", "destination"],
        },
        _file_move,
    )
    reg.register(
        "file_delete",
        "Move a file or directory to Trash (requires confirmation).",
        {
            "type": "object",
            "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 1024}},
            "required": ["path"],
        },
        _file_delete,
    )
