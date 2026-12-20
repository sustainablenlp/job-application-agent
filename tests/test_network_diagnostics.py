import json
import unittest
from unittest.mock import Mock
from job_application_agent.network_diagnostics import NetworkDiagnostics
from job_application_agent.online_handoff import route_manual


class NetworkDiagnosticsTests(unittest.TestCase):
    def test_aggregate_without_private_metadata(self):
        diagnostics = NetworkDiagnostics()
        route = Mock()
        route.request.method = "POST"
        route.request.url = "https://example.com/api/upload"
        route.response = None
        route.fetch.return_value.status = 201
        route_manual(route, "example.com", {"/api/upload"}, diagnostics)
        route_manual(route, "example.com", {"/api/upload"}, diagnostics)
        route.request.url = "https://example.com/private-id?token=secret"
        route_manual(route, "example.com", {"/api/upload"}, diagnostics)
        report = diagnostics.report()
        self.assertEqual(sum(row["count"] for row in report), 3)
        self.assertIn({"method": "POST", "outcome": "response", "authorized_endpoint": True,
                       "status_class": "2xx", "count": 2}, report)
        serialized = json.dumps(report)
        for secret in ("example.com", "upload", "private-id", "secret"):
            self.assertNotIn(secret, serialized)
        self.assertEqual(route.fetch.call_count, 2)
        route.abort.assert_called_once()

    def test_unknown_method_not_retained(self):
        diagnostics = NetworkDiagnostics()
        diagnostics.record("PRIVATE", "blocked")
        self.assertEqual(diagnostics.report()[0]["method"], "OTHER")
