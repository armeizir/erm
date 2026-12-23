from dataclasses import dataclass
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.exceptions import InvalidSignature


class CertificateValidationError(ValueError):
    pass


@dataclass(frozen=True)
class CertificateMetadata:
    subject: str
    issuer: str
    serial_number: str
    fingerprint_sha256: str
    algorithm: str
    key_size: int
    not_before: datetime
    not_after: datetime
    is_ca: bool
    path_length: int | None


def require(condition, message):
    if not condition:
        raise CertificateValidationError(message)


def extension(cert, extension_type):
    try:
        return cert.extensions.get_extension_for_class(
            extension_type
        ).value
    except x509.ExtensionNotFound as exc:
        raise CertificateValidationError(
            f"Missing extension: {extension_type.__name__}"
        ) from exc


def load_certificate(pem):
    if isinstance(pem, str):
        pem = pem.encode("ascii")

    require(
        isinstance(pem, bytes),
        "Certificate must be PEM bytes or text.",
    )

    require(
        len(pem) <= 65536,
        "Certificate exceeds size limit.",
    )

    require(
        pem.strip().startswith(
            b"-----BEGIN CERTIFICATE-----"
        )
        and pem.strip().endswith(
            b"-----END CERTIFICATE-----"
        )
        and pem.count(
            b"-----BEGIN CERTIFICATE-----"
        ) == 1
        and pem.count(
            b"-----END CERTIFICATE-----"
        ) == 1
        and b"PRIVATE KEY" not in pem,
        "Exactly one public certificate is required.",
    )

    try:
        return x509.load_pem_x509_certificate(pem)
    except ValueError as exc:
        raise CertificateValidationError(
            "Invalid PEM certificate."
        ) from exc


def inspect_certificate(cert):
    key = cert.public_key()

    require(
        isinstance(key, rsa.RSAPublicKey),
        "Only RSA certificates are supported.",
    )

    constraints = extension(
        cert, x509.BasicConstraints
    )

    return CertificateMetadata(
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
        serial_number=format(cert.serial_number, "X"),
        fingerprint_sha256=cert.fingerprint(
            hashes.SHA256()
        ).hex(),
        algorithm="RSA",
        key_size=key.key_size,
        not_before=cert.not_valid_before_utc,
        not_after=cert.not_valid_after_utc,
        is_ca=constraints.ca,
        path_length=constraints.path_length,
    )


def check_common(cert, now):
    meta = inspect_certificate(cert)

    require(
        cert.version == x509.Version.v3,
        "X.509 v3 is required.",
    )

    require(
        meta.not_before <= now < meta.not_after,
        "Certificate is not currently valid.",
    )

    require(
        isinstance(
            cert.signature_hash_algorithm,
            (hashes.SHA256, hashes.SHA384, hashes.SHA512),
        ),
        "Unsupported signature hash algorithm.",
    )

    require(
        cert.public_key().public_numbers().e == 65537,
        "Unsupported RSA public exponent.",
    )

    allowed_critical = (
        x509.BasicConstraints,
        x509.KeyUsage,
    )

    for item in cert.extensions:
        if item.critical:
            require(
                isinstance(item.value, allowed_critical),
                f"Unsupported critical extension: {item.oid}",
            )

    for ext_type in (
        x509.BasicConstraints,
        x509.KeyUsage,
    ):
        require(
            cert.extensions.get_extension_for_class(
                ext_type
            ).critical,
            f"{ext_type.__name__} must be critical.",
        )

    extension(cert, x509.SubjectKeyIdentifier)
    extension(cert, x509.AuthorityKeyIdentifier)

    return meta


def verify_issued_by(cert, issuer):
    require(
        cert.issuer == issuer.subject,
        "Issuer distinguished name mismatch.",
    )

    authority = extension(
        cert, x509.AuthorityKeyIdentifier
    )

    subject = extension(
        issuer, x509.SubjectKeyIdentifier
    )

    require(
        authority.key_identifier == subject.digest,
        "Authority key identifier mismatch.",
    )

    try:
        cert.verify_directly_issued_by(issuer)
    except (ValueError, InvalidSignature) as exc:
        raise CertificateValidationError(
            "Certificate signature verification failed."
        ) from exc


def check_ca(cert, now, minimum_path):
    meta = check_common(cert, now)

    require(meta.is_ca, "CA certificate required.")

    require(
        meta.key_size >= 4096,
        "CA RSA key must be at least 4096 bits.",
    )

    require(
        meta.path_length == minimum_path,
        "CA path length violates PRISMA policy.",
    )

    usage = extension(cert, x509.KeyUsage)

    require(
        usage.key_cert_sign and usage.crl_sign,
        "Invalid CA key usage.",
    )

    return meta


def validate_root(root, trusted_fingerprint, now=None):
    now = now or datetime.now(timezone.utc)

    meta = check_ca(root, now, 1)

    require(
        meta.fingerprint_sha256 ==
        trusted_fingerprint.lower(),
        "Root CA fingerprint is not trusted.",
    )

    require(
        root.subject == root.issuer,
        "Root CA must be self-issued.",
    )

    verify_issued_by(root, root)

    return meta


def validate_issuing(
    issuing, root, trusted_fingerprint, now=None
):
    now = now or datetime.now(timezone.utc)

    root_meta = validate_root(
        root, trusted_fingerprint, now
    )

    meta = check_ca(issuing, now, 0)

    verify_issued_by(issuing, root)

    require(
        root_meta.not_before <= meta.not_before
        and meta.not_after <= root_meta.not_after,
        "Issuing CA validity exceeds Root CA validity.",
    )

    return meta


def validate_user(
    cert, issuing, root, trusted_fingerprint, now=None
):
    now = now or datetime.now(timezone.utc)

    issuer_meta = validate_issuing(
        issuing, root, trusted_fingerprint, now
    )

    meta = check_common(cert, now)

    require(
        not meta.is_ca,
        "User certificate must not be a CA.",
    )

    require(
        meta.key_size >= 3072,
        "User RSA key must be at least 3072 bits.",
    )

    usage = extension(cert, x509.KeyUsage)

    require(
        usage.digital_signature
        and usage.content_commitment,
        "Document signing key usage is required.",
    )

    require(
        not usage.key_cert_sign
        and not usage.crl_sign,
        "User certificate cannot issue certificates.",
    )

    require(
        issuer_meta.not_before <= meta.not_before
        and meta.not_after <= issuer_meta.not_after,
        "User validity exceeds Issuing CA validity.",
    )

    verify_issued_by(cert, issuing)

    return meta
