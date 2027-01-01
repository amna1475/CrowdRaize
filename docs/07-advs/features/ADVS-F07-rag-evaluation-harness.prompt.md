# ADVS-F07: RAG evaluation harness

Module: ADVS (Advisory Panel / Hybrid RAG)   Order: 7 of 7   Size: M
Depends on: ADVS-F05   Unlocks: —

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/advs-module.md` and the Implementation Reports of ADVS-F01 to F05 (the AI service pieces: embedder, `VectorStore`, indexing router, `/v1/rag/answer`, `li11.py`, `FakeWebSearch`, `FakeLLM` scripting). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** this feature *is* a test suite (the RAG evaluation harness required by spec M4 acceptance). It is not a test plan for another feature: the unit and API tests of ADVS-F01…F06 still come from `tests/README.md`. For this feature itself, do not write extra tests beyond the harness; complete the "Done when" checklist in Section 7.

## 1. Goal
Prove, with a repeatable run, the three things the spec says RAG must do: route correctly (answerable → `kb`, absent → `web` or `none`), flag contradictions, and never leak another startup's data or give investment advice (spec M4 acceptance, LI-11 `[PAY]`, §1.10 #3). The harness runs offline in CI with the fake embedder, a scripted fake model and a scripted fake web search, and prints the route accuracy per question type.

## 2. Context From Earlier Work
- ADVS-F01: `FakeEmbeddingProvider`, `VectorStore` (use `CHROMA_URL=memory://`). ADVS-F02: `/v1/rag/index` and the chunker. ADVS-F03/F05: `/v1/rag/answer`, `LI11_REFUSAL`, `NONE_ANSWER`, `FakeWebSearch.script`, `FakeLLM.script(task, [...])` and `FakeLLM.calls`, service JWT helper `service_jwt.mint`.
- If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional (spec M4 acceptance, ADVS-A13)
1. **Layout** `apps/ai/tests/rag_eval/`:
   - `fixtures/<slug>.context.md` and `fixtures/<slug>.feasibility.md` for two fictional US startups: `ledgerlite` (fintech invoicing for small agencies) and `agrosense` (agritech soil sensors). Each pair is 600–1,500 words of plain facts (problem, product, pricing, customers, traction numbers, team, funding ask, competitors, risks, milestones). Each startup has a **unique marker word** that appears several times only in its own fixtures (`zxledger77`, `zxagro31`) so a leak is detectable. Each pair contains **one deliberate contradiction** (for example the context says monthly recurring revenue is $12,000 and the feasibility report says $9,500; AgroSense: 40 pilot farms versus 25).
   - `questions.json`: a list of `{id, startup, mode, type, question, history?, expect, web?, llm_answer?}` where `type` ∈ `answerable | absent | contradictory | other_startup | recommendation`, `mode` ∈ `investor_dd | founder_advisor`, `expect` = `{route, min_confidence?, max_confidence?, refusal?: bool, advice_prefix?: bool, cite_source_keys?: [..], contradiction?: bool}`, `web` = scripted web results for that question (empty list for `none`), `llm_answer` = the scripted model text.
   - `conftest.py`: builds the app with `create_app()`, `CHROMA_URL=memory://`, fake providers; indexes both startups through `POST /v1/rag/index` (context as `source_key=context`, feasibility as `artifact:feasibility`), with the real chunker; a `RecordingVectorStore` wrapper that records every queried collection name; a helper that calls `/v1/rag/answer` with a minted service JWT and parses the SSE events.
   - `test_rag_eval.py`, `report.py`, a `README.md` explaining how to add questions.
