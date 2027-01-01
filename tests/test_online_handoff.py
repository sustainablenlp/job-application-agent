import unittest
from threading import Event, get_ident
from unittest.mock import Mock, call, patch
from job_application_agent.online_handoff import permitted_request, validate_paths, manual_online, route_manual, manual_transition, _wait_for_transition


class OnlineHandoffTests(unittest.TestCase):
    def test_request_policy(self):
        paths = validate_paths(["/api/upload"])
        for method, url, expected in [
            ("GET", "https://example.com/form", True),
            ("POST", "https://example.com/api/upload", True),
            ("POST", "https://example.com/api/upload?x=1", False),
            ("POST", "https://example.com/api/submit", False),
            ("POST", "https://other.example.com/api/upload", False),
            ("PUT", "https://example.com/api/upload", False),
            ("GET", "http://example.com/form", False),
        ]:
            with self.subTest(method=method, url=url):
                self.assertEqual(permitted_request(method, url, "example.com", paths), expected)

    def test_invalid_paths(self):
        for path in ["//other.com", "/a/../b", "/a?b", "/a%2fb", "*"]:
            with self.assertRaises(ValueError):
                validate_paths([path])

    def test_cancel_keeps_context_untouched(self):
        context, page = Mock(), Mock()
        self.assertFalse(manual_online(context, page, "example.com", ["/api/upload"],
                                      ask=lambda _: "CANCEL", show=Mock()))
        self.assertEqual(context.mock_calls, [])
        self.assertEqual(page.mock_calls, [])

    def test_redirect_not_forwarded(self):
        route = Mock()
        route.request.method = "POST"
        route.request.url = "https://example.com/api/upload"
        route.fetch.return_value.status = 302
        route_manual(route, "example.com", {"/api/upload"})
        route.fetch.assert_called_once_with(max_redirects=0, max_retries=0, timeout=15000)
        route.abort.assert_called_once()
        route.fulfill.assert_not_called()


    def test_offline_transition_never_enables_network(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        with patch("job_application_agent.online_handoff._wait_for_transition", return_value=True) as wait:
            self.assertTrue(manual_transition(context, page, "example.com", [], show=Mock()))
            wait.assert_called_once()
        self.assertEqual(context.mock_calls, [])
        page.click.assert_not_called()

    def test_offline_transition_observes_only_bounded_exact_same_host_post_paths(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        observed = set()

        def wait(current, **kwargs):
            observer = page.on.call_args.args[1]
            for method, url in [
                ("POST", "https://example.com/api/next"),
                ("POST", "https://example.com/api/next"),
                ("POST", "https://example.com/api/next?token=private"),
                ("POST", "https://other.example.com/api/save"),
                ("GET", "https://example.com/api/lookup"),
                ("POST", "https://example.com/api/unsafe%2fpath"),
            ]:
                observer(Mock(method=method, url=url))
            return True

        with patch("job_application_agent.online_handoff._wait_for_transition", side_effect=wait):
            self.assertTrue(manual_transition(context, page, "example.com", [], show=Mock(),
                                              observed_posts=observed))
        self.assertEqual(observed, {"/api/next"})
        page.remove_listener.assert_called_once_with("request", page.on.call_args.args[1])
        self.assertEqual(context.mock_calls, [])

    def test_restricted_transition_observes_unknown_paths_without_authorizing_them(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        observed = {"/old"}

        def wait(current, **kwargs):
            observer = page.on.call_args.args[1]
            observer(Mock(method="POST", url="https://example.com/api/next"))
            observer(Mock(method="POST", url="https://example.com/api/additional"))
            observer(Mock(method="POST", url="https://example.com/api/unknown?private=1"))
            return True

        with patch("job_application_agent.online_handoff._wait_for_transition", side_effect=wait):
            self.assertTrue(manual_transition(context, page, "example.com", ["/api/next"],
                                              ask=lambda _: "TRANSMIT", show=Mock(), observed_posts=observed))
        self.assertEqual(observed, {"/api/additional"})
        self.assertFalse(permitted_request("POST", "https://example.com/api/additional", "example.com", ["/api/next"]))
        page.remove_listener.assert_called_once_with("request", page.on.call_args.args[1])
        self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])

    def test_normal_network_requires_distinct_consent_and_restores_isolation(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"

        def ask(prompt):
            self.assertIn("CONNECT", prompt)
            self.assertEqual(context.mock_calls, [])  # still isolated during consent
            return "CONNECT"

        def wait(current, **kwargs):
            self.assertEqual(context.set_offline.call_args_list, [call(False)])
            self.assertEqual(context.unroute_all.call_args_list, [call(behavior="wait")])
            context.route.assert_not_called()  # native browser HTTP, not route.fetch()
            return True

        with patch("job_application_agent.online_handoff._wait_for_transition", side_effect=wait):
            self.assertTrue(manual_transition(context, page, "example.com", [], normal_network=True,
                                              ask=ask, show=Mock()))
        self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
        route = Mock()
        context.route.call_args.args[1](route)
        route.abort.assert_called_once()
        route.fetch.assert_not_called()
        page.click.assert_not_called()
        page.goto.assert_not_called()

    def test_normal_network_consent_is_traced_without_request_data(self):
        from job_application_agent.telemetry import required_trace, span
        for consent, confirmed in (("CONNECT", True), ("CANCEL", False)):
            with self.subTest(consent=consent):
                context, page, client = Mock(), Mock(), Mock()
                page.is_closed.return_value = False
                page.url = "https://example.com/private-form"
                with (patch("job_application_agent.telemetry._new_client", return_value=(client, "test")),
                      patch("job_application_agent.online_handoff._wait_for_transition", return_value=True)):
                    with required_trace("application"):
                        with span("navigation", mode="manual"):
                            self.assertEqual(manual_transition(context, page, "example.com", [], normal_network=True,
                                                               ask=lambda _: consent, show=Mock()), confirmed)
                nav_id = next(c.kwargs["id"] for c in client.create_run.call_args_list
                              if c.kwargs["name"] == "navigation")
                nav = next(c.kwargs["outputs"] for c in client.update_run.call_args_list if c.args[0] == nav_id)
                self.assertIs(nav["normal_network_authorized"], confirmed)
                self.assertIs(nav["online_authorized"], confirmed)
                self.assertNotIn("example.com", str(client.mock_calls))
                self.assertNotIn("private-form", str(client.mock_calls))

    def test_normal_network_cancellation_does_not_reconnect(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        with patch("job_application_agent.online_handoff._wait_for_transition") as wait:
            self.assertFalse(manual_transition(context, page, "example.com", [], normal_network=True,
                                               ask=lambda _: "CANCEL", show=Mock()))
        self.assertEqual(context.mock_calls, [])
        wait.assert_not_called()

    def test_normal_network_is_reisolated_on_cancel_or_exception(self):
        for failure in (None, RuntimeError("failure")):
            with self.subTest(failure=failure):
                context, page = Mock(), Mock()
                page.is_closed.return_value = False
                page.url = "https://example.com/form"
                with patch("job_application_agent.online_handoff._wait_for_transition",
                           return_value=False, side_effect=failure):
                    if failure is None:
                        self.assertFalse(manual_transition(context, page, "example.com", [], normal_network=True,
                                                           ask=lambda _: "CONNECT", show=Mock()))
                    else:
                        with self.assertRaises(RuntimeError):
                            manual_transition(context, page, "example.com", [], normal_network=True,
                                              ask=lambda _: "CONNECT", show=Mock())
                self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
                context.route.assert_called_once()

    def test_normal_network_cannot_be_combined_with_restricted_paths(self):
        context, page = Mock(), Mock()
        with self.assertRaises(ValueError):
            manual_transition(context, page, "example.com", ["/api/next"], normal_network=True,
                              ask=Mock(), show=Mock())
        self.assertEqual(context.mock_calls, [])
        self.assertEqual(page.mock_calls, [])

    def test_online_transition_requires_authorization_and_restores_deny_all(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        with patch("job_application_agent.online_handoff._wait_for_transition", return_value=True):
            self.assertTrue(manual_transition(context, page, "example.com", ["/api/next"],
                                              ask=lambda _: "TRANSMIT", show=Mock()))
        self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
        self.assertEqual(context.unroute_all.call_args_list, [call(behavior="wait"), call(behavior="wait")])
        self.assertEqual([c[0] for c in context.mock_calls],
                         ["unroute_all", "route", "set_offline", "set_offline", "unroute_all", "route"])
        # Both the deactivated forwarding handler and the new deny-all route
        # must abort even an otherwise authorized POST.
        for invocation in context.route.call_args_list:
            route = Mock()
            route.request.method = "POST"
            route.request.url = "https://example.com/api/next"
            invocation.args[1](route)
            route.abort.assert_called_once()
            route.fetch.assert_not_called()
        page.click.assert_not_called()

    def test_cancel_or_error_during_online_transition_reisolates(self):
        for failure in (None, RuntimeError("failure")):
            with self.subTest(failure=failure):
                context, page = Mock(), Mock()
                page.is_closed.return_value = False
                page.url = "https://example.com/form"
                with patch("job_application_agent.online_handoff._wait_for_transition",
                           return_value=False, side_effect=failure):
                    if failure is None:
                        self.assertFalse(manual_transition(context, page, "example.com", ["/api/next"],
                                                          ask=lambda _: "TRANSMIT", show=Mock()))
                    else:
                        with self.assertRaises(RuntimeError):
                            manual_transition(context, page, "example.com", ["/api/next"],
                                              ask=lambda _: "TRANSMIT", show=Mock())
                self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
                self.assertEqual(context.route.call_count, 2)

    def test_cancel_transmit_never_reconnects(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        with patch("job_application_agent.online_handoff._wait_for_transition") as wait:
            self.assertFalse(manual_transition(context, page, "example.com", ["/api/next"],
                                               ask=lambda _: "CANCEL", show=Mock()))
        wait.assert_not_called()
        self.assertEqual(context.mock_calls, [])

    def test_transition_pumps_playwright_while_waiting_for_console(self):
        page = Mock()
        page.is_closed.return_value = False
        pump = Event()
        main_thread = get_ident()

        def ask(_):
            self.assertNotEqual(get_ident(), main_thread)
            if not pump.wait(2):
                raise AssertionError("Playwright events were not pumped")
            return "CONTINUE"

        def wait(_):
            self.assertEqual(get_ident(), main_thread)
            pump.set()

        page.wait_for_timeout.side_effect = wait
        self.assertTrue(_wait_for_transition(page, ask=ask, show=Mock()))
        page.wait_for_timeout.assert_called()

    def test_check_reported_navigation_failure_returns_to_isolated_discovery(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        decisions = iter(["TRANSMIT", "CHECK"])
        from job_application_agent.telemetry import required_trace, span
        client = Mock()
        with patch("job_application_agent.telemetry._new_client", return_value=(client, "test")):
            with required_trace("application"):
                with span("navigation", mode="manual"):
                    self.assertTrue(manual_transition(context, page, "example.com", ["/api/next"],
                                                      ask=lambda _: next(decisions), show=Mock()))
        nav_id = next(c.kwargs["id"] for c in client.create_run.call_args_list if c.kwargs["name"] == "navigation")
        nav = next(c.kwargs["outputs"] for c in client.update_run.call_args_list if c.args[0] == nav_id)
        self.assertTrue(nav["online_authorized"])
        self.assertEqual(nav["authorized_post_path_count"], 1)
        self.assertEqual(nav["transition_response"], "check")
        self.assertFalse(nav["transition_confirmed"])
        self.assertNotIn("/api/next", str(client.mock_calls))
        self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
        page.click.assert_not_called()

    def test_manual_online_cooperative_cancel_reisolates_without_clicks(self):
        context, page = Mock(), Mock()
        page.is_closed.return_value = False
        page.url = "https://example.com/form"
        self.assertFalse(manual_online(context, page, "example.com", ["/api/submit"],
                                      ask=lambda _: "TRANSMIT", show=Mock(), cancelled=lambda: True))
        self.assertEqual(context.set_offline.call_args_list, [call(False), call(True)])
        page.click.assert_not_called()
