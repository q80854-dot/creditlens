"""CreditLens settings. Local-first, synthetic-data-only research MVP.

Secrets are read from files (CREDITLENS_SECRETS_DIR, default ./secrets) and never from source.
DEBUG is always False. Loopback HTTP is NOT encrypted transport; see docs/THREAT_MODEL.md.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
SECRETS_DIR = Path(os.environ.get("CREDITLENS_SECRETS_DIR", BASE_DIR / "secrets"))


def read_secret(name: str) -> str:
    path = SECRETS_DIR / name
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:  # pragma: no cover - configuration error
        raise ImproperlyConfigured(f"missing secret file: {name}") from exc
    if not value:
        raise ImproperlyConfigured(f"empty secret file: {name}")
    return value


SECRET_KEY = read_secret("django_secret_key")
MFA_FERNET_KEY = read_secret("mfa_fernet_key")
DEBUG = False
HTTPS_PROFILE = os.environ.get("CREDITLENS_HTTPS", "0") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("CREDITLENS_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h]
_scheme = "https" if HTTPS_PROFILE else "http"
_port = os.environ.get("CREDITLENS_PUBLIC_PORT", "8000")
CSRF_TRUSTED_ORIGINS = [f"{_scheme}://{h}:{_port}" for h in ALLOWED_HOSTS]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.accounts",
    "apps.audit",
    "apps.datasets",
    "apps.portfolio",
    "apps.analytics",
    "apps.alerts",
    "apps.reports",
    "apps.security",
]
# django.contrib.admin and django.contrib.messages intentionally NOT installed.

MIDDLEWARE = [
    "apps.core.middleware.RequestIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.SessionPolicyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "apps.core.context.nav_context",
            ],
            "string_if_invalid": "",
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"

DB_HOST = os.environ.get("CREDITLENS_DB_HOST", "/var/run/creditlens-pg")
DB_PORT = os.environ.get("CREDITLENS_DB_PORT", "5432")
DB_NAME = os.environ.get("CREDITLENS_DB_NAME", "creditlens")
DB_ROLE = os.environ.get("CREDITLENS_DB_ROLE", "app")  # app | migrate
_DB_OPTS = {"application_name": "creditlens"}
if os.environ.get("CREDITLENS_DB_SSLMODE"):
    _DB_OPTS["sslmode"] = os.environ["CREDITLENS_DB_SSLMODE"]


def _db(user: str, password_file: str) -> dict:
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": DB_NAME,
        "USER": user,
        "PASSWORD": read_secret(password_file),
        "HOST": DB_HOST,
        "PORT": DB_PORT,
        "CONN_MAX_AGE": 0,  # no pooled connections: workspace context cannot leak across requests
        "OPTIONS": dict(_DB_OPTS),
        "TEST": {"NAME": DB_NAME},
    }


if DB_ROLE == "migrate":
    DATABASES = {"default": _db("creditlens_owner", "db_owner_password")}
else:
    DATABASES = {
        "default": _db("creditlens_app", "db_app_password"),
        # read-only role: SELECT on analytics.* security_invoker views only, statement_timeout 5s
        "analytics": _db("creditlens_ro", "db_ro_password"),
    }
DATABASE_ROUTERS = ["apps.core.dbrouter.Router"]

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 15}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.accounts.validators.MaximumLengthValidator"},
]
LOGIN_URL = "/login"

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "creditlens_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_SECURE = HTTPS_PROFILE
SESSION_COOKIE_AGE = 8 * 3600  # absolute cap, enforced again in SessionPolicyMiddleware
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_IDLE_SECONDS = 15 * 60
SESSION_ABSOLUTE_SECONDS = 8 * 3600
REAUTH_SECONDS = 5 * 60
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SECURE = HTTPS_PROFILE
CSRF_FAILURE_VIEW = "apps.core.views.csrf_failure"

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"  # ADR-005
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
if HTTPS_PROFILE:
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# No proxy is trusted: X-Forwarded-For / X-Forwarded-Proto are ignored (REMOTE_ADDR only).
USE_X_FORWARDED_HOST = False

LANGUAGE_CODE = "zh-hant"
TIME_ZONE = "Asia/Taipei"
USE_I18N = True
USE_TZ = True  # stored in UTC, displayed in Asia/Taipei

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Upload limits (spec 4.3). Uploads always go to a temp file in an isolated, non-web dir.
STAGING_DIR = Path(os.environ.get("CREDITLENS_STAGING_DIR", BASE_DIR / "data" / "staging"))
FILE_UPLOAD_TEMP_DIR = str(STAGING_DIR)
FILE_UPLOAD_HANDLERS = ["apps.datasets.uploads.LimitedTemporaryFileUploadHandler"]
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024  # non-file form bodies
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200
DATA_UPLOAD_MAX_NUMBER_FILES = 1
IMPORT_MAX_FILE_BYTES = 25 * 1024 * 1024
IMPORT_MAX_ROWS = 250_000
IMPORT_MAX_FIELD_CHARS = 256
IMPORT_MAX_BATCH_BYTES = 100 * 1024 * 1024
IMPORT_PARSE_TIMEOUT_SECONDS = 30

# Rate limits: (count, window seconds)
RATE_LIMITS = {
    "read": (60, 60),
    "import": (10, 3600),  # ADR-012: tuned for live demos with retries; still bounded
    "import_step": (60, 3600),  # per-file upload / publish / mapping convert: CPU-heavy parses are bounded per user
    "export": (5, 3600),
    "login_account": (5, 300),
    "login_source": (20, 300),
    "admin_write": (30, 3600),
    "report_create": (10, 3600),
}
MIN_GROUP_SIZE = 30

# External AI / outbound network: denied by design. No setting enables it.
EXTERNAL_AI_ENABLED = False

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "apps.core.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
from apps.core.middleware import static_headers as _static_headers  # noqa: E402 (stdlib-only module)

WHITENOISE_ADD_HEADERS_FUNCTION = _static_headers
