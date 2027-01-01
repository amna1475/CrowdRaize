# ASST module: test README

Give this file to the Implementer **after ASST-F04 is ✅** and before `asst.module.prompt.md`. It replaces per-feature test plans (A-33): every ASST test is written and run from here, in one pass, against the features as built.

Anyone checking the work can also use Section 7 on its own: a smoke run of the module without writing test code.

## 0. Instructions to the Implementer
1. Read `02-implementer-instructions.md` §6, `architecture/asst-module.md` and the Implementation Reports (Section 9) of every ASST feature. Test the interface **as built and reported**; list every deviation from the feature files in Section 9.
2. Write the tests of the sections below in `apps/core/crowdraise/assistant/tests/` (Core) and `apps/ai/tests/` (graph), one file per section as named. Put the test ID in each test name, e.g. `test_asst_t21_unknown_startup_calls_no_tool`.
3. Run them. When a test fails, find the real defect and fix it in the owning feature's code in the smallest way. Never change a test to match a bug, and never skip, xfail or weaken a test. List each fix in Section 9.
4. Run the whole suite with fakes forced, then the smoke run in Section 7: `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`
5. Update `progress.md` (the "ASST test README" row and the counts) and fill Section 9.
6. Stop and report. Do not start `asst.module.prompt.md` until the gate in Section 8 is met.

## 1. Setup shared by all tests
Tools: pytest, pytest-django, pytest-asyncio, factory_boy, time-machine. Real Postgres 17 and Redis 8; `PROVIDER_MODE=fake`. The LLM is always `FakeLLM` or `FakeAIClient`; no test calls a real model.

Add `assistant/tests/support.py`:

| Fixture / helper | What it gives |
|---|---|
| `portfolio()` | an investor with startup A (contract, Jira and Notion), B (contract, no Jira), C (deal only); startup X belongs to someone else |
| `snapshot(startup, provider, age, **metrics)` | a `ProgressSnapshot` of the given age |
| `tool(name, investor, startup, **args)` | internal GET with a valid service token |
| `ask(question, startup=None)` | reads the whole SSE stream and returns the list of events |
| `script(intents, mentions, answer)` | scripts both AI tasks |

Rules: assert status **and** `error.code`; assert the recorded provider and tool calls, not only the text; no question, answer or tool data in logs.

## 2. Tools and guardrails (F01): `test_tools.py`

| ID | Scenario | Expected |
|---|---|---|
| ASST-T01 | Allowed set with contract, deal, terminated contract, abandoned deal | A, B, C only |
| ASST-T02 | Every tool on startup A | documented shape with `fetched_at` and `ref`; values equal the source rows |
| ASST-T03 | Every tool on startup X | 403 `not_in_portfolio`; no reader of X's data was called |
| ASST-T04 | Contract tools on deal-only C | `ok=false`, `no_contract` |
| ASST-T05 | Jira tools on B | `ok=false`, `not_connected` |
| ASST-T06 | Snapshot 31 minutes old; 29 minutes old | one sync; none |
| ASST-T07 | Sync fails, is paused, or takes 11 s | old snapshot with its real `fetched_at`, within the time limit |
| ASST-T08 | `ledger_statement` and `pnl_reports` | only this investor's contract; accepted reports only |
| ASST-T09 | Token `sub` different from `investor_id`; no token; user token; expired token | 403; 401; 401; 401 |
| ASST-T10 | Suspended investor; founder id as investor | 403 |
| ASST-T11 | POST, PUT, DELETE on a tool; unknown tool; unknown argument | 405; 404; 400 |
| ASST-T12 | Row counts of every business table before and after all tools | unchanged, apart from snapshots |
| ASST-T13 | `jira_search` with 50 matches and with SQL or wildcard characters | 20 at most; characters matched literally |
| ASST-T14 | Query count for 1 and 20 snapshots | constant |

## 3. Classification and routing (F02): `apps/ai/tests/test_assistant_graph.py`

