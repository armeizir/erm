from io import StringIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command,CommandError
from django.db import transaction
from django.test import TestCase,TransactionTestCase,override_settings
from risk.models import ProfilRisikoKorporatSummary
from .models import RiskProfileBook,BookApprovalRound
from .approval_mail_models import BookApprovalMail
from .approval_mail import queue_stage,dispatch_one,allowed_base
from . import approval_service as service

def fixture():
    User=get_user_model()
    admin=User.objects.create_superuser(username='rbmail-admin',email='rb-admin@example.invalid',password='test-only')
    a=User.objects.create_user(username='rbmail-preparer',email='rb-preparer@example.invalid',is_staff=True)
    v=User.objects.create_user(username='rbmail-verifier',email='rb-verifier@example.invalid',is_staff=True)
    p=User.objects.create_user(username='rbmail-approver',email='rb-approver@example.invalid',is_staff=True)
    profile=ProfilRisikoKorporatSummary.objects.create(judul='Uji email buku',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
    book=RiskProfileBook.objects.create(title='Buku Uji Email',year=2027,edition='R0',profile=profile,created_by=admin)
    book.seed_structure()
    book.sections.filter(required=True).update(content='Narasi uji',reviewed=True)
    roster={'preparer':[a.pk],'verifier':[v.pk],'approver':[p.pk]}
    return admin,a,v,p,book,roster

class QueueTests(TestCase):
    def setUp(self):
        self.admin,self.a,self.v,self.p,self.book,self.roster=fixture()
    def test_transition_queues_without_delivery(self):
        r=service.start(self.book.pk,self.admin,self.roster,service.content_hash(self.book,service.data_for(self.book)),True)
        self.assertEqual(list(r.mails.values_list('stage','recipient_id','state')),[('preparing',self.a.pk,'pending')])
        queue_stage(r,'preparing')
        self.assertEqual(r.mails.count(),1)
        service.act(self.book.pk,self.a,r.uid,r.content_hash,'approve','',True)
        r.refresh_from_db()
        self.assertEqual(r.state,'verifying')
        self.assertTrue(r.mails.filter(stage='verifying',recipient=self.v).exists())
        self.assertFalse(r.mails.filter(stage='approving').exists())
    def test_missing_or_duplicate_email_skipped(self):
        self.a.email='';self.a.save(update_fields=['email'])
        r=service.start(self.book.pk,self.admin,self.roster,service.content_hash(self.book,service.data_for(self.book)),True)
        self.assertEqual(r.mails.get().state,'skipped')
        self.v.email=self.p.email;self.v.save(update_fields=['email'])
        service.act(self.book.pk,self.a,r.uid,r.content_hash,'approve','',True)
        self.assertEqual(r.mails.get(stage='verifying').state,'skipped')

@override_settings(ALLOWED_HOSTS=['erm.example.invalid'],EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class DispatchTests(TransactionTestCase):
    def setUp(self):
        self.admin,self.a,self.v,self.p,self.book,self.roster=fixture()
        self.r=service.start(self.book.pk,self.admin,self.roster,service.content_hash(self.book,service.data_for(self.book)),True)
        self.item=self.r.mails.get()
        self.base=allowed_base('https://erm.example.invalid')
    def test_reservation_and_no_replay(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',return_value=1) as backend:
            self.assertEqual(dispatch_one(self.item.pk,self.base),'accepted')
            self.assertEqual(dispatch_one(self.item.pk,self.base),'not_pending')
            self.assertEqual(backend.call_count,1)
        self.item.refresh_from_db();self.assertEqual(self.item.state,'accepted')
    def test_ambiguous_failure_no_retry(self):
        calls=[]
        def fail(msg):
            calls.append(msg.to);raise RuntimeError('uncertain')
        self.assertEqual(dispatch_one(self.item.pk,self.base,sender=fail),'unconfirmed')
        self.assertEqual(dispatch_one(self.item.pk,self.base,sender=fail),'not_pending')
        self.assertEqual(len(calls),1)
    def test_stale_and_changed_email(self):
        self.a.email='changed@example.invalid';self.a.save(update_fields=['email'])
        self.assertEqual(dispatch_one(self.item.pk,self.base,sender=lambda _:self.fail('must not send')),'skipped')
        service.act(self.book.pk,self.a,self.r.uid,self.r.content_hash,'approve','',True)
        item=self.r.mails.get(stage='verifying')
        service.act(self.book.pk,self.v,self.r.uid,self.r.content_hash,'approve','',True)
        self.assertEqual(dispatch_one(item.pk,self.base,sender=lambda _:self.fail('must not send')),'skipped')
    def test_command_default_no_send(self):
        with patch.dict('os.environ',{'RISK_BOOK_MAIL_ENABLED':'0'}):
            out=StringIO();call_command('risk_book_approval_mail_tick',stdout=out)
            self.assertIn('EMAIL DELIVERY NONE',out.getvalue())
            with self.assertRaises(CommandError):
                call_command('risk_book_approval_mail_tick',send=True,base_url=self.base,stdout=out)
        self.item.refresh_from_db();self.assertEqual(self.item.state,'pending')
        with self.assertRaises(ValueError):allowed_base('https://other.example.invalid')
