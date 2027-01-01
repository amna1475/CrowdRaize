# CrowdRaise: Module Map

19 modules, 216 features (36 marked (FE) are built by the frontend engineer from the frontend spec). Build strictly in this order: modules by number, features by number inside each module. Each feature depends only on earlier features.

## 1. Modules in build order

| NN | Code | Module | Spec | Depends on | Features | S/M/L | Why at this position |
|---|---|---|---|---|---|---|---|
| 01 | PLAT | Platform Foundation | M0 | — | 21 | 8/13/0 | Everything runs on it, including settings switches and the AI budget. |
| 02 | AUTH | Authentication & Authorization | M1 | PLAT | 12 | 2/10/0 | Every request needs identity and permissions; admin roles and 2FA come before any admin screen. |
| 03 | ONBD | Profile Onboarding & User Verification | M2 | PLAT, AUTH | 14 | 5/9/0 | Platform access opens only after onboarding, identity verification and (for investors) accreditation. |
| 04 | PITCH | Startup Pitch & Documents | M3 | PLAT, AUTH, ONBD | 14 | 2/10/2 | Startups and their context feed the PoC, matching, RAG and deals. |
| 05 | POC | PoC Runtime & Studio | M16 | PLAT, AUTH, ONBD, PITCH | 15 | 5/6/4 | Needs the pitch context; placed right after PITCH so pitches have a live demo early (spec §14). |
| 06 | MATCH | Matchmaking & Discovery | M14 | PLAT, AUTH, ONBD, PITCH | 8 | 4/4/0 | Discovery is the entry point to deals. |
| 07 | ADVS | Advisory Panel / Hybrid RAG | M4 | PLAT, AUTH, PITCH | 8 | 3/5/0 | RAG engine is reused by mentor and deal agents. |
| 08 | MENT | Startup Mentorship | M11 | PLAT, AUTH, PITCH, ADVS | 5 | 0/5/0 | Needs RAG + global KB; nothing depends on it, placed early because it only needs PITCH/ADVS. |
| 09 | NEGO | Assisted Chat Mode / Negotiation | M5 | PLAT, AUTH, PITCH, MATCH, ADVS | 16 | 5/10/1 | Produces the confirmed Deal Summary that contracts are made from. |
| 10 | CNTR | Contract Core & State Machine | M7 part 1 | PLAT, AUTH, NEGO | 9 | 4/4/1 | Contract entity, state machine, holds and dispute records must exist before drafting, funding and releases attach to them. |
| 11 | LEGAL | Legal Context Agent & E-Signature | M6 | PLAT, AUTH, NEGO, CNTR, ONBD | 11 | 3/7/1 | Drives DRAFT → PENDING_SIGNATURES → AWAITING_FUNDING through CNTR, from approved templates in the pilot. |
| 12 | FUND | Ledger, Held Payments & Contract Funding | M8 part 1 + M7 funding | PLAT, AUTH, ONBD, CNTR | 10 | 2/8/0 | Verified ACH payments into the per-contract held payment drive the funding transitions; fees and refunds live here. |
| 13 | MILE | Milestones, Releases & Founder Payouts | M7 part 2 + M8 releases | PLAT, AUTH, ONBD, CNTR, FUND | 11 | 7/4/0 | Milestone releases from the held payment need funded contracts and CNTR authorizations. |
| 14 | DIST | P&L Reporting & Investor Distributions | M8 part 2 | PLAT, AUTH, ONBD, NEGO, CNTR, FUND, MILE | 8 | 1/7/0 | Distributions need ACTIVE contracts, the ledger and payout accounts. |
| 15 | DASH | Founder & Investor Dashboards and Workspace Sync | M9 | PLAT, AUTH, PITCH, NEGO, CNTR, FUND, MILE, DIST | 9 | 2/7/0 | Aggregates contracts, ledger, fees, milestones and distributions. |
| 16 | ASST | Investor Assistance Panel | M10 | PLAT, AUTH, CNTR, MILE, DIST, DASH | 5 | 2/3/0 | Reads DASH snapshots plus contract/ledger/P&L tools. |
| 17 | MKT | Agentic Marketplace | M12 | PLAT, AUTH, ONBD, PITCH, FUND, MILE, CNTR, POC | 13 | 5/8/0 | Needs payments, ledger and payout accounts (all free while charging is off). |
| 18 | ADMN | Admin Panel & Dispute Resolution | M15 | PLAT, AUTH, ONBD, PITCH, POC, NEGO, CNTR, LEGAL, FUND, MILE, DIST, DASH, MKT | 20 | 7/12/1 | Its queues and dispute decisions act on every earlier module (spec §14: M15 after M12). |
| 19 | MOB | Mobile App (Flutter) | M13 | PLAT, AUTH, ONBD, NEGO, CNTR, LEGAL, MILE, DASH, ADMN, FUND | 7 | 1/6/0 | Mobile reuses the finished web-facing APIs, including funding instructions, accreditation status and disputes. |

## 2. Module dependency graph

```mermaid
flowchart LR
  PLAT["01 PLAT"]
  AUTH["02 AUTH"]
  ONBD["03 ONBD"]
  PITCH["04 PITCH"]
  POC["05 POC"]
  MATCH["06 MATCH"]
  ADVS["07 ADVS"]
  MENT["08 MENT"]
  NEGO["09 NEGO"]
  CNTR["10 CNTR"]
  LEGAL["11 LEGAL"]
  FUND["12 FUND"]
  MILE["13 MILE"]
  DIST["14 DIST"]
  DASH["15 DASH"]
  ASST["16 ASST"]
  MKT["17 MKT"]
  ADMN["18 ADMN"]
  MOB["19 MOB"]
  PLAT --> AUTH
  PLAT --> ONBD
  AUTH --> ONBD
  PLAT --> PITCH
  AUTH --> PITCH
  ONBD --> PITCH
  PLAT --> POC
  AUTH --> POC
  ONBD --> POC
  PITCH --> POC
  PLAT --> MATCH
  AUTH --> MATCH
  ONBD --> MATCH
  PITCH --> MATCH
  PLAT --> ADVS
  AUTH --> ADVS
  PITCH --> ADVS
  PLAT --> MENT
  AUTH --> MENT
  PITCH --> MENT
  ADVS --> MENT
  PLAT --> NEGO
  AUTH --> NEGO
  PITCH --> NEGO
  MATCH --> NEGO
  ADVS --> NEGO
  PLAT --> CNTR
  AUTH --> CNTR
  NEGO --> CNTR
  PLAT --> LEGAL
  AUTH --> LEGAL
  NEGO --> LEGAL
  CNTR --> LEGAL
  ONBD --> LEGAL
  PLAT --> FUND
  AUTH --> FUND
  ONBD --> FUND
  CNTR --> FUND
  PLAT --> MILE
  AUTH --> MILE
  ONBD --> MILE
  CNTR --> MILE
  FUND --> MILE
  PLAT --> DIST
  AUTH --> DIST
  ONBD --> DIST
  NEGO --> DIST
  CNTR --> DIST
  FUND --> DIST
  MILE --> DIST
  PLAT --> DASH
  AUTH --> DASH
  PITCH --> DASH
  NEGO --> DASH
  CNTR --> DASH
  FUND --> DASH
  MILE --> DASH
  DIST --> DASH
  PLAT --> ASST
  AUTH --> ASST
  CNTR --> ASST
  MILE --> ASST
  DIST --> ASST
  DASH --> ASST
  PLAT --> MKT
  AUTH --> MKT
  ONBD --> MKT
  PITCH --> MKT
  FUND --> MKT
  MILE --> MKT
  CNTR --> MKT
  POC --> MKT
  PLAT --> ADMN
  AUTH --> ADMN
  ONBD --> ADMN
  PITCH --> ADMN
  POC --> ADMN
  NEGO --> ADMN
  CNTR --> ADMN
  LEGAL --> ADMN
  FUND --> ADMN
  MILE --> ADMN
  DIST --> ADMN
  DASH --> ADMN
  MKT --> ADMN
  PLAT --> MOB
  AUTH --> MOB
  ONBD --> MOB
  NEGO --> MOB
  CNTR --> MOB
  LEGAL --> MOB
  MILE --> MOB
  DASH --> MOB
  ADMN --> MOB
  FUND --> MOB
```

