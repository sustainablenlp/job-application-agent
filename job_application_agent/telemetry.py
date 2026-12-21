"""Required metadata-only LangSmith traces for live agent workflows.

The SDK is used explicitly (no automatic argument/result instrumentation). Pure
fixtures and diagnostics have no active remote trace and never need credentials.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from datetime import datetime, timezone
import json
import os
import sys
import time
from uuid import UUID, uuid4

DEFAULT_PROJECT = "job-application-agent"
DEFAULT_ENDPOINT = "https://api.smith.langchain.com"
ENDPOINTS = frozenset({DEFAULT_ENDPOINT, "https://eu.api.smith.langchain.com"})
OPERATIONS = {
    "application": "chain", "cli": "chain", "cli_agent": "chain", "telemetry_check": "chain",
    "start_confirmation": "chain", "user_profile_indexing": "chain",
    "resume_read": "tool", "answer_load": "tool",
    "browser_open": "tool", "sign_in_confirmation": "chain", "page": "chain",
    "discovery": "tool", "mapping": "tool", "human_resolution": "chain",
    "planning": "chain", "managed_turn": "llm", "managed_function": "tool",
    "approval": "chain", "execution": "tool", "verification": "tool", "review": "chain",
    "navigation": "chain", "answer_memory": "tool", "manual_handoff": "chain",
}
ROOT_OPERATIONS = frozenset({"application", "cli_agent", "telemetry_check"})
OUTCOMES = frozenset({"ok", "error", "cancelled", "not_completed"})
_parent = ContextVar("telemetry_parent", default=None)


class TelemetryError(ValueError):
    """Sanitized user-facing telemetry failure; never include SDK response text."""


@dataclass
class Span:
    id: UUID
    trace_id: UUID
    dotted_order: str
    client: object = None
    project: str | None = None
    outcome: str = "ok"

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
        # SDK-supplied runtime/environment metadata. Only our fixed payloads.
        client = Client(api_urls={endpoint: key}, api_key=key, workspace_id=workspace,
                        timeout_ms=5000, auto_batch_tracing=False, tracing_mode="langsmith",
                        tracing_sampling_rate=1.0, omit_traced_runtime_info=True,
                        hide_inputs=True, hide_outputs=False, hide_metadata=True)
    except Exception:
        raise TelemetryError("Unable to initialize required LangSmith telemetry. Check configuration.") from None
    return client, project


def _post(run, parent, operation, started):
    try:
        run.client.create_run(name=operation, run_type=OPERATIONS[operation], inputs={},
                              project_name=run.project, id=run.id, trace_id=run.trace_id,
                              parent_run_id=parent.id if parent else None,
                              dotted_order=run.dotted_order, start_time=started)
    except Exception:
        raise TelemetryError("Required LangSmith trace could not start. Check credentials, project and connectivity.") from None


def _patch(run, duration_ms):
    try:
        run.client.update_run(run.id, trace_id=run.trace_id, dotted_order=run.dotted_order,
                              session_name=run.project, end_time=datetime.now(timezone.utc),
                              outputs={"outcome": run.outcome, "duration_ms": duration_ms},
                              error="operation failed" if run.outcome == "error" else None,
                              status="cancelled" if run.outcome == "cancelled" else None)
    except Exception:
        raise TelemetryError("Required LangSmith trace could not finish. Application stopped; prior actions may persist.") from None


@contextmanager
def _span(operation, *, root=None):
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
               root[1] if root else parent.project if parent else None)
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
            print("Required LangSmith trace could not finish; original operation failed.", file=sys.stderr)
        finally:
            if os.getenv("JOB_AGENT_TELEMETRY") == "1":
                try:
                    print(json.dumps({"event": operation, "id": run.id.hex,
                                      "duration_ms": duration_ms, "outcome": run.outcome}), file=sys.stderr)
                except OSError:
                    pass


@contextmanager
def span(operation):
    """Child of the live trace, or a local-only synthetic/diagnostic span."""
    with _span(operation) as run:
        yield run


@contextmanager
def required_trace(operation):
    """Start a synchronous root before any live agent work; no opt-out flag."""
    if operation not in ROOT_OPERATIONS:
        raise ValueError("Unknown root telemetry operation")
    client, project = _new_client()
    try:
        with _span(operation, root=(client, project)) as run:
            yield run
    finally:
        # No queued writes. A close error must not mask a real operation failure.
        try:
            client.close()
        except Exception:
            print("LangSmith client close failed.", file=sys.stderr)


def check_connection():
    """Write and finalize an empty trace to test actual credentials/ingestion."""
    with required_trace("telemetry_check") as run:
        trace_id = str(run.trace_id)
    return trace_id

def traced(operation):
    """Trace a fixed operation name, never the function arguments or result."""
    def decorate(function):
        @wraps(function)
        def call(*args, **kwargs):
            with span(operation):
                return function(*args, **kwargs)
        return call
    return decorate
