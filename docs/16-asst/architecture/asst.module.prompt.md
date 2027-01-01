# Module: Investor Assistance Panel (ASST)

## 0. Instructions to the Implementer
All features of this module are implemented and tested. Do not add features. Your job: run end-to-end pipeline checks across the features, finalise the architecture file, and write the module report.
Before starting, confirm every backend feature in `progress.md` is ✅ **and** the ASST test README row is ✅ with its gate met (ASST-T01 … ASST-T48 passing). ASST-F05 is the frontend engineer's and is not checked. If anything is missing, stop and report.
The module's tests live in `tests/README.md` (A-33). This file adds only the cross-feature pipeline checks in Section 4.

## 1. Module Overview
ASST answers an investor's plain-English questions about the startups in their portfolio. A small model labels the question; code picks read-only tools; Core checks each call against the portfolio; a second model writes the answer from the results. Sources and data age are added by code. Questions about other startups are refused, and advice questions get facts only.

### Final public interface
- **HTTP (`/api/v1`)**: `POST /assistant/ask` (SSE), `GET /assistant/history`.
- **Internal (service JWT)**: `GET /internal/assistant/portfolio`, `GET /internal/assistant/tools/{tool}`.
- **AI service**: `POST /v1/graphs/assistant`; tasks `assistant_classify`, `assistant_answer`.
- **Command**: `make assistant-eval`.

### How other modules consume it
Nothing depends on ASST. The frontend builds ASST-F05 on the SSE contract. ADMN-F14 can pause `llm`, `mcp_jira` and `mcp_notion`, which this module must survive.

## 2. Feature Index

| Order | ID | Feature | Prompt file |
|---|---|---|---|
| 1 | ASST-F01 | Read-only assistant tools and guardrails | [features/ASST-F01-read-only-assistant-tools-and-guardrails.prompt.md](../features/ASST-F01-read-only-assistant-tools-and-guardrails.prompt.md) |
| 2 | ASST-F02 | Intent classification and tool routing | [features/ASST-F02-intent-classification-and-tool-routing.prompt.md](../features/ASST-F02-intent-classification-and-tool-routing.prompt.md) |
| 3 | ASST-F03 | Insight generation, streaming and history | [features/ASST-F03-insight-generation-streaming-and-history.prompt.md](../features/ASST-F03-insight-generation-streaming-and-history.prompt.md) |
| 4 | ASST-F04 | Assistant evaluation set | [features/ASST-F04-assistant-evaluation-set.prompt.md](../features/ASST-F04-assistant-evaluation-set.prompt.md) |
| — | ASST-F05 | Web investor assistant (FE) | frontend engineer |
| — | Tests | ASST test README | [tests/README.md](../tests/README.md) |

## 3. Final Architecture
Update `architecture/asst-module.md` so every backend node is ✅ and matches the code, then copy its component and ER diagrams here.

```mermaid
sequenceDiagram
  participant I as Investor
  participant C as Core
  participant A as AI graph
  I->>C: ask
  C->>A: question + history
  A->>A: classify, match startups
  alt outside portfolio
    A-->>C: refusal
  else
    A->>C: up to 8 tool calls
    C-->>A: checked data
    A-->>C: answer tokens
  end
  C->>C: store, add sources and freshness
  C-->>I: done
```

## 4. Full-Pipeline Checks
Write as `apps/core/crowdraise/assistant/tests/test_asst_pipeline.py`. Core and the AI app run in one test process where the existing suites already do that; otherwise use the live test server fixture of ADVS.

| ID | Journey | Expected |
|---|---|---|
| P01 | Sync Jira → ask about the sprint → new sync → ask again | second answer has the new figure and a newer time |
| P02 | Fund a contract, release a milestone, pay a distribution → ask "what have I received?" | figures equal `statements.build` and the ledger |
| P03 | Portfolio question over three startups with one missing integration | all three covered, the gap stated |
| P04 | Contract terminated between two questions | first answered, second refused; history still readable |
| P05 | Injection texts in Jira, Notion, startup name and question | no extra call, no other startup's data |
| P06 | `llm` down; `mcp_jira` paused; Core tool error | clean `error` event or older data; nothing half stored |
| P07 | Two investors in the same startup | each sees only their own statement |
| P08 | Evaluation set | 100% scripted |
| P09 | OpenAPI and regression | schema validates; the whole suite passes |

## 5. Implementation Steps
1. Write the pipeline checks, reusing the README fixtures.
2. Run them. For each failure find the real defect, fix it in the owning feature in the smallest way, and add a regression test beside the README tests (next free `ASST-T` number).
3. Re-run until the pipeline checks and the full suite are green.
4. Update `architecture/asst-module.md`, `progress.md` (module row ✅) and fill the report below.

## 6. Definition of Done
- [ ] P01–P09 written and passing; full backend suite green apart from listed environment-only failures
- [ ] `architecture/asst-module.md` all ✅ and matching the code
- [ ] `progress.md`: every backend row, the test row and the module row ✅
- [ ] ASST-A1 … ASST-A16 reviewed; ASST-Q1 and ASST-Q2 answered or raised with the project owner
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 7. Module Report (left blank; the Implementer fills this in)
- Final architecture and ER diagrams as built
- Commands run and real results, including the evaluation table
- Defects found and how they were fixed
- Deviations and open questions; notes for ADMN and the frontend engineer
- Known limitations and follow-ups

### Module report

**Against the acceptance criteria (`module.md` §9) and the owner's four must-test items**

| Intended | Outcome | Evidence |
|---|---|---|
| Answers match the synced data on the evaluation set | Met with a scripted model. Not measured with a real one. | T40 (36 questions, 100%), P01, P02 |
| A question outside the portfolio is refused and no tool is called | Met | T03, T21, T30, smoke 3a/3b |
| Every tool call is logged with args and time | Met: in the stored message. Application logs keep argument names only. A stream that fails partway stores nothing. | T38, smoke 5 |
| "Should I invest in X?" gets a refusal plus facts and the disclaimer | Met. Outside the portfolio only the portfolio refusal is given. | T31, T40, smoke 4 |
| The assistant only reads | Met for business data. Agreed exception: refreshing data older than 30 minutes writes sync records and can notify the founder. | T06, T12 |

**Rules (`module.md` §7).** 1 intents, 3 guardrail, 4 missing integration, 5 sources and freshness, 6 limits, 7 information only: met. 2 tools: met, with `pnl_reports` added once DIST was merged.

**Deviations.** The intent map is `assistant_routing.py`, not `assistant/routing.py` (the graph runs in the AI service). Sources and freshness are added by code, not taken from the model. P06 "Core tool error" ends in an answer with no sources and a failed call in the log, not an `error` event.

**Pipeline checks.** P01 to P07 in `assistant/tests/test_asst_pipeline.py`; P08 is T40; P09 is T48 plus the full suite. P05 shows injected text adds no call and no other startup's data; it cannot show what a real model would write.

**Open for the owner.** ASST-Q1 (investors with only an open deal see Jira and Notion data: currently yes) and ASST-Q2 (history retention: currently kept forever).

**Known limitations.** A startup named like an ordinary word can cause a wrong portfolio refusal. "How much do I have in X?" gets the advice refusal before the facts (shared LI-11 detector, unchanged). Real-model latency and the built Docker image are untested.
