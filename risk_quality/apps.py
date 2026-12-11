from django.apps import AppConfig


class RiskQualityConfig(AppConfig):
    name = 'risk_quality'
    verbose_name = 'Kualitas Manajemen Risiko'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        from .integration import install
        install()
