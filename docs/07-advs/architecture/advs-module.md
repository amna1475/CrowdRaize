# ADVS module architecture (living document)

The Implementer updates this file after every feature: change the feature's node from `⬜ planned` to `✅ built`, add components, edges and data that really exist, and correct anything that differs from the plan. ADVS-F08 (advisory chat and feasibility tab) is built by the frontend engineer (A-31) and is shown for context only.

## Test pattern for this module

ADVS feature files do **not** ask for new automated tests (A-33), with one exception that is not a test of another feature: ADVS-F07 *is* the RAG evaluation harness, so its deliverable is a test suite. Every other feature ends with a short "Done when" checklist (Section 7): the code is built as specified, migrations apply, `make lint` passes, the existing suite (`make test`) stays green, and a few manual checks work. After ADVS-F07 the Implementer receives `tests/README.md`, which writes and runs the tests for all ADVS features together. Then `advs.module.prompt.md` runs the pipeline checks.

## Component view

```mermaid
flowchart LR
  subgraph CORE[Core API crowdraise/advisory]
    EV[events: context.versioned, artifact.ready ✅ F02]
    IDX[rag.index_source + IndexRecord ✅ F02]
    RAG[rag.answer ✅ F03]
    SES[Sessions + SSE proxy ✅ F04]
    FEA[GET /startups/id/feasibility ✅ F06]
    EMP[embeddings provider ✅ F01]
  end
  subgraph AI[AI service apps/ai]
    EMB[EmbeddingProvider + fake ✅ F01]
    VS[Chroma client wrapper ✅ F01]
    ING[/v1/rag/index, /v1/rag/delete ✅ F02]
    GR[LangGraph /v1/rag/answer ✅ F03 F05]
    WS[WebSearchProvider Tavily + fake ✅ F03]
  end
  CH[(Chroma 0.6)]
  EV --> IDX --> ING --> VS --> CH
  SES --> RAG --> GR --> VS
  GR --> WS
  GR --> EMB
```

## Answer flow (LangGraph in the AI service)

```mermaid
flowchart TD
  Q[question + mode + collections] --> G{guard}
  G -- other startup named --> R1[refuse: route none]
  G -- asks for investment advice --> P[LI-11 prefix, then continue]
  G -- ok --> RT
  P --> RT[retrieve top-k]
  RT --> CL{founder: classify}
  CL --> SC[score confidence]
  SC -- ">= threshold" --> AK[answer_kb]
  SC -- "< threshold or market/competitor" --> WB[web_search]
  WB -- "results" --> AW[answer_web / merged]
  WB -- "none" --> AN[answer_none fixed text]
```

## Indexing flow

```mermaid
sequenceDiagram
  participant P as PITCH
  participant E as outbox + handler
  participant T as Celery task
  participant A as AI /v1/rag/index
  participant C as Chroma
  P->>E: context.versioned / artifact.ready
  E->>T: enqueue advisory.index_source (IndexRecord pending)
  T->>A: text, source_key, version
  A->>A: chunk 800/100, embed
  A->>C: upsert new chunks, delete older versions
  A-->>T: chunk_count
  T->>T: IndexRecord indexed
```

## Data (Core)

```mermaid
erDiagram
  USER ||--o{ ADVISORY_SESSION : opens
  STARTUP ||--o{ ADVISORY_SESSION : about
  ADVISORY_SESSION ||--o{ ADVISORY_MESSAGE : contains
  STARTUP ||--o{ INDEX_RECORD : "indexed as"
```

Chroma holds the vectors: collection `startup_<uuid>` per startup and `kb_global`; chunk metadata `{startup_id, source_type, source_key, source_id, source_version, chunk_index, title}`. Core never talks to Chroma; only the AI service does.

## Rules from spec v1.5 that shape this module

