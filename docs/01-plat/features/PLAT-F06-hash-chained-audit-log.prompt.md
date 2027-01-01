# PLAT-F06: Hash-chained audit log

Module: PLAT (Platform Foundation)   Order: 6 of 19   Size: M
Depends on: PLAT-F04   Unlocks: PLAT-F07, PLAT-F19, PLAT-F20, AUTH-F01, CNTR-F02, FUND-F01, ADMN-F15

## 0. Instructions to the Implementer
You are implementing this single feature. Follow `02-implementer-instructions.md`.
Before writing code: read `architecture/plat-module.md` and the Implementation Reports of PLAT-F02 and PLAT-F04. Reuse `BaseModel`, `User`, `redact()`, `CursorPagination` and `DomainError`. Do not duplicate them. Do not implement anything outside this file's scope.

## 1. Goal
Create the tamper-evident audit log that records every important action on the platform (spec §6.3, REL-4, REL-6). Each entry is chained to the previous one with an HMAC, so any edit or deletion in the database is detectable. Nobody, including a Super Admin, can change or delete entries. Entries never hold personal data, so a user's erasure does not break the chain.

## 2. Context From Earlier Work
- PLAT-F04: `BaseModel`, `accounts.User`, `CursorPagination`.
- PLAT-F02: `crowdraise.platform.logging.redact(obj)`, `DomainError`, error envelope, settings from env.
- Admin roles do not exist yet (AUTH-F10). Admin endpoints here use a temporary permission class `IsStaffForNow` (`request.user.is_staff`), defined in `crowdraise/audit/permissions.py` with a docstring saying AUTH-F10/ADMN-F15 replace it with `HasAdminPermission("audit")`.

## 3. Requirements

### Functional (spec §6.3)
1. Django app `crowdraise.audit` with model `AuditLog` (does **not** inherit `BaseModel`; its key is `seq`):

   | Field | Type | Notes |
   |---|---|---|
   | seq | BigIntegerField primary key | gapless, starts at 1 |
   | ts | DateTimeField | `timezone.now()` at append |
   | actor_id | UUIDField null | user id, or null for system |
   | actor_role | CharField(32) | `founder`, `investor`, `engineer`, `admin`, `super_admin`, `system`, `service` |
   | action | CharField(100) indexed | dotted, e.g. `contract.state_changed` |
   | target_type | CharField(64) indexed | e.g. `contract` |
   | target_id | CharField(64) indexed | string form of the target id |
   | data | JSONField | redacted, PII-free |
   | prev_hash | CharField(64) | hex |
   | hash | CharField(64) unique | hex |

2. Service `audit.record(*, actor, action: str, target_type: str, target_id, data: dict | None = None, before: dict | None = None, after: dict | None = None, reason: str | None = None) -> AuditLog` in `crowdraise/audit/services.py`:
   - `actor` is a `User`, `None` (system) or the string `"service:<name>"`; role derived as: `None` → `system`; `"service:..."` → `service`; user → `user.role` (later AUTH sets `super_admin` via a resolver hook `audit.register_role_resolver(fn)`; default resolver returns `user.role`).
   - `data` stored = `redact(data)` merged with `{"before": redact(before), "after": redact(after), "reason": reason}` when any of these is given. Admin actions (later) always pass before/after/reason (REL-6).
   - **PII guard** (public helper `crowdraise.audit.pii.assert_no_pii(obj) -> None`, reused by PLAT-F07 for event payloads): before hashing, scan the final `data` recursively; reject with `ValueError("audit data contains personal data at <path>")` any string value matching an email regex, or any key named `email`, `full_name`, `name`, `first_name`, `last_name`, `phone`, `address`, `ssn`, `ein`, `tin`, `id_number`, `account_number`, `routing_number`, `iban`. Callers pass ids or hashes instead.
   - Must be called inside the caller's transaction (`transaction.atomic` is entered if not already; uses `pg_advisory_xact_lock(<constant AUDIT_LOCK_ID>)` so appends are serialized and `seq` is gapless).
   - Changed 2026-12-30: `record` checks the entry at once, but the lock and the insert run just before COMMIT (database backend `crowdraise.audit.db`), so the audit lock is always the last lock of a transaction and cannot deadlock. The returned row has no `seq`, `ts` or `hash` before that.
   - `seq = last_seq + 1` (1 for the first); `prev_hash` = previous `hash` or `"0"*64` for the first.
   - `hash = HMAC-SHA256(AUDIT_HMAC_KEY, prev_hash_bytes + canonical_json(entry))` hex, where `entry = {"seq","ts" (ISO-8601 UTC with microseconds),"actor_id","actor_role","action","target_type","target_id","data"}` and `canonical_json` sorts keys, compact separators, UTF-8, `ensure_ascii=False`.
   - `AUDIT_HMAC_KEY` env var (base64, ≥32 bytes decoded); missing → `ImproperlyConfigured` at startup. Add to `.env.example`.
