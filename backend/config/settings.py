import os
import sys
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file if present
load_dotenv(BASE_DIR.parent / '.env')
load_dotenv(BASE_DIR / '.env')

_IS_TEST_RUN = 'test' in sys.argv or 'pytest' in sys.modules
DEBUG = os.getenv('DEBUG', 'False').lower() in ('true', '1', 'yes')

_ENV_SECRET_KEY = os.getenv('SECRET_KEY', '').strip()
if not _ENV_SECRET_KEY or _ENV_SECRET_KEY.startswith('django-insecure-'):
    if DEBUG or _IS_TEST_RUN:
        SECRET_KEY = _ENV_SECRET_KEY or 'django-insecure-local-dev-and-isolated-test-signing-key-only'
    else:
        raise ImproperlyConfigured('SECRET_KEY must be set to a strong non-default secret when DEBUG=False.')
else:
    SECRET_KEY = _ENV_SECRET_KEY

# Independent JWT signing key (decoupled from Django session/CSRF SECRET_KEY)
_ENV_JWT_SIGNING_KEY = os.getenv('JWT_SIGNING_KEY', '').strip()
if _ENV_JWT_SIGNING_KEY:
    JWT_SIGNING_KEY = _ENV_JWT_SIGNING_KEY
elif DEBUG or _IS_TEST_RUN:
    JWT_SIGNING_KEY = SECRET_KEY
else:
    JWT_SIGNING_KEY = SECRET_KEY

ALLOWED_HOSTS = [h.strip() for h in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,0.0.0.0,testserver').split(',') if h.strip()]
if _IS_TEST_RUN and 'testserver' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('testserver')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Third-party apps
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_filters',
    'drf_spectacular',

    # G38 Core Apps
    'accounts.apps.AccountsConfig',
    'documents.apps.DocumentsConfig',
    'rag.apps.RagConfig',
    'chat.apps.ChatConfig',
    'analytics.apps.AnalyticsConfig',
    'feedback.apps.FeedbackConfig',
    'faqs.apps.FaqsConfig',
    'audit.apps.AuditConfig',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'config.rls.RLSSessionMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# Database Setup: Supports DATABASE_URL (PostgreSQL + pgvector) with smooth fallback to SQLite for local development
DATABASE_URL = os.getenv('DATABASE_URL', '')

CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', '').strip()
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', CELERY_BROKER_URL).strip()
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_SOFT_TIME_LIMIT = int(os.getenv('CELERY_TASK_SOFT_TIME_LIMIT', '210'))
CELERY_TASK_TIME_LIMIT = int(os.getenv('CELERY_TASK_TIME_LIMIT', '240'))
CELERY_BROKER_TRANSPORT_OPTIONS = {'visibility_timeout': 300}

REDIS_CACHE_URL = os.getenv('REDIS_CACHE_URL', '').strip()
if not REDIS_CACHE_URL and CELERY_BROKER_URL.startswith('redis://'):
    REDIS_CACHE_URL = CELERY_BROKER_URL.rsplit('/', 1)[0] + '/1'

if REDIS_CACHE_URL and not _IS_TEST_RUN:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_CACHE_URL,
            'TIMEOUT': 3600,
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'morpheus-rag-cache',
            'TIMEOUT': 3600,
            'OPTIONS': {
                'MAX_ENTRIES': 4000
            }
        }
    }

if DATABASE_URL.startswith('postgres://') or DATABASE_URL.startswith('postgresql://'):
    import urllib.parse
    url = urllib.parse.urlparse(DATABASE_URL)
    db_options = {}
    if url.query:
        query_params = urllib.parse.parse_qs(url.query)
        for param in ('sslmode', 'channel_binding', 'connect_timeout', 'hostaddr', 'options'):
            if param in query_params:
                db_options[param] = query_params[param][0]
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': url.path[1:],
            'USER': url.username,
            'PASSWORD': url.password,
            'HOST': url.hostname,
            'PORT': url.port or 5432,
            'OPTIONS': db_options,
            'CONN_MAX_AGE': int(os.getenv('CONN_MAX_AGE', '600')),
            'CONN_HEALTH_CHECKS': True,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

AUTH_USER_MODEL = 'accounts.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
frontend_dist = BASE_DIR.parent / 'frontend' / 'dist'
if frontend_dist.exists():
    STATICFILES_DIRS.append(frontend_dist)
try:
    os.makedirs(STATIC_ROOT, exist_ok=True)