Spec mapping (spec v1.5): PLAT=M0, AUTH=M1 (+ admin roles and 2FA from M15), ONBD=M2 (+ accreditation), PITCH=M3, POC=M16, MATCH=M14, ADVS=M4, MENT=M11, NEGO=M5, CNTR=M7 (state machine, holds, dispute records), LEGAL=M6, FUND=M8 (ledger, held payments, platform fee, refunds) + M7 (funding phases, ACH payment requests), MILE=M7 (milestones) + M8 (releases, payouts), DIST=M8 (P&L, distributions, calculator, reconciliation), DASH=M9, ASST=M10, MKT=M12, ADMN=M15, MOB=M13. See assumption A-01.

## 3. Features by module

### 01 PLAT: Platform Foundation

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| PLAT-F01 | Monorepo scaffold and dev stack | M | — | Create the repo layout, toolchains and a Docker Compose dev stack that boots every infrastructure dependency. |
| PLAT-F02 | Core API skeleton, config, health, errors, logging | M | PLAT-F01 | Django 5.2 + DRF project with env-driven settings, `/api/v1` routing, health endpoints, the error envelope, request-id middleware and redacted JSON logs. |
| PLAT-F03 | CI pipeline and Docker images | M | PLAT-F02 | GitHub Actions running lint, type checks and tests against real Postgres and Redis service containers, a dependency security scan, and Docker image builds per service. |
| PLAT-F04 | Base models, User fields, pagination, money, concurrency | M | PLAT-F02 | Abstract UUID base model with timestamps, the custom `User` model (fields only), cursor pagination, `Money` helpers and the `version` optimistic-concurrency mixin. |
| PLAT-F05 | Idempotency-Key handling | S | PLAT-F04 | A decorator/mixin that stores and replays responses for mutating endpoints that require `Idempotency-Key`. |
| PLAT-F06 | Hash-chained audit log | M | PLAT-F04 | Append-only, gapless, HMAC-chained audit log with a recording API, verification endpoint, admin export and a daily verification job. |
| PLAT-F07 | Outbox, domain events and Celery | M | PLAT-F04, PLAT-F06 | Transactional outbox, an in-process event subscription registry, a Celery dispatcher with retries, and exactly one beat scheduler. |
| PLAT-F08 | Background job framework | S | PLAT-F07 | Generic `Job` model, `jobs.start(kind, owner, target, fn)` helper and `GET /jobs/{id}` for polling slow generation work. |
| PLAT-F09 | Provider registry and circuit breakers | S | PLAT-F02 | A registry resolving each external provider by name to a real or fake implementation from config, wrapping calls with pybreaker and timeouts. |
| PLAT-F10 | Rate limiting and AI quotas | S | PLAT-F02 | DRF throttle classes (per IP and per user) for auth, AI, upload and payment scopes, plus a Redis-backed per-user daily AI token quota. |
| PLAT-F11 | Encryption helper and encrypted fields | S | PLAT-F04 | AES-256-GCM envelope encryption with versioned keys and an `EncryptedTextField` for PII and tokens. |
| PLAT-F12 | File storage and malware scanning | M | PLAT-F04, PLAT-F07, PLAT-F09, PLAT-F10 | Presigned S3 uploads/downloads, upload completion with MIME sniffing and SHA-256, and an async ClamAV scan setting `scan_status`. |
| PLAT-F13 | AI service skeleton and service-to-service auth | M | PLAT-F02, PLAT-F09 | FastAPI 0.165 AI service with health endpoints, a Core client that mints short-lived audience-bound service JWTs, and AI-side verification with `kid` rotation. |
| PLAT-F14 | LLM gateway and structured outputs | M | PLAT-F13, PLAT-F10 | LangChain-based gateway in the AI service: per-task model config, completion, SSE streaming, JSON-Schema structured output with one retry, prompt-injection data wrapping, token accounting and a FakeLLM. |
| PLAT-F15 | Real-time gateway skeleton | M | PLAT-F13, PLAT-F07, PLAT-F08 | FastAPI WebSocket gateway that authenticates connections, asks Core to authorize each channel subscription, and fans out Redis Pub/Sub messages; plus a Core `rt.publish` helper. |
| PLAT-F16 | Notification framework | M | PLAT-F07, PLAT-F09, PLAT-F15 | `notify()` API, event catalogue with mandatory flags, preferences, in-app storage and APIs, Resend email and FCM push channel providers (with fakes), dedupe. |
| PLAT-F17 | Web app shell and design system (FE) | M | PLAT-F02 | React 19 + Vite + TypeScript app with React Router, TanStack Query, Zustand, Tailwind 3.4, shadcn/ui, Recharts; layout with the UI-2 navigation, typed API client, error-envelope handling, WS client, `AIGeneratedLabel` and `LegalDisclaimer` components. |
| PLAT-F18 | Notifications web UI (FE) | S | PLAT-F16, PLAT-F17 | Notification bell with unread count, list page with mark-read, and a preferences page with locked mandatory toggles; live updates on `user:{id}`. |
| PLAT-F19 | Seed data framework | S | PLAT-F04, PLAT-F06 | `manage.py seed` command with per-module seed registrations and `manage.py createadmin`. |
| PLAT-F20 | Platform settings and operating switches | S | PLAT-F06, PLAT-F04, PLAT-F07 | Typed key/value settings with defaults, a cached reader, an audited writer, a `setsetting` management command for development, and the launch-gate validator for `HELD_PAYMENTS_ENABLED`. |
| PLAT-F21 | AI budget metering and degradation | M | PLAT-F14, PLAT-F20 | Meter every LLM call's cost from token usage and a configured price table, accept hosting cost entries, keep `AiBudgetPeriod` per month, compute the level, and enforce the degradation policy in the gateway. |

### 02 AUTH: Authentication & Authorization

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| AUTH-F01 | Local registration and email verification | M | PLAT-F04, PLAT-F06, PLAT-F10, PLAT-F16 | Register with email, password, full name and role; send a 24 h verification link; verify and resend. |
| AUTH-F02 | Password login, lockout and access tokens | M | AUTH-F01 | Authenticate with email and password, enforce lockout, issue a 15-minute access JWT and a refresh token (cookie or body). |
| AUTH-F03 | Refresh rotation, reuse detection and sessions | M | AUTH-F02 | Rotate refresh tokens, detect reuse and revoke families, logout, logout-all, list and revoke sessions. |
| AUTH-F04 | Authentication class, permissions and access gate | M | AUTH-F03 | DRF JWT authentication that loads the user and checks `token_version`, permission classes for roles and active status, the platform access gate, the object-access helper and `GET /auth/me`. |
| AUTH-F05 | Password reset and change | S | AUTH-F04 | Forgot-password email with a 1-hour single-use token, reset confirmation, and authenticated password change that revokes other sessions. |
| AUTH-F06 | Social sign-in (Google, LinkedIn) | M | AUTH-F04 | Exchange an OAuth authorization code (PKCE) for verified identity via an `OAuthProvider` interface, link or create accounts, and collect the role for new social users. |
| AUTH-F07 | Account status machine, suspension and deactivation | M | AUTH-F04 | Central `set_status` service with allowed transitions, admin suspend/reactivate endpoints, and self-deactivation that anonymises PII and revokes sessions. |
| AUTH-F08 | Real-time gateway JWT validation | S | AUTH-F04, PLAT-F15 | Make the RT gateway validate real access tokens (signature, expiry, `token_version` via Core) and close sockets when a token expires or the user is revoked. |
| AUTH-F09 | Web auth screens and route guards (FE) | M | AUTH-F06, AUTH-F07, PLAT-F17 | Login, register (with role picker), verify-email landing, resend, forgot/reset, social callback with role pick, session list, deactivate; silent refresh and route guards based on `/auth/me`. |
| AUTH-F10 | Admin and Super Admin roles and permissions | M | AUTH-F07 | `AdminProfile`, the permission classes, Super Admin admin-management endpoints, the last-Super-Admin invariant, and `createadmin` creating a Super Admin who must enrol 2FA on first login. |
| AUTH-F11 | Admin TOTP 2FA and admin sessions | M | AUTH-F10, PLAT-F11 | TOTP enrolment with QR provisioning URI, recovery codes, the second login step, lockout, admin token lifetimes, the `RequiresMfa` gate on `/admin/*`, and the web-only rule. |
| AUTH-F12 | Web Admin Panel shell, admin login and 2FA enrolment (FE) | M | AUTH-F11, AUTH-F09 | Separate `/admin` route tree with its own layout and navigation (Overview, KYC, Moderation, Accounts, Disputes, Contracts, Payouts, Marketplace, Monitoring, Audit log, Admins & Settings), the 2FA login step, enrolment screen, recovery codes screen and Super Admin admin-management screens. |

