# MKT module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. MKT-F11 and MKT-F12 (web screens) are built by the frontend engineer and shown for context only.

## Test pattern for this module
Feature files do **not** ask for new automated tests (A-33). After MKT-F13 the Implementer receives `tests/README.md`, which writes and runs every MKT test. Then `mkt.module.prompt.md` runs the pipeline checks.

## Rules from the spec that shape this module

| Rule | What it means here |
|---|---|
| No uploaded code is executed (§8 M12.1) | Hosted agents are prompts plus a fixed tool list, run by the AI service. |
| Payment proof is the webhook | No access, credit or earning exists before it. |
| 10% platform fee, half up (A-09, rule 15) | On the price and on each per-run fee. |
| Only successful runs are charged | Reserve before queueing, capture on success. |
| Pilot switch (`CHARGING_ENABLED=false`) | Free purchases and runs with quotas. The switch affects new purchases and runs only. |
| One automatic retry (A-23) | Then an Admin confirms through `MoneyRetryRequest`. |

## Module assumptions (MKT-A1 …)
Rows marked **(owner)** should be confirmed by the project owner.

| ID | Assumption | Why |
|---|---|---|
| MKT-A1 | One app `crowdraise.marketplace`. | `02-implementer-instructions.md` §4. |
| MKT-A2 | `AgentListingVersion` stores immutable snapshots; `AgentListing.published_version` is what buyers see. | Rule 1 keeps the old version on sale during re-review; a counter alone cannot. |
| MKT-A3 | Sellers choose the model as `standard` or `fast`. The AI service maps these to its tiers. | Model names change; listings should not. |
| MKT-A4 | `reinstate` is an extra Admin decision. | Otherwise a suspension could not be undone. |
| MKT-A5 | A paid listing costs at least 5.00. **(owner)** | Below that, card costs can exceed the 10% fee. |
| MKT-A6 | Any active role may buy; country and state rules apply, accreditation doesn't. | A purchase is not an investment. |
| MKT-A7 | Extra purchase status `expired` for checkouts unpaid after 7 days. | Otherwise they block a new purchase forever. |
| MKT-A8 | The buyer pays the listed price. The platform absorbs the processing cost, in a second entry. **(owner)** | Rule 4 posts exactly x; the cost must still reach the ledger for DIST-F07. |
| MKT-A9 | A lost card dispute or ACH return reverses the purchase and ends access. | Not in the spec. |
| MKT-A10 | One active purchase per buyer, listing and startup. | Prevents double payment. |
| MKT-A11 | Payment kinds `marketplace_purchase` and `marketplace_credit`. | One webhook handler per kind. |
| MKT-A12 | Buyers download the version they bought, or the newest one with `?version=latest`. **(owner)** | The spec doesn't say whether updates are included. |
| MKT-A13 | New ledger entry kinds `credit_topup` and `credit_spend`. | The existing kinds don't describe credits. |
| MKT-A14 | Balances come from postings; `CreditAccount` is only a row to lock. | Acceptance criterion "balances equal postings". |
| MKT-A15 | Credits are reserved, then captured or cancelled. | Two queued runs must not spend the same money. |
| MKT-A16 | PoC prices are settings per kind, default 1.00 each. **(owner)** | POC counts "credits", not money. |
| MKT-A17 | The runner is a structured step loop, up to 6 steps and 4 tool calls. | The gateway has no native tool calling. |
| MKT-A18 | The draft tools return text and never send anything. | Rule 2. |
| MKT-A19 | Failed runs count towards caps but are not charged. | They use AI budget. |
| MKT-A20 | A run uses the purchased version. | Same reason as A2. |
| MKT-A21 | Pilot quota: 100 runs per user and month, beside the daily cap. | Rule 11. |
| MKT-A22 | A refund leaves the review visible. | The spec is silent. |
| MKT-A23 | Sellers onboard through MILE's endpoints with account kind `seller`. | F09. |
| MKT-A24 | Bank payouts use `Payout.source="seller_earning"`. `module.md` says `marketplace`. | DIST-A18 fixed the name. |
| MKT-A25 | Transfers use `transfer_from_platform`; retries dispatch by ref type `seller_payout`, `marketplace_refund`. | Defined in DIST-F05 and F06. |
| MKT-A26 | Payouts run on Monday at 07:00 UTC. | The spec says weekly. |
| MKT-A27 | Access ends before the refund is sent. | Stops a download during the refund. |
| MKT-A28 | The platform returns its 10% fee on a refund. | The buyer gets the full price; "reverse postings". |
| MKT-A29 | Only the buyer can raise a purchase dispute. | The seller has nothing to dispute with the buyer. |
| MKT-A30 | F13 opens `POST /disputes` to every active role for subject `purchase` only. | Engineers can be buyers; today they get 403. |
| MKT-A31 | Dispute outcomes for purchases are `refund` and `continue`. | From the existing outcome list. |
| MKT-A32 | A pending refund raises `OutcomePending`, like MILE. | One contract for ADMN-F08. |