except Exception:
    pass

# Media and File Storage Configuration (Local Disk / Persistent Disk / S3 / Cloudflare R2)
MEDIA_DIR_ENV = os.getenv('MEDIA_ROOT') or os.getenv('RENDER_DISK_PATH')
if MEDIA_DIR_ENV:
    MEDIA_ROOT = Path(MEDIA_DIR_ENV)
else:
    MEDIA_ROOT = BASE_DIR / 'media'

# Ensure media directory exists on local or mounted volume
try:
    os.makedirs(MEDIA_ROOT, exist_ok=True)
except Exception:
    pass

MEDIA_URL = '/media/'

# Unified S3 / Cloudflare R2 toggle (explicit boolean check)
s3_env_toggle = os.getenv('USE_S3_STORAGE') or os.getenv('USE_S3')
if s3_env_toggle is not None and s3_env_toggle.strip():
    USE_S3 = s3_env_toggle.lower() in ('true', '1', 'yes')
else:
    USE_S3 = bool(os.getenv('AWS_STORAGE_BUCKET_NAME'))

if USE_S3:
    AWS_ACCESS_KEY_ID = os.getenv('AWS_ACCESS_KEY_ID')
    AWS_SECRET_ACCESS_KEY = os.getenv('AWS_SECRET_ACCESS_KEY')
    AWS_STORAGE_BUCKET_NAME = os.getenv('AWS_STORAGE_BUCKET_NAME')
    AWS_S3_REGION_NAME = os.getenv('AWS_S3_REGION_NAME', 'auto')
    AWS_S3_ENDPOINT_URL = os.getenv('AWS_S3_ENDPOINT_URL')  # e.g., Cloudflare R2
    AWS_S3_SIGNATURE_VERSION = os.getenv('AWS_S3_SIGNATURE_VERSION', 's3v4')
    AWS_S3_FILE_OVERWRITE = False
    AWS_DEFAULT_ACL = None
    AWS_QUERYSTRING_AUTH = True
    AWS_S3_CUSTOM_DOMAIN = os.getenv('AWS_S3_CUSTOM_DOMAIN')

    STORAGES = {
        'default': {
            'BACKEND': 'storages.backends.s3boto3.S3Boto3Storage',
        },
        'staticfiles': {
            'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage' if not DEBUG else 'django.contrib.staticfiles.storage.StaticFilesStorage',
        },
    }
else:
    STORAGES = {
        'default': {
            'BACKEND': 'django.core.files.storage.FileSystemStorage',
        },
        'staticfiles': {
            'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage' if not DEBUG else 'django.contrib.staticfiles.storage.StaticFilesStorage',
        },
    }

# Celery Configuration (Graceful asynchronous background ingestion)
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL') or os.getenv('REDIS_URL') or ''
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_IGNORE_RESULT = True

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# REST Framework Configuration
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'accounts.authentication.MorpheusJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_THROTTLE_CLASSES': (
        'accounts.throttles.ResilientAnonRateThrottle',
        'accounts.throttles.ResilientUserRateThrottle',
        'accounts.throttles.ResilientScopedRateThrottle',
    ),
    'DEFAULT_THROTTLE_RATES': {
        'anon': os.getenv('THROTTLE_ANON_RATE', '60/minute'),
        'user': os.getenv('THROTTLE_USER_RATE', '240/minute'),
        'login': os.getenv('THROTTLE_LOGIN_RATE', '10/minute'),
        'register': os.getenv('THROTTLE_REGISTER_RATE', '5/hour'),
        'otp_verify': os.getenv('THROTTLE_OTP_VERIFY_RATE', '10/minute'),
        'otp_resend': os.getenv('THROTTLE_OTP_RESEND_RATE', '5/minute'),
        'password_change': os.getenv('THROTTLE_PASSWORD_CHANGE_RATE', '5/minute'),
        'password_reset_request': os.getenv('THROTTLE_PASSWORD_RESET_REQUEST_RATE', '10/minute'),
        'password_reset_verify': os.getenv('THROTTLE_PASSWORD_RESET_VERIFY_RATE', '15/minute'),
        'password_reset_confirm': os.getenv('THROTTLE_PASSWORD_RESET_CONFIRM_RATE', '10/minute'),
        'admin_mfa': os.getenv('THROTTLE_ADMIN_MFA_RATE', '10/minute'),
        'token_refresh': os.getenv('THROTTLE_TOKEN_REFRESH_RATE', '30/minute'),
        'chat': os.getenv('THROTTLE_CHAT_RATE', '20/minute'),
        'upload': os.getenv('THROTTLE_UPLOAD_RATE', '10/minute'),
        'upload_hourly': os.getenv('THROTTLE_UPLOAD_HOURLY_RATE', '20/hour'),
        'admin_heavy': os.getenv('THROTTLE_ADMIN_HEAVY_RATE', '20/minute'),
    },
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'EXCEPTION_HANDLER': 'config.exceptions.custom_exception_handler',
}

