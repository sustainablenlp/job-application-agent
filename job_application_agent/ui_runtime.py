"""Single local application worker; adapt existing ask/show I/O to UI prompts."""
from collections import deque
from pathlib import Path
import os
import re
import threading
import time
from uuid import uuid4

from job_application_agent import prompts, tools
from job_application_agent.approved_executor import validate_navigation_options
from job_application_agent.managed import AgentsClient, AGENT_MODEL_FALLBACK, DEFAULT_MODEL, ManagedError
from job_application_agent.ui_profile import UIProfile
from job_application_agent.ui_store import UIStore
from job_application_agent.telemetry import TelemetryError

# UI controls are bound to the canonical CLI prompts, not a second workflow.
CHOICES = {
    prompts.PREPARE_START_PROMPT: ("START", "CANCEL"),
    prompts.PREPARE_CONTINUE_PROMPT: ("CONTINUE", "CANCEL"),
    prompts.RESUME_REUSE_PROMPT: ("y", "n"),
    prompts.RESOLVE_QUESTIONS_PROMPT: ("RESOLVE", "CANCEL"),
    prompts.OFFLINE_APPROVAL_PROMPT: ("APPROVE", "REVISE", "CANCEL"),
    prompts.DRAFT_CORRECTION_CONFIRM: ("APPLY", "BACK", "CANCEL"),
    prompts.OFFLINE_REVIEW_PROMPT: ("REVIEWED", "CANCEL"),
    prompts.NEXT_PAGE_MANUAL_PROMPT: ("AGENT NEXT", "MANUAL ONLINE", "ONLINE", "NEXT", "FINISH", "CANCEL"),
    prompts.NEXT_PAGE_PROMPT.format(navigation="offer an offline Next click"): ("NEXT", "FINISH", "CANCEL"),
    prompts.CLICK_NEXT_PROMPT: ("CLICK NEXT", "CANCEL"),
    prompts.CLICK_ONLINE_NEXT_PROMPT: ("CLICK ONLINE NEXT", "CANCEL"),
    prompts.TRANSITION_PROMPT: ("CONTINUE", "CHECK", "CANCEL"),
    prompts.NAVIGATION_PATHS_REUSE_PROMPT: ("USE PATHS", "EDIT PATHS", "BACK"),
    prompts.NAVIGATION_RECOVERY_PROMPT: ("AGENT NEXT", "MANUAL ONLINE", "RETRY", "ONLINE", "FINISH", "CANCEL"),
    prompts.NAVIGATION_RECOVERY_OFFLINE_PROMPT: ("RETRY", "FINISH", "CANCEL"),
    prompts.NAVIGATION_RECOVERY_LIMIT_PROMPT: ("FINISH", "CANCEL"),
    prompts.TRANSMIT_PROMPT: ("TRANSMIT", "CANCEL"),
    prompts.NORMAL_NETWORK_PROMPT: ("CONNECT", "CANCEL"),
    prompts.SAVE_ANSWER_PROMPT: ("SAVE", ""),
    prompts.SEMANTIC_SEARCH_CONFIRM: ("SEARCH", "ANSWER"),
    prompts.RESUME_UPLOAD_PROMPT: ("UPLOAD", "SKIP", "CANCEL"),
    prompts.RESUME_UPLOAD_UNVERIFIED_PROMPT: ("CONTINUE", "CANCEL"),
}
MAX_CONTEXT_BYTES = 2_000_000
PROMPT_TIMEOUT = 30 * 60
_UNSET = object()
DEFAULT_MAX_PAGES = 7
DEFAULT_SEMANTIC_SEARCH = True
CHECKPOINTS = {
    prompts.PREPARE_START_PROMPT: "Start confirmation",
    prompts.RESUME_REUSE_PROMPT: "User Profile Indexing",
    prompts.PREPARE_CONTINUE_PROMPT: "Manual sign-in and reconciliation",
    prompts.RESOLVE_QUESTIONS_PROMPT: "Question resolution",
    prompts.OFFLINE_APPROVAL_PROMPT: "Offline approval",
    prompts.DRAFT_CORRECTION_CONFIRM: "Draft correction confirmation",
    prompts.DRAFT_FEEDBACK_FIELD: "Draft feedback",
    prompts.DRAFT_FEEDBACK_VALUE: "Draft feedback",
    prompts.DRAFT_FEEDBACK_PROMPT: "Draft feedback",
    prompts.OFFLINE_REVIEW_PROMPT: "Offline review",
    prompts.SEMANTIC_SEARCH_CONFIRM: "Semantic search consent",
    prompts.SECTION_ENTRIES_TEXT: "Review repeat section entries",
    prompts.RESUME_UPLOAD_PROMPT: "Resume upload consent",
    prompts.RESUME_UPLOAD_UNVERIFIED_PROMPT: "Resume upload review",
    prompts.TRANSMIT_PROMPT: "Manual online authorization",
    prompts.NORMAL_NETWORK_PROMPT: "Manual online navigation consent",
    prompts.TRANSITION_PROMPT: "Manual navigation",
    prompts.NAVIGATION_RECOVERY_PROMPT: "Navigation recovery",
    prompts.NAVIGATION_RECOVERY_OFFLINE_PROMPT: "Navigation recovery",
    prompts.NAVIGATION_RECOVERY_LIMIT_PROMPT: "Navigation recovery",
    prompts.NAVIGATION_PATHS_PROMPT: "Navigation allowlist",
    prompts.NAVIGATION_PATHS_REUSE_PROMPT: "Navigation allowlist",
    prompts.NAVIGATION_CANDIDATE_TEXT: "Navigation candidate selection",
    prompts.NEXT_PAGE_MANUAL_PROMPT: "Page navigation choice",
    prompts.NEXT_PAGE_PROMPT.format(navigation="offer an offline Next click"): "Page navigation choice",
    prompts.CLICK_NEXT_PROMPT: "Offline navigation approval",
    prompts.CLICK_ONLINE_NEXT_PROMPT: "Agent online navigation approval",
}