## Open questions for the project owner

| ID | Question | Built until answered |
|---|---|---|
| MKT-Q1 | Rule 15 allows PayPal, but the provider interface has only card and ACH. Is PayPal needed at launch? | Card and ACH. |
| MKT-Q2 | What should one PoC generation and one AI edit cost? | 1.00 each. |
| MKT-Q3 | Should buyers keep downloading a suspended listing? | Yes, unless the file is marked infected. |
| MKT-Q4 | Are unused credits refundable? | No. |
| MKT-Q5 | Are the minimum price (A5) and absorbed card costs (A8) acceptable? | As written. |

## What MKT uses from other modules

| Used | From | By |
|---|---|---|
| Files, jobs, notifications, AI gateway and budget | PLAT | F01, F05, F07 |
| Engineer role, eligibility | AUTH, ONBD | F01, F04 |
| Provider, webhooks, ledger, retries | FUND | F04, F06, F09, F10 |
| `PayoutAccount`, `Payout` | MILE | F09 |
| `transfer_from_platform`, ref-type retries, `Payout.source`, `payout_holds` | DIST | F09, F10, F13 |
| Dispute registry | CNTR | F13 |
| Credit spender slot | POC | F06 |

If a name differs when you build, adapt the call site and record it in your report. If something does not exist at all, stop and report.

## Component diagram

```mermaid
flowchart TB
  subgraph EARLIER["Built earlier"]
    PLAT[PLAT files, jobs, AI gateway]
    FUND[FUND provider, webhooks, ledger, retries]
    MILE[MILE payout accounts]
    DIST[DIST platform transfers, holds]
    CNTR[CNTR disputes registry]
    POC[POC credit slot]
  end
  subgraph MKT["crowdraise.marketplace"]
    F01[F01 seller listings ✅ built]
    F02[F02 admin review 🟡 built]
    F03[F03 browse + detail ⬜ planned]
    F04[F04 purchases ⬜ planned]
    F05[F05 download ⬜ planned]
    F06[F06 credits ⬜ planned]
    F07[F07 hosted runs ⬜ planned]
    F08[F08 reviews ⬜ planned]
    F09[F09 seller payouts ⬜ planned]
    F10[F10 refunds ⬜ planned]
    F13[F13 purchase disputes ⬜ planned]
  end
  RUN[AI service: agent runner ⬜ planned]
  WEB[F11, F12 web - frontend engineer]
  ADMN[ADMN]
  PLAT --> F01 --> F02 --> F03 --> F04
  F04 --> F05
  F04 --> F06 --> F07 --> RUN
  F05 --> F08
  F07 --> F08 --> F09 --> F10 --> F13
  F04 -- payment, entries --> FUND
  F06 -- spender --> POC
  F09 --> MILE
  F09 --> DIST
  F13 -- purchase subject --> CNTR
  F13 -- hold --> DIST
  ADMN -. decide, hide review .-> F13
  WEB -.REST.-> F03
```

## Data model (planned)

```mermaid
erDiagram
  USER ||--o{ AGENT_LISTING : sells
  AGENT_LISTING ||--o{ AGENT_LISTING_VERSION : "published as"
  AGENT_LISTING ||--o| HOSTED_AGENT_DEFINITION : defines
  AGENT_LISTING ||--o| AGENT_PACKAGE : packages
  AGENT_LISTING_VERSION ||--o{ PURCHASE : "sold as"
  PURCHASE ||--o{ AGENT_RUN : runs
  PURCHASE ||--o| REVIEW : reviewed
  PURCHASE ||--o{ MARKETPLACE_REFUND : refunded
  PURCHASE ||--o{ PURCHASE_DECISION : "dispute decided"
  USER ||--o{ CREDIT_ACCOUNT : "locks balance"
  CREDIT_ACCOUNT ||--o{ CREDIT_RESERVATION : reserves
  CREDIT_ACCOUNT ||--o{ CREDIT_TOP_UP : "topped up by"
  USER ||--o{ SELLER_PAYOUT : "paid weekly"
  AGENT_LISTING {
    uuid id PK
    string status "draft|pending_review|published|rejected|suspended|unpublished"
    uuid published_version_id
    decimal rating_avg
    int rating_count
    int run_count
  }
  PURCHASE {
    uuid id PK
    bigint amount_minor
    bigint fee_minor
    bool charged
    string status "pending|paid|delivered|refunded|expired"
    datetime refundable_until
    datetime access_revoked_at
  }
  AGENT_RUN {
    uuid id PK
    json inputs
    json outputs
    string status "queued|running|succeeded|failed"
    string charge_status "not_charged|charged|refunded"
  }
  CREDIT_RESERVATION {
    uuid id PK
    bigint amount_minor
    string status "held|captured|cancelled"
  }
  SELLER_PAYOUT {
    uuid id PK
    date period_start
    bigint amount_minor
    string status "pending|transferred|failed"
  }
```

