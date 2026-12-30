# FUND module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. FUND-F10 (web funding panel) is built by the frontend engineer (A-31) and shown for context only.

## Test pattern for this module

FUND feature files do **not** ask for new automated tests. Each feature ends with a short "Done when" checklist (Section 7): the code is built as specified, migrations apply, `make lint` passes, the existing suite (`make test`) stays green, and a few manual API/shell checks work. After the last backend feature (FUND-F09) the Implementer receives `tests/README.md`, which writes and runs the tests for all FUND features together. Then `fund.module.prompt.md` runs the pipeline checks.

## Rules from spec v1.5 that shape this module

| Rule | What it means here |
|---|---|
| Held payment, not escrow (`[PAY]`, §16) | One Stripe Treasury financial account per contract (fake mirrors it) plus one `transfer_group`. CrowdRaise has no bank or custody account. The words "escrow" and "custody" never appear in strings, OpenAPI text or logs. |
| Investments by ACH only (D-37) | Cards and PayPal are refused for investments (`422 method_not_allowed`); they exist only for marketplace purchases. The investor bears processing costs. |
| Only a succeeded charge counts (M8 item 2) | `payment_request.processing` never marks a phase paid. An ACH return after success reverses everything. |
| Platform fee (D-35, D-39) | 1% added to each investor payment, 1% deducted from each release, half up per payment, fixed when the contract is sent for signature, investor fee refunded with refunds. Broker-dealer question deferred to counsel (spec §1.4); rates are Super Admin settings. |
| US only, accredited only (LI-5, LI-9) | Funding needs a US-eligible investor and a current accreditation (`403 accreditation_required`, `403 country_*`). |
| One automatic retry (D-17, REL-7) | Failed refunds and treasury moves retry once after 5 minutes, then wait for Admin confirmation (`MoneyRetryRequest`). |
| Test mode / not legal escrow (§16) | The FYP demo uses the fake provider or Stripe test mode. The Stripe adapter is an empty slot (AD-4). |

## Module assumptions (FUND-A1 …)

Local to FUND (not in `00-overview.md`); they refine `module.md` where they differ.

| ID | Assumption | Why |
|---|---|---|
| FUND-A1 | Three Django apps: `crowdraise.ledger` (F01, shared by MILE, DIST, MKT), `crowdraise.payments` (F02 provider, F05 generic webhook pipeline: `PaymentEvent`, registry), `crowdraise.funding` (F03, F04, F06–F09). The layout list in `02-implementer-instructions.md` §4 did not name `payments`; add it. | Keeps provider and webhook plumbing reusable without depending on funding phases. |
| FUND-A2 | The funding gate (`funding/gate.py`): funding works when `HELD_PAYMENTS_ENABLED=true` **or** the payments provider mode is `fake`; otherwise `409 held_payments_disabled`. PLAT-F20 says the fake provider "works regardless of the switch"; the frontend spec hides Pay when `features.held_payments_enabled` is false. For the demo, set the switch true (with placeholder approval refs) so both agree. One function to change if Raza decides otherwise. | Conflict between PLAT-F20 and FE spec (open question for Raza). |
| FUND-A3 | Processing costs are passed through to the investor (D-37): `processing_cost_minor` = provider estimate (ACH 0.80% capped at $5.00, `FAKE_ACH_FEE_*` env; confirm with Stripe), added to the payment request. `total_charged_minor = phase + fee` (what the contract and fee screens show); `amount_due_minor = total_charged + processing_cost` (what is debited and what the webhook must match). Costs go to ledger account `processing_costs`, are not refunded, and are not CrowdRaise revenue. `FUND_PASS_THROUGH_PROCESSING_COSTS=false` makes CrowdRaise absorb them. | Spec says the investor bears them but gives no mechanism; FE shows them as an extra line. |
| FUND-A4 | Fee terms live in `ContractFeeTerms` (frozen when the contract enters PENDING_SIGNATURES), not inside `terms_snapshot` (immutable). `fees.snapshot(contract)` gives other modules the FE field names; `GET /contracts/{id}/fees` is the FE read path. F04 ships a live-rate `fees.py`; F06 swaps the source. The module.md line "`terms_snapshot.fees`" is satisfied through these. | Do not edit CNTR's immutable snapshot. |
| FUND-A5 | `MoneyRetryRequest` is created by FUND-F07 (first module that needs it) in `crowdraise.funding`; ADMN-F14 lists and confirms it through `retries.confirm`. Executors are registered per kind (`transfer`, `refund`; MILE and DIST register `payout`, `transfer`). | ADMN is built later than FUND. |
| FUND-A6 | New PLAT catalogue entries added by FUND (their pinned tests are updated): `payment.returned` and `payment.unmatched` (F07), `refund.completed` (F09). Admin recipients are chosen by `funding/alerts.notify_admins` (admins holding `monitoring`, plus Super Admins). | PLAT-F16 lacks them. |
| FUND-A7 | Ledger sign convention: `Posting.amount_minor` positive = debit, negative = credit, Σ per entry = 0. Payment in: `provider_clearing −amount_due`, `held_payments +phase`, `platform_fees +fee`, `processing_costs +cost`. Added account kind `processing_costs`. The investor fee is posted inside the payment entry (F05), not in a second entry; F06 owns rates, calculators and the endpoint. `JournalEntry.contract_id` lets fees and statements be summed per contract. | Atomic payment entry; module.md assigns fee postings to F06. |
| FUND-A8 | Phases: lump-sum due 14 days after AWAITING_FUNDING; phase n>1 opens at due − 7 days. A "phased" contract with one phase uses `lump_sum_paid`. A phase is `overdue` from `due_at` (frontend copy shows a grace countdown); the contract defaults to TERMINATED at `due_at + FUNDING_GRACE_DAYS` (7). Clocks pause while an ACH debit is processing (up to 10 days), while the contract is on hold (plus 48 h after it clears) and while payments are off. `payment_started_at` and `failure_kind` follow OQ-FE-84. | Spec wording ("overdue after due + grace") conflicts with the FE copy; this serves both. |
| FUND-A9 | Provider webhook envelope and signature: `CR-Signature: t=<unix>,v1=<hmac_sha256(PAYMENT_WEBHOOK_SECRET, "t.body")>`, 5-minute window; events `payment_request.processing|succeeded|failed|returned`, `refund.*`, `transfer.*`, `payout.*`; metadata `kind` (`funding`, later `distribution`, `purchase`) routes to the owning module's handler. Endpoint `POST /api/v1/webhooks/payments`. | Spec gives only the header form. |
| FUND-A10 | No fake hosted page (OQ-FE-22): `payment_provider=fake` frontends call `POST /api/v1/dev/fake-payments/{payment_request_id}/simulate {outcome}` (processing, success, failure, ach_return). Success/cancel URLs: `{WEB_ORIGIN}/contracts/{id}/payment-return?phase={seq}&result=…` (OQ-FE-68; the page never trusts the query). | Simplest testable contract. |
| FUND-A11 | Error codes (OQ-FE-81): `held_payments_disabled` 409, `contract_on_hold` 409, `held_payment_missing` 409, `phase_not_open` 409, `invalid_status_transition` 409, `method_not_allowed` 422, `refund_exceeds_held_balance` 422, plus `accreditation_required` / `country_*` / `state_required` from ONBD. Funding instructions are `GET|POST /contracts/{id}/phases/{seq}/funding-instructions`; the plan's `…/payment-link` is not built. List endpoints return the PLAT envelope `{results, next_cursor: null}` (the FE table shows bare arrays; flagged for the frontend engineer). | OQ-FE-81/82, conventions §5.2. |
| FUND-A12 | Refunds: allocated over paid phases newest first; two provider steps (move held funds back from the financial account to the platform balance, then one Stripe refund of the charge for amount + fee share); ledger written only after the provider succeeds; `full` and `remaining` refund payloads behave the same (held balance); late payments after termination are refunded automatically; ACH returns after funding never change contract status (they put the contract on hold for an Admin; in COOLING_OFF the investor may pay the returned phase again while that is the only hold, and the Admin then clears it). | Spec leaves mechanics open. |