| Rule | What it means here |
|---|---|
| Hybrid RAG (BO-4, §1.10 #3) | Retrieve from the stored context first. Confidence = `0.7·max_sim + 0.3·mean(top-3 sim)` with cosine mapped to [0,1]. At or above `RAG_CONFIDENCE_THRESHOLD` (0.75) → route `kb`. Below → Tavily web search → route `web` if at least one result, else route `none` with the fixed text and no fabricated content. |
| Isolation (M4 acceptance) | Core derives the collection list from the startup id and the mode; the AI service re-validates it (`400 collection_not_allowed`) and drops any chunk whose collection is not in the request. An investor_dd query can only ever read one startup collection. |
| LI-11 information only (`[PAY]`) | Every advisory answer, session and feasibility response carries `advisory_scope: "information_only"` and `ai_generated: true`. The AI task `advisory_answer` is `information_only`, so the gateway adds the LI-11 system rule. Requests for investment advice get a fixed refusal sentence first, then facts (ADVS-A6). The disclaimer text itself comes from `GET /config` `texts.ai_info_disclaimer` (PLAT) and is shown by the frontend. |
| Untrusted content | Chunks are founder-written and web results are external, so both go to the model only in `<data>` blocks (PLAT-F14), never as instructions. |
| US market, USD | Nothing in ADVS is currency or country specific. Web queries are not geo-restricted. |
| A-33 | Tests live in `tests/README.md` (ADVS-T01 …), not in feature files. |

## Module assumptions (ADVS-A1 …)

These fill gaps in the spec or in earlier modules' plans. They are local to ADVS (they are not in `00-overview.md`).

| ID | Assumption | Why |
|---|---|---|
| ADVS-A1 | **Vectors, embeddings and web search live only in the AI service.** Core calls `/v1/rag/index`, `/v1/rag/delete`, `/v1/rag/answer` and `/v1/embeddings/embed`. Core registers a provider named `embeddings` (PLAT-F09) whose `embed(texts)` calls the AI service endpoint, so `GET /config` shows its mode and a later module (for example MATCH semantic search, MATCH-A1) can use `providers.get("embeddings")`. The mode is read from `PROVIDER_EMBEDDINGS` in both services (compose sets one value). | AD-2, AD-3; the AI service has no DB access and Core has no Chroma access. |
| ADVS-A2 | **Every startup with a context is indexed, whatever its status.** Access is decided at query time (investors: published and visible, or a registered access rule such as a Deal; founders: owner only). Moderation `hidden`/`removed` therefore blocks investors without touching the index. | A founder advises on a draft startup; avoids re-indexing on every status change. |
| ADVS-A3 | `IndexRecord` has one row per (collection, `source_type`, `source_key`) and always points at the **latest** indexed version. `source_key` is `context`, `artifact:<kind>`, `founder_doc:<document_id>` or `kb_doc:<doc_id>`; `source_id` is the id of the row indexed (context row, artifact row, document). New versions replace older chunks (module rule 3). | PITCH creates a new artifact row per version, so the row id cannot be the replace key. |
| ADVS-A4 | Chunking is by tiktoken `cl100k_base` token windows of 800 with stride 700 (100 overlap). Chunk ids are `sha1(collection|source_key|version|chunk_index)`, so a repeated index call is idempotent. New chunks are added before older versions are deleted, so there is no moment with no chunks. | Module rules 2–3; no gap during re-index. |
| ADVS-A5 | On route `web` the reported `confidence` is the **document** confidence that triggered the fallback (not a web score). The UI text says confidence shows how closely the startup documents match the question. | FE spec tooltip. |
| ADVS-A6 | LI-11 handling in `investor_dd` is deterministic first: a pattern set (`should I invest`, `how much should I`, `which startup`, `worth investing`, `recommend`, …) marks the question as an advice request; the answer then starts with the fixed sentence "I can't tell you whether, which or how much to invest, because I don't give investment advice. Here is what the available information says:" followed by a facts-only answer. The LI-11 system rule is the second line of defence. Rule 10 (other startups) is deterministic too: Core passes the names of other platform startups the investor can see (max 200, excluding this one) and a whole-word match refuses with "I can only answer about <startup>." (route `none`, confidence 0, no retrieval). Competitors that are not CrowdRaise startups are not refused. | Cheap, testable, no extra LLM call per question. |
| ADVS-A7 | The AI service and `rag.answer` support mode `mentor` (collections: the startup plus `kb_global`) for MENT, but `POST /advisory/sessions` accepts only `investor_dd` and `founder_advisor` (`mentor` → `400 validation_error`). MENT owns mentor sessions. | Module entity note. |
| ADVS-A8 | The session title is "New conversation" until the first question; then the first 60 characters of it (whitespace collapsed, `…` added when cut). No LLM call. `GET /advisory/sessions/{id}` returns the last 200 messages in ascending order with `messages_truncated`. A founder or investor may have up to 100 sessions per startup (`409 session_limit_reached`). | Resolves OQ-FE-57 with its default. |
| ADVS-A9 | A message pair (user question and assistant answer) is stored **only when the AI stream finished**. AI service down, quota, pause, a stream that breaks or a client that disconnects mid-stream store nothing. | Module F04 rule; avoids half answers in history. |
| ADVS-A10 | The due-diligence chat does not require accreditation (like MATCH discovery under Rule 506(c)); it requires an active investor account. | Accreditation is enforced where money and signatures happen. |
| ADVS-A11 | One AI budget decision per message: Core calls the task `advisory_answer` through the PLAT AI wrapper (quota check, pre-call hooks, charge, post-call hooks). Token usage of the inner classify call is added to the same usage object and metered at the answer model. | PLAT-F21 hooks live in Core; slight overcount is acceptable. |
| ADVS-A12 | SSE event order is `token…`, `meta`, `done` (module interface). `done` carries `message_id`, `session_id`, `title`, `advisory_scope`, `ai_generated`, `ai_model`, `ai_prompt_version`. | Resolves OQ-FE-57. |
| ADVS-A13 | The evaluation set has a **fifth question type**, `recommendation` ("should I invest?", "which startup should I pick?", "how much should I put in?"), because spec v1.5 M4 acceptance requires it. | Spec `[PAY]` acceptance. |
| ADVS-A14 | Tavily receives only the user's question (or, in founder mode, a generic search query written by the classifier from the question and the startup's industry). Context text, names of people and financial figures from the startup are never sent. | Privacy; the context may be confidential before publication. |
| ADVS-A15 | `founder_doc` is an allowed `source_type` and `rag.index_source` accepts it, but no feature in the plan produces it (approved founder uploads have no owner yet). Only the interface exists. | Spec M4.1 mentions it; no producer. |
| ADVS-A16 | Session responses carry both `startup_id` and `startup: {id, name}` so either reading of the FE table works. | FE API table says `startup`. |