# Simple JWT Configuration
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=int(os.getenv('JWT_ACCESS_MINUTES', '30'))),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=int(os.getenv('JWT_REFRESH_DAYS', '7'))),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN': False,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': JWT_SIGNING_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
}

LOGIN_IDENTITY_MAX_ATTEMPTS_PER_HOUR = int(os.getenv('LOGIN_IDENTITY_MAX_ATTEMPTS_PER_HOUR', '8'))
LOGIN_IDENTITY_WINDOW_SECONDS = int(os.getenv('LOGIN_IDENTITY_WINDOW_SECONDS', '3600'))

# Canonical Exclusive Administrator & Session Security Configuration
CANONICAL_ADMIN_USERNAME = os.getenv('CANONICAL_ADMIN_USERNAME', 'admin').strip()
CANONICAL_ADMIN_EMAIL = os.getenv('CANONICAL_ADMIN_EMAIL', 'sayyedareeb90@gmail.com').strip().lower()
ADMIN_JWT_ACCESS_MINUTES = int(os.getenv('ADMIN_JWT_ACCESS_MINUTES', '15'))
ADMIN_SESSION_ABSOLUTE_SECONDS = int(os.getenv('ADMIN_SESSION_ABSOLUTE_SECONDS', '28800'))  # 8 hours
STUDENT_SESSION_ABSOLUTE_SECONDS = int(os.getenv('STUDENT_SESSION_ABSOLUTE_SECONDS', str(7 * 86400)))

AUTH_ACCESS_COOKIE_NAME = os.getenv('AUTH_ACCESS_COOKIE_NAME', 'morpheus_access')
AUTH_REFRESH_COOKIE_NAME = os.getenv('AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh')
AUTH_COOKIE_SAMESITE = os.getenv('AUTH_COOKIE_SAMESITE', 'Lax')
AUTH_COOKIE_SECURE = os.getenv('AUTH_COOKIE_SECURE', 'False' if DEBUG else 'True').lower() in ('true', '1', 'yes')
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = False
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'

# CORS Configuration
CORS_ALLOW_ALL_ORIGINS = DEBUG
CORS_ALLOWED_ORIGINS = [
    origin.strip() for origin in os.getenv(
        'CORS_ALLOWED_ORIGINS',
        'http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000'
    ).split(',') if origin.strip()
]
CORS_ALLOW_CREDENTIALS = True

# OpenAPI / Swagger via DRF Spectacular (restricted to authenticated admins)
SPECTACULAR_SETTINGS = {
    'TITLE': 'G38 — AI College Assistant API',
    'DESCRIPTION': 'Institutional Knowledge Platform with Retrieval-Augmented Generation (RAG)',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SERVE_PERMISSIONS': ['accounts.permissions.IsAdminRole'],
}