class RunCancelled(ManagedError):
    pass


class RunBridge:
    """One pending, nonce-bound prompt; no stale or double gate responses."""

    def __init__(self, run_id, model):
        self.id = run_id
        self.model = model
        self._condition = threading.Condition()
        self._pending = None
        self._candidate_prompt = None
        self._reply = _UNSET
        self._events = deque()
        self._event_bytes = 0
        self._context = []
        self._context_bytes = 0
        self._sequence = 0
        self._cancelled = False
        self._status = "running"

    def cancelled(self):
        with self._condition:
            return self._cancelled

    def _check(self):
        if self._cancelled or self._status != "running":
            raise RunCancelled("Application preparation cancelled.")

    def show(self, message):
        text = str(message)
        size = len(text.encode("utf-8"))
        with self._condition:
            self._check()
            # Never truncate approval or semantic-search preview context.
            if self._context_bytes + size > MAX_CONTEXT_BYTES:
                raise ManagedError("UI review context exceeded its size limit; stopped before approval.")
            self._context.append(text)
            self._context_bytes += size
            self._sequence += 1
            self._events.append((self._sequence, text, size))
            self._event_bytes += size
            while len(self._events) > 80 or self._event_bytes > MAX_CONTEXT_BYTES:
                _, _, removed = self._events.popleft()
                self._event_bytes -= removed

    def ask(self, message):
        with self._condition:
            self._check()
            if self._pending is not None:
                raise ManagedError("Concurrent UI prompts are not supported.")
            self._candidate_prompt = message if isinstance(message, prompts.NavigationEndpointPrompt) else None
            text = message.text if isinstance(message, (prompts.NavigationEndpointPrompt, prompts.AnswerReviewPrompt, prompts.SectionEntriesPrompt)) else message
            pending = {"id": uuid4().hex, "text": text,
                       "choices": list(CHOICES[text]) if text in CHOICES else None,
                       "context": list(self._context)}
            if self._candidate_prompt:
                pending["kind"] = "navigation_candidates"
                pending["endpoint_candidates"] = [candidate.model_dump(mode="json")
                                                  for candidate in self._candidate_prompt.candidates]
            elif isinstance(message, prompts.AnswerReviewPrompt):
                pending["kind"] = "answer_review"
                pending["suggested_value"] = message.suggested_value
                pending["confidence"] = message.confidence
            elif isinstance(message, prompts.SectionEntriesPrompt):
                pending["kind"] = "section_entries"
                pending["section"] = message.section
                pending["existing_count"] = message.existing_count
                pending["suggested_entries"] = message.suggested_entries
            elif text == prompts.NAVIGATION_PATHS_PROMPT:
                pending["kind"] = "navigation_paths"
            self._context, self._context_bytes = [], 0
            self._pending = pending
            self._reply = _UNSET
            deadline = time.monotonic() + PROMPT_TIMEOUT
            while self._reply is _UNSET:
                self._check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._cancelled = True
                    self._pending = None
                    self._candidate_prompt = None
                    raise RunCancelled("UI prompt timed out.")
                self._condition.wait(remaining)
            self._check()
            reply, self._reply = self._reply, _UNSET
            return reply

    def answer(self, prompt_id, value):
        with self._condition:
            self._check()
            if not self._pending or self._pending["id"] != prompt_id:
                raise ValueError("This prompt is no longer active. Refresh the application.")
            if not isinstance(value, str) or len(value) > 4000:
                raise ValueError("Invalid response.")
            choices = self._pending["choices"]
            is_feedback = (self._pending["text"] == prompts.OFFLINE_APPROVAL_PROMPT
                           and value.startswith("REVISE ") and bool(value[7:].strip()))
            if choices is not None and value not in choices and not is_feedback:
                raise ValueError("Choose one of the displayed decisions.")
            if self._candidate_prompt and value not in {"BACK", "EDIT PATHS", "DISCOVER"}:
                self._candidate_prompt.selected_paths(value)
            self._reply = value
            self._pending = None
            self._candidate_prompt = None
            self._condition.notify_all()

    def cancel(self):
        with self._condition:
            if self._status == "running":
                self._cancelled = True
                self._pending = None
                self._candidate_prompt = None
                self._condition.notify_all()

    def finish(self, status, message):
        with self._condition:
            self._status = status
            self._pending = None
            self._candidate_prompt = None
            self._reply = _UNSET
            self._context, self._context_bytes = [], 0
            self._sequence += 1
            self._events.append((self._sequence, message, len(message.encode("utf-8"))))
            self._condition.notify_all()

    def state(self):
        with self._condition:
            return {"id": self.id, "model": self.model, "status": self._status, "cancel_requested": self._cancelled,
                    "prompt": self._pending,
                    "events": [{"seq": seq, "text": message} for seq, message, _ in self._events]}


