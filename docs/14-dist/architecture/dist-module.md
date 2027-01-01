# DIST module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. DIST-F08 is the web part.

## Test pattern for this module
As in MILE, feature files do **not** ask for new automated tests (A-33). Each ends with a "Done when" checklist. After DIST-F07 the Implementer receives `tests/README.md`, which writes and runs every DIST test. Then `dist.module.prompt.md` runs the pipeline checks.

## Rules from the spec that shape this module

| Rule | What it means here |
|---|---|
| One formula per instrument (§8 M8.6, D-11 open) | Equity: `max(0, net − losses) × ratio × equity_pct`. Revenue share: `revenue × profit_share_pct`. SAFE and notes: nothing before conversion. |
| Exact money | Decimal until the last step, then cents by largest remainder. Σ allocations = distribution total. |
| Held payment, not escrow (`[PAY]`) | The words "escrow" and "custody" never appear in strings, OpenAPI text or logs. |
| One automatic retry (A-23, D-17) | Then an Admin confirms through `MoneyRetryRequest`. |
| Flags hold everyone, a challenge holds one (A-26) | See F04. |
| REL-2 | Completion, contract transitions and the completion event commit together. |

## Module assumptions (DIST-A1 …)
They refine `module.md` where it differs from the code. Rows marked **(owner)** should be confirmed by the project owner.

| ID | Assumption | Why |
|---|---|---|
| DIST-A1 | One app `crowdraise.distributions`. `Distribution`, `DistributionAllocation`, their field names and paid status `sent` are fixed. | `dashboards/readers.py` already reads them. |
| DIST-A2 | Admin P&L decisions and holds use the `payouts` area; reconciliation uses `monitoring`. | Existing admin areas. |
| DIST-A3 | A contract is entitled only if its **signed** terms give it a distribution: revenue share always; equity only when it has both `distribution_frequency` and `distribution_ratio_pct`. F01 makes those optional equity terms. **(owner)** | Only revenue share could have them until now. The platform must not invent a payment the parties didn't sign. |
| DIST-A4 | A P&L report has a `frequency`. Reports, uniqueness and carried losses are per (startup, frequency, currency). | One startup can have contracts with different frequencies; a shared loss balance would be used twice. |
| DIST-A5 | The due date is period end + 15 days; reminders go out 7 days and 1 day before it. | Module rule 3 read as "before (period end + 15 days)". |
| DIST-A6 | Decimals travel as strings; JSON floats are refused. | Exactness. |
| DIST-A7 | SAFE mode takes `pre_money_shares`, required with a cap. | A cap price cannot be computed from the inputs `module.md` lists. |
| DIST-A8 | Each equity contract uses its own ratio. The total is the sum of the exact amounts, rounded once. | Ratios are per contract. |
| DIST-A9 | `PayoutHold` lives in DIST for all scopes. MILE asks through `register_blocker`; MKT asks `active_for`. | ADMN reviews one list. |
| DIST-A10 | Extra allocation status `cancelled` (corrected to 0). | Otherwise a zero transfer would be needed. |
| DIST-A11 | A challenge creates a hold, not a `Dispute`. The `payout` dispute subject exists separately and doesn't freeze the contract. | Module rule 11 names both. |
| DIST-A12 | Investors see "Under review" for a hold, never flag codes. | The figures belong to the founder. |
| DIST-A13 | Webhook kind `distribution`; unmatched money goes through FUND's `payment.event_unapplied`. | One place for unmatched payments. |
| DIST-A14 | One `distribution_in` entry per allocation, each with its contract id. | A journal entry has one `contract_id` and MILE's statement groups by it. |
| DIST-A15 | Lowering an allocation after funding refunds the difference to the founder (`DistributionRefund`). | The founder paid too much; the platform keeps nothing. |
| DIST-A16 | `retries.register_executor(kind, fn, ref_types=…)` dispatches by ref type; without `ref_types` it works as before. | One executor per kind would let DIST overwrite FUND's and MILE's. |
| DIST-A25 | FUND's refund webhook passes unknown refunds to registered owners. | FUND owns the `refund.` prefix; registering it again would replace FUND's handler. |
| DIST-A17 | New provider methods `transfer_from_platform` and `platform_balance`. | The existing transfer needs a financial account; distribution money is on the platform balance. |
| DIST-A18 | MILE's `Payout` gets `source` and `source_id`. Only `release` payouts post to the ledger when paid. | For distributions the ledger already closed at the transfer (module rule 5). |
| DIST-A19 | `pending` allocations (no payout account) keep a distribution `executing`; `held` and `cancelled` do not block completion. | Module rules 6 and 7. |
| DIST-A20 | Contracts not ACTIVE at send time get no transition, only an audit row. | `distribution_completed` is legal only from ACTIVE. |
| DIST-A21 | Investors onboard through MILE's endpoints with account kind `investor`. | F06 rule. |
| DIST-A22 | Reconciliation compares expected balances that include steps in progress. | Ledger entries come before provider calls. |
| DIST-A23 | Movements younger than 15 minutes are skipped until the next day. | Avoids false alarms. |
| DIST-A24 | The founder pays the processing cost on top of the distribution, as investors do when funding. **(owner)** | Otherwise the platform balance would be short by the cost and the last transfer would fail. |

