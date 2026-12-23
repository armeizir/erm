from django.conf import settings
from django.contrib import admin
from django.core.exceptions import PermissionDenied

from .models import (
    CertificateAuthority,
    UserCertificate,
    CertificateRequest,
    CertificateRevocation,
    CertificateAuditLog,
    PKIPolicy,
)

from .access_control import (
    REGISTRY_ROLES,
    user_roles,
    require_separation_of_duties,
)

REGISTRY_MODELS = (
    CertificateAuthority,
    UserCertificate,
    CertificateRequest,
    CertificateRevocation,
    CertificateAuditLog,
    PKIPolicy,
)


class PKIAdminSite(admin.AdminSite):
    site_header = "PRISMA PKI"
    site_title = "PRISMA Certificate Registry"
    index_title = "Certificate Management"
    site_url = "/pki/"
    enable_nav_sidebar = False

    def has_permission(self, request):
        if not getattr(settings, "PKI_LAB_ONLY", False):
            raise PermissionDenied(
                "PKI access outside laboratory is prohibited."
            )
        return super().has_permission(request)

    def index(self, request, extra_context=None):
        roles = user_roles(request.user)

        if not roles.intersection(REGISTRY_ROLES):
            raise PermissionDenied

        require_separation_of_duties(roles)

        return super().index(request, extra_context)


pki_admin_site = PKIAdminSite(name="admin")

for model in REGISTRY_MODELS:
    original = admin.site._registry[model]
    pki_admin_site.register(model, type(original))

assert set(pki_admin_site._registry) == set(REGISTRY_MODELS)
