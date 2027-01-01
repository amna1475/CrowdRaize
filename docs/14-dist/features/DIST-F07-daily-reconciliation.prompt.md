# DIST-F07: Daily reconciliation

Module: DIST (P&L Reporting & Investor Distributions)   Order: 7 of 7   Size: S
Depends on: DIST-F06   Unlocks: DIST-F08

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A22, A23) and the Implementation Reports of DIST-F06, FUND-F07 (treasury moves) and MILE-F05 (release steps). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Every night, check that what the ledger says CrowdRaise holds matches what the payment provider reports, and tell an Admin when it does not (§8 M8.9, module rule 9).

## 2. Context From Earlier Work
- Provider `financial_account_balance(fa_id)`; `platform_balance(currency)` from DIST-F06.
- `ledger.balance`, `ledger.balances`, `ledger.sum_postings_grouped`; `manage.py ledger_check` (internal balance only).
- `held.for_contract`, `held.unmoved_minor`; MILE `Release` steps: posting first, then `transfer_ref`, then `fee_move_ref`.
- `alerts.notify_admins`, the notification catalogue (no `reconciliation` prefix yet: `category_of` raises `KeyError`).
- If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Model `ReconciliationRun` (`module.md` §6) plus `checked`, `skipped`, `finished_at`, `trigger` (`beat|command`).
2. `reconcile.run(date, trigger)` compares, per currency:
   - **Each held payment**: expected financial-account balance = ledger `held_payments(contract)` − paid but not yet moved in + released net not yet transferred + founder fee not yet moved out. Compare with the provider.
   - **The platform balance**: expected = the money the ledger places at the provider (`provider_clearing`, negated) − Σ expected financial-account balances − money sitting in connected accounts for releases (transferred, payout not yet confirmed), adjusted for processing costs. Write the formula in one documented function with a comment for each term, and check every sign against the entries FUND, MILE and DIST really post.
3. A difference that is explained by a step in progress is not a mismatch. A row whose movement is newer than 15 minutes is counted in `skipped` and checked the next day.
4. A provider error on one account records `{account, error}` in the run and continues; the run is then `mismatches`.
5. Beat `distributions.reconcile` daily at 02:00 UTC; command `manage.py reconcile [--date]` with exit code 1 on mismatches.
6. On mismatches: event `reconciliation.mismatch {run_id, count}` and one alert per run to admins with `monitoring`. Add the type and the prefix to the catalogue (mandatory, in-app and email).
7. `GET /admin/reconciliation?date=&cursor=` with the `monitoring` permission, newest first.
8. Test helper `payments.testing.fake_payments.inject_balance_error(target, delta_minor)`.

### Business and validation rules
- The job never changes the ledger or moves money. Fixing a mismatch is a human decision.
- A rerun on the same date replaces nothing and stores a new row.

### Non-functional
- 5,000 held payments in under 10 minutes; provider calls outside transactions.
- The alert contains counts, not amounts.

### Out of scope
- Automatic adjustments; comparing single transactions with provider reports.

## 4. Design
- **Expected values include in-flight steps**, because FUND and MILE post the ledger first and call the provider after commit. A naive comparison would alarm every night.

## 5. Architecture Diagrams
```mermaid
flowchart LR
  B[beat 02:00 UTC] --> R[reconcile.run]
  R --> L[ledger balances + in-flight steps]
  R --> P[provider balances]
  L --> C{equal?}
  P --> C
  C -->|yes| O[(run ok)]
  C -->|no| M[(run mismatches)] --> A[admin alert]
```

## 6. Implementation Steps
1. Write the expected-balance functions with their documentation, then the run, command and beat (pinned test).
2. Add the catalogue type and prefix (pinned test) and the admin endpoint.
3. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] After a full journey (fund, release, payout, distribution) `manage.py reconcile` prints ok and exits 0.
- [ ] It also exits 0 when a treasury move is still pending and when a release has been posted but not transferred.
- [ ] After `inject_balance_error` of 1 cent it exits 1, stores the account with both values and alerts each monitoring admin once.
- [ ] `/api/v1/schema` lists `admin_reconciliation_list`; an admin without `monitoring` gets 403 `forbidden_role`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/{reconcile.py, api/reconciliation.py, management/commands/reconcile.py}, model `ReconciliationRun` (migration 0005)
  - payments/testing.py: `inject_balance_error`; catalogue prefix `reconciliation`
- Interface: `reconcile.run(date, trigger)`, `manage.py reconcile [--date]`, `GET /admin/reconciliation`; beat `distributions.reconcile`; event `reconciliation.mismatch`. The formula is documented in `reconcile.expected_held|expected_platform`.
- Tests: tests/test_reconcile.py (T65–T71), tests/test_security.py (T72–T78). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
- Limitations: Fees come from the price table, not the webhook. The platform check is skipped after any movement in the last 15 minutes. The 5,000-account time limit was not measured.