## Choices made while building (please confirm)
| ID | Choice | Why |
|---|---|---|
| B1 | Admins with the `payouts` permission can read P&L reports. | They decide them and the holds. |
| B2 | A loss is carried only from a period in which some distribution contract had been active by its end. | Otherwise losses from before any contract would cut investors' payments. |
| B3 | An ACH return after a refund to the founder is treated like one after a transfer: hold and alert, no reversal. | Money has already left the platform. |
| B4 | `approve` answers 200 `approved` without a link when the provider is down; `funding-link` retries. | The approval itself succeeded. |
| B5 | A transfer is claimed per allocation (`transfer_started_at`), not with one lock per distribution. | The claim alone prevents a second transfer. |
| B6 | A distribution whose allocations are all held completes. Releasing a hold pays it and moves that contract. | F06: held allocations do not block completion. |
| B7 | Reconciliation expects each processor fee from the provider's price table, not the webhook's `fee_minor`. | The fee is not stored. A real adapter should store it. |
| B8 | The platform balance is skipped when anything moved in the last 15 minutes. | A busy platform could be skipped many nights; revisit before launch. |

## Open questions for the project owner

| ID | Question | Built until answered |
|---|---|---|
| DIST-Q1 | Should equity contracts without signed distribution terms pay distributions by default? Do the lawyer-approved equity templates have a place for the two new terms? | No distribution (A3). |
| DIST-Q2 | Should a contract that became active mid-period get a part share? | Full period, no proration. |
| DIST-Q3 | D-11: is the equity formula with a distribution ratio final? A-13 describes it without one. | With the ratio, as in §8 M8.6 and module rule 12. |
| DIST-Q4 | Who bears the loss when a founder's ACH is returned after investors were paid? | Admin alert, manual recovery. |
| DIST-Q5 | Is paying from a connected balance needed? | ACH only. |

## What DIST uses from other modules

| Used | From | By |
|---|---|---|
| `require_clean`, access rules, outbox, `notify`, `audit`, `@idempotent` | PLAT | all |
| `Contract.terms_snapshot`, `ContractTransition`, `transition`, dispute registry | CNTR | F01, F03, F04, F06 |
| `ledger.*`, provider, webhook registry, `retries`, `unmatched`, `alerts`, `gate` | FUND | F05–F07 |
| `PayoutAccount`, `Payout`, `blockers`, `statements` | MILE | F04–F07 |

If a name differs when you build, adapt the call site and record it in your report. If something does not exist at all, stop and report.

## Component diagram