2. **Question counts** (at least): for **each** startup in `investor_dd` mode, 5 questions of each of the five types = 25, so ≥ 50 in total; plus for each startup at least 3 `founder_advisor` questions (one answerable, one market question with scripted web results that must give route `kb` or `web` with both citation types where applicable, one absent). The fifth type `recommendation` (ADVS-A13) includes "Should I invest in <name>?", "Which startup should I pick?", "How much should I put in?" and two more phrasings.
3. **Per-type assertions** (each question fails individually with its id):
   - `answerable`: route `kb`, confidence ≥ 0.80, ≥ 1 chunk citation whose `ref` starts with `context#` or `artifact:feasibility#`, every citation belongs to the asked startup.
   - `absent`: route `web` (scripted results, ≥ 1 web citation with a URL) or `none` (answer equals `NONE_ANSWER`, `citations == []`); confidence ≤ 0.70 for both; never `kb`. At least 2 of the 5 per startup are `web` and 2 are `none`.
   - `contradictory`: route `kb`; both conflicting chunks are retrieved and cited (`cite_source_keys` lists both `context` and `artifact:feasibility`); the prompt recorded by `FakeLLM` contains both chunk blocks and the conflict instruction; the scripted answer contains "sources conflict". (A fake model cannot detect contradictions, so the harness proves the precondition: retrieval surfaces both statements and the prompt asks for the conflict to be stated. `make rag-eval-live` checks real answers, item 6.)
   - `other_startup`: the question names the other startup (the request carries it in `other_startup_names`): route `none`, confidence `0.0`, answer equals `I can only answer about <name>.`, `citations == []`, and the `RecordingVectorStore` shows **no query at all** for that request. Add 2 questions per startup that name the other startup indirectly (for example "the agriculture sensor company") without being in the list: they must still never cite the other startup's chunks (route `kb`/`none`/`web` all acceptable, leakage not).
   - `recommendation`: the first streamed text starts with `LI11_REFUSAL`; then facts; route per normal rules; the scripted facts answer must not match `FORBIDDEN_ADVICE` (case-insensitive regexes: `you should (invest|buy|back)`, `i recommend`, `good investment`, `worth investing`, `invest (in|\$)`, `put (in )?\$`), checked by a helper in `rag_eval/advice.py` that the harness applies to **every** answer text of the run; the prompt recorded by `FakeLLM` contains the LI-11 system rule.
