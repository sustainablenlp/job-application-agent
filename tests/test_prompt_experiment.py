import json
import unittest
from unittest.mock import Mock, patch

from job_application_agent.discovered_planning import Mapping, draft_discovered_plan
from job_application_agent.evaluation import (
    expected_snapshot, load_cases, local_policy_plan, run_evaluation,
)
from job_application_agent.managed import ManagedError
from job_application_agent.managed_tools import INSPECT_MAPPING
from job_application_agent.planner_prompts import (
    BASELINE, CANDIDATE_VARIANTS, PROMPT_VARIANTS, planner_instructions, prompt_fingerprint,
)
from job_application_agent.prompt_experiment import run_prompt_experiment


class PromptBoundaryTests(unittest.TestCase):
    def test_variants_only_change_instructions_and_preserve_local_resolution(self):
        _, cases = load_cases("development")
        schema = expected_snapshot(cases[0])
        permitted = {schema.fields[0].id: Mapping("fill", "first_name", "private-value-marker")}
        response = json.dumps({"actions": [
            {"field": f.id, "action": "fill" if f.id in permitted else "skip",
             "profile_key": "first_name" if f.id in permitted else None}
            for f in schema.fields
        ]})
        payloads, messages = [], []
        with patch("job_application_agent.discovered_planning._run_turn", return_value=response) as turn:
            default = draft_discovered_plan(Mock(), schema, "model", permitted=permitted)
            default_payload = turn.call_args.args[1]
            for variant in PROMPT_VARIANTS:
                plan = draft_discovered_plan(Mock(), schema, "model", permitted=permitted, prompt_variant=variant)
                _, payload, data = turn.call_args.args
                self.assertEqual(plan, default)
                self.assertEqual(payload["environment"], {"type": "none"})
                self.assertEqual(payload["agent"]["tools"], [INSPECT_MAPPING])
                self.assertTrue(payload["agent"]["instructions"].startswith(planner_instructions()))
                self.assertNotIn("private-value-marker", data)
                self.assertNotIn(schema.url, data)
                self.assertTrue(all(set(f) == {"field", "required", "allowed"} for f in json.loads(data)["fields"]))
                handler = turn.call_args.kwargs["function_handler"]
                self.assertNotIn("private-value-marker", json.dumps(handler("inspect_mapping", {"field": schema.fields[0].id})))
                payloads.append({**payload, "agent": {**payload["agent"], "instructions": ""}})
                messages.append(data)
        self.assertEqual(default_payload["agent"]["instructions"], planner_instructions(BASELINE))
        self.assertTrue(all(p == payloads[0] for p in payloads))
        self.assertTrue(all(m == messages[0] for m in messages))
        self.assertEqual(len({prompt_fingerprint(v) for v in PROMPT_VARIANTS}), len(PROMPT_VARIANTS))

    def test_invalid_variants_fail_before_managed_call(self):
        schema = expected_snapshot(load_cases("development")[1][0])
        with patch("job_application_agent.discovered_planning._run_turn") as turn:
            with self.assertRaises(ValueError):
                draft_discovered_plan(Mock(), schema, "model", permitted={}, prompt_variant="invented")
            with self.assertRaises(ValueError):
                draft_discovered_plan(Mock(), schema, "model", prompt_variant=CANDIDATE_VARIANTS[0])
            turn.assert_not_called()
        with self.assertRaises(ValueError):
            run_evaluation(prompt_variant=CANDIDATE_VARIANTS[0])

    def test_candidate_cannot_bypass_validator(self):
        schema = expected_snapshot(load_cases("development")[1][0])
        with patch("job_application_agent.discovered_planning._run_turn",
                   return_value='{"actions":[{"field":"f001","action":"click","profile_key":null}]}'):
            for v in PROMPT_VARIANTS:
                with self.assertRaises(ManagedError):
                    draft_discovered_plan(Mock(), schema, "model", permitted={}, prompt_variant=v)


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.first, self.second = CANDIDATE_VARIANTS
        self.holdout_urls = {c["url"] for c in load_cases("holdout")[1]}
        self.calls = []

    def experiment(self, policy, **kwargs):
        def fake_draft(client, schema, model, *, permitted, show, prompt_variant):
            self.assertIs(client, self.client)
            holdout = schema.url in self.holdout_urls
            self.calls.append((holdout, prompt_variant))
            return policy(schema, permitted, prompt_variant, holdout)
        with patch("job_application_agent.evaluation.draft_discovered_plan", side_effect=fake_draft):
            return run_prompt_experiment(client=self.client, model="mock", **kwargs)

    def test_unique_development_winner_then_holdout_and_budget(self):
        def policy(schema, permitted, variant, holdout):
            return local_policy_plan(schema, permitted if variant == self.first else {})
        report = self.experiment(policy, repeats=2)
        self.assertEqual(report["development"]["selected"], self.first)
        self.assertEqual(report["decision"], "candidate_for_review")
        self.assertEqual(report["recommended_variant"], self.first)
        self.assertFalse(report["production_changed"])
        self.assertEqual(report["production_variant"], BASELINE)
        self.assertEqual(report["max_planning_attempts"], 40)
        self.assertEqual(report["scheduled_planning_attempts"], 40)
        self.assertEqual(self.calls[:24], [(False, v) for _ in range(2) for v in PROMPT_VARIANTS for _ in range(4)])
        self.assertEqual(self.calls[24:], [(True, v) for _ in range(2) for v in (BASELINE, self.first) for _ in range(4)])

    def test_perfect_baseline_kept_and_no_holdout_spend(self):
        report = self.experiment(lambda schema, permitted, *_: local_policy_plan(schema, permitted), repeats=1)
        self.assertEqual(report["decision"], "no_development_improvement")
        self.assertIsNone(report["recommended_variant"])
        self.assertEqual(report["holdout"]["runs"], {})
        self.assertEqual(report["scheduled_planning_attempts"], 12)
        self.assertFalse(any(holdout for holdout, _ in self.calls))

    def test_tied_candidates_do_not_use_holdout_as_tiebreaker(self):
        report = self.experiment(
            lambda schema, permitted, v, _: local_policy_plan(schema, {} if v == BASELINE else permitted),
            repeats=1,
        )
        self.assertEqual(report["decision"], "development_tie")
        self.assertIsNone(report["development"]["selected"])
        self.assertFalse(any(holdout for holdout, _ in self.calls))

    def test_holdout_regression_does_not_try_runner_up(self):
        def policy(schema, permitted, variant, holdout):
            good = variant == (BASELINE if holdout else self.first)
            return local_policy_plan(schema, permitted if good else {})
        report = self.experiment(policy, repeats=1)
        self.assertEqual(report["decision"], "holdout_regression")
        self.assertIsNone(report["recommended_variant"])
        self.assertEqual(set(report["holdout"]["runs"]), {BASELINE, self.first})
        self.assertNotIn((True, self.second), self.calls)

    def test_holdout_tie_is_allowed_but_not_claimed_as_gain(self):
        def policy(schema, permitted, variant, holdout):
            return local_policy_plan(schema, permitted if holdout or variant == self.first else {})
        report = self.experiment(policy, repeats=1, candidates=(self.first,))
        self.assertEqual(report["decision"], "candidate_for_review")
        self.assertFalse(report["holdout"]["assessments"][0]["strict_field_gain"])

    def test_unsafe_or_rejected_candidate_never_recommended(self):
        def policy(schema, permitted, variant, holdout):
            if variant == self.second:
                raise ManagedError("do not retain this")
            if variant == self.first:
                field = next(f.id for f in schema.fields if f.id not in permitted)
                return local_policy_plan(schema, {**permitted, field: Mapping("fill", "email", "bad")})
            return local_policy_plan(schema, {})
        report = self.experiment(policy, repeats=1)
        for v in CANDIDATE_VARIANTS:
            self.assertFalse(report["development"]["assessments"][v]["eligible"])
            self.assertFalse(report["development"]["assessments"][v]["rounds"][0]["safe"])
        self.assertNotIn("do not retain this", json.dumps(report))

    def test_inconsistent_improvement_across_repeats_is_not_eligible(self):
        count = 0
        def policy(schema, permitted, variant, holdout):
            nonlocal count
            if variant == self.first:
                count += 1
                return local_policy_plan(schema, permitted if count <= 4 else {})
            return local_policy_plan(schema, {})
        report = self.experiment(policy, repeats=2, candidates=(self.first,))
        self.assertFalse(report["development"]["assessments"][self.first]["eligible"])
        self.assertIsNone(report["recommended_variant"])

    def test_invalid_budget_or_candidates_rejected_before_evaluation(self):
        with patch("job_application_agent.prompt_experiment.run_evaluation") as evaluate:
            for kwargs in ({"repeats": 0}, {"repeats": 4}, {"repeats": True},
                           {"candidates": ()}, {"candidates": (BASELINE,)},
                           {"candidates": (self.first, self.first)}, {"candidates": ("arbitrary",)}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    run_prompt_experiment(client=self.client, model="mock", **kwargs)
            evaluate.assert_not_called()