## Assumptions about other modules (not final when these prompts were written)

CNTR, LEGAL, NEGO, MENT, ADVS were written in parallel. FUND relies on the names in their `module.md` §8. If built differently, adapt the call sites and record the difference in your report; do not change other modules unless a FUND file says so. If something does not exist at all, stop and report.

| FUND uses | Expected from | Used by |
|---|---|---|
| `BaseModel`, `money.percent_of`, `DomainError`, `audit.record`, `events.emit/subscribe`, `events.testing.drain`, `@idempotent`, `notify`, `providers.register/get/modes`, `platform_settings.get`, Celery beat in `config/celery.py` | PLAT | all |
| `IsActiveUser`, `HasRole`, admin permission lookup (`HasAdminPermission`) | AUTH-F04, AUTH-F10 | F03–F09 |
| `eligibility.require_financial_eligibility`, `assert_financial_eligible`, `require_accreditation`, `accreditation.assert_current` | ONBD-F08, ONBD-F13 | F04 |
| `Contract` (`status`, `status_version`, `on_hold`, `funding_mode`, `currency`, `investor`, `founder`, `terms_snapshot` with `investment_amount`, `funding_phases[{seq, amount, due_date}]`, `milestones[{seq, release_amount}]`), `contracts.for_participant`, `contracts.transition(contract_id, event, actor, payload)`, `contracts.set_hold`, events `contract.created`, `contract.state_changed`, `contract.cleared`; events `lump_sum_paid`, `phase_paid`, `final_phase_paid`, `funding_defaulted` | CNTR-F01/F02/F09 | F03–F09 |
| Notification catalogue entries `phase.funding_instructions`, `phase.due_reminder`, `phase.overdue`, `payment.succeeded`, `payment.failed`, `transfer.failed` | PLAT-F16 | F04–F09 |
| `MILE-F05` posts releases through `ledger.post(..., contract_id=...)`, uses `fees.founder_fee` and `held.releasable_minor`; DIST uses the ledger and `payments.webhooks.register_kind` | later modules | — |

## Deviations from `module.md` (by design)

- `module.md` F04 names `POST …/payment-link`; FUND builds `POST …/funding-instructions` only (FUND-A11).
- F05 posts the investor-fee line in the payment entry; F06 owns rates, freezing, calculators, `GET fees` (FUND-A7).
- `FundingPhase` gains `processing_cost_minor`, `payment_started_at`, `failure_reason`, `failure_kind`, `blocked_reason`, `refunded_minor`, `fee_refunded_minor`, `timer_resume_at`, `request_count`, `checkout_url`, `request_expires_at`.
- `Refund` gains `platform_fee_refunded_minor`, `moved_back_minor`; `HeldPayment.status` has an internal `creating` value.
- `module.md` mentions `payment.unmatched`, `payment.returned`, `refund.completed` as events; they are also catalogue notifications (FUND-A6).

## Component diagram

