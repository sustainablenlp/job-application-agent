# Application tools and orchestration

## 1. Runtime boundaries

```mermaid
flowchart LR
    subgraph Local["Local Python / operator"]
      R[PDF + local answer bank] --> E[Extract, retrieve, match]
      H[Human I/O] <--> E
      E --> P[Permitted actions with private values]
      P --> T[Opaque mapping adapter]
      V[Validator] --> A[Approval]
      H <--> A
      A --> B[Playwright Chromium]
      B --> Q[Review / answer memory]
      H <--> Q
      Q --> R
    end
    subgraph Managed["OpenAI Agents API, environment none"]
      M[Reference-only planner]
      S[Optional semantic search / no tools]
    end
    E -->|Preview + SEARCH consent: query and source text| S
    S -->|Candidate IDs only| E
    T <-->|inspect_mapping: action + reference only| M
    M -->|Plan references| V
    B <-->|Restricted human-only online phases| W[Authorized application host]
```

The orchestrator owns local evidence, deterministic decisions, native function responses, approvals and browser state; the managed session owns reasoning/tool selection for the action plan. The production planner sees sanitized action types, required flags and opaque field/profile references. An independent, optional managed semantic-search session receives only the exact previewed query, resume excerpts and question labels after user consent; it has no tools and does not receive stored answer values as fields. The browser, filesystem, answer memory, resume and general network tools are **not** registered with the managed agent. No Python planning loop or MCP server is required. The native protocol still needs live validation with real Agents API credentials.

## 2. Public tool inventory

`job_application_agent/tools.py` defines the canonical Python interface, `TOOL_CATALOG`, and the native/local evidence function schemas. The checkout-root `tools.py` re-exports that interface. Import the package from installed code; inspect the complete catalog via `make run ARGS=tools`. Internal modules implement the actual behavior; the public functions are local orchestration interfaces, not a capability grant to an LLM.

| Group | Public function | Purpose / boundary |
| --- | --- | --- |
| Resume | `read_resume` | Read extractable PDF text locally. |
| | `extract_resume` | Extract email, phone, URLs, LinkedIn profile candidates and recognized verbatim resume sections. |
| | `resume_status` | Compare PDF digest to cache: new, updated, unchanged or refresh_required. |
| | `load_resume_evidence` | Ask whether matching resume is unchanged; confirm reuse or re-extract. |
| Evidence | `load_common_answers` | Parse JSON strings/nulls; reject duplicate keys. |
| | `evidence_session` | Local private evidence dispatcher; optionally bind consent-gated managed retrieval. |
| | `lookup_common_answer` | Exact or curated alias lookup with provenance. |
| | `search_resume` | Verbatim keyword evidence. |
| | `search_semantic_evidence` | Separate, explicitly authorized LLM search for verbatim resume excerpts and equivalent question references; resolve selected IDs locally. |
| | `map_fields` | Match evidence to supported observed controls and construct local permissions. |
| Human | `needs_human_input` | Identify unresolved required/eligible optional questions. |
| | `confirm` | Fixed confirmation/cancellation token. |
| | `ask_questions` | Local text/choice/checkbox/radio answer entry; blank skips. |
| | `merge_reviewed_answers` | Exclude conflicts and obvious nonportable/sensitive answers. |
| | `remember_answers` | Individual SAVE consent and local atomic update. |
| Browser | `inspect_form` | Read-only authorized form inspection. |
| | `launch_chromium` | Playwright Chromium launch. |
| | `open_application` | New context for human sign-in; block service workers/downloads. |
| | `snapshot_form` | Isolate and discover current page fields and locators. |
| | `execute_approved_plan` | Require approval and validate exact snapshot/mappings; offline fill, select, check, attach and supported ARIA actions, then verify. |
| | `click_next_offline` | After review and CLICK NEXT, click one unique explicit native non-submit Next button and require a fresh form. |
| Planning | `bind_managed_tools` | Register native schema and same-session local handler. |
| | `inspect_mapping` | **Only managed native callable**; permitted action/reference, never raw private values. |
| | `draft_form_plan` | Managed plan for one snapshot, validated locally. |
| Network | `validate_application_url` | Authorized HTTPS application host validation. |
| | `validate_post_paths` | Exact manual POST path allowlist validation. |
| | `read_only_request_allowed` | Same-host GET/HEAD policy. |
| | `manual_request_allowed` | Same-host GET/HEAD and exact explicitly allowed POST policy. |
| | `route_read_only` | Read-only request routing without redirects/retries. |
| | `route_manual` | Restricted manual-phase routing; usable only in authorized context. |
| | `isolate_network` | Browser offline mode and deny-all HTTP/WebSocket routing. |
| | `manual_transition` | Human navigation to next step, then re-isolate. |
| | `manual_online` | Explicit TRANSMIT handoff; no automated actions. |
| | `network_diagnostics` | Sanitized request-outcome counters. |
| | `load_upload_receipt_contract` | Validate explicit receipt contract and allowed endpoint. |
| | `upload_expectation` | Bind contract to current PDF digest. |
| | `upload_receipt_verifier` | Check server-reported attachment metadata against expectation. |
| Entry point | `prepare_application` | Bounded human/local/managed orchestration invoked by CLI. |