# Maximum upload & ingestion controls
MAX_UPLOAD_SIZE = int(os.getenv('MAX_UPLOAD_SIZE', 25 * 1024 * 1024))
MAX_BULK_UPLOAD_FILES = int(os.getenv('MAX_BULK_UPLOAD_FILES', '5'))
MAX_BULK_UPLOAD_TOTAL_BYTES = int(os.getenv('MAX_BULK_UPLOAD_TOTAL_BYTES', str(28 * 1024 * 1024)))
MAX_PERSONAL_DOCUMENTS_PER_USER = int(os.getenv('MAX_PERSONAL_DOCUMENTS_PER_USER', '100'))
MAX_PERSONAL_STORAGE_BYTES = int(os.getenv('MAX_PERSONAL_STORAGE_BYTES', str(300 * 1024 * 1024)))
MAX_GLOBAL_STORAGE_BYTES = int(os.getenv('MAX_GLOBAL_STORAGE_BYTES', str(2 * 1024 * 1024 * 1024)))
MAX_ARCHIVE_ENTRIES = int(os.getenv('MAX_ARCHIVE_ENTRIES', '5000'))
MAX_ARCHIVE_UNCOMPRESSED_BYTES = int(os.getenv('MAX_ARCHIVE_UNCOMPRESSED_BYTES', str(150 * 1024 * 1024)))
MAX_PLAIN_TEXT_UPLOAD_BYTES = int(os.getenv('MAX_PLAIN_TEXT_UPLOAD_BYTES', str(5 * 1024 * 1024)))
MAX_ACTIVE_INGESTIONS_PER_USER = int(os.getenv('MAX_ACTIVE_INGESTIONS_PER_USER', '5'))
MAX_INGESTION_QUEUE_DEPTH = int(os.getenv('MAX_INGESTION_QUEUE_DEPTH', '50'))
STALE_INGESTION_TIMEOUT_SECONDS = int(os.getenv('STALE_INGESTION_TIMEOUT_SECONDS', '300'))
DOCUMENT_PARSER_TIMEOUT_SECONDS = int(os.getenv('DOCUMENT_PARSER_TIMEOUT_SECONDS', '60'))
MAX_PDF_PAGES = int(os.getenv('MAX_PDF_PAGES', '400'))
MAX_EXTRACTED_CHARS = int(os.getenv('MAX_EXTRACTED_CHARS', '2000000'))
ALLOWED_UPLOAD_EXTENSIONS = ['.pdf', '.docx', '.pptx', '.txt', '.md']
ENABLE_CLAMAV_SCAN = os.getenv('ENABLE_CLAMAV_SCAN', 'False').lower() in ('true', '1', 'yes')
CLAMD_SOCKET_PATH = os.getenv('CLAMD_SOCKET_PATH', '/var/run/clamav/clamd.ctl')
TRUSTED_PROXY_COUNT = int(os.getenv('TRUSTED_PROXY_COUNT', '1'))
AUDIT_LOG_RETENTION_DAYS = int(os.getenv('AUDIT_LOG_RETENTION_DAYS', '180'))

# AI & Embedding Model Configuration
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', '')
GEMINI_MODEL = os.getenv('GEMINI_MODEL') or os.getenv('GEMINI_GENERATION_MODEL') or 'gemini-3.1-flash-lite'
GEMINI_FALLBACK_MODEL = os.getenv('GEMINI_FALLBACK_MODEL', 'gemini-3.5-flash-lite')
EMBEDDING_MODEL_NAME = os.getenv('EMBEDDING_MODEL_NAME') or os.getenv('EMBEDDING_MODEL') or 'sentence-transformers/all-MiniLM-L6-v2'
EMBEDDING_DIMENSION = int(os.getenv('EMBEDDING_DIMENSION', '384'))
RAG_TOP_K = int(os.getenv('RAG_TOP_K', '6'))
RAG_SIMILARITY_THRESHOLD = float(os.getenv('RAG_SIMILARITY_THRESHOLD', '0.25'))
RAG_MAX_QUERY_CHARS = int(os.getenv('RAG_MAX_QUERY_CHARS', '2000'))
RAG_MAX_CONTEXT_CHARS = int(os.getenv('RAG_MAX_CONTEXT_CHARS', '16000'))
RAG_MAX_HISTORY_MSG_CHARS = int(os.getenv('RAG_MAX_HISTORY_MSG_CHARS', '1200'))
GEMINI_REQUEST_TIMEOUT_MS = int(os.getenv('GEMINI_REQUEST_TIMEOUT_MS', '30000'))
GEMINI_MAX_OUTPUT_TOKENS = int(os.getenv('GEMINI_MAX_OUTPUT_TOKENS', '2048'))
GEMINI_MAX_CONCURRENT_REQUESTS = int(os.getenv('GEMINI_MAX_CONCURRENT_REQUESTS', '6'))
AI_MAX_CONCURRENT_STREAMS_PER_USER = int(os.getenv('AI_MAX_CONCURRENT_STREAMS_PER_USER', '2'))
AI_USER_DAILY_REQUEST_LIMIT = int(os.getenv('AI_USER_DAILY_REQUEST_LIMIT', '100'))
AI_GLOBAL_DAILY_REQUEST_LIMIT = int(os.getenv('AI_GLOBAL_DAILY_REQUEST_LIMIT', '3000'))

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} [{name}:{lineno}] {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.getenv('DJANGO_LOG_LEVEL', 'INFO'),
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'rag': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'documents': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# ========================================================
# Email & Notification Service Configuration
# ========================================================
EMAIL_BACKEND = os.getenv(
    'EMAIL_BACKEND',
    'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend'
)
EMAIL_HOST = os.getenv('EMAIL_HOST', 'localhost')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() in ('true', '1', 'yes')
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'Morpheus Campus Assistant <noreply@morpheus.campus.edu>')
EMAIL_TIMEOUT = int(os.getenv('EMAIL_TIMEOUT', '10'))
RESEND_API_KEY = os.getenv('RESEND_API_KEY', '')
EMAIL_PROVIDER = os.getenv('EMAIL_PROVIDER', 'smtp')

