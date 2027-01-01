# Application tools and orchestration

## 1. Runtime boundaries

```mermaid
flowchart LR
    subgraph Local["Local machine / trusted operator"]
      U["Local dashboard or CLI"] --> O["tools.prepare_application"]
      U <-->|"Questions, approvals, review"| O
      U --> PI["User Profile Indexing (cached)"]
      PI <--> R["Seed User Profile: private PDF / evidence cache / answer JSON"]
      O --> PI
      R --> E["Retrieve and map fresh form fields"]
      O --> E
      O --> D["Snapshot form"]
      D --> E
      E --> P["Permitted actions with private values"]
      P --> T["Opaque mapping adapter"]
      E -->|"Each explicit eligible answer confirmation"| C["publish_confirmed_snapshot"]
      C -->|"Canonical Q&A update"| R
      C -->|"Dashboard only: synchronize common_answers before next prompt"| DB
      V["Local plan validator"] --> A{"Approval 1: APPROVE / REVISE / CANCEL?"}
      A -->|Revise| F["Local feedback resolver + correction preview"]
      F -->|"Confirm replacement or skip; refresh permissions"| P
      F -->|"Confirm eligible replacement"| C
      F -->|"Keep existing draft"| A
      O <--> A
      A -->|Approve| X["tools.execute_approved_plan"]
      X --> B["Playwright / Chromium: fill, select, check, attach"]
      B --> Q{"Approval 2: REVIEWED?"}
      Q <-->|"Review actual form"| U
      U -->|"Dashboard: profile metadata and attempt ledger"| DB[("SQLite / optional local PostgreSQL")]
      O -->|"Dashboard worker: attempt outcome"| DB
      Q -->|"Finish + explicit TRANSMIT when configured"| H["Restricted manual online handoff"]
    end
    subgraph Managed["OpenAI Agents API / environment none"]
      M["Reference-only planner"]
      S["Default semantic search / consent / no tools"]
    end
    E -->|"Preview + SEARCH consent: query and source text"| S
    S -->|"Candidate IDs + optional cited draft"| E
    T <-->|"inspect_mapping: action + reference only"| M
    M -->|"Plan references"| V
    H -->|"Human-controlled online actions in Chromium"| W["Authorized application host"]
    O -.->|"Required structural traces"| LS["LangSmith project (metadata only)"]
```

Both the localhost dashboard and CLI call the same public orchestration function, `tools.prepare_application`. The dashboard adds cached User Profile Indexing, a prompt bridge, one worker and persistent metadata; it does not add a new planner or browser implementation. Live preparation requires a separate, metadata-only LangSmith trace, without relaxing application-browser isolation. The orchestrator owns local evidence, immediate per-question memory publication, written draft corrections, deterministic decisions, native function responses, approvals and browser state; the managed session owns reasoning/tool selection for the action plan. The production planner sees sanitized action types, required flags and opaque field/profile references. An independent, optional managed semantic-search session receives only the exact previewed query, eligible resume excerpts and saved question-answer pairs after per-search consent; it has no tools and can propose a source-cited draft for human review. The browser, filesystem, answer memory, resume and general network tools are **not** registered with the managed agent. No Python planning loop or MCP server is required. The native protocol still needs live validation with real Agents API credentials.

### Workday dynamic experience sections and resume attachments

The local orchestrator runs a pre-planning setup on each recognized Workday form, after the first isolated snapshot and before normal field mapping:

| Step | Human gate | Local action and verification |
| --- | --- | --- |
| Resume/CV drop zone | UPLOAD / SKIP / CANCEL | Recognize a unique native PDF file input within the explicitly labeled resume section, including hidden inputs. Recheck the snapshot and target. Only UPLOAD opens a bounded native HTTP(S) window and calls `set_input_files` once with cached PDF bytes. Check a stable visible `resume.pdf` listing, close networking, and require explicit CONTINUE or CANCEL if unverified. Do not duplicate an existing selection/listing. |
| Repeat-section roster | Separate preview/SEARCH consent; edit and confirm entries, skip, or cancel | Search jointly over cached resume and current Q&A for evidence-supported record identities. Existing rows are confirmed in visible order, not silently remapped by the model. |
| Expand missing rows | Confirm entries & add missing rows | Click only a unique scoped native non-submit Add button offline. Rediscover after each click; require one new stable identifiable row, unchanged other section row identities, and the same page/tab. Stop on ambiguous changes without retry. Bounded to 20 identities per section and 40 additions per page. |
| Field resolution and approval | Existing per-question review, draft/revision approval, and browser REVIEWED | Use confirmed record identity in every repeated-row question and correction target. Never map an unqualified saved label across rows. Support native text, date/month/number inputs and existing supported choice controls; unresolved custom searchable or nonstandard controls remain manual. |

Roster proposals and actual values are local except for explicit semantic-search previews. They are not exposed to the reference-only managed planner or trace. Eligible individually confirmed answers are published through the existing live Common Application Questions callback. Section setup and upload spans use structural counts, authorization and verification status only; a DOM listing doesn't establish server receipt or file contents. The page signature includes repeat-section structure to prevent replay; no final submission is automated. Synthetic Workday-style browser fixtures exercise the supported DOM contract; live tenant-specific widgets require validation.

### Managed OpenAI Agents API entry point

The production planner in [discovered_planning.py](../job_application_agent/discovered_planning.py) builds the managed-session payload and binds the single permitted native function. The following is its private-planning path (excerpt; `instructions`, `schema`, `mappings` and `data` are produced locally):

```python
payload = create_draft_payload(model)
payload["agent"]["instructions"] = instructions
payload["agent"]["tools"], handler = bind_managed_tools(schema, mappings)
payload["environment"] = {"type": "none"}
output = _run_turn(
    client, payload, json.dumps(data), host=None,
    show=show, show_output=False, function_handler=handler,
)
return parse_discovered_plan(output, schema, permitted=permitted)
```

[managed.py](../job_application_agent/managed.py) implements `AgentsClient` directly against `https://api.openai.com/v1/agents/sessions` with the repository's beta REST protocol. `_run_turn` sends initial input and `stream: true` in the create request for `environment: none` (current API requires initial input); it captures the session ID from `agent.session.created`, responds to native function calls and returns completed text to the local validator. This avoids a missing-input HTTP 400 or missing events when a fast turn finishes before a separate subscription. Hosted sandbox flows still create, subscribe, and send. The synthetic `make agents-check` verifies this no-browser workflow with the configured model and required telemetry. It is a protocol/event adapter, not a separate LLM planning loop. The actual form executor is never exposed as a native managed tool.

## 2. Public tool inventory

`job_application_agent/tools.py` defines the canonical Python interface, `TOOL_CATALOG`, and the native/local evidence function schemas. The checkout-root `tools.py` re-exports that interface. Import the package from installed code; inspect the complete catalog via `make tools` (or `make run ARGS=tools`). Internal modules implement the actual behavior; the public functions are local orchestration interfaces, not a capability grant to an LLM.

| Group | Public function | Purpose / boundary |
| --- | --- | --- |
| Resume | `read_resume` | Read extractable PDF text locally. |
| | `extract_resume` | Extract email, phone, URLs, LinkedIn profile candidates, PDF hyperlink targets and bounded verbatim resume sections/header. |
| | `resume_status` | Compare PDF digest to cache: new, updated, unchanged or refresh_required. |
| | `load_resume_evidence` | Ask whether matching resume is unchanged; confirm reuse or re-extract. |
| Evidence | `load_common_answers` | Parse JSON strings/nulls; reject duplicate keys. |
| | `evidence_session` | Local private evidence dispatcher; optionally bind consent-gated managed retrieval. |
| | `lookup_common_answer` | Exact or curated alias lookup with provenance. |
| | `search_resume` | Verbatim keyword evidence. |
| | `search_semantic_evidence` | Separate, explicitly authorized LLM search across collective resume and Q&A evidence, with optional source-cited answer draft for explicit human review. |
| | `map_fields` | Match evidence to supported observed controls and construct local permissions. |
| Human | `needs_human_input` | Identify unresolved required/eligible optional questions. |
| | `confirm` | Fixed confirmation/cancellation token. |
| | `ask_questions` | Local text/choice/checkbox/radio answer entry; blank skips. |
| | `merge_reviewed_answers` | Exclude conflicts and obvious nonportable/sensitive answers. |
| | `publish_confirmed_snapshot` | Reconcile cumulative confirmed answers including the active page, atomically update the local bank, and publish the latest snapshot. |
| Browser | `inspect_form` | Read-only authorized form inspection. |
| | `launch_chromium` | Playwright browser launch: Chrome for Testing by default, or installed Google Chrome via the Chrome channel. |
| | `open_application` | New context for human sign-in; block service workers/downloads. |
| | `snapshot_form` | Isolate and discover current page fields and locators. |
| | `execute_approved_plan` | Public local form-filling and PDF-attachment tool. Require approval, isolate networking, validate snapshot/mappings, dispatch allowed Playwright actions, then verify each control. |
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
| | `click_next_online` | Approval-gated deterministic single Next/Save and Continue with native HTTP and isolated outcome verification; typed result. |
| | `manual_transition` | Human navigation to next step (offline, restricted or separately consented native HTTP), then re-isolate. |
| | `manual_online` | Explicit TRANSMIT handoff; no automated actions. |
| | `network_diagnostics` | Sanitized request-outcome counters. |
| | `load_upload_receipt_contract` | Validate explicit receipt contract and allowed endpoint. |
| | `upload_expectation` | Bind contract to current PDF digest. |
| | `upload_receipt_verifier` | Check server-reported attachment metadata against expectation. |
| Entry point | `prepare_application` | Shared bounded human/local/managed orchestration invoked by CLI and the localhost dashboard worker. |

### Typed tool contracts and managed invocation

[tool_contracts.py](../job_application_agent/tool_contracts.py) defines a Pydantic `ToolModel` base, strict input/output validation, and the `application_tool` decorator equivalent. [tools.py](../job_application_agent/tools.py) registers all 41 public operations with explicit data argument types, purpose, return contract, and trusted context parameter names. Named models cover wire-visible and evidence contracts; generated `BaseModel` and `RootModel` subclasses cover the remaining local public operations. Existing domain dataclasses and Python return shapes are preserved; they are validated at the tool boundary rather than being replaced. Six local operations return opaque runtime handles (or a tuple of handles), marked `local_handle_result` in the catalog; these never become serialized model responses.

