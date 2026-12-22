"""One-time proof of fresh login via the existing PRISMA admin login view."""
import re
import secrets
from urllib.parse import urlencode, urlsplit, parse_qs
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY
from django.contrib.auth.signals import user_logged_in
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.dispatch import receiver

LDAP_BACKEND = 'risk.backends.PLNLDAPBackend'
LOCAL_BACKEND = 'risk.backends.SuperuserOnlyModelBackend'
DEV_BACKEND = 'django.contrib.auth.backends.ModelBackend'
TTL = 300
PROOF = 'smt_approval_login_proof'
TOKEN = re.compile(r'^[A-Za-z0-9_-]{43}$')


def session_backend(request):
    path = request.session.get(BACKEND_SESSION_KEY)
    allowed = {LDAP_BACKEND, LOCAL_BACKEND}
    if settings.SETTINGS_MODULE == 'riskproject.settings.dev':
        allowed.add(DEV_BACKEND)
    return path if path in allowed and path in settings.AUTHENTICATION_BACKENDS else None


def key(token):
    return 'smt:approval:intent:v2:' + token


def valid_token(token):
    return isinstance(token, str) and TOKEN.fullmatch(token) is not None


def begin_login(request, path, login_path, values):
    backend = session_backend(request)
    if not backend or not request.user.is_active or not request.user.is_staff:
        raise ValidationError('Sesi login tidak dapat diverifikasi. Silakan login kembali.')
    if not all(p.startswith('/') and not p.startswith('//') and '?' not in p
               and '#' not in p for p in (path, login_path)):
        raise ValidationError('Alamat persetujuan tidak valid.')
    token = secrets.token_urlsafe(32)
    next_url = path + '?' + urlencode({'reauth': token})
    record = dict(user_id=str(request.user.pk), backend=backend,
                  path=path, login_path=login_path, next_url=next_url,
                  values=dict(stamp=values['stamp'], round_uid=str(values['round_uid'] or ''),
                              decision=values['decision'], note=values['note'],
                              effective_date=values['effective_date'].isoformat() if values['effective_date'] else ''))
    try:
        if not cache.add(key(token),record,TTL):
            raise RuntimeError()
    except Exception:
        raise ValidationError('Layanan konfirmasi sementara tidak tersedia.') from None
    return login_path + '?' + urlencode({'next': next_url})


def get_record(token):
    if not valid_token(token):
        return None
    try:
        return cache.get(key(token))
    except Exception:
        return None


@receiver(user_logged_in, dispatch_uid='smt.electronic.v2.fresh-login')
def mark_fresh_login(sender, request, user, **kwargs):
    # Do not disrupt ordinary login if the optional SMT cache is unavailable.
    if request is None or not hasattr(request, 'session'):
        return
    request.session.pop(PROOF, None)
    if request.method != 'POST':
        return
    target = request.POST.get('next','')
    try:
        parsed = urlsplit(target)
    except ValueError:
        return
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return
    token = parse_qs(parsed.query).get('reauth',[''])[0]
    record = get_record(token)
    if (record and request.path == record['login_path'] and target == record['next_url']
            and str(user.pk) == record['user_id'] and user.is_active and user.is_staff
            and request.session.get(BACKEND_SESSION_KEY) == record['backend']):
        request.session[PROOF] = token


def confirmed_intent(request, path, token, consume=False):
    record = get_record(token)
    if (not record or request.session.get(PROOF) != token
            or str(request.user.pk) != record['user_id']
            or not request.user.is_active or not request.user.is_staff
            or session_backend(request) != record['backend']
            or path != record['path']):
        raise ValidationError('Konfirmasi login tidak valid atau kedaluwarsa. Ajukan ulang.')
    if consume:
        try:
            if not cache.add(key(token)+':used', True, TTL):
                raise ValidationError('Konfirmasi telah digunakan. Ajukan ulang.')
            cache.delete(key(token))
        except ValidationError:
            raise
        except Exception:
            raise ValidationError('Layanan konfirmasi sementara tidak tersedia.') from None
        request.session.pop(PROOF,None)
    return record['values']
