"""CrowdRaise Core settings. Every value comes from the environment (no per-environment settings files)."""

import base64
import os
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import environ
from corsheaders.defaults import default_headers
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()


def _required(name: str) -> str:
    value = str(env.str(name, default=""))
    if not value:
        raise ImproperlyConfigured(f"The {name} environment variable is required and must not be empty.")
    return value


SECRET_KEY = _required("DJANGO_SECRET_KEY")


def _audit_hmac_key() -> bytes:
    raw = _required("AUDIT_HMAC_KEY")
    try:
        key = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ImproperlyConfigured("AUDIT_HMAC_KEY must be base64.") from None
    if len(key) < 32:
        raise ImproperlyConfigured("AUDIT_HMAC_KEY must decode to at least 32 bytes.")
    return key


AUDIT_HMAC_KEY = _audit_hmac_key()

# Encryption key ring (PLAT-F11): JSON {"<kid>": "<base64 32-byte key>"} plus the kid used for new writes.
from crowdraise.platform.crypto import load_keyring  # noqa: E402

ENCRYPTION_KEYS, ENCRYPTION_ACTIVE_KID = load_keyring(_required("ENCRYPTION_KEYS"), _required("ENCRYPTION_ACTIVE_KID"))

# Service-to-service JWT key ring (PLAT-F13), shared with the AI service and the real-time gateway.
from crowdraise.onboarding.constants import COUNTRIES  # noqa: E402
from crowdraise.platform import service_jwt  # noqa: E402

SERVICE_JWT_KEYS_RAW = _required("SERVICE_JWT_KEYS")
SERVICE_JWT_ACTIVE_KID_RAW = _required("SERVICE_JWT_ACTIVE_KID")
try:
    service_jwt.configure(SERVICE_JWT_KEYS_RAW, SERVICE_JWT_ACTIVE_KID_RAW)
except service_jwt.ServiceJWTConfigError as _jwt_config_error:
    raise ImproperlyConfigured(str(_jwt_config_error)) from None
AI_SERVICE_URL = env.str("AI_SERVICE_URL", default="http://localhost:8001")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

PRODUCT_NAME = env.str("PRODUCT_NAME", default="CrowdRaise")
PROVIDER_MODE = env.str("PROVIDER_MODE", default="fake")
if PROVIDER_MODE not in ("fake", "real"):
    raise ImproperlyConfigured("PROVIDER_MODE must be 'fake' or 'real'.")
BOLDSIGN_API_KEY = env.str("BOLDSIGN_API_KEY", default="")
BOLDSIGN_ENVIRONMENT = env.str("BOLDSIGN_ENVIRONMENT", default="")
BOLDSIGN_REGION = env.str("BOLDSIGN_REGION", default="eu")
BOLDSIGN_RETURN_ORIGIN = env.str("BOLDSIGN_RETURN_ORIGIN", default="")
BOLDSIGN_WEBHOOK_SECRET = env.str("BOLDSIGN_WEBHOOK_SECRET", default="")
BOLDSIGN_WEBHOOK_SECRET_2 = env.str("BOLDSIGN_WEBHOOK_SECRET_2", default="")
REDIS_URL = env.str("REDIS_URL", default="redis://localhost:6379/0")
JOB_TIMEOUT_SECONDS = env.int("JOB_TIMEOUT_SECONDS", default=900)
LOG_LEVEL = env.str("LOG_LEVEL", default="INFO").upper()

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.postgres",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "crowdraise.platform",
    "crowdraise.accounts",
    "crowdraise.auth",
    "crowdraise.audit",
    "crowdraise.events",
    "crowdraise.jobs",
    "crowdraise.files",
    "crowdraise.notifications",
    "crowdraise.onboarding",
    "crowdraise.startups",
    "crowdraise.deals",
    "crowdraise.contracts",
    "crowdraise.legal",
    "crowdraise.disputes",
    "crowdraise.ledger",
    "crowdraise.payments",
    "crowdraise.funding",
    "crowdraise.milestones",
    "crowdraise.distributions",
    "crowdraise.marketplace",
    "crowdraise.dashboards",
    "crowdraise.integrations",
    "crowdraise.poc",
    "crowdraise.matching",
    "crowdraise.advisory",
    "crowdraise.mentor",
    "crowdraise.assistant",
]

