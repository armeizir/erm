from django.core.management.base import BaseCommand
from pki.role_registry import setup_roles


class Command(BaseCommand):
    help = "Initialize read-only PKI LAB role registry"

    def handle(self, *args, **options):
        result = setup_roles()

        for role, count in result.items():
            self.stdout.write(
                f"{role}: {count} permissions"
            )

        self.stdout.write(
            self.style.SUCCESS("PKI ROLE REGISTRY: PASS")
        )
