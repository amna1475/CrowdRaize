# DIST-F02: Equity and distribution calculator

Module: DIST (P&L Reporting & Investor Distributions)   Order: 2 of 7   Size: M
Depends on: FUND-F01   Unlocks: DIST-F03

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/dist-module.md` (DIST-A6, A7) and the Implementation Report of FUND-F01 (money conventions). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All DIST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Provide one exact, side-effect-free calculator for priced rounds, SAFE conversion, cap tables and distribution splits. Negotiation screens use it for modelling and F03 uses the same code for real money (§8 M8.6, UIFR1.4, module rules 8, 12 and 13).

## 2. Context From Earlier Work
- DIST-F01: the `distributions` app.
- `crowdraise.platform.money`, `DomainError`, `IsActiveUser`, `GlobalUserThrottle`.
- FUND's fee code rounds half up on integers; do not copy it here, because splits use largest remainder.
- If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. `distributions/calculator.py`, pure functions with no Django imports:
   - `allocate(total_minor: int, weights: Sequence[Decimal]) -> list[int]`: largest remainder. Ties go to the earlier index. All weights zero with total 0 → zeros; all weights zero with a positive total → `ValueError`.
   - `split_exact(amounts: Sequence[Decimal]) -> tuple[int, list[int]]`: total = Σ amounts rounded half up, then the cents distributed by largest remainder over the exact amounts.
   - `priced_round`, `safe_conversion`, `cap_table`, `distribution`, each returning a frozen dataclass that contains every intermediate value.
2. `POST /ledger/equity/{mode}` for `priced_round|safe_conversion|cap_table|distribution`. Unknown mode → 404.
3. Formulas (module rule 8):
   - `priced_round`: post = pre + investment; `investor_pct` = investment ÷ post × 100; with `shares_outstanding`: price = pre ÷ shares, new shares = floor(investment ÷ price).
   - `safe_conversion`: input also takes `pre_money_shares`. Cap price = cap ÷ pre-money shares; discounted price = next round price × (1 − discount). Conversion price = the lowest price that applies. Shares = floor(investment ÷ conversion price). Report which rule won: `cap|discount|round_price`.
   - `cap_table`: percentages of holders before and after an optional `new_issuance {name, shares}`.
   - `distribution`: base = max(0, net profit − carry forward) × ratio; each holder gets base × pct. Returns `carry_forward_after`, exact values and cents.

### Business and validation rules
- Money is integer minor units; percentages, prices and shares are decimal **strings** in and out. JSON floats are rejected with 400.
- Work in `Decimal` with a local context of precision 50. Return prices at 10 places and percentages at 6, rounded half up at output only.
- When `pre_money_shares` is given, `next_round_price` must equal `next_round_pre_money ÷ pre_money_shares` within 0.01%, else 400 on `next_round_price`.
- Limits: 1 to 200 holders; amounts ≤ 10^15; percentages 0 to 100; distribution holder percentages sum ≤ 100; no duplicate holder ids or names.
- Any active user may call it. No database writes, no audit row, no log of the inputs.

### Non-functional
- 200 holders in under 50 ms. The same input always gives the same bytes.

### Out of scope
- Saving scenarios, option pools, note interest, the screen (F08).

## 4. Design
- **Pure module plus thin view.** Real distributions and the public tool cannot drift apart.
- **`split_exact` rather than `allocate` for real money.** Each contract can have its own ratio, so the total is the sum of exact entitlements, not a pool that is shared out.
- `module.md` gives no share count for SAFE mode, but a cap price cannot be computed without one. `pre_money_shares` is therefore an added input, required whenever `valuation_cap` is set (DIST-A7).

## 5. Architecture Diagrams
```mermaid
flowchart LR
  W[Calculator page / deal room] --> V[POST /ledger/equity/mode]
  V --> C[calculator.py pure Decimal]
  F3[F03 compute] --> C
  F4[F04 correct] --> C
```

## 6. Implementation Steps
1. Write the dataclasses and functions, then a strict-decimal serializer field that rejects floats.
2. Write one request/response serializer pair per mode and the view with OpenAPI examples.
3. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] Shell: `allocate(100, [1,1,1])` → `[34, 33, 33]`; the sum equals the total for 1,000 random inputs.
- [ ] `priced_round` with pre 800,000,000 and investment 200,000,000 minor → post 1,000,000,000 and 20.000000%.
- [ ] `safe_conversion` where the cap beats the discount reports `cap`, and the reverse reports `discount`.
- [ ] A JSON float percentage → 400; unknown mode → 404; signed out → 401.
- [ ] `/api/v1/schema` lists `ledger_equity_calculate` with an example per mode.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/dist-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files:
  - distributions/calculator.py: pure allocation, rounding, SAFE, priced round, cap table
  - distributions/api/equity.py
- Interface: `POST /ledger/equity/{mode}`; `calculator.allocate` rounds by largest remainder.
- Tests: tests/test_calculator.py (T11–T18). The last full-suite result is in the branch's final report.
- Live check: a throwaway script ran the main journeys against a running server and Celery worker (fake providers). P&L, distribution reads, approval, challenge, payout onboarding, dashboards, the calculator and the admin list went over HTTP; events, transfers and webhooks ran in the worker. Contract setup (with a backdated activation), hold create/release/correct, the retry confirmation and reconciliation (with the clock moved on) were direct Python calls; beat did not run, so the daily task was queued by hand. It is not a line-by-line run of section 7.
