# DIST-F06: Batch transfers and completion

Module: DIST (P&L Reporting & Investor Distributions)   Order: 6 of 7   Size: M
Depends on: DIST-F05, MILE-F04   Unlocks: DIST-F07, DASH-F01

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A16 to A21) and the Implementation Reports of DIST-F05, MILE-F04, MILE-F05 (retry rules and `_call`) and MILE-F11. Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Pay every investor in a funded distribution exactly once, survive provider failures, and tell contracts and dashboards when it is complete (FR8.1.4, REL-2, module rules 5 to 7).

## 2. Context From Earlier Work
Exists as built:
- The provider has `transfer_to_connected_account`, which needs a **financial account** as its source. Distribution money sits on the platform balance, so no existing method can send it.
- `CONNECTED_ACCOUNT_KINDS = ("startup", "investor", "seller")`; accounts use manual payouts, so money reaches a bank only through `create_payout`.
- MILE `PayoutAccount` (one per user), `payouts.start_onboarding(user)` (founders only, kind `startup`), `PayoutOnboardingView` and `PayoutAccountView` (`HasRole(FOUNDER)`), `Payout` (`release` nullable, no source), `payouts.send`, `blockers`, `handle_payout_event` (always posts against `founder_payable`).
- `contracts.transition(id, "distribution_completed", actor=Actor.system(), payload={"distribution_id": ...})`, legal only from ACTIVE.
- `dashboards/sections.py` already maps `distribution.completed`; notification `distribution.completed` is mandatory.
- `MONEY_RETRY_DELAY_SECONDS` (300).

From earlier prompts: DIST-F04 `payout_holds.active_for`, DIST-F05 retry dispatch by `ref_type` and the event `distribution.funded`.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. **Provider extension** (DIST-A17), on the interface and the fake (check that `GuardedProvider` passes the new methods through):
   - `transfer_from_platform(*, connected_account_id, amount_minor, currency, transfer_group, source_charge_id=None, idempotency_key) -> TransferResult` (Stripe: Transfer with `source_transaction`).
   - `platform_balance(currency) -> int`.
   - The fake keeps a platform balance per currency: up on a succeeded payment request (less the processing cost), down on `move_to_financial_account`, `transfer_from_platform` and refunds without a financial account, up on `move_from_financial_account`, down on an ACH return. It may go negative after a return, as Stripe's does. Not enough balance for a transfer → `status="failed"`, `insufficient_funds`.
2. **Onboarding for investors**: `start_onboarding` accepts role investor with kind `investor`; both views allow founder and investor. Copy says "your payout account". An investor's bank change starts the same 72-hour hold (MILE-F11), but only notifies that investor.
3. **Payout source** (DIST-A18): add `Payout.source` (`release|distribution|seller_earning`, default `release`) and `source_id`, unique together when set; `payouts.ensure_for_source(source, source_id, recipient, amount_minor, currency, key)`. For any source other than `release`, `handle_payout_event` posts **no** ledger entry, because the money left the platform ledger at the transfer. Fix copy that says "founder" for those sources.
4. `batch.run(distribution_id)`: Celery task started by `distribution.funded`, one at a time per distribution. For each `pending` allocation without an active hold:
   - no active payout account → keep `pending`, `waiting_reason="no_active_payout_account"`, notify the investor (at most weekly; new catalogue type `payout_account.needed`).
   - `payouts.blockers(investor, None)` not empty → keep `pending` with that reason.
   - otherwise `transfer_from_platform` with key `dist:{distribution_id}:{allocation_id}` (`#r{n}` after a definite failure, as MILE does).
