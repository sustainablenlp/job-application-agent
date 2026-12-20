"""Opt-in local validation of an explicitly described server upload receipt.

An HTTP success alone, local file selection, or an arbitrary attachment ID is
not evidence that the server acknowledged the expected PDF bytes.
"""
from dataclasses import dataclass
import json
import re

MAX_RECEIPT_BYTES = 65_536
MAX_CONFIG_BYTES = 16_384


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def _path(value):
    if (type(value) is not list or not 1 <= len(value) <= 6
            or any(type(key) is not str or not key.strip() or len(key) > 80 for key in value)):
        raise ValueError("Receipt field paths must be arrays of 1–6 non-empty JSON object keys.")
    return tuple(value)


@dataclass(frozen=True)
class ReceiptContract:
    path: str
    id_keys: tuple[str, ...]
    sha256_keys: tuple[str, ...]
    status_keys: tuple[str, ...]
    accepted_status: str


def load_receipt_contract(config_path, allowed_paths):
    """Validate against the existing explicit POST allowlist; never widen it."""
    try:
        with config_path.open("rb") as handle:
            raw = handle.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if type(data) is not dict or set(data) != {"path", "id_keys", "sha256_keys", "status_keys", "accepted_status"}:
            raise ValueError
        if type(data["path"]) is not str or data["path"] not in allowed_paths:
            raise ValueError
        paths = [_path(data[key]) for key in ("id_keys", "sha256_keys", "status_keys")]
        if len(set(paths)) != 3:
            raise ValueError
        status = data["accepted_status"]
        if type(status) is not str or not status.strip() or len(status) > 80:
            raise ValueError
        return ReceiptContract(data["path"], *paths, status)
    except (OSError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid upload receipt contract; use an explicitly allowlisted POST path and distinct JSON field paths.") from None


@dataclass(frozen=True)
class UploadExpectation:
    contract: ReceiptContract
    pdf_sha256: str


def _get(data, path):
    for key in path:
        if type(data) is not dict or key not in data:
            return None
        data = data[key]
    return data


class UploadReceiptVerifier:
    """Keep only aggregate results, never applicant values or response bodies."""

    def __init__(self, expectation: UploadExpectation):
        self._expectation = expectation
        self._observed = 0
        self._matched = 0

    def observe(self, path, response):
        """Caller has already validated and forwarded this exact authorized POST."""
        contract = self._expectation.contract
        if path != contract.path:
            return
        self._observed += 1
        try:
            if response.status not in (200, 201):
                return
            headers = {key.casefold(): value for key, value in response.headers.items()}
            media = headers.get("content-type", "").split(";", 1)[0].strip().casefold()
            if not (media == "application/json" or media.startswith("application/") and media.endswith("+json")):
                return
            if headers.get("content-encoding", "identity").strip().casefold() != "identity":
                return
            length = headers.get("content-length", "")
            if not re.fullmatch(r"[0-9]{1,5}", length) or not 0 < int(length) <= MAX_RECEIPT_BYTES:
                return
            raw = response.body()
            if len(raw) != int(length):
                return
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
            attachment_id = _get(data, contract.id_keys)
            digest = _get(data, contract.sha256_keys)
            status = _get(data, contract.status_keys)
            if (type(attachment_id) is str and 0 < len(attachment_id.strip()) <= 512
                    and type(digest) is str and re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                    and digest.lower() == self._expectation.pdf_sha256
                    and type(status) is str and status == contract.accepted_status):
                self._matched += 1
        except Exception:
            # Observation is advisory; never interrupt the forwarded request
            # or include a library exception that might expose private data.
            return

    def report(self):
        return {
            "upload_verified": self._matched > 0,
            "receipt_observed_count": self._observed,
            "matching_receipt_count": self._matched,
            "verification": "matching_configured_server_receipt" if self._matched else "unverified",
        }
