"""Development-only, loopback HTTP UI. No collector, public hosting or CDN."""
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets

from job_application_agent.managed import ManagedError
from job_application_agent.ui_profile import MAX_ANSWERS_BYTES, MAX_PDF_BYTES
from job_application_agent.ui_runtime import LocalUI, DEFAULT_MAX_PAGES, DEFAULT_SEMANTIC_SEARCH

ASSETS = Path(__file__).with_name("web")
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/styles.css": ("styles.css", "text/css; charset=utf-8")}


class UIHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, service, port=8765):
        self.service = service
        self.token = secrets.token_hex(32)
        super().__init__(("127.0.0.1", port), UIHandler)


class UIHandler(BaseHTTPRequestHandler):
    server_version = "JobAgentLocalUI"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        # Request paths, query strings, headers and private values stay off logs.
        pass

    def _send(self, status, content, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; object-src 'none'; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'self'")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(content)
        self.close_connection = True

    def _json(self, status, data):
        self._send(status, json.dumps(data, ensure_ascii=True).encode("utf-8"))

    def _authorize(self, *, api=False, mutation=False):
        hosts = self.headers.get_all("Host") or []
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if len(hosts) != 1 or hosts[0] not in allowed:
            return False
        if not self.path.startswith("/") or self.path.startswith("//"):
            return False
        origins = self.headers.get_all("Origin") or []
        if (origins and origins != ["http://" + hosts[0]]) or (mutation and not origins):
            return False
        if self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            return False
        if api:
            tokens = self.headers.get_all("X-Job-Agent-Token") or []
            if len(tokens) != 1 or not tokens[0].isascii() or not secrets.compare_digest(tokens[0], self.server.token):
                return False
        return True

    def _body(self, maximum, content_type):
        if self.headers.get("Transfer-Encoding") is not None:
            raise ValueError("Chunked requests are not supported.")
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
            raise ValueError("Invalid request length.")
        length = int(lengths[0])
        if length > maximum:
            raise ValueError("Request is too large.")
        if self.headers.get_content_type() != content_type:
            raise ValueError("Invalid request content type.")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("Incomplete request.")
        return data

    def _object(self, maximum=32_000):
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON request key.")
                result[key] = value
            return result
        data = json.loads(self._body(maximum, "application/json"), object_pairs_hook=unique)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def do_GET(self):
        is_api = self.path.startswith("/api/")
        if not self._authorize(api=is_api):
            self._json(403, {"error": "Local UI authorization failed."})
            return
        try:
            if self.path in STATIC:
                file, mime = STATIC[self.path]
                content = (ASSETS / file).read_bytes()
                if self.path == "/":
                    content = content.replace(b"__UI_TOKEN__", self.server.token.encode("ascii"))
                    default = self.server.service.default_model
                    options = "".join(f'<option value="{escape(model)}"{" selected" if model == default else ""}>'
                                      f'{escape(model)}</option>' for model in self.server.service.fallback_models())
                    content = content.replace(b"__MODEL_OPTIONS__", options.encode("utf-8"))
                    content = content.replace(b"__DEFAULT_MAX_PAGES__", str(DEFAULT_MAX_PAGES).encode("ascii"))
                    content = content.replace(b"__DEFAULT_SEMANTIC__", b"checked" if DEFAULT_SEMANTIC_SEARCH else b"")
                self._send(200, content, mime)
            elif self.path == "/api/state":
                self._json(200, self.server.service.state())
            elif self.path == "/api/models":
                self._json(200, self.server.service.available_models())
            else:
                self._json(404, {"error": "Not found."})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self._json(500, {"error": "Unable to read local UI state."})

    def do_POST(self):
        if not self._authorize(api=True, mutation=True):
            self._json(403, {"error": "Local UI authorization failed."})
            return
        service = self.server.service
        try:
            if self.path == "/api/resume":
                result = service.upload_resume(self._body(MAX_PDF_BYTES, "application/pdf"))
            elif self.path == "/api/answers/preview":
                result = service.preview_answers(self._body(MAX_ANSWERS_BYTES, "application/json"))
            elif self.path == "/api/answers":
                result = service.save_answers(self._body(MAX_ANSWERS_BYTES, "application/json"))
            elif self.path == "/api/answers/confirm":
                result = service.confirm_answer(self._object(128_000))
            elif self.path == "/api/answers/remove":
                result = service.remove_answer(self._object(128_000))
            elif self.path == "/api/applications":
                result = {"id": service.start(self._object())}
            elif self.path == "/api/resume-application":
                data = self._object()
                if set(data) != {"application_id", "confirmation"} or data["confirmation"] != "RECONCILE":
                    raise ValueError("Confirm that you will reconcile the current application before resuming.")
                result = {"id": service.resume(data["application_id"])}
            elif self.path == "/api/respond":
                data = self._object()
                if set(data) != {"run_id", "prompt_id", "value"}:
                    raise ValueError("Invalid prompt response.")
                service.respond(data["run_id"], data["prompt_id"], data["value"])
                result = {"ok": True}
            elif self.path == "/api/cancel":
                data = self._object()
                if set(data) != {"run_id"}:
                    raise ValueError("Invalid cancellation.")
                service.cancel(data["run_id"])
                result = {"ok": True}
            elif self.path == "/api/submitted":
                data = self._object()
                if set(data) != {"run_id", "confirmation"} or data["confirmation"] != "I_SUBMITTED":
                    raise ValueError("Explicit human submission confirmation required.")
                service.mark_submitted(data["run_id"])
                result = {"ok": True}
            else:
                self._json(404, {"error": "Not found."})
                return
            self._json(200, result)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, ManagedError) as exc:
            # JSON parsing exception text is not relevant and may expose input.
            self._json(400, {"error": ("Invalid JSON request." if isinstance(exc, json.JSONDecodeError)
                                       else str(exc))})
        except Exception:
            self._json(500, {"error": "Local operation failed; check the private profile or database configuration."})


def serve_ui(directory, port=8765, database_url=None):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("UI port must be between 1024 and 65535.")
    from job_application_agent.telemetry import check_connection
    trace_id = check_connection()
    print(f"Required LangSmith telemetry connected. Check trace ID: {trace_id}")
    service = LocalUI(Path(directory), database_url)
    try:
        with UIHTTPServer(service, port) as server:
            print(f"Local Job Application Agent: http://127.0.0.1:{server.server_port}")
            print("Keep this terminal open. Ctrl-C shuts down the local server.")
            server.serve_forever()
    finally:
        service.close()
