"""3-Tier Safety Gate & Cryptographically Bound Approval Queue for Vision OS.

Enforces immutable OS pack protection, symlink resolution, shell-injection
defense, session-bound approvals, expiration checks, and at-most-once execution
in code (never trusting the LLM alone).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import tomllib
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class RiskTier(str, Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class SafetyDecision:
    tier: RiskTier
    reason: str
    tool_name: str
    preview: str


def canonical_args_digest(tool_name: str, arguments: dict[str, Any], session_id: str) -> str:
    """Bind an approval uniquely to (session_id, tool_name, canonical arguments)."""
    payload = json.dumps(
        {"session_id": session_id, "tool_name": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class PendingApproval:
    approval_id: str
    session_id: str
    tool_name: str
    arguments: dict[str, Any]
    binding_hash: str
    preview: str
    reason: str
    created_at: float
    expires_at: float
    status: str = "pending"  # pending | approved | denied | timeout | cancelled
    executed: bool = False
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "session_id": self.session_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "binding_hash": self.binding_hash[:16],
            "preview": self.preview,
            "reason": self.reason,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "executed": self.executed,
        }


DEFAULT_IMMUTABLE_PREFIXES = (
    "/usr/share/vision",
    "/etc/vision",
    "/etc/systemd/system/vision-",
    "/boot/efi",
    "/boot/grub",
    "/dev/sd",
    "/dev/nvme",
    "/dev/vd",
    "/dev/loop",
)

# Extra hard-blocked shell escalation / obfuscation patterns beyond policy.toml.
EXTRA_BLOCKED_SHELL_REGEXES = (
    r"\b(sudo|su|pkexec|doas)\b",
    r"\bbase64\b.*(-d|--decode)",
    r"\beval\s+",
    r"\b(python|python3|perl|ruby|node)\b.*\s-(c|e)\b",
    r"\bfind\b.*-delete\b",
    r"\b(apt|apt-get|dpkg|pip|pip3)\b\s+(install|remove|purge|uninstall)\b",
    r"/usr/share/ult\*|/etc/ult\*",
)

MUTATING_FILE_TOOLS = frozenset({"file_write", "file_move", "file_delete"})
READ_FILE_TOOLS = frozenset({"file_read", "file_list", "file_search"})


class SafetyGate:
    """Evaluates every tool call against sealed policy.toml and manages bound approvals."""

    def __init__(self, policy_path: str | Path, confirm_timeout_seconds: int = 60) -> None:
        self.policy_path = Path(policy_path)
        self.confirm_timeout_seconds = confirm_timeout_seconds
        self._immutable_prefixes: tuple[str, ...] = DEFAULT_IMMUTABLE_PREFIXES
        self._blocked_patterns: tuple[re.Pattern[str], ...] = ()
        self._safe_shell_prefixes: tuple[str, ...] = ()
        self._tool_tiers: dict[str, RiskTier] = {}
        self._default_shell_tier: RiskTier = RiskTier.CONFIRM
        self._max_command_length: int = 2048
        self._pending: dict[str, PendingApproval] = {}
        self._used_ids: set[str] = set()
        self._load_policy()

    def _load_policy(self) -> None:
        raw: dict[str, Any] = {}
        if self.policy_path.is_file():
            with self.policy_path.open("rb") as fh:
                raw = tomllib.load(fh)

        general = raw.get("general", {})
        self._default_shell_tier = RiskTier(general.get("default_shell_tier", "confirm"))
        self.confirm_timeout_seconds = int(
            general.get("confirm_timeout_seconds", self.confirm_timeout_seconds)
        )
        self._max_command_length = int(general.get("max_command_length", 2048))

        imm = raw.get("immutable_paths", {}).get("prefixes")
        if imm:
            self._immutable_prefixes = tuple(str(p).rstrip("/") for p in imm)

        patterns = list(raw.get("blocked_shell_patterns", {}).get("patterns", []))
        patterns.extend(EXTRA_BLOCKED_SHELL_REGEXES)
        self._blocked_patterns = tuple(re.compile(p, re.IGNORECASE) for p in patterns)

        safe_prefixes = raw.get("safe_shell_prefixes", {}).get("prefixes", [])
        self._safe_shell_prefixes = tuple(str(p).strip() for p in safe_prefixes)

        tiers = raw.get("tool_tiers", {})
        self._tool_tiers = {k: RiskTier(v) for k, v in tiers.items()}

    def _normalize_path_str(self, raw_path: str) -> str:
        text = raw_path.strip().replace("\\", "/")
        parts: list[str] = []
        absolute = text.startswith("/")
        for token in text.split("/"):
            if token in ("", "."):
                continue
            if token == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(token)
        return (("/" if absolute else "") + "/".join(parts)).lower()

    def _candidate_paths(self, raw_path: str) -> list[str]:
        """Inspect both lexical path AND resolved symlink realpath."""
        candidates = [self._normalize_path_str(raw_path)]
        try:
            expanded = os.path.expandvars(os.path.expanduser(raw_path))
            real = os.path.realpath(expanded)
            candidates.append(self._normalize_path_str(real))
        except Exception:
            pass
        return candidates

    def _hits_immutable_path(self, raw_path: str) -> str | None:
        for norm in self._candidate_paths(raw_path):
            for prefix in self._immutable_prefixes:
                p = prefix.rstrip("/").lower()
                if p.endswith("-"):
                    if norm.startswith(p):
                        return prefix
                elif norm == p or norm.startswith(p + "/"):
                    return prefix
        return None

    def _build_preview(self, tool_name: str, arguments: dict[str, Any]) -> str:
        if tool_name == "shell_exec":
            return f"$ {arguments.get('command', '')}"
        args_str = ", ".join(f"{k}={v!r}" for k, v in sorted(arguments.items()))
        return f"{tool_name}({args_str})"

    def _is_boundary_prefix(self, cmd_lower: str, prefix_lower: str) -> bool:
        return cmd_lower == prefix_lower or cmd_lower.startswith(prefix_lower + " ")

    def classify(self, tool_name: str, arguments: dict[str, Any]) -> SafetyDecision:
        preview = self._build_preview(tool_name, arguments)

        # 0. Default-deny unknown tools explicitly!
        if tool_name not in self._tool_tiers:
            return SafetyDecision(
                RiskTier.BLOCKED,
                f"Unknown or unregistered tool '{tool_name}' denied by default-deny policy.",
                tool_name,
                preview,
            )

        # 1. Hard-block mutation of immutable OS pack paths (including symlink targets!).
        if tool_name in MUTATING_FILE_TOOLS:
            for key in ("path", "source", "destination", "target"):
                val = arguments.get(key)
                if isinstance(val, str):
                    hit = self._hits_immutable_path(val)
                    if hit:
                        return SafetyDecision(
                            RiskTier.BLOCKED,
                            f"Path resolves into sealed immutable region '{hit}'.",
                            tool_name,
                            preview,
                        )

        # 2. Block file_copy destination inside sealed immutable region & require confirm for model/key artifacts.
        if tool_name == "file_copy":
            dest = arguments.get("destination")
            src = arguments.get("source")
            if isinstance(dest, str):
                hit = self._hits_immutable_path(dest)
                if hit:
                    return SafetyDecision(
                        RiskTier.BLOCKED,
                        f"Cannot copy into sealed immutable region '{hit}'.",
                        tool_name,
                        preview,
                    )
            for p in (src, dest):
                if isinstance(p, str) and p.lower().strip().endswith((".gguf", ".onnx", ".sig", ".pem", ".key")):
                    return SafetyDecision(
                        RiskTier.CONFIRM,
                        "Copying model weights or cryptographic artifacts requires user confirmation.",
                        tool_name,
                        preview,
                    )

        # 3. Shell command policy checks.
        if tool_name == "shell_exec":
            cmd = str(arguments.get("command", "")).strip()
            if not cmd:
                return SafetyDecision(RiskTier.BLOCKED, "Empty command.", tool_name, preview)
            if len(cmd) > self._max_command_length:
                return SafetyDecision(
                    RiskTier.BLOCKED,
                    f"Command exceeds max length ({self._max_command_length}).",
                    tool_name,
                    preview,
                )

            cmd_lower = cmd.lower().replace("\\", "/")
            for pat in self._blocked_patterns:
                if pat.search(cmd):
                    return SafetyDecision(
                        RiskTier.BLOCKED,
                        f"Matched hard-blocked safety pattern: {pat.pattern}",
                        tool_name,
                        preview,
                    )

            has_chaining = any(op in cmd for op in (";", "&&", "||", "`", "$(", "|", ">", "<", "\n", "\r", "\x00"))
            has_expansion = "$" in cmd or "%" in cmd
            is_read_only_cmd = (not has_chaining) and (not has_expansion) and any(
                self._is_boundary_prefix(cmd_lower, pfx.lower()) for pfx in self._safe_shell_prefixes
            )

            # Reject any shell reference to sealed paths unless strictly boundary-matched read-only command.
            has_write_op = any(
                tok in cmd_lower
                for tok in ("rm ", "mv ", "cp ", "chmod ", "chown ", "sed -i", "dd ", "truncate ", "ln ", "tee ")
            )
            for prefix in self._immutable_prefixes:
                if prefix.lower() in cmd_lower and (not is_read_only_cmd or has_write_op):
                    return SafetyDecision(
                        RiskTier.BLOCKED,
                        f"Shell command attempts to modify or interfere with sealed path '{prefix}'.",
                        tool_name,
                        preview,
                    )

            if is_read_only_cmd and ".." not in cmd_lower:
                return SafetyDecision(
                    RiskTier.SAFE,
                    "Allowlisted read-only command.",
                    tool_name,
                    preview,
                )

            return SafetyDecision(
                self._default_shell_tier,
                "Shell command requires interactive user confirmation.",
                tool_name,
                preview,
            )

        tier = self._tool_tiers[tool_name]
        reason = (
            "Safe read/user-level action."
            if tier == RiskTier.SAFE
            else "Action modifies system state and requires confirmation."
        )
        return SafetyDecision(tier, reason, tool_name, preview)

    def create_approval(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        decision: SafetyDecision,
        *,
        session_id: str = "default",
    ) -> PendingApproval:
        now = time.time()
        approval_id = uuid.uuid4().hex[:12]
        binding = canonical_args_digest(tool_name, arguments, session_id)
        pending = PendingApproval(
            approval_id=approval_id,
            session_id=session_id,
            tool_name=tool_name,
            arguments=json.loads(json.dumps(arguments)),  # Snapshot immutable copy
            binding_hash=binding,
            preview=decision.preview,
            reason=decision.reason,
            created_at=now,
            expires_at=now + self.confirm_timeout_seconds,
        )
        self._pending[approval_id] = pending
        return pending

    async def wait_for_approval(self, pending: PendingApproval) -> str:
        remaining = max(0.05, pending.expires_at - time.time())
        try:
            await asyncio.wait_for(pending._event.wait(), timeout=remaining)
            if pending.status == "approved" and time.time() > pending.expires_at:
                pending.status = "timeout"
            return pending.status
        except asyncio.TimeoutError:
            pending.status = "timeout"
            return "timeout"
        finally:
            self._pending.pop(pending.approval_id, None)
            self._used_ids.add(pending.approval_id)
            if len(self._used_ids) > 2000:
                self._used_ids.clear()

    def resolve_approval(
        self,
        approval_id: str,
        approved: bool,
        *,
        session_id: str | None = None,
        source: str = "hud",
    ) -> PendingApproval | None:
        # Voice can NEVER silently approve confirm-tier actions!
        if approved and source == "voice":
            return None
        if approval_id in self._used_ids:
            return None
        pending = self._pending.get(approval_id)
        if not pending or pending.status != "pending":
            return None
        if time.time() > pending.expires_at:
            pending.status = "timeout"
            pending._event.set()
            return None
        if session_id is not None and pending.session_id != session_id:
            return None
        pending.status = "approved" if approved else "denied"
        pending._event.set()
        return pending

    def consume_for_execution(self, pending: PendingApproval, tool_name: str, arguments: dict[str, Any]) -> bool:
        """Verify binding hash and guarantee at-most-once execution."""
        if pending.status != "approved" or pending.executed:
            return False
        if time.time() > pending.expires_at:
            return False
        expected = canonical_args_digest(tool_name, arguments, pending.session_id)
        if expected != pending.binding_hash:
            return False
        pending.executed = True
        return True

    def cancel_session_approvals(self, session_id: str) -> int:
        cancelled = 0
        for p in list(self._pending.values()):
            if p.session_id == session_id and p.status == "pending":
                p.status = "cancelled"
                p._event.set()
                cancelled += 1
        return cancelled

    def list_pending(self, session_id: str | None = None) -> list[dict[str, Any]]:
        now = time.time()
        return [
            p.to_dict()
            for p in self._pending.values()
            if p.status == "pending" and p.expires_at > now and (session_id is None or p.session_id == session_id)
        ]
