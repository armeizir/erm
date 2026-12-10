from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from corporate_risk.models import RiskMetric
from . import tests as phase1
from .models import RiskAppetiteBinding, RiskAppetiteVersion


class BindingWorkspaceTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.item = phase1.PolicyWorkflowTests.create(self)
        self.mapping = self.item.mappings.get()
        self.metric = RiskMetric.objects.create(corporate_risk_item=self.mapping.risk, name='Uji binding', unit='jam', direction='increase')
        self.mapping.metric = self.metric
        self.mapping.save()
        self.boundary = self.item.boundaries.get(kind='Limit')
        self.url = reverse('raf-bindings', args=[self.item.pk])

    def add(self, **changes):
        data = dict(action='add', revision=self.item.events.latest('pk').pk, boundary=self.boundary.pk,
                    mapping=self.mapping.pk, source_kind='metric_actual', rationale='Sumber aktual bulanan yang dipilih')
        return self.client.post(self.url, {**data, **changes})

    def step(self, action):
        return self.client.post(reverse('raf-action', args=[self.item.pk, action]))

    def test_explicit_binding_audit_and_no_evaluation(self):
        from .models import RiskAppetiteEvaluation
        count = self.item.events.count()
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.item.events.count(), count)
        self.assertFalse(RiskAppetiteBinding.objects.exists())
        self.assertEqual(self.add().status_code, 302)
        binding = RiskAppetiteBinding.objects.get()
        self.assertEqual(binding.mapping_id, self.mapping.pk)
        self.assertEqual(binding.boundary_id, self.boundary.pk)
        event = self.item.events.latest('pk')
        self.assertEqual(event.action, 'BindingAdd')
        self.assertEqual(event.snapshot['bindings'][0]['id'], binding.pk)
        self.assertFalse(RiskAppetiteEvaluation.objects.exists())
        self.assertContains(self.client.get(self.url), 'Binding valid secara struktural')

    def test_wrong_unit_direction_horizon_and_missing_source_rejected(self):
        for field, value in [('unit','MW'), ('direction','Turun'), ('horizon','Tahunan'), ('measure','Probabilitas')]:
            old = getattr(self.boundary, field)
            self.item.boundaries.filter(pk=self.boundary.pk).update(**{field:value})
            self.assertEqual(self.add().status_code, 200)
            self.assertFalse(RiskAppetiteBinding.objects.exists())
            self.item.boundaries.filter(pk=self.boundary.pk).update(**{field:old})
        self.assertEqual(self.add(source_kind='mrr_kri').status_code, 200)
        self.assertFalse(RiskAppetiteBinding.objects.exists())

    def test_duplicate_and_stale_post_rejected(self):
        revision = self.item.events.latest('pk').pk
        self.assertEqual(self.add().status_code, 302)
        self.assertEqual(self.add(revision=revision).status_code, 400)
        self.assertEqual(self.add().status_code, 200)
        self.assertEqual(RiskAppetiteBinding.objects.count(), 1)

    def test_cross_version_and_scope_rejected(self):
        # Create another draft with the same owner but a different statement.
        data = {**self.data, 'code':'RAS-02'}
        self.assertEqual(self.client.post(reverse('raf-new'), data).status_code, 302)
        other = RiskAppetiteVersion.objects.get(statement__code='RAS-02')
        self.assertEqual(self.add(boundary=other.boundaries.first().pk).status_code, 200)
        self.assertFalse(RiskAppetiteBinding.objects.exists())
        self.users[0].groups.clear()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.add().status_code, 404)

    def test_bound_parents_locked_until_binding_removed(self):
        self.assertEqual(self.add().status_code, 302)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.item.boundaries.filter(pk=self.boundary.pk).update(value=10)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.item.mappings.filter(pk=self.mapping.pk).update(metric=None)
        row = RiskAppetiteBinding.objects.get()
        self.assertEqual(self.client.post(self.url, {'action':'remove','binding':row.pk,
            'revision':self.item.events.latest('pk').pk}).status_code, 302)
        self.assertFalse(RiskAppetiteBinding.objects.exists())
        self.assertEqual(self.item.events.latest('pk').action, 'BindingRemove')
        self.item.boundaries.filter(pk=self.boundary.pk).update(value=10)

    def test_review_revalidates_source_and_locks_binding_clone(self):
        self.assertEqual(self.add().status_code, 302)
        RiskMetric.objects.filter(pk=self.metric.pk).update(is_active=False)
        self.assertEqual(self.step('Review').status_code, 400)
        RiskMetric.objects.filter(pk=self.metric.pk).update(is_active=True)
        self.assertEqual(self.step('Review').status_code, 302)
        self.assertEqual(self.add().status_code, 403)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RiskAppetiteBinding.objects.update(rationale='Tidak sah')
        self.client.force_login(self.users[1])
        self.assertEqual(self.step('Approval').status_code, 302)
        self.client.force_login(self.users[2])
        self.assertEqual(self.step('Effective').status_code, 302)
        self.client.force_login(self.users[0])
        self.assertEqual(self.step('revise').status_code, 302)
        revised = RiskAppetiteVersion.objects.get(number=2)
        original = RiskAppetiteBinding.objects.get(boundary__version=self.item)
        clone = RiskAppetiteBinding.objects.get(boundary__version=revised)
        self.assertNotEqual(clone.mapping_id, original.mapping_id)
        self.assertNotEqual(clone.boundary_id, original.boundary_id)
        self.assertEqual(clone.mapping.version_id, revised.pk)
        self.assertEqual(clone.mapping.metric_id, original.mapping.metric_id)

    def test_mrr_source_explicit_binding(self):
        from types import SimpleNamespace
        from monthly_report.tests import MonthlyRiskReportAdminTests
        from risk.models import KontrakManajemen, ReAssessmentSummary, ProfilRisikoKorporatSumber
        km = KontrakManajemen.objects.create(judul='KM RAF 2B', tahun=self.item.year, unit_bisnis=self.group)
        summary = ReAssessmentSummary.objects.create(judul='Profil RAF 2B', tahun=self.item.year,
            unit_bisnis=self.group, kontrak_manajemen=km)
        event = MonthlyRiskReportAdminTests._risk_item(self, SimpleNamespace(pk=summary.pk, reassessment=summary))
        event.key_risk_indicators = 'Durasi gangguan'
        event.unit_satuan_kri = 'jam'
        event.kri_threshold_direction = 'lower_better'
        event.save()
        source = ProfilRisikoKorporatSumber.objects.create(risiko_korporat=self.mapping.risk, reassessment_item=event)
        self.mapping.kri = source
        self.mapping.save()
        self.assertEqual(self.add(source_kind='mrr_kri').status_code, 302)
        self.assertEqual(RiskAppetiteBinding.objects.get().source_kind, 'mrr_kri')
        self.assertEqual(RiskAppetiteBinding.objects.get().mapping.kri_id, source.pk)

    def test_binding_editor_cannot_review_own_binding(self):
        reviewer = self.users[1]
        reviewer.user_permissions.add(Permission.objects.get(content_type__app_label='risk_appetite', codename='change_riskappetiteversion'))
        self.client.force_login(reviewer)
        self.assertEqual(self.add().status_code, 302)
        self.client.force_login(self.users[0])
        self.assertEqual(self.step('Review').status_code, 302)
        self.client.force_login(reviewer)
        self.assertEqual(self.step('Approval').status_code, 403)
