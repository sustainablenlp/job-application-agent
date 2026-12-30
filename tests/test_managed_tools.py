import unittest
from types import SimpleNamespace as NS
from job_application_agent.managed_tools import mapping_handler, INSPECT_MAPPING
from job_application_agent.managed import ManagedError


class ManagedToolsTests(unittest.TestCase):
    def test_opaque_result(self):
        handler = mapping_handler(NS(fields=[NS(id="f1", required=True)]),
                                  {"f1": NS(action="fill", profile_key="email", value="private@example.com")})
        self.assertEqual(handler("inspect_mapping", {"field": "f1"}),
                         {"field": "f1", "required": True,
                          "allowed": {"action": "fill", "profile_key": "email"}})
        self.assertEqual(INSPECT_MAPPING["type"], "function")
        for name, args in [("search_resume", {"field": "f1"}),
                           ("inspect_mapping", {"field": 1}),
                           ("inspect_mapping", {"field": "f1", "schema": {}}),
                           ("inspect_mapping", '{"field":"f1","field":"f1"}'),
                           ("inspect_mapping", {"field": "unknown"}),
                           ("inspect_mapping", {"field": "f1", "extra": True})]:
            with self.assertRaises(ManagedError):
                handler(name, args)

    def test_managed_result_contract_rejects_unknown_action(self):
        handler = mapping_handler(NS(fields=[NS(id="f1", required=True)]),
                                  {"f1": NS(action="PRIVATE_ACTION", profile_key="email")})
        with self.assertRaises(ManagedError) as error:
            handler("inspect_mapping", {"field": "f1"})
        self.assertNotIn("PRIVATE_ACTION", str(error.exception))
