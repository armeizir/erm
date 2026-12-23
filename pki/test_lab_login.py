from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse
from django.template.loader import get_template


class LabLoginTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.password = "PKI-Test-Only-2026!X9"

        cls.admin = User.objects.create_superuser(
            username="pki_login_test",
            password=cls.password,
        )

        from django.contrib.auth.models import Group
        from pki.access_control import ADMIN
        from pki.role_registry import setup_roles
        setup_roles()
        cls.admin.groups.add(
            Group.objects.get(name=ADMIN)
        )

        cls.normal = User.objects.create_user(
            username="pki_normal_test",
            password=cls.password,
        )

    def test_login_template_isolation(self):
        for name in (
            "admin/login.html",
            "admin/base.html",
            "admin/base_site.html",
        ):
            template = get_template(name)

            self.assertIn(
                "django/contrib/admin/templates/",
                template.origin.name,
            )

    def test_login_page_get(self):
        response = self.client.get(
            reverse("admin:login"),
            {"next": reverse("pki:dashboard")},
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'name="csrfmiddlewaretoken"',
        )

    def test_anonymous_dashboard_redirect(self):
        response = self.client.get(
            reverse("pki:dashboard"),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'name="username"',
        )

    def test_valid_login_with_csrf(self):
        client = Client(enforce_csrf_checks=True)

        login_url = reverse("admin:login")

        response = client.get(login_url)

        self.assertEqual(response.status_code, 200)

        token = client.cookies[
            "prisma_pki_lab_csrf"
        ].value

        response = client.post(
            login_url,
            {
                "username": self.admin.get_username(),
                "password": self.password,
                "next": reverse("pki:dashboard"),
                "csrfmiddlewaretoken": token,
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "PRISMA Certificate Management",
        )

        self.assertIn(
            "_auth_user_id",
            client.session,
        )

    def test_wrong_password_rejected(self):
        response = self.client.post(
            reverse("admin:login"),
            {
                "username": self.admin.get_username(),
                "password": "incorrect-password",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotIn(
            "_auth_user_id",
            self.client.session,
        )

    def test_non_staff_login_rejected(self):
        response = self.client.post(
            reverse("admin:login"),
            {
                "username": self.normal.get_username(),
                "password": self.password,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotIn(
            "_auth_user_id",
            self.client.session,
        )

    def test_missing_csrf_rejected(self):
        client = Client(enforce_csrf_checks=True)

        response = client.post(
            reverse("admin:login"),
            {
                "username": self.admin.get_username(),
                "password": self.password,
            },
        )

        self.assertContains(
            response,
            "403 - Permintaan Ditolak",
            status_code=403,
        )

        self.assertNotIn(
            "_auth_user_id",
            client.session,
        )

    def test_invalid_csrf_rejected(self):
        client = Client(enforce_csrf_checks=True)

        login_url = reverse("admin:login")

        client.get(login_url)

        response = client.post(
            login_url,
            {
                "username": self.admin.get_username(),
                "password": self.password,
                "csrfmiddlewaretoken": "x" * 32,
            },
        )

        self.assertEqual(response.status_code, 403)

        self.assertNotIn(
            "_auth_user_id",
            client.session,
        )

    def test_foreign_origin_rejected(self):
        client = Client(enforce_csrf_checks=True)

        login_url = reverse("admin:login")

        client.get(login_url)

        token = client.cookies[
            "prisma_pki_lab_csrf"
        ].value

        response = client.post(
            login_url,
            {
                "username": self.admin.get_username(),
                "password": self.password,
                "csrfmiddlewaretoken": token,
            },
            HTTP_ORIGIN="https://invalid.example",
        )

        self.assertEqual(response.status_code, 403)

        self.assertNotIn(
            "_auth_user_id",
            client.session,
        )

    def test_registry_admin_pages(self):
        self.client.force_login(self.admin)

        for name in (
            "certificateauthority",
            "usercertificate",
            "certificaterequest",
            "certificaterevocation",
            "certificateauditlog",
            "pkipolicy",
        ):
            with self.subTest(model=name):
                response = self.client.get(
                    reverse(
                        f"admin:pki_{name}_changelist"
                    )
                )

                self.assertEqual(
                    response.status_code, 200
                )

    def test_admin_index(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("admin:index")
        )

        self.assertEqual(response.status_code, 200)

    def test_logout(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("admin:logout"),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotIn(
            "_auth_user_id",
            self.client.session,
        )