5. On success, in one transaction: allocation `sent`, `transfer_ref`, ledger kind `transfer_out`, key `dist-out:{allocation_id}`, contract id set: `distribution_clearing(distribution) −x`, `provider_clearing(platform) +x`; create the bank `Payout` with source `distribution` and enqueue it.
6. On failure: one automatic retry after `MONEY_RETRY_DELAY_SECONDS`. A second failure → allocation `failed`, distribution `partially_failed`, `request_retry("transfer", "distribution_allocation", id, ...)`. Register DIST's executor for that ref type.
7. `completion.evaluate(distribution)` after every change: complete when no allocation is `pending` or `failed`. In one transaction set `completed` and `completed_at`, transition each contract, emit `distribution.completed`, notify the founder and every paid investor.
8. Daily beat `distributions.run_pending` (06:00 UTC) and a run on `payout_account.activated` and `payout.released`: retry waiting allocations, including holds released after completion.

### Business and validation rules
- One investor's problem never delays the others.
- Held allocations are skipped and do not block completion. When one is released later it is paid, its contract is transitioned then, and the distribution's status stays `completed`.
- Transition a contract only when its own allocation is `sent`. If the contract is not ACTIVE, skip the transition and write audit `distribution.transition_skipped` with the status; the investor is still paid what they earned.
- An allocation is transferred at most once whatever happens: retries after a transport error reuse the key.
- A failed bank payout does not undo `sent`; it follows MILE's payout retry.

### Non-functional
- 1,000 allocations finish without holding a transaction open during provider calls. Statement and dashboard numbers come from the ledger and allocations only.

### Out of scope
- Reconciliation (F07), reversals of sent transfers.

## 4. Design
- **Two steps for an investor, as for a founder:** transfer to the connected account, then a bank payout. The ledger closes at the first step (module rule 5); the second is tracked by `Payout`.
- **Extend MILE's `Payout`, don't copy it.** MKT-F09 uses the same `source` and `transfer_from_platform`.

## 5. Architecture Diagrams
```mermaid
flowchart TD
  F[distribution.funded] --> B[batch.run]
  B --> C{hold, account, blocker?}
  C -->|held| H[skip]
  C -->|waiting| W[pending + reason, daily run]
  C -->|clear| T[transfer_from_platform]
  T -->|ok| S[sent + ledger transfer_out + bank payout]
  T -->|fails once| R[retry after 5 min]
  R -->|fails again| X[failed, MoneyRetryRequest, partially_failed]
  X -->|admin confirms| T
  S --> E{all sent, held or cancelled?}
  H --> E
  E -->|yes| D[completed, contract transitions, dashboards]
```

## 6. Implementation Steps
1. Extend the provider and fake; run the payments, FUND and MILE suites.
2. Extend MILE onboarding, `Payout.source` and the webhook path; run the MILE suite.
3. Write the batch, retry executor, completion and the daily run (beat, catalogue, pinned tests).
4. Run the checks and update the documents, including MILE's architecture file for its changed parts.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Manual check: fund a two-investor distribution → both `sent`, `completed`, both contracts have a `distribution_completed` transition, both dashboards show it.
- [ ] Running the batch three more times and replaying `distribution.funded` makes no new transfer and no new entry.
- [ ] Shell with `fail_next("transfer_from_platform", times=2)`: → `partially_failed`, one `MoneyRetryRequest`; confirming it → `completed`.
- [ ] An investor without an account is `pending` with a reason; after onboarding, the next run pays them.
- [ ] A challenged allocation stays `held` while the rest completes; releasing it pays it on the next run.
- [ ] `manage.py ledger_check` exits 0 and `distribution_clearing` for the distribution is 0, or equal to the held amount.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/{batch,completion}.py: claimed transfers, retry, completion
  - payments/{interface,fake,testing}.py: `transfer_from_platform`, `platform_balance`, `fail_after`
  - milestones: investor onboarding, `Payout.source|source_id` (migration 0008), no ledger entry for non-release payouts, investor bank-change notice
- Interface: `batch.run|send|run_pending`; retry ref type `distribution_allocation`; beat `distributions.run_pending`; event `distribution.completed`; notice `payout_account.needed`. Deviation: a per-allocation claim instead of one lock per distribution.
- Tests: tests/test_batch.py (T51–T64). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
- Limitations: Dashboards are checked through `distribution_recipients` and the event, not by rendering a dashboard or observing `dashboard.invalidate`.
