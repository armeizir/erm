import hashlib
from unittest.mock import patch
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from masterdata.models import OrganizationUnit
from risk.models import RiwayatJabatanUser
from .models import Document, ApprovalRound, ApprovalMail
from .multi_approval import build_team
from .electronic_approval import start, act, locked, content_hash
from .electronic_mail import deliver
from .revision import verify_revision, activate_revision


class ElectronicApprovalTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.users = [User.objects.create_superuser(f'el_{i}',f'el{i}@example.test','password')
                      for i in range(5)]
        self.a, self.b, self.v, self.w, self.p = self.users
        self.unit = OrganizationUnit.objects.create(code='EL-APPR',name='Unit Approval')
        for u, role in zip(self.users, ['EA','EB','EV','EW','EP']):
            RiwayatJabatanUser.objects.create(user=u,jabatan=role,tanggal_mulai=timezone.localdate())
        self.doc = Document(jenis='PI',nomor='PI-EL',judul='Test Internal Approval',
            unit_pemilik=self.unit,penyusun_user=self.a,verifikator_jabatan='EV',pengesah_jabatan='EP')
        self.doc.approval_team = build_team(self.doc,self.a,'EV',[self.b],['EW'])
        self.doc.save()
        self.path = reverse('risk_admin:smt_prosedurintegrasi_electronic',args=[self.doc.pk])
        self.url = 'http://127.0.0.1:8000'+self.path

    def begin(self):
        return start(self.doc.pk,self.a,self.doc.diperbarui_pada.isoformat(),self.url)

    def action(self, round, user, decision='sign', **kwargs):
        round.refresh_from_db()
        return act(self.doc.pk,user,round.uid,round.stamp,decision,**kwargs)

    def test_all_steps_and_frozen_pdf(self):
        r=self.begin()
        self.assertEqual(r.state,'preparing')
        self.assertTrue(locked(self.doc))
        self.assertEqual(r.mail.filter(state='queued',stage='preparing').count(),1)
        with self.assertRaises(ValidationError):
            self.action(r,self.v)
        self.assertEqual(self.action(r,self.b).state,'verifying')
        with self.assertRaises(ValidationError):
            self.action(r,self.b)
        self.assertEqual(self.action(r,self.v).state,'verifying')
        self.assertEqual(self.action(r,self.w).state,'approving')
        with self.assertRaises(ValidationError):
            self.action(r,self.a)
        result=self.action(r,self.p,effective_date=timezone.localdate())
        self.doc.refresh_from_db()
        self.assertEqual(result.state,'approved')
        self.assertEqual(self.doc.status,'active')
        self.assertEqual(result.events.filter(action='sign').count(),5)
        data=bytes(result.final_pdf)
        self.assertEqual(hashlib.sha256(data).hexdigest(),result.pdf_hash)
        self.assertTrue(data.startswith(b'%PDF'))
        from pypdf import PdfReader
        from io import BytesIO
        self.assertIn('BUKTI PERSETUJUAN', ''.join(p.extract_text() or '' for p in PdfReader(BytesIO(data)).pages))
        self.client.force_login(self.a)
        pdf=self.client.get(reverse('risk_admin:smt_prosedurintegrasi_pdf',args=[self.doc.pk]))
        self.assertEqual(pdf.content,data)

    def test_return_preserves_history_unlocks_and_reset(self):
        r=self.begin()
        self.action(r,self.b)
        self.action(r,self.v,decision='return',note='Perbaiki lampiran')
        r.refresh_from_db()
        self.doc.refresh_from_db()
        self.assertEqual(r.state,'returned')
        self.assertFalse(locked(self.doc))
        self.assertEqual(r.events.count(),3)
        self.assertEqual(self.doc.status,'draft')
        self.assertNotEqual(self.begin().uid,r.uid)

    def test_direct_legacy_gate_and_stale_content(self):
        r=self.begin()
        with self.assertRaises(ValidationError):
            verify_revision(self.doc.pk,self.v)
        with self.assertRaises(ValidationError):
            activate_revision(self.doc.pk,timezone.localdate(),self.p)
        Document.objects.filter(pk=self.doc.pk).update(judul='Changed without stamp')
        with self.assertRaises(ValidationError):
            self.action(r,self.b)
        self.action(r,self.a,decision='return',note='Isi berubah')

    def test_ambiguous_position_and_overlap_rejected(self):
        RiwayatJabatanUser.objects.create(user=self.a,jabatan='EV',tanggal_mulai=timezone.localdate())
        with self.assertRaises(ValidationError):
            self.begin()
        self.assertFalse(ApprovalRound.objects.exists())

    @override_settings(AUTHENTICATION_BACKENDS=['risk.backends.SuperuserOnlyModelBackend'])
    def test_password_required_wrong_kind_and_legacy_post(self):
        self.client.force_login(self.a, backend='risk.backends.SuperuserOnlyModelBackend')
        response=self.client.get(self.path)
        self.assertEqual(response.status_code,200)
        old=reverse('risk_admin:smt_prosedurintegrasi_verify',args=[self.doc.pk])
        self.assertEqual(self.client.post(old).status_code,403)
        ik=reverse('risk_admin:smt_instruksikerja_electronic',args=[self.doc.pk])
        self.assertEqual(self.client.get(ik).status_code,404)
        from urllib.parse import urlsplit, parse_qs
        response = self.client.post(self.path, {'stamp':self.doc.diperbarui_pada.isoformat(),
                                               'decision':'sign'})
        self.assertEqual(response.status_code,302)
        self.assertFalse(ApprovalRound.objects.exists())
        login_path = reverse('risk_admin:login')
        target = parse_qs(urlsplit(response.url).query)['next'][0]
        token = parse_qs(urlsplit(target).query)['reauth'][0]
        response = self.client.post(login_path, {'username':self.a.username,
                                              'password':'wrong','next':target})
        self.assertEqual(response.status_code,200)
        self.assertFalse(ApprovalRound.objects.exists())
        response = self.client.post(login_path, {'username':self.a.username,
                                              'password':'password','next':target})
        self.assertEqual(response.status_code,302, getattr(response, 'context', None))
        response = self.client.get(target)
        self.assertContains(response, 'Konfirmasi dan Proses')
        self.assertFalse(ApprovalRound.objects.exists())
        response = self.client.post(self.path, {'confirm_token':token})
        self.assertEqual(response.status_code,302, getattr(response, 'context', None))
        self.assertEqual(ApprovalRound.objects.count(),1)
        self.assertEqual(self.client.post(self.path, {'confirm_token':token}).status_code,403)
        self.assertEqual(ApprovalRound.objects.count(),1)
        change=reverse('risk_admin:smt_prosedurintegrasi_change',args=[self.doc.pk])
        response=self.client.get(change)
        self.assertEqual(response.status_code,200)
        self.assertNotContains(response,'name="_save"')


    @override_settings(
        AUTHENTICATION_BACKENDS=[
            'risk.backends.SuperuserOnlyModelBackend'
        ],
        CSRF_USE_SESSIONS=False,
        CSRF_TRUSTED_ORIGINS=[],
        ALLOWED_HOSTS=['testserver'],
    )
    def test_https_csrf_referrer_policy(self):
        from django.test import Client
        from django.conf import settings

        client = Client(enforce_csrf_checks=True)
        client.force_login(
            self.a,
            backend='risk.backends.SuperuserOnlyModelBackend'
        )

        response = client.get(self.path, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Referrer-Policy'], 'same-origin'
        )

        token = client.cookies[
            settings.CSRF_COOKIE_NAME
        ].value

        data = {
            'stamp': self.doc.diperbarui_pada.isoformat(),
            'decision': 'sign',
            'csrfmiddlewaretoken': token,
        }

        # POST tanpa Origin/Referer harus tetap ditolak.
        response = client.post(
            self.path, data, secure=True
        )
        self.assertEqual(response.status_code, 403)

        # Origin asing harus tetap ditolak.
        response = client.post(
            self.path, data, secure=True,
            HTTP_ORIGIN='https://foreign.example'
        )
        self.assertEqual(response.status_code, 403)

        # Referer internal yang valid harus diterima.
        response = client.post(
            self.path, data, secure=True,
            HTTP_REFERER='https://testserver' + self.path
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Referrer-Policy'], 'same-origin'
        )

        # Login ulang belum menandatangani dokumen.
        self.assertFalse(ApprovalRound.objects.exists())

    def test_outbox_delivers_once_and_stale_is_skipped(self):
        from django.core.mail import get_connection
        r=self.begin()
        row=r.mail.get(stage='preparing')
        factory=lambda: (get_connection('django.core.mail.backends.locmem.EmailBackend'),'sender@example.test')
        self.assertTrue(deliver(row.pk,factory))
        self.assertFalse(deliver(row.pk,factory))
        self.assertEqual(len(mail.outbox),1)
        self.action(r,self.b)
        pending=r.mail.filter(stage='verifying',state='queued').first()
        self.action(r,self.a,decision='return',note='Perbaikan')
        self.assertFalse(deliver(pending.pk,factory))
        self.assertEqual(len(mail.outbox),1)

    def test_final_pdf_failure_rolls_back_approval(self):
        r=self.begin()
        self.action(r,self.b)
        self.action(r,self.v)
        self.action(r,self.w)
        with self.assertRaises(ValidationError):
            self.action(r,self.p,effective_date=timezone.localdate()+timedelta(days=1))
        with patch('smt.electronic_pdf.final_pdf',side_effect=ValidationError('PDF gagal')):
            with self.assertRaises(ValidationError):
                self.action(r,self.p,effective_date=timezone.localdate())
        r.refresh_from_db()
        self.doc.refresh_from_db()
        self.assertEqual(r.state,'approving')
        self.assertEqual(self.doc.status,'review')
        self.assertEqual(r.events.filter(action='sign').count(),4)

    def test_smtp_failure_not_retried(self):
        r=self.begin()
        row=r.mail.get(stage='preparing')
        factory=lambda: (None,'sender@example.test')
        with patch('smt.electronic_mail.EmailMessage.send',side_effect=OSError('not confirmed')) as send:
            self.assertFalse(deliver(row.pk,factory))
            self.assertFalse(deliver(row.pk,factory))
            self.assertEqual(send.call_count,1)
        row.refresh_from_db()
        self.assertEqual(row.state,'failed')
