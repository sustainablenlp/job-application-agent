"""Public application-tool API.

Local orchestration calls these Pydantic-validated Python interfaces. Only inspect_mapping is
registered as an OpenAI Agents API function; the planner has no raw values or
browser/network capabilities. A separately authorized semantic search can send
previewed evidence text to an isolated managed session. Live clients, browser handles, callbacks and approved snapshots remain injected local context.
Importing the API does not initialize a browser or managed session.
"""
from copy import deepcopy
from pathlib import Path
from typing import Any, Literal
from job_application_agent import prompts
from job_application_agent.tool_contracts import (
    ToolSpec, TOOL_REGISTRY, application_tool, Answers, Candidates,
    InspectMappingInput, InspectMappingOutput, LookupAnswerInput, LookupAnswerOutput, NextNavigationResult,
    SearchResumeInput, SearchResumeOutput, SearchSemanticInput, SearchSemanticOutput,
)
from job_application_agent.discovery import FormSchema
from job_application_agent.discovered_planning import Mapping, DiscoveryPlan
from job_application_agent.upload_receipt import ReceiptContract, UploadExpectation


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


def map_fields(schema, candidates, answers, *, semantic_first=False):
    from job_application_agent.private_planning import private_mappings
    return private_mappings(schema, candidates, answers, semantic_first=semantic_first)


def needs_human_input(schema, permitted, *, include_optional=True, record_context=None):
    from job_application_agent.human_evidence import needs_human_input as run
    return run(schema, permitted, include_optional=include_optional, record_context=record_context)


def confirm(prompt, positive, ask=input, show=print):
    from job_application_agent.discovery import _manual_decision
    return _manual_decision(prompt, positive, ask, show)


def ask_questions(schema, permitted, *, ask=input, show=print, confirmed=None, evidence_tools=None,
                  observe=None, include_optional=True, confirmed_fields=None, on_answer=None, record_context=None):
    from job_application_agent.human_evidence import resolve_required
    return resolve_required(schema, permitted, ask=ask, show=show, confirmed=confirmed,
                            evidence_tools=evidence_tools, observe=observe, include_optional=include_optional,
                            confirmed_fields=confirmed_fields, on_answer=on_answer, record_context=record_context)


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


@application_tool("managed", "Return permitted action/reference, never raw values.",
                  input_model=InspectMappingInput, output_model=InspectMappingOutput,
                  context=("schema", "permitted"))
def inspect_mapping(schema, permitted, field):
    from job_application_agent.managed import ManagedError
    fields = {control.id: control for control in schema.fields}
    if field not in fields:
        raise ManagedError("Invalid mapping function request.")
    mapping = permitted.get(field)
    return {"field": field, "required": fields[field].required,
            "allowed": {"action": mapping.action, "profile_key": mapping.profile_key} if mapping else None}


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


def click_next_online(context, page, host, schema, *, ask=input, show=print, cancelled=None):
    from job_application_agent.browser_actions import click_next_online as run
    return run(context, page, host, schema, ask=ask, show=show, cancelled=cancelled)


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
                      observed_posts=None, normal_network=False):
    from job_application_agent.online_handoff import manual_transition as run
    return run(context, page, host, paths, ask=ask, show=show, upload_expectation=upload_expectation,
               observed_posts=observed_posts, normal_network=normal_network)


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
                        semantic_search=True, max_pages=1, upload_receipt=None, capture_feedback=False,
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


_TOOL_DESCRIPTIONS = (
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
    ("click_next_online", "human+local", "One separately consented, deterministic Next/Save and Continue click with native HTTP, then offline verification."),
    ("validate_application_url", "local", "Validate the authorized HTTPS host."),
    ("validate_post_paths", "local", "Validate exact manual POST endpoint allowlist."),
    ("read_only_request_allowed", "local", "Same-host GET/HEAD decision."),
    ("manual_request_allowed", "local", "Restricted manual online routing decision."),
    ("route_read_only", "local", "Read-only network route, no redirects/retries."),
    ("route_manual", "human+local", "Forward only authorized manual-phase requests."),
    ("manual_transition", "human+local", "Human navigation with offline, restricted or separately consented normal HTTP networking, then re-isolation."),
    ("manual_online", "human+local", "Explicit TRANSMIT handoff, no automated actions."),
    ("network_diagnostics", "local", "Aggregate request outcomes without request data."),
    ("load_upload_receipt_contract", "local", "Validate exact upload receipt contract."),
    ("upload_expectation", "local", "Bind receipt contract to approved PDF digest."),
    ("upload_receipt_verifier", "local", "Compare server-reported attachment metadata."),
    ("prepare_application", "human+local", "Bounded orchestration entry point."),
)
# The four explicit function input/output contracts are shared with dispatchers.
_PATHS = list[str] | tuple[str, ...] | frozenset[str] | set[str]
_BANKS = list[Answers] | tuple[Answers, ...]
_MAPPINGS = dict[str, Mapping]
_CACHE_STATUS = Literal["new", "updated", "unchanged", "refresh_required"]

