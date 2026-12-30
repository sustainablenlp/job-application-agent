"""Public application-tool API.

Local orchestration calls these typed Python interfaces. Only inspect_mapping is
registered as an OpenAI Agents API function; the planner has no raw values or
browser/network capabilities. A separately authorized semantic search can send
previewed evidence text to an isolated managed session. Lazy imports keep the API
available without browser or managed API initialization and avoid circular imports.
"""
from copy import deepcopy
from dataclasses import dataclass
from job_application_agent import prompts


@dataclass(frozen=True)
class ToolSpec:
    name: str
    owner: str
    purpose: str


# Single source of truth for the native managed tool and local evidence schemas.
INSPECT_MAPPING = {
    "type": "function", "name": "inspect_mapping",
    "description": prompts.INSPECT_MAPPING_DESCRIPTION,
    "parameters": {"type": "object", "properties": {"field": {"type": "string"}},
                   "required": ["field"], "additionalProperties": False},
}
LOCAL_EVIDENCE_SCHEMAS = (
    {"name": "lookup_common_answer", "description": prompts.LOOKUP_ANSWER_DESCRIPTION,
     "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                    "required": ["question"], "additionalProperties": False}},
    {"name": "search_resume", "description": prompts.SEARCH_RESUME_DESCRIPTION,
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                    "required": ["query"], "additionalProperties": False}},
    {"name": "search_semantic_evidence", "description": prompts.SEMANTIC_EVIDENCE_DESCRIPTION,
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                    "required": ["query"], "additionalProperties": False}},
)


def read_resume(path):
    from job_application_agent.applicant_tools import read_resume as run
    return run(path)


def extract_resume(text):
    from job_application_agent.applicant_tools import resume_candidates
    return resume_candidates(text)


def resume_status(path, cache):
    from job_application_agent.applicant_tools import resume_status as run
    return run(path, cache)


def load_resume_evidence(path, cache, *, ask=input):
    from job_application_agent.applicant_tools import cached_resume_candidates
    return cached_resume_candidates(path, cache, ask=ask)


def load_common_answers(path):
    from job_application_agent.applicant_tools import load_answers
    return load_answers(path)


def evidence_session(candidates, answers, *, client=None, model=None, ask=input, show=print):
    from job_application_agent.evidence_tools import EvidenceTools
    search = None
    if client is not None:
        from job_application_agent.semantic_evidence import SemanticEvidenceSearch
        search = SemanticEvidenceSearch(candidates, answers, client=client, model=model, ask=ask, show=show)
    return EvidenceTools(candidates, answers, semantic_search=search)


def lookup_common_answer(answers, question):
    return evidence_session({}, answers).call("lookup_common_answer", {"question": question})


def search_resume(candidates, query):
    return evidence_session(candidates, {}).call("search_resume", {"query": query})


def search_semantic_evidence(candidates, answers, query, *, client, model, ask=input, show=print):
    if client is None or not isinstance(model, str) or not model.strip():
        raise ValueError("Managed semantic search requires a client and model.")
    return evidence_session(candidates, answers, client=client, model=model, ask=ask, show=show).call(
        "search_semantic_evidence", {"query": query})


def map_fields(schema, candidates, answers):
    from job_application_agent.private_planning import private_mappings
    return private_mappings(schema, candidates, answers)


def needs_human_input(schema, permitted, *, include_optional=True):
    from job_application_agent.human_evidence import needs_human_input as run
    return run(schema, permitted, include_optional=include_optional)


def confirm(prompt, positive, ask=input, show=print):
    from job_application_agent.discovery import _manual_decision
    return _manual_decision(prompt, positive, ask, show)


def ask_questions(schema, permitted, *, ask=input, show=print, confirmed=None, evidence_tools=None,
                  observe=None, include_optional=True, confirmed_fields=None, on_answer=None):
    from job_application_agent.human_evidence import resolve_required
    return resolve_required(schema, permitted, ask=ask, show=show, confirmed=confirmed,
                            evidence_tools=evidence_tools, observe=observe, include_optional=include_optional,
                            confirmed_fields=confirmed_fields, on_answer=on_answer)


def merge_reviewed_answers(pages):
    from job_application_agent.answer_memory import merge_reviewed_answers as run
    return run(pages)


def remember_answers(path, baseline, confirmed, *, ask=input, show=print, automatic=False):
    from job_application_agent.answer_memory import remember_answers as run
    return run(path, baseline, confirmed, ask=ask, show=show, automatic=automatic)


def publish_confirmed_snapshot(path, baseline, previous, pages, *, show=print):
    from job_application_agent.answer_memory import publish_confirmed_snapshot as run
    return run(path, baseline, previous, pages, show=show)


def publish_reviewed_snapshot(path, baseline, previous, pages, *, show=print):
    return publish_confirmed_snapshot(path, baseline, previous, pages, show=show)


def inspect_form(url, *, headed=False, settle_ms=1500, human_login=False, ask=input, show=print):
    from job_application_agent.discovery import inspect_local
    return inspect_local(url, headed=headed, settle_ms=settle_ms, human_login=human_login, ask=ask, show=show)


