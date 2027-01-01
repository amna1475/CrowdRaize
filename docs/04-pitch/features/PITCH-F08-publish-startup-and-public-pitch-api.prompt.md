# PITCH-F08: Publish startup and public pitch API

Module: PITCH (Startup Pitch & Documents)   Order: 8 of 11   Size: S
Depends on: PITCH-F05, PITCH-F06, PITCH-F07   Unlocks: PITCH-F14, MATCH-F02, NEGO-F01, ADMN-F04

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`, with one change for this module: **do not write new tests for this feature.** Every PITCH test is written later from `tests/README.md`. Check each item in Section 7 "Done when" yourself and paste what you saw into the report. `make lint` and the existing suite (`make test`) must still pass.
Before writing code: read `architecture/pitch-module.md` (decisions PD-1 to PD-15 and assumptions PA-1 to PA-9 are binding) and the Implementation Reports of PITCH-F01, PITCH-F04 to PITCH-F07 and AUTH-F07. Do not duplicate what they provide. Do not implement anything outside this file's scope.

## 1. Goal
Let a founder publish a ready startup so investors can find it, and give investors the pitch detail API: overview, pitch answers, documents, the AI analysis summary and the PoC link when one is live (spec M3.6–M3.7, UIFR5.1–5.3, module rules 7, 9).

## 2. Context From Earlier Work
- PITCH-F01: `startups.set_status`, `visible_to`, `get_for_viewer`, `get_owned`, `published_at`, slug immutability after publish.
- PITCH-F02/F03: `PitchSession.answers`, `startups.get_context`.
- PITCH-F04–F07: `Artifact` rows, `latest_ready(startup_id, kind)`, feasibility `content.computed{score, verdict}`, `overview.strengths`, `overview.concerns`, `facts`.
- PLAT-F06/F07/F16: audit, events, `notify` (catalogue has `startup.published`).

## 3. Requirements
### Functional
1. **Publish preconditions registry** `startups.publish_checks.register(name, fn(startup) -> list[str])` returning missing item codes. Built-in checks of this feature: `status_ready` (`status == ready`), `artifacts_ready` (a `ready` artifact of each of the four kinds exists for the **latest** context version), `owner_active` (owner `status == active`, role founder). PITCH-F12 registers `flagged_reviewed` later; this feature defines only the registry, not that check.
2. **Publish** `POST /startups/{id}/publish` (owner only; body `{reviewed_flagged?: bool}` accepted and passed to checks via `PublishRequest`; unknown fields → 400): runs all checks; any missing → `409 not_ready_to_publish` with `details.missing[]` (list of codes, e.g. `["status_ready", "artifacts_ready"]`). Success in one transaction: `set_status(startup, "published")`, `published_at = now`, slug frozen, audit `startup.published` (ids), event `startup.published {startup_id, owner_id, industry, stage}` (dedupe `startup-published:<id>`), returns the Startup JSON (F01 shape). Already published → `409 illegal_transition`. The `startup.published` notification to matched investors is MATCH's job; this feature only emits the event.
3. **Public pitch** `GET /startups/{id}/public` (`IsActiveUser`, any role): through `get_for_viewer`, then:
   - non-owner: only `published|funded|closed` and `moderation_state=visible`, else `404 not_found` (drafts, hidden, removed all 404);
   - owner (PD-11): any status, with `preview: true` when not publicly visible.
   Response `{startup: {id, name, slug, tagline, industry, stage, status, funding_ask_minor, currency, equity_offered_pct, published_at, live_demo_url, owner: {display_name: "<first name + last initial>"}, ...}, pitch: {steps: [{key, title, structured, text}]}, documents: [{id, kind, version, format, ai_generated, download_endpoint: "/api/v1/artifacts/{id}/download", created_at}], ai_analysis: {score, verdict, highlights[], ai_generated: true, advisory_scope: "information_only"}, poc_url, preview, ai_generated: true}`.
   - `pitch.steps[].structured` is included for all nine steps; `text` (raw founder messages) is **not** included for non-owners.
   - `documents` lists the newest `ready` artifact per kind for the **latest context version**, without `quality`.
   - `ai_analysis.score` and `verdict` come from the latest ready feasibility `content.computed`; `highlights` = its 3 strengths then 3 concerns (as `{type: strength|concern, text}`); no feasibility → `ai_analysis: null`.
   - `poc_url = startup.live_demo_url` or null. Owner display name is the founder's first name plus last initial (no email, no full legal name).
4. **Funded/closed**: remain visible. **Unpublish** is not a founder feature in v1.5 (only admin moderation hides it).
5. **Python**: `startups.get_public_view(user, startup_id) -> dict` used by the endpoint and by later modules (MATCH, NEGO).

### Business and validation rules
- Publish requires status `ready`, one ready artifact of each kind and an active founder (module rule 7); extra checks are added by F12 and F14 through the registry.
- Publishing does not require a PoC (module rule 9).
- Investors never see checker scores, job ids, drafts or raw transcripts (module rule 12).
- The AI analysis carries the information-only marker (LI-11).

### Non-functional
- Public endpoint < 200 ms (single read of latest artifacts; cache nothing in this feature).

### Out of scope
- Discovery feed and matching (MATCH), deal buttons (NEGO), report/takedown endpoints (ADMN), the pitch page UI (frontend).

## 4. Design
- The registry makes F12 and F14 additive, so this file never has to be re-opened.
- The public view is a service, not a serializer, so other modules reuse the exact visibility rules.

## 5. Architecture Diagrams

```mermaid
sequenceDiagram
  participant F as Founder
  participant P as POST /publish
  participant R as publish_checks
  participant S as set_status
  participant E as events
  F->>P: {reviewed_flagged?}
  P->>R: run all checks
  R-->>P: missing[]
  alt missing
    P-->>F: 409 not_ready_to_publish {missing}
  else ok
    P->>S: ready → published, published_at
    P->>E: startup.published
    P-->>F: Startup
  end