3. Immutability: a migration creates a Postgres trigger `audit_log_no_update_delete` (`BEFORE UPDATE OR DELETE ON audit_auditlog FOR EACH ROW EXECUTE FUNCTION raise_exception`) raising `audit log is append-only`. Also `BEFORE TRUNCATE` statement trigger. No Django admin registration with change/delete permissions; no API for edits.
4. Verification `audit.verify(from_seq: int = 1, to_seq: int | None = None) -> VerifyResult(valid: bool, checked: int, first_invalid_seq: int | None)` streaming rows in seq order (iterator, chunk 1,000): recomputes each hash and checks `prev_hash` linkage and that seqs are contiguous. When `from_seq > 1`, the starting `prev_hash` is read from row `from_seq - 1`.
5. Endpoints (temporary `IsStaffForNow`; full admin UI is ADMN-F15):
   - `GET /api/v1/admin/audit/verify?from_seq=&to_seq=` → `200 {"valid": true, "checked": 1234, "first_invalid_seq": null}`.
   - `GET /api/v1/admin/audit/export?from_seq=&to_seq=` → `200`, `Content-Type: application/x-ndjson`, streamed, one JSON object per line with all fields; max range 100,000 rows per request (`400 range_too_large`). The export itself is recorded as audit action `audit.exported` with `{"from_seq","to_seq"}`.
   - `GET /api/v1/admin/audit?action=&target_type=&target_id=&actor_id=&from=&to=` → cursor-paginated list (ordering `-seq`).
6. Daily verification: function `audit.tasks.verify_chain_daily()` (a plain function now; PLAT-F07 wraps it as a Celery beat task at 03:00 UTC). On failure it logs `audit.chain_invalid` at ERROR with `first_invalid_seq` (PLAT-F16 later adds an admin notification; leave a clear call site `on_chain_invalid(result)` that is a no-op now).

### Business and validation rules
- `hash = HMAC-SHA256(AUDIT_HMAC_KEY, prev_hash || canonical_json(entry))`; first entry `prev_hash = "0"*64` (module rule 3).
- Entries are never updated or purged (REL-6). Super Admin included.
- No direct personal data in `data`, `before`, `after` (module rule 14).
- Actions recorded by later modules are listed in their feature files; in this feature only `audit.exported` is recorded.

### Non-functional
- Appending is serialized; throughput target ≥200 appends/s on dev hardware (report a measured number).
- Verification of 100,000 rows completes in under 30 s.

### Out of scope
- Admin audit viewer UI (frontend engineer, ADMN-F19), `HasAdminPermission` (AUTH-F10), notifications on chain failure (later hook).

## 4. Design
- **Advisory transaction lock** gives a gapless `seq` without a sequence (Postgres sequences can skip on rollback). Rejected: `SERIAL` (gaps break verification of contiguity); `SELECT ... FOR UPDATE` on the last row (fails on empty table).
- **Trigger-enforced immutability** protects against raw SQL from the app user, not only the ORM.
- **PII guard as a hard error** forces callers to pass ids; tests fail loudly if a later feature leaks personal data.
- Example export line:
```json
{"seq":42,"ts":"2026-12-02T10:00:00.123456Z","actor_id":"9c1...","actor_role":"admin","action":"audit.exported","target_type":"audit","target_id":"1-41","data":{"from_seq":1,"to_seq":41},"prev_hash":"ab..","hash":"cd.."}
```

## 5. Architecture Diagrams

```mermaid
sequenceDiagram
  participant S as Business service
  participant A as audit.record
  participant DB as Postgres
  S->>A: record(actor, action, target, data, before, after, reason)
  A->>A: redact + PII guard
  A->>DB: pg_advisory_xact_lock
  A->>DB: SELECT last seq, hash
  A->>A: hash = HMAC(key, prev_hash || canonical(entry))
  A->>DB: INSERT (same transaction as the change)
  A-->>S: AuditLog
```

```mermaid
flowchart LR
  F04[PLAT-F04 BaseModel/User ✅] --> AUD[audit.record]
  F02[PLAT-F02 redact ✅] --> AUD
  AUD --> TBL[(audit_auditlog + trigger)]
  VER[audit.verify] --> TBL
  API["/admin/audit verify, export, list"] --> VER
  DAILY[verify_chain_daily] --> VER
```

