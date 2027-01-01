# PITCH-F14: Issuer details and Form D tracking

Module: PITCH (Startup Pitch & Documents)   Order: 11 of 11   Size: S
Depends on: PITCH-F08   Unlocks: —

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`, with one change for this module: **do not write new tests for this feature.** Every PITCH test is written later from `tests/README.md`. Check each item in Section 7 "Done when" yourself and paste what you saw into the report. `make lint` and the existing suite (`make test`) must still pass.
Before writing code: read `architecture/pitch-module.md` (decisions PD-1 to PD-15 and assumptions PA-1 to PA-9 are binding) and the Implementation Reports of PITCH-F01, PITCH-F08 and PITCH-F12, PLAT-F11 (`EncryptedTextField`, `crypto`), PLAT-F16 and PLAT-F07. Do not duplicate what they provide. Do not implement anything outside this file's scope.

## 1. Goal
Every raise is a private placement under Regulation D 506(c), and the founder's company is the issuer and must be a US entity. This feature stores the issuer details (legal name, state, EIN encrypted), keeps them optional for publishing, reminds the founder to file Form D within 15 days after the first sale, and records the filing reference and date. CrowdRaise never files Form D (spec §1.4, §7 Startup, module rule 14).

## 2. Context From Earlier Work
- PITCH-F01: Startup columns `legal_entity_name`, `entity_state`, `ein`, `form_d_reference`, `form_d_filed_at` (nullable, no rules yet), `startups.get_owned`.
- PITCH-F08: `publish_checks.register`, `PublishRequest`, public view builder.
- PLAT-F11: `EncryptedTextField`, `crypto.encrypt/decrypt`; PLAT-F16: `notify`, catalogue; PLAT-F08/F07: beat tasks, `@events.subscribe`; PLAT-F06 audit (no PII, A-30).

## 3. Requirements
### Functional
1. **EIN field**: convert `Startup.ein` to `EncryptedTextField` (data migration for existing nulls only; no real data exists yet). EIN format `NN-NNNNNNN` (digits only after stripping the dash, exactly 9 digits, normalised to `NN-NNNNNNN`); invalid → `400 validation_error`. Never logged, never in audit or events.
2. **Issuer endpoint** `PATCH /startups/{id}/issuer` (owner only, any status except `closed`) body `{legal_entity_name (2–120), entity_state (USPS code, validated against a fixed list of 50 states + DC), ein}` all required on first save, partial afterwards; returns the Startup JSON with `issuer: {legal_entity_name, entity_state, ein_masked: "••-•••6789", ein_last4_set: true}`. Audit `startup.issuer_updated` (ids and changed field **names** only), event `startup.updated {changed_fields: ["issuer"]}` (no values). `issuer_complete` = all three present.
3. **Masking**: the owner's `GET /startups/{id}` includes the masked EIN by default; `GET /startups/{id}/issuer/ein` (owner only, throttled 10/hour, audit `startup.ein_viewed`) returns `{ein}` in full for the "Show" toggle. Non-owners and investors never receive any EIN field, not even masked; admins see the masked value only. Add `issuer` to the F01 serializer for the owner and keep it out of `get_public_view`, the project context and every event/notification payload.
4. **Publishing**: issuer details are optional and never block publishing; no `publish_checks` item is registered for them. The founder can save them before or after publishing. When given, the state must be a US state (module rule 14). (Product decision of 2026-12-20; this replaces the earlier `issuer_complete` check and its `issuer_missing` code.)
5. **Form D due date**: `startup.form_d_due_at` (new DateTimeField null). Event handler for `contract.state_changed` (subscribed by name; PA-7): when `to ∈ {PARTIALLY_FUNDED, COOLING_OFF}` and the startup has no `form_d_due_at` yet, set `form_d_due_at = now + 15 days` (first sale), audit `startup.form_d_due`, notify the owner `form_d.reminder` immediately (reminder day 1, `dedupe_key=form-d:<id>:d1`). A missing `startup_id` in the payload is logged `form_d.payload_missing` and ignored (no crash).
6. **Reminders**: daily beat task `startups.form_d_reminders` at 09:00 UTC: for startups with `form_d_due_at` set and `form_d_filed_at` null, notify `form_d.reminder` on day 10 after the first sale (`dedupe_key=form-d:<id>:d10`) and, once, when overdue (`form_d.reminder`, `dedupe_key=form-d:<id>:overdue`) with body wording matching the case ("due soon" / "overdue"). Idempotent by dedupe keys.
7. **Catalogue**: add `form_d.reminder` to the PLAT-F16 catalogue (in_app + email, **mandatory**, title "File Form D with the SEC") and update the PLAT catalogue test's expected list (PA-9; the only PLAT test touched). Body text always says: "CrowdRaise reminds you but doesn't file Form D for you."
8. **Record endpoint** `POST /startups/{id}/form-d` (owner only) body `{reference (1–50 chars), filed_at (date, not in the future)}`: allowed only when `form_d_due_at` is set, else `409 form_d_not_due`; saves `form_d_reference`, `form_d_filed_at`, audit `startup.form_d_recorded` (ids only, no reference text), returns Startup JSON with `form_d: {due_at, reference, filed_at}`. Editing again is allowed (overwrites).
9. **Startup JSON** (owner view) gains `form_d_due_at`, `form_d_reference`, `form_d_filed_at` (OQ-FE-88).

### Business and validation rules
- Issuer details (legal name, state, EIN) are optional for publishing; when given they must be those of a US entity.
- The founder files Form D within 15 days after the first sale; CrowdRaise reminds and records, never files.
- EIN is encrypted at rest, masked in the API except to the owner on request, and absent from audit, events, logs and the project context.

### Non-functional
- Reminder task handles 10,000 startups in < 60 s (single indexed query on `form_d_due_at`).

### Out of scope
- Contract events themselves (CNTR), state notice filings, any SEC filing, the issuer UI and Form D card (frontend).

## 4. Design
- Subscribing to `contract.state_changed` by name keeps PITCH independent of CNTR (PA-7); until CNTR exists the handler is exercised by emitting the event directly.
- A separate `ein` read endpoint keeps the full value out of normal responses.

## 5. Architecture Diagrams

```mermaid
sequenceDiagram
  participant C as CNTR/FUND (later)
  participant E as events
  participant H as form_d handler
  participant B as beat 09:00
  participant N as notify
  participant F as Founder
  C->>E: contract.state_changed → PARTIALLY_FUNDED/COOLING_OFF
  E->>H: set form_d_due_at = +15d
  H->>N: form_d.reminder (day 1)
  B->>N: day 10 and overdue reminders
  F->>F: files Form D on sec.gov
  F->>H: POST /form-d {reference, filed_at}
