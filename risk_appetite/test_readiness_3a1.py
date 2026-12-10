from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from corporate_risk.models import RiskMetric
from risk.models import ProfilRisikoKorporatItem
from smt.models import Document
from . import tests as phase1
from .models import RiskAppetiteVersion, RiskAppetiteEvaluation, RiskAppetiteApproval
from .mapping_services import period_end
from .readiness_views import numeric_ready


class ReadinessTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.user=self.users[0]
        self.risk=ProfilRisikoKorporatItem.objects.get()
        self.start=timezone.localdate().replace(day=1)
        self.today=period_end(self.start)+timedelta(days=1)
        self.url=reverse('raf-readiness')

    def elevate(self):
        self.user.is_superuser=True
        self.user.save(update_fields=['is_superuser'])
        self.client.force_login(self.user)

    def get(self, **kwargs):
        with patch('risk_appetite.readiness_views.timezone.localdate',return_value=self.today):
            return self.client.get(self.url,kwargs)

    def test_superuser_only(self):
        self.assertEqual(self.get().status_code,403)
        self.client.logout()
        self.assertEqual(self.get().status_code,403)
        self.elevate()
        self.assertEqual(self.get().status_code,200)

    def test_no_data_and_no_writes(self):
        self.elevate()
        response=self.get()
        self.assertEqual(response.context['total'],1)
        self.assertEqual(response.context['category_count'],0)
        self.assertEqual(response.context['taxonomy_count'],0)
        self.assertEqual(response.context['candidate_count'],0)
        self.assertContains(response,'Master belum lengkap')
        self.assertIn('no-store',response['Cache-Control'])
        self.assertFalse(RiskAppetiteVersion.objects.exists())
        self.assertFalse(RiskAppetiteEvaluation.objects.exists())
        self.assertFalse(RiskAppetiteApproval.objects.exists())
        self.risk.refresh_from_db()
        self.assertIsNone(self.risk.kategori_risiko_id)
        self.assertIsNone(self.risk.taksonomi_t3_id)

    def test_source_zero_and_document_dates_separate(self):
        self.elevate()
        RiskMetric.objects.create(corporate_risk_item=self.risk,name='RAF test metric',unit='jam',direction='increase')
        Document.objects.update(status='active',tanggal_berlaku=None)
        with patch('risk_appetite.readiness_views.metric_preview',return_value={'value':Decimal('0'),'status':'Verified test'}):
            response=self.get()
            self.assertEqual(response.context['candidate_count'],1)
            self.assertEqual(response.context['eligible_count'],1)
            self.assertEqual(response.context['numeric_count'],1)
            self.assertEqual(response.context['scope_count'],1)
            self.assertEqual(response.context['dated_scope_count'],0)
            Document.objects.update(tanggal_berlaku=self.start)
            self.assertEqual(self.get().context['dated_scope_count'],1)
        self.assertFalse(RiskAppetiteVersion.objects.exists())

    def test_post_and_invalid_period(self):
        self.elevate()
        self.assertEqual(self.client.post(self.url).status_code,405)
        self.assertEqual(self.get(period='2026-99').status_code,400)
        self.assertFalse(self.get(period=self.today.strftime('%Y-%m')).context['closed'])

    def test_numeric_guard(self):
        for value in (None, '', 'NaN', 'Infinity', True):
            self.assertFalse(numeric_ready({'value':value}))
        self.assertTrue(numeric_ready({'value':0}))
