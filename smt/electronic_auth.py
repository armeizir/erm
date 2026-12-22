"""Reauthenticate against the backend of the current session, without fallback."""
from urllib.parse import urlsplit
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, get_user_model, load_backend
from django.core.exceptions import PermissionDenied, ValidationError
from django.views.decorators.debug import sensitive_variables

LDAP_BACKEND = 'risk.backends.PLNLDAPBackend'
LOCAL_BACKEND = 'risk.backends.SuperuserOnlyModelBackend'
DEV_BACKEND = 'django.contrib.auth.backends.ModelBackend'


@sensitive_variables('password')
def ldap_password(user, password):
    # Keep normal login untouched. Verify the existing account, never synchronize
    # or create an account as a side effect of signing.
    import ldap
    from ldap.filter import escape_filter_chars
    from risk.backends import PLNLDAPBackend, _hold_off, _clear_attempts

    config = PLNLDAPBackend()._settings()
    if not config['enabled'] or not all(config[k] for k in ('server','domain','base_dn','user_filter')):
        raise ValidationError('LDAP belum tersedia untuk konfirmasi persetujuan.')
    username = user.get_username()
    if not username or any(c in username for c in '\\@\x00\r\n'):
        raise ValidationError('Identitas LDAP perlu diperiksa administrator.')
    try:
        endpoint = urlsplit(config['server'])
        if (endpoint.scheme not in ('ldap', 'ldaps') or not endpoint.hostname
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
                or any(c.isspace() for c in config['server'])):
            raise ValueError()
    except ValueError:
        raise ValidationError('Endpoint LDAP perlu diperiksa administrator.') from None
    if _hold_off(username):
        raise ValidationError('Percobaan autentikasi LDAP dibatasi. Coba lagi setelah 15 menit.')
    conn = None
    try:
        conn = ldap.initialize(config['server'])
        conn.set_option(ldap.OPT_PROTOCOL_VERSION, 3)
        conn.set_option(ldap.OPT_REFERRALS, 0)
        conn.set_option(ldap.OPT_NETWORK_TIMEOUT, 10)
        conn.set_option(ldap.OPT_TIMEOUT, 15)
        conn.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_DEMAND)
        conn.set_option(ldap.OPT_X_TLS_NEWCTX, 0)
        if endpoint.scheme == 'ldap':
            conn.start_tls_s()  # never send the password over a plaintext bind
        conn.simple_bind_s(f"{config['domain']}\\{username}", password)
        search_filter = config['user_filter'].format(username=escape_filter_chars(username))
        results = conn.search_s(config['base_dn'], ldap.SCOPE_SUBTREE,
                                search_filter, ['mail','sAMAccountName'])
        entries = [attrs for dn, attrs in results if dn and isinstance(attrs, dict)]
        if len(entries) != 1:
            return False
        def attribute(name):
            values = entries[0].get(name, [])
            return values[0].decode('utf-8').strip() if len(values) == 1 else ''
        sam = attribute('sAMAccountName')
        email = attribute('mail')
        if not sam or sam.casefold() != username.casefold():
            return False
        # Strict existing-account binding, including ambiguity checks.
        User = get_user_model()
        matches = list(User.objects.filter(username__iexact=sam).values_list('pk', flat=True)[:2])
        if matches != [user.pk]:
            return False
        if email:
            if email.casefold() != (user.email or '').strip().casefold():
                return False
            email_ids = list(User.objects.filter(email__iexact=email).values_list('pk', flat=True)[:2])
            if email_ids != [user.pk]:
                return False
        else:
            expected = f"{sam}@{config['email_domain']}".casefold()
            if not config['email_domain'] or (user.email or '').strip().casefold() != expected:
                return False
        if not User.objects.filter(pk=user.pk,is_active=True,is_staff=True).exists():
            return False
        _clear_attempts(username)
        return True
    except ldap.INVALID_CREDENTIALS:
        return False
    except (ldap.LDAPError, ValueError, UnicodeError, KeyError, TypeError):
        raise ValidationError('Verifikasi LDAP tidak tersedia atau TLS/identitas gagal. Hubungi administrator.') from None
    finally:
        if conn is not None:
            try:
                conn.unbind_s()
            except Exception:
                pass


def session_backend(request):
    path = request.session.get(BACKEND_SESSION_KEY)
    allowed = {LDAP_BACKEND, LOCAL_BACKEND}
    if settings.SETTINGS_MODULE == 'riskproject.settings.dev':
        allowed.add(DEV_BACKEND)
    return path if path in allowed and path in settings.AUTHENTICATION_BACKENDS else None


@sensitive_variables('password')
def verify_password(request, password):
    user = request.user
    path = session_backend(request)
    if not path or not user.is_authenticated or not user.is_active or not user.is_staff:
        raise ValidationError('Sesi login tidak dapat diverifikasi. Silakan login kembali.')
    if not password:
        return False
    if path == LDAP_BACKEND:
        return ldap_password(user, password)
    backend = load_backend(path)
    # Local fallback is restricted by the configured backend, never used for LDAP sessions.
    return bool(backend.user_can_authenticate(user) and user.check_password(password))
