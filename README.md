# CrowdRaise

AI-powered startup investment and contract-management platform for US founders and accredited investors (SEC Regulation D Rule 506(c), priced in USD).

This monorepo contains the backend services (Django Core API, FastAPI AI service, FastAPI real-time WebSocket gateway), the React web application, shared JSON schemas, infrastructure configuration, and the full module architecture and implementation documentation.

---

## Project Progress

CrowdRaise is decomposed into **19 modules (216 features total: 180 backend + 36 frontend)** in [docs/00-arch/01-module-map.md](docs/00-arch/01-module-map.md).

- **8 of 19 modules** have **100% of their backend features implemented** (**89 backend features** complete across `PLAT`, `AUTH`, `ONBD`, `PITCH`, `POC`, `NEGO`, `CNTR`, and `DASH`).
- **7 modules** have working **Web UI** in `apps/web` (`PLAT`, `AUTH`, `ONBD`, `PITCH`, `NEGO`, `CNTR`, and `DASH` + Admin overview).
- **2 modules** (`MATCH`, `ADVS`) have backend registry seams in place to support `NEGO`.
- **1 module** (`FUND`) has full architecture specs, feature prompts, and test plans ready for implementation.

### Module Status Matrix

Legend: ✅ Complete · 🟡 Partial / In Progress · ⬜ Not Started · — N/A

| # | Code | Module | Backend | Web UI | Verification & Notes |
|---|---|---|---|---|---|
| 01 | **PLAT** | Platform Foundation | ✅ 19/19 | ✅ 2/2 | Feature tests + 22 pipeline tests (P01–P20) passing; includes `PLAT-DELTA-01` |
| 02 | **AUTH** | Authentication & Authorization | ✅ 10/10 | 🟡 1.5/2 | 60 test IDs (269 tests) + 10 pipeline checks passing; admin 2FA enrollment UI pending |
| 03 | **ONBD** | Profile Onboarding & Verification | ✅ 10/10 | 🟡 2/4 | 78/78 test IDs + smoke passing; AI interview, admin KYC & accreditation UIs pending |
| 04 | **PITCH** | Startup Pitch & Documents | ✅ 11/11 | ✅ 3/3 | 90/94 test IDs passing; QA gate (`make qa-docs`) & 12-startup regression set built |
| 05 | **POC** | PoC Runtime & Studio | ✅ 12/12 | ⬜ 0/3 | 98/98 test IDs + 12 pipeline checks (P01–P12) + `make qa-poc` (12 fixtures) passing; `apps/poc-runtime` & `packages/poc-spec` built |
| 06 | **MATCH** | Matchmaking & Discovery | ⬜ 0/6 | ⬜ 0/2 | Specs & prompts ready; `matching` engagement registry seam added for NEGO |
| 07 | **ADVS** | Advisory Panel / Hybrid RAG | ⬜ 0/7 | ⬜ 0/1 | Specs & prompts ready; `advisory` DD access seam added for NEGO |
| 08 | **MENT** | Startup Mentorship | ✅ 4/4 | ✅ 1/1 | 90/90 test IDs (162 Core + 38 AI tests), 28 web tests & browser smoke run passing with a fake model |
| 09 | **NEGO** | Assisted Chat & Negotiation | ✅ 13/13 | ✅ 3/3 | Compact suite passing (83 Core + 78 AI tests incl. privacy/no-leak & deadlock); full README pending |
| 10 | **CNTR** | Contract Core & State Machine | ✅ 8/8 | ✅ 1/1 | 33 contract tests + HTTP/WS smoke passing (1,061+ Core tests); full T01–T120 inventory pending |
| 11 | **LEGAL** | Legal Context Agent & E-Signature | 🟡 10/10 (deviations noted) | ✅ 1/1 | Backend, web panel and a full browser signing run pass with a fake model and local signing page; real BoldSign not exercised here |
| 12 | **FUND** | Ledger, Held Payments & Funding | ⬜ 0/9 | ⬜ 0/1 | Specs, feature prompts & test README ready |
| 13 | **MILE** | Milestones, Releases & Payouts | ✅ 10/10 | ✅ 1/1 | Backend and web screens (MILE-F09) built; checked with fake payments, not with Stripe |
| 14 | **DIST** | P&L Reporting & Distributions | 🟡 7/7 built | ✅ 1/1 | Web screens (DIST-F08) checked in a browser on demo data; full backend run and a browser run against the real API pending |
| 15 | **DASH** | Dashboards & Workspace Sync | ✅ 6/6 | 🟡 2/3 | Core + AI MCP tests passing; Founder, Investor & Admin dashboards built; integrations UI pending |
| 16 | **ASST** | Investor Assistance Panel | ⬜ 0/4 | ⬜ 0/1 | Module spec ready |
| 17 | **MKT** | Agentic Marketplace | ⬜ 0/11 | ⬜ 0/2 | Module spec ready |
| 18 | **ADMN** | Admin Panel & Dispute Resolution | ⬜ 0/16 | ⬜ 0/4 | Module spec ready (Admin roles/2FA in AUTH, KYC API in ONBD, Admin overview in Web) |
| 19 | **MOB** | Mobile App (Flutter) | — | ⬜ 0/7 | Module spec ready |