### 03 ONBD: Profile Onboarding & User Verification

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| ONBD-F01 | Role profiles and completeness | M | AUTH-F04 | Founder, investor and engineer profile models with validation, `GET/PATCH /onboarding/profile` and the completeness calculator. |
| ONBD-F02 | Onboarding wizard state and status transitions | M | ONBD-F01 | Per-role steps, step completion and skip, progress, and the `next_step` resolver for `/auth/me`; moves the account to `pending_verification`. |
| ONBD-F03 | AI onboarding interview | M | ONBD-F02, PLAT-F14 | Resumable chat where the AI asks structured questions for the caller's role and extracts profile fields into a schema as suggestions. |
| ONBD-F04 | CV upload and field extraction | M | ONBD-F02, PLAT-F12, PLAT-F14 | Presign and complete CV uploads, extract text from PDF (pypdf) and DOCX (python-docx), map to profile fields with the LLM, and apply accepted fields. |
| ONBD-F05 | Investor preferences and change events | S | ONBD-F01 | Persist investor preferences as a distinct sub-resource and emit `profile.preferences_changed` whenever industries, stages, ticket range, currency or risk appetite changes. |
| ONBD-F06 | Identity verification submission and auto-checks | M | ONBD-F02, PLAT-F12 | Submit ID front/back and selfie, run automated checks through `IdentityCheckProvider` (fake now) and set `auto_passed` or `needs_review`. |
| ONBD-F07 | Admin verification console API | M | ONBD-F06, AUTH-F10 | Admin queue, case detail, audited presigned document viewing, and approve/reject decisions that drive account status and notifications. Decisions: approve, reject or request a new document. |
| ONBD-F08 | US eligibility guard | S | ONBD-F01 | A DRF permission and helper that block financial actions for users whose country is not supported, with a clear message. |
| ONBD-F09 | Web onboarding wizard and CV review (FE) | M | ONBD-F05, ONBD-F04, AUTH-F09 | Step rail with progress and completeness, role-specific forms, CV upload with a field-by-field accept/edit diff. |
| ONBD-F10 | Web AI interview and identity upload (FE) | M | ONBD-F09, ONBD-F03, ONBD-F06 | Interview chat with streaming replies and a suggestions panel, ID front/back/selfie upload with scan status, verification status page with rejection reason and resubmit. |
| ONBD-F11 | Web admin verification console (FE) | S | ONBD-F07, ONBD-F10, AUTH-F12 | Admin queue table with filters, case detail with document viewer and checks, and a decision dialog with required reason on reject. Lives inside the Admin Panel shell (KYC nav item) and adds the request-document dialog. |
| ONBD-F12 | KYC image retention and deletion | S | ONBD-F07, PLAT-F20 | Daily job that finds closed accounts past the retention period, deletes their ID and selfie objects from S3, records hashes and `images_deleted_at`, and writes an audit entry. |
| ONBD-F13 | Accredited-investor verification | M | ONBD-F08, PLAT-F09, PLAT-F20 | `AccreditationProvider` interface with a fake (methods, redirect, signed webhook), `AccreditationCheck` lifecycle, expiry and reminder tasks, and the `require_accreditation` permission. |
| ONBD-F14 | Web accreditation flow (FE) | S | ONBD-F13, ONBD-F10 | Investor accreditation page: method picker, hand-off to the provider, status and expiry, renewal prompt, and the blocking message on sign/fund screens. |

### 04 PITCH: Startup Pitch & Documents

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| PITCH-F01 | Startup CRUD and visibility | M | ONBD-F07 | Create, list, read, update and delete startups with ownership, slug generation, status field and the `visible_to(user)` query. |
| PITCH-F02 | Conversational pitch engine | L | PITCH-F01, PLAT-F14 | Multi-step pitch session: AI asks the step question, runs a sufficiency check and follow-ups, stores structured answers, tracks step states and progress, supports edits and force-complete. |
| PITCH-F03 | Project context file | M | PITCH-F02 | Generate and version the project context (JSON schema `project_context.v1` + Markdown render) from pitch answers, startup fields and founder profile; emit `context.versioned`. |
| PITCH-F04 | Artifact framework and jobs | M | PITCH-F03, PLAT-F08, PLAT-F12 | Artifact model, the versioned template registry (`doc_template.<kind>.v1`: sections, order, slot types, length limits, layout), slot validation, versioning, generation jobs per kind, list/preview/download APIs, and an orchestration endpoint that generates all four after pitch completion. |
| PITCH-F05 | Feasibility report (content + PDF) | M | PITCH-F04 | Generate the feasibility report content with the long-form model and render it to PDF with ReportLab, including the AI label in the header of every page. |
| PITCH-F06 | Pitch deck (content + PPTX) | M | PITCH-F04, PITCH-F05 | Generate 10–14 slide contents and render to PPTX with python-pptx using a CrowdRaise template. |
| PITCH-F07 | Proposal and executive summary (PDF) | M | PITCH-F04, PITCH-F05 | Generate the detailed proposal and a 1–2 page executive summary and render both to PDF. |
| PITCH-F08 | Publish startup and public pitch API | S | PITCH-F05, PITCH-F06, PITCH-F07 | Publish a ready startup and expose the investor-facing pitch detail (overview, pitch answers, documents, AI analysis summary, PoC URL when live). |
| PITCH-F09 | Web startup editor and pitch chat (FE) | M | PITCH-F02, ONBD-F10 | Startup list and editor, and the AI Pitch Builder: step rail (completed/current/pending), streaming chat, progress bar, answer editing and force-complete. |
| PITCH-F10 | Web generation status and documents (FE) | M | PITCH-F08, PITCH-F09 | Job progress view, document previews and downloads with version history, regenerate buttons and the publish-startup action. |
| PITCH-F11 | Web pitch detail page (FE) | M | PITCH-F10 | Investor-facing pitch page: status, funding ask, equity, tabs (Overview, Pitch, Feasibility, Documents, AI Analysis), a PoC tab slot (filled by POC-F14), Fund/Make offer and Message founder buttons (disabled until NEGO-F01). |
| PITCH-F12 | Gold examples and document quality checker | L | PITCH-F07, PLAT-F21 | Gold-example library loading, step-1 code checks (length, page counts, copied facts, slot types), the AI rubric checker, targeted single regeneration, flagging, the founder's review confirmation, and the Needs review badge on the documents page. |
| PITCH-F13 | Regression set and QA gate | M | PITCH-F12 | 12 fictional startup fixtures with assertions, a no-AI CI job (code checks and renderers on stored outputs), a live job for prompt/template/model changes and nightly, baseline storage and the person-only baseline acceptance command. |
| PITCH-F14 | Issuer details and Form D tracking | S | PITCH-F08 | Issuer fields with EIN encryption (optional for publishing), Form D reminder after the first funded phase, and the record endpoint, plus the issuer section in the startup editor. |