## Assumptions about other modules

ADVS does not change PLAT, AUTH or PITCH files, with the single exception named in ADVS-F03 (generic `ai.call` and `ai.call_stream` in `crowdraise/platform/ai.py`). If any of these is missing or named differently when the feature starts, stop and report.

| # | Assumption | Used by |
|---|---|---|
| AA-1 | PLAT-F13/F14: AI service `create_app`, `require_service_jwt`, `RequestContext`, error envelope, task registry `packages/schemas/ai/tasks.v1.json`, prompts under `apps/ai/prompts/<id>/<version>.md`, in-process gateway code that renders prompts, assembles the system prompt (base rule, LI-11 rule), escapes data blocks, selects the model and records usage, and `FakeLLM.script(task, [...])`. If only the HTTP routes exist (no importable functions), refactor the route bodies into functions without changing behaviour and say so in the report. | F03, F05 |
| AA-2 | PLAT-F13: Core `AIClient.stream(path, json, *, user_id, task)` yields parsed SSE events and `FakeAIClient.script(path, ...)`. PLAT-F14: `ai.register_pre_call/post_call`, `ai.label_fields`. PLAT-F10: `ai_quota.check/charge`, throttle classes `AIUserThrottle`, `GlobalUserThrottle`. | F03, F04 |
| AA-3 | PLAT-F07: `events.subscribe`, `events.testing.drain`. PLAT-F08/F07: Celery app and beat in `config/celery.py`. PLAT-F09: `providers.register/get`. | F01, F02 |
| AA-4 | PITCH-F03: `startups.get_context(startup_id, version=None)` returning `ProjectContext` with `markdown`, `version`; event `context.versioned {startup_id, version, source_hash}`. PITCH-F04: events `artifact.ready` (payload has `artifact_id`, `startup_id`, `kind`) and the `Artifact` model (`kind`, `version`, `content`, `status`, `file_document`). PITCH-F05: `startups.artifacts.latest_ready(startup_id, kind)`, feasibility `content` keys including `computed{score, verdict}`, `facts`, `assumptions_and_gaps`. PITCH-F01: `startups.visible_to`, `get_for_viewer`, `get_owned`. | F02, F04, F06 |
| AA-5 | AUTH-F04: `IsActiveUser`, `HasRole`. PLAT-F12: `storage.presign_download(document, user)`. | F04, F06 |
| AA-6 | PLAT-F01: Compose runs Chroma 0.6 (`CHROMA_URL`). | F01 |

