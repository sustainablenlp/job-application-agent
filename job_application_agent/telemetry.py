"""Opt-in local telemetry; never record arguments, results or exceptions."""
from contextlib import contextmanager
import json
import os
import sys
import time
import uuid

OPERATIONS = frozenset({"cli", "resume_read", "answer_load", "discovery", "planning"})


@contextmanager
def span(operation):
    if operation not in OPERATIONS:
        raise ValueError("Unknown telemetry operation")
    enabled = os.getenv("JOB_AGENT_TELEMETRY") == "1"
    start = time.monotonic()
    event_id = uuid.uuid4().hex
    outcome = "ok"
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        if enabled:
            try:
                print(json.dumps({"event": operation, "id": event_id,
                                  "duration_ms": round((time.monotonic()-start)*1000),
                                  "outcome": outcome}), file=sys.stderr)
            except OSError:
                pass