```mermaid
erDiagram
  USER ||--o{ AUDIT_LOG : "acts in (by id)"
  AUDIT_LOG {
    bigint seq PK
    datetime ts
    uuid actor_id
    string actor_role
    string action
    string target_type
    string target_id
    jsonb data
    string prev_hash
    string hash
  }
```

## 6. Implementation Steps
1. Create app `crowdraise.audit`; model and migration; trigger migration with `RunSQL` (forward and reverse).
2. Implement `canonical_json` (shared helper in `crowdraise/platform/canonical.py`; PLAT-F05 may already have one — reuse it if so), hashing, PII guard, `record`, role resolver hook.
3. Implement `verify` with chunked iteration.
4. Implement the three endpoints with `IsStaffForNow`, streaming export, filters and pagination.
5. Implement `verify_chain_daily` and the no-op `on_chain_invalid` hook.
6. Add `AUDIT_HMAC_KEY` to settings and `.env.example`.
7. Write tests; run `make test-core`, `make lint`.

## 7. Test Plan (the Implementer must write and run these)

| ID | Scenario | Input | Expected result | Type |
|---|---|---|---|---|
| T01 | First entry | `record(...)` on empty table | seq 1, `prev_hash` 64 zeros, hash matches recomputation | unit |
| T02 | Chain links | 3 records | seq 1,2,3; each `prev_hash` = previous hash | unit |
| T03 | Verify clean | 50 records | `valid=true, checked=50, first_invalid_seq=null` | unit |
| T04 | Tamper detected | Disable trigger in test, change `data` of seq 20 via raw SQL, re-enable | `valid=false, first_invalid_seq=20` | security |
| T05 | Deleted row detected | Same technique, delete seq 10 | `valid=false, first_invalid_seq=11` (gap) | security |
| T06 | UPDATE blocked | Raw `UPDATE audit_auditlog SET action='x'` | DB error `audit log is append-only` | security |
| T07 | DELETE and TRUNCATE blocked | Raw `DELETE` / `TRUNCATE` | DB error | security |
| T08 | Gapless under concurrency | 10 threads × 20 records (`transaction=True`) | seqs 1..200 contiguous; verify valid | integration |
| T09 | Rollback leaves no gap | Record inside a transaction that rolls back, then record again | Next seq is the same number the rolled-back one would have had | edge |
| T10 | Redaction | `data={"token":"abc","n":1}` | Stored `token` = `[REDACTED]` | unit |
| T11 | PII guard by key | `data={"email":"a@b.com"}` | `ValueError` naming path `email` | security |
| T12 | PII guard by value | `data={"note":"contact a@b.com"}` | `ValueError` | security |
| T13 | Before/after/reason | `record(..., before={"status":"a"}, after={"status":"b"}, reason="r")` | Stored inside `data`; hash covers them | unit |
| T14 | Verify endpoint | Staff user `GET /admin/audit/verify` | 200 with result; non-staff → 403 `forbidden_role`; anonymous → 401 | security |
| T15 | Export | Staff `GET /admin/audit/export?from_seq=1&to_seq=5` | NDJSON 5 lines in order; an `audit.exported` entry appended | integration |
| T16 | Export range limit | `to_seq - from_seq ≥ 100000` | 400 `range_too_large` | negative |
| T17 | List filters | Records with different actions | `?action=x` returns only x, ordered by `-seq`, paginated shape | unit |
| T18 | Missing key | Settings without `AUDIT_HMAC_KEY` | `ImproperlyConfigured` | negative |
| T19 | Partial verify | `verify(from_seq=30)` on a clean chain of 50 | `valid=true, checked=21` | edge |
| T20 | Regression | PLAT-F02, F04, F05 tests | All pass | integration |

## 8. Definition of Done
- [ ] All tests in Section 7 written and passing
- [ ] Full existing test suite passing (no regressions)
- [ ] `architecture/plat-module.md` updated: this feature's node changed from ⬜ to ✅, new components/edges/data added
- [ ] Implementation Report (Section 9) filled with real command output
- [ ] No TODOs, hard-coded secrets or skipped tests left behind

## 9. Implementation Report