# Test-only models (PLAT-F04 step 6): installed when running under pytest, or when DJANGO_TEST_MODELS=true
# (e.g. for type checking). Never present in a running server. They have no migrations; the test database
# creates their tables with --run-syncdb.
TEST_MODELS = env.bool("DJANGO_TEST_MODELS", default="pytest" in sys.modules)
if TEST_MODELS:
    INSTALLED_APPS.append("crowdraise.platform.tests.testapp")

AUTH_USER_MODEL = "accounts.User"

# Argon2id first (module rule 1); PBKDF2 stays only so hashes written before this setting can still be read.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
# AUTH-F01: how long a verification link works, and how many verification emails one address can get per hour.
AUTH_VERIFY_EMAIL_TTL_HOURS = env.int("AUTH_VERIFY_EMAIL_TTL_HOURS", default=24)
AUTH_RESEND_PER_HOUR = env.int("AUTH_RESEND_PER_HOUR", default=3)
# AUTH-F05: how long a password-reset link works, and how many reset emails one address can get per hour.
AUTH_RESET_TTL_MINUTES = env.int("AUTH_RESET_TTL_MINUTES", default=60)
AUTH_RESET_PER_HOUR = env.int("AUTH_RESET_PER_HOUR", default=3)

MIDDLEWARE = [
    "crowdraise.platform.middleware.RequestIdMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "crowdraise.platform.middleware.ApiExceptionMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
APPEND_SLASH = False

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

DATABASES = {"default": env.db("DATABASE_URL", default="postgres://crowdraise@localhost:5432/crowdraise")}
DATABASES["default"]["ENGINE"] = "crowdraise.audit.db"  # PostgreSQL; appends audit entries just before COMMIT
DATABASES["default"].setdefault("OPTIONS", {})["connect_timeout"] = 2
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
USE_I18N = False

# CORS for the web app (built by the frontend engineer, A-31).
CORS_ALLOWED_ORIGINS: list[str] = env.list("CORS_ALLOWED_ORIGINS", default=[])
# The web client sends the `cr_refresh` cookie cross-origin (`credentials: "include"`), so credentials are allowed; the
# origins stay an explicit list, never `*`.
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = (*default_headers, "x-client", "x-client-version", "x-request-id", "idempotency-key")
CORS_EXPOSE_HEADERS = ["x-request-id", "retry-after", "idempotent-replayed"]
CORS_PREFLIGHT_MAX_AGE = 600

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "crowdraise.platform.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Secure by default (AUTH-F04): a view is authenticated and gated unless it opts out with AllowAny.
    "DEFAULT_AUTHENTICATION_CLASSES": ["crowdraise.auth.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["crowdraise.auth.permissions.IsActiveUser"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_THROTTLE_CLASSES": ["crowdraise.platform.throttling.GlobalUserThrottle"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "crowdraise.platform.pagination.CursorPagination",
    "PAGE_SIZE": 20,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "CrowdRaise API",
    "VERSION": "v1",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_INCLUDE_SCHEMA": False,
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "crowdraise.platform.openapi.add_error_envelope",
    ],
}

from crowdraise.platform.logging import build_logging_config, configure_structlog  # noqa: E402

LOGGING = build_logging_config(LOG_LEVEL)
configure_structlog()


# --- Celery (PLAT-F07): broker on Redis db 1, results on db 2, one JSON-only reliable-delivery profile ---
def _redis_db(url: str, db: int) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{db}"))


CELERY_BROKER_URL = _redis_db(REDIS_URL, 1)
CELERY_RESULT_BACKEND = _redis_db(REDIS_URL, 2)
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_DEFAULT_QUEUE = env.str("CELERY_DEFAULT_QUEUE", default="celery")
CELERY_TIMEZONE = "UTC"
CELERY_ENABLE_UTC = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True


# --- Rate limiting and AI quota (PLAT-F10): throttle counters and AI quota keys live in Redis db 3 ---
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": _redis_db(REDIS_URL, 3),
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    }
}
AI_QUOTA_REDIS_URL = _redis_db(REDIS_URL, 3)
NEGO_AGENT_DAILY_MAX = env.int("NEGO_AGENT_DAILY_MAX", default=30)
NEGO_AGENT_AUTO_DAILY_MAX = env.int("NEGO_AGENT_AUTO_DAILY_MAX", default=20)
NEGO_AGENT_AUTO_ENABLED = env.bool("NEGO_AGENT_AUTO_ENABLED", default=True)
NEGO_BENCHMARK_TTL_HOURS = env.int("NEGO_BENCHMARK_TTL_HOURS", default=24)
NEGO_DEADLOCK_EXCHANGES = env.int("NEGO_DEADLOCK_EXCHANGES", default=6)
NEGO_DEADLOCK_HOURS = env.int("NEGO_DEADLOCK_HOURS", default=48)
NEGO_EXTRACT_MIN_CONFIDENCE = env.float("NEGO_EXTRACT_MIN_CONFIDENCE", default=0.7)
THROTTLE_AUTH_IP = env.str("THROTTLE_AUTH_IP", default="10/min")
# Refresh fires on every page load, so it is looser than login/register.
THROTTLE_REFRESH_IP = env.str("THROTTLE_REFRESH_IP", default="120/min")
THROTTLE_AI_USER = env.str("THROTTLE_AI_USER", default="30/min")
THROTTLE_UPLOAD_USER = env.str("THROTTLE_UPLOAD_USER", default="20/hour")
THROTTLE_PAYMENT_USER = env.str("THROTTLE_PAYMENT_USER", default="20/hour")
THROTTLE_GLOBAL = env.str("THROTTLE_GLOBAL", default="600/min")
THROTTLE_WEBHOOK_IP = env.str("THROTTLE_WEBHOOK_IP", default="300/min")
THROTTLE_PITCH_TURN = env.str("THROTTLE_PITCH_TURN", default="20/min")
THROTTLE_EIN_VIEW = env.str("THROTTLE_EIN_VIEW", default="10/hour")
THROTTLE_ARTIFACT_RECHECK = env.str("THROTTLE_ARTIFACT_RECHECK", default="5/hour")
# PITCH-F02: with PROVIDER_MODE=fake, answer every pitch turn as "sufficient" using the step schema example (dev only).
PITCH_DEMO_FAKE_COMPLETE = env.bool("PITCH_DEMO_FAKE_COMPLETE", default=False)
# Generate feasibility, deck, proposal and summary automatically when a pitch completes (PITCH-F04 handoff).
PITCH_AUTO_GENERATE_DOCUMENTS = env.bool("PITCH_AUTO_GENERATE_DOCUMENTS", default=True)
# Number of reverse proxies in front of Core that append to X-Forwarded-For. 0 means the header is never trusted.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)
AI_DAILY_TOKEN_QUOTA = env.int("AI_DAILY_TOKEN_QUOTA", default=200000)


