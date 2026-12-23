from django.conf import settings
from django.core.exceptions import PermissionDenied


ADMIN = "PKI Administrator"
OFFICER = "PKI Certificate Officer"
APPROVER = "PKI Certificate Approver"
HOLDER = "PKI Certificate Holder"
AUDITOR = "PKI Auditor"
VERIFIER = "PKI Document Verifier"

ROLES = frozenset({
    ADMIN, OFFICER, APPROVER,
    HOLDER, AUDITOR, VERIFIER,
})

REGISTRY_ROLES = frozenset({
    ADMIN, OFFICER, APPROVER, AUDITOR,
})


def user_roles(user):
    if not getattr(settings, "PKI_LAB_ONLY", False):
        return frozenset()

    if not user.is_authenticated or not user.is_active:
        return frozenset()

    return frozenset(
        user.groups.filter(name__in=ROLES)
        .values_list("name", flat=True)
    )


def require_roles(user, *allowed):
    roles = user_roles(user)

    if not roles.intersection(allowed):
        raise PermissionDenied("PKI access denied.")

    return roles


def require_separation_of_duties(roles):
    if OFFICER in roles and APPROVER in roles:
        raise PermissionDenied(
            "Conflicting PKI roles."
        )


def require_registry_access(user):
    require_roles(user, *REGISTRY_ROLES)


def require_certificate_access(user, certificate):
    roles = require_roles(
        user, *REGISTRY_ROLES, HOLDER
    )

    if roles.intersection(REGISTRY_ROLES):
        return

    if certificate.user_id != user.pk:
        raise PermissionDenied(
            "Certificate ownership mismatch."
        )


def require_request_review(user, certificate_request):
    roles = require_roles(user, OFFICER)
    require_separation_of_duties(roles)

    if certificate_request.user_id == user.pk:
        raise PermissionDenied(
            "Self-review is prohibited."
        )


def require_request_approval(user, certificate_request):
    roles = require_roles(user, APPROVER)
    require_separation_of_duties(roles)

    if certificate_request.user_id == user.pk:
        raise PermissionDenied(
            "Self-approval is prohibited."
        )

    if certificate_request.reviewed_by_id == user.pk:
        raise PermissionDenied(
            "Reviewer cannot approve the same request."
        )


def require_audit_access(user):
    require_roles(user, ADMIN, AUDITOR)


def require_policy_access(user):
    require_roles(user, ADMIN)


def require_document_verification(user):
    require_roles(user, VERIFIER)