### Files created/modified
- `apps/core/crowdraise/audit/` (new app, label `audit`): `models.py` (`AuditLog`), `migrations/0001_initial.py`, `migrations/0002_append_only_triggers.py` (function plus `audit_log_no_update_delete` row trigger and `audit_log_no_truncate` statement trigger), `services.py` (`record`, `verify`, hashing, role resolver), `pii.py`, `permissions.py` (`IsStaffForNow`), `views.py`, `urls.py`, `tasks.py`, `tests/test_audit.py` (37 tests), `tests/conftest.py`.
- `apps/core/crowdraise/platform/canonical.py`: shared `canonical_json` (moved out of `idempotency.py`, which now imports it).
- `apps/core/crowdraise/conftest.py` (moved from `platform/tests/`): `json_logs` for all tests, plus two autouse fixtures that keep `transaction=True` tests working with the audit triggers (see Notes).
- `apps/core/config/settings.py`, `config/urls.py`: `crowdraise.audit` installed and routed; `AUDIT_HMAC_KEY` parsed and validated at import.
- `platform/pagination.py`: `ordering` annotated `tuple[str, ...]` so a one-field ordering type-checks.
- `infra/.env.example` (+ local `.env`), `infra/docker-compose.yml` (core service), `.github/workflows/ci.yml` (per-run key in `test-core`, key in the Docker smoke test): `AUDIT_HMAC_KEY`.
- Docs: `progress.md`, `architecture/plat-module.md`, this report.

### Public interface as built
- `audit.services.record(*, actor, action, target_type, target_id, data=None, before=None, after=None, reason=None) -> AuditLog`; `verify(from_seq=1, to_seq=None) -> VerifyResult(valid, checked, first_invalid_seq)`; `register_role_resolver(fn)`.
- `audit.pii.assert_no_pii(obj)` raises `ValueError("audit data contains personal data at <path>")`; reusable by PLAT-F07.
- `GET /api/v1/admin/audit/verify|export|` as specified; anonymous 401 `unauthenticated`, non-staff 403 `forbidden_role`; export range check is `to_seq - from_seq >= 100000` -> 400 `range_too_large`; export default `to_seq` is the newest entry.
- `verify_chain_daily()` logs `audit.chain_verified` (info) or `audit.chain_invalid` (error, `first_invalid_seq`) and calls the no-op `on_chain_invalid(result)`.

### Deviations
1. **Service actors:** `"service:<name>"` has no column for the name, so it is stored as `data["service"]`.
2. **`data` is JSON-normalised before hashing** (UUIDs and dates become strings), so the hash always matches what Postgres returns.
3. **Trigger function is named `audit_log_reject_change`** (the spec calls it `raise_exception`, a name too generic for a global function); the triggers have the specified names plus `audit_log_no_truncate`. Error text is `audit log is append-only`.
4. **Anonymous requests get 401 from `IsStaffForNow` explicitly**, because with no authenticator configured DRF would answer 403.
5. `AuditLog.save()` on an existing row and `.delete()` raise in Python as well; the trigger is the real guard.

### Tests
- `cd apps/core && uv run --env-file ../../infra/.env pytest -q` -> **124 passed** (37 new). `make test` -> Core 124, AI 2, realtime 2 passed. `make lint` and `make security` exit 0 (pip-audit: no fixable vulnerabilities in 63 packages in the realtime app, same for the others); bandit clean.
- T08: 10 threads x 20 appends on real connections -> seqs 1..200 contiguous, chain valid.
- Measured on this dev machine (local Postgres): **~1,250 appends/s with one commit per append** (500 appends), ~1,100/s inside one transaction; **verifying 100,000 rows took 1.3 s**. (Scratch measurements, not kept as tests.)

### Notes for the next engineer
- Call `record()` inside the transaction of the change it describes; it may be called at any point, because the entry is appended just before COMMIT (changed 2026-12-30).
- Never put names, emails, phone numbers or addresses in `data`; pass ids. Keys like `name` and `address` are rejected at any depth.
- `transaction=True` tests: Django empties tables with TRUNCATE, which the trigger refuses even on an empty table. `crowdraise/conftest.py` leaves `audit_auditlog` out of the flush and deletes its rows with triggers off. New test suites outside `crowdraise/` need the same.
- Changing or losing `AUDIT_HMAC_KEY` makes all existing entries fail verification. There is no key rotation yet.

### Known limitations and follow-ups
- The triggers stop the application database user only if that user cannot `ALTER TABLE ... DISABLE TRIGGER`. Today the app connects as the table owner, so a compromised app could disable them. Production should migrate with an owner role and run the app with a role that has INSERT and SELECT only (infrastructure follow-up).
- Deleting the newest rows (tail truncation) is not detectable from the table alone; pass an externally stored `to_seq` to `verify`.
- `verify_chain_daily` is a plain function; PLAT-F07 must schedule it at 03:00 UTC.
