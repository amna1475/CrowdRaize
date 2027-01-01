# CrowdRaise developer commands. POSIX sh recipes (works on Linux and macOS).

COMPOSE_FILE := infra/docker-compose.yml
ENV_FILE     := infra/.env
COMPOSE      := docker compose -f "$(COMPOSE_FILE)" --env-file "$(ENV_FILE)"
PY_APPS      := apps/core apps/ai apps/realtime apps/poc-runtime
SERVICES     := postgres redis chroma clamav minio mailpit
APP_SERVICES := core worker beat ai realtime poc-runtime

.PHONY: seed seed-kb migrate up up-app down logs ps worker beat test test-core test-ai test-rt test-poc-runtime test-ai-live rag-eval rag-eval-live assistant-eval qa-docs qa-poc qa-live lint fmt check-env env-file security s3-cors

.PHONY: smoke-core-docker

env-file:
	@test -f $(ENV_FILE) || { echo "Missing $(ENV_FILE). Run: cp infra/.env.example infra/.env" >&2; exit 1; }

smoke-core-docker:
	uv run --project apps/core python infra/scripts/smoke_core_docker.py

## Infrastructure
# `--wait` treats any exited container as a failure, so long-running services are awaited first and the
# one-shot minio-init then runs on its own; its exit code becomes make's exit code.
up: env-file
	$(COMPOSE) up -d --wait --wait-timeout 180 $(SERVICES)
	$(COMPOSE) up --no-deps --exit-code-from minio-init minio-init

# Infrastructure plus the Core, AI and gateway containers (Compose profile "app"), rebuilt from source.
up-app: env-file
	$(COMPOSE) --profile app build
	$(COMPOSE) up -d --wait --wait-timeout 300 $(SERVICES)
	$(COMPOSE) up --no-deps --exit-code-from minio-init minio-init
	$(COMPOSE) --profile app run --rm --no-deps core python manage.py migrate --noinput
	$(COMPOSE) --profile app run --rm --no-deps core python manage.py poc_seed_templates
	$(COMPOSE) --profile app up -d --wait --wait-timeout 180 $(APP_SERVICES)

down: env-file
	$(COMPOSE) --profile app down

logs: env-file
	$(COMPOSE) --profile app logs -f --tail=100

ps: env-file
	$(COMPOSE) --profile app ps -a

## Celery (local, outside Docker; needs `make up`). Run exactly one beat.
worker: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) celery -A config worker -l info

beat: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) celery -A config beat -l info

## Bucket CORS for browser uploads (PLAT-DELTA-01 D3): origins from CORS_ALLOWED_ORIGINS. Safe to run again.
s3-cors: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py s3cors

## Seed data (PLAT-F19): demo users for development. Needs SEED_PASSWORD in infra/.env.
seed: env-file
	cd apps/core && ALLOW_SEED=true uv run --env-file ../../$(ENV_FILE) python manage.py seed --profile demo

# Curated knowledge base (MENT-F01). Needs the AI service and a worker; safe to run again.
seed-kb: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py seed_kb

migrate: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py migrate

## Tests
test: test-core test-ai test-rt test-poc-runtime

# Core reads its settings from the environment (infra/.env locally).
test-core: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) env \
		PROVIDER_LLM=fake AI_LLM_PROVIDER=anthropic AI_MODEL_DEGRADED_CHAT=claude-haiku-5-5 \
		PROVIDER_OAUTH_GOOGLE=fake PROVIDER_OAUTH_LINKEDIN=fake pytest -q

test-ai:
	cd apps/ai && uv run pytest -q

test-rt:
	cd apps/realtime && uv run pytest -q

test-poc-runtime: env-file
	cd apps/poc-runtime && uv run --env-file ../../$(ENV_FILE) env -u DATABASE_URL pytest -q

# LI-11 and synthetic Groq workflows. Needs the selected vendor's key; costs money; excluded from CI.
test-ai-live: env-file
	cd apps/ai && uv run --env-file ../../$(ENV_FILE) pytest -q -m live -o addopts=""

# ADVS-F07: route accuracy, isolation and LI-11 over the scripted questions. Offline; writes apps/ai/rag_eval_report.json.
rag-eval:
	cd apps/ai && uv run pytest tests/rag_eval -q && uv run python -m tests.rag_eval.report

# The same questions with the selected vendor's real model. Costs money; excluded from CI.
rag-eval-live: env-file
	cd apps/ai && uv run --env-file ../../$(ENV_FILE) pytest tests/rag_eval -q -m live -o addopts=""

# ASST-F04: the assistant's question set through the real graph and Core tools. Scripted model by default;
# `make assistant-eval LIVE=1` uses the real one (needs its API key, costs money, never part of `make test`).
assistant-eval: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) env \
		$(if $(filter 1,$(LIVE)),,PROVIDER_LLM=fake AI_LLM_PROVIDER=anthropic AI_MODEL_DEGRADED_CHAT=claude-haiku-5-5) \
		PROVIDER_EMAIL=fake PROVIDER_PUSH=fake \
		ASSISTANT_EVAL_LIVE=$(LIVE) \
		pytest -q -s crowdraise/assistant/tests/assistant_eval

# PITCH-F13: the no-AI documents gate (every PR) and the live run (needs ANTHROPIC_API_KEY, costs money).
qa-docs: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py qa_run --mode offline --stage documents

qa-poc: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py qa_run --mode offline --stage poc_spec

qa-live: env-file
	cd apps/core && uv run --env-file ../../$(ENV_FILE) python manage.py qa_run --mode live

## Code quality
# An app with its own [tool.mypy] section (Core: django-stubs plugin) uses it; the others use the root config.
lint: check-env env-file
	@set -e; for app in $(PY_APPS); do \
		echo "== $$app"; \
		uv run --project $$app ruff check $$app; \
		uv run --project $$app ruff format --check $$app; \
		if grep -q '^\[tool.mypy\]' $$app/pyproject.toml; then \
			(cd $$app && DJANGO_TEST_MODELS=true uv run --env-file ../../$(ENV_FILE) mypy .); \
		else \
			uv run --project $$app mypy --config-file pyproject.toml $$app; \
		fi; \
	done
	uv run --project apps/core ruff check infra/scripts scripts packages/poc-spec
	uv run --project apps/core ruff format --check scripts packages/poc-spec
	uv run --project apps/core mypy --config-file pyproject.toml packages/poc-spec scripts/sync_poc_schema.py
	python3 scripts/sync_poc_schema.py --check

fmt:
	@set -e; for app in $(PY_APPS); do uv run --project $$app ruff format $$app; done
	uv run --project apps/core ruff format infra/scripts scripts packages/poc-spec

## Security
# pip-audit: fail on any known vulnerability with a fix available. bandit: medium severity and above fail.
security:
	@set -e; for app in $(PY_APPS); do \
		echo "== $$app"; \
		(cd $$app && uv run pip-audit --format json --progress-spinner off | python3 ../../infra/scripts/audit_fixable.py); \
		uv run --project $$app bandit -q -r $$app -ll -x '*/tests/*,*/.venv/*'; \
	done

# Every variable referenced in docker-compose.yml must be listed in infra/.env.example.
check-env:
	python3 infra/scripts/check_env_example.py $(COMPOSE_FILE) infra/.env.example
