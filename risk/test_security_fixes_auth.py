from unittest import mock

import ldap
from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.test import Client, TestCase

from risk.backends import PLNLDAPBackend, login_throttled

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


class LoginThrottleTests(TestCase):
    # R1-N14 / C7: 5 failed sign-ins within 15 minutes hold a username off, before AD or the local fallback sees the password.
    def setUp(self):
        ldap_off = mock.patch.object(
            PLNLDAPBackend, "_settings", return_value={**LDAP_SETTINGS, "enabled": False}
        )
        ldap_off.start()
        self.addCleanup(ldap_off.stop)
        User = get_user_model()
        for username in ("breakglass", "other"):
            User.objects.create_user(username, password="right-pw", is_staff=True, is_superuser=True)

    def _post_login(self, username, password):
        return self.client.post("/admin/login/", {"username": username, "password": password, "next": "/admin/"})

    def test_five_failures_hold_the_username_off_even_with_the_right_password(self):
        for _ in range(5):
            self.assertEqual(self._post_login("breakglass", "wrong").status_code, 200)
        response = self._post_login("breakglass", "right-pw")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual([e.code for e in response.context["form"].non_field_errors().as_data()], ["throttled"])
        self.assertEqual(self._post_login("other", "right-pw").status_code, 302)

    def test_blocked_username_never_reaches_ad(self):
        conn = mock.Mock()
        conn.simple_bind_s.side_effect = ldap.INVALID_CREDENTIALS
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn) as initialize:
            # AD matches sAMAccountName case-insensitively and accepts the mail form, so variants share one count.
            for username in ("aduser", "ADUSER", "AdUser", "aduser@example.invalid", "aduser", "Aduser"):
                self.client.login(username=username, password="wrong")
        self.assertEqual(initialize.call_count, 5)

    def test_an_attempt_is_counted_before_ad_sees_the_password(self):
        # Counting first keeps parallel requests from all passing the gate while earlier ones are still binding.
        throttled_during_bind = []

        def bind(*args):
            throttled_during_bind.append(login_throttled("aduser"))
            raise ldap.INVALID_CREDENTIALS

        conn = mock.Mock()
        conn.simple_bind_s.side_effect = bind
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn):
            for _ in range(5):
                self.client.login(username="aduser", password="wrong")
        self.assertEqual(throttled_during_bind, [False, False, False, False, True])

    def test_an_ad_sign_in_resets_the_typed_name_after_an_ad_rename(self):
        # AD matches the local account by mail, so the typed sAMAccountName can differ from the local username.
        get_user_model().objects.create_user("old.name", email="renamed@example.invalid", is_staff=True)
        entry = {"mail": [b"renamed@example.invalid"], "name": [b"Renamed User"], "sAMAccountName": [b"new.name"]}

        def bind(who, password):
            if password == "wrong":
                raise ldap.INVALID_CREDENTIALS

        conn = mock.Mock()
        conn.simple_bind_s.side_effect = bind
        conn.search_s.return_value = [("cn=x", entry)]
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn):
            for _ in range(2):
                for _ in range(4):
                    self.client.login(username="new.name", password="wrong")
                self.assertTrue(self.client.login(username="new.name", password="ad-pw"))

    def test_a_locked_database_does_not_break_sign_in(self):
        # R3-N04: an import can hold the SQLite write lock longer than the busy timeout.
        self.client = Client(raise_request_exception=False)
        locked = OperationalError("database is locked")
        with mock.patch("django.core.cache.backends.db.DatabaseCache.set", side_effect=locked), \
                mock.patch("django.core.cache.backends.db.DatabaseCache.delete", side_effect=locked):
            self.assertEqual(self._post_login("breakglass", "wrong").status_code, 200)
            self.assertEqual(self._post_login("breakglass", "right-pw").status_code, 302)

    def test_a_successful_sign_in_resets_the_count(self):
        for _ in range(2):
            for _ in range(4):
                self.client.login(username="breakglass", password="wrong")
            self.assertTrue(self.client.login(username="breakglass", password="right-pw"))


class LdapMissingMailTests(TestCase):
    # C5 / R1-N12: an AD entry without mail used to get a synthetic email (username@domain) that could
    # link the login to another local account holding that address, a superuser included.
    def test_entry_without_mail_matches_on_username_only(self):
        User = get_user_model()
        boss = User.objects.create_user("boss", email="aduser@example.invalid", is_staff=True, is_superuser=True)
        conn = mock.Mock()
        conn.search_s.return_value = [("cn=x", {"name": [b"AD User"], "sAMAccountName": [b"aduser"]})]
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn):
            user = PLNLDAPBackend().authenticate(None, username="aduser", password="pw")
        boss.refresh_from_db()
        # The new account does not take boss's address either: two accounts with one email would break matching.
        self.assertEqual((user.username, user.is_superuser, user.email, boss.email),
                         ("aduser", False, "", "aduser@example.invalid"))

    def test_new_account_from_entry_without_mail_gets_the_usual_address(self):
        # Owner decision 2026-11-22: so that notifications reach it; never used to find an account.
        self.assertEqual(self._login_without_mail().email, "aduser@example.invalid")

    def _login_without_mail(self):
        conn = mock.Mock()
        conn.search_s.return_value = [("cn=x", {"name": [b"AD User"], "sAMAccountName": [b"aduser"]})]
        with mock.patch.object(PLNLDAPBackend, "_settings", return_value=LDAP_SETTINGS), \
                mock.patch("risk.backends.ldap.initialize", return_value=conn):
            return PLNLDAPBackend().authenticate(None, username="aduser", password="pw")

    def test_entry_without_mail_refuses_a_same_name_account_with_another_email(self):
        # A same-name local account that carries another address may be someone else: refused, as before.
        User = get_user_model()
        User.objects.create_user("aduser", email="someone.else@example.invalid", is_staff=True)
        self.assertEqual(
            (self._login_without_mail(), User.objects.get(username="aduser").email),
            (None, "someone.else@example.invalid"),
        )

    def test_entry_without_mail_signs_in_a_same_name_account_with_no_or_the_usual_email(self):
        User = get_user_model()
        for email in ("", "aduser@example.invalid"):
            User.objects.filter(username="aduser").delete()
            User.objects.create_user("aduser", email=email, is_staff=True)
            with self.subTest(local_email=email):
                user = self._login_without_mail()
                self.assertEqual((getattr(user, "username", None), User.objects.get(username="aduser").email),
                                 ("aduser", email))