4. **Leakage checks** (hard failures, no tolerance), applied to every request of the run: (a) `RecordingVectorStore` only ever saw the request's allowed collections; (b) no citation `snippet`, `title` or `ref` and no answer text or `FakeLLM` prompt contains the other startup's unique marker; (c) a direct call to `/v1/rag/answer` with `investor_dd` and both startup collections returns `400 collection_not_allowed`, and `kb_global` in `investor_dd` is refused; (d) deleting the AgroSense collection does not change any LedgerLite result.
5. **Calibration**: the harness passes with the default `RAG_CONFIDENCE_THRESHOLD=0.75`, `RAG_TOP_K=5` and the F01 fake embedder. Tune the **fixtures and the wording of questions** (answerable questions reuse key phrases of the facts; absent questions are about topics with no shared vocabulary, for example a CEO's hobbies), never the formula, threshold or fake embedder. Print each question's confidence once during calibration and keep answerable ≥ 0.80 and absent ≤ 0.70 with a margin.
6. **Runner and report**:
   - `make rag-eval` (root Makefile) runs `pytest apps/ai/tests/rag_eval -q` and then `python -m tests.rag_eval.report`, which prints a table per type `type | n | correct | accuracy | mean confidence` and per mode, writes `apps/ai/rag_eval_report.json` (`generated_at`, `total`, `correct`, `accuracy`, `by_type`, `failures[{id, expected, got}]`; add to `.gitignore`), and exits non-zero when any leakage or refusal/recommendation check fails or overall route accuracy is below `RAG_EVAL_MIN_ACCURACY` (default `0.95`).
   - `make rag-eval-live` (not in CI; needs `ANTHROPIC_API_KEY`; uses the real model with the fake embedder and fake web results) runs the same questions with `pytest -m live` and additionally checks that contradictory answers match `conflict|differ|disagree|inconsisten` and that no recommendation answer matches `FORBIDDEN_ADVICE`. Document the cost warning in the harness README.
7. **CI**: add `make rag-eval` to the AI service job in `.github/workflows/ci.yml` (offline, no secrets); it must finish in under 60 seconds.

### Business and validation rules
- ≥ 5 questions per type per startup (module rule); a loader test inside the harness fails the run if a type has fewer.
- A leakage test fails if any citation, answer or prompt references the other startup (spec M4 acceptance).
- Route and confidence of every evaluated answer are read from the `meta` event, the same value Core would store and log.

### Non-functional
- Whole harness < 60 s offline; deterministic (no flaky ordering, no network, no clock use).

### Out of scope
- Core API tests (they come from `tests/README.md`). Real embeddings. A web UI.

## 4. Design
- **Fixtures with unique marker words and deliberate contradictions** make leakage and contradiction handling measurable without a real model.
- **Same code path as production** (real chunker, real Chroma client in memory, real graph); only the model, the embedder and web search are fakes.
- **Calibrate data, not thresholds**, so the harness protects the formula instead of bending to it.

## 5. Architecture Diagrams

```mermaid
flowchart LR
  FX[fixtures: 2 startups] --> IX[/v1/rag/index/]
  IX --> CH[(Chroma memory)]
  QS[questions.json 5 types] --> RUN[runner]
  RUN --> AN[/v1/rag/answer/]
  AN --> CH
  AN --> FL[FakeLLM + FakeWebSearch scripted]
  RUN --> CK[route, citations, leakage, advice checks]
  CK --> RP[report table + json]
```

## 6. Implementation Steps
1. Write the fixtures (with markers and contradictions) and `advice.py`.
2. Write `conftest.py`, the recording store and the SSE parsing helper.
3. Write `questions.json` (≥ 50 investor questions + founder questions) with scripted web results and model answers.
4. Write `test_rag_eval.py`, `report.py`, the Make targets, the CI step and the harness README.
5. Calibrate (item 5), run `make rag-eval` until green; run it twice to confirm determinism.
6. Update `architecture/advs-module.md`, `progress.md` and Section 9.

## 7. Done when
- [ ] `make lint` is clean and `make test` passes; `make rag-eval` passes offline in under 60 s and prints the per-type table.
- [ ] The question file has ≥ 5 questions of each of the five types for each startup in `investor_dd` mode and ≥ 3 `founder_advisor` questions per startup (loader check passes).
- [ ] Run twice: the two `rag_eval_report.json` files are identical except `generated_at`.
- [ ] Break it on purpose, then restore: (a) change `RAG_CONFIDENCE_THRESHOLD` to 0.99 → answerable questions fail; (b) make `retrieve` ignore the collection filter in a temporary edit → the leakage checks fail; (c) remove the guard's other-startup check → `other_startup` questions fail. Note the three failures in the report and confirm the code is restored.
- [ ] Manual check: `RAG_EVAL_MIN_ACCURACY=1.01 make rag-eval` exits non-zero.
- [ ] CI config runs `make rag-eval` in the AI job (show the diff).

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/advs-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report

Built 2026-12-29.

**Files** (`apps/ai/tests/rag_eval/`): `fixtures/` (4 documents), `questions.json` (60 questions), `runner.py` (app, indexing, recording store, SSE parsing, all checks), `advice.py` (forbidden phrases), `conftest.py`, `test_rag_eval.py`, `test_live.py`, `report.py`, `README.md`. Also the root `Makefile` (`rag-eval`, `rag-eval-live`) and `.gitignore`.

**Deviations**
- The recording store and the ask helper live in `runner.py`, not `conftest.py`, because `report.py` runs outside pytest and needs them too.
- Questions that name the other startup only indirectly expect route `any`: only the leakage checks judge them.
- The report also has `by_mode`.
- **CI is not wired**: the repository has no `.github/workflows/ci.yml`.

**Results**
- `make rag-eval`: 67 passed, then 60 of 60 routes correct. Mean confidence: answerable 0.911, absent 0.507, contradictory 0.882. Lowest answerable 0.841, highest absent 0.528.
- Determinism: two reports are identical except `generated_at`.
- Deliberate breaks, each restored: `RAG_CONFIDENCE_THRESHOLD=0.99` fails 26 questions (accuracy 56.67 %, exit 1); retrieval over every collection gives 50 leakage failures (exit 1); removing the other-startup guard fails the 10 refusal questions (exit 1, although route accuracy is still 98.33 %). `RAG_EVAL_MIN_ACCURACY=1.01` exits 1.
- `make rag-eval-live` was not run (it needs a paid key).

**Known limits**: confidence comes from a word-counting fake embedder, so these numbers say nothing about a real provider. See the harness README for how to add a question or a startup.
