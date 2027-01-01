# PITCH: Startups, AI pitch conversation and investor documents

A founder creates a startup, answers nine pitch questions in a guided AI chat, and CrowdRaise turns the answers into a versioned **project context** and four generated documents (feasibility report, pitch deck, proposal, executive summary). When everything is ready and checked, the founder publishes, which makes a public pitch page that investors can read. The module also holds the document **quality gate** and **QA regression runner**, and the issuer details and **Form D** deadline tracking needed for US private offerings.

> **Where the code lives.** `apps/core/crowdraise/startups/` (Django app label `startups`). Sub-packages: `artifacts/` (generation and file rendering), `qa/` (regression runner), `management/commands/` (`qa_run`, `qa_accept_baseline`). AI prompts, gold examples and evals live in `apps/ai/prompts/` and `apps/ai/evals/`; JSON Schemas and document templates in `packages/schemas/{pitch,artifact,doc_templates,quality}/`. This README sits in `docs/04-pitch/` beside the prompts, `progress.md`, `frontend-endpoints.md`, `architecture/pitch-module.md` and `tests/README.md`.

> **How this was written.** From the code on disk plus `progress.md` and the architecture note. `progress.md` says 90 of 94 planned test IDs are written and passing and that four (T38, T50, T57, T69) are not written; the module pipeline checks are **not done**. I re-ran nothing. Items I could not confirm are marked *(unverified)*. Web screens (PITCH-F09 to F11) belong to the frontend engineer.

## Table of contents

