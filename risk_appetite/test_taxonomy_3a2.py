from datetime import date
from unittest.mock import patch
from django.contrib.admin.models import LogEntry
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from risk.models import KategoriRisiko, TaksonomiT3, ProfilRisikoKorporatItem
from . import tests as phase1
from .models import RiskAppetiteStatement, RiskAppetiteVersion, RiskAppetiteMapping


class TaxonomyReviewTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.risk = ProfilRisikoKorporatItem.objects.get()
        self.risk.summary.tahun=2026
        self.risk.summary.save(update_fields=['tahun'])
        self.cat=KategoriRisiko.objects.get()
        self.tax=TaksonomiT3.objects.create(kode='T3',nama='Test taxonomy')
        self.user=self.users[0]
        self.user.is_superuser=True
        self.user.save(update_fields=['is_superuser'])
        self.client.force_login(self.user)
        self.url=reverse('raf-taxonomy')

    def choice(self,risk=None):
        r=risk or self.risk
        return {'action':'preview','selected':[str(r.pk)],'category_'+str(r.pk):str(self.cat.pk),
                'taxonomy_'+str(r.pk):str(self.tax.pk),'reason':'Review klasifikasi uji'}

    def token(self, data=None):
        response=self.client.post(self.url,data or self.choice())
        self.assertEqual(response.status_code,200)
        return response.context['token']

    def apply(self,token,confirm='yes'):
        return self.client.post(self.url,{'action':'apply','confirm':confirm,'token':token})

    def assert_unset(self):
        self.risk.refresh_from_db()
        self.assertIsNone(self.risk.kategori_risiko_id)
        self.assertIsNone(self.risk.taksonomi_t3_id)

    def test_preview_and_get_do_not_write(self):
        response=self.client.get(self.url)
        self.assertEqual(response.status_code,200)
        self.assertIn('no-store',response['Cache-Control'])
        self.token()
        self.assert_unset()
        self.assertFalse(LogEntry.objects.exists())
        self.assertFalse(RiskAppetiteVersion.objects.exists())

    def test_apply_only_selected_fields_and_audit_then_replay_rejected(self):
        before=ProfilRisikoKorporatItem.objects.filter(pk=self.risk.pk).values().get()
        token=self.token()
        self.assertEqual(self.apply(token).status_code,200)
        after=ProfilRisikoKorporatItem.objects.filter(pk=self.risk.pk).values().get()
        self.assertEqual(after,{**before,'kategori_risiko_id':self.cat.pk,'taksonomi_t3_id':self.tax.pk})
        log=LogEntry.objects.get()
        self.assertEqual(log.user_id,self.user.pk)
        self.assertIn('raf3a2_classification',log.change_message)
        self.assertEqual(self.apply(token).status_code,400)
        self.assertEqual(LogEntry.objects.count(),1)

    def test_confirm_tamper_and_actor(self):
        token=self.token()
        self.assertEqual(self.apply(token,'').status_code,400)
        self.assertEqual(self.apply(token+'x').status_code,400)
        other=self.users[1]
        other.is_superuser=True
        other.save(update_fields=['is_superuser'])
        self.client.force_login(other)
        self.assertEqual(self.apply(token).status_code,400)
        self.assert_unset()

    def test_permissions_and_csrf(self):
        self.client.force_login(self.users[1])
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code,403)
        c=Client(enforce_csrf_checks=True)
        c.force_login(self.user)
        self.assertEqual(c.post(self.url,self.choice()).status_code,403)
        self.assert_unset()

    def test_master_changed_or_inactive(self):
        token=self.token()
        self.cat.nama='New label'
        self.cat.save(update_fields=['nama'])
        self.assertEqual(self.apply(token).status_code,400)
        self.tax.aktif=False
        self.tax.save(update_fields=['aktif'])
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,400)
        self.assert_unset()

    def test_final_and_other_year_blocked(self):
        token=self.token()
        self.risk.summary.status='final'
        self.risk.summary.save(update_fields=['status'])
        self.assertEqual(self.apply(token).status_code,400)
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,400)
        self.risk.summary.status='draft'
        self.risk.summary.tahun=2027
        self.risk.summary.save(update_fields=['status','tahun'])
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,400)
        self.assert_unset()

    def test_existing_classification_not_overwritten(self):
        other=KategoriRisiko.objects.create(kode='OTHER',nama='Other')
        token=self.token()
        ProfilRisikoKorporatItem.objects.filter(pk=self.risk.pk).update(kategori_risiko=other)
        self.assertEqual(self.apply(token).status_code,400)
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,400)
        self.risk.refresh_from_db()
        self.assertEqual(self.risk.kategori_risiko_id,other.pk)
        self.assertIsNone(self.risk.taksonomi_t3_id)

    def test_linked_ras_blocked(self):
        token=self.token()
        statement=RiskAppetiteStatement.objects.create(code='TAX-TEST',owner=self.group)
        version=RiskAppetiteVersion.objects.create(statement=statement,number=1,year=2026,start=date(2026,1,1),end=date(2026,12,31),objective='Test',category=self.cat,policy='Test',classification='Test',rationale='Test',document_id=self.data['document'],document_revision='00',author=self.user)
        RiskAppetiteMapping.objects.create(version=version,risk=self.risk)
        self.assertEqual(self.apply(token).status_code,400)
        self.assertEqual(self.client.post(self.url,self.choice()).status_code,400)
        self.assert_unset()

    def test_audit_failure_rolls_back_batch(self):
        other=ProfilRisikoKorporatItem.objects.create(summary=self.risk.summary,no_item=2,bumn=self.risk.bumn,peristiwa_risiko='Other test risk')
        choice=self.choice()
        choice.update({'selected':[str(self.risk.pk),str(other.pk)],'category_'+str(other.pk):str(self.cat.pk),'taxonomy_'+str(other.pk):str(self.tax.pk)})
        token=self.token(choice)
        real=LogEntry.objects.create
        def log(**kwargs):
            if kwargs['object_id']==str(other.pk):
                raise IntegrityError('synthetic audit failure')
            return real(**kwargs)
        with patch('risk_appetite.taxonomy_views.LogEntry.objects.create',side_effect=log):
            self.assertEqual(self.apply(token).status_code,400)
        self.assert_unset()
        other.refresh_from_db()
        self.assertIsNone(other.kategori_risiko_id)
        self.assertIsNone(other.taksonomi_t3_id)
        self.assertFalse(LogEntry.objects.exists())
