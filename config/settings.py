import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def values(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


DEMO_MODE = os.getenv("DEMO_MODE", "1") == "1"
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or (
    "demo-tuniremit-local-key-change-before-sharing-2026" if DEMO_MODE else ""
)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY est obligatoire hors mode démo.")

DEBUG = os.getenv("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = values("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = values("DJANGO_TRUSTED_ORIGINS")
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = os.getenv("SECURE_COOKIES", "0") == "1"
ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
TIME_ZONE = "Africa/Tunis"
LANGUAGE_CODE = "fr"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "remit.StakeholderUser"
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "rest_framework", "strawberry_django", "channels", "remit",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "public"
DATA_DIR = Path(os.getenv("TUNIREMIT_DATA_DIR", BASE_DIR / ".data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
POSTGRES_DSN = os.getenv("POSTGRES_DSN", "")
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": DATA_DIR / "app.sqlite3",
    "OPTIONS": {"timeout": 25},
}}
if POSTGRES_DSN:
    from psycopg.conninfo import conninfo_to_dict

    database = conninfo_to_dict(POSTGRES_DSN)
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql", "NAME": database["dbname"],
        "USER": database["user"], "PASSWORD": database.get("password", ""),
        "HOST": database.get("host", "localhost"), "PORT": database.get("port", 5432),
        "CONN_HEALTH_CHECKS": True,
    }}

REDIS_URL = os.getenv("REDIS_URL", "")
CHANNEL_LAYERS = {"default": {
    "BACKEND": "channels.layers.InMemoryChannelLayer",
}}
if REDIS_URL:
    CHANNEL_LAYERS = {"default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL], "prefix": "tuniremit"},
    }}
    CACHES = {"default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL,
        "KEY_PREFIX": "tuniremit",
    }}

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "remit.api.handle_exception",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {"auth": "18/min", "identity": "12/min"},
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}
DATA_UPLOAD_MAX_MEMORY_SIZE = 160_000
SESSION_COOKIE_AGE = 7200
GRPC_TARGET = os.getenv("GRPC_TARGET", "127.0.0.1:50051")
GRPC_SHARED_SECRET = os.getenv("GRPC_SHARED_SECRET", "local-demo-telemetry-secret" if DEMO_MODE else "")
MCP_URL = os.getenv("MCP_URL", "http://127.0.0.1:8101/mcp")
MCP_PORT = int(os.getenv("MCP_PORT", "8101"))
MCP_HOST = os.getenv("MCP_HOST", "127.0.0.1")
MCP_ALLOWED_HOSTS = values("MCP_ALLOWED_HOSTS", "127.0.0.1:8101,localhost:8101")
ANVIL_RPC = os.getenv("ANVIL_RPC", "http://127.0.0.1:8545")
N8N_ALERT_URL = os.getenv("N8N_ALERT_URL", "")
N8N_SHARED_SECRET = os.getenv("N8N_SHARED_SECRET", "local-demo-workflow-secret" if DEMO_MODE else "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "local-demo-ingress-secret" if DEMO_MODE else "")
OLLAMA_URL = os.getenv("OLLAMA_URL", "")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
WEBAUTHN_RP_ID = os.getenv("WEBAUTHN_RP_ID", "localhost")
WEBAUTHN_ORIGIN = os.getenv("WEBAUTHN_ORIGIN", "http://localhost:3000")