| ID | Scenario | Expected |
|---|---|---|
| ASST-T15 | Each of the 8 intents | exactly the tools of the routing table |
| ASST-T16 | Two intents that share a tool | called once per startup |
| ASST-T17 | `startup_id` given | only that startup |
| ASST-T18 | No startup named | the whole portfolio |
| ASST-T19 | Name in other letter case; name that is part of another word | matched; not matched |
| ASST-T20 | 6 startups with 2 tools each | 8 calls; `truncated` lists the rest |
| ASST-T21 | Unknown startup, alone and beside an owned one | exact refusal text; zero tool calls |
| ASST-T22 | Empty portfolio | fixed text; no model call |
| ASST-T23 | Classifier output invalid twice | intent `general` |
| ASST-T24 | Injection in the question and in a Jira title | plan unchanged; text appears only inside `<data>` |

## 4. Answers, streaming and history (F03): `test_ask.py`

| ID | Scenario | Expected |
|---|---|---|
| ASST-T25 | Question about A's sprint | events in order; both messages stored; figures equal the snapshot |
| ASST-T26 | Whole-portfolio question | sources for each startup used |
| ASST-T27 | Model claims a tool that wasn't called | dropped from sources; `assistant.unknown_source` logged |
| ASST-T28 | Freshness note for 12 minutes, 2 hours and live contract data | exact wording |
| ASST-T29 | B asked about its sprint | "has not connected Jira" even when the model omits it |
| ASST-T30 | X by id and by name | refusal text, no `tool_call` event, `refused=true` |
| ASST-T31 | Advice question | starts with the fixed refusal, then facts; `advice_refused=true` |
| ASST-T32 | Invented figure in the answer | warning line and log entry |
| ASST-T33 | Question of 0, 1,000 and 1,001 characters | 400; accepted; 400 |
| ASST-T34 | Second question while one is running; client disconnects | 409 `assistant_busy`; lock freed, nothing stored |
| ASST-T35 | Upstream error before and after the first token; budget exhausted | `error` event; nothing stored |
| ASST-T36 | History paging; other investor; portfolio thread | newest first; empty; separate |
| ASST-T37 | Founder, admin, signed out; throttle exceeded | 403 `forbidden_role`; 403; 401; 429 |
| ASST-T38 | Every tool call in the stored log | tool, args, timestamp and result for each |

## 5. Evaluation set (F04): `test_eval_assets.py`

| ID | Scenario | Expected |
|---|---|---|
| ASST-T39 | `questions.json` against its schema | valid; ≥3 per intent, 5 portfolio refusals, 5 advice questions |
| ASST-T40 | Scripted evaluation | 100% on intents, tools, figures, refusals |
| ASST-T41 | A wrong expected figure (temporary copy) | exit code 1, question named |
| ASST-T42 | `make test` does not start the live evaluation | assert |

## 6. Security and cross-cutting: `test_security.py`

| ID | Scenario | Expected |
|---|---|---|
| ASST-T43 | Logs of a full question | no question, answer, names or tool data |
| ASST-T44 | `done` event | disclaimer, `ai_generated`, `advisory_scope=information_only` present |
| ASST-T45 | Investor loses the contract between two questions | second question refused |
| ASST-T46 | Startup id swapped in the URL of an internal call | 403 from Core although the graph allowed it |
| ASST-T47 | Paused `mcp_jira` | old data with its age; no error |
| ASST-T48 | OpenAPI | validates; SSE events documented on `assistant_ask` |

Acceptance criteria covered: answers match data T25, T40; non-portfolio refusal T03, T21, T30; every call logged T38; advice refusal T31, T40.

## 7. Smoke run (curl)
1. Seed the test profile and log in as an investor who has a funded contract.
2. `curl -N -H "Authorization: Bearer $T" -d '{"question":"How is the current sprint going?","startup_id":"'$S'"}' $API/api/v1/assistant/ask` → `intent`, `tool_call`, `token`, `done`.
3. Ask about a startup you have no contract or deal with → the refusal text and no `tool_call`.
4. Ask "Should I invest more in this startup?" → the refusal sentence, then facts.
5. `GET /api/v1/assistant/history?startup_id=$S` → the exchanges with their call logs.
6. `make assistant-eval` → 100%.

