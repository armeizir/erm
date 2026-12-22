"""Safe CSRF diagnostics. Never log request objects, submitted values or URLs."""
import logging
import re
import uuid
from django.conf import settings
from django.shortcuts import render
from django.utils.cache import patch_cache_control

logger = logging.getLogger('prisma.csrf')
APPROVAL_PATH = re.compile(r'^/admin/smt/(?:prosedurintegrasi|instruksikerja)/[0-9]+/electronic-approval/$')


def reason_code(reason):
    # Django reasons can embed attacker-controlled Origin/Referer: do not log them.
    for prefix, code in (
        ('Origin checking failed', 'origin_rejected'),
        ('Referer checking failed - no Referer', 'referer_missing'),
        ('Referer checking failed - Referer is malformed', 'referer_malformed'),
        ('Referer checking failed - Referer is insecure', 'referer_insecure'),
        ('Referer checking failed', 'referer_rejected'),
        ('CSRF cookie not set', 'cookie_missing'),
        ('CSRF token missing', 'token_missing'),
        ('CSRF token from', 'token_invalid'),
        ('CSRF cookie', 'cookie_invalid'),
    ):
        if reason.startswith(prefix):
            return code
    return 'csrf_rejected'


def failure(request, reason=''):
    reference = uuid.uuid4().hex[:12]
    approval = bool(APPROVAL_PATH.fullmatch(request.path))
    stage = ('confirmation' if 'confirm_token' in request.POST else 'submission') if approval else (
        'login' if request.path == '/admin/login/' else 'other')
    logger.warning(
        'csrf_rejected ref=%s reason=%s stage=%s secure=%s cookie_present=%s origin_present=%s referer_present=%s',
        reference, reason_code(reason), stage, request.is_secure(),
        settings.CSRF_COOKIE_NAME in request.COOKIES,
        bool(request.META.get('HTTP_ORIGIN')), bool(request.META.get('HTTP_REFERER')),
    )
    response = render(request, 'csrf_failure.html', {
        'reference': reference,
        'recovery_url': request.path if approval else '/admin/login/',
    }, status=403)
    patch_cache_control(response, private=True, no_store=True, no_cache=True, must_revalidate=True)
    response['Referrer-Policy'] = 'same-origin'
    return response


class SafeCSRFLogFilter(logging.Filter):
    def filter(self, record):
        # Django logs raw rejection reasons after calling the failure view.
        record.msg = 'CSRF request rejected; see prisma.csrf diagnostic reference.'
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.__dict__.pop('request', None)
        return True


class ApprovalResponseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if APPROVAL_PATH.fullmatch(request.path) or request.path == '/admin/login/':
            patch_cache_control(response, private=True, no_store=True, no_cache=True, must_revalidate=True)
            response['Referrer-Policy'] = 'same-origin'
            response['X-PRISMA-SMT-Release'] = '1.4'
        return response
