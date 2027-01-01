# Session progress

## Semantic-first answer adjudication — Jan 1, 2027

PR #33: resume cache schema v4 preserves unsectioned/header lines and extracts PDF URI hyperlink targets locally; printed scheme-less LinkedIn profile URLs are supported and equivalent host/trailing-slash variants are deduplicated. The default UI and application CLI route non-exact supported questions through jointly searched resume/contact and current eligible Q&A evidence, with separate SEARCH consent. Exact confirmed answers remain reusable. Typed search results report found/no-match plus qualitative confidence, and conflicts/low confidence require direct input or skip. Human acceptance or direct confirmation precedes immediate reusable Q&A persistence; suggestions never write the bank automatically. The dashboard offers an explicit Use suggested answer button and confirmed manual input. Existing v3 caches require reindexing (upload the same PDF again in the UI). No external links are fetched.


## Latest state — Dec 30, 2026

The default page-navigation decision now offers **Agent: Save and Continue** (CLI AGENT NEXT), followed by a separate nonce-bound CLICK ONLINE NEXT approval of the exact locally detected intermediate button and native HTTP(S) network consequences. The new human+local `click_next_online` tool uses a Pydantic `NextNavigationResult` and deterministic Playwright control checks, not managed model selectors. It isolates before preview, rechecks the reviewed form and original unique DOM element before and after reconnection, clicks exactly once, waits for a stable distinct form, and restores offline mode before verification and further planning. No automatic Submit, retry, field writes, receipt verification or planning while online; native HTTP may transmit/autosave data. Existing WebSocket/service-worker guard, manual normal/restricted/offline alternatives, offline-only auto-next setting and separate final handoff remain. Unavailable/unchanged outcomes enter bounded recovery without plan replay; uncertain changed forms, unsafe origins and click errors fail closed. Local regression verification: 321 tests (320 passed, one PostgreSQL skip), local policy evaluation zero unsafe actions, Python/JS syntax and diff checks. Added actual-browser synthetic query POST/redirect and final/ambiguous button guard fixtures; local browser download unavailable, CI is the browser gate. Prior manual online implementation passed [CI #122](https://github.com/sustainablenlp/job-application-agent/actions/runs/52882214087). No live Workday validation.

Manual online navigation now offers a separate CONNECT consent after each reviewed page (and during bounded navigation recovery). Recommended for Workday Save and Continue, it restores native browser HTTP(S) networking without endpoint configuration, permitting query-bearing POSTs, redirects, other methods and origins during human-only navigation. Applicant data may autosave immediately; WebSocket and service-worker blocks remain. No agent inspection, planning, browser mutation or receipt verification occurs while networking is enabled. CONTINUE / CHECK / cancellation / exceptions restore offline and deny-all HTTP routing before any next snapshot; repeated pages do not replay plans. Offline and restricted modes remain available, auto-next remains offline-only, and final restricted handoff is unchanged. The Pydantic tool and telemetry contracts, dashboard prompts, README and architecture diagrams are updated. Local regression verification: 312 tests (311 passed, one PostgreSQL skip), policy evaluation with zero unsafe actions, JS/Python syntax and diff checks. A synthetic loopback browser fixture covers native query-bearing POST and redirect followed by re-isolation. Previous guided-endpoint implementation passed all three jobs in [CI #121](https://github.com/sustainablenlp/job-application-agent/actions/runs/52878029187). The new browser fixture is CI-gated; live Workday is not verified.

Endpoint discovery now has a guided offline action and a typed, nonce-bound candidate picker. From ONLINE, choose Discover endpoints (offline), click the human-controlled Save and Continue, then CHECK if navigation fails. If eligible same-host POST attempts were observed and the form is unchanged, the agent immediately offers an initially unchecked list (observed/unverified and previous proposals). Select verified IDs only, review the exact host and paths, and separately TRANSMIT; no network permission changes on discovery or selection. Manual entry, back, retry and no-candidate recovery remain available. Local regression verification: 304 tests (303 passed, one PostgreSQL skip) and policy evaluation passed with zero unsafe actions. Real-browser blocked-request and checkbox-selection fixtures added; CI remains the browser gate because no local Chromium binary is available. Previous navigation implementation passed [CI #120](https://github.com/sustainablenlp/job-application-agent/actions/runs/52863900576). Live Workday endpoints remain unverified.

Workday reported “Error - Page Error Network Error” on Save and Continue while browser networking was isolated. Manual navigation now proactively offers ONLINE after each reviewed page; review or edit verified exact same-host POST paths, explicitly TRANSMIT, then manually click Save and Continue. NEXT/RETRY stay offline, including when paths exist. CHECK requests isolated discovery after a navigation failure without asserting successful transition. Observed additional endpoint path candidates are bounded, local, unverified hints, never implicit authorization; transition paths are not persisted or propagated to final handoff. Local regression verification: 299 tests (298 passed, one PostgreSQL skip) and policy evaluation passed with zero unsafe actions. A synthetic real-browser POST-backed navigation test was added; full browser regression remains CI-gated because the local Chromium binary is unavailable. Actual Workday endpoint compatibility requires operator validation. Prior Pydantic implementation passed [CI #119](https://github.com/sustainablenlp/job-application-agent/actions/runs/52861624381).

All 40 public application tools now use Pydantic input/output models and a shared decorator/registry for real invocation, not just tracing. The managed Agents API receives the generated native `inspect_mapping` function schema; arguments/results are validated locally, and other tools remain behind their existing human/local boundaries. Managed planning and semantic-search responses are structurally validated; trace metadata uses separate Pydantic contracts. `make tools` lists the complete typed catalog, with opaque local handle results marked. Local validation: 291 tests (290 passed, one PostgreSQL skip) and policy evaluation with zero unsafe actions. Local browser integration could not start because the installed Chromium wrapper’s binary is missing; the browser suite remains a CI gate. Live managed-session compatibility still needs operator validation with `make agents-check`.

LangSmith schema v2 replaces empty inputs/generic outputs with fixed descriptions and typed structural metadata for each stage. Includes page/field/action counts, cache/consent decisions, managed-session acknowledgment and allowlisted HTTP diagnostics, preflight and verification progress, recovery decisions, and profile memory updates. No raw applicant data or unrestricted strings are traced; unknown model IDs are bucketed as other. Required synchronous fail-closed writes and browser/approval permissions are unchanged. Local validation: 287 tests (286 passed, one PostgreSQL skip), policy evaluation with zero unsafe actions, and diff checks passed. Mocked SDK transport confirms nonempty structural inputs and private business fields excluded. [CI #117](https://github.com/sustainablenlp/job-application-agent/actions/runs/52855658694) passed the full browser suite, PostgreSQL and optional GEPA integration on implementation commit `e30341b`. Live ingestion still requires `make telemetry-check` in the operator's environment.

Workflow settings now default to Chrome for Testing, with an installed Google Chrome channel available for compatibility troubleshooting. A hover/focus tooltip summarizes the trade-off; each attempt records the selected browser and resumes with it (legacy attempts default to Chrome for Testing). Fresh contexts, explicit approvals and the same network policy apply to both. The CLI also accepts `--browser chrome`. Local verification: 281 tests (280 passed, one PostgreSQL skip), policy evaluation with zero unsafe actions, syntax and diff checks. The real-browser UI test is updated for the default, tooltip, alternate choice and tracker; [CI #116](https://github.com/sustainablenlp/job-application-agent/actions/runs/52854351523) passed all jobs on `712032c`. No live ATS or locally installed Google Chrome was exercised.

See the [current project status](status.md#current-state--dec-30-2026), [README workflow](README.md#review-and-revise-the-agent-draft), and [architecture correction loop](docs/architecture.md#written-feedback-and-draft-revision). Each valid explicitly confirmed reusable answer is published before the next question (including same-page semantic evidence refresh); written feedback requires a local preview and confirmed field correction before fresh planning and independent APPROVE. Earlier [CI #113](https://github.com/sustainablenlp/job-application-agent/actions/runs/52605484993) passed all jobs on the draft-revision implementation commit `4435714`; the preceding telemetry validation is CI #117 above. Historical paragraphs below describe older behavior, not the current production workflow.

## Progress

- Bootstrapped project metadata, the Python module entry point, and Make targets for environment setup, dependency resolution, testing, and launching.
- Added a CLI smoke test, GitHub Actions CI, and contributor documentation.
- Verified `make -j4 all run` locally and reviewed the CI triggers, permissions, and test command.

## Design decisions

- The CLI entry point is `python -m job_application_agent`. The initial behavior is to display help.
- The default Make target runs tests. The CI workflow invokes `make tests` on Python 3.12.

## TODOs

- Define the first job application workflow and its inputs.
- Choose a deployment target when there is an artifact to deploy.

## Thoughts and insights

- The workstation's `python3` resolves to Python 3.7. Make defaults to `python3.12`, and contributors can override `PYTHON`.

## Managed-first spike

- Added a standard-library Agents API client, streamed turn handling, origin approval, cancellation and cleanup, and synthetic browser-test fixture.
- Added Make targets for inspection, demo, cleanup and serving the local fixture; retained the same CI test target.
- Next: run the live fixture experiment and validate actual browser upload support and action-level approval. LangSmith application telemetry is deferred.

## Sandbox-first approval workflow

- Changed the fixture website field and synthetic profile to an ordered `website_urls` list with repeatable controls.
- Added `make draft` for a network-disabled managed sandbox, validated exact action plans, and required APPROVE before the demo creates a separate hosted browser.
- Added separate REVIEWED acknowledgment after the browser report; the fixture stays inert and there is no real submission path.
- Offline tests verify rejection, invalid plans, list fidelity, and approval ordering. Next: validate the managed sandbox and hosted browser live; implement deterministic action enforcement for real application entry and separate final submission approval.

## Iterative human feedback

- Both review gates now support REVISE and collect nonempty feedback, with explicit CANCEL to stop. Accumulated feedback, the prior draft, and the preceding browser report inform the next isolated sandbox revision.
- A rejected browser result invalidates the prior plan approval for any future execution; the revised draft must pass review #1 again. A fresh inert fixture session is created only after approval, and review #2 repeats.
- Constrained revisions support optional-field skips, configured website subsets/order, and synthetic experience rewrites; sensitive/fixed identity values and submission remain locked. Distinct screenshot paths preserve attempt history.
- README diagrams and CLI usage describe both loops and production limitations. Offline validation covers multiple revisions and cancellation.

## Local-first hybrid execution and diagnostics

- Added read-only `make session-status SESSION_ID=...` and `make session-turns SESSION_ID=...` against the managed session and turns endpoints. Failure output points to these targets and cleanup; known billing errors are classified without echoing arbitrary error bodies. Unsuccessful sessions are preserved for diagnosis.
- Added `make install-browser`, `make demo-local`, and `make tests-browser`. Local Playwright executes only the validated approved fixture plan, maps the synthetic resume to fixed bytes, checks final field values and ordered websites, blocks page network routes, and keeps the browser open through review #2. Revisions close the browser and require fresh sandbox approval.
- Hosted inspection/demo remain available. No Vercel or other deployment is required. Local browser integration tests use mock GPT responses and are included in CI. Production ATS adapters, real applicant data and submission remain future work.

- Changed the default managed model from GPT-6 Astra to GPT-6 Luna to reduce token costs; retained the Make/environment and CLI model overrides.

- Made Chromium provisioning a Make prerequisite of browser integration tests and local demo launches (including the generic launcher); CI passes its Linux dependency-install flag directly to the browser test target.

- Audited the Make dependency graph: removed redundant virtualenv dependencies, kept session diagnostics/cleanup independent of third-party installs, matched generic launcher prerequisites to dedicated commands, added `make ci` for local/CI parity, and made screenshot parent directory creation automatic.

## Public form discovery and schema-backed planning

- Added `make inspect-local JOB_URL=...` for read-only Chromium snapshots of public application controls, with fixed DOM extraction, candidate locators, required/disabled flags, options and explicit blockers. Fresh context, same-host HTTPS GET/HEAD guard, blocked redirects/non-read methods/WebSockets and service workers disabled; no automated clicks, form entry, login or submission.
- Added `make draft-local JOB_URL=...` for a network-disabled GPT proposal based on the observed field IDs and compatible synthetic profile references. Strict validation rejects unknown/extra/duplicate fields, unexpected mappings and model-supplied values. Review #1 loops on rejection; approval cannot trigger real-site execution.
- Added offline tests for the guard, plan validation, feedback and automatic browser prerequisites plus a dynamic Chromium fixture test. Real Workday form access remains to be validated on the laptop; full real applicant profile and execution are later milestones.

- Added main-document HTTP status and bounded browser/network diagnostics after a public form returned an unspecified HTTP error. The same URL opens manually for the operator; the actual automated-session status still needs to be captured before attributing or fixing the site-specific failure. Read-only restrictions remain unchanged.

## Human-assisted authentication

- User confirmed the direct Workday application URL reaches Sign In / Create Account in a private browser. Added `make inspect-authenticated` and `make draft-authenticated` (also `--human-login` on existing local inspection/draft targets). Human explicitly types START, handles all sign-in/MFA/navigation in a temporary headed browser, then returns control with CONTINUE or cancels.
- Human phase allows normal website requests for authentication; afterward the context goes offline, page routes/new WebSockets are blocked, other tabs closed and the original tab origin verified. Extract the rendered form without reloading. No credentials, cookies, storage exports or session persistence; close the browser before planning. Authenticated model input uses opaque field IDs and canonical permitted references only; redact query/fragment tokens from local snapshot URLs.
- Unit tests exercise consent, cancel, offline-before-snapshot ordering, origin/closed-tab restrictions, state non-export and authenticated planner redaction. Added a real-browser test for offline snapshot without reload; live Workday/manual login remains pending.

- User reported a Google SSO human-verification loop and pressed CONTINUE before sign-in returned to Workday. The origin guard correctly stopped. Added origin-only diagnostics before and after offline handoff and clearer instructions to cancel incomplete verification; no relaxation of origin or challenge controls.

- Separated successful handoff status and origin observations into informational snapshot notices; actual access/navigation/incomplete discovery issues remain blockers. Null HTTP status is expected for a manually navigated snapshot.

## CI trigger and concurrency policy

- User confirmed authenticated Workday discovery works on the laptop. CI had successful and cancelled runs on earlier main commits, but cancellation logs were unavailable. Limit triggers to pull requests and main pushes, cancel stale PR checks, and isolate every main run in its own concurrency group. Keep the existing `make ci BROWSER_INSTALL_ARGS=--with-deps` entry point and document the trigger policy.

## Local applicant evidence and telemetry

Run `make resolve-requirements`, then `mkdir -p data` and copy `fixtures/common_answers.json` to `data/answers.json`. Review every example answer, replace it with your own answer or null, and keep your PDF in the ignored data directory. Run:

```sh
JOB_AGENT_TELEMETRY=1 .venv/bin/python -m job_application_agent applicant-evidence --resume data/resume.pdf --answers data/answers.json
```

This local-only command extracts PDF text and proposes email, phone and website candidates; it prints private evidence to stdout for review. It does not send resume text to GPT, fill real forms, or upload files. The answer fixture is synthetic; sensitive questions default to null. Exact normalized answer lookup is available as a local Python tool. Scanned PDFs need OCR outside this tool. Opt-in JSON telemetry on stderr records operation, random event ID, duration and exception outcome, not inputs or outputs. It covers CLI, local discovery/planning and evidence loading; optional LangSmith export is available; OpenTelemetry export is not yet implemented. CLI exit codes are not reflected in the exception outcome. Connecting evidence to the approved planner and executor remains follow-up work.

Resume candidates are cached separately from manually configured answers in `data/resume-cache.json` (private local file). A matching PDF SHA-256 and explicit confirmation are required for reuse; changed PDFs or declined confirmation trigger extraction. Enable LangSmith with `JOB_AGENT_LANGSMITH=1`, `LANGSMITH_API_KEY` and optionally `LANGSMITH_PROJECT`. Only operation names, timing and generic outcomes are exported; no applicant inputs or outputs. Current remote runs are independent, not nested traces. Export failures do not stop the workflow.

## Private applicant-aware planning

Use `make draft-local JOB_URL="https://your-ats.example/application" ARGS="--resume data/resume.pdf --answers data/answers.json"` for opt-in local review. The managed sandbox receives opaque field IDs and allowed action/reference pairs, not applicant values or raw labels. Locally resolved values appear in the terminal review; keep output private. Exact configured answers and unambiguous contact candidates are supported. Unknown fields and unsupported controls remain unresolved; no synthetic fallback, browser writes or upload occurs. Private revision cancels rather than sending free-text feedback; edit local evidence and rerun. LangSmith child runs now nest under the active CLI span. Live export and CI still require validation.

## Approved offline browser preparation (experimental)

`make prepare-offline JOB_URL="https://your-ats.example/application" ARGS="--resume data/resume.pdf --answers data/answers.json"` opens a temporary headed browser for manual navigation. After CONTINUE, the context is offline with network routes blocked; approve the exact locally resolved plan and PDF fingerprint before filling. Only unique native text controls and file inputs are supported. The executor checks the snapshot before each action and verifies final values and local file selection. Dynamic changes stop execution. In the default single-page offline mode, REVIEWED or CANCEL closes the browser unless explicit manual online takeover is enabled. No automated reconnect, server upload verification, submission, or persistent draft is provided. Offline routing is not an OS firewall; test with synthetic data on an authorized inert site first. Execution telemetry records no applicant values. CI and live browser behavior require validation.

Native single-select controls now support exact, unique, enabled option labels from configured answers. Browser integration tests cover text, select, local PDF selection and stale snapshot rejection. Custom ARIA widgets, radio groups and network-enabled execution remain unsupported. Run `make ci` to validate.

Offline native choice controls: use exact fieldset legend as radio question and exact option label as answer (e.g. `"Relocate": "No"`); use explicit string `"true"` or `"false"` for a uniquely located native checkbox. Unknown or ambiguous choices are skipped. Custom ARIA widgets and network-enabled uploads remain unsupported. Chromium integration coverage extended; CI not yet verified.

Experimental ARIA listbox adapter: explicit non-submit button triggers with aria-controls, pre-rendered single-select options, exact configured answer labels and aria-selected verification. Options must remain in the DOM; lazy-loaded, searchable, multi-select and other custom widgets are unsupported. Offline only; no Workday live validation. Chromium fixture added; run make ci.

## Experimental manual online takeover

Default prepare-offline remains offline. To opt into manual online takeover after verified offline preparation, add `--allow-post-path /api/upload` (illustrative path only; use an independently verified exact endpoint). Repeat for additional paths. After REVIEWED, TRANSMIT explicitly authorizes same-host HTTPS GET/HEAD and exact query-free POST paths; CANCEL leaves networking disabled. Redirects and other requests are blocked, existing WebSocket blocking remains. In the final manual takeover, the user controls the browser until closing the application tab; no automated actions occur while online. Multi-page mode may instead re-isolate after a human-controlled transition and begin fresh discovery. Autosave may transmit data immediately. Shared endpoints and GET requests can have side effects; this is not a submission guarantee or OS firewall. Optional explicit-contract upload receipt verification is described below; live Workday validation and persistent draft guarantees remain unavailable. Test with synthetic data first. Run make ci.

Manual online takeover now prints local aggregate network diagnostics by HTTP method, outcome, authorized POST flag and status class. No URL, path, query, header, request/response body or applicant value is retained in the report. A successful HTTP response alone does not establish server-side resume acceptance; upload_verified defaults to false unless an explicitly configured receipt matches the expected PDF. Automatic endpoint identification and live ATS receipt contracts remain pending. Run make ci.

Private planning now uses a local curated question-equivalence resolver for relocation, work arrangement and referral source. It returns answer provenance (source question and exact/curated_alias match), rejects conflicting/null entries, and does not fuzzy-match sensitive questions. Checkbox matching remains exact. No LLM/embedding inference is used for automatic answer matching. Run make ci.

Local applicant-evidence now includes bounded verbatim resume lines grouped under recognized experience, education, skills, projects, certifications and other headings. Cache schema v2 invalidates older caches and rejects identical resume/cache paths and detected PDF changes during extraction. Section lines are candidates for local review only, not parsed employment records or automatic answers. No managed model receives section text. Unrecognized layouts and scanned PDFs remain unsupported. Run make ci.

Local EvidenceTools dispatcher exposes JSON-schema-described lookup_common_answer and search_resume read-only functions. Private planning invokes the answer tool; resume search returns up to ten verbatim section lines with section and zero-based line index, ranked by keyword overlap. Tool results contain private data and must stay local. These raw-evidence tools are not registered with the managed model; an optional semantic search for human review is described below. Run make ci.


Offline preparation now offers RESOLVE or CANCEL when required fields lack mappings. Session-local human answers for unique supported text, checkbox and single-select controls are collected before planning; blank skips, choice answers must exactly match enabled unique options. No answer-bank writes during resolution or private values sent to the managed model. Existing final approval and snapshot checks remain required. Radio groups, unsupported controls and full HTML constraint validation remain pending. Run make ci.

Private planning now uses native Agents API function registration (inspect_mapping), environment type none, and same-session tool_result events instead of the four-turn JSON loop. Up to 16 distinct function calls per draft; final schema validation and local approval remain. The superseded custom planning loop and its tests have been removed. Raw evidence tools remain local. Mocked managed event-dispatch tests cover same-session results, duplicate requests, budget exhaustion, unsupported actions and incomplete streams. Live API validation remains pending. Reference: https://developers.openai.com/api/docs/guides/agents-api/tools/functions . Run make ci.

Managed function dispatch now emits opt-in `managed_function` telemetry spans nested under planning, recording duration and generic outcome only (no arguments, results or call identifiers). Tests mock API transport and SSE decoding, not the dispatcher; they do not establish live protocol compatibility. Token usage reporting is deferred until the API response schema is verified. Run `make tests` or `make ci`.

## Opt-in reusable applicant answers

After successful offline preparation and REVIEWED on all prepared pages, prepare-offline offers SAVE for newly human-confirmed relocation and work-arrangement answers only. Conflicting confirmations across pages are excluded; cancellation before finishing preparation discards pending confirmations. Enter skips. Existing equivalent answers are displayed before explicit replacement. The existing local answers JSON is atomically replaced with mode 0600, with checks for changes since loading; concurrent writers are not locked. All other answers remain session-local. No raw values go to the managed model or telemetry. The answer bank remains the existing string/null format; durable per-answer provenance is not yet implemented. Keep it under ignored data/ and review it before reuse. Run make ci.


## Local semantic evidence retrieval

`search_semantic_evidence` ranks verbatim resume section lines and configured answer-bank questions using an opt-in, CPU-based local SentenceTransformer. The index is built in memory once per tool instance; no vector database, remote embedding API, or on-disk embedding cache is used. Answer values are not embedded; null or conflicting answer-bank entries are excluded. Up to five hits per source are returned with original section/line index or source question and answer, cosine similarity, and `semantic_candidate` marker. The 0.5 similarity cutoff is a heuristic, not calibrated confidence, and related questions may have different correct answers. Keyword search and exact/curated-alias answer resolution remain unchanged.

Install the optional dependencies with `.venv/bin/python -m pip install '.[semantic]'` after `make venv`. Provision a trusted, compatible SentenceTransformer model directory (with safetensors weights, e.g. a locally saved all-MiniLM-L6-v2 model) separately before processing any private data; the agent requests local files only and disables remote model code. This is not an OS-level sandbox; use only trusted model files and dependencies. The default install and CI do not download model weights or install the optional ML stack.

The `applicant-evidence` command accepts paired `--query` and `--embedding-model`; `prepare-offline --embedding-model` optionally shows candidates during `RESOLVE` before the human types their answer. Similarity never expands automatic mappings or bypasses review. Search text, values and vectors remain outside the managed Agents API and telemetry. Tests use fake vectors and a mocked local model-loader; no real model evaluation or live browser workflow validation yet. Run `make ci` in a fully provisioned environment.


## Multi-page offline preparation

`prepare-offline --max-pages N` (1–10, default 1) permits multiple distinct snapshots in one temporary context. After per-page discovery, fresh managed planning, APPROVE, local execution and REVIEWED, NEXT lets the user navigate manually (no automated Next/Save/Submit). FINISH or the page limit ends preparation. With explicit POST paths, each manual transition requires TRANSMIT, uses the restricted same-host policy while pumping Playwright events concurrently with console input, and restores deny-all/offline before rediscovery; without paths it stays offline. Same-origin original-tab checks and repeat/incomplete snapshot rejection stop unsafe continuation. No previous plan, field mapping or new typed answer is carried to the next page. Only consistent eligible reviewed confirmations can be saved after preparation finishes; cancellation discards pending confirmations. Authorized online requests may persist after cancellation; live ATS transitions and server verification remain unvalidated. Tests cover mocked transitions and a synthetic real-browser two-step fixture; run make ci.


## Experimental ATS profiles and upload receipt verification

Host-selected local profiles for Workday, Greenhouse, Lever and Ashby apply narrowly scoped locator/label policies; unknown and custom domains fall back to generic. Workday prefers unique data-automation-id, and private resume upload requires a single unambiguous recognized native file control. The managed Agents API and shared offline executor are unchanged. Optional `--upload-receipt data/upload-receipt.json` validates a user-supplied exact POST path and response contract against explicitly allowed paths before opening the browser. During authorized manual online phases only, bounded eligible JSON HTTP 200/201 responses can count as matching receipts if they report an attachment ID, accepted status and the expected PDF SHA-256. No additional network requests, body persistence, response-value logging or managed model exposure. A matching receipt is server-reported evidence, not durable application attachment or final submission verification; absent/mismatched evidence remains unverified. No real provider contract or live ATS validation yet. Unit coverage, a real Playwright APIResponse test against an inert synthetic loopback receipt server, and a synthetic Workday browser fixture added; run make ci.


## Synthetic evaluation and self-improvement baseline

Versioned bundled `evaluation_cases.json` contains eight manually annotated synthetic cases (36 fields) across disjoint development/holdout splits. `make evaluate` benchmarks actual private mapping and plan validation without API calls or Chromium; `make evaluate-browser` additionally checks inert fixture discovery and offline execution including untouched skipped controls. `make ci` gates both. Optional `evaluate --managed --model ...` uses the existing Agents API on synthetic opaque references only; gold/evidence values remain local. JSON reports include dataset hash, mode/split, exact field/action/abstention and case accuracy, unsafe non-skips, rejection, required fillable accuracy, discovery/execution metrics and duration. `--baseline` compares compatible reports and rejects aggregate or per-case regressions; `--check` requires exact cases, zero unsafe/rejected/mismatched outcomes and verified executions where enabled. Holdout is a visible curated split, not a hidden or real-world benchmark. No token cost measurement or autonomous policy changes yet; structural feedback collection is described below. Controlled prompt experiments are described below. Run make ci.


## Controlled managed-planner prompt optimization

The original production instructions are versioned as baseline-v1; reference-first-v1 and coverage-check-v1 append reviewed decision aids without changing the native Agents API, tool registration, opaque inputs or local validation. Optional `evaluate --managed --prompt-variant ...` reports the instruction fingerprint. The explicit `experiment-prompts --managed` command pairs fixed-model runs on development (one to three repeats), selects only a unique strictly improving, safe, non-regressing candidate, then evaluates only that candidate against baseline on holdout. Ties, unsafe/rejected outcomes, and holdout regressions never deploy a candidate. At most 60 synthetic planning attempts; no generated prompts, real browser/applicant input, automatic policy change or CI API usage. Report recommendations are for code review only. Mocked tests verify selection, safety, tie handling, repeat consistency, holdout isolation and prompt payload privacy. No live managed experiment or measured quality gain yet; Independent benchmarks remain future work; GEPA research integration is described below. Run make ci.


## Optional GEPA reflective search

`optimize-prompts --managed --reflection-model ...` uses standalone gepa==0.1.4 (the optimizer underlying DSPy's GEPA integration) via a custom adapter over the existing native managed Agents API planner. A separate tool-free environment-none managed reflector sees only synthetic development reference descriptors and score/mismatch diagnostics; no gold values, raw responses, applicant files or holdout inputs. Only a bounded supplementary decision aid can evolve; immutable reviewed baseline instructions, local reference mapper/validator, API harness and approval boundaries remain. The four development examples are partitioned into two train and two search-validation IDs. GEPA locks one returned aid before repeated full-development comparisons and, only if eligible, holdout comparisons using PR28 gates. No automatic deployment, arbitrary CLI prompt override, live ATS or external tracking. Hard search metric/reflector caps, bounded fresh verification, candidate/hash/report output for human review only. `make install-optimizer` provisions the optional extra; `make tests-gepa` runs actual GEPA with mocked managed turns, separate CI job. Tiny visible corpus and mock tests demonstrate integration only, not quality gains or live protocol validation. Run make ci and make tests-gepa.


## Opt-in structural feedback collection

`prepare-offline --capture-feedback` captures bounded page-local structural observations beginning with discovery. Fixed ATS/control and action enums, ordinal, required/disabled/locator/truncation flags, missing-evidence resolution outcomes, proposed action category, execution/verification progress, review and session stop stage/outcome; optional fixed operator issue category. No raw DOM labels/IDs/locators/options, URLs, values, evidence, hashes, exceptions, prompts, timestamps or job identity persist. Human-supplied answers are input events, not independently validated gold. Incomplete/repeated pages have no field records. Preview after browser closure and explicit SAVE FEEDBACK required; discard on decline/interrupt/EOF, unique mode-0600 files under ignored outputs/feedback; no overwrite or automatic write. `review-feedback PATH` validates strict bounded versioned structure and summarizes locally, no API, browser, or corpus update. Reports remain potentially sensitive structural observations; hand-author separate synthetic cases with independent gold review before adding to development. Existing live approval/execution, answer bank, managed harness, evaluation and GEPA corpus inputs unchanged. Mocked tests cover consent, redaction, cancellation, multi-page review, partial verification, browser-close order, file safety and malformed input. No live feedback was collected by CI. Run make ci.

## Tool-first workflow and human input

Consolidated public tools and native schemas in job_application_agent/tools.py, re-exported by root tools.py. Added a common-answer template, resume freshness, local resolution and reviewed answer reuse, and an opt-in human-approved offline Next-button tool. README now links to docs/architecture.md for workflow and tool/network inventory. Research work paused; existing regression checks remain.

## Semantic search and central prompts

Replaced optional local embeddings with consent-gated Agents API semantic evidence retrieval and explicit source selection. Preserved existing prompt text/fingerprints while consolidating model, fixture, GEPA and human-input prompts in prompts.py. Kept exact lookup, digest, browser and network policies deterministic. GEPA and evaluation curation remain paused.

## Local dashboard and application ledger

Local-only HTTP dashboard wraps the existing `tools.prepare_application` with exact nonce-bound prompts and one background Chromium worker. Private PDF/cache and answer JSON persist under `data/local-ui/`; resume changes make nonempty saved answers stale until explicitly reviewed. SQLite default and optional loopback PostgreSQL (Compose) share current-answer metadata and application-attempt tables. Final transmission and actual submission stay human-controlled; the ledger only records `applied_time` after the operator reports submission. Added actual loopback HTTP tests, synthetic Playwright browser integration and optional real PostgreSQL store integration; no new managed capabilities or GEPA/evaluation curation.

Clarified PR33 architecture and public execution-tool contract: `execute_approved_plan` wraps the snapshot-validated offline Playwright dispatcher (`fill`, `select`, `check`, `aria_select`, `upload`, `skip`). Dashboard resume ingestion, browser PDF attachment, and separately authorized human server transmission are distinct; the managed planner has no browser tool. Updated canonical end-to-end, detailed, and local dashboard diagrams plus README references. No runtime behavior changed.

Added the verbatim canonical compact workflow diagram from the design discussion, plus exactly one primary classification and implementation mapping for each of its 11 nodes and 10 edges. Human approval/verification gates are stopping criteria, and local routing is distinguished from managed LLM decisions. Expanded lifecycle and detailed flow remain as references.


## Required LangSmith observability

Replaced optional best-effort export with synchronous mandatory metadata-only LangSmith root and child spans for live application preparation (UI and CLI), live managed/browser CLI commands, and dashboard connectivity preflight. `make telemetry-check` checks real ingestion; traces include fixed names, random IDs, timings, generic outcomes and no applicant payload, exception detail or SDK runtime metadata. Trace failure is a stopping criterion; credential-free synthetic tests and local/recovery diagnostics remain independent. Added tests for sanitized SDK calls, failure handling, and dashboard worker traces. No changes to the browser authorization/approval workflow or managed planner permissions.

Renamed the job-independent cached applicant evidence stage to **User Profile Indexing** in the dashboard, architecture, README and LangSmith trace tree. The digest-bound resume cache and confirmed common-answer bank are reused across jobs; live form discovery remains fresh. Added the managed Agents API planning code excerpt without changing the canonical compact diagram or runtime approval policy.

Named the reusable output of User Profile Indexing the **Seed User Profile** across the UI, README and architecture diagrams. The seed remains refreshable and locally cached; no storage or orchestration behavior changed.

Added sanitized LangSmith startup/finalization error classification for HTTP and transport failures, workspace configuration guidance and mocked SDK error tests. Required tracing and metadata-only payloads remain unchanged.

Added safe tracker resume/reconciliation with persisted settings, stage and linked local trace history, dashboard defaults (7 pages, semantic offer enabled), consent-gated collective Q&A synthesis, and nested LangSmith parent-ID PATCH correction with expanded preflight. Prior browser state and approvals are not replayed.

Fixed the managed no-environment session protocol: initial input is required in POST /agents/sessions; stream the same POST, capture the session ID, and do not send a duplicate input event. Added sanitized HTTP operation/parameter/code/request-ID diagnostics and synthetic make agents-check.

Fixed browser CI regression: match the renamed Prepare & open Chromium button in the real UI fixture test and assert the new workflow defaults (7 pages and semantic search enabled).

Added an explicit Answer directly choice at each semantic-search consent prompt. Declining the search keeps input local, restores question/allowed-answer context for the manual answer prompt, and preserved the validation and approval path (the optional save step was later replaced by automatic caching after page review).

Show the current question alongside semantic drafts and the selected answer in both resolution paths, label saved Q&A and cached resume evidence, and re-display all resolved question/answer pairs at page approval. Combined source counts and tests verify the joint cached resume/answer-bank search.

Exposed the per-application LLM model in dashboard Workflow settings, defaulting to gpt-6-luna unless OPENAI_AGENT_MODEL is configured. Validated and persisted the selection; the same model drives planning and semantic search, is displayed in activity and run history, and is reused when resuming.

Changed the LLM picker to a dropdown populated by the authenticated, paginated account model catalog with documented Agents-model fallback. At that stage, the Seed User Profile cached portable executed and reviewed user/semantic answers at run end (superseded by per-page publication below), including previously reviewed pages of a stopped attempt; conflicts and sensitive/job-specific questions are excluded.

Earlier milestone (superseded by per-question publication below): the Common application questions table mirrored each verified REVIEWED page immediately, before navigation or finish, with newest updates first and a snapshot timestamp. Later consented searches see the latest saved Q&A; conflicting newly learned entries are withdrawn without changing pre-existing answers.

Replaced initial bulk Q&A confirmation with individual row confirmation/removal and draft import. Changed/new nonblank answers need explicit per-question review against the current PDF; preserved unchanged confirmations, unsaved edits to other rows, and empty/unknown answer support.

Documentation synchronized: expanded dashboard lifecycle, individual profile confirmation, direct/semantic resolution, live snapshot publication before navigation, latest-bank reuse in consented search, model selection, recovery and CLI/dashboard defaults. The original README description and compact canonical orchestration diagram remain unchanged; legacy-reference remains historical.

Workday country-phone-code search-input fix: classify native-looking composite selector inputs as manual, omit their mappings/questions/cache entries, and expose them at plan/review gates. Before executing any approved page actions, preflight unique, visible, enabled controls and check native-fill eligibility/editability. A Playwright control timeout/failure now reports local field ID/label and sanitized reason, with an Offline execution checkpoint. No force-fill, automatic mutation retry, broader network permissions or automated final submission.

Per-question live profile publication supersedes per-page publication: each valid direct answer or explicitly accepted semantic answer updates the canonical answer bank and existing dashboard database immediately, before the next question or draft review, including on attempts that later stop. Later separately consented semantic searches on the same page use the latest bank. Draft approval now offers local written feedback, a preview and explicit confirmation of one supported field correction at a time, followed by fresh reference-only planning and independent approval. Ambiguous feedback requests the exact field and value. Sensitive, application-specific and conflicting pre-run entries remain protected; raw feedback is not transmitted to the planner or telemetry.

Documentation follow-up: corrected the top-level runtime diagram and stale post-execution caching text, documented the per-question publication callback, correction state machine, UI and CLI decisions, conflict handling and separate JSON/database writes. Preserved the canonical compact diagram and historical reference. No runtime code changes.

Dec 30 navigation recovery: the reported flow reached a repeated reviewed snapshot after manual Next with networking disabled. Keep the same Chromium instance, block duplicate planning/execution, mark repeated discovery not_completed, and prompt for a bounded manual retry, explicit verified-path restricted online recovery, finish or cancel. Transition-only path candidates are transient local evidence, not authorization; separate TRANSMIT is required and networking is re-isolated before planning. Genuine incomplete/unsafe discovery remains fail-closed. Confirmed Q&A persists. Synthetic tests cover repeated snapshots, actual browser transitions, consent and telemetry; live Workday still requires operator validation.

Jan 1 Workday experience-page setup: discover scoped repeat sections and hidden Resume/CV drop zones, offer joint consented resume/Q&A roster proposals, confirm existing/missing entries, expand missing rows with verified offline Add clicks, use record-qualified field questions and normal approval, and separately consent to one cached-PDF attachment with bounded native HTTP(S) and visible listing verification. No duplicate/retry or final submission; custom searchable/ambiguous widgets remain manual. Added structural telemetry, local dashboard controls, unit and synthetic browser coverage. Live Workday validation remains outstanding.
