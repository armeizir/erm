"""Opt-in real Chrome HTTPS test; no production database, LDAP or SMTP.
Run with SMT_BROWSER_TEST=1 using an interpreter with Playwright installed.
"""
import os
import ssl
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import skipUnless
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.test.testcases import LiveServerThread
from django.test.testcases import QuietWSGIRequestHandler
from django.urls import reverse
from django.utils import timezone
from . import test_electronic_approval as fixtures
from .models import ApprovalRound


class HTTPSHandler(QuietWSGIRequestHandler):
    def get_environ(self):
        env=super().get_environ()
        env['HTTPS']='on'
        return env


class HTTPSLiveServerThread(LiveServerThread):
    def _create_server(self, connections_override=None):
        server=super()._create_server(connections_override)
        server.RequestHandlerClass=HTTPSHandler
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(os.environ['SMT_TEST_CERT'],os.environ['SMT_TEST_KEY'])
        server.socket=context.wrap_socket(server.socket,server_side=True)
        return server


@skipUnless(os.environ.get('SMT_BROWSER_TEST') == '1', 'opt-in Playwright HTTPS test')
@override_settings(AUTHENTICATION_BACKENDS=['risk.backends.SuperuserOnlyModelBackend'],
    DEBUG=False, CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True,
    CSRF_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SAMESITE='Lax', CSRF_TRUSTED_ORIGINS=[])
class BrowserHTTPSApprovalTests(StaticLiveServerTestCase):
    server_thread_class=HTTPSLiveServerThread
    setUp=fixtures.ElectronicApprovalTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.cert_dir=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.cert_dir.cleanup)
        cert=str(Path(cls.cert_dir.name)/'cert.pem'); key=str(Path(cls.cert_dir.name)/'key.pem')
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',key,
                        '-out',cert,'-days','1','-subj','/CN=localhost'],check=True,capture_output=True)
        os.environ.update(SMT_TEST_CERT=cert,SMT_TEST_KEY=key)
        super().setUpClass()

    def test_five_actors_explicit_confirmation_and_final_pdf(self):
        from playwright.sync_api import sync_playwright
        base=self.live_server_url.replace('http://','https://')
        with ThreadPoolExecutor(max_workers=1) as db_worker, sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('SMT_CHROME_PATH',
                '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),headless=True)
            context=browser.new_context(ignore_https_errors=True)
            page=context.new_page()
            evidence=[]
            def observe(req):
                if req.method=='POST':
                    h=req.headers
                    evidence.append({'stage':'login' if '/login/' in req.url else 'approval',
                                     'origin_present':bool(h.get('origin')),'referer_present':bool(h.get('referer'))})
            page.on('request',observe)
            for index,user in enumerate(self.users):
                context.clear_cookies()
                page.goto(base+reverse('risk_admin:login')+'?next='+self.path)
                page.locator('#id_username').fill(user.username)
                page.locator('#id_password').fill('password')
                page.locator('input[type=submit]').click()
                page.wait_for_url(base+self.path)
                form=page.locator('#content-main form')
                self.assertEqual(form.count(),1)
                self.assertEqual(form.locator('[name=csrfmiddlewaretoken]').count(),1)
                if index==4:
                    form.locator('#id_effective_date').fill(timezone.localdate().isoformat())
                old=next(c['value'] for c in context.cookies() if c['name']=='csrftoken')
                form.locator('input[type=submit]').click()
                page.wait_for_url('**/login/**')
                page.locator('#id_username').fill(user.username)
                page.locator('#id_password').fill('password')
                page.locator('input[type=submit]').click()
                page.wait_for_url('**/electronic-approval/?reauth=*')
                cookies=context.cookies()
                self.assertTrue(all(c['secure'] and c['sameSite']=='Lax' for c in cookies if c['name'] in ('csrftoken','sessionid')))
                self.assertNotEqual(old,next(c['value'] for c in cookies if c['name']=='csrftoken'))
                count=db_worker.submit(lambda: sum(r.events.filter(action='sign').count()
                    for r in ApprovalRound.objects.all())).result()
                self.assertEqual(count,index)  # Login/GET never sign.
                form=page.locator('#content-main form')
                self.assertEqual(form.locator('[name=csrfmiddlewaretoken]').count(),1)
                self.assertEqual(form.get_attribute('action'),self.path)
                form.locator('input[type=submit]').click()
                page.wait_for_url(base+self.path)
            def final_snapshot():
                result=ApprovalRound.objects.get()
                return result.state, result.events.filter(action='sign').count(), bytes(result.final_pdf)
            state, count, pdf=db_worker.submit(final_snapshot).result()
            self.assertEqual(state,'approved')
            self.assertEqual(count,5)
            self.assertTrue(pdf.startswith(b'%PDF'))
            response=page.request.get(base+reverse('risk_admin:smt_prosedurintegrasi_pdf',args=[self.doc.pk]))
            self.assertEqual(response.status,200)
            self.assertEqual(response.body(),pdf)
            self.assertEqual(len(evidence),20)
            self.assertTrue(all(e['origin_present'] and e['referer_present'] for e in evidence))
            output=os.environ.get('SMT_BROWSER_SCREENSHOT')
            if output: page.screenshot(path=output,full_page=True)
            print('HTTPS Chrome: 5 actors; 20 POSTs with Origin/Referer; Secure/Lax cookies; rotation; explicit confirmation; frozen PDF: PASS')
            browser.close()
