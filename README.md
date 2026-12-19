# job-application-agent

A one-click agent intended to simplify & streamline job applications by automating repetitive form filling and uploads. The current CLI displays help.

> **Status:** Planning / proposed architecture. Features described below are not yet implemented.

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
    E --> F[Playwright executor]
    F --> G[Validate completed form]
    G -->|Missing fields or errors| C
    G -->|Complete| H[Human review and approval]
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
| Observability | Pydantic Logfire | Trace decisions, failures, and latency |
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
| Professional Website / Portfolio | `website_url` |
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
6. Execute with Playwright, re-inspect dynamic pages, and verify results.
7. Stop at the final submission screen for human approval.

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
  website_url: ""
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

1. Normalize the new question and search the approved answer bank (exact matching first, semantic similarity later).
2. If a strong answer exists, reuse or adapt it within the question's constraints.
3. Otherwise, draft a response grounded in the resume and known profile.
4. Require user approval for any new or materially changed response.
5. Save approved question/answer pairs for future applications.

Never infer legal work authorization, sponsorship, demographic disclosures, or start dates from a resume. Leave ambiguous or sensitive questions unanswered until the user reviews them.

## 6. ATS-specific adapters

Prefer reusable, testable adapters for common applicant tracking systems:

| ATS | Priority | Initial complexity estimate |
| --- | --- | --- |
| Greenhouse | P0 | Low |
| Lever | P0 | Low |
| Ashby | P0 | Low–medium |
| Workday | P1 | High |
| SmartRecruiters | P1 | Medium |
| Custom career sites | P2 | Variable |

Complexity rankings are preliminary engineering estimates, not benchmarks.

```python
from typing import Protocol

class ATSAdapter(Protocol):
    async def detect(self, page) -> bool: ...
    async def extract_fields(self, page) -> list[FormField]: ...
    async def execute(self, page, plan: ApplicationPlan) -> None: ...
    async def validate(self, page) -> list[str]: ...
```

Detect the ATS and select an adapter. Fall back to generalized semantic extraction for unsupported websites. Favor accessibility-based selectors and avoid brittle positional selectors when possible.

## 7. Optional workflow orchestration with LangGraph

A native Python state machine is sufficient for the initial single-application MVP. Introduce LangGraph (or Pydantic Graph) when the product needs:

- Checkpoints and resume-after-interruption
- Multi-page or long-running workflows
- Controlled retries and failure recovery
- Human-in-the-loop pauses
- Queues or parallel application processing

Proposed state progression:

```text
Open URL -> Detect ATS -> Extract fields -> Generate plan
         -> Fill form -> Validate -> [Retry if needed]
         -> Human approval -> Submit -> Record result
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
- [ ] Handle dynamic forms and multiple pages.

**Exit criterion:** The agent can prepare unfamiliar forms with clear uncertainty flags and without inventing answers.

### Phase 3 — Persistent memory (P1)

- [ ] Store approved answers and application history in SQLite.
- [ ] Detect duplicate applications.
- [ ] Reuse known ATS-field mappings.
- [ ] Add semantic retrieval for similar questions.
- [ ] Track job URL, company, role, submission status, and confirmation.

**Exit criterion:** Repeated questions and fields require less manual input across applications.

### Phase 4 — Advanced orchestration (P2)

- [ ] Evaluate LangGraph or Pydantic Graph for resumable workflows.
- [ ] Add checkpointing, controlled retries, and recovery.
- [ ] Support optional application queues.
- [ ] Instrument traces with Logfire while redacting applicant information.
- [ ] Add performance and reliability dashboards.

**Exit criterion:** Interrupted or failed applications can be safely resumed without unintended duplicate submissions.

### Phase 5 — Self-improvement (P2 / research)

- [ ] Collect failures, corrections, and approved successful mappings.
- [ ] Create an offline evaluation dataset from sanitized examples.
- [ ] Measure field accuracy, completion rate, intervention count, latency, and token cost.
- [ ] Investigate DSPy / GEPA for prompt or policy optimization.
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

Start with explicit acceptance tests on representative Greenhouse pages, then expand coverage to other ATS providers.

## 12. Related open-source projects

- [Playwright](https://github.com/microsoft/playwright) — browser automation
- [Browser Use](https://github.com/browser-use/browser-use) — general-purpose browser agents
- [Stagehand](https://github.com/browserbase/stagehand) — AI-assisted browser automation
- [Pydantic AI](https://github.com/pydantic/pydantic-ai) — type-safe agent development
- [Playwright MCP](https://github.com/microsoft/playwright-mcp) — browser tools via MCP
- [LangGraph](https://github.com/langchain-ai/langgraph) — graph orchestration
- [DSPy](https://github.com/stanfordnlp/dspy) — LLM program optimization

## Recommendation

**Build the smallest reliable version first:** local Python + Playwright + Pydantic AI + SQLite, with one application at a time and approval before submission. Add LangGraph, MCP, remote browsers, or DSPy only when the corresponding need emerges.

## Local development

Install GNU Make and Python 3.12 or newer. Make uses `python3.12` by default. To use another installed interpreter, pass `PYTHON`, for example `make PYTHON=python3.13 tests`.

| Command | What it does |
| --- | --- |
| `make venv` | Creates the local `.venv/` if needed. Git ignores this directory. |
| `make resolve-requirements` | Creates the environment if needed and installs from `requirements.txt`. |
| `make tests` or `make` | Sets up the environment and runs the test suite. |
| `make run` | Sets up the environment and launches `python -m job_application_agent`. |

Set `VENV` to use a different environment directory. Use a fresh directory when switching interpreters.

GitHub Actions runs `make tests` with Python 3.12 on branch pushes and pull requests.
