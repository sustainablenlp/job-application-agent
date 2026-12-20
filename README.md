# Job Application Agent

A local-first application preparation agent: OpenAI Agents API plans actions; Python and Playwright Chromium handle private evidence, human input, and browser execution. **No automated application submission.**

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

```mermaid
flowchart TD
    A[Resume PDF + common answers] --> B[Local evidence and resume freshness check]
    B --> C[Human sign-in: START / CONTINUE]
    C --> D[Isolate browser and discover form]
    D --> E[Match private evidence]
    E --> F[Human resolves new questions if needed]
    F --> G[Managed Agents API: opaque mapping references]
    G --> H[Validate plan locally]
    H --> I{APPROVE?}
    I -->|Yes| J[Offline Playwright fill / select / check / attach]
    I -->|Cancel| X[Stop]
    J --> K[Verify controls; human REVIEWED]
    K --> L{More pages?}
    L -->|NEXT| M[Manual navigation or approved offline Next click]
    M --> D
    L -->|FINISH or limit| N[Offer SAVE for reusable answers]
    N --> O[Finish offline or separately authorized manual handoff]
```

- Unknown required and eligible optional questions are asked locally; blank skips. New answers are candidates for reuse only after execution and review, and only saved with explicit `SAVE`.
- Each page has a fresh snapshot, managed plan, approval, execution and review.
- The managed planner receives field metadata and opaque references, not raw resume/answer values. Only `inspect_mapping` is a native managed function.
- The browser is isolated before automated actions. The agent never clicks final Submit or automates sign-in, CAPTCHA, or server-backed navigation.

## Public tool interface

Use [tools.py](tools.py) from the checkout or `job_application_agent.tools` as the canonical package API. Run `make run ARGS=tools` for the complete machine-readable catalog.

| Tool group | Capabilities | Owner |
| --- | --- | --- |
| Resume & answer evidence | Read/extract PDF, freshness/cache, load common answers, exact/curated lookup, local search and mapping | Local |
| Human input & memory | Confirm, detect new questions, ask, merge and explicitly save reviewed answers | Human + local |
| Browser | Launch Chromium, open/discover form, approved fill/select/check/attach and offline Next click | Local + human approval |
| Planning | Bind native mapping function and draft/validate each page | Managed Agents API + local |
| Network | HTTPS host/POST allowlists, read-only routing, offline isolation, manual transitions/handoff, diagnostics and upload receipt | Local + human authorization |

See [architecture and complete tool inventory](docs/architecture.md) for the detailed sequence, function names, trust boundaries and limitations.

## Optional controls

| Flag | Behavior |
| --- | --- |
| `--max-pages N` | Prepare up to 1–10 pages (default 1); stop early with FINISH. |
| `--auto-next` | With at least two pages, offer one explicit offline Next-button click after review; cannot be combined with online POST paths. |
| `--allow-post-path /exact/path` | Opt into restricted manual online transitions/handoff; repeat for exact same-host endpoints. Never automated submission. |
| `--upload-receipt PATH` | Optional explicit receipt contract for a permitted manual upload. |
| `--embedding-model PATH` | Trusted local model directory: semantic suggestions for human review, never automatic answers. |
| `--capture-feedback` | Optional private, value-free local feedback report after browser closure and separate confirmation. |

For a client-side multi-step form, for example:

```bash
make prepare-offline ARGS='https://jobs.example.com/application --resume data/resume.pdf --answers data/answers.json --max-pages 3 --auto-next'
```

Server-backed steps require manual navigation and explicit online authorization; offline Next is not a general-purpose click tool. Local attachment verification is not proof of server receipt.

## Development

```bash
make tests                 # unit tests
make ci                    # unit, evaluation, and Chromium fixture regression checks
make run ARGS='tools'       # public catalog, no browser/API required
```

Research (GEPA, prompt experiments, evaluation data curation) is paused; existing regression checks remain. See [historical implementation and research reference](docs/legacy-reference.md) for prior commands and background. The current architecture does not depend on an optimization run.
