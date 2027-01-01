"""Minimal client for the OpenAI-hosted Agents API browser experiment.

No SDK or application server is necessary to run the spike. The HTTP boundary
is deliberately small so a future harness can replace it.
"""

import base64
import ipaddress
import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from job_application_agent.telemetry import span, record_current, record_ancestor
from job_application_agent.telemetry_schema import (
    MODELS, ACTIONS, API_PARAMETERS as _SAFE_API_PARAMS, API_ERROR_CODES as _SAFE_API_ERROR_CODES, enum_value,
)
from job_application_agent import prompts

API_URL = "https://api.openai.com/v1/agents/sessions"
MODELS_URL = "https://api.openai.com/v1/models"
DEFAULT_MODEL = "gpt-6-luna"
# Documented Agents API GPT-6 models; fallback only if the account catalog is unavailable.
AGENT_MODEL_FALLBACK = (DEFAULT_MODEL, "gpt-6-sol", "gpt-6-astra", "gpt-6.1-terra",
                        "gpt-6.1-sol", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra")
RESUME_PATH = "/workspace/fixture-resume.txt"
SYNTHETIC_PROFILE = {
    "first_name": "Alex",
    "last_name": "Example",
    "email": "alex@example.invalid",
    "linkedin_url": "https://example.invalid/alex",
    "website_urls": ["https://example.invalid", "https://portfolio.example.invalid"],
    "experience": "This is a synthetic test answer.",
}
SYNTHETIC_RESUME = b"Alex Example\nSynthetic resume for browser testing only.\n"


class ManagedError(RuntimeError):
    """An API or workflow error safe to display without the response body."""


class NoRedirect(HTTPRedirectHandler):
    """Do not forward authorization headers to redirected API destinations."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(url: str) -> str:
    """Accept only public-looking HTTPS application URLs, without credentials."""
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ValueError("Use an HTTPS URL without spaces or control characters.")
    parts = urlsplit(url)
    host = parts.hostname
    if (
        parts.scheme != "https" or not host or "." not in host
        or parts.username is not None or parts.password is not None
        or parts.port not in (None, 443)
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or host.endswith((".local", ".localhost", ".internal"))
        or host.endswith(".")
    ):
        raise ValueError("Use a public HTTPS URL without credentials or a custom port.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    raise ValueError("Use a website hostname, not an IP address.")


def create_payload(url: str, model: str, *, fixture: bool = False) -> dict:
    host = validate_url(url)
    instructions = prompts.browser_instructions(fixture=fixture)
    environment = {
        "type": "openai_hosted",
        "desktop": {"enabled": True},
        "network": {"access": "restricted", "allowed_domains": [host]},
    }
    if fixture:
        environment["files"] = [{
            "type": "inline",
            "path": RESUME_PATH,
            "data": base64.b64encode(SYNTHETIC_RESUME).decode("ascii"),
        }]
    return {
        "agent": {
            "model": model,
            "instructions": instructions,
            "tools": [{"type": "computer_use", "include_screenshots": True}],
        },
        "environment": environment,
        "expires_after": {"anchor": "last_active_at", "minutes": 30},
    }


def task_message(url: str, *, fixture: bool = False, plan: "DraftPlan | None" = None) -> str:
    if fixture:
        if plan is None or plan.url != url:
            raise ManagedError("An approved plan matching this fixture is required.")
        return prompts.fixture_task_message(url, plan.as_json())
    return prompts.inspection_task_message(url)


def sse_events(lines: Iterable[bytes]) -> Iterator[dict]:
    """Decode SSE data frames, including frames with several data lines."""
    data: list[str] = []
    for raw in lines:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            joined = "\n".join(data)
            data.clear()
            if joined == "[DONE]":
                return
            event = json.loads(joined)
            if not isinstance(event, dict):
                raise ManagedError("Invalid event payload.")
            yield event


def _http_failure(exc, operation, *, trace_error=False):
    """Expose only fixed operation names, allowlisted fields/codes and request IDs."""
    parts = [f"Agents API returned HTTP {exc.code} ({operation})."]
    request_id = exc.headers.get("x-request-id", "") if exc.headers else ""
    if isinstance(request_id, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,128}", request_id):
        parts.append(f"Request ID: {request_id}.")
    try:
        body = json.loads(exc.read(16384))
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            param, code = error.get("param"), error.get("code")
            if isinstance(param, str) and param in _SAFE_API_PARAMS:
                if trace_error:
                    _record_api_failure(api_error_parameter=param)
                parts.append(f"Parameter: {param}.")
            if isinstance(code, str) and code in _SAFE_API_ERROR_CODES:
                if trace_error:
                    _record_api_failure(api_error_code=code)
                parts.append(f"Code: {code}.")
    except (ValueError, OSError, TypeError, AttributeError):
        pass
    finally:
        try:
            exc.close()
        except OSError:
            pass
    return " ".join(parts)


def _record_api_failure(**fields):
    record_ancestor("managed_turn", **fields)
    record_current("managed_function", **fields)


def _request_operation(method, path):
    if method == "POST" and not path:
        return "create session"
    if path.endswith("/events?stream=true"):
        return "open event stream"
    if method == "POST" and path.endswith("/events"):
        return "send event"
    if path.endswith("/turns"):
        return "retrieve turns"
    if method == "DELETE":
        return "delete session"
    return "retrieve session"


class AgentsClient:
    """Unretried requests to the documented beta REST endpoints."""

    def __init__(self, api_key: str):
        if not api_key.strip():
            raise ManagedError("Export OPENAI_API_KEY before running the managed agent.")
        self._key = api_key
        self._opener = build_opener(NoRedirect())

    def list_models(self):
        """Read the account catalog, including all pages, without creating a session."""
        ids, cursors = set(), set()
        after = None
        try:
            for _ in range(100):
                params = {"limit": 1000, "order": "desc"}
                if after is not None:
                    params["after"] = after
                request = Request(MODELS_URL + "?" + urlencode(params), method="GET",
                                  headers={"Authorization": f"Bearer {self._key}", "Accept": "application/json"})
                with self._opener.open(request, timeout=10) as response:
                    body = response.read(4_000_001)
                if len(body) > 4_000_000:
                    raise ValueError
                payload = json.loads(body)
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise ValueError
                for row in payload["data"]:
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not re.fullmatch(
                            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", row["id"]):
                        raise ValueError
                    ids.add(row["id"])
                has_more = payload.get("has_more", False)
                if type(has_more) is not bool:
                    raise ValueError
                if not has_more:
                    return sorted(ids)
                after = payload.get("last_id")
                if not isinstance(after, str) or not after or len(after) > 128 or after in cursors:
                    raise ValueError
                cursors.add(after)
            raise ValueError
        except HTTPError as exc:
            exc.close()
            raise ManagedError("OpenAI model catalog could not be loaded.") from None
        except (URLError, OSError, ValueError, TypeError):
            raise ManagedError("OpenAI model catalog could not be loaded.") from None

    def _open(self, method: str, path: str = "", body: dict | None = None, *, stream=False):
        request = Request(
            API_URL + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={
                "Authorization": f"Bearer {self._key}",
                "OpenAI-Beta": "agents=v1",
                "Content-Type": "application/json",
                "Accept": "text/event-stream" if stream else "application/json",
            },
        )
        try:
            return self._opener.open(request, timeout=120)
        except HTTPError as exc:
            operation = _request_operation(method, path)
            # Cleanup failures have their own outcome fields and must not replace
            # the earlier turn failure diagnostics.
            trace_error = operation != "delete session" and not (body and body.get("events") == [{"type": "agent.session.input.cancel"}])
            if trace_error:
                _record_api_failure(failure_reason="api_http_error", http_status=exc.code, api_operation=operation)
            raise ManagedError(_http_failure(exc, operation, trace_error=trace_error)) from None
        except (URLError, OSError):
            operation = _request_operation(method, path)
            if operation != "delete session" and not (body and body.get("events") == [{"type": "agent.session.input.cancel"}]):
                _record_api_failure(failure_reason="api_transport_error", api_operation=operation)
            raise ManagedError("Agents API connection failed or timed out (" + _request_operation(method, path) + ").") from None

    def _json(self, method: str, path: str = "", body: dict | None = None) -> dict:
        with self._open(method, path, body) as response:
            content = response.read()
            return json.loads(content) if content else {}

    @staticmethod
    def _path(session_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
            raise ManagedError("Invalid session ID.")
        return "/" + session_id

    def create(self, payload: dict) -> str:
        return self._json("POST", body=payload)["id"]

    def create_stream(self, payload: dict, message: str):
        """Create a no-environment session with initial input and receive its first turn atomically."""
        return self._open("POST", body={
            **payload,
            "input": [{"role": "user", "content": [{"type": "input_text", "text": message}]}],
            "stream": True,
        }, stream=True)

    def retrieve(self, session_id: str) -> dict:
        return self._json("GET", self._path(session_id))

    def turns(self, session_id: str) -> dict:
        """Read the session's turn records, including API-reported errors."""
        return self._json("GET", self._path(session_id) + "/turns")

    def send(self, session_id: str, event: dict) -> None:
        with self._open("POST", self._path(session_id) + "/events", {"events": [event]}):
            pass

    def stream(self, session_id: str):
        return self._open("GET", self._path(session_id) + "/events?stream=true", stream=True)

    def delete(self, session_id: str) -> None:
        if self._json("DELETE", self._path(session_id)).get("deleted") is not True:
            raise ManagedError("Session deletion was not confirmed.")


def browser_approval(action: dict, host: str, ask: Callable[[str], str]) -> dict:
    """Only explicit human approval for the requested HTTPS origin is supported."""
    request = action["request"]
    kind = request["type"]
    if kind == "browser_origin_access":
        origin = request.get("origin", "")
        try:
            approved_host = validate_url(origin)
        except ValueError:
            approved_host = None
        decision = "deny"
        if approved_host == host:
            # repr prevents untrusted control characters from reaching the terminal.
            if ask(prompts.BROWSER_ACCESS_PROMPT.format(origin=origin)).strip().lower() == "y":
                decision = "approve"
        response = {"type": kind, "decision": decision}
    elif kind == "browser_authentication":
        response = {"type": kind, "action": "cancel"}
    else:
        raise ManagedError("Unsupported browser approval; stopping.")
    return {
        "type": "agent.session.input.computer_use_approval_request_result",
        "request_id": action["request_id"],
        "response": response,
    }


def _screenshot(item: dict) -> bytes | None:
    output = item.get("output") or {}
    prefix = "data:image/jpeg;base64,"
    if item.get("type") == "computer_use_call" and output.get("type") == "computer_screenshot":
        image = output.get("image_url", "")
        if image.startswith(prefix):
            return base64.b64decode(image[len(prefix):], validate=True)
    return None


@dataclass(frozen=True)
class DraftAction:
    field: str
    action: str
    value: str | tuple[str, ...] | None

    def as_dict(self) -> dict:
        return {"field": self.field, "action": self.action, "value": self.value}


@dataclass(frozen=True)
class DraftPlan:
    """Immutable, local validation result; never grants approval by itself."""

    url: str
    actions: tuple[DraftAction, ...]
    revised: bool = False

    def as_json(self) -> str:
        return json.dumps({
            "url": self.url,
            "actions": [action.as_dict() for action in self.actions],
            "submission": "manual_review_only",
        }, indent=2)


@dataclass(frozen=True)
class ApprovedPlan:
    """A plan reviewed affirmatively by the operator in this invocation."""

    draft: DraftPlan


@dataclass(frozen=True)
class ReviewFeedback:
    """Operator feedback tied to a particular review gate."""

    stage: str
    message: str


def review_decision(
    prompt: str, positive: str, ask: Callable[[str], str], show: Callable[[str], Any],
) -> str:
    """A rejection requests feedback; only explicit cancellation stops the loop."""
    while True:
        decision = ask(prompt).strip().upper()
        if decision == positive:
            return "approve"
        if decision in {"REVISE", "REJECT", "NO"}:
            return "revise"
        if decision == "CANCEL":
            return "cancel"
        show(f"Enter {positive}, REVISE, or CANCEL.")


def request_feedback(
    stage: str, ask: Callable[[str], str], show: Callable[[str], Any],
) -> ReviewFeedback | None:
    while True:
        feedback = ask(
            prompts.FIXTURE_FEEDBACK_PROMPT
        ).strip()
        if feedback.upper() == "CANCEL":
            return None
        if feedback:
            return ReviewFeedback(stage, feedback)
        show("Please provide specific feedback or type CANCEL.")


def approve_plan(
    plan: DraftPlan, ask: Callable[[str], str], show: Callable[[str], Any],
) -> tuple[ApprovedPlan | None, ReviewFeedback | None]:
    show("Sandbox draft (no browser actions performed in this draft):")
    show(plan.as_json())
    decision = review_decision(
        prompts.PLAN_REVIEW_PROMPT, "APPROVE", ask, show,
    )
    if decision == "approve":
        return ApprovedPlan(plan), None
    if decision == "revise":
        return None, request_feedback("draft", ask, show)
    return None, None


def expected_actions() -> dict[str, DraftAction]:
    """The fixture's complete allowed action and value contract.

    Production form discovery is separate; unknown fields must not silently
    become executable instructions.
    """
    fields = {
        "first_name": "fill",
        "last_name": "fill",
        "email": "fill",
        "linkedin_url": "fill",
        "website_urls": "fill_list",
        "experience": "fill",
    }
    result = {
        field: DraftAction(
            field, action,
            tuple(SYNTHETIC_PROFILE[field]) if action == "fill_list"
            else SYNTHETIC_PROFILE[field],
        )
        for field, action in fields.items()
    }
    result["resume"] = DraftAction("resume", "upload", RESUME_PATH)
    result["sponsorship"] = DraftAction("sponsorship", "skip", None)
    return result


def _allowed_revision(candidate: DraftAction, expected: DraftAction) -> bool:
    """Allow meaningful fixture-only corrections without granting new capabilities."""
    if candidate == expected:
        return True
    # Optional fields may be omitted, never mandatory identity fields.
    if candidate.field in {"linkedin_url", "website_urls", "experience", "resume"}:
        if candidate.action == "skip" and candidate.value is None:
            return True
    if candidate.field == "website_urls" and candidate.action == "fill_list":
        return (
            isinstance(candidate.value, tuple)
            and bool(candidate.value)
            and len(set(candidate.value)) == len(candidate.value)
            and set(candidate.value).issubset(SYNTHETIC_PROFILE["website_urls"])
        )
    if candidate.field == "experience" and candidate.action == "fill":
        # This is a synthetic free-text answer, never an identity or legal field.
        return (
            isinstance(candidate.value, str)
            and 0 < len(candidate.value.strip()) <= 2000
            and len(candidate.value) <= 2000
            and all(ch.isprintable() or ch in "\n\t" for ch in candidate.value)
        )
    return False


def parse_plan(text: str, url: str, *, revised: bool = False) -> DraftPlan:
    """Reject malformed, incomplete, extra, duplicate or modified actions."""
    validate_url(url)
    try:
        data = json.loads(text)
        if type(data) is not dict or set(data) != {"actions"}:
            raise ValueError
        if type(data["actions"]) is not list:
            raise ValueError
        expected = expected_actions()
        actions = []
        seen = set()
        for item in data["actions"]:
            if type(item) is not dict or set(item) != {"field", "action", "value"}:
                raise ValueError
            field, action, value = item["field"], item["action"], item["value"]
            if type(field) is not str or field in seen or field not in expected:
                raise ValueError
            if type(value) is list:
                if any(type(entry) is not str for entry in value):
                    raise ValueError
                value = tuple(value)
            candidate = DraftAction(field, action, value)
            if candidate != expected[field] and not (
                revised and _allowed_revision(candidate, expected[field])
            ):
                raise ValueError
            seen.add(field)
            actions.append(candidate)
        if seen != set(expected):
            raise ValueError
        return DraftPlan(url, tuple(actions), revised=revised)
    except (ValueError, TypeError, KeyError):
        raise ManagedError("Sandbox draft did not match the allowed fixture actions.") from None


def create_draft_payload(model: str, *, revised: bool = False) -> dict:
    """A separate, network-disabled managed sandbox; no computer-use tools."""
    return {
        "agent": {
            "model": model,
            "instructions": prompts.fixture_draft_instructions(revised=revised),
            "tools": [],
        },
        "environment": {
            "type": "openai_hosted",
            "network": {"access": "disabled"},
            "desktop": {"enabled": False},
        },
        "expires_after": {"anchor": "last_active_at", "minutes": 30},
    }


def draft_plan(
    client: AgentsClient, url: str, model: str, *,
    previous_plan: DraftPlan | None = None,
    feedback: tuple[ReviewFeedback, ...] = (),
    browser_report: str | None = None,
    show: Callable[[str], Any] = print,
) -> DraftPlan:
    validate_url(url)
    if previous_plan is not None and previous_plan.url != url:
        raise ManagedError("Revision target does not match the prior draft.")
    revised = bool(feedback)
    # The destination is attached locally, so the planner has no need to know it.
    fields = {field: action.action for field, action in expected_actions().items()}
    message = prompts.fixture_draft_message(fields, SYNTHETIC_PROFILE, RESUME_PATH)
    if revised:
        revision_context = {
            "previous_actions": [
                action.as_dict() for action in previous_plan.actions
            ] if previous_plan else [],
            "operator_feedback": [
                {"stage": item.stage, "message": item.message} for item in feedback
            ],
            "prior_browser_report_untrusted": browser_report,
        }
        message += prompts.fixture_revision_message(revision_context)
    output = _run_turn(
        client, create_draft_payload(model, revised=revised), message, host=None,
        show=show, show_output=False,
    )
    return parse_plan(output, url, revised=revised)


def write_screenshot(path: Path, image: bytes) -> None:
    """Create missing output directories and save a private, non-overwritten image."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(image)


def _attempt_screenshot(path: Path | None, attempt: int) -> Path | None:
    if path is None or attempt == 1:
        return path
    return path.with_name(f"{path.stem}-attempt-{attempt}{path.suffix}")


def run_demo(
    client: AgentsClient, url: str, model: str, *,
    ask: Callable[[str], str] = input, show: Callable[[str], Any] = print,
    screenshot_path: Path | None = None,
    local: bool = False, headless: bool = False,
) -> bool:
    """Iterate sandbox revisions and browser results until approved or cancelled.

    A rejected browser result goes back to planning, not directly to the
    browser. Every revised plan needs review #1 again before execution.
    """
    prior_plan: DraftPlan | None = None
    report: str | None = None
    feedback: list[ReviewFeedback] = []
    attempt = 0
    while True:
        plan = draft_plan(
            client, url, model, previous_plan=prior_plan,
            feedback=tuple(feedback), browser_report=report, show=show,
        )
        prior_plan = plan
        approved, correction = approve_plan(plan, ask, show)
        if approved is None:
            if correction is None:
                show("Draft review cancelled. No new browser session was started.")
                return False
            feedback.append(correction)
            show("Returning feedback to the isolated planning sandbox.")
            continue

        attempt += 1
        path = _attempt_screenshot(screenshot_path, attempt)
        if local:
            from job_application_agent.local_browser import local_execution
            execution = local_execution(
                url, approved, screenshot_path=path, headless=headless, show=show,
            )
        else:
            execution = nullcontext(run_browser(
                client, url, model, fixture=True, approved_plan=approved, ask=ask,
                show=show, screenshot_path=path,
            ))
        # The local browser stays open during the second review; close it
        # before replanning, cancellation, or returning to the caller.
        with execution as report:
            if not report.strip():
                raise ManagedError("No browser result to review; no submission was attempted.")
            show(
                "Execution finished. Review the actual result and any unanswered questions. "
                "This fixture cannot submit anything; this is only a rehearsal of the final gate."
            )
            decision = review_decision(
                prompts.RESULT_REVIEW_PROMPT, "REVIEWED", ask, show,
            )
            if decision == "approve":
                show("Final review acknowledged. No submission was attempted.")
                return True
            if decision == "revise":
                correction = request_feedback("result", ask, show)
                if correction is not None:
                    feedback.append(correction)
                    show(
                        "Returning feedback and the prior browser report to the sandbox. "
                        "The corrected plan must pass review #1 again; a new fixture "
                        "browser session will only start after approval."
                    )
                    continue
            show("Final review cancelled. No submission was attempted.")
            return False


def validate_approved_plan(url: str, approved_plan: ApprovedPlan | None) -> DraftPlan:
    """Revalidate the immutable approved plan at the execution boundary."""
    if not isinstance(approved_plan, ApprovedPlan) or approved_plan.draft.url != url:
        raise ManagedError("An approved fixture plan is required before browser execution.")
    return parse_plan(json.dumps({
        "actions": [action.as_dict() for action in approved_plan.draft.actions],
    }), url, revised=approved_plan.draft.revised)


def run_browser(
    client: AgentsClient, url: str, model: str, *,
    fixture: bool, approved_plan: ApprovedPlan | None = None,
    ask: Callable[[str], str] = input, show: Callable[[str], Any] = print,
    screenshot_path: Path | None = None,
) -> str:
    """Run one managed turn; fixture execution requires an approved draft."""
    host = validate_url(url)
    if fixture:
        validate_approved_plan(url, approved_plan)
    return _run_turn(
        client, create_payload(url, model, fixture=fixture),
        task_message(url, fixture=fixture, plan=approved_plan.draft if approved_plan else None),
        host=host, ask=ask, show=show, screenshot_path=screenshot_path,
    )


def _failure_message(event: dict, fallback: str) -> str:
    """Recognize billing failures without echoing arbitrary API response bodies."""
    candidates = (event, event.get("error"), event.get("turn"))
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        error = candidate.get("error")
        for detail in (candidate, error):
            if not isinstance(detail, dict):
                continue
            code = detail.get("code")
            message = detail.get("message")
            if (
                code in ("insufficient_quota", "billing_hard_limit_reached", "usage_limit_reached")
                or isinstance(message, str) and "usage or billing limit" in message.lower()
            ):
                return (
                    "OpenAI organization usage or billing limit reached. Check your "
                    "Platform billing/usage settings before retrying."
                )
    return fallback


def _run_turn(
    client: AgentsClient, payload: dict, message: str, *, host: str | None,
    ask: Callable[[str], str] = input, show: Callable[[str], Any] = print,
    screenshot_path: Path | None = None, show_output: bool = True,
    function_handler=None,
) -> str:
    """Stream a managed turn with a redacted structural trace, never raw payloads."""
    environment = enum_value(payload.get("environment", {}).get("type"), {"none", "openai_hosted"})
    model = enum_value(payload.get("agent", {}).get("model"), MODELS)
    with span("managed_turn", model=model, environment=environment,
              native_tools_enabled=function_handler is not None, initial_input_stream=environment == "none") as trace:
        trace.record(session_acknowledged=False, terminal_state="not_started", function_call_count=0,
                     browser_approval_count=0, output_received=False, cleanup_status="not_required")
        return _run_turn_impl(client, payload, message, host=host, ask=ask, show=show,
                              screenshot_path=screenshot_path, show_output=show_output,
                              function_handler=function_handler, trace=trace)


def _run_turn_impl(client, payload, message, *, host, ask, show, screenshot_path, show_output,
                   function_handler, trace):
    # The beta API requires initial input with environment=none. Opening a
    # second GET stream after submitting it can miss a fast turn's events.
    initial_stream = payload.get("environment", {}).get("type") == "none"
    session_id = None
    handled: set[str] = set()
    function_calls = set()
    screenshot = None
    terminal = False
    completed = False
    output = ""
    try:
        if initial_stream:
            response = client.create_stream(payload, message)
        else:
            session_id = client.create(payload)
            trace.record(session_acknowledged=True, terminal_state="streaming")
            show(f"Session ID: {session_id}")
            response = client.stream(session_id)
        with response as stream:
            if not initial_stream:
                client.send(session_id, {
                    "type": "agent.session.input.message",
                    "input": [{"role": "user", "content": [
                        {"type": "input_text", "text": message}
                    ]}],
                })
            for event in sse_events(stream):
                kind = event["type"]
                if kind == "agent.session.created":
                    if initial_stream:
                        session = event.get("session")
                        candidate = session.get("id") if isinstance(session, dict) else None
                        if not isinstance(candidate, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", candidate):
                            raise ManagedError("Managed creation stream returned an invalid session ID.")
                        if session_id is not None and candidate != session_id:
                            raise ManagedError("Managed creation stream changed session ID; stopped.")
                        if session_id is None:
                            session_id = candidate
                            trace.record(session_acknowledged=True, terminal_state="streaming")
                            show(f"Session ID: {session_id}")
                    continue
                if initial_stream and session_id is None:
                    if kind in {"error", "agent.session.failed", "agent.session.environment.failed"}:
                        raise ManagedError(_failure_message(event, "Managed session creation failed."))
                    raise ManagedError("Managed creation stream did not identify its session before turn events.")
                if kind == "agent.session.requires_action":
                    if function_handler is not None:
                        for action in client.retrieve(session_id).get("required_actions", []):
                            if action.get("type") != "function_call":
                                raise ManagedError("Unexpected managed action.")
                            identity = (action["turn_id"], action["call_id"])
                            if identity in function_calls:
                                continue
                            if len(function_calls) >= 16:
                                raise ManagedError("Managed function call budget exhausted.")
                            with span("managed_function", function=enum_value(action["name"], {"inspect_mapping"}),
                                      call_number=len(function_calls) + 1) as function_trace:
                                result = function_handler(action["name"], action["arguments"])
                                if action["name"] == "inspect_mapping" and isinstance(result, dict):
                                    allowed = result.get("allowed")
                                    function_trace.record(mapping_available=isinstance(allowed, dict))
                                    if type(result.get("required")) is bool:
                                        function_trace.record(required_control=result["required"])
                                    if isinstance(allowed, dict):
                                        function_trace.record(permitted_action=enum_value(allowed.get("action"), ACTIONS))
                                client.send(session_id, {
                                    "type": "agent.session.input.tool_result",
                                    "turn_id": identity[0], "call_id": identity[1],
                                    "success": True, "output": json.dumps(result),
                                })
                                function_trace.record(response_sent=True)
                            function_calls.add(identity)
                            trace.record(function_call_count=len(function_calls))
                        continue
                    if host is None:
                        raise ManagedError("Unexpected tool or approval request in sandbox draft.")
                    for action in client.retrieve(session_id).get("required_actions", []):
                        if action.get("type") != "computer_use_approval_request":
                            raise ManagedError("Unsupported required action; stopping.")
                        request_id = action["request_id"]
                        if request_id not in handled:
                            client.send(session_id, browser_approval(action, host, ask))
                            handled.add(request_id)
                            trace.record(browser_approval_count=len(handled))
                elif kind == "agent.session.turn.item.done":
                    item = event["item"]
                    if item.get("type") == "computer_use_call":
                        if host is None:
                            raise ManagedError("Unexpected browser action in sandbox draft.")
                        show(f"Browser operation: {item.get('status', 'unknown')!r}")
                        latest = _screenshot(item)
                        if latest is not None:
                            screenshot = latest
                elif kind == "agent.session.turn.output_text.done":
                    output = event["text"]
                    trace.record(output_received=bool(output))
                    if show_output:
                        # Strip untrusted terminal escapes from browser reports.
                        show("".join(ch for ch in output if ch in "\n\t" or ch.isprintable()))
                elif kind in {
                    "agent.session.turn.completed", "agent.session.turn.failed",
                    "agent.session.turn.cancelled",
                } and event["turn"].get("subagent_id") is None:
                    terminal = True
                    completed = kind == "agent.session.turn.completed"
                    trace.record(terminal_state=kind.rsplit(".", 1)[-1])
                    if not completed:
                        raise ManagedError(_failure_message(event, f"Agent turn ended: {kind}."))
                    break
                elif kind in {"error", "agent.session.failed", "agent.session.environment.failed"}:
                    raise ManagedError(_failure_message(event, f"Agent lifecycle failure: {kind}."))
            if not completed:
                trace.record(terminal_state="incomplete")
                raise ManagedError("Event stream ended before the root turn completed.")
        if screenshot_path is not None and screenshot is not None:
            write_screenshot(screenshot_path, screenshot)
            show(f"Review screenshot: {screenshot_path}")
        elif screenshot_path is not None:
            show("No browser screenshot was returned.")
        if host is not None:
            show("Turn completed. Review the report; this is not proof of successful form filling.")
        return output
    finally:
        if session_id is None:
            # No session identity was acknowledged; never guess, retry, cancel
            # or delete an unknown session. Any created session expires normally.
            pass
        elif completed:
            try:
                client.delete(session_id)
                trace.record(cleanup_status="deleted")
            except ManagedError:
                trace.record(cleanup_status="delete_failed")
                print(f"Cleanup failed. Run make cleanup SESSION_ID={session_id}", file=sys.stderr)
        else:
            trace.record(cleanup_status="manual_reconciliation")
            if not terminal:
                trace.record(terminal_state="incomplete")
                try:
                    client.send(session_id, {"type": "agent.session.input.cancel"})
                    trace.record(cleanup_status="cancel_requested")
                except ManagedError:
                    trace.record(cleanup_status="cancel_failed")
            print(
                ("Turn not confirmed terminal. " if not terminal else "Turn unsuccessful. ")
                + f"Inspect with make session-status SESSION_ID={session_id} and "
                f"make session-turns SESSION_ID={session_id}. "
                "After confirming the turn is finished, run make cleanup "
                f"SESSION_ID={session_id}; do not automatically retry the task.",
                file=sys.stderr,
            )
