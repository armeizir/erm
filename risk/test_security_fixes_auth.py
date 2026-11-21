from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from risk.backends import PLNLDAPBackend

LDAP_SETTINGS = {
    "enabled": True,
    "server": "ldap://ldap.invalid",
    "base_dn": "dc=example,dc=invalid",
    "domain": "EXAMPLE",
    "user_filter": "(sAMAccountName={username})",
    "email_domain": "example.invalid",
    "debug": False,
}


class LdapInactiveAccountTests(TestCase):
    def _authenticate(self, username):
        entry = {
            "mail": [f"{username}@example.invalid".encode()],
            "name": [b"Test User"],
            "sAMAccountName": [username.encode()],
        }
        conn = mock.Mock()
        conn.search_s.return_value = [("cn=x", entry)]
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn):
            return PLNLDAPBackend().authenticate(None, username=username, password="pw")

    def test_ad_login_does_not_reactivate_inactive_account(self):
        User = get_user_model()
        inactive = User.objects.create_user(
            "gone", email="gone@example.invalid", is_active=False, is_staff=False
        )
        self.assertIsNone(self._authenticate("gone"))
        inactive.refresh_from_db()
        self.assertFalse(inactive.is_active)

        created = self._authenticate("fresh")
        self.assertIsNotNone(created)
        self.assertTrue(created.is_active)
        self.assertTrue(created.is_staff)

    def test_inactive_user_session_rejected(self):
        User = get_user_model()
        user = User.objects.create_user("sess", email="sess@example.invalid", is_staff=True)
        self.client.force_login(user, backend="risk.backends.PLNLDAPBackend")
        url = "/api/bod-phase2/"
        self.assertNotEqual(self.client.get(url).status_code, 302)
        user.is_active = False
        user.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])


class LocalPasswordFallbackTests(TestCase):
    # R1-N15: a local password is only for break-glass superusers; everyone else signs in through AD.
    BACKEND = "risk.backends.SuperuserOnlyModelBackend"

    def setUp(self):
        ldap_off = mock.patch.object(
            PLNLDAPBackend, "_settings", return_value={**LDAP_SETTINGS, "enabled": False}
        )
        ldap_off.start()
        self.addCleanup(ldap_off.stop)

    def test_local_password_signs_in_active_staff_superuser_only(self):
        User = get_user_model()
        cases = [
            # username, is_staff, is_superuser, is_active, can sign in
            ("staff", True, False, True, False),
            ("breakglass", True, True, True, True),
            ("inactive-superuser", True, True, False, False),
            ("nonstaff-superuser", False, True, True, False),
        ]
        for username, is_staff, is_superuser, is_active, expected in cases:
            User.objects.create_user(
                username, password="local-pw", is_staff=is_staff,
                is_superuser=is_superuser, is_active=is_active,
            )
            with self.subTest(username=username):
                self.assertIs(self.client.login(username=username, password="local-pw"), expected)

    def test_existing_fallback_session_of_non_superuser_is_dropped(self):
        User = get_user_model()
        url = "/api/bod-phase2/"
        breakglass = User.objects.create_user("breakglass", is_staff=True, is_superuser=True)
        self.client.force_login(breakglass, backend=self.BACKEND)
        self.assertNotEqual(self.client.get(url).status_code, 302)

        staff = User.objects.create_user("staff", is_staff=True)
        self.client.force_login(staff, backend=self.BACKEND)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])