# --- File storage and malware scanning (PLAT-F12) ---
# S3_ENDPOINT_URL is MinIO locally and empty for AWS. S3_PUBLIC_ENDPOINT_URL is the host browsers use in presigned URLs
# when it differs from the one Core uses inside Docker. S3_SSE is the server-side encryption sent on Core's own puts.
S3_ENDPOINT_URL = env.str("S3_ENDPOINT_URL", default="")
S3_PUBLIC_ENDPOINT_URL = env.str("S3_PUBLIC_ENDPOINT_URL", default="")
S3_BUCKET = env.str("S3_BUCKET", default="crowdraise-dev")
S3_ACCESS_KEY = env.str("S3_ACCESS_KEY", default="")
S3_SECRET_KEY = env.str("S3_SECRET_KEY", default="")
S3_REGION = env.str("S3_REGION", default="us-east-1")
S3_SSE = env.str("S3_SSE", default="AES256")
CLAMAV_HOST = env.str("CLAMAV_HOST", default="localhost")
CLAMAV_PORT = env.int("CLAMAV_PORT", default=3310)

# --- Notifications (PLAT-F16) ---
FRONTEND_BASE_URL = env.str("FRONTEND_BASE_URL", default="http://localhost:3000")
# DASH-F03: workspace OAuth (Jira via Atlassian 3LO, Notion public integration). Secrets stay in Core.
ATLASSIAN_CLIENT_ID = env.str("ATLASSIAN_CLIENT_ID", default="")
ATLASSIAN_CLIENT_SECRET = env.str("ATLASSIAN_CLIENT_SECRET", default="")
NOTION_CLIENT_ID = env.str("NOTION_CLIENT_ID", default="")
NOTION_CLIENT_SECRET = env.str("NOTION_CLIENT_SECRET", default="")
INTEGRATIONS_REDIRECT_URI = env.str(
    "INTEGRATIONS_REDIRECT_URI", default="http://localhost:8000/api/v1/integrations/oauth/callback"
)
# Public support address shown by the web app; `/config` returns null when this is empty or not a valid e-mail.
SUPPORT_EMAIL = env.str("SUPPORT_EMAIL", default="")
RESEND_API_KEY = env.str("RESEND_API_KEY", default="")
EMAIL_FROM = env.str("EMAIL_FROM", default="CrowdRaise <no-reply@crowdraise.app>")
EMAIL_FAKE_SMTP = env.bool("EMAIL_FAKE_SMTP", default=False)
SMTP_HOST = env.str("SMTP_HOST", default="localhost")
SMTP_PORT = env.int("SMTP_PORT", default=1025)
FCM_PROJECT_ID = env.str("FCM_PROJECT_ID", default="")
FCM_SERVICE_ACCOUNT_JSON = env.str("FCM_SERVICE_ACCOUNT_JSON", default="")

