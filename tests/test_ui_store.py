"""Shared persistence contract; optional isolated PostgreSQL integration."""
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from job_application_agent.ui_store import UIStore, validate_database_url


class StoreContract:
    def exercise_store(self, store):
        store.sync_answers({"First name": "Alex", "Unanswered": None, "Second": "Draft"}, "sha-one",
                           confirm_question="First name")
        rows = {r["question"]: r for r in store.answers("sha-one")}
        self.assertEqual(rows["First name"]["answer"], "Alex")
        self.assertFalse(rows["First name"]["needs_review"])
        self.assertFalse(rows["Unanswered"]["needs_review"])
        self.assertTrue(rows["First name"]["confirmed_at"])
        self.assertTrue(rows["Second"]["needs_review"])
        self.assertIsNone(rows["Second"]["confirmed_at"])
        self.assertTrue(store.answers("sha-two")[0]["needs_review"])
        old = rows["First name"]["updated_at"]
        store.sync_answers({"First name": "Alex", "Unanswered": None}, "sha-two")
        self.assertTrue(store.answers("sha-two")[0]["needs_review"])
        store.sync_answers({"First name": "Alex", "Unanswered": None}, "sha-two", confirm_question="First name")
        self.assertFalse(store.answers("sha-two")[0]["needs_review"])
        self.assertEqual(store.answers("sha-two")[0]["updated_at"], old)
        store.sync_answers({"First name": "Alex", "New answer": "Python"}, "sha-two", confirm_changes=True)
        rows = {r["question"]: r for r in store.answers("sha-two")}
        self.assertEqual(set(rows), {"First name", "New answer"})
        self.assertFalse(rows["New answer"]["needs_review"])
        store.sync_answers({"First name": "Changed externally", "New answer": "Python"}, "sha-two")
        self.assertTrue(store.answers("sha-two")[0]["needs_review"])
        run = store.create_application("https://jobs.example.com/123", "Example", "Engineer", "sha-two")
        self.assertEqual(store.applications()[0]["status"], "running")
        with self.assertRaises(ValueError):
            store.mark_submitted(run)
        store.finish_application(run, "prepared")
        self.assertIsNone(store.applications()[0]["applied_time"])
        store.mark_submitted(run)
        record = store.applications()[0]
        self.assertEqual(record["status"], "submitted_reported")
        self.assertTrue(record["applied_time"])
        self.assertEqual(record["company"], "Example")
        self.assertEqual(record["job_title"], "Engineer")
        self.assertEqual(record["url"], "https://jobs.example.com/123")
        with self.assertRaises(ValueError):
            store.mark_submitted(run)
        interrupted = store.create_application("https://jobs.example.com/456", "Example", "Engineer", "sha-two")
        store.mark_interrupted()
        records = {row["id"]: row for row in store.applications()}
        self.assertEqual(records[interrupted]["status"], "interrupted")
        self.assertIsNone(records[interrupted]["applied_time"])
        settings = {"max_pages": 7, "semantic_search": True, "auto_next": False, "online_paths": frozenset()}
        first = store.create_application("https://jobs.example.com/recovery", "", "", "sha-two", settings)
        trace_id = str(uuid4())
        store.checkpoint(first, stage="Opening Chromium", trace_id=trace_id)
        store.finish_application(first, "failed")
        retry = store.resume_application(first, "sha-two", settings)
        self.assertNotEqual(first, retry)
        app = store.application(first)
        self.assertEqual(app["runs"][1]["trace_id"], trace_id)
        self.assertEqual(app["runs"][1]["stage"], "Opening Chromium")
        self.assertEqual(app["runs"][1]["status"], "failed")
        with self.assertRaises(ValueError):
            store.resume_application(first, "sha-two", settings)
        store.finish_application(first, "prepared", attempt_id=retry)
        self.assertEqual(store.application(first)["runs"][0]["status"], "prepared")
        store.mark_submitted(first)
        with self.assertRaises(ValueError):
            store.resume_application(first, "sha-two", settings)


class SQLiteStoreTests(unittest.TestCase, StoreContract):
    def test_persistence_and_confirmation_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.sqlite3"
            self.exercise_store(UIStore(path))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(UIStore(path).applications()), 3)

    def test_only_explicit_local_postgres_urls(self):
        self.assertEqual(validate_database_url("postgresql://user:pass@127.0.0.1:55432/job_agent"),
                         "postgresql://user:pass@127.0.0.1:55432/job_agent")
        for url in ("postgresql://remote.example.com:5432/db", "postgresql://localhost/db",
                    "postgresql://localhost:5432/db?host=remote.example.com",
                    "postgresql://localhost:5432/", "https://localhost:5432/db"):
            with self.assertRaises(ValueError):
                validate_database_url(url)


@unittest.skipUnless(os.getenv("JOB_AGENT_TEST_DATABASE_URL"), "No isolated PostgreSQL test database configured")
class PostgresStoreTests(unittest.TestCase, StoreContract):
    def test_postgres_contract_in_temporary_schema(self):
        import psycopg
        from psycopg import sql
        dsn = validate_database_url(os.environ["JOB_AGENT_TEST_DATABASE_URL"])
        schema = "ui_test_" + uuid4().hex
        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        class TestStore(UIStore):
            @contextmanager
            def _connect(self):
                with super()._connect() as conn:
                    conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
                    yield conn

        try:
            self.exercise_store(TestStore(Path("unused"), dsn))
        finally:
            with psycopg.connect(dsn) as conn:
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
