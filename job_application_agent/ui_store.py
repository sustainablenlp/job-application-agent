"""Local UI profile metadata and application ledger (SQLite or local PostgreSQL)."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4


APPLICATION_STATES = ("running", "prepared", "handoff_complete", "cancelled", "failed",
                      "interrupted", "submitted_reported")
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS common_answers (
        question TEXT PRIMARY KEY, answer TEXT,
        created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL,
        confirmed_at TIMESTAMPTZ, resume_sha256 TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS applications (
        id TEXT PRIMARY KEY, url TEXT NOT NULL, company TEXT NOT NULL,
        job_title TEXT NOT NULL, resume_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running','prepared','handoff_complete',
                   'cancelled','failed','interrupted','submitted_reported')),
        created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL,
        applied_time TIMESTAMPTZ
    )""",
    """CREATE TABLE IF NOT EXISTS application_runs (
        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES applications(id),
        settings TEXT NOT NULL, stage TEXT NOT NULL, trace_id TEXT,
        status TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL
    )""",
)


def now():
    return datetime.now(timezone.utc).isoformat()


def _serialize(row):
    return {key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in dict(row).items()}


def validate_database_url(url):
    """Only explicit loopback PostgreSQL URLs, without connection overrides."""
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"postgres", "postgresql"} or
                parts.hostname not in {"localhost", "127.0.0.1", "::1"} or
                parts.query or parts.fragment or not parts.path.strip("/") or
                not parts.port or any(ch.isspace() or ord(ch) < 32 for ch in url)):
            raise ValueError
    except ValueError:
        raise ValueError("Use an explicit loopback PostgreSQL URL with port and database, without query parameters.") from None
    return url