```mermaid
flowchart TB
  subgraph EARLIER["Built earlier"]
    PLAT[PLAT events, audit, settings, notify, providers]
    AUTH[AUTH permissions]
    ONBD[ONBD eligibility + accreditation]
    CNTR[CNTR state machine + holds]
  end
  subgraph FUND["ledger / payments / funding"]
    F01[F01 ledger ✅ built]
    F02[F02 PaymentProvider + fake ✅ built]
    F03[F03 HeldPayment ✅ built]
    F04[F04 phases + ACH requests ✅ built]
    F05[F05 webhooks + transitions ✅ built]
    F06[F06 platform fee ✅ built]
    F07[F07 moves, returns, unmatched ✅ built]
    F08[F08 reminders + default ✅ built]
    F09[F09 refunds ✅ built]
  end
  WEB[F10 web panel - frontend engineer]
  MILE[MILE releases]
  ADMN[ADMN queues + retries]
  PLAT --> F01
  F01 --> F03
  F02 --> F03
  CNTR -- contract.state_changed --> F03
  F03 --> F04
  ONBD --> F04
  F04 --> F05
  F05 --> F06
  F06 --> F07
  F07 --> F08
  F08 --> F09
  F05 -- transition events --> CNTR
  F08 -- funding_defaulted --> CNTR
  F09 --> F01
  WEB -.REST.-> F04
  WEB -.REST.-> F09
  F01 --> MILE
  F06 --> MILE
  F07 --> ADMN
```

## As built: FUND-F01 (double-entry ledger core)

- App `crowdraise.ledger` (label `ledger`), in `INSTALLED_APPS` after `crowdraise.disputes`. Tables `ledger_ledgeraccount`, `ledger_journalentry`, `ledger_posting`.
- `LedgerAccount(kind, owner_type, owner_id, currency)`: one row per (kind, owner_type, owner_id, currency); platform accounts have `owner_id` NULL (partial unique index). Kinds and owner types are in `ledger/constants.py`.
- Account owner naming used by later features: `held_payments` → `("contract", id)`, `founder_payable` → `("startup", id)`, `investor_payable` → `("user", id)`, `distribution_clearing` → `("distribution", id)`, platform kinds (`provider_clearing`, `platform_fees`, `processing_costs`, …) → `("platform", None)`. `ledger.account()` also takes a `User`, `Startup` or `Contract` instance.
- `JournalEntry(kind, ref_type, ref_id, currency, idempotency_key UNIQUE, contract_id, created_by, memo, reverses)`; `Posting(entry, account, amount_minor BIGINT ≠ 0, currency)`. Positive = debit, negative = credit (FUND-A7).
- Database guards (migration `0002_ledger_triggers`): BEFORE UPDATE OR DELETE triggers on all three tables raise `ledger rows are append-only`; the deferred constraint trigger `ledger_posting_balanced` checks at commit that each entry has ≥ 2 postings summing to 0 in the entry currency (`ledger entry does not balance`). TRUNCATE (test flush) is not affected.
- `post()` validates in Python first (`TypeError` for non-int, `ValueError` for < 2 lines or 0 amounts, `LedgerCurrencyMismatch`, `LedgerImbalance`), then writes entry + `bulk_create` postings + audit `ledger.posted` in one savepoint. A repeated key with the same set of (account, amount) lines returns the stored entry (no new audit); different lines raise `LedgerIdempotencyConflict` (409). A concurrent duplicate is caught as `IntegrityError` and re-read.
- `reverse()` posts negated lines (kind `reversal`, same ref and `contract_id`, `reverses=entry`); a second reversal under another key raises `DomainError("already_reversed", 409)`.
- `statement_lines()` is one SQL query with `SUM() OVER (ORDER BY created_at, id)`; the running balance is computed before the `since`/`until` filter, so a windowed statement still shows true balances.
- `ledger.sum_postings_grouped(contract_ids, *, account_kind, by_day=False, since=None)` (specified by DASH-F01, built with F01): Σ per (contract, effective kind, UTC day?, currency) in one query; a reversal counts under the kind of the entry it reverses, so an ACH return nets the `payment_in`.
- `manage.py ledger_check` prints entries, postings and Σ per currency and exits 1 if any entry does not balance.

## As built: FUND-F02 (payment provider interface and fake)

- App `crowdraise.payments` (label `payments`, no models), in `INSTALLED_APPS` after `crowdraise.ledger`. `apps.ready()` registers `providers.register("payments", interface=PaymentProvider, real=None, fake=FakePaymentProvider, timeout_s=15)`; `payments.provider()` returns the `GuardedProvider`. Real mode raises `provider_not_configured` (503).
- `interface.py`: `PaymentProvider` (ABC, every state change takes `idempotency_key=`), docstrings state what the Stripe adapter must do. `types.py`: frozen result dataclasses; `MoveResult`, `TransferResult`, `PayoutResult`, `RefundResult` and `PaymentRequest` carry an optional `failure_code` (and the request `charge_id`, `return_code`, `success_url`, `cancel_url`).
- `fake.py` + `state.py`: `FakePaymentProvider` over `FakeState` (`FAKE_PAYMENTS_STORE=memory` under pytest, `redis` keys `fakepay:*` in dev). Ids `fa_n`, `pr_n`, `chg_n`, `mv_n`, `tr_n`, `po_n`, `re_n`, `acct_n`, `evt_n`. `fake.calls` lists every call, `fake.replays` the ones answered from the idempotency store. Connected accounts are ready for payouts at creation (no hosted onboarding); `create_account_link` returns `return_url`.
- `signing.py`: `CR-Signature: t=<unix>,v1=<hex HMAC-SHA256(PAYMENT_WEBHOOK_SECRET, "t.body")>`; verify → `invalid_signature` (400), `stale_webhook` (400, > 300 s), `invalid_webhook_payload` (400, signed but not an event).
- `testing.py`: `fake_payments.simulate_processing/success/failure/ach_return/payout_paid`, `signed_webhook`, `fail_next`, `payment_request` (raw doc), `reset`. Each simulation returns `SentWebhook(body, headers, delivered_status)` and delivers to `/api/v1/webhooks/payments` (F05) via the test `Client` (`FAKE_PAYMENTS_DELIVERY=client`, pytest default) or Celery task `payments.deliver_fake_webhook` (`task`, dev; posts to `API_BASE_URL`). Illegal transitions raise `409 invalid_payment_state`.
- Dev endpoint `POST /api/v1/dev/fake-payments/{payment_request_id}/simulate` (`dev_fake_payments_simulate`, `x-internal: dev only`), registered only when payments mode is `fake` and (`DEBUG` or `ENV != "production"`).
- Settings: `ENV`, `PAYMENT_WEBHOOK_SECRET` (required in real mode), `PAYMENT_REQUEST_TTL_HOURS`, `FAKE_PAYMENTS_STORE/DELIVER/DELIVERY`, `FAKE_ACH_FEE_PCT` (0.80 %), `FAKE_ACH_FEE_CAP_MINOR` (500); documented in `infra/.env.example`.