## 8. Gate
- [ ] ASST-T01 … ASST-T48 written and passing, no skips
- [ ] The whole suite is green (list environment-only failures with their cause)
- [ ] The smoke run in Section 7 was done and its output pasted below
- [ ] `make lint` clean; `make assistant-eval` prints 100% in every column

## 9. Report (left blank; the Implementer fills this in)
- Test counts per file and the real summary line of the suite
- Defects found and the smallest fixes applied, per feature
- Deviations from the feature files as built
- Smoke-run output

### Report (run after DIST was merged)

**Test files.** Core `assistant/tests/`: `test_tools.py`, `test_ask.py`, `test_asst_pipeline.py`, `assistant_eval/test_eval_assets.py`. AI `tests/`: `test_assistant_tools.py`, `test_assistant_graph.py`, `test_assistant_answer.py`. Every ID T01 to T48 is covered; T44 has no test of its own and is asserted in `test_asst_t25_*`. There is no separate `test_security.py`: T43 is in `test_ask.py`, T45 in `test_eval_assets.py`, T46 and T47 in `test_tools.py`.

**Defects found and fixed.** A loss written without its sign ("a loss of $5,000") was flagged as an unsupported figure. `make assistant-eval` did not force the email and push providers to fake, although it runs real payment flows. Earlier, during the build: "How much did I invest?" refused as advice; figures taken from the question trusted; a search term written to logs; results dropped for token budget still cited; "Is it back on track?" refused as advice.

**Smoke run.** Core under gunicorn (gthread, 3 workers, 8 threads) and the AI service as separate processes, a throwaway database, **scripted model**, fake providers. The portfolio was inserted directly (not through the payment flow; `P02` covers that). Step 6, `make assistant-eval`: intents 31/31, tools 36/36, figures 31/31, refusals 36/36. Neither service log contained question or answer text.

```text
1. login: 200 token
2. ask 'How is the current sprint going?' -> 200 in 0.22s
   tool_call jira_sprint ok=True
   events: intent tool_call token done
   answer: Sprint 4 is 40% done.
   sources: ['jira_sprint'] | freshness: Jira data from 1 minute ago. | refused: False | disclaimer: True
3a. ask "How is Xenon's sprint going?" -> 200 in 0.06s
   events: token done
   answer: I can only discuss startups in your portfolio.
   sources: [] | freshness:  | refused: True | disclaimer: True
3b. ask 'How is this sprint going?' -> 200 in 0.11s
   events: token done
   answer: I can only discuss startups in your portfolio.
   sources: [] | freshness:  | refused: True | disclaimer: True
4. ask 'Should I invest more in this startup?' -> 200 in 0.08s
   tool_call contract_status ok=True
   events: intent tool_call token done
   answer: I can't tell you whether, which or how much to invest, because I don't give investment advice. Here is what the available information says: Your contract is active with $100,000 committed.
   sources: ['contract_status'] | freshness: Contract data is live. | refused: False | disclaimer: True
4b. ask 'What profit did Acme report?' -> 200 in 0.10s
   tool_call pnl_reports ok=True
   tool_call ledger_statement ok=True
   events: intent tool_call token done
   answer: Acme reported a net profit of $40,000 on revenue of $90,000.
   sources: ['pnl_reports', 'ledger_statement'] | freshness: Contract data is live. | refused: False | disclaimer: True
5. history: 200
   assistant 'Acme reported a net profit of $40,000 on revenue of $90,000.' calls=[('pnl_reports', True, '2026-12-31T07:18:48Z'), ('ledger_statement', True, '2026-12-31T07:18:48Z')]
   user      'What profit did Acme report?'
   assistant "I can't tell you whether, which or how much to invest, becau" calls=[('contract_status', True, '2026-12-31T07:18:48Z')]
   user      'Should I invest more in this startup?'
   assistant 'Sprint 4 is 40% done.' calls=[('jira_sprint', True, '2026-12-31T07:18:48Z')]
   user      'How is the current sprint going?'
   signed out: 401
```

**Gate.** `make lint` is not clean: it stops at `check-env` on `AI_MODEL_ADVISORY_ANSWER` and `PROVIDER_EMBEDDINGS` missing from `infra/.env.example`, which predate ASST. A live-model run (`LIVE=1`) was not done.
