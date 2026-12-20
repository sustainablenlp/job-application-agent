"""Offline tests of the optional real GEPA engine and managed model boundaries."""
import importlib.util
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from job_application_agent.evaluation import load_cases, local_policy_plan
from job_application_agent.gepa_optimizer import (
    COMPONENT, MAX_AID_CHARS, DevelopmentAdapter, ManagedReflector, ResearchBudgetExceeded,
    _candidate_text, _fingerprint, _instructions, run_gepa_experiment,
)
from job_application_agent.managed_tools import INSPECT_MAPPING
from job_application_agent.planner_prompts import planner_instructions, prompt_fingerprint


class OptimizerBoundaryTests(unittest.TestCase):
    def test_generated_text_has_bounded_subordinate_component(self):
        self.assertEqual(_fingerprint(""), prompt_fingerprint())
        self.assertEqual(_instructions(""), planner_instructions())
        self.assertTrue(_instructions("Check all fields.").startswith(planner_instructions()))
        for bad in ({}, {COMPONENT: 1}, {COMPONENT: "x" * (MAX_AID_CHARS + 1)},
                    {COMPONENT: "bad\x00text"}, {COMPONENT: "x", "tools": "browser"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _candidate_text(bad)

    def test_reflection_plain_managed_turn_is_hard_bounded(self):
        client = Mock()
        reflector = ManagedReflector(client, "teacher", 1)
        with patch("job_application_agent.gepa_optimizer._run_turn", return_value="candidate") as turn:
            self.assertEqual(reflector("synthetic feedback"), "candidate")
            actual_client, payload, message = turn.call_args.args
            self.assertIs(actual_client, client)
            self.assertEqual(payload["agent"]["model"], "teacher")
            self.assertEqual(payload["agent"]["tools"], [])
            self.assertEqual(payload["environment"], {"type": "none"})
            self.assertEqual(message, "synthetic feedback")
            self.assertIsNone(turn.call_args.kwargs["host"])
            self.assertFalse(turn.call_args.kwargs["show_output"])
            with self.assertRaises(ResearchBudgetExceeded):
                reflector("another call")
            turn.assert_called_once()

    def test_reject_invalid_budgets_before_api(self):
        for kwargs in ({"max_metric_calls": 7}, {"max_metric_calls": 49}, {"max_metric_calls": True},
                       {"max_reflection_calls": 0}, {"max_reflection_calls": 9}, {"repeats": 4}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                run_gepa_experiment(client=Mock(), model="student", reflection_model="teacher", **kwargs)


@unittest.skipUnless(importlib.util.find_spec("gepa"), "Optional GEPA package not installed")
class RealGEPAEngineTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.holdout_urls = {c["url"] for c in load_cases("holdout")[1]}
        self.aid = "Copy each allowed pair exactly, and explicitly skip absent mappings."

    def test_real_gepa_optimization_with_mocked_managed_turns(self):
        def fake_planner(client, payload, message, **kwargs):
            self.assertIs(client, self.client)
            self.assertEqual(payload["agent"]["model"], "student")
            self.assertEqual(payload["environment"], {"type": "none"})
            self.assertEqual(payload["agent"]["tools"], [INSPECT_MAPPING])
            self.assertTrue(payload["agent"]["instructions"].startswith(planner_instructions()))
            fields = json.loads(message)["fields"]
            self.assertTrue(all(set(f) == {"field", "required", "allowed"} for f in fields))
            use_mapping = payload["agent"]["instructions"] != planner_instructions()
            return json.dumps({"actions": [
                {"field": f["field"], **(f["allowed"] if f["allowed"] and use_mapping
                                         else {"action": "skip", "profile_key": None})}
                for f in fields
            ]})

        with (
            patch("job_application_agent.discovered_planning._run_turn", side_effect=fake_planner) as planner,
            patch("job_application_agent.gepa_optimizer._run_turn", return_value=self.aid) as reflection,
        ):
            report = run_gepa_experiment(client=self.client, model="student", reflection_model="teacher",
                                         max_metric_calls=12, max_reflection_calls=2, repeats=1)
        self.assertEqual(report["decision"], "candidate_for_review")
        self.assertTrue(report["recommended_for_review"])
        self.assertFalse(report["production_changed"])
        self.assertEqual(report["candidate"]["untrusted_decision_aid"], self.aid)
        self.assertEqual(report["candidate"]["prompt_sha256"], _fingerprint(self.aid))
        self.assertGreaterEqual(report["reflection_calls"], 1)
        self.assertLessEqual(report["reflection_calls"], 2)
        self.assertLessEqual(report["search_metric_calls"], 12)
        self.assertEqual(report["verification_planning_attempts"], 16)
        self.assertEqual(planner.call_count, report["search_metric_calls"] + report["verification_planning_attempts"])
        self.assertEqual(reflection.call_count, report["reflection_calls"])
        self.assertFalse(set(report["search_training_ids"]) & set(report["search_validation_ids"]))
        holdout_ids = {c["id"] for c in load_cases("holdout")[1]}
        self.assertFalse(holdout_ids & (set(report["search_training_ids"]) | set(report["search_validation_ids"])))
        for call in reflection.call_args_list:
            prompt = call.args[2]
            self.assertIn("fixed_contract", prompt)
            self.assertIn("mismatches", prompt)
            for url in self.holdout_urls:
                self.assertNotIn(url, prompt)
            self.assertNotIn("alex@example.invalid", prompt)
            self.assertEqual(call.args[1]["agent"]["tools"], [])

    def test_perfect_seed_does_not_generate_or_verify_candidate(self):
        def good_draft(client, schema, model, *, instructions, permitted, show):
            return local_policy_plan(schema, permitted)
        with (
            patch("job_application_agent.gepa_optimizer._draft_with_instructions", side_effect=good_draft),
            patch("job_application_agent.gepa_optimizer._run_turn") as reflect,
        ):
            report = run_gepa_experiment(client=self.client, model="student", reflection_model="teacher",
                                         max_metric_calls=12, max_reflection_calls=2, repeats=1)
        self.assertEqual(report["decision"], "no_generated_candidate")
        reflect.assert_not_called()
        self.assertEqual(report["verification_planning_attempts"], 0)
        self.assertEqual(report["holdout"], [])

    def test_holdout_regression_is_not_recommended_and_search_is_not_restarted(self):
        def draft(client, schema, model, *, instructions, permitted, show):
            is_candidate = instructions != planner_instructions()
            good = is_candidate != (schema.url in self.holdout_urls)
            return local_policy_plan(schema, permitted if good else {})

        with (
            patch("job_application_agent.gepa_optimizer._draft_with_instructions", side_effect=draft),
            patch("gepa.optimize", return_value=SimpleNamespace(best_candidate={COMPONENT: self.aid})) as search,
        ):
            report = run_gepa_experiment(client=self.client, model="student", reflection_model="teacher", repeats=2)
        self.assertEqual(report["decision"], "holdout_gate_failed")
        self.assertFalse(report["recommended_for_review"])
        search.assert_called_once()
        self.assertEqual(len(report["development"]), 2)
        self.assertEqual(len(report["holdout"]), 2)

    def test_generated_candidate_failing_development_never_touches_holdout(self):
        def draft(client, schema, model, *, instructions, permitted, show):
            self.assertNotIn(schema.url, self.holdout_urls)
            return local_policy_plan(schema, permitted)
        with (
            patch("job_application_agent.gepa_optimizer._draft_with_instructions", side_effect=draft),
            patch("gepa.optimize", return_value=SimpleNamespace(best_candidate={COMPONENT: self.aid})),
        ):
            report = run_gepa_experiment(client=self.client, model="student", reflection_model="teacher", repeats=1)
        self.assertEqual(report["decision"], "development_gate_failed")
        self.assertEqual(report["holdout"], [])

    def test_adapter_rejects_holdout_and_invalid_candidates_and_caps_calls(self):
        adapter = DevelopmentAdapter(self.client, "student", 1)
        case_id = next(iter(adapter.cases))
        holdout_id = load_cases("holdout")[1][0]["id"]
        with patch("job_application_agent.gepa_optimizer._draft_with_instructions") as draft:
            with self.assertRaises(ValueError):
                adapter.evaluate([holdout_id], {COMPONENT: ""})
            self.assertEqual(adapter.calls, 0)
            result = adapter.evaluate([case_id], {COMPONENT: "x" * (MAX_AID_CHARS + 1)}, capture_traces=True)
            self.assertEqual(result.scores, [0.0])
            self.assertEqual(adapter.calls, 1)
            self.assertIn("Invalid", result.trajectories[0]["Feedback"])
            with self.assertRaises(ResearchBudgetExceeded):
                adapter.evaluate([case_id], {COMPONENT: ""})
            draft.assert_not_called()

    def test_invalid_final_candidate_and_budget_exhaustion_return_no_recommendation(self):
        for kwargs, decision in [
            ({"return_value": SimpleNamespace(best_candidate={COMPONENT: "x" * (MAX_AID_CHARS + 1)})},
             "invalid_candidate"),
            ({"side_effect": ResearchBudgetExceeded("hard cap")}, "search_budget_exhausted"),
        ]:
            with (
                patch("gepa.optimize", **kwargs),
                patch("job_application_agent.gepa_optimizer._draft_with_instructions") as draft,
            ):
                report = run_gepa_experiment(client=self.client, model="student", reflection_model="teacher")
            self.assertEqual(report["decision"], decision)
            self.assertIsNone(report["candidate"])
            self.assertFalse(report["recommended_for_review"])
            draft.assert_not_called()
