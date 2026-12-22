from django.apps import AppConfig

class SMTConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "smt"
    verbose_name = "SMT (Sistem Manajemen Terintegrasi)"

    def ready(self):
        # Register login-proof receiver in every web worker before login requests.
        from . import electronic_auth, checks  # noqa: F401
