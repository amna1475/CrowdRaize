# ADMN progress

The Implementer updates this table after every feature (🟡 while working, ✅ only when every "Done when" item is checked and the existing suite is green). Features have no per-feature tests (A-33): the "Tests passed" column is filled when `tests/README.md` is run. Rows marked FE are built by the frontend engineer and are not tracked here.

| Order | Feature ID | Name | Status | Tests passed |
|---|---|---|---|---|
| 1 | ADMN-F01 | Admin overview and queue framework | ⬜ | — (T01–T08) |
| 2 | ADMN-F02 | Platform settings and admin management API | ⬜ | — (T09–T14) |
| 3 | ADMN-F03 | Conflict-of-interest guard and dual approval | ⬜ | — (T15–T24) |
| 4 | ADMN-F04 | Content reports and moderation cases | ⬜ | — (T25–T33) |
| 5 | ADMN-F05 | Moderation decisions, account actions and appeals | ⬜ | — (T34–T45) |
| 6 | ADMN-F06 | Dispute response, evidence and deadlines | ⬜ | — (T46–T56) |
| 7 | ADMN-F07 | Dispute workspace and AI summary | ⬜ | — (T57–T64) |
| 8 | ADMN-F08 | Dispute decisions and exactly-once application | ⬜ | — (T65–T86) |
| 9 | ADMN-F09 | Accreditation view and unmatched payments | ⬜ | — (T87–T93) |
| 10 | ADMN-F10 | Contract hold review | ⬜ | — (T94–T99) |
| 11 | ADMN-F11 | Payout hold review | 🟡 | — (T100–T105) |
| 12 | ADMN-F12 | PoC upgrade approvals and takedown control | ⬜ | — (T106–T109) |
| 13 | ADMN-F13 | Marketplace control | ⬜ | — (T110–T114) |
| 14 | ADMN-F14 | Monitoring, money retries and integration pause | 🟡 | — (T115–T125) |
| 15 | ADMN-F15 | Audit log viewer, export and verify | ⬜ | — (T126–T130) |
| — | ADMN-F16 | Web admin home, moderation and accounts | FE | — |
| — | ADMN-F17 | Web dispute queue and workspace | FE | — |
| — | ADMN-F18 | Web holds, unmatched payments, marketplace and PoC queues | FE | — |
| — | ADMN-F19 | Web monitoring, audit log and settings | FE | — |
| — | ADMN-F20 | Web report dialog and dispute screens for users | FE | — |
| — | Tests | ADMN test README | ⬜ | — (T01–T138) |
| — | Module | `admn.module.prompt.md` pipeline checks | ⬜ | — |

Partly built ahead of their turn, with tests:

- F11: `GET /admin/payout-holds`, `POST …/{id}/approve` and `…/{id}/correct` (`distributions/admin_holds.py`). Still to do: detail, recalculate, document requests, manual holds, the queue, and `coi.guard`. Corrections above `dual_approval_amount_minor` answer 409 `second_approval_required` until F03 exists; replace that refusal with `approvals.submit`.
- F14: `GET /admin/monitoring/money-retries` and `POST …/{id}/confirm` (`funding/api/admin.py`, amounts from `retries.register_amount_reader`). Still to do: cancel, `coi.guard`, the pause check and everything else in F14.