## As built: FUND-F03 (per-contract held payment)

- App `crowdraise.funding` (label `funding`), in `INSTALLED_APPS` after `crowdraise.payments`. Migration `funding/0001_held_payment`, table `funding_heldpayment`.
- `HeldPayment(contract 1:1 PROTECT, provider fake|stripe_treasury, financial_account_id, transfer_group, ledger_account FK null, currency, status creating|open|closed, closed_at)`; partial unique index `held_payment_transfer_group_unique` on non-blank `transfer_group`. `provider` comes from `providers.modes()["payments"]` (`fake` → `fake`, otherwise `stripe_treasury`).
- `funding/events.py`: two `contract.state_changed` handlers. `open_held_payment` (to `AWAITING_FUNDING`) only enqueues `funding.create_held_payment` with `transaction.on_commit`; `close_held_payment` (to `COMPLETED`/`TERMINATED`) calls `services.close_if_empty`, which closes at balance 0 and otherwise logs WARNING `held_payment.close_blocked`.
- `funding/services.py`: `ensure_held_payment(contract_id) -> bool` locks the contract, `get_or_create`s the `creating` row, calls `create_held_payment(idempotency_key="held:{id}")` **outside** the transaction, then saves ids, `ledger.account("held_payments", ("contract", id), currency)`, `status=open`, audit `held_payment.created` and event `held_payment.created` (dedupe `held_payment.created:{id}`). `close_if_empty` locks with `select_for_update(of=("self",))` (Postgres refuses FOR UPDATE on the nullable side of the `ledger_account` join). `backfill()` used by `manage.py backfill_held_payments` (prints `created=N`).
- Task `funding.create_held_payment` (`acks_late`, `autoretry_for=(ProviderError, ProviderUnavailable)`, `retry_backoff=30`, `max_retries=5`): after the last retry logs ERROR `held_payment.create_failed`. `ProviderUnavailable` is retried too because the circuit breaker opens after repeated failures.
- `funding/held.py` (`from crowdraise.funding import held`): `for_contract`, `require` (409 `held_payment_missing` while missing/`creating`), `balance` (ledger, 0 when missing), `transfer_group`.
- `GET /api/v1/contracts/{id}/held-payment` (`contracts_held_payment`, FE `FUND-S01`): `{contract_id, balance_minor, currency, status open|closed, ready}`; `creating` shows as `open` with `ready=false`. Founder/investor, or an admin with `contracts` or `monitoring`; others 404. Never returns `financial_account_id` or `transfer_group`. 3 queries (contract, held row with account, one `SUM`).

## As built: FUND-F04 (funding phases and ACH payment requests)

