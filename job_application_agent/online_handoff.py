"""Opt-in manual online phase; no automated browser writes or submission."""
from urllib.parse import urlsplit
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


def route_manual(route, host, paths):
    request = route.request
    if not permitted_request(request.method, request.url, host, paths):
        route.abort()
        return
    response = None
    try:
        response = route.fetch(max_redirects=0, max_retries=0, timeout=15000)
        if 300 <= response.status < 400:
            route.abort()
        else:
            route.fulfill(response=response)
    except Exception:
        route.abort()
    finally:
        if response is not None:
            response.dispose()


def manual_online(context, page, host, paths, *, ask=input, show=print):
    paths = validate_paths(paths)
    if not paths:
        raise ManagedError("At least one explicit POST endpoint is required.")
    show("Online manual phase may transmit applicant data immediately, including autosave.")
    show("Authorized host: " + host)
    show("Allowed POST paths: " + ", ".join(sorted(paths)))
    show("Same-host GET/HEAD requests are also allowed. Endpoint rules cannot distinguish upload from submission within a shared API.")
    if not _manual_decision("Type TRANSMIT to authorize these requests and take manual control, or CANCEL: ",
                            "TRANSMIT", ask, show):
        return False
    if page.is_closed() or not allowed_request("GET", page.url, host):
        raise ManagedError("Application tab changed before online handoff.")
    # Remain offline while replacing the previous deny-all route.
    context.unroute_all(behavior="wait")
    context.route("**/*", lambda route: route_manual(route, host, paths))
    show("Manual control only. Re-select the PDF if needed. Close the application tab when finished; no upload or submission is verified by the agent.")
    context.set_offline(False)
    try:
        while not page.is_closed():
            # Pump synchronous Playwright events so request routing remains active.
            try:
                page.wait_for_timeout(250)
            except Exception:
                if not page.is_closed():
                    raise
    finally:
        context.set_offline(True)
    return True
