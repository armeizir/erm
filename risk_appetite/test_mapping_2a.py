from datetime import date
from types import SimpleNamespace
from decimal import Decimal
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import Group, Permission
from corporate_risk.models import RiskMetric, MonteCarloMetricHistory
from masterdata.models import TahunBuku, PeriodeLaporan
from risk.models import ProfilRisikoKorporatItem, ProfilRisikoKorporatSummary
from . import tests as phase1
from .mapping_services import month_window, select_latest, boundary_candidates, metric_preview
from .models import RiskAppetiteVersion, RiskAppetiteMapping, RiskAppetiteApproval


class MappingLogicTests(SimpleTestCase):
    def test_period_is_exact_and_not_future(self):
        today = date(2026, 12, 3)
        self.assertEqual(month_window('2026-02', today), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(month_window(None, today), (date(2026, 12, 1), today))
        for value in ('2026-2', '2026-13', '2027-01', '0000-01', ''):
            with self.assertRaises(ValueError):
                month_window(value, today)

    def test_latest_draft_blocks_old_approval_and_ties_block(self):
        approved = SimpleNamespace(versi=1, status='approved')
        draft = SimpleNamespace(versi=2, status='draft')
        self.assertIs(select_latest([approved])[0], approved)
        self.assertIsNone(select_latest([approved, draft])[0])
        self.assertIsNone(select_latest([approved, approved])[0])
        self.assertIsNone(select_latest([])[0])

    def test_candidate_is_not_conversion_or_probability_binding(self):
        b = SimpleNamespace(kind='Limit', measure='Operasional', unit='MW', direction='Naik', horizon='Bulanan')
        self.assertEqual(boundary_candidates([b], 'MW', 'Naik'), ['Limit'])
        self.assertEqual(boundary_candidates([b], 'mW', 'Naik'), [])
        self.assertEqual(boundary_candidates([b], 'MW', 'Turun'), [])
        b.measure = 'Probabilitas'
        self.assertEqual(boundary_candidates([b], 'MW', 'Naik'), [])


class MappingWorkspaceTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)

    def create(self):
        return phase1.PolicyWorkflowTests.create(self)

    def test_inventory_is_read_only_and_scope_is_preserved(self):
        item = self.create()
        count = RiskAppetiteApproval.objects.count()
        url = reverse('raf-section', args=['mapping'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total'], 1)
        self.assertEqual(response.context['mapped_count'], 1)
        self.assertEqual(response.context['effective_count'], 0)
        self.assertContains(response, 'Mapping risiko saja')
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.client.get(url, {'period':'invalid'}).status_code, 400)
        self.assertEqual(RiskAppetiteApproval.objects.count(), count)
        self.assertEqual(RiskAppetiteMapping.objects.filter(version=item).count(), 1)
        self.users[0].groups.clear()
        response = self.client.get(url)
        self.assertEqual(response.context['total'], 0)
        self.assertNotContains(response, 'RAS-01')

    def test_duplicate_mapping_rejected(self):
        data = {**self.data, 'mappings-TOTAL_FORMS': 2, 'mappings-1-risk': self.data['mappings-0-risk']}
        response = self.client.post(reverse('raf-new'), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(RiskAppetiteVersion.objects.exists())
        self.assertContains(response, 'tidak boleh ganda')

    def test_cross_year_risk_rejected_even_if_same_group(self):
        from risk.models import ProfilRisikoKorporatRelasiUnit
        old = ProfilRisikoKorporatItem.objects.get(pk=self.data['mappings-0-risk'])
        other = ProfilRisikoKorporatItem.objects.create(summary=ProfilRisikoKorporatSummary.objects.create(tahun=old.summary.tahun-1), no_item=1, bumn=old.bumn)
        ProfilRisikoKorporatRelasiUnit.objects.create(risiko_korporat=other, unit_bisnis=self.group, role='leader')
        response = self.client.post(reverse('raf-new'), {**self.data, 'mappings-0-risk':other.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(RiskAppetiteVersion.objects.exists())

    def test_metric_preview_requires_permission_and_verification_preserves_zero(self):
        risk = ProfilRisikoKorporatItem.objects.get(pk=self.data['mappings-0-risk'])
        metric = RiskMetric.objects.create(corporate_risk_item=risk, name='Uji', unit='MW')
        today = timezone.localdate()
        start, cutoff = month_window(None, today)
        from .mapping_services import period_end
        year = TahunBuku.objects.create(tahun=start.year)
        period = PeriodeLaporan.objects.create(tahun_buku=year, kode_periode='RAF', nama_periode='RAF', jenis_periode='bulanan', tanggal_mulai=start, tanggal_selesai=period_end(start))
        history = MonteCarloMetricHistory.objects.create(metric=metric, periode=period, tanggal_data=start, metric_value=0, status='updated')
        user = self.users[0]
        self.assertNotIn('value', metric_preview(user, metric, start, cutoff))
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label='corporate_risk', codename__in=['view_riskmetric','view_montecarlometrichistory']))
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.get(pk=user.pk)
        self.assertNotIn('value', metric_preview(user, metric, start, cutoff))
        MonteCarloMetricHistory.objects.filter(pk=history.pk).update(status='verified')
        self.assertEqual(metric_preview(user, metric, start, cutoff)['value'], Decimal('0'))

    def test_mrr_preview_reads_only_exact_approved_revision_and_zero(self):
        from monthly_report.tests import MonthlyRiskReportAdminTests
        from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
        from .mapping_services import mrr_preview
        from django.contrib.auth import get_user_model
        self.prepared_by = get_user_model().objects.create_superuser('raf-mrr-admin', 'raf-test@example.invalid', 'test-only')
        start = date(2026, 7, 1)
        cutoff = date(2026, 7, 31)
        self.tahun_buku = TahunBuku.objects.create(tahun=2026)
        self.periode = PeriodeLaporan.objects.create(tahun_buku=self.tahun_buku, kode_periode='RAF-JUL', nama_periode='Juli', jenis_periode='bulanan', tanggal_mulai=start, tanggal_selesai=cutoff)
        report = MonthlyRiskReportAdminTests._report(self, 'BID RAF MRR')
        event = MonthlyRiskReportAdminTests._risk_item(self, report)
        event.key_risk_indicators = 'Jumlah gangguan'
        event.unit_satuan_kri = 'kejadian'
        event.save()
        row = MonthlyRiskReportItem.objects.create(report=report, risk_event=event)
        MonthlyRiskReportItem.objects.filter(pk=row.pk).update(realisasi_nilai_kri=0)
        source = SimpleNamespace(reassessment_item=event)
        self.assertNotIn('value', mrr_preview(self.prepared_by, source, start, cutoff))
        MonthlyRiskReport.objects.filter(pk=report.pk).update(status='approved')
        self.assertEqual(mrr_preview(self.prepared_by, source, start, cutoff)['value'], Decimal('0'))
        self.assertNotIn('value', mrr_preview(self.prepared_by, source, date(2026, 8, 1), date(2026, 8, 31)))
        MonthlyRiskReport.objects.create(tahun_buku=self.tahun_buku, periode=self.periode, reassessment=report.reassessment, prepared_by=self.prepared_by, versi=2)
        self.assertNotIn('value', mrr_preview(self.prepared_by, source, start, cutoff))
