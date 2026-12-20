import unittest
from types import SimpleNamespace as NS
from job_application_agent.private_planning import private_mappings
from job_application_agent.discovered_planning import parse_discovered_plan


class PrivatePlanningTests(unittest.TestCase):
    def test_local_values(self):
        schema = NS(snapshot_id="snapshot", fields=[
            NS(id="a", label="Email", kind="email", disabled=False, locator=True, required=True),
            NS(id="b", label="First name", kind="text", disabled=False, locator=True, required=True),
        ])
        permitted = private_mappings(schema, {"email": ["private@example.com"]}, {})
        self.assertEqual(set(permitted), {"a"})
        plan = parse_discovered_plan(
            '{"actions":[{"field":"a","action":"fill","profile_key":"email"},{"field":"b","action":"skip","profile_key":null}]}',
            schema, permitted=permitted)
        self.assertEqual(plan.actions[0].value, "private@example.com")
        self.assertEqual(plan.unresolved_required, ("b",))
