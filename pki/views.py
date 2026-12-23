from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from .access_control import (
    ADMIN, AUDITOR, HOLDER, VERIFIER,
    ROLES, REGISTRY_ROLES,
    require_roles,
    require_separation_of_duties,
)
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import (
    CertificateAuthority,
    UserCertificate,
    CertificateAuditLog,
    PKIPolicy,
)


@never_cache
@require_GET
@login_required(login_url="pki:login")
def dashboard(request):

    if not getattr(settings, "PKI_LAB_ONLY", False):
        raise PermissionDenied

    # PKI_DASHBOARD_RBAC_E3B

    roles = require_roles(request.user, *ROLES)
    require_separation_of_duties(roles)

    can_registry = bool(
        roles.intersection(REGISTRY_ROLES)
    )

    if can_registry and not request.user.is_staff:
        raise PermissionDenied

    # PKI_E3D1_SESSION_SECURITY
    if request.session.get("pki_dedicated_login"):
        request.session.set_expiry(1800)

    can_audit = bool(
        roles.intersection({ADMIN, AUDITOR})
    )
    can_policy = can_audit
    can_certificates = can_registry or HOLDER in roles
    can_verify = VERIFIER in roles

    now = timezone.now()

    authorities = (
        list(
            CertificateAuthority.objects
            .select_related("parent").all()
        )
        if can_registry else []
    )

    certificates = []

    if can_certificates:
        queryset = UserCertificate.objects.select_related(
            "user", "issuer", "issuer__parent",
            "revocation",
        )

        if not can_registry:
            queryset = queryset.filter(
                user_id=request.user.pk
            )

        certificates = list(queryset)

    policy = (
        PKIPolicy.objects.filter(
            name="PRISMA LAB Policy"
        ).first()
        if can_policy else None
    )

    warning_days = (
        policy.renewal_warning_days
        if policy else 30
    )

    warning_until = now + timedelta(
        days=warning_days
    )

    counts = {
        "active": 0,
        "expiring": 0,
        "expired": 0,
        "revoked": 0,
        "other": 0,
    }

    for cert in certificates:

        status = cert.status

        if status == "active":
            counts["active"] += 1

            if cert.not_after <= warning_until:
                counts["expiring"] += 1

        elif status in ("expired", "revoked"):
            counts[status] += 1

        else:
            counts["other"] += 1

    audits = (
        CertificateAuditLog.objects
        .select_related("actor")
        .order_by("-created_at")[:20]
        if can_audit else []
    )

    context = {
        "roles": sorted(roles),
        "can_registry": can_registry,
        "can_certificates": can_certificates,
        "can_audit": can_audit,
        "can_policy": can_policy,
        "can_verify": can_verify,
        "authorities": authorities,
        "certificates": certificates,
        "counts": counts,
        "total": len(certificates),
        "policy": policy,
        "warning_days": warning_days,
        "audits": audits,
        "generated_at": now,
    }

    return render(
        request,
        "pki/dashboard.html",
        context,
    )
