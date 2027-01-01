# PITCH: endpoints for the frontend

Base `/api/v1`. All calls need `Authorization: Bearer <access token>` and (web) `X-Client: web`. Errors are `{ "error": { "code", "message", "details", "request_id" } }`. Every AI-produced response carries `ai_generated: true`; show the "AI-generated" label wherever it appears. Ids are UUIDs. Money is in minor units (cents), currency always `USD`.

## Startup (founder)
| Method and path | Body | Returns / notes |
|---|---|---|
| `POST /startups` | `{name, tagline?, industry, stage}` | 201 Startup. Slug is generated. |
| `GET /startups` | `?limit&cursor` | Own startups, newest first, cursor pages. Each has `progress_pct`, `next_action` (`continue_pitch`, `review_documents`, `view_pitch_page`). |
| `GET /startups/{id}` | | Startup. Owner also gets `issuer`, `form_d`, `form_d_due_at`, `form_d_reference`, `form_d_filed_at`, `moderation_case_id`. Admins get masked `issuer`. Others get none of these. |
| `PATCH /startups/{id}` | `{version, name?, tagline?, industry?, stage?}` | `version` is required (409 `version_conflict` if stale). Other fields (`funding_ask_minor`, `status`, `slug`, `currency`) are rejected. |
| `DELETE /startups/{id}` | | 204, draft only (409 `startup_not_draft`). |
Startup status: `draft, pitching, ready, published, funded, closed`. Other founders get 404 (never 403).

## Pitch chat (nine steps)
Steps in order: `problem, solution, target_users, market, revenue_model, technology, team, funding_ask, equity_offered`.
| Method and path | Body | Returns / notes |
|---|---|---|
| `GET /startups/{id}/pitch` | | `{steps[{key,title,status(pending|current|completed),followups,forced,can_force_complete}], answers, transcript[], progress_pct, current_step, completed_at}`. Creates the session on first call. |
| `POST /startups/{id}/pitch` | `{message (1-4000), step?}` | `{step, reply, step_status, sufficient, structured_answer, progress_pct, next_step, followups, can_force_complete, ai_model, ai_prompt_version, ai_generated}`. `step` only to re-discuss a completed step. Add `?stream=1` for SSE: `event: token` `{text}` pieces, then `event: done` with the same JSON. Errors before streaming are plain JSON. Limit 20 per minute (429 `rate_limited`). |
| `PATCH /startups/{id}/pitch/steps/{key}` | `{text}` or `{structured}` | Edit a completed step. `funding_ask` and `equity_offered` accept `structured` only (no AI call). |
| `POST /startups/{id}/pitch/steps/{key}/force-complete` | `{}` | Allowed after 2 follow-ups (`can_force_complete`). 409 `force_complete_too_early`, `step_requires_value`. |
Errors: `step_not_available`, `turn_in_progress` (another message running), `step_not_editable`, `ai_unavailable` 503, `ai_invalid_output` 502, `ai_paused` 503 (`details.until`).

## Project context (read only)
`GET /startups/{id}/context` (latest, owner/admin, investors once published), `GET /startups/{id}/context/versions` (owner), `GET /startups/{id}/context/versions/{n}`. Returns `{version, source_hash, content, markdown?}`.

## Documents
Kinds: `feasibility`, `deck` (PPTX), `proposal`, `summary` (PDFs). Feasibility is generated first; the others wait for it.
| Method and path | Notes |
|---|---|
| `POST /startups/{id}/generate` | 202 `{jobs[...]}`. Starts every kind not yet ready for the latest context. |
| `POST /startups/{id}/artifacts/{kind}` | 202 `{job_id, artifact}`. 409: `pitch_incomplete`, `feasibility_required`, `generation_in_progress`; 404 `unknown_artifact_kind`; 503 `ai_paused`. |
| `GET /startups/{id}/artifacts` | `{kinds{<kind>{latest, history[]}}, context_version, generating, all_ready}`. Item: `{id, version, status(queued|generating|ready|failed), context_version, format, stale, ai_generated, ai_model, template_version, created_at}`. Owner-only extras: `job_id`, `error`, `quality`. Poll this or `GET /jobs/{job_id}` while `generating`. |
| `GET /artifacts/{id}` | One item plus `content`. |
| `GET /artifacts/{id}/download` | `{url, expires_at}` short-lived signed URL. 409 `file_not_ready` until the file is scanned. |
| `POST /artifacts/{id}/recheck` | Owner, ready documents. Re-runs the quality check only. `{quality}`. 5 per hour; 503 `ai_paused`. |
`quality` (owner only): `{status: passed|flagged|unchecked, attempts, weighted, scores{grounding,specificity,consistency,completeness,investor_usefulness,clarity}, weak_sections[], code_issues[]}`. Show a "needs a look" state for `flagged`. Investors never receive `quality`.

## Issuer and Form D (founder)
| Method and path | Body | Notes |
|---|---|---|
| `PATCH /startups/{id}/issuer` | `{legal_entity_name (2-120), entity_state (US state or DC), ein}` | All three on first save, partial later. `ein` accepts `123456789` or `12-3456789`. Returns Startup with `issuer: {legal_entity_name, entity_state, ein_masked: "••-•••6789", ein_last4_set}`. 400 `validation_error` with `details.fields`. |
| `GET /startups/{id}/issuer/ein` | | `{ein}` full value for a "Show" toggle. 10 per hour. |
| `POST /startups/{id}/form-d` | `{reference (1-50), filed_at: "YYYY-MM-DD"}` | Only after the first sale: otherwise 409 `form_d_not_due`. Future date 400. Can be repeated to overwrite. Startup JSON `form_d: {due_at, reference, filed_at}`. |
CrowdRaise only reminds (notification `form_d.reminder`, in-app and email); the founder files on sec.gov.

## Publish and public page
| Method and path | Body | Notes |
|---|---|---|
| `POST /startups/{id}/publish` | `{reviewed_flagged?: bool}` | 200 Startup (`published`). 409 `not_ready_to_publish` with `details.missing[]` from: `status_ready`, `artifacts_ready`, `owner_active`, `flagged_unreviewed` (ask the founder to confirm, then resend with `reviewed_flagged: true`). 409 `illegal_transition` if already published. |
| `GET /startups/{id}/public` | | Investor/public page: `{startup{...,owner{display_name}}, pitch{steps[]}, documents[], ai_analysis{score, verdict, highlights[], advisory_scope:"information_only"}, poc_url, preview, ai_generated}`. 404 for draft, hidden or removed startups (owner gets 200 with `preview: true`). No issuer, EIN or quality data is ever included. |

## Notifications to expect (in-app, via the notifications API)
`artifact.ready`, `artifact.failed`, `artifact.flagged`, `startup.published`, `form_d.reminder` (mandatory).

## Not built (frontend work)
PITCH-F09 editor and chat, F10 generation status and documents page, F11 pitch detail page.
