import unittest
from types import SimpleNamespace
from job_application_agent.planning_loop import run_planning_loop
from job_application_agent.managed import ManagedError


class PlanningLoopTests(unittest.TestCase):
    def setUp(self):
        self.schema = SimpleNamespace(fields=[SimpleNamespace(id="f1", required=True)])
        self.mappings = {"f1": SimpleNamespace(action="fill", profile_key="email", value="private@example.com")}

    def test_tool_then_plan(self):
        def turn(observations):
            if not observations:
                return '{"tool":"inspect_mapping","field":"f1"}'
            self.assertEqual(observations, [{"field": "f1", "required": True,
                "allowed": {"action": "fill", "profile_key": "email"}}])
            return '{"actions":[]}'
        self.assertEqual(run_planning_loop(self.schema, self.mappings, turn), '{"actions":[]}')

    def test_budget(self):
        with self.assertRaises(ManagedError):
            run_planning_loop(self.schema, self.mappings,
                lambda _: '{"tool":"inspect_mapping","field":"f1"}', max_turns=2)

    def test_unknown_tool(self):
        with self.assertRaises(ManagedError):
            run_planning_loop(self.schema, self.mappings,
                lambda _: '{"tool":"search_resume","field":"f1"}')
