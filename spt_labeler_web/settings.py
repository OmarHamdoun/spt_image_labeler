"""
Django settings for spt_labeler_web project (updated for production/static/error pages).
"""

from pathlib import Path
import os

# ----------------------------
# Paths
# ----------------------------
BASE_DIR = Path(__file__).resolve().parent.parent

<<<<<<< HEAD
# ----------------------------
# Security / Debug
# ----------------------------
DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure_dev-key-change-me"
)
=======
# Security
SECRET_KEY = "django-insecure-h_35np0&#c(fmdt)j12pmf3d3_$$)fro)$78g%lfm-32uq@md7"
DEBUG = True
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '18.215.26.182']
>>>>>>> b2cca892b91118c6dfa425319f1c88c441677fe6

ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "18.215.26.182",  # your server IP
]

# ----------------------------
# Installed apps
# ----------------------------
INSTALLED_APPS = [
    # Django core apps
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    # Third-party
    "django_extensions",

    # Local
    "labeler",
]

# ----------------------------
# Middleware
# ----------------------------
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",

    # Serve static files in prod with WhiteNoise
    "whitenoise.middleware.WhiteNoiseMiddleware",

    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "spt_labeler_web.urls"

# ----------------------------
# Templates
# ----------------------------
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [
            BASE_DIR / "templates",
            BASE_DIR / "labeler" / "templates",
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "spt_labeler_web.wsgi.application"

# ----------------------------
# Database
# ----------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# ----------------------------
# Password validation
# ----------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ----------------------------
# I18N
# ----------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ----------------------------
# Static / Media
# ----------------------------
#STATIC_URL = "/static/"
# Where collectstatic will put files
#STATIC_ROOT = BASE_DIR / "staticfiles"
# Your app-level static sources (optional)
#STATICFILES_DIRS = [BASE_DIR / "labeler" / "static"]
STATIC_URL = '/static/'
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'labeler/static')]
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')  # <-- add this

# WhiteNoise storage (hashed + compressed)
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# ----------------------------
# Upload limits
# ----------------------------
DATA_UPLOAD_MAX_MEMORY_SIZE = 500 * 1024 * 1024  # 500MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 550 * 1024 * 1024  # 550MB

# ----------------------------
# Auth redirects
# ----------------------------
LOGIN_URL = "labeler:login"
LOGIN_REDIRECT_URL = "labeler:project_list"
LOGOUT_REDIRECT_URL = "labeler:home"

# ----------------------------
# Defaults
# ----------------------------
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