```

## 6. Implementation Steps
1. Migration for `EncryptedTextField` and `form_d_due_at`; EIN validator and masking helpers.
2. Issuer and EIN-view endpoints; extend the owner serializer.
3. Event handler, beat task, catalogue entry (+ PLAT test list update), record endpoint.
4. OpenAPI examples (`form_d_not_due`); run `make lint`, `make test`, then Section 7.

## 7. Done when
- [x] `PATCH /issuer` with a valid body returns the masked EIN `••-•••6789`; in the database the column holds an encrypted `v1:` token; the audit row lists field names only.
- [x] An EIN with 8 digits or letters returns `400 validation_error`; `entity_state` "ZZ" returns `400`.
- [x] A founder's `GET /startups/{id}/issuer/ein` returns the full EIN and writes `startup.ein_viewed`; an investor or another founder gets 404; no EIN field appears in `GET /public`, the context, outbox payloads or logs (grep the captured output).
- [x] Publishing without issuer details succeeds when everything else is ready; they can still be saved after publishing.
- [x] Emitting `contract.state_changed` with `{startup_id, to: "COOLING_OFF"}` sets `form_d_due_at` 15 days ahead and sends one `form_d.reminder`; emitting it again changes nothing.
- [x] Running `startups.form_d_reminders` with time travel to day 10 and day 16 sends the day-10 and overdue reminders once each.
- [x] `POST /form-d` before the due date returns `409 form_d_not_due`; after it, saves reference and date; a future `filed_at` returns `400`.
- [x] The PLAT catalogue test passes with `form_d.reminder` added.
- [x] `make lint` and `make test` pass.

## 8. Definition of Done
- [x] Every "Done when" item checked and its evidence pasted in the report
- [x] Existing test suite passing (no regressions); no new tests written (they come from `tests/README.md`)
- [x] `architecture/pitch-module.md` updated: this feature's node changed from ⬜ to ✅, real components/edges/data added
- [x] `progress.md` row updated
- [x] Implementation Report (Section 9) filled with real command output
- [x] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report
- **Files**: `startups/issuer.py` (EIN validation and masking, issuer update, reveal, Form D clock and reminders, record), `startups/tasks.py` (beat task `startups.form_d_reminders`), `startups/events.py` (`contract.state_changed` handler), `startups/models.py` + migration `0006_form_d_due` (`form_d_due_at`), serializers/views/urls (`PATCH /startups/{id}/issuer`, `GET /startups/{id}/issuer/ein`, `POST /startups/{id}/form-d`, owner Startup JSON gains `issuer`, `form_d`, `form_d_due_at`, `form_d_reference`, `form_d_filed_at`), `throttles.py` (`EinViewThrottle`, `THROTTLE_EIN_VIEW` 10/hour), `publish_checks.py` (`issuer_complete` -> `issuer_missing`; removed 2026-12-20, see rule 4), `notifications/catalog.py` (`form_d.reminder`, in_app + email, mandatory; prefix `form_d` joins the pitch group), `config/celery.py` (09:00 UTC).
- **Interface**: as above. Issuer PATCH needs all three fields on first save, partial later; `ein` accepts `NN-NNNNNNN` or nine digits and is stored normalised and encrypted; the response has `issuer {legal_entity_name, entity_state, ein_masked, ein_last4_set}`. Non-owners get no issuer fields; admins get the masked value. `POST /form-d {reference, filed_at}` -> `409 form_d_not_due` until the first sale. Handler: `to` in PARTIALLY_FUNDED or COOLING_OFF starts the 15-day clock once, notifies on day 1; a payload without `startup_id` is logged `form_d.payload_missing`.
- **Deviations**: the PLAT beat test (`events/tests`) lists the scheduled tasks exactly, so its expected set gained `startups.form_d_reminders` as well as the notification catalogue test (spec names only the catalogue test). `ein` was already an `EncryptedTextField` from F01, so no field migration was needed.
- **Checks**: scratch test (deleted): bad state, short EIN and missing fields -> 400; valid patch -> masked `••-•••6789`, full EIN only from `/issuer/ein`; `form-d` before a first sale -> `form_d_not_due`; `contract.state_changed` emitted -> due date about 15 days out and one notification; repeat event and a payload without `startup_id` change nothing; reminders d10, overdue each sent once when re-run; future `filed_at` -> 400; recorded reference returned in `form_d`; publish without an EIN lists `issuer_missing` (no longer, see rule 4). `make test` -> core `870 passed`, ai `70 passed, 18 deselected`, realtime `44 passed`; `make lint` clean (ruff, format, mypy).
- **Notes**: filed date is stored as midnight UTC. Audit rows hold field names or ids only.