1. [Overview](#1-overview)
2. [Project status: what works today](#2-project-status-what-works-today)
3. [System architecture](#3-system-architecture)
4. [Request lifecycles and state machines](#4-request-lifecycles-and-state-machines)
5. [Concept guide](#5-concept-guide)
6. [Endpoint reference](#6-endpoint-reference)
7. [Configuration, scheduled work, testing](#7-configuration-scheduled-work-testing)
8. [Known gaps and things to check](#8-known-gaps-and-things-to-check)

---

## 1. Overview

```text
create startup -> pitch chat (9 steps) -> project context v1 -> generate 4 documents
   -> quality check (+ one automatic regeneration) -> startup becomes "ready"
   -> issuer details -> publish -> public pitch page
```

The nine pitch steps (from `pitch_steps.py`): problem, solution, target users, market, revenue model, technology, team, funding ask, equity offered. The first four documents generated from them are the feasibility report (PDF), pitch deck (PPTX), proposal (PDF) and executive summary (PDF).

Design choices worth knowing (decisions PD-1 to PD-15 in `architecture/pitch-module.md`): the project context is **assembled by code**, not by an extra LLM call; each document is **one structured AI call** validated against a JSON Schema and rendered to a file by code; currency is always USD; facts such as the funding ask are written only by their pitch step, never by a plain PATCH.

## 2. Project status: what works today

| ID | Feature | Status | Notes |
|---|---|---|---|
| F01 | Startup CRUD and visibility | Built | `visible_to`, `get_for_viewer`, `get_owned`, `set_status`, `set_moderation` |
| F02 | Conversational pitch engine | Built | One structured AI call per turn; REST and SSE |
| F03 | Project context file | Built | Versioned by content hash |
| F04 | Artifact framework and jobs | Built | Registry of kinds, background jobs, list, download |
| F05 | Feasibility report (content and PDF) | Built | Score and verdict computed in code |
| F06 | Pitch deck (content and PPTX) | Built | python-pptx |
| F07 | Proposal and executive summary (PDF) | Built | ReportLab |
| F08 | Publish and public pitch API | Built | Needs all documents ready, owner active; issuer details optional |
| F09, F10, F11 | Web screens | Frontend engineer | Not tracked here |
| F12 | Gold examples and quality checker | Built | Code checks + AI rubric, one regeneration, flagging |
| F13 | Regression set and QA gate | Built | `make qa-docs`, `make qa-live`, baseline acceptance |
| F14 | Issuer details and Form D tracking | Built | EIN encrypted, reminders |
| Tests | `tests/README.md` (PITCH-T01 to T94) | In progress | 90 of 94 written and passing per `progress.md`; T38, T50, T57, T69 not written |
| Module | `pitch.module.prompt.md` pipeline checks | **Not done** | |

Test files on disk: `startups/tests/test_{artifacts,context,issuer,pitch,publish,qa_gate,quality,startups}.py`.

## 3. System architecture

### 3.1 High-level architecture

```mermaid
flowchart TB
  subgraph Callers["Callers"]
    FOUNDER["Founder (role founder, active)"]
    VIEWER["Any signed-in active user<br/>(public pitch page)"]
    ADMIN["Admin / ops<br/>qa_run, qa_accept_baseline"]
    EVT["Events from other modules<br/>pitch.*, startup.updated,<br/>contract.state_changed, job.failed"]
  end

  subgraph PITCH["crowdraise.startups"]
    direction TB
    VIEWS["views.py + urls.py<br/>REST and SSE"]
    SVC["services.py<br/>CRUD, status machine,<br/>visible_to, moderation"]
    PE["pitch.py + pitch_steps.py<br/>sessions, AI turns, step edits,<br/>force-complete"]
    CTX["context.py<br/>build, hash, version, markdown"]
    ART["artifacts/<br/>registry, service, generation,<br/>templates, feasibility, deck,<br/>proposal, summary, pdf_common"]
    QUAL["quality.py<br/>code checks, AI rubric, flag"]
    PUB["public.py + publish_checks.py<br/>publish, public view"]
    ISS["issuer.py<br/>issuer fields, EIN, Form D"]
    QA["qa/<br/>offline + live regression runner"]
    HND["events.py<br/>subscribers"]
  end

  subgraph PLAT["PLAT"]
    AIC["ai.structured / complete / stream"]
    JOBS["jobs"]
    FILES["files.put_bytes + access rule pitch_artifact"]
    AUD["audit"]
    OUT["events + notify"]
    BUD["ai_budget policy"]
    CRY["EncryptedTextField (EIN)"]
  end

  AISVC["AI service tasks:<br/>pitch_turn, pitch_step_extract,<br/>artifact_feasibility / deck / proposal / summary,<br/>artifact_section_regenerate, artifact_quality_check"]
  ONBD["ONBD founder profile<br/>profiles.get_profile"]
  PG[("Postgres")]
  S3[("S3 / MinIO")]

  FOUNDER --> VIEWS
  VIEWER --> VIEWS
  ADMIN --> QA
  EVT --> HND
  VIEWS --> SVC & PE & CTX & ART & PUB & ISS
  PE --> AIC --> AISVC
  PE --> CTX
  CTX --> ONBD
  ART --> JOBS
  ART --> AIC
  ART --> QUAL --> AIC
  ART --> FILES --> S3
  ART --> BUD
  ISS --> CRY
  SVC & PE & ART & PUB & ISS & CTX --> AUD
  SVC & PE & ART & PUB & CTX --> OUT
  HND --> CTX
  HND --> ISS
  HND --> ART
  QA --> QUAL
  SVC --> PG
```

### 3.2 Data model

```mermaid
erDiagram
  USER ||--o{ STARTUP : owns
  STARTUP ||--|| PITCH_SESSION : has
  STARTUP ||--o{ PROJECT_CONTEXT : versions
  STARTUP ||--o{ ARTIFACT : generates
  ARTIFACT }o--|| DOCUMENT : "file (kind pitch_artifact)"
  ARTIFACT }o--o| JOB : "generated by"
  STARTUP {
    uuid id PK
    uuid owner_id FK
    string name
    string slug UK
    string industry
    string stage
    string status "draft, pitching, ready, published, funded, closed"
    string moderation_state "visible, hidden, removed"
    bigint funding_ask_minor "set by pitch step"
    string currency "USD"
    decimal equity_offered_pct "set by pitch step, 0 to 100"
    string live_demo_url "set by POC module later"
    string legal_entity_name
    string entity_state
    text ein "encrypted"
    string form_d_reference
    timestamptz form_d_filed_at
    timestamptz form_d_due_at
    int version "optimistic locking"
  }
  PITCH_SESSION {
    uuid id PK
    json steps "key, status, followups, forced"
    json answers "text, structured, draft"
    json transcript
    smallint progress_pct
    string current_step
    timestamptz completed_at
  }
  PROJECT_CONTEXT {
    uuid id PK
    int version "unique per startup"
    json content
    text markdown
    string source_hash "sha256 of canonical content"
  }
  ARTIFACT {
    uuid id PK
    string kind "feasibility, deck, proposal, summary"
    int version "unique per startup and kind"
    int context_version
    json content
    string format "pdf, pptx"
    string status "queued, generating, ready, failed"
    json quality "status, attempts, scores, weak_sections"
    string template_version
    bool ai_generated
    string ai_model
  }
  QA_RUN {
    uuid id PK
    string run_id UK
    string mode "offline, live"
    decimal mean_weighted
    bool passed
    json report
  }
```

## 4. Request lifecycles and state machines

### 4.1 Startup status machine

From `services.ALLOWED_TRANSITIONS`. Every change goes through `set_status`, which locks, audits and emits `startup.status_changed`.

```mermaid
stateDiagram-v2
  [*] --> draft: POST /startups
  draft --> pitching: first pitch turn
  pitching --> ready: all four documents ready for the latest context
  ready --> published: POST /startups/{id}/publish
  published --> funded
  published --> closed
  funded --> closed
  closed --> [*]
```

`funded` and `closed` have no code that sets them in this module; later modules (contracts, funding) are expected to *(unverified)*.

### 4.2 One pitch turn

```mermaid
sequenceDiagram
  autonumber
  participant F as Founder
  participant V as PitchView (throttle 20/min)
  participant P as pitch.py
  participant AI as ai.structured (task pitch_turn)
  participant DB as PitchSession + Startup
  participant CX as context.py

  F->>V: POST /startups/{id}/pitch {message, step?} (?stream=1 for SSE)
  V->>P: turn_lock(startup) so turns cannot overlap (90 s lock)
  P->>P: message 1 to 4000 chars; step must be current or completed, not pending
  P->>AI: structured turn with step schema, transcript, founder profile facts
  AI-->>P: reply, sufficient flag, structured_answer or draft_answer
  P->>P: if sufficient, validate structured_answer against the step JSON Schema; if invalid treat as not sufficient
  P->>DB: append transcript, update answer (text, structured or draft), followups++ if not sufficient
  alt sufficient
    P->>DB: complete step, move to next, copy funding_ask / equity_offered onto the Startup
  end
  alt startup was draft
    P->>DB: set_status draft -> pitching
  end
  alt all 9 steps completed
    P->>CX: ensure_version (new ProjectContext if content hash changed)
    P->>DB: audit + outbox pitch.completed
  end
  P-->>F: reply, step_status, progress_pct, next_step, can_force_complete (after 2 follow-ups)
  Note over F,P: stream=1 sends the already validated reply in chunks as SSE token events, then done with the full JSON
```

Nothing is stored if the AI call fails. A founder can edit an answer (`PATCH .../pitch/steps/{key}`) or force-complete a step after two unanswered follow-ups.

### 4.3 Context versioning

```mermaid
flowchart LR
  A["pitch.completed"] --> R["_refresh(startup)"]
  B["pitch.answer_edited"] --> R
  C["startup.updated with name, tagline, industry, stage,<br/>funding_ask_minor or equity_offered_pct changed"] --> R
  R --> D["context.build: startup record + structured answers + founder profile"]
  D --> E{"canonical hash equals latest version?"}
  E -->|yes| F["no new version"]
  E -->|no| G["new ProjectContext version N+1 + markdown<br/>audit context.versioned, outbox context.versioned"]
```

Documents record the `context_version` they were generated from; only documents for the **latest** context count as ready.

### 4.4 Generating documents

```mermaid
sequenceDiagram
  autonumber
  participant F as Founder
  participant A as artifacts/service.py
  participant J as jobs (Celery)
  participant G as spec.content_fn (AI)
  participant Q as quality.evaluate
  participant R as spec.render_fn
  participant S as files.put_bytes
  participant EV as audit, events, notify

  F->>A: POST /startups/{id}/generate  (or POST /startups/{id}/artifacts/{kind})
  A->>A: need a context; no document of that kind already active (409 generation_in_progress);<br/>deck, proposal, summary need a ready feasibility of the same context (409 feasibility_required);<br/>AI budget must allow it
  A->>A: create Artifact row (version+1, queued), start job pitch.artifact
  A-->>F: 202 {jobs: [{kind, job_id, artifact_id}]}
  J->>A: run_job
  A->>G: one structured AI call, all slots in one JSON object
  A->>Q: code checks (placeholders, missing facts ...)
  alt flagged by code checks or rubric, and AI allowed
    A->>G: ONE regeneration with weak sections as feedback
    A->>Q: evaluate again (attempts = 2)
  end
  A->>R: render PDF or PPTX from validated content
  A->>S: store as document kind pitch_artifact (virus scan path)
  A->>A: status ready, save quality result
  A->>EV: audit artifact.generated + artifact.quality_checked, outbox artifact.ready, notify
  opt flagged
    A->>EV: outbox artifact.flagged + notify "needs a look before you publish"
  end
  opt kind is feasibility
    A->>A: enqueue the other three documents
  end
  A->>A: if all four kinds ready for latest context and startup is pitching -> status ready
```

On failure the row becomes `failed` with an error code; a `job.failed` event for kind `pitch.artifact` also marks queued rows failed. `POST /artifacts/{id}/recheck` re-runs only the quality check (throttled to 5 per hour).

### 4.5 Quality check

```mermaid
flowchart TD
  A["content from the model"] --> B["code checks (placeholders like TBD / lorem ipsum,<br/>facts that must match the context and feasibility)"]
  B -->|issues| F["status flagged, reason code_checks"]
  B -->|none| C{"AI budget allows 'reducible' tasks?"}
  C -->|no| U["status unchecked, reason ai_degraded"]
  C -->|yes| D["AI rubric: scores 1 to 5 on six dimensions"]
  D -->|bad answer| U2["status unchecked, reason from error"]
  D --> E{"weighted >= 3.5, every dimension >= 3, grounding >= 4?"}
  E -->|yes| P["status passed"]
  E -->|no| F
```

Weights (`quality.WEIGHTS`): grounding 30, specificity 20, consistency 15, completeness 15, investor usefulness 10, clarity 10. Pass defaults: weighted 3.5, minimum dimension 3, minimum grounding 4 (`DEFAULTS`; a platform setting with these keys exists, see `settings_registry.py`). Publishing with a flagged document needs `reviewed_flagged=true` (`FLAGGED_PUBLISH_MODE = "confirm"`).

### 4.6 Publishing

```mermaid
sequenceDiagram
  autonumber
  participant F as Founder
  participant P as public.publish
  participant C as publish_checks
  participant ST as set_status
  participant EV as audit + events

  F->>P: POST /startups/{id}/publish {reviewed_flagged?}
  P->>P: lock Startup; refuse if already public (409 illegal_transition)
  P->>C: run all checks
  Note over C: status_ready, artifacts_ready (all 4 for latest context), owner_active (active founder),<br/>flagged_reviewed
  alt any missing
    P-->>F: 409 not_ready_to_publish {missing: [...]}
  else all ok
    P->>ST: ready -> published, set published_at
    P->>EV: audit startup.published, outbox startup.published
    P-->>F: 200
  end
```

`GET /startups/{id}/public` serves a public view (owner shown as "First L.", structured pitch answers, documents list with download endpoints, the feasibility score and verdict labelled `advisory_scope: information_only`). The owner may open it on a non-public startup and gets `preview: true`; everyone else gets 404 unless the startup is public and `moderation_state = visible`.

### 4.7 Form D clock

```mermaid
sequenceDiagram
  autonumber
  participant C as contract.state_changed event (from CNTR, not built yet)
  participant I as issuer.py
  participant B as beat startups.form_d_reminders 09:00 UTC
  participant F as Founder

  C->>I: payload to is a first-sale state -> start_clock(startup_id)
  I->>I: set form_d_due_at = now + 15 days (once), audit startup.form_d_due
  I->>F: notify form_d.reminder "Form D is due within 15 days"
  B->>I: send_reminders
  I->>F: day 10 -> "due soon"; at or past due -> "overdue" (while not filed)
  F->>I: POST /startups/{id}/form-d {reference, filed_at}
  I->>I: 409 form_d_not_due if no clock yet; date not in the future; audit startup.form_d_recorded
```

The subscriber exists, but nothing emits `contract.state_changed` yet *(CNTR is not built)*, so the clock cannot start outside tests.

### 4.8 QA regression gate

```mermaid
flowchart LR
  A["make qa-docs (offline) / make qa-live"] --> B["load fixtures from ai/evals/regression"]
  B --> C["for each registered stage run offline or live check per fixture"]
  C --> D["mean weighted score across fixtures"]
  D --> E{"live mode: compare to accepted baseline"}
  E --> F["gate passes if every fixture passes and mean drop is not more than 0.3"]
  F --> G["write JSON report + QaRun row"]
  G --> H["manage.py qa_accept_baseline to accept a new baseline"]
```

## 5. Concept guide

**Context is the single source of truth.** Documents are generated from a `ProjectContext` version, never from live startup fields, so a document always says which facts it was built on (`context_version`). If the context changes later, older documents stay but are no longer "ready for the latest context".

**Templates and schemas.** `packages/schemas/doc_templates/<kind>.v1.json` define sections and slot limits; `packages/schemas/artifact/<kind>.v1.json` define what the model must return. Both are versioned and `templates.validate_all()` runs at app start.

**Labelling.** Everything the AI wrote carries `ai_generated`, `ai_model`, `ai_prompt_version`; public responses are marked `ai_generated: true` and the analysis `advisory_scope: information_only`.

**Visibility.** `visible_to(user)` = own startups plus public ones (`published`, `funded`, `closed`) that are `moderation_state=visible`; admins see all. A startup that is not visible to you returns 404, never 403.

**Moderation.** `set_moderation(...)` is for the admin module (ADMN, not built): states `visible`, `hidden`, `removed`.

**Files.** Generated documents are stored with kind `pitch_artifact`; the access rule lets anyone who may see the startup read them.

**Permissions.** Startup routes require an active founder (`HasRole("founder")`); other roles get `403 forbidden_role` on list/create. Public view and document download are available to any signed-in active user who can see the startup.

**Throttles** (settings): pitch turn 20/min, EIN reveal 10/hour, artifact recheck 5/hour.

## 6. Endpoint reference

All under `/api/v1/` (from `startups/urls.py`).

| Method and path | Purpose |
|---|---|
| `GET/POST /startups`, `GET/PATCH/DELETE /startups/{id}` | CRUD (delete only in draft: `startup_not_draft`) |
| `GET/POST /startups/{id}/pitch` (`?stream=1`) | Read session, send a turn |
| `PATCH /startups/{id}/pitch/steps/{key}`, `POST .../steps/{key}/force-complete` | Edit or force a step |
| `GET /startups/{id}/context`, `GET /startups/{id}/context/versions`, `GET .../versions/{v}` | Project context |
| `POST /startups/{id}/generate`, `POST /startups/{id}/artifacts/{kind}`, `GET /startups/{id}/artifacts`, `GET /artifacts/{id}`, `GET /artifacts/{id}/download`, `POST /artifacts/{id}/recheck` | Documents |
| `GET/PATCH /startups/{id}/issuer`, `GET /startups/{id}/issuer/ein`, `POST /startups/{id}/form-d` | Issuer and Form D |
| `POST /startups/{id}/publish`, `GET /startups/{id}/public` | Publish and public pitch |

`docs/04-pitch/frontend-endpoints.md` has the contract notes written for the frontend engineer. Error codes added by this module: `startup_not_draft`, `force_complete_too_early`, `step_not_editable`, `pitch_incomplete`, `generation_in_progress`, `feasibility_required`, `not_ready_to_publish`, `form_d_not_due`, `unknown_artifact_kind`, `illegal_transition`.

## 7. Configuration, scheduled work, testing

Settings: `THROTTLE_PITCH_TURN` (20/min), `THROTTLE_EIN_VIEW` (10/hour), `THROTTLE_ARTIFACT_RECHECK` (5/hour), `PITCH_DEMO_FAKE_COMPLETE` (dev only: with fake providers every turn is answered "sufficient" using the step schema's example), `EVALS_DIR`. Per-task model overrides such as `AI_MODEL_ARTIFACT_QUALITY_CHECK` are mentioned in the architecture note *(unverified in code)*.

Beat: `startups.form_d_reminders` daily at 09:00 UTC.

Commands:

```sh
make qa-docs                              # offline regression (no model calls)
make qa-live                              # live regression (needs a real model key)
cd apps/core && uv run python manage.py qa_run --help
cd apps/core && uv run python manage.py qa_accept_baseline --help
cd apps/core && uv run pytest crowdraise/startups
```

The full test catalogue (PITCH-T01 to T94) is in `docs/04-pitch/tests/README.md`.

## 8. Known gaps and things to check

- **Live AI path not exercised.** All generation and QA in the repo history ran against fake AI responses; the live regression (`make qa-live`) needs a model key *(unverified whether it was ever run)*.
- **Form D clock never starts yet:** it depends on `contract.state_changed` from CNTR.
- **`funded` / `closed`** statuses have no setter in this module.
- **Four planned tests are not written** (T38, T50, T57, T69; reasons in section 10 of the test README) and the pipeline checks are not run.
- **Moderation, POC and Admin integrations** (`set_moderation`, `set_live_demo_url`) have no callers yet because ADMN and POC are not built.
- **Public view audience:** the public pitch API is open to any signed-in active user; I did not find investor-only or accreditation gating on it *(by design per the spec? unverified)*.
- I did not read the document-content functions (`feasibility.py`, `deck.py`, `proposal.py`, `summary.py`) end to end, so section-level content rules are not described here.