# Each entry describes the actual local data arguments, trusted injected context,
# and actual returned Python value. Opaque runtime handles never become wire tools.
# A None result_type represents an operation with no return value.
_CONTRACTS = {
    "read_resume": ({"path": Path}, (), str),
    "extract_resume": ({"text": str}, (), Candidates),
    "resume_status": ({"path": Path, "cache": Path}, (), _CACHE_STATUS),
    "load_resume_evidence": ({"path": Path, "cache": Path}, ("ask",), Candidates),
    "load_common_answers": ({"path": Path}, (), Answers),
    "evidence_session": ({"candidates": Candidates, "answers": Answers, "model": str | None}, ("client", "ask", "show"), Any),
    "lookup_common_answer": (LookupAnswerInput, ("answers",), LookupAnswerOutput),
    "search_resume": (SearchResumeInput, ("candidates",), SearchResumeOutput),
    "search_semantic_evidence": (SearchSemanticInput, ("candidates", "answers", "client", "model", "ask", "show"), SearchSemanticOutput),
    "map_fields": ({"candidates": Candidates, "answers": Answers, "semantic_first": bool}, ("schema",), _MAPPINGS),
    "needs_human_input": ({"include_optional": bool}, ("schema", "permitted", "record_context"), bool),
    "confirm": ({"prompt": str, "positive": str}, ("ask", "show"), bool),
    "ask_questions": ({"include_optional": bool}, ("schema", "permitted", "ask", "show", "confirmed", "evidence_tools", "observe", "confirmed_fields", "on_answer", "record_context"), _MAPPINGS),
    "merge_reviewed_answers": ({"pages": _BANKS}, (), Answers),
    "remember_answers": ({"path": Path, "baseline": Answers, "confirmed": Answers, "automatic": bool}, ("ask", "show"), bool),
    "publish_confirmed_snapshot": ({"path": Path, "baseline": Answers, "previous": Answers, "pages": _BANKS}, ("show",), Answers),
    "publish_reviewed_snapshot": ({"path": Path, "baseline": Answers, "previous": Answers, "pages": _BANKS}, ("show",), Answers),
    "inspect_form": ({"url": str, "headed": bool, "settle_ms": int, "human_login": bool}, ("ask", "show"), FormSchema),
    "launch_chromium": ({"headless": bool, "browser": Literal["chrome-for-testing", "chrome"]}, ("playwright",), Any),
    "open_application": ({"url": str}, ("browser",), tuple[Any, Any]),
    "isolate_network": ({"install_routes": bool}, ("context",), None),
    "snapshot_form": ({"host": str, "url": str, "already_isolated": bool}, ("context", "page"), FormSchema),
    "bind_managed_tools": ({}, ("schema", "permitted"), Any),
    "draft_form_plan": ({"model": str}, ("client", "schema", "permitted", "show"), DiscoveryPlan),
    "execute_approved_plan": ({"approved": bool}, ("page", "schema", "plan", "permitted", "pdf", "observe"), int),
    "click_next_offline": ({"host": str}, ("context", "page", "schema", "ask", "show"), bool),
    "click_next_online": ({"host": str}, ("context", "page", "schema", "ask", "show", "cancelled"), NextNavigationResult),
    "validate_application_url": ({"url": str}, (), str),
    "validate_post_paths": ({"paths": _PATHS}, (), frozenset[str]),
    "read_only_request_allowed": ({"method": str, "url": str, "host": str}, (), bool),
    "manual_request_allowed": ({"method": str, "url": str, "host": str, "paths": _PATHS}, (), bool),
    "route_read_only": ({"host": str}, ("route", "diagnostics"), None),
    "route_manual": ({"host": str, "paths": _PATHS}, ("route", "diagnostics", "receipt_verifier"), None),
    "manual_transition": ({"host": str, "paths": _PATHS, "normal_network": bool}, ("context", "page", "ask", "show", "upload_expectation", "observed_posts"), bool),
    "manual_online": ({"host": str, "paths": _PATHS}, ("context", "page", "ask", "show", "upload_expectation", "cancelled"), bool),
    "network_diagnostics": ({}, (), Any),
    "load_upload_receipt_contract": ({"path": Path, "allowed_paths": _PATHS}, (), ReceiptContract),
    "upload_expectation": ({"pdf_sha256": str}, ("contract",), UploadExpectation),
    "upload_receipt_verifier": ({}, ("expectation",), Any),
    "prepare_application": ({"url": str, "model": str, "resume": Path, "answers": Path, "cache": Path,
                             "online_paths": _PATHS, "semantic_search": bool, "max_pages": int,
                             "upload_receipt": Path | None, "capture_feedback": bool, "auto_next": bool,
                             "browser": Literal["chrome-for-testing", "chrome"]},
                            ("client", "ask", "show", "cancelled", "trace_started", "profile_updated"), bool),
}
# Describe data, not merely Python parameter names. These descriptions are
# included in the generated JSON schemas, but actual private values are not.
_INPUT_DESCRIPTIONS = {
    "path": "Local filesystem path to the input artifact or persisted answer bank.",
    "cache": "Local resume-evidence cache file, keyed by the PDF fingerprint.",
    "text": "Private extracted resume text to parse into candidate sections.",
    "candidates": "Local resume candidate groups; each key maps to verbatim text excerpts.",
    "answers": "Local confirmed common-question bank (null means unresolved).",
    "baseline": "Confirmed answer bank as it existed before this application attempt.",
    "confirmed": "Explicitly confirmed reusable question/answer pairs from this attempt.",
    "previous": "Last published answer-bank snapshot, used to detect changes.",
    "pages": "Ordered collection of confirmed reusable Q&A from application pages.",
    "include_optional": "Whether to resolve eligible unanswered optional controls as well as required ones.",
    "prompt": "Local human approval question; never a managed model instruction.",
    "positive": "Exact affirmative token that the operator must provide.",
    "automatic": "Whether explicitly confirmed reusable answers can be saved without a second prompt.",
    "url": "Application or request URL, subject to local HTTPS and host policy.",
    "headed": "Whether to display the read-only inspection browser.",
    "headless": "Whether to launch the browser without a visible window.",
    "settle_ms": "Milliseconds to wait for an inspected form to settle.",
    "human_login": "Whether to request manual login before inspecting a form.",
    "browser": "Playwright-managed Chrome for Testing or locally installed Google Chrome.",
    "install_routes": "Install deny-all HTTP and WebSocket handlers if not already installed.",
    "host": "Previously authorized application hostname.",
    "already_isolated": "Whether the context was previously isolated before this snapshot.",
    "model": "Managed Agents API model ID selected for the current attempt.",
    "approved": "Explicit human approval of the exact locally validated action plan.",
    "paths": "Exact allowed manual-phase same-host POST endpoint paths; not arbitrary URLs.",
    "allowed_paths": "Exact POST endpoint paths permitted for the manual handoff.",
    "method": "HTTP request method evaluated by the local network policy.",
    "pdf_sha256": "SHA-256 fingerprint of the explicitly approved local PDF.",
    "resume": "Local applicant PDF path.",
    "online_paths": "Explicitly authorized same-host manual POST endpoints (empty means none).",
    "semantic_search": "Offer per-question LLM retrieval, still requiring separate consent.",
    "max_pages": "Maximum distinct application pages to prepare before stopping.",
    "upload_receipt": "Optional local receipt-contract JSON path.",
    "capture_feedback": "Whether to offer capture of structural feedback after browser closure.",
    "auto_next": "Whether to offer separately approved offline Next navigation.",
    "normal_network": "Offer separate CONNECT consent for normal browser HTTP(S) networking during human-only navigation; mutually exclusive with restricted POST paths.",
}
_RESULT_DESCRIPTIONS = {
    "read_resume": "Extracted private PDF text; no model or telemetry transmission.",
    "extract_resume": "Candidate groups mapped to lists of private verbatim excerpts.",
    "resume_status": "Cache freshness classification relative to the current PDF.",
    "load_resume_evidence": "Private resume candidates after confirmed reuse or fresh extraction.",
    "load_common_answers": "Question-to-answer bank; null denotes unresolved questions.",
    "evidence_session": "Opaque local evidence dispatcher, not a serializable model result.",
    "map_fields": "Field IDs mapped to local permitted action/reference/value records.",
    "needs_human_input": "True if supported unresolved controls require human resolution.",
    "confirm": "True only when the human supplies the exact affirmative token.",
    "ask_questions": "Local mapping records after human resolution of unanswered controls.",
    "merge_reviewed_answers": "Reusable confirmed question/answer pairs with conflicts excluded.",
    "remember_answers": "Whether the reusable answer update was saved.",
    "publish_confirmed_snapshot": "The latest local canonical answer-bank snapshot.",
    "publish_reviewed_snapshot": "The latest local canonical answer-bank snapshot (compatibility alias).",
    "inspect_form": "Discovered local form snapshot, with observed controls and blockers.",
    "launch_chromium": "Opaque locally owned Playwright browser handle.",
    "open_application": "Opaque local browser context and page handles.",
    "isolate_network": "No data result; deny-all isolation is a local side effect.",
    "snapshot_form": "Fresh isolated form snapshot used for permitted mapping and planning.",
    "bind_managed_tools": "Native function definitions plus a bound local handler; not a model result.",
    "draft_form_plan": "Locally validated action plan with unresolved requirements.",
    "execute_approved_plan": "Number of locally executed and verified actions; not server submission.",
    "click_next_offline": "Whether the explicitly approved offline navigation completed.",
    "click_next_online": "Click attempt, consent, and verified transition outcome; no submission evidence.",
    "validate_application_url": "Validated HTTPS hostname.",
    "validate_post_paths": "Validated set of exact manual POST paths.",
    "read_only_request_allowed": "Whether the request passes the same-host read-only policy.",
    "manual_request_allowed": "Whether the request is permitted by the restricted manual policy.",
    "route_read_only": "No data result; local route forwarding or denial.",
    "route_manual": "No data result; local authorized route forwarding or denial.",
    "manual_transition": "Whether the human acknowledged manual navigation and re-isolation.",
    "manual_online": "Whether the restricted human-controlled online handoff completed.",
    "network_diagnostics": "Opaque local accumulator of sanitized request-outcome counts.",
    "load_upload_receipt_contract": "Validated explicit receipt contract bound to an allowed endpoint.",
    "upload_expectation": "Expected attachment fingerprint and receipt verification contract.",
    "upload_receipt_verifier": "Opaque local receipt-verification callback.",
    "prepare_application": "Whether bounded preparation completed; never proof of application submission.",
}
for _name, _owner, _purpose in _TOOL_DESCRIPTIONS:
    if _name in TOOL_REGISTRY:  # Explicitly decorated native function.
        continue
    _inputs, _context, _output = _CONTRACTS[_name]
    _options = ({"fields": _inputs, "result_type": _output} if isinstance(_inputs, dict) else
                {"input_model": _inputs, "output_model": _output})
    globals()[_name] = application_tool(_owner, _purpose, context=_context,
        descriptions=_INPUT_DESCRIPTIONS, result_description=_RESULT_DESCRIPTIONS.get(_name),
        local_handle_result=_name in {"evidence_session", "launch_chromium", "open_application", "bind_managed_tools",
                                      "network_diagnostics", "upload_receipt_verifier"}, **_options)(globals()[_name])

TOOL_CATALOG = tuple(TOOL_REGISTRY[name] for name, _, _ in _TOOL_DESCRIPTIONS)
INSPECT_MAPPING = TOOL_REGISTRY["inspect_mapping"].function_definition(description=prompts.INSPECT_MAPPING_DESCRIPTION)
LOCAL_EVIDENCE_SCHEMAS = tuple(TOOL_REGISTRY[name].definition(description=description) for name, description in (
    ("lookup_common_answer", prompts.LOOKUP_ANSWER_DESCRIPTION),
    ("search_resume", prompts.SEARCH_RESUME_DESCRIPTION),
    ("search_semantic_evidence", prompts.SEMANTIC_EVIDENCE_DESCRIPTION),
))
__all__ = [spec.name for spec in TOOL_CATALOG] + ["TOOL_CATALOG", "INSPECT_MAPPING", "LOCAL_EVIDENCE_SCHEMAS", "ToolSpec"]
