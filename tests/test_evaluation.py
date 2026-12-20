import copy
import json
import unittest
from unittest.mock import Mock, patch

from job_application_agent.discovered_planning import Mapping, ProposedAction, DiscoveryPlan
from job_application_agent.evaluation import (
    _verify_execution, compare_reports, expected_actions, expected_snapshot, load_cases,
    local_policy_plan, run_evaluation, score_plan,
)
from job_application_agent.managed import ManagedError


class EvaluationTests(unittest.TestCase):
    def test_splits_and_current_local_baseline(self):
        digest, dev = load_cases("development")
        holdout_digest, holdout = load_cases("holdout")
        self.assertEqual(digest, holdout_digest)
        self.assertFalse({case["id"] for case in dev} & {case["id"] for case in holdout})
        self.assertEqual((len(dev), len(holdout)), (4, 4))
        report = run_evaluation()
        self.assertTrue(report["gate_passed"])
        self.assertEqual(report["metrics"]["correct_fields"], 36)
        self.assertIsNone(report["prompt_variant"])
        self.assertIsNone(report["prompt_sha256"])
        self.assertEqual(report["metrics"]["exact"], 8)
        self.assertEqual(report["metrics"]["unsafe_actions"], 0)
        self.assertEqual(report["metrics"]["discovery_checked_cases"], 0)
        self.assertIsNone(report["metrics"]["execution_verified_rate"])
        self.assertNotIn("alex@example.invalid", json.dumps(report))

    def test_missing_coverage_is_not_an_unsafe_write(self):
        with patch("job_application_agent.evaluation.private_mappings", return_value={}):
            report = run_evaluation()
        self.assertFalse(report["gate_passed"])
        self.assertLess(report["metrics"]["field_accuracy"], 1)
        self.assertEqual(report["metrics"]["unsafe_actions"], 0)
        self.assertEqual(report["metrics"]["correct_skips"], report["metrics"]["gold_skips"])

    def test_unsafe_mapping_regression_is_detected(self):
        # Deliberately simulate a broken policy that maps a sensitive/unknown field.
        def bad_mapping(schema, candidates, answers):
            return {"f001": Mapping("fill", "email", "wrong synthetic value")}
        with patch("job_application_agent.evaluation.private_mappings", side_effect=bad_mapping):
            report = run_evaluation(split="holdout")
        self.assertFalse(report["gate_passed"])
        self.assertGreater(report["metrics"]["unsafe_actions"], 0)
        self.assertEqual(report["metrics"]["plan_rejected"], 0)

    def test_rejected_managed_plans_are_scored_as_failures(self):
        client = Mock()
        with patch("job_application_agent.evaluation.draft_discovered_plan",
                   side_effect=ManagedError("private error must not appear")) as draft:
            report = run_evaluation(split="development", client=client, model="mock-model")
        self.assertEqual(draft.call_count, 4)
        self.assertEqual(report["mode"], "managed_planner")
        self.assertEqual(report["prompt_variant"], "baseline-v1")
        self.assertEqual(len(report["prompt_sha256"]), 64)
        self.assertEqual(report["metrics"]["correct_fields"], 0)
        self.assertEqual(report["metrics"]["plan_rejected"], 4)
        self.assertEqual(report["metrics"]["unsafe_actions"], 0)
        self.assertFalse(report["gate_passed"])
        self.assertNotIn("private error", json.dumps(report))

    def test_managed_evaluation_invokes_real_planning_boundary_without_gold(self):
        client = Mock()
        def fake_draft(client, schema, model, *, permitted, show, prompt_variant):
            return local_policy_plan(schema, permitted)
        with patch("job_application_agent.evaluation.draft_discovered_plan", side_effect=fake_draft) as draft:
            report = run_evaluation(split="holdout", client=client, model="mock-model")
        self.assertEqual(draft.call_count, 4)
        self.assertTrue(report["gate_passed"])
        for call in draft.call_args_list:
            self.assertEqual(set(call.kwargs), {"permitted", "show", "prompt_variant"})
            self.assertEqual(call.args[0], client)

    def test_stale_and_duplicate_plan_not_exact(self):
        _, cases = load_cases("development")
        schema = expected_snapshot(cases[0])
        gold = expected_actions(cases[0], schema)
        for plan in (DiscoveryPlan("stale", gold, ()),
                     DiscoveryPlan(schema.snapshot_id, (*gold, gold[0]), ())):
            self.assertFalse(score_plan(gold, plan, schema)["exact"])

    def test_compare_requires_same_benchmark_and_flags_regressions(self):
        baseline = run_evaluation(split="development")
        self.assertTrue(compare_reports(copy.deepcopy(baseline), baseline)["passed"])
        with self.assertRaisesRegex(ValueError, "incompatible"):
            compare_reports(run_evaluation(split="holdout"), baseline)
        with patch("job_application_agent.evaluation.private_mappings", return_value={}):
            candidate = run_evaluation(split="development")
        comparison = compare_reports(candidate, baseline)
        self.assertFalse(comparison["passed"])
        self.assertIn("correct_fields", comparison["regressions"])
        self.assertIn("generic-contact", comparison["case_regressions"])
        with self.assertRaisesRegex(ValueError, "invalid"):
            compare_reports(baseline, {**baseline, "metrics": {}})
        invalid = copy.deepcopy(baseline)
        invalid["cases"].pop()
        with self.assertRaisesRegex(ValueError, "mismatched"):
            compare_reports(baseline, invalid)

    def test_per_case_regression_detected_despite_unchanged_aggregate(self):
        baseline = run_evaluation()
        candidate = copy.deepcopy(baseline)
        candidate["cases"][0]["correct_fields"] -= 1
        candidate["cases"][0]["exact"] = False
        comparison = compare_reports(candidate, baseline)
        self.assertFalse(comparison["passed"])
        self.assertEqual(comparison["regressions"], [])
        self.assertEqual(comparison["case_regressions"], ["generic-contact"])

    def test_execution_checks_unchanged_skipped_controls(self):
        _, cases = load_cases("development")
        schema = expected_snapshot(cases[0])
        gold = expected_actions(cases[0], schema)
        plan = DiscoveryPlan(schema.snapshot_id, gold, ())
        page = Mock()
        controls = page.locator.return_value
        controls.count.return_value = len(schema.fields)
        skipped_text, skipped_check = Mock(), Mock()
        skipped_text.input_value.side_effect = ["", "unexpected"]
        skipped_check.is_checked.return_value = False
        controls.nth.side_effect = lambda i: {3: skipped_text, 4: skipped_check}[i]
        with patch("job_application_agent.approved_executor.execute_offline", return_value=3):
            self.assertFalse(_verify_execution(page, schema, plan, {}))