### 05 POC: PoC Runtime & Studio

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| POC-F01 | PoC spec schema, validator and safety check | M | PLAT-F14 | Define `poc_spec.v1` as a JSON Schema shared by Core, the AI service and the runtime (package `packages/poc-spec`), plus the safety check and a JSONLogic operator allow-list. |
| POC-F02 | Product-type templates | S | POC-F01 | Ten template default specs seeded as `PocTemplate` rows, each valid against the schema, and a selector that picks a template from the context's industry and revenue model. |
| POC-F03 | Startup team members | S | PITCH-F01, ONBD-F07 | `StartupMember` with owner backfill, invite of registered active users as editors by email, removal, and the `startups.is_team_member(user, startup)` check. |
| POC-F04 | Spec generation with cache | M | POC-F02, POC-F03, PITCH-F03, PLAT-F08, PLAT-F21 | `PocSite` creation, generation job calling the AI service task `poc_spec_generate`, cache-key lookup, validation with one retry, version 1 creation, quotas and AI budget checks. |
| POC-F05 | Versions, undo and rollback | S | POC-F04 | Version list and read endpoints, undo, and the version-creation service every edit path uses. |
| POC-F06 | Runtime API and per-visitor sandbox | L | POC-F05, PLAT-F13 | New FastAPI service `apps/poc-runtime`: snapshot fetch and cache, sandbox CRUD over a copy of sample data in Redis, reset, rate limits, CSP and the internal refresh endpoint. |
| POC-F07 | Generic runtime frontend | L | POC-F06 | New Vite app `apps/poc-web` served from the PoC origin that renders any valid spec: navigation, page types (landing, list, detail, form, dashboard with Recharts, checkout, profile, content, order), flows, personas, demo banner and Reset demo. |
| POC-F08 | Visual edits | M | POC-F05 | Endpoint applying a client-built JSON Patch limited to visual paths (texts, labels, colours, logo, sample data, order and visibility of pages and fields) to the latest draft, with no AI call. |
| POC-F09 | Patch-only AI chat edits | M | POC-F08, POC-F07 | Chat edit flow: AI task `poc_chat_patch` returns a JSON Patch, Core validates and stores a preview with diff and preview URL, the user accepts or rejects. |
| POC-F10 | Publish, unpublish, takedown and expiry | M | POC-F09 | Publish any version as the single live one, unpublish, the takedown service, expiry warnings and purge, and restore. |
| POC-F11 | Quotas, usage meter and credit slot | S | POC-F09 | `PocUsage` counters, the quota service used by F04 and F09, the `CreditSpender` registry (empty until MKT), and the usage endpoint data for the studio meter. |
| POC-F12 | Upgrade tier behind a flag | L | POC-F10, POC-F11 | Upgrade request records and gate, codegen task, `PocContainerProvider` interface with a fake, build/run/scale-to-zero/expiry lifecycle, and the `/custom/` route in the runtime — all off unless `UPGRADE_TIER_ENABLED=true`. |
| POC-F13 | Web PoC Studio (FE) | L | POC-F12, PITCH-F10 | Studio at `/startups/:id/poc`: live preview iframe, visual edit mode (inline text, colour pickers, logo upload, sample data table, drag to reorder, show/hide), chat edit panel with patch diff and accept/reject, version history with undo and rollback, publish/unpublish, usage and quota meter, upgrade request (hidden when the flag is off). |
| POC-F14 | Web team members and pitch-page embed (FE) | S | POC-F13, PITCH-F11 | Team members screen (invite, remove) and the PoC embed on the investor pitch page: sandboxed iframe of the live URL plus "Open in new tab", hidden when there is no live version. |
| POC-F15 | PoC spec checker and fit check | M | POC-F12 | Code checks 1–8 using the shared flow engine, the small-model fit check, `check_report` storage, hard/soft failure handling, the "Fix before publishing" list and acknowledgement in the Studio, and checks on edit previews. |

### 06 MATCH: Matchmaking & Discovery

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| MATCH-F01 | Weighted scoring engine | S | ONBD-F05, PITCH-F01 | Pure, deterministic function computing the four factors, the weighted 0–100 score and the breakdown. |
| MATCH-F02 | Score persistence and async recompute | M | MATCH-F01, PITCH-F08, PLAT-F07 | Store `MatchScore` rows, recompute on the trigger events via Celery, provide a full rebuild command, and notify investors of high matches. |
| MATCH-F03 | Matching preferences API | S | MATCH-F02 | Investor-only read/update of matching preferences, delegating to the investor profile and its change event. |
| MATCH-F04 | Ranked discovery feed | M | MATCH-F03 | Cursor-paginated feed of published startups ordered by score desc, then published_at desc, with card fields and an engagement filter. |
| MATCH-F05 | Search, filters and sort | M | MATCH-F04 | Postgres full-text search on name, tagline and industry combined with filters and sort options. |
| MATCH-F06 | Score detail endpoint | S | MATCH-F04 | Return the score, breakdown, weights and human-readable reasons for one startup for the calling investor. |
| MATCH-F07 | Web discovery marketplace (FE) | M | MATCH-F05, MATCH-F06, PITCH-F11 | Startup Market page: ranked feed, search box, filter panel, sort, cards with match % and live-demo badge, "why this match" popover and View Pitch. |
| MATCH-F08 | Web landing page (FE) | S | PLAT-F17, AUTH-F09 | Public landing page with Sign In and Get Started CTAs, founder/investor journey tabs, process overview and capability tiles. |

### 07 ADVS: Advisory Panel / Hybrid RAG

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| ADVS-F01 | Embedding provider slot and Chroma client | S | PLAT-F13 | `EmbeddingProvider` interface (`embed(texts) -> list[list[float]]`, `dim`) with `FakeEmbeddingProvider` (deterministic hashing, normalised) and an empty `real` slot raising `ProviderNotConfigured`; Chroma HTTP client wrapper with collection helpers. |
| ADVS-F02 | Indexing pipeline | M | ADVS-F01, PITCH-F04, PLAT-F07 | Chunk and embed context versions and ready artifacts into the startup collection on events; index KB docs into `kb_global`; track `IndexRecord`s; full re-index command. |
| ADVS-F03 | Retrieval and confidence routing | M | ADVS-F02, PLAT-F14 | Retrieve top-k, compute confidence, route to KB answer, Tavily web answer or insufficient-information, and return citations; implemented as a LangGraph graph in the AI service. |
| ADVS-F04 | Advisory sessions and streaming messages | M | ADVS-F03 | Session CRUD and message endpoint in Core: access checks, history, SSE proxy of the AI stream, persistence of the final message with route/confidence/citations. |
| ADVS-F05 | Founder advisor real-world evaluation | S | ADVS-F04 | Founder mode: classify the question (market, competitor, product, finance, other) and add a Tavily search for market/competitor questions, merging web citations with KB citations. |
| ADVS-F06 | Feasibility review endpoint | S | PITCH-F05 | Return the latest feasibility artifact's financial, legal and operational sections and a download link for viewers allowed to see the startup. |
| ADVS-F07 | RAG evaluation harness | M | ADVS-F05 | Seed two startups with contexts and a JSON question set covering the four question types; a pytest suite (using the fake embedder and a scripted fake LLM) asserting routes, refusals and zero leakage. |
| ADVS-F08 | Web advisory chat and feasibility tab (FE) | M | ADVS-F06, ADVS-F07, PITCH-F11 | Advisory chat (sessions list, streaming answers, route badge KB/Web/None with confidence, citations drawer) on the pitch page for investors and in the founder workspace; feasibility tab content on the pitch page. |

### 08 MENT: Startup Mentorship

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| MENT-F01 | Global knowledge base ingestion and seed | M | ADVS-F02, AUTH-F04 | Admin endpoints to add, list and remove KB documents, which are scanned, text-extracted and indexed into `kb_global`; a seeder with curated starter content (fundraising, PMF, GTM, US legal basics (Delaware C-corp, SAFEs, Reg D), financial modelling). |
| MENT-F02 | Mentor conversation with hybrid RAG | M | MENT-F01, ADVS-F04 | Thread per founder per startup, streaming message endpoint that uses the ADVS RAG graph over `startup_{id}` + `kb_global`, and durable history. |
| MENT-F03 | Actionable steps and action items | M | MENT-F02 | Structured mentor output with 1–5 steps and measurable outcomes, persisted as `MentorActionItem`s, plus the action-items API. |
| MENT-F04 | Advice memory and follow-up | M | MENT-F03 | Inject open/completed items and the rolling summary into the prompt, dedupe new steps against open items, and update the summary after each turn. |
| MENT-F05 | Web mentor chat and checklist (FE) | M | MENT-F04, PITCH-F09 | Founder mentor page: streaming chat, steps rendered as a checklist, action-item side panel with open/done/dismissed filters. |