def _validate_model(model):
    # Accept model IDs rather than a brittle allowlist; the managed API checks
    # availability for the operator's account. Reject malformed/local UI input.
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", model):
        raise ValueError("Enter a valid OpenAI Agents API model ID (1–128 characters).")
    return model


def _job_options(data, *, default_model=DEFAULT_MODEL):
    if not isinstance(data, dict) or set(data) - {"url", "company", "job_title", "max_pages",
                                                   "auto_next", "semantic_search", "post_paths", "model", "browser"}:
        raise ValueError("Invalid job settings.")
    url = data.get("url", "")
    if not isinstance(url, str) or len(url) > 4000:
        raise ValueError("Provide an application HTTPS URL.")
    tools.validate_application_url(url)
    metadata = []
    for field in ("company", "job_title"):
        value = data.get(field, "")
        if not isinstance(value, str) or not len(value.strip()) <= 200:
            raise ValueError("Company and job title must be at most 200 characters.")
        metadata.append(value.strip())
    model = _validate_model(data.get("model", default_model))
    browser = tools.validate_browser(data.get("browser", tools.DEFAULT_BROWSER))
    max_pages = data.get("max_pages", DEFAULT_MAX_PAGES)
    auto_next, semantic_search = data.get("auto_next", False), data.get("semantic_search", DEFAULT_SEMANTIC_SEARCH)
    post_paths = data.get("post_paths", [])
    if (type(auto_next) is not bool or type(semantic_search) is not bool or
            not isinstance(post_paths, list) or len(post_paths) > 20 or
            any(not isinstance(path, str) or not path or len(path) > 500 for path in post_paths)):
        raise ValueError("Invalid navigation settings.")
    # Preserve the existing explicit path allowlist and incompatible-flag checks.
    authorized = tools.validate_post_paths(post_paths)
    validate_navigation_options(max_pages, auto_next, authorized)
    return url, *metadata, {"max_pages": max_pages, "auto_next": auto_next, "model": model,
                            "semantic_search": semantic_search, "online_paths": authorized, "browser": browser}


