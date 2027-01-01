# DIST progress

The Implementer updates this table after every feature (🟡 while working, ✅ only when every "Done when" item is checked and the existing suite is green). Features have no per-feature tests (A-33): the "Tests passed" column is filled when `tests/README.md` is run. Rows marked FE are built by the frontend engineer and are not tracked here.

| Order | Feature ID | Name | Status | Tests passed |
|---|---|---|---|---|
| 1 | DIST-F01 | P&L report submission and reminders | 🟡 | T01–T10 pass |
| 2 | DIST-F02 | Equity and distribution calculator | 🟡 | T11–T18 pass |
| 3 | DIST-F03 | Distribution computation | 🟡 | T19–T28 pass |
| 4 | DIST-F04 | P&L consistency checks, challenges and payout holds | 🟡 | T29–T40 pass |
| 5 | DIST-F05 | Distribution approval and founder funding | 🟡 | T41–T50 pass |
| 6 | DIST-F06 | Batch transfers and completion | 🟡 | T51–T64 pass |
| 7 | DIST-F07 | Daily reconciliation | 🟡 | T65–T71 pass |
| — | DIST-F08 | Web P&L, distributions and equity calculator | FE | — |
| — | Tests | DIST test README | 🟡 | T01–T78 pass (124 tests) |
| — | Module | `dist.module.prompt.md` pipeline checks | ⬜ | — |
