# MKT-F01: Seller listings and agent definitions

Module: MKT (Agentic Marketplace)   Order: 1 of 11   Size: M
Depends on: ONBD-F07, PLAT-F12, PLAT-F14   Unlocks: MKT-F02

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/mkt-module.md` (MKT-A1 to A5) and the Implementation Reports of ONBD-F07 (verified engineers), PLAT-F12 (files) and PLAT-F14 (gateway). Reuse them. Do not implement anything outside this file's scope.
**Testing in this module:** do not write new automated tests for this feature. All MKT tests are written later from `tests/README.md`. You must still keep the existing suite green and complete the "Done when" checklist in Section 7.

## 1. Goal
Let a verified engineer describe an AI agent for sale: what it takes in, what it returns, what it costs, and how it is delivered (a downloadable package or a hosted run) (FR12.1.1, UIFR9.4, module rules 1 to 3).

## 2. Context From Earlier Work
Exists as built:
- `IsActiveUser`, `HasRole(Role.ENGINEER)`, `@idempotent()`, `CursorPagination`, `audit.record`, `DomainError`.
- `files.services.require_clean`, `register_access_rule`; file kind `agent_package` (50 MB, zip/json) is declared; images use kind `other`.
- `jsonschema` is already a Core dependency.

Not built yet: no `crowdraise.marketplace` app.

If any of these is missing or named differently, stop and report.

## 3. Requirements

### Functional
1. Create the app `crowdraise.marketplace` (label `marketplace`) and register it.
2. Models `AgentListing`, `HostedAgentDefinition`, `AgentPackage` as in `module.md` §6, plus **`AgentListingVersion`** (MKT-A2): an immutable snapshot (`listing`, `version`, `content` JSON, `package_document`, `sha256`, `price_minor`, `per_run_fee_minor`, `currency`, `published_at`, unique on `listing, version`). `AgentListing.published_version` points to the one buyers see.
3. Endpoints under `/marketplace/seller/listings`: list, create, detail, `PATCH`, `DELETE` (drafts that were never published), `POST {id}/submit`, `POST {id}/unpublish`.
4. `schema_subset.validate(schema)` checks `inputs_schema` and `outputs_schema`: JSON Schema draft 2020-12, one flat object, 1 to 20 properties, types `string|number|integer|boolean` or `enum`, optional `title`, `description`, `default`, `required`, `minLength`, `maxLength`, `minimum`, `maximum`. Everything else (`$ref`, `pattern`, nesting, arrays) is refused with the path of the problem.
5. Hosted definition: `tools` from `{web_search, content_generation, social_post_draft, email_draft}`; `model` from `{standard, fast}` (MKT-A3); `system_prompt` 20 to 8,000 characters; `max_tokens_per_run` 256 to 8,000.
6. Submit checks completeness, moves to `pending_review` and stores the edited content on the listing. Nothing changes for buyers until approval.

### Business and validation rules
- Statuses: `draft → pending_review → published | rejected`; `rejected → pending_review`; `published → unpublished → pending_review`; `suspended` only by an Admin (F02).
- Editing a published listing keeps `published_version` on sale. The edit becomes the next version after approval.
- Title 5 to 80 characters, description up to 5,000, up to 5 samples. Money is integer minor units, `USD`. Price is 0 or between `MKT_MIN_PRICE_MINOR` (500) and 1,000,000; the per-run fee is 0 or 10 to 100,000; portable listings have no per-run fee.
- A `suspended` or `pending_review` listing cannot be edited: 409 `listing_locked`.
- Only the seller sees the hosted `system_prompt` and the package. Another engineer gets 404.
- The package must be clean and owned by the seller. Store its sha256.

### Non-functional
- Never log prompts, samples or descriptions. The list runs in a constant number of queries.

### Out of scope
- Review decisions (F02), browsing (F03), running anything (F07).

## 4. Design
- **Snapshots instead of a version counter alone.** A buyer must keep what they bought, and an unapproved edit must never go live.
- **A small schema subset.** The frontend builds the run form from it, and the runner validates against it; both need it simple.

## 5. Architecture Diagrams
```mermaid
stateDiagram-v2
  [*] --> draft
  draft --> pending_review: submit
  pending_review --> published: approve
  pending_review --> rejected: reject
  rejected --> pending_review: submit again
  published --> pending_review: edit and submit (old version stays on sale)
  published --> unpublished: seller
  unpublished --> pending_review: submit
  published --> suspended: admin
