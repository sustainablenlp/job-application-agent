"""Real Chromium integration; run via make tests-browser (no OpenAI calls)."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from job_application_agent.local_browser import LOCAL_FIXTURE_URL, local_execution
from job_application_agent.managed import ApprovedPlan, ManagedError, parse_plan, run_demo
from test_planning import draft_json, finished_draft


class LocalBrowserIntegrationTests(unittest.TestCase):
    def test_verified_fields_and_file_selection(self):
        approved = ApprovedPlan(parse_plan(draft_json(), LOCAL_FIXTURE_URL))
        with TemporaryDirectory() as directory:
            screenshot = Path(directory) / "outputs" / "review.png"
            with local_execution(
                LOCAL_FIXTURE_URL, approved, headless=True,
                screenshot_path=screenshot, show=Mock(),
            ) as report:
                fields = json.loads(report)["verified_fields"]
                self.assertEqual(fields["website_urls"]["observed"], [
                    "https://example.invalid", "https://portfolio.example.invalid",
                ])
                self.assertEqual(fields["resume"]["observed"], ["fixture-resume.txt"])
                self.assertEqual(fields["sponsorship"]["observed"], "")
                self.assertEqual(fields["first_name"]["observed"], "Alex")
            self.assertTrue(screenshot.read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(screenshot.stat().st_mode & 0o777, 0o600)

    def test_revised_plan_with_optional_skips_and_reordered_urls(self):
        actions = json.loads(draft_json())["actions"]
        for item in actions:
            if item["field"] in {"resume", "linkedin_url", "experience"}:
                item.update(action="skip", value=None)
            if item["field"] == "website_urls":
                item["value"].reverse()
        plan = parse_plan(json.dumps({"actions": actions}), LOCAL_FIXTURE_URL, revised=True)
        with local_execution(LOCAL_FIXTURE_URL, ApprovedPlan(plan), headless=True, show=Mock()) as report:
            fields = json.loads(report)["verified_fields"]
            self.assertEqual(fields["resume"]["observed"], [])
            self.assertEqual(fields["linkedin_url"]["observed"], "")
            self.assertEqual(fields["website_urls"]["observed"], [
                "https://portfolio.example.invalid", "https://example.invalid",
            ])

    def test_real_browser_with_both_feedback_loops(self):
        client = Mock()
        client.create.side_effect = ["sess_1", "sess_2", "sess_3"]
        client.stream.side_effect = [finished_draft(), finished_draft(), finished_draft()]
        phases = iter([
            ("Review #1", "REVISE", 1), ("What should", "Check the resume", 1),
            ("Review #1", "APPROVE", 2), ("Review #2", "REVISE", 2),
            ("What should", "Verify all fields again", 2),
            ("Review #1", "APPROVE", 3), ("Review #2", "REVIEWED", 3),
        ])

        def ask(prompt):
            phase, answer, sessions = next(phases)
            self.assertIn(phase, prompt)
            self.assertEqual(client.create.call_count, sessions)
            return answer

        with TemporaryDirectory() as directory:
            screenshot = Path(directory) / "outputs" / "review.png"
            self.assertTrue(run_demo(
                client, LOCAL_FIXTURE_URL, "model", local=True, headless=True,
                ask=ask, show=Mock(), screenshot_path=screenshot,
            ))
            self.assertTrue(screenshot.exists())
            self.assertTrue((screenshot.parent / "review-attempt-2.png").exists())
        self.assertEqual(client.send.call_count, 3)
        self.assertTrue(all(
            call.args[0]["environment"]["network"]["access"] == "disabled"
            for call in client.create.call_args_list
        ))
        revision_message = client.send.call_args_list[-1].args[1]["input"][0]["content"][0]["text"]
        self.assertIn("verified_fields", revision_message)
        self.assertIn("Verify all fields again", revision_message)


class PublicFormDiscoveryIntegrationTests(unittest.TestCase):
    def test_real_chromium_discovers_dynamic_form_without_values_or_changes(self):
        import os
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import inspect_page
        from job_application_agent.discovered_planning import allowed_mappings

        fixture = Path(__file__).resolve().parent.parent / "fixtures" / "discovery.html"
        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_content(fixture.read_text())
                page.locator("textarea").wait_for()
                forms = page.locator("form")
                before = forms.evaluate("form => new FormData(form).get('firstName')")
                result = inspect_page(page, "https://jobs.example.com/application")
                self.assertEqual(before, forms.evaluate("form => new FormData(form).get('firstName')"))
                self.assertNotIn("DO-NOT-READ", result.as_json())
                self.assertNotIn("SECRET-TOKEN", result.as_json())
                self.assertNotIn("Hidden", result.as_json())
                fields = {f.label: f for f in result.fields}
                sponsorship = next(f for f in result.fields if f.name == "sponsorship")
                self.assertEqual(sponsorship.kind, "select")
                self.assertEqual([option.label for option in sponsorship.options], ["Choose", "Yes", "No"])
                website = [f for f in result.fields if f.name == "website"]
                self.assertEqual([f.locator.index for f in website], [0, 1])
                self.assertEqual(fields["Location"].kind, "combobox")
                self.assertEqual(fields["Describe your experience"].kind, "textarea")
                self.assertTrue(fields["Disabled"].disabled)
                mapping = allowed_mappings(result)
                self.assertEqual(mapping[website[1].id].profile_key, "website_urls.1")
                self.assertTrue(any(f.kind == "file" for f in result.fields))
                self.assertTrue(any(f.kind == "checkbox" for f in result.fields))
                self.assertTrue(any(f.kind == "radio" for f in result.fields))
            finally:
                browser.close()


class HumanHandoffIntegrationTests(unittest.TestCase):
    def test_snapshot_already_rendered_form_offline_without_reload(self):
        import os
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import snapshot_after_handoff
        fixture = Path(__file__).resolve().parent.parent / "fixtures" / "discovery.html"
        url = "https://jobs.example.com/application?session=not-for-output"
        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.fulfill(
                    body=fixture.read_text(), content_type="text/html",
                ))
                page = context.new_page()
                page.goto(url)
                page.locator("textarea").wait_for()
                other = context.new_page()
                result = snapshot_after_handoff(
                    context, page, "jobs.example.com", url,
                )
                self.assertTrue(result.human_handoff)
                self.assertTrue(other.is_closed())
                self.assertTrue(result.fields)
                self.assertFalse(page.evaluate("navigator.onLine"))
                self.assertEqual(page.url, url)
                self.assertNotIn("not-for-output", result.as_json())
                self.assertNotIn("DO-NOT-READ", result.as_json())
            finally:
                browser.close()


class ApprovedOfflineIntegrationTests(unittest.TestCase):
    def test_native_controls_and_pdf(self):
        import os
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import inspect_page
        from job_application_agent.private_planning import private_mappings
        from job_application_agent.discovered_planning import parse_discovered_plan
        from job_application_agent.approved_executor import execute_offline

        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(offline=True, service_workers="block")
                context.route("**/*", lambda route: route.abort())
                context.route_web_socket("**/*", lambda socket: socket.close())
                page = context.new_page()
                page.set_content("""<label for="email">Email</label><input id="email" type="email">
                    <label for="work">Work authorization</label><select id="work">
                    <option>Choose</option><option>Yes</option></select>
                    <label for="cv">Resume</label><input id="cv" type="file">
                    <fieldset><legend>Relocate</legend><label for="yes">Yes</label><input id="yes" name="relocate" type="radio"><label for="no">No</label><input id="no" name="relocate" type="radio"></fieldset>
                    <label for="contact">Contact me</label><input id="contact" type="checkbox">""")
                schema = inspect_page(page, page.url)
                permitted = private_mappings(schema, {"email": ["test@example.invalid"]},
                                             {"Work authorization": "Yes", "Relocate": "No", "Contact me": "true"})
                self.assertEqual(len(permitted), 5)
                plan = parse_discovered_plan(json.dumps({"actions": [
                    {"field": field.id, "action": permitted[field.id].action if field.id in permitted else "skip",
                     "profile_key": permitted[field.id].profile_key if field.id in permitted else None}
                    for field in schema.fields
                ]}), schema, permitted=permitted)
                self.assertEqual(execute_offline(page, schema, plan, permitted, b"%PDF-fixture"), 5)
                self.assertEqual(page.locator("#email").input_value(), "test@example.invalid")
                self.assertEqual(page.locator("#work").input_value(), "Yes")
                self.assertEqual(page.locator("#cv").evaluate("el => el.files[0].name"), "resume.pdf")
                self.assertTrue(page.locator("#no").is_checked())
                self.assertFalse(page.locator("#yes").is_checked())
                self.assertTrue(page.locator("#contact").is_checked())
                page.locator("#email").evaluate("el => el.disabled = true")
                with self.assertRaises(ManagedError):
                    execute_offline(page, schema, plan, permitted, b"%PDF-fixture")
            finally:
                browser.close()


class AriaListboxIntegrationTests(unittest.TestCase):
    def test_pre_rendered_options(self):
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import inspect_page
        from job_application_agent.private_planning import private_mappings
        from job_application_agent.discovered_planning import parse_discovered_plan
        from job_application_agent.approved_executor import execute_offline
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                context = browser.new_context(offline=True, service_workers="block")
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_content("""<button type="button" id="country" aria-label="Country"
                    aria-haspopup="listbox" aria-controls="choices" aria-expanded="false"
                    onclick="this.setAttribute('aria-expanded','true'); choices.hidden=false">Choose</button>
                    <div id="choices" role="listbox" hidden>
                    <div role="option" aria-selected="false" onclick="this.setAttribute('aria-selected','true'); choices.hidden=true; country.setAttribute('aria-expanded','false')">USA</div>
                    </div>""")
                schema = inspect_page(page, page.url)
                permitted = private_mappings(schema, {}, {"Country": "USA"})
                field = schema.fields[0].id
                plan = parse_discovered_plan(json.dumps({"actions": [
                    {"field": field, "action": "aria_select", "profile_key": "configured_answer"}
                ]}), schema, permitted=permitted)
                self.assertEqual(execute_offline(page, schema, plan, permitted, b""), 1)
            finally:
                browser.close()


class MultiPageIntegrationTests(unittest.TestCase):
    def test_agent_next_target_rejects_final_and_ambiguous_controls(self):
        import os
        from dataclasses import replace
        from playwright.sync_api import sync_playwright
        from job_application_agent.browser_actions import _online_next_target
        from job_application_agent.discovery import FormSchema

        with sync_playwright() as pw:
            opts = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                opts["executable_path"] = executable
            browser = pw.chromium.launch(**opts)
            try:
                page = browser.new_page()
                generic = FormSchema("https://jobs.example.com/application", ())
                workday = replace(generic, ats="workday")
                for markup, schema in [
                    ('<button type="button">Submit</button>', workday),
                    ('<button type="button" data-automation-id="bottom-navigation-next-button">Submit</button>', workday),
                    ('<button type="submit">Save and Continue</button>', generic),
                    ('<button type="button" aria-label="Submit">Save and Continue</button>', generic),
                    ('<button type="button" formaction="/submit">Next</button>', generic),
                    ('<button type="button">Next</button><button type="button">Save and Continue</button>', generic),
                ]:
                    page.set_content(markup)
                    self.assertIsNone(_online_next_target(page, schema))
                page.set_content('<button type="submit" data-automation-id="bottom-navigation-next-button">Save and Continue</button>')
                self.assertIsNone(_online_next_target(page, generic))
                self.assertEqual(_online_next_target(page, workday)[1]["label"], "Save and Continue")
            finally:
                browser.close()

    def test_same_url_browser_steps_get_separate_offline_approvals(self):
        self._same_url_steps(auto_next=False)

    def test_approved_offline_next_gets_fresh_plan_without_manual_handoff(self):
        self._same_url_steps(auto_next=True)

    def test_premature_continue_recovers_in_same_chromium_session(self):
        self._same_url_steps(auto_next=False, retry_first=True)

    def test_manual_online_navigation_supports_native_query_post_and_redirect_then_reisolates(self):
        self._native_http_transition(agent=False)

    def test_agent_online_next_uses_native_query_post_and_redirect_then_reisolates(self):
        self._native_http_transition(agent=True)

    def _native_http_transition(self, *, agent):
        """Inert loopback server stands in for a server-backed ATS; no external access."""
        import os
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from playwright.sync_api import sync_playwright
        from job_application_agent.online_handoff import manual_transition
        from job_application_agent.tools import isolate_network, click_next_online
        from job_application_agent.discovery import inspect_page

        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(("POST", self.path))
                self.send_response(303)
                self.send_header("Location", "/next")
                self.end_headers()

            def do_GET(self):
                if self.path == "/form":
                    body = b"""<label for="first">First name</label><input id="first">
                      <button type="button" id="next" onclick="fetch('/save?step=1',{method:'POST'})
                      .then(r=>r.text()).then(t=>document.body.innerHTML=t)">Save and Continue</button>"""
                else:
                    requests.append(("GET", self.path))
                    body = b'<label for="last">Last name</label><input id="last"><button type="button" id="submit" onclick="window.submitted=true">Submit</button>'
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/form"
        try:
            with sync_playwright() as pw:
                opts = {"headless": True}
                if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                    opts["executable_path"] = executable
                browser = pw.chromium.launch(**opts)
                try:
                    context = browser.new_context(service_workers="block")
                    page = context.new_page()
                    page.goto(url)
                    isolate_network(context)
                    self.assertFalse(page.evaluate("navigator.onLine"))

                    def human(current, **kwargs):
                        self.assertTrue(current.evaluate("navigator.onLine"))
                        current.locator("#next").click()  # only simulated human clicks
                        current.locator("#last").wait_for(state="visible")
                        return True

                    def authorize(prompt):
                        consent = "CLICK ONLINE NEXT" if agent else "CONNECT"
                        self.assertIn(consent, prompt)
                        self.assertFalse(page.evaluate("navigator.onLine"))
                        self.assertNotIn(("POST", "/save?step=1"), requests)
                        return consent

                    # The production host policy requires HTTPS. Permit only this
                    # exact local fixture URL for testing native browser transport.
                    fixture_host = lambda method, target, host: method == "GET" and target == url
                    if agent:
                        with patch("job_application_agent.browser_actions.allowed_request", side_effect=fixture_host):
                            schema = inspect_page(page, url, human_handoff=True)
                            result = click_next_online(context, page, "127.0.0.1", schema, ask=authorize, show=Mock())
                            self.assertEqual(result.status, "advanced")
                            self.assertTrue(result.click_attempted)
                            # Final Submit is not a navigation target, even if
                            # another agent-next decision is requested.
                            final = inspect_page(page, url, human_handoff=True)
                            forbidden = Mock(side_effect=AssertionError("No consent should be requested for Submit"))
                            result = click_next_online(context, page, "127.0.0.1", final, ask=forbidden, show=Mock())
                            self.assertEqual(result.status, "unavailable")
                            self.assertFalse(page.evaluate("Boolean(window.submitted)"))
                            forbidden.assert_not_called()
                    else:
                        with (patch("job_application_agent.online_handoff.allowed_request", side_effect=fixture_host),
                              patch("job_application_agent.online_handoff._wait_for_transition", side_effect=human)):
                            self.assertTrue(manual_transition(context, page, "127.0.0.1", [], normal_network=True,
                                                              ask=authorize, show=Mock()))
                    self.assertFalse(page.evaluate("navigator.onLine"))
                    self.assertEqual([r for r in requests if r[1] in {"/save?step=1", "/next"}],
                                     [("POST", "/save?step=1"), ("GET", "/next")])
                    self.assertFalse(page.evaluate("fetch('/blocked').then(()=>true,()=>false)"))
                    self.assertNotIn(("GET", "/blocked"), requests)
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_server_backed_next_recovers_with_separate_exact_path_consent(self):
        self._same_url_steps(auto_next=False, server_backed=True)

    def test_server_backed_next_can_be_authorized_proactively_before_first_click(self):
        self._same_url_steps(auto_next=False, server_backed=True, proactive=True)

    def test_guided_discovery_selects_observed_endpoint_after_blocked_request(self):
        self._same_url_steps(auto_next=False, server_backed=True, guided=True)

    def _same_url_steps(self, *, auto_next, retry_first=False, server_backed=False, proactive=False, guided=False):
        import os
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from job_application_agent.approved_executor import prepare_pages
        from job_application_agent.discovered_planning import parse_discovered_plan
        from job_application_agent.feedback_capture import FeedbackCapture, summarize_report

        capture = FeedbackCapture()
        url = "https://jobs.example.com/application"
        fixture = """<div id="step1"><label for="first">First name</label>
          <input id="first" required><button id="next" type="button"
          onclick="document.getElementById('step1').hidden=true;document.getElementById('step2').hidden=false">Next</button></div>
          <div id="step2" hidden><label for="second">Last name</label>
          <input id="second" required><button id="submit" type="button"
          onclick="window.submitted=true">Submit</button></div>"""
        if server_backed:
            fixture = fixture.replace(
                "document.getElementById('step1').hidden=true;document.getElementById('step2').hidden=false",
                "window.transitionDone=false;fetch('/api/next',{method:'POST'}).then(r=>{if(r.ok){"
                "document.getElementById('step1').hidden=true;document.getElementById('step2').hidden=false"
                "}}).catch(()=>{}).finally(()=>window.transitionDone=true)")
        from job_application_agent import prompts
        first_navigation = (["ONLINE", "DISCOVER"] if guided else
                            ["ONLINE", "/api/next", "TRANSMIT"] if proactive else ["NEXT"])
        recovery = (["SELECT p01", "TRANSMIT"] if guided else
                    ["ONLINE", "SELECT p01", "TRANSMIT"] if server_backed and not proactive else
                    ["RETRY"] if retry_first else [])
        decisions = iter(["APPROVE", "REVIEWED"] + first_navigation + (["CLICK NEXT"] if auto_next else [])
                         + recovery + ["APPROVE", "REVIEWED"])
        handoffs = []
        requests = []
        plans = []

        def draft(client, schema, model, *, permitted, show):
            result = parse_discovered_plan(json.dumps({"actions": [
                {"field": field.id, "action": permitted[field.id].action,
                 "profile_key": permitted[field.id].profile_key} for field in schema.fields
            ]}), schema, permitted=permitted)
            plans.append(result)
            return result

        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.fulfill(body=fixture, content_type="text/html"))
                page = context.new_page()
                page.goto(url)

                def human_next(current, *, ask, show):
                    self.assertIs(current, page)
                    online = bool(page.evaluate("navigator.onLine"))
                    handoffs.append(online)
                    self.assertEqual(online, server_backed and (proactive or len(handoffs) == 2))
                    self.assertEqual(page.locator("#first").input_value(), "Alex")
                    self.assertTrue(page.locator("#step2").is_hidden())
                    self.assertEqual(len(plans), 1)  # no duplicate draft on retry
                    if retry_first and len(handoffs) == 1:
                        return True  # user clicked Continue prematurely
                    # Only the simulated human (this test) clicks Next.
                    page.locator("#next").click()
                    if server_backed:
                        page.wait_for_function("window.transitionDone === true")
                        self.assertEqual(page.locator("#step2").is_visible(), online)
                    return True

                def offline_fixture_response(route, host, paths, *args):
                    # Synthetic response, no external server. The real
                    # restricted-online gate and Playwright routing are active.
                    from job_application_agent.online_handoff import permitted_request
                    request = route.request
                    if request.method != "POST":
                        route.abort()
                        return
                    self.assertTrue(permitted_request(request.method, request.url, host, paths))
                    self.assertEqual(request.url, "https://jobs.example.com/api/next")
                    requests.append(request.method)
                    route.fulfill(status=200, body="ok")

                def ask_navigation(prompt):
                    decision = next(decisions)
                    if decision == "SELECT p01":
                        self.assertIsInstance(prompt, prompts.NavigationEndpointPrompt)
                        self.assertEqual([(c.path, c.source) for c in prompt.candidates],
                                         [("/api/next", "observed")])
                        self.assertFalse(page.evaluate("navigator.onLine"))
                        self.assertEqual(requests, [])  # discovery forwarded nothing
                    return decision

                with (
                    patch("job_application_agent.online_handoff.route_manual", side_effect=offline_fixture_response),
                    patch("job_application_agent.approved_executor.draft_discovered_plan", side_effect=draft),
                    patch("job_application_agent.online_handoff._wait_for_transition", side_effect=human_next) as handoff,
                ):
                    reviewed = prepare_pages(Mock(), context, page, "jobs.example.com", url, "gpt-6-luna",
                                             {}, {"First name": "Alex", "Last name": "Example"}, b"pdf",
                                             max_pages=2, online_paths=(), semantic_search=False,
                                             ask=ask_navigation, show=Mock(), capture=capture, auto_next=auto_next)
                self.assertEqual(reviewed, [{}, {}])
                report = capture.finish("completed")
                self.assertEqual(summarize_report(report)["locally_verified"], 2)
                self.assertEqual([p["outcome"] for p in report["pages"]], ["reviewed", "reviewed"])
                serialized = json.dumps(report)
                for private in (url, "First name", "Last name", "Alex", "Example", "configured_answer"):
                    self.assertNotIn(private, serialized)
                if auto_next:
                    handoff.assert_not_called()
                else:
                    self.assertEqual(handoff.call_count, 2 if retry_first or (server_backed and not proactive) else 1)
                self.assertEqual(requests, ["POST"] if server_backed else [])
                self.assertEqual(len(plans), 2)
                self.assertNotEqual(plans[0].snapshot_id, plans[1].snapshot_id)
                self.assertEqual(plans[0].actions[0].field, plans[1].actions[0].field)
                self.assertEqual(page.locator("#second").input_value(), "Example")
                self.assertEqual(page.url, url)
                self.assertFalse(page.evaluate("navigator.onLine"))
                self.assertFalse(page.evaluate("Boolean(window.submitted)"))
            finally:
                browser.close()