## MKT-F01 as built

- `schema_subset.validate(schema)` raises `SchemaSubsetError`; its text starts with the path of the problem.
- `services`: `create_listing`, `update_listing`, `delete_listing`, `submit_listing`, `unpublish_listing`, `get_owned`, `seller_listings`. For later features: `content_of(listing)` is the snapshot F02 stores in `AgentListingVersion.content` (it holds the system prompt, so F03 must not return it whole), and `has_unpublished_changes(listing)`.
- **What is on sale** is `published_version`, unless the status is `suspended`. Unpublishing clears the pointer, so a listing submitted again after that is not on sale during its review. Number new versions from the `versions` rows, never from the pointer.
- `AgentListing.version` is the lost-update guard of `VersionedModel` (`PATCH` must send it). The number buyers see is `published_version.version`.
- A database trigger refuses any update of `AgentListingVersion`.
- File rule: sample images of a version on sale can be read by any active user. Packages stay private to the seller until F05.
- Setting: `MKT_MIN_PRICE_MINOR` (default 500).

| Status | Edit | Submit | Unpublish | Delete |
|---|---|---|---|---|
| `draft` | yes | yes | no | yes |
| `pending_review`, `suspended` | 409 `listing_locked` | no | no | no |
| `published` | yes | only with changes | yes | no |
| `rejected`, `unpublished` | yes | yes | no | no |

A refused submit or unpublish is 409 `invalid_status_transition`; a refused delete is 409 `listing_not_draft`.

## MKT-F02 as built

- `review.py` holds `decide(listing, decision, *, actor, reason="", version=None)` and `counts()`. They are not in `services.py`, because they build on it.
- Approving creates the next `AgentListingVersion` (highest number of this listing plus one) and points `published_version` at it. The other decisions never touch a version.
- `AgentListing.submitted_at` is the last submission. The queue is ordered by it, oldest first.
- Every decision writes the listing, one audit row (`marketplace.listing_<decision>`), the event `marketplace.listing_decision {listing_id, decision, version}` and the seller's notification in one transaction. `version` is the number on sale, or null.
- Reviewers see the whole listing, system prompt included, and the version on sale beside it. Drafts that were never submitted are 404 for them.
- File rule: Admins with the `marketplace` area can open the sample images of submitted listings.

| Decision | From | To | Reason |
|---|---|---|---|
| `approve` | `pending_review` | `published` | optional |
| `reject` | `pending_review` | `rejected` | 10 to 2,000 characters |
| `suspend` | `published` | `suspended` | 10 to 2,000 characters |
| `reinstate` | `suspended` | `published`, same version | optional |

## Ledger entries

| Moment | Kind | Lines |
|---|---|---|
| Purchase paid | `payment_in` | `provider_clearing −x`, `marketplace_payable(seller) +(x−fee)`, `platform_fees +fee` |
| Processing cost (purchase and top-up) | `adjustment` | `platform_fees −cost`, `processing_costs +cost` |
| Credits bought | `credit_topup` | `provider_clearing −x`, `user_credits(user) +x` |
| Run succeeded | `credit_spend` | `user_credits −f`, `marketplace_payable(seller) +(f−fee)`, `platform_fees +fee` |
| PoC credit used | `credit_spend` | `user_credits −p`, `platform_fees +p` |
| Seller paid | `transfer_out` | `marketplace_payable(seller) −x`, `provider_clearing +x` |
| Refund | `reversal` | the reverse of the purchase entry |

## Tasks, settings and AI (planned)

| Item | Feature |
|---|---|
| Beat `marketplace.expire_pending` daily; `marketplace.pay_sellers` Monday 07:00 UTC | F04, F09 |
| Settings `MKT_MIN_PRICE_MINOR`, `POC_CREDIT_PRICES_MINOR`, `MKT_DAILY_RUN_CAP`, `MKT_PILOT_MONTHLY_RUNS`, `MKT_MIN_PAYOUT_MINOR` | as named |
| AI task `marketplace_agent_run`: tier chat, class `reducible`, no advisory scope | F07 |
| New notification type `purchase.refunded` | F10 |
