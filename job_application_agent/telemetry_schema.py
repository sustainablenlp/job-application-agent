"""Versioned, allowlisted observability contract. Never serialize business objects."""
from typing import Annotated, Literal
from pydantic import BaseModel, Field, ValidationError, create_model
from job_application_agent.tool_contracts import ToolModel

VERSION = 2
COUNT = int
FLAG = bool
MODELS = frozenset({"gpt-6-luna", "gpt-6-sol", "gpt-6-astra", "gpt-6.1-terra",
                    "gpt-6.1-sol", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra", "other"})
BROWSERS = frozenset({"chrome-for-testing", "chrome", "other"})
ACTIONS = frozenset({"fill", "upload", "select", "aria_select", "check", "skip", "other"})
ATS = frozenset({"generic", "workday", "greenhouse", "lever", "ashby", "other"})
CACHE = frozenset({"new", "updated", "unchanged", "refresh_required"})
DECISIONS = frozenset({"approve", "revise", "cancel", "decline", "continue", "finish",
                       "next", "retry", "online", "manual_online", "agent_next", "discover", "apply", "back", "skip", "other"})
FAILURES = frozenset({"incomplete_discovery", "repeat_snapshot", "page_changed", "form_changed",
                      "control_missing_or_ambiguous", "control_hidden", "control_disabled",
                      "unsupported_control", "control_not_editable", "playwright_timeout",
                      "playwright_error", "verification_mismatch", "api_http_error", "api_transport_error",
                      "invalid_semantic_result", "browser_launch_failed", "browser_navigation_failed"})
API_OPERATIONS = frozenset({"create session", "open event stream", "send event",
                            "retrieve turns", "delete session", "retrieve session"})
API_PARAMETERS = frozenset({"input", "stream", "agent", "agent.model", "agent.instructions", "agent.tools",
                            "environment", "environment.type", "expires_after", "events"})
API_ERROR_CODES = frozenset({"missing_required_parameter", "invalid_parameter", "invalid_value", "invalid_type",
                            "unknown_parameter", "model_not_found", "unsupported_value", "context_length_exceeded",
                            "insufficient_quota", "rate_limit_exceeded", "invalid_api_key"})
FAILURE_FIELDS = {"failure_reason": FAILURES, "failure_category": frozenset({
    "managed_error", "validation_error", "browser_error", "timeout", "io_error", "telemetry_error", "unexpected_error"
}), "http_status": COUNT, "api_operation": API_OPERATIONS, "api_error_code": API_ERROR_CODES,
    "api_error_parameter": API_PARAMETERS}

def _metadata_model(name, rules):
    fields = {}
    for key, rule in rules.items():
        annotation = (Annotated[int, Field(ge=0, le=1_000_000_000)] if rule is COUNT else
                      bool if rule is FLAG else Literal[tuple(sorted(rule))])
        # An absent field is allowed when not reached; an explicitly null or
        # wrongly typed value is rejected. Only submitted fields are dumped.
        fields[key] = (annotation, Field(default_factory=lambda: None, description=key.replace("_", " ").capitalize() + "."))
    return create_model(name, __base__=ToolModel, **fields)


class Contract(ToolModel):
    purpose: str
    result: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]


def contract(purpose, result, inputs=None, outputs=None):
    name = "".join(word.capitalize() for word in purpose.split()[:4] if word.isalnum())
    return Contract(purpose=purpose, result=result,
                    input_model=_metadata_model(name + "TraceInput", inputs or {}),
                    output_model=_metadata_model(name + "TraceOutput", {**(outputs or {}), **FAILURE_FIELDS}))


def counts(*names):
    return dict.fromkeys(names, COUNT)


PLAN_COUNTS = counts("action_count", "fill_count", "upload_count", "select_count",
                     "aria_select_count", "check_count", "skip_count", "unresolved_required_count")
DISCOVERY_COUNTS = counts("field_count", "required_count", "disabled_count", "manual_selector_count", "blocker_count", "repeat_section_count", "online_resume_target_count")
CONTRACTS = {
    "application": contract("Prepare an application with human approvals; never submit automatically.",
        "Preparation result and local page progress, not proof of submission.",
        {"model": MODELS, "browser": BROWSERS, "max_pages": COUNT, "semantic_search_offered": FLAG,
         "auto_next": FLAG, "authorized_post_path_count": COUNT, "receipt_verification_configured": FLAG,
         "feedback_capture": FLAG},
        {"reviewed_page_count": COUNT, "preparation_completed": FLAG, "submission_verified": FLAG}),
    "cli": contract("Dispatch a command-line invocation.", "CLI dispatch outcome."),
    "cli_agent": contract("Run a live CLI workflow.", "CLI exit status.", {"command": frozenset({
        "inspect", "draft", "demo", "demo-local", "inspect-local", "draft-local", "experiment-prompts",
        "optimize-prompts", "agents-check", "evaluate", "applicant-evidence"}), "model": MODELS}, {"exit_code": COUNT}),
    "telemetry_check": contract("Check synchronous nested LangSmith ingestion with synthetic data.",
        "Trace ingestion and child completion check.", {"synthetic": FLAG}, {"nested_writes_verified": FLAG}),
    "start_confirmation": contract("Request permission to prepare the application.", "Operator start decision.",
        {"confirmation_required": FLAG}, {"approved": FLAG}),
    "user_profile_indexing": contract("Load cached resume evidence and confirmed answer bank.",
        "Counts of local evidence loaded.", {}, counts("resume_candidate_count", "saved_answer_count")),
    "resume_read": contract("Reuse or extract local PDF evidence.", "Cache decision and extraction counts.",
        {"source": frozenset({"pdf"})}, {"cache_status": CACHE, "cache_action": frozenset({"reuse", "extract"}),
         **counts("candidate_count", "section_count")}),
    "answer_load": contract("Load the locally configured common answers.", "Number of saved and nonblank entries.",
        {}, counts("saved_answer_count", "nonblank_answer_count")),
    "browser_open": contract("Launch selected browser in a fresh context and open application.", "Local browser startup status.",
        {"browser": BROWSERS, "headless": FLAG, "fresh_context": FLAG}, {"browser_launched": FLAG, "page_opened": FLAG}),
    "sign_in_confirmation": contract("Wait for manual sign-in and application navigation.", "Operator readiness confirmation.",
        {}, {"confirmed": FLAG}),
    "page": contract("Prepare and review one distinct application page.", "Page review and navigation recovery summary.",
        counts("page_number", "page_limit"), {"reviewed": FLAG, "navigation_retry_count": COUNT}),
    "discovery": contract("Inspect visible controls while isolated; reject repeated or incomplete forms.",
        "Structural counts and discovery classification, without DOM or labels.",
        {"page_number": COUNT, "already_isolated": FLAG, "navigation_retry_count": COUNT},
        {**DISCOVERY_COUNTS, "ats": ATS, "discovery_status": frozenset({"complete", "incomplete", "repeated"})}),
    "section_setup": contract("Review resume record identities and expand one named Workday section offline.",
        "Human approval, bounded row counts and expansion verification; no record identities.",
        {"section": frozenset({"experience", "education", "languages", "skills"}), "existing_row_count": COUNT},
        {"approved": FLAG, "status": frozenset({"ambiguous", "skipped", "unverified", "ready"}),
         **counts("requested_row_count", "added_row_count", "resolved_row_count")}),
    "resume_upload": contract("Authorize one native Workday resume attachment with temporary HTTP networking.",
        "Authorization, attempt and attachment listing (not a verified server receipt).",
        {"existing_attachment": FLAG},
        {"authorized": FLAG, "attempted": FLAG, "attachment_listed": FLAG,
         "status": frozenset({"existing", "unavailable", "skipped", "listed", "unverified"})}),
    "mapping": contract("Resolve local evidence into permitted action references.", "Number of permitted mappings.",
        counts("field_count", "resume_candidate_count", "saved_answer_count"), counts("mapped_field_count")),
    "human_resolution": contract("Resolve missing questions or confirm a local draft correction.",
        "Resolution counts or explicit correction decision.",
        {"mode": frozenset({"questions", "draft_revision"}), "semantic_search_offered": FLAG,
         "field_count": COUNT, "mapped_field_count": COUNT, "revision_number": COUNT},
        {"approved": FLAG, "decision": DECISIONS, "correction_applied": FLAG, "correction_skipped": FLAG,
         **counts("confirmed_answer_count", "mapped_field_count", "direct_answer_count", "semantic_answer_count",
                  "skipped_question_count", "invalid_answer_count")}),
    "semantic_search": contract("Offer consent-gated joint search of cached resume and latest saved answers.",
        "Consent, validated match counts and whether a draft or conflict was returned.",
        {**counts("resume_source_count", "saved_answer_source_count"), "model": MODELS},
        {"search_status": frozenset({"no_sources", "over_budget", "declined", "authorized", "validated"}),
         "authorized": FLAG, "resume_match_count": COUNT, "answer_match_count": COUNT,
         "draft_available": FLAG, "conflicting_evidence": FLAG,
         "confidence": frozenset({"low", "medium", "high", "unrated"}),
         "answer_status": frozenset({"found", "no_match"})}),
    "planning": contract("Request and validate a reference-only action plan.", "Action-type counts from the validated draft.",
        {"model": MODELS, **counts("field_count", "mapped_field_count", "revision_number")},
        {**PLAN_COUNTS, "plan_validated": FLAG}),
    "managed_turn": contract("Call the managed Agents API and stream one root turn.",
        "Session acknowledgment, turn state, tool call count and cleanup; no messages or session IDs.",
        {"model": MODELS, "environment": frozenset({"none", "openai_hosted", "other"}),
         "native_tools_enabled": FLAG, "initial_input_stream": FLAG},
        {"session_acknowledged": FLAG, "terminal_state": frozenset({"not_started", "streaming", "completed", "failed", "cancelled", "incomplete"}),
         "function_call_count": COUNT, "browser_approval_count": COUNT, "output_received": FLAG,
         "cleanup_status": frozenset({"not_required", "deleted", "delete_failed", "cancel_requested", "cancel_failed", "manual_reconciliation"})}),
    "managed_function": contract("Resolve a managed native function locally and return its result.", "Function response delivery.",
        {"function": frozenset({"inspect_mapping", "other"}), "call_number": COUNT}, {"response_sent": FLAG, "mapping_available": FLAG,
         "required_control": FLAG, "permitted_action": ACTIONS}),
    "approval": contract("Request approval of the exact current draft.", "Human approval, revision or cancellation.",
        {**PLAN_COUNTS, "revision_number": COUNT}, {"decision": DECISIONS, "approved": FLAG}),
    "execution": contract("Preflight and execute only approved offline browser actions.",
        "Action progress, failed control operation category and local verification count.",
        {**PLAN_COUNTS, "network_isolated": FLAG, "approved": FLAG},
        {"phase": frozenset({"preflight", "apply", "verify"}), "failed_action_type": ACTIONS,
         **counts("preflight_passed_count", "attempted_action_count", "applied_action_count", "verified_action_count")}),
    "verification": contract("Compare observed browser controls with approved local values.", "Verified control count and failure category.",
        counts("expected_control_count"), {"failed_action_type": ACTIONS, "verified_control_count": COUNT}),
    "review": contract("Wait for explicit human review of the actual form.", "Review decision.",
        counts("verified_control_count"), {"reviewed": FLAG}),
    "navigation": contract("Request and verify manual or offline Next transition; recover repeated pages.",
        "Decision, retry/allowlist counts and transition acknowledgment (not proof of a new page).",
        {"mode": frozenset({"manual", "offline_next", "recovery"}), **counts("page_number", "retry_count", "authorized_post_path_count", "available_post_path_count")},
        {"decision": DECISIONS, "transition_confirmed": FLAG, "discovery_requested": FLAG,
         "online_authorized": FLAG, "normal_network_authorized": FLAG,
         "network_mode": frozenset({"offline", "restricted_online", "manual_online", "agent_online", "offline_next"}),
         "auto_click_attempted": FLAG, "auto_click_status": frozenset({"advanced", "unchanged", "unavailable", "cancelled"}),
         "transition_response": frozenset({"continue", "check", "cancel"}),
         **counts("retry_count", "selected_post_path_count", "authorized_post_path_count", "observed_post_path_count")}),
    "answer_memory": contract("Publish eligible confirmed reusable answers to the local snapshot.",
        "Whether profile changed and entry counts, without questions or answers.",
        counts("previous_answer_count", "confirmed_page_count"),
        {"profile_changed": FLAG, **counts("saved_answer_count", "changed_entry_count")}),
    "manual_handoff": contract("Offer explicitly restricted online manual takeover.", "Whether handoff completed; submission not verified.",
        counts("authorized_post_path_count"), {"handoff_completed": FLAG, "submission_verified": FLAG}),
}


def enum_value(value, choices):
    return value if isinstance(value, str) and value in choices else "other"


def validate_fields(operation, values, *, output=False):
    """Reject unapproved keys/types/values before any SDK serialization."""
    schema = CONTRACTS[operation]
    model = schema.output_model if output else schema.input_model
    try:
        return model.model_validate(values).model_dump(exclude_unset=True)
    except (ValidationError, ValueError, TypeError):
        raise ValueError("Invalid or unapproved telemetry field.") from None


def plan_counts(plan):
    actions = plan.actions
    return {"action_count": len(actions), **{f"{kind}_count": sum(a.action == kind for a in actions)
            for kind in ("fill", "upload", "select", "aria_select", "check", "skip")},
            "unresolved_required_count": len(plan.unresolved_required)}


def discovery_counts(schema):
    return {"field_count": len(schema.fields), "required_count": sum(f.required for f in schema.fields),
            "disabled_count": sum(f.disabled for f in schema.fields),
            "manual_selector_count": sum(f.kind == "combobox" for f in schema.fields),
            "blocker_count": len(schema.blockers), "ats": enum_value(schema.ats, ATS),
            "repeat_section_count": len(getattr(schema, "repeat_sections", ())),
            "online_resume_target_count": sum(getattr(f, "upload_mode", "") == "online" for f in schema.fields)}


def candidate_count(candidates):
    return sum(len(values) for values in candidates.values())