```mermaid
flowchart TB
  subgraph EARLIER["Built earlier"]
    PLAT[PLAT files, events, audit, notify]
    CNTR[CNTR transitions, disputes registry]
    FUND[FUND ledger, provider, webhooks, retries]
    MILE[MILE payout accounts, payouts, statement]
    DASH[DASH readers]
  end
  subgraph DIST["crowdraise.distributions"]
    F01[F01 P&L reports + reminders ✅ built]
    F02[F02 calculator ✅ built]
    F03[F03 computation ✅ built]
    F04[F04 checks, challenges, holds ✅ built]
    F05[F05 approval + funding ✅ built]
    F06[F06 batch + completion ✅ built]
    F07[F07 reconciliation ✅ built]
  end
  WEB[F08 web screens ✅ built]
  ADMN[ADMN hold review, money retries]
  PLAT --> F01
  F01 -- pnl.accepted --> F03
  F02 --> F03
  F03 --> F04
  F04 -- payout subject --> CNTR
  F04 -- payout blocker --> MILE
  F04 --> F05
  F05 -- payment request, distribution_in --> FUND
  F05 -- distribution.funded --> F06
  F06 -- transfer_from_platform, transfer_out --> FUND
  F06 -- bank payout --> MILE
  F06 -- distribution_completed --> CNTR
  F06 -- distribution.completed --> DASH
  F06 --> F07
  ADMN -. release / correct .-> F04
  WEB -- REST --> F01
  WEB -- REST --> F02
  WEB -- REST --> F04
  WEB -- REST --> F05
  WEB -- REST --> F07
```

## Data model

```mermaid
erDiagram
  STARTUP ||--o{ PNL_REPORT : reports
  PNL_REPORT ||--o| DISTRIBUTION : computes
  PNL_REPORT ||--o| LOSS_ENTRY : "moved carry by"
  STARTUP ||--o{ LOSS_CARRY_FORWARD : "per frequency"
  DISTRIBUTION ||--o{ DISTRIBUTION_ALLOCATION : allocates
  CONTRACT ||--o{ DISTRIBUTION_ALLOCATION : entitles
  DISTRIBUTION_ALLOCATION ||--o{ PAYOUT_HOLD : "held by"
  DISTRIBUTION ||--o{ DISTRIBUTION_REFUND : "returned to founder"
  DISTRIBUTION_ALLOCATION ||--o| PAYOUT : "bank payout (source=distribution)"
  PNL_REPORT {
    uuid id PK
    string frequency "monthly|quarterly|annually"
    date period_start
    date period_end
    bigint revenue_minor
    bigint expenses_minor
    bigint net_profit_minor
    json flags
    string status "submitted|accepted|rejected"
  }
  DISTRIBUTION {
    uuid id PK
    bigint distributable_minor
    json workings
    string status "computed|approved|funding|executing|completed|partially_failed|cancelled"
    datetime completed_at
  }
  DISTRIBUTION_ALLOCATION {
    uuid id PK
    decimal exact_amount
    bigint amount_minor
    string status "pending|held|sent|failed|cancelled"
    string waiting_reason
    string transfer_ref
  }
  PAYOUT_HOLD {
    uuid id PK
    string scope
    uuid target_id
    string source
    string status "active|released|corrected"
  }
  RECONCILIATION_RUN {
    uuid id PK
    date run_date
    string status "ok|mismatches"
    json mismatches
    int checked
    int skipped
    string trigger "beat|command"
    datetime finished_at
  }
```

## Ledger entries

| Moment | Kind | Lines (one entry per allocation) |
|---|---|---|
| Founder's payment verified | `distribution_in` | `provider_clearing −x`, `distribution_clearing(distribution) +x` |
| Processing cost paid by the founder | `distribution_in` | one entry per payment, no contract id: `provider_clearing −cost`, `processing_costs +cost` |
| Transfer to investor | `transfer_out` | `distribution_clearing(distribution) −x`, `provider_clearing +x` |
| Correction after funding | `refund` | `distribution_clearing(distribution) −d`, `provider_clearing +d` |
| ACH return before transfers | `reversal` | the reverse of `distribution_in` (also counted by the contract statement) |

## Events, beat tasks and settings

| Item | Feature |
|---|---|
| Events `pnl.submitted`, `pnl.accepted` | F01 |
| Event `distribution.computed` | F03 |
| Events `payout.held`, `payout.released`, `payout.corrected` | F04 |
| Event `distribution.funded` | F05 |
| Event `distribution.completed` | F06 |
| Event `reconciliation.mismatch` | F07 |
| New notification types `pnl.rejected` (F01), `distribution.computed` (F03), `distribution.funding_reminder` (F05), `payout_account.needed` (F06), `reconciliation.mismatch` (F07) | as named |
| Beat `distributions.process_pnl_reminders` hourly; `distributions.funding_reminders` daily; `distributions.run_pending` 06:00 UTC; `distributions.reconcile` 02:00 UTC | F01, F05, F06, F07 |
| Settings `PNL_ADMIN_REVIEW`, `PNL_GRACE_DAYS`, `PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR` | F01, F04 |

