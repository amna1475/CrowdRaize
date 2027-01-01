# ASST module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. ASST-F05 (web assistant) is built by the frontend engineer and shown for context only.

## Test pattern for this module
Feature files do **not** ask for new automated tests (A-33), except that ASST-F04 *is* a test asset: the evaluation set. After ASST-F04 the Implementer receives `tests/README.md`, then `asst.module.prompt.md`.

## Rules from the spec that shape this module

| Rule | What it means here |
|---|---|
| Read-only (FR10.1.2) | No tool changes business data. The only write is a fresher progress snapshot. |
| Portfolio only | Core checks every call. The model cannot widen the set. |
| LI-11 | `advisory_scope=information_only`, the disclaimer in every `done` event, no advice on whom or how much to back. |
| Untrusted text (DASH-A7, H4) | Jira and Notion text goes to the model only inside `<data source="…">` blocks. |
| Honest gaps | A missing integration is stated, never guessed around. |

## Module assumptions (ASST-A1 …)

| ID | Assumption | Why |
|---|---|---|
| ASST-A1 | Core app `crowdraise.assistant`; the graph lives in `apps/ai/app/graphs/`. | Layout in `02-implementer-instructions.md` §4. |
| ASST-A2 | "Open deal" = `DealStatus` `open`, `summary_pending`, `agreed` or `contracting`. | `contracted` deals are covered by their contract; `abandoned` ones are over. |
| ASST-A3 | Contract, statement and P&L tools need a contract; a deal alone gives only Jira and Notion data. | DIST-F01 shows P&L only to investors with a contract. |
| ASST-A4 | The live MCP refresh is `integrations.sync.run(…, "assistant")`, at most 10 s, then the stored snapshot. | It already handles grants, locks and pauses. |
| ASST-A5 | The service token's `sub` must equal `investor_id`. | Stops the AI service from being used to read someone else's data. |
| ASST-A6 | Tool results have one shape, and gaps are results (`ok=false`), not errors. | The answer can then explain the gap. |
| ASST-A7 | The intent → tool map is in the AI service (`assistant_routing.py`), not in Core. | The graph uses it. |
| ASST-A8 | Startups are matched by name in code. A name outside the portfolio refuses the whole question. | Safer than letting the model decide. |
| ASST-A9 | Up to 8 calls per question; what was cut is reported. | Module rule 6. |
| ASST-A10 | A refusal is a normal stored answer, not an HTTP error. | The frontend shows it in the chat. |
| ASST-A11 | Sources and the freshness note are built from the call log. | They must be true. |
| ASST-A12 | One thread per startup plus one for the whole portfolio. | `module.md` lists threads but no "new thread" endpoint. |
| ASST-A13 | Unsupported figures are logged and get a warning line; the streamed text isn't replaced. **(owner)** | Holding back the stream would break live output. |
| ASST-A14 | History stays readable after an investment ends. **(owner)** | The spec is silent. |
| ASST-A15 | The evaluation files are in `assistant/tests/assistant_eval/`. | `module.md` gives a relative path only. |
| ASST-A16 | The live evaluation is opt-in. | Costs money and isn't deterministic. |

## Open questions for the project owner

| ID | Question | Built until answered |
|---|---|---|
| ASST-Q1 | Should investors with only an open deal see Jira and Notion data through the assistant? DASH may be stricter on its progress page. | Yes, as module rule 3 says. |
| ASST-Q2 | How long is assistant history kept? | No automatic deletion. |

## What ASST uses from other modules

| Used | From | By |
|---|---|---|
| Gateway, `call_stream`, budget, throttle, service JWT | PLAT | F01–F03 |
| `progress.for_assistant`, `sync.run` | DASH | F01 |
| Contracts and deals | CNTR, NEGO | F01 |
| `statements.build`, milestones | MILE | F01 |
| Accepted P&L reports, allocations | DIST | F01 |
| Streaming pattern, `li11.py` | ADVS | F02, F03 |

If a name differs when you build, adapt the call site and record it in your report. If something does not exist at all, stop and report.

## Component diagram

```mermaid
flowchart TB
  INV[Investor] --> F03
  subgraph CORE["Core: crowdraise.assistant"]
    F01[F01 tools + portfolio guard ✅ built]
    F03[F03 ask, stream, history ✅ built]
  end
  subgraph AI["AI service"]
    F02[F02 classify + route graph ✅ built]
    ANS[F03 answer route ✅ built]
  end
  F04[F04 evaluation set ✅ built]
  WEB[F05 web assistant - frontend engineer]
  F03 --> F02 --> ANS --> F03
  F02 -- service JWT, GET only --> F01
  F01 --> DASH[DASH snapshots + sync]
  F01 --> CM[CNTR, MILE, DIST data]
  F04 -. runs .-> F03
  WEB -.SSE.-> F03
```

## Data model (as built)

```mermaid
erDiagram
  USER ||--o{ ASSISTANT_THREAD : asks
  STARTUP |o--o{ ASSISTANT_THREAD : "scoped to"
  ASSISTANT_THREAD ||--o{ ASSISTANT_MESSAGE : contains
  ASSISTANT_THREAD {
    uuid id PK
    uuid investor_id
    string scope "startup|portfolio"
    uuid startup_id "null for portfolio"
  }
  ASSISTANT_MESSAGE {
    uuid id PK
    string role "user|assistant"
    text content
    json intent
    json tool_calls "tool, startup_id, args, ts, ok, reason, duration_ms"
    json sources "tool, fetched_at, ref"
    string freshness_note
    bool refused
    bool advice_refused
    bool truncated
    string ai_model
    string ai_prompt_version
  }
```

## New AI tasks

| Task | Tier | Class | Scope | Streaming | Feature |
|---|---|---|---|---|---|
| `assistant_classify` | classify | standard | information_only | no | F02 |
| `assistant_answer` | chat | standard | information_only | yes | F03 |

## As built (differences from the plan)

| Topic | What was built |
|---|---|
| `pnl_reports` | Added after DIST was merged: the newest 8 `accepted` reports (period, currency, revenue, expenses, net profit; no founder notes), needs a contract. `financials` calls `pnl_reports` then `ledger_statement`, so five or more startups reach the 8-call cap and the answer is marked truncated. |
| Names outside the portfolio | Besides the classifier's mentions, code checks the question against every other startup name (`other_startup_names` from the portfolio endpoint) before any model or tool call. A startup named like an ordinary word can cause a wrong refusal. |
| Data blocks | The gateway's `<data>` tag has only `source`; the startup name and `fetched_at` are the first lines inside the block. |
| Live refresh | One sync per integration per 60 s, waited on for at most 10 s. It writes the snapshot, the integration's sync fields, an MCP grant and outbox events (agreed with the owner). |
| Logs | Application logs hold argument names only; the stored `tool_calls` hold the values. `httpx` logs at WARNING. |
| Deployment | Core runs gunicorn `gthread` with `WEB_THREADS` (default 8); compose sets `CORE_URL` for the AI service. |
| Core endpoints | `GET /internal/assistant/portfolio`, `GET /internal/assistant/tools/{tool}`, `POST /api/v1/assistant/ask`, `GET /api/v1/assistant/history`. |
| AI | `POST /v1/graphs/assistant`; `app/graphs/assistant{,_routing,_answer,_tools}.py`; tasks `assistant_classify`, `assistant_answer`. |