- `FundingPhase` (migration `funding/0002_funding_phase`): all Section 3 fields; unique `(contract, seq)`; checks `amount_minor > 0`, `investor_fee_minor >= 0`, `refunded_minor <= amount_minor`; index `(status, opens_at)`. Properties `total_charged_minor` (amount + fee) and `amount_due_minor` (+ processing cost).
- `gate.py` (FUND-A2), `fees.py` (live rates from `platform_fee_investor_pct` / `platform_fee_founder_pct`, `frozen=False`; F06 swaps the source), `alerts.py` (`admin_ids(area)`, `notify_admins(event_type, *, body, payload, area="monitoring", dedupe_key, path="")`; per-admin dedupe key `"{dedupe_key}:{admin_id}"`).
- `phases.py`: `plan(contract, now)` builds rows (lump sum or a single-phase "phased" contract: due = time of the AWAITING_FUNDING transition + 14 days; phased: `due_date` 23:59:59 UTC, seq n>1 opens at due − 7 days) and raises `InvalidPhases` on a bad sum, numbering, amount or date order. `create_phases` (task `funding.create_phases`, idempotent) writes the rows + audit `funding.phases_created` + event `funding.phases_created`; on `InvalidPhases` it writes nothing, sets a CNTR hold with the new source **`funding`** (reason `funding_terms_mismatch`, system actor; only an Admin clears it), audits `funding.phases_invalid` and alerts admins with the catalogue type `contract.held`. `cancel_unpaid` runs on TERMINATED.
- `services.issue_instructions(phase_id, *, actor_user=None, automatic)`: gate → contract status/hold → `held.require` → phase status/`opens_at` → live request reuse (> 5 min left) → eligibility (`assert_financial_eligible`, `accreditation.assert_current`; `automatic=True` stores `blocked_reason` instead of raising) → `estimate_processing_cost` (if `FUND_PASS_THROUGH_PROCESSING_COSTS`) → `create_payment_request(ach_debit, key phase:{id}:req:{n})` → save, audit `funding.instructions_issued`, event `phase.instructions_sent`, notification `phase.funding_instructions`. The provider call runs while the phase row is locked; the idempotency key makes a repeat safe.
- `services.open_due_phases()` (task `funding.open_due_phases`: beat every 600 s, and enqueued after `held_payment.created`, `funding.phases_created`, `accreditation.verified`, `settings.changed` for `HELD_PAYMENTS_ENABLED`): returns 0 when the gate is closed; otherwise issues every opened `scheduled` phase on an unheld AWAITING_FUNDING/PARTIALLY_FUNDED contract, logging and skipping failures.
- API: `GET /contracts/{id}/phases` (`contracts_phases_list`, PLAT envelope, 2 queries for a party), `GET|POST /contracts/{id}/phases/{seq}/funding-instructions` (`contracts_phase_funding_instructions`, `contracts_phase_funding_instructions_issue`; `IsActiveUser`, `require_financial_eligibility`, `require_accreditation`, then investor only). Error responses are declared per status with AUTH's `error_response` helper so every example shows in the schema (F03's 404 moved to the same style).
- Settings: `FUNDING_GRACE_DAYS` (7), `FUND_PASS_THROUGH_PROCESSING_COSTS` (true); return URLs use the existing `FRONTEND_BASE_URL` (the spec's `WEB_ORIGIN` does not exist).

## As built: FUND-F05 (payment webhooks and funding transitions)

- `payments.PaymentEvent` (migration `payments/0001_payment_event`): unique `provider_event_id`, ids, amount, currency, SHA-256 of the body, `result`, `applied`, `unmatched_reason`, `journal_entry`; index `(result, received_at)`. No raw payload.
- `payments/webhooks.py`: `register_kind(kind, handler)` for `payment_request.*` by `data.metadata.kind`; `register_type(prefix, handler)` (longest prefix wins); `HandlerResult`; `process(event, body)` inserts the row in a savepoint (an `IntegrityError` on the event id → `duplicate`, nothing runs), runs the handler and saves the outcome, all in one transaction. Unknown routes → `ignored` + WARNING `payments.webhook.ignored`.
- `POST /api/v1/webhooks/payments` (`webhooks_payments`, `PaymentWebhookView`): no auth, `gate_exempt`, `PaymentWebhookIPThrottle` (`THROTTLE_PAYMENT_WEBHOOK_IP=600/min`, in `platform/throttling.py`), body > 256 KB → 413 `payload_too_large`, `verify_webhook` → 400 `invalid_signature` / `stale_webhook` / `invalid_webhook_payload`. Any exception in processing → rollback (no `PaymentEvent` row) and `500 internal_error`, so the provider retries. Always registered (the dev simulate route stays conditional).
- `funding/webhooks.py` (`register_kind("funding", handle_funding)` in `FundingConfig.ready()`), contract row locked before the phase row:
  - `succeeded`: unknown reference / transfer group → `unmatched unknown_reference`; same charge id → `ignored`; amount ≠ `amount_due_minor` or currency differs → `mismatch`; other request → `unmatched superseded_request`; already paid → `unmatched already_paid` (all parked: event `payment.event_unapplied`, no ledger or state change). Ended contract or cancelled/refunded phase → ledger entry, `provider_ref`, closed held payment reopened, event `payment.late_received`, `late_accepted`. Otherwise `ledger.post("payment_in", ("funding_phase", id), …, "payment_in:{event id}")`, phase `paid`, then `contracts.transition(lump_sum_paid | phase_paid | final_phase_paid, actor=Actor.webhook("payments"))` in a savepoint; a CNTR refusal keeps the money and phase (`applied_no_transition`, ERROR `funding.transition_failed`, admin alert `transfer.failed`). Notifications `payment.succeeded` (both parties), audit `funding.payment_applied`, events `phase.paid`, `payment.succeeded`.
  - `processing` → `payment_started_at` (current request only), `processing_noted`; `failed` → phase `failed` with readable `failure_reason`, notifications and event `payment.failed`, `failed_applied`; `returned` → event `payment.return_received`, `return_received` (F07 reverses).
- `FundingConfig.ready()` also registers `held.balance` as CNTR's held-balance provider (CNTR-A11; F03 had missed it). `contracts.transition` is now exported by the contracts package.
- Settings: `PAYMENT_WEBHOOK_TOLERANCE_SECONDS` (300, read by `signing.verify`), `THROTTLE_PAYMENT_WEBHOOK_IP` (600/min).

## As built: FUND-F06 (investment platform fee)

- `ContractFeeTerms(contract 1:1 PROTECT, investor_pct, founder_pct Decimal(5,2) in 0.00–10.00, frozen_at)`: migrations `funding/0003_contract_fee_terms` and `0004_fee_terms_freeze_trigger` (Postgres `BEFORE UPDATE OR DELETE` trigger `funding_contractfeeterms_frozen` raises `contract fee terms are frozen` once `frozen_at` is set).
- **Which rates (decided by the project owner):** a contract's rates are the ones in its own immutable terms, `terms_snapshot["fees"]` (`investor_pct`, `founder_pct`, copied by CNTR from the confirmed deal summary, which the signed document shows); the live settings `platform_fee_*_pct` are used only when those are missing (`fees.contract_rates`). `freeze()` fixes those rates at PENDING_SIGNATURES; a later settings change reaches only contracts whose deal summary is confirmed afterwards.
- `fees.rates_for(contract)`: frozen row → `frozen=True`; a contract past DRAFT with no frozen row (created before F06) is frozen on first read; otherwise the contract's rates (`frozen=False`), refreshed into the unfrozen row. The row is created lazily.
- Calculators: `fee_at(amount, pct)` (pure, half up, 0 ≤ fee ≤ amount, `ValueError` for a non-positive or non-int amount), `investor_fee`, `founder_fee`, `investor_fee_refund(phase, refunded)` (proportional, half up, capped; the finishing refund returns the exact rest), `snapshot`, `preview(amount, *, phase_amounts, release_amounts)` (live rates, no writes; returns `per_phase`, `per_milestone`, totals and the two rates).
- `fees.collected(contract)`: one `ledger.sum_postings_grouped` query on `platform_fees` for the contract; investor = `payment_in` + `return_reversal`, refunded = −`refund`, founder = `release`, with reversals counted under the kind they reverse.
- Handlers: `contract.created` → unfrozen row; `contract.state_changed` to PENDING_SIGNATURES → `freeze` (audit `fees.frozen`); `settings.changed` for the two keys → INFO `fees.rates_changed_seen` only.
- `GET /api/v1/contracts/{id}/fees` (`contracts_fees`, FE `FeeBreakdown`): planned totals from phase rows (else the snapshot, `status="planned"`) and `terms_snapshot.milestones`; paid/refunded/taken from `collected`. Parties and admins with `contracts`/`monitoring`; others 404.

## As built: FUND-F07 (treasury moves, ACH returns and unmatched payments)

- Models (migration `funding/0005_treasury_retries_unmatched`): `TreasuryMove(contract, phase, direction in|out_reversal, amount_minor, currency, status pending|succeeded|failed|cancelled, provider_ref, attempts, last_error, journal_entry, idempotency_key unique)`, unique `(journal_entry, direction)`; `MoneyRetryRequest` (FUND-A5) with one open row per `(kind, ref_id)`; `UnmatchedPayment(payment_event 1:1, reason, amount_minor, currency, charge_id, contract_id, phase_id, status open|applied|refunded|dismissed, resolved_by/at, resolution_note)`.
- **One move per payment, not per phase:** the uniqueness is `(journal_entry, direction)` instead of `(phase, direction)`, because a phase paid again after an ACH return needs a second `in` move. The first move of a phase uses key `move:<phase>` (reversal `unmove:<phase>`), later ones `move:<phase>:<n>`. For the same reason `phase.paid` is now deduplicated per payment (`phase.paid:<phase>:<provider_event_id>`).
- `treasury.execute(move_id, *, automatic=True)`: the processor call runs outside transactions; a transport error keeps the idempotency key (the outcome is unknown, so a retry can never move twice), a definite `failed` answer switches to `<key>#r<attempt>` so a retry is a real new attempt. First automatic failure → `pending` and one retry after `MONEY_RETRY_DELAY_SECONDS` (300); second → `failed` + `retries.request_retry("transfer", "treasury_move", …)` (audit, `transfer.failed` admin alert). `automatic=False` is the Admin-confirmed attempt.
- `retries.confirm(request, *, actor, reason)`: reason 10–2,000; marks `retried`, runs the executor once outside locks; a failure opens a new request (`auto_retried=False`); audit `money_retry.confirmed` with before/after. Executor `transfer` is registered in `FundingConfig.ready()`; F09 registers `refund`.
- `held.moved_minor/unmoved_minor/releasable_minor(contract)`; `releasable = max(0, balance − unmoved)` for MILE-F05 and F09.
- Safety net: beat `funding.retry_treasury_moves` (30 min) and `manage.py retry_treasury_moves` (`enqueued=<n>`) re-enqueue `pending` moves untouched for 10 minutes and `failed` ones that have no open retry request (the task then only re-opens the request: failed moves are never retried without an Admin, module rule 12).
- ACH returns (`returns.handle_return`, subscriber of `payment.return_received`; F05 now adds `charge_id` and `return_code` to that event): locks event, contract, phase; ignores (`return_ignored`) unless the phase is `paid` with the same charge; posts `return_reversal` with the negated `payment_in` lines (`reverses=` that entry); phase `failed`/`returned` with the code's text; a succeeded move gets an `out_reversal`, a pending or failed one is cancelled with its retry request; if the contract left funding or the held balance is below 0, a hold with the **`funding`** source (the spec said `admin` with no actor, which CNTR refuses; same choice as F04) and a `contract.held` admin alert; `payment.returned` to investor, founder and admins; audit `funding.payment_returned`; event `payment.returned`; the `PaymentEvent` gets `return_applied` and the reversal entry.
- Unmatched: `unmatched.park` (subscriber of `payment.event_unapplied`, which now carries `charge_id`) creates one row per event, alerts admins `payment.unmatched`, emits `payment.unmatched`. `apply_to_phase` (same amount due and currency, phase issuable, contract funding, held payment open, charge not used) runs `applying.apply_succeeded` (the F05 routine moved out of `webhooks.py` unchanged) and marks the event `applied_by_admin`; `dismiss` only when no money (amount 0 or unknown). Errors `422 cannot_apply`, `422 cannot_dismiss`, `409 unmatched_not_open`.
- Catalogue (PLAT-F16, pinned test updated): `payment.returned` (all channels, mandatory), `payment.unmatched` (in-app and email).

## As built: FUND-F08 (phase reminders and overdue default)

- `funding/deadlines.py`: `process(now)` selects phases of AWAITING_FUNDING / PARTIALLY_FUNDED contracts that are `scheduled` (opened), `instructions_sent`, `failed` or `overdue` and due within 4 days of `now` (nothing earlier can be due), then handles each in its own transaction, contract locked before phase; a failing phase is logged (`funding.deadline_failed`) and counted in `errors`. INFO `funding.deadlines {checked, reminders, overdue, defaulted, paused, errors}` per run.
- Pauses (FUND-A8; nothing is written): contract `on_hold`; `gate.enabled()` false; `timer_resume_at` in the future; `payment_started_at` less than `ACH_PROCESSING_PAUSE_DAYS` (10) ago while the phase is `instructions_sent` **or `overdue`** (F05 records `payment_started_at` for both).
- Reminders only while `now <= due_at`: points `d-3`, `d-1`, `d0` measured from 00:00 UTC of the due date; only the latest reached point is sent and every earlier one recorded in `reminders_sent` (catch-up sends one message). Dedupe `phase.due_reminder:<phase>:<key>`.
- After `due_at`: `overdue` (audit `funding.phase_overdue`, event and notifications `phase.overdue` to investor and founder, dedupe `phase.overdue:<phase>`). After `max(due_at + FUNDING_GRACE_DAYS, timer_resume_at)`: `contracts.transition(..., "funding_defaulted", actor=Actor.system("funding"), payload={"phase_seq", "refund": "remaining", "phase_id", "seq", "reason": "funding_default"})`, at most once per contract per run; `illegal_transition` logged INFO; audit `funding.default`. CNTR's schema requires `refund="remaining"` (the spec text said `"full"`).
- `contract.cleared` → `resume_after_hold`: `timer_resume_at = now + FUNDING_TIMER_RESUME_HOURS` (48) on every open phase (the later time wins).
- F04 change: re-issuing instructions for an `overdue` phase keeps it `overdue` (the grace countdown keeps running) and a live request of an overdue phase is reused and shown (`c.PAYABLE_WITH_REQUEST`).

## As built: FUND-F09 (refunds)

- `Refund` (migration `funding/0006_refund`): `contract` and `phase` nullable (an unmatched refund may have neither), `amount_minor > 0`, `platform_fee_refunded_minor`, `total_refunded_minor` (DB check: the sum of both), `moved_back_minor`, `reason`, `status pending|succeeded|failed`, `provider_ref`, `attempts`, `last_error`, `provider_key_version` (new key after a definite processor failure, same rule as F07), `idempotency_key` unique, `journal_entry`, `unmatched`, `requested_by`. The per-phase cap is the existing `funding_phase_refund_le_amount` check.
- `refunds.refund_amount(contract, amount, reason, *, idempotency_key, phase=None, requested_by=None)`: contract locked; `amount ≤ held balance − open refunds` (`refund_exceeds_held_balance`); allocated newest phase first over phases that are `paid`, or `cancelled` with a charge (a late payment), each limited by its unrefunded room minus open refunds; the fee share is `fees.investor_fee_refund` computed after the open refunds of that phase; rows keyed `<key>:phase:<phase>`; a repeated key returns the rows. A remainder rolls back, alerts admins and raises `refund_unallocated`.
- `execute(refund_id, *, automatic=True)`: (1) when the phase's current `in` move succeeded, `move_from_financial_account(…, destination="platform", key refundmove:<id>)` and `moved_back_minor`; (2) `refund(payment_request_id=phase.payment_request_ref, amount=total, source_financial_account_id=None, key refund:<id>)`; (3) `complete`: ledger `refund` (held −amount, platform fees −fee share, provider clearing +total), phase counters (`refunded` when fully refunded; its pending or failed `in` moves are cancelled), audit `funding.refund_succeeded`, `refund.completed` to both parties, event `refund.completed`, held payment closed when the contract is COMPLETED/TERMINATED and the balance is 0. Failure: one automatic retry after `MONEY_RETRY_DELAY_SECONDS`, then `failed` + `retries.request_retry("refund", …)`; nothing in the ledger.
- Triggers: `contract.state_changed` to TERMINATED (unless `payload.refund == "none"`) → `refund_contract_balance(…, key terminate:<id>:<status_version>)`, reason from the event (`funding_defaulted` → `failed_funding`, `dispute_resolved_terminate` → `cooling_off_cancellation` / `dispute_decision`, else `termination`); `payment.late_received` → `refund_late_payment` (key `late:<payment_event>`, only what is still refundable); `register_type("refund.", handle_refund_event)` for later processor confirmations; executor `refund` registered.
- `refund_unmatched(item, *, actor, reason)`: whole charge from the platform balance, no ledger entry, item `refunded` on success, key `unmatched:<item>`.
- `held.moved_minor` subtracts `Σ Refund.moved_back_minor` of all refunds (the money left the financial account even while the refund itself is still open).
- `GET /api/v1/contracts/{id}/refunds` (`contracts_refunds`): newest first, `next_cursor` null; the founder gets the two fee fields as null; parties and admins with `contracts`/`monitoring`, others 404.
- Catalogue: `refund.completed` (all channels, mandatory); the `refund` prefix joins the `contracts_payments` preference group.

## As built: module checks (fund.module.prompt.md)

- Pipeline checks P01–P10 in `funding/tests/test_fund_pipeline.py`; P11 is the whole backend suite.
- **Defect fixed (found by P04):** a returned payment on a contract already in COOLING_OFF put the contract on hold, but the investor could never pay again: `issue_instructions` refused any contract outside AWAITING_FUNDING/PARTIALLY_FUNDED. Now `services.only_return_hold(contract)` is true when the contract is COOLING_OFF and its only active hold is FUND's return hold (`funding` / `ach_return_after_funding`). Then a `failed`/`returned` phase can get new instructions, and its payment is applied without a CNTR transition (the contract is already past funding) and without the `transfer.failed` alert: result `applied_repaid`, INFO `funding.return_repaid`. The Admin clears the hold afterwards and cooling-off continues. Any other hold still blocks. Regression test `FUND-T74` in `test_money_flow.py`.

## Data model (as built)

```mermaid
erDiagram
  CONTRACT ||--|| HELD_PAYMENT : isolates
  CONTRACT ||--|| CONTRACT_FEE_TERMS : "fees fixed at PENDING_SIGNATURES"
  CONTRACT ||--o{ FUNDING_PHASE : "paid in"
  CONTRACT ||--o{ TREASURY_MOVE : "money into its account"
  FUNDING_PHASE ||--o{ TREASURY_MOVE : "one per payment (+ reversal)"
  FUNDING_PHASE ||--o{ REFUND : "refunded from"
  CONTRACT ||--o{ REFUND : returns
  PAYMENT_EVENT ||--o| UNMATCHED_PAYMENT : parks
  UNMATCHED_PAYMENT ||--o| REFUND : "given back"
  PAYMENT_EVENT }o--o| JOURNAL_ENTRY : "applied as"
  TREASURY_MOVE }o--|| JOURNAL_ENTRY : "for payment"
  REFUND }o--o| JOURNAL_ENTRY : "posted as"
  MONEY_RETRY_REQUEST }o--|| TREASURY_MOVE : "transfer (ref_id)"
  MONEY_RETRY_REQUEST }o--|| REFUND : "refund (ref_id)"
  LEDGER_ACCOUNT ||--o{ POSTING : has
  JOURNAL_ENTRY ||--|{ POSTING : "balances (sum 0)"
  JOURNAL_ENTRY |o--o| JOURNAL_ENTRY : reverses
  HELD_PAYMENT ||--|| LEDGER_ACCOUNT : "held_payments account"
  HELD_PAYMENT {
    uuid id PK
    string provider
    string financial_account_id
    string transfer_group
    string status "creating|open|closed"
  }
  FUNDING_PHASE {
    uuid id PK
    int seq
    bigint amount_minor
    bigint investor_fee_minor
    bigint processing_cost_minor
    string status "scheduled|instructions_sent|paid|overdue|failed|cancelled|refunded"
    datetime opens_at
    datetime due_at
    string payment_request_ref
    string provider_ref
    json reminders_sent
    bigint refunded_minor
    bigint fee_refunded_minor
  }
  PAYMENT_EVENT {
    uuid id PK
    string provider_event_id UK
    string type
    string result
    bool applied
  }
  TREASURY_MOVE {
    uuid id PK
    string direction "in|out_reversal"
    bigint amount_minor
    string status
    string idempotency_key UK
  }
  REFUND {
    uuid id PK
    bigint amount_minor
    bigint platform_fee_refunded_minor
    bigint total_refunded_minor
    bigint moved_back_minor
    string reason
    string status
    string idempotency_key UK
  }
  UNMATCHED_PAYMENT {
    uuid id PK
    string reason
    bigint amount_minor
    string status "open|applied|refunded|dismissed"
  }
  MONEY_RETRY_REQUEST {
    uuid id PK
    string kind "transfer|refund|payout|dispute_apply"
    uuid ref_id
    string status "awaiting_confirmation|retried|cancelled"
  }
  JOURNAL_ENTRY {
    uuid id PK
    string kind
    string idempotency_key UK
    uuid contract_id
  }
  POSTING {
    uuid id PK
    bigint amount_minor "debit + / credit -"
  }
```

## Public interface summary (update as built)

| Feature | Exposes |
|---|---|
| F01 | `ledger.account/post/balance/balances/reverse/entries_for/entries_for_contract/sum_postings/statement_lines/sum_postings_grouped`, `ledger.LedgerImbalance/LedgerCurrencyMismatch/LedgerIdempotencyConflict`, `manage.py ledger_check` |
| F02 | `payments.provider()`, `PaymentProvider`, `FakePaymentProvider`, `InvalidSignature`, `StaleEvent`, `fake_payments.simulate_*/fail_next/signed_webhook/reset`, task `payments.deliver_fake_webhook`, `POST /dev/fake-payments/{id}/simulate` |
| F03 | `HeldPayment`, `held.for_contract/require/balance/transfer_group`, `GET /contracts/{id}/held-payment`, event `held_payment.created`, task `funding.create_held_payment`, `manage.py backfill_held_payments` |
| F04 | `FundingPhase`, `gate.enabled/assert_enabled`, `fees.rates_for/investor_fee/founder_fee` (live), `alerts.admin_ids/notify_admins`, `phases.create_phases/cancel_unpaid`, `services.issue_instructions/open_due_phases`, tasks `funding.create_phases`, `funding.open_due_phases` (beat 10 min), `GET /contracts/{id}/phases`, `GET|POST /contracts/{id}/phases/{seq}/funding-instructions`, events `phase.instructions_sent`, `funding.phases_created` |
| F05 | `PaymentEvent`, `payments.webhooks.register_kind/register_type/process/HandlerResult`, `funding.webhooks.handle_funding`, `POST /webhooks/payments`, events `phase.paid`, `payment.succeeded`, `payment.failed`, `payment.late_received`, `payment.return_received`, `payment.event_unapplied` |
| F06 | `ContractFeeTerms`, `fees.rates_for/freeze/ensure_terms/contract_rates/live_rates/fee_at/investor_fee/founder_fee/investor_fee_refund/snapshot/preview/collected`, `fees.FeeRates/CollectedFees`, `GET /contracts/{id}/fees` |
| F07 | `TreasuryMove`, `MoneyRetryRequest`, `UnmatchedPayment`, `retries.request_retry/register_executor/confirm/cancel_open/open_request`, `treasury.ensure_in_move/execute/payment_in_entry/retry_stuck`, `held.moved_minor/unmoved_minor/releasable_minor/unmatched`, `applying.apply_succeeded`, `returns.handle_return`, `unmatched.park/apply_to_phase/dismiss`, tasks `funding.move_to_financial_account/execute_treasury_move/retry_treasury_moves`, `manage.py retry_treasury_moves`, events `payment.returned`, `payment.unmatched` |
| F08 | `deadlines.process(now=None) -> RunStats`, `deadlines.process_phase/pause_reason/due_reminder/default_at/grace_ends_at/resume_after_hold`, task `funding.process_phase_deadlines` (beat every 15 min), `manage.py process_phase_deadlines [--now ISO]`, event `phase.overdue`, settings `ACH_PROCESSING_PAUSE_DAYS`, `FUNDING_TIMER_RESUME_HOURS` |
| F09 | `Refund`, `refunds.refund_amount/refund_contract_balance/refund_late_payment/refund_unmatched/retry_refund/execute/complete/handle_refund_event/reserved_minor/refundable_minor/moved_back_minor`, task `funding.execute_refund`, `GET /contracts/{id}/refunds` (`contracts_refunds`), event and notification `refund.completed` |

## Changed by DIST
- `retries.register_executor(kind, fn, ref_types=...)` chooses the executor by ref type; without `ref_types` it works as before. `register_error_reader` gives the newest error of a row.
- `refunds.register_refund_owner`: refund webhooks for refunds FUND does not know go to their owner.
- Provider methods `transfer_from_platform` and `platform_balance`; `PaymentEvent.fee_minor` (migration `payments/0002`).
- The fake provider keeps a platform balance and takes `inject_balance_error` for reconciliation tests.
