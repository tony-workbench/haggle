"""Relational storage.

The plan names PostgreSQL. This build runs on the Python standard library only, so it uses
SQLite with a schema written in the portable subset of SQL both engines accept (TEXT, INTEGER,
primary keys, unique constraints, no engine-specific types). `docs/runbook.md` (section "PostgreSQL") lists
what changes for PostgreSQL. Business changes and the events they produce are written in one transaction
(transactional outbox, plan p.9).
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import weakref
from pathlib import Path

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS accounts (
        account_id TEXT PRIMARY KEY, handle TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS workspaces (
        workspace_id TEXT PRIMARY KEY, account_id TEXT, created_at TEXT NOT NULL, kind TEXT NOT NULL,
        plan TEXT NOT NULL DEFAULT 'free')""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_digest TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, account_id TEXT, created_at TEXT NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS results (
        result_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, product TEXT NOT NULL, status TEXT NOT NULL,
        rule_version TEXT NOT NULL, checked_at TEXT NOT NULL, input_digest TEXT NOT NULL, input_json TEXT NOT NULL,
        body_json TEXT NOT NULL, supersedes TEXT, stale INTEGER NOT NULL DEFAULT 0, stale_reason TEXT,
        frozen INTEGER NOT NULL DEFAULT 0, dossier_id TEXT, solved INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS results_ws ON results (workspace_id, product)",
    """CREATE TABLE IF NOT EXISTS result_sources (
        result_id TEXT NOT NULL, source TEXT NOT NULL, source_version TEXT NOT NULL, workspace_id TEXT NOT NULL,
        PRIMARY KEY (result_id, source, source_version))""",
    """CREATE TABLE IF NOT EXISTS evidence (
        evidence_digest TEXT NOT NULL, result_id TEXT NOT NULL, workspace_id TEXT NOT NULL, body_json TEXT NOT NULL,
        PRIMARY KEY (result_id, evidence_digest))""",
    """CREATE TABLE IF NOT EXISTS records (
        record_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, product TEXT NOT NULL, kind TEXT NOT NULL,
        body_json TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'current',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, dedup_key TEXT,
        UNIQUE (workspace_id, product, kind, dedup_key))""",
    """CREATE TABLE IF NOT EXISTS blobs (
        blob_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, content_digest TEXT NOT NULL, media_type TEXT NOT NULL,
        name TEXT NOT NULL, size INTEGER NOT NULL, created_at TEXT NOT NULL, derived_from TEXT)""",
    """CREATE TABLE IF NOT EXISTS dossiers (
        dossier_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS dossier_items (
        item_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL, workspace_id TEXT NOT NULL, product TEXT NOT NULL,
        role TEXT NOT NULL, result_id TEXT NOT NULL, linked_at TEXT NOT NULL, unlinked_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS handoffs (
        handoff_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, from_result TEXT NOT NULL, to_product TEXT NOT NULL,
        fields_json TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL, decided_at TEXT,
        dossier_id TEXT, unlinked_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS reminders (
        reminder_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, product TEXT NOT NULL, result_id TEXT NOT NULL,
        dedup_key TEXT NOT NULL, title TEXT NOT NULL, due_date TEXT NOT NULL, remind_on TEXT NOT NULL,
        certainty TEXT NOT NULL, state TEXT NOT NULL, link TEXT, created_at TEXT NOT NULL, note TEXT)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS reminders_live ON reminders (workspace_id, dedup_key)
        WHERE state IN ('scheduled', 'sent', 'in_app')""",
    """CREATE TABLE IF NOT EXISTS todos (
        todo_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, product TEXT NOT NULL, title TEXT NOT NULL,
        detail TEXT NOT NULL, action_label TEXT NOT NULL, action_link TEXT NOT NULL, state TEXT NOT NULL,
        dedup_key TEXT NOT NULL, result_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE (workspace_id, dedup_key))""",
    """CREATE TABLE IF NOT EXISTS events (
        event_id TEXT PRIMARY KEY, workspace_id TEXT, type TEXT NOT NULL, payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at TEXT NOT NULL,
        last_error TEXT)""",
    """CREATE TABLE IF NOT EXISTS processed_events (
        event_id TEXT NOT NULL, handler TEXT NOT NULL, processed_at TEXT NOT NULL, PRIMARY KEY (event_id, handler))""",
    """CREATE TABLE IF NOT EXISTS idempotency (
        workspace_id TEXT NOT NULL, idem_key TEXT NOT NULL, request_digest TEXT NOT NULL, response_json TEXT NOT NULL,
        created_at TEXT NOT NULL, PRIMARY KEY (workspace_id, idem_key))""",
    """CREATE TABLE IF NOT EXISTS meter (
        workspace_id TEXT NOT NULL, period TEXT NOT NULL, successful INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0, replays INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (workspace_id, period))""",
    """CREATE TABLE IF NOT EXISTS costs (
        cost_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, result_id TEXT, product TEXT NOT NULL, kind TEXT NOT NULL,
        units INTEGER NOT NULL, usd_micros INTEGER NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS metrics (
        metric_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, product TEXT NOT NULL, name TEXT NOT NULL,
        value_json TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS switches (
        target TEXT PRIMARY KEY, state TEXT NOT NULL, reason TEXT NOT NULL, since TEXT NOT NULL, resume_json TEXT)""",
    """CREATE TABLE IF NOT EXISTS sources (
        source TEXT PRIMARY KEY, version TEXT NOT NULL, snapshot_at TEXT NOT NULL, max_age_days INTEGER NOT NULL,
        coverage TEXT NOT NULL, permitted_use TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS audit (
        audit_id TEXT PRIMARY KEY, workspace_id TEXT, actor TEXT NOT NULL, action TEXT NOT NULL, detail_json TEXT NOT NULL,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS search_index (
        workspace_id TEXT NOT NULL, result_id TEXT NOT NULL, product TEXT NOT NULL, text TEXT NOT NULL,
        PRIMARY KEY (workspace_id, result_id))""",
    """CREATE TABLE IF NOT EXISTS notices_sent (
        notice_key TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, created_at TEXT NOT NULL)""",
    # household sharing (plan p.6, p.7): a household has its own workspace for shared to-dos; members keep their own
    # workspaces and share single results or whole product areas into the household. Nothing is shared by default.
    """CREATE TABLE IF NOT EXISTS households (
        household_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL, owner_account TEXT NOT NULL,
        plan TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS household_members (
        household_id TEXT NOT NULL, account_id TEXT NOT NULL, role TEXT NOT NULL, joined_at TEXT NOT NULL,
        left_at TEXT, PRIMARY KEY (household_id, account_id))""",
    """CREATE TABLE IF NOT EXISTS household_invites (
        code_digest TEXT PRIMARY KEY, household_id TEXT NOT NULL, role TEXT NOT NULL, created_by TEXT NOT NULL,
        created_at TEXT NOT NULL, used_by TEXT, used_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS household_shares (
        share_id TEXT PRIMARY KEY, household_id TEXT NOT NULL, workspace_id TEXT NOT NULL, kind TEXT NOT NULL,
        ref TEXT NOT NULL, shared_by TEXT NOT NULL, created_at TEXT NOT NULL, revoked_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS shares_hh ON household_shares (household_id, revoked_at)",
]

WORKSPACE_TABLES = (
    "results", "result_sources", "evidence", "records", "blobs", "dossiers", "dossier_items", "handoffs",
    "reminders", "todos", "events", "idempotency", "meter", "costs", "metrics", "notices_sent", "search_index", "sessions",
    "household_shares",
)


def data_home() -> Path:
    return Path(os.environ.get("DK_HOME", ".dk-data")).resolve()


class _ConnectionOwner:
    """Keep the connection open only as long as its thread-local owner lives."""

    def __init__(self, conn):
        self.conn = conn
        self.close = weakref.finalize(self, conn.close)


class Database:
    """One SQLite file. A process-wide lock plus BEGIN IMMEDIATE serializes writers, so a budget
    check and the reservation that follows it can never interleave with another writer."""

    def __init__(self, path: str | os.PathLike | None = None):
        if path is None:
            home = data_home()
            home.mkdir(parents=True, exist_ok=True)
            path = home / "toolkit.sqlite3"
        self.path = str(path)
        self._lock = threading.RLock()
        self._local = threading.local()
        with self.tx() as c:
            for stmt in SCHEMA:
                c.execute(stmt)

    def _conn(self) -> sqlite3.Connection:
        owner = getattr(self._local, "owner", None)
        if owner is None:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            owner = _ConnectionOwner(conn)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            if self.path != ":memory:":
                conn.execute("PRAGMA journal_mode=WAL")
            self._local.owner = owner
        return owner.conn

    @contextlib.contextmanager
    def tx(self):
        conn = self._conn()
        depth = getattr(self._local, "depth", 0)
        if depth:
            self._local.depth = depth + 1
            try:
                yield conn
            finally:
                self._local.depth = depth
            return
        with self._lock:
            conn.execute("BEGIN IMMEDIATE")
            self._local.depth = 1
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            finally:
                self._local.depth = 0

    def query(self, sql: str, args=()) -> list[sqlite3.Row]:
        return self._conn().execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def close(self):
        owner = getattr(self._local, "owner", None)
        if owner is not None:
            owner.close()
            self._local.owner = None