# --- Seed data (PLAT-F19) ---
# `manage.py seed` refuses to run unless DEBUG is on or this is true.
ALLOW_SEED = env.bool("ALLOW_SEED", default=False)

# --- AI budget (PLAT-F21) ---
# {"<model id>": {"input_per_mtok_minor": int, "output_per_mtok_minor": int}} in minor units of AI_PRICE_CURRENCY.
AI_PRICE_TABLE_JSON = env.str("AI_PRICE_TABLE", default="")
AI_PRICE_CURRENCY = env.str("AI_PRICE_CURRENCY", default="USD")
# Keep in step with PROVIDER_MODEL_DEFAULTS in apps/ai/app/config.py.
AI_MODEL_DEGRADED_CHAT = env.str("AI_MODEL_DEGRADED_CHAT", default="") or {
    "groq": "openai/gpt-oss-20b",
    "openai": "gpt-6-luna",
}.get(env.str("AI_LLM_PROVIDER", default="anthropic"), "claude-haiku-5-5")
# Folder with ai/tasks.v1.json (the task registry: budget class and tier per task); the AI service reads the same file.
SCHEMAS_DIR = env.str("SCHEMAS_DIR", default=str(BASE_DIR.parent.parent / "packages" / "schemas"))

# --- Login, access and refresh tokens (AUTH-F02) ---
# HS256 key that signs user access tokens; the real-time gateway verifies with the same key. At least 32 bytes.
JWT_SIGNING_KEY = env.str("JWT_SIGNING_KEY")
if len(JWT_SIGNING_KEY.encode()) < 32:
    raise ImproperlyConfigured("JWT_SIGNING_KEY must be at least 32 bytes.")