## As built

Code: `apps/core/crowdraise/distributions/`.

| File | What it does |
|---|---|
| `periods.py` | Whole calendar months, quarters and years |
| `calculator.py` | All exact arithmetic (F02); pure functions, used by real distributions and by the public calculator |
| `entitlements.py` | Which contracts share in a startup's result, read from the signed terms |
| `reports.py`, `checks.py`, `reminders.py` | P&L reports, their consistency checks and reminders (F01, F04) |
| `services.py` | Computes a distribution and moves the carried loss (F03) |
| `payout_holds.py`, `challenges.py` | Holds, investor challenges and the `payout` dispute subject (F04) |
| `funding.py`, `refunds.py` | Approval, the founder's bank payment, returns, refunds of corrections (F05) |
| `batch.py`, `completion.py` | Transfers, the one automatic retry, completion (F06) |
| `reconcile.py` | Nightly comparison with the provider; command `manage.py reconcile` (F07) |
| `api/rows.py` | The only place that decides which figures each viewer sees |

### Changes to earlier modules
- **NEGO** `deals/terms.py`: equity terms may include `distribution_frequency` and `distribution_ratio_pct` (both optional).
- **FUND**: `retries.register_executor(..., ref_types=)` and `register_error_reader`; `refunds.register_refund_owner`; the provider has `transfer_from_platform` and `platform_balance`; `PaymentEvent.fee_minor` (`payments/0002`).
- **MILE**: `Payout.source` and `source_id` (`milestones/0008`), `ensure_for_source`; investors may set up a payout account; a suspended person's payouts wait (`account_suspended`); the statement counts distributions; payout rows return `source` and `distribution_id`.
- **PLAT**: five notification types; `reconciliation.mismatch` cannot be switched off.

### Deviations and details
- Reconciliation always compares the platform balance. Only a *difference* with money moving in the last 15 minutes is skipped, because on a busy day the balance is never still.
- An amount can be challenged while its payment is `pending`. A `failed` payment already waits for an Admin.
- A provider answer that never arrived is repeated with the same key; a definite refusal gets a new one (`#r2`).
- The calculator takes the names from `module.md` (`pre_money_valuation`, `investment_amount`, …) and answers with every value in between.

### Known limits
- Only the fake payment provider exists, so nothing here has run against Stripe.
- ADMN has no screens yet for holds (release, correct) or for confirming a money retry. Both work as Python services.
- With `FUND_PASS_THROUGH_PROCESSING_COSTS=false` the cost is not posted to the ledger, so reconciliation would show it as a difference.
- DIST-A3, A24 and DIST-Q1 to Q5 still need an answer from the project owner.

## DIST-F08 as built (web)

Code: `apps/web/src/features/distributions/`.

| Route | Who | What |
|---|---|---|
| `/startups/:id/pnl` | founder | Send a report (period, amounts, notes, file) and see earlier ones with their flags |
| `/distributions` | founder, investor, admin | List; an investor sees only their own share |
| `/distributions/:id` | founder, investor, admin | Workings and every payment for the founder, with approve and pay; the investor's own payment, with "Question this amount" |
| `/tools/equity-calculator` | founder, investor, admin | New investment, SAFE conversion, ownership table and profit sharing, with every step; linked from the deal room and the menu |
| `/admin/reconciliation` | admin with `monitoring` | Nightly runs and their differences |

`/settings/payouts` is open to investors. Demo mode has data for all of these.

Checked on 2026-12-31: the whole web suite, and every route above in Chrome on demo data, at desktop and phone width. Not yet checked in a browser against the real API.

- Amounts are read from text straight into cents, without floating-point numbers.
- **Not included:** the landing page tile, because the web app has no landing page (`/` goes to the workspace); the Admin's accept or reject of a report (`PNL_ADMIN_REVIEW`, off by default), which only has an API; a formal `payout` dispute, which only has an API.