### 09 NEGO: Assisted Chat Mode / Negotiation

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| NEGO-F01 | Deal lifecycle and entry points | M | PITCH-F08, MATCH-F04, ADVS-F04 | Deal model, create/list/get/abandon, participant helpers, founder notification, and registrations: MATCH engagement provider (`contracted`/`abandoned`), ADVS DD access rule (investor with a deal). |
| NEGO-F02 | Deal messages and history | M | NEGO-F01, PLAT-F05 | Persist messages with per-deal monotonic `seq`, REST send (idempotent by `client_id`) and history pagination, publish to the shared room channel, and register the `room:` RT authorizer. |
| NEGO-F03 | Real-time room behaviour | M | NEGO-F02, AUTH-F08 | WS send path through the gateway (gateway forwards `message.send` to Core), typing and read indicators, reconnect gap-fill protocol by `last_seq`, and a latency test. |
| NEGO-F04 | Shared terms panel | M | NEGO-F02 | Term model with typed validation per §8.5.4 key, propose/update by either party, versioning and state changes, and broadcasts `term.updated`. |
| NEGO-F05 | Term confirmation | S | NEGO-F04 | Each party agrees to a specific term version; confirmed when both agree on the current version; any change returns it to under_discussion. |
| NEGO-F06 | Private positions | S | NEGO-F04 | Each party sets, reads and clears confidential numeric limits per term; strictly party-scoped. |
| NEGO-F07 | Deterministic term checks and benchmarks | M | NEGO-F04, ADVS-F03 | Rule-based checks that flag risky or below-market terms with severity and reason, and a benchmark lookup (KB route via ADVS, then web) for valuation/equity norms by stage and industry. |
| NEGO-F08 | Private deal agent | L | NEGO-F06, NEGO-F07, NEGO-F03 | LangGraph agent per party producing analysis, flags (deterministic + LLM) and a suggested reply; on-demand and debounced auto triggers; delivery only on the party channel; use/dismiss tracking. |
| NEGO-F09 | Impartial orchestrator: term extraction | M | NEGO-F05, NEGO-F03 | After each shared message, extract candidate terms from recent chat into the terms panel (as `pending` or updates), increment discussion counters, and post system notes; never reads private data. |
| NEGO-F10 | Deadlock detection and overlap check | M | NEGO-F09, NEGO-F06 | Periodic and event-driven deadlock detection per term, and resolution that reports only overlap or no overlap per deadlocked term, as orchestrator messages to both parties, without revealing limits. |
| NEGO-F11 | Real-time contract builder (live term sheet) | S | NEGO-F05 | Build a live term-sheet view from the terms panel (grouped sections, confirmed vs open) and push `termsheet.updated` on every term change. |
| NEGO-F12 | Deal summary extraction and confirmation | M | NEGO-F11, NEGO-F09 | "Finalise deal" extracts a structured Deal Summary from confirmed terms plus chat (LLM fills only missing optional fields, flagged), validates required terms and invariants, versions it, and runs two-party confirmation. |
| NEGO-F13 | Final review agent | S | NEGO-F12 | Before confirmation is enabled, an AI + deterministic check for missing or inconsistent terms, shown to both parties as `review_findings`. |
| NEGO-F14 | Web deal room: chat and shared terms (FE) | M | NEGO-F11, PITCH-F11 | Deals list, deal room with real-time chat (history, reconnect, typing, read), shared terms panel with states and agree buttons, live term sheet; enables Fund/Make offer and Message founder buttons on the pitch page. |
| NEGO-F15 | Web private agent panel and positions (FE) | M | NEGO-F14, NEGO-F08, NEGO-F10 | Private side panel: Ask agent, analysis, flags with severity, suggestion with Use (insert into composer) and Dismiss, private positions editor, orchestrator proposals highlighted in chat. |
| NEGO-F16 | Web deal summary review (FE) | S | NEGO-F15, NEGO-F13 | Finalise deal action, summary view with review findings, confirm / request changes, confirmation status for both parties. |

### 10 CNTR: Contract Core & State Machine

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| CNTR-F01 | Contract entity and creation from a confirmed summary | M | NEGO-F12 | Contract model, creation on `deal.agreed` with immutable terms snapshot, list/detail APIs with participant access, and the `contract:` RT authorizer. |
| CNTR-F02 | State machine transition engine | L | CNTR-F01, PLAT-F06, PLAT-F15, PLAT-F16 | The single `transition()` function with the full §9 table, guard registry, row lock, version check, history, audit, outbox event, RT publish and notifications. |
| CNTR-F03 | Dashboard real-time channel and reconcile | S | CNTR-F02, AUTH-F08 | Authorizer for `dashboard:{user_id}`, publish contract state to it, document the client reconcile-by-version protocol, and a latency test (≤2 s p95). |
| CNTR-F04 | Cooling-off timer | M | CNTR-F02 | Set cooling-off timestamps on entering COOLING_OFF and a beat task moving due contracts to ACTIVE when there is no open dispute and no hold. |
| CNTR-F05 | Dispute record, subject registry, raise and freeze | M | CNTR-F04, PLAT-F12 | Generic Dispute model, subject registry with the `contract` subject, raise endpoint with window check and evidence, freeze via `dispute_raised`, the cooling-off cancellation and fraud-report kinds, and participant read endpoints. |
| CNTR-F06 | Termination and draft cancellation | S | CNTR-F02 | Mutual termination requests, admin termination, and automatic DRAFT cancellation on `deal.abandoned`. |
| CNTR-F07 | Release eligibility and authorization tokens | S | CNTR-F05 | `can_release`, issuing and consuming single-use release authorizations bound to (contract, milestone, amount). |
| CNTR-F08 | Web contracts list and detail (FE) | M | CNTR-F06, CNTR-F03, NEGO-F16 | Contracts list and detail page: state timeline from history, countdowns, held-payment balance, live updates via WS with version reconcile, raise-dispute dialog, request cancellation (during cooling-off), terminate request/agree. |
| CNTR-F09 | Contract holds and suspension freeze | S | CNTR-F07, AUTH-F07 | `set_hold`/`clear_hold` services, hold guards in the engine and in `can_release`, the suspension handler, and the "Under admin review" banner on the contract page. |

### 11 LEGAL: Legal Context Agent & E-Signature

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| LEGAL-F01 | Private legal risk analysis and Q&A | M | NEGO-F12, PLAT-F14 | Per-party legal risk agent over current terms or the summary (US federal + Delaware by default) with severity and plain-English guidance, plus follow-up questions; delivered on the party channel. |
| LEGAL-F02 | Contract template library and counsel approval | M | LEGAL-F01, AUTH-F10, PLAT-F12 | `ContractTemplate` versions with placeholders, required terms and schedules; Super Admin create/version/approve/retire endpoints with the counsel approval record; the approved list for parties; a validator that every placeholder names a known summary term. |
| LEGAL-F03 | Contract drafting: template-only and full modes | L | LEGAL-F02, CNTR-F01, PLAT-F08 | Drafting job in the AI service: in `template_only` mode fill the selected approved template from the summary; in `full` mode run the LangGraph risk → draft → review → redraft pipeline. Both end with the independent review agent. |
| LEGAL-F04 | Numeric verification and template diff check | S | LEGAL-F03 | Pure function comparing every numeric summary term to the structured contract data; result stored on the version; send blocked on mismatch. In template-only mode also run the template diff check. |
| LEGAL-F05 | Contract PDF, approval and request changes | M | LEGAL-F04, CNTR-F06 | Render the contract version to PDF (ReportLab) with disclaimer footer, two-party approval per version, and request-changes that returns the deal to negotiation. |
| LEGAL-F06 | AI review hold before signature | S | LEGAL-F05, CNTR-F09 | Turn high-risk review findings into a contract hold, block send while held, show "Under admin review" to parties without private content, and provide `legal.return_to_parties` for ADMN. |
| LEGAL-F07 | Per-party briefings | M | LEGAL-F05 | Generate a private plain-English briefing per party for each contract version (protections, obligations, risks, deadlines, what-if scenarios). |
| LEGAL-F08 | E-sign provider and send for signature | M | LEGAL-F05, PLAT-F09, PLAT-F05, LEGAL-F06, ONBD-F13 | `ESignProvider` interface (create envelope, embedded signing URL, void, download signed PDF) with BoldSign eSignature REST adapter (API key) and a fake; send endpoint and signing-URL endpoint. |
| LEGAL-F09 | E-sign webhooks and signature completion | M | LEGAL-F08 | Verified, replay-windowed, deduplicated webhook endpoint updating signature records and driving `envelope_completed` / `envelope_failed`, storing the signed PDF and hash. |
| LEGAL-F10 | Structured deal record | S | LEGAL-F09 | Create the immutable `DealRecord` on completion and expose it to both parties and admins. |
| LEGAL-F11 | Web legal panel, draft and signing (FE) | M | LEGAL-F10, LEGAL-F07, CNTR-F08 | Private legal-guidance panel in the deal room and contract page, draft viewer with clause navigation and numeric-check status, approve/request changes, send for e-sign, embedded signing hand-off, signature status, private briefing view. |