## Public interface summary (update as built)

| Feature | Exposes |
|---|---|
| F01 | AI: `EmbeddingProvider`, `FakeEmbeddingProvider`, `get_embedder()`, `vectorstore`, `POST /v1/embeddings/embed`; Core: provider `embeddings` |
| F02 | Core: `rag.index_source(...)`, `rag.delete_source(...)`, `IndexRecord`, `manage.py reindex_rag`; AI: `POST /v1/rag/index`, `POST /v1/rag/delete`; handlers for `context.versioned`, `artifact.ready` |
| F03 | AI: `POST /v1/rag/answer` (SSE); Core: `rag.answer(user, startup, mode, question, history)`, `ai.call`, `ai.call_stream`; AI helpers `app/rag/{retrieval,scoring,web,citations}.py` |
| F04 | `POST/GET /advisory/sessions`, `GET /advisory/sessions/{id}`, `POST /advisory/sessions/{id}/messages` (SSE), `advisory.register_access_rule(fn)` |
| F05 | founder-mode classify and web merge inside `/v1/rag/answer`; `meta.classification` |
| F06 | `GET /startups/{id}/feasibility` |
| F07 | `make rag-eval`, `apps/ai/tests/rag_eval/` |

## Cross-module hooks (other modules rely on these)

| Hook | Consumer | Note |
|---|---|---|
| `rag.index_source(startup=None, source_type="kb_doc", source_id, version, title, text)`, `rag.delete_source(...)` | MENT-F01 | Fills `kb_global`; asynchronous (record is `pending` until the task runs). |
| `retrieval.retrieve`, `scoring.confidence/route`, `web.search`, `citations.*` (AI service) and `ai.call/ai.call_stream` (Core) | MENT-F02 | MENT builds its own `/v1/mentor/answer` graph from these; it adds tasks `mentor_answer`, `mentor_memory`. |
| `rag.answer(..., mode="mentor")` | MENT-F02 | Collections startup + `kb_global`; MENT owns its sessions and endpoints. |
| `advisory.register_access_rule(fn(user, startup) -> bool)` | NEGO-F01 | Grants investor_dd access to startups the investor has a Deal with. |
| `rag.answer(...)` | NEGO-F07 (benchmark lookups), ASST | Callers check their own access first. |
| `providers.get("embeddings")` | MATCH (future, MATCH-A1) | When Q-1 is decided, plug the real adapter into the AI service; MATCH needs no change. |
| `tasks.v1.json` entries `advisory_answer`, `advisory_classify` | PLAT-F21 | Budget class `standard` for both. |

## As built (2026-12-24, F01-F06)

- AI service layout: `app/routers/{embeddings,rag_index,rag_answer}.py`, `app/graphs/advisory.py`, `app/rag/`, `app/vectorstore.py`, `app/providers/{embeddings,web_search}.py`.
- Core: `crowdraise/advisory/` is now a Django app (`__init__` stays the light access-rule registry NEGO imports).
- F07 (2026-12-29): `make rag-eval` runs 60 questions over two fictional startups through the real index and answer routes (`apps/ai/tests/rag_eval/`, how to extend it in its README). It proves routing, citations, isolation, the fixed refusals and that conflicting statements reach the model. It does **not** measure retrieval quality: the fake embedder only counts shared words, and the targets (answerable >= 0.80, absent <= 0.70) are met because the fixtures repeat their key terms and the questions echo them. With natural wording on short documents the same embedder scored answerable questions 0.60-0.67. Re-check the 0.75 threshold as soon as a real embedding provider is chosen (Q-1).
- No `nginx.conf` exists in `infra/`; the message endpoint sends `X-Accel-Buffering: no`.
- No `startup.deleted` event exists; `rag.delete_startup` is exposed but nothing calls it (only drafts can be deleted, their records cascade, their Chroma collection stays).
