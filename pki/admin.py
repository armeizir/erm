from django.contrib import admin

from .models import (
    CertificateAuthority,
    UserCertificate,
    CertificateRequest,
    CertificateRevocation,
    CertificateAuditLog,
    PKIPolicy,
)


from .access_control import (
    OFFICER, APPROVER, user_roles,
)
from .role_registry import ROLE_PERMISSIONS


class RegistryAdmin(admin.ModelAdmin):

    # PKI_ADMIN_ACCESS_E3C

    def _role_can_view(self, request):
        user = request.user

        if not user.is_authenticated:
            return False

        if not user.is_active or not user.is_staff:
            return False

        roles = user_roles(user)

        if OFFICER in roles and APPROVER in roles:
            return False

        return any(
            self.opts.model_name
            in ROLE_PERMISSIONS.get(role, ())
            for role in roles
        )

    def has_module_permission(self, request):
        return self._role_can_view(request)

    def has_view_permission(self, request, obj=None):
        return self._role_can_view(request)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)

        if not self._role_can_view(request):
            return queryset.none()

        return queryset

    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CertificateAuthority)
class CertificateAuthorityAdmin(RegistryAdmin):
    list_display = (
        "name", "kind", "algorithm",
        "key_size", "not_after", "status",
    )
    list_filter = ("kind", "enabled", "algorithm")
    search_fields = (
        "name", "serial_number",
        "fingerprint_sha256",
    )


@admin.register(UserCertificate)
class UserCertificateAdmin(RegistryAdmin):
    list_display = (
        "user", "subject_name", "issuer",
        "not_after", "days_remaining", "status",
    )
    list_filter = ("issuer", "enabled", "algorithm")
    search_fields = (
        "subject_name", "serial_number",
        "fingerprint_sha256",
    )
    list_select_related = ("user", "issuer")


@admin.register(CertificateRequest)
class CertificateRequestAdmin(RegistryAdmin):
    list_display = (
        "user", "purpose", "status", "created_at",
    )
    list_filter = ("status",)


@admin.register(CertificateRevocation)
class CertificateRevocationAdmin(RegistryAdmin):
    list_display = (
        "certificate", "reason",
        "revoked_by", "revoked_at",
    )


@admin.register(CertificateAuditLog)
class CertificateAuditLogAdmin(RegistryAdmin):
    list_display = (
        "created_at", "actor",
        "action", "object_reference",
    )
    list_filter = ("action",)
    search_fields = ("object_reference",)


@admin.register(PKIPolicy)
class PKIPolicyAdmin(RegistryAdmin):
    list_display = (
        "name", "user_key_size", "validity_days",
        "issuance_enabled", "signing_enabled",
    )