### 12 FUND: Ledger, Held Payments & Contract Funding

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| FUND-F01 | Double-entry ledger core | M | PLAT-F04, PLAT-F06 | Ledger accounts, journal entries and postings with balance enforcement, append-only triggers, idempotent posting and derived balances. |
| FUND-F02 | Payment provider interface and fake | M | PLAT-F09 | `PaymentProvider` interface (create_held_payment, create_payment_request for ACH, move_to_financial_account, transfer_to_connected_account, create_payout (manual), refund, connected accounts, signed webhooks) and a full `FakePaymentProvider`; the Stripe Connect + Treasury adapter slot stays empty (AD-4). |
| FUND-F03 | Per-contract held payment | S | FUND-F01, CNTR-F02 | Create the contract's held payment (financial account + transfer_group) and its ledger account on AWAITING_FUNDING, and the held-balance endpoint. |
| FUND-F04 | Funding phases and ACH payment requests | M | FUND-F02, FUND-F03, ONBD-F08, ONBD-F13 | Phase rows from the terms snapshot, funding instructions with ACH payment requests (phase amount + investor fee), opening schedule and the funding-instructions endpoint. |
| FUND-F05 | Payment webhooks and funding transitions | M | FUND-F04, PLAT-F05 | `POST /webhooks/payments` with verification, replay window and dedupe; ledger posting; phase updates; state-machine events for lump-sum and phased flows; failure and late-event handling. |
| FUND-F06 | Investment platform fee | M | FUND-F05 | Fee rates copied into the terms snapshot at signing, the fee calculators, fee postings on payments in, the fee breakdown endpoint, and fee refunds on refunds. |
| FUND-F07 | Treasury moves, ACH returns and unmatched payments | M | FUND-F06 | Move each paid phase amount into the contract's financial account, handle failed moves with one retry and a `MoneyRetryRequest`, process ACH returns after success, and park unmatched payments for Admin review. |
| FUND-F08 | Phase reminders and overdue default | M | FUND-F07 | Beat tasks for reminders (−3, −1, 0 days), overdue marking after grace, and `funding_defaulted` transition. |
| FUND-F09 | Refunds | M | FUND-F08 | Refund held balances on termination, confirmed cooling-off cancellation and funding default, with partial refunds, investor fee refunds, ledger postings and provider refunds funded from the financial account. |
| FUND-F10 | Web funding panel (FE) | S | FUND-F09, CNTR-F08, ONBD-F14 | Phases with ACH funding instructions (amount, investor fee, processing-cost note), payment status including pending ACH and returns, held balance and funding progress; accreditation-required banner when needed. |

### 13 MILE: Milestones, Releases & Founder Payouts

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| MILE-F01 | Milestones from the signed contract | S | FUND-F03 | Create milestone rows from the terms snapshot on AWAITING_FUNDING, validate sums, list endpoint for participants. |
| MILE-F02 | Milestone evidence submission | S | MILE-F01, CNTR-F07, PLAT-F12 | Founder submits evidence text and documents for a pending or rejected milestone in an ACTIVE contract. |
| MILE-F03 | Approval, rejection and escalation | M | MILE-F02 | Investor decision endpoints, review-window escalation task and admin decision endpoint. |
| MILE-F04 | Founder payout onboarding | S | FUND-F02, ONBD-F08 | Create/refresh a connected payout account for founders via the provider and track its status from provider webhooks. Bank accounts are verified by Stripe; account changes are reported to MILE-F11. |
| MILE-F05 | Release execution with authorization | M | MILE-F03, MILE-F04, FUND-F06 | On `milestone.approved`, obtain and consume a release authorization, post the release with the pro-rata fee, transition `milestone_approved`, then pay out the net amount. |
| MILE-F06 | Milestone reminders and overdue flags | S | MILE-F05 | Beat tasks for due −3 d reminders and overdue notifications, and the contract `has_overdue_milestone` flag. |
| MILE-F07 | Contract completion | S | MILE-F05 | Evaluate completion after each release and daily; transition `completed` when the guard holds. |
| MILE-F08 | Contract statement | S | MILE-F07 | Per-contract statement derived from postings. |
| MILE-F09 | Web milestones panel and statement (FE) | M | MILE-F08, FUND-F10 | Milestone timeline with statuses, founder evidence form with uploads, investor approve/reject dialog, payout onboarding prompt, statement tab, admin escalated-milestones page inside the Admin Panel shell; release amounts shown with the 1% founder fee and payout-account hold banner. |
| MILE-F10 | Milestone and release dispute subjects and outcomes | M | MILE-F05, CNTR-F05 | Register the `milestone` and `release` dispute subjects with windows and freeze functions, and implement `milestones.apply_outcome` for every outcome in both payment modes. |
| MILE-F11 | Payout account changes and release hold | S | MILE-F10 | Detect payout bank-account changes from provider events, record `PayoutAccountChange`, hold releases and payouts for 72 hours, notify investors, and show the hold on the milestones panel. |

### 14 DIST: P&L Reporting & Investor Distributions

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| DIST-F01 | P&L report submission and reminders | M | MILE-F08, PLAT-F12 | Founder P&L submission with period validation, listing for founder and investors with contracts, optional admin review, and reminder tasks. |
| DIST-F02 | Equity and distribution calculator | M | FUND-F01 | Pure Decimal calculator for priced round, SAFE conversion, cap table and distribution allocation (largest remainder), exposed at `POST /ledger/equity/{mode}`. |
| DIST-F03 | Distribution computation | M | DIST-F01, DIST-F02 | On accepted P&L, compute the distribution and per-contract allocations with loss carry-forward and exact rounding. |
| DIST-F04 | P&L consistency checks, challenges and payout holds | M | DIST-F03, CNTR-F05 | Run consistency checks on submitted reports, create `PayoutHold`s for flags and investor challenges, register the `payout` dispute subject, and provide hold release/correction services for ADMN. |
| DIST-F05 | Distribution approval and founder funding | M | DIST-F04, FUND-F06 | Founder approves the distribution, gets an ACH payment request for the total, and the verified payment moves it to `executing`. |
| DIST-F06 | Batch transfers and completion | M | DIST-F05, MILE-F04 | Execute all allocation transfers in one batch with idempotency keys, retries and failure states; on completion transition each contract and push dashboards. |
| DIST-F07 | Daily reconciliation | S | DIST-F06 | Daily job comparing ledger balances with provider balances, storing runs and alerting on mismatches; admin endpoint. |
| DIST-F08 | Web P&L, distributions and equity calculator (FE) | M | DIST-F07, MILE-F09, NEGO-F14 | Founder P&L form and history, distribution detail with allocations and approve/pay, investor distributions list, equity calculator page (also linked from the deal room), admin reconciliation page. |

