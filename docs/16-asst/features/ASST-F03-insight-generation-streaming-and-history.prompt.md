# ASST-F03: Insight generation, streaming and history

Module: ASST (Investor Assistance Panel)   Order: 3 of 4   Size: M
Depends on: ASST-F02   Unlocks: ASST-F04

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/asst-module.md` (ASST-A9 to A14) and the Implementation Reports of ASST-F02, ADVS (`advisory/services.py`: `MessageStream`, `_relay`, `_store`) and PLAT-F14 (`call_stream`). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All ASST tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Answer in plain English with figures, a trend, risks, sources and data age, stream the answer as it is written, and keep the history with a log of every tool call (FR10.1.3 and 10.1.4, module rules 5 to 7).

## 2. Context From Earlier Work
Exists as built:
- `platform.ai.call_stream(task, path, payload, user=)`, `ai.label_fields`, `AIUserThrottle`, `ai_budget`, `FakeAIClient.script(path, response)`.
- `advisory/services.py`: a session lock, relay of upstream events, storage after `done`, an `error` event for failures. `advisory/views.py`: how the SSE response is built. `app/routers/rag_answer.py`: the AI-side SSE format.
- `LI11_REFUSAL`; the disclaimer text "AI output is informational only and is not investment advice."

From earlier prompts: the ASST-F02 graph and events, ASST-F01 result shape.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Models `AssistantThread` and `AssistantMessage` (`module.md` §6). One thread per investor and startup, and one portfolio thread per investor (two partial unique constraints). Messages also store `refused`, `advice_refused`, `truncated`.
2. Task `assistant_answer`: tier `chat`, class `standard`, scope `information_only`, max 1,200 output tokens, streaming.
3. AI route `POST /v1/graphs/assistant` runs the F02 graph, then streams the answer. The prompt receives each tool result in `<data source="{tool}" startup="{name}" fetched_at="...">` and must finish with a machine-readable block listing the tools it used; the service strips that block from the visible text.
4. `POST /assistant/ask {question, startup_id?}` in Core (investors only) returns SSE:
   - `intent {intents, startups:[{id,name}]}`
   - `tool_call {tool, startup_id, ok}`, one per call
   - `token {text}`
   - `done {message_id, thread_id, sources, freshness_note, refused, truncated, ai_generated, advisory_scope, disclaimer, ai_model, ai_prompt_version}`
   - `error {code, message}`
5. `GET /assistant/history?startup_id=&cursor=`: newest first. No `startup_id` → the portfolio thread.
6. The last 6 messages of the thread are sent as context, inside data tags.
7. Sources are built **by code** from the F02 call log, keeping only tools with `ok=true`. If the model lists a tool that was not called, drop it and log `assistant.unknown_source`.
8. The freshness note is also built by code: "Jira data from 12 minutes ago. Notion data from 2 hours ago." Core data says "Contract data is live."

### Business and validation rules
- Question 1 to 1,000 characters after trimming. `startup_id` outside the portfolio → a normal stream whose answer is the refusal text, stored with `refused=true` (never 403: the refusal is the product behaviour).
- Missing integration: the answer says "{startup} has not connected Jira." (or Notion). This sentence is added by code when the model omits it.
- Advice questions ("should I invest in X?"): the answer starts with `LI11_REFUSAL`, followed by facts only. The first sentence is fixed text; the model writes the rest under an instruction not to recommend.
- Figures: every number in the answer must occur in the tool data, allowing for formatting and rounding. The check runs on the finished text; on failure log `assistant.unsupported_figure`, and append "Please check these figures on the progress page." The stream has already been shown, so it is not replaced.
- One question at a time per investor: 409 `assistant_busy`. The lock is released on disconnect.
- Founders and admins: 403 `forbidden_role`. The AI throttle and budget apply; over budget → the gateway's error as an `error` event.
- Nothing is stored when the stream fails before `done`.
- A thread stays readable after the investment ends, but new questions are refused.

### Non-functional
- First event within 2 s. Never log questions, answers or tool data.

### Out of scope
- Editing or deleting history, the screen (F05), voice or files.

## 4. Design
- **Sources and freshness come from the call log, not from the model**, so they are always true.
- **Same streaming shape as ADVS**, so the frontend reuses its client.

## 5. Architecture Diagrams
```mermaid
sequenceDiagram
  participant I as Investor
  participant C as Core /assistant/ask
  participant A as AI graph
  participant T as Core tools
  I->>C: question
  C->>A: question, history, user in JWT
  A-->>C: intent
  A->>T: read-only calls
  A-->>C: tool_call events
  A-->>C: tokens
  C-->>I: relayed events
  C->>C: store both messages, sources, call log
  C-->>I: done with sources and freshness
```

## 6. Implementation Steps
1. Add models, task, prompt and AI route with its `FakeLLM` scripts.
2. Move the stream helper from `advisory/services.py` into a shared module only if it can be done without changing ADVS behaviour; otherwise follow the pattern.
3. Write the Core service, views and history.
4. Run the checks and update the documents.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [ ] `python manage.py makemigrations --check` reports no changes.
- [ ] `curl -N` on `/api/v1/assistant/ask` prints `intent`, `tool_call`, `token` and `done` in that order, with sources and a freshness note.
- [ ] A non-portfolio startup gives the refusal text, no `tool_call` event, and a stored message with `refused=true`.
- [ ] "Should I invest in Acme?" starts with the refusal sentence and then gives facts.
- [ ] Closing the connection mid-answer frees the lock and stores nothing.
- [ ] `GET /assistant/history` returns the exchange with its call log; another investor sees nothing.
- [ ] `/api/v1/schema` lists `assistant_ask` and `assistant_history`.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/asst-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] `progress.md` updated
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- Files: `assistant/{models,services}.py`, `migrations/0001`, `api/{serializers,views,urls}.py`; `apps/ai/app/graphs/assistant_answer.py`, `app/routers/assistant.py`, `prompts/assistant_answer/v1.md`, `app/main.py`, `app/logging.py`; `apps/core/Dockerfile` (gthread).
- Interface: `POST /api/v1/assistant/ask`, `GET /api/v1/assistant/history`, `POST /v1/graphs/assistant`; SSE events as in section 3.
- Deviations: startup and `fetched_at` are inside each data block (the gateway tag has only `source`); errors before the first AI event are JSON errors, as in ADVS; application logs hold argument names, not values.
- Notes: sources, freshness, the missing-integration sentence and the figure check are code, in the AI service.
- Limitations: the `curl -N` smoke run was not done.
- Full suite: run once at the end over F01 to F04 together (not separately after each feature). `make lint` stops at `check-env` on two variables missing from `.env.example` that predate ASST, so ruff, format and mypy were run per app (no findings in ASST files; `makemigrations --check`: no changes).
