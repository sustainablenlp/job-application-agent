import unittest
from unittest.mock import Mock
from job_application_agent.online_handoff import permitted_request, validate_paths, manual_online, route_manual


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
