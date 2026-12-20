import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from job_application_agent.online_handoff import route_manual, manual_transition
from job_application_agent.upload_receipt import (
    MAX_RECEIPT_BYTES, ReceiptContract, UploadExpectation, UploadReceiptVerifier, load_receipt_contract,
)


PATH = "/api/upload"
HOST = "jobs.example.com"
DIGEST = hashlib.sha256(b"approved PDF bytes").hexdigest()
CONFIG = {
    "path": PATH, "id_keys": ["attachment", "id"], "sha256_keys": ["attachment", "sha256"],
    "status_keys": ["state"], "accepted_status": "stored",
}
CONTRACT = ReceiptContract(PATH, ("attachment", "id"), ("attachment", "sha256"), ("state",), "stored")
EXPECTATION = UploadExpectation(CONTRACT, DIGEST)


def response(*, body=None, status=201, media="application/json; charset=utf-8", headers=None):
    if body is None:
        body = json.dumps({"attachment": {"id": "private-id", "sha256": DIGEST}, "state": "stored"}).encode()
    obj = Mock()
    obj.status = status
    obj.headers = {"content-type": media, "content-length": str(len(body))} if headers is None else headers
    obj.body.return_value = body
    return obj


class ReceiptTests(unittest.TestCase):
    def test_contract_path_must_be_independently_allowlisted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.json"
            path.write_text(json.dumps(CONFIG))
            self.assertEqual(load_receipt_contract(path, {PATH}), CONTRACT)
            with self.assertRaises(ValueError):
                load_receipt_contract(path, {"/api/other"})
            for invalid in [
                {**CONFIG, "path": "https://jobs.example.com/api/upload"},
                {**CONFIG, "status_keys": CONFIG["id_keys"]},
                {**CONFIG, "id_keys": []},
                {**CONFIG, "sha256_keys": [1]},
                {**CONFIG, "accepted_status": True},
                {**CONFIG, "extra": "private"},
            ]:
                with self.subTest(invalid=invalid):
                    path.write_text(json.dumps(invalid))
                    with self.assertRaises(ValueError):
                        load_receipt_contract(path, {PATH})
            path.write_text('{"path":"/api/upload","path":"/api/other"}')
            with self.assertRaises(ValueError):
                load_receipt_contract(path, {PATH})
            path.write_text(" " * 20_000)
            with self.assertRaises(ValueError):
                load_receipt_contract(path, {PATH})

    def test_matching_explicit_server_receipt_only(self):
        verifier = UploadReceiptVerifier(EXPECTATION)
        result = response()
        verifier.observe(PATH, result)
        self.assertTrue(verifier.report()["upload_verified"])
        self.assertEqual(verifier.report()["matching_receipt_count"], 1)
        self.assertEqual(verifier.report()["receipt_observed_count"], 1)
        result.body.assert_called_once()
        self.assertNotIn("private-id", json.dumps(verifier.report()))
        self.assertNotIn(DIGEST, json.dumps(verifier.report()))

    def test_malformed_receipt_never_verifies(self):
        for payload in [
            {"state": "stored"},
            {"attachment": {"id": "x", "sha256": "0" * 64}, "state": "stored"},
            {"attachment": {"id": "", "sha256": DIGEST}, "state": "stored"},
            {"attachment": {"id": 5, "sha256": DIGEST}, "state": "stored"},
            {"attachment": {"id": "x", "sha256": DIGEST}, "state": "pending"},
            {"attachment": [{"id": "x", "sha256": DIGEST}], "state": "stored"},
        ]:
            with self.subTest(payload=payload):
                verifier = UploadReceiptVerifier(EXPECTATION)
                verifier.observe(PATH, response(body=json.dumps(payload).encode()))
                self.assertFalse(verifier.report()["upload_verified"])
        for body in (b"not-json", b"\xff", b'{"state":"pending","state":"stored"}'):
            verifier = UploadReceiptVerifier(EXPECTATION)
            verifier.observe(PATH, response(body=body))
            self.assertFalse(verifier.report()["upload_verified"])

    def test_noneligible_responses_never_read_body(self):
        for result in [
            response(status=202), response(status=206), response(status=400), response(media="text/html"),
            response(headers={"content-type": "application/json"}),
            response(headers={"content-type": "application/json", "content-length": str(MAX_RECEIPT_BYTES + 1)}),
            response(headers={"content-type": "application/json", "content-length": "20", "content-encoding": "gzip"}),
        ]:
            verifier = UploadReceiptVerifier(EXPECTATION)
            verifier.observe(PATH, result)
            self.assertFalse(verifier.report()["upload_verified"])
            result.body.assert_not_called()
        verifier = UploadReceiptVerifier(EXPECTATION)
        other = response()
        verifier.observe("/api/other", other)
        other.body.assert_not_called()
        self.assertEqual(verifier.report()["receipt_observed_count"], 0)

    def test_body_length_mismatch_and_reader_errors_fail_closed(self):
        verifier = UploadReceiptVerifier(EXPECTATION)
        result = response()
        result.headers["content-length"] = "1"
        verifier.observe(PATH, result)
        result.body.side_effect = RuntimeError("private body content")
        verifier.observe(PATH, result)
        self.assertFalse(verifier.report()["upload_verified"])
        self.assertEqual(verifier.report()["receipt_observed_count"], 2)

    def test_router_only_observes_authorized_exact_posts(self):
        for method, url, paths, status, should_verify, should_read in [
            ("POST", f"https://{HOST}{PATH}", {PATH}, 201, True, True),
            ("GET", f"https://{HOST}{PATH}", {PATH}, 200, False, False),
            ("POST", f"https://{HOST}{PATH}?token=secret", {PATH}, 200, False, False),
            ("POST", "https://other.example.com/api/upload", {PATH}, 201, False, False),
            ("POST", f"https://{HOST}{PATH}", {"/api/other"}, 201, False, False),
            ("POST", f"https://{HOST}/api/other", {PATH, "/api/other"}, 201, False, False),
            ("POST", f"https://{HOST}{PATH}", {PATH}, 302, False, False),
        ]:
            with self.subTest(method=method, url=url, status=status):
                route = Mock()
                route.request.method, route.request.url = method, url
                result = response(status=status)
                route.fetch.return_value = result
                verifier = UploadReceiptVerifier(EXPECTATION)
                route_manual(route, HOST, paths, receipt_verifier=verifier)
                self.assertEqual(verifier.report()["upload_verified"], should_verify)
                self.assertEqual(result.body.called, should_read)
                if should_verify:
                    route.fulfill.assert_called_once_with(response=result)
                    result.dispose.assert_called_once()

    def test_default_router_does_not_read_bodies(self):
        route = Mock()
        route.request.method, route.request.url = "POST", f"https://{HOST}{PATH}"
        result = response()
        route.fetch.return_value = result
        route_manual(route, HOST, {PATH})
        route.fulfill.assert_called_once_with(response=result)
        result.body.assert_not_called()

    def test_bounded_manual_online_phase_reports_aggregate_receipt(self):
        from unittest.mock import patch
        context, page, show = Mock(), Mock(), Mock()
        page.url = f"https://{HOST}/application"
        page.is_closed.return_value = False

        def transition(*args, **kwargs):
            route = Mock()
            route.request.method, route.request.url = "POST", f"https://{HOST}{PATH}"
            route.fetch.return_value = response()
            context.route.call_args.args[1](route)
            return True

        with patch("job_application_agent.online_handoff._wait_for_transition", side_effect=transition):
            self.assertTrue(manual_transition(context, page, HOST, [PATH],
                                              ask=lambda _: "TRANSMIT", show=show,
                                              upload_expectation=EXPECTATION))
        report = json.loads(show.call_args.args[0])
        self.assertTrue(report["upload_verified"])
        self.assertFalse(report["submission_verified"])
        self.assertEqual(report["matching_receipt_count"], 1)
        self.assertNotIn("private-id", str(show.call_args_list))
        self.assertNotIn(DIGEST, str(show.call_args_list))

    def test_invalid_contract_stops_before_sign_in(self):
        from job_application_agent.approved_executor import prepare_offline
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "receipt.json"
            config.write_text(json.dumps(CONFIG))
            ask = Mock()
            with self.assertRaisesRegex(ValueError, "Invalid upload receipt contract"):
                prepare_offline(Mock(), f"https://{HOST}/application", "model",
                                Path("resume.pdf"), Path("answers.json"), Path("cache.json"),
                                upload_receipt=config, online_paths=(), ask=ask, show=Mock())
            ask.assert_not_called()

    def test_real_playwright_api_response_from_inert_local_receipt_server(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from playwright.sync_api import sync_playwright

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                uploaded = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.dumps({
                    "attachment": {"id": "synthetic-attachment", "sha256": hashlib.sha256(uploaded).hexdigest()},
                    "state": "stored",
                }).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        # A test-only loopback server with synthetic bytes, not an ATS or a
        # production route-policy exception. APIRequestContext needs no Chromium.
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    request = pw.request.new_context()
                    try:
                        for payload, expected in [(b"approved PDF bytes", True), (b"wrong bytes", False)]:
                            result = request.post(f"http://127.0.0.1:{server.server_port}{PATH}",
                                                  data=payload, headers={"Content-Type": "application/pdf"})
                            verifier = UploadReceiptVerifier(EXPECTATION)
                            verifier.observe(PATH, result)
                            self.assertEqual(verifier.report()["upload_verified"], expected)
                            result.dispose()
                    finally:
                        request.dispose()
            finally:
                server.shutdown()
                thread.join()