class ATSAdapterIntegrationTests(unittest.TestCase):
    def test_workday_phone_code_search_input_is_not_a_native_fill(self):
        import os
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import snapshot_after_handoff
        from job_application_agent.private_planning import private_mappings
        from job_application_agent.discovered_planning import parse_discovered_plan
        from job_application_agent.approved_executor import execute_offline
        from job_application_agent.human_evidence import resolve_required

        url = "https://tenant.wd1.myworkdayjobs.com/application"
        fixture = """
            <label>Phone number<input type="tel" id="phoneNumber" required></label>
            <input id="phoneNumber--countryPhoneCode" placeholder="Search" autocomplete="off"
                aria-required="true" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="synthetic"
                oninput="this.dataset.attempted='yes'; this.value=''">
            <div role="combobox" aria-expanded="false">
                <input id="country" aria-label="Country" aria-required="true">
            </div>
            <input id="company" aria-label="Company">
        """
        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.fulfill(body=fixture, content_type="text/html"))
                page = context.new_page()
                page.goto(url)
                schema = snapshot_after_handoff(context, page, "tenant.wd1.myworkdayjobs.com", url)
                fields = {field.label: field for field in schema.fields if field.label}
                self.assertEqual(fields["Phone country code"].kind, "combobox")
                country_fields = [field for field in schema.fields if field.kind == "combobox"]
                self.assertGreaterEqual(len(country_fields), 2)
                permitted = private_mappings(schema, {"phone": ["5550100"]}, {
                    "Phone country code": "1", "Country": "United States", "Search": "1", "Company": "Synthetic"})
                self.assertEqual(set(permitted), {fields["Phone number"].id, fields["Company"].id})
                ask = Mock(return_value="1")
                self.assertEqual(resolve_required(schema, permitted, ask=ask, show=Mock(), include_optional=True), permitted)
                ask.assert_not_called()
                plan = parse_discovered_plan(json.dumps({"actions": [
                    {"field": field.id,
                     "action": permitted[field.id].action if field.id in permitted else "skip",
                     "profile_key": permitted[field.id].profile_key if field.id in permitted else None}
                    for field in schema.fields
                ]}), schema, permitted=permitted)
                self.assertEqual(execute_offline(page, schema, plan, permitted, b""), 2)
                self.assertEqual(page.locator("#phoneNumber").input_value(), "5550100")
                self.assertEqual(page.locator("#company").input_value(), "Synthetic")
                country_code = page.locator('[id="phoneNumber--countryPhoneCode"]')
                self.assertEqual(country_code.input_value(), "")
                self.assertIsNone(country_code.get_attribute("data-attempted"))
            finally:
                browser.close()

    def test_workday_profile_prefers_unique_automation_id_and_verifies_local_file(self):
        import os
        from playwright.sync_api import sync_playwright
        from job_application_agent.discovery import snapshot_after_handoff
        from job_application_agent.private_planning import private_mappings
        from job_application_agent.discovered_planning import parse_discovered_plan
        from job_application_agent.approved_executor import execute_offline

        url = "https://tenant.wd1.myworkdayjobs.com/application"
        fixture = """<label>Upload resume / CV<input type="file" id="generated-1"
                    data-automation-id="resume-file" required></label>
                    <label>Cover letter<input type="file" id="cover" data-automation-id="cover-file"></label>"""
        with sync_playwright() as pw:
            options = {"headless": True}
            if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                options["executable_path"] = executable
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(service_workers="block")
                context.route("**/*", lambda route: route.fulfill(body=fixture, content_type="text/html"))
                page = context.new_page()
                page.goto(url)
                schema = snapshot_after_handoff(context, page, "tenant.wd1.myworkdayjobs.com", url)
                self.assertEqual(schema.ats, "workday")
                self.assertEqual(schema.fields[0].locator.selector, 'input[data-automation-id="resume-file"]')
                permitted = private_mappings(schema, {}, {})
                self.assertEqual(set(permitted), {schema.fields[0].id})
                plan = parse_discovered_plan(json.dumps({"actions": [
                    {"field": field.id,
                     "action": permitted[field.id].action if field.id in permitted else "skip",
                     "profile_key": permitted[field.id].profile_key if field.id in permitted else None}
                    for field in schema.fields
                ]}), schema, permitted=permitted)
                page.locator('[data-automation-id="resume-file"]').evaluate('(el) => el.id = "generated-2"')
                self.assertEqual(execute_offline(page, schema, plan, permitted, b"%PDF-fixture"), 1)
                self.assertEqual(page.locator("#generated-2").evaluate("el => el.files[0].name"), "resume.pdf")
                self.assertEqual(page.locator("#cover").evaluate("el => el.files.length"), 0)
            finally:
                browser.close()