## 3. Ordered workflow

### Agent orchestration overview

```mermaid
flowchart TD
    A[Resume + common answers] --> B[Check resume freshness]
    B --> C[Discover application form]
    C --> D[Match local evidence]
    D --> E{Unanswered questions?}
    E -->|Yes| F[Ask user interactively]
    E -->|No| G[OpenAI Agents API planner]
    F --> G
    G --> H[Validate and approve plan]
    H --> I[Playwright execution]
    I --> J[Human review]
    J --> K{Next page?}
    K -->|Yes| C
    K -->|No| L[Save approved reusable answers]
```

This high-level view shows the preparation loop. Sign-in, network isolation, explicit local approvals, cancellation, and restricted manual handoff are shown in the detailed flow below.

### Detailed execution flow

```mermaid
flowchart TD
    A[Resume PDF + common answers] --> B[Local evidence and resume freshness check]
    B --> C[Human sign-in: START / CONTINUE]
    C --> D[Isolate browser and discover form]
    D --> E[Match private evidence]
    E --> F[Human resolves new questions; optional LLM search]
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

| Step | Action | Human input |
| --- | --- | --- |
| 1 | Validate URL, page limit, distinct private file paths, and optional network/receipt configuration. | START or CANCEL |
| 2 | Load common answers; load PDF and cache. A matching current cache is reused only on confirmation. | y/yes to reuse; otherwise re-extract |
| 3 | Open fresh headed Chromium. Human handles authentication and finds the intended form. | CONTINUE or CANCEL |
| 4 | Disable networking, discover supported visible controls, block incomplete/repeated snapshots. | — |
| 5 | Match local evidence, offer opt-in LLM semantic retrieval for unresolved required and eligible optional controls; validate selected evidence and ask locally. | RESOLVE or CANCEL; SEARCH or Enter; USE candidate ID, type answer or blank |
| 6 | Create a fresh Agents API session for this page, environment none. Native tool calls return permitted action/reference only. Validate the final proposal against snapshot and permissions. | — |
| 7 | Show exact action references and PDF digest, and require approval. | APPROVE or CANCEL |
| 8 | Execute and verify the permitted actions offline; no server-side success claim. | REVIEWED or CANCEL |
| 9 | Stop at the page limit or navigate. Default is human navigation. With auto-next, require one more explicit confirmation. | NEXT / FINISH / CANCEL; CLICK NEXT or CANCEL when enabled |
| 10 | Rediscover and repeat steps 4–9. No stale actions, field IDs or newly typed answers carry automatically across pages. | Fresh approval/review |
| 11 | Offer reusable, executed and reviewed answers for local persistence only upon successful preparation. | SAVE per answer, Enter skips |
| 12 | Finish offline (temporary browser closes) or, only when POST paths were explicitly configured and separately authorized, perform restricted manual online handoff. | TRANSMIT or CANCEL; human controls any online actions |

## 4. Applicant evidence and reuse

- Keep the resume, answer bank and cache in ignored local `data/`. The example JSON contains only null placeholders; fill in your own exact answers, including work authorization and current/future sponsorship separately. Never commit real applicant information.
- PDF support: text-extractable, unencrypted, up to 10 MB and 30 pages. No OCR or inferred identity/employment facts. Resume candidates remain evidence; ambiguous values do not automatically map. LinkedIn auto-mapping requires a unique recognized profile URL. Cache version 3 refreshes older extractions; digest and confirmation guard reuse, not the truthfulness of the resume contents.
- Standard question matching uses exact case/whitespace normalization (punctuation preserved), or a small list of deliberately curated aliases. Neither LLM relevance nor a proposed question equivalence authorizes a value. A human must explicitly select a source or type the answer. Review freshness and correctness of configured answers before each application.
- Local prompts support uniquely located text, textarea, URL, email, phone, native and supported ARIA selections, checkboxes and unambiguous named native radio groups. Unsupported, duplicate, disabled or ambiguous controls stay unresolved. Known choices and configured answers do not need a second question, but all actions require plan approval.
- User-entered or explicitly source-confirmed answers are local to the current snapshot until successful execution and review. Conflicting confirmations are excluded. Each proposed reusable answer requires its own SAVE, including any replacement of an existing equivalent answer. The privacy/portability filter excludes obvious sensitive and application-specific categories (e.g. salary, sponsorship, referral, consent, demographic, secrets). It is a conservative heuristic, not a guarantee; decline SAVE for anything employer-specific or sensitive. Prefill such answers explicitly when appropriate and review them each time. The answer bank is atomically replaced with owner-only permissions; concurrent modifications are checked, not locked.

### LLM semantic retrieval

```mermaid
flowchart TD
    A[Unresolved, supported question] --> B{Semantic search enabled?}
    B -->|No| H[Type answer or skip]
    B -->|Yes| C[Preview query and candidate source texts]
    C --> D{SEARCH?}
    D -->|No| H
    D -->|Yes| E[Fresh managed session / no tools]
    E --> F[Validate returned source IDs]
    F --> G[Show verbatim evidence and local answer values]
    G --> I{Explicit USE ID or type answer?}
    I -->|Valid answer| J[Local mapping: fresh plan and approval]
    I -->|Blank / invalid| K[Leave unresolved]
    H --> I
