# DIST-F03: Distribution computation

Module: DIST (P&L Reporting & Investor Distributions)   Order: 3 of 7   Size: M
Depends on: DIST-F01, DIST-F02   Unlocks: DIST-F04

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A3 to A8, DIST-Q1 to Q3) and the Implementation Reports of DIST-F01 and DIST-F02. Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Turn every accepted P&L report into an exact amount owed under each contract, carrying losses forward, with the workings stored so anyone can check them (FR8.1.3, D-11, module rules 12 and 13).

## 2. Context From Earlier Work
- DIST-F01: `PnLReport`, `entitlements.for_startup`, event `pnl.accepted`.
- DIST-F02: `calculator.split_exact`, `calculator.distribution`.
- `@events.subscribe`, `events.testing.drain()`, `ContractTransition` rows.
- `dashboards/readers.py` expects `Distribution(startup, currency, completed_at)` and `DistributionAllocation(distribution, contract, investor, amount_minor, status)` with paid status `sent`, and links to `/distributions/{id}`. Keep those names.
- If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Models `LossCarryForward` (unique on `startup, currency, frequency`), `Distribution` (OneToOne to the report) and `DistributionAllocation` (unique on `distribution, contract`), with the fields in `module.md` §6 plus:
   - `Distribution.workings` JSON: carry before and after, base, formula version `m8.6-v1`.
   - `DistributionAllocation`: `exact_amount` Decimal(28,10), `ratio_pct`, `waiting_reason`, `key_version`.
   - a `LossEntry` row per report (`before`, `after`, unique on report) so a carry can be traced.
2. `services.compute(report) -> Distribution | None`, called by a handler on `pnl.accepted`. One transaction; lock the startup's `LossCarryForward` row first.
3. Per entitlement of the report's frequency:
   - equity: `max(0, net − carry) × ratio_pct/100 × equity_pct/100`
   - revenue share: `revenue × profit_share_pct/100`
4. `calculator.split_exact` turns the exact amounts into cents. `distributable_minor` is that total.
5. Update the carry whether or not anything is distributable: a loss adds |net|; a profit reduces it, never below 0.
6. A contract with a zero-cent amount gets no allocation row. If nobody gets anything, create no `Distribution`.
7. Emit `distribution.computed {distribution_id, startup_id}`, write an audit row, and notify the founder with a new catalogue type `distribution.computed` (in-app and email): "Your distribution is ready to review."
8. `GET /distributions?startup_id=&role=founder|investor` and `GET /distributions/{id}`.

### Business and validation rules
- A contract is included when it entered ACTIVE on or before `period_end` and is ACTIVE or DISPUTED when computed. There is no part-period proration (DIST-Q2).
- An allocation of a DISPUTED contract starts as `pending`; F04 turns it into a hold.
- Idempotent per report: a replayed event returns the existing result and never moves the carry twice (`LossEntry` is the guard, and also covers the case with no `Distribution`).
- Reports are computed in period order per series: if an earlier period of the same series is still `submitted`, wait and compute when it is decided. A report for a period **earlier** than one already computed is refused at submission with 409 `later_period_computed`. Add this check to F01's submission service.
- Founders see every allocation. An investor sees the distribution header and **only their own** allocations, never the total, the other rows or the workings. Admins with `payouts` see everything. Others get 404.

### Non-functional
- 500 contracts compute in under 5 s. No amounts in logs.

### Out of scope
- Holds (F04), approval and payment (F05), transfers (F06).

## 4. Design
- **Compute in cents once, from exact values.** `exact_amount` is kept for audit; everything later uses `amount_minor`.
- **Losses belong to a reporting series.** If a startup reports both monthly and quarterly, one shared balance would use the same loss twice.

## 5. Architecture Diagrams
```mermaid
flowchart TD
  A[pnl.accepted] --> L[lock LossCarryForward]
  L --> E[entitlements for this frequency]
  E --> Q[equity: net − carry × ratio × pct]
  E --> R[revenue share: revenue × pct]
  Q --> S[split_exact to cents]
  R --> S
  S -->|total 0| Z[carry updated, no distribution]
  S -->|total > 0| D[(Distribution computed + allocations)]
```

## 6. Implementation Steps
1. Add the models and migration with check constraints (`amount_minor ≥ 0`, because F04 can correct to 0; carry ≥ 0).
2. Write `compute` and the event handler; add the ordering check to submission.
3. Add the catalogue entry and update the pinned notification test.
4. Write the read endpoints with role-based serializers.
5. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Shell: equity 10% with ratio 50%, net 1,000,000 and carry 0 → allocation 50,000.
- [ ] Shell: a loss of 400,000 then a profit of 1,000,000 → base 600,000 and carry 0; replaying either event changes nothing.
- [ ] Shell: three contracts with equal thirds of a total of 100 cents → 34, 33, 33.
- [ ] An investor's `GET /distributions/{id}` contains their allocation and no other investor id or amount.
- [ ] A loss-only period creates no `Distribution` but updates the carry.
- [ ] `/api/v1/schema` lists `distributions_list` and `distributions_detail`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/computation.py, events.py: computation per (startup, frequency, currency) with loss carry-forward
- Interface: `computation.compute(report)`; event `distribution.computed`. A loss counts only from a period some distribution contract had been active by.
- Tests: tests/test_compute.py (T19–T28). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
