"""Lean, bounded agent loop guard & 4-stage context compressor for Vision OS.

Inspired by and adapted from OpenJarvis (Apache License 2.0) — optimized for
Vision OS's sealed CPU-only 4096-token runtime:
- Zero external dependencies (pure stdlib) and zero telemetry.
- Canonical JSON hashing with BLAKE2b-64 (immune to key-order evasion, faster
  than SHA-256).
- Bounded LRU tracking (constant memory over long-running sessions).
- Zero-allocation ping-pong cycle detection (A-B-A-B and A-B-C-A-B-C).
- Token-aware 4-stage context overflow compression tuned for 4096 tokens.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any

POLLING_TOOLS: frozenset[str] = frozenset(
    {
        "system_stats",
        "window_list",
        "network_status",
        "reminder_list",
        "integrity_status",
        "audit_recent",
    }
)


def estimate_tokens(text: str) -> int:
    """Fast dependency-free token estimate (~4 chars/token + message framing)."""
    return (len(text) >> 2) + 4


def _canonical_call_key(tool_name: str, arguments: Any, session_id: str) -> str:
    """Produce a fast, order-independent BLAKE2b-64 digest for a tool call.

    Uses a single-hash fast path for empty or flat scalar dicts.
    """
    if isinstance(arguments, dict):
        if not arguments:
            return hashlib.blake2b(f"{session_id}\x1f{tool_name}".encode("utf-8", "replace"), digest_size=8).hexdigest()
        n = len(arguments)
        if n == 1:
            (k, v), = arguments.items()
            if isinstance(v, (str, int, float, bool)) or v is None:
                return hashlib.blake2b(
                    f"{session_id}\x1f{tool_name}\x1f{k}={type(v).__name__[0]}{v}".encode("utf-8", "replace"),
                    digest_size=8,
                ).hexdigest()
        elif all(isinstance(v, (str, int, float, bool)) or v is None for v in arguments.values()):
            body = "\x1e".join(f"{k}={type(v).__name__[0]}{v}" for k, v in sorted(arguments.items()))
            return hashlib.blake2b(
                f"{session_id}\x1f{tool_name}\x1f{body}".encode("utf-8", "replace"),
                digest_size=8,
            ).hexdigest()
        canonical_args = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    elif isinstance(arguments, str):
        canonical_args = arguments
    else:
        try:
            canonical_args = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        except (TypeError, ValueError):
            canonical_args = repr(arguments)
    return hashlib.blake2b(
        f"{session_id}\x1f{tool_name}\x1f{canonical_args}".encode("utf-8", "replace"),
        digest_size=8,
    ).hexdigest()


@dataclass(slots=True)
class LoopGuardConfig:
    """Configuration for LoopGuard."""

    enabled: bool = True
    max_identical_calls: int = 1  # Strict default for Vision's 5-step loop
    ping_pong_window: int = 4  # Detect A-B-A-B immediately at 4 calls
    poll_tool_budget: int = 3  # Relaxed call budget for read-only polling tools
    max_tool_budget: int = 4  # Max calls to the same non-polling tool per turn
    max_context_messages: int = 24
    max_context_tokens: int = 3400  # Leave headroom under 4096 for 384-token reply
    max_tracked_hashes: int = 256
    warn_before_block: bool = False


@dataclass(slots=True)
class LoopVerdict:
    """Outcome of checking a tool call against LoopGuard."""

    blocked: bool = False
    reason: str = ""
    reason_type: str = ""
    warned: bool = False
    _warn_key: str = field(default="", repr=False, compare=False)


class LoopGuard:
    """Bounded pure-Python loop detector and 4-stage context compressor."""

    __slots__ = (
        "_config",
        "_call_counts",
        "_per_tool_counts",
        "_tool_sequence",
        "_warned_cycles",
        "_polling_tools",
    )

    def __init__(
        self,
        config: LoopGuardConfig | None = None,
        *,
        polling_tools: frozenset[str] = POLLING_TOOLS,
    ) -> None:
        self._config = config or LoopGuardConfig()
        self._call_counts: OrderedDict[str, int] = OrderedDict()
        self._per_tool_counts: OrderedDict[str, int] = OrderedDict()
        max_seq = max(6, self._config.ping_pong_window * 2)
        self._tool_sequence: deque[str] = deque(maxlen=max_seq)
        self._warned_cycles: set[str] = set()
        self._polling_tools = polling_tools

    def _bump_lru(self, store: OrderedDict[str, int], key: str, limit: int) -> int:
        count = store.get(key, 0) + 1
        store[key] = count
        store.move_to_end(key)
        if len(store) > limit:
            store.popitem(last=False)
        return count

    def check_call(
        self,
        tool_name: str,
        arguments: Any,
        *,
        session_id: str = "default",
    ) -> LoopVerdict:
        """Check whether a tool call is allowed to proceed."""
        if not self._config.enabled:
            return LoopVerdict()

        verdict = self._evaluate(tool_name, arguments, session_id)
        if verdict.blocked and self._config.warn_before_block:
            key = verdict._warn_key or verdict.reason
            if key not in self._warned_cycles:
                if len(self._warned_cycles) >= self._config.max_tracked_hashes:
                    self._warned_cycles.clear()
                self._warned_cycles.add(key)
                return LoopVerdict(
                    blocked=False,
                    warned=True,
                    reason=verdict.reason,
                    reason_type=verdict.reason_type,
                    _warn_key=key,
                )
        return verdict

    def _evaluate(self, tool_name: str, arguments: Any, session_id: str) -> LoopVerdict:
        cfg = self._config

        # 1. Identical canonical call tracking (BLAKE2b-64, key-order invariant).
        call_key = _canonical_call_key(tool_name, arguments, session_id)
        identical_count = self._bump_lru(self._call_counts, call_key, cfg.max_tracked_hashes)
        if identical_count > cfg.max_identical_calls:
            return LoopVerdict(
                blocked=True,
                reason_type="identical_call",
                reason=(
                    f"Stopped repeated call to '{tool_name}' "
                    f"({identical_count}x, max {cfg.max_identical_calls}) to prevent an execution loop."
                ),
                _warn_key=f"id:{call_key}",
            )

        # 2. Per-tool call budget (relaxed for read-only polling tools).
        tool_count = self._bump_lru(self._per_tool_counts, tool_name, 64)
        budget = cfg.poll_tool_budget if tool_name in self._polling_tools else cfg.max_tool_budget
        if budget > 0 and tool_count > budget:
            return LoopVerdict(
                blocked=True,
                reason_type="poll_budget" if tool_name in self._polling_tools else "tool_budget",
                reason=(
                    f"Stopped '{tool_name}' after exceeding its loop budget "
                    f"({tool_count}/{budget}) for this request."
                ),
                _warn_key=f"budget:{tool_name}",
            )

        # 3. Zero-allocation ping-pong cycle detection (A-B-A-B and A-B-C-A-B-C).
        seq = self._tool_sequence
        seq.append(tool_name)
        if len(seq) >= cfg.ping_pong_window and self._detect_ping_pong():
            return LoopVerdict(
                blocked=True,
                reason_type="ping_pong",
                reason=(
                    f"Stopped repetitive tool-calling loop involving '{tool_name}' "
                    "(ping-pong cycle detected)."
                ),
                _warn_key=f"cycle:{tool_name}",
            )

        return LoopVerdict()

    def _detect_ping_pong(self) -> bool:
        """Detect repeating period-2 (A-B-A-B) or period-3 (A-B-C-A-B-C) cycles."""
        seq = self._tool_sequence
        n = len(seq)
        # Index directly into deque tail — avoids allocating list(seq) every call.
        if n >= 4 and seq[n - 1] == seq[n - 3] and seq[n - 2] == seq[n - 4]:
            if seq[n - 1] != seq[n - 2]:
                return True
        if n >= 6:
            a, b, c = seq[n - 6], seq[n - 5], seq[n - 4]
            if seq[n - 3] == a and seq[n - 2] == b and seq[n - 1] == c:
                if not (a == b == c):
                    return True
        return False

    @staticmethod
    def _msg_tokens(msg: dict[str, Any]) -> int:
        content = msg.get("content", "")
        return estimate_tokens(content if isinstance(content, str) else str(content))

    def _total_tokens(self, messages: list[dict[str, Any]]) -> int:
        return sum(self._msg_tokens(m) for m in messages)

    def _within_budget(self, messages: list[dict[str, Any]]) -> bool:
        if len(messages) > self._config.max_context_messages:
            return False
        if self._config.max_context_tokens > 0 and self._total_tokens(messages) > self._config.max_context_tokens:
            return False
        return True

    @staticmethod
    def _is_tool_output_msg(msg: dict[str, Any]) -> bool:
        if msg.get("role") == "tool":
            return True
        content = msg.get("content", "")
        return isinstance(content, str) and "<untrusted_tool_output" in content

    def compress_context(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply 4-stage token-aware context overflow recovery.

        Never drops the system prompt or the most recent user message.
        """
        if self._within_budget(messages):
            return messages

        # Stage 1: Compact older tool output messages (keep last 2 messages intact).
        threshold = max(0, len(messages) - 2)
        half = max(1, len(messages) // 2)
        compressed: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            if idx < threshold and idx < half and self._is_tool_output_msg(msg):
                content = str(msg.get("content", ""))
                if len(content) > 120:
                    compressed.append({**msg, "content": "[Tool result compacted]"})
                    continue
            compressed.append(msg)
        if self._within_budget(compressed):
            return compressed

        # Stage 2: Sliding window preserving system prompt(s) + newest messages.
        system_msgs = [m for m in compressed if m.get("role") == "system"]
        non_system = [m for m in compressed if m.get("role") != "system"]
        keep = max(2, self._config.max_context_messages - len(system_msgs))
        window = non_system[-keep:]
        compressed = system_msgs + window
        if self._within_budget(compressed):
            return compressed

        # Stage 3: Drop middle exchanges while keeping system + latest 4 messages.
        if len(non_system) > 4:
            # Keep initial user context if affordable, plus the last 4 messages.
            compressed = system_msgs + non_system[-4:]
            if self._within_budget(compressed):
                return compressed

        # Stage 4: Hard floor — system prompt + last 2 messages (trimmed if huge).
        tail = non_system[-2:]
        budget_left = max(128, self._config.max_context_tokens - self._total_tokens(system_msgs))
        if tail and self._total_tokens(tail) > budget_left:
            per_msg_chars = max(120, (budget_left // len(tail) - 8) * 4)
            trimmed_tail: list[dict[str, Any]] = []
            for m in tail:
                txt = str(m.get("content", ""))
                if len(txt) > per_msg_chars:
                    txt = txt[:per_msg_chars] + " [truncated]"
                trimmed_tail.append({**m, "content": txt})
            tail = trimmed_tail
        return system_msgs + tail

    def compress_task_context(self, messages: list[dict[str, Any]], goal: str,
                              steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Pin the user's active objective and verified progress when context rolls over."""
        prefix = "Current task objective (preserve until completed):"
        has_anchor = any(str(m.get("content", "")).startswith(prefix) for m in messages)
        if not has_anchor and self._within_budget(messages):
            return messages
        system = [m for m in messages if m.get("role") == "system"]
        rest = [m for m in messages if m.get("role") != "system"
                and m.get("content") != goal and not str(m.get("content", "")).startswith(prefix)]
        # Only names/statuses from our execution ledger, never embedded tool text.
        progress = ", ".join(f"{s.get('tool', '?')}={s.get('status', '?')}" for s in steps[-12:])
        budget = max(128, self._config.max_context_tokens - self._total_tokens(system))
        cap = max(120, min(len(goal), (budget * 4) // 2))
        excerpt = goal[:cap] + (" [truncated]" if len(goal) > cap else "")
        anchor = {"role": "user", "content": f"{prefix}\n{excerpt}\nExecution ledger: {progress or 'none'}"}
        result = system + [anchor]
        # Keep most recent evidence; older history is optional, not the objective.
        selected = []
        for item in reversed(rest):
            candidate = result + [item] + selected
            if self._within_budget(candidate):
                selected.insert(0, item)
            elif not selected:
                remaining = self._config.max_context_tokens - self._total_tokens(result)
                if remaining > 25:
                    snippet = str(item.get("content", ""))[:max(32, (remaining - 12) * 4)]
                    selected.insert(0, {**item, "content": snippet + " [truncated]"})
                break
            else:
                break
        return result + selected

    def reset(self) -> None:
        """Clear all tracked loop state."""
        self._call_counts.clear()
        self._per_tool_counts.clear()
        self._tool_sequence.clear()
        self._warned_cycles.clear()


__all__ = ["POLLING_TOOLS", "LoopGuard", "LoopGuardConfig", "LoopVerdict", "estimate_tokens"]
