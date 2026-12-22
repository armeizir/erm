"""V1.4 transport, recovery and login rotation regressions."""
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.core.cache import cache
from . import test_electronic_approval as fixtures
from .models import ApprovalRound
from .electronic_auth import key, PROOF


@override_settings(AUTHENTICATION_BACKENDS=['risk.backends.PLNLDAPBackend'],
                   CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True,
                   CSRF_TRUSTED_ORIGINS=[], ALLOWED_HOSTS=['testserver'])
class CSRFReliabilityTests(TestCase):
    setUp = fixtures.ElectronicApprovalTests.setUp

    def prepare(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.a, backend='risk.backends.PLNLDAPBackend')
        response = self.client.get(self.path, secure=True)
        self.assertContains(response, 'action="' + self.path + '"')
        self.assertEqual(response['X-PRISMA-SMT-Release'], '1.4')
        self.old_csrf = self.client.cookies['csrftoken'].value
        response = self.post(self.path, {'stamp':self.doc.diperbarui_pada.isoformat(), 'decision':'sign'})
        self.target = parse_qs(urlsplit(response.url).query)['next'][0]
        self.token = parse_qs(urlsplit(self.target).query)['reauth'][0]
        self.login_path = reverse('risk_admin:login')
        self.client.get(response.url, secure=True)

    def post(self, path, values, **headers):
        return self.client.post(path, dict(csrfmiddlewaretoken=self.client.cookies['csrftoken'].value, **values),
                                secure=True, HTTP_ORIGIN='https://testserver', **headers)

    def login(self):
        with patch('risk.backends.PLNLDAPBackend.authenticate', return_value=self.a):
            response = self.post(self.login_path, {'username':self.a.username, 'password':'test-only', 'next':self.target})
        self.assertEqual(response.status_code,302)
        self.assertNotEqual(self.old_csrf, self.client.cookies['csrftoken'].value)
        self.assertContains(self.client.get(self.target, secure=True), 'Konfirmasi dan Proses')
        self.assertFalse(ApprovalRound.objects.exists())

    def test_https_login_rotation_stale_form_recovery_and_confirm(self):
        self.prepare()
        with patch('risk.backends.PLNLDAPBackend.authenticate', return_value=None):
            self.assertEqual(self.post(self.login_path, {'username':self.a.username,'password':'wrong','next':self.target}).status_code,200)
        self.assertNotIn(PROOF,self.client.session)
        self.login()
        with self.assertLogs('prisma.csrf', level='WARNING') as logs:
            response=self.client.post(self.path, {'confirm_token':self.token,'csrfmiddlewaretoken':self.old_csrf},
                secure=True, HTTP_ORIGIN='https://testserver')
        self.assertEqual(response.status_code,403)
        self.assertIn('reason=token_invalid stage=confirmation',logs.output[0])
        self.assertNotIn(self.token, str(logs.output))
        self.assertNotIn(self.old_csrf, str(logs.output))
        self.assertContains(response,'Buka formulir baru',status_code=403)
        self.assertFalse(ApprovalRound.objects.exists())
        self.assertEqual(self.post(self.path,{'confirm_token':self.token}).status_code,302)
        self.assertEqual(self.post(self.path,{'confirm_token':self.token}).status_code,403)
        self.assertEqual(ApprovalRound.objects.count(),1)

    def test_expired_proof_recovery(self):
        self.prepare(); self.login()
        cache.delete(key(self.token))
        self.assertContains(self.client.get(self.target,secure=True),'Mulai ulang dengan formulir baru')
        self.assertEqual(self.post(self.path,{'confirm_token':self.token}).status_code,403)
        self.assertFalse(ApprovalRound.objects.exists())

    def test_expired_session_cannot_confirm(self):
        self.prepare(); self.login()
        self.client.cookies.pop('sessionid')
        self.assertEqual(self.post(self.path,{'confirm_token':self.token}).status_code,302)
        self.assertFalse(ApprovalRound.objects.exists())

    def test_different_user_cannot_confirm(self):
        self.prepare(); self.login()
        self.client.force_login(self.b,backend='risk.backends.PLNLDAPBackend')
        self.assertEqual(self.post(self.path,{'confirm_token':self.token}).status_code,403)
        self.assertFalse(ApprovalRound.objects.exists())

    def test_csrf_rejections_are_classified_without_secrets(self):
        self.client=Client(enforce_csrf_checks=True)
        self.client.force_login(self.a, backend='risk.backends.PLNLDAPBackend')
        self.client.get(self.path,secure=True)
        cases=[({}, {}, 'referer_missing'),
               ({}, {'HTTP_ORIGIN':'https://foreign.example/SECRET'}, 'origin_rejected'),
               ({}, {'HTTP_ORIGIN':'https://testserver'}, 'token_missing'),
               ({'csrfmiddlewaretoken':'bad'}, {'HTTP_ORIGIN':'https://testserver'}, 'token_invalid')]
        for data, headers, reason in cases:
            with self.subTest(reason=reason), self.assertLogs('prisma.csrf') as logs:
                response=self.client.post(self.path,data,secure=True,**headers)
                self.assertEqual(response.status_code,403)
                self.assertIn('reason='+reason,logs.output[0])
                self.assertNotIn('SECRET',str(logs.output))
        self.client.cookies.pop('csrftoken')
        with self.assertLogs('prisma.csrf') as logs:
            self.client.post(self.path,secure=True,HTTP_ORIGIN='https://testserver')
        self.assertIn('reason=cookie_missing',logs.output[0])
        self.assertFalse(ApprovalRound.objects.exists())

    def test_default_django_log_filter_redacts_request(self):
        import logging
        from riskproject.csrf import SafeCSRFLogFilter
        record=logging.LogRecord('django.security.csrf',30,'',0,'Forbidden %s',('SECRET',),None)
        record.request=object()
        SafeCSRFLogFilter().filter(record)
        self.assertNotIn('SECRET',record.getMessage())
        self.assertFalse(hasattr(record,'request'))

    def test_return_email_contains_recorded_note(self):
        r=fixtures.ElectronicApprovalTests.begin(self)
        from .electronic_approval import act
        act(self.doc.pk,self.a,r.uid,r.stamp,'return','Perbaiki lampiran')
        self.assertTrue(all('Perbaiki lampiran' in m.body for m in r.mail.filter(stage='returned')))
