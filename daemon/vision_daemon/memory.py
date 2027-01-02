"""SQLite persistence for Vision OS memory, reminders, and hash-chained audit log."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .guardrails import strip_credentials

MAX_CONVERSATION_ROWS = 2000
MAX_AUDIT_ROWS = 10000

SECRET_REDACT_PATTERNS = (
    (re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*([^\s,'\"]+)"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[a-zA-Z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"\bsk-[a-zA-Z0-9]{16,}\b"), "[REDACTED_KEY]"),
)


def redact_secrets(text: str) -> str:
    out = text
    for pat, repl in SECRET_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return strip_credentials(out)


class VisionMemory:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.recovered_from_corruption = False
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        try:
            self._create_tables()
        except sqlite3.DatabaseError:
            # Back up corrupted DB instead of crash-looping the OS daemon.
            if self.db_path.exists():
                backup = self.db_path.with_suffix(f".corrupt-{int(time.time())}.bak")
                shutil.move(str(self.db_path), str(backup))
            for suf in ("-wal", "-shm"):
                p = Path(str(self.db_path) + suf)
                if p.exists():
                    p.unlink(missing_ok=True)
            self.recovered_from_corruption = True
            self._create_tables()

    def _create_tables(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_conv_session ON conversations(session_id, id);

                CREATE TABLE IF NOT EXISTS notes (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    fired_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_rem_due ON reminders(status, due_at);

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    event_type TEXT NOT NULL,
                    tool_name TEXT,
                    risk_tier TEXT,
                    decision TEXT,
                    payload_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                );
                """
            )

    def _redact_obj(self, value: Any) -> Any:
        if isinstance(value, str):
            return redact_secrets(value)
        if isinstance(value, dict):
            return {k: ("[REDACTED]" if str(k).lower() in {"password", "secret", "token", "api_key"} else self._redact_obj(v)) for k, v in value.items()}
        if isinstance(value, list):
            return [self._redact_obj(v) for v in value]
        return value

    # --- Conversations ---
    def add_message(self, session_id: str, role: str, content: str) -> int:
        safe_content = redact_secrets(content)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO conversations(session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, safe_content, time.time()),
            )
            conn.execute(
                """
                DELETE FROM conversations WHERE id NOT IN (
                    SELECT id FROM conversations ORDER BY id DESC LIMIT ?
                )
                """,
                (MAX_CONVERSATION_ROWS,),
            )
            return int(cur.lastrowid)

    def get_history(self, session_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, created_at
                FROM conversations
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- Notes / User Memory ---
    def save_note(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notes(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key.strip(), redact_secrets(value), time.time()),
            )

    def recall_note(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT key, value, updated_at FROM notes WHERE lower(key) = lower(?)",
                (key.strip(),),
            ).fetchone()
        return dict(row) if row else None

    def list_notes(self, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = conn.execute(
                    "SELECT key, value, updated_at FROM notes WHERE key LIKE ? OR value LIKE ? ORDER BY updated_at DESC LIMIT ?",
                    (like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT key, value, updated_at FROM notes ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # --- Reminders (with duplicate guard) ---
    def create_reminder(self, title: str, due_at: float) -> dict[str, Any]:
        clean_title = title.strip()
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending' AND lower(title) = lower(?) AND abs(due_at - ?) < 30
                LIMIT 1
                """,
                (clean_title, due_at),
            ).fetchone()
            if existing:
                return dict(existing)
            cur = conn.execute(
                "INSERT INTO reminders(title, due_at, status, created_at) VALUES (?, ?, 'pending', ?)",
                (clean_title, due_at, now),
            )
            rid = int(cur.lastrowid)
        return {"id": rid, "title": clean_title, "due_at": due_at, "status": "pending", "created_at": now}

    def list_reminders(self, status: str | None = "pending") -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM reminders ORDER BY due_at DESC LIMIT 100").fetchall()
        return [dict(r) for r in rows]

    def cancel_reminder(self, reminder_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            )
            return cur.rowcount > 0

    def pop_due_reminders(self, now: float | None = None) -> list[dict[str, Any]]:
        ts = now if now is not None else time.time()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? ORDER BY due_at ASC",
                (ts,),
            ).fetchall()
            due = [dict(r) for r in rows]
            if due:
                conn.executemany(
                    "UPDATE reminders SET status = 'fired', fired_at = ? WHERE id = ?",
                    [(ts, r["id"]) for r in due],
                )
        return due

    # --- Hash-chained Audit Log ---
    @staticmethod
    def _compute_entry_hash(
        prev_hash: str,
        ts: float,
        event_type: str,
        tool_name: str | None,
        risk_tier: str | None,
        decision: str | None,
        payload_json: str,
    ) -> str:
        raw = f"{prev_hash}|{ts:.6f}|{event_type}|{tool_name or ''}|{risk_tier or ''}|{decision or ''}|{payload_json}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def record_audit(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        tool_name: str | None = None,
        risk_tier: str | None = None,
        decision: str | None = None,
    ) -> dict[str, Any]:
        ts = time.time()
        safe_payload = self._redact_obj(payload)
        payload_json = json.dumps(safe_payload, sort_keys=True, ensure_ascii=False)
        with self._connect() as conn:
            prev_row = conn.execute(
                "SELECT entry_hash FROM audit_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = prev_row["entry_hash"] if prev_row else "0" * 64
            entry_hash = self._compute_entry_hash(
                prev_hash, ts, event_type, tool_name, risk_tier, decision, payload_json
            )
            cur = conn.execute(
                """
                INSERT INTO audit_log(ts, event_type, tool_name, risk_tier, decision, payload_json, prev_hash, entry_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, event_type, tool_name, risk_tier, decision, payload_json, prev_hash, entry_hash),
            )
            return {
                "id": int(cur.lastrowid),
                "ts": ts,
                "event_type": event_type,
                "tool_name": tool_name,
                "risk_tier": risk_tier,
                "decision": decision,
                "entry_hash": entry_hash[:12],
            }

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json"))
            results.append(d)
        return results

    def verify_audit_chain(self) -> tuple[bool, int]:
        """Verify cryptographic integrity of the audit log hash chain.

        Note: detects single-row edit, deletion, reordering, or truncation.
        Does NOT stop an attacker with write access to the SQLite file from
        rewriting the entire chain from row 1 unless anchors are exported off-box.
        """
        return self._verify_audit_rows(self._audit_rows())

    def _audit_rows(self) -> list[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM audit_log ORDER BY id ASC").fetchall()

    def _verify_audit_rows(self, rows: list[sqlite3.Row]) -> tuple[bool, int]:
        expected_prev = "0" * 64
        for r in rows:
            if r["prev_hash"] != expected_prev:
                return False, int(r["id"])
            recomputed = self._compute_entry_hash(
                r["prev_hash"],
                float(r["ts"]),
                r["event_type"],
                r["tool_name"],
                r["risk_tier"],
                r["decision"],
                r["payload_json"],
            )
            if recomputed != r["entry_hash"]:
                return False, int(r["id"])
            expected_prev = r["entry_hash"]
        return True, len(rows)

    def audit_snapshot(self, limit: int = 200) -> tuple[bool, int, list[dict[str, Any]]]:
        """Verify and return recent entries from the exact same row snapshot.

        A concurrent writer may append after this read. Those new rows belong
        to the next snapshot and must not be presented as already verified.
        """
        rows = self._audit_rows()
        valid, count = self._verify_audit_rows(rows)
        entries = []
        for row in reversed(rows[-max(1, min(200, limit)):]):
            item = dict(row)
            raw = item.pop("payload_json")
            try:
                item["payload"] = json.loads(raw)
            except (ValueError, TypeError, RecursionError):
                # A corrupt payload must not crash the status panel or expose
                # unparsed data. It cannot be described as a valid audit.
                valid = False
                item["payload"] = {"error": "Malformed audit payload"}
            entries.append(item)
        return valid, count, entries