class UIStore:
    """Local ledger store; the existing private JSON answer bank remains the runner input."""

    def __init__(self, path: Path, database_url=None):
        self.path = path
        self.database_url = validate_database_url(database_url) if database_url else None
        self.backend = "postgresql" if self.database_url else "sqlite"
        if not self.database_url:
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
            os.chmod(path, 0o600)
        with self._connect() as conn:
            for statement in SCHEMA:
                conn.execute(statement)

    @contextmanager
    def _connect(self):
        if self.database_url:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError:
                raise ValueError("Install the PostgreSQL extra: make install-ui-postgres.") from None
            try:
                hostaddr = "::1" if urlsplit(self.database_url).hostname == "::1" else "127.0.0.1"
                conn = psycopg.connect(self.database_url, hostaddr=hostaddr, connect_timeout=5, row_factory=dict_row)
            except psycopg.Error:
                raise ValueError("Unable to connect to the configured local PostgreSQL database.") from None
        else:
            conn = sqlite3.connect(self.path, timeout=5)
            conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _exec(self, conn, sql, args=()):
        return conn.execute(sql.replace("?", "%s") if self.database_url else sql, args)

    def sync_answers(self, answers, digest, *, confirm_question=None, confirm_changes=False):
        """Mirror current answers; never refresh untouched confirmations implicitly."""
        stamp = now()
        with self._connect() as conn:
            previous = {row["question"]: dict(row) for row in conn.execute("SELECT * FROM common_answers")}
            for question, value in answers.items():
                old = previous.pop(question, None)
                changed = old is None or old["answer"] != value
                confirmed = value is not None and bool(value.strip()) and (
                    question == confirm_question or (changed and confirm_changes))
                confirmed_at = stamp if confirmed else (old["confirmed_at"] if old and not changed else None)
                reviewed_digest = digest if confirmed else (old["resume_sha256"] if old and not changed else None)
                if old is None:
                    self._exec(conn, """INSERT INTO common_answers
                        (question, answer, created_at, updated_at, confirmed_at, resume_sha256)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                        (question, value, stamp, stamp, confirmed_at, reviewed_digest))
                elif changed or confirmed:
                    self._exec(conn, """UPDATE common_answers SET answer=?, updated_at=?,
                        confirmed_at=?, resume_sha256=? WHERE question=?""",
                        (value, stamp if changed else old["updated_at"], confirmed_at,
                         reviewed_digest, question))
            for question in previous:
                self._exec(conn, "DELETE FROM common_answers WHERE question=?", (question,))

    def answers(self, digest):
        with self._connect() as conn:
            rows = [_serialize(row) for row in conn.execute(
                "SELECT * FROM common_answers ORDER BY question").fetchall()]
        for row in rows:
            row["needs_review"] = bool(row["answer"] and row["answer"].strip()) and (
                not row["confirmed_at"] or not digest or row["resume_sha256"] != digest)
        return rows

    def create_application(self, url, company, title, digest, settings=None):
        run_id, stamp = uuid4().hex, now()
        with self._connect() as conn:
            self._exec(conn, """INSERT INTO applications
                (id,url,company,job_title,resume_sha256,status,created_at,updated_at,applied_time)
                VALUES (?,?,?,?,?,?,?,?,NULL)""",
                (run_id, url, company, title, digest, "running", stamp, stamp))
            if settings is not None:
                self._insert_run(conn, run_id, run_id, settings, stamp)
        return run_id

    def _insert_run(self, conn, run_id, application_id, settings, stamp):
        self._exec(conn, """INSERT INTO application_runs
            (id,application_id,settings,stage,created_at,status) VALUES (?,?,?,?,?,?)""",
            (run_id, application_id, json.dumps({**settings, "online_paths": sorted(settings.get("online_paths", []))}), "Starting", stamp, "running"))

    def application(self, application_id):
        with self._connect() as conn:
            row = self._exec(conn, "SELECT * FROM applications WHERE id=?", (application_id,)).fetchone()
            if row is None:
                raise ValueError("Unknown application.")
            return self._with_runs(conn, row)

    def _with_runs(self, conn, row):
        result = _serialize(row)
        runs = self._exec(conn, """SELECT * FROM application_runs WHERE application_id=?
            ORDER BY created_at DESC, id DESC""", (row["id"],)).fetchall()
        result["runs"] = [_serialize(run) for run in runs]
        for run in result["runs"]:
            run["settings"] = json.loads(run["settings"])
        return result

    def resume_application(self, application_id, digest, settings):
        run_id, stamp = uuid4().hex, now()
        with self._connect() as conn:
            changed = self._exec(conn, """UPDATE applications SET status='running',
                resume_sha256=?,updated_at=? WHERE id=? AND status IN ('failed','interrupted','cancelled')
                AND applied_time IS NULL""", (digest, stamp, application_id))
            if changed.rowcount != 1:
                raise ValueError("Only stopped, interrupted or cancelled unsubmitted applications can resume.")
            self._insert_run(conn, run_id, application_id, settings, stamp)
        return run_id

    def checkpoint(self, run_id, *, stage=None, trace_id=None):
        with self._connect() as conn:
            if stage is not None:
                self._exec(conn, "UPDATE application_runs SET stage=? WHERE id=?", (stage, run_id))
            if trace_id is not None:
                self._exec(conn, "UPDATE application_runs SET trace_id=? WHERE id=?", (trace_id, run_id))

    def finish_application(self, run_id, status, *, attempt_id=None):
        if status not in {"prepared", "handoff_complete", "cancelled", "failed"}:
            raise ValueError("Invalid application outcome.")
        with self._connect() as conn:
            self._exec(conn, "UPDATE applications SET status=?,updated_at=? WHERE id=? AND status='running'",
                       (status, now(), run_id))
            self._exec(conn, "UPDATE application_runs SET status=? WHERE id=? AND status='running'",
                       (status, attempt_id or run_id))

    def mark_interrupted(self):
        with self._connect() as conn:
            self._exec(conn, "UPDATE applications SET status='interrupted',updated_at=? WHERE status='running'",
                       (now(),))
            conn.execute("UPDATE application_runs SET status='interrupted' WHERE status='running'")

    def mark_submitted(self, run_id):
        stamp = now()
        with self._connect() as conn:
            result = self._exec(conn, """UPDATE applications SET status='submitted_reported',
                updated_at=?,applied_time=? WHERE id=? AND status IN ('prepared','handoff_complete')""",
                (stamp, stamp, run_id))
            if result.rowcount != 1:
                raise ValueError("Only a finished preparation or handoff can be marked submitted.")

    def applications(self):
        with self._connect() as conn:
            return [self._with_runs(conn, row) for row in conn.execute(
                "SELECT * FROM applications ORDER BY updated_at DESC LIMIT 200").fetchall()]
