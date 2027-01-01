# DIST-F04: P&L consistency checks, challenges and payout holds

Module: DIST (P&L Reporting & Investor Distributions)   Order: 4 of 7   Size: M
Depends on: DIST-F03, CNTR-F05   Unlocks: DIST-F05, ADMN-F08, ADMN-F11

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A9 to A12) and the Implementation Reports of DIST-F03, CNTR-F05 (dispute registry) and MILE-F10 (how a module registers a subject). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Stop money going out on figures that look wrong. Suspicious reports hold the whole distribution, an investor's challenge holds only their own share, and an Admin can later release or correct each hold (FR14.1.13, UC-A9, module rules 10 and 11).

## 2. Context From Earlier Work
Exists as built:
- `disputes.register_subject(type, resolve=, freeze=)`, `SubjectContext(contract, purchase_id, other_party_id, frozen_amount_minor, currency, window_open, window_ends_at, freezes_contract)`. `payout` is already a legal `subject_type`.
- `payouts.register_blocker(fn(user, release) -> str | None)` in MILE, called with `release=None` for payouts without a release.
- Platform setting `dispute_window_days` (14). Notification types `payout.held`, `payout.released`, `payout.corrected`. `alerts.notify_admins(..., area="payouts")`.

From earlier prompts: DIST-F01 `PnLReport`, DIST-F03 `compute`, `Distribution`, `DistributionAllocation`, DIST-F02 `split_exact`.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Model `PayoutHold` (`module.md` §6) plus `reason_code`, `created_by`, `decision_reason`, `original_amount_minor`, `dispute_id`. Partial unique: one `active` hold per `(scope, target_id, source)`.
2. `checks.run(report) -> list[Flag(code, detail)]`, run inside submission and stored in a new `PnLReport.flags` JSON field:
   - `net_mismatch`: `reported_net_minor` given and different from revenue − expenses.
   - `large_change`: revenue or net changed by more than 50% from the previous period of the same series and `notes` is empty. No previous period → no flag. Previous value 0 and current not 0 → flag.
   - `attachment_missing`: revenue above `PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR` (default 10,000,000) and no attachment.
3. After `compute`, a flagged report puts a `pnl_flag` hold on every allocation. An allocation of a DISPUTED contract gets a `dispute` hold.
4. `payout_holds.py`:
   - `create(*, scope, target_id, source, reason, reason_code="", actor=None, dispute_id=None) -> PayoutHold` (idempotent)
   - `release(hold, *, actor, reason) -> PayoutHold`
   - `correct(hold, *, amount_minor, actor, reason) -> PayoutHold`
   - `active_for(scope, target_id) -> list[PayoutHold]`, `list_holds(status, source, scope)` for ADMN-F11.
5. `POST /distributions/{id}/allocations/{aid}/challenge {reason}` (the allocation's investor, `Idempotency-Key`, reason 20 to 2,000).
6. Register dispute subject `payout` for allocations: only the allocation's investor can raise one (others get `None`, which becomes 404); one open dispute per allocation (409 `dispute_already_open`, because `raise_` checks duplicates only for subjects that freeze the contract); a sent or cancelled allocation can't be disputed; other party = the founder; same window, `freezes_contract=False`, frozen amount = the allocation; `freeze` creates a `dispute` hold.
7. Register a MILE payout blocker that returns `payout_hold` when an active hold exists for scope `release_payout` (the release) or `user` (the recipient).
8. Events `payout.held`, `payout.released`, `payout.corrected` with `{hold_id, scope, target_id, distribution_id|null}`.

### Business and validation rules
- An allocation is `held` while it has at least one active hold; releasing the last one returns it to `pending`.
- Challenge: only the allocation's own investor (others 404); within `dispute_window_days` of computation, else 409 `challenge_window_closed`; allocation must be `pending` or `held`, else 409 `allocation_not_challengeable`; a second challenge while one is active → 409 `already_challenged`.
- `release` and `correct` need a reason of 10 to 2,000 characters and only work on an `active` hold (409 `hold_not_active`).
- `correct` is only for scope `distribution_allocation` and sets the new amount, 0 or more. Before the founder has paid, recompute `distributable_minor` as the sum of allocations. After payment, the new amount may not exceed the original (409 `correction_exceeds_funded`); returning the difference to the founder is added by F05.
- A correction to 0 closes the allocation as `cancelled` (add this status); it does not block completion.
- `correct` closes **all** active holds on that allocation, because the Admin has decided its final amount.
- `payout.held` goes to the founder and the affected investor. The investor sees "Under review", never the flag codes or the founder's figures.

### Non-functional
- Holds are created in the same transaction as their cause. Audit every create, release and correct with before and after amounts.

### Out of scope
- The Admin queue and endpoints (ADMN-F11), seller holds (MKT), refunds to the founder (F05).

## 4. Design
- **One hold table for all payout kinds.** ADMN reviews one list; each module only asks `active_for`.
- **A challenge is not a dispute.** It is a quick question to the Admin. A formal dispute stays available through CNTR's single raise path.

## 5. Architecture Diagrams
```mermaid
flowchart LR
  P[P&L submission checks] -->|flag| H[(PayoutHold active)]
  I[Investor challenge] --> H
  D[payout dispute] --> H
  H --> A[allocation held]
  ADM[ADMN-F11] -->|release| B[allocation pending]
  ADM -->|correct amount + reason| B
  H -. blocker .-> M[MILE payouts]
```

## 6. Implementation Steps
1. Add the model, `flags`, the `cancelled` status and the migration.
2. Write `checks.py` and hook it into submission and `compute`.
3. Write `payout_holds.py`, the challenge endpoint, the dispute subject and the MILE blocker (register both in `ready()`).
4. Update the pinned dispute-subject tests if they list subjects.
5. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Shell: a report with +80% revenue and no notes → its allocations are all `held`; the same report with notes → none.
- [ ] Manual check: investor A challenges → only A's allocation is `held`; on day 15 → 409 `challenge_window_closed`.
- [ ] Shell: `correct` from 50,000 to 40,000 updates the allocation and the distribution total and writes an audit row with the reason.
- [ ] Shell: an active `user` hold makes `payouts.blockers(user, None)` include `payout_hold`.
- [ ] `/api/v1/schema` lists `distribution_allocation_challenge`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/{checks,challenges,payout_holds,blockers}.py: flags, holds, challenge, `payout` dispute subject
  - contracts/tests/test_contracts_f05.py: drop DIST's `payout` registration before the test registers its own
- Interface: `POST /distributions/{id}/allocations/{aid}/challenge`; `payout_holds.create|release|correct|active_for|list_holds`.
- Tests: tests/test_holds.py (T29–T40). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