### What Has Been Built

- **Platform Foundation (`PLAT`)**: Monorepo & Docker Compose stack (Postgres 17, Redis, Chroma, ClamAV, MinIO, Mailpit), Django 5.2 + DRF Core API, GitHub Actions CI & per-service Dockerfiles, UUID base models & optimistic concurrency, `Idempotency-Key` replay, HMAC hash-chained audit log, transactional outbox + Celery worker/beat, background `Job` framework, provider registry with circuit breakers, rate limiting & per-user AI token quotas, AES-256-GCM encrypted fields, presigned S3 uploads with async ClamAV scanning, FastAPI AI service with service-to-service JWT auth (`kid` rotation), LangChain LLM gateway with structured JSON-Schema outputs & `FakeLLM`, FastAPI WebSocket gateway with Redis Pub/Sub fan-out, notification framework (82 event types, Resend email + FCM push), seed framework (`seed`, `createadmin`), audited platform settings & operating switches, and monthly AI budget metering/degradation.
- **Authentication & Authorization (`AUTH`)**: Email/password registration and verification, login with lockout and 15-minute access JWTs, refresh token rotation with reuse detection and session management, password reset/change, Google & LinkedIn OAuth (PKCE), account status machine (suspend/reactivate/self-deactivate), real-time gateway JWT validation, Admin & Super Admin roles, and TOTP 2FA with recovery codes.
- **Onboarding & Verification (`ONBD`)**: Founder/Investor/Engineer role profiles with completeness scoring, multi-step onboarding wizard, AI onboarding interview, CV upload & LLM field extraction (PDF/DOCX), investor preferences with change events, identity document upload & automated pre-checks, admin KYC verification queue API, US eligibility guard, KYC image retention/deletion job, and accredited-investor verification lifecycle.
- **Startup Pitch & Documents (`PITCH`)**: Startup CRUD & visibility rules, 9-step conversational AI pitch builder with sufficiency checks and follow-ups, versioned `project_context.v1` JSON + Markdown generation, versioned artifact pipeline generating Feasibility Reports (PDF), Pitch Decks (PPTX), Detailed Proposals (PDF), and Executive Summaries (PDF), startup publishing & public pitch API, gold examples & automated document quality checker, 12-startup regression QA gate, and encrypted EIN issuer details with Form D tracking.
- **PoC Runtime & Studio (`POC`)**: Shared `poc_spec.v1` JSON Schema, structural/safety validator, and JSONLogic flow engine (`packages/poc-spec`), 10 product-type templates & 23 reference examples, startup team membership, cached AI spec generation on `pitch.completed`, immutable versioned specs with undo/rollback, visual edits & patch-only AI chat edits, quotas/AI budget/credit slot, signed preview links & S3 snapshot publishing, isolated FastAPI PoC runtime (`apps/poc-runtime`) with per-visitor Redis sandboxes, takedown/expiry lifecycle, gated upgrade-tier container proxy (fake adapter), deterministic & LLM fit checks, and `make qa-poc` regression gate.
- **Assisted Negotiation (`NEGO`)**: Deal lifecycle & entry points, sequential deal messaging with idempotency, real-time WebSocket deal rooms (typing, read receipts, reconnect gap-fill), shared terms panel with two-party versioned confirmation, strictly party-scoped confidential positions, deterministic term checks & market benchmarks, LangGraph private deal agent per party, impartial orchestrator for term extraction, deadlock detection with zero-leak overlap checks, live term sheet updates, structured Deal Summary extraction & confirmation, and final review agent.
- **Contract Core & State Machine (`CNTR`)**: Immutable contract creation on `deal.agreed`, 9-state transition engine (`DRAFT` → `PENDING_SIGNATURES` → `AWAITING_FUNDING` → `PARTIALLY_FUNDED` → `COOLING_OFF` → `ACTIVE` → `DISPUTED` / `COMPLETED` / `TERMINATED`) with row locking, guards, history, audit, outbox events, and real-time push, `dashboard:{user_id}` live updates with version reconciliation, 14-day cooling-off timer, generic dispute model & subject registry with automatic freeze, mutual/admin termination & draft cancellation, single-use release authorization tokens, and admin holds / suspension freeze.
- **Dashboards & Workspace Sync (`DASH`)**: Founder and investor dashboard aggregation APIs, Jira & Notion OAuth connections, Core + AI service read-only MCP sync (with fake MCP server for local/test runs) and progress snapshots, progress API with live refresh & health indicators, and real-time dashboard push wiring.
- **Web App (`apps/web`)**: React 19 + Vite + TypeScript + Tailwind SPA wired to the Core API and real-time gateway, covering authentication & admin MFA login, app shell & notifications, onboarding wizard & CV/ID upload, startup pitch studio & document generation, public pitch view, live negotiation deal room (chat, shared terms, private AI agent, positions, term sheet, summary review), contracts hub & workspace (stepper, history, live updates, disputes, termination), and Founder, Investor, and Admin dashboards.

