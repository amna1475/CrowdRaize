# DIST-F01: P&L report submission and reminders

Module: DIST (P&L Reporting & Investor Distributions)   Order: 1 of 7   Size: M
Depends on: MILE-F08, PLAT-F12   Unlocks: DIST-F03, ASST-F01

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A1 to A5) and the Implementation Reports of PLAT-F12 (files), MILE-F06 (the reminder sweep pattern) and MILE-F08. Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Let a founder report revenue and expenses for each period their signed contracts require, let the investors in that startup read the reports, and remind the founder before a report is late (FR8.1.3, §8 M8.5, module rules 1 to 3).

## 2. Context From Earlier Work
Exists as built:
- `files.services.require_clean(document_id, user)`, `register_access_rule(kind, rule)`; file kind `pnl_attachment` (10 MB) is already declared.
- `Contract.terms_snapshot` keys `instrument`, `currency`, `equity_pct`, `profit_share_pct`, `distribution_frequency` (`monthly|quarterly|annually`), `distribution_ratio_pct`; `ContractTransition` history rows; terminal statuses in `contracts.constants.TERMINAL`.
- `HasRole`, `IsActiveUser`, `HasAdminPermission("payouts")`, `@idempotent()`, `CursorPagination`, `audit.record`, `events.emit`, `notify`.
- Notification types `pnl.due_reminder` and `pnl.submitted`.
- `deals/terms.py` `DEFAULT_TEMPLATE_TERMS`: only `revenue_share` lists the two distribution terms today.

Not built yet: no `crowdraise.distributions` app. DASH already reads app label `distributions`, so that label is fixed.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Create the app `crowdraise.distributions` (label `distributions`), add it to `INSTALLED_APPS` and mount its routes in `config/urls.py`.
2. Model `PnLReport` with the fields in `module.md` §6 plus `frequency` (DIST-A4) and `reported_net_minor` (nullable, what the founder typed). `net_profit_minor` is always computed as revenue − expenses. Partial unique constraint on `(startup, frequency, period_start, currency)` where status is not `rejected`.
3. `entitlements.for_startup(startup, *, frequency=None, on=None) -> list[Entitlement(contract, instrument, frequency, ratio_pct|None, share_pct)]` is the only place that reads distribution terms. It follows DIST-A3: no signed distribution term means no entitlement; SAFE and convertible notes never have one.
4. Add `distribution_frequency` and `distribution_ratio_pct` to the **equity** list in `DEFAULT_TEMPLATE_TERMS`, as optional terms. Do not add them to `deals/required.py`.
5. `POST /startups/{id}/pnl` (owner, `Idempotency-Key`) → 201 with the report. `GET /startups/{id}/pnl` (cursor list, newest period first), `GET /pnl/{id}`.
6. `POST /admin/pnl/{id}/decision {decision: accept|reject, reason}` with the `payouts` permission; the reason is required (10 to 2,000 characters) for reject.
7. On submission: status `accepted` when `PNL_ADMIN_REVIEW` is false, otherwise `submitted`. Emit `pnl.submitted {report_id, startup_id}` always and `pnl.accepted {report_id, startup_id}` once, in the same transaction that sets `accepted`.
8. Reminders: `reminders.process(now)` and hourly beat `distributions.process_pnl_reminders`. For each startup and frequency with an entitlement, the due date is period end + `PNL_GRACE_DAYS` (15). Send `pnl.due_reminder` once inside each of the windows 7 days and 1 day before the due date, only while no non-rejected report exists for that period. Dedupe key: `pnl.due:{startup}:{frequency}:{period_start}:{7|1}`.
9. `periods.py`: pure functions `period_for(date, frequency)`, `frequency_of(start, end) -> str|None`, `previous(period)`. Calendar months, quarters and years only.

### Business and validation rules
- At least one entitlement with the report's frequency must exist on an ACTIVE contract, else 409 `no_distribution_contract`.
- `period_start`/`period_end` must be a whole calendar month, quarter or year, else 400 `validation_error` on `period_end`. A period that has not ended: 400 on `period_end`.
- A repeated period: 409 `pnl_period_exists`. A rejected report may be replaced.
- Currency must equal the entitled contracts' currency: 400 on `currency`. Revenue and expenses are integers ≥ 0. Notes ≤ 2,000 characters.
- The attachment must be clean, of kind `pnl_attachment` and owned by the founder.
- Investors may read reports only while they hold a **non-terminal** contract on that startup. Everyone else gets 404. Investors see `accepted` reports only.
- The `pnl.submitted` **notification** goes to each entitled investor when the report becomes `accepted`, not before.

### Non-functional
- Never put revenue, expenses or notes in logs, audit data, outbox payloads or notification bodies.
- The list runs in a constant number of queries.

### Out of scope
- Consistency flags (F04), computing money (F03), tax.

## 4. Design
- **Frequency on the report.** One startup can owe monthly reports to one investor and quarterly reports to another. Storing the frequency keeps the two series independent, for periods and for carried losses.
- **One entitlement reader.** Terms are interpreted once; F03, F04 and ASST call it.
- Settings: `PNL_ADMIN_REVIEW=false`, `PNL_GRACE_DAYS=15`, in `config/settings.py` and `infra/.env.example`.

## 5. Architecture Diagrams
```mermaid
sequenceDiagram
  participant F as Founder
  participant D as distributions
  participant X as outbox
  participant I as Investors
  F->>D: POST /startups/{id}/pnl
  D->>D: check period, entitlement, attachment
  D->>X: pnl.submitted, pnl.accepted (same transaction)
  X-->>I: notification pnl.submitted
  X-->>D: F03 computes on pnl.accepted
```

## 6. Implementation Steps
1. Create the app, `periods.py`, `entitlements.py` and the model with its migration.
2. Add the equity optional terms and update the pinned NEGO tests that list template terms.
3. Write the service, serializers, views, file access rule and admin decision.
4. Add the reminder sweep, beat entry (and the pinned beat test) and settings.
5. Run the checks; update the architecture file, `progress.md` and Section 9.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Manual check: a founder with an active quarterly revenue-share contract submits a full quarter → 201 `accepted`; a second submission with a new key → 409 `pnl_period_exists`; a 45-day period → 400.
- [ ] Manual check: the investor lists the report; a stranger gets 404; after the contract is terminated the investor gets 404.
- [ ] Shell check with time-machine: exactly one reminder at 7 days and one at 1 day; none after the report exists.
- [ ] With `PNL_ADMIN_REVIEW=true` the report stays `submitted` and `pnl.accepted` appears only after the admin accepts.
- [ ] `/api/v1/schema` lists `pnl_create`, `pnl_list`, `pnl_detail`, `admin_pnl_decision`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/{models,services,periods,entitlements,reminders,access}.py, api/{views,serializers,urls}.py: reports, reminders, attachment access
  - deals/terms.py: optional `distribution_frequency`, `distribution_ratio_pct` on equity terms
- Interface: `GET|POST /startups/{id}/pnl`, `GET /pnl/{id}`, `POST /admin/pnl/{id}/decision`; beat `distributions.process_pnl_reminders`; events `pnl.submitted|accepted|rejected`.
- Tests: tests/test_pnl.py (T01–T10). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
