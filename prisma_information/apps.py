from django.apps import AppConfig
class PrismaInformationConfig(AppConfig):
    default_auto_field='django.db.models.BigAutoField'
    name='prisma_information'
    verbose_name='Informasi PRISMA'
    def ready(self):
        from django.contrib.admin import autodiscover
        autodiscover()
        from .integration import install
        install()