---

## Repository Layout

```text
apps/
  core/             Django 5.2 Core API, domain modules, Celery worker & beat
  ai/               FastAPI AI service (LLM gateway, LangGraph agents, MCP sync)
  realtime/         FastAPI WebSocket gateway (Redis Pub/Sub fan-out, room & dashboard channels)
  poc-runtime/      Isolated FastAPI PoC runtime (snapshots from S3, per-visitor Redis sandboxes)
  web/              React 19 + Vite + TypeScript + Tailwind web application
packages/
  schemas/          Versioned JSON Schemas shared by Core and the AI service
  poc-spec/         Canonical poc_spec.v1 JSON Schema, validator, safety checker, and flow engine
infra/              docker-compose.yml, .env.example, helper scripts
docs/
  00-arch/          System overview, module map, architecture decisions
  01-plat/..19-mob/ Per-module architecture docs, feature prompts, progress & test READMEs
  RUN-LOCALLY.md    End-to-end local walkthrough with fake providers
```

---

## Getting Started

### Prerequisites

- Docker with Compose v2 (Docker Desktop on macOS)
- [uv](https://docs.astral.sh/uv/) (Python dependency manager)
- Python 3.12
- Node.js 22+ & npm (for `apps/web`)
- GNU Make (preinstalled on macOS and most Linux distributions)

### Run the Stack

```sh
cp infra/.env.example infra/.env   # local placeholder values; edit if needed
make up                            # starts Postgres, Redis, Chroma, ClamAV, MinIO, Mailpit and waits until healthy
make up-app                        # builds services, initializes storage, migrates DB, seeds PoC templates, then starts apps
make ps                            # shows service status
make seed                          # seeds demo users (requires SEED_PASSWORD in infra/.env)
make down                          # stops the stack (data volumes are kept)
```

For a full local development walkthrough running the Core API, Celery worker, real-time gateway, and `apps/web` locally with fake providers, see [docs/RUN-LOCALLY.md](docs/RUN-LOCALLY.md) and [apps/web/README.md](apps/web/README.md).

For Groq GPT OSS 120B, Anthropic, and fake AI provider configuration and workflow evaluations, see
[docs/AI-PROVIDERS.md](docs/AI-PROVIDERS.md).

The first `make up` can take a few minutes while ClamAV downloads its signature database; later boots reuse it.

Run `make smoke-core-docker` to check a fresh backend installation with fake providers. It builds an isolated
Compose project and tests all nine pitch steps, cross-party WebSocket delivery, unauthorized-room rejection and
worker review completion. It generates its own local keys, never reads `infra/.env`, and removes only its test
containers and volumes. This checks the backend flows; the web app still runs separately as described below.

### Local Endpoints

| Service | Endpoint |
|---|---|
| Web App (`apps/web`) | `http://localhost:5173` |
| Core API (`apps/core`) | `http://localhost:8000` |
| AI Service (`apps/ai`) | Internal Docker network (`http://ai:8000`) |
| Real-time Gateway (`apps/realtime`) | `ws://localhost:8002` |
| Postgres | `localhost:5432` |
| Redis | `localhost:6379` |
| Chroma | `http://localhost:8001` |
| ClamAV | `localhost:3310` |
| MinIO API / Console | `http://localhost:9000` / `http://localhost:9001` |
| Mailpit SMTP / Inbox UI | `localhost:1025` / `http://localhost:8025` |

### Common Developer Commands

```sh
make test          # runs Core, AI, and real-time pytest suites
make lint          # ruff + mypy across all Python apps, plus env-example check
make fmt           # formats Python apps and infra scripts with ruff
make security      # pip-audit (fixable vulns) + bandit static analysis
make qa-docs       # offline document QA regression gate (PITCH-F13)
make worker        # runs local Celery worker (requires `make up`)
make beat          # runs local Celery beat scheduler (run at most one)
```

Core tests use a separate Redis cache namespace for each pytest process. Clearing test caches does not flush
the running application's MFA challenges or another test run's cache. Concurrent Core test processes still
need separate PostgreSQL test databases.

For the web app (`apps/web`):

```sh
cd apps/web
npm run dev        # Vite dev server on http://localhost:5173
npm test           # Vitest suite (mocked backend)
npm run typecheck  # TypeScript check
npm run lint       # ESLint
npm run build      # production bundle
```

### Browser Uploads and Bucket CORS

Browsers upload with presigned POSTs, so the bucket must allow the web origins. `make s3-cors` applies the rules to the
bucket named by `S3_BUCKET`, using `CORS_ALLOWED_ORIGINS`; it is safe to run again. Local MinIO has no per-bucket CORS
API: Compose sets `MINIO_API_CORS_ALLOW_ORIGIN` from the same variable instead, and the command says so. On AWS S3
apply this document (replace the origins with your web app origins):

```json
{"CORSRules": [{"AllowedOrigins": ["https://app.example.com"], "AllowedMethods": ["GET", "HEAD", "POST", "PUT"],
  "AllowedHeaders": ["*"], "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 600}]}
```
