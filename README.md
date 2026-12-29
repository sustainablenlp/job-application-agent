# Job Application Agent

A one-click agent intended to simplify & streamline job applications by automating repetitive form filling and uploads. The current CLI includes managed GPT planning, local Playwright fixture execution, and read-only discovery and proposal generation for public application forms.

**Current scope:** No automated application submission.

## Quick start — local dashboard

Requires macOS or Linux, Python 3.12+, an OpenAI API key with Agents API access, **a LangSmith API key**, and a graphical browser environment.

Create a [LangSmith](https://smith.langchain.com/) API key in your workspace settings. Export your keys in the terminal (never commit them):

```bash
export OPENAI_API_KEY="your-openai-key"
export LANGSMITH_API_KEY="your-langsmith-key"
export LANGSMITH_PROJECT="job-application-agent"
make telemetry-check
make agents-check
make ui
```

Set `LANGSMITH_WORKSPACE_ID` to the workspace UUID from LangSmith Settings → General if the key is organization-scoped or workspace selection is ambiguous; `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com` for the EU service. The US endpoint and project above are defaults. `make telemetry-check` creates and closes a synthetic root and child spans (including cancellation) to verify actual ingestion; no OpenAI key or browser is needed for that check. If the check fails, the sanitized error identifies the HTTP status or transport category where available (401: key/region, 403: workspace/write permission, connection/TLS: network). Never share API keys or raw SDK responses.

The optional `make agents-check` runs one real managed semantic search with synthetic evidence, using the configured model and required LangSmith telemetry; it incurs API usage but reads no applicant files and opens no browser. If the Agents API rejects a request, the error includes the failing operation and available allowlisted parameter/error code and request ID, not the raw response.

Open **http://127.0.0.1:8765**. The Make target installs dependencies and Chromium.

1. **User Profile Indexing:** Upload your text-based PDF resume. Import [common answers JSON](examples/common_answers.json) as drafts or add questions manually. Use **Confirm answer** on each individual nonblank row (or **Save unknown** for a blank answer). Imports merge with the saved bank; changed imported answers require review, and unrelated or identical confirmed entries are retained. You can also choose **Use empty answer bank**. Start/resume is available once the resume and all nonblank answers are confirmed.
2. Enter a job application URL (optionally company and job title). Start the agent, answer unfamiliar questions, approve each proposed page plan and review the actual filled form in Chromium.
3. For a permitted online handoff, explicitly authorize exact POST paths, review the application and submit it yourself. Mark it submitted in the tracker only after you have actually submitted. Repeat with the next job URL.

User Profile Indexing builds the **Seed User Profile**: reusable resume evidence and confirmed common answers, cached under ignored `data/local-ui/` and reused across jobs. The resume extraction cache is keyed by PDF SHA-256; the confirmed common-answer bank is persisted separately. A changed PDF invalidates saved-answer review stamps. After a page is executed and reviewed, eligible user-entered and explicitly confirmed semantic answers are cached immediately after each verified page receives REVIEWED, before navigation or finish. The Common application questions table automatically displays the latest confirmed snapshot (newest updates first), even while a run is active; later consented semantic searches include the newly cached answers. Previously reviewed pages survive a stopped attempt, while later conflicting reviewed answers withdraw newly learned entries rather than overwriting the pre-run bank. Existing conflicting answers, sensitive and application-specific questions are not automatically overwritten or added. The tracker distinguishes prepared and handoff attempts from user-reported submissions.

In **Workflow settings**, the dashboard defaults to **gpt-6-luna**, **7 maximum pages**, and offering LLM semantic search (consent is still required per search). The LLM dropdown loads all model IDs returned by the authenticated [OpenAI Models API](https://developers.openai.com/api/reference/resources/models/methods/list), with an explicit refresh action and a [documented Agents API](https://developers.openai.com/api/docs/guides/agents-api/configuration#choose-a-model) fallback if the catalog is unavailable. Some account models may not support Agents sessions; incompatibility is reported by the API rather than silently switching models. The same model is used for managed planning and semantic search throughout that application attempt. If `OPENAI_AGENT_MODEL` is set, it supplies the initial default, which you can override per application. The selected model is stored with each attempt and shown in the tracker. **Resume** on a stopped, interrupted or cancelled application reuses its ledger record and saved settings, including the model (legacy records use offline-only defaults and the configured default model if no model was recorded), records a new trace alongside previous runs, and starts a fresh browser. Sign in, check for any changes/submission that may have persisted, and navigate to the current saved form before continuing. Previous DOM snapshots, unapproved answers and approvals are not replayed; offline-only changes may need to be re-entered. No automatic retry or submission is performed.

SQLite works out of the box. [Optional local PostgreSQL setup, data model and dashboard architecture](docs/architecture.md#9-local-dashboard-and-persistence) describe the ledger and run-history store and refresh policy.

### CLI alternative

Place your PDF and JSON answer bank in the ignored `data/` directory.

```bash
make prepare-offline ARGS='https://jobs.example.com/application --resume data/resume.pdf --answers data/answers.json'
```

Set `OPENAI_AGENT_MODEL` to override the default managed model or pass `--model` for a CLI invocation. Both interfaces use the same agent, tools and resume cache logic, including required LangSmith traces.

## Required telemetry and observability

LangSmith is mandatory for live application preparation, dashboard startup, and live managed/browser CLI commands. There is no opt-out switch or silent untraced fallback. Open the configured project in LangSmith and locate the trace ID shown in each application's activity log or CLI; the trace tree includes page-level discovery, evidence resolution, managed turns/tools, approvals, execution, verification, navigation and handoff latency/outcome. Only fixed operation names, random trace/span IDs, timing and generic outcomes are sent—not resumes, answers, URLs, prompts, DOM, screenshots, raw model outputs, API keys or error details.

Missing credentials or an ingestion failure stops the live workflow at the next trace checkpoint. Previously authorized actions may persist. Synthetic CI/evaluation, local-only evidence review, catalog/help and recovery diagnostics need no LangSmith account. See [telemetry architecture and verification](docs/architecture.md#10-required-langsmith-telemetry) for details.

## Workflow

See the [canonical agent orchestration diagram](docs/architecture.md#agent-orchestration-overview) and its [node](docs/architecture.md#node-accounting-a-k) / [edge](docs/architecture.md#edge-accounting-all-10-directed-edges) classifications (LLM/agent decision, tool call, stopping criteria), [detailed execution flow](docs/architecture.md#detailed-execution-flow), and [local dashboard architecture](docs/architecture.md#9-local-dashboard-and-persistence). Both UI and CLI call `tools.prepare_application`.

- Form discovery and mapping are fresh for every application page; they use the Seed User Profile, not a cached employer form. Unknown required and eligible optional questions are asked locally; blank skips. New answers are eligible for automatic local caching only after execution and review; contradictory, sensitive and application-specific answers remain excluded.
- Each page has a fresh snapshot and managed plan, **APPROVE** before execution, and **REVIEWED** after verifying the actual form in Chromium.
- The managed planner receives opaque field/action references, not raw resume/answer values. Only `inspect_mapping` is a native managed function.
- Optional LLM semantic search runs in a separate no-tools session: preview the exact query, eligible resume excerpts and saved Q&A **including answer values**, authorize with `SEARCH`, then review jointly retrieved evidence and any source-cited combined draft. The current application question, matching saved Q&A pairs, cached resume excerpts, and any source-cited proposed answer are shown locally. Explicitly `USE draft`, `USE <candidate ID>` or type an answer. Choose **Answer directly** in the dashboard (or type `ANSWER` or press Enter at the CLI consent prompt) to decline the search and enter a local answer instead. Declining sends nothing to semantic search; blank at the subsequent answer prompt skips the question. Both paths display the selected question/answer pair and source in local activity; the complete set of resolved questions and answers for the current page is shown again at page approval, including any plan-skipped answers. No SentenceTransformer or embedding model is needed.
- The browser is isolated before automated actions. The agent never clicks final Submit or automates sign-in, CAPTCHA, or server-backed navigation.

## Public tool interface

Use [tools.py](tools.py) from the checkout or `job_application_agent.tools` as the canonical package API. Run `make run ARGS=tools` for the complete machine-readable catalog.

| Tool group | Capabilities | Owner |
| --- | --- | --- |
| Resume & answer evidence | Read/extract PDF, freshness/cache, load common answers, exact/curated lookup and keyword search; opt-in LLM semantic retrieval | Local + optional managed |
| Human input & memory | Confirm, detect new questions, ask, merge and cache reviewed reusable answers | Human + local |
| Browser | `launch_chromium`, `open_application`, `snapshot_form`: launch and discover | Local + human |
| Form execution | `execute_approved_plan`: approved Playwright fill/select/check/attach and verification; `click_next_offline` for reviewed navigation | Local + human approval |
| Planning | Bind native mapping function and draft/validate each page | Managed Agents API + local |
| Network | HTTPS host/POST allowlists, read-only routing, offline isolation, manual transitions/handoff, diagnostics and upload receipt | Local + human authorization |

Form filling and resume attachment are actions within one public tool, `execute_approved_plan`. Playwright selects the PDF locally via `locator.set_input_files()`; server upload and final submission are separate human-controlled online actions. See the [action-to-Playwright mapping and execution diagram](docs/architecture.md#form-filling-and-file-attachment-tool).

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

Previewed resume excerpts, question labels and saved answer text may contain private information. Choose `ANSWER` or press Enter instead of `SEARCH` if you do not wish to share them with OpenAI.

## Development

```bash
make telemetry-check       # mandatory LangSmith connectivity check for live runs
make tests                 # unit + loopback HTTP tests (mocked telemetry)
make ci                    # unit, evaluation, and Chromium fixture regression checks
make tests-postgres        # optional; requires JOB_AGENT_TEST_DATABASE_URL
make run ARGS='tools'       # public catalog, no browser/API required
```

Research (GEPA, prompt experiments, evaluation data curation) is paused; existing regression checks remain. See [historical implementation and research reference](docs/legacy-reference.md) for prior commands and background. The current architecture does not depend on an optimization run.
