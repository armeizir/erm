from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings

from .role_registry import ROLE_PERMISSIONS, setup_roles
from .access_control import (
    ADMIN, OFFICER, APPROVER,
    HOLDER, AUDITOR, VERIFIER,
)


@override_settings(PKI_LAB_ONLY=True)
class RoleRegistryTests(TestCase):

    def test_create_six_roles(self):
        setup_roles()
        self.assertEqual(
            Group.objects.filter(
                name__in=ROLE_PERMISSIONS
            ).count(), 6
        )

    def test_admin_permissions(self):
        setup_roles()
        self.assertEqual(
            Group.objects.get(name=ADMIN)
            .permissions.count(), 6
        )

    def test_operational_permissions(self):
        setup_roles()
        for role in (OFFICER, APPROVER):
            self.assertEqual(
                Group.objects.get(name=role)
                .permissions.count(), 3
            )

    def test_auditor_permissions(self):
        setup_roles()
        self.assertEqual(
            Group.objects.get(name=AUDITOR)
            .permissions.count(), 6
        )

    def test_holder_verifier_no_global_access(self):
        setup_roles()
        for role in (HOLDER, VERIFIER):
            self.assertFalse(
                Group.objects.get(name=role)
                .permissions.exists()
            )

    def test_read_only_permissions(self):
        setup_roles()
        for role, models in ROLE_PERMISSIONS.items():
            group = Group.objects.get(name=role)
            actual = set(
                group.permissions.values_list(
                    "content_type__app_label",
                    "codename",
                )
            )
            expected = {
                ("pki", "view_" + m) for m in models
            }
            self.assertEqual(actual, expected)

    def test_idempotent_preserves_membership(self):
        setup_roles()
        user = User.objects.create_user(
            username="pki_registry_test"
        )
        group = Group.objects.get(name=HOLDER)
        user.groups.add(group)

        first = setup_roles()
        second = setup_roles()

        self.assertEqual(first, second)
        self.assertTrue(
            user.groups.filter(name=HOLDER).exists()
        )

    def test_conflict_rolls_back(self):
        group = Group.objects.create(name=AUDITOR)

        with self.assertRaises(ValidationError):
            setup_roles()

        self.assertFalse(
            Group.objects.filter(name=ADMIN).exists()
        )
        self.assertTrue(
            Group.objects.filter(pk=group.pk).exists()
        )

    @override_settings(PKI_LAB_ONLY=False)
    def test_non_lab_denied(self):
        with self.assertRaises(PermissionDenied):
            setup_roles()