AUTH_ACCESS_TTL_SECONDS = env.int("AUTH_ACCESS_TTL_SECONDS", default=900)
AUTH_REFRESH_TTL_DAYS = env.int("AUTH_REFRESH_TTL_DAYS", default=14)
AUTH_ADMIN_SESSION_HOURS = env.int("AUTH_ADMIN_SESSION_HOURS", default=12)
# AUTH_LOCKOUT_THRESHOLD wrong passwords within AUTH_LOCKOUT_WINDOW_MINUTES lock the account for AUTH_LOCKOUT_MINUTES.
AUTH_LOCKOUT_THRESHOLD = env.int("AUTH_LOCKOUT_THRESHOLD", default=5)
AUTH_LOCKOUT_WINDOW_MINUTES = env.int("AUTH_LOCKOUT_WINDOW_MINUTES", default=15)
AUTH_LOCKOUT_MINUTES = env.int("AUTH_LOCKOUT_MINUTES", default=15)
# The `cr_refresh` cookie is Secure unless this is false (plain-http local development only).
AUTH_COOKIE_SECURE = env.bool("AUTH_COOKIE_SECURE", default=True)
# Social sign-in (AUTH-F06). Redirect URIs must match exactly; provider secrets stay in Core.
GOOGLE_CLIENT_ID = env.str("GOOGLE_CLIENT_ID", default="")
GOOGLE_CLIENT_SECRET = env.str("GOOGLE_CLIENT_SECRET", default="")
LINKEDIN_CLIENT_ID = env.str("LINKEDIN_CLIENT_ID", default="")
LINKEDIN_CLIENT_SECRET = env.str("LINKEDIN_CLIENT_SECRET", default="")
AUTH_OAUTH_REDIRECT_URIS = env.list(
    "AUTH_OAUTH_REDIRECT_URIS",
    default=["http://localhost:5173/auth/callback/google", "http://localhost:5173/auth/callback/linkedin"],
)
AUTH_SIGNUP_TOKEN_TTL_MINUTES = env.int("AUTH_SIGNUP_TOKEN_TTL_MINUTES", default=15)

# --- Onboarding and verification (ONBD) ---
# ONBD-F08: countries whose residents may use money features (investing, funding, payouts, purchases). A US state is
# required for US residents only.
FINANCIAL_SUPPORTED_COUNTRIES = tuple(
    code.strip().upper() for code in env.str("FINANCIAL_SUPPORTED_COUNTRIES", default="US").split(",") if code.strip()
)
_unknown_countries = sorted(set(FINANCIAL_SUPPORTED_COUNTRIES) - COUNTRIES)
if not FINANCIAL_SUPPORTED_COUNTRIES or _unknown_countries:
    raise ImproperlyConfigured(
        "FINANCIAL_SUPPORTED_COUNTRIES must list ISO 3166-1 alpha-2 codes; "
        f"unknown: {_unknown_countries or 'none given'}."
    )
# ONBD-F06 (D-8): approve a case straight away when every automatic check passes. Off by default: a person decides.
VERIFICATION_AUTO_APPROVE = env.bool("VERIFICATION_AUTO_APPROVE", default=False)
# ONBD-F13: shared secret of the accreditation provider's webhook, and Core's public URL for the callback.
ACCREDITATION_WEBHOOK_SECRET = env.str("ACCREDITATION_WEBHOOK_SECRET", default="dev-accreditation-webhook-secret")
API_BASE_URL = env.str("API_BASE_URL", default="http://localhost:8000")

