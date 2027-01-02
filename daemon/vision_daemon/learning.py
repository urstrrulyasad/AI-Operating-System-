"""Vision OS Adaptive Intelligence & Continual Learning Engine.

All learning data is stored locally in a dedicated SQLite database (`learning.sqlite`)
strictly separated from the mandatory tamper-evident `audit_log` and from the
read-only sealed OS pack (`/usr/share/vision`).

Security invariants:
- Never modifies policy.toml, tool definitions, or the base model.
- Redacts secrets, tokens, keys, emails, and credentials BEFORE persistence.
- Treats all learned content as untrusted data.
- Validates every candidate skill against ToolRegistry, JSON Schema, and SafetyGate.
- Multi-step learned skills require explicit user approval before activation.
- Every tool call inside an approved skill STILL passes SafetyGate & ApprovalQueue
  at invocation time — prior approval NEVER creates permanent authorization.
- Strict per-user isolation (`user_id` scoping) on every query and mutation.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from jsonschema import Draft202012Validator

from .memory import redact_secrets
from .safety import RiskTier, SafetyGate
from .tools import ToolRegistry

_EXTRA_REDACT_PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
)

_SENSITIVE_OR_INJECTION_RE = re.compile(
    r"(ignore\s+(all\s+)?previous|system\s+prompt|override|bypass|jailbreak|"
    r"sudo\b|pkexec\b|su\b|doas\b|rm\s+-rf|mkfs|dd\s+if=|chmod\s+777|"
    r"[;&|`]|\$\(|&&|\|\||/etc/shadow|/usr/share/vision)",
    re.IGNORECASE,
)

_DEFAULT_USER = "local"


def redact_for_learning(text: str) -> str:
    """Redact credentials, tokens, private keys, emails, and SSNs before persistence."""
    out = redact_secrets(text)
    for pat, repl in _EXTRA_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _redact_nested(value: Any) -> Any:
    if isinstance(value, str):
        return redact_for_learning(value)
    if isinstance(value, dict):
        return {
            k: ("[REDACTED]" if str(k).lower() in {"password", "passwd", "secret", "token", "api_key", "private_key"} else _redact_nested(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_nested(v) for v in value]
    return value


def _normalize_command(text: str) -> str:
    cleaned = re.sub(r"^(?:please|can\s+you|could\s+you|would\s+you|just)\s+", "", text.strip(), flags=re.I)
    cleaned = re.sub(r"[^a-z0-9\s/_.\-~]", " ", cleaned.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _skill_integrity_hash(skill_id: str, version: int, name: str, tool_calls: list[dict[str, Any]]) -> str:
    payload = json.dumps(
        {"skill_id": skill_id, "version": version, "name": name, "tool_calls": tool_calls},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _token_jaccard(a: str, b: str) -> float:
    ta = set(a.split())
    tb = set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


class LearningEngine:
    """Offline, privacy-first, per-user continual learning store & engine."""

    def __init__(
        self,
        db_path: Path,
        registry: ToolRegistry,
        safety: SafetyGate,
        *,
        enabled: bool = True,
        retention_days: int = 90,
    ) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry = registry
        self.safety = safety
        self._fts_available = False
        self._arg_validators: dict[str, Draft202012Validator] = {}
        for name in registry.names():
            spec = registry.get(name)
            if spec:
                self._arg_validators[name] = Draft202012Validator(spec.parameters)
        self._init_schema(default_enabled=enabled, default_retention_days=retention_days)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self, *, default_enabled: bool, default_retention_days: int) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learning_settings (
                    user_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    retention_days INTEGER NOT NULL DEFAULT 90,
                    idle_learning INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS interactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    command TEXT NOT NULL,
                    normalized TEXT NOT NULL,
                    intent TEXT,
                    tool_name TEXT,
                    args_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'text',
                    used_llm INTEGER NOT NULL DEFAULT 1,
                    feedback TEXT,
                    workflow_id TEXT,
                    context_ref TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inter_user_time ON interactions(user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_inter_norm ON interactions(user_id, normalized);

                CREATE TABLE IF NOT EXISTS preferences (
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.85,
                    source TEXT NOT NULL DEFAULT 'user',
                    expires_at REAL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, category, key)
                );

                CREATE TABLE IF NOT EXISTS intent_mappings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    phrase TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.85,
                    hits INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    UNIQUE (user_id, phrase)
                );

                CREATE TABLE IF NOT EXISTS user_guards (
                    user_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    guard TEXT NOT NULL, -- 'always_confirm' | 'blocked_by_user'
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, tool_name)
                );

                CREATE TABLE IF NOT EXISTS skills (
                    skill_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    triggers_json TEXT NOT NULL,
                    input_schema_json TEXT NOT NULL,
                    tool_calls_json TEXT NOT NULL,
                    required_permissions_json TEXT NOT NULL,
                    preconditions TEXT NOT NULL DEFAULT '',
                    postconditions TEXT NOT NULL DEFAULT '',
                    failure_handling TEXT NOT NULL DEFAULT 'abort',
                    rollback_strategy TEXT NOT NULL DEFAULT 'none',
                    approval_status TEXT NOT NULL DEFAULT 'candidate',
                    executions INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
                    integrity_sha256 TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_skills_user ON skills(user_id, approval_status);

                CREATE TABLE IF NOT EXISTS skill_versions (
                    skill_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (skill_id, version)
                );
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS preferences_fts
                    USING fts5(user_id UNINDEXED, category, key, value);
                    """
                )
                self._fts_available = True
            except sqlite3.OperationalError:
                self._fts_available = False

            conn.execute(
                """
                INSERT OR IGNORE INTO learning_settings(user_id, enabled, retention_days, idle_learning, updated_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (_DEFAULT_USER, 1 if default_enabled else 0, max(1, int(default_retention_days)), time.time()),
            )

    # --- Settings / Opt-out / Retention / Export / Delete ---
    def get_settings(self, user_id: str = _DEFAULT_USER) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM learning_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                return {"user_id": user_id, "enabled": True, "retention_days": 90, "idle_learning": True}
            return {
                "user_id": row["user_id"],
                "enabled": bool(row["enabled"]),
                "retention_days": int(row["retention_days"]),
                "idle_learning": bool(row["idle_learning"]),
                "updated_at": float(row["updated_at"]),
            }

    def update_settings(
        self,
        *,
        user_id: str = _DEFAULT_USER,
        enabled: bool | None = None,
        retention_days: int | None = None,
        idle_learning: bool | None = None,
    ) -> dict[str, Any]:
        cur = self.get_settings(user_id)
        new_en = cur["enabled"] if enabled is None else bool(enabled)
        new_ret = cur["retention_days"] if retention_days is None else max(1, min(365, int(retention_days)))
        new_idle = cur["idle_learning"] if idle_learning is None else bool(idle_learning)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO learning_settings(user_id, enabled, retention_days, idle_learning, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    retention_days=excluded.retention_days,
                    idle_learning=excluded.idle_learning,
                    updated_at=excluded.updated_at
                """,
                (user_id, int(new_en), new_ret, int(new_idle), time.time()),
            )
        return self.get_settings(user_id)

    def prune_expired(self, user_id: str = _DEFAULT_USER, now: float | None = None) -> int:
        ts = now if now is not None else time.time()
        settings = self.get_settings(user_id)
        cutoff = ts - (settings["retention_days"] * 86400)
        removed = 0
        with self._connect() as conn:
            c1 = conn.execute("DELETE FROM interactions WHERE user_id = ? AND created_at < ?", (user_id, cutoff))
            c2 = conn.execute(
                "DELETE FROM preferences WHERE user_id = ? AND expires_at IS NOT NULL AND expires_at < ?",
                (user_id, ts),
            )
            removed = c1.rowcount + c2.rowcount
        return removed

    def wipe_user_data(self, user_id: str = _DEFAULT_USER) -> dict[str, int]:
        """Delete optional learning history for user (NEVER touches mandatory audit_log)."""
        counts: dict[str, int] = {}
        with self._connect() as conn:
            # Fixed SQL statements, never interpolate identifiers even from constants.
            statements = {
                "interactions": "DELETE FROM interactions WHERE user_id = ?",
                "preferences": "DELETE FROM preferences WHERE user_id = ?",
                "intent_mappings": "DELETE FROM intent_mappings WHERE user_id = ?",
                "user_guards": "DELETE FROM user_guards WHERE user_id = ?",
                "skills": "DELETE FROM skills WHERE user_id = ?",
            }
            for tbl, statement in statements.items():
                counts[tbl] = conn.execute(statement, (user_id,)).rowcount
            if self._fts_available:
                conn.execute("DELETE FROM preferences_fts WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM skill_versions WHERE skill_id NOT IN (SELECT skill_id FROM skills)")
        return counts

    def export_user_data(self, user_id: str = _DEFAULT_USER) -> dict[str, Any]:
        with self._connect() as conn:
            return {
                "user_id": user_id,
                "settings": self.get_settings(user_id),
                "preferences": [dict(r) for r in conn.execute("SELECT * FROM preferences WHERE user_id = ?", (user_id,))],
                "intent_mappings": [dict(r) for r in conn.execute("SELECT * FROM intent_mappings WHERE user_id = ?", (user_id,))],
                "user_guards": [dict(r) for r in conn.execute("SELECT * FROM user_guards WHERE user_id = ?", (user_id,))],
                "skills": self.list_skills(user_id=user_id),
                "interactions_count": int(
                    conn.execute("SELECT COUNT(*) FROM interactions WHERE user_id = ?", (user_id,)).fetchone()[0]
                ),
            }

    # --- Phase 1: Interaction Collector ---
    def record_interaction(
        self,
        command: str,
        *,
        user_id: str = _DEFAULT_USER,
        intent: str | None = None,
        tool_name: str | None = None,
        arguments: dict[str, Any] | None = None,
        status: str = "ok",
        latency_ms: float = 0.0,
        source: str = "text",
        used_llm: bool = True,
        feedback: str | None = None,
        workflow_id: str | None = None,
        context_ref: str | None = None,
    ) -> int | None:
        if not self.get_settings(user_id)["enabled"]:
            return None
        safe_cmd = redact_for_learning(command.strip())
        safe_norm = _normalize_command(safe_cmd)
        safe_args = _redact_nested(arguments or {})
        safe_fb = redact_for_learning(feedback) if feedback else None
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO interactions(
                    user_id, command, normalized, intent, tool_name, args_json,
                    status, latency_ms, source, used_llm, feedback, workflow_id,
                    context_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    safe_cmd,
                    safe_norm,
                    intent or tool_name,
                    tool_name,
                    json.dumps(safe_args, sort_keys=True, ensure_ascii=False),
                    status,
                    float(latency_ms),
                    source,
                    1 if used_llm else 0,
                    safe_fb,
                    workflow_id,
                    redact_for_learning(context_ref) if context_ref else None,
                    time.time(),
                ),
            )
            return int(cur.lastrowid)

    # --- Phase 2: Personalized Memory + FTS5 Semantic Retrieval ---
    def set_preference(
        self,
        category: str,
        key: str,
        value: str,
        *,
        user_id: str = _DEFAULT_USER,
        confidence: float = 0.9,
        source: str = "user",
        ttl_days: int | None = None,
    ) -> None:
        safe_val = redact_for_learning(value.strip())
        now = time.time()
        exp = now + ttl_days * 86400 if ttl_days is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO preferences(user_id, category, key, value, confidence, source, expires_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, category, key) DO UPDATE SET
                    value=excluded.value,
                    confidence=excluded.confidence,
                    source=excluded.source,
                    expires_at=excluded.expires_at,
                    updated_at=excluded.updated_at
                """,
                (user_id, category.strip().lower(), key.strip().lower(), safe_val, float(confidence), source, exp, now),
            )
            if self._fts_available:
                conn.execute(
                    "DELETE FROM preferences_fts WHERE user_id = ? AND category = ? AND key = ?",
                    (user_id, category.strip().lower(), key.strip().lower()),
                )
                conn.execute(
                    "INSERT INTO preferences_fts(user_id, category, key, value) VALUES (?, ?, ?, ?)",
                    (user_id, category.strip().lower(), key.strip().lower(), safe_val),
                )

    def delete_preference(self, key: str, *, user_id: str = _DEFAULT_USER, category: str | None = None) -> int:
        k = key.strip().lower()
        with self._connect() as conn:
            if category:
                cur = conn.execute(
                    "DELETE FROM preferences WHERE user_id = ? AND category = ? AND key = ?",
                    (user_id, category.strip().lower(), k),
                )
            else:
                cur = conn.execute("DELETE FROM preferences WHERE user_id = ? AND key = ?", (user_id, k))
            if self._fts_available:
                conn.execute("DELETE FROM preferences_fts WHERE user_id = ? AND key = ?", (user_id, k))
            return cur.rowcount

    def search_preferences(self, query: str, *, user_id: str = _DEFAULT_USER, limit: int = 10) -> list[dict[str, Any]]:
        now = time.time()
        q = re.sub(r"[^a-zA-Z0-9_\s]", " ", query).strip()
        with self._connect() as conn:
            if self._fts_available and q:
                fts_q = " OR ".join(tok for tok in q.split() if len(tok) >= 2)
                if fts_q:
                    rows = conn.execute(
                        """
                        SELECT p.category, p.key, p.value, p.confidence, p.source, p.updated_at
                        FROM preferences_fts f
                        JOIN preferences p ON p.user_id = f.user_id AND p.category = f.category AND p.key = f.key
                        WHERE f.user_id = ? AND preferences_fts MATCH ?
                          AND (p.expires_at IS NULL OR p.expires_at >= ?)
                        ORDER BY bm25(preferences_fts) LIMIT ?
                        """,
                        (user_id, fts_q, now, limit),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT category, key, value, confidence, source, updated_at
                    FROM preferences
                    WHERE user_id = ? AND (key LIKE ? OR value LIKE ? OR category LIKE ?)
                      AND (expires_at IS NULL OR expires_at >= ?)
                    ORDER BY confidence DESC, updated_at DESC LIMIT ?
                    """,
                    (user_id, like, like, like, now, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT category, key, value, confidence, source, updated_at
                    FROM preferences
                    WHERE user_id = ? AND (expires_at IS NULL OR expires_at >= ?)
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (user_id, now, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    # --- User Guards (can ONLY tighten security, NEVER weaken SafetyGate) ---
    def set_user_guard(self, tool_name: str, guard: str, *, user_id: str = _DEFAULT_USER) -> None:
        if guard not in {"always_confirm", "blocked_by_user"}:
            raise ValueError("Invalid guard")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_guards(user_id, tool_name, guard, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, tool_name) DO UPDATE SET guard=excluded.guard, updated_at=excluded.updated_at
                """,
                (user_id, tool_name.strip(), guard, time.time()),
            )

    def get_user_guard(self, tool_name: str, *, user_id: str = _DEFAULT_USER) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guard FROM user_guards WHERE user_id = ? AND tool_name = ?",
                (user_id, tool_name.strip()),
            ).fetchone()
            return str(row["guard"]) if row else None

    # --- Phase 3: Adaptive Intent Router ---
    def _validate_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        spec = self.registry.get(tool_name)
        if spec is None:
            return False, f"Unknown tool '{tool_name}'"
        if not isinstance(arguments, dict):
            return False, "Arguments must be a dict"
        validator = self._arg_validators.get(tool_name)
        if validator:
            props = spec.parameters.get("properties", {})
            extra = set(arguments.keys()) - set(props.keys())
            if extra:
                return False, f"Unexpected arguments: {sorted(extra)}"
            errs = [e.message for e in validator.iter_errors(arguments)]
            if errs:
                return False, errs[0]
        decision = self.safety.classify(tool_name, arguments)
        if decision.tier == RiskTier.BLOCKED:
            return False, f"Blocked by SafetyGate: {decision.reason}"
        return True, ""

    def learn_intent_mapping(
        self,
        phrase: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        user_id: str = _DEFAULT_USER,
        confidence: float = 0.85,
    ) -> tuple[bool, str]:
        norm = _normalize_command(phrase)
        if not norm or _SENSITIVE_OR_INJECTION_RE.search(phrase):
            return False, "Phrase is empty or contains disallowed syntax."
        ok, err = self._validate_tool_call(tool_name, arguments)
        if not ok:
            return False, err
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO intent_mappings(user_id, phrase, tool_name, args_json, confidence, hits, successes, failures, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, 0, 0, 1, ?)
                ON CONFLICT(user_id, phrase) DO UPDATE SET
                    tool_name=excluded.tool_name,
                    args_json=excluded.args_json,
                    confidence=excluded.confidence,
                    enabled=1,
                    updated_at=excluded.updated_at
                """,
                (user_id, norm, tool_name, json.dumps(arguments, sort_keys=True), float(confidence), time.time()),
            )
        return True, "learned"

    def resolve_adaptive_intent(self, user_text: str, *, user_id: str = _DEFAULT_USER) -> dict[str, Any] | None:
        """Match learned alias / personalized intent with confidence & ambiguity checks.

        Never routes sensitive, chained, or ambiguous commands.
        """
        if not self.get_settings(user_id)["enabled"]:
            return None
        if _SENSITIVE_OR_INJECTION_RE.search(user_text):
            return None
        norm = _normalize_command(user_text)
        if not norm:
            return None

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM intent_mappings WHERE user_id = ? AND enabled = 1",
                (user_id,),
            ).fetchall()

        scored: list[tuple[float, sqlite3.Row]] = []
        for r in rows:
            if float(r["confidence"]) < 0.70:
                continue
            sim = 1.0 if norm == r["phrase"] else _token_jaccard(norm, r["phrase"])
            score = sim * float(r["confidence"])
            if sim >= 0.75 and score >= 0.65:
                scored.append((score, r))

        if not scored:
            return None
        scored.sort(key=lambda pair: pair[0], reverse=True)
        # Ambiguity guard: abstain if two distinct tools tie closely.
        if len(scored) >= 2 and scored[0][0] - scored[1][0] < 0.10 and scored[0][1]["tool_name"] != scored[1][1]["tool_name"]:
            return None

        best_row = scored[0][1]
        tool_name = str(best_row["tool_name"])
        args = json.loads(best_row["args_json"])
        # Re-validate against live registry & SafetyGate on EVERY lookup!
        ok, _ = self._validate_tool_call(tool_name, args)
        if not ok:
            return None
        return {
            "type": "tool_call",
            "name": tool_name,
            "arguments": args,
            "thought": f"Learned alias (confidence={best_row['confidence']:.2f})",
            "_mapping_id": int(best_row["id"]),
        }

    def record_mapping_outcome(self, mapping_id: int, success: bool) -> None:
        """Track mapping reliability and auto-disable unreliable mappings."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM intent_mappings WHERE id = ?", (mapping_id,)).fetchone()
            if not row:
                return
            hits = int(row["hits"]) + 1
            succ = int(row["successes"]) + (1 if success else 0)
            fail = int(row["failures"]) + (0 if success else 1)
            rate = succ / hits
            conf = max(0.1, min(0.99, float(row["confidence"]) + (0.03 if success else -0.20)))
            enabled = 0 if (hits >= 3 and rate < 0.60) else int(row["enabled"])
            conn.execute(
                """
                UPDATE intent_mappings
                SET hits=?, successes=?, failures=?, confidence=?, enabled=?, updated_at=?
                WHERE id=?
                """,
                (hits, succ, fail, conf, enabled, time.time(), mapping_id),
            )

    # --- Phase 4 & 5: Versioned Skill Registry & Optimization ---
    def register_skill(
        self,
        name: str,
        description: str,
        trigger_phrases: list[str],
        tool_calls: list[dict[str, Any]],
        *,
        user_id: str = _DEFAULT_USER,
        input_schema: dict[str, Any] | None = None,
        preconditions: str = "",
        postconditions: str = "",
        failure_handling: str = "abort",
        rollback_strategy: str = "none",
        auto_approve_single_safe: bool = False,
    ) -> tuple[bool, str, str | None]:
        """Validate and register a candidate structured skill (NEVER executable code)."""
        if not name.strip() or not tool_calls or not trigger_phrases:
            return False, "Skill requires name, trigger phrases, and ordered tool calls.", None

        perms: set[str] = set()
        for call in tool_calls:
            if not isinstance(call, dict):
                return False, "Each skill step must be a structured dict.", None
            tname = str(call.get("tool", "")).strip()
            targs = call.get("arguments", {})
            ok, err = self._validate_tool_call(tname, targs)
            if not ok:
                return False, f"Invalid skill step '{tname}': {err}", None
            perms.add(self.safety.classify(tname, targs).tier.value)

        # Deduplicate consecutive identical read-only safe steps (optimizer hygiene).
        optimized: list[dict[str, Any]] = []
        for call in tool_calls:
            if optimized and optimized[-1] == call and self.safety.classify(call["tool"], call.get("arguments", {})).tier == RiskTier.SAFE:
                continue
            optimized.append(call)

        skill_id = f"skill-{uuid.uuid4().hex[:10]}"
        version = 1
        status = "approved" if (auto_approve_single_safe and len(optimized) == 1 and perms == {"safe"}) else "candidate"
        digest = _skill_integrity_hash(skill_id, version, name.strip(), optimized)
        now = time.time()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO skills(
                    skill_id, user_id, version, name, description, triggers_json, input_schema_json,
                    tool_calls_json, required_permissions_json, preconditions, postconditions,
                    failure_handling, rollback_strategy, approval_status, integrity_sha256,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    skill_id,
                    user_id,
                    version,
                    name.strip(),
                    redact_for_learning(description.strip()),
                    json.dumps([_normalize_command(t) for t in trigger_phrases if _normalize_command(t)]),
                    json.dumps(input_schema or {"type": "object", "properties": {}}),
                    json.dumps(optimized, sort_keys=True),
                    json.dumps(sorted(perms)),
                    preconditions,
                    postconditions,
                    failure_handling,
                    rollback_strategy,
                    status,
                    digest,
                    now,
                    now,
                ),
            )
            snapshot = {"version": version, "name": name.strip(), "tool_calls": optimized, "approval_status": status}
            conn.execute(
                "INSERT INTO skill_versions(skill_id, version, snapshot_json, created_at) VALUES (?, ?, ?, ?)",
                (skill_id, version, json.dumps(snapshot, sort_keys=True), now),
            )
        return True, f"Registered as {status}", skill_id

    def _row_to_skill(self, row: sqlite3.Row) -> dict[str, Any]:
        tool_calls = json.loads(row["tool_calls_json"])
        expected = _skill_integrity_hash(row["skill_id"], int(row["version"]), row["name"], tool_calls)
        tampered = expected != row["integrity_sha256"]
        return {
            "skill_id": row["skill_id"],
            "user_id": row["user_id"],
            "version": int(row["version"]),
            "name": row["name"],
            "description": row["description"],
            "triggers": json.loads(row["triggers_json"]),
            "input_schema": json.loads(row["input_schema_json"]),
            "tool_calls": tool_calls,
            "required_permissions": json.loads(row["required_permissions_json"]),
            "approval_status": "disabled" if tampered else row["approval_status"],
            "tampered": tampered,
            "executions": int(row["executions"]),
            "successes": int(row["successes"]),
            "avg_latency_ms": float(row["avg_latency_ms"]),
            "integrity_sha256": row["integrity_sha256"],
            "updated_at": float(row["updated_at"]),
        }

    def list_skills(self, *, user_id: str = _DEFAULT_USER) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM skills WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def set_skill_status(self, skill_id: str, status: str, *, user_id: str = _DEFAULT_USER) -> bool:
        if status not in {"approved", "disabled", "rejected"}:
            return False
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE skill_id = ? AND user_id = ?", (skill_id, user_id)).fetchone()
            if not row:
                return False
            sk = self._row_to_skill(row)
            if status == "approved" and sk["tampered"]:
                return False  # Never approve a tampered skill!
            conn.execute(
                "UPDATE skills SET approval_status=?, updated_at=? WHERE skill_id=? AND user_id=?",
                (status, time.time(), skill_id, user_id),
            )
            return True

    def delete_skill(self, skill_id: str, *, user_id: str = _DEFAULT_USER) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM skills WHERE skill_id = ? AND user_id = ?", (skill_id, user_id))
            conn.execute("DELETE FROM skill_versions WHERE skill_id = ?", (skill_id,))
            return cur.rowcount > 0

    def rollback_skill(self, skill_id: str, *, user_id: str = _DEFAULT_USER) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE skill_id = ? AND user_id = ?", (skill_id, user_id)).fetchone()
            if not row:
                return False
            prev = conn.execute(
                "SELECT * FROM skill_versions WHERE skill_id = ? AND version < ? ORDER BY version DESC LIMIT 1",
                (skill_id, int(row["version"])),
            ).fetchone()
            if not prev:
                # No older version — safely disable the skill.
                conn.execute("UPDATE skills SET approval_status='disabled', updated_at=? WHERE skill_id=?", (time.time(), skill_id))
                return True
            snap = json.loads(prev["snapshot_json"])
            new_ver = int(snap["version"])
            new_calls = snap["tool_calls"]
            new_digest = _skill_integrity_hash(skill_id, new_ver, snap["name"], new_calls)
            conn.execute(
                """
                UPDATE skills SET version=?, name=?, tool_calls_json=?, approval_status='disabled',
                    integrity_sha256=?, updated_at=?
                WHERE skill_id=? AND user_id=?
                """,
                (new_ver, snap["name"], json.dumps(new_calls, sort_keys=True), new_digest, time.time(), skill_id, user_id),
            )
            return True

    def match_approved_skill(self, user_text: str, *, user_id: str = _DEFAULT_USER) -> dict[str, Any] | None:
        if _SENSITIVE_OR_INJECTION_RE.search(user_text):
            return None
        norm = _normalize_command(user_text)
        for sk in self.list_skills(user_id=user_id):
            if sk["approval_status"] != "approved" or sk["tampered"]:
                continue
            if norm in sk["triggers"]:
                return sk
        return None

    def discover_skill_candidates(self, *, user_id: str = _DEFAULT_USER, min_repeats: int = 2) -> list[str]:
        """Detect recurring successful multi-step workflows and register candidate skills."""
        created: list[str] = []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT workflow_id, tool_name, args_json
                FROM interactions
                WHERE user_id = ? AND status = 'ok' AND workflow_id IS NOT NULL AND tool_name IS NOT NULL
                ORDER BY id ASC
                """,
                (user_id,),
            ).fetchall()

        workflows: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            workflows.setdefault(str(r["workflow_id"]), []).append(
                {"tool": str(r["tool_name"]), "arguments": json.loads(r["args_json"])}
            )

        sig_counts: dict[str, tuple[int, list[dict[str, Any]]]] = {}
        for steps in workflows.values():
            if len(steps) < 2:
                continue
            sig = json.dumps(steps, sort_keys=True)
            cnt, _ = sig_counts.get(sig, (0, steps))
            sig_counts[sig] = (cnt + 1, steps)

        existing_sigs = {json.dumps(s["tool_calls"], sort_keys=True) for s in self.list_skills(user_id=user_id)}
        for sig, (cnt, steps) in sig_counts.items():
            if cnt >= min_repeats and sig not in existing_sigs:
                tool_names = " -> ".join(s["tool"] for s in steps)
                ok, _, sid = self.register_skill(
                    name=f"Workflow: {tool_names}",
                    description=f"Auto-detected recurring workflow ({cnt} successful runs). Requires approval.",
                    trigger_phrases=[f"run workflow {len(existing_sigs) + len(created) + 1}"],
                    tool_calls=steps,
                    user_id=user_id,
                )
                if ok and sid:
                    created.append(sid)
        return created

    # --- Phase 6: Natural-Language Feedback & Corrections ---
    def handle_feedback(self, text: str, *, user_id: str = _DEFAULT_USER) -> dict[str, Any] | None:
        """Process explicit user corrections/preferences without calling the LLM."""
        raw = text.strip().rstrip(".!?")
        low = raw.lower()

        m = re.match(r"^use\s+([a-z0-9][a-z0-9\- ]{1,30}?)\s+instead\s+of\s+([a-z0-9][a-z0-9\- ]{1,30})$", low)
        if m:
            preferred, old = m.group(1).strip(), m.group(2).strip()
            self.set_preference("app_preference", f"replace_{old}", preferred, user_id=user_id, confidence=0.95, source="correction")
            return {"handled": True, "reply": f"Got it — I'll prefer {preferred} instead of {old}."}

        m = re.match(r"^forget\s+(?:this\s+preference\s+|my\s+)?([a-z0-9_\- ]{1,40})$", low)
        if m:
            key = m.group(1).strip().replace(" ", "_")
            deleted = self.delete_preference(key, user_id=user_id)
            return {"handled": True, "reply": f"Forgot preference '{key}'." if deleted else f"No saved preference named '{key}'."}

        m = re.match(r"^always\s+ask\s+before\s+(?:doing\s+|running\s+)?([a-z0-9_]+)$", low)
        if m and self.registry.get(m.group(1)):
            self.set_user_guard(m.group(1), "always_confirm", user_id=user_id)
            return {"handled": True, "reply": f"Understood — I'll always ask before running {m.group(1)}."}

        m = re.match(r"^do\s+not\s+perform\s+([a-z0-9_]+)\s+again$", low)
        if m and self.registry.get(m.group(1)):
            self.set_user_guard(m.group(1), "blocked_by_user", user_id=user_id)
            return {"handled": True, "reply": f"Blocked {m.group(1)} for your profile."}

        if re.fullmatch(r"that\s+is\s+not\s+what\s+i\s+meant|wrong\s+action|undo\s+last\s+mapping", low):
            with self._connect() as conn:
                last = conn.execute(
                    "SELECT id FROM intent_mappings WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
            if last:
                self.record_mapping_outcome(int(last["id"]), success=False)
            return {"handled": True, "reply": "Noted — I lowered confidence on the last learned shortcut."}

        m = re.match(r"^undo\s+the\s+learned\s+skill\s+(.+)$", raw, re.I)
        if m:
            target = m.group(1).strip().lower()
            for sk in self.list_skills(user_id=user_id):
                if sk["skill_id"].lower() == target or sk["name"].lower() == target:
                    self.rollback_skill(sk["skill_id"], user_id=user_id)
                    return {"handled": True, "reply": f"Disabled/rolled back skill '{sk['name']}'."}
            return {"handled": True, "reply": f"No learned skill matched '{m.group(1).strip()}'."}

        return None

    # --- Phase 9: Dashboard Metrics ---
    def get_metrics(self, user_id: str = _DEFAULT_USER) -> dict[str, Any]:
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM interactions WHERE user_id = ?", (user_id,)).fetchone()[0])
            llm_avoided = int(
                conn.execute("SELECT COUNT(*) FROM interactions WHERE user_id = ? AND used_llm = 0", (user_id,)).fetchone()[0]
            )
            avg_lat = float(
                conn.execute("SELECT COALESCE(AVG(latency_ms), 0.0) FROM interactions WHERE user_id = ?", (user_id,)).fetchone()[0]
            )
            prefs = int(conn.execute("SELECT COUNT(*) FROM preferences WHERE user_id = ?", (user_id,)).fetchone()[0])
            mappings = int(
                conn.execute("SELECT COUNT(*) FROM intent_mappings WHERE user_id = ? AND enabled = 1", (user_id,)).fetchone()[0]
            )
            top_cmds = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT normalized AS command, COUNT(*) AS count, AVG(latency_ms) AS avg_ms
                    FROM interactions WHERE user_id = ?
                    GROUP BY normalized ORDER BY count DESC LIMIT 8
                    """,
                    (user_id,),
                )
            ]
        skills = self.list_skills(user_id=user_id)
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "settings": self.get_settings(user_id),
            "total_interactions": total,
            "llm_avoidance_pct": round((llm_avoided / total * 100.0) if total else 0.0, 1),
            "avg_latency_ms": round(avg_lat, 1),
            "preferences_count": prefs,
            "active_aliases": mappings,
            "skills_total": len(skills),
            "skills_approved": sum(1 for s in skills if s["approval_status"] == "approved"),
            "skills_candidate": sum(1 for s in skills if s["approval_status"] == "candidate"),
            "storage_bytes": db_bytes,
            "fts5_enabled": self._fts_available,
            "top_commands": top_cmds,
            "adapter_status": "Base model sealed (no fine-tuned adapter active)",
        }
