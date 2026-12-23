from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .access_control import (
    ADMIN, OFFICER, APPROVER,
    HOLDER, AUDITOR, VERIFIER,
)

REGISTRY = (
    "certificateauthority",
    "usercertificate",
    "certificaterequest",
    "certificaterevocation",
    "certificateauditlog",
    "pkipolicy",
)

OPERATIONAL = REGISTRY[:3]

ROLE_PERMISSIONS = {
    ADMIN: REGISTRY,
    OFFICER: OPERATIONAL,
    APPROVER: OPERATIONAL,
    HOLDER: (),
    AUDITOR: REGISTRY,
    VERIFIER: (),
}


@transaction.atomic
def setup_roles():
    if not getattr(settings, "PKI_LAB_ONLY", False):
        raise PermissionDenied("PKI LAB only.")

    result = {}

    for role, models in ROLE_PERMISSIONS.items():
        codes = {"view_" + model for model in models}

        permissions = list(
            Permission.objects.filter(
                content_type__app_label="pki",
                codename__in=codes,
            )
        )

        if {p.codename for p in permissions} != codes:
            raise ValidationError(
                f"Missing PKI permissions for {role}"
            )

        group, created = Group.objects.get_or_create(
            name=role
        )

        expected = {p.pk for p in permissions}
        actual = set(
            group.permissions.values_list("pk", flat=True)
        )

        if not created and actual != expected:
            raise ValidationError(
                f"Existing permission conflict: {role}"
            )

        if created:
            group.permissions.set(permissions)

        result[role] = len(permissions)

    return result
