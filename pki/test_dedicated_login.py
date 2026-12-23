from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, Client
from django.urls import reverse

from .access_control import (
    ADMIN, OFFICER, APPROVER,
    HOLDER, AUDITOR, VERIFIER,
)
from .role_registry import setup_roles


class DedicatedLoginTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        setup_roles()

        User = get_user_model()
        cls.password = "Local-Test-Only!2026"
        cls.users = {}

        for index, role in enumerate((
            ADMIN, OFFICER, APPROVER,
            HOLDER, AUDITOR, VERIFIER,
        )):
            user = User.objects.create_user(
                username=f"pki_e3d1_{index}",
                password=cls.password,
                is_staff=role not in (HOLDER, VERIFIER),
            )

            user.groups.add(Group.objects.get(name=role))
            cls.users[role] = user

        cls.normal = User.objects.create_user(
            username="pki_e3d1_normal",
            password=cls.password,
        )

        cls.superuser = User.objects.create_superuser(
            username="pki_e3d1_superuser",
            password=cls.password,
        )

    def login(self, user, **extra):
        return self.client.post(
            reverse("pki:login"),
            {
                "username": user.get_username(),
                "password": self.password,
                **extra,
            },
        )

    def test_login_page(self):
        response = self.client.get(reverse("pki:login"))

        self.assertContains(response, "Certificate Management")
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertIn("no-store", response["Cache-Control"])

    def test_anonymous_redirect(self):
        response = self.client.get(reverse("pki:dashboard"))

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response.url.startswith(reverse("pki:login"))
        )

    def test_all_six_roles(self):
        for role, user in self.users.items():
            with self.subTest(role=role):
                self.client.logout()

                response = self.login(user)

                self.assertRedirects(
                    response,
                    reverse("pki:dashboard"),
                )

    def test_holder_non_staff(self):
        user = self.users[HOLDER]

        self.assertFalse(user.is_staff)
        self.assertEqual(self.login(user).status_code, 302)

    def test_verifier_non_staff(self):
        user = self.users[VERIFIER]

        self.assertFalse(user.is_staff)
        self.assertEqual(self.login(user).status_code, 302)

    def test_user_without_role(self):
        self.assertEqual(self.login(self.normal).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_superuser_without_role(self):
        self.assertEqual(
            self.login(self.superuser).status_code, 200
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_inactive_user(self):
        user = self.users[HOLDER]
        user.is_active = False
        user.save(update_fields=["is_active"])

        self.assertEqual(self.login(user).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_registry_role_requires_staff(self):
        user = self.users[OFFICER]
        user.is_staff = False
        user.save(update_fields=["is_staff"])

        self.assertEqual(self.login(user).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_conflicting_roles(self):
        user = self.users[OFFICER]
        user.groups.add(Group.objects.get(name=APPROVER))

        self.assertEqual(self.login(user).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_password(self):
        response = self.login(
            self.users[ADMIN],
            password="incorrect",
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_external_redirect_blocked(self):
        response = self.login(
            self.users[ADMIN],
            next="https://invalid.example/",
        )

        self.assertEqual(response.url, reverse("pki:dashboard"))

    def test_admin_redirect_blocked(self):
        response = self.login(
            self.users[HOLDER],
            next="/admin/",
        )

        self.assertEqual(response.url, reverse("pki:dashboard"))

    def test_session_expiry(self):
        self.login(self.users[ADMIN])

        self.assertEqual(
            self.client.session.get_expiry_age(), 1800
        )

    def test_session_rotation(self):
        session = self.client.session
        session["test"] = True
        session.save()

        original_key = session.session_key

        self.login(self.users[ADMIN])

        self.assertNotEqual(
            original_key, self.client.session.session_key
        )

    def test_missing_csrf(self):
        client = Client(enforce_csrf_checks=True)

        response = client.post(
            reverse("pki:login"),
            {
                "username": self.users[ADMIN].username,
                "password": self.password,
            },
        )

        self.assertEqual(response.status_code, 403)

    def test_valid_csrf(self):
        from django.conf import settings

        client = Client(enforce_csrf_checks=True)
        client.get(reverse("pki:login"))

        token = client.cookies[
            settings.CSRF_COOKIE_NAME
        ].value

        response = client.post(
            reverse("pki:login"),
            {
                "username": self.users[ADMIN].username,
                "password": self.password,
                "csrfmiddlewaretoken": token,
            },
        )

        self.assertEqual(response.status_code, 302)

    def test_logout_get_rejected(self):
        self.login(self.users[ADMIN])

        response = self.client.get(reverse("pki:logout"))

        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_post(self):
        self.login(self.users[ADMIN])

        response = self.client.post(reverse("pki:logout"))

        self.assertRedirects(response, reverse("pki:login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_role_revocation(self):
        user = self.users[HOLDER]
        self.login(user)

        user.groups.clear()

        response = self.client.get(reverse("pki:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_non_lab_denied(self):
        with self.settings(PKI_LAB_ONLY=False):
            response = self.client.get(reverse("pki:login"))
            self.assertEqual(response.status_code, 403)