class WorkdayDynamicSectionsIntegrationTests(unittest.TestCase):
    URL = "https://tenant.wd1.myworkdayjobs.com/application"
    HOST = "tenant.wd1.myworkdayjobs.com"

    def setUp(self):
        import os
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        options = {"headless": True}
        if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            options["executable_path"] = executable
        browser = pw.chromium.launch(**options)
        self.addCleanup(browser.close)
        self.context = browser.new_context(service_workers="block")
        self.page = self.context.new_page()
        self.page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
            <h2>My Experience</h2>
            <section><h3>Work Experience</h3><div id="work-rows"></div>
              <button type="button" data-automation-id="add-button" onclick="addRow('workExperience','work-rows','Job Title')">Add</button></section>
            <section><h3>Education</h3><div id="edu-rows"></div>
              <button type="button" data-automation-id="add-button" onclick="addRow('education','edu-rows','School')">Add</button></section>
            <section><h3>Languages</h3><div id="lang-rows"></div>
              <button type="button" data-automation-id="add-button" onclick="addRow('language','lang-rows','Language')">Add</button></section>
            <section><h3>Skills</h3><div id="skill-rows"></div>
              <button type="button" data-automation-id="add-button" onclick="addRow('skill','skill-rows','Skill')">Add</button></section>
            <section><h3>Resume/CV</h3><div data-automation-id="file-upload-drop-zone">
              <span>Drop files here</span><input id="resume" type="file" accept=".pdf" style="display:none">
              <div id="resume-status"></div></div></section>
            <section><h3>Cover Letter</h3><div data-automation-id="file-upload-drop-zone">
              <span>Drop files here</span><input id="cover" type="file" style="display:none"></div></section>
            <button type="submit" onclick="window.submitClicked=true">Submit</button>
            <script>
              function addRow(key, target, label) {
                const root = document.getElementById(target);
                const row = document.createElement('div');
                const n = root.children.length + 1;
                row.setAttribute('data-automation-id', key + '-' + n);
                const input = document.createElement('input');
                input.id = key + '-' + n + '--value';
                input.setAttribute('data-automation-id', 'value');
                input.setAttribute('aria-label', label);
                row.appendChild(input);
                root.appendChild(row);
              }
              document.getElementById('resume').addEventListener('change', e => {
                const row = document.createElement('div');
                row.setAttribute('data-automation-id', 'file-upload-item');
                row.textContent = e.target.files[0].name;
                document.getElementById('resume-status').replaceChildren(row);
                e.target.value = '';
              });
            </script>"""))
        self.page.goto(self.URL)
        from job_application_agent.discovery import snapshot_after_handoff
        self.schema = snapshot_after_handoff(self.context, self.page, self.HOST, self.URL)

    def test_discovery_distinguishes_named_add_sections_without_clicking(self):
        self.assertEqual([s.key for s in getattr(self.schema, "repeat_sections", ())],
                         ["experience", "education", "languages", "skills"])
        self.assertEqual(self.page.locator("#work-rows input").count(), 0)

    def test_hidden_resume_dropzone_is_discovered_without_cover_letter(self):
        fields = [field for field in self.schema.fields if field.kind == "file"]
        self.assertEqual([field.label for field in fields], ["Resume/CV"])
        self.assertEqual(fields[0].locator.selector, 'input[id="resume"]')
        self.assertEqual(fields[0].upload_mode, "online")

    def test_add_rows_in_reviewed_order_and_distinguish_duplicate_labels(self):
        from job_application_agent.workday_sections import prepare_repeated_sections
        from job_application_agent.human_evidence import resolve_required
        from job_application_agent.private_planning import private_mappings
        choices = iter(["Company A — Engineer\nCompany B — Analyst", "University C", "English", "Python"])
        final, entries = prepare_repeated_sections(self.context, self.page, self.HOST, self.schema, {},
                                                    evidence_tools=None, ask=lambda _: next(choices), show=Mock())
        self.assertEqual(self.page.locator("#work-rows input").count(), 2)
        self.assertEqual(self.page.locator("#edu-rows input").count(), 1)
        self.assertEqual(self.page.locator("#lang-rows input").count(), 1)
        self.assertEqual(self.page.locator("#skill-rows input").count(), 1)
        self.assertFalse(private_mappings(final, {}, {"Job Title": "Wrong"}))
        work = [f for f in final.fields if f.repeat_section == "experience"]
        self.assertEqual(len(work), 2)
        from dataclasses import replace
        answers, shown = {}, []
        result = resolve_required(replace(final, fields=tuple(work)), {}, include_optional=True,
                                  record_context=entries, ask=Mock(side_effect=["Engineer", "Analyst"]),
                                  show=shown.append, confirmed=answers)
        self.assertEqual([result[f.id].value for f in work], ["Engineer", "Analyst"])
        self.assertTrue(any("Company A" in question for question in answers))
        self.assertTrue(any("Company B" in question for question in answers))
        self.assertFalse(self.page.evaluate("() => Boolean(window.submitClicked)"))

    def test_online_upload_scope_requires_consent_and_detects_listed_file(self):
        from contextlib import nullcontext
        from job_application_agent.workday_sections import prepare_resume_upload
        with patch("job_application_agent.online_handoff.native_http_window", return_value=nullcontext()):
            unchanged = prepare_resume_upload(self.context, self.page, self.HOST, self.schema, b"%PDF-test",
                                              ask=lambda _: "SKIP", show=Mock())
            self.assertEqual(unchanged, self.schema)
            self.assertEqual(self.page.locator("#resume-status").inner_text(), "")
            final = prepare_resume_upload(self.context, self.page, self.HOST, self.schema, b"%PDF-test",
                                          ask=lambda _: "UPLOAD", show=Mock())
        self.assertEqual(self.page.locator("#resume-status").inner_text(), "resume.pdf")
        self.assertEqual(self.page.locator("#cover").evaluate("el => el.files.length"), 0)
        self.assertTrue(any(f.attachment_listed for f in final.fields if f.kind == "file"))
        self.assertFalse(self.page.evaluate("() => Boolean(window.submitClicked)"))


class LocalUIBrowserIntegrationTests(unittest.TestCase):
    def test_dashboard_navigation_picker_checks_only_operator_selected_endpoints(self):
        import os
        import threading
        from types import SimpleNamespace
        from playwright.sync_api import sync_playwright, expect
        from job_application_agent import prompts
        from job_application_agent.local_ui import UIHTTPServer
        from job_application_agent.ui_runtime import LocalUI
        from test_local_ui import synthetic_pdf

        def runner(*args, ask, show, **kwargs):
            self.assertEqual(ask(prompts.NAVIGATION_PATHS_PROMPT), "DISCOVER")
            candidates = prompts.NavigationEndpointPrompt.from_paths(("/api/prior",), {"/api/next"})
            paths = candidates.selected_paths(ask(candidates))
            self.assertEqual(paths, ["/api/next"])
            show("Allowed POST paths: " + ", ".join(paths))
            return ask(prompts.TRANSMIT_PROMPT) == "TRANSMIT"

        with TemporaryDirectory() as directory:
            service = LocalUI(Path(directory), runner=runner,
                              client_factory=lambda: SimpleNamespace(list_models=lambda: ["gpt-6-luna"]))
            server = UIHTTPServer(service, 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with sync_playwright() as pw:
                    opts = {"headless": True}
                    if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                        opts["executable_path"] = executable
                    browser = pw.chromium.launch(**opts)
                    try:
                        page = browser.new_page()
                        errors = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        page.goto(f"http://127.0.0.1:{server.server_port}")
                        page.locator("#resume-file").set_input_files(
                            {"name": "Resume.pdf", "mimeType": "application/pdf", "buffer": synthetic_pdf()})
                        expect(page.locator("#resume-name")).to_have_text("Resume.pdf")
                        page.locator("#answer-file").set_input_files(
                            {"name": "answers.json", "mimeType": "application/json", "buffer": b"{}"})
                        expect(page.locator("#profile-status")).to_have_text("Ready")
                        page.locator("#job-url").fill("https://jobs.example.com/application")
                        page.get_by_role("button", name="Start application", exact=True).click()
                        page.get_by_role("button", name="Discover endpoints (offline)", exact=True).click(timeout=15000)
                        prior = page.get_by_role("checkbox", name="Select /api/prior")
                        observed = page.get_by_role("checkbox", name="Select /api/next")
                        review = page.get_by_role("button", name="Review selected endpoints", exact=True)
                        expect(prior).not_to_be_checked()
                        expect(observed).not_to_be_checked()
                        expect(review).to_be_disabled()
                        expect(page.locator("#prompt-controls")).to_contain_text("Observed · unverified")
                        observed.check()
                        expect(review).to_be_enabled()
                        review.click()
                        expect(page.locator("#prompt-context")).to_contain_text("Allowed POST paths: /api/next")
                        expect(page.locator("#prompt-context")).not_to_contain_text("/api/prior")
                        page.get_by_role("button", name="Authorize manual online", exact=True).click()
                        expect(page.locator("#history")).to_contain_text("Prepared offline")
                        self.assertEqual(errors, [])
                    finally:
                        browser.close()
            finally:
                service.close()
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)

    def test_dashboard_profile_and_review_with_real_chromium_mocked_runner(self):
        """Actual UI clicks and fetches on loopback; no managed call or real ATS."""
        import os
        import threading
        from playwright.sync_api import sync_playwright, expect
        from job_application_agent.local_ui import UIHTTPServer
        from job_application_agent.ui_runtime import LocalUI
        from test_local_ui import synthetic_pdf, synthetic_runner
        with TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"OPENAI_AGENT_MODEL": ""}):
                from types import SimpleNamespace
                client = SimpleNamespace(list_models=lambda: ["gpt-6-luna", "gpt-6-astra", "gpt-6.2-sol", "gpt-6.3-astra"])
                service = LocalUI(Path(directory), runner=synthetic_runner, client_factory=lambda: client)
            server = UIHTTPServer(service, 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with sync_playwright() as pw:
                    opts = {"headless": True}
                    if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                        opts["executable_path"] = executable
                    browser = pw.chromium.launch(**opts)
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 900})
                        errors = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        page.goto(f"http://127.0.0.1:{server.server_port}")
                        page.locator("#resume-file").set_input_files(
                            {"name": "resume.pdf", "mimeType": "application/pdf", "buffer": synthetic_pdf()})
                        expect(page.locator("#resume-name")).to_have_text("Resume.pdf")
                        page.locator("#answer-file").set_input_files(
                            {"name": "answers.json", "mimeType": "application/json",
                             "buffer": b'{"Database experience":"SQL","Other programming languages":"Java"}'})
                        expect(page.locator("#answer-count")).to_contain_text("2 need confirmation")
                        expect(page.get_by_role("button", name="Start application")).to_be_disabled()
                        rows = page.locator("#answers tr")
                        expect(rows.first.locator("input")).to_have_value("Database experience")
                        rows.first.get_by_role("button", name="Confirm answer", exact=True).click()
                        expect(page.locator("#answer-count")).to_contain_text("1 need confirmation")
                        expect(rows.first).to_contain_text("Confirmed")
                        expect(rows.nth(1)).to_contain_text("Review required")
                        expect(page.get_by_role("button", name="Start application")).to_be_disabled()
                        rows.nth(1).get_by_role("button", name="Confirm answer", exact=True).click()
                        expect(page.locator("#profile-status")).to_have_text("Ready")
                        page.get_by_role("button", name="+ Add question", exact=True).click()
                        rows.last.locator("input").fill("Temporary question")
                        rows.last.locator("textarea").fill("Temporary answer")
                        page.get_by_role("button", name="+ Add question", exact=True).click()
                        rows.last.locator("input").fill("Second draft")
                        rows.last.locator("textarea").fill("Still unsaved")
                        rows.nth(2).get_by_role("button", name="Confirm answer", exact=True).click()
                        expect(rows.nth(2)).to_contain_text("Confirmed")
                        expect(rows.last.locator("textarea")).to_have_value("Still unsaved")
                        expect(page.get_by_role("button", name="Start application")).to_be_disabled()
                        rows.last.get_by_role("button", name="Remove question").click()
                        expect(rows.first.locator("input")).to_have_value("Temporary question")
                        rows.first.get_by_role("button", name="Remove question").click()
                        expect(rows).to_have_count(2)
                        expect(page.locator("#profile-status")).to_have_text("Ready")
                        page.get_by_text("Workflow settings", exact=True).click()
                        expect(page.locator("#pages")).to_have_value("7")
                        page.locator("#pages").fill("2")
                        expect(page.locator("#semantic")).to_be_checked()
                        expect(page.locator("#browser")).to_have_value("chrome-for-testing")
                        page.locator(".help-tip").hover()
                        expect(page.get_by_role("tooltip")).to_contain_text("reproducible automation")
                        expect(page.get_by_role("tooltip")).to_contain_text("compatibility checks")
                        page.locator("#browser").select_option("chrome")
                        expect(page.get_by_label("LLM model")).to_have_value("gpt-6-luna")
                        expect(page.locator("#model-catalog-status")).to_contain_text("4 account models loaded")
                        expect(page.locator("#model option[value='gpt-6.3-astra']")).to_have_count(1)
                        page.get_by_label("LLM model").select_option("gpt-6-astra")
                        expect(page.locator("#model-label")).to_contain_text("gpt-6-astra")
                        page.locator("#job-url").fill("https://jobs.example.com/app")
                        page.locator("#company").fill("Example")
                        page.locator("#job-title").fill("Engineer")
                        page.get_by_role("button", name="Start application").click()
                        expect(page.get_by_label("LLM model")).to_be_disabled()
                        expect(page.locator("#browser")).to_be_disabled()
                        expect(page.locator("#model-label")).to_have_text("Active model: gpt-6-astra")
                        for label in ("Prepare & open browser", "Reuse cache", "Continue", "Answer questions"):
                            page.get_by_role("button", name=label, exact=True).click(timeout=15000)
                        expect(page.get_by_role("button", name="Authorize semantic search", exact=True)).to_be_visible()
                        page.get_by_role("button", name="Answer directly", exact=True).click(timeout=15000)
                        expect(page.get_by_role("textbox", name="Your answer")).to_be_visible()
                        expect(page.locator("#prompt-context")).to_contain_text("Languages")
                        page.get_by_role("textbox", name="Your answer").fill("English")
                        page.get_by_role("button", name="Confirm question answer", exact=True).click()
                        expect(page.locator("#prompt-context")).to_contain_text("Question: 'Languages'")
                        expect(page.locator("#prompt-context")).to_contain_text("Answer: 'English'")
                        expect(page.locator("#prompt-context")).to_contain_text("Source: Entered by user")
                        expect(page.locator("#answers input").first).to_have_value("Languages")
                        expect(page.locator("#answers textarea").first).to_have_value("English")
                        page.get_by_role("textbox", name="Feedback on draft").fill("Languages is wrong, should be French instead")
                        page.get_by_role("button", name="Revise draft", exact=True).click()
                        expect(page.locator("#prompt-context")).to_contain_text("Proposed correction")
                        expect(page.locator("#answers textarea").first).to_have_value("English")
                        page.get_by_role("button", name="Confirm correction", exact=True).click()
                        expect(page.get_by_role("button", name="Approve offline actions", exact=True)).to_be_visible()
                        expect(page.locator("#answers textarea").first).to_have_value("French")
                        for label in ("Approve offline actions", "Reviewed in browser"):
                            page.get_by_role("button", name=label, exact=True).click(timeout=15000)
                        expect(page.get_by_role("button", name="Finish preparation", exact=True)).to_be_visible()
                        expect(page.locator("#answers input").first).to_have_value("Languages")
                        expect(page.locator("#answers textarea").first).to_have_value("French")
                        expect(page.locator("#answer-count")).to_contain_text("Live snapshot")
                        expect(page.locator("#answers tr").first).to_contain_text("Confirmed")
                        page.get_by_role("button", name="Finish preparation", exact=True).click()
                        expect(page.locator("#history")).to_contain_text("Prepared offline")
                        expect(page.locator("#history")).to_contain_text("Model: gpt-6-astra")
                        expect(page.locator("#history")).to_contain_text("Browser: Google Chrome")
                        page.once("dialog", lambda dialog: dialog.accept())
                        page.get_by_role("button", name="Mark submitted").click()
                        expect(page.locator("#history")).to_contain_text("Submitted (self-reported)")
                        page.locator("#job-url").fill("https://jobs.example.com/another")
                        page.get_by_label("LLM model").select_option("gpt-6.2-sol")
                        with patch("job_application_agent.semantic_evidence._run_turn", return_value=json.dumps({
                            "resume": ["r001"], "answers": ["q001", "q003"],
                            "suggestion": {"value": "Python, SQL and Java", "sources": ["r001", "q001", "q003"]},
                            "conflict": False, "confidence": "high"
                        })) as search:
                            page.get_by_role("button", name="Start application").click()
                            for label in ("Prepare & open browser", "Reuse cache", "Continue", "Answer questions"):
                                page.get_by_role("button", name=label, exact=True).click(timeout=15000)
                            expect(page.locator("#prompt-context")).to_contain_text("cached resume excerpts")
                            expect(page.locator("#prompt-context")).to_contain_text("saved Q&A entries")
                            page.get_by_role("button", name="Authorize semantic search", exact=True).click()
                            expect(page.get_by_role("textbox", name="Your answer")).to_be_visible()
                            expect(page.locator("#prompt-context")).to_contain_text("Question: 'Programming languages'")
                            expect(page.locator("#prompt-context")).to_contain_text("Answer: 'Python, SQL and Java'")
                            expect(page.locator("#prompt-context")).to_contain_text("Saved Q&A source q001")
                            expect(page.locator("#prompt-context")).to_contain_text("Cached resume source r001")
                            expect(page.locator("#prompt-context")).to_contain_text("confidence: high")
                            page.get_by_role("button", name="Use suggested answer", exact=True).click()
                            expect(page.locator("#prompt-context")).to_contain_text("Question: 'Programming languages'")
                            expect(page.locator("#prompt-context")).to_contain_text("Answer: 'Python, SQL and Java'")
                            expect(page.locator("#prompt-context")).to_contain_text("Source: Semantic search (draft)")
                            expect(page.locator("#answers input").first).to_have_value("Programming languages")
                            expect(page.locator("#answers textarea").first).to_have_value("Python, SQL and Java")
                            for label in ("Approve offline actions", "Reviewed in browser"):
                                page.get_by_role("button", name=label, exact=True).click(timeout=15000)
                            expect(page.get_by_role("button", name="Finish preparation", exact=True)).to_be_visible()
                            expect(page.locator("#answers input").first).to_have_value("Programming languages")
                            expect(page.locator("#answers textarea").first).to_have_value("Python, SQL and Java")
                            expect(page.locator("#answer-count")).to_contain_text("Live snapshot")
                            expect(page.locator("#answers tr").first).to_contain_text("Confirmed")
                            page.get_by_role("button", name="Finish preparation", exact=True).click()
                            expect(page.locator("#history")).to_contain_text("Prepared offline")
                            search.assert_called_once()
                            self.assertEqual(search.call_args.args[1]["agent"]["model"], "gpt-6.2-sol")
                            self.assertIn('"question": "Languages", "answer": "French"', search.call_args.args[2])
                            expect(page.locator("#history")).to_contain_text("Model: gpt-6.2-sol")
                            saved = json.loads(service.profile.answers.read_text())
                            self.assertEqual(saved["Languages"], "French")
                            self.assertEqual(saved["Programming languages"], "Python, SQL and Java")
                        self.assertEqual(errors, [])
                    finally:
                        browser.close()
            finally:
                server.shutdown()
                server.server_close()
                worker.join(3)
                service.close()
