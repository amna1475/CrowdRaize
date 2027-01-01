# DIST-F05: Distribution approval and founder funding

Module: DIST (P&L Reporting & Investor Distributions)   Order: 5 of 7   Size: M
Depends on: DIST-F04, FUND-F06   Unlocks: DIST-F06

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A13 to A16, A24) and the Implementation Reports of DIST-F04, FUND-F02 (provider and fake), FUND-F05 (webhook pipeline), FUND-F07 and F09 (retries, refunds). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
The founder approves a computed distribution, pays the total by ACH, and the verified payment moves the distribution to `executing` with an exact ledger record (§8 M8.7, module rules 4 and 14).

## 2. Context From Earlier Work
Exists as built:
- `payments.services.provider()`: `create_payment_request(amount_minor, currency, method, metadata, success_url, cancel_url, idempotency_key)`, `get_payment_request`, `refund(payment_request_id, amount_minor, currency, source_financial_account_id=None, transfer_group, reason, idempotency_key)`.
- `payments.webhooks.register_kind(kind, handler)`; a handler takes `(event, record)` and returns `HandlerResult(result, applied, unmatched_reason, contract_id, phase_id, entry)`. Event types `payment_request.succeeded|processing|failed|returned`. FUND shows the pattern in `funding/webhooks.py`, including `payment.event_unapplied` for money that cannot be matched.
- `ledger.account(kind, owner, currency)`, `ledger.post(...)`; account kinds `distribution_clearing`, `provider_clearing`; owner type `distribution`; entry kinds `distribution_in`, `refund`, `reversal`.
- `funding.retries.register_executor(kind, fn)` keeps **one** executor per kind and overwrites; `request_retry`, `confirm`, `cancel_open`; `funding.gate.assert_enabled()`; `assert_financial_eligible(user)`.
- MILE `statements._distributions` sums `distribution_in` postings on `distribution_clearing` by the entry's `contract_id`.

From earlier prompts: DIST-F03 models, DIST-F04 `payout_holds.correct`.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. `POST /distributions/{id}/approve` (startup owner, `Idempotency-Key`): `computed` → `approved`, then create one ACH payment request for the distribution total **plus** `provider().estimate_processing_cost(...)`, stored as `processing_cost_minor` and shown as its own line (DIST-A24) (`metadata.kind="distribution"`, `distribution_id`, `attempt`) and move to `funding`. Response: the distribution with `funding_link_url`.
2. The provider call runs outside the transaction with key `dist-fund:{distribution_id}:{attempt}`. If it fails, the row stays `approved`; `POST /distributions/{id}/funding-link` creates or refreshes the link (`approved|funding` only).
3. Webhook kind `distribution`:
   - `succeeded` with matching id, current request, amount and currency → post the ledger, set `executing`, `funded_at`, `funding_charge_id`, emit `distribution.funded`.
   - `processing` → note `payment_started_at`. `failed` → stay `funding`, new attempt allowed, notify the founder (`payment.failed`).
   - anything that does not match → `payment.event_unapplied`, as FUND does.
   - `returned` → see the rules below.
4. Ledger: one entry **per allocation** (DIST-A14): kind `distribution_in`, ref `("distribution_allocation", id)`, key `dist-in:{allocation_id}:{attempt}`, `contract_id` set, lines `provider_clearing(platform) −x`, `distribution_clearing(distribution) +x`. One more entry for the processing cost, key `dist-cost:{distribution_id}:{attempt}`: `provider_clearing −cost`, `processing_costs(platform) +cost`. All entries in one transaction.
5. After-funding corrections: extend `payout_holds.correct` so a lower amount refunds the difference to the founder. New model `DistributionRefund` (distribution, hold, amount, status, provider_ref, attempts, last_error). `provider().refund` answers `succeeded` or `failed` at once. On success post kind `refund`: `distribution_clearing −d`, `provider_clearing +d`, with the contract id. One automatic retry after `MONEY_RETRY_DELAY_SECONDS`, then `request_retry`.
6. Extend FUND retries: `register_executor(kind, fn, *, ref_types=None)`. With `ref_types`, the executor is used only for requests with one of those ref types; without it, behaviour is exactly as today. Add `register_error_reader(ref_type, fn)` for `_latest_error`. Register DIST's refund executor for `("refund", "distribution_refund")`.
   Refund webhooks have the same problem: FUND owns the type `refund.` and answers `ignored` for refunds that aren't its own. Add `refunds.register_refund_owner(fn(event, record) -> HandlerResult | None)`: FUND's handler asks the owners when it doesn't know the reference. DIST's owner completes a `pending` row once, starts the retry path on `failed`, and only alerts admins when a refund that already succeeded is reported as failed.