### 15 DASH: Founder & Investor Dashboards and Workspace Sync

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| DASH-F01 | Founder dashboard API | M | DIST-F06 | Aggregate founder metrics, startup cards (status, funding progress, offers with deal links, documents, PoC), contracts panel (state, current milestone, next deadline countdown), milestone timeline, funding activity series and recent activity feed. |
| DASH-F02 | Investor dashboard API | M | DASH-F01 | Aggregate investor metrics, ROI, portfolio health and investment cards (startup, contract state, next milestone, last distribution, indicator). |
| DASH-F03 | Jira and Notion OAuth connections | M | PITCH-F01, PLAT-F11 | OAuth start/callback with state + PKCE, encrypted token storage and refresh, connection list, resource listing and selection, disconnect. |
| DASH-F04 | MCP sync and progress snapshots | M | DASH-F03, PLAT-F14 | Single-use grants, AI-service MCP clients for Atlassian remote MCP (Jira) and Notion MCP, normalisation into `ProgressSnapshot`, scheduled and on-demand sync jobs. |
| DASH-F05 | Progress API, live refresh and health indicator | M | DASH-F04, DASH-F02 | Progress endpoint with access rules and freshness, live polling while subscribed (≤1/60 s), WS push, and the Jira health indicator used by investor cards. |
| DASH-F06 | Dashboard real-time wiring | S | DASH-F05, CNTR-F03 | Push dashboard-relevant events (contract transitions, payments, milestones, distributions, progress) to `dashboard:{user_id}` as `dashboard.invalidate {sections[]}` so clients refetch only changed sections. |
| DASH-F07 | Web founder dashboard (FE) | M | DASH-F06, MILE-F09 | Founder dashboard page: metric tiles, startup cards with funding progress bars and offer links, contracts panel with countdowns, milestone timeline, Recharts funding chart, activity feed; live invalidation. |
| DASH-F08 | Web investor dashboard and progress panels (FE) | M | DASH-F07 | Investor dashboard: portfolio metrics, health summary, investment cards with indicator chips; startup progress page with Jira sprint/velocity chart/recent issues and Notion statuses/milestone notes, freshness label. |
| DASH-F09 | Web integrations settings (FE) | S | DASH-F08 | Founder integrations page per startup: connect Jira/Notion, resource picker, last sync time, sync now, disconnect, error states. |

### 16 ASST: Investor Assistance Panel

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| ASST-F01 | Read-only assistant tools and guardrails | M | DASH-F05, DIST-F01, MILE-F08 | Internal tool endpoints in Core for each tool, enforcing the investor's allowed startup set, plus AI-side tool wrappers. |
| ASST-F02 | Intent classification and tool routing | M | ASST-F01, PLAT-F14 | LangGraph graph: classify intent (Haiku) → select and call tools → collect results; refuses out-of-portfolio questions before tool calls. |
| ASST-F03 | Insight generation, streaming and history | M | ASST-F02 | Generate the plain-English answer with figures, trend, risks, sources and freshness; stream via SSE; persist threads and messages with tool-call logs. |
| ASST-F04 | Assistant evaluation set | S | ASST-F03 | Seeded portfolio with fake snapshots and ledger data; question set per intent and refusal cases; pytest asserting intents, tools called, figures present and refusals. |
| ASST-F05 | Web investor assistant (FE) | S | ASST-F04, DASH-F08 | Assistant chat panel on the investor dashboard and progress page: scope picker (one investment / portfolio), streaming answer, sources list with timestamps, freshness note, history. |

### 17 MKT: Agentic Marketplace

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| MKT-F01 | Seller listings and agent definitions | M | ONBD-F07, PLAT-F12, PLAT-F14 | Listing CRUD for engineers with schema validation, sample results, pricing, hosted agent definition (tool catalogue, model allow-list) or portable package upload; submit for review; versioning; unpublish. |
| MKT-F02 | Admin listing review and moderation | S | MKT-F01 | Admin queue and decisions (approve, reject with reason, suspend) with seller notifications. |
| MKT-F03 | Browse, search, filter and detail | M | MKT-F02 | Public (authenticated) listing search with filters and sort, and listing detail with schemas, samples, pricing, reviews, seller profile and run count. |
| MKT-F04 | Purchase and My agents | M | MKT-F03, FUND-F05, ONBD-F08 | Checkout through the payment provider, purchase webhook handling with ledger postings and fee, startup attachment, purchases list. |
| MKT-F05 | Portable delivery | S | MKT-F04 | Signed expiring download link for purchased portable agents; first download marks delivered. |
| MKT-F06 | Prepaid credits | M | MKT-F04, POC-F11 | Credit balance per user and currency in the ledger, top-ups via payment links and webhooks. |
| MKT-F07 | Hosted agent runs and per-run fees | M | MKT-F06 | Run form submission validated against inputs_schema, sandboxed prompt-based execution in the AI service with only catalogue tools, output validation, run history, daily caps, fee charging only on success. |
| MKT-F08 | Reviews | S | MKT-F07, MKT-F05 | Create and edit one review per eligible purchase; rating aggregates. |
| MKT-F09 | Seller earnings and payouts | M | MKT-F08, MILE-F04 | Earnings summary from postings and weekly payouts of the seller payable balance. |
| MKT-F10 | Marketplace refunds | S | MKT-F09 | Buyer refund requests under the 14-day conditions with reversing postings and access revocation. |
| MKT-F11 | Web marketplace and buyer screens (FE) | M | MKT-F10, PITCH-F09 | Agent marketplace with search/categories/filters, listing detail, purchase flow with startup picker, My agents, run form generated from inputs_schema, run history and outputs, credits page. |
| MKT-F12 | Web seller console and admin review (FE) | M | MKT-F11 | Seller console: listing editor (schemas, samples, pricing, hosted definition or package upload), status, earnings; admin listing review queue. |
| MKT-F13 | Purchase disputes and review moderation hooks | S | MKT-F10, CNTR-F05 | Register the `purchase` dispute subject with its window and payable hold, and provide `hide_review` and `decide_purchase_dispute` services for ADMN. |

### 18 ADMN: Admin Panel & Dispute Resolution

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| ADMN-F01 | Admin overview and queue framework | M | AUTH-F11, PLAT-F21, ONBD-F07 | A queue registry (`admin_queues.register(name, permission, count_fn, oldest_deadline_fn)`), the overview endpoint with counts, oldest deadlines and platform metrics, and the AI budget level. |
| ADMN-F02 | Platform settings and admin management API | S | ADMN-F01, PLAT-F20 | Super Admin endpoints to read and change platform settings and the AI budget, with the held-payments gate validator (Stripe approval + counsel opinion) and the platform fee rates, plus the admin list used by the screens. |
| ADMN-F03 | Conflict-of-interest guard and dual approval | M | ADMN-F01, CNTR-F05 | `coi.is_connected(admin, users)` over deals, contracts, purchases and startup membership, enforced on every case action; the dual-approval service and `DisputeApproval` records. |
| ADMN-F04 | Content reports and moderation cases | M | ADMN-F03, PITCH-F08, NEGO-F02, MKT-F08, POC-F10 | Report endpoint for users and `system`, grouping into cases, the moderation queue and case view with the content, reasons and owner history, and the target adapters (pitch, poc_site, deal_message, listing, review). |
| ADMN-F05 | Moderation decisions, account actions and appeals | M | ADMN-F04, AUTH-F07 | Keep/hide/remove decisions through each target's service, warn/suspend/reinstate with `AccountWarning`, owner notification, one appeal within 14 days decided by a different Admin. |
| ADMN-F06 | Dispute response, evidence and deadlines | M | ADMN-F03, MKT-F13 | Workflow states on top of CNTR's Dispute: notify the other party, accept a response with evidence, Admin evidence requests, deadline beat tasks, the disputes queue and party-side dispute list/detail. |
| ADMN-F07 | Dispute workspace and AI summary | M | ADMN-F06, DASH-F04, PLAT-F14 | One workspace payload with contract, milestone, confirmed deal summary, progress snapshots, payment and ledger history (held payment, transfers, fees), both parties' evidence and the AI summary; the summary job. |
| ADMN-F08 | Dispute decisions and exactly-once application | L | ADMN-F07, MILE-F10, DIST-F04 | Decision endpoint with outcome validation, second approval, and the apply step that drives CNTR, MILE and FUND exactly once, with failure handling and `MilestoneExtension`. |
| ADMN-F09 | Accreditation view and unmatched payments | S | ADMN-F08, FUND-F07, ONBD-F13 | Read-only accreditation list and detail for admins with `kyc`, and the queue of unmatched or returned payments with apply-to-phase or refund actions. |
| ADMN-F10 | Contract hold review | S | ADMN-F03, LEGAL-F06 | Queue of contracts on hold (AI review, admin, suspension, payout challenge); clear, return to parties (LEGAL request-changes path) or place a hold. |
| ADMN-F11 | Payout hold review | S | ADMN-F03, DIST-F04 | Queue of `PayoutHold`s; request documents from the founder, approve (paid in the next run) or correct the amount with the DIST calculator. |
| ADMN-F12 | PoC upgrade approvals and takedown control | S | ADMN-F05, POC-F12 | Queue of upgrade requests (only when the flag is on) with approve/reject, and clearing a PoC takedown after a moderation decision is reversed on appeal. |
| ADMN-F13 | Marketplace control | S | ADMN-F06, MKT-F10 | Review removal, purchase-dispute queue and decisions (refund or release of the seller payable), linking to MKT's listing review. |
| ADMN-F14 | Monitoring, money retries and integration pause | M | ADMN-F01, PLAT-F09 | Monitoring endpoint (failed jobs, failed webhooks, circuit breakers, `MoneyRetryRequest`s), job retry, confirmed money retry, and integration pause/resume wired into the provider registry. |
| ADMN-F15 | Audit log viewer, export and verify | S | ADMN-F01, PLAT-F06 | Filtered read-only audit list, CSV export with chain hashes, and on-demand chain verification. |
| ADMN-F16 | Web admin home, moderation and accounts (FE) | M | ADMN-F05, ONBD-F11 | Admin Panel home with queue cards and metrics, moderation queue and case view with decision and appeal dialogs, account actions page, and the KYC queue link. |
| ADMN-F17 | Web dispute queue and workspace (FE) | M | ADMN-F16, ADMN-F09 | Dispute queue with filters and deadlines, dispute workspace (evidence, progress data, ledger, held-payment and fee history, AI summary, decision form, second-approval view). |
| ADMN-F18 | Web holds, unmatched payments, marketplace and PoC queues (FE) | M | ADMN-F17, ADMN-F10, ADMN-F11, ADMN-F12, ADMN-F13 | Screens for contract holds, payout holds, unmatched payments, accreditation view, marketplace disputes and review removal, and PoC upgrade approvals. |
| ADMN-F19 | Web monitoring, audit log and settings (FE) | M | ADMN-F18, ADMN-F14, ADMN-F15, ADMN-F02, LEGAL-F02 | Monitoring page (jobs, webhooks, integrations, money retries), audit log viewer with export, Admins & Settings (Super Admin) with the pilot switches, AI budget meter and spend by feature, and the contract template library screens. |
| ADMN-F20 | Web report dialog and dispute screens for users (FE) | M | ADMN-F06, ADMN-F04, POC-F14, CNTR-F08 | Report-content dialog on the pitch page, PoC viewer, deal message menu, listing and review; raise-dispute flow from contract, milestone, release, payout, or purchase with evidence upload; respond screen with deadline; dispute status page. |

