from datetime import date
from types import SimpleNamespace
from urllib.parse import urlsplit, parse_qs
from django.contrib.auth import BACKEND_SESSION_KEY, get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from .electronic_auth import (begin_login, confirmed_intent, mark_fresh_login,
    LDAP_BACKEND, LOCAL_BACKEND, PROOF, key)


@override_settings(AUTHENTICATION_BACKENDS=[LDAP_BACKEND, LOCAL_BACKEND])
class ElectronicAuthTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_superuser('smt_fresh','fresh@example.test','pw')
        self.path='/admin/smt/prosedurintegrasi/1/electronic/'
        self.login='/admin/login/'
        self.request=SimpleNamespace(user=self.user,session={BACKEND_SESSION_KEY:LDAP_BACKEND},
                                     method='POST',path=self.login,POST={})
        values=dict(stamp='stamp',round_uid=None,decision='sign',note='',effective_date=date(2026,12,22))
        redirect=begin_login(self.request,self.path,self.login,values)
        self.target=parse_qs(urlsplit(redirect).query)['next'][0]
        self.token=parse_qs(urlsplit(self.target).query)['reauth'][0]
        self.request.POST={'next':self.target}
        self.addCleanup(cache.delete,key(self.token))
        self.addCleanup(cache.delete,key(self.token)+':used')

    def login_success(self):
        mark_fresh_login(None,self.request,self.user)

    def test_no_fresh_login_no_approval(self):
        with self.assertRaises(ValidationError):
            confirmed_intent(self.request,self.path,self.token)

    def test_exact_login_proof_and_consumption(self):
        self.login_success()
        self.assertEqual(self.request.session[PROOF],self.token)
        values=confirmed_intent(self.request,self.path,self.token,consume=True)
        self.assertEqual(values['decision'],'sign')
        self.assertEqual(values['effective_date'],'2026-12-22')
        with self.assertRaises(ValidationError):
            confirmed_intent(self.request,self.path,self.token,consume=True)

    def test_wrong_backend_no_proof(self):
        self.request.session[BACKEND_SESSION_KEY]=LOCAL_BACKEND
        self.login_success()
        self.assertNotIn(PROOF,self.request.session)

    def test_wrong_user_no_proof(self):
        other=get_user_model().objects.create_superuser('smt_other','other@example.test','pw')
        mark_fresh_login(None,self.request,other)
        self.assertNotIn(PROOF,self.request.session)

    def test_wrong_path_no_proof(self):
        self.request.path='/different-login/'
        self.login_success()
        self.assertNotIn(PROOF,self.request.session)

    def test_wrong_document_rejected(self):
        self.login_success()
        with self.assertRaises(ValidationError):
            confirmed_intent(self.request,'/admin/smt/prosedurintegrasi/2/electronic/',self.token)

    def test_expired_intent(self):
        self.login_success()
        cache.delete(key(self.token))
        with self.assertRaises(ValidationError):
            confirmed_intent(self.request,self.path,self.token)

    def test_login_get_not_proof(self):
        self.request.method='GET'
        self.login_success()
        self.assertNotIn(PROOF,self.request.session)

    def test_malformed_next_does_not_break_login(self):
        self.request.POST={'next':'http://['}
        self.login_success()
        self.assertNotIn(PROOF,self.request.session)