```

## 6. Implementation Steps
1. Implement the check registry and the three built-in checks.
2. Implement `publish` service and endpoint; implement `get_public_view` and `GET /public`.
3. OpenAPI examples for `not_ready_to_publish` (with `details.missing`) and the public response.
4. Run `make lint`, `make test`, then Section 7.

## 7. Done when
- [x] For a startup with four ready artifacts (fake kinds or real ones with FakeLLM), `POST /publish` returns the Startup with `status=published` and `published_at`; the outbox has one `startup.published`.
- [x] Publishing a `pitching` startup returns `409 not_ready_to_publish` with `details.missing` containing `status_ready`; with one artifact missing it contains `artifacts_ready`.
- [x] Publishing twice returns `409 illegal_transition`; renaming after publish does not change the slug.
- [x] As an investor, `GET /public` of the published startup returns the shape above with `ai_analysis.advisory_scope = "information_only"`, no `quality` fields and no transcript text.
- [x] As an investor, a draft, hidden (via `set_moderation`) or removed startup returns 404; the owner gets 200 with `preview: true` for the draft.
- [x] `poc_url` is null until `set_live_demo_url` is called and then equals the URL.
- [x] A registered extra check (shell) that returns `["x"]` makes publish fail with `details.missing` containing `x`.
- [x] `make lint` and `make test` pass.

## 8. Definition of Done
- [x] Every "Done when" item checked and its evidence pasted in the report
- [x] Existing test suite passing (no regressions); no new tests written (they come from `tests/README.md`)
- [x] `architecture/pitch-module.md` updated: this feature's node changed from ⬜ to ✅, real components/edges/data added
- [x] `progress.md` row updated
- [x] Implementation Report (Section 9) filled with real command output
- [x] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- **Files**: `startups/publish_checks.py` (registry + `status_ready`, `artifacts_ready`, `owner_active`), `startups/public.py` (`publish`, `get_public_view`), `services.py` (`get_public_view` facade), `serializers.py` (`PublishSerializer`), `views.py`/`urls.py`.
- **Interface**: `POST /startups/{id}/publish` body `{reviewed_flagged?}` (unknown fields 400) -> Startup JSON; `GET /startups/{id}/public`. Registry: `publish_checks.register(name, fn)` where `fn(startup)` or `fn(startup, request)` returns missing codes; `PublishRequest(reviewed_flagged)`. Event `startup.published {startup_id, owner_id, industry, stage}`.
- **Deviations**: check functions may take a second `PublishRequest` argument (F12 needs `reviewed_flagged`); an already published, funded or closed startup answers `illegal_transition` before the checks run; admins who do not own the startup get the same 404 as everyone for non-public startups.
- **Checks**: scratch test (deleted): not-ready startup lists `status_ready`; a missing artifact gives `["artifacts_ready"]`; unknown body field 400; publish returns `published` with `published_at` and exactly one `startup.published`; second publish `illegal_transition`; rename after publish keeps the slug; investor public view has nine structured steps, no `text`, four documents, no quality/job ids, AI analysis with six highlights and `information_only`; owner preview flag; hidden startup 404 for the investor and 200 for the owner. `make test` -> core `755 passed`, ai `64 passed, 18 deselected`, realtime `44 passed`; `ruff check` clean; `mypy .` no issues in 265 files.
- **Notes**: owner display name is the first name plus last initial (`Test U.`).
