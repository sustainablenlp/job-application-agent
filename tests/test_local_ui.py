"""Actual loopback HTTP tests with synthetic PDF and the existing runner I/O contract."""
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, DecodedStreamObject, NameObject
from job_application_agent import prompts
from job_application_agent.tools import load_resume_evidence, load_common_answers, evidence_session, publish_confirmed_snapshot
from job_application_agent.human_evidence import resolve_required, correction_mapping
from job_application_agent.draft_feedback import choose_correction
from job_application_agent.local_ui import UIHTTPServer
from job_application_agent.managed import ManagedError
from job_application_agent.ui_runtime import LocalUI


def synthetic_pdf(skill="Python"):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    name = NameObject
    font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                             name("/BaseFont"): name("/Helvetica")})
    page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({
        name("/F1"): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 10 700 Td (Skills) Tj 0 -20 Td ({skill}) Tj ET".encode())
    page[name("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def synthetic_runner(client, url, model, resume, answers, cache, *, ask, show, cancelled, **options):
    if ask(prompts.PREPARE_START_PROMPT) != "START":
        return False
    candidates = load_resume_evidence(resume, cache, ask=ask)
    configured = load_common_answers(answers)
    show("Sign in manually and navigate.")
    if ask(prompts.PREPARE_CONTINUE_PROMPT) != "CONTINUE":
        return False
    if ask(prompts.RESOLVE_QUESTIONS_PROMPT) != "RESOLVE":
        return False
    evidence = None
    if options.get("semantic_search"):
        evidence = evidence_session(candidates, configured, client=client, model=model, ask=ask, show=show)
    question = "Programming languages" if url.endswith("/another") else "Languages"
    schema = NS(fields=[NS(id="f001", kind="text", label=question, required=True,
                           disabled=False, locator=NS(matches=1))])
    confirmed = {}
    latest = configured

    def save(question, value):
        nonlocal latest
        updated = publish_confirmed_snapshot(answers, configured, latest, [confirmed], show=show)
        if updated != latest and options.get("profile_updated") is not None:
            options["profile_updated"](updated)
        latest = updated
        if evidence is not None:
            evidence.refresh_answers(latest)

    resolved = resolve_required(schema, {}, ask=ask, show=show, evidence_tools=evidence,
                                confirmed=confirmed, on_answer=save)
    while True:
        reply = resolved["f001"].value if "f001" in resolved else ""
        show(json.dumps({"actions": [{"field": "f001", "value": reply}]}))
        decision = ask(prompts.OFFLINE_APPROVAL_PROMPT)
        if decision == "APPROVE":
            break
        if not decision.startswith("REVISE "):
            return False
        outcome, target, value = choose_correction(schema, decision[7:], ask=ask, show=show)
        if outcome == "CANCEL":
            return False
        if outcome == "APPLY":
            resolved.pop("f001", None)
            if value is not None:
                field_id, mapping = correction_mapping(target, value)
                resolved[field_id] = mapping
                confirmed[question] = value
                save(question, value)
                show(f"Confirmed correction: {question!r} = {value!r}")
    show("Verified 1 approved control locally.")
    if ask(prompts.OFFLINE_REVIEW_PROMPT) != "REVIEWED":
        return False
    if options.get("max_pages") == 2:
        return ask(prompts.NEXT_PAGE_MANUAL_PROMPT) == "FINISH"
    return True


class UIHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runner = Mock(wraps=synthetic_runner)
        self.client = NS(list_models=Mock(return_value=["gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra", "gpt-custom-model-2026"]))
        with patch.dict(os.environ, {"OPENAI_AGENT_MODEL": ""}):
            self.service = LocalUI(Path(self.temp.name), runner=self.runner, client_factory=lambda: self.client)
        self.addCleanup(self.service.close)
        self.server = UIHTTPServer(self.service, 0)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.stop_server)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(2)

    def request(self, path, body=None, *, token=True, origin=True, host=None, content_type="application/json"):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        headers = {}
        if host is not None:
            headers["Host"] = host
        if token:
            headers["X-Job-Agent-Token"] = self.server.token
        if body is not None:
            headers["Content-Type"] = content_type
            if origin:
                headers["Origin"] = self.origin if origin is True else origin
            if isinstance(body, dict):
                body = json.dumps(body).encode()
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        payload = response.read()
        result = json.loads(payload) if response.getheader("Content-Type").startswith("application/json") else payload
        conn.close()
        return response.status, result, dict(response.getheaders())

    def state(self):
        status, response, _ = self.request("/api/state")
        self.assertEqual(status, 200, response)
        return response

    def post(self, path, body, **kwargs):
        status, response, _ = self.request(path, body, **kwargs)
        self.assertEqual(status, 200, response)
        return response

    def wait(self, predicate):
        for _ in range(200):
            state = self.state()
            if predicate(state):
                return state
            time.sleep(.01)
        self.fail("Timed out waiting for UI state")

    def confirm_answer(self, question, answer, *, previous_question=None, previous_answer=None):
        return self.post("/api/answers/confirm", {"question": question, "answer": answer,
            "previous_question": previous_question, "previous_answer": previous_answer,
            "resume_sha256": self.state()["profile"]["resume"]["sha256"]})

    def profile(self):
        self.post("/api/resume", synthetic_pdf(), content_type="application/pdf")
        self.post("/api/answers", {"First name": "Alex", "Unknown": None})
        return self.confirm_answer("First name", "Alex", previous_question="First name", previous_answer="Alex")

    def answer(self, value):
        state = self.wait(lambda s: s["run"] and s["run"]["prompt"])
        run = state["run"]
        prompt = run["prompt"]
        self.post("/api/respond", {"run_id": run["id"], "prompt_id": prompt["id"], "value": value})
        return prompt

    def test_assets_and_host_origin_token_guards(self):
        status, html, headers = self.request("/", token=False)
        self.assertEqual(status, 200)
        self.assertIn(self.server.token.encode(), html)
        self.assertIn(b"id=\"job-form\"", html)
        self.assertIn(b'value="7" required', html)
        self.assertIn(b'<select id="model" required><option value="gpt-6-luna" selected>', html)
        self.assertIn(b'<option value="gpt-6.3-astra">', html)
        self.assertNotIn(b'<datalist', html)
        self.assertEqual(self.state()["model"], "gpt-6-luna")
        self.assertIn(b'id="semantic" type="checkbox" checked', html)
        self.assertIn(b'<option value="chrome-for-testing" selected>', html)
        self.assertIn(b'<option value="chrome">', html)
        self.assertIn(b'role="tooltip"', html)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for path in ("/app.js", "/styles.css"):
            self.assertEqual(self.request(path, token=False)[0], 200)
        self.assertEqual(self.request("/api/state", token=False)[0], 403)
        self.assertEqual(self.request("/", host="evil.example.com")[0], 403)
        self.assertEqual(self.request("/api/answers", {}, origin="https://evil.example.com")[0], 403)
        self.assertEqual(self.request("/api/answers", {}, origin=False)[0], 403)
        self.assertEqual(self.request("/api/answers", {}, token=False)[0], 403)
        self.assertEqual(self.request("/../ui.sqlite3")[0], 404)

    def test_resume_cache_and_answer_refresh(self):
        profile = self.profile()
        self.assertTrue(profile["ready"])
        self.assertEqual(profile["resume"]["status"], "unchanged")
        self.assertIn("Python", self.service.profile.cache.read_text())
        self.assertEqual(self.service.profile.resume.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.request("/api/answers/preview", b'{"x":"a","x":"b"}')[0], 400)
        self.assertEqual(self.request("/api/resume", b"bad", content_type="application/pdf")[0], 400)
        self.assertTrue(self.state()["profile"]["ready"])
        current = self.service.profile.digest()
        self.post("/api/resume", synthetic_pdf("SQL"), content_type="application/pdf")
        self.assertNotEqual(self.service.profile.digest(), current)
        self.assertEqual(self.state()["profile"]["needs_review"], 1)
        self.assertEqual(self.request("/api/applications", {"url": "https://jobs.example.com/app"})[0], 400)
        self.assertFalse(self.post("/api/answers", {"First name": "Alex", "Unknown": None})["ready"])
        self.assertTrue(self.confirm_answer("First name", "Alex", previous_question="First name",
                                            previous_answer="Alex")["ready"])
        self.assertEqual(self.request("/api/applications", {"url": "https://jobs.example.com/app",
            "max_pages": 2, "auto_next": True, "post_paths": ["/api/submit"]})[0], 400)

    def test_individual_confirmation_drafts_and_edits(self):
        self.post("/api/resume", synthetic_pdf(), content_type="application/pdf")
        profile = self.post("/api/answers", {"A": "Yes", "B": "No", "Unknown": None})
        self.assertFalse(profile["ready"])
        self.assertEqual(profile["needs_review"], 2)
        self.assertTrue(all(row["confirmed_at"] is None for row in profile["answers"]))
        self.assertEqual(self.request("/api/answers/confirm", {"A": "Yes", "B": "No"})[0], 400)
        profile = self.confirm_answer("A", "Yes", previous_question="A", previous_answer="Yes")
        rows = {row["question"]: row for row in profile["answers"]}
        self.assertTrue(rows["A"]["confirmed_at"])
        self.assertIsNone(rows["B"]["confirmed_at"])
        self.assertFalse(profile["ready"])
        self.assertEqual(profile["needs_review"], 1)
        self.assertEqual(self.request("/api/applications", {"url": "https://jobs.example.com/app"})[0], 400)
        # Imported identical values don't reconfirm any row.
        self.assertEqual(self.post("/api/answers", {"A": "Yes", "B": "No"})["needs_review"], 1)
        profile = self.confirm_answer("B", "No", previous_question="B", previous_answer="No")
        self.assertTrue(profile["ready"])
        # Changing the resume requires separate re-confirmations too.
        updated = self.post("/api/resume", synthetic_pdf("SQL"), content_type="application/pdf")
        self.assertEqual(updated["needs_review"], 2)
        profile = self.confirm_answer("A", "Yes", previous_question="A", previous_answer="Yes")
        rows = {row["question"]: row for row in profile["answers"]}
        self.assertFalse(rows["A"]["needs_review"])
        self.assertTrue(rows["B"]["needs_review"])
        self.assertFalse(profile["ready"])
        profile = self.confirm_answer("B", "No", previous_question="B", previous_answer="No")
        self.assertTrue(profile["ready"])
        old_a = rows["A"]["confirmed_at"]
        profile = self.confirm_answer("B renamed", "New", previous_question="B", previous_answer="No")
        rows = {row["question"]: row for row in profile["answers"]}
        self.assertNotIn("B", rows)
        self.assertEqual(rows["A"]["confirmed_at"], old_a)
        self.assertEqual(rows["B renamed"]["answer"], "New")
        self.assertTrue(rows["B renamed"]["confirmed_at"])
        self.assertTrue(profile["ready"])
        self.assertEqual(load_common_answers(self.service.profile.answers), {"A": "Yes", "B renamed": "New", "Unknown": None})
        stale = {"question": "A", "answer": "changed", "previous_question": "A",
                 "previous_answer": "wrong", "resume_sha256": profile["resume"]["sha256"]}
        self.assertEqual(self.request("/api/answers/confirm", stale)[0], 400)
        stale.update(previous_answer="Yes", resume_sha256="stale resume")
        self.assertEqual(self.request("/api/answers/confirm", stale)[0], 400)
        self.assertEqual(self.request("/api/answers/confirm", {**stale, "resume_sha256": profile["resume"]["sha256"],
            "question": "B renamed"})[0], 400)
        profile = self.post("/api/answers", {"A": "Updated"})
        rows = {row["question"]: row for row in profile["answers"]}
        self.assertEqual(profile["needs_review"], 1)
        self.assertIsNone(rows["A"]["confirmed_at"])
        self.assertTrue(rows["B renamed"]["confirmed_at"])
        profile = self.post("/api/answers/remove", {"previous_question": "A", "previous_answer": "Updated"})
        self.assertTrue(profile["ready"])
        self.assertEqual({row["question"] for row in profile["answers"]}, {"B renamed", "Unknown"})

    def test_manual_add_unknown_and_empty_bank(self):
        self.post("/api/resume", synthetic_pdf(), content_type="application/pdf")
        self.assertFalse(self.state()["profile"]["ready"])
        self.assertTrue(self.post("/api/answers", {})["ready"])
        self.assertTrue(self.confirm_answer("Unknown", None)["ready"])
        profile = self.confirm_answer("Manual", "Typed")
        self.assertTrue(profile["ready"])
        rows = {row["question"]: row for row in profile["answers"]}
        self.assertEqual(rows["Manual"]["answer"], "Typed")
        self.assertTrue(rows["Manual"]["confirmed_at"])
        self.assertIsNone(rows["Unknown"]["confirmed_at"])

    def assert_live_reviewed_answer(self, question, answer):
        self.assertEqual({r["question"]: r["answer"] for r in self.state()["profile"]["answers"]}[question], answer)
        self.answer("REVIEWED")
        expected = prompts.NEXT_PAGE_MANUAL_PROMPT
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == expected)
        self.assertTrue(state["busy"])
        rows = {r["question"]: r for r in state["profile"]["answers"]}
        self.assertEqual(rows[question]["answer"], answer)
        self.assertFalse(rows[question]["needs_review"])
        self.assertIsNotNone(state["profile"]["answers_updated_at"])
        self.assertEqual(load_common_answers(self.service.profile.answers)[question], answer)
        self.answer("FINISH")

    def test_interactive_workflow_and_reported_submission(self):
        self.profile()
        run = self.post("/api/applications", {"url": "https://jobs.example.com/app", "company": "Example", "job_title": "Engineer", "max_pages": 2})["id"]
        pending = self.wait(lambda s: s["run"]["prompt"])["run"]["prompt"]
        self.assertEqual(pending["text"], prompts.PREPARE_START_PROMPT)
        self.assertEqual(self.state()["run"]["model"], "gpt-6-luna")
        self.assertEqual(self.runner.call_args.args[2], "gpt-6-luna")
        self.assertEqual(self.runner.call_args.kwargs["browser"], "chrome-for-testing")
        self.assertEqual(self.request("/api/applications", {"url": "https://other.example.com/app"})[0], 400)
        self.assertEqual(self.request("/api/answers", {})[0], 400)
        self.assertEqual(self.request("/api/answers/confirm", {"question": "A", "answer": "Yes",
            "previous_question": None, "previous_answer": None,
            "resume_sha256": self.state()["profile"]["resume"]["sha256"]})[0], 400)
        self.assertEqual(self.request("/api/respond", {"run_id": run, "prompt_id": "stale", "value": "START"})[0], 400)
        self.assertEqual(self.request("/api/respond", {"run_id": run, "prompt_id": pending["id"], "value": "APPROVE"})[0], 400)
        self.answer("START")
        self.assertEqual(self.request("/api/respond", {"run_id": run, "prompt_id": pending["id"], "value": "START"})[0], 400)
        self.answer("y")
        self.answer("CONTINUE")
        self.answer("RESOLVE")
        consent = self.answer("ANSWER")
        self.assertEqual(consent["choices"], ["SEARCH", "ANSWER"])
        self.assertIn("Languages", " ".join(consent["context"]))
        prompt = self.answer("English")
        self.assertEqual(prompt["text"], prompts.ANSWER_ENTRY)
        self.assertIn("Languages", " ".join(prompt["context"]))
        approval = self.answer("APPROVE")
        self.assertIn("Question: 'Languages'\nAnswer: 'English'\nSource: Entered by user",
                      " ".join(approval["context"]))
        self.assert_live_reviewed_answer("Languages", "English")
        final = self.wait(lambda s: not s["busy"])
        record = final["applications"][0]
        self.assertEqual(record["status"], "prepared")
        self.assertEqual(record["runs"][0]["settings"]["model"], "gpt-6-luna")
        self.assertIsNone(record["applied_time"])
        self.assertIn("Languages", [r["question"] for r in final["profile"]["answers"]])
        self.assertEqual(load_common_answers(self.service.profile.answers)["Languages"], "English")
        self.assertEqual(final["profile"]["needs_review"], 0)
        self.assertEqual(self.request("/api/submitted", {"run_id": run})[0], 400)
        self.post("/api/submitted", {"run_id": run, "confirmation": "I_SUBMITTED"})
        self.assertEqual(self.state()["applications"][0]["status"], "submitted_reported")
        self.assertTrue(self.state()["applications"][0]["applied_time"])
        next_run = self.post("/api/applications", {"url": "https://jobs.example.com/another"})["id"]
        self.assertNotEqual(next_run, run)
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])
        self.assertEqual(len(self.state()["applications"]), 2)

    @patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
        "resume": ["r001"], "answers": ["q001", "q002"],
        "suggestion": {"value": "Python, SQL and Java", "sources": ["r001", "q001", "q002"]},
        "conflict": False, "confidence": "high"}))
    def test_semantic_search_combines_cached_resume_and_saved_answers_and_reviews_pair(self, turn):
        self.post("/api/resume", synthetic_pdf(), content_type="application/pdf")
        saved = {"Database experience": "SQL", "Other programming languages": "Java"}
        self.post("/api/answers", saved)
        for question, answer in saved.items():
            self.confirm_answer(question, answer, previous_question=question, previous_answer=answer)
        self.post("/api/applications", {"url": "https://jobs.example.com/app", "model": "gpt-6-astra", "max_pages": 2})
        for reply in ("START", "y", "CONTINUE", "RESOLVE"):
            self.answer(reply)
        consent = self.answer("SEARCH")
        preview = next(text for text in consent["context"] if text.startswith('{"query":'))
        data = json.loads(preview)
        self.assertEqual(data["query"], "Languages")
        self.assertEqual(data["candidates"], [
            {"id": "r001", "kind": "resume", "section": "section_skills", "text": "Python"},
            {"id": "q001", "kind": "answer", "question": "Database experience", "answer": "SQL"},
            {"id": "q002", "kind": "answer", "question": "Other programming languages", "answer": "Java"},
        ])
        self.assertIn("1 cached resume excerpts and 2 saved Q&A entries", " ".join(consent["context"]))
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.ANSWER_ENTRY_WITH_SUGGESTIONS)
        self.assertNotIn("Languages", {row["question"] for row in state["profile"]["answers"]})
        prompt = self.answer("USE draft")
        self.assertEqual(prompt["text"], prompts.ANSWER_ENTRY_WITH_SUGGESTIONS)
        self.assertEqual(prompt["kind"], "answer_review")
        self.assertEqual(prompt["confidence"], "high")
        context = " ".join(prompt["context"])
        pair = "Question: 'Languages'\nAnswer: 'Python, SQL and Java'"
        self.assertIn(pair, context)
        self.assertIn("Sources: r001, q001, q002", context)
        self.assertIn("Saved Q&A source q001", context)
        self.assertIn("Cached resume source r001", context)
        approval = self.answer("APPROVE")
        self.assertIn(pair + "\nSource: Semantic search (draft)", " ".join(approval["context"]))
        turn.assert_called_once()
        self.assertEqual(turn.call_args.args[2], preview)
        self.assertEqual(turn.call_args.args[1]["agent"]["model"], "gpt-6-astra")
        self.assertEqual(self.runner.call_args.args[2], "gpt-6-astra")
        self.assert_live_reviewed_answer("Languages", "Python, SQL and Java")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["applications"][0]["status"], "prepared")
        self.assertEqual(final["applications"][0]["runs"][0]["settings"]["model"], "gpt-6-astra")
        self.assertEqual(json.loads(self.service.profile.answers.read_text())["Languages"], "Python, SQL and Java")
        rows = {r["question"]: r for r in final["profile"]["answers"]}
        self.assertEqual(rows["Languages"]["answer"], "Python, SQL and Java")
        self.assertFalse(rows["Languages"]["needs_review"])

    @patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
        "resume": ["r001"], "answers": [], "suggestion": None, "conflict": False, "confidence": "low"}))
    def test_no_match_waits_for_human_before_publishing(self, turn):
        self.profile()
        self.post("/api/applications", {"url": "https://jobs.example.com/app"})
        for value in ("START", "y", "CONTINUE", "RESOLVE", "SEARCH"):
            self.answer(value)
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.ANSWER_ENTRY)
        self.assertIn("confidence: low", " ".join(state["run"]["prompt"]["context"]))
        self.assertNotIn("Languages", {row["question"] for row in state["profile"]["answers"]})
        self.answer("English")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.OFFLINE_APPROVAL_PROMPT)
        self.assertEqual({row["question"]: row["answer"] for row in state["profile"]["answers"]}["Languages"], "English")
        self.assertEqual(load_common_answers(self.service.profile.answers)["Languages"], "English")
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])
        turn.assert_called_once()

    def test_live_answer_and_written_correction_survive_cancel(self):
        self.profile()
        self.post("/api/applications", {"url": "https://jobs.example.com/app"})
        for value in ("START", "y", "CONTINUE", "RESOLVE", "ANSWER", "English"):
            self.answer(value)
        state = self.wait(lambda s: s["run"]["prompt"] and
                          s["run"]["prompt"]["text"] == prompts.OFFLINE_APPROVAL_PROMPT)
        self.assertEqual({row["question"]: row["answer"] for row in state["profile"]["answers"]}["Languages"], "English")
        self.assertEqual(load_common_answers(self.service.profile.answers)["Languages"], "English")
        self.answer("REVISE Languages is wrong, should be French instead")
        state = self.wait(lambda s: s["run"]["prompt"] and
                          s["run"]["prompt"]["text"] == prompts.DRAFT_CORRECTION_CONFIRM)
        self.assertEqual({row["question"]: row["answer"] for row in state["profile"]["answers"]}["Languages"], "English")
        self.answer("APPLY")
        state = self.wait(lambda s: s["run"]["prompt"] and
                          s["run"]["prompt"]["text"] == prompts.OFFLINE_APPROVAL_PROMPT)
        self.assertEqual({row["question"]: row["answer"] for row in state["profile"]["answers"]}["Languages"], "French")
        self.assertEqual(load_common_answers(self.service.profile.answers)["Languages"], "French")
        self.answer("CANCEL")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual({row["question"]: row["answer"] for row in final["profile"]["answers"]}["Languages"], "French")

    def test_agent_next_ui_consent_is_separate_and_nonce_bound(self):
        self.profile()

        def navigation(*args, ask, show, **kwargs):
            self.assertEqual(ask(prompts.NEXT_PAGE_MANUAL_PROMPT), "AGENT NEXT")
            show("Approved target: Save and Continue")
            return ask(prompts.CLICK_ONLINE_NEXT_PROMPT) == "CLICK ONLINE NEXT"

        self.runner.side_effect = navigation
        run_id = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"] is not None)
        first = state["run"]["prompt"]
        self.assertIn("AGENT NEXT", first["choices"])
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": first["id"], "value": "CLICK ONLINE NEXT"})[0], 400)
        self.answer("AGENT NEXT")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.CLICK_ONLINE_NEXT_PROMPT)
        consent = state["run"]["prompt"]
        self.assertEqual(consent["choices"], ["CLICK ONLINE NEXT", "CANCEL"])
        self.assertIn("Save and Continue", " ".join(consent["context"]))
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": first["id"], "value": "CLICK ONLINE NEXT"})[0], 400)
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": consent["id"], "value": "CONNECT"})[0], 400)
        self.answer("CLICK ONLINE NEXT")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["run"]["status"], "prepared")

    def test_manual_online_navigation_has_separate_nonce_bound_consent(self):
        self.profile()

        def navigation(*args, ask, show, **kwargs):
            self.assertEqual(ask(prompts.NEXT_PAGE_MANUAL_PROMPT), "MANUAL ONLINE")
            show("Normal HTTP networking may transmit applicant data.")
            self.assertEqual(ask(prompts.NORMAL_NETWORK_PROMPT), "CONNECT")
            return ask(prompts.TRANSITION_PROMPT) == "CONTINUE"

        self.runner.side_effect = navigation
        run_id = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"] is not None)
        first = state["run"]["prompt"]
        self.assertIn("MANUAL ONLINE", first["choices"])
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": first["id"], "value": "CONNECT"})[0], 400)
        self.answer("MANUAL ONLINE")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.NORMAL_NETWORK_PROMPT)
        consent = state["run"]["prompt"]
        self.assertEqual(consent["choices"], ["CONNECT", "CANCEL"])
        self.assertIn("transmit applicant data", " ".join(consent["context"]))
        self.assertEqual(state["applications"][0]["runs"][0]["stage"], "Manual online navigation consent")
        for prompt_id, value in ((first["id"], "CONNECT"), (consent["id"], "TRANSMIT"), (consent["id"], "CONTINUE")):
            self.assertEqual(self.request("/api/respond", {
                "run_id": run_id, "prompt_id": prompt_id, "value": value})[0], 400)
        self.answer("CONNECT")
        self.answer("CONTINUE")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["run"]["status"], "prepared")

    def test_page_navigation_proactively_offers_online_review_and_failure_check(self):
        self.profile()

        def proactive(*args, ask, show, **kwargs):
            self.assertEqual(ask(prompts.NEXT_PAGE_MANUAL_PROMPT), "ONLINE")
            self.assertEqual(ask(prompts.NAVIGATION_PATHS_PROMPT), "/api/next")
            self.assertEqual(ask(prompts.TRANSMIT_PROMPT), "TRANSMIT")
            self.assertEqual(ask(prompts.TRANSITION_PROMPT), "CHECK")
            return ask(prompts.NAVIGATION_RECOVERY_PROMPT) == "FINISH"

        self.runner.side_effect = proactive
        run_id = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"] is not None)
        prompt = state["run"]["prompt"]
        self.assertEqual(prompt["choices"], ["AGENT NEXT", "MANUAL ONLINE", "ONLINE", "NEXT", "FINISH", "CANCEL"])
        self.assertEqual(state["applications"][0]["runs"][0]["stage"], "Page navigation choice")
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": prompt["id"], "value": "TRANSMIT"})[0], 400)
        self.answer("ONLINE")
        self.answer("/api/next")
        self.answer("TRANSMIT")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.TRANSITION_PROMPT)
        self.assertEqual(state["run"]["prompt"]["choices"], ["CONTINUE", "CHECK", "CANCEL"])
        self.answer("CHECK")
        self.answer("FINISH")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["run"]["status"], "prepared")

    def test_structured_candidate_prompt_is_nonce_bound_and_requires_separate_consent(self):
        self.profile()

        def selection(*args, ask, show, **kwargs):
            self.assertEqual(ask(prompts.NAVIGATION_PATHS_PROMPT), "DISCOVER")
            candidates = prompts.NavigationEndpointPrompt.from_paths(("/api/prior",), {"/api/next"})
            selected = candidates.selected_paths(ask(candidates))
            self.assertEqual(selected, ["/api/next"])
            show("Selected for authorization: " + selected[0])
            return ask(prompts.TRANSMIT_PROMPT) == "TRANSMIT"

        self.runner.side_effect = selection
        run_id = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"] is not None)
        self.assertEqual(state["run"]["prompt"]["kind"], "navigation_paths")
        self.answer("DISCOVER")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"].get("kind") == "navigation_candidates")
        prompt = state["run"]["prompt"]
        self.assertEqual(prompt["endpoint_candidates"], [
            {"id": "p01", "path": "/api/prior", "source": "previous"},
            {"id": "p02", "path": "/api/next", "source": "observed"},
        ])
        self.assertEqual(state["applications"][0]["runs"][0]["stage"], "Navigation candidate selection")
        for invalid in ("TRANSMIT", "SELECT p99", "SELECT p02 p02", "SELECT", "/api/next"):
            self.assertEqual(self.request("/api/respond", {
                "run_id": run_id, "prompt_id": prompt["id"], "value": invalid})[0], 400)
        self.answer("SELECT p02")
        state = self.wait(lambda s: s["run"]["prompt"] and s["run"]["prompt"]["text"] == prompts.TRANSMIT_PROMPT)
        self.assertIn("/api/next", " ".join(state["run"]["prompt"]["context"]))
        self.assertNotIn("/api/prior", " ".join(state["run"]["prompt"]["context"]))
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": prompt["id"], "value": "TRANSMIT"})[0], 400)
        self.answer("TRANSMIT")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["run"]["status"], "prepared")
        self.assertNotIn("/api/next", json.dumps(final["applications"]))

    def test_navigation_recovery_choices_and_checkpoint(self):
        self.profile()

        def recovering(*args, ask, show, **kwargs):
            show("The browser still shows an already reviewed application page.")
            if ask(prompts.NAVIGATION_RECOVERY_PROMPT) != "ONLINE":
                return False
            self.assertEqual(ask(prompts.NAVIGATION_PATHS_PROMPT), "/api/next")
            if ask(prompts.TRANSMIT_PROMPT) != "TRANSMIT":
                return False
            return ask(prompts.TRANSITION_PROMPT) == "CONTINUE"

        self.runner.side_effect = recovering
        run_id = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"] is not None)
        self.assertTrue(state["busy"])
        prompt = state["run"]["prompt"]
        self.assertEqual(prompt["choices"], ["AGENT NEXT", "MANUAL ONLINE", "RETRY", "ONLINE", "FINISH", "CANCEL"])
        self.assertEqual(state["applications"][0]["runs"][0]["stage"], "Navigation recovery")
        self.assertEqual(self.request("/api/respond", {
            "run_id": run_id, "prompt_id": prompt["id"], "value": "TRANSMIT"})[0], 400)
        self.answer("ONLINE")
        self.answer("/api/next")
        self.answer("TRANSMIT")
        self.answer("CONTINUE")
        final = self.wait(lambda s: not s["busy"])
        self.assertEqual(final["run"]["status"], "prepared")

    def test_execution_failure_reports_field_and_tracker_checkpoint(self):
        self.profile()

        def stopped(*args, show, **kwargs):
            show("Executing approved offline actions; checking control actionability before filling.")
            raise ManagedError("Offline fill failed for f002 ('Phone country code'): control is not editable.")

        self.runner.side_effect = stopped
        self.post("/api/applications", {"url": "https://jobs.example.com/app"})
        state = self.wait(lambda s: s["run"] and not s["busy"])
        self.assertEqual(state["run"]["status"], "failed")
        self.assertEqual(state["applications"][0]["runs"][0]["stage"], "Offline execution")
        self.assertIn("Phone country code", " ".join(event["text"] for event in state["run"]["events"]))
        self.assertNotIn("Phone country code", load_common_answers(self.service.profile.answers))

    def test_global_cancel_releases_waiting_worker(self):
        self.profile()
        run = self.post("/api/applications", {"url": "https://jobs.example.com/app"})["id"]
        self.wait(lambda s: s["run"]["prompt"])
        self.post("/api/cancel", {"run_id": run})
        state = self.wait(lambda s: not s["busy"])
        self.assertEqual(state["run"]["status"], "cancelled")
        self.assertEqual(state["applications"][0]["status"], "cancelled")
        self.assertIsNone(state["run"]["prompt"])

    def test_resume_stopped_application_reuses_record_and_saved_options(self):
        self.profile()
        app_id = self.post("/api/applications", {"url": "https://jobs.example.com/app", "max_pages": 4,
            "semantic_search": False, "model": "gpt-6.2-sol", "browser": "chrome"})["id"]
        old_prompt = self.wait(lambda s: s["run"]["prompt"])["run"]["prompt"]["id"]
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])
        self.assertEqual(self.request("/api/resume-application", {"application_id": app_id})[0], 400)
        run_id = self.post("/api/resume-application", {"application_id": app_id, "confirmation": "RECONCILE"})["id"]
        state = self.wait(lambda s: s["run"]["prompt"])
        self.assertNotEqual(run_id, app_id)
        self.assertEqual(len(state["applications"]), 1)
        record = state["applications"][0]
        self.assertEqual(record["id"], app_id)
        self.assertEqual(len(record["runs"]), 2)
        self.assertEqual(record["runs"][0]["settings"]["max_pages"], 4)
        self.assertFalse(record["runs"][0]["settings"]["semantic_search"])
        self.assertEqual(state["run"]["model"], "gpt-6.2-sol")
        self.assertEqual([r["settings"]["model"] for r in record["runs"]], ["gpt-6.2-sol"] * 2)
        self.assertEqual([call.args[2] for call in self.runner.call_args_list], ["gpt-6.2-sol"] * 2)
        self.assertEqual([r["settings"]["browser"] for r in record["runs"]], ["chrome"] * 2)
        self.assertEqual([call.kwargs["browser"] for call in self.runner.call_args_list], ["chrome"] * 2)
        self.assertIn("LLM model: gpt-6.2-sol", state["run"]["prompt"]["context"])
        self.assertIn("Resuming existing application", str(state["run"]["prompt"]["context"]))
        self.assertEqual(self.request("/api/respond", {"run_id": app_id, "prompt_id": old_prompt, "value": "START"})[0], 400)
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])

    def test_legacy_stopped_record_resumes_with_safe_defaults(self):
        self.profile()
        app_id = self.service.store.create_application("https://jobs.example.com/old", "", "", self.service.profile.digest())
        self.service.store.finish_application(app_id, "failed")
        self.post("/api/resume-application", {"application_id": app_id, "confirmation": "RECONCILE"})
        record = self.wait(lambda s: s["run"]["prompt"])["applications"][0]
        self.assertEqual(record["runs"][0]["settings"], {"max_pages": 7, "auto_next": False,
            "semantic_search": True, "online_paths": [], "model": "gpt-6-luna", "browser": "chrome-for-testing"})
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])

    def test_model_catalog_requires_token_and_has_documented_fallback(self):
        self.assertEqual(self.request("/api/models", token=False)[0], 403)
        status, catalog, _ = self.request("/api/models")
        self.assertEqual(status, 200)
        self.assertEqual(catalog["source"], "account")
        self.assertIn("gpt-6.3-astra", catalog["models"])
        self.assertIn("gpt-custom-model-2026", catalog["models"])
        self.client.list_models.assert_called_once()
        self.client.list_models.side_effect = RuntimeError("secret diagnostic")
        status, fallback, _ = self.request("/api/models")
        self.assertEqual(status, 200)
        self.assertEqual(fallback["source"], "fallback")
        self.assertIn("gpt-6.3-astra", fallback["models"])
        self.assertIn("gpt-6.1-terra", fallback["models"])
        self.assertNotIn("secret diagnostic", str(fallback))

    def test_invalid_browser_rejected_before_start(self):
        self.profile()
        for invalid in ("safari", "", None, [], {}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request("/api/applications", {
                    "url": "https://jobs.example.com/app", "browser": invalid})[0], 400)
        self.runner.assert_not_called()

    def test_model_id_validation_and_explicit_custom_choice(self):
        self.profile()
        for value in (None, [], 42, "", "gpt-6 luna", "gpt-6-luna<", "x" * 129):
            with self.subTest(value=value):
                self.assertEqual(self.request("/api/applications", {
                    "url": "https://jobs.example.com/app", "model": value})[0], 400)
        self.assertEqual(self.state()["applications"], [])
        self.runner.reset_mock()
        self.post("/api/applications", {"url": "https://jobs.example.com/app", "model": "gpt-custom-model-2026"})
        state = self.wait(lambda s: s["run"]["prompt"])
        self.assertEqual(state["run"]["model"], "gpt-custom-model-2026")
        self.assertEqual(self.runner.call_args.args[2], "gpt-custom-model-2026")
        self.answer("CANCEL")
        self.wait(lambda s: not s["busy"])

    def test_environment_default_and_legacy_attempt_without_model(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"OPENAI_AGENT_MODEL": "gpt-6-astra"}):
            runner = Mock(wraps=synthetic_runner)
            service = LocalUI(Path(directory), runner=runner, client_factory=lambda: object())
            try:
                service.upload_resume(synthetic_pdf())
                service.confirm_answer({"question": "First name", "answer": "Alex",
                    "previous_question": None, "previous_answer": None, "resume_sha256": service.profile.digest()})
                app_id = service.store.create_application("https://jobs.example.com/old", "", "",
                    service.profile.digest(), {"max_pages": 4, "semantic_search": False, "auto_next": False, "online_paths": []})
                service.store.finish_application(app_id, "failed", attempt_id=app_id)
                self.assertEqual(service.state()["model"], "gpt-6-astra")
                service.resume(app_id)
                for _ in range(200):
                    state = service.state()
                    if state["run"]["prompt"]:
                        break
                    time.sleep(.01)
                else:
                    self.fail("No resume prompt")
                self.assertEqual(state["run"]["model"], "gpt-6-astra")
                self.assertEqual(state["applications"][0]["runs"][0]["settings"]["model"], "gpt-6-astra")
                self.assertEqual(state["applications"][0]["runs"][0]["settings"]["max_pages"], 4)
                self.assertEqual(runner.call_args.args[2], "gpt-6-astra")
                service.respond(state["run"]["id"], state["run"]["prompt"]["id"], "CANCEL")
            finally:
                service.close()

    def test_private_profile_lock(self):
        with self.assertRaisesRegex(ValueError, "Another UI process"):
            LocalUI(Path(self.temp.name))
