import unittest
from types import SimpleNamespace as NS
from job_application_agent.approved_executor import execute_offline
from job_application_agent.managed import ManagedError


class ExecutorTests(unittest.TestCase):
    def test_stale_snapshot(self):
        with self.assertRaises(ManagedError):
            execute_offline(None, NS(snapshot_id="a", blockers=()), NS(snapshot_id="b"), {}, b"")

    def test_incomplete_snapshot(self):
        with self.assertRaises(ManagedError):
            execute_offline(None, NS(snapshot_id="a", blockers=("incomplete",)), NS(snapshot_id="a"), {}, b"")
