# MILE module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. MILE-F09 (web milestones panel and statement) is described in its own section at the end.

## Test pattern for this module

As in FUND, MILE feature files do **not** ask for new automated tests (A-33). Each feature ends with a short "Done when" checklist (Section 7): the code is built as specified, migrations apply, `make lint` passes, the existing suite (`make test`) stays green, and a few manual API/shell checks work. After the last backend feature (MILE-F11) the Implementer receives `tests/README.md`, which writes and runs the tests for all MILE features together. Then `mile.module.prompt.md` runs the pipeline checks.

## Rules from spec v1.5 that shape this module

| Rule | What it means here |
|---|---|
| The state machine is the only release authority (FR8.1.1, SEC-4, §5.2 rule 3) | Every release (normal or dispute-bound) issues **and** consumes a CNTR `ReleaseAuthorization` inside the same DB transaction as its ledger posting. No other code path moves held money to a founder. |
| Held payment, not escrow (`[PAY]`, §16) | Releases go from the contract's financial account to the founder's connected account, then a manual payout. The words "escrow" and "custody" never appear in strings, OpenAPI text or logs. |
| Founder fee (D-35, D-39, A-09, A-19) | 1% deducted from **each** release (`fees.founder_fee`, half up per release), including dispute-directed releases. No founder fee on refunded money. Σ net + Σ founder fees = investment; held balance ends at exactly 0. |
| One automatic retry (D-17, A-23) | A failed release transfer or payout retries once after `MONEY_RETRY_DELAY_SECONDS` (300), then waits for Admin confirmation (`MoneyRetryRequest(kind="payout")`). |
| Payout-account change hold (§8 M8.3 [US]) | A bank-account change holds that founder's releases and payouts for `payout_change_hold_hours` (72, Super Admin setting) and notifies the investors on the founder's active contracts. Bank details never leave the provider beyond `bank_last4`. |
| Disputes freeze through CNTR (A-21, D-16) | MILE only registers the `milestone` and `release` subjects (resolve + freeze). Raising always goes through `disputes.raise_`; ADMN decides and calls `milestones.apply_outcome`. |
| Test mode (AD-4) | Fake provider only. The Stripe adapter stays an empty slot. |

## Module assumptions (MILE-A1 …)

Local to MILE (not in `00-overview.md`); they refine `module.md` where they differ. The ones marked **(owner)** are choices the project owner should confirm; the feature files are written so each can be changed in one place.