class LocalUI:
    """Own a private data directory, one browser worker and persisted attempts."""

    def __init__(self, directory: Path, database_url=None, *, runner=None, client_factory=None):
        self.default_model = _validate_model(os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
        # Use an advisory lock so two local servers cannot edit one active profile.
        try:
            import fcntl
        except ImportError:
            raise ValueError("The local dashboard currently requires macOS or Linux.") from None
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if directory.stat().st_mode & 0o077:
            raise ValueError("Use a dedicated private data directory (chmod 700).")
        self._file_lock = open(directory / ".ui.lock", "a", encoding="utf-8")
        os.chmod(directory / ".ui.lock", 0o600)
        try:
            fcntl.flock(self._file_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._file_lock.close()
            raise ValueError("Another UI process is already using this profile directory.") from None
        try:
            self.store = UIStore(directory / "ui.sqlite3", database_url)
            self.profile = UIProfile(directory, self.store)
            self.store.mark_interrupted()
        except Exception:
            self._file_lock.close()
            raise
        self._lock = threading.RLock()
        self._run = None
        self._worker = None
        self._runner = runner or tools.prepare_application
        self._client = client_factory or (lambda: AgentsClient(os.getenv("OPENAI_API_KEY", "")))

    def _active(self):
        return self._worker is not None and self._worker.is_alive()

    def _idle(self):
        if self._active():
            raise ValueError("Finish or cancel the active application before changing the profile or starting another.")

    def state(self):
        with self._lock:
            return {"profile": self.profile.status(), "applications": self.store.applications(),
                    "run": self._run.state() if self._run else None, "busy": self._active(),
                    "database": self.store.backend, "model": self.default_model,
                    "submission_confirmation": prompts.UI_SUBMISSION_CONFIRM_PROMPT}

    def fallback_models(self):
        return list(dict.fromkeys((self.default_model, *AGENT_MODEL_FALLBACK)))

    def available_models(self):
        # Outside the run lock: a metadata lookup must not block prompt responses.
        # Only IDs are returned; the API key remains in the local backend.
        try:
            models = self._client().list_models()
            if not isinstance(models, (list, tuple)) or not models:
                raise ValueError
            models = sorted({_validate_model(model) for model in models})
            return {"models": models, "source": "account", "default_model": self.default_model}
        except Exception:
            return {"models": self.fallback_models(), "source": "fallback", "default_model": self.default_model}

    def upload_resume(self, content):
        with self._lock:
            self._idle()
            return self.profile.upload_resume(content)

    def preview_answers(self, content):
        with self._lock:
            self._idle()
            return self.profile.preview_answers(content)

    def save_answers(self, content):
        with self._lock:
            self._idle()
            return self.profile.save_answers(content)

    def confirm_answer(self, data):
        with self._lock:
            self._idle()
            return self.profile.confirm_answer(data)

    def remove_answer(self, data):
        with self._lock:
            self._idle()
            return self.profile.remove_answer(data)

    def start(self, data):
        url, company, title, options = _job_options(data, default_model=self.default_model)
        with self._lock:
            self._idle()
            self.profile.refresh_metadata()
            profile = self.profile.status()
            if not profile["ready"]:
                raise ValueError("Upload your resume and individually confirm each saved nonblank answer (or use an empty bank).")
            digest = profile["resume"]["sha256"]
            run_id = self.store.create_application(url, company, title, digest, options)
            return self._start_worker(run_id, run_id, url, options, digest)

    def resume(self, application_id):
        if not isinstance(application_id, str):
            raise ValueError("Invalid application ID.")
        with self._lock:
            self._idle()
            self.profile.refresh_metadata()
            profile = self.profile.status()
            if not profile["ready"]:
                raise ValueError("Individually confirm any unreviewed answers in your current profile before resuming.")
            app = self.store.application(application_id)
            runs = app["runs"]
            # Legacy rows do not have saved settings. Fall back to offline-only defaults.
            saved = runs[0]["settings"] if runs else {}
            settings = {"url": app["url"], **saved}
            settings["post_paths"] = settings.pop("online_paths", [])
            url, _, _, options = _job_options(settings, default_model=self.default_model)
            digest = profile["resume"]["sha256"]
            run_id = self.store.resume_application(application_id, digest, options)
            previous = runs[0] if runs else None
            return self._start_worker(run_id, application_id, url, options, digest, previous=previous, resumed=True)

    def _start_worker(self, run_id, application_id, url, options, digest, *, previous=None, resumed=False):
        bridge = self._run = RunBridge(run_id, options["model"])
        bridge.show("LLM model: " + bridge.model)
        bridge.show("Browser: " + tools.BROWSER_LABELS[options["browser"]])
        if resumed:
            bridge.show("Resuming existing application. The previous browser is closed; sign in and navigate to the current saved page. Check for any prior submission or persisted changes before continuing. No previous browser actions or approvals will be replayed.")
            if previous:
                bridge.show("Previous checkpoint: " + previous["stage"])
                if previous["trace_id"]:
                    bridge.show("Previous LangSmith trace ID: " + previous["trace_id"])
                if "model" not in previous["settings"]:
                    bridge.show("Previous run did not record a model; using the configured default.")
            else:
                bridge.show("Older tracker record: prior settings unavailable; using current offline-only defaults.")
        self._worker = threading.Thread(target=self._work, args=(bridge, application_id, url, options, digest),
                                        name="application-worker", daemon=True)
        self._worker.start()
        return run_id

    def _work(self, bridge, application_id, url, options, run_digest):
        def ask(message):
            text = message.text if isinstance(message, (prompts.NavigationEndpointPrompt, prompts.AnswerReviewPrompt, prompts.SectionEntriesPrompt)) else message
            if stage := CHECKPOINTS.get(text):
                self.store.checkpoint(bridge.id, stage=stage)
            return bridge.ask(message)

        def show(message):
            message = str(message)
            if message.startswith("Launching application browser:"):
                self.store.checkpoint(bridge.id, stage="Opening browser")
            elif message.startswith("Preparing application page "):
                self.store.checkpoint(bridge.id, stage="Page discovery")
            elif message.startswith("Executing approved offline actions"):
                self.store.checkpoint(bridge.id, stage="Offline execution")
            bridge.show(message)
        def profile_updated(snapshot):
            with self._lock:
                self.profile.sync_confirmed_answers(run_digest, snapshot)

        status, message = "failed", "Application stopped. No submission is verified."
        try:
            runner_options = {key: value for key, value in options.items() if key != "model"}
            result = self._runner(self._client(), url, bridge.model, self.profile.resume,
                                  self.profile.answers, self.profile.cache,
                                  **runner_options, ask=ask, show=show,
                                  cancelled=bridge.cancelled, profile_updated=profile_updated,
                                  trace_started=lambda trace_id: self.store.checkpoint(bridge.id, trace_id=trace_id))
            if bridge.cancelled() or not result:
                status, message = "cancelled", "Preparation cancelled. Authorized online changes may persist."
            else:
                status = "handoff_complete" if options["online_paths"] else "prepared"
                message = ("Manual handoff ended. Submission is not verified." if options["online_paths"]
                           else "Offline preparation complete. No server upload or submission is verified.")
        except RunCancelled:
            status, message = "cancelled", "Preparation cancelled. Authorized online changes may persist."
        except TelemetryError as exc:
            status, message = "failed", str(exc)
        except (ManagedError, ValueError) as exc:
            # ManagedError / our ValueError contracts are normally sanitized, but
            # don't expose arbitrary exception text (e.g. third-party parser paths).
            if bridge.cancelled():
                status, message = "cancelled", "Preparation cancelled. Authorized online changes may persist."
            elif isinstance(exc, ManagedError) and str(exc).startswith("Export OPENAI_API_KEY"):
                message = "Set OPENAI_API_KEY in the terminal and restart the UI before starting a job."
            elif isinstance(exc, ManagedError):
                message = str(exc)  # existing managed errors are designed to be user-safe
        except Exception:
            if bridge.cancelled():
                status, message = "cancelled", "Preparation cancelled."
        finally:
            with self._lock:
                try:
                    # Explicitly confirmed answers were mirrored as they were entered.
                    # Any out-of-band edits should remain unconfirmed.
                    self.profile.refresh_metadata()
                    self.store.finish_application(application_id, status, attempt_id=bridge.id)
                except Exception:
                    status, message = "failed", "Local metadata update failed; review the profile and application ledger."
                bridge.finish(status, message)

    def respond(self, run_id, prompt_id, value):
        with self._lock:
            if not self._run or self._run.id != run_id:
                raise ValueError("Application is no longer active.")
            self._run.answer(prompt_id, value)

    def cancel(self, run_id):
        with self._lock:
            if not self._run or self._run.id != run_id or not self._active():
                raise ValueError("No matching active application.")
            self._run.cancel()

    def mark_submitted(self, run_id):
        with self._lock:
            self._idle()
            self.store.mark_submitted(run_id)

    def close(self):
        with self._lock:
            worker = self._worker
            if self._active():
                self._run.cancel()
        if worker is not None and worker.is_alive():
            # Keep the directory lock until the worker has stopped; the managed
            # request and Playwright timeouts may take a while to return.
            worker.join()
        self._file_lock.close()