# --- Payments (FUND-F02) ---
# Deployment name; dev-only endpoints (fake payment simulation) are never registered when it is "production".
ENV = env.str("ENV", default="development")
PAYMENTS_PROVIDER_MODE = os.environ.get("PROVIDER_PAYMENTS") or PROVIDER_MODE
# HMAC secret of the payment webhook (`CR-Signature`). Required with the real provider; a dev constant otherwise.
PAYMENT_WEBHOOK_SECRET = env.str("PAYMENT_WEBHOOK_SECRET", default="")
if not PAYMENT_WEBHOOK_SECRET:
    if PAYMENTS_PROVIDER_MODE == "real":
        raise ImproperlyConfigured("PAYMENT_WEBHOOK_SECRET is required when PROVIDER_PAYMENTS=real.")
    PAYMENT_WEBHOOK_SECRET = "dev-payment-webhook-secret"  # noqa: S105 - dev-only default, refused in real mode
PAYMENT_REQUEST_TTL_HOURS = env.int("PAYMENT_REQUEST_TTL_HOURS", default=24)
# FUND-F05: how far a webhook signature timestamp may be from now, and the webhook endpoint's per-IP rate.
PAYMENT_WEBHOOK_TOLERANCE_SECONDS = env.int("PAYMENT_WEBHOOK_TOLERANCE_SECONDS", default=300)
THROTTLE_PAYMENT_WEBHOOK_IP = env.str("THROTTLE_PAYMENT_WEBHOOK_IP", default="600/min")
# Fake provider: where it keeps state (memory under pytest, Redis in dev so API and workers share it), whether
# simulations deliver their webhook, and how (test Client in-process, or a Celery task posting to API_BASE_URL).
FAKE_PAYMENTS_STORE = env.str("FAKE_PAYMENTS_STORE", default="memory" if "pytest" in sys.modules else "redis")
if FAKE_PAYMENTS_STORE not in ("memory", "redis"):
    raise ImproperlyConfigured("FAKE_PAYMENTS_STORE must be 'memory' or 'redis'.")
FAKE_PAYMENTS_DELIVER = env.bool("FAKE_PAYMENTS_DELIVER", default=True)
FAKE_PAYMENTS_DELIVERY = env.str("FAKE_PAYMENTS_DELIVERY", default="client" if "pytest" in sys.modules else "task")
if FAKE_PAYMENTS_DELIVERY not in ("client", "task"):
    raise ImproperlyConfigured("FAKE_PAYMENTS_DELIVERY must be 'client' or 'task'.")
# Stripe's published ACH Direct Debit price (0.8 %, capped at $5); confirm before launch. Card: 2.9 % + 30.
FAKE_ACH_FEE_PCT = Decimal(env.str("FAKE_ACH_FEE_PCT", default="0.80"))
FAKE_ACH_FEE_CAP_MINOR = env.int("FAKE_ACH_FEE_CAP_MINOR", default=500)
FAKE_CARD_FEE_PCT = Decimal("2.9")
FAKE_CARD_FEE_FIXED_MINOR = 30

# --- Contract funding (FUND-F04) ---
# Days after a phase's due date before the contract defaults (FUND-F08); shown to investors as `grace_ends_at`.
FUNDING_GRACE_DAYS = env.int("FUNDING_GRACE_DAYS", default=7)
# FUND-A3: the investor pays the processor's ACH cost on top of phase + fee; false makes CrowdRaise absorb it.
FUND_PASS_THROUGH_PROCESSING_COSTS = env.bool("FUND_PASS_THROUGH_PROCESSING_COSTS", default=True)
# FUND-F07, module rule 12: a failed money move retries once automatically after this delay, then waits for an Admin.
MONEY_RETRY_DELAY_SECONDS = env.int("MONEY_RETRY_DELAY_SECONDS", default=300)
# DIST-F01: whether an Admin reviews P&L reports, and days after a period ends before its report is late.
PNL_ADMIN_REVIEW = env.bool("PNL_ADMIN_REVIEW", default=False)
PNL_GRACE_DAYS = env.int("PNL_GRACE_DAYS", default=15)
# DIST-F04: a report with more revenue than this (minor units) and no attachment is flagged.
PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR = env.int("PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR", default=10_000_000)
# FUND-F08 (FUND-A8): an ACH debit in flight pauses reminders, overdue and default for this many days; after a
# contract hold is lifted, nothing can default for FUNDING_TIMER_RESUME_HOURS.
ACH_PROCESSING_PAUSE_DAYS = env.int("ACH_PROCESSING_PAUSE_DAYS", default=10)
FUNDING_TIMER_RESUME_HOURS = env.int("FUNDING_TIMER_RESUME_HOURS", default=48)

