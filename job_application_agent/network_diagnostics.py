"""Local bounded diagnostics; never retain request URLs, headers or bodies."""
from collections import Counter


class NetworkDiagnostics:
    def __init__(self):
        self._counts = Counter()

    def record(self, method, outcome, *, authorized_endpoint=False, status=None):
        method = method if method in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"} else "OTHER"
        if outcome not in {"blocked", "response", "redirect", "error"}:
            raise ValueError("Unknown network outcome.")
        status_class = f"{status // 100}xx" if isinstance(status, int) and 100 <= status <= 599 else "none"
        self._counts[(method, outcome, bool(authorized_endpoint), status_class)] += 1

    def report(self):
        return [
            {"method": method, "outcome": outcome, "authorized_endpoint": authorized,
             "status_class": status, "count": count}
            for (method, outcome, authorized, status), count in sorted(self._counts.items())
        ]
