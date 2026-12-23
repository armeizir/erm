from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings

from .models import (
    CertificateRequest,
    PKIPolicy,
)

from .secure_admin import (
    pki_admin_site,
    REGISTRY_MODELS,
)

from .role_registry import setup_roles

from .access_control import (
    ADMIN,
    OFFICER,
    APPROVER,
    AUDITOR,
    HOLDER,
    VERIFIER,
)


class FastTrackSecurityTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        setup_roles()

        User = get_user_model()

        cls.users = {}

        for index, role in enumerate((
            ADMIN, OFFICER, APPROVER,
            AUDITOR, HOLDER, VERIFIER
        )):
            user = User.objects.create_user(
                username=f"ft021_{index}",
                password="FT021-test-only-password",
                is_staff=role not in (HOLDER, VERIFIER),
                is_superuser=role == ADMIN,
            )

            user.groups.add(Group.objects.get(name=role))
            cls.users[role] = user

        cls.policy = PKIPolicy.objects.create(
            name="FT021 Security Policy",
            issuance_enabled=False,
            signing_enabled=False,
        )

        cls.request_obj = CertificateRequest.objects.create(
            user=cls.users[HOLDER],
            csr_pem="TEST-ONLY",
        )

    def login(self, role):
        self.client.force_login(self.users[role])

    def test_registry_allowlist(self):
        self.assertEqual(
            set(pki_admin_site._registry),
            set(REGISTRY_MODELS),
        )
        self.assertEqual(len(pki_admin_site._registry), 6)

    def test_user_admin_hidden(self):
        self.login(ADMIN)
        self.assertEqual(
            self.client.get("/admin/auth/user/").status_code,
            404,
        )

    def test_group_admin_hidden(self):
        self.login(ADMIN)
        self.assertEqual(
            self.client.get("/admin/auth/group/").status_code,
            404,
        )

    def test_non_pki_apps_hidden(self):
        self.login(ADMIN)
        for app in ("risk", "masterdata", "smt", "km"):
            with self.subTest(app=app):
                self.assertEqual(
                    self.client.get(f"/admin/{app}/").status_code,
                    404,
                )

    def test_privilege_escalation_blocked(self):
        self.login(ADMIN)
        user = self.users[OFFICER]

        response = self.client.post(
            f"/admin/auth/user/{user.pk}/change/",
            {"is_superuser": "on"},
        )

        self.assertEqual(response.status_code, 404)

        user.refresh_from_db()
        self.assertFalse(user.is_superuser)

    def test_admin_policy_detail_readable(self):
        self.login(ADMIN)
        self.assertEqual(
            self.client.get(
                f"/admin/pki/pkipolicy/{self.policy.pk}/change/"
            ).status_code,
            200,
        )

    def test_policy_role_restriction(self):
        for role in (OFFICER, APPROVER):
            self.login(role)
            self.assertEqual(
                self.client.get(
                    "/admin/pki/pkipolicy/"
                ).status_code,
                403,
            )

    def test_policy_write_blocked(self):
        self.login(ADMIN)

        response = self.client.post(
            f"/admin/pki/pkipolicy/{self.policy.pk}/change/",
            {
                "issuance_enabled": "on",
                "signing_enabled": "on",
            },
        )

        self.assertEqual(response.status_code, 403)

        self.policy.refresh_from_db()
        self.assertFalse(self.policy.issuance_enabled)
        self.assertFalse(self.policy.signing_enabled)

    def test_policy_delete_blocked(self):
        self.login(ADMIN)

        response = self.client.post(
            f"/admin/pki/pkipolicy/{self.policy.pk}/delete/",
            {"post": "yes"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            PKIPolicy.objects.filter(pk=self.policy.pk).exists()
        )

    def test_request_registry_readable(self):
        for role in (ADMIN, OFFICER, APPROVER, AUDITOR):
            self.login(role)
            self.assertEqual(
                self.client.get(
                    "/admin/pki/certificaterequest/"
                ).status_code,
                200,
            )

    def test_nonstaff_registry_blocked(self):
        for role in (HOLDER, VERIFIER):
            self.login(role)
            self.assertEqual(
                self.client.get(
                    "/admin/pki/certificaterequest/"
                ).status_code,
                302,
            )

    def test_conflicting_roles_blocked(self):
        user = self.users[OFFICER]
        user.groups.add(Group.objects.get(name=APPROVER))

        self.login(OFFICER)

        self.assertEqual(
            self.client.get("/admin/").status_code,
            403,
        )

    def test_revoked_role_blocked(self):
        self.login(OFFICER)
        self.users[OFFICER].groups.clear()

        self.assertEqual(
            self.client.get(
                "/admin/pki/certificaterequest/"
            ).status_code,
            403,
        )

    @override_settings(PKI_LAB_ONLY=False)
    def test_non_lab_admin_forbidden(self):
        self.login(ADMIN)

        for url in (
            "/admin/",
            "/admin/login/",
            "/admin/pki/certificaterequest/",
            "/admin/pki/pkipolicy/",
        ):
            with self.subTest(url=url):
                self.assertEqual(
                    self.client.get(url).status_code,
                    403,
                )