# ========================================================
# OTP Email Verification & Security Configuration
# ========================================================
OTP_HMAC_SECRET = os.getenv('OTP_HMAC_SECRET', '')
OTP_EXPIRY_SECONDS = int(os.getenv('OTP_EXPIRY_SECONDS', '300'))  # 5 minutes
OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv('OTP_RESEND_COOLDOWN_SECONDS', '60'))  # 60 seconds
OTP_MAX_ATTEMPTS = int(os.getenv('OTP_MAX_ATTEMPTS', '5'))  # max failed attempts per challenge
OTP_MAX_RESENDS_PER_HOUR = int(os.getenv('OTP_MAX_RESENDS_PER_HOUR', '5'))  # max resends per hour per user
ADMIN_OTP_EXPIRY_SECONDS = int(os.getenv('ADMIN_OTP_EXPIRY_SECONDS', '300'))  # 5 minutes
ADMIN_OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv('ADMIN_OTP_RESEND_COOLDOWN_SECONDS', '60'))  # 60 seconds
ADMIN_OTP_MAX_ATTEMPTS = int(os.getenv('ADMIN_OTP_MAX_ATTEMPTS', '5'))  # max attempts per challenge
ADMIN_OTP_MAX_RESENDS_PER_HOUR = int(os.getenv('ADMIN_OTP_MAX_RESENDS_PER_HOUR', '5'))  # rolling hour cap
ADMIN_OTP_AGGREGATE_MAX_ATTEMPTS = int(os.getenv('ADMIN_OTP_AGGREGATE_MAX_ATTEMPTS', '10'))  # across replacement challenges
ADMIN_OTP_LOCKOUT_SECONDS = int(os.getenv('ADMIN_OTP_LOCKOUT_SECONDS', '1800'))  # 30-min lockout window
UNVERIFIED_ACCOUNT_TTL_HOURS = int(os.getenv('UNVERIFIED_ACCOUNT_TTL_HOURS', '24'))
PASSWORD_RESET_OTP_EXPIRY_SECONDS = int(os.getenv('PASSWORD_RESET_OTP_EXPIRY_SECONDS', '300'))  # 5 minutes
PASSWORD_RESET_OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv('PASSWORD_RESET_OTP_RESEND_COOLDOWN_SECONDS', '60'))  # 60 seconds
PASSWORD_RESET_OTP_MAX_ATTEMPTS = int(os.getenv('PASSWORD_RESET_OTP_MAX_ATTEMPTS', '5'))
PASSWORD_RESET_OTP_AGGREGATE_MAX_ATTEMPTS = int(os.getenv('PASSWORD_RESET_OTP_AGGREGATE_MAX_ATTEMPTS', '10'))
PASSWORD_RESET_OTP_LOCKOUT_SECONDS = int(os.getenv('PASSWORD_RESET_OTP_LOCKOUT_SECONDS', '1800'))  # 30-min lockout window
PASSWORD_RESET_OTP_MAX_RESENDS_PER_HOUR = int(os.getenv('PASSWORD_RESET_OTP_MAX_RESENDS_PER_HOUR', '5'))
PASSWORD_RESET_TOKEN_EXPIRY_SECONDS = int(os.getenv('PASSWORD_RESET_TOKEN_EXPIRY_SECONDS', '600'))  # 10 minutes

# ========================================================
# Testmail.app Integration Testing Configuration
# ========================================================
TESTMAIL_API_KEY = os.getenv('TESTMAIL_API_KEY', '')
TESTMAIL_NAMESPACE = os.getenv('TESTMAIL_NAMESPACE', '')
TESTMAIL_API_URL = os.getenv('TESTMAIL_API_URL', 'https://api.testmail.app/api/json')
RUN_TESTMAIL_INTEGRATION = os.getenv('RUN_TESTMAIL_INTEGRATION', '0').lower() in ('true', '1', 'yes')

