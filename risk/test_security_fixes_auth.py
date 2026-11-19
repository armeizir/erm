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
