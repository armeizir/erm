from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from corporate_risk.models import RiskMetric, MonteCarloMetricHistory
from masterdata.models import TahunBuku, PeriodeLaporan
from . import tests as phase1
from .mapping_services import period_end
from .models import RiskAppetiteApproval, RiskAppetiteBinding, RiskAppetiteEvaluation


class EvaluationWorkspaceTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.start = timezone.localdate().replace(day=1)
        self.end = period_end(self.start)
        self.today = self.end + timedelta(days=1)
        self.data.update(start=self.start,end=self.end,year=self.start.year)
        self.version = phase1.PolicyWorkflowTests.create(self)
        self.mapping = self.version.mappings.get()
        self.metric = RiskMetric.objects.create(corporate_risk_item=self.mapping.risk,name='RAF 3A',unit='jam',direction='increase')
        self.mapping.metric=self.metric
        self.mapping.save()
        for kind,value in [('Appetite',10),('Tolerance',20),('Limit',30),('Capacity',40)]:
            self.version.boundaries.filter(kind=kind).update(value=value)
        self.user=self.users[0]
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label='corporate_risk',codename__in=['view_riskmetric','view_montecarlometrichistory']))
        year=TahunBuku.objects.create(tahun=self.start.year)
        self.period=PeriodeLaporan.objects.create(tahun_buku=year,kode_periode='RAF3A',nama_periode='RAF3A',jenis_periode='bulanan',tanggal_mulai=self.start,tanggal_selesai=self.end)
        self.history=MonteCarloMetricHistory.objects.create(metric=self.metric,periode=self.period,tanggal_data=self.start,metric_value=0,status='verified')
        self.url=reverse('raf-section',args=['evaluation'])

    def bind(self, kinds=('Appetite','Tolerance','Limit','Capacity')):
        for b in self.version.boundaries.filter(kind__in=kinds):
            RiskAppetiteBinding.objects.create(boundary=b,mapping=self.mapping,source_kind='metric_actual',rationale='Sumber aktual bulanan')

    def activate(self):
        for user,action in zip(self.users,['Review','Approval','Effective']):
            self.client.force_login(user)
            self.assertEqual(self.client.post(reverse('raf-action',args=[self.version.pk,action])).status_code,302)
        self.client.force_login(self.user)

    def get(self, **kwargs):
        with patch('risk_appetite.views.timezone.localdate',return_value=self.today):
            return self.client.get(self.url,kwargs)

    def test_live_zero_warning_breach_and_read_only(self):
        self.bind(); self.activate()
        events=RiskAppetiteApproval.objects.count()
        for value,status in [(0,'NORMAL'),(15,'WARNING'),(25,'BREACH')]:
            MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=value)
            response=self.get()
            self.assertEqual(response.status_code,200)
            row=response.context['rows'][0]
            self.assertEqual(row['status'],status)
            self.assertTrue(row['complete'])
            self.assertEqual(row['groups'][0]['rows'][0]['observed'],Decimal(value))
            self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(RiskAppetiteApproval.objects.count(),events)
        self.assertFalse(RiskAppetiteEvaluation.objects.exists())
        self.assertEqual(self.client.post(self.url).status_code,405)

    def test_unbound_and_draft_not_normal(self):
        self.assertEqual(self.get().context['no_data_count'],1)
        self.bind(('Limit',)); self.activate()
        response=self.get()
        self.assertEqual(response.context['no_data_count'],1)
        self.assertEqual(response.context['complete_count'],0)
        self.assertContains(response,'Batas belum terikat')
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=50)
        response=self.get()
        self.assertEqual(response.context['breach_count'],1)
        self.assertEqual(response.context['complete_count'],0)

    def test_source_permissions_and_scope(self):
        self.bind(); self.activate()
        self.user.user_permissions.remove(*Permission.objects.filter(content_type__app_label='corporate_risk',codename__in=['view_riskmetric','view_montecarlometrichistory']))
        response=self.get()
        self.assertEqual(response.context['no_data_count'],1)
        self.assertNotIn('observed',response.context['rows'][0]['groups'][0]['rows'][0])
        self.assertNotContains(response,'Histori #')
        self.user.groups.clear()
        response=self.get()
        self.assertEqual(response.context['total'],0)
        self.assertNotContains(response,'RAS-01')

    def test_verified_only_and_source_drift(self):
        self.bind(); self.activate()
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(status='updated')
        self.assertEqual(self.get().context['no_data_count'],1)
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(status='verified')
        RiskMetric.objects.filter(pk=self.metric.pk).update(unit='MW')
        response=self.get()
        self.assertEqual(response.context['no_data_count'],1)
        self.assertEqual(response.context['rows'][0]['groups'][0]['rows'][0]['status'],'INVALID')

    def test_open_month_invalid_and_future_period(self):
        self.bind(); self.activate()
        response=self.get(period=self.today.strftime('%Y-%m'))
        self.assertFalse(response.context['closed'])
        self.assertEqual(response.context['complete_count'],0)
        for period in ('2026-99','', '9999-12'):
            self.assertEqual(self.get(period=period).status_code,400)

    def test_duplicate_boundary_kind_blocks_normal(self):
        self.version.boundaries.filter(kind='Capacity').update(kind='Limit')
        self.bind(); self.activate_with_legacy_duplicate()
        response=self.get()
        self.assertEqual(response.context['no_data_count'],1)
        self.assertEqual(response.context['rows'][0]['groups'][0]['duplicate'],['Limit'])

    def activate_with_legacy_duplicate(self):
        # Create a legacy duplicate only for this characterization scenario. Existing
        # workflow requires all four kinds globally; add an unbound Capacity.
        old=self.version.boundaries.filter(kind='Limit').first()
        old.pk=None; old.kind='Capacity'; old.save()
        self.activate()

    def test_mrr_approved_and_latest_draft_blocks(self):
        from types import SimpleNamespace
        from monthly_report.tests import MonthlyRiskReportAdminTests
        from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
        from risk.models import KontrakManajemen, ReAssessmentSummary, ProfilRisikoKorporatSumber
        km=KontrakManajemen.objects.create(judul='KM RAF 3A',tahun=self.start.year,unit_bisnis=self.group)
        summary=ReAssessmentSummary.objects.create(judul='Profil RAF 3A',tahun=self.start.year,unit_bisnis=self.group,kontrak_manajemen=km)
        event=MonthlyRiskReportAdminTests._risk_item(self,SimpleNamespace(pk=summary.pk,reassessment=summary))
        event.key_risk_indicators='Durasi gangguan'; event.unit_satuan_kri='jam'; event.kri_threshold_direction='lower_better'
        event.valid_from=None; event.valid_to=None; event.save()
        self.mapping.metric=None
        self.mapping.kri=ProfilRisikoKorporatSumber.objects.create(risiko_korporat=self.mapping.risk,reassessment_item=event)
        self.mapping.save()
        for b in self.version.boundaries.all():
            RiskAppetiteBinding.objects.create(boundary=b,mapping=self.mapping,source_kind='mrr_kri',rationale='Realisasi KRI bulanan')
        # A superuser may read the source. Approval roles remain distinct.
        report=MonthlyRiskReport.objects.create(tahun_buku=self.period.tahun_buku,periode=self.period,reassessment=summary,prepared_by=self.user,versi=1)
        item=MonthlyRiskReportItem.objects.create(report=report,risk_event=event)
        MonthlyRiskReportItem.objects.filter(pk=item.pk).update(realisasi_nilai_kri=0)
        self.activate()
        self.user.is_superuser=True; self.user.save(update_fields=['is_superuser'])
        self.assertEqual(self.get().context['no_data_count'],1)
        MonthlyRiskReport.objects.filter(pk=report.pk).update(status='approved')
        self.assertEqual(self.get().context['normal_count'],1)
        MonthlyRiskReport.objects.create(tahun_buku=self.period.tahun_buku,periode=self.period,reassessment=summary,prepared_by=self.user,versi=2)
        self.assertEqual(self.get().context['no_data_count'],1)
