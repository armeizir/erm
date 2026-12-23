from .test import *

INSTALLED_APPS = [
    *INSTALLED_APPS,
    "pki.apps.PkiConfig",
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
        "TEST": {"NAME": ":memory:"},
    }
}

EMAIL_BACKEND = (
    "django.core.mail.backends.locmem.EmailBackend"
)
