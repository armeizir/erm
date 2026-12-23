from django.db import transaction
from django.conf import settings

from cryptography.hazmat.primitives import serialization

from .models import (
    CertificateAuthority,
    UserCertificate,
    CertificateAuditLog,
)

from .certificate_validation import (
    CertificateValidationError,
    load_certificate,
    validate_root,
    validate_issuing,
    validate_user,
)


def require_lab():
    if not getattr(settings, "PKI_LAB_ONLY", False):
        raise CertificateValidationError(
            "Certificate import is restricted to PKI LAB."
        )


def canonical_pem(cert):
    return cert.public_bytes(
        serialization.Encoding.PEM
    ).decode("ascii")


def certificate_fields(cert, meta):
    return {
        "serial_number": meta.serial_number,
        "fingerprint_sha256": meta.fingerprint_sha256,
        "certificate_pem": canonical_pem(cert),
        "algorithm": meta.algorithm,
        "key_size": meta.key_size,
        "not_before": meta.not_before,
        "not_after": meta.not_after,
    }


def assert_unchanged(obj, expected):
    for field, value in expected.items():
        if getattr(obj, field) != value:
            raise CertificateValidationError(
                f"Registry conflict: {field}"
            )


def audit_import(obj, action, actor=None):
    CertificateAuditLog.objects.create(
        actor=actor,
        action=action,
        object_reference=(
            f"{obj._meta.label}:{obj.pk}"
        ),
        detail={
            "fingerprint_sha256":
                obj.fingerprint_sha256,
            "serial_number": obj.serial_number,
            "environment": "LAB",
        },
    )


@transaction.atomic
def import_authority(
    pem,
    kind,
    trusted_fingerprint,
    parent=None,
    actor=None,
):
    require_lab()

    cert = load_certificate(pem)

    if kind == CertificateAuthority.Kind.ROOT:

        if parent is not None:
            raise CertificateValidationError(
                "Root CA cannot have a parent."
            )

        meta = validate_root(
            cert, trusted_fingerprint
        )

    elif kind == CertificateAuthority.Kind.ISSUING:

        if (
            parent is None
            or parent.kind
            != CertificateAuthority.Kind.ROOT
        ):
            raise CertificateValidationError(
                "Root CA parent is required."
            )

        root = load_certificate(
            parent.certificate_pem
        )

        meta = validate_issuing(
            cert, root, trusted_fingerprint
        )

    else:
        raise CertificateValidationError(
            "Unsupported authority type."
        )

    expected = {
        **certificate_fields(cert, meta),
        "name": meta.subject,
        "kind": kind,
        "parent": parent,
    }

    existing = (
        CertificateAuthority.objects
        .select_for_update()
        .filter(
            fingerprint_sha256=
                meta.fingerprint_sha256
        )
        .first()
    )

    if existing:
        assert_unchanged(existing, expected)
        return existing, False

    obj = CertificateAuthority(
        **expected,
        enabled=True,
    )

    obj.full_clean()
    obj.save()

    audit_import(
        obj, "authority_imported", actor
    )

    return obj, True


@transaction.atomic
def import_user_certificate(
    pem,
    user,
    issuer,
    trusted_fingerprint,
    actor=None,
):
    require_lab()

    if not user.is_active:
        raise CertificateValidationError(
            "User account is inactive."
        )

    if (
        issuer.kind
        != CertificateAuthority.Kind.ISSUING
        or not issuer.parent_id
    ):
        raise CertificateValidationError(
            "Valid Issuing CA is required."
        )

    if issuer.status != "active":
        raise CertificateValidationError(
            "Issuing CA is unavailable."
        )

    cert = load_certificate(pem)

    issuing_cert = load_certificate(
        issuer.certificate_pem
    )

    root_cert = load_certificate(
        issuer.parent.certificate_pem
    )

    meta = validate_user(
        cert,
        issuing_cert,
        root_cert,
        trusted_fingerprint,
    )

    expected = {
        **certificate_fields(cert, meta),
        "subject_name": meta.subject,
        "issuer": issuer,
        "user": user,
    }

    existing = (
        UserCertificate.objects
        .select_for_update()
        .filter(
            fingerprint_sha256=
                meta.fingerprint_sha256
        )
        .first()
    )

    if existing:
        assert_unchanged(existing, expected)
        return existing, False

    obj = UserCertificate(
        **expected,
        enabled=True,
    )

    obj.full_clean()
    obj.save()

    audit_import(
        obj, "user_certificate_imported", actor
    )

    return obj, True
