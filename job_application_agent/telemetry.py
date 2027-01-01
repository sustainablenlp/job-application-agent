"""Required metadata-only LangSmith traces for live agent workflows.

The SDK is used explicitly with a versioned, allowlisted structural schema
(no automatic argument/result instrumentation). Pure
fixtures and diagnostics have no active remote trace and never need credentials.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from datetime import datetime, timezone
import json
import os
import sys
import time
from uuid import UUID, uuid4

from job_application_agent.telemetry_schema import CONTRACTS, VERSION, validate_fields

DEFAULT_PROJECT = "job-application-agent"
DEFAULT_ENDPOINT = "https://api.smith.langchain.com"
ENDPOINTS = frozenset({DEFAULT_ENDPOINT, "https://eu.api.smith.langchain.com"})
OPERATIONS = {
    "application": "chain", "cli": "chain", "cli_agent": "chain", "telemetry_check": "chain",
    "start_confirmation": "chain", "user_profile_indexing": "chain",
    "resume_read": "tool", "answer_load": "tool",
    "browser_open": "tool", "sign_in_confirmation": "chain", "page": "chain",
    "discovery": "tool", "section_setup": "chain", "resume_upload": "tool", "mapping": "tool", "human_resolution": "chain",
    "planning": "chain", "semantic_search": "chain", "managed_turn": "llm", "managed_function": "tool",
    "approval": "chain", "execution": "tool", "verification": "tool", "review": "chain",
    "navigation": "chain", "answer_memory": "tool", "manual_handoff": "chain",
}
ROOT_OPERATIONS = frozenset({"application", "cli_agent", "telemetry_check"})
OUTCOMES = frozenset({"ok", "error", "cancelled", "not_completed"})
_parent = ContextVar("telemetry_parent", default=None)


class TelemetryError(ValueError):
    """Sanitized user-facing telemetry failure; never include SDK response text."""


def _failure_detail(exc):
    """Classify known transport failures without exposing payloads or credentials."""
    # The SDK wraps HTTP errors; their response status remains in the exception
    # chain. Do not stringify exceptions, response bodies, headers or requests.
    chain = []
    seen = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__

    try:
        from requests.exceptions import HTTPError
    except ImportError:
        HTTPError = ()
    for error in chain:
        if isinstance(error, HTTPError) and error.response is not None:
            status = error.response.status_code
            if type(status) is not int or not 400 <= status <= 599:
                continue
            if status == 401:
                return "HTTP 401: check LANGSMITH_API_KEY and account region."
            if status == 403:
                return ("HTTP 403: verify that the key can write traces in the workspace; "
                        "set LANGSMITH_WORKSPACE_ID explicitly.")
            if status == 404:
                return "HTTP 404: check LANGSMITH_ENDPOINT, workspace and project."
            if status in (400, 422):
                return "HTTP %d: check workspace/project configuration or SDK compatibility." % status
            if status == 408:
                return "HTTP 408: LangSmith request timed out."
            if status == 429:
                return "HTTP 429: LangSmith rate limit or quota; retry later."
            if status >= 500:
                return "HTTP %d: LangSmith service or gateway error; retry later." % status
            return "HTTP %d: LangSmith rejected the request." % status

    # Use an allowlist of known SDK/transport exception categories for versions
    # that do not retain an HTTP response. Never include arbitrary class names.
    categories = {type(error).__name__ for error in chain}
    if "LangSmithAuthError" in categories:
        return "Authentication failed: check LANGSMITH_API_KEY and account region."
    if "LangSmithRateLimitError" in categories:
        return "LangSmith rate limit or quota; retry later."
    if categories & {"SSLError", "SSLCertVerificationError"}:
        return "TLS verification failed: check your certificate trust and proxy settings."
    if categories & {"ReadTimeout", "ConnectTimeout", "Timeout", "LangSmithRequestTimeout"}:
        return "LangSmith request timed out; check connectivity."
    if categories & {"ConnectionError", "LangSmithConnectionError", "ProxyError"}:
        return "Connection failed: check internet, DNS, VPN/proxy and LANGSMITH_ENDPOINT."
    if "LangSmithNotFoundError" in categories:
        return "Resource not found: check LANGSMITH_ENDPOINT, workspace and project."
    if "LangSmithAPIError" in categories:
        return "LangSmith service error; retry later."
    if categories & {"ImportError", "ModuleNotFoundError", "TypeError"}:
        return "Local SDK integration error; run make tests and check the installed LangSmith version."
    return ("Check credentials, workspace (LANGSMITH_WORKSPACE_ID), project and connectivity. "
            "No safe additional error detail is available.")


@dataclass
class Span:
    id: UUID
    trace_id: UUID
    dotted_order: str
    client: object = None
    project: str | None = None
    outcome: str = "ok"
    parent_id: UUID | None = None
    operation: str = ""
    parent: "Span | None" = field(default=None, repr=False)
    inputs: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)

    def record(self, **fields):
        self.outputs.update(validate_fields(self.operation, fields, output=True))

    def increment(self, key):
        self.record(**{key: self.outputs.get(key, 0) + 1})

    def finish(self, outcome):
        if outcome not in OUTCOMES:
            raise ValueError("Unknown telemetry outcome")
        self.outcome = outcome


def _new_client():
    key = os.getenv("LANGSMITH_API_KEY", "").strip()
    if not key:
        raise TelemetryError("LangSmith is required. Export LANGSMITH_API_KEY and run make telemetry-check.")
    project = os.getenv("LANGSMITH_PROJECT", DEFAULT_PROJECT).strip()
    endpoint = os.getenv("LANGSMITH_ENDPOINT", DEFAULT_ENDPOINT).strip().rstrip("/")
    workspace = os.getenv("LANGSMITH_WORKSPACE_ID", "").strip()
    if not project or len(project) > 128 or any(not ch.isprintable() for ch in project):
        raise TelemetryError("Set a valid LANGSMITH_PROJECT (1-128 printable characters).")
    if endpoint not in ENDPOINTS:
        raise TelemetryError("LANGSMITH_ENDPOINT must be the supported US or EU LangSmith HTTPS endpoint.")
    if workspace:
        try:
            workspace = str(UUID(workspace))
        except ValueError:
            raise TelemetryError("LANGSMITH_WORKSPACE_ID must be a workspace UUID.") from None
    try:
        from langsmith import Client
        # Explicit endpoint/key, no mirrors, sampling, background batches or
        # SDK-supplied runtime/environment metadata. Only our explicitly validated payloads.
        client = Client(api_urls={endpoint: key}, api_key=key, workspace_id=workspace,
                        timeout_ms=5000, auto_batch_tracing=False, tracing_mode="langsmith",
                        tracing_sampling_rate=1.0, omit_traced_runtime_info=True,
                        hide_inputs=False, hide_outputs=False, hide_metadata=True)
    except Exception as exc:
        raise TelemetryError("Unable to initialize required LangSmith telemetry. " + _failure_detail(exc)) from None
    return client, project


def _post(run, parent, operation, started):
    try:
        run.client.create_run(name=operation, run_type=OPERATIONS[operation],
                              inputs={"schema_version": VERSION, "purpose": CONTRACTS[operation].purpose,
                                      **validate_fields(operation, run.inputs)},
                              project_name=run.project, id=run.id, trace_id=run.trace_id,
                              parent_run_id=parent.id if parent else None,
                              dotted_order=run.dotted_order, start_time=started)
    except Exception as exc:
        raise TelemetryError("Required LangSmith trace could not start. " + _failure_detail(exc)) from None


def _patch(run, duration_ms):
    try:
        run.client.update_run(run.id, trace_id=run.trace_id, dotted_order=run.dotted_order,
                              parent_run_id=run.parent_id, session_name=run.project, end_time=datetime.now(timezone.utc),
                              outputs={"outcome": run.outcome, "duration_ms": duration_ms,
                                       "result_description": CONTRACTS[run.operation].result,
                                       **validate_fields(run.operation, run.outputs, output=True)},
                              error=("operation failed" + (": " + run.outputs["failure_reason"]
                                     if "failure_reason" in run.outputs else "")) if run.outcome == "error" else None,
                              status="cancelled" if run.outcome == "cancelled" else None)
    except Exception as exc:
        raise TelemetryError("Required LangSmith trace could not finish. Application stopped; prior actions may persist. Operation: " + run.operation + ". " + _failure_detail(exc)) from None


@contextmanager
def _span(operation, *, root=None, inputs=None):
    if operation not in OPERATIONS:
        raise ValueError("Unknown telemetry operation")
    parent = _parent.get() if root is None else None
    started = datetime.now(timezone.utc)
    start = time.monotonic()
    run_id = uuid4()
    order = started.strftime("%Y%m%dT%H%M%S%fZ") + str(run_id)
    run = Span(run_id, parent.trace_id if parent else run_id,
               parent.dotted_order + "." + order if parent else order,
               root[0] if root else parent.client if parent else None,
               root[1] if root else parent.project if parent else None,
               parent_id=parent.id if parent else None, operation=operation,
               parent=parent, inputs=validate_fields(operation, inputs or {}))
    if run.client is not None:
        # Fail before the protected operation is entered.
        _post(run, parent, operation, started)
    token = _parent.set(run)
    failed = False
    try:
        yield run
    except BaseException as exc:
        failed = True
        run.finish("cancelled" if run.outcome == "cancelled" or isinstance(exc, (KeyboardInterrupt, EOFError)) else "error")
        if run.outcome == "error":
            name = type(exc).__name__
            category = ("telemetry_error" if isinstance(exc, TelemetryError) else
                        "timeout" if name == "TimeoutError" else
                        "managed_error" if name == "ManagedError" else
                        "browser_error" if name == "Error" else
                        "validation_error" if isinstance(exc, ValueError) else
                        "io_error" if isinstance(exc, OSError) else "unexpected_error")
            run.record(failure_category=category)
        raise
    finally:
        _parent.reset(token)
        duration_ms = round((time.monotonic() - start) * 1000)
        try:
            if run.client is not None:
                _patch(run, duration_ms)
        except TelemetryError:
            if not failed:
                raise
            # Retain the primary failure; still make the telemetry failure visible.
            print("Required LangSmith trace could not finish (" + operation + "); original operation failed.", file=sys.stderr)
        finally:
            if os.getenv("JOB_AGENT_TELEMETRY") == "1":
                try:
                    print(json.dumps({"event": operation, "id": run.id.hex,
                                      "duration_ms": duration_ms, "outcome": run.outcome}), file=sys.stderr)
                except OSError:
                    pass


@contextmanager
def span(operation, **inputs):
    """Child of the live trace, or a local-only synthetic/diagnostic span."""
    with _span(operation, inputs=inputs) as run:
        yield run


@contextmanager
def required_trace(operation, **inputs):
    """Start a synchronous root before any live agent work; no opt-out flag."""
    if operation not in ROOT_OPERATIONS:
        raise ValueError("Unknown root telemetry operation")
    client, project = _new_client()
    try:
        with _span(operation, root=(client, project), inputs=inputs) as run:
            yield run
    finally:
        # No queued writes. A close error must not mask a real operation failure.
        try:
            client.close()
        except Exception:
            print("LangSmith client close failed.", file=sys.stderr)


def check_connection():
    """Verify synchronous nested create/finish, including cancellation."""
    with required_trace("telemetry_check", synthetic=True) as run:
        trace_id = str(run.trace_id)
        with span("start_confirmation", confirmation_required=True) as gate:
            gate.record(approved=True)
        with span("approval", action_count=0, revision_number=0) as gate:
            gate.record(decision="cancel", approved=False)
            gate.finish("cancelled")
        run.record(nested_writes_verified=True)
    return trace_id

def record_current(operation, **fields):
    """Only annotate the matching active span; local-only callers need no trace."""
    run = _parent.get()
    if run is not None and run.operation == operation:
        run.record(**fields)


def record_ancestor(operation, **fields):
    run = _parent.get()
    while run is not None:
        if run.operation == operation:
            run.record(**fields)
            return
        run = run.parent


def increment_current(operation, key):
    run = _parent.get()
    if run is not None and run.operation == operation:
        run.increment(key)


def traced(operation):
    """Trace a fixed operation name, never the function arguments or result."""
    def decorate(function):
        @wraps(function)
        def call(*args, **kwargs):
            with span(operation):
                return function(*args, **kwargs)
        return call
    return decorate
