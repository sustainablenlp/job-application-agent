"""Opt-in local telemetry; never record arguments, results or exceptions."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import sys
import time
import uuid

OPERATIONS = frozenset({"cli", "resume_read", "answer_load", "discovery", "planning", "execution", "managed_function"})


_parent = ContextVar('telemetry_parent', default=None)


@contextmanager
def span(operation):
    if operation not in OPERATIONS:
        raise ValueError("Unknown telemetry operation")
    enabled = os.getenv("JOB_AGENT_TELEMETRY") == "1"
    remote = os.getenv("JOB_AGENT_LANGSMITH") == "1"
    start = time.monotonic()
    event_id = uuid.uuid4().hex
    outcome = "ok"
    run = None
    if remote:
        try:
            from langsmith import RunTree
            parent = _parent.get()
            run = (parent.create_child(name=operation, run_type="chain", inputs={})
                   if parent is not None else
                   RunTree(name=operation, run_type="chain", inputs={},
                           project_name=os.getenv("LANGSMITH_PROJECT", "job-application-agent")))
            run.post()
        except Exception:
            run = None
            print("LangSmith telemetry unavailable", file=sys.stderr)
    token = _parent.set(run or _parent.get())
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        _parent.reset(token)
        if run is not None:
            try:
                run.end(outputs={"outcome": outcome}, error="operation failed" if outcome == "error" else None)
                run.patch()
            except Exception:
                print("LangSmith telemetry unavailable", file=sys.stderr)
        if enabled:
            try:
                print(json.dumps({"event": operation, "id": event_id,
                                  "duration_ms": round((time.monotonic()-start)*1000),
                                  "outcome": outcome}), file=sys.stderr)
            except OSError:
                pass
