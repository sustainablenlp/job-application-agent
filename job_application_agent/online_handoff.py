"""Opt-in manual online phase; no automated browser writes or submission."""
from contextlib import contextmanager
import json
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit
from job_application_agent import prompts
from job_application_agent.network_diagnostics import NetworkDiagnostics
from job_application_agent.managed import ManagedError
from job_application_agent.discovery import allowed_request, _manual_decision
from job_application_agent.upload_receipt import UploadReceiptVerifier
from job_application_agent.telemetry import record_current


def validate_paths(paths):
    for path in paths:
        if (not path.startswith("/") or path.startswith("//") or
                any(c in path for c in "?#%\\") or
                any(part in {".", ".."} for part in path.split("/")) or
                any(ord(c) < 33 or ord(c) > 126 for c in path)):
            raise ValueError("Provide exact absolute endpoint paths without queries or escapes.")
    return frozenset(paths)


def permitted_request(method, url, host, paths):
    if not allowed_request("GET", url, host):
        return False
    parts = urlsplit(url)
    if method in {"GET", "HEAD"}:
        return True
    return method == "POST" and not parts.query and parts.path in paths


def route_manual(route, host, paths, diagnostics=None, receipt_verifier=None):
    request = route.request
    authorized = request.method == "POST" and permitted_request(request.method, request.url, host, paths)
    def record(outcome, status=None):
        if diagnostics is not None:
            diagnostics.record(request.method, outcome, authorized_endpoint=authorized, status=status)
    if not permitted_request(request.method, request.url, host, paths):
        record("blocked")
        route.abort()
        return
    response = None
    try:
        response = route.fetch(max_redirects=0, max_retries=0, timeout=15000)
        if 300 <= response.status < 400:
            record("redirect", response.status)
            route.abort()
        else:
            route.fulfill(response=response)
            record("response", response.status)
            if authorized and receipt_verifier is not None:
                receipt_verifier.observe(urlsplit(request.url).path, response)
    except Exception:
        record("error")
        route.abort()
    finally:
        if response is not None:
            response.dispose()


def _check_tab(page, host):
    if page.is_closed() or not allowed_request("GET", page.url, host):
        raise ManagedError("Application tab changed before manual handoff.")


@contextmanager
def _restricted_online(context, page, host, paths, *, ask, show, upload_expectation=None):
    paths = validate_paths(paths)
    if not paths:
        raise ManagedError("At least one explicit POST endpoint is required.")
    if upload_expectation is not None and upload_expectation.contract.path not in paths:
        raise ManagedError("Upload receipt path must be explicitly authorized.")
    show("Online manual phase may transmit applicant data immediately, including autosave.")
    show("Authorized host: " + host)
    show("Allowed POST paths: " + ", ".join(sorted(paths)))
    show("Same-host GET/HEAD requests are also allowed. Endpoint rules cannot distinguish upload from submission within a shared API.")
    if upload_expectation is not None:
        show("Opt-in local receipt verification on the configured upload endpoint. Only a matching status, attachment ID and expected PDF SHA-256 count; no receipt values are reported.")
    approved = _manual_decision(prompts.TRANSMIT_PROMPT, "TRANSMIT", ask, show)
    record_current("navigation", online_authorized=approved,
                   authorized_post_path_count=len(paths) if approved else 0)
    if not approved:
        yield False
        return
    _check_tab(page, host)
    context.unroute_all(behavior="wait")
    diagnostics = NetworkDiagnostics()
    verifier = UploadReceiptVerifier(upload_expectation) if upload_expectation is not None else None
    active = True

    def handler(route):
        if active:
            route_manual(route, host, paths, diagnostics, verifier)
        else:
            route.abort()

    context.route("**/*", handler)
    try:
        context.set_offline(False)
        yield True
    finally:
        # Disable forwarding first, then restore deny-all while still offline.
        # The WebSocket deny rule from initial isolation stays installed.
        active = False
        context.set_offline(True)
        context.unroute_all(behavior="wait")
        context.route("**/*", lambda route: route.abort())
        report = verifier.report() if verifier is not None else {"upload_verified": False}
        show(json.dumps({"network_diagnostics": diagnostics.report(), **report,
                         "submission_verified": False}, indent=2))


def _wait_for_transition(page, *, ask, show):
    """Read the console off the Playwright thread while pumping route events."""
    decisions = Queue(maxsize=1)

    def read_decision():
        try:
            while True:
                decision = ask(prompts.TRANSITION_PROMPT).strip().upper()
                if decision in {"CONTINUE", "CHECK", "CANCEL"}:
                    # Both acknowledgments permit isolated discovery, not a
                    # claim that the server actually advanced the application.
                    decisions.put(decision)
                    return
                show("Choose CONTINUE, CHECK or CANCEL.")
        except BaseException as exc:
            decisions.put(exc)

    if page.is_closed():
        return False
    # If the browser closes first, abort the entire CLI run; the input reader
    # may still be blocked on stdin, so it must not keep the process alive.
    Thread(target=read_decision, daemon=True).start()
    while not page.is_closed():
        try:
            decision = decisions.get_nowait()
        except Empty:
            try:
                page.wait_for_timeout(250)
            except Exception:
                if not page.is_closed():
                    raise
        else:
            if isinstance(decision, BaseException):
                raise decision
            record_current("navigation", transition_response=decision.lower(),
                           transition_confirmed=decision == "CONTINUE")
            return decision != "CANCEL"
    return False


