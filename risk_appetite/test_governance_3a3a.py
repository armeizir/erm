from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from masterdata.models import OrganizationUnit, OrganizationUnitAccessGroup
from risk.models import KontrakManajemen, ReAssessmentSummary, ProfilRisikoKorporatSumber, ProfilRisikoKorporatItem
from smt.models import Document
from . import tests as phase1
from .models import RiskAppetiteVersion, RiskAppetiteMapping, RiskAppetiteBinding, RiskAppetiteApproval


class GovernanceReviewTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.user=self.users[0]
        self.risk=ProfilRisikoKorporatItem.objects.get()
        self.year=self.risk.summary.tahun=2026
        self.risk.summary.save(update_fields=['tahun'])
        self.doc=Document.objects.get()
        Document.objects.filter(pk=self.doc.pk).update(status='active',ruang_lingkup='<p>Seluruh unit</p><script>unsafe()</script>')
        self.provider=Group.objects.create(name='Unit indikator')
        org=OrganizationUnit.objects.create(code='INDRAF',name='Unit indikator')
        OrganizationUnitAccessGroup.objects.create(group=self.provider,organization_unit=org)
        km=KontrakManajemen.objects.create(judul='KM RAF 3A3A',tahun=self.year,unit_bisnis=self.provider)
        summary=ReAssessmentSummary.objects.create(judul='Profil RAF 3A3A',tahun=self.year,unit_bisnis=self.provider,kontrak_manajemen=km)
        from monthly_report.tests import MonthlyRiskReportAdminTests
        event=MonthlyRiskReportAdminTests._risk_item(self,SimpleNamespace(pk=summary.pk,reassessment=summary))
        event.key_risk_indicators='Durasi gangguan'; event.unit_satuan_kri='jam'
        event.valid_from=date(2026,1,1); event.valid_to=date(2026,12,31); event.save()
        self.source=ProfilRisikoKorporatSumber.objects.create(risiko_korporat=self.risk,reassessment_item=event)
        self.url=reverse('raf-governance')+'?period=2026-08'
        clock=patch('risk_appetite.governance_views.timezone.localdate',return_value=date(2026,12,7))
        clock.start(); self.addCleanup(clock.stop)

    def elevate(self):
        self.user.is_superuser=True; self.user.save(update_fields=['is_superuser']); self.client.force_login(self.user)

    def proposal_payload(self):
        return dict(document=str(self.doc.pk),pair=f'{self.source.pk}:{self.group.pk}',clause='Pasal 1',rationale='Review MRK')

    def test_access_superuser_only(self):
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.logout(); self.assertEqual(self.client.get(self.url).status_code,403)
        self.elevate(); self.assertEqual(self.client.get(self.url).status_code,200)

    def test_inventory_and_missing_date(self):
        self.elevate(); response=self.client.get(self.url)
        self.assertEqual(len(response.context['rows']),1)
        self.assertEqual(response.context['pair_count'],1)
        self.assertFalse(response.context['documents'][0]['date_ok'])
        self.assertContains(response,'Blokir referensi resmi')
        self.assertNotContains(response,'<script>unsafe()</script>')
        self.assertIn('no-store',response['Cache-Control'])

    def test_preview_no_business_writes(self):
        self.elevate(); before=Document.objects.filter(pk=self.doc.pk).values().get()
        response=self.client.post(self.url,self.proposal_payload())
        self.assertContains(response,'DRAF USULAN')
        self.assertContains(response,'BLOCKED')
        self.assertEqual(response.context['proposal']['pair']['owner_id'],self.group.pk)
        self.assertEqual(before,Document.objects.filter(pk=self.doc.pk).values().get())
        for model in [RiskAppetiteVersion,RiskAppetiteMapping,RiskAppetiteBinding,RiskAppetiteApproval]:
            self.assertFalse(model.objects.exists())

    def test_forged_source_owner_document_rejected(self):
        self.elevate()
        for changes in [dict(pair=f'{self.source.pk}:{self.provider.pk}'),dict(pair='99999:99999'),dict(document='99999'),dict(clause='')]:
            self.assertEqual(self.client.post(self.url,{**self.proposal_payload(),**changes}).status_code,400)

    def test_source_group_removed_blocks_old_proposal(self):
        self.elevate(); self.risk.relasi_unit.all().delete()
        self.assertEqual(self.client.get(self.url).context['pair_count'],0)
        self.assertEqual(self.client.post(self.url,self.proposal_payload()).status_code,400)

    def test_csrf_and_methods(self):
        self.elevate(); client=Client(enforce_csrf_checks=True); client.force_login(self.user)
        self.assertEqual(client.post(self.url,self.proposal_payload()).status_code,403)
        self.assertEqual(self.client.put(self.url).status_code,405)
        self.assertEqual(self.client.get(reverse('raf-governance'),{'period':'bad'}).status_code,400)
