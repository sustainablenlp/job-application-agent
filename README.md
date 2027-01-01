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

Set `LANGSMITH_WORKSPACE_ID` to the workspace UUID from LangSmith Settings → General if the key is organization-scoped or workspace selection is ambiguous; `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com` for the EU service. The US endpoint and project above are defaults. `make telemetry-check` creates and closes a synthetic root and child spans (including cancellation) to verify actual ingestion and display nonempty schema-v2 inputs/outputs; no OpenAI key or browser is needed for that check. If the check fails, the sanitized error identifies the HTTP status or transport category where available (401: key/region, 403: workspace/write permission, connection/TLS: network). Never share API keys or raw SDK responses.

The optional `make agents-check` runs one real managed semantic search with synthetic evidence, using the configured model and required LangSmith telemetry; it incurs API usage but reads no applicant files and opens no browser. If the Agents API rejects a request, the error includes the failing operation and available allowlisted parameter/error code and request ID, not the raw response.

Open **http://127.0.0.1:8765**. The Make target installs dependencies and Playwright’s Chrome for Testing (Chromium).

### 1. Set up your Seed User Profile

**User Profile Indexing** is a local, cached process. Upload a text-based PDF resume and build your **Common application questions** bank:

- **Add question:** enter a question and its answer, then select **Confirm answer** on that row. Each confirmation is saved immediately; other unfinished rows are not confirmed.
- **Import JSON:** import [common answers JSON](examples/common_answers.json) as drafts. New and changed nonblank answers require individual confirmation. Identical confirmed answers and unrelated saved questions are retained.
- **Save unknown:** save a question with a blank answer for later resolution. Remove questions individually, or choose **Use empty answer bank** to start without common answers.
- Review and confirm any changed or stale nonblank answer individually, including after uploading a different resume. Starting or resuming requires a valid resume cache, an answer bank, no unsaved edits in the dashboard, and no unconfirmed or stale nonblank answers.

The Seed User Profile consists of the PDF, resume evidence cache keyed by PDF SHA-256, and canonical answer JSON under ignored `data/local-ui/`. Cache schema v4 includes verbatim header/unsectioned text and PDF hyperlink targets (including LinkedIn profile URIs); links are extracted locally, never opened, and equivalent LinkedIn host/trailing-slash variants are deduplicated. **Existing installations:** upload the same resume PDF again if the dashboard reports “Cache refresh needed” to rebuild the old cache without replacing confirmed Q&A. Do not commit applicant data.

### 2. Configure and prepare an application

Enter a job application URL, and optionally its company and job title. Expand **Workflow settings**:

