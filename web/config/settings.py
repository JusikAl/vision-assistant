import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")  # Never load the mobile/backend .env.


def flag(name, default=False):
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes"}


def csv(name, default=""):
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


DEBUG = flag("DJANGO_DEBUG")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if len(SECRET_KEY) < 32 or SECRET_KEY.startswith("replace-"):
    raise ImproperlyConfigured("Set a random DJANGO_SECRET_KEY (at least 32 characters) in web/.env.")
ALLOWED_HOSTS = csv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = csv("DJANGO_CSRF_TRUSTED_ORIGINS")
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "axes", "core.apps.CoreConfig", "accounts.apps.AccountsConfig",
    "analyses.apps.AnalysesConfig", "experiments.apps.ExperimentsConfig",
    "reports.apps.ReportsConfig", "community.apps.CommunityConfig",
    "feedback.apps.FeedbackConfig", "releases.apps.ReleasesConfig",
    "donations.apps.DonationsConfig", "mobile_api.apps.MobileApiConfig",
]
MIDDLEWARE = [
    "core.client_ip.TrustedProxyMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "core.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "axes.middleware.AxesMiddleware",
    "core.middleware.PrivateResponsesMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates",
              "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
              "OPTIONS": {"context_processors": [
                  "django.template.context_processors.request",
                  "django.contrib.auth.context_processors.auth",
                  "django.contrib.messages.context_processors.messages",
                  "core.context_processors.project",
              ]}}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.getenv("POSTGRES_DB", "ai_navigation_web"),
    "USER": os.getenv("POSTGRES_USER", "ai_navigation_web"),
    "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
    "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
    "PORT": os.getenv("POSTGRES_PORT", "55432"),
    "CONN_MAX_AGE": 60,
    "OPTIONS": {"connect_timeout": 5, "sslmode": os.getenv("POSTGRES_SSLMODE", "prefer")},
}}
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["axes.backends.AxesStandaloneBackend", "django.contrib.auth.backends.ModelBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = ["username", "ip_address"]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "accounts/locked.html"
AXES_CLIENT_IP_CALLABLE = "core.client_ip.client_ip"
# Reverse proxies whose X-Forwarded-For is believed (IPs or CIDRs), e.g.
# 127.0.0.1 when a TLS proxy forwards to Waitress on loopback. Empty: none.
TRUSTED_PROXIES = csv("DJANGO_TRUSTED_PROXIES")
try:
    import ipaddress as _ip
    for _proxy in TRUSTED_PROXIES:
        _ip.ip_network(_proxy, strict=False)
except ValueError as _exc:
    raise ImproperlyConfigured(f"DJANGO_TRUSTED_PROXIES: {_exc}") from None
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "donations": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "mobile_api": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "landing"
LANGUAGE_CODE = "ru"
TIME_ZONE = "Asia/Qyzylorda"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
# Intentionally no public media URL or static media-serving route.
MEDIA_ROOT = BASE_DIR / "media"
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 1
REPORT_MAX_BYTES = 2 * 1024 * 1024
SOCIAL_ACTIONS_PER_HOUR = 60
ANALYTICS_EXPORT_MAX_SESSIONS = 1000
ANALYTICS_EXPORT_MAX_ROWS = 5000
ANALYTICS_EXPORT_MAX_BYTES = 2 * 1024 * 1024
ANALYTICS_EXPORT_TIMEOUT_MS = 5000
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AI_BASE_URL = os.getenv("AI_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
_ai = urlparse(AI_BASE_URL)
if _ai.scheme not in {"http", "https"} or not _ai.hostname or _ai.username or _ai.password or _ai.query or _ai.fragment:
    raise ImproperlyConfigured("AI_BASE_URL must be a trusted HTTP(S) server URL without credentials/query.")
AI_TIMEOUT_SECONDS = float(os.getenv("AI_TIMEOUT_SECONDS", "60"))
AI_REQUESTS_PER_MINUTE = int(os.getenv("AI_REQUESTS_PER_MINUTE", "6"))
PROJECT_REPOSITORY_URL = os.getenv("PROJECT_REPOSITORY_URL", "")
PROJECT_CONTACT_EMAIL = os.getenv("PROJECT_CONTACT_EMAIL", "")
DONATIONALERTS_URL = os.getenv("DONATIONALERTS_URL", "").strip()
# Direct Kaspi transfer by phone number: shown only with both values set.
KASPI_TRANSFER_PHONE = os.getenv("KASPI_TRANSFER_PHONE", "").strip()
KASPI_TRANSFER_NAME = os.getenv("KASPI_TRANSFER_NAME", "").strip()
# FreedomPay (Kazakhstan) card donations. Disabled until merchant id, secret key
# and the public HTTPS site URL are set; DonationAlerts works independently.
FREEDOMPAY_MERCHANT_ID = os.getenv("FREEDOMPAY_MERCHANT_ID", "").strip()
FREEDOMPAY_SECRET_KEY = os.getenv("FREEDOMPAY_SECRET_KEY", "").strip()
FREEDOMPAY_API_URL = os.getenv("FREEDOMPAY_API_URL", "https://api.freedompay.kz").strip().rstrip("/")
FREEDOMPAY_TESTING_MODE = flag("FREEDOMPAY_TESTING_MODE", True)
FREEDOMPAY_TIMEOUT_SECONDS = float(os.getenv("FREEDOMPAY_TIMEOUT_SECONDS", "15"))
FREEDOMPAY_PAYMENT_LIFETIME = int(os.getenv("FREEDOMPAY_PAYMENT_LIFETIME", "3600"))
DONATIONS_PUBLIC_BASE_URL = os.getenv("DONATIONS_PUBLIC_BASE_URL", "").strip().rstrip("/")
DONATION_MIN_KZT = int(os.getenv("DONATION_MIN_KZT", "100"))
DONATION_MAX_KZT = int(os.getenv("DONATION_MAX_KZT", "500000"))
# Demonstration of the card-payment flow: no money, no card data, no records.
DONATION_DEMO_MODE = flag("DONATION_DEMO_MODE")
# Mobile app cloud features. The keys live only here; the app holds a revocable
# per-device key issued in the profile (mobile_api). Empty keys disable a feature.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
CLOUD_VLM_MODEL = os.getenv("CLOUD_VLM_MODEL", "claude-opus-5-5").strip()
CLOUD_VLM_EFFORT = os.getenv("CLOUD_VLM_EFFORT", "low").strip()
CLOUD_VLM_TIMEOUT_SECONDS = float(os.getenv("CLOUD_VLM_TIMEOUT_SECONDS", "25"))
CLOUD_VLM_PER_MINUTE = int(os.getenv("CLOUD_VLM_PER_MINUTE", "4"))
CLOUD_VLM_PER_DAY = int(os.getenv("CLOUD_VLM_PER_DAY", "150"))
DGIS_API_KEY = os.getenv("DGIS_API_KEY", "").strip()
DGIS_WALK_TRANSPORT = os.getenv("DGIS_WALK_TRANSPORT", "walking").strip()
MAPS_PER_MINUTE = int(os.getenv("MAPS_PER_MINUTE", "20"))
MAPS_PER_DAY = int(os.getenv("MAPS_PER_DAY", "300"))
# Map zones for the geo-adaptive thresholds (mobile_api.zones): OSM Overpass for
# roads and crossings, 2GIS (when DGIS_API_KEY is set) for stops and entrances.
# The app asks every 5 s while walking; responses are cached per ~100 m cell.
OVERPASS_URL = os.getenv("OVERPASS_URL", "https://overpass-api.de/api/interpreter").strip()
OVERPASS_USER_AGENT = os.getenv("OVERPASS_USER_AGENT", "navisense-zones/1.0").strip()
OVERPASS_TIMEOUT_SECONDS = int(os.getenv("OVERPASS_TIMEOUT_SECONDS", "5"))
ZONES_CACHE_SECONDS = int(os.getenv("ZONES_CACHE_SECONDS", "600"))
ZONES_PER_MINUTE = int(os.getenv("ZONES_PER_MINUTE", "20"))
ZONES_PER_DAY = int(os.getenv("ZONES_PER_DAY", "5000"))
MOBILE_IMAGE_MAX_BYTES = 2 * 1024 * 1024
