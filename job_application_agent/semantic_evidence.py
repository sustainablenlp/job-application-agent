"""In-memory semantic search for local human review, never an answer resolver."""
import math
from pathlib import Path

from job_application_agent.evidence_matching import resolve_answer

# A relevance heuristic, not a calibrated confidence or equivalence threshold.
MIN_SIMILARITY = 0.5
TOP_K = 5


class LocalEmbeddingError(ValueError):
    """A sanitized user-facing embedding failure."""


class LocalSentenceEncoder:
    """Load a trusted, already-provisioned SentenceTransformer on the CPU."""

    def __init__(self, model_path):
        self._path = Path(model_path).resolve()
        if not self._path.is_dir():
            raise ValueError("Embedding model must be an existing local directory.")
        self._model = None

    def __call__(self, texts):
        try:
            if self._model is None:
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(
                    str(self._path), device="cpu", local_files_only=True,
                    trust_remote_code=False, model_kwargs={"use_safetensors": True},
                )
            return self._model.encode(texts, show_progress_bar=False,
                                      convert_to_numpy=True).tolist()
        except ImportError:
            raise LocalEmbeddingError("Local embedding dependencies are unavailable; install the semantic extra.") from None
        except Exception:
            # Do not expose exception bodies; libraries may include private input.
            raise LocalEmbeddingError("Local embedding model failed; check the trusted local model files.") from None


def _unit_vectors(encode, texts):
    try:
        rows = [tuple(float(value) for value in row) for row in encode(texts)]
        if len(rows) != len(texts) or not rows or not rows[0]:
            raise ValueError
        dimension = len(rows[0])
        result = []
        for row in rows:
            if len(row) != dimension or not all(math.isfinite(value) for value in row):
                raise ValueError
            norm = math.hypot(*row)
            if not math.isfinite(norm) or norm == 0:
                raise ValueError
            result.append(tuple(value / norm for value in row))
        return result
    except LocalEmbeddingError:
        raise
    except Exception:
        raise ValueError("Unable to compute valid local embeddings.") from None


class SemanticEvidenceIndex:
    """Rank verbatim resume lines and configured questions by cosine similarity."""

    def __init__(self, candidates, answers, encode):
        self._encode = encode
        self._rows = []
        for section, lines in sorted(candidates.items()):
            if section.startswith("section_"):
                for index, line in enumerate(lines):
                    if line.strip():
                        self._rows.append(("resume", line, {
                            "section": section, "line_index": index, "text": line,
                        }))
        for question in sorted(answers):
            # Exclude unresolved/null/conflicting entries. Embed only questions,
            # never the answer values. Similarity cannot authorize answer reuse.
            evidence = resolve_answer(answers, question)
            if evidence is not None:
                self._rows.append(("answers", question, {
                    "source_question": question, "value": evidence.value,
                }))
        self._vectors = None

    def search(self, query):
        results = {"resume": [], "answers": []}
        if not self._rows:
            return results
        if self._vectors is None:
            self._vectors = _unit_vectors(self._encode, [text for _, text, _ in self._rows])
        vector, = _unit_vectors(self._encode, [query])
        if len(vector) != len(self._vectors[0]):
            raise ValueError("Local embedding dimensions changed.")
        ranked = sorted(enumerate(self._vectors), key=lambda item: (
            -math.fsum(a * b for a, b in zip(vector, item[1])), item[0],
        ))
        for position, row in ranked:
            score = min(1.0, math.fsum(a * b for a, b in zip(vector, row)))
            if score < MIN_SIMILARITY:
                break
            kind, _, source = self._rows[position]
            if len(results[kind]) < TOP_K:
                results[kind].append({**source, "similarity": round(score, 4),
                                      "match": "semantic_candidate"})
        return results