### 19 MOB: Mobile App (Flutter)

| ID | Feature | Size | Depends on | Description |
|---|---|---|---|---|
| MOB-F01 | Mobile backend: config, devices, push targets | S | PLAT-F16, AUTH-F04 | Version-gating config endpoint, device registration/removal, and registration of the push-target resolver so PLAT notifications reach devices through FCM. |
| MOB-F02 | Flutter scaffold and API client | M | MOB-F01 | Flutter app in `apps/mobile` with flavours (dev, prod), Riverpod, go_router, dio client with auth interceptor and refresh, error envelope parsing, secure storage, theming, AI label and legal disclaimer widgets, CI job for `flutter analyze` and `flutter test`. |
| MOB-F03 | Mobile auth, onboarding status and settings | M | MOB-F02, ONBD-F07 | Login, register, social sign-in (Google, LinkedIn via AppAuth/PKCE), onboarding status with ID document upload, role routing, settings, notification preferences, logout (device removal), forced/soft update gate. |
| MOB-F04 | Mobile dashboards with offline cache | M | MOB-F03, DASH-F06 | Founder and investor dashboards (cards, funding progress, milestones, countdowns, balances, held payment, returns) with live invalidation and an offline cache. |
| MOB-F05 | Mobile deal room | M | MOB-F04, NEGO-F13 | Deals list and deal room: history, real-time messages with reconnect and gap-fill, private agent panel (ask, use, dismiss), shared terms with agree, summary confirm. |
| MOB-F06 | Mobile contracts, legal and milestones | M | MOB-F05, LEGAL-F10, MILE-F05, FUND-F09, ADMN-F06 | Contract list/detail with state timeline, phases and pay links, milestones, private briefing, signing hand-off in an in-app browser, investor approve/reject, founder evidence upload with camera/gallery. Adds ACH funding instructions (view only, with fees), accreditation-required banner and dispute raise/respond. |
| MOB-F07 | Push notifications and deep links | M | MOB-F06 | FCM setup (Android + iOS/APNs), permission prompt, token registration and refresh, foreground banners, deep-link routing in all three app states, integration tests. |

## 4. Cross-module feature hand-offs

Features that later modules plug into (registries and events). The Implementer must use these, not reach into another module's internals.

| Provided by | Hook | Filled/used by |
|---|---|---|
| AUTH-F04 | `auth.register_next_step_resolver` | ONBD-F02 |
| AUTH-F12 | Admin Panel nav registry | ONBD-F11, MILE-F09, MKT-F12, ADMN-F16–F19 |
| PLAT-F15 | `rt.register_authorizer(prefix)` | NEGO-F02 (`room:`), CNTR-F01 (`contract:`), CNTR-F03 (`dashboard:`), DASH-F05 (`progress:`) |
| PLAT-F16 | `notifications.register_push_targets` | MOB-F01 |
| PLAT-F12 | `storage.register_access_rule(kind)` | CNTR-F05, MILE-F02, DIST-F01, MKT-F01 |
| PLAT-F20 | `settings.get(key)` (operating switches) | CNTR-F01, LEGAL-F03, FUND-F06, MILE-F11, ONBD-F13, MKT-F04, POC-F11, POC-F12, ADMN-F02 |
| PLAT-F21 | AI budget classes and `AiPaused` | POC-F04, POC-F09, MKT-F07, ADMN-F07 |
| PITCH-F01 | `startups.set_moderation` | ADMN-F05 |
| NEGO-F02 | `deals.hide_message` | ADMN-F05 |
| POC-F10 | `poc.takedown` / `poc.clear_takedown` | ADMN-F05, ADMN-F12 |
| POC-F11 | `poc.register_credit_spender` | MKT-F06 |
| MATCH-F04 | `matching.register_engagement_provider` | NEGO-F01 |
| ADVS-F04 | `advisory.register_access_rule` | NEGO-F01 |
| CNTR-F02 | event `contract.state_changed` | FUND-F03/F04/F08, MILE-F01, DASH-F06 |
| CNTR-F02 | `contracts.transition(event)` | LEGAL-F08/F09, FUND-F05/F06/F08, MILE-F05/F07, DIST-F06, ADMN-F08 |
| CNTR-F05 | `disputes.register_subject(type, …)` | MILE-F10 (`milestone`, `release`), DIST-F04 (`payout`), MKT-F13 (`purchase`) |
| CNTR-F07 | release authorization tokens (incl. dispute-bound) | MILE-F05, MILE-F10, ADMN-F08 |
| CNTR-F09 | `contracts.set_hold` / `clear_hold` | LEGAL-F06, ADMN-F05, ADMN-F10 |
| LEGAL-F06 | `legal.return_to_parties` | ADMN-F10 |
| FUND-F02 | `PaymentProvider` | FUND, MILE-F04/F05, DIST-F05/F06, MKT-F04/F06/F09/F10 |
| FUND-F06 | `fees.investor_fee` / `fees.founder_fee` | MILE-F05, DASH, ADMN-F08 |
| FUND-F07 | `held.unmatched()` | ADMN-F09, ADMN-F14 |
| ONBD-F13 | `require_accreditation` / `accreditation.*` events | LEGAL-F08, FUND-F04, ADMN-F09 |
| MILE-F11 | payout-account change hold | MILE-F05, DIST-F06 |
| PITCH-F12 | `Artifact.quality`, `artifact.flagged` | PITCH-F13, POC-F15, ADMN |
| MILE-F10 | `milestones.apply_outcome` | ADMN-F08 |
| DIST-F04 | `payout_holds.*` | ADMN-F11 |
| ADVS-F03 | RAG graph | MENT-F02, NEGO-F07 |
| PITCH-F11 | Fund / Message buttons (disabled), PoC tab slot | NEGO-F14 enables the buttons; POC-F14 fills the PoC tab |