def _normal_online_transition(context, page, host, *, ask, show, upload_expectation=None):
    """Temporarily restore native browser HTTP networking for human navigation only."""
    show("Normal browser HTTP(S) networking is broader than restricted online navigation: "
         "all request methods, query strings, redirects and other origins may be accessed by the site. "
         "Applicant information and attachments may be transmitted or autosaved immediately. "
         "Existing WebSocket and service-worker blocking remains in effect.")
    show("You alone control the application browser during this phase. Do not submit; return to "
         f"the next fully loaded form on https://{host} before choosing Continue or Check. "
         "The agent will not click, fill, upload, inspect or plan while networking is enabled.")
    if upload_expectation is not None:
        show("This mode does not verify upload receipts; the separately configured restricted handoff is unchanged.")
    approved = _manual_decision(prompts.NORMAL_NETWORK_PROMPT, "CONNECT", ask, show)
    record_current("navigation", online_authorized=approved, normal_network_authorized=approved)
    if not approved:
        return False
    _check_tab(page, host)
    try:
        # Remove only HTTP routing. The context's WebSocket deny handler and
        # blocked service workers remain installed. Native browser networking
        # preserves the site's own request, redirect and cookie handling.
        context.unroute_all(behavior="wait")
        context.set_offline(False)
        show("Normal HTTP(S) networking is now enabled. In your application browser, click Save and Continue "
             "yourself, not Submit. Wait for the next form to finish loading, then choose Next page is visible. "
             "If the page is unchanged or reports an error, choose Navigation failed / check page.")
        return _wait_for_transition(page, ask=ask, show=show)
    finally:
        # Re-isolate on success, CHECK, cancellation, browser closure or error.
        # Do not return to discovery if either isolation operation fails.
        try:
            context.set_offline(True)
        finally:
            context.route("**/*", lambda route: route.abort())


def manual_transition(context, page, host, paths, *, ask=input, show=print, upload_expectation=None,
                      observed_posts=None, normal_network=False):
    """Human-only next-page navigation; return with networking isolated.

    During a manual attempt, optionally record bounded query-free same-host
    POST path candidates not already in the selected allowlist. This is not
    authorization. Never capture body/header/query values or persist paths.
    """
    if normal_network and paths:
        raise ValueError("Normal browser networking cannot be combined with restricted POST paths.")
    _check_tab(page, host)
    if normal_network:
        if observed_posts is not None:
            observed_posts.clear()
        return _normal_online_transition(context, page, host, ask=ask, show=show,
                                         upload_expectation=upload_expectation)

    def observe(request):
        if len(observed_posts) >= 20 or request.method != "POST":
            return
        if not allowed_request("GET", request.url, host):
            return
        parts = urlsplit(request.url)
        if parts.query or parts.fragment or not parts.path or len(parts.path) > 500 or parts.path in paths:
            return
        try:
            validate_paths([parts.path])
        except ValueError:
            return
        observed_posts.add(parts.path)

    if observed_posts is not None:
        observed_posts.clear()
        page.on("request", observe)
    try:
        if not paths:
            show("In the application browser, click Next or Save and Continue on the application form. Wait until the next page is fully visible before choosing Continue here. Networking is disabled; server-backed transitions may fail. If the form stays unchanged or reports a network error, choose CHECK to inspect it and offer recovery. Do not submit.")
            return _wait_for_transition(page, ask=ask, show=show)
        with _restricted_online(context, page, host, paths, ask=ask, show=show,
                                upload_expectation=upload_expectation) as authorized:
            if not authorized:
                return False
            show("Navigate manually to the next application step in this tab. Do not submit. Wait for the new form to finish loading before CONTINUE. If navigation fails or the form stays unchanged, choose CHECK to return offline and inspect it.")
            return _wait_for_transition(page, ask=ask, show=show)
    finally:
        if observed_posts is not None:
            page.remove_listener("request", observe)


def manual_online(context, page, host, paths, *, ask=input, show=print, upload_expectation=None, cancelled=None):
    with _restricted_online(context, page, host, paths, ask=ask, show=show,
                            upload_expectation=upload_expectation) as authorized:
        if not authorized:
            return False
        show("Manual control only. Re-select the PDF if needed. Close the application tab when finished. Only an explicitly configured matching upload receipt can be reported; submission is not verified.")
        while not page.is_closed():
            if cancelled is not None and cancelled():
                return False
            try:
                page.wait_for_timeout(250)
            except Exception:
                if not page.is_closed():
                    raise
    return True