For example, the native function uses these actual execution models (excerpt):

```python
class InspectMappingInput(ToolModel):
    field: str = Field(description="Opaque field ID from the current discovered form snapshot.")

class AllowedMapping(ToolModel):
    action: ActionType = Field(description="The locally permitted action category.")
    profile_key: str = Field(description="Opaque local evidence reference; never the actual value.")

class InspectMappingOutput(ToolModel):
    field: str = Field(description="The requested opaque field ID.")
    required: bool = Field(description="Whether the observed control is required.")
    allowed: AllowedMapping | None = Field(description="Permitted action/reference, or null if unavailable.")
```

The real `inspect_mapping` handler uses the `@application_tool("managed", ..., input_model=InspectMappingInput, output_model=InspectMappingOutput, context=("schema", "permitted"))` decorator. Its generated native function definition is installed in the managed session payload:

```python
spec = TOOL_REGISTRY["inspect_mapping"]
native_definition = spec.function_definition(
    description=prompts.INSPECT_MAPPING_DESCRIPTION,
)
# When the managed session requests the function, the local dispatcher:
output = spec.invoke(
    arguments, context={"schema": schema, "permitted": mappings},
)
return output.model_dump(mode="json")
```

The [managed Agents API](https://developers.openai.com/api/docs/guides/agents-api/tools) receives the native function name, description and Pydantic-generated input JSON Schema. The local dispatcher parses arguments, rejects extra or invalid fields, injects the current trusted snapshot and permissions, invokes the registered Python implementation, and validates its output before sending the result through the same session’s function-call response. The API does not receive an output-schema declaration; output validation is enforced locally. This is equivalent to a function-tool decorator for the existing managed REST integration, not a migration to the separate Agents SDK run loop.

The local evidence dispatcher uses the same registered contracts for deterministic lookup, verbatim resume lookup and separately authorized joint LLM retrieval. Managed plan and semantic-search responses are validated using Pydantic reference models before the existing local allowlist, reference, conflict and approval checks. Local tools are never registered with the managed session merely because they have schemas.

`make tools` prints both JSON Schemas, ownership, purpose, injected context parameter names, and the opaque-handle flag per tool without running any tool or revealing applicant values. These business contracts are independent of the metadata-only Pydantic [observability contracts](#observability-schema-v2).

### Form-filling and file-attachment tool

**The public execution tool is `execute_approved_plan`, not an unrestricted Playwright tool.** The root [tools.py](../tools.py) re-exports it from [the package tool module](../job_application_agent/tools.py). Its implementation delegates to `execute_offline` in [approved_executor.py](../job_application_agent/approved_executor.py). The managed planner proposes action/reference pairs; the local validator resolves them against the observed form and permission records. Only the local orchestrator invokes the executor after APPROVE. There are no separate unrestricted `fill_form`, `upload_file`, arbitrary click or arbitrary selector functions exposed to the managed agent.

```mermaid
flowchart TD
    P["Validated plan + private mappings + observed snapshot + approved PDF bytes"] --> A{"Human APPROVE?"}
    A -->|No| Stop["Stop; no further automated mutations"]
    A -->|Yes| T["tools.execute_approved_plan"]
    T --> E["approved_executor.execute_offline"]
    E --> V{"Check complete plan, live snapshot and unique control"}
    V -->|Invalid| Stop
    V -->|Valid| D{"Dispatch approved action"}
    D --> F["fill: locator.fill"]
    D --> S["select: locator.select_option"]
    D --> C["check: locator.set_checked"]
    D --> L["aria_select: select_listbox"]
    D --> U["upload: locator.set_input_files"]
    D --> K["skip: no action"]
    F --> Q["Verify expected control state locally"]
    S --> Q
    C --> Q
    L --> Q
    U --> Q
    K --> Q
    Q --> R{"Human REVIEWED?"}
    R -->|No| Stop
    R -->|Yes| N["Next page or finish"]
```

All automated browser mutations occur in isolated Chromium. The action vocabulary is intentionally narrow:

| Plan action | Local Playwright implementation | What is verified |
| --- | --- | --- |
| `fill` | `locator.fill(value)` for supported text-like inputs and textareas | Input value equals approved value. |
| `select` | `locator.select_option(label=value)` | Exactly one selected native option with the approved label. |
| `check` | `locator.set_checked(bool)` for native checkbox/radio | Checked state equals approved state; radio must be selected, not cleared. |
| `aria_select` | Narrow `select_listbox` adapter in [aria_controls.py](../job_application_agent/aria_controls.py); approved trigger/option clicks | Exact supported ARIA option is uniquely selected. |
| `upload` | `locator.set_input_files({name: "resume.pdf", mimeType: "application/pdf", buffer: pdf})` | One selected file with expected filename and byte length (local file input, not a server receipt). |
| `skip` | No mutation | No action performed for this field. |

The executor first validates every action against the approved snapshot and local permission mapping, rejects unsupported/ambiguous controls, checks the live snapshot before each mutation, then verifies approved actions. A failure stops preparation rather than opening the network or retrying with guessed selectors; earlier local mutations may already have occurred. The separate `click_next_offline` tool performs one unique reviewed non-submit Next click only with CLICK NEXT consent. The planner cannot call either browser tool directly.

There are two distinct PDF flows:

1. **Dashboard ingestion:** operator chooses a text-based PDF; the loopback API stores it privately, extracts evidence and caches it by SHA-256. No application-host request is made.
2. **Application attachment:** the approved `upload` plan action selects those PDF bytes in the application form's native file input while offline. Actual file transmission to the employer is a separate human-controlled online action, permitted only by explicit network authorization. The CLI's optional receipt contract can check server-reported attachment metadata; neither local verification nor a receipt proves final submission.

## 3. Ordered workflow

### Agent orchestration overview

```mermaid
flowchart TD
    A[Local UI / CLI] --> B[prepare_application]
    B --> C[Discover form and resolve evidence]
    C --> D[Managed Agent: generate plan]
    D --> E{Human approval 1}
    E -->|Approved| F[execute_approved_plan]
    F --> G[Playwright Chromium]
    G --> H[Fill / select / check / attach PDF]
    H --> I[Verify execution]
    I --> J{Human approval 2}
    J -->|Reviewed| K[Next page or final manual handoff]
```

This is the canonical compact orchestration diagram, reproduced verbatim from the design discussion. It describes one successful page iteration; the expanded diagrams below include setup, failure/cancellation branches, repeated pages and the application ledger.

#### Classification legend

Every node and edge in the compact diagram has exactly one primary classification. The category describes its role in the workflow, not necessarily a separate callable LLM tool:

| Classification | Meaning |
| --- | --- |
| **LLM/agent decision** | Managed model reasoning or a deterministic local orchestrator routing decision. The row identifies which; a local routing decision is not an additional LLM call. |
| **Tool call** | Invocation or execution of a local/public tool, internal implementation operation, or application entry-point dispatch. A grouped stage can contain multiple calls; Playwright itself is a runtime, not a native managed function. |
| **Stopping criteria** | A human-controlled approval, deterministic validation/verification, or transition guard that must pass for the current workflow to continue. A failing gate blocks the next stage; the model cannot waive it. |

#### Node accounting (A-K)

| Node | Diagram label | Classification | Concrete implementation / responsibility |
| --- | --- | --- | --- |
| A | Local UI / CLI | Tool call | Human initiates a run; dashboard `POST /api/applications` → `LocalUI.start` / worker, or CLI `prepare-offline`. This is entry-point dispatch, not LLM reasoning. |
| B | prepare_application | Tool call | Public `tools.prepare_application` invokes `approved_executor.prepare_offline` and the shared bounded workflow. Requires an acknowledged LangSmith root trace (see section 10), validates configuration and obtains initial START, runs cached **User Profile Indexing** (load/refresh the PDF cache and load confirmed common answers), opens Chromium, then obtains CONTINUE from the operator. |
| C | Discover form and resolve evidence | Tool call | `snapshot_form`, `map_fields`, `needs_human_input`, `ask_questions`; `evidence_session` / default consent-gated semantic search for unresolved fields. Match fresh form controls against the Seed User Profile and resolve private values locally; incomplete snapshots stop; repeated reviewed structures enter bounded navigation recovery without replanning. |
| D | Managed Agent: generate plan | LLM/agent decision | `draft_form_plan` invokes a fresh OpenAI Agents API session; its only native function is `inspect_mapping`. The model selects permitted opaque action/reference pairs; the local validator rejects malformed/unpermitted proposals. |
| E | Human approval 1 | Stopping criteria | Preview the exact locally validated plan and PDF digest. APPROVE is required before execution. REVISE accepts written feedback, confirms an exact local correction and returns to fresh planning; CANCEL stops. |
| F | execute_approved_plan | Tool call | Public `tools.execute_approved_plan(..., approved=True)` reinforces offline isolation, validates actions/mappings/snapshot and delegates to `execute_offline`. |
| G | Playwright Chromium | Tool call | The existing local Chromium page/locator runtime used by `execute_offline`. This is the tool's execution context, not a separate managed API tool call or a second browser launch. |
| H | Fill / select / check / attach PDF | Tool call | Dispatch each approved `fill`, `select`, `check`, `aria_select`, or `upload` action via the constrained Playwright implementation; `skip` makes no mutation. |
| I | Verify execution | Stopping criteria | Internal deterministic verification in `execute_offline`: compare observed values, selected options, checked states and selected PDF filename/length against approved state. Any mismatch, changed snapshot or invalid control stops; no server upload is verified. Approved controls receive a read-only actionability preflight before mutation, including native-fill eligibility and Playwright editability for text controls. A control-level Playwright rejection or timeout reports the local field ID, label and sanitized reason (no values, raw call logs or URLs). The tracker records the Offline execution checkpoint; the agent never force-fills or retries a mutation automatically. |
| J | Human approval 2 | Stopping criteria | Review actual form in Chromium; `confirm` requires REVIEWED before offering navigation. CANCEL/decline stops. |
| K | Next page or final manual handoff | LLM/agent decision | **Local orchestrator routing**, not LLM reasoning: apply page limit and human AGENT NEXT/MANUAL ONLINE/ONLINE/NEXT/FINISH/CANCEL (online choices unavailable in offline-only auto-next mode). If next page, use separately approved `click_next_online`, `manual_transition` or `click_next_offline`, rediscover at C, and repeat D–J only for a distinct complete form. An unchanged reviewed structure pauses for recovery, not execution. Publish eligible portable answers with `publish_confirmed_snapshot` as soon as they are explicitly confirmed, independently of page review. Later consented searches (including on the current page) use the latest snapshot; newly learned values are not automatically mapped during the same run. At loop end, close offline or call `manual_online` only with configured paths and explicit TRANSMIT. |

#### Edge accounting (all 10 directed edges)

| Edge | Classification | Transition condition / call |
| --- | --- | --- |
| A → B | Tool call | Valid UI start / CLI invocation dispatches the shared `prepare_application` entry point, which must create the required LangSmith root before live work. No LLM chooses whether to start a job. |
| B → C | Tool call | After START, valid profile/cache/configuration, browser launch, manual navigation/sign-in and CONTINUE, invoke snapshot discovery and evidence tools. |
| C → D | LLM/agent decision | A complete, fresh snapshot and locally resolved permission records are used for managed planning; the orchestrator calls `draft_form_plan` and the model reasons over opaque references only. Unknown/unsupported controls may be skipped. Cancel or invalid discovery does not reach D. |
| D → E | Stopping criteria | The managed proposal must pass local validation against the current snapshot and permitted mappings before being shown for human approval. |
| E → F (Approved) | Stopping criteria | Explicit APPROVE on this exact page plan unlocks execution; otherwise stop without automated mutation. This edge grants the local call, not managed browser access. |
| F → G | Tool call | `execute_approved_plan` enforces network isolation and delegates to `execute_offline` on the existing page; reject invalid plans instead of dispatching. |
| G → H | Tool call | Resolve the approved unique control for each permitted action, check the live snapshot and invoke the matching Playwright locator operation. |
| H → I | Stopping criteria | All non-skip actions must return successfully; recheck the snapshot and verify each observed control against expected state. Failure stops rather than attempting another mutation or online retry. |
| I → J | Stopping criteria | All deterministic verification checks must succeed before reporting local verification and requesting REVIEWED; a selected PDF is not proof of server receipt. |
| J → K (Reviewed) | Stopping criteria | Explicit REVIEWED is required to advance to the local routing decision; cancellation does not authorize navigation; explicitly confirmed reusable Q&A remains saved. |

The two human approvals are **stopping criteria**, never model decisions or autonomous tool authorization. In the compact diagram, K represents the completion/continuation decision; the expanded flow resolves it as follows:

| Outcome after K / implicit guard | Classification | Result |
| --- | --- | --- |
| NEXT within page limit | LLM/agent decision | Local routing follows the operator's NEXT choice; not an autonomous LLM decision. |
| Manual transition / CLICK NEXT | Tool call | Execute human-controlled navigation or separately approved offline Next tool; successful transition returns to C with a fresh snapshot. |
| FINISH or page limit reached | Stopping criteria | End the page-preparation loop; previously confirmed eligible answers are already cached. |
| Explicit answer entry / accepted suggestion / confirmed correction | Stopping criteria | Valid reusable Q&A is immediately persisted; conflicting and nonportable answers are excluded. Browser actions require separate approval. |
| TRANSMIT / no configured paths / decline | Stopping criteria | Online handoff requires configured exact POST allowlist and explicit TRANSMIT. No configured paths finishes offline; declining an offered handoff cancels. |
| Authorized manual online handoff | Tool call | `manual_online` permits only restricted, human-controlled online actions. The agent never automates final submission. |
| Cancellation, timeout, invalid state or verification failure | Stopping criteria | Stop at the relevant gate/checkpoint, close Chromium and record attempt outcome in the dashboard. Never infer successful submission. |

The detailed flow documents the omitted branches and the loop. These classifications do not change the runtime or add any tools.


#### Expanded end-to-end dashboard lifecycle

```mermaid
flowchart TD
    A["Upload resume + add/import Q&A drafts"] --> B["User Profile Indexing (cached)"]
    B --> P0{"Valid cache + individually confirmed nonblank answers?"}
    P0 -->|No| A
    P0 -->|Yes| S["Seed User Profile"]
    S --> C["Enter one job URL / start shared agent"]
    C --> D["Select model/settings; open Chromium, manual sign-in, discover form offline"]
    D --> E["Match local evidence"]
    E --> F{"Unanswered questions?"}
    F -->|Yes| G["Default consented collective search or direct input; human review"]
    F -->|No| H["OpenAI Agents API planner"]
    G --> M["Publish confirmed Q&A; refresh dashboard"]
    M --> H
    H --> I{"Approval 1: validate and APPROVE plan?"}
    I -->|Revise| Y["Preview and confirm local field correction"]
    Y --> M
    I -->|Yes| J["execute_approved_plan: Playwright fill / select / check / attach"]
    I -->|Cancel| X["Stop attempt"]
    J --> K{"Approval 2: review actual form / REVIEWED?"}
    K -->|Cancel| X
    K -->|Yes| L{"Another page?"}
    L -->|AGENT NEXT| M5["Preview target; CLICK ONLINE NEXT; one click; re-isolate and verify"]
    L -->|MANUAL ONLINE| M4["CONNECT consent; human Save and Continue with native HTTP"]
    L -->|ONLINE| M2["Review verified exact paths; TRANSMIT; human Save and Continue"]
    L -->|NEXT offline| M3["Human offline navigation or approved offline Next"]
    M2 --> D
    M4 --> D
    M5 --> D
    M3 --> D
    L -->|FINISH or limit| N{"Online handoff configured and TRANSMIT authorized?"}
    N -->|Yes| O["Human-only network handoff / manual submission"]
    N -->|No| P["Finish offline or cancel handoff"]
    O --> Q["Record outcome; user may explicitly report submission"]
    P --> Q
    X --> Q
    Q -->|"Next job or reconcile and resume stopped attempt"| C
```

This is the end-to-end local workflow, including repeated applications through the dashboard. The CLI executes a single attempt with preexisting local profile files. Approvals 1 and 2 recur for each page; any agent or manual online navigation or final transmission is a separate authorization, not an automated submission. The dashboard persists the outcome even for stopped attempts and records an applied time only after explicit user reporting.

### Detailed execution flow

```mermaid
flowchart TD
    A["Local PDF/cache + confirmed common answers + job URL"] --> B["START / User Profile Indexing (reuse or refresh)"]
    B --> C["Open headed Chromium; human sign-in; CONTINUE"]
    C --> D["Isolate browser / snapshot_form"]
    D --> E["map_fields: private evidence"]
    E --> F["ask_questions: Answer directly or consent to LLM search"]
    F --> N["publish_confirmed_snapshot: on each confirmation"]
    N --> G["draft_form_plan: managed opaque mapping refs"]
    G --> H["Validate proposal and preview exact plan + PDF digest"]
    H --> I{"Approval 1: APPROVE?"}
    I -->|Yes| J["execute_approved_plan: isolated Playwright fill / select / check / attach"]
    I -->|Revise| Y["Confirm exact local correction"]
    Y --> N
    I -->|Cancel| X["Stop"]
    J --> K["Verify applied controls locally"]
    K --> R{"Approval 2: REVIEWED?"}
    R -->|Cancel| X
    R -->|Yes| L{"Next page?"}
    L -->|AGENT NEXT| P3["Preview exact target; CLICK ONLINE NEXT; enable HTTP; click once; re-isolate"]
    P3 --> D
    L -->|MANUAL ONLINE| P2["CONNECT consent; normal HTTP networking"]
    L -->|ONLINE| P1["Review exact paths (reuse or edit); authorize TRANSMIT"]
    P1 --> M["Human online transition; CHECK or CONTINUE"]
    P2 --> M
    L -->|NEXT offline| M1["Manual offline transition or approved CLICK NEXT"]
    M --> D
    M1 --> D
    D -->|"Repeated reviewed structure"| RC["Navigation recovery: agent next / manual online / retry offline / restricted online / finish / cancel"]
    RC -->|AGENT NEXT| P3
    RC -->|MANUAL ONLINE| P2
    RC -->|ONLINE| P1
    RC -->|RETRY| M1
    RC -->|Finish| T
    RC -->|Cancel| X
    L -->|"FINISH or page limit"| T{"Configured online paths?"}
    T -->|No| O["Finish offline; close Chromium"]
    T -->|Yes| U{"TRANSMIT?"}
    U -->|Cancel| X
    U -->|Yes| V["manual_online: human reviews and submits, then closes tab"]
    O --> Z["Dashboard worker records attempt outcome"]
    V --> Z
    X --> Z
    Z --> Y["Optional user-reported submission / next job"]
```

| Step | Action | Human input |
| --- | --- | --- |
| 1 | Validate URL, page limit, distinct private file paths, and optional network/receipt configuration. | START or CANCEL |
| 2 | **User Profile Indexing**: load common answers; load PDF and cache. A matching current cache is reused only on confirmation. | y/yes to reuse; otherwise re-extract |
| 3 | Open fresh headed Chromium. Human handles authentication, finds the intended form and selects any server-backed searchable dropdowns manually before offline isolation. | CONTINUE or CANCEL |
| 4 | Disable networking, discover supported visible controls, block incomplete snapshots; on a repeated reviewed structure, offer manual navigation recovery before permitting a new plan. | RETRY / ONLINE (manual-only mode) / FINISH / CANCEL |
| 5 | Reuse exact confirmed Q&A and the local resume upload; other supported controls default to consented LLM search across the cached resume and latest saved Q&A, or direct entry. Display the selected question, answer and source. Immediately publish each eligible confirmed answer, even before the next question; refresh the available semantic evidence. | RESOLVE or CANCEL; ANSWER (or Enter) / SEARCH; USE draft, USE candidate ID, typed answer or blank |
| 6 | Create a fresh Agents API session for this page, environment none. Native tool calls return permitted action/reference only. Validate the final proposal against snapshot and permissions. | — |
| 7 | Show the exact local plan and PDF digest, plus all resolved question/answer pairs and provenance (including explicitly marked plan skips); require approval. With REVISE, preview a locally resolved field correction; confirm it, update local permissions and eligible memory, then repeat steps 6–7. | APPROVE / REVISE / CANCEL; APPLY / BACK / CANCEL on correction preview |
| 8 | Call `execute_approved_plan`: execute and verify permitted Playwright form actions (including local PDF attachment) offline. Human reviews the actual form; no server-side success claim. | REVIEWED or CANCEL |
| 9 | Reusable answers have already been published individually at answer confirmation, including confirmed draft corrections; keep them after a stop and reconcile later conflicts against the original bank. | REVIEWED completes page review; navigation consent remains separate; no extra profile save prompt |
| 10 | Stop at the page limit or offer AGENT NEXT (preview exact intermediate button and separately authorize one native HTTP click), manual normal HTTP with CONNECT, restricted paths with TRANSMIT, or offline. Verify a stable distinct form and re-isolate before planning. | AGENT NEXT / MANUAL ONLINE / ONLINE / NEXT / FINISH / CANCEL; CLICK ONLINE NEXT, CONNECT or TRANSMIT; CONTINUE or CHECK for manual modes; CLICK NEXT in offline-only mode |
| 11 | Rediscover and repeat steps 4–10. No stale actions, field IDs or newly typed answers carry automatically across pages; later authorized semantic searches can use the updated bank. | Fresh approval/review |
| 12 | Finish offline (temporary browser closes) or, only when POST paths were explicitly configured and separately authorized, perform restricted manual online handoff. | TRANSMIT or CANCEL; human controls any online actions |
| 13 (dashboard) | Write attempt outcome in the ledger; retain profile/cache and any approved reusable answers for the next URL. | Mark submitted only after actual submission; start next job |

## 4. Applicant evidence and reuse

### User Profile Indexing

**User Profile Indexing** is the cached, job-independent stage that prepares the **Seed User Profile**: the locally extracted resume candidates and the user-confirmed application question/answer bank. It is a grouped local **tool call** stage, not LLM reasoning or a separate embedding/vector index.

```mermaid
flowchart TD
    U["Upload PDF / enter or import common Q&A"] --> I["User Profile Indexing"]
    I --> H{"Resume digest unchanged and cache valid?"}
    H -->|Yes| R["Reuse cached resume candidates after confirmation"]
    H -->|No| E["Extract resume and refresh digest cache"]
    R --> P["Seed User Profile: resume candidates + confirmed Q&A"]
    E --> P
    U --> Q["Import drafts or add / edit one Q&A"]
    Q --> V{"Confirm each nonblank row against current PDF"}
    V -->|Needs review| Q
    V -->|Ready or unknown / empty bank| P
    P -->|"Reuse across jobs"| M["Fresh per-page form discovery and mapping"]
    M --> F["Resolve unanswered controls"]
    F --> L["Reconcile each confirmed answer; publish live snapshot"]
    L --> P
    L --> W["Plan approval; offline execution and verification"]
    W --> X{"Human REVIEWED?"}
    X -->|Yes| N["Continue or finish"]
    X -->|Cancel| Z["Stop; confirmed reusable answers remain saved"]
```

| Component | Persistence / freshness |
| --- | --- |
| Resume evidence | Private extracted candidates in `resume-cache.json`, keyed by PDF SHA-256 and cache schema version. Re-extract only when changed, invalid or reuse is declined. |
| Common questions and answers | Private canonical `answers.json`, mirrored to the dashboard's `common_answers` table (SQLite or PostgreSQL), with per-row confirmation timestamp and resume digest. Imported nonblank drafts are not eligible to start a dashboard application until individually confirmed. |
| Load / reuse | Once before page preparation in `prepare_application`; each page maps against the initial in-memory evidence. At each explicit answer confirmation, eligible portable answers update the canonical bank and dashboard snapshot; later consented searches (even on the same page) include the latest bank. Conflicting newly learned entries are withdrawn. The `user_profile_indexing` LangSmith span groups `answer_load` and `resume_read` without recording the profile contents. |
| Freshness gate | A changed resume requires individual reconfirmation of stale nonblank rows. Draft import preserves identical confirmations; confirming one row never confirms another. Unknown/null entries do not require a confirmation stamp. No fixed TTL. |
| Per-job discovery | Employer-specific DOM, form controls and mappings are **not** cached across jobs/pages. Discovery and local mapping run fresh; only eligible explicitly confirmed answers can join the profile automatically. |

**Seed User Profile** names the existing reusable local evidence and answer bank. It is a living seed, refreshed when the resume or confirmed answers change, not a frozen initial snapshot. The name does not introduce a new database, vector index or LLM extraction requirement. The compact canonical one-page diagram above stays verbatim: the indexing stage occurs inside node B, while C is fresh per-page discovery/evidence resolution.

- Keep the resume, answer bank and cache in ignored local `data/`. The example JSON contains only null placeholders; fill in your own exact answers, including work authorization and current/future sponsorship separately. Never commit real applicant information.
- PDF support: text-extractable, unencrypted, up to 10 MB and 30 pages. No OCR or inferred identity/employment facts. Resume candidates remain evidence; ambiguous values do not automatically map. LinkedIn auto-mapping requires a unique recognized profile URL. Cache version 3 refreshes older extractions; digest and confirmation guard reuse, not the truthfulness of the resume contents.
- Standard question matching uses exact case/whitespace normalization (punctuation preserved), or a small list of deliberately curated aliases. Neither LLM relevance nor a proposed question equivalence authorizes a value. A human must explicitly select a source or type the answer. Review freshness and correctness of configured answers before each application.
- Local prompts support uniquely located text, textarea, URL, email, phone, native and supported ARIA selections, checkboxes and unambiguous named native radio groups. Unsupported, duplicate, disabled or ambiguous controls stay unresolved. Known choices and configured answers do not need a second question, but all actions require plan approval. Native-looking searchable selectors (including Workday `data-uxi-widget-type="selectinput"` inputs, multi-select search descendants and ARIA combobox search inputs) are classified as unsupported composite controls, not ordinary text. Their actual option selection is manual; the user should choose server-backed options before CONTINUE while networking is still available. They are never mapped, prompted for as plain text, used as semantic-search answer targets, or cached as entered search strings. Existing supported native selects and pre-rendered ARIA button listboxes are unchanged.
- A valid user-entered, explicitly source-confirmed or explicitly corrected answer is eligible for immediate reusable memory. Neither plan approval nor successful browser execution is required for caching. Conflicting confirmations are excluded; cancellation or failure does not undo already persisted eligible answers. Page review authorizes navigation, not reuse. Existing nonempty conflicting answers are not overwritten automatically. The privacy/portability filter excludes obvious sensitive and application-specific categories (e.g. salary, sponsorship, referral, consent, demographic, secrets). It is a conservative heuristic, not a guarantee. Review the cached bank and remove nonportable entries; configure sensitive common answers explicitly when appropriate and review them each time. The answer bank is atomically replaced with owner-only permissions; concurrent modifications are checked, not locked.

### LLM semantic retrieval

```mermaid
flowchart TD
    A["Unresolved, supported question"] --> B{"Semantic search enabled?"}
    B -->|No| H["Answer directly: type or skip"]
    B -->|Yes| C["Show current question and exact joint evidence preview"]
    C --> D{"Authorize semantic search or Answer directly?"}
    D -->|"ANSWER"| H
    D -->|"SEARCH"| E["Fresh managed session / selected model / no tools"]
    P["Cached resume + latest eligible saved Q&A"] --> C
    E --> F["Validate returned source IDs"]
    F --> G{"Grounded answer found?"}
    G -->|Yes| I["Show Q&A, sources, confidence; accept, edit or skip"]
    G -->|No / low confidence| H
    H --> J{"Validate selected value against control"}
    I --> J
    J -->|Blank or unsupported| K["Leave unresolved"]
    J -->|Valid| T["Show selected question + answer + provenance"]
    T --> X["Publish confirmed answer if reusable"]
    X --> P
    X --> V["Fresh plan; APPROVE; execute and verify"]
    V --> W{"Human REVIEWED?"}
    W -->|Yes| N["Continue or finish"]
    W -->|Cancel| Z["Stop; confirmed reusable answers remain saved"]
```

- Replaces SentenceTransformer and cosine similarity; no model download, embedding index or vector database.
- With semantic search enabled (the default in UI and application CLI), initial mappings reuse only exact confirmed Q&A and the resume upload. Curated aliases and extracted identifiers are searched and adjudicated rather than silently mapped. The model sees the unresolved question, bounded resume section/header/unsectioned excerpts, extracted contact candidates (including PDF URI link annotations), and all eligible non-null/non-conflicting saved Q&A jointly, including answer values. Each later search, including on the same page, sees the latest published bank, not a set of isolated per-question retrieval calls. Browser state (cookies, selectors and application-page URLs) is not included. Cache schema v4 invalidates older extracts so the same PDF can be reindexed for links and header text; equivalent LinkedIn host and trailing-slash variants are deduplicated; no hyperlink is visited. Source text can contain personal information; inspect the exact serialized JSON preview before each `SEARCH`. Choose **Answer directly** (CLI ANSWER or Enter) to keep that question local; declining sends nothing to semantic search. The LLM cannot search arbitrary files, generate application actions or change the answer bank.
- Each authorized search uses the same selected Agents API model as page planning in a fresh session with environment `none` and no native tools. At most 300 candidate rows and 64 KB of serialized input; larger inputs skip search without sending data. The JSON output contains up to five resume IDs and five question IDs, an optional bounded answer draft citing selected source IDs, a conflict flag, and qualitative low/medium/high evidence confidence; older valid responses without confidence are unrated (no probability is inferred). Unknown, duplicated, cross-kind, invented or malformed references stop the search/workflow without retry. Conflicts, low confidence, and lack of a grounded draft produce no-match review requiring human input or skip; no proposed draft is accepted. The model is instructed to avoid unsupported facts; the operator verifies all content.
- Resolve references against local source records, display the verbatim excerpt or configured value and any source-cited draft, then select **Use suggested answer** (CLI `USE draft`), explicitly choose a shown supported source, enter/edit an independent answer and confirm, or skip. A no-match result has no selectable semantic answer; direct human input is still available. Both branches display the final question/answer pair and source; all resolved pairs are shown again at page approval, including plan-skipped values. Exact select/radio/checkbox option validation still applies. Only explicitly confirmed portable answers are cached immediately, even if the plan later skips the field or execution stops; unselected suggestions and blank answers do not become memory. Treat LLM matching as a suggestion, never a proof of equivalence or eligibility.

### Written feedback and draft revision

The UI and CLI use the same bounded correction loop in `approved_executor._prepare_page`. `draft_feedback.choose_correction` interprets written feedback locally; `human_evidence.correction_targets` and `correction_mapping` constrain the target and value to the observed supported controls. It is not a general-purpose LLM instruction interpreter.

```mermaid
flowchart TD
    A["Exact draft + field labels + resolved Q&A + PDF digest"] --> B{"Approval decision"}
    B -->|APPROVE| X["Execute and verify authorized offline actions"]
    B -->|CANCEL| Z["Stop; confirmed reusable memory remains"]
    B -->|REVISE| L{"Fewer than ten confirmed revisions?"}
    L -->|No| A
    L -->|Yes| C["Local text interpretation"]
    C --> D{"Unique supported field and exact value or skip?"}
    D -->|No| E["Ask for field ID or exact question and replacement"]
    E --> F{"Valid supported correction?"}
    D -->|Yes| F
    F -->|No or blank| A
    F -->|Yes| G{"Preview; APPLY / BACK / CANCEL"}
    G -->|BACK| A
    G -->|CANCEL| Z
    G -->|APPLY replacement| H["Update permission mapping and confirmed Q&A"]
    G -->|APPLY skip| I["Remove permitted action; retain saved Q&A"]
    H --> J["Reconcile and publish eligible confirmed answer"]
    J --> K["Fresh managed reference-only plan; validate"]
    I --> K
    K --> A
```

- **Inputs:** one explicit field/value edit, e.g. `GitHub link is wrong, should be https://github.com/my-profile instead`, `f001 = new value`, or `skip GitHub URL`. If the text is ambiguous, the local UI asks for the exact field and answer; invalid or unsupported corrections return to the existing draft. Native radio groups and select/checkbox options still require exact supported values.
- **Confirmation:** the preview displays the question and exact replacement or skipped field. `APPLY` changes only current-page local permissions and, for an eligible replacement, the cached answer snapshot; `BACK` leaves the current draft unchanged and `CANCEL` ends preparation. Up to ten confirmed revisions are permitted per page. A skip does not delete a previously saved Q&A pair. A corrected value that conflicts with a nonempty pre-run answer can be used for this plan, but does not replace that saved answer automatically.
- **Planning boundary:** after a confirmed revision, generate and validate a fresh managed plan using opaque field/action references. No raw feedback or replacement values are transmitted to the managed planner or LangSmith. The next separately authorized semantic search may include newly persisted eligible Q&A in its exact consent preview. Neither writing feedback nor confirming a correction authorizes browser mutations; the new draft requires its own APPROVE.
- **Persistence boundary:** the worker accumulates explicitly confirmed Q&A per page (including the current page) and reconciles them against the pre-run bank with `publish_confirmed_snapshot`. An in-page correction replaces that page's earlier confirmation; contradictory cross-page confirmations withdraw only newly learned entries and restore the original bank. The workflow atomically replaces the JSON file, synchronizes changed rows and confirmation metadata through `profile_updated` / `UIProfile.sync_confirmed_answers`, and refreshes the semantic evidence session via `refresh_answers` before proceeding. The JSON and SQL updates are separate operations; failures stop the workflow for local review. The dashboard polls the current snapshot rather than inferring answers from browser execution or draft text.

## 5. Browser and network policies

| Phase | Browser/network behavior | Who acts |
| --- | --- | --- |
| Initial sign-in | Ordinary browser networking, fresh context, human finds form. | Human |
| Read-only inspection mode | Same authorized host, GET/HEAD only, redirects rejected; no form filling. | Local inspection |
| Offline preparation / Next | Offline mode, deny HTTP and WebSocket requests; service workers blocked. No arbitrary selectors, network requests, automated final Submit or online fallback. | Local, only with explicit human approval |
| Agent next-page transition (normal HTTP) | Separate nonce-bound CLICK ONLINE NEXT; one deterministic intermediate button click; only structural verification while online; restore offline and deny-all HTTP before next planning. | Human-approved local executor |
| Manual next-page transition (normal HTTP) | Separate CONNECT consent each time; native HTTP(S) requests, methods, queries, redirects and origins allowed; WebSockets/service workers remain blocked. Restore offline and deny-all HTTP routing before discovery. | Human |
| Restricted manual transition / final handoff | If enabled, exact same-host GET/HEAD and explicitly allowed POST paths, no redirects/retries; manual actions only, re-isolation after transition. | Human |
| Receipt verification | Optional endpoint-specific metadata contract; local attachment alone does not prove server receipt or successful application. | Local verifier |

The browser policies are not an OS firewall. They do not prevent the operator from interacting outside the intended workflow or undo already authorized remote changes. Do not authorize endpoints without understanding their effects.

Offline Next accepts only a unique, visible, enabled native `button[type="button"]` labeled Next or Next step without form-action or supported exclusion attributes. It checks the reviewed snapshot again after CLICK NEXT, resolves the control anew, clicks once, and waits briefly for a distinct complete form. It cannot be combined with manual online POST allowlists; if it fails, stop rather than retrying or opening the network. Custom or ambiguous navigation, authentication challenges and final submission remain human-controlled. Server-backed intermediate buttons can use the separately approved online click tool below.

### Approval-gated page navigation and recovery

Workday Save and Continue and other server-backed transitions may return a network error while browser networking is isolated. The navigation decision after every reviewed page (before the page limit) proactively offers AGENT NEXT (recommended for server-backed forms), MANUAL ONLINE for normal HTTP networking, ONLINE for restricted paths, NEXT for offline navigation, FINISH or CANCEL. The default settings do not turn networking on automatically. Explicit offline Next automation is a mutually exclusive mode.

```mermaid
flowchart TD
    A["Reviewed page"] --> Q{"Navigation decision (offline browser)"}
    Q -->|AGENT NEXT| K{"Unique supported target and explicit CLICK ONLINE NEXT?"}
    K -->|Approved| B3["Recheck; native HTTP; one click; stable distinct form; re-isolate"]
    K -->|No unique target| F
    K -->|Cancel| X
    B3 --> D
    Q -->|MANUAL ONLINE| J{"Explicit CONNECT?"}
    J -->|Yes| B2["Human Save and Continue with native HTTP"]
    J -->|Cancel| X
    B2 --> C
    Q -->|ONLINE| G["Choose verified candidate paths, reuse or edit"]
    G -->|DISCOVER| B1["Human offline navigation; observe blocked requests"]
    G -->|Back or invalid| Q
    G --> H{"Explicit TRANSMIT?"}
    H -->|Yes| B["Human controls Save and Continue with restricted networking"]
    H -->|Cancel| X["Stop safely"]
    Q -->|NEXT| B1
    B --> C["CONTINUE if visible / CHECK if failure; re-isolate"]
    B1 --> C
    C --> D{"Distinct complete form?"}
    D -->|Yes| E["Fresh planning and approval"]
    D -->|Incomplete or unsafe origin| X
    D -->|Already reviewed| F{"Navigation recovery / candidates after DISCOVER"}
    F -->|AGENT NEXT| K
    F -->|MANUAL ONLINE| J
    F -->|RETRY offline| B1
    F -->|"ONLINE or discovered candidates available after DISCOVER"| G
    F -->|FINISH| I["Finish with previously reviewed pages"]
    F -->|CANCEL| X
    Q -->|FINISH| I
    Q -->|CANCEL| X
```

- AGENT NEXT is a local deterministic tool, never a managed-model browser capability. Isolate before discovering a unique visible enabled native non-submit button labeled Next, Next step, Save and Continue, or Save & Continue. Only the known Workday `bottom-navigation-next-button` with the exact intermediate save label may additionally be a native submit-type button; final Submit, conflicting accessibility labels, form-action overrides and ambiguity are rejected. Preview the target and native HTTP consequences, then require the distinct nonce-bound CLICK ONLINE NEXT consent. Revalidate the reviewed form, same authorized main tab, unique original DOM element and descriptor both before and after reconnecting. Click once (no force, Enter, guessed selector or automatic retry), poll local structural metadata for a stable distinct complete form, and re-isolate in a shared finally-guarded native HTTP window. Verify the stable form again offline. Unchanged and unavailable outcomes enter bounded navigation recovery without plan replay; uncertain changed forms or unsafe origin changes stop. Cancellation cooperatively re-isolates and does not undo prior transmissions. The Pydantic `NextNavigationResult` reports status, click attempt and network authorization; LangSmith records the sanitized status and click-attempt flag. Only the local orchestration invokes this tool, and no final submission or receipt verification is authorized.
- MANUAL ONLINE is a distinct human-only phase, with no endpoint allowlist. Selecting the option only opens a nonce-bound CONNECT consent; networking stays isolated until the exact affirmative decision. After consent, remove deny-all HTTP routing and set offline false, letting Chromium perform its own requests including query-bearing POSTs, other methods, redirects and cross-origin resources. This is broader than restricted routing and may transmit/autosave applicant data immediately. The existing WebSocket deny handler and blocked service workers are retained. No request observation, receipt verification, agent clicks, field operations, discovery, or LLM planning during this phase. On CONTINUE, CHECK, cancellation, browser closure or exception, restore offline mode and deny-all HTTP routing in a finally block; a failed restoration stops the run. Recheck the original authorized origin and distinct complete structure before any next plan. This option never changes the final restricted handoff or persists consent for later pages.
- Choosing ONLINE only opens the local path configuration/review, with networking still offline. When no candidates are known, DISCOVER starts a guided human-controlled offline observation attempt; a repeated distinct-check with observed candidates goes straight to selection. USE PATHS or EDIT PATHS for previous proposals without additional observations; BACK or blank/invalid input returns to the navigation decision. TRANSMIT is separate and required for **every** restricted online transition. NEXT and RETRY always remain offline even with saved paths. No automated browser clicks in manual mode; human control only.
- Same-host GET/HEAD and exact query-free verified POST paths are permitted only in the approved manual phase; no redirects, retries, other methods or origins in this restricted mode. Authorization may transmit applicant data immediately. Temporary transition paths can be reused within the attempt but are not persisted to tracker settings or propagated to the separate configured final handoff. Existing configured upload receipt endpoints must remain in a restricted transition allowlist.
- During offline or restricted manual navigation, observe up to 20 bounded, query-free exact same-host POST path candidates not in the selected allowlist, without authorizing or forwarding those requests. These are transient local hints, cleared on a new attempt or distinct page; no request bodies, headers, query strings or paths go to the managed planner or LangSmith. If no verified path is available, an offline diagnostic attempt may surface candidates. A Pydantic `NavigationEndpointPrompt` serializes prompt-scoped IDs, exact paths and their source (observed or previous) to the local UI. The checkbox list is initially unselected; the CLI lists the same IDs. The nonce-bound response contains selected IDs, which are resolved against the exact prompt and validated again for bounds, syntax and configured receipt requirements. Manual entry and retry remain available; selected IDs do not authorize anything until the separate exact-host/path TRANSMIT prompt. No path values are stored in the tracker or exported to LangSmith. Some sites do not issue requests while offline, so not every request is observable or supported; never guess endpoints.
- CONTINUE, labeled **Next page is visible**, is an operator acknowledgment rather than proof of navigation. CHECK, labeled **Navigation failed / check page**, requests isolated discovery without asserting success. Both re-isolate before any new snapshot or plan. The orchestrator compares the redacted URL and structural fields against all reviewed snapshots; incomplete/unsafe discovery still stops.
- A repeated reviewed structure records discovery as `not_completed`; no duplicate plan/actions and no additional page slot consumed. The browser stays open. Recovery is bounded to three human-directed retries per intended next page; at the limit the user can FINISH or CANCEL. Finishing reviewed pages is not evidence of submission.
- The dashboard uses Page navigation choice, Agent online navigation approval, Manual online navigation consent, Navigation allowlist, Navigation candidate selection, Manual online authorization, Manual navigation and Navigation recovery checkpoints. LangSmith records proposed, selected and actually authorized endpoint counts, selected network mode, separate normal-network authorization flag, online consent, CONTINUE/CHECK/CANCEL acknowledgment, discovery request, and distinct/repeated discovery outcome without endpoint paths. No new managed-model-callable browser capability is introduced.

## 6. Research and verification

Existing local regression corpus, optional managed experiments, feedback capture and GEPA are retained, not expanded in this PR. Use `make tests` and `make ci` for regression validation. The [historical reference](legacy-reference.md) retains prior research instructions. Synthetic fixtures test behavior, not real ATS compatibility or live managed planning quality.

## 7. LLM suitability audit

LLMs should handle language ambiguity and evidence selection, not replace invariants or authorization.

| Existing tool or responsibility | Decision | Reason |
| --- | --- | --- |
| `search_semantic_evidence` / semantic resume evidence extraction | **Switch to LLM** | A small resume and answer bank fit a bounded reference-based retrieval task; no embedding model is needed. The LLM selects and synthesizes complementary sources by meaning for human review. |
| `lookup_common_answer` / `map_fields` | **Hybrid** | Keep exact/curated aliases as the cheap, private fast path. The new LLM fallback handles paraphrases and unfamiliar questions; a human must confirm the cited value. |
| `extract_resume` / PDF and contact extraction | **Hybrid** | Parse bytes, extract unique identifiers and recognize sections deterministically; semantic retrieval interprets those excerpts. Whole-resume LLM extraction/classification of unfamiliar headings or OCR could be a future opt-in extension; not needed for verified contact facts and would broaden private input. |
| `search_resume` | **Keep deterministic** | Exact keyword search remains a useful local-only fallback and supports provenance, especially when managed search is declined. |
| `draft_form_plan` / hosted public inspection | **Already LLM-backed** | Use managed reasoning and reviewed prompts rather than another model or local reasoning loop. |
| `inspect_form` / `snapshot_form` / ATS adapters | **Keep deterministic** | DOM structure, unique locators, native options, disabled state and snapshot identity are observable facts. LLM interpretation may assist question-to-evidence mapping, never invent selectors or controls. |
| `resume_status`, `load_common_answers`, `merge_reviewed_answers`, `publish_confirmed_snapshot`, `remember_answers` | **Keep deterministic + human** | Hashes, parsing, conflict detection, consent, atomic persistence and nonportable-answer safeguards need exact behavior. |
| `needs_human_input`, `confirm`, `ask_questions` | **Keep human as authority** | LLMs retrieve evidence and suggest matches; they cannot answer sensitive or unsupported questions, grant consent or approve execution. |
| Chromium actions, network routes, URL/POST policy, receipt verification | **Keep deterministic** | Capability checks, network isolation, host validation, execution and verification are safety boundaries, not language tasks. |

Future candidate: broader semantic resume extraction, requiring its own privacy/review contract. Do not change the safety boundary or GEPA/evaluation corpus in this PR.

## 8. Central prompt registry

All authored model prompts, task-message templates, model-visible function descriptions and terminal input prompts are defined in [`job_application_agent/prompts.py`](../job_application_agent/prompts.py). The previous `planner_prompts.py` is a compatibility re-export with no prompt definitions.

| Prompt family | Consumers |
| --- | --- |
| Reference-only planner and reviewed variants | discovered planning, evaluation, prompt experiments |
| Hosted inspection and fixture browser tasks | managed browser |
| Synthetic fixture draft and revisions | managed fixture planner |
| Semantic source-reference retrieval | managed semantic search |
| GEPA reflection instructions, template and experimental aid | paused synthetic research only |
| Human confirmation and question entry | CLI, dashboard prompt bridge, browser, offline executor, answer memory, feedback |

Existing planner strings/fingerprints and fixture task contracts are preserved. Dynamic form/evidence JSON is data assembled at call sites, not an authored instruction. No new prompt variants or evaluation data are introduced.


## 9. Local dashboard and persistence

The local-development dashboard is a thin interface over the existing orchestrator, not a new agent harness. The backend invokes the same public `tools.prepare_application` once per execution attempt; the managed Agents API, reference-only planning, deterministic local mapping and offline executor are unchanged. Only one active application is supported. A job can be started after the previous worker finishes, fails or is cancelled.

```mermaid
flowchart TD
    U["Operator in browser: localhost dashboard"] -->|"Choose PDF / import drafts / confirm one Q&A"| A["Loopback HTTP API"]
    A --> I["User Profile Indexing (cached)"]
    I --> P["Seed User Profile: private PDF, resume cache and answer JSON"]
    A --> D[("SQLite / optional local PostgreSQL: common_answers, applications, application_runs")]
    U -->|"Enter job URL / model and settings / resume"| A
    A --> W["Single application worker / ui_runtime"]
    P --> W
    W --> T["tools.prepare_application"]
    T --> M["OpenAI Agents API: reference-only planner"]
    M -->|"Proposal references; validate locally"| T
    T -->|"Only after APPROVE"| X["tools.execute_approved_plan"]
    T <-->|"Exact ask/show prompts"| Q["Nonce-bound prompt bridge"]
    Q <-->|"APPROVE, REVIEWED, answers and other decisions"| U
    X -->|"Offline form fields and PDF attachment"| B["Separate headed Playwright Chromium"]
    U <-->|"Actual form review / manual sign-in, navigation and submission"| B
    T -->|"Immediately publish each confirmed Q&A snapshot"| P
    W -->|"Mirror confirmed snapshot before next prompt"| D
    D -->|"Live profile and tracker state"| A
    A -->|"Poll approximately every 1.2 seconds"| U
    W -->|"Attempt outcome and answer review metadata"| D
    T -.->|"Mandatory trace tree"| LS["LangSmith project (metadata only)"]
    U -->|"Explicitly report actual submission"| A
```

| Step | Operator / UI | Backend |
| --- | --- | --- |
| 1. User Profile Indexing | Upload text-based PDF, import drafts or enter questions, and confirm each nonblank answer independently. | Extract the PDF locally; cache evidence by SHA-256 and persist the answer bank/review metadata as the Seed User Profile for reuse across jobs. |
| 2. Start one job | Provide HTTPS URL and optional company/job title; select LLM model from the account catalog (documented fallback if unavailable), browser, page limit and opt-in settings. | Require fresh profile; create running attempt; start one worker. |
| 3. Open form | START, confirm resume reuse, sign in or navigate in launched Chromium, CONTINUE. | Isolate browser; take fresh snapshot of observed controls. |
| 4. Resolve | Answer directly or authorize joint semantic search; review the current question/answer and provenance in either branch. | Map evidence locally; for consented search, send the exact preview of cached resume and latest eligible Q&A to the selected model. The same model plans using opaque references and cannot issue browser mutations. Each eligible answer immediately updates the canonical bank, database mirror and next semantic-search evidence. |
| 5. Approval 1 | APPROVE exact proposed page plan, revise via written feedback, or cancel. | Preview a locally resolved correction, confirm it, and regenerate the plan before approval; then call the shared `execute_approved_plan` tool to perform and verify offline Playwright fill/select/check/attach actions. |
| 6. Approval 2 | Review actual Chromium form and confirm REVIEWED or cancel. | Require review of verified controls before navigation; confirmed Q&A has already been saved. |
| 7. Reuse / continue | Review the updated Common application questions table; AGENT NEXT / MANUAL ONLINE / ONLINE / NEXT / FINISH / CANCEL, with separate CLICK ONLINE NEXT, CONNECT or TRANSMIT consent. | Canonical JSON and database mirror update at each answer confirmation, before the next question or draft. Later searches see the updated bank; deterministic mapping uses the initial run bank. Repeat 3–7 on more pages as applicable. |
| 8. Final handoff | If exact same-host POST paths were configured, approve TRANSMIT, manually complete the reviewed form and close the tab. | Restrict permitted online requests; no automated Submit, sign-in, upload retry or submission verification. |
| 9. Track and repeat | Mark submitted only after personally submitting; enter next job URL. | Write finished attempt status; stamp `applied_time` only on explicit human report. |

At draft approval the user can enter local written feedback, such as "GitHub link is wrong, should be https://github.com/my-profile instead". The local resolver identifies one supported control and exact replacement (or skip); ambiguous text requires an explicit field and value. It previews the correction, awaits APPLY, updates the local permission mapping and applicable answer memory, and generates a fresh managed plan using only opaque references. BACK keeps the draft; CANCEL stops. Each revised draft needs independent APPROVE, and a page permits up to ten revisions. Raw feedback and corrected values are not sent to the managed planner or LangSmith. Existing conflicting saved answers are preserved.

The dashboard defaults to seven pages (1–10 configurable), `gpt-6-luna` (unless `OPENAI_AGENT_MODEL` overrides it), and offering collective LLM semantic search. The model dropdown lists all IDs from the authenticated, paginated Models API, with explicit refresh and the documented Agents-model fallback if the catalog is unavailable. Catalog membership does not establish Agents API compatibility. The selected model is fixed for the attempt and reused on resume. Every semantic search still requires exact-input review and consent. The CLI uses its own defaults: one page and semantic-search opt-in. Offline Next is opt-in, after review and explicit CLICK NEXT, and cannot be combined with allowed online POST paths. Without online handoff, preparation closes the isolated browser; a local PDF attachment is not a verified server upload. Server-backed navigation proactively offers an approval-gated agent Next click with native HTTP, manual normal HTTP, or restricted online configuration; final submission remains separately authorized and manual. Optional upload receipt contracts and structural feedback capture remain CLI-only.

### Data and refresh policy

The default profile directory is `data/local-ui/` (ignored by Git). `resume.pdf`, `resume-cache.json` and `answers.json` are private local files; the existing JSON answer bank remains the canonical workflow input. SQLite (`ui.sqlite3`) is the default metadata/ledger store. PostgreSQL uses the same three tables, with UTC timestamps and no ORM:

| Table | Column(s) | Meaning |
| --- | --- | --- |
| `common_answers` | `question` (primary key), `answer` (nullable) | Current reusable question/answer pair; null or blank represents unknown. |
| | `created_at`, `updated_at` | First saved and last changed. |
| | `confirmed_at`, `resume_sha256` | Last explicit answer review and the resume version it was reviewed against. |
| `applications` | `id` (primary key), `url`, `company`, `job_title` | One row per tracked application; metadata is operator entered, not inferred. |
| | `resume_sha256`, `created_at`, `updated_at` | Resume version used, attempt start and last state change. |
| | `status`, `applied_time` | running, prepared, handoff_complete, cancelled, failed, interrupted, or submitted_reported; applied time is the human-report timestamp, otherwise null. |
| `application_runs` | `id` (primary key), `application_id` (foreign key) | Each execution attempt, linked to the existing application. |
| | `settings`, `stage`, `trace_id`, `status`, `created_at` | Validated options (including the selected browser and LLM model for planning and semantic search), last coarse checkpoint, LangSmith trace ID, outcome and start time. No browser state, answer values or approvals stored in this table. |

Workflow settings expose two Chromium-engine browser choices with a brief hover/focus description. The default, Chrome for Testing, is the Playwright-managed version-pinned browser (the existing test executable override remains supported). Installed Google Chrome uses Playwright's explicit `channel="chrome"` and can help diagnose site compatibility, though automatic updates reduce reproducibility. Both launch a new browser and isolated nonpersistent context with the same network guards and approvals; neither accesses the operator's personal Chrome profile. An unavailable selected browser stops with a sanitized diagnostic, without a silent fallback. The CLI exposes the same choice using `--browser`.

A stopped, interrupted or cancelled application can be resumed from the tracker after explicit reconciliation confirmation. The worker opens a fresh browser with the saved settings (including browser and model; old records without those settings use Chrome for Testing and the configured default model, with offline-only navigation defaults), reuses the current reviewed Seed User Profile, and the operator navigates to the saved/current form, manually selecting server-backed dropdown options before CONTINUE if needed. Discovery and approvals are fresh; no automated replay of prior actions, persisted credentials or unreviewed answers. The new run has its own trace ID and ledger run history, including previous trace IDs. Only the application row's status is reset; previously submitted or completed rows cannot be resumed.

A byte-identical PDF with valid extraction cache retains its freshness timestamp. A new PDF re-extracts evidence and makes nonempty answers reviewed against the old digest stale; confirm each stale nonempty answer independently before starting another job. There is no fixed TTL, automatic answer inference, or immutable revision history. Import merges drafts into the existing bank and preserves confirmations of identical entries; changed/new nonempty entries remain unconfirmed. Each row has an independent confirm/save-unknown and remove action; the single-question confirmation endpoint compares the previous question/value and current resume digest before writing that row, and refreshes only its review stamp. An empty bank is also supported. Start/resume requires all nonempty answers to be current and confirmed. Newly learned eligible answers are mirrored immediately when entered or explicitly selected, including during the current page, with no extra save prompt. Written draft corrections are saved only after explicit correction confirmation. Confirmed eligible answers survive cancellation and execution failure independently of the browser review. The dashboard polls state approximately every 1.2 seconds, shows recent updates first and displays a snapshot timestamp. Later conflicting confirmed pages withdraw entries learned earlier in the same run while preserving the pre-run bank. Draft row edits remain local until that row is confirmed; importing a JSON file persists new or changed rows as drafts and does not implicitly confirm them. The UI shows the latest 200 applications and their execution history. Closing/restarting the server preserves the files/tables; orphan running attempts are marked interrupted, not automatically resumed.

### Optional local PostgreSQL

With Docker Compose installed, choose a strong URL-safe local password and export it as `JOB_AGENT_DB_PASSWORD`. Then:

```bash
docker compose up -d postgres
make install-ui-postgres
export JOB_AGENT_DATABASE_URL="postgresql://job_agent:${JOB_AGENT_DB_PASSWORD}@127.0.0.1:55432/job_agent"
make ui
```

Configure `OPENAI_API_KEY` as usual. Percent-encode any special characters in the password used in the DSN. Compose binds PostgreSQL to loopback and persists data in a named volume; `docker compose down` stops it without removing the volume. Unset `JOB_AGENT_DATABASE_URL` for SQLite. Use a dedicated database per profile; switching databases does not migrate the old ledger, and the JSON answers are mirrored into the selected store. For a separate local profile use `make ui ARGS='--port 8766 --data-dir data/another-profile'` (separate database if using PostgreSQL).

Run `make tests-postgres` with `JOB_AGENT_TEST_DATABASE_URL` set to an isolated local test database. The integration test creates and drops its own schema. CI also has a disposable PostgreSQL integration job.

### Local security and limitations

- The server binds to 127.0.0.1 only, with exact Host/Origin checks, per-server API token, no browser cross-origin access, no external frontend dependencies, no request logging, restrictive CSP, and no public deployment. It is designed for a trusted single operator on macOS/Linux, not a multi-tenant or remotely exposed server.
- Profile directory permissions must be owner-only; one server locks each directory. Do not edit these private files directly during a run or point multiple profiles at the same PostgreSQL database. File and database updates are separate operations; interrupted or failed updates may require review. Data is not encrypted by the application; use local disk encryption and private backups. URLs (including query parameters) and supplied job metadata are stored locally. Never commit applicant files or credentials.
- Prompt responses use unique IDs tied to the active job; stale or repeated responses are rejected. Manual profile edits are disabled while the worker runs; its validated per-question publication callback may still update the profile. Cancellation is cooperative, not retroactive: an in-flight managed/browser operation may finish before stopping and already-authorized network changes may persist.
- The session activity and exact review context are in-memory only. The API key stays in the backend environment. The default semantic-search flow still requires per-query consent to send previewed evidence to OpenAI.
- This is a local development UI and fixture-tested workflow, not a guarantee of compatibility with real hiring sites. Live Agents API and real ATS behavior still need validation.


## 10. Required LangSmith telemetry

[LangSmith](https://smith.langchain.com/) is the mandatory observability backend for the live agent. The installed Python SDK is a regular runtime dependency (`langsmith>=0.18,<1`). Use a private workspace/project and an API key authorized to write traces. The same application root is created by the public `tools.prepare_application` call for both the UI background worker and the CLI. The dashboard runs a connectivity check before binding its local server. Other live browser and managed CLI commands create a `cli_agent` root; no raw argument decorators or managed OpenAI session exports are used.

### Configuration and verification

Create a key in your LangSmith workspace settings, export `LANGSMITH_API_KEY`, and optionally set these values:

| Variable | Meaning |
| --- | --- |
| `LANGSMITH_API_KEY` | Required secret, backend environment only. |
| `LANGSMITH_PROJECT` | Tracing project name, default `job-application-agent`. Use a name without personal data. |
| `LANGSMITH_WORKSPACE_ID` | Workspace UUID when needed (e.g. a key with access to multiple workspaces). |
| `LANGSMITH_ENDPOINT` | HTTPS hosted US endpoint `https://api.smith.langchain.com` (default) or hosted EU endpoint `https://eu.api.smith.langchain.com`. Other destinations/mirrors are not supported. |

```bash
export LANGSMITH_API_KEY="your-langsmith-key"
export LANGSMITH_PROJECT="job-application-agent"
make telemetry-check
make ui
```

Set `OPENAI_API_KEY` separately before launching the agent. `make telemetry-check` performs real synchronous create/finish of a synthetic root and child spans, including cancellation, with an independent trace ID. It succeeds only if every SDK write returns successfully; child PATCH requests preserve the exact parent identity. Find the reported trace ID in the configured project, then start a job and use the new ID in the UI activity log or CLI. The footer links to LangSmith's dashboard. The key is never delivered to frontend code; no API key or real applicant profile is required for tests.

The previous `JOB_AGENT_LANGSMITH` opt-in flag has been removed. This is explicit manual SDK instrumentation, so neither `LANGSMITH_TRACING=false` nor an environment sampling rate disables it. Explicit configuration and 100% sampling apply to this app's manual SDK runs. The optional `JOB_AGENT_TELEMETRY=1` local JSON stderr supplement does not change required remote tracing. Official [LangSmith Python SDK reference](https://reference.langchain.com/python/langsmith) describes the SDK; this implementation sends explicitly constructed structural span inputs and results, never raw function arguments or return values.

### Observability schema v2

[telemetry_schema.py](../job_application_agent/telemetry_schema.py) defines a separate Pydantic input/output contract per trace operation. These are explicitly allowlisted structural metadata, not the actual tool payloads described in [typed tool contracts](#typed-tool-contracts-and-managed-invocation). Every input includes `schema_version` and a fixed `purpose`; every output includes `result_description`, `outcome`, and `duration_ms`. Stage fields are populated when the corresponding information is known, rather than inventing values on an early failure. Inputs are recorded at span start; outputs are posted at span completion. Existing historical traces are not retroactively enriched. The SDK stays synchronous, so the additional semantic-search span introduces two required trace writes per attempted search (including a refusal). Approved model IDs use a fixed allowlist; arbitrary account-specific model IDs are represented by `other`.

| Span | Inputs (examples) | Outputs (examples) |
| --- | --- | --- |
| application / cli_agent | browser, model, page limit, workflow flags, authorized endpoint count / command | reviewed page count, preparation completed, submission verified (false) / exit code |
| user_profile_indexing / resume_read / answer_load | source type / fixed task purpose | cache status and reuse/extract decision; candidate and saved answer counts |
| browser_open / start and sign-in gates | browser, fresh context, headed mode | launched, page opened, operator confirmation |
| page / discovery | page number, limit, isolation state, retry count | reviewed flag, ATS category, field/required/manual-selector/blocker counts, complete/repeated/incomplete |
| mapping / human_resolution | field and evidence counts, semantic offer or revision mode | mapped field count, direct/semantic/skipped/invalid answer counts, correction decision |
| semantic_search | model, resume-source count, saved-Q&A-source count | authorized/declined/no sources/over budget, validated match counts, draft available, conflict flag, qualitative confidence, found/no-match status |
| planning / approval | model, field/mapping counts, revision number, action summary at approval | fill/select/check/upload/skip counts, unresolved required count, approved/revise/cancel |
| managed_turn / managed_function | model, environment, initial streaming, function category, call number | session acknowledged, terminal state, tool-call count, output presence, cleanup status; allowed action category and response sent |
| execution / verification / review | approved counts and isolation flag / expected control count | preflight, attempted, applied and verified counts; failed action type and fixed error reason; review confirmation |
| navigation / manual_handoff | mode, page/retry number and authorized endpoint count | decision, retry count, transition acknowledgment, observed endpoint count, handoff outcome |
| answer_memory | previous entry count and confirmed-page count | profile changed, saved and changed entry counts |

For example, a discovery span may show the following **Inputs** and **Outputs** in LangSmith. Values are illustrative, not copied from a real application.

Inputs:

```json
{
  "schema_version": 2,
  "purpose": "Inspect visible controls while isolated; reject repeated or incomplete forms.",
  "page_number": 2,
  "already_isolated": true,
  "navigation_retry_count": 0
}
```

Outputs:

```json
{
  "outcome": "ok",
  "duration_ms": 320,
  "result_description": "Structural counts and discovery classification, without DOM or labels.",
  "field_count": 8,
  "required_count": 6,
  "disabled_count": 0,
  "manual_selector_count": 1,
  "blocker_count": 0,
  "ats": "workday",
  "discovery_status": "complete"
}
```

An offline fill blocked by a noneditable field can show these additional execution outputs:

```json
{
  "outcome": "error",
  "phase": "preflight",
  "preflight_passed_count": 3,
  "attempted_action_count": 0,
  "applied_action_count": 0,
  "verified_action_count": 0,
  "failed_action_type": "fill",
  "failure_reason": "control_not_editable",
  "failure_category": "managed_error"
}
```

A managed HTTP 400 before session creation can show `session_acknowledged: false`, `http_status: 400`, `api_operation: "create session"`, `failure_reason: "api_http_error"`, and allowlisted API parameter/code if available. No raw HTTP body, request ID or error messages are exported. A navigation acknowledgment does not prove a distinct page; the subsequent discovery span reports repeated or complete. A repeated snapshot does not consume another page slot. The page span can contain multiple discovery and recovery children. A semantic search refusal is `not_completed` (not an application failure). The UI/CLI still display local context for manual reconciliation. These changes enrich telemetry only; no access or action permissions change.

### Diagnosing a stopped or incomplete attempt

| Observable condition | Meaning and operator action |
| --- | --- |
| `managed_turn` with `session_acknowledged: false`, `http_status: 400`, `api_operation: "create session"` | The managed create request was rejected before a session ID was acknowledged. Inspect allowlisted API diagnostics in the trace and local UI; use `make agents-check` with synthetic data to diagnose the API independently. Do not guess or retry an unidentified session. |
| `execution.failure_reason: "control_not_editable"` and `phase: "preflight"` | The control is not actionable. Inspect the local field-specific UI/CLI message and choose the real option manually where required; no attempted value is exported. |
| `discovery_status: "repeated"` and `outcome: "not_completed"` | The new snapshot is not distinct. Keep the browser open at the recovery prompt; retry offline navigation, consent to normal manual HTTP networking, or explicitly authorize verified same-host transition paths. Never replay the previous plan. |
| `semantic_search.search_status: "declined"` and `outcome: "not_completed"` | The operator chose Answer directly instead of authorizing the managed search. Continue local question resolution. |
| Required trace start/finish error in the dashboard or CLI | The LangSmith write was not acknowledged. A failed span may be missing or unfinished, so inspect local diagnostics and run `make telemetry-check`. Reconcile any prior authorized actions before resuming. |

### Trace hierarchy and execution coverage

```mermaid
flowchart TD
    U["Local UI worker or prepare-offline CLI"] --> A["Required application root"]
    A --> B["START / browser_open / sign-in"]
    A --> I["user_profile_indexing (cached)"]
    I --> J["answer_load / resume_read"]
    A --> P["page (one per page preparation slot)"]
    P --> D["discovery / mapping / human_resolution"]
    D --> E["semantic_search: consent and joint source counts"]
    E -->|"Authorized"| M
    P --> L["planning"]
    L --> M["managed_turn (LLM)"]
    M --> T["managed_function (opaque mapping tool)"]
    P --> H["approval"]
    P --> X["execution: execute_approved_plan"]
    X --> V["verification"]
    P --> R["review"]
    P --> N["navigation"]
    D -->|"Confirmed reusable answer or correction"| S["answer_memory"]
    A --> O["manual_handoff (if configured)"]
    A -.->|"Synchronous start/end for every span"| LS["LangSmith: metadata-only run tree"]
```

Managed semantic retrieval creates a `semantic_search` span under human resolution whether declined, over budget, or authorized; a child `managed_turn` appears only when authorized and dispatched. The live workflow starts a root before loading the resume or opening an application and finalizes it even for cancellation/errors. Each child has its own generated ID, parent ID, common trace ID and ordered timestamps. A span records a fixed operation name/type, start/end time, elapsed duration, outcome (`ok`, `cancelled`, `not_completed`, `error`) and operation-specific, schema-v2 structural inputs and results. The root's LangSmith ID is independent of local ledger and OpenAI session IDs. A cancelled page/run is not reported as a completed application. The trace does not represent managed-runtime internals, chat content, token counts or costs.

### Required stopping criteria and data boundary

- The SDK uses a single explicitly configured hosted endpoint, synchronous create/update operations, no batching/sampling overrides and no automatic environment/runtime metadata. Span creation failure prevents entry to the protected operation. A finish failure aborts before the next operation; if an exception is already propagating, preserve that original error and report the telemetry fault without sensitive details. No silent untraced fallback. The additional startup/trace checkpoint is a stopping criterion supplementing the unchanged canonical diagram; it does not grant browser/network permissions.
- LangSmith sees explicitly allowlisted typed metadata, not applicant data. The SDK input-hiding flag is disabled only because the application constructs and validates the inputs itself; no auto-instrumentation is enabled. Schema constraints permit fixed enum values, bounded integer counts and booleans, never arbitrary strings or nested business objects. No URLs, company/title, application/managed-session IDs, resume bytes/text/digest, common answers, prompts, raw tool arguments/results, DOM/control labels, screenshots, cookies, credentials, exception text/traceback or feedback files are captured. Request metadata necessarily includes timestamps, tracing project/workspace and authentication to the trusted endpoint. Backend telemetry networking is independent of deny-all browser networking.
- Synchronous trace writes add network latency and trace volume. If LangSmith becomes unavailable mid-run, previously applied local changes or human-authorized remote transmissions cannot be undone; the attempt stops at the next trace boundary and may have an incomplete trace. Do not blindly retry a stopped attempt.
- Help, tool catalog, un-managed synthetic evaluation/fixtures, local-only applicant evidence, feedback review, and session inspection/cleanup are not live agent executions; they do not require a LangSmith account or attempt remote tracing. Explicit managed experiments do require tracing; synthetic test mocks remain credential-free. This keeps regression gates and recovery available during service outages.
- Trace startup/finalization failures report only fixed diagnostic hints and a numeric HTTP status when available; no raw SDK exceptions, response bodies or credentials are displayed. For HTTP 403, verify write access and specify the workspace UUID with `LANGSMITH_WORKSPACE_ID`; for HTTP 401, verify the key and account region.
- Automated coverage checks root/child relationships, operation schema coverage and strict input/output validation, privacy redaction, cancellation, semantic consent and counts, safe preflight progress/failure and HTTP 400 status/code diagnostics, SDK serialization without real HTTP, missing configuration, transport failure, and dashboard worker integration. Live ingestion is verified by the operator with `make telemetry-check`; CI uses a synthetic mocked transport, not a personal key.