DEFAULT_BROWSER = "chrome-for-testing"
BROWSER_LABELS = {DEFAULT_BROWSER: "Chrome for Testing", "chrome": "Google Chrome"}


def validate_browser(browser):
    if not isinstance(browser, str) or browser not in BROWSER_LABELS:
        raise ValueError("Select Chrome for Testing or Google Chrome.")
    return browser


def launch_chromium(playwright, *, headless=False, browser=DEFAULT_BROWSER):
    import os
    options = {"headless": headless}
    if validate_browser(browser) == "chrome":
        options["channel"] = "chrome"
    elif executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
        options["executable_path"] = executable
    return playwright.chromium.launch(**options)


def open_application(browser, url):
    validate_application_url(url)
    context = browser.new_context(service_workers="block", accept_downloads=False)
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    return context, page


def isolate_network(context, *, install_routes=True):
    """Deny new browser requests (not an OS firewall); never open networking."""
    context.set_offline(True)
    if install_routes:
        context.route("**/*", lambda route: route.abort())
        context.route_web_socket("**/*", lambda socket: socket.close())


def snapshot_form(context, page, host, url, *, already_isolated=False):
    from job_application_agent.discovery import snapshot_after_handoff
    return snapshot_after_handoff(context, page, host, url, already_isolated=already_isolated)


def bind_managed_tools(schema, permitted):
    """Return native function schema(s) and same-session local handler."""
    from job_application_agent.managed_tools import mapping_handler
    return [deepcopy(INSPECT_MAPPING)], mapping_handler(schema, permitted)


def inspect_mapping(schema, permitted, field):
    _, handler = bind_managed_tools(schema, permitted)
    return handler("inspect_mapping", {"field": field})


def draft_form_plan(client, schema, model, *, permitted, show=print):
    from job_application_agent.discovered_planning import draft_discovered_plan
    return draft_discovered_plan(client, schema, model, permitted=permitted, show=show)


def execute_approved_plan(page, schema, plan, permitted, pdf, *, approved, observe=None):
    """Fill and attach via Playwright, offline and snapshot-validated after approval.

    Includes fill, select, check, supported ARIA selection and PDF file-input
    attachment; verifies local controls, not remote upload or submission.
    """
    from job_application_agent.managed import ManagedError
    from job_application_agent.approved_executor import execute_offline
    if approved is not True:
        raise ManagedError("Explicit human approval is required before execution.")
    isolate_network(page.context)
    return execute_offline(page, schema, plan, permitted, pdf,
                           **({"observe": observe} if observe is not None else {}))


def click_next_offline(context, page, host, schema, *, ask=input, show=print):
    from job_application_agent.browser_actions import click_next_offline as run
    return run(context, page, host, schema, ask=ask, show=show)


def validate_application_url(url):
    from job_application_agent.managed import validate_url
    return validate_url(url)


def validate_post_paths(paths):
    from job_application_agent.online_handoff import validate_paths
    return validate_paths(paths)


def read_only_request_allowed(method, url, host):
    from job_application_agent.discovery import allowed_request
    return allowed_request(method, url, host)


def manual_request_allowed(method, url, host, paths):
    from job_application_agent.online_handoff import permitted_request
    return permitted_request(method, url, host, paths)


def route_read_only(route, host, diagnostics):
    from job_application_agent.discovery import route_read_only as run
    return run(route, host, diagnostics)


def route_manual(route, host, paths, diagnostics=None, receipt_verifier=None):
    from job_application_agent.online_handoff import route_manual as run
    return run(route, host, paths, diagnostics, receipt_verifier)


def manual_transition(context, page, host, paths, *, ask=input, show=print, upload_expectation=None,
                      observed_posts=None):
    from job_application_agent.online_handoff import manual_transition as run
    return run(context, page, host, paths, ask=ask, show=show, upload_expectation=upload_expectation,
               observed_posts=observed_posts)


def manual_online(context, page, host, paths, *, ask=input, show=print, upload_expectation=None, cancelled=None):
    from job_application_agent.online_handoff import manual_online as run
    return run(context, page, host, paths, ask=ask, show=show, upload_expectation=upload_expectation, cancelled=cancelled)


def network_diagnostics():
    from job_application_agent.network_diagnostics import NetworkDiagnostics
    return NetworkDiagnostics()


def load_upload_receipt_contract(path, allowed_paths):
    from job_application_agent.upload_receipt import load_receipt_contract
    return load_receipt_contract(path, allowed_paths)


def upload_expectation(contract, pdf_sha256):
    from job_application_agent.upload_receipt import UploadExpectation
    return UploadExpectation(contract, pdf_sha256)


def upload_receipt_verifier(expectation):
    from job_application_agent.upload_receipt import UploadReceiptVerifier
    return UploadReceiptVerifier(expectation)


