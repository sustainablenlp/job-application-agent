# Job Application Agent

A one-click agent intended to simplify & streamline job applications by automating repetitive form filling and uploads. The current CLI includes managed GPT planning, local Playwright fixture execution, and read-only discovery and proposal generation for public application forms.

**Current scope:** No automated application submission.

## Quick start

Requires Python 3.12+, an OpenAI API key with Agents API access, and a local graphical browser environment.

1. Place your text-based PDF resume in `data/resume.pdf`.
2. Copy [examples/common_answers.json](examples/common_answers.json) to `data/answers.json` if you do not already have an answer bank. Replace the relevant nulls with strings, leave unknown answers null, and add exact question/answer pairs. Keep these files private.
3. Export `OPENAI_API_KEY` in your terminal and run:

```bash
make prepare-offline ARGS='https://jobs.example.com/application --resume data/resume.pdf --answers data/answers.json'
```

The Make target installs dependencies and Chromium. Set `OPENAI_AGENT_MODEL` to override the default managed planner model. Resume extraction is cached locally by PDF SHA-256; confirm reuse when the file is unchanged. An updated PDF or invalid cache triggers re-extraction.

## Workflow

See the [agent orchestration diagram](docs/architecture.md#agent-orchestration-overview) and [detailed execution flow](docs/architecture.md#detailed-execution-flow) for the complete workflow.

- Unknown required and eligible optional questions are asked locally; blank skips. New answers are candidates for reuse only after execution and review, and only saved with explicit `SAVE`.
- Each page has a fresh snapshot, managed plan, approval, execution and review.
- The managed planner receives opaque field/action references, not raw resume/answer values. Only `inspect_mapping` is a native managed function.
- Optional LLM semantic search runs in a separate no-tools session: preview the exact query and evidence text, authorize with `SEARCH`, then explicitly `USE <candidate ID>` or type an answer. Stored answer values stay local. No SentenceTransformer or embedding model is needed.
- The browser is isolated before automated actions. The agent never clicks final Submit or automates sign-in, CAPTCHA, or server-backed navigation.

## Public tool interface

Use [tools.py](tools.py) from the checkout or `job_application_agent.tools` as the canonical package API. Run `make run ARGS=tools` for the complete machine-readable catalog.

| Tool group | Capabilities | Owner |
| --- | --- | --- |
| Resume & answer evidence | Read/extract PDF, freshness/cache, load common answers, exact/curated lookup and keyword search; opt-in LLM semantic retrieval | Local + optional managed |
| Human input & memory | Confirm, detect new questions, ask, merge and explicitly save reviewed answers | Human + local |
| Browser | Launch Chromium, open/discover form, approved fill/select/check/attach and offline Next click | Local + human approval |
| Planning | Bind native mapping function and draft/validate each page | Managed Agents API + local |
| Network | HTTPS host/POST allowlists, read-only routing, offline isolation, manual transitions/handoff, diagnostics and upload receipt | Local + human authorization |

See [architecture and complete tool inventory](docs/architecture.md) for the detailed sequence, function names, trust boundaries, [LLM suitability audit](docs/architecture.md#7-llm-suitability-audit) and limitations. Model instructions, task templates and terminal prompts live in [prompts.py](job_application_agent/prompts.py).

## Optional controls

| Flag | Behavior |
| --- | --- |
| `--max-pages N` | Prepare up to 1–10 pages (default 1); stop early with FINISH. |
| `--auto-next` | With at least two pages, offer one explicit offline Next-button click after review; cannot be combined with online POST paths. |
| `--allow-post-path /exact/path` | Opt into restricted manual online transitions/handoff; repeat for exact same-host endpoints. Never automated submission. |
| `--upload-receipt PATH` | Optional explicit receipt contract for a permitted manual upload. |
| `--semantic-search` | Offer managed LLM evidence search for unanswered questions, with an exact input preview and per-query consent. |
| `--capture-feedback` | Optional private, value-free local feedback report after browser closure and separate confirmation. |

For a client-side multi-step form, for example:

```bash
make prepare-offline ARGS='https://jobs.example.com/application --resume data/resume.pdf --answers data/answers.json --max-pages 3 --auto-next'
```

Server-backed steps require manual navigation and explicit online authorization; offline Next is not a general-purpose click tool. Local attachment verification is not proof of server receipt.

To try LLM semantic search without opening a browser:

```bash
make run ARGS='applicant-evidence --resume data/resume.pdf --answers data/answers.json --semantic-search --query "Describe backend experience"'
```

Previewed resume excerpts and question labels may contain private information. Skip `SEARCH` if you do not wish to share them with OpenAI.

## Development

```bash
make tests                 # unit tests
make ci                    # unit, evaluation, and Chromium fixture regression checks
make run ARGS='tools'       # public catalog, no browser/API required
```

Research (GEPA, prompt experiments, evaluation data curation) is paused; existing regression checks remain. See [historical implementation and research reference](docs/legacy-reference.md) for prior commands and background. The current architecture does not depend on an optimization run.