```

## 6. Implementation Steps
1. Create the app, models, constraints and migration.
2. Write `schema_subset.py`, then serializers and the state functions.
3. Write views, the file access rule and settings (`MKT_MIN_PRICE_MINOR`).
4. Run the checks; update the architecture file, `progress.md` and Section 9.

## 7. Done when
- [ ] `make lint` is clean. The full suite is green with fakes forced (your `infra/.env` may select real providers): `PROVIDER_EMAIL=fake PROVIDER_PUSH=fake PROVIDER_LLM=fake PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake make test`.
- [x] `python manage.py makemigrations --check` reports no changes.
- [x] Manual check: an engineer creates a hosted listing, submits it → `pending_review`; a founder gets 403.
- [x] A schema with a nested object, `$ref` or 21 properties → 400 naming the path.
- [x] Editing a published listing leaves `published_version` unchanged (shell).
- [x] Another engineer's `GET` → 404.
- [x] `/api/v1/schema` lists the seven `marketplace_seller_listing_*` operations.

## 8. Definition of Done
- [ ] Every item in Section 7 is checked
- [ ] Full existing test suite passing (no regressions)
- [x] `architecture/mkt-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [x] `progress.md` updated
- [x] Implementation Report (Section 9) filled with real command output
- [x] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report

**Files** (all new, in `apps/core/crowdraise/marketplace/`)
- `models.py`, `migrations/0001_initial.py`: the four models. `migrations/0002_versions_immutable.py`: trigger that refuses updates of a version.
- `schema_subset.py`: the input and output schema rules. `services.py`: every rule and state change. `constants.py`: limits.
- `api/`: seven `marketplace_seller_listing_*` operations. `apps.py`: the file access rule.
- `tests/`: `test_listings.py` (MKT-T01 to T09 and the rules around them), `support.py`.
- Also changed: `config/settings.py` and `infra/.env.example` (`MKT_MIN_PRICE_MINOR`), `config/urls.py`.

**Interface:** see "MKT-F01 as built" in `architecture/mkt-module.md`.

**Choices the feature file leaves open**
- `PATCH` needs the `version` that was read (`02-implementer-instructions.md` section 5.2); a stale one is 409 `version_conflict`.
- Create needs only a title, category and delivery. Submit names every missing field. The hosted settings are sent as one object.
- Creating accepts an optional `Idempotency-Key`.
- Submitting a published listing without changes is refused, because the review would lock it for nothing.
- Unpublishing clears `published_version`. Otherwise submitting again would put the old version back on sale during the review.
- A package that is still being scanned is 409 `file_not_ready`; an infected, foreign or wrong file is 400.
- Schemas are limited to 32 KB and field names to 64 characters; a sample text to 5,000 characters.
- An unlisted schema keyword is refused, including `additionalProperties` and `$schema`.

**Deviation:** the file says not to write tests yet. T01 to T09 are written now, under the file name the test README gives, so the feature could be checked. `support.publish()` stands in for the approval of F02.

**Checks**
- `pytest crowdraise/marketplace`: 107 passed. `makemigrations --check`: no changes. The migrations also ran backwards and forwards.
- `ruff check` and `ruff format --check`: clean. `mypy`: 5 errors, all in other modules (`poc/templates.py`, `legal/api.py`, `deals/tests/test_offer_demo_limits.py`).
- Whole Core suite, fakes forced: **1,600 passed, 10 failed**, so the "suite is green" item stays open. None is in this module:
  - ONBD-T45, T46, T47 and PITCH-T91 fail on `main` too; pull request 2 fixes them.
  - `test_pipeline_p06`, ONBD-T51, AUTH-T51, POC-T51 and PITCH-T88 fail on `main` too.
  - POC-T37 failed on a database deadlock between a login and a PoC edit: one holds the user row and waits for the audit lock, the other the reverse. The same deadlock shows in the POC-T51 log. No marketplace code runs in either. It was not repeated on `main`, because the test machine ran out of disk space.
- Live run on a real server with real tokens and MinIO: create, submit, 403 for a founder, 404 for another engineer, `listing_locked`, the three refused schemas, and a zip uploaded, scanned (fake scanner) and attached with a matching sha256. No prompt or description in the server log.

**Follow-ups**
- F02: store `content_of(listing)` in the version, number it from the `versions` rows, and replace `support.publish()`.
- A listing whose edit was rejected, or is waiting for review, can't be unpublished: the state diagram allows that only from `published`. The old version stays on sale meanwhile. Decide in F02 whether sellers need it.
- F03 must build its answer field by field: `content` includes the system prompt.