```

- Replaces SentenceTransformer and cosine similarity; no model download, embedding index or vector database.
- The model sees the unresolved question, bounded recognized resume section excerpts and the labels of non-null/non-conflicting configured questions. Dedicated contact fields, browser state (cookies, selectors and application-page URLs), and stored answer-value fields are not included in the payload. Source text itself can contain personal information or answer-like text; inspect the exact serialized JSON preview before each `SEARCH`. Declining sends nothing. The LLM cannot search arbitrary files, generate application actions or change the answer bank.
- Each authorized search uses the configured Agents API model in a fresh session with environment `none` and no native tools. At most 300 candidate rows and 64 KB of serialized input; larger inputs skip search without sending data. The strict JSON output contains up to five resume IDs and five question IDs; unknown, duplicated, cross-kind, invented or malformed references stop the search/workflow without retry. There are no model-generated answer strings or confidence scores.
- Resolve references against local source records, display the verbatim excerpt or configured value, then type `USE <candidate ID>` to confirm its use, enter an independent answer, or leave blank. Exact select/radio/checkbox option validation still applies. The normal plan approval, verified execution, review and per-answer SAVE are unchanged. Treat LLM matching as a suggestion, never a proof of equivalence or eligibility.

## 5. Browser and network policies

| Phase | Browser/network behavior | Who acts |
| --- | --- | --- |
| Initial sign-in | Ordinary browser networking, fresh context, human finds form. | Human |
| Read-only inspection mode | Same authorized host, GET/HEAD only, redirects rejected; no form filling. | Local inspection |
| Offline preparation / Next | Offline mode, deny HTTP and WebSocket requests; service workers blocked. No arbitrary selectors, network requests, automated final Submit or online fallback. | Local, only with explicit human approval |
| Manual transition / final handoff | If enabled, exact same-host GET/HEAD and explicitly allowed POST paths, no redirects/retries; manual actions only, re-isolation after transition. | Human |
| Receipt verification | Optional endpoint-specific metadata contract; local attachment alone does not prove server receipt or successful application. | Local verifier |

The browser policies are not an OS firewall. They do not prevent the operator from interacting outside the intended workflow or undo already authorized remote changes. Do not authorize endpoints without understanding their effects.

Offline Next accepts only a unique, visible, enabled native `button[type="button"]` labeled Next or Next step without form-action or supported exclusion attributes. It checks the reviewed snapshot again after CLICK NEXT, resolves the control anew, clicks once, and waits briefly for a distinct complete form. It cannot be combined with manual online POST allowlists; if it fails, stop rather than retrying or opening the network. Custom navigation, authentication challenges, server-backed steps and final submission remain human-controlled.

## 6. Research and verification

Existing local regression corpus, optional managed experiments, feedback capture and GEPA are retained, not expanded in this PR. Use `make tests` and `make ci` for regression validation. The [historical reference](legacy-reference.md) retains prior research instructions. Synthetic fixtures test behavior, not real ATS compatibility or live managed planning quality.

## 7. LLM suitability audit

LLMs should handle language ambiguity and evidence selection, not replace invariants or authorization.

| Existing tool or responsibility | Decision | Reason |
| --- | --- | --- |
| `search_semantic_evidence` / semantic resume evidence extraction | **Switch to LLM** | A small resume and answer bank fit a bounded reference-based retrieval task; no embedding model is needed. The LLM selects verbatim source lines by meaning. |
| `lookup_common_answer` / `map_fields` | **Hybrid** | Keep exact/curated aliases as the cheap, private fast path. The new LLM fallback handles paraphrases and unfamiliar questions; a human must confirm the cited value. |
| `extract_resume` / PDF and contact extraction | **Hybrid** | Parse bytes, extract unique identifiers and recognize sections deterministically; semantic retrieval interprets those excerpts. Whole-resume LLM extraction/classification of unfamiliar headings or OCR could be a future opt-in extension; not needed for verified contact facts and would broaden private input. |
| `search_resume` | **Keep deterministic** | Exact keyword search remains a useful local-only fallback and supports provenance, especially when managed search is declined. |
| `draft_form_plan` / hosted public inspection | **Already LLM-backed** | Use managed reasoning and reviewed prompts rather than another model or local reasoning loop. |
| `inspect_form` / `snapshot_form` / ATS adapters | **Keep deterministic** | DOM structure, unique locators, native options, disabled state and snapshot identity are observable facts. LLM interpretation may assist question-to-evidence mapping, never invent selectors or controls. |
| `resume_status`, `load_common_answers`, `merge_reviewed_answers`, `remember_answers` | **Keep deterministic + human** | Hashes, parsing, conflict detection, consent, atomic persistence and nonportable-answer safeguards need exact behavior. |
| `needs_human_input`, `confirm`, `ask_questions` | **Keep human as authority** | LLMs retrieve evidence and suggest matches; they cannot answer sensitive or unsupported questions, grant consent or approve execution. |
| Chromium actions, network routes, URL/POST policy, receipt verification | **Keep deterministic** | Capability checks, network isolation, host validation, execution and verification are safety boundaries, not language tasks. |

Future candidates: evidence-backed drafting of free-text application responses and broader semantic resume extraction, each requiring its own privacy/review contract. Do not change the safety boundary or GEPA/evaluation corpus in this PR.

## 8. Central prompt registry

All authored model prompts, task-message templates, model-visible function descriptions and terminal input prompts are defined in [`job_application_agent/prompts.py`](../job_application_agent/prompts.py). The previous `planner_prompts.py` is a compatibility re-export with no prompt definitions.

| Prompt family | Consumers |
| --- | --- |
| Reference-only planner and reviewed variants | discovered planning, evaluation, prompt experiments |
| Hosted inspection and fixture browser tasks | managed browser |
| Synthetic fixture draft and revisions | managed fixture planner |
| Semantic source-reference retrieval | managed semantic search |
| GEPA reflection instructions, template and experimental aid | paused synthetic research only |
| Human confirmation and question entry | CLI, browser, offline executor, answer memory, feedback |

Existing planner strings/fingerprints and fixture task contracts are preserved. Dynamic form/evidence JSON is data assembled at call sites, not an authored instruction. No new prompt variants or evaluation data are introduced.