| Setting | Dashboard default | Behavior |
| --- | --- | --- |
| LLM model | `gpt-6-luna` | Select from the authenticated [OpenAI Models API](https://developers.openai.com/api/reference/resources/models/methods/list) catalog. **Refresh models** reloads it; a [documented Agents API](https://developers.openai.com/api/docs/guides/agents-api/configuration#choose-a-model) fallback is available if listing fails. |
| Browser | Chrome for Testing | Playwright-managed, version-pinned automation; choose installed Google Chrome for compatibility checks. Hover over the info icon for the trade-offs. |
| Maximum pages | 7 | Configurable from 1 to 10; finish earlier when ready. |
| Offer LLM semantic search (per-search consent) | On | Each search is separately authorized; turning this off keeps question resolution local. |
| Offer offline Next-button automation | Off | Leave off for the recommended approval-gated **Agent: Save and Continue** and manual online alternatives. Turn on only to restrict Next automation to offline client-side navigation. |
| Explicit manual online POST paths | Empty | Optional preconfigured exact endpoints for manual transitions and final handoff; you can also configure transition-only paths after page review. Mutually exclusive with offline Next automation. |

The account model catalog may include models incompatible with managed Agents sessions. The API reports incompatibility; the app does not silently switch models. `OPENAI_AGENT_MODEL` can override the initial default. The selected model drives both managed planning and authorized semantic search and is saved with the attempt.

Both choices use a fresh isolated Playwright browser context, not your existing browser profile. Google Chrome must already be installed locally; if it cannot launch, the run stops with guidance rather than silently falling back. The browser choice is saved in the attempt history. The existing `PLAYWRIGHT_CHROMIUM_EXECUTABLE` test override applies only to Chrome for Testing.

Select **Start application**, then **Prepare & open browser** when prompted. Choose **Reuse cache** for unchanged resume evidence or refresh extraction. Handle sign-in and initial navigation manually. Choose server-backed searchable dropdowns (e.g. the Workday phone country code) manually while the browser is online, then select **Continue**. Choose **Answer questions** when prompted to resolve unfamiliar controls.

Semantic search is the default resolution path for every supported question without an exact, previously confirmed Q&A match. Resume-derived contact fields and curated aliases are evidence, not automatically accepted answers. The resume upload itself remains a local file mapping.

- **Authorize semantic search** (recommended): review the current question and exact outbound evidence preview. The selected LLM searches cached resume text, extracted contact URLs (including PDF hyperlinks), and all eligible saved Q&A together.
- **Answer found:** review the proposed answer, cited sources, and qualitative confidence (medium/high; older responses may be unrated). Click **Use suggested answer**, enter an edited or independent answer and click **Confirm question answer**, or skip.
- **No sufficiently supported answer found** (low confidence or conflicting evidence): enter your own verified answer and click **Confirm question answer**, or skip. Low-confidence candidate text is not selectable as a proposed answer.
- **Answer directly:** decline the search and enter/confirm an answer locally; no semantic-search request is made for that question. The option to turn off semantic search remains available.
- Only explicit human adjudication of a valid, reusable answer updates **Common application questions** and the Seed User Profile immediately, before the next question or page approval. The current question, answer and source are displayed; blank, unselected, conflicting, sensitive and application-specific answers are not cached. Confidence is a model-estimated qualitative rating, not a calibrated probability.

#### Review and revise the agent draft

Review the proposed page actions, exact field labels, resolved Q&A and any manual searchable selectors.

1. If a proposed action is wrong, enter written feedback in **Feedback on draft**, for example: `GitHub link is wrong, should be https://github.com/my-profile instead` or `Skip GitHub URL`.
2. Select **Revise draft**. The local resolver handles one supported, uniquely identified field at a time; ambiguous feedback prompts you for the field ID or exact question and replacement value.
3. Inspect the proposed change. Select **Confirm correction** to apply it (and cache a reusable replacement immediately), **Keep current draft** to discard it, or **Cancel** to stop. A skip removes the action from the new plan but does not delete an already confirmed answer from your profile.
4. Review the newly generated draft. You may revise it again (up to ten confirmed revisions per page), or select **Approve offline actions** to authorize execution. Confirming a correction is not approval to fill the form.

Raw feedback and corrected values are not sent to the reference-only managed planner or LangSmith; a later semantic search may include saved values only after its separate evidence-preview consent.

The executor checks approved controls for actionability before filling; a changed, uneditable or timed-out control stops with its local field ID/label and a sanitized reason, not raw Playwright logs. Workday select-input search boxes and other composite selectors are not treated as final text values; select their actual options yourself. After the agent verifies the local form controls, inspect the actual form in the application browser and select **Reviewed in browser**. Browser review is independent of saving confirmed reusable answers.

### 3. Reuse, resume and track

The **Common application questions** table displays the latest saved profile, with recent updates first and an update timestamp. It refreshes automatically (approximately every 1.2 seconds). Each eligible question/answer is saved immediately at confirmation, even while the next question is being asked and before plan approval or browser execution. The canonical `answers.json` bank is updated, then the existing SQLite/PostgreSQL `common_answers` table is synchronized before the next prompt; the file and database writes are separate operations, not a single cross-store transaction. Later consented searches, including on the same page, include the latest bank alongside the cached resume. Deterministic mapping for the current run still uses its initial bank. Confirmed reusable answers survive a later cancellation or execution failure, including on the current page; conflicting newly learned values are withdrawn and pre-run confirmed answers are preserved. Sensitive, nonportable and application-specific answers are not automatically added. A conflicting pre-run saved answer is not overwritten by a draft correction; edit and confirm that saved row in the profile after the attempt if it should change for future jobs.

After **Reviewed in browser**, the agent offers a page-navigation decision before you click anything in the application browser (unless the page limit has been reached):

1. **Recommended for Workday and other server-backed forms:** select **Agent: Save and Continue**. The agent finds one supported visible Next/Save and Continue button in the reviewed form, then previews the exact target and network warning. Select **Approve agent click & online save**. No endpoint configuration or click in the application browser is required.
2. The local executor rechecks the approved form and button before and after enabling native HTTP(S), clicks once, waits up to approximately 20 seconds for a stable distinct complete form, and restores offline mode before verifying and preparing it. You do not need to select Next page is visible. If the reviewed page stays unchanged or no unique supported button is found, the agent offers navigation recovery without replaying a plan or click. Unsafe or unverified changed forms stop for reconciliation.
3. **Manual online fallback:** select **Manual online navigation**, then **Authorize normal browser networking**. Manually click Save and Continue (not Submit) after networking is enabled; wait for the next page, select any needed server-backed searchable dropdown options, then choose **Next page is visible** or **Navigation failed / check page**. Either choice re-isolates before discovery.
4. **Restricted alternative:** choose **Configure restricted online navigation**. Select verified exact POST endpoints or discover them offline, then separately select **Authorize manual online**. Restrictive routing can still cause Workday errors.
5. **Client-side alternative:** choose **Navigate offline**. No networking is enabled even if POST paths were configured. **Finish preparation** and **Cancel** remain available.

**Workday experience and resume pages:** Before field planning, the agent discovers supported Work Experience, Education, Languages and Skills sections. Review the proposed resume-record identities (default semantic search, with separate search consent) in the **Confirm entries & add missing rows** prompt; edit the list to match the actual on-page row order, or skip. It reuses existing rows and clicks only each uniquely scoped, non-submit Add button needed to create a missing row while offline. Each new row must be rediscovered and verified before another click. Questions on repeated rows include their confirmed record identity, so answers for different employers, schools, languages and skills cannot be confused. All supported field values still require the normal answer and draft reviews. Custom searchable selectors, ambiguous sections and unsupported widgets may still require manual selection.

The **Resume upload consent** prompt separately offers to attach the cached PDF to a uniquely identified Workday Resume/CV drop zone, including a hidden native file input (not the cover-letter drop zone). If approved, Playwright attaches `resume.pdf` during a bounded native HTTP(S) networking window, then returns to offline mode. The site may transmit the file and autosave immediately. A stable visible filename listing is evidence of attachment, not cryptographic proof of server receipt; the agent does not re-upload an existing attachment, retry an unverified upload, or submit the application.

Normal browser networking permits the site's native HTTP(S) methods, query strings, redirects and other origins; applicant information and attachments may transmit or autosave immediately. WebSocket and service-worker blocking remain active. Every agent click or manual online transition requires fresh explicit consent. During agent-controlled navigation, only the deterministic approved click and local structural verification are permitted; there is no LLM planning, field writing, final Submit or automatic retry while online. Supported labels are Next, Next step, Save and Continue, or Save & Continue on native non-submit buttons; a Workday submit-type button is additionally eligible only with the known next-button marker and exact intermediate save label. Ambiguous, disabled, changed or final submission controls are not clicked. Manual mode stays human-only. The HTTP guard and offline mode are restored on success, cancellation or exception; already transmitted data cannot be undone. Neither mode verifies upload receipts or changes the separate final handoff. Login, CAPTCHA/MFA, unsupported controls and final submission still require manual interaction.

**Guided endpoint discovery (when you do not know what to enter):**

1. Choose **Discover endpoints (offline)**. While the browser is still isolated, manually click Save and Continue once, never Submit. The expected network error does not mean the application has stopped.
2. Choose **Navigation failed / check page** if the form has not advanced. If the same reviewed page is still visible, the agent automatically presents any eligible attempted POST paths in a checklist. Nothing has been sent by the discovery attempt.
3. Check only the observed endpoints you can verify, then choose **Review selected endpoints**. Previous proposed paths, if any, are also listed and are not preselected. Review the exact host and selected paths, and separately select **Authorize manual online** before retrying Save and Continue.
4. If no eligible requests were observed, stay at the recovery prompt. Choose **Agent: Save and Continue** or **Manual online navigation** for fresh consent, use **Enter verified paths manually**, inspect the browser Network panel, retry offline observation, or finish/cancel. Some sites do not issue requests while offline or require unsupported query-bearing paths, methods or origins; never guess. If a path cannot be verified, reconcile manually before resuming.

A repeated reviewed step stays in the same browser at **Navigation recovery** without replaying a plan. The candidate list is local, unverified, and based on the last manual attempt, not an automatically approved allowlist.

In restricted online mode, the temporary allowlist can be reviewed/reused within the current attempt only, is not persisted, and does not enable final handoff. Same-host GET/HEAD and exact query-free authorized POST paths only; no redirects/retries. No automatic save/Next click in manual mode. After three unsuccessful recovery attempts, choose **Finish preparation** (only reviewed pages count) or **Cancel**. Unsafe/incomplete discovery, closed tabs and origin changes still stop safely.

For separately preconfigured final online handoff, select **Authorize manual online** only after reviewing its exact permitted paths, then review and submit the form yourself. **Mark submitted** in the Application tracker only after actually submitting. Preparing or attaching a PDF locally does not prove submission or upload to a server.

For a stopped, interrupted or cancelled attempt, select **Resume** on its existing tracker record. The agent reuses its saved model, browser and workflow settings, opens a fresh browser and starts a new trace while retaining prior attempt history. Legacy records use offline-only defaults and the configured default model and Chrome for Testing when those settings were not recorded. Sign in, reconcile any earlier persisted actions or submission, and navigate to the current form manually. Previous DOM, unapproved answers and approvals are not replayed; offline-only changes may need to be re-entered. If a searchable selector needs online options, choose the actual dropdown option before **Continue** on resume. Eligible answers already explicitly confirmed are retained automatically, even if offline execution did not succeed.

SQLite works out of the box. [Optional local PostgreSQL setup, data model and dashboard architecture](docs/architecture.md#9-local-dashboard-and-persistence) describe the ledger and run-history store and refresh policy.

### CLI alternative

Place your PDF and JSON answer bank in the ignored `data/` directory.

```bash
make prepare-offline ARGS='https://jobs.example.com/application --resume data/resume.pdf --answers data/answers.json'
```

Set `OPENAI_AGENT_MODEL` to override the default managed model or pass `--model` for a CLI invocation. The CLI also defaults to Chrome for Testing; pass `--browser chrome` to use locally installed Google Chrome. Both interfaces use the same agent, tools and resume cache logic, including required LangSmith traces. At plan approval, type `REVISE` and your feedback (or `REVISE <feedback>`), then `APPLY`, `BACK` or `CANCEL`; a revised plan still needs `APPROVE`. The CLI retains a one-page default and now offers semantic search by default (use `--no-semantic-search` to opt out) and uses the supplied local answer JSON directly; the per-row dashboard review gate applies to the dashboard.

## Required telemetry and observability

LangSmith is mandatory for live application preparation, dashboard startup, and live managed/browser CLI commands. There is no opt-out switch or silent untraced fallback.

**Trace schema v2:** every span has a descriptive `purpose` and `schema_version` in Inputs, plus a `result_description`, `outcome`, `duration_ms` and operation-specific fields in Outputs. See the [full schema reference and example traces](docs/architecture.md#observability-schema-v2).

| What to inspect | LangSmith span and useful fields |
| --- | --- |
| Cache reuse and common answers | `resume_read.cache_status`, `cache_action`, `answer_load.saved_answer_count` |
| Form discovery and planning | `discovery.field_count`, `manual_selector_count`, `planning.fill_count`, `unresolved_required_count` |
| Direct answer vs. semantic search | `human_resolution.direct_answer_count`, `semantic_answer_count`, `semantic_search.authorized`, source and match counts, qualitative confidence and found/no-match status |
| Managed Agents API HTTP failure | `managed_turn.session_acknowledged`, `http_status`, `api_operation`, allowlisted `api_error_code` and `api_error_parameter` |
| Browser actionability or verification failure | `execution.phase`, `preflight_passed_count`, `applied_action_count`, `failure_reason`; child `verification.verified_control_count` |
| Page navigation / repeated page | `discovery.discovery_status`, `navigation.decision`, `network_mode`, `online_authorized`, `selected_post_path_count`, `authorized_post_path_count`, `transition_response`, `retry_count` |
| Live Q&A snapshot | `answer_memory.profile_changed`, `saved_answer_count`, `changed_entry_count` |

Here, dotted notation identifies a span and its field; the actual Inputs and Outputs are flat objects. Only information known at that stage is emitted.

To check a trace:

1. Run `make telemetry-check`; open the new trace ID in your configured LangSmith project. Its synthetic root has `schema_version: 2` and `nested_writes_verified: true` on success, with a cancelled approval child to test the hierarchy.
2. Start or resume an application. Copy the new LangSmith trace ID from the workspace, CLI or tracker, then expand the relevant page and child spans in LangSmith.
3. For a stopped attempt, inspect the deepest failed span and its safe diagnostics before reconciling the actual browser/application state. A repeated snapshot (`not_completed`) offers recovery; declined semantic search is also `not_completed` and does not itself fail the application. Acknowledging navigation does not prove a new page.

The richer schema applies to **new traces only**; previously recorded runs are not rewritten. Values exported are fixed descriptions, allowlisted enums, counts and flags (known model IDs only; others are `other`). No resume text, questions/answers, URLs, prompts, DOM/labels, screenshots, session IDs, raw model outputs, API keys or exception text is sent. These structural diagnostics are not proof of submission.

Missing credentials or an ingestion failure stops the live workflow at the next trace checkpoint. Previously authorized actions may persist. Synthetic CI/evaluation, local-only evidence review, catalog/help and recovery diagnostics need no LangSmith account. See [telemetry architecture and verification](docs/architecture.md#10-required-langsmith-telemetry) for details.

## Workflow

See the [canonical agent orchestration diagram](docs/architecture.md#agent-orchestration-overview) and its [node](docs/architecture.md#node-accounting-a-k) / [edge](docs/architecture.md#edge-accounting-all-10-directed-edges) classifications (LLM/agent decision, tool call, stopping criteria), [detailed execution flow](docs/architecture.md#detailed-execution-flow), and [local dashboard architecture](docs/architecture.md#9-local-dashboard-and-persistence). Both UI and CLI call `tools.prepare_application`.

- Form discovery and mapping are fresh for every application page; they use the Seed User Profile, not a cached employer form. Exact, previously confirmed answers can be reused; other required and eligible optional questions default to consented semantic search followed by human review; blank skips. New, explicitly confirmed answers are eligible for immediate local caching; contradictory, sensitive and application-specific answers remain excluded.
- Each page has a fresh snapshot and managed plan, **APPROVE** before execution, and **REVIEWED** after verifying the actual form in Chromium. Written draft feedback can revise one supported field at a time; preview and confirm the correction, then approve the new draft independently.
- The managed planner receives opaque field/action references, not raw resume/answer values. Only `inspect_mapping` is a native managed function.
- Default LLM semantic search for unresolved questions runs in a separate no-tools session: preview the exact query, eligible resume excerpts, header text, contact links and saved Q&A **including answer values**, authorize with `SEARCH`, then review jointly retrieved evidence and any source-cited combined draft. The current application question, matching saved Q&A pairs, cached resume excerpts, and any source-cited proposed answer are shown locally. Review the qualitative confidence and explicitly `USE draft`, `USE <candidate ID>` or type an answer (low-confidence/no-match results require direct human input or skip). Choose **Answer directly** in the dashboard (or type `ANSWER` or press Enter at the CLI consent prompt) to decline the search and enter a local answer instead. Declining sends nothing to semantic search; blank at the subsequent answer prompt skips the question. Both paths display the selected question/answer pair and source in local activity; the complete set of resolved questions and answers for the current page is shown again at page approval, including any plan-skipped answers. No SentenceTransformer or embedding model is needed.
- The browser is isolated before automated actions. The agent never clicks final Submit or automates sign-in, CAPTCHA, or server-backed navigation.

## Public tool interface

Use [tools.py](tools.py) from the checkout or `job_application_agent.tools` as the canonical package API. Run `make tools` (or `make run ARGS=tools`) for the complete machine-readable catalog, including each tool’s actual input and output JSON Schemas. No browser or API credentials are needed.

| Tool group | Capabilities | Owner |
| --- | --- | --- |
| Resume & answer evidence | Read/extract PDF, freshness/cache, load common answers, exact/curated lookup and keyword search; default consent-gated LLM semantic retrieval | Local + authorized managed |
| Human input & memory | Confirm, detect new questions, ask, resolve written corrections locally, merge and cache explicitly confirmed reusable answers | Human + local |
| Browser | `launch_chromium`, `open_application`, `snapshot_form`: launch and discover | Local + human |
| Form execution | `execute_approved_plan`: approved Playwright fill/select/check/attach and verification; `click_next_offline` for reviewed navigation | Local + human approval |
| Planning | Bind native mapping function and draft/validate each page | Managed Agents API + local |
| Network | HTTPS host/POST allowlists, read-only routing, offline isolation, manual transitions/handoff, diagnostics and upload receipt | Local + human authorization |

Form filling and ordinary offline resume attachment are actions within one public tool, `execute_approved_plan`. A recognized Workday Resume/CV drop zone uses a separately consented local attachment step before planning; Playwright selects the cached PDF via `locator.set_input_files()`. Final submission remains manual. See the [action-to-Playwright mapping and execution diagram](docs/architecture.md#form-filling-and-file-attachment-tool).

### Typed tool contracts

All 41 public application tools have Pydantic `BaseModel` input and output contracts (including `RootModel` for primitive and collection results), validated when invoked. [tool_contracts.py](job_application_agent/tool_contracts.py) provides the shared `application_tool` decorator/registry; [tools.py](job_application_agent/tools.py) binds each handler to its contract. Native Agents API function definitions are generated from the same input models, and returned results are validated before being sent back to the agent. Managed plan and semantic-search responses also have Pydantic structural validators and retain the existing local reference and approval checks.

Only `inspect_mapping` is registered with the managed model; all other tools retain their local/human boundaries. Live Python objects (browser handles, callbacks, clients, and approved snapshots) remain trusted local context, not model arguments. Explicitly marked opaque local handle results are not JSON wire payloads.

The execution schemas are **not** LangSmith schemas. Trace metadata has its own Pydantic input/output contracts in [telemetry_schema.py](job_application_agent/telemetry_schema.py). Raw tool arguments and responses are never automatically forwarded to telemetry. See [typed contracts and managed invocation](docs/architecture.md#typed-tool-contracts-and-managed-invocation).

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

Server-backed steps require explicit online authorization. After REVIEWED, choose `AGENT NEXT` then separately `CLICK ONLINE NEXT` to authorize the exact displayed intermediate Next/Save and Continue button and native HTTP(S) networking. The agent clicks once and verifies the next form after re-isolation. For manual fallback, choose `MANUAL ONLINE` then separately `CONNECT` and manually click Save and Continue, never Submit. No endpoint entry is required; applicant data may be transmitted immediately. For the restricted alternative, choose `ONLINE`; if no verified paths are known, choose `DISCOVER`, manually click Next while offline, and respond `CHECK` if it fails. If candidates were observed, choose their displayed IDs (e.g. `SELECT p01 p02`); `EDIT PATHS` permits manual entry. Review selected exact paths and separately `TRANSMIT` before clicking Save and Continue online, or choose `NEXT` for offline navigation. Use `CONTINUE` once the next form is visible or `CHECK` if navigation fails; both return to isolated discovery. On repeated pages choose `AGENT NEXT`, `MANUAL ONLINE`, `RETRY` (offline), `ONLINE`, `FINISH` or `CANCEL`. With offline Next enabled, online navigation modes are unavailable. Offline Next is not a general-purpose click tool. Local attachment verification is not proof of server receipt.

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
make tools                  # public input/output schemas, no browser/API required
```

Research (GEPA, prompt experiments, evaluation data curation) is paused; existing regression checks remain. See [historical implementation and research reference](docs/legacy-reference.md) for prior commands and background. The current architecture does not depend on an optimization run.
