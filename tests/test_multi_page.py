"""Page-scoped planning, human navigation and bounded workflow checks."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from job_application_agent import prompts
from job_application_agent.approved_executor import prepare_offline, prepare_pages, validate_page_limit
from job_application_agent.discovery import Field, FormSchema, LocatorCandidate
from job_application_agent.discovered_planning import parse_discovered_plan
from job_application_agent.managed import ManagedError


URL = "https://jobs.example.com/application"
MODEL = "gpt-6-luna"


def form(label, *, url=URL, notices=(), blockers=()):
    return FormSchema(url, (Field("f001", "text", label, "field", "", True, False,
                                  LocatorCandidate("input[id=field]", 0, 1), (), False),),
                      blockers=blockers, human_handoff=True, notices=notices)


def plan(client, schema, model, *, permitted, show):
    actions = [{"field": field.id,
                "action": permitted[field.id].action if field.id in permitted else "skip",
                "profile_key": permitted[field.id].profile_key if field.id in permitted else None}
               for field in schema.fields]
    return parse_discovered_plan(json.dumps({"actions": actions}), schema, permitted=permitted)


class MultiPageTests(unittest.TestCase):
    def setUp(self):
        self.client, self.context, self.page, self.show = Mock(), Mock(), Mock(), Mock()
        self.stage = Mock()
        self.snapshots = self.stage.snapshot
        self.draft = self.stage.draft
        self.execute = self.stage.execute
        self.transition = self.stage.transition
        self.draft.side_effect = plan
        self.execute.return_value = 1
        self.transition.return_value = True
        for target, mock in [
            ("job_application_agent.approved_executor.snapshot_after_handoff", self.snapshots),
            ("job_application_agent.approved_executor.draft_discovered_plan", self.draft),
            ("job_application_agent.approved_executor.execute_offline", self.execute),
            ("job_application_agent.online_handoff.manual_transition", self.transition),
        ]:
            patcher = patch(target, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_pages(self, snapshots, decisions, *, max_pages=2, paths=()):
        self.snapshots.side_effect = snapshots
        ask = Mock(side_effect=decisions)
        return prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                             {}, {}, b"pdf", max_pages=max_pages, online_paths=paths,
                             semantic_search=False, ask=ask, show=self.show)

    def test_searchable_selector_is_manual_and_never_cached(self):
        native = form("Additional experience")
        selector = Field("f002", "combobox", "Phone country code", "", "", True, False,
                         LocatorCandidate("input[id=country]", 0, 1), (), False)
        schema = replace(native, fields=(*native.fields, selector))
        reviewed = self.run_pages([schema], ["RESOLVE", "Built services", "APPROVE", "REVIEWED"], max_pages=1)
        self.assertEqual(reviewed, [{"Additional experience": "Built services"}])
        self.assertEqual(set(self.draft.call_args.kwargs["permitted"]), {"f001"})
        self.assertIn("f002: 'Phone country code' (required)", [call.args[0] for call in self.show.call_args_list])
        self.assertTrue(any("Searchable selectors left for manual" in call.args[0]
                            for call in self.show.call_args_list))

    def test_structured_trace_records_page_plan_answer_and_semantic_consent_without_values(self):
        from job_application_agent.telemetry import required_trace
        trace_client = Mock()
        first = form("PRIVATE_QUESTION_ONE")
        next_field = replace(first.fields[0], id="f002", name="private_name", label="PRIVATE_QUESTION_TWO")
        self.snapshots.side_effect = [replace(first, fields=(*first.fields, next_field))]
        # First decline search and supply a direct answer, then authorize and select a cited draft.
        decisions = ["RESOLVE", "ANSWER", "PRIVATE_DIRECT", "SEARCH", "USE draft", "APPROVE", "REVIEWED"]
        with (
            patch("job_application_agent.telemetry._new_client", return_value=(trace_client, "test")),
            patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
                "resume": ["r001"], "answers": ["q001"],
                "suggestion": {"value": "PRIVATE_DRAFT", "sources": ["r001", "q001"]}, "conflict": False})),
        ):
            with required_trace("application"):
                prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                              {"section_skills": ["PRIVATE_RESUME"]}, {"Project experience": "PRIVATE_SAVED"},
                              b"PRIVATE_PDF", max_pages=1, online_paths=(), semantic_search=True,
                              ask=Mock(side_effect=decisions), show=self.show)
        starts = [c.kwargs for c in trace_client.create_run.call_args_list]
        outputs = {c.args[0]: c.kwargs["outputs"] for c in trace_client.update_run.call_args_list}
        by_name = {c["name"]: c for c in starts}
        self.assertEqual(by_name["page"]["inputs"]["page_number"], 1)
        self.assertEqual(outputs[by_name["discovery"]["id"]]["field_count"], 2)
        searches = [c for c in starts if c["name"] == "semantic_search"]
        self.assertEqual(len(searches), 2)
        self.assertEqual([outputs[c["id"]]["authorized"] for c in searches], [False, True])
        self.assertEqual(outputs[searches[0]["id"]]["search_status"], "declined")
        self.assertEqual(searches[1]["inputs"]["resume_source_count"], 1)
        self.assertEqual(searches[1]["inputs"]["saved_answer_source_count"], 1)
        self.assertTrue(outputs[searches[1]["id"]]["draft_available"])
        human = outputs[by_name["human_resolution"]["id"]]
        self.assertEqual((human["direct_answer_count"], human["semantic_answer_count"]), (1, 1))
        self.assertEqual(outputs[by_name["planning"]["id"]]["fill_count"], 2)
        self.assertTrue(outputs[by_name["approval"]["id"]]["approved"])
        self.assertTrue(outputs[by_name["review"]["id"]]["reviewed"])
        self.assertEqual(outputs[by_name["application"]["id"]]["reviewed_page_count"], 1)
        payload = repr(trace_client.mock_calls)
        self.assertNotIn("PRIVATE_", payload)
        self.assertNotIn("private_name", payload)
        self.assertNotIn("jobs.example.com", payload)
        self.assertNotIn(first.snapshot_id, payload)

    def test_fresh_snapshot_plan_and_typed_answers_on_each_page(self):
        first, second = form("Question one"), form("Question two")
        reviewed = self.run_pages([first, second], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "USE PATHS",
            "RESOLVE", "two", "APPROVE", "REVIEWED",
        ], paths=("/api/save",))
        self.assertEqual(reviewed, [{"Question one": "one"}, {"Question two": "two"}])
        self.assertEqual([call[0] for call in self.stage.mock_calls],
                         ["snapshot", "draft", "execute", "transition", "snapshot", "draft", "execute"])
        self.assertFalse(self.snapshots.call_args_list[0].kwargs["already_isolated"])
        self.assertTrue(self.snapshots.call_args_list[1].kwargs["already_isolated"])
        self.assertEqual(self.transition.call_args.args[:4],
                         (self.context, self.page, "jobs.example.com", frozenset({"/api/save"})))
        first_exec, second_exec = [call.args for call in self.execute.call_args_list]
        self.assertNotEqual(first_exec[2].snapshot_id, second_exec[2].snapshot_id)
        self.assertEqual(first_exec[3]["f001"].value, "one")
        self.assertEqual(second_exec[3]["f001"].value, "two")
        self.page.click.assert_not_called()
        self.page.goto.assert_not_called()

    def test_page_approval_restores_both_resolved_pairs_after_separate_prompts(self):
        first = form("Describe your work")
        second = replace(first.fields[0], id="f002", name="other", label="Additional skills")
        self.snapshots.side_effect = [replace(first, fields=(*first.fields, second))]
        context = []
        published = []
        decisions = iter(["RESOLVE", "ANSWER", "Built services", "SEARCH", "USE draft", "APPROVE", "REVIEWED"])

        def publish(pages):
            snapshot = {"Database experience": "SQL", **pages[-1]}
            published.append(snapshot)
            return snapshot

        def ask(prompt):
            if prompt == prompts.OFFLINE_APPROVAL_PROMPT:
                visible = "\n".join(context)
                self.assertIn("Review resolved questions for this page:", visible)
                self.assertIn("Planned for filling\nQuestion: 'Describe your work'\nAnswer: 'Built services'", visible)
                self.assertIn("Planned for filling\nQuestion: 'Additional skills'\nAnswer: 'Python and SQL'", visible)
            context.clear()
            return next(decisions)

        with patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
            "resume": ["r001"], "answers": ["q001"],
            "suggestion": {"value": "Python and SQL", "sources": ["r001", "q001"]}, "conflict": False
        })) as search:
            selected_model = "gpt-6.2-sol"
            reviewed = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, selected_model,
                {"section_skills": ["Python"]}, {"Database experience": "SQL"}, b"pdf", max_pages=1,
                online_paths=(), semantic_search=True, ask=ask, show=context.append, on_confirmed=publish)
        self.assertEqual(published, [
            {"Database experience": "SQL", "Describe your work": "Built services"},
            {"Database experience": "SQL", "Describe your work": "Built services", "Additional skills": "Python and SQL"},
        ])
        self.assertIn({"id": "q002", "kind": "answer", "question": "Describe your work",
                       "answer": "Built services"}, json.loads(search.call_args.args[2])["candidates"])
        search.assert_called_once()
        self.assertEqual(search.call_args.args[1]["agent"]["model"], selected_model)
        self.assertEqual(self.draft.call_args.args[2], selected_model)
        self.assertEqual(reviewed, [{"Describe your work": "Built services", "Additional skills": "Python and SQL"}])

    def test_wrapper_caches_each_confirmed_answer_even_if_later_page_cancelled(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), TemporaryDirectory() as directory:
                root = Path(directory)
                resume, answers, cache = root / "resume.pdf", root / "answers.json", root / "cache.json"
                resume.write_bytes(b"%PDF-synthetic")
                answers.write_text('{"Database experience":"SQL"}')
                self.snapshots.side_effect = [form("Describe your work"), form("Additional skills", url=URL + "/two")]
                decisions = ["START", "CONTINUE", "RESOLVE", "ANSWER", "Built services",
                             "APPROVE", "REVIEWED", "NEXT", "RESOLVE", "SEARCH", "USE draft"]
                decisions.extend(["CANCEL"] if cancel else ["APPROVE", "REVIEWED"])
                replies = iter(decisions)
                published = []
                first = {"Database experience": "SQL", "Describe your work": "Built services"}

                expected = {**first, "Additional skills": "Python and SQL"}

                def reply(prompt):
                    if prompt == prompts.OFFLINE_APPROVAL_PROMPT:
                        self.assertIn(json.loads(answers.read_text()), [first, expected])
                        self.assertTrue(published)
                    if prompt == prompts.NEXT_PAGE_MANUAL_PROMPT:
                        self.assertEqual(published, [first])
                        self.assertEqual(json.loads(answers.read_text()), first)
                    return next(replies)

                ask = Mock(side_effect=reply)
                with (
                    patch("playwright.sync_api.sync_playwright", return_value=MagicMock()),
                    patch("job_application_agent.approved_executor.launch_chromium", return_value=Mock()),
                    patch("job_application_agent.approved_executor.open_application", return_value=(self.context, self.page)),
                    patch("job_application_agent.approved_executor.cached_resume_candidates",
                          return_value={"section_skills": ["Python"]}),
                    patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
                        "resume": ["r001"], "answers": ["q001"],
                        "suggestion": {"value": "Python and SQL", "sources": ["r001", "q001"]},
                        "conflict": False
                    })) as search,
                ):
                    result = prepare_offline(self.client, URL, MODEL, resume, answers, cache,
                                             max_pages=2, semantic_search=True, ask=ask, show=self.show,
                                             profile_updated=lambda snapshot: published.append(snapshot))
                self.assertEqual(result, not cancel)
                saved = json.loads(answers.read_text())
                self.assertEqual(saved, expected)
                self.assertEqual(published, [first, expected])
                self.assertIn({"id": "q002", "kind": "answer", "question": "Describe your work",
                               "answer": "Built services"}, json.loads(search.call_args.args[2])["candidates"])
                self.assertNotIn(prompts.SAVE_ANSWER_PROMPT, [call.args[0] for call in ask.call_args_list])

    def test_written_feedback_replans_corrected_mapping_before_execution(self):
        self.snapshots.side_effect = [form("GitHub URL")]
        old, new = "https://github.com/old", "https://github.com/new"
        decisions = iter(["RESOLVE", old, f"REVISE Github link is wrong, should be {new} instead",
                          "APPLY", "APPROVE", "REVIEWED"])
        snapshots = []

        def publish(pages):
            snapshots.append(dict(pages[-1]))
            return snapshots[-1]

        def ask(prompt):
            if prompt in (prompts.OFFLINE_APPROVAL_PROMPT, prompts.DRAFT_CORRECTION_CONFIRM):
                self.execute.assert_not_called()
            return next(decisions)

        result = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                               {}, {}, b"pdf", max_pages=1, online_paths=(), semantic_search=False,
                               ask=ask, show=self.show, on_confirmed=publish)
        self.assertEqual(result, [{"GitHub URL": new}])
        self.assertEqual(snapshots, [{"GitHub URL": old}, {"GitHub URL": new}])
        self.assertEqual(self.draft.call_count, 2)
        self.assertEqual(self.execute.call_count, 1)
        self.assertEqual(self.execute.call_args.args[3]["f001"].value, new)

    def test_answer_saved_before_failed_execution(self):
        self.snapshots.side_effect = [form("First name")]
        self.execute.side_effect = ManagedError("Synthetic offline failure")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            resume, answers, cache = root / "resume.pdf", root / "answers.json", root / "cache.json"
            resume.write_bytes(b"%PDF-synthetic")
            answers.write_text("{}")
            published = []
            with (
                patch("playwright.sync_api.sync_playwright", return_value=MagicMock()),
                patch("job_application_agent.approved_executor.launch_chromium", return_value=Mock()) as launch,
                patch("job_application_agent.approved_executor.open_application", return_value=(self.context, self.page)),
                patch("job_application_agent.approved_executor.cached_resume_candidates", return_value={}),
                self.assertRaisesRegex(ManagedError, "Synthetic offline failure")
            ):
                prepare_offline(self.client, URL, MODEL, resume, answers, cache, max_pages=1,
                                semantic_search=False, browser="chrome",
                                ask=Mock(side_effect=["START", "CONTINUE", "RESOLVE", "Test", "APPROVE"]),
                                show=self.show, profile_updated=published.append)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.kwargs, {"headless": False, "browser": "chrome"})
            self.assertEqual(published, [{"First name": "Test"}])
            self.assertEqual(json.loads(answers.read_text()), {"First name": "Test"})

    def test_cancel_new_page_approval_prevents_second_execution(self):
        self.assertIsNone(self.run_pages([form("First"), form("Second")], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT",
            "RESOLVE", "second", "CANCEL",
        ]))
        self.assertEqual(self.draft.call_count, 2)
        self.execute.assert_called_once()

    def test_repeat_ignores_changed_notices_and_retries_without_duplicate_execution(self):
        first = form("First")
        repeat = replace(first, notices=("different handoff notice",))
        second = form("Second")
        reviewed = self.run_pages([first, repeat, second], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT", "RETRY",
            "RESOLVE", "second", "APPROVE", "REVIEWED",
        ])
        self.assertEqual(reviewed, [{"First": "first"}, {"Second": "second"}])
        self.assertEqual(self.draft.call_count, 2)
        self.assertEqual(self.execute.call_count, 2)
        self.assertEqual(self.transition.call_count, 2)
        self.assertEqual([c.args[3]["f001"].value for c in self.execute.call_args_list], ["first", "second"])
        self.page.click.assert_not_called()

    def test_repeated_snapshot_telemetry_is_not_a_workflow_error(self):
        from job_application_agent.telemetry import required_trace
        telemetry_client = Mock()
        first, second = form("First"), form("Second")
        with patch("job_application_agent.telemetry._new_client", return_value=(telemetry_client, "test")):
            with required_trace("application"):
                self.assertEqual(self.run_pages([first, first, second], [
                    "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT", "RETRY",
                    "RESOLVE", "second", "APPROVE", "REVIEWED",
                ]), [{"First": "first"}, {"Second": "second"}])
        outcomes = {c.args[0]: c.kwargs["outputs"]["outcome"] for c in telemetry_client.update_run.call_args_list}
        discoveries = [outcomes[c.kwargs["id"]] for c in telemetry_client.create_run.call_args_list
                       if c.kwargs["name"] == "discovery"]
        self.assertEqual(discoveries, ["ok", "not_completed", "ok"])
        self.assertTrue(all(c.kwargs["error"] is None for c in telemetry_client.update_run.call_args_list))

    def test_repeated_page_can_cancel_without_replaying(self):
        first = form("First")
        self.assertIsNone(self.run_pages([first, first], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT", "CANCEL",
        ]))
        self.draft.assert_called_once()
        self.execute.assert_called_once()

    def test_repeated_page_recovery_can_finish_with_reviewed_pages_only(self):
        first = form("First")
        self.assertEqual(self.run_pages([first, first], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT", "FINISH",
        ]), [{"First": "first"}])
        self.draft.assert_called_once()
        self.execute.assert_called_once()

    def test_agent_next_choice_requires_explicit_selection_and_is_not_offline_auto_next(self):
        from job_application_agent.approved_executor import _next_page_decision
        self.assertEqual(_next_page_decision(Mock(side_effect=["AGENT NEXT", "CANCEL"]), self.show),
                         "AGENT NEXT")
        self.assertEqual(_next_page_decision(Mock(side_effect=["AGENT NEXT", "CANCEL"]), self.show,
                                             auto_next=True), "CANCEL")

    def test_agent_next_advances_without_manual_handoff_and_recovers_without_replay(self):
        from job_application_agent.tool_contracts import NextNavigationResult
        first, second = form("First"), form("Second")
        with patch("job_application_agent.approved_executor.click_next_online", side_effect=[
            NextNavigationResult(status="unchanged", click_attempted=True, network_authorized=True),
            NextNavigationResult(status="advanced", click_attempted=True, network_authorized=True),
        ]) as click:
            result = self.run_pages([first, first, second], [
                "RESOLVE", "one", "APPROVE", "REVIEWED", "AGENT NEXT", "AGENT NEXT",
                "RESOLVE", "two", "APPROVE", "REVIEWED",
            ])
        self.assertEqual(result, [{"First": "one"}, {"Second": "two"}])
        self.assertEqual(click.call_count, 2)
        self.assertEqual(self.execute.call_count, 2)
        self.assertEqual(self.draft.call_count, 2)
        self.transition.assert_not_called()

    def test_manual_online_navigation_choice_is_available_before_first_click(self):
        from job_application_agent.approved_executor import _next_page_decision
        self.assertEqual(_next_page_decision(Mock(side_effect=["MANUAL ONLINE", "CANCEL"]), self.show),
                         "MANUAL ONLINE")
        self.assertEqual(_next_page_decision(Mock(side_effect=["MANUAL ONLINE", "CANCEL"]), self.show,
                                             auto_next=True), "CANCEL")

    def test_manual_online_transition_on_initial_page_and_recovery(self):
        first, second, third = form("First"), form("Second"), form("Third")
        from job_application_agent.telemetry import required_trace
        trace_client = Mock()
        with patch("job_application_agent.telemetry._new_client", return_value=(trace_client, "test")):
            with required_trace("application"):
                reviewed = self.run_pages([first, first, second, third], [
                    "RESOLVE", "one", "APPROVE", "REVIEWED", "MANUAL ONLINE",
                    "MANUAL ONLINE", "RESOLVE", "two", "APPROVE", "REVIEWED", "NEXT",
                    "RESOLVE", "three", "APPROVE", "REVIEWED",
                ], max_pages=3)
        self.assertEqual(reviewed, [{"First": "one"}, {"Second": "two"}, {"Third": "three"}])
        self.assertEqual([c.kwargs.get("normal_network", False) for c in self.transition.call_args_list],
                         [True, True, False])
        self.assertEqual([c.args[3] for c in self.transition.call_args_list], [(), (), ()])
        self.assertEqual(self.execute.call_count, 3)
        self.assertEqual(self.draft.call_count, 3)
        nav_ids = [c.kwargs["id"] for c in trace_client.create_run.call_args_list if c.kwargs["name"] == "navigation"]
        nav_outputs = [c.kwargs["outputs"] for c in trace_client.update_run.call_args_list if c.args[0] in nav_ids]
        self.assertEqual([n["network_mode"] for n in nav_outputs], ["manual_online", "manual_online", "offline"])
        self.assertEqual([n["decision"] for n in nav_outputs], ["manual_online", "manual_online", "next"])
        self.page.click.assert_not_called()

    def test_proactive_online_navigation_before_any_failed_page(self):
        first, second = form("First"), form("Second")
        from job_application_agent.telemetry import required_trace
        trace_client = Mock()
        with patch("job_application_agent.telemetry._new_client", return_value=(trace_client, "test")):
            with required_trace("application"):
                reviewed = self.run_pages([first, second], [
                    "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "/api/PRIVATE_NEXT",
                    "RESOLVE", "two", "APPROVE", "REVIEWED",
                ])
        self.assertEqual(reviewed, [{"First": "one"}, {"Second": "two"}])
        self.assertEqual([call[0] for call in self.stage.mock_calls],
                         ["snapshot", "draft", "execute", "transition", "snapshot", "draft", "execute"])
        self.assertEqual(self.transition.call_args.args[3], frozenset({"/api/PRIVATE_NEXT"}))
        self.assertTrue(self.snapshots.call_args_list[1].kwargs["already_isolated"])
        nav_id = next(c.kwargs["id"] for c in trace_client.create_run.call_args_list if c.kwargs["name"] == "navigation")
        nav = next(c.kwargs["outputs"] for c in trace_client.update_run.call_args_list if c.args[0] == nav_id)
        self.assertEqual(nav["decision"], "online")
        self.assertEqual(nav["network_mode"], "restricted_online")
        self.assertEqual(nav["selected_post_path_count"], 1)
        self.assertEqual(nav["authorized_post_path_count"], 0)  # transition mocked; no live consent
        self.assertNotIn("PRIVATE_NEXT", str(trace_client.mock_calls))

    def test_offline_choice_does_not_use_preconfigured_paths(self):
        self.run_pages([form("First"), form("Second")], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "NEXT",
            "RESOLVE", "two", "APPROVE", "REVIEWED",
        ], paths=("/api/save",))
        self.assertEqual(self.transition.call_args.args[3], ())

    def test_proactive_paths_can_be_reused_or_edited_per_page(self):
        self.run_pages([form("First"), form("Second"), form("Third"), form("Fourth")], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "/api/next",
            "RESOLVE", "two", "APPROVE", "REVIEWED", "ONLINE", "USE PATHS",
            "RESOLVE", "three", "APPROVE", "REVIEWED", "ONLINE", "EDIT PATHS", "/api/another",
            "RESOLVE", "four", "APPROVE", "REVIEWED",
        ], max_pages=4)
        self.assertEqual([c.args[3] for c in self.transition.call_args_list],
                         [frozenset({"/api/next"}), frozenset({"/api/next"}), frozenset({"/api/another"})])

    def test_guided_discovery_offers_candidates_without_authorizing_them(self):
        first, second = form("First"), form("Second")
        self.snapshots.side_effect = [first, first, second]
        decisions = iter(["RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "DISCOVER",
                          "SELECT p02", "RESOLVE", "two", "APPROVE", "REVIEWED"])
        seen = []

        def transition(*args, observed_posts, **kwargs):
            seen.append(args[3])
            if not args[3]:
                observed_posts.update({"/api/not-selected", "/api/selected"})
            return True

        def ask(message):
            if isinstance(message, prompts.NavigationEndpointPrompt):
                self.assertEqual(seen, [()])
                self.assertEqual([(c.id, c.path, c.source) for c in message.candidates], [
                    ("p01", "/api/not-selected", "observed"), ("p02", "/api/selected", "observed")])
            return next(decisions)

        self.transition.side_effect = transition
        result = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL, {}, {}, b"pdf",
                               max_pages=2, online_paths=(), semantic_search=False, ask=ask, show=self.show)
        self.assertEqual(result, [{"First": "one"}, {"Second": "two"}])
        self.assertEqual(seen, [(), frozenset({"/api/selected"})])
        self.assertEqual(self.execute.call_count, 2)
        self.page.click.assert_not_called()

    def test_discovery_without_candidates_stays_in_recovery(self):
        first = form("First")
        result = self.run_pages([first, first], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "DISCOVER", "FINISH",
        ])
        self.assertEqual(result, [{"First": "one"}])
        self.transition.assert_called_once()
        self.assertEqual(self.transition.call_args.args[3], ())
        self.assertTrue(any("No eligible POST paths observed" in str(c) for c in self.show.call_args_list))

    def test_candidate_selection_rejects_unknown_duplicate_unselected_and_unsafe_paths(self):
        from job_application_agent.approved_executor import _configure_transition_paths
        ask = Mock(side_effect=["SELECT p99", "SELECT p01 p01", "SELECT p02"])
        result = _configure_transition_paths(("/api/previous",), {"/api/observed"}, None, ask=ask, show=self.show)
        self.assertEqual(result, frozenset({"/api/observed"}))
        self.assertEqual(ask.call_count, 3)
        self.assertIsNone(_configure_transition_paths((), {"/api/unsafe?secret=x"}, None,
                                                      ask=lambda _: "SELECT p01", show=self.show))
        self.assertIsNone(_configure_transition_paths((), {"/api/observed"}, None,
                                                      ask=lambda _: "BACK", show=self.show))

    def test_candidate_manual_edit_fallback_and_receipt_requirement(self):
        from job_application_agent.approved_executor import _configure_transition_paths
        from types import SimpleNamespace
        expectation = SimpleNamespace(contract=SimpleNamespace(path="/api/receipt"))
        self.assertIsNone(_configure_transition_paths(("/api/receipt",), {"/api/next"}, expectation,
                                                      ask=lambda _: "SELECT p02", show=self.show))
        ask = Mock(side_effect=["EDIT PATHS", "/api/receipt\n/api/next"])
        self.assertEqual(_configure_transition_paths(("/api/receipt",), {"/api/next"}, expectation,
                                                     ask=ask, show=self.show),
                         frozenset({"/api/receipt", "/api/next"}))

    def test_proactive_invalid_paths_or_back_never_trigger_transition(self):
        self.assertEqual(self.run_pages([form("First")], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "https://other.example/api",
            "ONLINE", "", "FINISH",
        ]), [{"First": "one"}])
        self.transition.assert_not_called()

    def test_online_recovery_retry_offline_does_not_reuse_paths(self):
        first, second = form("First"), form("Second")
        self.run_pages([first, first, second], [
            "RESOLVE", "one", "APPROVE", "REVIEWED", "ONLINE", "/api/next", "RETRY",
            "RESOLVE", "two", "APPROVE", "REVIEWED",
        ])
        self.assertEqual([c.args[3] for c in self.transition.call_args_list],
                         [frozenset({"/api/next"}), ()])

    def test_repeated_page_can_authorize_exact_paths_for_manual_retry(self):
        first, second = form("First"), form("Second")
        reviewed = self.run_pages([first, first, second], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT",
            "ONLINE", "/api/next", "RESOLVE", "second", "APPROVE", "REVIEWED",
        ])
        self.assertEqual(reviewed, [{"First": "first"}, {"Second": "second"}])
        self.assertEqual([tuple(c.args[3]) for c in self.transition.call_args_list],
                         [(), ("/api/next",)])
        self.assertEqual(self.execute.call_count, 2)

    def test_repeat_recovery_rejects_unsafe_paths_before_transition(self):
        first = form("First")
        self.assertIsNone(self.run_pages([first, first], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT",
            "ONLINE", "https://other.example.com/api", "CANCEL",
        ]))
        self.transition.assert_called_once()
        self.execute.assert_called_once()

    def test_navigation_retry_limit_does_not_replay_actions_or_consume_page_slots(self):
        first = form("First")
        self.assertEqual(self.run_pages([first] * 5, [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT", "RETRY", "RETRY", "RETRY", "FINISH",
        ]), [{"First": "first"}])
        self.assertEqual(self.transition.call_count, 4)
        self.execute.assert_called_once()
        self.draft.assert_called_once()

    def test_incomplete_next_page_blocks_before_planning(self):
        with self.assertRaisesRegex(ManagedError, "Incomplete discovery"):
            self.run_pages([form("First"), form("Second", blockers=("challenge",))],
                           ["RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT"])
        self.draft.assert_called_once()
        self.execute.assert_called_once()

    def test_finish_stops_without_transition(self):
        reviewed = self.run_pages([form("First")],
                                  ["RESOLVE", "first", "APPROVE", "REVIEWED", "FINISH"])
        self.assertEqual(reviewed, [{"First": "first"}])
        self.transition.assert_not_called()

    def test_one_page_default_needs_no_next_decision(self):
        reviewed = self.run_pages([form("First")],
                                  ["RESOLVE", "first", "APPROVE", "REVIEWED"], max_pages=1)
        self.assertEqual(reviewed, [{"First": "first"}])
        self.transition.assert_not_called()

    def test_cancel_transition_discards_pending_confirmations(self):
        self.transition.return_value = False
        self.assertIsNone(self.run_pages([form("First")], [
            "RESOLVE", "first", "APPROVE", "REVIEWED", "NEXT",
        ]))
        self.snapshots.assert_called_once()
        self.execute.assert_called_once()

    def test_cancel_review_never_navigates(self):
        self.assertIsNone(self.run_pages([form("First")],
                                         ["RESOLVE", "first", "APPROVE", "CANCEL"]))
        self.transition.assert_not_called()

    def test_bounds(self):
        self.assertEqual(validate_page_limit(1), 1)
        self.assertEqual(validate_page_limit(10), 10)
        for value in (0, -1, 11, 1.5, True, "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_page_limit(value)

    def test_confirmation_is_not_reused_for_same_label_on_a_distinct_page(self):
        first = form("Question")
        second = form("Question", url=URL + "/step-two")
        reviewed = self.run_pages([first, second], [
            "RESOLVE", "first answer", "APPROVE", "REVIEWED", "NEXT",
            "RESOLVE", "different answer", "APPROVE", "REVIEWED",
        ])
        self.assertEqual(reviewed, [{"Question": "first answer"}, {"Question": "different answer"}])
        self.assertEqual(self.execute.call_args_list[1].args[3]["f001"].value, "different answer")

    def test_typed_but_skipped_answer_is_not_offered_for_memory(self):
        def skip(client, schema, model, *, permitted, show):
            return parse_discovered_plan(json.dumps({"actions": [
                {"field": field.id, "action": "skip", "profile_key": None}
                for field in schema.fields
            ]}), schema, permitted=permitted)
        self.draft.side_effect = skip
        self.assertEqual(self.run_pages([form("Question")],
            ["RESOLVE", "typed", "APPROVE", "REVIEWED"], max_pages=1), [{}])
        self.assertIn("Skipped by the plan (not applied)\nQuestion: 'Question'\nAnswer: 'typed'",
                      [call.args[0] for call in self.show.call_args_list])

    def test_auto_next_uses_click_tool_not_manual_transition(self):
        self.snapshots.side_effect = [form("First"), form("Second")]
        with patch("job_application_agent.approved_executor.click_next_offline", return_value=True) as click:
            reviewed = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                {}, {}, b"pdf", max_pages=2, online_paths=(), semantic_search=False,
                ask=Mock(side_effect=["RESOLVE", "one", "APPROVE", "REVIEWED", "NEXT",
                                      "RESOLVE", "two", "APPROVE", "REVIEWED"]),
                show=self.show, auto_next=True)
        self.assertEqual(reviewed, [{"First": "one"}, {"Second": "two"}])
        click.assert_called_once()
        self.transition.assert_not_called()

    def test_semantic_search_requires_consent_and_explicit_use_before_planning(self):
        self.snapshots.side_effect = [form("Would you move for the role?")]
        with patch("job_application_agent.semantic_evidence._run_turn",
                   return_value='{"resume":[],"answers":["q001"]}') as search:
            reviewed = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                {}, {"Are you willing to relocate?": "Yes"}, b"pdf", max_pages=1,
                online_paths=(), semantic_search=True,
                ask=Mock(side_effect=["RESOLVE", "SEARCH", "USE q001", "APPROVE", "REVIEWED"]),
                show=self.show)
        self.assertEqual(reviewed, [{"Would you move for the role?": "Yes"}])
        self.assertEqual(self.execute.call_args.args[3]["f001"].value, "Yes")
        search.assert_called_once()
        self.assertNotIn('"value"', search.call_args.args[2])
        self.assertEqual(self.draft.call_args.kwargs["permitted"]["f001"].value, "Yes")

    def test_declined_semantic_search_falls_back_to_local_answer(self):
        self.snapshots.side_effect = [form("Would you move for the role?")]
        with patch("job_application_agent.semantic_evidence._run_turn") as search:
            reviewed = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                {}, {"Are you willing to relocate?": "Yes"}, b"pdf", max_pages=1,
                online_paths=(), semantic_search=True,
                ask=Mock(side_effect=["RESOLVE", "", "No", "APPROVE", "REVIEWED"]), show=self.show)
        self.assertEqual(reviewed, [{"Would you move for the role?": "No"}])
        search.assert_not_called()

    def test_known_exact_question_does_not_invoke_semantic_search(self):
        self.snapshots.side_effect = [form("First name")]
        with patch("job_application_agent.semantic_evidence._run_turn") as search:
            reviewed = prepare_pages(self.client, self.context, self.page, "jobs.example.com", URL, MODEL,
                {}, {"First name": "Alex"}, b"pdf", max_pages=1, online_paths=(),
                semantic_search=True, ask=Mock(side_effect=["APPROVE", "REVIEWED"]), show=self.show)
        self.assertEqual(reviewed, [{}])
        search.assert_not_called()