# --- Milestones (MILE-F02) ---
# Days the investor has to approve or reject submitted milestone evidence before it escalates (module rule 2).
MILESTONE_REVIEW_DAYS = env.int("MILESTONE_REVIEW_DAYS", default=7)

# --- Agent marketplace (MKT-F01) ---
# The lowest price of a paid listing in minor units (MKT-A5): below it, card costs can exceed the 10% fee.
MKT_MIN_PRICE_MINOR = env.int("MKT_MIN_PRICE_MINOR", default=500)

EVALS_DIR = env.str("EVALS_DIR", default=str(BASE_DIR.parent / "ai" / "evals"))

# --- PoC Runtime & Studio (POC-F04+) ---
POC_BASE_URL = env.str("POC_BASE_URL", default="https://poc.crowdraise.app")
POC_RUNTIME_URL = env.str("POC_RUNTIME_URL", default="http://localhost:8030")
POC_PREVIEW_TTL_S = env.int("POC_PREVIEW_TTL_S", default=600)


def _poc_preview_signing_key() -> bytes:
    raw_value = env.str("POC_PREVIEW_SIGNING_KEY", default="").strip()
    if not raw_value:
        raise ImproperlyConfigured("POC_PREVIEW_SIGNING_KEY is required (base64-encoded 32-byte key).")
    try:
        decoded = base64.b64decode(raw_value, validate=True)
    except ValueError:
        raise ImproperlyConfigured("POC_PREVIEW_SIGNING_KEY must be valid base64.") from None
    if len(decoded) != 32:
        raise ImproperlyConfigured("POC_PREVIEW_SIGNING_KEY must decode to exactly 32 bytes.")
    return decoded


# --- Matchmaking & Discovery (MATCH-F02) ---
MATCH_INLINE_RECOMPUTE_MAX = env.int("MATCH_INLINE_RECOMPUTE_MAX", default=2000)

# --- Startup mentorship (MENT) ---
# Longest text of one knowledge document. The AI service refuses to index more than 1,000,000 characters.
KB_MAX_TEXT_CHARS = env.int("KB_MAX_TEXT_CHARS", default=1_000_000)
KB_SEED_DIR = env.str("KB_SEED_DIR", default=str(BASE_DIR / "seed" / "kb"))
KB_SEED_WAIT_SECONDS = env.int("KB_SEED_WAIT_SECONDS", default=60)
MENTOR_MAX_QUESTION_CHARS = 2000  # the AI service has the same limit
MENTOR_HISTORY_MESSAGES = 10
MENTOR_PROMPT_VERSION = "v3"
# Ask about items open for this many days, but not again within the cool-down (0 = in every answer).
MENTOR_FOLLOWUP_DAYS = env.int("MENTOR_FOLLOWUP_DAYS", default=7)
MENTOR_FOLLOWUP_COOLDOWN_HOURS = env.int("MENTOR_FOLLOWUP_COOLDOWN_HOURS", default=24)
MENTOR_DEDUPE_THRESHOLD = env.float("MENTOR_DEDUPE_THRESHOLD", default=0.85)
MENTOR_SUMMARY_BATCH = 20
MENTOR_PROMPT_ITEMS_MAX = 20


POC_PREVIEW_SIGNING_KEY: bytes = _poc_preview_signing_key()
