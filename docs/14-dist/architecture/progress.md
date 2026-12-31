# DIST progress

The Implementer updates this table after every feature (🟡 while working, ✅ only when every "Done when" item is checked and the existing suite is green). Features have no per-feature tests (A-33): the "Tests passed" column is filled when `tests/README.md` is run. Rows marked FE are built by the frontend engineer and are not tracked here.

| Order | Feature ID | Name | Status | Tests passed |
|---|---|---|---|---|
| 1 | DIST-F01 | P&L report submission and reminders | 🟡 | written, full run pending (T01–T10) |
| 2 | DIST-F02 | Equity and distribution calculator | 🟡 | written, full run pending (T11–T18) |
| 3 | DIST-F03 | Distribution computation | 🟡 | written, full run pending (T19–T28) |
| 4 | DIST-F04 | P&L consistency checks, challenges and payout holds | 🟡 | written, full run pending (T29–T40) |
| 5 | DIST-F05 | Distribution approval and founder funding | 🟡 | written, full run pending (T41–T50) |
| 6 | DIST-F06 | Batch transfers and completion | 🟡 | written, full run pending (T51–T64) |
| 7 | DIST-F07 | Daily reconciliation | 🟡 | written, full run pending (T65–T71) |
| — | DIST-F08 | Web P&L, distributions and equity calculator | ✅ | Whole web suite 322/322; 16 browser checks on demo data (desktop and 375 px). Browser run against the real API pending |
| — | Tests | DIST test README | 🟡 | Tests written; full run and smoke run pending (T01–T78) |
| — | Module | `dist.module.prompt.md` pipeline checks | 🟡 | P01–P09 written; full run pending, P10 not run |