7. Extend `statements._distributions` to add `refund` **and** `reversal` postings on `distribution_clearing`. Without them a corrected amount would be overstated, and a returned and repaid distribution would count twice.
8. `funding_reminders.process(now)` (daily beat `distributions.funding_reminders`): 14 days after approval unpaid → remind the founder once; after 30 days → alert admins (`payouts`) once. Add catalogue type `distribution.funding_reminder` (in-app and email).

### Business and validation rules
- Only `computed` can be approved: otherwise 409 `invalid_status_transition`. `funding.gate.assert_enabled()` and `assert_financial_eligible(founder)` apply.
- Approval freezes amounts: a pre-funding correction after approval supersedes the open request (a late payment on it is unmatched money), returns the distribution to `computed` and asks the founder to approve again. While a payment is processing, a correction waits: 409 `payment_processing`.
- A total of 0 after corrections → `cancelled`, no payment.
- "Amount matches" means total + processing cost. The processing cost is never part of an allocation and is not refunded by a correction.
- The founder pays the full total including held allocations; held money waits on `distribution_clearing`.
- ACH return after success: if no transfer was sent, reverse every `distribution_in` entry and the cost entry, and go back to `funding` with a new attempt. If any transfer was already sent, change nothing in the ledger, put an `admin` hold on every unsent allocation and alert admins; recovery is manual (DIST-Q4).
- The spec's "or from a connected balance" is not built (DIST-Q5).

### Non-functional
- A replayed webhook changes nothing. User-facing text never says "escrow" or "custody".

### Out of scope
- Paying investors (F06). Card payments.

## 4. Design
- **One entry per allocation**, because a journal entry carries one `contract_id` and the contract statement is grouped by it.
- **Dispatch by `ref_type`** instead of another kind: ADMN lists one set of kinds and FUND's code keeps working unchanged. MKT and F06 reuse it.

## 5. Architecture Diagrams
```mermaid
sequenceDiagram
  participant F as Founder
  participant D as distributions
  participant P as payment provider
  participant L as ledger
  F->>D: approve
  D->>P: create ACH request (total)
  D-->>F: funding link
  P-->>D: payment_request.succeeded
  D->>L: one distribution_in per allocation
  D->>D: status executing, event distribution.funded
```
```mermaid
stateDiagram-v2
  [*] --> computed
  computed --> approved: founder approves
  approved --> funding: payment request created
  funding --> executing: payment verified
  funding --> computed: corrected before payment
  executing --> completed: F06
  executing --> partially_failed: F06
  partially_failed --> completed: retry succeeds
  computed --> cancelled: total 0
```

## 6. Implementation Steps
1. Extend `funding/retries.py` first and run the FUND and MILE suites unchanged.
2. Add fields, `DistributionRefund` and the migration.
3. Write approval, link refresh, the webhook handler and ledger posting.
4. Extend corrections and the MILE statement; add reminders, the catalogue type and beat (pinned tests).
5. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Manual check: approve → link; `simulate_success` → `executing`; `manage.py ledger_check` exits 0 and there is one `distribution_in` entry per allocation plus one cost entry.
- [ ] Replaying the webhook adds no entry; a payment of the wrong amount creates one `UnmatchedPayment` and leaves the status at `funding`.
- [ ] Shell: an after-funding correction from 50,000 to 40,000 refunds 10,000 once, and the contract statement shows 40,000.
- [ ] Shell: a FUND `refund` retry still reaches FUND's executor and a `distribution_refund` reaches DIST's.
- [ ] `/api/v1/schema` lists `distribution_approve` and `distribution_funding_link`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/funding.py, api/distributions.py: approval, founder ACH payment, webhooks, refunds, reminders
  - funding/{retries,refunds}.py: executors per ref type, refund owners; ledger `entries_for_keys`; milestones/statements.py counts refunds
- Interface: `GET /distributions[/{id}]`, `POST .../approve`, `POST .../funding-link`; event `distribution.funded`.
- Tests: tests/test_funding.py (T41–T50). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
