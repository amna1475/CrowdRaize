# ASST progress

The Implementer updates this table after every feature (🟡 while working, ✅ only when every "Done when" item is checked and the existing suite is green). Features have no per-feature tests (A-33): the "Tests passed" column is filled when `tests/README.md` is run. Rows marked FE are built by the frontend engineer and are not tracked here.

| Order | Feature ID | Name | Status | Tests passed |
|---|---|---|---|---|
| 1 | ASST-F01 | Read-only assistant tools and guardrails | ✅ | T01 to T14, T46, T47 |
| 2 | ASST-F02 | Intent classification and tool routing | ✅ | 37 (AI) |
| 3 | ASST-F03 | Insight generation, streaming and history | ✅ | 46 (21 Core, 25 AI) |
| 4 | ASST-F04 | Assistant evaluation set | ✅ | 5 (Core), 36 questions at 100% |
| — | ASST-F05 | Web investor assistant | FE | — |
| — | Tests | ASST test README | ✅ | T01 to T48 and the smoke run done; `make lint` stops on two older `.env.example` gaps |
| — | Module | `asst.module.prompt.md` pipeline checks | ✅ | P01 to P09; live-model evaluation not run |
