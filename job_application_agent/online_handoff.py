"""Opt-in manual online phase; no automated browser writes or submission."""
from contextlib import contextmanager
import json
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit
from job_application_agent.network_diagnostics import NetworkDiagnostics
from job_application_agent.managed import ManagedError
from job_application_agent.discovery import allowed_request, _manual_decision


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


def route_manual(route, host, paths, diagnostics=None):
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
def _restricted_online(context, page, host, paths, *, ask, show):
    paths = validate_paths(paths)
    if not paths:
        raise ManagedError("At least one explicit POST endpoint is required.")
    show("Online manual phase may transmit applicant data immediately, including autosave.")
    show("Authorized host: " + host)
    show("Allowed POST paths: " + ", ".join(sorted(paths)))
    show("Same-host GET/HEAD requests are also allowed. Endpoint rules cannot distinguish upload from submission within a shared API.")
    if not _manual_decision("Type TRANSMIT to authorize these requests and take manual control, or CANCEL: ",
                            "TRANSMIT", ask, show):
        yield False
        return
    _check_tab(page, host)
    context.unroute_all(behavior="wait")
    diagnostics = NetworkDiagnostics()
    active = True

    def handler(route):
        if active:
            route_manual(route, host, paths, diagnostics)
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
        show(json.dumps({"network_diagnostics": diagnostics.report(), "upload_verified": False}, indent=2))


def _wait_for_transition(page, *, ask, show):
    """Read the console off the Playwright thread while pumping route events."""
    decisions = Queue(maxsize=1)

    def read_decision():
        try:
            decisions.put(_manual_decision(
                "CONTINUE when the next application page is fully visible, or CANCEL: ",
                "CONTINUE", ask, show,
            ))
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
            return decision
    return False


def manual_transition(context, page, host, paths, *, ask=input, show=print):
    """Human-only next-page navigation; return with networking isolated."""
    _check_tab(page, host)
    if not paths:
        show("Navigate to the next application step manually in this tab. Networking remains disabled; server-backed transitions may not work. Do not submit.")
        return _wait_for_transition(page, ask=ask, show=show)
    with _restricted_online(context, page, host, paths, ask=ask, show=show) as authorized:
        if not authorized:
            return False
        show("Navigate manually to the next application step in this tab. Do not submit. Wait for the new form to finish loading before CONTINUE.")
        return _wait_for_transition(page, ask=ask, show=show)


def manual_online(context, page, host, paths, *, ask=input, show=print):
    with _restricted_online(context, page, host, paths, ask=ask, show=show) as authorized:
        if not authorized:
            return False
        show("Manual control only. Re-select the PDF if needed. Close the application tab when finished; no upload or submission is verified by the agent.")
        while not page.is_closed():
            try:
                page.wait_for_timeout(250)
            except Exception:
                if not page.is_closed():
                    raise
    return True
