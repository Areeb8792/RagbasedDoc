"""Production settings for the Morpheus backend on the dedicated EC2 host."""
import os
from urllib.parse import parse_qs, unquote, urlsplit

from config.settings import *  # noqa: F403
from django.core.exceptions import ImproperlyConfigured

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "13.215.85.186", "morpheus.weareeb.tech"]
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = ["https://morpheus.weareeb.tech"]
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
AUTH_COOKIE_SECURE = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

if not os.environ.get("SECRET_KEY") or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Set the existing production signing key.")
if not os.environ.get("JWT_SIGNING_KEY") or JWT_SIGNING_KEY == SECRET_KEY:
    raise ImproperlyConfigured("Set an independent JWT_SIGNING_KEY distinct from SECRET_KEY in production.")
if not GEMINI_API_KEY:
    raise ImproperlyConfigured("Missing Morpheus Gemini configuration.")

if EMAIL_PROVIDER.lower() == "resend":
    if not RESEND_API_KEY or not os.environ.get("DEFAULT_FROM_EMAIL"):
        raise ImproperlyConfigured("Configure the existing Resend key and verified sender.")
elif EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend" or not os.environ.get("EMAIL_HOST"):
    raise ImproperlyConfigured("Configure the production SMTP service or Resend sender.")

database = DATABASES["default"]
url = urlsplit(os.environ.get("DATABASE_URL", ""))
if database["ENGINE"] != "django.db.backends.postgresql" or not (url.hostname or "").endswith(".neon.tech"):
    raise ImproperlyConfigured("Expected a Morpheus Neon PostgreSQL URL.")
# Validate the hostname and certificate against the Ubuntu system trust store.
database["OPTIONS"].update(sslmode="verify-full", sslrootcert="/etc/ssl/certs/ca-certificates.crt")
query = parse_qs(url.query)
for option in ("channel_binding", "options", "connect_timeout", "target_session_attrs"):
    if option in query:
        database["OPTIONS"][option] = query[option][-1]
for field in ("NAME", "USER", "PASSWORD"):
    database[field] = unquote(database[field] or "")
