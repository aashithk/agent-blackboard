"""SQLite WAL blackboard core with hash-chained handoffs."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .models import (
    ApprovalError,
    GENESIS_HASH,
    JUDGE_GATED_ACTIONS,
    JudgeGateError,
    LeaseError,
    NotFoundError,
    RESTRICTED_ACTIONS,
    SCHEMA_VERSION,
    TaskAlreadyClaimedError,
    ThreadNotOpenError,
    USER_REVIEW,
    VALID_ACTIONS,
    ValidationError,
)
from .scrubber import DefaultRegexScrubber, Scrubber


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _format_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _require_finite(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} must be a finite number, not a boolean.")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a finite number.") from exc
    if not math.isfinite(num):
        raise ValidationError(f"{field_name} must be a finite number.")
    return num


def _message_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    payload = {
        "kind": "message",
        "prev_hash": prev_hash,
        "chain_seq": int(row["chain_seq"]),
        "thread_id": row["thread_id"],
        "turn_number": int(row["turn_number"]),
        "author": row["author"],
        "body": row["body"],
        "next_actor": row["next_actor"],
        "action_type": row["action_type"],
        "artifact_id": row["artifact_id"],
        "artifact_version": row["artifact_version"],
        "artifact_sha256": row["artifact_sha256"],
        "judge_verdict_id": row["judge_verdict_id"],
        "cost_usd": round(float(row["cost_usd"]), 8),
        "status_after": row["status_after"],
        "schema_version": row["schema_version"],
    }
    return _sha256_text(_canonical_json(payload))


def _verdict_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    reasons = row["reasons"] if "reasons" in row else json.loads(row["reasons_json"])
    payload = {
        "kind": "verdict",
        "prev_hash": prev_hash,
        "chain_seq": int(row["chain_seq"]),
        "thread_id": row["thread_id"],
        "judge_id": row["judge_id"],
        "artifact_id": row["artifact_id"],
        "artifact_version": row["artifact_version"],
        "artifact_sha256": row["artifact_sha256"],
        "passed": bool(row["passed"]),
        "score": round(float(row["score"]), 4),
        "reasons": list(reasons),
    }
    return _sha256_text(_canonical_json(payload))


def _approval_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    payload = {
        "kind": "approval",
        "prev_hash": prev_hash,
        "chain_seq": int(row["chain_seq"]),
        "thread_id": row["thread_id"],
        "decision": row["decision"],
        "reviewer": row["reviewer"],
        "note": row["note"],
        "extra_turns": int(row["extra_turns"]),
        "extra_budget_usd": round(float(row["extra_budget_usd"]), 8),
        "next_actor": row["next_actor"],
        "status_after": row["status_after"],
    }
    return _sha256_text(_canonical_json(payload))


class Blackboard:
    """Local-first SQLite blackboard with loop breakers, leases, and hash chains."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        scrubber: Scrubber | None = None,
        clock: Callable[[], float] = time.time,
        signing_key: str | None = None,
        use_env_signing_key: bool = False,
    ) -> None:
        self.db_path = str(db_path)
        self.scrubber: Scrubber = scrubber if scrubber is not None else DefaultRegexScrubber()
        self.clock = clock
        self._lock = threading.RLock()
        resolved_key = signing_key
        if resolved_key is None and use_env_signing_key:
            env_key = os.environ.get("BLACKBOARD_SIGNING_KEY")
            resolved_key = env_key if env_key else None
        if resolved_key is not None and not resolved_key.strip():
            raise ValidationError("signing_key cannot be empty or whitespace.")
        self._signing_key: bytes | None = resolved_key.encode("utf-8") if resolved_key is not None else None

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(
            self.db_path,
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "Blackboard":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def wal_checkpoint(self) -> None:
        """Flush WAL frames into the main SQLite file (useful for raw disk checks)."""
        with self._lock:
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS threads (
                thread_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                approval_reason TEXT,
                max_turns INTEGER NOT NULL,
                turns INTEGER NOT NULL DEFAULT 0,
                budget_usd REAL NOT NULL DEFAULT 1.0,
                spent_usd REAL NOT NULL DEFAULT 0.0,
                requires_judge_pass INTEGER NOT NULL DEFAULT 0,
                signed INTEGER NOT NULL DEFAULT 0,
                chain_seq INTEGER NOT NULL DEFAULT 0,
                head_hash TEXT NOT NULL DEFAULT 'GENESIS',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                schema_version TEXT NOT NULL DEFAULT '1.0'
            );

            CREATE TABLE IF NOT EXISTS messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL REFERENCES threads(thread_id),
                chain_seq INTEGER NOT NULL,
                turn_number INTEGER NOT NULL,
                author TEXT NOT NULL,
                body TEXT NOT NULL,
                next_actor TEXT NOT NULL,
                action_type TEXT NOT NULL DEFAULT 'handoff',
                artifact_id TEXT,
                artifact_version INTEGER,
                artifact_sha256 TEXT,
                lease_token TEXT,
                judge_verdict_id INTEGER,
                cost_usd REAL NOT NULL DEFAULT 0.0,
                redaction_count INTEGER NOT NULL DEFAULT 0,
                status_after TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL,
                entry_sig TEXT,
                created_at REAL NOT NULL,
                schema_version TEXT NOT NULL DEFAULT '1.0'
            );

            CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                thread_id TEXT REFERENCES threads(thread_id),
                author TEXT NOT NULL,
                content TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                redaction_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                schema_version TEXT NOT NULL DEFAULT '1.0',
                PRIMARY KEY (artifact_id, version)
            );

            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                thread_id TEXT REFERENCES threads(thread_id),
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                claimed_by TEXT,
                lease_token TEXT,
                lease_until REAL,
                result_artifact_id TEXT,
                result_artifact_version INTEGER,
                redaction_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS verdicts (
                verdict_id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL REFERENCES threads(thread_id),
                chain_seq INTEGER NOT NULL,
                judge_id TEXT NOT NULL,
                artifact_id TEXT,
                artifact_version INTEGER,
                artifact_sha256 TEXT,
                passed INTEGER NOT NULL,
                score REAL NOT NULL,
                reasons_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL,
                entry_sig TEXT,
                redaction_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS approvals (
                approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL REFERENCES threads(thread_id),
                chain_seq INTEGER NOT NULL,
                decision TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                note TEXT NOT NULL,
                extra_turns INTEGER NOT NULL DEFAULT 0,
                extra_budget_usd REAL NOT NULL DEFAULT 0.0,
                next_actor TEXT,
                status_after TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL,
                entry_sig TEXT,
                redaction_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS outbox (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_key TEXT NOT NULL UNIQUE,
                thread_id TEXT,
                event_type TEXT NOT NULL,
                target TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS heartbeats (
                agent TEXT PRIMARY KEY,
                last_seen REAL NOT NULL
            );
            """
        )
        # Safe migrations for pre-signing SQLite databases.
        self._ensure_column("threads", "signed", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("messages", "entry_sig", "TEXT")
        self._ensure_column("verdicts", "entry_sig", "TEXT")
        self._ensure_column("approvals", "entry_sig", "TEXT")

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        with self._lock:
            cols = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in cols:
                try:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).lower():
                        raise

    @property
    def is_signed(self) -> bool:
        """True when an HMAC-SHA256 signing key is configured on this instance."""
        return self._signing_key is not None

    def _sign_hash(self, value: str) -> str | None:
        if self._signing_key is None:
            return None
        return hmac.new(self._signing_key, value.encode("utf-8"), hashlib.sha256).hexdigest()

    def _scrub(self, text: str) -> tuple[str, int]:
        return self.scrubber.scrub(text)

    @staticmethod
    def _require_text(value: str | None, field_name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f"{field_name} is required and cannot be empty.")
        return value.strip()

    def _emit_outbox(
        self,
        *,
        event_key: str,
        thread_id: str | None,
        event_type: str,
        target: str,
        payload: dict[str, Any],
        now: float,
    ) -> dict[str, Any]:
        payload_with_version = {"schema_version": SCHEMA_VERSION, **payload}
        payload_json = _canonical_json(payload_with_version)
        scrubbed_json, _ = self._scrub(payload_json)
        self._conn.execute(
            """
            INSERT INTO outbox (event_key, thread_id, event_type, target, payload_json, status, attempts, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)
            """,
            (event_key, thread_id, event_type, target, scrubbed_json, now, now),
        )
        return {
            "event_key": event_key,
            "event_type": event_type,
            "target": target,
        }

    def create_thread(
        self,
        title: str,
        max_turns: int = 12,
        *,
        budget_usd: float = 1.0,
        requires_judge_pass: bool = False,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        clean_title = self._require_text(title, "title")
        if not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
            raise ValidationError("max_turns must be an integer >= 1.")
        budget_f = _require_finite(budget_usd, "budget_usd")
        if budget_f < 0.0:
            raise ValidationError("budget_usd must be >= 0.")

        scrubbed_title, redactions = self._scrub(clean_title)
        tid = self._require_text(thread_id, "thread_id") if thread_id is not None else f"thr_{uuid.uuid4().hex[:12]}"
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO threads (
                        thread_id, title, status, max_turns, turns, budget_usd, spent_usd,
                        requires_judge_pass, signed, chain_seq, head_hash, created_at, updated_at, schema_version
                    ) VALUES (?, ?, 'open', ?, 0, ?, 0.0, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        scrubbed_title,
                        max_turns,
                        budget_f,
                        1 if requires_judge_pass else 0,
                        1 if self._signing_key is not None else 0,
                        GENESIS_HASH,
                        now,
                        now,
                        SCHEMA_VERSION,
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        result = self._get_thread_dict(tid)
        result["redaction_count"] = redactions
        return result

    def _get_thread_row(self, thread_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"Thread not found: {thread_id}")
        return row

    def _get_thread_dict(self, thread_id: str) -> dict[str, Any]:
        row = self._get_thread_row(thread_id)
        d = dict(row)
        d["requires_judge_pass"] = bool(d["requires_judge_pass"])
        d["signed"] = bool(d["signed"])
        return d

    def _get_artifact_row(self, artifact_id: str, version: int | None = None) -> sqlite3.Row:
        aid = self._require_text(artifact_id, "artifact_id")
        if version is None:
            row = self._conn.execute(
                """
                SELECT * FROM artifacts
                WHERE artifact_id = ?
                ORDER BY version DESC
                LIMIT 1
                """,
                (aid,),
            ).fetchone()
        else:
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise ValidationError("artifact version must be an integer >= 1.")
            row = self._conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ? AND version = ?",
                (aid, version),
            ).fetchone()
        if row is None:
            ver_text = f" v{version}" if version is not None else ""
            raise NotFoundError(f"Artifact not found: {aid}{ver_text}")
        return row

    def update_artifact(
        self,
        artifact_id: str,
        author: str,
        content: str,
        *,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        aid = self._require_text(artifact_id, "artifact_id")
        clean_author = self._require_text(author, "author")
        clean_tid = self._require_text(thread_id, "thread_id") if thread_id is not None else None
        if not isinstance(content, str):
            raise ValidationError("content must be a string.")
        scrubbed_content, redactions = self._scrub(content)
        content_sha256 = _sha256_text(scrubbed_content)
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if clean_tid is not None:
                    self._get_thread_row(clean_tid)
                latest = self._conn.execute(
                    "SELECT MAX(version) AS max_v FROM artifacts WHERE artifact_id = ?",
                    (aid,),
                ).fetchone()
                next_version = (int(latest["max_v"]) if latest and latest["max_v"] is not None else 0) + 1
                self._conn.execute(
                    """
                    INSERT INTO artifacts (
                        artifact_id, version, thread_id, author, content, content_sha256,
                        redaction_count, created_at, schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        next_version,
                        clean_tid,
                        clean_author,
                        scrubbed_content,
                        content_sha256,
                        redactions,
                        now,
                        SCHEMA_VERSION,
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "artifact_id": aid,
            "version": next_version,
            "thread_id": clean_tid,
            "author": clean_author,
            "content": scrubbed_content,
            "content_sha256": content_sha256,
            "redaction_count": redactions,
            "created_at": now,
            "schema_version": SCHEMA_VERSION,
        }

    def read_artifact(self, artifact_id: str, version: int | None = None) -> dict[str, Any]:
        with self._lock:
            row = self._get_artifact_row(artifact_id, version)
        return dict(row)

    def create_task(self, title: str, *, thread_id: str | None = None, task_id: str | None = None) -> dict[str, Any]:
        clean_title = self._require_text(title, "title")
        clean_tid = self._require_text(thread_id, "thread_id") if thread_id is not None else None
        scrubbed_title, redactions = self._scrub(clean_title)
        tid = self._require_text(task_id, "task_id") if task_id is not None else f"tsk_{uuid.uuid4().hex[:12]}"
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if clean_tid is not None:
                    self._get_thread_row(clean_tid)
                self._conn.execute(
                    """
                    INSERT INTO tasks (
                        task_id, thread_id, title, status, redaction_count, created_at, updated_at
                    ) VALUES (?, ?, ?, 'open', ?, ?, ?)
                    """,
                    (tid, clean_tid, scrubbed_title, redactions, now, now),
                )
                row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return dict(row)

    def claim_task(self, task_id: str, agent: str, *, lease_seconds: int = 300) -> dict[str, Any]:
        tid = self._require_text(task_id, "task_id")
        clean_agent = self._require_text(agent, "agent")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds <= 0:
            raise ValidationError("lease_seconds must be an integer > 0.")
        now = self.clock()
        lease_until = now + float(lease_seconds)
        new_token = f"lease_{uuid.uuid4().hex[:16]}"

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                if row is None:
                    raise NotFoundError(f"Task not found: {tid}")
                if row["status"] == "completed":
                    raise TaskAlreadyClaimedError(f"Task {tid} is already completed.")
                if row["status"] == "claimed" and row["lease_until"] is not None and float(row["lease_until"]) > now:
                    raise TaskAlreadyClaimedError(
                        f"Task {tid} is already claimed by {row['claimed_by']} until {_format_utc(float(row['lease_until']))}."
                    )
                self._conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'claimed', claimed_by = ?, lease_token = ?, lease_until = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (clean_agent, new_token, lease_until, now, tid),
                )
                updated = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return dict(updated)

    def renew_lease(
        self,
        task_id: str,
        agent: str,
        lease_token: str,
        *,
        lease_seconds: int = 300,
    ) -> dict[str, Any]:
        tid = self._require_text(task_id, "task_id")
        clean_agent = self._require_text(agent, "agent")
        clean_token = self._require_text(lease_token, "lease_token")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds <= 0:
            raise ValidationError("lease_seconds must be an integer > 0.")
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                if row is None:
                    raise NotFoundError(f"Task not found: {tid}")
                if row["status"] != "claimed":
                    raise LeaseError(f"Task {tid} is not currently claimed.")
                if row["claimed_by"] != clean_agent or row["lease_token"] != clean_token:
                    raise LeaseError(f"Agent {clean_agent} does not hold the active lease for {tid}.")
                if row["lease_until"] is None or float(row["lease_until"]) <= now:
                    raise LeaseError(f"Lease for task {tid} has already expired.")
                new_until = now + float(lease_seconds)
                self._conn.execute(
                    "UPDATE tasks SET lease_until = ?, updated_at = ? WHERE task_id = ?",
                    (new_until, now, tid),
                )
                updated = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return dict(updated)

    def complete_task(
        self,
        task_id: str,
        agent: str,
        *,
        lease_token: str,
        result_artifact_id: str | None = None,
        result_artifact_version: int | None = None,
    ) -> dict[str, Any]:
        tid = self._require_text(task_id, "task_id")
        clean_agent = self._require_text(agent, "agent")
        clean_token = self._require_text(lease_token, "lease_token")
        clean_art_id = (
            self._require_text(result_artifact_id, "result_artifact_id")
            if result_artifact_id is not None
            else None
        )
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                if row is None:
                    raise NotFoundError(f"Task not found: {tid}")
                if row["status"] != "claimed":
                    raise LeaseError(f"Task {tid} is not claimed (status={row['status']}).")
                if row["claimed_by"] != clean_agent:
                    raise LeaseError(
                        f"Only the active claimer ({row['claimed_by']}) may complete task {tid}, not {clean_agent}."
                    )
                if row["lease_token"] != clean_token:
                    raise LeaseError(f"Stale or invalid lease_token for task {tid}.")
                if row["lease_until"] is None or float(row["lease_until"]) <= now:
                    raise LeaseError(f"Lease for task {tid} has expired; reclaim before completing.")

                resolved_ver = result_artifact_version
                if clean_art_id is not None:
                    art = self._get_artifact_row(clean_art_id, result_artifact_version)
                    resolved_ver = int(art["version"])

                self._conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'completed', result_artifact_id = ?, result_artifact_version = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (clean_art_id, resolved_ver, now, tid),
                )
                updated = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return dict(updated)

    def record_verdict(
        self,
        thread_id: str,
        judge_id: str,
        passed: bool,
        score: float,
        reasons: list[str] | str,
        *,
        artifact_id: str | None = None,
        artifact_version: int | None = None,
    ) -> dict[str, Any]:
        tid = self._require_text(thread_id, "thread_id")
        clean_judge = self._require_text(judge_id, "judge_id")
        if not isinstance(passed, bool):
            raise ValidationError("passed must be a boolean.")
        score_f = _require_finite(score, "score")
        if score_f < 0.0 or score_f > 10.0:
            raise ValidationError("score must be between 0.0 and 10.0.")

        clean_art_id = self._require_text(artifact_id, "artifact_id") if artifact_id is not None else None
        raw_reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        scrubbed_reasons: list[str] = []
        redactions = 0
        for item in raw_reasons:
            s_text, count = self._scrub(str(item))
            scrubbed_reasons.append(s_text)
            redactions += count

        now = self.clock()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                thread = self._get_thread_row(tid)
                if thread["status"] != "open":
                    raise ThreadNotOpenError(f"Cannot record verdict on thread {tid} (status={thread['status']}).")

                resolved_ver = None
                artifact_sha256 = None
                if clean_art_id is not None:
                    art = self._get_artifact_row(clean_art_id, artifact_version)
                    if art["author"].strip().lower() == clean_judge.lower():
                        raise JudgeGateError(
                            f"Author '{art['author']}' cannot grade their own artifact '{clean_art_id}' v{art['version']}."
                        )
                    resolved_ver = int(art["version"])
                    artifact_sha256 = art["content_sha256"]

                prev_hash = thread["head_hash"]
                chain_seq = int(thread["chain_seq"]) + 1
                verdict_data = {
                    "thread_id": tid,
                    "chain_seq": chain_seq,
                    "judge_id": clean_judge,
                    "artifact_id": clean_art_id,
                    "artifact_version": resolved_ver,
                    "artifact_sha256": artifact_sha256,
                    "passed": passed,
                    "score": score_f,
                    "reasons": scrubbed_reasons,
                }
                entry_hash = _verdict_entry_hash(prev_hash, verdict_data)
                entry_sig = self._sign_hash(entry_hash)

                cur = self._conn.execute(
                    """
                    INSERT INTO verdicts (
                        thread_id, chain_seq, judge_id, artifact_id, artifact_version, artifact_sha256,
                        passed, score, reasons_json, prev_hash, entry_hash, entry_sig, redaction_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        chain_seq,
                        clean_judge,
                        clean_art_id,
                        resolved_ver,
                        artifact_sha256,
                        1 if passed else 0,
                        score_f,
                        json.dumps(scrubbed_reasons, ensure_ascii=True),
                        prev_hash,
                        entry_hash,
                        entry_sig,
                        redactions,
                        now,
                    ),
                )
                verdict_id = int(cur.lastrowid)
                self._conn.execute(
                    "UPDATE threads SET chain_seq = ?, head_hash = ?, updated_at = ? WHERE thread_id = ?",
                    (chain_seq, entry_hash, now, tid),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "verdict_id": verdict_id,
            **verdict_data,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "entry_sig": entry_sig,
            "redaction_count": redactions,
            "created_at": now,
        }

    def post_message(
        self,
        thread_id: str,
        author: str,
        body: str,
        next_actor: str,
        *,
        action_type: str = "handoff",
        artifact_id: str | None = None,
        artifact_version: int | None = None,
        lease_token: str | None = None,
        judge_verdict_id: int | None = None,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        tid = self._require_text(thread_id, "thread_id")
        clean_author = self._require_text(author, "author")
        clean_body = self._require_text(body, "body")
        clean_next = self._require_text(next_actor, "next_actor")
        clean_action = self._require_text(action_type, "action_type").lower()
        if clean_action not in VALID_ACTIONS:
            allowed = ", ".join(sorted(VALID_ACTIONS))
            raise ValidationError(f"Unknown action_type '{clean_action}'. Allowed: {allowed}.")

        cost_f = _require_finite(cost_usd, "cost_usd")
        if cost_f < 0.0:
            raise ValidationError("cost_usd must be >= 0.")

        if clean_action in RESTRICTED_ACTIONS and clean_next != USER_REVIEW:
            raise ValidationError(
                f"Action '{clean_action}' must route to {USER_REVIEW}, not '{clean_next}'."
            )

        clean_art_id = self._require_text(artifact_id, "artifact_id") if artifact_id is not None else None
        scrubbed_body, redactions = self._scrub(clean_body)
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                thread = self._get_thread_row(tid)
                if thread["status"] != "open":
                    raise ThreadNotOpenError(
                        f"Thread {tid} is not open (status={thread['status']}, reason={thread['approval_reason']})."
                    )

                art_row = None
                resolved_ver = None
                artifact_sha256 = None
                if clean_art_id is not None:
                    art_row = self._get_artifact_row(clean_art_id, artifact_version)
                    resolved_ver = int(art_row["version"])
                    artifact_sha256 = art_row["content_sha256"]

                used_verdict_id = judge_verdict_id
                if (
                    bool(thread["requires_judge_pass"])
                    and clean_next == USER_REVIEW
                    and (clean_action in JUDGE_GATED_ACTIONS or art_row is not None)
                ):
                    if art_row is None:
                        raise JudgeGateError(
                            f"Thread {tid} requires an attached artifact with a passing independent judge verdict before {USER_REVIEW}."
                        )
                    verdict_row = self._find_valid_verdict(
                        tid,
                        artifact_id=art_row["artifact_id"],
                        artifact_sha256=art_row["content_sha256"],
                        artifact_author=art_row["author"],
                        judge_verdict_id=judge_verdict_id,
                    )
                    used_verdict_id = int(verdict_row["verdict_id"])

                new_turns = int(thread["turns"]) + 1
                new_spent = round(float(thread["spent_usd"]) + cost_f, 8)
                max_turns = int(thread["max_turns"])
                budget_usd = float(thread["budget_usd"])

                turns_hit = new_turns >= max_turns
                budget_hit = new_spent > round(budget_usd, 8)

                new_status = "open"
                approval_reason = None
                if clean_next == USER_REVIEW:
                    new_status = "needs_approval"
                    approval_reason = USER_REVIEW
                elif turns_hit and budget_hit:
                    new_status = "needs_approval"
                    approval_reason = "max_turns_and_budget_exceeded"
                elif turns_hit:
                    new_status = "needs_approval"
                    approval_reason = "max_turns_reached"
                elif budget_hit:
                    new_status = "needs_approval"
                    approval_reason = "budget_exceeded"

                prev_hash = thread["head_hash"]
                chain_seq = int(thread["chain_seq"]) + 1
                msg_data = {
                    "thread_id": tid,
                    "chain_seq": chain_seq,
                    "turn_number": new_turns,
                    "author": clean_author,
                    "body": scrubbed_body,
                    "next_actor": clean_next,
                    "action_type": clean_action,
                    "artifact_id": clean_art_id,
                    "artifact_version": resolved_ver,
                    "artifact_sha256": artifact_sha256,
                    "judge_verdict_id": used_verdict_id,
                    "cost_usd": cost_f,
                    "status_after": new_status,
                    "schema_version": SCHEMA_VERSION,
                }
                entry_hash = _message_entry_hash(prev_hash, msg_data)
                entry_sig = self._sign_hash(entry_hash)

                cur = self._conn.execute(
                    """
                    INSERT INTO messages (
                        thread_id, chain_seq, turn_number, author, body, next_actor, action_type,
                        artifact_id, artifact_version, artifact_sha256, lease_token, judge_verdict_id,
                        cost_usd, redaction_count, status_after, prev_hash, entry_hash, entry_sig, created_at, schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        chain_seq,
                        new_turns,
                        clean_author,
                        scrubbed_body,
                        clean_next,
                        clean_action,
                        clean_art_id,
                        resolved_ver,
                        artifact_sha256,
                        lease_token,
                        used_verdict_id,
                        cost_f,
                        redactions,
                        new_status,
                        prev_hash,
                        entry_hash,
                        entry_sig,
                        now,
                        SCHEMA_VERSION,
                    ),
                )
                message_id = int(cur.lastrowid)

                self._conn.execute(
                    """
                    UPDATE threads
                    SET status = ?, approval_reason = ?, turns = ?, spent_usd = ?,
                        chain_seq = ?, head_hash = ?, updated_at = ?
                    WHERE thread_id = ?
                    """,
                    (new_status, approval_reason, new_turns, new_spent, chain_seq, entry_hash, now, tid),
                )

                event_type = "needs_approval" if new_status == "needs_approval" else "wake"
                event_target = USER_REVIEW if new_status == "needs_approval" else clean_next
                event = self._emit_outbox(
                    event_key=f"{tid}:msg:{message_id}",
                    thread_id=tid,
                    event_type=event_type,
                    target=event_target,
                    payload={
                        "thread_id": tid,
                        "message_id": message_id,
                        "turn_number": new_turns,
                        "author": clean_author,
                        "next_actor": clean_next,
                        "action_type": clean_action,
                        "artifact_id": clean_art_id,
                        "artifact_version": resolved_ver,
                        "artifact_sha256": artifact_sha256,
                        "judge_verdict_id": used_verdict_id,
                        "status_after": new_status,
                        "approval_reason": approval_reason,
                        "entry_hash": entry_hash,
                        "entry_sig": entry_sig,
                    },
                    now=now,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "message_id": message_id,
            **msg_data,
            "lease_token": lease_token,
            "redaction_count": redactions,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "entry_sig": entry_sig,
            "approval_reason": approval_reason,
            "spent_usd": new_spent,
            "budget_usd": budget_usd,
            "max_turns": max_turns,
            "outbox_event": event,
            "created_at": now,
        }

    def _find_valid_verdict(
        self,
        thread_id: str,
        *,
        artifact_id: str,
        artifact_sha256: str,
        artifact_author: str,
        judge_verdict_id: int | None,
    ) -> sqlite3.Row:
        if judge_verdict_id is not None:
            row = self._conn.execute(
                "SELECT * FROM verdicts WHERE verdict_id = ? AND thread_id = ?",
                (int(judge_verdict_id), thread_id),
            ).fetchone()
            if row is None:
                raise JudgeGateError(f"Verdict {judge_verdict_id} not found on thread {thread_id}.")
        else:
            row = self._conn.execute(
                """
                SELECT * FROM verdicts
                WHERE thread_id = ? AND artifact_id = ? AND artifact_sha256 = ?
                ORDER BY verdict_id DESC
                LIMIT 1
                """,
                (thread_id, artifact_id, artifact_sha256),
            ).fetchone()
            if row is None:
                raise JudgeGateError(
                    f"No independent judge verdict recorded for artifact '{artifact_id}' hash {artifact_sha256[:12]}."
                )

        if row["artifact_id"] != artifact_id:
            raise JudgeGateError(
                f"Verdict {row['verdict_id']} applies to '{row['artifact_id']}', not '{artifact_id}'."
            )
        if row["artifact_sha256"] != artifact_sha256:
            raise JudgeGateError(
                f"Verdict {row['verdict_id']} does not match artifact '{artifact_id}' hash {artifact_sha256[:12]}."
            )
        if row["judge_id"].strip().lower() == artifact_author.strip().lower():
            raise JudgeGateError("Self-grading is not allowed.")
        if not bool(row["passed"]):
            raise JudgeGateError(
                f"Judge verdict {row['verdict_id']} failed ({row['score']}/10); revise artifact before {USER_REVIEW}."
            )

        newer_fail = self._conn.execute(
            """
            SELECT verdict_id, score FROM verdicts
            WHERE thread_id = ? AND artifact_id = ? AND artifact_sha256 = ?
              AND verdict_id > ? AND passed = 0
            ORDER BY verdict_id DESC
            LIMIT 1
            """,
            (thread_id, artifact_id, artifact_sha256, int(row["verdict_id"])),
        ).fetchone()
        if newer_fail is not None:
            raise JudgeGateError(
                f"Verdict {row['verdict_id']} was superseded by newer failing verdict "
                f"{newer_fail['verdict_id']} ({newer_fail['score']}/10)."
            )
        return row

    def approve_thread(
        self,
        thread_id: str,
        reviewer: str,
        *,
        note: str = "",
        extra_turns: int = 6,
        extra_budget_usd: float = 0.0,
        next_actor: str | None = None,
    ) -> dict[str, Any]:
        """Human approval action. Not exposed over MCP."""
        tid = self._require_text(thread_id, "thread_id")
        clean_reviewer = self._require_text(reviewer, "reviewer")
        if isinstance(extra_turns, bool) or not isinstance(extra_turns, int) or extra_turns < 0:
            raise ValidationError("extra_turns must be an integer >= 0.")
        extra_budget_f = _require_finite(extra_budget_usd, "extra_budget_usd")
        if extra_budget_f < 0.0:
            raise ValidationError("extra_budget_usd must be >= 0.")
        scrubbed_note, redactions = self._scrub(note.strip())
        clean_next = next_actor.strip() if next_actor and next_actor.strip() else None
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                thread = self._get_thread_row(tid)
                if thread["status"] != "needs_approval":
                    raise ApprovalError(f"Thread {tid} is not awaiting approval (status={thread['status']}).")

                reason = thread["approval_reason"] or ""
                new_max_turns = int(thread["max_turns"]) + extra_turns
                new_budget = round(float(thread["budget_usd"]) + extra_budget_f, 8)

                if "max_turns" in reason and new_max_turns <= int(thread["turns"]):
                    raise ValidationError("extra_turns must be >= 1 when reopening a turn-limit pause.")
                if "budget" in reason and new_budget < round(float(thread["spent_usd"]), 8):
                    raise ValidationError(
                        "extra_budget_usd must raise budget_usd to at least spent_usd when reopening a budget pause."
                    )

                prev_hash = thread["head_hash"]
                chain_seq = int(thread["chain_seq"]) + 1
                status_after = "open"

                approval_data = {
                    "thread_id": tid,
                    "chain_seq": chain_seq,
                    "decision": "approved",
                    "reviewer": clean_reviewer,
                    "note": scrubbed_note,
                    "extra_turns": extra_turns,
                    "extra_budget_usd": extra_budget_f,
                    "next_actor": clean_next,
                    "status_after": status_after,
                }
                entry_hash = _approval_entry_hash(prev_hash, approval_data)
                entry_sig = self._sign_hash(entry_hash)

                cur = self._conn.execute(
                    """
                    INSERT INTO approvals (
                        thread_id, chain_seq, decision, reviewer, note, extra_turns,
                        extra_budget_usd, next_actor, status_after, prev_hash, entry_hash, entry_sig,
                        redaction_count, created_at
                    ) VALUES (?, ?, 'approved', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        chain_seq,
                        clean_reviewer,
                        scrubbed_note,
                        extra_turns,
                        extra_budget_f,
                        clean_next,
                        status_after,
                        prev_hash,
                        entry_hash,
                        entry_sig,
                        redactions,
                        now,
                    ),
                )
                approval_id = int(cur.lastrowid)

                self._conn.execute(
                    """
                    UPDATE threads
                    SET status = 'open', approval_reason = NULL, max_turns = ?, budget_usd = ?,
                        chain_seq = ?, head_hash = ?, updated_at = ?
                    WHERE thread_id = ?
                    """,
                    (new_max_turns, new_budget, chain_seq, entry_hash, now, tid),
                )

                event = None
                if clean_next is not None:
                    event = self._emit_outbox(
                        event_key=f"{tid}:approval:{approval_id}",
                        thread_id=tid,
                        event_type="wake",
                        target=clean_next,
                        payload={
                            "thread_id": tid,
                            "approval_id": approval_id,
                            "decision": "approved",
                            "reviewer": clean_reviewer,
                            "next_actor": clean_next,
                            "entry_hash": entry_hash,
                            "entry_sig": entry_sig,
                        },
                        now=now,
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "approval_id": approval_id,
            **approval_data,
            "max_turns": new_max_turns,
            "budget_usd": new_budget,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "entry_sig": entry_sig,
            "redaction_count": redactions,
            "outbox_event": event,
            "created_at": now,
        }

    def reject_thread(self, thread_id: str, reviewer: str, *, note: str = "") -> dict[str, Any]:
        """Human rejection action. Not exposed over MCP."""
        tid = self._require_text(thread_id, "thread_id")
        clean_reviewer = self._require_text(reviewer, "reviewer")
        scrubbed_note, redactions = self._scrub(note.strip())
        now = self.clock()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                thread = self._get_thread_row(tid)
                if thread["status"] != "needs_approval":
                    raise ApprovalError(f"Thread {tid} is not awaiting approval (status={thread['status']}).")

                prev_hash = thread["head_hash"]
                chain_seq = int(thread["chain_seq"]) + 1
                status_after = "rejected"
                approval_data = {
                    "thread_id": tid,
                    "chain_seq": chain_seq,
                    "decision": "rejected",
                    "reviewer": clean_reviewer,
                    "note": scrubbed_note,
                    "extra_turns": 0,
                    "extra_budget_usd": 0.0,
                    "next_actor": None,
                    "status_after": status_after,
                }
                entry_hash = _approval_entry_hash(prev_hash, approval_data)
                entry_sig = self._sign_hash(entry_hash)

                cur = self._conn.execute(
                    """
                    INSERT INTO approvals (
                        thread_id, chain_seq, decision, reviewer, note, extra_turns,
                        extra_budget_usd, next_actor, status_after, prev_hash, entry_hash, entry_sig,
                        redaction_count, created_at
                    ) VALUES (?, ?, 'rejected', ?, ?, 0, 0.0, NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        chain_seq,
                        clean_reviewer,
                        scrubbed_note,
                        status_after,
                        prev_hash,
                        entry_hash,
                        entry_sig,
                        redactions,
                        now,
                    ),
                )
                approval_id = int(cur.lastrowid)

                self._conn.execute(
                    """
                    UPDATE threads
                    SET status = 'rejected', approval_reason = 'rejected_by_human',
                        chain_seq = ?, head_hash = ?, updated_at = ?
                    WHERE thread_id = ?
                    """,
                    (chain_seq, entry_hash, now, tid),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "approval_id": approval_id,
            **approval_data,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "entry_sig": entry_sig,
            "redaction_count": redactions,
            "created_at": now,
        }

    def _verify_chain_unlocked(self, thread_id: str, *, require_signature: bool = False) -> dict[str, Any]:
        thread = self._get_thread_row(thread_id)
        msgs = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM messages WHERE thread_id = ? ORDER BY chain_seq ASC",
                (thread_id,),
            ).fetchall()
        ]
        verdicts = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM verdicts WHERE thread_id = ? ORDER BY chain_seq ASC",
                (thread_id,),
            ).fetchall()
        ]
        approvals = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM approvals WHERE thread_id = ? ORDER BY chain_seq ASC",
                (thread_id,),
            ).fetchall()
        ]

        combined: list[tuple[int, str, dict[str, Any]]] = []
        for m in msgs:
            combined.append((int(m["chain_seq"]), "message", m))
        for v in verdicts:
            combined.append((int(v["chain_seq"]), "verdict", v))
        for a in approvals:
            combined.append((int(a["chain_seq"]), "approval", a))
        combined.sort(key=lambda item: item[0])

        thread_signed = bool(thread["signed"]) or any(row.get("entry_sig") for _, _, row in combined)
        signatures_verified: bool | None = None
        if self._signing_key is not None:
            signatures_verified = True
        elif thread_signed:
            signatures_verified = False

        expected_prev = GENESIS_HASH
        expected_seq = 1
        for seq, kind, row in combined:
            if seq != expected_seq:
                return {
                    "valid": False,
                    "checked_entries": expected_seq - 1,
                    "signed": thread_signed,
                    "signatures_verified": signatures_verified,
                    "error": f"Sequence gap: expected {expected_seq}, got {seq}.",
                }
            if row["prev_hash"] != expected_prev:
                return {
                    "valid": False,
                    "checked_entries": expected_seq - 1,
                    "signed": thread_signed,
                    "signatures_verified": signatures_verified,
                    "error": f"Broken prev_hash at seq {seq}.",
                }
            if kind == "message":
                recomputed = _message_entry_hash(expected_prev, row)
                if row["artifact_id"] is not None:
                    art = self._conn.execute(
                        "SELECT content, content_sha256 FROM artifacts WHERE artifact_id = ? AND version = ?",
                        (row["artifact_id"], row["artifact_version"]),
                    ).fetchone()
                    if art is None:
                        return {
                            "valid": False,
                            "checked_entries": expected_seq - 1,
                            "signed": thread_signed,
                            "signatures_verified": signatures_verified,
                            "error": f"Missing artifact {row['artifact_id']} v{row['artifact_version']} at seq {seq}.",
                        }
                    if art["content_sha256"] != row["artifact_sha256"] or _sha256_text(art["content"]) != row["artifact_sha256"]:
                        return {
                            "valid": False,
                            "checked_entries": expected_seq - 1,
                            "signed": thread_signed,
                            "signatures_verified": signatures_verified,
                            "error": f"Artifact hash mismatch at seq {seq} for {row['artifact_id']} v{row['artifact_version']}.",
                        }
            elif kind == "verdict":
                recomputed = _verdict_entry_hash(expected_prev, row)
                if row["artifact_id"] is not None:
                    art = self._conn.execute(
                        "SELECT content, content_sha256 FROM artifacts WHERE artifact_id = ? AND version = ?",
                        (row["artifact_id"], row["artifact_version"]),
                    ).fetchone()
                    if art is None:
                        return {
                            "valid": False,
                            "checked_entries": expected_seq - 1,
                            "signed": thread_signed,
                            "signatures_verified": signatures_verified,
                            "error": f"Missing artifact {row['artifact_id']} v{row['artifact_version']} for verdict at seq {seq}.",
                        }
                    if art["content_sha256"] != row["artifact_sha256"] or _sha256_text(art["content"]) != row["artifact_sha256"]:
                        return {
                            "valid": False,
                            "checked_entries": expected_seq - 1,
                            "signed": thread_signed,
                            "signatures_verified": signatures_verified,
                            "error": f"Artifact hash mismatch for verdict at seq {seq}.",
                        }
            else:
                recomputed = _approval_entry_hash(expected_prev, row)

            if row["entry_hash"] != recomputed:
                return {
                    "valid": False,
                    "checked_entries": expected_seq - 1,
                    "signed": thread_signed,
                    "signatures_verified": signatures_verified,
                    "error": f"Tampered {kind} entry_hash at seq {seq}.",
                }
            if self._signing_key is not None:
                expected_sig = self._sign_hash(recomputed) or ""
                actual_sig = row.get("entry_sig") or ""
                if not hmac.compare_digest(actual_sig, expected_sig):
                    return {
                        "valid": False,
                        "checked_entries": expected_seq - 1,
                        "signed": thread_signed,
                        "signatures_verified": False,
                        "error": f"Invalid or missing HMAC signature on {kind} at seq {seq}.",
                    }
            expected_prev = recomputed
            expected_seq += 1

        if thread["head_hash"] != expected_prev or int(thread["chain_seq"]) != len(combined):
            return {
                "valid": False,
                "checked_entries": len(combined),
                "signed": thread_signed,
                "signatures_verified": signatures_verified,
                "error": "Thread head_hash or chain_seq does not match ledger.",
            }

        if require_signature and (self._signing_key is None or not thread_signed):
            return {
                "valid": False,
                "checked_entries": len(combined),
                "signed": thread_signed,
                "signatures_verified": False,
                "error": "Thread is HMAC-signed; signing_key is required to verify signatures."
                if thread_signed
                else "Thread is not HMAC-signed.",
            }
        if thread_signed and self._signing_key is None:
            return {
                "valid": True,
                "checked_entries": len(combined),
                "head_hash": expected_prev,
                "signed": True,
                "signatures_verified": False,
                "signature_status": "unverified_no_key",
            }

        return {
            "valid": True,
            "checked_entries": len(combined),
            "head_hash": expected_prev,
            "signed": thread_signed,
            "signatures_verified": signatures_verified,
            "signature_status": "verified" if signatures_verified else "unsigned",
        }

    def verify_thread_chain(self, thread_id: str, *, require_signature: bool = False) -> dict[str, Any]:
        """Recompute SHA-256 chain links (and HMAC-SHA256 signatures when configured)."""
        tid = self._require_text(thread_id, "thread_id")
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                result = self._verify_chain_unlocked(tid, require_signature=require_signature)
            finally:
                self._conn.execute("COMMIT")
        return result

    def read_thread(self, thread_id: str) -> dict[str, Any]:
        tid = self._require_text(thread_id, "thread_id")
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                thread = self._get_thread_dict(tid)
                messages = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT * FROM messages WHERE thread_id = ? ORDER BY turn_number ASC",
                        (tid,),
                    ).fetchall()
                ]
                verdicts = []
                for r in self._conn.execute(
                    "SELECT * FROM verdicts WHERE thread_id = ? ORDER BY verdict_id ASC",
                    (tid,),
                ).fetchall():
                    item = dict(r)
                    item["passed"] = bool(item["passed"])
                    item["reasons"] = json.loads(item.pop("reasons_json"))
                    verdicts.append(item)
                approvals = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT * FROM approvals WHERE thread_id = ? ORDER BY approval_id ASC",
                        (tid,),
                    ).fetchall()
                ]
                chain = self._verify_chain_unlocked(tid)
            finally:
                self._conn.execute("COMMIT")

        return {
            "thread": thread,
            "messages": messages,
            "verdicts": verdicts,
            "approvals": approvals,
            "chain_verification": chain,
        }

    def list_threads(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if status is None:
                rows = self._conn.execute("SELECT * FROM threads ORDER BY updated_at DESC").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM threads WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["requires_judge_pass"] = bool(d["requires_judge_pass"])
            d["signed"] = bool(d["signed"])
            out.append(d)
        return out

    def list_artifacts(self, *, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM artifacts ORDER BY artifact_id ASC, version ASC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM artifacts WHERE thread_id = ? ORDER BY artifact_id ASC, version ASC",
                    (thread_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def export_audit_bundle(self, thread_id: str) -> dict[str, Any]:
        """Export a self-contained, hash-checked JSON audit bundle for one thread."""
        snapshot = self.read_thread(thread_id)
        artifacts_by_key: dict[str, dict[str, Any]] = {}
        for art in self.list_artifacts(thread_id=thread_id):
            artifacts_by_key[f"{art['artifact_id']}@{art['version']}"] = art
        for msg in snapshot["messages"]:
            if msg["artifact_id"] is not None:
                key = f"{msg['artifact_id']}@{msg['artifact_version']}"
                if key not in artifacts_by_key:
                    artifacts_by_key[key] = self.read_artifact(msg["artifact_id"], msg["artifact_version"])
        tasks = self.list_tasks(thread_id=thread_id)
        body = {
            "schema_version": SCHEMA_VERSION,
            "exported_at": _format_utc(self.clock()),
            "thread": snapshot["thread"],
            "messages": snapshot["messages"],
            "verdicts": snapshot["verdicts"],
            "approvals": snapshot["approvals"],
            "tasks": tasks,
            "artifacts": sorted(artifacts_by_key.values(), key=lambda a: (a["artifact_id"], int(a["version"]))),
            "chain_verification": snapshot["chain_verification"],
        }
        bundle_sha = _sha256_text(_canonical_json(body))
        bundle: dict[str, Any] = {**body, "bundle_sha256": bundle_sha}
        sig = self._sign_hash(bundle_sha)
        if sig is not None:
            bundle["bundle_hmac_sha256"] = sig
        return bundle

    def list_tasks(self, *, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id is None:
                rows = self._conn.execute("SELECT * FROM tasks ORDER BY created_at ASC").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tasks WHERE thread_id = ? ORDER BY created_at ASC",
                    (thread_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def heartbeat(self, agent: str, *, expiring_within_seconds: int = 60) -> dict[str, Any]:
        clean_agent = self._require_text(agent, "agent")
        now = self.clock()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO heartbeats (agent, last_seen) VALUES (?, ?)
                    ON CONFLICT(agent) DO UPDATE SET last_seen = excluded.last_seen
                    """,
                    (clean_agent, now),
                )
                pending_rows = self._conn.execute(
                    """
                    SELECT event_id, event_key, thread_id, event_type, payload_json, created_at
                    FROM outbox
                    WHERE target = ? AND status = 'pending'
                    ORDER BY event_id ASC
                    """,
                    (clean_agent,),
                ).fetchall()
                expiring_rows = self._conn.execute(
                    """
                    SELECT task_id, title, lease_until
                    FROM tasks
                    WHERE status = 'claimed' AND claimed_by = ?
                      AND lease_until IS NOT NULL
                      AND lease_until <= ?
                    ORDER BY lease_until ASC
                    """,
                    (clean_agent, now + float(expiring_within_seconds)),
                ).fetchall()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "agent": clean_agent,
            "last_seen": now,
            "waiting_wake_events": len(pending_rows),
            "pending_events": [
                {
                    "event_id": r["event_id"],
                    "event_key": r["event_key"],
                    "thread_id": r["thread_id"],
                    "event_type": r["event_type"],
                    "payload": json.loads(r["payload_json"]),
                }
                for r in pending_rows
            ],
            "expiring_leases": [dict(r) for r in expiring_rows],
        }

    def drain_outbox(
        self,
        *,
        target: str | None = None,
        targets: list[str] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if target is not None:
                rows = self._conn.execute(
                    "SELECT * FROM outbox WHERE status = 'pending' AND target = ? ORDER BY event_id ASC LIMIT ?",
                    (target, int(limit)),
                ).fetchall()
            elif targets is not None:
                if not targets:
                    return []
                placeholders = ",".join("?" for _ in targets)
                rows = self._conn.execute(
                    f"SELECT * FROM outbox WHERE status = 'pending' AND target IN ({placeholders}) ORDER BY event_id ASC LIMIT ?",
                    (*targets, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM outbox WHERE status = 'pending' ORDER BY event_id ASC LIMIT ?",
                    (int(limit),),
                ).fetchall()

        events = []
        for r in rows:
            item = dict(r)
            item["payload"] = json.loads(item["payload_json"])
            events.append(item)
        return events

    def count_pending_outbox(self, *, exclude_targets: list[str] | None = None) -> int:
        with self._lock:
            if exclude_targets:
                placeholders = ",".join("?" for _ in exclude_targets)
                row = self._conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM outbox WHERE status = 'pending' AND target NOT IN ({placeholders})",
                    tuple(exclude_targets),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM outbox WHERE status = 'pending'").fetchone()
        return int(row["cnt"]) if row else 0

    def ack_outbox(self, event_id: int, *, attempts: int = 1) -> None:
        now = self.clock()
        with self._lock:
            self._conn.execute(
                """
                UPDATE outbox
                SET status = 'delivered', attempts = attempts + ?, last_error = NULL, updated_at = ?
                WHERE event_id = ?
                """,
                (max(1, int(attempts)), now, int(event_id)),
            )

    def fail_outbox(
        self,
        event_id: int,
        error: str,
        *,
        dead_letter: bool = False,
        attempts: int = 1,
    ) -> None:
        now = self.clock()
        scrubbed_error, _ = self._scrub(str(error))
        new_status = "dead_letter" if dead_letter else "pending"
        with self._lock:
            self._conn.execute(
                """
                UPDATE outbox
                SET status = ?, attempts = attempts + ?, last_error = ?, updated_at = ?
                WHERE event_id = ?
                """,
                (new_status, max(1, int(attempts)), scrubbed_error, now, int(event_id)),
            )

    def get_outbox_events(self, *, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id is None:
                rows = self._conn.execute("SELECT * FROM outbox ORDER BY event_id ASC").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM outbox WHERE thread_id = ? ORDER BY event_id ASC",
                    (thread_id,),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["payload"] = json.loads(item["payload_json"])
            out.append(item)
        return out
