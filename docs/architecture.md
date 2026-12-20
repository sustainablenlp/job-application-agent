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
      M[Planner]
    end
    T <-->|inspect_mapping: action + reference only| M
    M -->|Plan references| V
    B <-->|Restricted human-only online phases| W[Authorized application host]
```

The orchestrator owns local evidence, deterministic decisions, native function responses, approvals and browser state; the managed session owns reasoning/tool selection for the action plan. The model sees sanitized form metadata, action types and opaque field/profile references. The browser, filesystem, answer memory, resume and general network tools are **not** registered with the managed agent. No Python planning loop or MCP server is required. The native protocol still needs live validation with real Agents API credentials.

## 2. Public tool inventory

`job_application_agent/tools.py` defines the canonical Python interface, `TOOL_CATALOG`, and the native/local evidence function schemas. The checkout-root `tools.py` re-exports that interface. Import the package from installed code; inspect the complete catalog via `make run ARGS=tools`. Internal modules implement the actual behavior; the public functions are local orchestration interfaces, not a capability grant to an LLM.

| Group | Public function | Purpose / boundary |
| --- | --- | --- |
| Resume | `read_resume` | Read extractable PDF text locally. |
| | `extract_resume` | Extract email, phone, URLs, LinkedIn profile candidates and recognized verbatim resume sections. |
| | `resume_status` | Compare PDF digest to cache: new, updated, unchanged or refresh_required. |
| | `load_resume_evidence` | Ask whether matching resume is unchanged; confirm reuse or re-extract. |
| Evidence | `load_common_answers` | Parse JSON strings/nulls; reject duplicate keys. |
| | `evidence_session` | Local private evidence tool dispatcher. |
| | `lookup_common_answer` | Exact or curated alias lookup with provenance. |
| | `search_resume` | Verbatim keyword evidence. |
| | `search_semantic_evidence` | Optional local semantic candidates for human review only. |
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

| Step | Action | Human input |
| --- | --- | --- |
| 1 | Validate URL, page limit, distinct private file paths, and optional network/receipt configuration. | START or CANCEL |
| 2 | Load common answers; load PDF and cache. A matching current cache is reused only on confirmation. | y/yes to reuse; otherwise re-extract |
| 3 | Open fresh headed Chromium. Human handles authentication and finds the intended form. | CONTINUE or CANCEL |
| 4 | Disable networking, discover supported visible controls, block incomplete/repeated snapshots. | — |
| 5 | Match local evidence, use optional local semantic retrieval to suggest evidence, ask for unresolved required and eligible optional controls. | RESOLVE or CANCEL; type exact answer or blank |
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
- Standard question matching uses exact case/whitespace normalization (punctuation preserved), or a small list of deliberately curated aliases. Semantic similarity does not authorize a value. Review freshness and correctness of configured answers before each application.
- Local prompts support uniquely located text, textarea, URL, email, phone, native and supported ARIA selections, checkboxes and unambiguous named native radio groups. Unsupported, duplicate, disabled or ambiguous controls stay unresolved. Known choices and configured answers do not need a second question, but all actions require plan approval.
- User-entered answers are local to the current snapshot until successful execution and review. Conflicting confirmations are excluded. Each proposed reusable answer requires its own SAVE, including any replacement of an existing equivalent answer. The privacy/portability filter excludes obvious sensitive and application-specific categories (e.g. salary, sponsorship, referral, consent, demographic, secrets). It is a conservative heuristic, not a guarantee; decline SAVE for anything employer-specific or sensitive. Prefill such answers explicitly when appropriate and review them each time. The answer bank is atomically replaced with owner-only permissions; concurrent modifications are checked, not locked.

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
