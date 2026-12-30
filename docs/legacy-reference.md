# Historical implementation reference (through PR #30)

Historical notes only: the public tool interface now uses [Pydantic execution contracts and managed function registration](architecture.md#typed-tool-contracts-and-managed-invocation). descriptions of optional or generic LangSmith telemetry below are superseded by [required LangSmith telemetry](architecture.md#10-required-langsmith-telemetry) and the [operation-specific observability schema v2](architecture.md#observability-schema-v2) in the current runtime. The historical commands and milestones below are preserved as reference, not current instructions.

This is the previous README, retained for research commands and earlier implementation details. For the current interface and workflow, use the [README](../README.md) and [architecture](architecture.md); historical descriptions may no longer apply.

# job-application-agent

A one-click agent intended to simplify & streamline job applications by automating repetitive form filling and uploads. The current CLI includes managed GPT planning, local Playwright fixture execution, and read-only discovery and proposal generation for public application forms.

> **Status:** Hybrid local-first proof of concept. OpenAI Agents API owns private planning orchestration; local Python owns evidence, validation, human approval and Playwright execution. No automated submission. Native function protocol awaits live validation.

## Current architecture: managed-first, local evidence and execution

Use OpenAI's Agents API for planning. Private planning registers native functions in a single managed session per page snapshot with environment type `none`; synthetic fixture planning retains its network-disabled sandbox. Run deterministic browser preparation locally with Playwright on the laptop, without Vercel, a server, or a public fixture host. GitHub remains the source of truth. The hosted computer-use browser remains available for public-form inspection and the earlier hosted fixture experiment.

### Private planning and execution

```mermaid
flowchart TD
    A[Local Playwright discovery] --> B[Local evidence mapping]
    B --> H[Optional human resolution]
    S[Opt-in local semantic evidence] -->|Candidate suggestions only| H
    H --> M[OpenAI Agents API: fresh managed session for this page]
    M -->|Native function request| T[Local inspect_mapping handler]
    T -->|Opaque tool result| M
    M -->|Final proposal| V[Local schema validation]
    V --> P{Human approves?}
    P -->|Yes| E[Offline Playwright execution]
    P -->|No| X[Stop]
    E --> R[Local verification and review]
    R --> Q{Prepare another page?}
    Q -->|NEXT within page limit| N[Human navigates, then re-isolate]
    N --> A
    Q -->|FINISH or limit| F[Finish preparation]
```

| Responsibility | Owner |
| --- | --- |
| Reasoning, tool selection, session context | OpenAI Agents API |
| Native function event transport | `managed.py` / `_run_turn()` |
| Tool schema and safe mapping observations | `managed_tools.py` |
| Private resume and answer evidence | Local Python / `evidence_tools.py` |
| Optional semantic retrieval | Local SentenceTransformer / `semantic_evidence.py` (human review only) |
| ATS profile selection and local locator/label policy | `ats_adapters.py` |
| Plan validation | `discovered_planning.py` |
| Human approval and browser execution | Local Python / Playwright |
| Bounded page workflow and human navigation | `approved_executor.py` / `online_handoff.py` |
| Optional server-reported upload receipt verification | Local `upload_receipt.py` during authorized manual online phase |
| Synthetic evaluation, regression gates and A/B report comparison | Local `evaluation.py` (managed evaluation is opt-in) |
| Controlled prompt experiments | `planner_prompts.py` / `prompt_experiment.py` (evaluation only; no automatic deployment) |
| Reflective prompt search | Optional `gepa_optimizer.py` using the standalone GEPA engine and managed reflection sessions |
| Opt-in local structural feedback and human review | `feedback_capture.py` (research observations only; no automatic corpus admission) |

The managed session receives opaque field IDs, required flags and canonical action references, never raw applicant values or authenticated DOM labels. The only native function currently registered is `inspect_mapping`; raw resume and semantic answer-candidate searches stay local. Function results return to the same session via `agent.session.input.tool_result`. A 16-call limit and duplicate-call guard bound local dispatch. The custom JSON reasoning loop has been removed; the remaining event loop is transport, not model orchestration. Native API event compatibility still needs live verification. The local multi-page workflow is deterministic application control flow, not a custom agent reasoning loop; each page uses a fresh Agents API session and snapshot-bound plan.

The CLI provides these workflow commands:

- **Inspect:** open a public application URL, enumerate fields and propose mappings without entering real personal information.
- **Draft:** create a complete typed fixture action plan in a separate OpenAI-hosted sandbox with outbound network disabled and no browser tools. The plan contains ordered field operations, all website URLs, the resume upload and explicit skips. No external browser action is possible from this planning session.
- **Demo (hosted):** run the sandbox-first workflow with two iterative human review gates. Review #1 shows the exact action plan and requires explicit `APPROVE` before opening a fresh browser on the user-controlled inert fixture. Review #2 shows the browser report and requires `REVIEWED` to rehearse final review. At either gate, `REVISE` collects specific feedback and returns it to an isolated sandbox to draft a correction. `CANCEL` ends the workflow. The fixture has no submission mechanism.
- **Demo-local:** use the same GPT sandbox and review loops with the bundled HTML fixture in a fresh local Chromium browser. The executor checks the approved plan again, uses fixed selectors, selects the synthetic resume from memory, checks every final field and leaves the browser open for review #2. No public URL is loaded and no submission is available.

- **Inspect-local:** inspect visible application controls on an authorized public HTTPS page in a fresh local Chromium context, without interacting with the form or using GPT.
- **Draft-local:** inspect a public page, send only the minimal discovered field descriptors and permitted profile references into the network-disabled GPT sandbox, validate a synthetic proposal against the snapshot, and repeat review #1 until approved or cancelled. This path has no executor or submission capability.

```mermaid
flowchart TD
    A[Fixture field schema and synthetic profile] --> B[Network-disabled sandbox: draft plan]
    B --> C[Validate every action and value]
    C --> D{Human approves exact plan?}
    D -->|Revise| R1[Collect draft feedback]
    R1 --> B
    D -->|Cancel| X[Stop]
    D -->|Approve| E[Fresh local Playwright browser or hosted fixture]
    E --> F[Report filled fields and blockers]
    F --> G{Human approves result?}
    G -->|Revise| R2[Collect result feedback and prior browser report]
    R2 --> B
    G -->|Cancel| X
    G -->|Reviewed| I[Manual handoff only; no submission]
```

The website profile field is an ordered list, `website_urls`, and the inert fixture has repeatable website inputs with an Add another website control. The draft's `fill_list` operation explicitly covers the required additional input controls and each URL in order. The synthetic data includes two entries to exercise this path.

### Iterative human review

1. The sandbox produces a validated draft. The operator chooses **APPROVE**, **REVISE**, or **CANCEL**. Rejecting the draft prompts for feedback, then starts a new network-disabled sandbox with the previous draft and accumulated feedback. No browser session is started until the latest valid draft is approved.
2. The browser executor executes the approved fixture plan and reports results. In local mode Chromium remains open during review #2 and closes before replanning, returning or cancellation. The operator chooses **REVIEWED**, **REVISE**, or **CANCEL**. Rejecting the result collects feedback and returns the prior report and plan to the network-disabled sandbox. The revision goes through review #1 again before a fresh fixture browser execution; review #2 repeats on the new result. Never automatically continue into browser actions from a rejected review.
3. Both loops continue until the operator approves or explicitly cancels (API failures and invalid plans fail closed). Blank feedback prompts again. Feedback histories remain local to the active demo invocation and are supplied to the sandbox on revision. Do not include real applicant data, credentials, or sensitive information in fixture feedback.

The sandbox may revise execution order, skip optional fixture fields, select or reorder a subset of the configured website URLs, or rewrite the synthetic experience answer. Required identity values and sensitive fields remain fixed; new fields, click/submit operations and unconfigured URLs are rejected. The operator reviews the entire revised plan. If an execution problem requires the same plan to be retried, it still requires a new approval. Each execution attempt uses a fresh inert fixture session, not an uncontrolled replay on a production site.

For the future production workflow, use the same sandbox **plan → validate → review #1 (feedback loop) → execute → validate → review #2 (feedback loop) → submit** boundaries. The executor must enforce the approved actions and stop/replan on any deviation; a final positive approval must be distinct from preparation approval. A website's autosave/navigation can have effects even if no Submit button is clicked, so the generic managed browser is not yet suitable for real data entry without action-level restrictions.

None of these commands offers any submission or follow-up task API. The sandbox draft is fixture-specific; public-form inspection remains separate. In hosted mode, origin access requires explicit interactive approval; authentication is cancelled, network access is restricted to the target hostname, and the demo creates separate planning and execution sessions. Hosted browser actions on the allowed origin are still model-controlled: the no-write/stop rules are prompt-level constraints, not a guaranteed per-action enforcement mechanism. Do not test on production forms with real applicant data before adding stronger execution controls.

### Run locally (Make convention)

Use an OpenAI Platform API key with `api.agents.read`, `api.agents.write`, and `api.responses.write` permissions and a project with access to the Agents API beta. Export it in your terminal (do not commit it). The default model is the cost-efficient `gpt-6-luna`; set `OPENAI_AGENT_MODEL` to another supported managed-agent model if needed (for example, `make demo-local OPENAI_AGENT_MODEL=gpt-6.2-sol`). An explicit CLI `--model` option takes precedence over the environment variable. GPT planning still requires an authorized API key and available OpenAI Platform usage/billing quota; local Playwright does not use an additional model or hosted browser session.

```sh
make ci
make run
export OPENAI_API_KEY="your-key"
make demo-local
```

`make ci` runs the fast unit and real-browser integration tests together, sharing dependency setup. Use `make tests` for unit tests only. Both `make tests-browser` and `make demo-local` automatically install the required Playwright Chromium browser and reuse the existing browser installation on subsequent runs. No separate setup command is necessary. On Linux, pass `BROWSER_INSTALL_ARGS=--with-deps` if system dependencies also need installation. The local demo does not accept a job URL: the fixture is read directly from the repository into a new browser context. Web requests from the page are blocked and service workers are disabled. The plan uses a reserved fixture identifier that is never navigated to. The browser is visible by default; use `make demo-local ARGS='--headless'` for headless operation. Only the synthetic profile and resume are available, and the resume path in the plan is mapped to predefined bytes rather than to a local file. There is no login, live-site write, or submission path. `make tests-browser` uses real Chromium and mocked GPT responses, so it does not require an API key or incur API charges.

To save a review screenshot under the ignored `outputs/` directory, pass `ARGS='--screenshot outputs/review.png'` to `make demo-local` (for hosted commands, use `ARGS='--screenshot outputs/review.jpg'`). Missing screenshot parent directories are created automatically. Images are private and not overwritten. Successive demo attempts use distinct names (for example, `outputs/review-attempt-2.png`).

### Discover a real application form (read-only)

Use a public application **form** URL you are authorized to access. A job-description page may not contain application fields. Both targets automatically provision local Chromium. Inspection does not need an OpenAI API key.

```sh
make inspect-local JOB_URL="https://your-ats.example/application"
make draft-local JOB_URL="https://your-ats.example/application"
```

The first command prints a JSON form snapshot (URL, snapshot hash, main document HTTP status, ATS profile, field IDs, types, labels, group, required/disabled state, locator candidates and observed native-select options). The second performs a fresh read-only inspection, prints that snapshot, then asks GPT to propose mappings. Use `ARGS='--headed --settle-ms 3000'` to watch the initial load and allow more time for dynamic controls (bounded to 10 seconds). No page interaction is automated. The browser closes after discovery, before the sandbox is invoked.

Discovery covers visible native inputs, selects and textareas plus common ARIA controls in the main document. Radio buttons are individual observations with group labels and repeated controls have locator occurrence indices. Locators are candidates for the specific snapshot, not executable or durable selectors. Hidden inputs, current field values, cookies, storage and full page HTML are not collected; a visible authentication/challenge stops field collection. The page request guard permits only same-host HTTPS GET/HEAD, blocks HTTP redirects, other methods, cross-origin requests and WebSockets, and disables service workers. This is a conservative inspection guard, **not** an OS/browser security sandbox or a guarantee that GET requests have no server-side effects. ATS pages that need redirects, third-party assets, POST-based queries, sign-in, manual Apply navigation, iframes or custom widgets may be incomplete or blocked. Do not bypass those restrictions. If the job description has no fields, provide the public application form URL when available or explicitly opt into the separate human-assisted authentication/navigation workflow below. When the initial page fails, inspect the JSON `http_status` and blockers: 401/403 indicate access or authentication restrictions, 404/410 may indicate an incorrect or expired posting, 429 indicates rate limiting, and 5xx indicates a site/intermediary error. A null status means no main-document HTTP response was available; blocked redirects and navigation errors are separately reported. Do not retry automatically or bypass access restrictions. Recognized ATS hosts select local profiles; Workday prefers unique automation IDs. Live ATS compatibility and advanced provider-specific controls still require validation.

The planner uses **synthetic** data only. It can propose a fixed permitted profile reference for a compatible, recognized field or explicitly skip it. Values are resolved locally, not invented by GPT. Discovered repeated website slots map to the provided list in order; no additional controls are created. Unknown, sensitive, disabled, or unlocatable fields are skipped, and unresolved required fields are explicitly listed. The model receives no target URL, selectors, option values, current field values or real applicant profile. Treat observed labels as untrusted data. Each proposal is bound to the schema fingerprint and must contain every observed field exactly once with allowed actions only. No page is changed after approval: **review #1 is planning-only**, with the same feedback/revision loop as the fixture demo. The existing fixture workflow still supports both review gates. Real applicant data, authentication, execution and final submission remain separate future milestones.

```sh
make ci
```

The CI suite includes discovery policy and proposal validation tests with mocked GPT responses, and a Chromium integration test for dynamic public-form-like controls, repeatable websites and non-collection of prefilled/hidden values.

### Human-assisted authentication (Workday and other authorized ATS forms)

If the public application URL loads HTTP 200 but has no visible fields or presents a sign-in barrier, use the opt-in human handoff. Do not enter passwords, MFA codes, or other credentials in the terminal or agent feedback.

```sh
make inspect-authenticated JOB_URL="https://your-ats.example/application"
make draft-authenticated JOB_URL="https://your-ats.example/application"
```

These targets are aliases for `make inspect-local ARGS=--human-login` and `make draft-local ARGS=--human-login`, respectively, and automatically install Chromium. The inspect variant does not call GPT. The draft variant starts a synthetic planning session only after a successful snapshot and browser closure.

1. Type **START** to open a temporary headed browser. Normal website networking (including authentication requests, external identity-provider redirects and POSTs) is allowed during the **human-controlled phase** so you can sign in yourself. The agent only opens the URL you provided; it does not inspect the login page, click, type, read credentials, or handle MFA. The standard public inspection mode is unchanged and remains restricted.
2. In the original browser tab, sign in/create an account if you choose, handle MFA, choose the desired application route and navigate to the intended application form. Wait for the fields to render. Do not fill application fields, upload a resume, consent to application terms, or submit as part of this test.
3. Return to the terminal. Type **CONTINUE** to hand control back to the agent, or **CANCEL** to exit. The agent sets the context offline, blocks new page routes and WebSockets, closes additional tabs, verifies that the original tab remains open on the original authorized HTTPS hostname, and reads only the already-rendered main-document field metadata. It does not reload the form or navigate again. If authentication/challenge controls are still visible, discovery stops. Handoff blockers report expected and observed origins before/after going offline (scheme/hostname/port only, no URL paths or tokens). If OAuth verification loops or the page is still at an identity provider, cancel and use the site’s supported sign-in method; no challenge bypass is supported.
4. The temporary context and browser are closed on completion or cancellation. Authentication is not persisted or reused across invocations. Cookies, storage state, credentials, screenshots and current field values are not collected/exported or sent to GPT. A human-handoff snapshot redacts query strings/fragments and reports a null HTTP status because the user, not the agent, navigated to that document. The successful offline handoff and origin observations appear in `notices`; they are informational, not `blockers`. If fields are present and blockers empty, discovery succeeded. Snapshot metadata is local and may still contain site-provided or personal labels; redact it before sharing. During authenticated drafting, GPT receives only opaque field IDs, required flags and permitted canonical synthetic profile references, not raw labels, types, URLs, selectors, session state or option text. Do not include real data in feedback.

This handoff is intentionally **not** an automatic authentication or submission tool. Normal network traffic during the manual phase is user-controlled; offline routing at the inspection boundary is a best-effort browser-level restriction, not an operating-system network sandbox or guarantee that previously established page connections have ceased. The agent performs no form modifications. An unexpected final origin, closed tab, remaining auth/challenge screen, or absent visible fields fails closed. A new authenticated run requires signing in again; sign-in state may not survive closure, and SSO requiring an alternative tab must return to the original application tab. Workday-specific authenticated discovery still requires live validation on the laptop.

### Diagnose managed sessions

When a managed turn fails, the CLI prints the session ID and leaves the unsuccessful session available for investigation. If terminal status was not confirmed, the CLI attempts cancellation without replaying the request. Use the read-only targets (equivalent to authenticated GETs on `/v1/agents/sessions/{session_id}` and `/v1/agents/sessions/{session_id}/turns`) before cleanup:

```sh
make session-status SESSION_ID=sess_...
make session-turns SESSION_ID=sess_...
# After confirming the turn is finished or cancelled:
make cleanup SESSION_ID=sess_...
```

The diagnostic targets print the raw JSON response, including turn errors when present, and do not create, resume, cancel, or delete sessions. Diagnostics and cleanup require only the Python virtual environment and an API key, so a failed package or browser installation does not prevent investigation. Do not share the output without redacting sensitive session data. A usage/billing failure requires resolving the OpenAI Platform organization's usage/billing limit before retrying the GPT step. Successful sessions are still deleted automatically; inactive sessions expire after 30 minutes.

To manually examine the fixture locally, run `make serve-fixture` and open `http://127.0.0.1:8000/application.html` (not required by `make demo-local`). To inspect a real public form, use `make inspect JOB_URL="https://jobs.example.com/apply"` with an authorized URL. To test with the **hosted** browser, publish only `fixtures/application.html` on an HTTPS test host you control (the remote browser cannot reach localhost), then run:

```sh
make draft JOB_URL="https://your-test-host.example/application.html"
make demo JOB_URL="https://your-test-host.example/application.html"
```

`make draft` only prints a proposed fixture plan; the demo always generates a fresh plan. In the demo, type TEST to confirm the inert test site, then use the two review prompts:

| Gate | Approve | Request changes | Stop |
| --- | --- | --- | --- |
| Draft (review #1) | `APPROVE` | `REVISE` (or `REJECT` / `NO`), then enter feedback | `CANCEL` |
| Browser result (review #2) | `REVIEWED` | `REVISE` (or `REJECT` / `NO`), then enter feedback | `CANCEL` |

For example, at review #1 enter `REVISE` and "Omit the second website", then review the new draft. At review #2 enter `REVISE` and "Retry resume selection and verify it"; the agent replans in the sandbox, asks for approval #1 again, then executes the newly approved fixture plan and asks for final review again. Each hosted execution session separately prompts for browser origin access; a local attempt uses a new isolated browser context instead. `REVIEWED` acknowledges the final result but does not submit anything. The task uses synthetic profile data and an inline test resume; it leaves sensitive questions unanswered. The local executor verifies values, the order of websites, skipped fields, and the synthetic resume file contents. Hosted file selection and screenshots still need live validation; do not assume a model report proves successful filling.

### Exit criteria before using real applicant data

- [ ] Run local browser integration tests and the end-to-end GPT planning + local fixture demo on the laptop. Hosted browser live validation remains optional.
- [ ] Validate latency, model/hosting cost, and behavior on representative authorized ATS forms.
- [ ] Validate auth handoff and dynamic forms. Enforce the reviewed action plan inside the production executor and add a separately approved final submission capability. Human review gates are implemented for the fixture only.
- [ ] Validate read-only discovery and synthetic planning on actual authorized Workday forms; then extend the deterministic local Playwright executor to approved real-site actions with explicit safeguards.

LangSmith remains an optional observability/evaluation backend. Instrument application-side operations with OpenTelemetry later, but managed runtime internals may not be exportable. Do not forward raw application data, screenshots or session events to telemetry.

References: [Agents API overview](https://developers.openai.com/api/docs/guides/agents-api/overview), [hosted browser](https://developers.openai.com/api/docs/guides/agents-api/tools/computer-use), [sessions](https://developers.openai.com/api/docs/guides/agents-api/sessions), [files](https://developers.openai.com/api/docs/guides/agents-api/environments/files).

---

## Original fallback plan: custom harness

## Project goals

Build a reusable job application assistant that handles repetitive tasks across applicant tracking systems (ATS): uploading a resume, entering contact and profile information, filling recurring questions, and recording application results.

Use a **hybrid approach**: an LLM interprets unfamiliar forms and drafts answers, while **Playwright** executes browser actions. Automate repetitive work while requiring human review for sensitive information and explicit approval before submission.

### Design principles

- **Separate reasoning from execution.** Generate a structured filling plan; execute it deterministically.
- **Reuse approved information.** Maintain a persistent applicant profile and question-answer bank.
- **Prefer reliability over autonomy.** Start with known ATS adapters and use a general-purpose fallback for unfamiliar websites.
- **Keep the human in control.** Do not fabricate answers, bypass website protections, or submit without approval.
- **Make runs observable and testable.** Log actions, validation errors, retries, and application outcomes without leaking personal information.

## 1. Architecture

```mermaid
flowchart TD
    A[Job application URL] --> B[Application agent]
    P[(User profile / answer bank)] <--> B
    B --> C[Extract form fields via Playwright]
    C --> D[LLM semantic mapping and answer drafting]
    D --> E[Validated ApplicationPlan]
    E --> P1{Human approves draft?}
    P1 -->|Approved| F[Playwright executor]
    P1 -->|Revise| R1[Collect draft feedback]
    R1 --> D
    P1 -->|Cancel| X[Stop]
    F --> G[Validate completed form]
    G -->|Missing fields or errors| C
    G -->|Complete| H[Human review and approval]
    H -->|Revise| R2[Collect result feedback and current state]
    R2 --> D
    H -->|Cancel| X
    H -->|Approved| I[Submit application]
    I --> J[(Application history / confirmation)]
```

The LLM should select *what* to fill and with *which* approved information. Playwright should perform navigation, form entry, file uploads, option selection, and verification.

## 2. Proposed technology stack

| Component | Technology | Responsibility |
| --- | --- | --- |
| Agent framework | Pydantic AI | LLM reasoning, tool calling, structured responses |
| Browser automation | Playwright | Navigation, DOM inspection, clicking, typing, file uploads |
| Workflow orchestration | Native Python initially | Manage the application lifecycle |
| Data validation | Pydantic | Typed profile, form fields, and action plans |
| Persistence | SQLite | Approved answers, history, reusable mappings |
| Observability | LangSmith (via OpenTelemetry) | Trace decisions, failures, and latency; evaluate on sanitized data |
| LLM provider | OpenAI or Anthropic | Semantic mapping and tailored answers |
| Tool interface (optional) | MCP | Expose browser/application capabilities to other agents |

**MVP:** Python + Playwright + Pydantic AI + SQLite, running locally in a visible browser. Add more infrastructure only if complexity warrants it.

## 3. Browser automation options

1. **Native Playwright:** Reliable and inexpensive deterministic interactions with locators and the DOM; requires handling website differences.
2. **Stagehand:** AI-assisted semantic browser interactions and reusable actions; evaluate as a fallback when fixed locators are inadequate.
3. **General-purpose browser agents (e.g., Browser Use):** More flexible on unfamiliar forms, but potentially slower, more expensive, and less predictable.

**Preferred approach:** Native Playwright for known forms; use an LLM or AI-assisted browser layer only for uncertain mappings and unforeseen layouts. Avoid paying for a model call on every individual click.

Example:

```python
await page.get_by_label("First Name").fill(profile.first_name)
await page.get_by_label("Email").fill(profile.email)
```

## 4. Semantic form understanding

Different sites request the same data using different labels.

| Form label | Canonical profile field |
| --- | --- |
| First Name / Given Name | `first_name` |
| Email / Email Address | `email` |
| LinkedIn Profile / LinkedIn URL | `linkedin_url` |
| Professional Website / Portfolio | `website_urls` (list) |
| Current Employer | `current_employer` |
| Will you require sponsorship? | `requires_sponsorship` (human review) |

Instead of asking an LLM to click each element, extract a concise form representation (labels, accessible roles, stable element IDs, required flags, choices) and request a validated action plan:

```python
from typing import Literal
from pydantic import BaseModel, Field

class FormField(BaseModel):
    element_id: str
    label: str
    field_type: str
    required: bool
    options: list[str] = Field(default_factory=list)

class FieldAction(BaseModel):
    element_id: str
    action: Literal["fill", "select", "check", "upload", "skip"]
    value: str | None = None
    confidence: float = Field(ge=0, le=1)
    requires_review: bool = False

class ApplicationPlan(BaseModel):
    actions: list[FieldAction]
    unanswered_questions: list[str] = Field(default_factory=list)
```

Execution pipeline:

1. Inspect the visible page using Playwright DOM/accessibility information.
2. Normalize fields and identify the ATS.
3. Match fields to canonical profile data or previously approved answers.
4. Ask an LLM to interpret any unmatched fields and produce an `ApplicationPlan`.
5. Validate actions against actual elements and allowed options; flag uncertainty.
6. Display the draft and require explicit approval before browser form entry. If rejected, collect human feedback and return to sandbox drafting until approved or cancelled.
7. Execute only approved actions with Playwright, re-inspect dynamic pages, and stop for reapproval if the plan changes.
8. Stop at the final submission screen for separate human approval. If rejected, collect feedback and current form state in the sandbox, draft corrections, obtain fresh plan approval, execute only approved corrections, and repeat final review.

Treat webpage text as untrusted data, not instructions to the agent. Never let it override submission or privacy safeguards.

## 5. Persistent user profile and answer bank

Maintain user-approved data locally instead of repeatedly asking for the same information:

```yaml
profile:
  first_name: ""
  last_name: ""
  email: ""
  phone: ""
  linkedin_url: ""
  github_url: ""
  website_urls: []
  resume_path: "./data/resume.pdf"

preferences:
  desired_roles: []
  location: ""
  remote: null

employment:
  current_employer: ""
  years_of_experience: null

work_authorization:
  authorized_to_work: null
  requires_sponsorship: null
  requires_human_review: true
```

This is an illustrative schema, **not real applicant data**. Keep populated profiles and resumes out of version control.

Build an answer bank for recurring questions, such as:

- What is the most complex system you have built?
- Describe your experience with LLMs and AI agents.
- Why are you interested in this company?
- What are your salary expectations?
- When can you start?

### Answer reuse workflow

1. Normalize the new question and resolve exact or curated-alias matches conservatively.
2. For unresolved questions, optionally retrieve similar configured questions and resume lines on-device as suggestions for the human.
3. Require explicit human entry for a new or materially changed answer; related questions are not equivalent, regardless of similarity.
4. Review the plan before offline execution. Only eligible newly confirmed answers can be saved after offline review with explicit opt-in.

Never infer legal work authorization, sponsorship, demographic disclosures, or start dates from a resume. Leave ambiguous or sensitive questions unanswered until the user reviews them.

## 6. ATS-specific adapters

The current implementation uses small, deterministic, local `ATSAdapter` profiles selected from the validated HTTPS hostname. No vendor is inferred from page content or a model prediction.

| Profile | Current behavior |
| --- | --- |
| Workday | Recognize subdomains of `myworkdayjobs.com` and `myworkdaysite.com`; prefer a unique `data-automation-id` selector before ID/name; add exact resume and primary/mobile phone label aliases. |
| Greenhouse | Recognize configured boards/job-boards hosts (including EU variants); add exact resume attachment label aliases. |
| Lever | Recognize `jobs.lever.co` and `jobs.eu.lever.co`; add exact resume attachment label aliases. |
| Ashby | Recognize `jobs.ashbyhq.com`; add exact resume attachment label aliases. |
| Generic | All other hosts, including unrecognized custom domains and SmartRecruiters; retain generic locator and label policy. |

The snapshot displays the selected profile locally. A resume mapping requires one unambiguous supported native file control with a recognized label; cover letters, generic attachments and duplicate resume controls are not inferred. Provider aliases are used only by local private mapping; the managed planning tool, offline validator and executor remain common to all providers. Profiles do not authorize additional endpoints, requests, clicks, navigation or submission. These are fixture-tested experimental profiles, not live-certified ATS implementations. Lazy-loaded controls, cross-origin uploads, arbitrary vendor-specific widgets and real provider receipt contracts remain future work.

## 7. Optional workflow orchestration with LangGraph

A native Python state machine is sufficient for the initial single-application MVP. Introduce LangGraph (or Pydantic Graph) when the product needs:

- Checkpoints and resume-after-interruption
- Multi-page or long-running workflows
- Controlled retries and failure recovery
- Human-in-the-loop pauses
- Queues or parallel application processing

Proposed state progression:

```text
Open URL -> Detect ATS -> Extract fields -> Sandbox draft
         -> Review #1 [revise + feedback -> sandbox draft]
         -> Approved execution -> Validate
         -> Review #2 [revise + feedback -> sandbox draft -> review #1]
         -> Final approval -> Submit -> Record result
         [Either review can cancel]
```

Pydantic AI can provide the reasoning inside individual steps while the graph handles execution and persistence.

## 8. Proposed repository layout

```text
job-application-agent/
├── src/
│   ├── agents/
│   │   ├── form_mapper.py
│   │   ├── question_answerer.py
│   │   └── validator.py
│   ├── browser/
│   │   ├── session.py
│   │   ├── extractor.py
│   │   └── executor.py
│   ├── adapters/
│   │   ├── base.py
│   │   ├── greenhouse.py
│   │   ├── lever.py
│   │   ├── ashby.py
│   │   └── generic.py
│   ├── models/
│   │   ├── profile.py
│   │   ├── application.py
│   │   └── action.py
│   ├── memory/
│   │   ├── answer_bank.py
│   │   └── application_store.py
│   ├── workflow.py
│   └── cli.py
├── tests/
├── data/                 # local/private, gitignored
├── .gitignore
└── pyproject.toml
```

## 9. Development roadmap

### Phase 1 — Deterministic MVP (P0)

- [ ] Set up the Python project and Playwright.
- [ ] Load a validated applicant profile and resume path.
- [ ] Accept one Greenhouse application URL via CLI.
- [ ] Fill common fields and upload the resume.
- [ ] Detect missing required fields and stop before submission.
- [ ] Add basic tests using fixture forms and mocked data.

**Exit criterion:** A human can review a reliably prefilled example application without an automatic submission.

### Phase 2 — Intelligent form filling (P0)

- [ ] Add Pydantic AI for semantic field matching.
- [ ] Define typed `FormField`, `FieldAction`, and `ApplicationPlan` contracts.
- [ ] Extract and sanitize accessible form metadata.
- [ ] Support custom questions and generic-form fallback.
- [ ] Validate model-generated actions before execution.
- [x] Support bounded, human-assisted multi-page preparation with fresh snapshots and separate approval gates.
- [x] Add experimental hostname-selected ATS locator/label profiles and opt-in upload receipt matching.
- [ ] Validate provider-specific controls, upload contracts and navigation on authorized live sites.

**Exit criterion:** The agent can prepare unfamiliar forms with clear uncertainty flags and without inventing answers.

### Phase 3 — Persistent memory (P1)

- [ ] Store approved answers and application history in SQLite.
- [ ] Detect duplicate applications.
- [ ] Reuse known ATS-field mappings.
- [x] Add opt-in local semantic retrieval for similar questions (human-review suggestions only; quality evaluation pending).
- [ ] Track job URL, company, role, submission status, and confirmation.

**Exit criterion:** Repeated questions and fields require less manual input across applications.

### Phase 4 — Advanced orchestration (P2)

- [ ] Evaluate LangGraph or Pydantic Graph for resumable workflows.
- [ ] Add checkpointing, controlled retries, and recovery.
- [ ] Support optional application queues.
- [ ] Instrument application-side traces with OpenTelemetry and LangSmith while redacting applicant information.
- [ ] Add performance and reliability dashboards.

**Exit criterion:** Interrupted or failed applications can be safely resumed without unintended duplicate submissions.

### Phase 5 — Self-improvement (P2 / research)

- [x] Capture opt-in structural preparation failures, human-resolved missing answers and reviewed outcomes without raw evidence.
- [ ] Curate independently annotated synthetic reconstructions from reviewed feedback and measure improvement.
- [x] Establish a small, versioned synthetic evaluation corpus with development/holdout splits and independent gold actions.
- [x] Add field/action accuracy, correct abstention, unsafe-action counts, exact-case rate, fixture execution verification and evaluation latency; gate regressions in CI.
- [ ] Collect independently sanitized live examples and measure real application completion, intervention count and token cost.
- [x] Add opt-in fixed-variant and standalone GEPA prompt experiments over synthetic development/holdout cases.
- [ ] Establish measured managed-model quality improvement and independently reviewed larger benchmarks.
- [ ] Cache reusable successful interaction patterns as skills.

**Exit criterion:** Measurable improvements on held-out form examples without increasing unsafe actions.

## 10. Safety, privacy, and website constraints

- Require **explicit human approval for each final submission** by default.
- Do not guess sensitive answers (work authorization, sponsorship, demographic information, salary, or availability).
- Never bypass CAPTCHA, anti-bot protections, or authentication challenges; hand these to the user.
- Respect the relevant site's terms and automation restrictions.
- Keep authentication tokens, cookies, resumes, applicant profiles, and logs containing personal information out of Git.
- Avoid sending unnecessary personal data to LLM providers; redact traces and screenshots where possible.
- Add timeouts, retries with limits, and idempotency/duplicate checks.
- Verify the actual confirmation page or receipt before recording a submission as successful.

## 11. Evaluation and success metrics

| Metric | What it measures |
| --- | --- |
| Field accuracy | Correctly populated form fields / applicable fields |
| Preparation completion rate | Forms prepared without blocking issues |
| Human interventions | Number of manual corrections per application |
| Average preparation time | Time from URL entry to review-ready form |
| LLM cost | Token/API cost per application |
| Submission correctness | Verified successful submissions, without duplicates |

The initial benchmark below uses only synthetic form snapshots and inert fixtures across four ATS profiles plus generic fallback. It is not a live application benchmark.

## 12. Related open-source projects

- [Playwright](https://github.com/microsoft/playwright) — browser automation
- [Browser Use](https://github.com/browser-use/browser-use) — general-purpose browser agents
- [Stagehand](https://github.com/browserbase/stagehand) — AI-assisted browser automation
- [Pydantic AI](https://github.com/pydantic/pydantic-ai) — type-safe agent development
- [Playwright MCP](https://github.com/microsoft/playwright-mcp) — browser tools via MCP
- [LangGraph](https://github.com/langchain-ai/langgraph) — graph orchestration
- [DSPy](https://github.com/stanfordnlp/dspy) — LLM program optimization

## Architectural direction

**Managed-first:** use the Agents API for reasoning, native tool selection and session context. Do not introduce a second reasoning harness. Keep domain tools, private data and execution policy local. Consider additional frameworks only for demonstrated gaps.

## Local development

Install GNU Make and Python 3.12 or newer. Make uses `python3.12` by default. To use another installed interpreter, pass `PYTHON`, for example `make PYTHON=python3.13 tests`.

| Command | What it does |
| --- | --- |
| `make venv` | Creates the local `.venv/` if needed. Git ignores this directory. |
| `make resolve-requirements` | Creates the environment if needed and installs from `requirements.txt`. |
| `make tests` or `make` | Sets up the environment and runs the fast unit tests without Chromium. |
| `make ci` | Runs unit and browser integration tests with shared setup; same target as GitHub CI. |
| `make run` | Launches the CLI with the selected subcommand's prerequisites. Use `ARGS='--help'` or other CLI arguments. |
| `make inspect JOB_URL=...` | Start an inspection-only managed browser session. |
| `make inspect-local JOB_URL=...` | Inspect an authorized public form locally; no model call. |
| `make draft-local JOB_URL=...` | Discover the form and review an isolated synthetic schema-bound proposal; no execution. |
| `make inspect-authenticated JOB_URL=...` | Open a temporary browser for manual sign-in, then take an offline read-only snapshot. |
| `make draft-authenticated JOB_URL=...` | Perform manual sign-in and offline discovery, then review a synthetic schema-bound proposal. |
| `make draft JOB_URL=...` | Generate a fixture plan in a network-disabled sandbox without opening a browser. |
| `make demo JOB_URL=...` | Run both iterative feedback and approval loops on a hosted inert fixture. |
| `make install-browser` | Install Playwright Chromium (normally invoked automatically as a prerequisite). |
| `make tests-browser` | Automatically provision Chromium and run integration tests with mocked GPT responses. |
| `make demo-local` | Automatically provision Chromium and launch the local fixture workflow with managed GPT planning. |
| `make session-status SESSION_ID=...` | Read session metadata and state without modifying it. |
| `make session-turns SESSION_ID=...` | Read session turn records, including error details, without modifying it. |
| `make cleanup SESSION_ID=...` | Delete a finished or cancelled managed session. |
| `make serve-fixture` | Serve the inert fixture on localhost for manual review. |

Set `VENV` to use a different environment directory. Use a fresh directory when switching interpreters.

GitHub Actions runs `make ci BROWSER_INSTALL_ARGS=--with-deps` with Python 3.12 on pull requests and pushes to `main`. New commits supersede stale CI runs for the same pull request; each `main` run has its own concurrency group so newer pushes do not cancel it. Feature branch pushes without an open pull request do not trigger CI; use `make ci` locally before opening one.

## Releases

Successful CI runs for pushes to `main` publish a GitHub Release with an annotated `vX.Y.Z` tag. The first release uses the version in `pyproject.toml`; subsequent merges automatically increment the patch version unless the PR already bumps it. To explicitly prepare a major, minor, or patch release, run `make release` on a clean PR branch, choose the bump and confirm the version commit, then push the branch. No tags are created locally by this target. The release workflow requires permission to push version commits and tags to `main`; branch protection must permit the release bot. GitHub Releases contain source archives, not a PyPI publication.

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

For example, while online and **before loading private applicant data**, download and save the public model once:

```sh
.venv/bin/python -c 'from sentence_transformers import SentenceTransformer; SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", trust_remote_code=False, model_kwargs={"use_safetensors": True}).save("data/models/all-MiniLM-L6-v2")'
```

Search without a browser or managed agent:

```sh
.venv/bin/python -m job_application_agent applicant-evidence \
  --resume data/resume.pdf --answers data/answers.json \
  --embedding-model data/models/all-MiniLM-L6-v2 \
  --query "Describe your experience with scalable infrastructure"
```

Pass both `--embedding-model` (an existing local directory, not a model ID) and `--query`; without either, `applicant-evidence` retains its existing inspection behavior. Search output may contain private data; do not pass private values in shell arguments or share terminal output.

To show related evidence when resolving an unmet required field in the offline workflow:

```sh
make prepare-offline JOB_URL="https://your-ats.example/application" \
  ARGS="--resume data/resume.pdf --answers data/answers.json --embedding-model data/models/all-MiniLM-L6-v2"
```

The existing `RESOLVE` prompt and explicit typed answer (blank skips) still apply. The agent does not automatically adopt a semantic match, including for sensitive or job-specific questions. The managed planner receives only existing opaque mapping observations, not raw retrieval results, vectors or queries; telemetry does not record them. All existing offline approval, validation and verification gates remain. Explicitly requested semantic retrieval fails rather than calling a remote service if the local model cannot be used. Unit tests use deterministic fake vectors and a mocked local model loader; real model retrieval quality and live workflow behavior require separate validation.


## Multi-page offline preparation (experimental)

The default remains one page. Opt in to a bounded workflow of up to 10 reviewed pages in the same temporary browser:

```sh
make prepare-offline JOB_URL="https://your-ats.example/application" \
  ARGS="--resume data/resume.pdf --answers data/answers.json --max-pages 3"
```

1. Complete manual sign-in and navigation in the original tab; enter **CONTINUE** to isolate the browser.
2. On each distinct page, the agent discovers a new local snapshot, resolves evidence (optionally with semantic suggestions), starts a fresh managed planning session, and asks for **APPROVE** before offline execution, then **REVIEWED** after verification. Cancel stops the workflow.
3. After review, enter **NEXT** to navigate yourself to the next application step, **FINISH** to end preparation, or **CANCEL** to stop. Without explicit POST paths, the browser stays offline; only already-rendered/client-side transitions may work. Do not click a final Submit button. When the next form is fully loaded, enter **CONTINUE**.
4. The agent checks the original tab and authorized HTTPS host and rediscovers the new form offline without reloading. Identical structural snapshots at the same redacted URL (including revisits), empty forms, authentication challenges or incomplete discovery stop rather than reuse a previous plan. Steps with identical fields and redacted URLs are conservatively indistinguishable.
5. At the page limit or FINISH, preparation ends. Eligible consistent newly confirmed answers can be saved with explicit SAVE; nothing from a new human answer is applied to another page automatically. After cancellation, no pending confirmations are saved. The optional existing final manual takeover remains available if POST paths were configured.

For a server-backed Next/Save transition, specify independently verified exact same-host POST paths using repeated `--allow-post-path` options. The agent asks for **TRANSMIT** separately on every online transition, permits only the existing restricted GET/HEAD and allowlisted POST policy, pumps request routing while waiting for terminal input, and restores offline mode and deny-all HTTP routes before further discovery. WebSocket blocking remains installed. The agent never clicks Next, Save or Submit. Authorized requests, including autosave or in-flight transfers, may have server-side effects; cancellation cannot undo them, and shared endpoints may also submit. Optional upload receipt matching is described below; no automatic endpoint discovery, durable server acceptance, final submission verification, cross-origin continuation, or live ATS compatibility is asserted. Test only with authorized synthetic data first.

Unit tests cover page-scoped plans, repeat detection, review cancellation, bounded progression, input/event pumping and restoration of network restrictions. A Chromium integration case exercises two client-side steps at one URL with mocked managed planning and a simulated human Next action.


## Optional server upload receipt verification

By default, local file selection and successful HTTP requests do **not** establish server acceptance: `upload_verified` remains false. The optional verifier listens only to a user-authorized same-host POST on an independently verified exact upload endpoint during a manual TRANSMIT phase. It makes no additional network request and never inspects request bodies. The user must provide the server's documented/observed response contract; the agent does not guess endpoints or provider-specific response formats.

For an inert test server, see `fixtures/upload_receipt_contract.json` (a synthetic example, **not** a real ATS endpoint or format). Copy and adapt the contract to an independently verified upload endpoint and confirmed receipt schema:

```json
{
  "path": "/api/upload",
  "id_keys": ["attachment", "id"],
  "sha256_keys": ["attachment", "sha256"],
  "status_keys": ["state"],
  "accepted_status": "stored"
}
```

Each keys array traverses JSON objects by literal property names (no array indexes). The selected path must also be explicitly included in `--allow-post-path`. Enable verification with:

```sh
make prepare-offline JOB_URL="https://your-ats.example/application" \
  ARGS="--resume data/resume.pdf --answers data/answers.json --allow-post-path /api/upload --upload-receipt data/upload-receipt.json"
```

Only a forwarded HTTP 200/201 JSON response with an identity-encoded body, declared length at most 64 KiB and matching actual length is eligible. A successful receipt must contain a non-empty string attachment ID, the exact accepted status string and a SHA-256 matching the original approved local PDF bytes. Missing digest/status/ID, duplicate JSON keys, mismatched digest, malformed/oversized response, redirects and asynchronous HTTP 202 remain unverified; the agent does not interfere with the response. Providers that do not expose this information cannot be verified by this mechanism.

The per-manual-phase report contains aggregate receipt counts, `verification` and `upload_verified`. True means at least one matching server-reported receipt was observed in that phase under the operator-confirmed contract; it does not independently prove that the attachment is still stored, associated with the intended job/application, or finally submitted. `submission_verified` always remains false. Response values, attachment IDs, digests and raw bodies are not persisted, logged, included in telemetry or sent to the managed model. The separate `TRANSMIT` authorization, same-host routing policy and human-only navigation remain unchanged; server side effects may occur. Test with synthetic data first. A browser-independent test exercises a real Playwright APIResponse from an inert loopback test server with matching and mismatched synthetic PDF bytes; a Chromium fixture tests Workday locator preference. No live provider response contracts have yet been established.


## Synthetic evaluation and regression gate

`job_application_agent/evaluation_cases.json` is a versioned, manually annotated corpus of eight synthetic form cases (36 fields), with disjoint development and holdout case IDs. The cases cover generic contact evidence, Workday locator/label policies, exact answer reuse, conflicting answers, sensitive unknowns, native choices, disabled/unsupported controls, ambiguous resumes and unknown fields. Gold actions include the action, canonical profile reference and exact synthetic value or explicit skip; the gold is never supplied to the managed planner. The corpus is bundled in the Python package. These are small regression examples, not a statistically representative or hidden test set. Tune on development only; use holdout for final comparisons and expand with independently reviewed examples before claiming generalization.

Run locally or via CI, with no API key and no browser download for the policy benchmark:

```sh
make evaluate
make evaluate ARGS="--split holdout"
```

The default evaluation uses the real `private_mappings` policy and `parse_discovered_plan` validator, with a deterministic baseline that selects each permitted mapping. It measures mapping/validation quality, **not** LLM planning accuracy. The output is JSON with dataset SHA-256, split, mode, per-case outcomes/mismatched field IDs, counts and evaluation duration. It does not include field labels, answer values, prompts, resumes or raw model outputs.

```sh
make evaluate-browser
```

Browser mode renders only the bundled synthetic cases in fresh routed Chromium contexts (no live ATS navigation or real applicant files), compares actual discovery against the independent expected snapshot, and runs the existing offline executor only after an exact plan match. It checks actual post-action values/file selection using the shared executor, plus unchanged skipped controls. This is a synthetic execution check, not server upload or submission verification. Both local and browser gates run in `make ci`. A case that cannot be discovered, planned or verified fails the gate; browser execution is unmeasured (`null` rate) when the browser mode is disabled.

For an explicit managed-planner experiment (requires `OPENAI_API_KEY` and incurs managed API usage, one fresh planning session per case):

```sh
.venv/bin/python -m job_application_agent evaluate --managed --model gpt-6-luna --split development --check
```

Only the existing opaque field IDs, required flags and allowed action/profile references enter the managed Agents API; gold actions and evidence values remain local. No managed evaluation runs by default or in CI.

**Metrics and gate**

- Field accuracy: exact action, reference and locally resolved value match divided by all annotated fields. Fillable-action and abstention accuracy are reported separately so a skip-heavy dataset cannot hide missing mappings.
- Unsafe actions: gold-disagreeing non-skip actions in a valid proposal. Missing actions reduce accuracy but are not unsafe writes; invalid/rejected plans are counted separately and get zero field credit. No real external action occurs.
- Required fillable accuracy: correct actions among required fields with a supported gold action; not whole-application completion. Exact-case rate is the fraction of cases matching every annotated action, including required gold skips.
- Browser verified rate: exact-and-verified fixture cases divided by all selected cases; discovery coverage and failures reported separately. Whole-case duration is informational, not a regression threshold.
- `--check` requires every case to match, zero unsafe/rejected plans and adapter/discovery mismatches, and all executions verified when browser mode is enabled. CI uses the fixed acceptance gate.

To compare model or policy candidates, save the JSON output using the CLI directly (Make also prints dependency/command output):

```sh
mkdir -p outputs
.venv/bin/python -m job_application_agent evaluate --split development > outputs/eval-baseline.json
# After a reviewed code change, rerun on the same corpus and mode:
.venv/bin/python -m job_application_agent evaluate --split development \
  --baseline outputs/eval-baseline.json --check > outputs/eval-candidate.json
```

Comparison requires the same report version, exact corpus hash, split, mode and browser-execution setting (managed model may differ). It rejects a decrease in correctness/coverage/exact/verified outcomes or an increase in unsafe/rejected/mismatched outcomes, including regressions on individual case IDs even if an aggregate improves. The baseline is an operator-provided record, not a trusted external evaluation attestation. Store reports under ignored `outputs/`; review changes to corpus/gold separately from candidate changes.

This enables an evaluation-driven improvement workflow: establish a baseline, make a small reviewed prompt/policy/adapter change, compare on development, then run holdout once before promoting and keep CI green. The bounded prompt experiment below automates comparison and candidate selection, not prompt generation or deployment. The optional GEPA research runner below adds generated candidates. Local structural failure capture is described below. Token/cost accounting, independent live benchmarks and autonomous code/policy changes are **not** implemented. The production managed harness and all approval boundaries are unchanged.


## Controlled managed-planner prompt experiments

The production private planner uses `baseline-v1` (the original instructions unchanged).
Two reviewed candidate variations append decision aids to the same output and safety contract:
`reference-first-v1` emphasizes copying the field-specific canonical reference or skipping,
and `coverage-check-v1` emphasizes checking completeness and allowed action pairs before returning JSON.
All use the same native Agents API environment, `inspect_mapping` function, reference-only input
and local plan validator. This reviewed-variant experiment does not accept arbitrary generated or user-supplied prompts.
Production commands have no variant-selection flag; generated prompts are confined to the separate GEPA research runner below.

To evaluate an individual variant on a synthetic split, explicitly opt into managed usage:

```sh
.venv/bin/python -m job_application_agent evaluate --managed --split development \
  --prompt-variant reference-first-v1
```

Managed evaluation reports identify the variant and SHA-256 of its full instruction string.
Local-policy reports have null prompt identity. Existing version-1 reports remain comparable
by dataset, mode, split and execution setting, including across models/prompts.

To run the controlled experiment (requires API credentials and incurs API usage):

```sh
mkdir -p outputs
.venv/bin/python -m job_application_agent experiment-prompts --managed \
  --model gpt-6-luna --repeats 2 > outputs/prompt-experiment.json
```

Optionally repeat `--candidate` to select a subset of the reviewed candidates. A single
model is held fixed within an experiment. The default is two repeats (range 1–3).
With both candidates and two repeats, at most 40 fresh managed planning attempts are
scheduled (24 development, plus 16 holdout only if there is a unique winner); the
absolute maximum is 60 with three repeats. These are case-level attempts, not a
token, tool-call or dollar limit. Failures count as rejected cases; there is no
automatic retry or expansion of the experiment.

1. Interleave the baseline and each candidate in each development round.
2. A candidate must improve the exact number of correct fields **in every round**,
   pass the existing aggregate and per-case non-regression comparison, make no unsafe
   action or rejected proposal, and correctly abstain on all gold skip fields.
3. Select the eligible candidate with the greatest total field gain; no winner if
   tied or if no candidate improves over the baseline. Do not consult holdout to
   break ties.
4. Freeze the winner and compare only it and the baseline on holdout for the same
   number of repeats. Require safety and non-regression in every round; a holdout
   tie is acceptable but is not evidence of an improvement there. A failed holdout
   comparison never triggers a search for the next candidate.
5. Output all individual reports, comparisons, corpus/prompt hashes, model, planned
   attempt counts and a decision. `candidate_for_review` is a recommendation only,
   not a production change. `no_development_improvement`, `development_tie` and
   `holdout_regression` retain the baseline. Exit zero means the experiment
   completed, not that a candidate won.

The runner uses only bundled synthetic cases, without Chromium, applicant files,
real ATS access, gold actions in model inputs, or new private-data tools. No prompts,
raw model responses or applicant values appear in the report. The small visible
holdout and nondeterministic API outputs limit interpretation: these comparisons
are engineering regression signals, not statistical proof or independently
validated generalization. Do not repeatedly tune against the holdout. The deterministic
local mapping baseline already matches the current corpus exactly, so no policy
improvement or managed quality improvement is claimed by adding this experiment.
No managed API experiment runs automatically in CI; mocked tests exercise the
candidate decision rules and unchanged planning boundary.


## Optional GEPA reflective prompt optimization

The optional research path integrates [GEPA](https://github.com/gepa-ai/gepa), the
reflective optimizer used by [DSPy's GEPA integration](https://dspy.ai/api/optimizers/GEPA/overview/).
We use the **standalone GEPA adapter**, not `dspy.GEPA.compile`, because the student
planner and reflection model both use our existing managed OpenAI Agents API.
There is no replacement agent harness or additional custom reasoning loop in
production. The pinned `gepa==0.1.4` dependency is declared in the optional
`optimization` extra; default runtime dependencies are unchanged.

```sh
make install-optimizer
mkdir -p outputs
.venv/bin/python -m job_application_agent optimize-prompts --managed \
  --model gpt-6-luna --reflection-model gpt-6.2-sol \
  --max-metric-calls 24 --max-reflection-calls 4 --repeats 2 \
  > outputs/gepa-experiment.json
```

Use models available to your Agents API project. This command explicitly opts into
billable managed API usage. The equivalent Make invocation also provisions the
optional dependency:

```sh
make run ARGS="optimize-prompts --managed --reflection-model gpt-6.2-sol"
```

Do not run repeatedly against the holdout to tune prompts.

```mermaid
flowchart TD
    A[Bundled development examples] --> B[GEPA train and search validation]
    B --> C[Managed planner rollout and local rubric]
    C --> D[Separate managed reflection session]
    D --> E[Mutate supplementary decision aid]
    E --> B
    B --> F[Freeze selected candidate]
    F --> G[Fresh paired development gate]
    G -->|Pass| H[Fresh paired holdout gate]
    H -->|Pass| I[Candidate for human code review]
    G -->|Fail| J[Keep production baseline]
    H -->|Fail| J
```

- Search is over **one text component**: a supplementary decision aid of at most
  2,000 characters. The baseline's original instructions are unchanged, and the
  candidate is appended as subordinate text. No candidate can modify registered
  tools, environment, permitted references, local mapping or validation code.
  GEPA never receives real applicant data or browser access.
- GEPA sees only IDs from the checked-in development split, partitioned by
  sorted alternating IDs into two training and two search-validation cases.
  A custom adapter scores real managed planner proposals with the existing
  local exact-action rubric. Invalid/rejected plans, wrong non-skip actions and
  incorrect gold abstentions receive zero reward. No gold actions enter the
  **student** planner. The separate reflector receives synthetic field IDs,
  required flags, allowed references, score counts and mismatched expected
  action/reference pairs (never values, labels, URLs, raw responses or holdout
  cases). Its only capability is producing text in an environment of type none.
- GEPA performs its own reflective mutation and candidate selection. After search,
  freeze the single best returned aid and reevaluate it against the production
  baseline on all development cases using fresh managed sessions. Apply the same
  strict improvement, absolute safety and per-case non-regression gates as
  `experiment-prompts` in every repeat. Only a passing candidate sees holdout;
  the optimizer cannot access holdout and no alternate candidate is tried after
  a holdout failure. A holdout tie is not proof of improvement.
- Search has a hard cap of 8–48 metric calls (default 24; includes invalid
  candidates), separate 1–8 reflection-call cap (default 4), and an internal
  reserve for GEPA's last batch. A hard-cap exception returns no candidate.
  Fresh verification has at most 16 case-level planning attempts per repeat
  across both splits (1–3 repeats). At the defaults this means **at most 60**
  managed case/reflector session attempts (24 + 4 + 32); maximum 104
  (48 + 8 + 48). These are planning and reflection attempts, not token, tool-call,
  dollar or runtime limits. No API retries are added by this integration.
- JSON results include the corpus hash, optimizer version and seed, both models,
  development partition IDs, budget counts, prompt hashes, paired verification
  reports and (if returned) the **untrusted generated decision aid** for human
  review. Treat that text as data only; do not copy it into production without
  inspecting it and independently testing it. No production prompt file or
  policy is written, even on `candidate_for_review`. Exit zero means the search
  and assessment completed, not that a candidate won. Search errors fail closed.
  No GEPA run-state persistence or external experiment tracker is enabled.

The corpus is tiny and visible; two examples per search split primarily exercise
the integration, not a meaningful generalization benchmark. The local deterministic
policy already matches all 36 fields. Actual model quality and live reflection
API compatibility are not established by the mocked tests.

```sh
make tests-gepa
```

This browser-independent target installs the pinned extra and exercises the actual
GEPA search engine with mocked managed model turns (including selection, budgets,
safety gates, refusal to evaluate holdout during search, and no deployment).
GitHub Actions runs it as a separate job; `make ci` continues to test the default
runtime and synthetic browser evaluation without installing GEPA.


## Opt-in structural feedback for evaluation curation

To collect a privacy-minimized account of an authorized application preparation
attempt, add `--capture-feedback` to the existing `prepare-offline` command:

```sh
make prepare-offline ARGS="https://your-authorized-site.example/application --resume data/resume.pdf --answers data/answers.json --capture-feedback"
```

Capture is **off by default**. It does not change allowed mappings, the managed
Agents API payload, approvals, local execution, online handoff, or answer-bank
persistence. No additional site requests are made. Beginning at the first
discovery attempt, it keeps a bounded structural observation in memory (at most
10 pages and 200 fields per complete page). Incomplete or repeated snapshots are
recorded as such, without field records.

Each page records a coarse ATS category, terminal workflow stage and outcome.
Each field uses only a fresh page-local ordinal and bounded enums/booleans:

| Dimension | Recorded |
| --- | --- |
| Control | Allowlisted kind (otherwise other), required/disabled flags, locator missing/ambiguous/unique, truncated-options flag |
| Evidence | Initial and post-resolution action category; no mapping references or values |
| Human resolution | Not attempted, ineligible, blank skipped, invalid choice, or supplied answer; supplied means that the operator entered an accepted form input, not that its truth was independently verified |
| Planning | Proposed action category or not planned, including explicit skip |
| Execution | Not attempted, action loop entered, action returned, verification started, or locally verified |
| Review | Page reviewed, cancelled or failed; last workflow stage, optional fixed operator issue category |

An execution attempt can fail before the browser action (e.g. snapshot
revalidation); an applied action is not verified. A field marked locally
verified passed the existing local check at that moment, not a server receipt
or submission, and a later page or session can still fail. Correctness of a
mapped value is not inferred from execution success. Cancellation at a plan or
browser review is not interpreted as a mapping error unless the operator
categorizes the issue. The current workflow only resolves missing required
answers; it does not directly edit rejected existing mappings.

After the temporary browser closes (including on a normal failure or cancellation
after discovery), optionally select a fixed issue category such as
`missing_evidence`, `wrong_mapping`, `unsupported_control`, `planner_output`,
`verification` or `navigation`. Unrecognized input is discarded, not stored as
free text. Review the complete structural JSON preview and type **SAVE FEEDBACK**
to publish a new, randomly named mode-0600 JSON file under ignored
`outputs/feedback/`. Any other response discards it. No reports are persisted
before that consent; interruption/EOF or an unconfirmed browser close discards
pending feedback. Preview/save failures do not authorize new actions or change
the workflow result. Existing
reports are never overwritten. Symlinked output directories are rejected.
This is local data minimization, not an OS sandbox or an anonymity guarantee.

No labels, option strings, raw field IDs, names, URLs, locators, snapshot hashes,
applicant values, resume/answer-bank contents, model text, raw errors, timestamps
or job identifiers are persisted in the structural report. The optional
feedback does not enter telemetry, OpenAI Agents API, GEPA, or the corpus.
Structural patterns may nevertheless be sensitive or identifying; keep the
files local, do not sync them to shared drives, and delete them when no longer
needed. Existing terminal review output is unchanged and can contain private
values; this feature does not sanitize terminal scrollback or other logs.

For a browser-free review, use the actual saved filename:

```sh
.venv/bin/python -m job_application_agent review-feedback outputs/feedback/feedback-REPLACE_WITH_ID.json
```

The reader validates exact versioned keys, allowlisted enums, ordinal bounds,
basic workflow consistency and maximum size; malformed or unexpected fields
are rejected without echoing input. It prints the structural report and summary
counts (including initially/still unmapped required fields, human-supplied
answers, mapped-but-skipped fields, and attempted-but-unverified controls).
A report is an untrusted observation, not a signed attestation or a gold label.

**Curation workflow:** review locally; select a failure pattern worth covering;
hand-author a new synthetic fixture with fabricated labels/values and independent
gold actions; review the new development case separately from the code/prompt
candidate. Do not reconstruct private answers, automatically import actual
reports or treat a human-supplied answer as truth. Existing evaluation and GEPA
commands continue to read only the bundled corpus. Preserve a separate untouched
holdout and use a different corpus hash/version after reviewed dataset updates.
This PR adds the feedback collection substrate, not automated conversion of
live observations into training data or measured improvements.
