from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import (
    BaseCommand, CommandError,
)
from django.db import transaction

from pki.models import (
    CertificateAuthority,
    UserCertificate,
    CertificateAuditLog,
    PKIPolicy,
)

from pki.certificate_import import (
    import_authority,
    import_user_certificate,
)

from pki.certificate_validation import (
    load_certificate,
    CertificateValidationError,
)

from cryptography.x509.oid import NameOID


ACTORS = [
    ("01", "Penyusun 1"),
    ("02", "Penyusun 2"),
    ("03", "Verifikator 1"),
    ("04", "Verifikator 2"),
    ("05", "Pengesah"),
]


class Command(BaseCommand):

    help = "Import public PKI LAB certificates only."

    def add_arguments(self, parser):
        parser.add_argument(
            "--root-fingerprint",
            required=True,
        )

    @transaction.atomic
    def handle(self, *args, **options):

        if not getattr(
            settings, "PKI_LAB_ONLY", False
        ):
            raise CommandError("LAB settings required.")

        lab = settings.PKI_LAB_ROOT

        pin = options[
            "root_fingerprint"
        ].strip().lower()

        if len(pin) != 64:
            raise CommandError(
                "Invalid root fingerprint."
            )

        try:
            int(pin, 16)
        except ValueError:
            raise CommandError(
                "Invalid root fingerprint."
            )

        root, created = import_authority(
            (lab / "root/root.cert.pem").read_bytes(),
            CertificateAuthority.Kind.ROOT,
            pin,
        )

        self.stdout.write(
            f"ROOT CA: {'CREATED' if created else 'EXISTS'}"
        )

        issuer, created = import_authority(
            (
                lab / "issuing/issuing.cert.pem"
            ).read_bytes(),
            CertificateAuthority.Kind.ISSUING,
            pin,
            parent=root,
        )

        self.stdout.write(
            f"ISSUING CA: {'CREATED' if created else 'EXISTS'}"
        )

        User = get_user_model()

        for code, role in ACTORS:

            pem = (
                lab / "users" / code / "user.cert.pem"
            ).read_bytes()

            cert = load_certificate(pem)

            names = cert.subject.get_attributes_for_oid(
                NameOID.COMMON_NAME
            )

            expected_name = f"PRISMA Test {role}"

            if (
                len(names) != 1
                or names[0].value != expected_name
            ):
                raise CommandError(
                    f"LAB identity mismatch: {code}"
                )

            username = f"pki_lab_{code}"

            user, new_user = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": "PKI LAB",
                    "last_name": role,
                    "is_active": True,
                    "is_staff": False,
                    "is_superuser": False,
                },
            )

            if new_user:
                user.set_unusable_password()
                user.save(
                    update_fields=["password"]
                )

            if (
                user.is_staff
                or user.is_superuser
                or user.has_usable_password()
                or user.first_name != "PKI LAB"
                or user.last_name != role
                or user.groups.exists()
                or user.user_permissions.exists()
            ):
                raise CommandError(
                    f"Unsafe LAB account: {username}"
                )

            obj, created = import_user_certificate(
                pem,
                user,
                issuer,
                pin,
            )

            self.stdout.write(
                f"{username}: "
                f"{'CREATED' if created else 'EXISTS'}"
                f" | {obj.status}"
            )

        policy, _ = PKIPolicy.objects.get_or_create(
            name="PRISMA LAB Policy",
            defaults={
                "user_key_size": 3072,
                "validity_days": 365,
                "renewal_warning_days": 30,
                "issuance_enabled": False,
                "signing_enabled": False,
            },
        )

        if (
            policy.issuance_enabled
            or policy.signing_enabled
        ):
            raise CommandError(
                "LAB issuance and signing must be disabled."
            )

        self.stdout.write(
            f"CA COUNT: {CertificateAuthority.objects.count()}"
        )

        self.stdout.write(
            f"USER CERT COUNT: {UserCertificate.objects.count()}"
        )

        self.stdout.write(
            f"AUDIT COUNT: {CertificateAuditLog.objects.count()}"
        )

        self.stdout.write(
            self.style.SUCCESS("PKI LAB IMPORT: PASS")
        )
