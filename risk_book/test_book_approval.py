from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook,BookApprovalRound,BookApprovalEvent,BookBlock
from . import approval_service as s

class BookApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User=get_user_model()
        cls.admin=User.objects.create_superuser(username='rb-approval-admin',password='test-only')
        cls.a=User.objects.create_user(username='rb-preparer1',is_staff=True)
        cls.b=User.objects.create_user(username='rb-preparer2',is_staff=True)
        cls.v=User.objects.create_user(username='rb-verifier',is_staff=True)
        cls.p=User.objects.create_user(username='rb-approver',is_staff=True)
        cls.outsider=User.objects.create_user(username='rb-outsider',is_staff=True)
        cls.profile=ProfilRisikoKorporatSummary.objects.create(judul='Sumber pengesahan uji',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
        cls.book=RiskProfileBook.objects.create(title='Buku Uji',year=2027,edition='R0',profile=cls.profile,created_by=cls.admin)
        cls.book.seed_structure()
        cls.book.sections.filter(required=True).update(content='<p>Data uji</p>',reviewed=True)
        cls.section=cls.book.sections.get(code='2.4.4')
        cls.roster={'preparer':[cls.a.pk,cls.b.pk],'verifier':[cls.v.pk],'approver':[cls.p.pk]}
    def start(self):
        return s.start(self.book.pk,self.admin,self.roster,s.content_hash(self.book,s.data_for(self.book)),True)
    def act(self,r,u,action='approve',note=''):
        return s.act(self.book.pk,u,r.uid,r.content_hash,action,note,True,'https://example.invalid/verify/'+str(r.uid))
    def test_stages_and_final_pdf(self):
        r=self.start()
        self.assertEqual(r.state,'preparing')
        self.assertTrue(s.locked(self.book))
        with self.assertRaises(PermissionDenied):self.act(r,self.v)
        self.act(r,self.a);r.refresh_from_db();self.assertEqual(r.state,'preparing')
        with self.assertRaises(PermissionDenied):self.act(r,self.a)
        self.act(r,self.b);r.refresh_from_db();self.assertEqual(r.state,'verifying')
        self.act(r,self.v);r.refresh_from_db();self.assertEqual(r.state,'approving')
        self.act(r,self.p);r.refresh_from_db();self.assertEqual(r.state,'approved')
        self.assertTrue(bytes(r.final_pdf).startswith(b'%PDF-'))
        self.assertEqual(len(r.pdf_hash),64)
        self.assertEqual(r.events.filter(action='approve').count(),4)
        self.client.force_login(self.outsider)
        route=reverse(risk_admin_site.name+':risk_book_approval_final',args=[r.uid])
        self.assertEqual(self.client.get(route).status_code,403)
        self.client.force_login(self.p)
        self.assertEqual(self.client.get(route).status_code,200)
        preview=reverse(risk_admin_site.name+':risk_book_preview',args=[self.book.pk])
        self.assertEqual(self.client.get(preview).status_code,200)
    def test_readiness_roster_and_return(self):
        with self.assertRaises(s.ApprovalError):
            s.start(self.book.pk,self.admin,{'preparer':[self.a.pk],'verifier':[self.a.pk],'approver':[self.p.pk]},'x',True)
        self.book.sections.filter(pk=self.section.pk).update(reviewed=False)
        with self.assertRaises(s.ApprovalError):self.start()
        self.book.sections.filter(pk=self.section.pk).update(reviewed=True)
        r=self.start()
        self.book.sections.filter(pk=self.section.pk).update(content='Data berubah')
        with self.assertRaises(s.ApprovalError):self.act(r,self.a)
        self.act(r,self.a,'return','Perlu revisi');r.refresh_from_db()
        self.assertEqual(r.state,'returned')
        self.assertFalse(s.locked(self.book))
        self.assertNotEqual(self.start().uid,r.uid)
    def test_cancel_and_final_failure_rollback(self):
        r=self.start()
        s.cancel(self.book.pk,self.admin,r.uid,'Uji pembatalan',True)
        self.assertFalse(s.locked(self.book))
        r=self.start()
        self.act(r,self.a);self.act(r,self.b);self.act(r,self.v)
        from .book_export import ExportError
        with patch('risk_book.approval_service.pdf_export',side_effect=ExportError('Uji')):
            with self.assertRaises(s.ApprovalError):self.act(r,self.p)
        r.refresh_from_db()
        self.assertEqual(r.state,'approving')
        self.assertFalse(r.events.filter(actor=self.p,action='approve').exists())
        self.assertFalse(r.pdf_hash)
    def test_editor_and_access_locked(self):
        r=self.start()
        self.client.force_login(self.admin)
        url=reverse(risk_admin_site.name+':risk_book_builder',args=[self.book.pk])
        self.assertEqual(self.client.post(url,{'section':self.section.pk}).status_code,403)
        self.client.force_login(self.outsider)
        url=reverse(risk_admin_site.name+':risk_book_approval',args=[self.book.pk])
        self.assertEqual(self.client.get(url).status_code,403)
        self.client.force_login(self.a)
        self.assertEqual(self.client.get(url).status_code,200)
