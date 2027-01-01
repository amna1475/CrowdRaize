# ASST-F01: Read-only assistant tools and guardrails

Module: ASST (Investor Assistance Panel)   Order: 1 of 4   Size: M
Depends on: DASH-F05, DIST-F01, MILE-F08   Unlocks: ASST-F02

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/asst-module.md` (ASST-A1 to A6) and the Implementation Reports of DASH-F05 (`progress.for_assistant`), DIST-F01, DIST-F03, MILE-F08 and the internal endpoints of NEGO and DASH. Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All ASST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Give the assistant a small set of read-only tools, each checked in Core against the investor's own portfolio, so that no prompt can make it read another startup's data (FR10.1.2, module rules 2 to 4).

## 2. Context From Earlier Work
Exists as built:
- `integrations.progress.for_assistant(startup_id)` returns `jira`, `notion`, `indicator`, `fetched_at`, `stale`, `connections`. It does **no** access check: the caller must.
- `integrations.sync.run(integration_id, trigger) -> SyncResult(status, changed)`: a deterministic MCP sync with a single-use grant, a lock and paused-provider handling.
- `milestones.statements.build(contract)`, `Milestone` rows, `contracts.for_participant`, `Contract.status`.
- `ServiceJWTAuthentication`, `IsService`, the `internal/` list in `config/urls.py`; in the AI service `app/service_jwt.mint(...)`, `Settings.core_url` and the call pattern of `app/mcp/service.py::redeem_grant`.

From earlier prompts: DIST-F01 `PnLReport` (`accepted` reports only), DIST-F03 `DistributionAllocation`.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Create the app `crowdraise.assistant` (label `assistant`) and register it.
2. `portfolio.allowed_startups(investor) -> list[PortfolioStartup(id, name, basis)]`: startups where the investor holds a non-terminal contract (`contract`) or a deal that is still in progress (`deal`). `portfolio.require(investor, startup_id, tool)` raises 403 `not_in_portfolio`.
3. Tools in `assistant/tools.py`, a registry `name -> Tool(fn, needs, args_schema)`:

| Tool | Returns | Basis needed |
|---|---|---|
| `jira_sprint` | sprint name, dates, completion %, indicator | contract or deal |
| `jira_velocity` | velocity per sprint, open issues, blockers | contract or deal |
| `jira_search` | up to 20 recent issues whose title contains `query` (snapshot only) | contract or deal |
| `notion_pages` | page counts by status | contract or deal |
| `notion_milestones` | milestone notes | contract or deal |
| `contract_status` | status, investment, milestones with status and due date, overdue flag | contract |
| `ledger_statement` | the investor's own statement totals and distributions received | contract |
| `pnl_reports` | up to 8 accepted reports | contract |

4. Every result has one shape: `{tool, startup_id, startup_name, ok, data, reason, fetched_at, ref}`. A missing connection gives `ok=false, reason="not_connected", provider="Jira"`, not an error. A deal-only startup asked for a contract tool gives `ok=false, reason="no_contract"`.
5. Freshness: for Jira and Notion tools, when the snapshot is older than 30 minutes and the integration is connected, call `sync.run(..., "assistant")` once per provider and question, wait at most 10 seconds, then answer from the latest snapshot. A failed, skipped or paused sync falls back to the old snapshot with its real `fetched_at`.
6. `GET /internal/assistant/tools/{tool}?investor_id=&startup_id=&query=` (service JWT from `ai`) and `GET /internal/assistant/portfolio?investor_id=`.
7. AI side: `app/graphs/assistant_tools.py`, an async client for those endpoints with a 12-second timeout. It returns typed results and turns 403 into `NotInPortfolio`.

### Business and validation rules
- The service token's `sub` must equal `investor_id`; otherwise 403 `forbidden`. The AI service sets it from the user id that Core signed into the original request, never from the question or the model.
- The user must be an active **investor** in the database at call time.
- Every tool call is checked again in Core, even if the graph checked before.
- Only GET. No tool writes, except the sync in rule 5, which stores a snapshot.
- Text from Jira and Notion is returned with a marker `untrusted: true` on its fields; F02 and F03 wrap it in `<data>` blocks.
- An unknown tool → 404; unknown arguments → 400.

### Non-functional
- p95 under 300 ms without a sync. Constant query count per tool. Log tool, ids and duration, never the data.

### Out of scope
- Choosing tools (F02), writing answers (F03), founder access.

## 4. Design
- **Core decides, the model asks.** The model never holds a credential and cannot widen its scope.
- **Reuse `sync.run` for the live call.** `module.md` allows a live MCP call; the existing sync already does the grant, the lock and the clean-up, so a second path would only add risk.

## 5. Architecture Diagrams
```mermaid
sequenceDiagram
  participant G as AI graph
  participant C as Core internal tools
  participant P as portfolio
  participant S as sync
  G->>C: GET tool (service JWT, sub = investor)
  C->>P: require(investor, startup)
  alt not in portfolio
    C-->>G: 403 not_in_portfolio
  else allowed
    C->>S: refresh when older than 30 min
    C-->>G: data + fetched_at
  end
```

## 6. Implementation Steps
1. Create the app and `portfolio.py`. Deals in progress are listed in ASST-A2.
2. Write the tools and registry, then the internal views.
3. Write the AI-side client.
4. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Shell: an investor with one contract and one deal gets both startups; after termination only the deal remains.
- [ ] `curl` with a minted service token: `ledger_statement` for an owned startup → 200; for another startup → 403 `not_in_portfolio`; token `sub` of another user → 403.
- [ ] A user token on an internal route → 401; a service token on a public route → 401.
- [ ] With Jira not connected, `jira_sprint` returns `ok=false, reason="not_connected"`.
- [ ] With a 40-minute-old snapshot one sync runs; with a 10-minute-old one none does.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/asst-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files: `apps/core/crowdraise/assistant/{apps,portfolio,tools}.py`, `api/{views,urls}.py`, `apps/ai/app/graphs/assistant_tools.py`; `config/settings.py`, `config/urls.py`; `infra/docker-compose.yml` (`CORE_URL` for `ai`).
- Interface: `GET /internal/assistant/portfolio?investor_id=` returns `{startups:[{id,name,basis}], other_startup_names}`; `GET /internal/assistant/tools/{tool}?investor_id=&startup_id=[&query=]` returns `{tool,startup_id,startup_name,ok,data,reason,provider,fetched_at,ref}`.
- Deviations: tests were written here (the owner asked for them per feature); `pnl_reports` was added after DIST was merged; the result also has `provider`; extra reason `no_data` (connected, never synced).
- Notes: one refresh per integration per 60 s. A refresh writes the snapshot, integration sync fields, an MCP grant and outbox events, and repeated failures notify the founder (owner agreed).
- Limitations: none beyond the module report. The smoke run is in `tests/README.md` §9.
- Full suite: run once at the end over F01 to F04 together (not separately after each feature). `make lint` stops at `check-env` on two variables missing from `.env.example` that predate ASST, so ruff, format and mypy were run per app (no findings in ASST files; `makemigrations --check`: no changes).
