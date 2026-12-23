from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase, RequestFactory
from django.urls import reverse

from .access_control import (
    ADMIN, AUDITOR, OFFICER,
    APPROVER, HOLDER, VERIFIER,
)
from .role_registry import (
    ROLE_PERMISSIONS, setup_roles,
)
from .models import (
    CertificateAuthority,
    UserCertificate,
    CertificateRequest,
    CertificateRevocation,
    CertificateAuditLog,
    PKIPolicy,
)

MODELS = (
    CertificateAuthority,
    UserCertificate,
    CertificateRequest,
    CertificateRevocation,
    CertificateAuditLog,
    PKIPolicy,
)


class AdminAccessTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        setup_roles()
        User = get_user_model()
        cls.users = {}

        for index, role in enumerate(ROLE_PERMISSIONS):
            user = User.objects.create_user(
                username=f"admin_role_{index}",
                is_staff=True,
            )
            user.groups.add(
                Group.objects.get(name=role)
            )
            cls.users[role] = user

        cls.superuser = User.objects.create_superuser(
            username="admin_no_role",
            password="test-only-password",
        )

        cls.direct = User.objects.create_user(
            username="admin_direct_permission",
            is_staff=True,
        )

        cls.direct.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="pki",
                codename__startswith="view_",
            )
        )

    def url(self, model, action="changelist"):
        return reverse(
            f"admin:pki_{model._meta.model_name}_{action}"
        )

    def check_role(self, role):
        self.client.force_login(self.users[role])

        for model in MODELS:
            allowed = (
                model._meta.model_name
                in ROLE_PERMISSIONS[role]
            )

            with self.subTest(
                role=role,
                model=model.__name__,
            ):
                self.assertEqual(
                    self.client.get(
                        self.url(model)
                    ).status_code,
                    200 if allowed else 403,
                )

    def assert_registry_denied(self, user):
        self.client.force_login(user)

        for model in MODELS:
            self.assertEqual(
                self.client.get(
                    self.url(model)
                ).status_code, 403,
            )

    def test_administrator_access(self):
        self.check_role(ADMIN)

    def test_auditor_access(self):
        self.check_role(AUDITOR)

    def test_officer_access(self):
        self.check_role(OFFICER)

    def test_approver_access(self):
        self.check_role(APPROVER)

    def test_holder_denied(self):
        self.check_role(HOLDER)

    def test_verifier_denied(self):
        self.check_role(VERIFIER)

    def test_superuser_without_role_denied(self):
        self.assert_registry_denied(self.superuser)

    def test_direct_permission_denied(self):
        self.assert_registry_denied(self.direct)

    def test_conflicting_roles_denied(self):
        user = self.users[OFFICER]
        user.groups.add(
            Group.objects.get(name=APPROVER)
        )
        self.assert_registry_denied(user)

    def test_non_lab_denied(self):
        with self.settings(PKI_LAB_ONLY=False):
            self.assert_registry_denied(
                self.users[ADMIN]
            )

    def test_add_url_denied(self):
        self.client.force_login(self.users[ADMIN])

        for model in MODELS:
            self.assertEqual(
                self.client.get(
                    self.url(model, "add")
                ).status_code, 403,
            )

    def test_all_registry_models_read_only(self):
        request = RequestFactory().get("/admin/")

        for user in (
            *self.users.values(),
            self.superuser,
        ):
            request.user = user

            for model in MODELS:
                model_admin = admin.site._registry[model]

                self.assertFalse(
                    model_admin.has_add_permission(request)
                )
                self.assertFalse(
                    model_admin.has_change_permission(request)
                )
                self.assertFalse(
                    model_admin.has_delete_permission(request)
                )

    def test_denied_queryset_empty(self):
        request = RequestFactory().get("/admin/")
        request.user = self.users[HOLDER]

        for model in MODELS:
            model_admin = admin.site._registry[model]
            self.assertTrue(
                model_admin.get_queryset(
                    request
                ).query.is_empty()
            )

    def test_module_permission_matches_role(self):
        request = RequestFactory().get("/admin/")

        for role, user in self.users.items():
            request.user = user

            for model in MODELS:
                model_admin = admin.site._registry[model]

                self.assertEqual(
                    model_admin.has_module_permission(
                        request
                    ),
                    model._meta.model_name
                    in ROLE_PERMISSIONS[role],
                )
