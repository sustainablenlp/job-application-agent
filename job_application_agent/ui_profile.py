"""User Profile Indexing: private, cached resume evidence and common answers."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

from job_application_agent.tools import load_resume_evidence, load_common_answers, resume_status


MAX_PDF_BYTES = 10_000_000
MAX_ANSWERS_BYTES = 1_000_000


def _mtime(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat() if path.exists() else None


class UIProfile:
    def __init__(self, directory: Path, store):
        self.directory = directory
        self.store = store
        self.resume = directory / "resume.pdf"
        self.answers = directory / "answers.json"
        self.cache = directory / "resume-cache.json"
        self._answers_updated_at = None
        self.refresh_metadata()

    def digest(self):
        if not self.resume.exists():
            return None
        if self.resume.stat().st_size > MAX_PDF_BYTES:
            raise ValueError("Stored resume exceeds the 10 MB limit.")
        return hashlib.sha256(self.resume.read_bytes()).hexdigest()

    def status(self):
        digest = self.digest()
        rows = self.store.answers(digest)
        freshness = resume_status(self.resume, self.cache) if digest else "missing"
        return {
            "resume": {"present": bool(digest), "sha256": digest, "updated_at": _mtime(self.resume),
                       "cache_updated_at": _mtime(self.cache), "status": freshness},
            "answers": rows, "answers_present": self.answers.exists(), "answers_updated_at": self._answers_updated_at,
            "needs_review": sum(row["needs_review"] for row in rows),
            "ready": bool(digest and freshness == "unchanged" and self.answers.exists()
                          and not any(row["needs_review"] for row in rows)),
        }

    def upload_resume(self, data):
        if not data or len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
            raise ValueError("Choose a text-based PDF resume no larger than 10 MB.")
        # Identical bytes with a valid cache keep their original freshness times.
        if self.digest() == hashlib.sha256(data).hexdigest() and resume_status(self.resume, self.cache) == "unchanged":
            return self.status()
        with tempfile.TemporaryDirectory(dir=self.directory) as folder:
            pdf, cache = Path(folder) / "resume.pdf", Path(folder) / "cache.json"
            pdf.write_bytes(data)
            pdf.chmod(0o600)
            try:
                load_resume_evidence(pdf, cache, ask=lambda _: "no")
            except Exception:
                raise ValueError("Resume could not be read. Use an unencrypted, text-extractable PDF (up to 30 pages).") from None
            # A crash between replacements is detectable by the digest check.
            os.replace(pdf, self.resume)
            os.replace(cache, self.cache)
        return self.status()

    def preview_answers(self, data):
        if len(data) > MAX_ANSWERS_BYTES:
            raise ValueError("Answer bank is too large (1 MB maximum).")
        with tempfile.TemporaryDirectory(dir=self.directory) as folder:
            path = Path(folder) / "answers.json"
            path.write_bytes(data)
            try:
                answers = load_common_answers(path)
            except (ValueError, UnicodeError, RecursionError):
                raise ValueError("Answer bank must be a JSON object with unique question keys and string or null values.") from None
        if len(answers) > 500 or any(len(key) > 500 or (value is not None and len(value) > 4000)
                                     for key, value in answers.items()):
            raise ValueError("Use at most 500 questions, each up to 500 characters, with answers up to 4000 characters.")
        try:
            for text in (*answers.keys(), *(value for value in answers.values() if value is not None)):
                text.encode("utf-8")
                if "\x00" in text:
                    raise ValueError
        except (UnicodeError, ValueError):
            raise ValueError("Questions and answers must be valid Unicode text without NUL characters.") from None
        return answers

    def _current_answers(self):
        return load_common_answers(self.answers) if self.answers.exists() else {}

    def _write_answers(self, answers, *, confirm_question=None):
        try:
            encoded = (json.dumps(answers, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        except UnicodeError:
            raise ValueError("Questions and answers must be valid Unicode text.") from None
        self.preview_answers(encoded)
        if not self.answers.exists() or self._current_answers() != answers:
            with tempfile.TemporaryDirectory(dir=self.directory) as folder:
                path = Path(folder) / "answers.json"
                path.write_bytes(encoded)
                path.chmod(0o600)
                os.replace(path, self.answers)
        self.store.sync_answers(answers, self.digest(), confirm_question=confirm_question)
        self._answers_updated_at = _mtime(self.answers)
        return self.status()

    def save_answers(self, data):
        """Import drafts; preserve unrelated entries and unchanged confirmations."""
        imported = self.preview_answers(data)
        return self._write_answers({**self._current_answers(), **imported})

    def _validate_previous(self, data, answers):
        previous, value = data["previous_question"], data["previous_answer"]
        if previous is None:
            if value is not None:
                raise ValueError("Invalid prior answer.")
        elif not isinstance(previous, str) or previous not in answers or answers[previous] != value:
            raise ValueError("This question changed; refresh the profile before editing it.")

    def confirm_answer(self, data):
        if set(data) != {"question", "answer", "previous_question", "previous_answer", "resume_sha256"}:
            raise ValueError("Confirm exactly one question and answer.")
        question, answer = data["question"], data["answer"]
        if not isinstance(question, str) or not question.strip() or (answer is not None and not isinstance(answer, str)):
            raise ValueError("Enter a question and a text answer, or leave the answer blank if unknown.")
        digest = self.digest()
        if data["resume_sha256"] != digest:
            raise ValueError("The resume changed; refresh before confirming this answer.")
        if answer is not None and not answer.strip():
            answer = None
        if answer is not None and (not digest or resume_status(self.resume, self.cache) != "unchanged"):
            raise ValueError("Upload a valid resume before confirming an answer.")
        answers = self._current_answers()
        self._validate_previous(data, answers)
        previous = data["previous_question"]
        if question in answers and previous != question:
            raise ValueError("A question with this text already exists.")
        if previous is not None and previous != question:
            del answers[previous]
        answers[question] = answer
        return self._write_answers(answers, confirm_question=question)

    def remove_answer(self, data):
        if set(data) != {"previous_question", "previous_answer"} or data["previous_question"] is None:
            raise ValueError("Remove exactly one saved question.")
        answers = self._current_answers()
        self._validate_previous(data, answers)
        del answers[data["previous_question"]]
        return self._write_answers(answers)

    def refresh_metadata(self):
        if self.answers.exists():
            self.store.sync_answers(load_common_answers(self.answers), self.digest())
            self._answers_updated_at = _mtime(self.answers)

    def sync_confirmed_answers(self, run_digest, snapshot):
        current = load_common_answers(self.answers)
        digest = self.digest()
        if current != snapshot or digest != run_digest:
            raise ValueError("Profile changed while publishing a confirmed answer snapshot.")
        self.store.sync_answers(current, digest, confirm_changes=True)
        self._answers_updated_at = _mtime(self.answers)