def prepare_application(client, url, model, resume, answers, cache, *, online_paths=(),
                        semantic_search=False, max_pages=1, upload_receipt=None, capture_feedback=False,
                        auto_next=False, ask=input, show=print, cancelled=None, trace_started=None, profile_updated=None,
                        browser=DEFAULT_BROWSER):
    from job_application_agent.approved_executor import prepare_offline
    from job_application_agent.telemetry import required_trace
    from job_application_agent.telemetry_schema import MODELS, BROWSERS, enum_value
    with required_trace("application", model=enum_value(model, MODELS), browser=enum_value(browser, BROWSERS),
                        max_pages=max_pages, semantic_search_offered=semantic_search, auto_next=auto_next,
                        authorized_post_path_count=len(online_paths),
                        receipt_verification_configured=upload_receipt is not None, feedback_capture=capture_feedback) as trace:
        trace.record(preparation_completed=False, submission_verified=False, reviewed_page_count=0)
        if trace_started is not None:
            trace_started(str(trace.trace_id))
        show(f"LangSmith trace ID: {trace.trace_id}")
        try:
            result = prepare_offline(client, url, model, resume, answers, cache, online_paths=online_paths,
                                     semantic_search=semantic_search, max_pages=max_pages, upload_receipt=upload_receipt,
                                     capture_feedback=capture_feedback, auto_next=auto_next, ask=ask, show=show,
                                     cancelled=cancelled, profile_updated=profile_updated, browser=browser)
        except BaseException:
            if cancelled is not None and cancelled():
                trace.finish("cancelled")
            raise
        trace.record(preparation_completed=bool(result))
        if not result:
            trace.finish("cancelled")
        return result


TOOL_CATALOG = tuple(ToolSpec(*row) for row in (
    ("read_resume", "local", "Read PDF text."),
    ("extract_resume", "local", "Extract contact and verbatim section candidates."),
    ("resume_status", "local", "Check the PDF against the previous extraction."),
    ("load_resume_evidence", "local+human", "Confirm cache reuse or re-extract."),
    ("load_common_answers", "local", "Load the prefilled JSON question bank."),
    ("evidence_session", "local", "Build a private evidence session with optional consent-gated managed retrieval."),
    ("lookup_common_answer", "local", "Resolve exact/curated question with provenance."),
    ("search_resume", "local", "Find verbatim keyword evidence."),
    ("search_semantic_evidence", "managed+human+local", "Authorized LLM retrieval of local source references for human review."),
    ("map_fields", "local", "Build action/reference permissions from local evidence."),
    ("needs_human_input", "local", "Detect unresolved required or eligible optional questions."),
    ("confirm", "human", "Require a fixed approval or cancellation token."),
    ("ask_questions", "human+local", "Collect input for unresolved controls, never infer."),
    ("merge_reviewed_answers", "local", "Exclude contradictory/nonportable confirmations."),
    ("remember_answers", "human+local", "Persist reviewed reusable answers with conflict checks."),
    ("publish_confirmed_snapshot", "local", "Reconcile and atomically publish the latest explicitly confirmed answer bank."),
    ("publish_reviewed_snapshot", "local", "Compatibility alias for publish_confirmed_snapshot."),
    ("inspect_form", "local", "Read-only authorized form inspection."),
    ("launch_chromium", "local", "Launch Chrome for Testing or installed Google Chrome via Playwright."),
    ("open_application", "human+local", "Open fresh context for human sign-in."),
    ("isolate_network", "local", "Set offline mode and deny HTTP/WebSocket routing."),
    ("snapshot_form", "local", "Isolate network and discover current visible fields."),
    ("bind_managed_tools", "local", "Register only the native opaque mapping function."),
    ("inspect_mapping", "managed", "Return permitted action/reference, never raw values."),
    ("draft_form_plan", "managed+local", "Fresh Agents API plan and local validation."),
    ("execute_approved_plan", "human+local", "Verified offline Playwright fill/select/check/ARIA/PDF attachment; no server upload."),
    ("click_next_offline", "human+local", "One reviewed native Next button click while offline."),
    ("validate_application_url", "local", "Validate the authorized HTTPS host."),
    ("validate_post_paths", "local", "Validate exact manual POST endpoint allowlist."),
    ("read_only_request_allowed", "local", "Same-host GET/HEAD decision."),
    ("manual_request_allowed", "local", "Restricted manual online routing decision."),
    ("route_read_only", "local", "Read-only network route, no redirects/retries."),
    ("route_manual", "human+local", "Forward only authorized manual-phase requests."),
    ("manual_transition", "human+local", "Human navigation and re-isolation."),
    ("manual_online", "human+local", "Explicit TRANSMIT handoff, no automated actions."),
    ("network_diagnostics", "local", "Aggregate request outcomes without request data."),
    ("load_upload_receipt_contract", "local", "Validate exact upload receipt contract."),
    ("upload_expectation", "local", "Bind receipt contract to approved PDF digest."),
    ("upload_receipt_verifier", "local", "Compare server-reported attachment metadata."),
    ("prepare_application", "human+local", "Bounded orchestration entry point."),
))
__all__ = [spec.name for spec in TOOL_CATALOG] + ["TOOL_CATALOG", "INSPECT_MAPPING", "LOCAL_EVIDENCE_SCHEMAS", "ToolSpec"]