| ID | Assumption | Why |
|---|---|---|
| MILE-A1 | One Django app `crowdraise.milestones` (app label `milestones`) holds `Milestone`, `MilestoneExtension`, `PayoutAccount`, `Release`, `Payout`, `PayoutAccountChange`, `StatementSnapshot` and `OutcomeApplication`. The DASH readers already look for `milestones.Milestone` (`title`, `release_amount_minor`, `released_amount_minor`, `due_at`, `status`, `decided_at`) and `milestones.Release` (`milestone`, `gross_minor`, `fee_minor`): keep those names. | `02-implementer-instructions.md` §4 lists `milestones`; `dashboards/readers.py` imports it lazily. |
| MILE-A2 | Milestone rows are created on `contract.state_changed` → AWAITING_FUNDING (the same moment FUND creates the held payment and phases), one per `terms_snapshot.milestones[]` row: `seq`, `title`, `description`, `release_amount_minor = release_amount`, `due_at` = 23:59:59 UTC of `due_date`. A lump-sum contract whose snapshot has **no** milestones gets one milestone, seq 1, title "Full release", the whole investment, due at `term_end_date` (or, when that is empty, 90 days after AWAITING_FUNDING). **(owner)** | NEGO requires milestones only for phased funding (`deals/checks.py`). |
| MILE-A3 | When Σ `release_amount` ≠ `investment_amount` (or `seq` repeats, or due dates do not increase) no rows are created, the contract gets a hold with source **`funding`** (CNTR has no `milestones` source; FUND made the same choice) and admins with `contracts` get the new alert `milestone.schedule_invalid`. | Module rule 9; CNTR refuses unknown hold sources. |
| MILE-A4 | Ledger accounts and lines (FUND-A7 sign convention, as FUND P08 checked): **release** entry, kind `release`, ref `("release", id)`, key `release:{release_id}`, `contract_id` set: `held_payments(contract) −gross`, `founder_payable(founder user) +net`, `platform_fees(platform) +fee`. **payout** entry, kind `payout`, ref `("payout", id)`, key `payout:{payout_id}`: `founder_payable(founder) −net`, `provider_clearing(platform) +net`, posted when the provider confirms the payout (`payout.paid`). `founder_payable` is owned by the founder user (the payout account belongs to the user). | Module rules 4 and 10; one account per founder keeps "waiting payouts" visible. |
| MILE-A5 | A release has three provider steps after its posting, each outside DB transactions and with its own idempotency key: (1) `transfer_to_connected_account` of **net** from the contract's financial account (`release-transfer:{release_id}`); (2) `move_from_financial_account` of the **fee** to the platform balance (`release-fee:{release_id}`), so the financial account also ends at 0 and DIST-F07 reconciliation balances; (3) `create_payout` of net (`payout:{release_id}`). Step 2 is not in the spec text. **(owner)** | Without step 2 the fee stays in the contract's financial account forever. |
| MILE-A6 | A release is posted only when `held.releasable_minor(contract) ≥ gross` (money already moved into the financial account, FUND-F07). Otherwise the `Release` stays `pending` with `waiting_reason="funds_not_moved"` and the 15-minute sweep `milestones.process_pending_releases` retries it. | FUND's moves run asynchronously after each payment. |
| MILE-A7 | Retries: one executor for `MoneyRetryRequest(kind="payout")` (FUND-A5 lists `payout` for MILE) dispatches on `ref_type`: `release_transfer`, `release_fee_move` and `payout`. The `transfer` kind stays FUND's (treasury moves). | One executor per kind in `funding/retries.py`. |
| MILE-A8 | There is no `PayoutHold` model (module rule 4 names one). "Payouts wait" is one function, `payouts.blockers(founder, release) -> list[str]`, with reasons `no_active_payout_account`, `founder_suspended`, `release_dispute_open`, `payout_account_change_hold` (F11 registers the last through `payouts.register_blocker`). A waiting payout is a `Payout` row `pending` with `waiting_reason`; it is resumed by the event that clears the reason and by the sweep. | Spec names the entity but no other module creates it. |
| MILE-A9 | Releases themselves (not only payouts) wait during a payout-account change hold (module rule 11, F11 "a release requested during the hold is queued"): the approval stands, the `Release` row is `pending` with `waiting_reason="payout_account_change_hold"`, and the sweep posts it when the hold ends. Other payout blockers do **not** stop the posting; the money then sits in `founder_payable`. | Rules 4 and 11 differ on purpose: a changed bank account is the fraud signal. |
| MILE-A10 | Provider events: MILE registers `register_type("account.", …)` (connected account updates) and `register_type("payout.", …)` (`payout.paid`, `payout.failed`). The fake provider gains the test helpers `simulate_account_updated(connected_account_id, *, payouts_enabled=None, details_submitted=None, bank_last4=None, external_account_id=None)` and `simulate_payout_failed(payout_id, failure_code="account_closed")`, and connected accounts gain a stored `payouts_enabled` / `external_account_id` (default: ready at creation, as today). | FUND-F02's fake has only `simulate_payout_paid`. |
| MILE-A11 | Decisions: investor approve/reject and admin decisions all require `Idempotency-Key` (PLAT-F05). The admin escalation queue and decision use `HasAdminPermission("contracts")`; payouts listing for admins uses `payouts`. The review window is 7 days (`MILESTONE_REVIEW_DAYS`, env, default 7); escalation runs in a 15-minute beat. | Module rules 2, 3; conventions §5.2. |
| MILE-A12 | Release disputes and refunds. `release` subject outcomes: `full_release` / `continue` let the held payout go out; `refund` reverses a release whose payout has **not** been sent: provider `reverse_transfer` (new interface method, fake twin), ledger `reversal` of the release entry, then FUND's `refunds.refund_amount` for the gross. A release whose payout was already sent cannot be refunded (`422 release_already_paid_out`). **(owner)** | Spec lists the subject but not the money path for money that already left the financial account. |
| MILE-A13 | "Both payment modes" in the F10 text is obsolete: v1.5 has only held payments (A-24, A-28). `apply_outcome` implements every outcome once, for held payments. | `00-overview.md` A-24. |
| MILE-A14 | New PLAT catalogue entries (pinned tests updated, as FUND-A6): `milestone.escalated` (admins, in-app + email), `milestone.schedule_invalid` (admins), `payout.failed` (founder and admins, mandatory). Existing entries reused: `milestone.*`, `release.completed`, `payout.sent`, `payout.held`, `payout.released`, `payout_account.changed`, `transfer.failed`. | PLAT-F16 lacks the three. |
| MILE-A15 | `has_overdue_milestone` reaches the contract detail response through a small CNTR hook `contracts.register_detail_field(name, fn)` added by MILE-F06 (CNTR's serializer gets one loop; CNTR never imports MILE). Default `false` when MILE is not installed. | CNTR serializer has no extension point. |
| MILE-A16 | Completion (F07) needs: contract ACTIVE, not on hold, no open dispute, every milestone `released` or `refunded` (a `partially_released` milestone counts only when its rest was refunded), `term_end_date` reached (CNTR guard), held balance 0. A non-zero held balance alerts admins (`transfer.failed` with `kind="completion_balance"`) and does not transition. The final statement is stored as a `StatementSnapshot` row. | Module rule F07; §8 M7.8. |

## Assumptions about other modules (as built, checked 2026-12-10 on `main` a54c425)

| MILE uses | From | Used by |
|---|---|---|
| `BaseModel`, `DomainError`, `audit.record`, `events.emit/subscribe`, `events.testing.drain`, `@idempotent` (Idempotency-Key), `notify`, `platform_settings.get("payout_change_hold_hours")`, Celery beat in `config/celery.py`, `files.storage.require_clean`, `files.storage.register_access_rule`, kind `milestone_evidence` (10 MB, PDF/PNG/JPEG/XLSX/CSV) | PLAT | all |
| `IsActiveUser`, `HasRole`, `HasAdminPermission("contracts"|"payouts"|"monitoring")` | AUTH-F04, AUTH-F10 | F02–F11 |
| `onboarding.eligibility.check(user)` / `assert_financial_eligible(user)` | ONBD-F08 | F04 |
| `contracts.for_participant`, `party_of`, `transition(...)` (events `milestone_approved` needs payload `milestone_id`; `completed` needs `all_milestones_released: true` and the `term_not_ended` guard), `issue_release_authorization` / `consume_release_authorization` (consume must run inside `transaction.atomic()`; errors `ReleaseNotAuthorized` 409 `release_not_authorized` with `reasons`), `release_blockers`, `set_hold` (sources `ai_review|admin|suspension|payout_challenge|funding`), `Actor.user/admin/system/webhook`, `Contract.term_end_date`, event `contract.state_changed` | CNTR-F01/F02/F07/F09 | F01, F03, F05, F07, F10 |
| `disputes.register_subject(type, resolve=, freeze=)` with `SubjectContext(contract, purchase_id, other_party_id, frozen_amount_minor, currency, window_open, window_ends_at, freezes_contract)`; `Dispute.status == "applying"` for dispute-bound authorizations; `disputes.has_open_contract_dispute` | CNTR-F05 | F10, F11 |
| `ledger.post`, `ledger.account`, `ledger.reverse`, `ledger.sum_postings`, `ledger.sum_postings_grouped`, `ledger.statement_lines`, `ledger.entries_for_contract` | FUND-F01 | F05, F08, F10 |
| `payments.provider()` with `transfer_to_connected_account`, `move_from_financial_account`, `create_payout`, `create_connected_account(kind="startup")`, `create_account_link`, `get_connected_account`; `payments.webhooks.register_type`; fake test helpers | FUND-F02, F05 | F04, F05, F11 |
| `held.require/balance/releasable_minor/transfer_group`, `fees.founder_fee`, `fees.collected`, `retries.register_executor/request_retry/cancel_open`, `alerts.notify_admins`, `refunds.refund_amount` | FUND-F03, F06, F07, F09 | F05, F08, F10 |

If a name differs when you build, adapt the call site and record it in your report. If something does not exist at all, stop and report.

## Component diagram (as built)

```mermaid
flowchart TB
  subgraph EARLIER["Built earlier"]
    PLAT[PLAT events, audit, files, notify, settings]
    AUTH[AUTH permissions]
    ONBD[ONBD eligibility]
    CNTR[CNTR state machine, release authorizations, disputes registry]
    FUND[FUND ledger, held payment, fees, retries, provider]
  end
  subgraph MILE["crowdraise.milestones"]
    F01[F01 milestones from snapshot ✅]
    F02[F02 evidence submission ✅]
    F03[F03 approve, reject, escalate ✅]
    F04[F04 payout onboarding ✅]
    F05[F05 release execution ✅]
    F06[F06 reminders + overdue ✅]
    F07[F07 contract completion ✅]
    F08[F08 contract statement ✅]
    F10[F10 dispute subjects + apply_outcome ✅]
    F11[F11 payout account change hold ✅]
  end
  WEB[F09 web panel - frontend engineer]
  ADMN[ADMN dispute decisions, money retries]
  DIST[DIST distributions]
  CNTR -- contract.state_changed AWAITING_FUNDING --> F01
  F01 --> F02
  PLAT -- files --> F02
  F02 --> F03
  F03 -- milestone.approved --> F05
  FUND --> F04
  ONBD --> F04
  F04 --> F05
  F05 -- issue/consume authorization, milestone_approved --> CNTR
  F05 -- ledger.post, provider transfer/payout --> FUND
  F05 --> F06
  F05 --> F07
  F07 -- completed --> CNTR
  F07 --> F08
  F05 --> F10
  F10 -- register_subject --> CNTR
  F10 --> F11
  F11 -- payout blocker --> F05
  ADMN -. apply_outcome .-> F10
  F04 --> DIST
  F08 --> DIST
  WEB -.REST.-> F03
  WEB -.REST.-> F08
```

## Data model (as built)

```mermaid
erDiagram
  CONTRACT ||--o{ MILESTONE : schedules
  MILESTONE ||--o{ MILESTONE_EXTENSION : "due date moved by"
  MILESTONE ||--o{ RELEASE : "released by (one normal, more by disputes)"
  RELEASE ||--o| PAYOUT : "paid out"
  USER ||--o| PAYOUT_ACCOUNT : "receives into"
  USER ||--o{ PAYOUT_ACCOUNT_CHANGE : "bank changes"
  RELEASE }o--|| RELEASE_AUTHORIZATION : consumes
  RELEASE }o--o| JOURNAL_ENTRY : "posted as"
  PAYOUT }o--o| JOURNAL_ENTRY : "posted as"
  CONTRACT ||--o| STATEMENT_SNAPSHOT : "final statement"
  DISPUTE ||--o| OUTCOME_APPLICATION : "applied once"
  MILESTONE {
    uuid id PK
    int seq
    string title
    bigint release_amount_minor
    bigint released_amount_minor
    bigint refunded_amount_minor
    string currency
    datetime due_at
    string status "pending|submitted|approved|rejected|escalated|released|partially_released|refunded"
    json evidence
    datetime review_deadline_at
    datetime decided_at
    string decision_reason
    datetime due_reminded_at
    datetime overdue_flagged_at
  }
  RELEASE {
    uuid id PK
    bigint gross_minor
    bigint fee_minor
    bigint net_minor
    string status "pending|posted|transferred|paid_out|failed|reversed"
    string waiting_reason
    uuid authorization_id
    uuid dispute_id
    string transfer_ref
    string fee_move_ref
  }
  PAYOUT {
    uuid id PK
    bigint amount_minor
    string status "pending|sent|paid|failed|reversed"
    string waiting_reason
    string provider_ref
    string idempotency_key UK
  }
  PAYOUT_ACCOUNT {
    uuid id PK
    string provider_account_id UK
    string status "pending|active|restricted"
    string bank_last4
    string external_account_ref
    datetime last_link_at
  }
  PAYOUT_ACCOUNT_CHANGE {
    uuid id PK
    string old_account_ref
    string new_account_ref
    datetime release_hold_until
    json notified_investors
    string source
    datetime released_notified_at
  }
```

## Release flow (as built)

```mermaid
sequenceDiagram
  participant I as Investor / Admin
  participant M as milestones
  participant C as CNTR
  participant L as ledger
  participant P as provider
  I->>M: approve (Idempotency-Key)
  M-->>M: milestone approved, event milestone.approved
  M-->>M: release blockers (funds moved, hold after a bank change) or wait pending
  M->>C: issue_release_authorization(contract, milestone, gross)
  Note over M,L: one DB transaction
  M->>C: consume_release_authorization(token)
  M->>L: release entry (held −gross, founder_payable +net, platform_fees +fee)
  M->>C: transition milestone_approved (ACTIVE→ACTIVE)
  M->>P: transfer net to connected account
  M->>P: move fee to platform balance
  M->>P: create_payout(net) unless blocked (no active account, suspended, release dispute, change hold)
  P-->>M: payout.paid webhook
  M->>L: payout entry (founder_payable −net, provider_clearing +net)
```

## As built: MILE-F01 (milestones from the signed contract)

- App `crowdraise.milestones` (label `milestones`) in `INSTALLED_APPS` after `funding`; routes mounted in `config/urls.py` after FUND's.
- `Milestone` (migration `milestones/0001_initial`): fields as planned; constraints `milestone_contract_seq_unique`, `milestone_seq_range` (1–24), `milestone_release_amount_positive`, `milestone_released_within_amount`, `milestone_status_valid`; indexes `(status, due_at)`, `(status, review_deadline_at)`; default ordering `(contract, seq)`; property `unreleased_minor`.
- `services.plan(contract)` (pure apart from reading the AWAITING_FUNDING time) and `services.create_for_contract(contract_id)`: contract row locked, existing rows returned unchanged, `InvalidSchedule` → `funding` hold with reason `milestone_schedule_invalid` (`Actor.system("milestones")`), audit `milestones.schedule_invalid`, admin alert `milestone.schedule_invalid` to admins with `contracts` (plus Super Admins, as `funding.alerts.notify_admins` does), WARNING log; success → audit `milestones.created {count, total_minor}`, event `milestones.created` (dedupe per contract).
- Handler `milestones.events.create_milestones` on `contract.state_changed` to AWAITING_FUNDING runs the service directly (no provider call, so no Celery task).
- `GET /api/v1/contracts/{id}/milestones` (`contracts_milestones`, `ContractMilestonesView`): `readable_contract` (parties; admins with `contracts`/`monitoring`; else 404), one `rates_for` lookup then `fees.fee_at` per row; 3 queries for a party, 4 for an admin, including authentication.
- Catalogue: `milestone.schedule_invalid` (in-app + email, not mandatory; pinned list in `notifications/tests/test_notifications.py` updated).
- Django admin: read-only `MilestoneAdmin` (evidence hidden).
- `milestones/tests/conftest.py` re-exports FUND's `fund_env`, `dcc`, `admin`, `stranger` fixtures for the later README tests.

## As built: MILE-F02 (evidence submission)

- `services.submit(milestone_id, founder, *, text, document_ids)`: one transaction. It locks the contract row first (`select_for_update(of=("self",))` joined through the milestone) and then the milestone row; F03 and F05 must lock in the same order. The checks run in this order:
  1. party (`403 forbidden_role` for the investor, `404` for anyone else)
  2. `contract_not_active`
  3. `contract_on_hold`
  4. `dispute_open` (`disputes.has_open_contract_dispute`)
  5. status `pending|rejected` (`409 invalid_status_transition`, `details.status`)
  6. text 20–5000 characters
  7. 0–10 distinct documents, each `storage.require_clean`, owned by the founder and of kind `milestone_evidence`
  Errors from steps 6 and 7 are `400 validation_error` with `details.fields.text` or `details.fields.document_ids`.
- On success: status `submitted`, `evidence = {"text", "documents": [ids]}`, `review_deadline_at = now + MILESTONE_REVIEW_DAYS` (setting, default 7), and an earlier rejection's decision fields are cleared. Then audit `milestone.submitted {milestone_id, document_count}`, event `milestone.submitted {contract_id, milestone_id, seq}` and notification `milestone.submitted` to the investor (both deduped per `milestone:submitted_at`). The evidence text is never put in logs, audit rows or events.
- `POST /api/v1/milestones/{id}/submit` (`milestones_submit`, `MilestoneSubmitView`, `@idempotent()`): returns the F01 item. Shared builders in `api/views.py`: `evidence_documents(milestones)` (one query) and `milestone_row(..., documents=)`.
- List and item `evidence` is typed (`EvidenceSerializer`): `{"text", "documents": [{"id", "filename", "size_bytes", "content_type"}]}`.
- File access: `MilestonesConfig.ready()` registers `services.investor_can_read_evidence` for kind `milestone_evidence`. Readers are the investor of a contract whose milestone lists the document (JSON `contains` lookup), and admins with `contracts` or `disputes`.
- Queries per submit with one document: 24 statements. 9 are transaction control, 9 come from shared PLAT code (idempotency record ×2, audit chain ×3, outbox ×4), and 6 are MILE's own.

## As built: MILE-F03 (approval, rejection and escalation)

- `services.decide(milestone_id, actor_user, *, decision, reason=None, as_admin=False)`: one transaction, using `_lock()` (contract row, then milestone; shared with F02 and later features). Checks:
  - `decision` must be `approve|reject`.
  - Investor path: party (`403 forbidden_role` for the founder, `404` for others); `escalated` → `409 milestone_escalated`; anything but `submitted` → `409 invalid_status_transition` with `details.status`.
  - Admin path: `escalated`, or `submitted` past `review_deadline_at`.
  - Both paths: contract ACTIVE, no open dispute.
  - Reason 10–1000 characters, required for a rejection and for every admin decision; optional for an investor approval.
- Approve sets `approved` and `decided_*`. It emits `milestone.approved {contract_id, milestone_id, seq, amount_minor (= unreleased), actor_kind user|admin, actor_id}` with dedupe `milestone.approved:{id}` (F05 subscribes to it) and notifies the founder and the investor (`milestone.approved`).
- Reject sets `rejected`, emits `milestone.rejected`, and notifies the founder with the reason.
- Audit `milestone.approved` / `milestone.rejected` with before/after status; the admin path adds `as_admin` and `reason`.
- `services.escalate_due(now=None) -> int`: one transaction per row, `select_for_update(skip_locked=True, of=("self",))`, re-checking status, deadline and ACTIVE. Each escalated row gets:
  - status `escalated` and the new field `escalated_at` (migration `0002_milestone_escalated_at`);
  - audit `milestone.escalated` and event `milestone.escalated`;
  - an admin alert `milestone.escalated` to admins with `contracts` (via `funding.alerts.notify_admins`);
  - an in-app and email notice `milestone.escalated` to both parties.
  All are deduped per `milestone:submitted_at`.
- Task `milestones.escalate_reviews` (beat `milestones-escalate-reviews`, every 15 minutes); command `manage.py escalate_milestone_reviews [--now ISO]` prints `escalated=<n>`.
- Endpoints, all `@idempotent()` except the list, all returning the F01 item:
  - `POST /milestones/{id}/approve` (`milestones_approve`)
  - `POST /milestones/{id}/reject` (`milestones_reject`)
  - `GET /admin/milestones/escalated` (`admin_milestones_escalated`, cursor paging by `(review_deadline_at, id)`; the item adds `contract_id`, `startup_name`, `investor_id`, `founder_id`, `escalated_at`)
  - `POST /admin/milestones/{id}/decision` (`admin_milestones_decision`)
  The admin endpoints use `ADMIN_BASE_PERMISSIONS + HasAdminPermission("contracts")` (2FA required).
- Catalogue: `milestone.escalated` ("Milestone needs an Admin decision", in-app + email, not mandatory); the pinned list is updated.

## As built: MILE-F04 (founder payout onboarding)

- `PayoutAccount` (migration `0003_payout_account`): `user` one-to-one (PROTECT), `provider` `fake|stripe`, `provider_account_id` unique, `status` `pending|active|restricted`, `currency` (USD), `bank_last4`, `external_account_ref` (provider's bank-account id, never in an API response or the Django admin), `onboarded_at`, `last_synced_at`.
- `milestones/payouts.py`:
  - `start_onboarding(user) -> str`: founder only (`403 forbidden_role`), then `assert_financial_eligible` (ONBD's 403 codes as they are). It creates the connected account once (`kind="startup"`, `owner_ref="user:{id}"`, key `payout-account:{id}`) outside a transaction, then the row by `get_or_create` (the one-to-one makes a race safe). It returns the hosted link back to `{FRONTEND_BASE_URL}/settings/payouts?result=return|refresh`, audits `payout_account.onboarding_started`, then calls `sync`.
  - `sync(account, connected=None)`: locks the row and sets `active` (payouts enabled and details submitted), `restricted` (details only) or `pending`; `onboarded_at` the first time it is active; `bank_last4` (digits only, last four) and `external_account_ref`.
    - A status change audits `payout_account.status_changed` (before/after status, ids only); becoming `active` emits `payout_account.activated {user_id}` (dedupe per sync time, so a re-activation after `restricted` emits again).
    - A changed bank reference on an account that had one emits `payout_account.bank_changed {user_id, payout_account_id, old_ref, new_ref}` (dedupe on the new ref). F11 subscribes; nothing does yet.
  - `handle_account_event`: registered in `MilestonesConfig.ready()` as `register_type("account.", …)`. `account.updated` for a known `provider_account_id` → `sync` with the webhook's snapshot, result `account_synced`; an unknown account → `ignored` (`unmatched_reason="unknown_connected_account"`). Replays are FUND's `duplicate`.
- Endpoints, both `IsActiveUser` + `HasRole("founder")`:
  - `POST /api/v1/payouts/onboarding` (`payouts_onboarding`, `@idempotent()`) → `{"onboarding_url", "status"}`.
  - `GET /api/v1/payouts/account` (`payouts_account`) → `{"status", "bank_last4", "onboarded_at", "hold_until": null}`, or `404 not_found` before onboarding.
- Payments (MILE-A10):
  - `ConnectedAccount` gains `external_account_id: str | None = None`.
  - The fake stores `payouts_enabled`, `details_submitted`, `bank_last4` and `external_account_id` (`ba_<acct id>`) on each connected account (defaults as before), and `FakePaymentProvider.connected_snapshot(doc)` builds the webhook `data`.
  - `fake_payments.simulate_account_updated(...)` changes them and sends a signed `account.updated`.
- Django admin: `PayoutAccount` read-only, `external_account_ref` excluded.

## As built: MILE-F05 (release execution with authorization)

- Models (migration `0004_release_payout`):
  - `Release`: `contract`, `milestone` (`releases`), `dispute_id`, `gross/fee/net_minor` (check gross = fee + net, gross > 0), `currency`, `authorization_id`, `journal_entry`, `status`, `waiting_reason`, `transfer_ref`, `fee_move_ref`, `attempts`, `last_error`, `key_version`. Partial unique `(milestone)` where `dispute_id IS NULL`, plus unique `(milestone, dispute_id)`.
  - `Payout`: `recipient`, `release` (one-to-one), `amount_minor`, `currency`, `provider_ref`, `status`, `waiting_reason`, `idempotency_key` unique (`payout:<release id>`, never changed), `attempts`, `key_version`, `last_error`, `journal_entry`, `sent_at`, `paid_at`.
- `milestones/releases.py`:
  - `request_release(milestone, *, actor=None, dispute_id=None, amount_minor=None)`: creates the row (or finds it; an `IntegrityError` race falls back to the existing row), then calls `post_release`.
  - `post_release(release_id, *, actor=None)`: one transaction; locks contract → release → milestone.
    - Registered release blockers (`register_release_blocker`, F11), then `funds_not_moved` → stays `pending` with `waiting_reason`.
    - CNTR issue + consume in a savepoint; `ReleaseNotAuthorized` → `pending`, `waiting_reason="not_authorized:<reasons>"`, WARNING log.
    - A normal release on a COMPLETED/TERMINATED contract → `failed` with `last_error="contract_<status>"`. A DISPUTED contract only waits.
    - Then: the ledger `release` entry (MILE-A4; fee line omitted when 0), the milestone's `released_amount_minor` and status `released`, CNTR `milestone_approved` (normal releases only), the release `posted`, audit `release.posted`, event `release.completed`, notifications to both parties, and on commit `milestones.execute_release`.
  - `execute(release_id, *, automatic=True)`: no active payout account → `posted` with `no_active_payout_account`. Otherwise:
    - transfer net (`release-transfer:<id>[#r<n>]`);
    - move the fee to the platform (`release-fee:<id>[#r<n>]`, skipped when the fee is 0);
    - `transferred`, then `payouts.ensure_for_release` and `payouts.send`.
    - Per step: transport error keeps the key, a definite failure bumps `key_version`. The first automatic failure retries after `MONEY_RETRY_DELAY_SECONDS`; the second → `failed` + `request_retry("payout", "release_transfer"|"release_fee_move", id)`.
  - `retry_executor`: kind `payout`, dispatches on `ref_type`.
  - `resume_founder(user_id)`.
  - `process_pending()`: the 15-minute beat `milestones.process_pending_releases`, also `manage.py process_pending_releases` → `posted=<n> executed=<n> sent=<n>`. It skips rows waiting for their scheduled automatic retry.
- `milestones/payouts.py` (F05 part):
  - `blockers(founder, release)` gives `no_active_payout_account` and `founder_suspended`, then the reasons of registered blockers (`register_blocker`, for F10/F11).
  - `send(payout_id, *, automatic=True)`:
    - success → `sent`, `attempts` back to 0, audit, event and notification `payout.sent`;
    - failure → same retry rule (`request_retry("payout", "payout", id)`), then event `payout.failed` and the notification to the founder and to admins with `payouts`.
  - `handle_payout_event` (`register_type("payout.", …)`):
    - `payout.paid` → ledger `payout` entry `[founder_payable −net, provider_clearing +net]`, payout `paid`, release `paid_out`;
    - `payout.failed` after `sent` → one automatic resend with a new key, then an Admin request;
    - an unknown payout → `ignored`.
- Event handlers: `milestone.approved` → `request_release`; `payout_account.activated` and `user.status_changed` (to `active`) → `resume_founder`.
- API:
  - `GET /api/v1/payouts` (`payouts_list`, the signed-in user's payouts);
  - `GET /api/v1/admin/payouts?status=` (`admin_payouts_list`, `HasAdminPermission("payouts")`);
  - the milestone item gains `release {id, gross_minor, fee_minor, net_minor, status, waiting_reason, payout_status} | null` (`normal_releases()` loads them in one query).
- PLAT and FUND: catalogue `payout.failed` (in-app + email, mandatory; pinned test updated); beat entry `milestones-process-pending-releases` (pinned beat test updated); fake `fake_payments.simulate_payout_failed(payout_id, failure_code="account_closed")` returns the money to the connected account and sends `payout.failed`. Django admin: `Release` and `Payout` read-only.

## As built: MILE-F06 (milestone reminders and overdue flags)

- `milestones/reminders.py`:
  - `process(now=None) -> {checked, due_sent, overdue_sent, errors}`:
    - `candidates(now)` is one query; then one transaction per milestone, `select_for_update(skip_locked=True, of=("self",))`.
    - Errors are counted and logged; the run logs INFO `milestones.reminders`.
  - Due reminder: contract ACTIVE, milestone `pending|rejected`, `due_reminded_at` null, `due_at − 3 days <= now < due_at` → `milestone.due` to the founder (dedupe `milestone.due:<id>`), `due_reminded_at = now`.
  - Overdue: contract ACTIVE or DISPUTED, status not `released|refunded`, `now > due_at`, `overdue_flagged_at` null → `overdue_flagged_at = now`, audit `milestone.overdue`, event `milestone.overdue {contract_id, milestone_id, seq}` and `milestone.overdue` to both parties (dedupe `milestone.overdue:<id>:<due_at>:<user>`).
    - The text depends on the status: not delivered; delivered late with the investor's decision pending (`submitted`/`approved`); or with an Admin's (`escalated`).
  - `has_overdue_milestone(contract)`: one `EXISTS` on `(contract, due_at, status)`.
  - `reset_for_new_due(milestone) -> fields`, for F10's extension: clears both timestamps so the new date is reminded and flagged again.
- CNTR hook (MILE-A15):
  - `contracts.register_detail_field(name, fn, field)`, backed by `contracts/detail_fields.py`.
  - `ContractDetailSerializer.get_fields()` adds `field()` for OpenAPI, and `to_representation` adds `fn(contract)`.
  - The list serializer is unchanged; MILE registers `has_overdue_milestone` (boolean) in `ready()`.
  - No CNTR test pins the detail schema.
- Beat `milestones-process-reminders` (hourly at :05; pinned beat test updated) and `manage.py process_milestone_reminders [--now ISO]` → `checked=… due_sent=… overdue_sent=… errors=…`.

## As built: MILE-F07 (contract completion)

- `StatementSnapshot` (migration `0005_statement_snapshot`):
  - fields: `contract` one-to-one (PROTECT), `data` JSON, `generated_at`;
  - `save()` refuses any change once `data` is non-empty, so only F08's single back-fill of `{}` is possible;
  - read-only Django admin.
- `milestones/completion.py`: `evaluate(contract_id, *, now=None) -> str`, in one transaction with the contract locked.
  - Checks, in this order, each returning its result:
    - not ACTIVE (or missing) → `not_active`;
    - `on_hold`;
    - `dispute_open`;
    - `no_milestones`;
    - any milestone not `released|refunded` → `milestones_open` (`partially_released` never counts until F10);
    - `term_end_date` empty or not reached → `term_not_ended`;
    - `held.balance != 0` → `held_balance_nonzero`, with `transfer.failed` to `monitoring` admins (dedupe `completion_balance:<contract>:<balance>`) and ERROR `milestones.completion_balance_nonzero`.
  - Otherwise: CNTR `completed` (`all_milestones_released=True`, actor `system:milestones`; a CNTR `term_not_ended` refusal is returned as such), the snapshot (`data={}`; since F08 `statements.build(contract)`), audit `contract.completed_by_milestones` → `completed`.
  - `candidates()`: ACTIVE contracts with milestones and none open, one query.
  - `evaluate_all()` → counts per result, plus `errors`.
- Triggers:
  - `release.completed` handler → `evaluate`;
  - beat `milestones-evaluate-completions` daily 00:30 UTC (pinned beat test updated);
  - `manage.py evaluate_completions` → e.g. `completed=1`.
- MILE sends no completion notification (CNTR's transition does); FUND closes the held payment on COMPLETED.

## As built: MILE-F08 (contract statement)

- `milestones/statements.py`. Every number is a sum over ledger postings of the contract (effective kinds, so a reversal counts under the kind it reverses):
  - `totals(contract)` (≤ 6 queries):
    - `funded_minor` = `held_payments` `payment_in` + `return_reversal`;
    - `held_balance_minor` = `held.balance`;
    - `released_gross_minor` = − `held_payments` `release`;
    - `fees` = `fees.collected` (object of three);
    - `paid_out_minor` = − `founder_payable` `payout`;
    - `refunded_minor` = − `held_payments` `refund`;
    - `distributions_minor` = `distribution_clearing` `distribution_in` (0 until DIST).
  - If `funded − released − refunded ≠ held_balance`, it logs ERROR `milestones.statement_mismatch` and does not raise.
  - `entries(contract)`: ledger entries, newest first, with their `held_payments`/`founder_payable` postings and a release's milestone number (one query plus one prefetch). `entry_row(entry)` → `{entry_id, kind, created_at, amount_minor, ref_type, ref_id, label}`:
    - `amount_minor`: the effect on the held payment (on `founder_payable` for a payout);
    - `label`: fixed per kind (`Investor payment`, `Payment returned`, `Milestone N release`, `Refund`, `Payout to founder`, `Reversal`, …).
  - `build(contract, *, include_entries=False)` → JSON-ready dict.
  - `final_totals(contract)` → the snapshot's totals and `generated_at`. An empty snapshot is back-filled once, with the row locked.
- `GET /api/v1/contracts/{id}/statement?cursor=&limit=` (`contracts_statement`, `GlobalUserThrottle`):
  - access: the parties, and admins with `contracts` or `monitoring`; others 404;
  - `entries` uses the platform cursor pagination (20, max 100);
  - COMPLETED with a snapshot → totals from the snapshot and `final: true` (entries still live);
  - the founder sees `fees.investor_minor` and `fees.investor_refunded_minor` as null;
  - OpenAPI example `milestone_1_released_and_paid_out` ($100,000.00).
  - Pinned CNTR path list updated.
- F07's completion now freezes `statements.build(contract)` into the snapshot.

## As built: MILE-F10 (milestone and release dispute subjects and outcomes)

- Models (migration `0006_dispute_outcomes`):
  - `Milestone.refunded_amount_minor` (deviation, see below), with the check `refunded ≤ release − released`;
  - `Milestone.unreleased_minor` = release − released − refunded;
  - `Milestone.settle_status()`: nothing left → `released` (or `refunded` once any part was refunded), a rest left → `partially_released`. F05's `post_release` now uses it too;
  - `MilestoneExtension(milestone, old_due_at, new_due_at, dispute_id, created_by)`;
  - `OutcomeApplication(dispute_id unique, milestone, release, outcome, result, applied_by)`, written last;
  - both have read-only Django admins.
- `milestones/dispute_subjects.py`, registered in `MilestonesConfig.ready()`:
  - `milestone` subject:
    - `resolve`: the parties only, else `None` → 404. Frozen amount = `unreleased_minor`.
    - Window: open while `escalated`, or for 14 days after `decided_at` when the status is approved/rejected/released/partially_released.
    - `freeze`: audit `milestone.disputed`; CNTR's DISPUTED already stops normal releases.
  - `release` subject:
    - `resolve`: normal releases that are not pending or reversed. Frozen amount = `net_minor`, or 0 once the payout is sent/paid.
    - Window: 14 days from `created_at`.
    - `freeze`: a pending/failed payout gets `waiting_reason=release_dispute_open`; audit `release.disputed`.
  - Payout blocker `release_dispute_blocker`: an open `release` dispute on the release, unless its `OutcomeApplication` is `full_release`/`continue`.
- `milestones/outcomes.py`, `apply_outcome(milestone, outcome, amounts, dispute, actor=None)`. It is exported as `milestones.apply_outcome` and must be called outside a transaction.
  - Order of checks: an existing application → returned unchanged; dispute not `applying` → 409 `dispute_not_applying`; subject or outcome unknown, or a milestone-only outcome on a release → 422 `outcome_not_supported`; wrong milestone or contract → 422 `dispute_subject_mismatch`.
  - Milestone subject:
    - `full_release` / `partial_release`: F05 `request_release(..., dispute_id=...)`. A partial needs 0 < n < rest (else 422 `invalid_amount`). A release still pending → 409 `release_waiting`.
    - `refund`: FUND `refund_amount(..., "dispute_decision", idempotency_key="dispute:<id>:refund")` of `refund_minor` (default: the rest), under the milestone lock; `refunded_amount_minor += n`.
    - `extension`: `MilestoneExtension`, new `due_at`, reminders reset, rejected/escalated → `pending`. Needs a future `new_due_at` (else 400).
  - Release subject:
    - `full_release` / `continue`: the payout is sent (or the transfer finished) after the application is written.
    - `refund`:
      - Refused with 422 `release_already_paid_out` when the payout is sent/paid.
      - Otherwise the release becomes `reversed` and the payout `reversed` (this stops F05).
      - Provider steps: `reverse_transfer` of the net (`dispute:<id>:reverse-transfer`), then `move_to_financial_account` of the fee (`dispute:<id>:reverse-fee`).
      - Then `ledger.reverse` of the release entry (`dispute:<id>:reverse`), the milestone moves released → refunded, and FUND refunds the gross.
  - `continue` / `terminate` on a milestone: recorded only.
  - Audit `milestone.outcome_applied {dispute_id, outcome, amounts}`.
  - A failed provider step:
    - counts on `Release.attempts`/`last_error`;
    - the first failure schedules task `milestones.apply_outcome` after `MONEY_RETRY_DELAY_SECONDS`;
    - the second opens `MoneyRetryRequest(kind="dispute_apply", ref_type="dispute")`, whose registered executor reruns the dispute's stored decision;
    - the call raises 503 `outcome_pending`.
- Payments: `PaymentProvider.reverse_transfer(transfer_id, amount_minor, to_financial_account_id, idempotency_key)`.
  - The fake moves money from the connected account back to the financial account: `failed`/`insufficient_funds` once paid out, `exceeds_transfer` above what was sent.
  - The fake's transfers now store `destination` and `reversed_minor`. There is no real adapter yet.
- F02: `SUBMITTABLE` adds `partially_released`.
- CNTR tests that assumed `milestone` was unregistered now pop it from their copied registry, or use `purchase`.

## As built: MILE-F11 (payout account changes and release hold)

- Models (migration `0007_payout_account_changes`):
  - `PayoutAccount.last_link_at`, set by every `start_onboarding`.
  - `PayoutAccountChange`:
    - fields: `user`, `payout_account`, `old_account_ref`, `new_account_ref`, `changed_at`, `release_hold_until`, `notified_investors`, `source` (`provider_event` / `founder_edit`), `released_notified_at`;
    - unique per `(payout_account, new_account_ref)`, index `(user, release_hold_until)`;
    - read-only Django admin.
- `milestones/holds.py`:
  - `record_change(...)` is the subscriber of `payout_account.bank_changed` and is idempotent.
    - The hold is `payout_change_hold_hours` from now.
    - `source` is `founder_edit` when `last_link_at` is within 60 minutes, else `provider_event`.
    - Investors on the founder's `COMMITTED` contracts get `payout_account.changed`, one per investor, with no bank data.
    - The founder gets `payout.held`.
    - Audit `payout_account.changed {change_id, payout_account_id, hold_until}`.
    - With 0 hours, `release_hold_until = changed_at`: there is no hold and no `payout.held`, but investors are still told.
  - `active_hold_until(user_id)`: the latest `release_hold_until` still in the future (one indexed query).
  - `release_blocker` (F05 `register_release_blocker`) and `payout_blocker` (`payouts.register_blocker`), both `payout_account_change_hold`. A release stays `pending` with nothing posted.
  - `notify_ended(now)` runs first in the 15-minute sweep. Once a change's hold is over and no later change still holds the founder, it sends `payout.released` once per change (`released_notified_at`, dedupe `payout.released:<change>`).
- API:
  - `GET /payouts/account` → `hold_until`.
  - Milestone rows (`GET /contracts/{id}/milestones` and the milestone responses) → `payout_hold_until`.

## As built: test README and module pipeline checks (2026-12-11)
- Tests: `milestones/tests/test_*.py` hold MILE-T01 … T73 (80 tests); `test_mile_pipeline.py` holds P01 … P09. P10 is the whole backend suite.
- Fixes from the test run:
  - F03: the admin 403 examples in the OpenAPI schema now say `forbidden_role`, as `HasAdminPermission` answers.
  - F03: an admin decision's reason now reaches its audit row.
  - F05: `payouts.send` resets `attempts` only on the payout's first send. A second bank refusal now ends at `failed` with an Admin request.
  - F06: the due reminder's dedupe key includes `due_at`, so an F10 extension reminds once more.
- Known behaviour, not changed: when sweeps race on the same posted release, more than one may call the provider. Every call carries the release's own idempotency key, so the money moves once (P04).

## Deviations from `module.md` (by design)

- `Release` gains `waiting_reason`, `dispute_id`, `transfer_ref`, `fee_move_ref`, `attempts`, `last_error`, and the statuses `transferred` and `reversed`; one milestone can have more than one release (a partial release plus a later dispute release), so "unique `Release.milestone`" becomes a partial unique constraint on `(milestone)` where `dispute_id IS NULL` (exactly one normal release per milestone) plus unique `(milestone, dispute_id)`.
- `Payout` gains `waiting_reason` and `attempts`; status `paid` is added (provider confirmed), `sent` means the provider accepted it.
- `Milestone` gains `due_reminded_at`; `PayoutAccount` gains `bank_last4` and `external_account_ref`.
- New tables `MilestoneExtension`, `StatementSnapshot`, `OutcomeApplication` (MILE-A1).
- F04's onboarding links use the existing `FRONTEND_BASE_URL` setting; the PLAT `WEB_ORIGIN` named in the F04 prompt does not exist.
- `Payout` gains `key_version` (like `Release`): its `idempotency_key` stays `payout:<release id>` and the provider key is that plus `#r<n>` after a definite failure, so `attempts` can restart at 0 after an accepted send without ever reusing a key.
- `post_release` marks a normal release `failed` only when the contract is COMPLETED or TERMINATED; a DISPUTED contract (not ACTIVE either) keeps it `pending` with `not_authorized:…` so the release can post once the dispute ends.
- Statement `fees` is an object `{investor_minor, founder_minor, investor_refunded_minor}` taken from `fees.collected` instead of one number (F08).
- `Milestone.refunded_amount_minor` is added (F10). Without it, a partial dispute refund would still count as unreleased and a later approval would release the refunded money again.
- `PayoutAccountChange.released_notified_at` is added (F11), so each change's `payout.released` is sent once and the sweep does not rescan old changes.

## MILE-F09 as built (web)

Code: `apps/web/src/features/milestones/`. No backend change was needed.

| Route | Who | What |
|---|---|---|
| `/contracts/:id` (`?tab=milestones` scrolls to it) | parties, admins (read only) | Milestones section (status, fee, net, evidence, decisions, hold banner) and Statement section, once the contract is signed. Before that the agreed milestones are listed from the terms. |
| `/milestones` | founder, investor | Milestones of all signed contracts, what needs you first |
| `/settings/payouts` | founder | Payout account setup, hold banner and payouts; the provider returns here with `?result=return` or `refresh` |
| `/admin/milestones`, `/admin/milestones/escalated` | admin with `contracts` | Escalated milestones and the decision (the second path is the one in the alert) |

- Every POST sends an `Idempotency-Key`. It is reused only when the same request is repeated after a lost connection.
- The milestone API sends no live event, so an approved milestone is polled every 5 s until its release finishes or waits for something.
- **Not included:** raising a dispute on one milestone or release (`milestone` and `release` subjects). The web dispute form still covers the whole contract; ADMN-F20 owns the user dispute screens.

## Changed later by DIST-F06
- Payout onboarding is open to investors (account kind `investor`); both `/payouts` account views allow founder and investor. An investor's bank change starts the same hold but notifies only that investor.
- `Payout` has `source` (`release|distribution|seller_earning`, default `release`) and `source_id`, unique together when set (migration `0008_payout_source`). `payouts.ensure_for_source(...)` creates one for money already transferred from the platform balance.
- Only `release` payouts post a ledger entry on `payout.paid`; for the others the ledger closed at the transfer.
- A suspended non-founder's payout waits with `account_suspended`.
