<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="apps/web/src/assets/crowdraise-logo-white.png">
  <img alt="CrowdRaise" src="apps/web/src/assets/crowdraise-logo.jpeg" width="420">
</picture>

### Pitch it. Prove it. Negotiate it. Release the money against milestones.

An AI-assisted fundraising platform for US founders and accredited investors.

![Django](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-AI%20%2B%20realtime-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![Status](https://img.shields.io/badge/status-in%20development-8A63D2)

[The journey](#the-journey) · [Status](#status) · [Architecture](#architecture) · [Quick start](#quick-start) · [Docs](#documentation)

</div>

> [!IMPORTANT]
> CrowdRaise is **in development and not ready for real money**. Payments run only on a fake provider; there is no
> real Stripe adapter yet. The product is designed around Regulation D Rule 506(c), but nothing here is a legal
> review, a compliance claim or investment advice.

---

## The journey

```mermaid
flowchart TB
    subgraph prepare ["1 · Prepare"]
        direction LR
        A([Onboard]) --> B([Pitch]) --> C([Prove it]) --> D([Match])
    end
    subgraph agree ["2 · Agree"]
        direction LR
        E([Negotiate]) --> F([Sign]) --> G([Fund])
    end
    subgraph deliver ["3 · Deliver"]
        direction LR
        H([Milestones]) --> I([Payouts]) --> J([Distributions])
    end
    prepare --> agree --> deliver
```

| For | What CrowdRaise does |
|---|---|
| **Founders** | Turns a guided AI conversation into a feasibility report, pitch deck and proposal, builds a shareable proof of concept, and offers an AI mentor. |
| **Investors** | Ranks startups against stated preferences, gives each side a private deal agent in a live deal room, and answers questions about their investments. |
| **Both** | Contracts from a template library with counsel approval, e-signature, a double-entry ledger, held payments and a full audit trail. |

---

## Status

**149 of 180 backend features are built** across 19 modules ([module map](docs/00-arch/01-module-map.md)).
"Built" means the code is in `main`; several modules still await final sign-off.

✅ Built · 🟡 Partial or awaiting sign-off · ⬜ Not started · — Not applicable

| # | Module | Backend | Web | Notes |
|:-:|---|:-:|:-:|---|
| 01 | [Platform foundation](docs/01-plat) | ✅ 19/19 | ✅ | |
| 02 | [Authentication](docs/02-auth) | ✅ 10/10 | 🟡 | Admin 2FA enrolment has no screen |
| 03 | [Onboarding and KYC](docs/03-onbd) | ✅ 10/10 | 🟡 | AI interview and accreditation screens missing |
| 04 | [Pitch and documents](docs/04-pitch) | ✅ 11/11 | ✅ | |
| 05 | [PoC studio and runtime](docs/05-poc) | ✅ 13/13 | 🟡 | Team member screen missing |
| 06 | [Matchmaking](docs/06-match) | ✅ 6/6 | 🟡 | No public landing page |
| 07 | [Advisory (RAG)](docs/07-advs) | 🟡 7/7 | ⬜ | Retrieval quality needs a real embedding provider |
| 08 | [Mentorship](docs/08-ment) | ✅ 4/4 | ✅ | |
| 09 | [Negotiation](docs/09-nego) | ✅ 13/13 | ✅ | |
| 10 | [Contract core](docs/10-cntr) | ✅ 8/8 | ✅ | |
| 11 | [Legal and e-signature](docs/11-legal) | 🟡 10/10 | ✅ | Built with recorded deviations; real e-sign not exercised |
| 12 | [Ledger and funding](docs/12-fund) | ✅ 9/9 | ✅ | Fake payments only |
| 13 | [Milestones and payouts](docs/13-mile) | ✅ 10/10 | ✅ | Fake payments only |
| 14 | [P&L and distributions](docs/14-dist) | 🟡 7/7 | ⬜ | Awaiting sign-off |
| 15 | [Dashboards and workspace sync](docs/15-dash) | ✅ 6/6 | ✅ | Jira and Notion |
| 16 | [Investor assistant](docs/16-asst) | ✅ 4/4 | ⬜ | Evaluated with a scripted model only |
| 17 | [Marketplace](docs/17-mkt) | 🟡 2/11 | ⬜ | Listings and admin review |
| 18 | [Admin and disputes](docs/18-admn) | 🟡 0/15 | ⬜ | Payout holds and money retries partly built |
| 19 | [Mobile (Flutter)](docs/19-mob) | ⬜ 0/7 | — | |

### Before a real-money pilot

- A real payment provider adapter (ACH in, connected-account transfers out).
- A chosen embedding provider, and evaluation against live models.
- The rest of the admin and dispute tooling, including second-admin approval for large corrections.
- Continuous integration. Tests currently run on developer machines.
- Regulatory and legal review.

---

## Architecture

```mermaid
flowchart TB
    web["Web app<br/>React + Vite"]
    poc["PoC runtime<br/>isolated FastAPI"]

    subgraph services [Services]
        core["Core API<br/>Django + DRF"]
        jobs["Celery<br/>worker and beat"]
        ai["AI service<br/>FastAPI + LangGraph"]
        rt["Realtime gateway<br/>FastAPI WebSockets"]
    end

    subgraph data [Data]
        pg[(PostgreSQL)]
        redis[(Redis)]
        s3[(S3 / MinIO)]
        chroma[(Chroma)]
    end

    web -->|REST| core
    web <-->|WebSocket| rt
    core <-->|service JWT| ai
    core --> pg
    core --> redis
    core --> s3
    jobs --> pg
    jobs --> redis
    ai --> chroma
    rt <--> redis
    core -->|published snapshots| s3
    s3 --> poc
```

### Contract lifecycle

Every contract moves through one state machine, with row locking, guards, history and audit.

```mermaid
stateDiagram-v2
    direction TB
    [*] --> DRAFT
    DRAFT --> PENDING_SIGNATURES: send
    PENDING_SIGNATURES --> AWAITING_FUNDING: signed
    AWAITING_FUNDING --> PARTIALLY_FUNDED: phase paid
    AWAITING_FUNDING --> COOLING_OFF: paid in full
    PARTIALLY_FUNDED --> COOLING_OFF: final phase
    COOLING_OFF --> ACTIVE: period ends
    ACTIVE --> DISPUTED: dispute
    COOLING_OFF --> DISPUTED: dispute
    DISPUTED --> ACTIVE: continue
    DISPUTED --> COOLING_OFF: continue
    ACTIVE --> COMPLETED
    ACTIVE --> TERMINATED
    COMPLETED --> [*]
    TERMINATED --> [*]
```

Contracts can also end early (cancelled, signing failed, funding deadline missed or terminated).

### Engineering principles

- **Money is exact.** `Decimal` amounts, largest-remainder rounding, a double-entry ledger and idempotency keys.
- **Nothing is paid twice.** Signed, deduplicated webhooks and replay-safe batch jobs.
- **Every provider is swappable.** Payments, e-sign, email, push, OAuth and models sit behind interfaces with fakes.
- **Events are not lost.** A transactional outbox feeds the workers.
- **Actions are traceable.** An HMAC hash-chained audit log.

---

## Quick start

**You need:** Docker with Compose v2, [uv](https://docs.astral.sh/uv/), Python 3.12, Node.js 22+ and GNU Make.
The example environment uses fake providers, so no API keys are needed.

```sh
cp infra/.env.example infra/.env
```

For the web app to sign in over local HTTP, set these in `infra/.env`:

```ini
AUTH_COOKIE_SECURE=false
FRONTEND_BASE_URL=http://localhost:5173
EMAIL_FAKE_SMTP=true
```

Start the backend:

```sh
make up-app
```

Start the web app:

```sh
cd apps/web
cp .env.example .env
npm install
npm run dev
```

Then open <http://localhost:5173>. Verification emails arrive in Mailpit at <http://localhost:8025>.
The first start can take a few minutes while ClamAV downloads its signatures.

### Demo data and an admin

Set `SEED_PASSWORD` in `infra/.env`, then:

```sh
make seed
```

```sh
cd apps/core && uv run --env-file ../../infra/.env python manage.py createadmin --email admin@example.com --full-name "Local Admin" --password-stdin
```

### Local services

| Service | Address |
|---|---|
| Web app | <http://localhost:5173> |
| Core API | <http://localhost:8000> |
| Realtime gateway | `ws://localhost:8002` |
| PoC runtime | <http://localhost:8030> |
| Mailpit inbox | <http://localhost:8025> |
| MinIO console | <http://localhost:9001> |
| Chroma | <http://localhost:8001> |
| PostgreSQL / Redis / ClamAV | `5432` / `6379` / `3310` |

The AI service is reachable only inside the Docker network.

---

## Development

| Command | Does |
|---|---|
| `make up` / `make down` | Start the infrastructure / stop everything, keeping data |
| `make ps` / `make logs` | Service status / follow logs |
| `make worker` / `make beat` | Run Celery locally (only one beat) |
| `make test` | Core, AI, realtime and PoC runtime tests |
| `make lint` / `make fmt` | Ruff, mypy and env-file check / format |
| `make security` | `pip-audit` and `bandit` |
| `make smoke-core-docker` | Backend smoke test on a throwaway Compose project |
| `make rag-eval` / `make assistant-eval` | Offline AI evaluations |

Web checks, from `apps/web`: `npm test`, `npm run typecheck`, `npm run lint`, `npm run build`.

The full test suite needs `make up` and a `uv sync` in `apps/ai`, `apps/realtime` and `apps/poc-runtime`.
One test still fails on `main` because there is no CI workflow yet, and `make lint` reports existing errors.

<details>
<summary><b>Browser uploads and bucket CORS</b></summary>

<br>

Browsers upload with presigned POSTs, so the bucket must allow the web origin. `make s3-cors` applies
`CORS_ALLOWED_ORIGINS` to the bucket named by `S3_BUCKET`, and is safe to run again. Local MinIO takes the same
origins through Compose instead. On AWS S3, apply:

```json
{"CORSRules": [{"AllowedOrigins": ["https://app.example.com"], "AllowedMethods": ["GET", "HEAD", "POST", "PUT"],
  "AllowedHeaders": ["*"], "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 600}]}
```

</details>

### Repository layout

```text
apps/
  core/          Django Core API, domain modules, Celery worker and beat
  ai/            AI service: model gateway, agent graphs, RAG, MCP sync
  realtime/      WebSocket gateway
  poc-runtime/   Serves published proofs of concept in isolation
  poc-web/       Renderer for a proof of concept
  web/           React web application
packages/
  schemas/       JSON Schemas shared by Core and the AI service
  poc-spec/      PoC specification, validator and flow engine
infra/           Docker Compose, example environment, scripts
docs/            Architecture, per-module specs, progress and test plans
```

---

## Documentation

| Start here | |
|---|---|
| [System overview](docs/00-arch/00-overview.md) | What is being built and why |
| [System context](docs/00-arch/system-context.md) | Services, boundaries and integrations |
| [Module map](docs/00-arch/01-module-map.md) | All 19 modules, their features and dependencies |
| [Implementer instructions](docs/00-arch/02-implementer-instructions.md) | Conventions for building a feature |
| [AI providers](docs/AI-PROVIDERS.md) | Configuring real and fake model providers |
| [Web app guide](apps/web/README.md) | Running and testing the web app |

Each module folder under [`docs/`](docs) holds its own specification and progress table.

---

<div align="center">

**CrowdRaise** · [Back to top](#the-journey)

</div>
