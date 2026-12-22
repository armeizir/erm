from types import SimpleNamespace
from unittest.mock import patch, Mock
from django.contrib.auth import BACKEND_SESSION_KEY, get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from .electronic_auth import verify_password, ldap_password, LDAP_BACKEND, LOCAL_BACKEND, DEV_BACKEND


@override_settings(AUTHENTICATION_BACKENDS=[LDAP_BACKEND, LOCAL_BACKEND, DEV_BACKEND])
class ElectronicAuthTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            'smt_auth_test','smt_auth@example.test','local-password')
        self.req = SimpleNamespace(user=self.user, session={BACKEND_SESSION_KEY: LDAP_BACKEND})

    @patch('smt.electronic_auth.ldap_password', return_value=False)
    def test_ldap_session_has_no_local_fallback(self, ldap_check):
        self.assertFalse(verify_password(self.req, 'local-password'))
        ldap_check.assert_called_once_with(self.user, 'local-password')

    @patch('smt.electronic_auth.ldap_password', return_value=True)
    def test_ldap_success(self, ldap_check):
        self.assertTrue(verify_password(self.req, 'ad-password'))

    @patch('smt.electronic_auth.ldap_password', side_effect=ValidationError('LDAP unavailable'))
    def test_ldap_failure_closed(self, ldap_check):
        with self.assertRaises(ValidationError):
            verify_password(self.req, 'local-password')

    def test_local_backend(self):
        self.req.session[BACKEND_SESSION_KEY] = LOCAL_BACKEND
        self.assertTrue(verify_password(self.req, 'local-password'))
        self.assertFalse(verify_password(self.req, 'wrong'))
        self.user.is_superuser=False
        self.assertFalse(verify_password(self.req, 'local-password'))

    def test_missing_backend_or_inactive_user(self):
        self.req.session.clear()
        with self.assertRaises(ValidationError):
            verify_password(self.req, 'local-password')
        self.req.session[BACKEND_SESSION_KEY] = LDAP_BACKEND
        self.user.is_active=False
        with self.assertRaises(ValidationError):
            verify_password(self.req, 'ad-password')

    def ldap_mock(self):
        conn = Mock()
        conn.search_s.return_value = [('cn=test',{
            'mail':[b'smt_auth@example.test'],
            'sAMAccountName':[b'smt_auth_test']})]
        config=dict(enabled=True, server='ldap://example.test', domain='EXAMPLE',
                    base_dn='dc=example,dc=test',user_filter='(sAMAccountName={username})',
                    email_domain='example.test')
        return conn, config

    def test_ldap_tls_precedes_bind_and_no_account_write(self):
        conn, config = self.ldap_mock()
        old=self.user.password
        count=get_user_model().objects.count()
        with patch('risk.backends.PLNLDAPBackend._settings',return_value=config), \
             patch('risk.backends._hold_off', return_value=False), \
             patch('risk.backends._clear_attempts'), \
             patch('ldap.initialize',return_value=conn):
            self.assertTrue(ldap_password(self.user, 'ad-password'))
        methods=[call[0] for call in conn.method_calls]
        self.assertLess(methods.index('start_tls_s'),methods.index('simple_bind_s'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.password,old)
        self.assertEqual(get_user_model().objects.count(),count)

    def test_ldap_tls_failure_never_binds(self):
        import ldap
        conn, config = self.ldap_mock()
        conn.start_tls_s.side_effect=ldap.CONNECT_ERROR()
        with patch('risk.backends.PLNLDAPBackend._settings',return_value=config), \
             patch('risk.backends._hold_off',return_value=False), \
             patch('ldap.initialize',return_value=conn):
            with self.assertRaises(ValidationError):
                ldap_password(self.user,'ad-password')
        conn.simple_bind_s.assert_not_called()

    def test_ldap_identity_mismatch(self):
        conn, config=self.ldap_mock()
        conn.search_s.return_value=[('cn=other',{'mail':[b'other@example.test'],
                                                 'sAMAccountName':[b'smt_auth_test']})]
        with patch('risk.backends.PLNLDAPBackend._settings',return_value=config), \
             patch('risk.backends._hold_off',return_value=False), \
             patch('ldap.initialize',return_value=conn):
            self.assertFalse(ldap_password(self.user,'ad-password'))
