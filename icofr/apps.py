from django.apps import AppConfig


class ICoFRConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "icofr"
    verbose_name = "SPIN — Sistem Pengendalian Intern"

    def ready(self):
        # Ensure all existing risk and SPIN admins have completed registration.
        from django.contrib.admin import autodiscover
        autodiscover()
        from .risk_link_admin import install
        install()
