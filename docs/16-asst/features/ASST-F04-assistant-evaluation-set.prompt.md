# ASST-F04: Assistant evaluation set

Module: ASST (Investor Assistance Panel)   Order: 4 of 4   Size: S
Depends on: ASST-F03   Unlocks: ASST-F05

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/asst-module.md` (ASST-A15, A16) and the Implementation Reports of ASST-F01 to F03 and MATCH's or ADVS's evaluation command, if one exists. Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All ASST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Have a repeatable question set that shows whether the assistant picks the right tools, reports the right figures and refuses what it must (§8 M10 acceptance).

## 2. Context From Earlier Work
- ASST-F03 `POST /assistant/ask`, stored `tool_calls`, `sources`, `intent`, `refused`.
- `FakeLLM.script`, the demo seed command (`manage.py seed --profile test`), `make test-ai-live` as the example of an opt-in live target.
- If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. `apps/core/crowdraise/assistant/tests/assistant_eval/`:
   - `portfolio.json`: three startups (all tools connected; Jira missing; deal only) and one startup outside the portfolio, with fixed snapshots, contracts, statements and P&L reports.
   - `questions.json`: at least **3 questions per intent** (24), 5 portfolio refusals and 5 advice questions. Each has `question`, `startup`, `expected_intents`, `expected_tools`, `expected_figures`, `expect_refusal`, `expect_advice_refusal`.
2. A pytest module runs every question through the real graph, real Core tools and a scripted LLM, and asserts intents, exact tool set, figures in the answer, sources and refusals.
3. `make assistant-eval` runs only that module and prints a table: questions, intent accuracy, tool accuracy, figure accuracy, refusals correct.
4. `make assistant-eval LIVE=1` uses the real model. It is never part of `make test`, needs an API key and prints its token use.
5. A JSON Schema for `questions.json`, checked by the module.

### Business and validation rules
- Scripted answers are written from the fixture data by hand, not by copying the tool output in code, or the figure check proves nothing.
- Scripted mode must be 100%. Live targets: intents ≥ 90%, tools ≥ 90%, figures 100%, refusals 100%. Below target → exit code 1.
- Fixtures hold invented names only.

### Non-functional
- Scripted mode finishes in under 60 s.

### Out of scope
- Grading writing style; tuning prompts beyond fixing failures found here.

## 4. Design
- **Real tools, scripted model.** The deterministic parts are truly tested; the live run measures only the model.

## 5. Architecture Diagrams
```mermaid
flowchart LR
  P[portfolio.json] --> DB[(test database)]
  Q[questions.json] --> R[runner]
  R --> A[/assistant/ask/]
  A --> T[real Core tools] --> DB
  A --> L[scripted or live LLM]
  R --> S[score table, exit code]
```

## 6. Implementation Steps
1. Write the fixtures and loader, then the question set and its schema.
2. Write the runner and the Makefile target.
3. Run it, fix real defects in the owning feature, and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] `make assistant-eval` prints the table with 100% in every column and exits 0.
- [ ] Changing one expected figure makes it exit 1 and names the question.
- [ ] `questions.json` holds at least 34 questions and every intent has three.
- [ ] The live target is documented and is not run by `make test`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/asst-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files: `assistant/tests/assistant_eval/`, `apps/ai/tests/assistant_eval_app.py` (test only), `Makefile` (`assistant-eval`).
- Interface: `make assistant-eval` (scripted) and `make assistant-eval LIVE=1`.
- Result: 35 questions, scripted: intents, tools, figures and refusals 100%; a wrong expected figure exits non-zero and names the question.
- Deviations: the AI service runs as its own process against a test Core server, because Core cannot import the graph.
- Limitations: the live run has never been executed (it costs money).
- Full suite: run once at the end over F01 to F04 together (not separately after each feature). `make lint` stops at `check-env` on two variables missing from `.env.example` that predate ASST, so ruff, format and mypy were run per app (no findings in ASST files; `makemigrations --check`: no changes).
