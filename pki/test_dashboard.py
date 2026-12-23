from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from .access_control import (
    ADMIN, AUDITOR, OFFICER,
    APPROVER, HOLDER, VERIFIER,
)
from .role_registry import setup_roles


class DashboardTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        setup_roles()
        User = get_user_model()
        cls.users = {}

        for index, role in enumerate((
            ADMIN, AUDITOR, OFFICER,
            APPROVER, HOLDER, VERIFIER,
        )):
            user = User.objects.create_user(
                username=f"dashboard_role_{index}",
                is_staff=role not in (
                    HOLDER, VERIFIER
                ),
            )
            user.groups.add(
                Group.objects.get(name=role)
            )
            cls.users[role] = user

        cls.normal = User.objects.create_user(
            username="dashboard_normal"
        )
        cls.staff = User.objects.create_user(
            username="dashboard_staff",
            is_staff=True,
        )
        cls.superuser = User.objects.create_superuser(
            username="dashboard_superuser",
            password="test-only-password",
        )

    def dashboard(self, user=None):
        if user is not None:
            self.client.force_login(user)
        return self.client.get(
            reverse("pki:dashboard")
        )

    def test_anonymous_redirect(self):
        self.assertEqual(
            self.dashboard().status_code, 302
        )

    def test_normal_user_denied(self):
        self.assertEqual(
            self.dashboard(self.normal).status_code,
            403,
        )

    def test_staff_without_role_denied(self):
        self.assertEqual(
            self.dashboard(self.staff).status_code,
            403,
        )

    def test_superuser_without_role_denied(self):
        self.assertEqual(
            self.dashboard(
                self.superuser
            ).status_code, 403,
        )

    def test_direct_permissions_denied(self):
        self.staff.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="pki",
                codename__startswith="view_",
            )
        )
        self.assertEqual(
            self.dashboard(self.staff).status_code,
            403,
        )

    def test_administrator_allowed(self):
        response = self.dashboard(self.users[ADMIN])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_registry"])
        self.assertTrue(response.context["can_audit"])
        self.assertTrue(response.context["can_policy"])

    def test_auditor_allowed(self):
        response = self.dashboard(self.users[AUDITOR])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_audit"])
        self.assertTrue(response.context["can_policy"])

    def test_officer_restricted(self):
        response = self.dashboard(self.users[OFFICER])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_registry"])
        self.assertFalse(response.context["can_audit"])
        self.assertFalse(response.context["can_policy"])
        self.assertNotContains(
            response, "Recent PKI Audit Logs"
        )

    def test_approver_restricted(self):
        response = self.dashboard(self.users[APPROVER])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_registry"])
        self.assertFalse(response.context["can_audit"])
        self.assertFalse(response.context["can_policy"])

    def test_holder_restricted(self):
        response = self.dashboard(self.users[HOLDER])
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_registry"])
        self.assertTrue(response.context["can_certificates"])
        self.assertEqual(response.context["authorities"], [])
        self.assertEqual(response.context["certificates"], [])
        self.assertEqual(response.context["audits"], [])
        self.assertIsNone(response.context["policy"])

    def test_verifier_restricted(self):
        response = self.dashboard(self.users[VERIFIER])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_verify"])
        self.assertFalse(response.context["can_registry"])
        self.assertFalse(response.context["can_certificates"])
        self.assertNotContains(
            response, "User Certificate Registry"
        )

    def test_conflicting_roles_denied(self):
        user = self.users[OFFICER]
        user.groups.add(
            Group.objects.get(name=APPROVER)
        )
        self.assertEqual(
            self.dashboard(user).status_code, 403
        )

    def test_dashboard_post_rejected(self):
        self.client.force_login(self.users[ADMIN])
        self.assertEqual(
            self.client.post(
                reverse("pki:dashboard")
            ).status_code, 405,
        )

    def test_dashboard_not_cached(self):
        response = self.dashboard(self.users[ADMIN])
        self.assertIn(
            "no-store", response["Cache-Control"]
        )

    def test_empty_registry_counts(self):
        response = self.dashboard(self.users[ADMIN])
        self.assertEqual(response.context["total"], 0)
        self.assertTrue(
            all(
                value == 0
                for value in response.context[
                    "counts"
                ].values()
            )
        )

    def test_non_lab_access_denied(self):
        with self.settings(PKI_LAB_ONLY=False):
            self.assertEqual(
                self.dashboard(
                    self.users[ADMIN]
                ).status_code, 403,
            )
