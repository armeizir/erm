from .pki_lab import *
from pathlib import Path

PKI_LAB_ONLY = True

PKI_LAB_ROOT = Path.home() / "PRISMA_PKI_LAB"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(
            PKI_LAB_ROOT / "pki_registry.sqlite3"
        ),
        "TEST": {"NAME": ":memory:"},
    }
}

MEDIA_ROOT = str(PKI_LAB_ROOT / "registry_media")
STATIC_ROOT = str(PKI_LAB_ROOT / "registry_static")

EMAIL_BACKEND = (
    "django.core.mail.backends.locmem.EmailBackend"
)

# Dedicated loopback-only PKI LAB.
ROOT_URLCONF = "riskproject.pki_lab_urls"

ALLOWED_HOSTS = [
    "127.0.0.1",
    "localhost",
    "testserver",
]

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
]

LOGIN_URL = "/admin/login/"

# HTTP loopback development only.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0

SESSION_COOKIE_NAME = "prisma_pki_lab_session"
CSRF_COOKIE_NAME = "prisma_pki_lab_csrf"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

DEBUG = False


# PKI LAB TEMPLATE ISOLATION V182D2
from copy import deepcopy
from pathlib import Path
import django.contrib.admin as django_admin
import django.contrib.auth as django_auth

TEMPLATES = deepcopy(TEMPLATES)

for engine in TEMPLATES:
    if engine["BACKEND"].endswith("DjangoTemplates"):

        engine["DIRS"] = [
            str(
                Path(django_admin.__file__).resolve().parent
                / "templates"
            ),
            str(
                Path(django_auth.__file__).resolve().parent
                / "templates"
            ),
            str(
                Path(__file__).resolve().parents[2]
                / "pki/templates"
            ),
        ]

        engine["APP_DIRS"] = False

        options = engine.setdefault("OPTIONS", {})

        options["loaders"] = [
            "django.template.loaders.filesystem.Loader",
        ]

        options["context_processors"] = [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]
