from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class CertificateAuthority(models.Model):

    class Kind(models.TextChoices):
        ROOT = "root", "Root CA"
        ISSUING = "issuing", "Issuing CA"

    name = models.CharField(max_length=255)
    kind = models.CharField(
        max_length=16,
        choices=Kind.choices,
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="issuing_authorities",
    )
    serial_number = models.CharField(max_length=128)
    fingerprint_sha256 = models.CharField(
        max_length=64,
        unique=True,
    )
    certificate_pem = models.TextField()
    algorithm = models.CharField(max_length=32)
    key_size = models.PositiveIntegerField()
    not_before = models.DateTimeField()
    not_after = models.DateTimeField()
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Certificate Authority"
        verbose_name_plural = "Certificate Authorities"
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()

        if self.not_before and self.not_after:
            if self.not_after <= self.not_before:
                raise ValidationError(
                    "Masa berlaku sertifikat tidak valid."
                )

        if self.kind == self.Kind.ROOT and self.parent_id:
            raise ValidationError(
                "Root CA tidak boleh memiliki parent."
            )

        if self.kind == self.Kind.ISSUING:
            if not self.parent_id:
                raise ValidationError(
                    "Issuing CA wajib memiliki parent."
                )

            if self.parent.kind != self.Kind.ROOT:
                raise ValidationError(
                    "Parent Issuing CA harus Root CA."
                )

    @property
    def status(self):
        now = timezone.now()

        if not self.enabled:
            return "disabled"

        if now < self.not_before:
            return "not_yet_valid"

        if now >= self.not_after:
            return "expired"

        if self.parent_id and self.parent.status != "active":
            return "issuer_unavailable"

        return "active"


class UserCertificate(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pki_certificates",
    )
    issuer = models.ForeignKey(
        CertificateAuthority,
        on_delete=models.PROTECT,
        related_name="user_certificates",
    )
    subject_name = models.CharField(max_length=512)
    serial_number = models.CharField(max_length=128)
    fingerprint_sha256 = models.CharField(
        max_length=64,
        unique=True,
    )
    certificate_pem = models.TextField()
    algorithm = models.CharField(max_length=32)
    key_size = models.PositiveIntegerField()
    not_before = models.DateTimeField()
    not_after = models.DateTimeField()
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "User Certificate"
        verbose_name_plural = "User Certificates"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["issuer", "serial_number"],
                name="pki_unique_issuer_serial",
            )
        ]

    def __str__(self):
        return self.subject_name

    def clean(self):
        super().clean()

        if self.issuer_id:
            if self.issuer.kind != CertificateAuthority.Kind.ISSUING:
                raise ValidationError(
                    "Sertifikat pengguna harus diterbitkan Issuing CA."
                )

        if self.not_before and self.not_after:
            if self.not_after <= self.not_before:
                raise ValidationError(
                    "Masa berlaku sertifikat tidak valid."
                )

    @property
    def status(self):
        now = timezone.now()

        if hasattr(self, "revocation"):
            return "revoked"

        if not self.enabled:
            return "disabled"

        if not self.user.is_active:
            return "user_inactive"

        if now < self.not_before:
            return "not_yet_valid"

        if now >= self.not_after:
            return "expired"

        if self.issuer.status != "active":
            return "issuer_unavailable"

        return "active"

    @property
    def days_remaining(self):
        return max(
            0,
            (self.not_after - timezone.now()).days,
        )


class CertificateRequest(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        ISSUED = "issued", "Issued"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pki_requests",
    )
    csr_pem = models.TextField(blank=True)
    purpose = models.CharField(
        max_length=255,
        default="Internal document signing",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="pki_reviewed_requests",
    )
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    certificate = models.OneToOneField(
        UserCertificate,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class CertificateRevocation(models.Model):

    certificate = models.OneToOneField(
        UserCertificate,
        on_delete=models.PROTECT,
        related_name="revocation",
    )
    reason = models.CharField(max_length=255)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    revoked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-revoked_at"]


class CertificateAuditLog(models.Model):

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    action = models.CharField(max_length=64)
    object_reference = models.CharField(max_length=255)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "PKI Audit Log"
        verbose_name_plural = "PKI Audit Logs"


class PKIPolicy(models.Model):

    name = models.CharField(
        max_length=100,
        unique=True,
    )
    user_key_size = models.PositiveIntegerField(default=3072)
    validity_days = models.PositiveIntegerField(default=365)
    renewal_warning_days = models.PositiveIntegerField(default=30)
    issuance_enabled = models.BooleanField(default=False)
    signing_enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "PKI Policy"
        verbose_name_plural = "PKI Policies"

    def __str__(self):
        return self.name
